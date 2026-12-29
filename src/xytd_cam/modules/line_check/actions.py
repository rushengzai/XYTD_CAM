"""线宽线距的内部检查表操作、测量读取与定位标记。"""

from __future__ import annotations

import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple, TYPE_CHECKING
from uuid import uuid4
from xytd_cam.core.chklist_utils import category_rows as _category_rows, parse_category_catalog
from xytd_cam.modules.origin.common import copper_layers, live_editor, require_active
from xytd_cam.contracts import (
    LayerMeta, line_check_level, LineCheckLocateRequest, LineCheckPlace, LineCheckRequest, LineCheckResult)

if TYPE_CHECKING:
    from .analysis import Inspection


logger = logging.getLogger("xytd_cam.modules.line_check")

CHECKLIST = "valor_analysis_signal"
ERF = "Outer (Mils)"
DEFAULT_SPACING_UM = "254"
# Genesis signal.erf 的 pp_spacing 上限为 20 mil = 508 µm。
EXPANDED_SPACING_UM = "508"
# 录制原样（pp_layer 由所选层替换）。**必须整体再套一层外层括号**：
# `chklist_cupd` 的 params 是一个「参数组」，少这层会返回 58010（见 genesis_pitfalls 第 14 条）。
PARAM_TEMPLATE = (
    "((pp_layer={layers})(pp_spacing={spacing})(pp_r2c=635)(pp_d2c=355.6)(pp_sliver=130)"
    "(pp_min_pad_overlap=127)"
    "(pp_tests=Spacing;Drill;Rout;Size;Sliver;Stubs;Center;SMD;Bottleneck;Pad Connection Check)"
    "(pp_selected=All)(pp_check_missing_pads_for_drills=Yes)"
    "(pp_use_compensated_rout=No)(pp_sm_spacing=No))"
)
# 结果窗口的间距类分类（截图红框那 5 项）：内部名 → 屏幕名。
# `chklist_report_cat` 会列出 60+ 个分类，只有这几个属于「线距」。
# `self_spacing` 不参与五类异网快照核对。同网间距另由几何测量，仅在设置线距门禁时判定超限。
SPACING_CATEGORY_KEYS: Tuple[Tuple[str, str], ...] = (
    ("p2p", "Pad to pad"),
    ("p2c", "Pad to circuit"),
    ("c2c", "Circuit to circuit"),
    ("l2l", "Line to Line"),
    ("c2l", "Circuit to Line"),
)
WIDTH_CATEGORY_KEY: Tuple[str, str] = ("conductor_width", "Conductor width")
ANNULAR_CATEGORY_KEY: Tuple[str, str] = ("pth_ar", "PTH (Comp) Annular ring")
PTH2C_CATEGORY_KEY: Tuple[str, str] = ("pth2c", "PTH to Copper")
_MAX_MEASURES = 128
RAW_TEXT_LIMIT = 2000

MIL_TO_MM = 0.0254


def mil_to_mm_text(mil: float) -> str:
    """mil 换算成 mm 文本（三位小数，现场口径统一用 mm 显示）。"""
    return f"{mil * MIL_TO_MM:.3f}"


def width_locate_half_span(size_mm: float, span_mm: float) -> float:
    return min(max(size_mm * 4.0, span_mm * 0.8, 1.5), 15.0)


def spacing_locate_half_span(size_mm: float) -> float:
    return min(max(size_mm * 20.0, 1.5), 8.0)


def _measurement_mm(value: str) -> float:
    try:
        mm = float(value)
    except (TypeError, ValueError):
        return 0.0
    return mm if math.isfinite(mm) and mm > 0 else 0.0


def _location(item):
    return item.layer, item.x, item.y, item.value


def catalog_category(text: str, category_key: str) -> Tuple[str, str, int]:
    for key, screen, total in parse_category_catalog(text):
        if key == category_key and total > 0:
            return key, screen, total
    return "", "", 0


def result_categories(text: str) -> Tuple[List[Tuple[str, str, int]], Tuple[str, str, int]]:
    """从分类清单里挑出 (间距类列表, 线宽类项)，都只保留真有测量的。

    空分类必须跳过：结果窗口对 0 处的分类不会切换视图，快照会导出上一次的分类数据。
    """
    wanted = dict(SPACING_CATEGORY_KEYS)
    spacing: List[Tuple[str, str, int]] = []
    width: Tuple[str, str, int] = ("", "", 0)
    for key, screen, total in parse_category_catalog(text):
        if total <= 0:
            continue
        if key in wanted:
            spacing.append((key, screen, total))
        elif key == WIDTH_CATEGORY_KEY[0]:
            width = (key, screen, total)
    return spacing, width


def line_layers(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    return tuple(layer.name for layer in copper_layers(layers))


def build_params(layers: Sequence[str], spacing_um: str = DEFAULT_SPACING_UM) -> str:
    return PARAM_TEMPLATE.format(
        layers=";".join(name.strip() for name in layers if name.strip()), spacing=spacing_um,
    )


def _clip(text: str, limit: int = RAW_TEXT_LIMIT) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + "…"


_SYMBOL_SIZE = re.compile(r"^(?:r|s|round|square|oval|rect|line)([\d.]+)(?:x([\d.]+))?", re.IGNORECASE)


@lru_cache(maxsize=2048)
def symbol_size_mil(name: str) -> Optional[float]:
    """把 ODB++ 符号名换算成线宽（mil）：圆取直径、矩形取短边；认不出的返回 None。"""
    match = _SYMBOL_SIZE.match((name or "").strip())
    if not match:
        return None
    try:
        first = float(match.group(1))
        second = float(match.group(2)) if match.group(2) else first
    except (TypeError, ValueError):
        return None
    if first <= 0 or second <= 0:
        return None
    return min(first, second)


class _LayerFeatures(NamedTuple):
    total_features: int
    line_count: int
    min_mm_text: str
    min_symbol: str
    min_count: int
    x_mm: str
    y_mm: str
    span_mm: str = ""


def _histogram(client, entity: str, *, count_only=False) -> _LayerFeatures:
    args = f"-t layer -e {entity} -d "
    info = client.do_info(args + "FEAT_HIST", units="inch")
    total, lines, arcs = (int(info["gFEAT_HIST" + key]) for key in ("total", "line", "arc"))
    if min(lines, arcs) < 0 or total < lines + arcs:
        raise ValueError("图元统计不一致")
    if count_only or not lines:
        return _LayerFeatures(total, lines, "", "", 0, "", "")
    hist = client.do_info(args + "SYMS_HIST", units="inch")
    names, straight, curved = (hist["gSYMS_HIST" + key] for key in ("symbol", "line", "arc"))
    if not all(isinstance(col, list) and len(col) == len(names) for col in (names, straight, curved)):
        raise ValueError("符号统计列长度不一致")
    counts = [(int(n), int(a)) for n, a in zip(straight, curved)]
    if tuple(map(sum, zip(*counts))) != (lines, arcs) or any(min(pair) < 0 for pair in counts):
        raise ValueError("符号与图元统计不一致")
    sizes = [(size, name, n) for name, (n, _) in zip(names, counts)
             if n and (size := symbol_size_mil(name)) is not None]
    if not sizes:
        raise ValueError("非标准符号")
    size, name, count = min(sizes)
    return _LayerFeatures(total, lines, mil_to_mm_text(size), name, count, "", "")


def _record_kind(fields):
    if fields and fields[0].startswith("#") and fields[0][1:].isdigit():
        del fields[0]
    if fields:
        token = fields[0].upper()
        kind = token[1:] if token.startswith("#") else token
        if kind in ("L", "A", "P", "S", "T"):
            return kind
    return None


def _feature_records(text: str) -> Iterator[Tuple[str, List[str]]]:
    for raw in text.splitlines():
        fields = raw.split()
        if kind := _record_kind(fields):
            yield kind, fields


@dataclass
class _ChecklistRun:
    opened: bool = False
    started: bool = False
    created: Set[LayerMeta] = field(default_factory=set)


class _LineCheckActions:
    def _target_context(self, job: str, step: str) -> Tuple[str, str]:
        if job and step:
            return job, step
        try:
            active_job, active_step = self._client.get_active_context()
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法补齐工单与 Step", exc_info=True)
            return job, step
        return job or active_job.strip(), step or active_step.strip()

    def _mark_width(self, place: LineCheckPlace, x: float, y: float, size_mm: float) -> str:
        com = self._client.checked_com
        highlighted = False
        try:
            com("affected_layer", mode="single", name=place.layer, affected="yes")
            with self._vof_scope():
                if place.index > 0 and symbol_size_mil(place.category) is not None:
                    try:
                        highlighted = (
                            self._try_com("filter_reset", filter_name="popup")
                            and self._try_com("filter_set", filter_name="popup", update_popup="no", active="yes",
                                              feat_types="line", include_syms=place.category)
                            and self._try_com("filter_highlight", layer=place.layer, filter_name="popup")
                        )
                    finally:
                        self._try_com("filter_reset", filter_name="popup")
                tol = max(size_mm * 0.6, 0.05)
                selected = self._try_com("sel_single_feat", operation="select", x=f"{x:.4f}", y=f"{y:.4f}",
                                         tol=f"{tol:.4f}", cyclic="no")
        finally:
            com("affected_layer", mode="all", affected="no")
        return (f"高亮最小线宽（{place.category}）" if highlighted
                else "选中最小线宽图元" if selected else "定位到最小线宽位置")

    def _mark_spacing(self, request: LineCheckLocateRequest, x: float, y: float, size_mm: float, label: str) -> str:
        place = request.place
        com = self._client.checked_com
        with self._vof_scope():
            categories = {"annular": (ANNULAR_CATEGORY_KEY,), "pth2c": (PTH2C_CATEGORY_KEY,)}.get(
                request.kind, SPACING_CATEGORY_KEYS)
            target = next(((k, s) for k, s in categories if place.category in (k, s)), None)
            # 旧请求的 index 默认为 1，也可传 0 表示沿用位置序号。其余冲突不尝试原生跳转。
            if (target and place.index > 0 and request.index in (0, 1, place.index) and size_mm > 0
                    and self._try_com("chklist_res_show", chklist=CHECKLIST, nact="1", x=0, y=0, w=0, h=0)):
                key, screen = target
                if self._verify_spacing_marker(place, key, screen, x, y, size_mm, request.spacing_limit_mm):
                    return f"用 DFM 原生箭标高亮{label}"
                # 命令成功也可能停留在其他分类或层，先撤掉旧箭标再按目标坐标框选。
                self._close_checklist_results("hide")
                self._clear_markers()
                com("clear_layers")
                com("display_layer", name=place.layer, display="yes", number="1")
                com("work_layer", name=place.layer)

            box = max(size_mm * 2.5, 0.35)
            try:
                com("affected_layer", mode="single", name=place.layer, affected="yes")
                selected = (
                    self._try_com("filter_reset", filter_name="popup")
                    and self._try_com("filter_area_strt")
                    and self._try_com("filter_area_xy", x=f"{x - box:.4f}", y=f"{y - box:.4f}")
                    and self._try_com("filter_area_xy", x=f"{x + box:.4f}", y=f"{y + box:.4f}")
                    and self._try_com("filter_area_end", layer="", filter_name="popup", operation="select",
                                      area_type="rectangle", inside_area="yes", intersect_area="yes")
                )
                if selected:
                    try:
                        selected = int(com("get_select_count")) > 0
                    except (OSError, RuntimeError, TypeError, ValueError):
                        selected = False
            finally:
                com("affected_layer", mode="all", affected="no")
        return f"选中{label}附近图元作局部高亮" if selected else f"定位到{label}位置"

    @contextmanager
    def _vof_scope(self) -> Iterator[None]:
        depth = getattr(self, "_vof_depth", 0)
        self._vof_depth = depth + 1
        try:
            if depth == 0:
                self._client.vof()
            yield
        finally:
            self._vof_depth = max(0, getattr(self, "_vof_depth", 1) - 1)
            if self._vof_depth == 0:
                try:
                    self._client.von()
                except Exception:
                    logger.warning("恢复 Genesis VON 失败", exc_info=True)

    def _try_com(self, command: str, **params: object) -> bool:
        try:
            status, _ = self._client.com(command, **params)
        except Exception:
            logger.debug("Genesis 命令 %s 通信失败", command, exc_info=True)
            return False
        if status != "0":
            logger.debug("Genesis 命令 %s 失败，状态码 %s", command, status)
        return status == "0"

    def _close_checklist_results(self, mode: str) -> None:
        self._try_com("chklist_res_close", chklist=CHECKLIST, nact="1", mode=mode)
        self._try_com("chklist_close", mode="hide", chklist=CHECKLIST)

    def _clear_markers(self) -> None:
        self._try_com("clear_highlight")
        self._try_com("sel_clear_feat")

    def _run_checklist(self, check, stamp, execution: _ChecklistRun, spacing_limit_mm: Optional[float] = None):
        from .analysis import timed
        com = self._client.checked_com
        layers, notes = check.selected, check.notes
        area = "global" if check.no_profile else "profile"
        with self._client.working_units("mm", check.errors):
            com("chklist_single", show="no", action=CHECKLIST)
            execution.opened = True
            com("chklist_erf", chklist=CHECKLIST, nact="1", erf=ERF)
            spacing_um = DEFAULT_SPACING_UM
            if spacing_limit_mm is not None and spacing_limit_mm > 0.254:
                spacing_um = str(min(int(EXPANDED_SPACING_UM),
                                     max(int(DEFAULT_SPACING_UM), math.ceil(spacing_limit_mm * 1000))))
            initial = f"{int(spacing_um) / 1000:.3f}"
            com("chklist_cupd", params=build_params(layers, spacing_um), mode="regular", nact="1", chklist=CHECKLIST)
            answer, catalog = self._run_spacing_check(stamp, area, spacing_um, check, execution)
            spacing_zero = self._spacing_counts_are_zero(catalog)
            if spacing_zero and spacing_um != EXPANDED_SPACING_UM and any(
                    not b.copper.is_empty for name, b in check.boards.items() if name in layers):
                with self._vof_scope():
                    status, _ = self._client.com("chklist_cupd", params=build_params(layers, EXPANDED_SPACING_UM),
                                                 mode="regular", nact="1", chklist=CHECKLIST)
                if status != "0":
                    notes.append(f"自动放大至 0.508 mm 复测被 Genesis 拒绝（状态码 {status}），保留 {initial} mm 阈值结果")
                else:
                    spacing_um = EXPANDED_SPACING_UM
                    label = "默认" if initial == "0.254" else "初始"
                    notes.append(f"{label} {initial} mm 阈值内无间距检出，已自动放大至 Genesis DFM 上限 0.508 mm（20 mil）复测")
                    answer, catalog = self._run_spacing_check(f"{stamp}_expanded", area, spacing_um, check, execution)
            with timed(check.stats, "snapshots"):
                self._read_results(check, stamp, catalog)
        return answer, f"{int(spacing_um) / 1000:.3f}"

    def _run_spacing_check(self, stamp: str, area: str, spacing_um: str, check: Inspection,
                           execution: _ChecklistRun) -> Tuple[str, str]:
        from .analysis import timed
        # 只认本次 chklist_run 前后新增的层。首轮产生的同名层可供复测使用。
        expected = {name.casefold() + "+++" for name in check.selected}
        matrix = self._client.list_layers(check.job)
        if not set(check.selected).issubset(line_layers(matrix)):
            raise RuntimeError("线路层在检查准备期间发生变化，请刷新。")
        execution.created.intersection_update(matrix)
        before = {layer.name.casefold() for layer in matrix}
        occupied = [layer.name for layer in matrix
                    if layer.name.casefold() in expected and layer not in execution.created]
        if occupied:
            raise RuntimeError("临时层已被占用，保留原层并停止 DFM：" + "、".join(sorted(occupied)))
        current = check.stats[f"dfm_{spacing_um}um"] = {"area": area}
        with timed(current, "chklist_run"):
            execution.started = True
            status, answer = self._client.com("chklist_run", chklist=CHECKLIST, nact="1", area=area)
        current["status"] = status
        try:
            after = self._client.list_layers(check.job)
            execution.created.intersection_update(after)
            candidates = expected - before
            execution.created.update(layer for layer in after if layer.name.casefold() in candidates)
        except (OSError, RuntimeError, ValueError) as exc:
            execution.created.clear()
            check.errors.append(f"无法核实 DFM 新增临时层，需人工检查：{exc}")
        if status != "0":
            detail = f"：{_clip(answer)}" if (answer or "").strip() else ""
            raise RuntimeError(f"Genesis chklist_run 返回非零状态码 {status}{detail}")
        self._client.checked_com("chklist_res_show", chklist=CHECKLIST, nact="1", x=0, y=0, w=0, h=0)
        with timed(current, "catalog"):
            catalog = self._category_catalog(stamp)
        bands = {key: counts for key, _, counts in _category_rows(catalog)}
        current["categories"] = len(bands)
        current["severity_counts"] = {key: bands.get(key) for key, _ in SPACING_CATEGORY_KEYS}
        current["counts"] = {key: sum(bands[key]) if key in bands else None for key, _ in SPACING_CATEGORY_KEYS}
        return (answer or "").strip(), catalog

    @staticmethod
    def _spacing_counts_are_zero(catalog: str) -> bool:
        counts = {key: total for key, _, total in parse_category_catalog(catalog)}
        return all(counts.get(key) == 0 for key, _ in SPACING_CATEGORY_KEYS)

    @staticmethod
    def _severity_for(bands, index):
        # E105 Signal Layer Checks 的 Sv=3 只显示红档，Sv=0 显示全部。
        # 全部档位下顶层黄档可能排在底层红档前。只看红档又无法选中没有红档的分类。
        return "3" if bands and index <= bands[0] else "0"

    def _set_severity(self, severity: str) -> bool:
        return self._try_com("chklist_res_set_severity", chklist=CHECKLIST, nact="1", severity=severity)

    def _capture_measure(self, stats, stem, rank, stepping=False):
        """移动到指定测量并导出快照。跳转失败时不读取旧箭标。"""
        com = self._client.com
        if stepping and rank > 1:
            stats["next"] += 1
            with self._vof_scope():
                status, _ = com("chklist_next_meas")
        else:
            stats["goto"] += 1
            status, _ = com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind=str(rank))
        if status != "0":
            return status
        stats["snapshots"] += 1
        status, _ = com("chklist_res_snapshot", chklist=CHECKLIST, nact="1",
                        mode="txt", note="xytd", dir_path=stem.as_posix())
        if status != "0":
            raise RuntimeError(f"测量快照导出失败（状态码 {status}）")
        return status

    @staticmethod
    def _read_snapshot(stem, key, selected, index, issues=None, *, severity="0", known_red=None):
        def invalid(reason):
            if issues is not None:
                issues.append(reason)
            return None
        path = stem / f"{stem.name}.txt"
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return invalid("快照文件无法读取")
        fields = text.partition("\n")[0].split()
        if len(fields) < 8:
            return invalid("快照首行字段不足")
        if fields[3] != key:
            actual = fields[3] if fields[3] in dict(SPACING_CATEGORY_KEYS) else "其他分类"
            return invalid(f"分类不符，期望 {key}，实际 {actual}")
        layer = selected.get(fields[4].casefold()) if selected is not None else fields[4]
        if not layer:
            return invalid("图层不在勾选范围")
        try:
            x, y = map(float, fields[5:7])
            if not math.isfinite(x) or not math.isfinite(y):
                return invalid("坐标非有限值")
        except ValueError:
            return invalid("坐标格式无效")
        # 第 8 项仅接受已核实的裸值微米，不根据小数大小猜单位。
        if len(fields) > 8 and fields[8].casefold() in (
                "mm", "mil", "mils", "inch", "inches", "in", "micron", "microns", "um", "μm", "nm"):
            return invalid("尺寸单位未确认")
        if severity == "3" and len(fields) > 8 and fields[8] in ("Y", "G"):
            return invalid("严重度不符，红档返回了非红档测量")
        try:
            microns = float(fields[7])
        except ValueError:
            return invalid("尺寸格式或单位未确认")
        if not math.isfinite(microns) or microns < 0:
            return invalid("尺寸非有限值或为负数")
        from .geometry import Finding
        kind = {ANNULAR_CATEGORY_KEY[0]: "annular", PTH2C_CATEGORY_KEY[0]: "pth2c"}.get(key, "spacing")
        native = Finding(kind, key, layer, microns / 1000, x, y, source="Genesis", index=index)
        if (known_red is not None and len(fields) > 8 and fields[8] in ("R", "Y", "G")
                and (fields[8] == "R") != (_location(native) in known_red)):
            return invalid("切换档位后红档测量与已读记录不符")
        return native

    def _run(self, request: LineCheckRequest, stats: dict) -> LineCheckResult:
        client = self._client
        job, step = self._target_context(request.job.strip(), request.step.strip())
        layers = tuple(name.strip() for name in request.layers if name and name.strip())
        try:
            limit = self._spacing_limit(request.spacing_limit_mm)
        except (TypeError, ValueError, OverflowError):
            return LineCheckResult(False, step, layers=layers, message="线距门禁须为大于 0 且不超过 10 mm 的有效数值。")
        if not job or not step:
            return LineCheckResult(False, step, message="请提供有效的工单与 Step。")
        if not layers:
            return LineCheckResult(False, step, message="请至少勾选一个要检查的线路层。")
        if any(re.search(r"[,;()=\s]", name) for name in layers):
            return LineCheckResult(False, step, message="图层名含检查表参数分隔符，无法安全检查。")
        try:
            if request.check_job and live_editor(client)[0].casefold() != job.casefold():
                return LineCheckResult(False, step, message="当前料号已变化，请刷新后重新确认。")
            actual_step = {name.lower(): name for name in client.list_steps(job)}.get(step.lower())
            if actual_step is None:
                return LineCheckResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            matrix_layers = client.list_layers(job)
            unknown = [name for name in layers if name not in set(line_layers(matrix_layers))]
            if unknown:
                return LineCheckResult(False, step, message=f"Step {step} 中不存在可检查的线路层：{'、'.join(unknown)}。")
            from .analysis import Inspection, timed
            check = Inspection(job, step, layers, spacing_limit_mm=limit)
            check.stats = stats
            for layer in layers:
                try:
                    with timed(check.layer_stats(layer), "features"):
                        check.raw[layer] = self._query_layer_features(job, step, layer)
                except (RuntimeError, OSError, ValueError) as exc:
                    check.errors.append(f"{layer} 实时图元不可用（{exc}）")
                    check.raw[layer] = None
            if all(text is not None and not any(_feature_records(text)) and
                   all(not r.strip() or r.startswith("# ") or r == "#" for r in text.splitlines())
                   for text in check.raw.values()):
                banner = f"所选线路层均为空层（{'、'.join(layers)}），无图元可检查"
                states = ("检查不完整",)
                return LineCheckResult(True, step, layers, message=f"{step}：{banner}",
                                       notes=("已跳过 Genesis DFM 检查表",), empty_layers=layers, spacing_limit_mm=limit,
                                       states=states, warning_banner=banner, warning_level=line_check_level(states))
            client.open_step(job, step)
            vias = check.read(client, matrix_layers)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取线宽线距检查上下文失败")
            return LineCheckResult(False, step, layers=layers, message=f"线宽线距检查失败：{exc}")

        # DFM 独占快照列表和 client。replace 为 stats（init=False）创建独立字典。
        native = replace(check, errors=[])
        prior = len(check.errors)
        with ThreadPoolExecutor(max_workers=1) as pool:
            calculation = pool.submit(check.calculate, vias)
            try:
                raw, threshold = self._run_native(native, uuid4().hex)
            finally:
                try:
                    calculation.result()
                except Exception as exc:
                    logger.exception("本地线宽线距计算失败")
                    check.errors.append(f"本地线宽线距计算失败：{exc}")
                stats.update(native.stats)
                check.errors[prior:prior] = native.errors
                check.annular_count_capped = native.annular_count_capped
        result = check.result(dict(SPACING_CATEGORY_KEYS + (ANNULAR_CATEGORY_KEY, PTH2C_CATEGORY_KEY)),
                              threshold, _clip(raw))
        return replace(result, ok=False) if not result.findings and not (check.boards.keys() & set(layers)) else result

    def _run_native(self, check, stamp):
        from .analysis import timed
        execution = _ChecklistRun()
        try:
            return self._run_checklist(check, stamp, execution, check.spacing_limit_mm)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("Genesis 检查表执行失败")
            check.errors.append(f"Genesis 检查失败：{exc}")
            return "", ""
        finally:
            count = check.stats["valid_snapshots"] = len(check.dfm) + len(check.annular) + len(check.pth2c)
            with timed(check.stats, "cleanup"):
                check.errors.extend(self._cleanup(check.job, check.step, stamp, execution, keep_results=bool(count)))

    def _read_results(self, check, stamp, catalog):
        check.stats.update(goto=0, next=0, snapshots=0)
        selected = {n.casefold(): n for n in check.selected}
        targets = result_categories(catalog)[0]
        bands = {key: counts for key, _, counts in _category_rows(catalog)}
        if not set(dict(SPACING_CATEGORY_KEYS)).issubset(bands):
            check.errors.append("Genesis 分类清单不完整")
        if not catalog:
            targets = [(k, screen, 1) for k, screen in SPACING_CATEGORY_KEYS]
        current = None
        for order, (key, screen, total) in enumerate(targets, 1):
            red = bands[key][0] if key in bands else 0
            start = len(check.dfm)
            # 逻辑序号按红档优先计数。切到全部后从头找未读项，不能假设红档排在最前。
            for severity, count in (("3", red), ("0", total)):
                if not count or len(check.dfm) - start == total:
                    continue
                if severity != current:
                    with self._vof_scope():
                        if not self._set_severity(severity):
                            check.errors.append(f"结果分类「{screen}」严重度切换失败（Sv={severity}）")
                            return
                    current = severity
                status, _ = self._client.com("chklist_res_sel_category", chklist=CHECKLIST,
                                             nact="1", category=screen)
                if status != "0":
                    check.errors.append(f"结果分类「{screen}」选择失败（状态码 {status}）")
                    return
                known_red = None
                if severity == "0" and key in bands:
                    known_red = {_location(f): f.index for f in check.dfm[start:]}
                if not self._read_band(check, f"{stamp}_{order}", key, screen, selected,
                                       severity, count, known_red, check.spacing_limit_mm):
                    break
                if len(check.dfm) - start >= _MAX_MEASURES:
                    if total > _MAX_MEASURES:
                        check.errors.append(f"{screen} 已核对 {_MAX_MEASURES} 处超限测量，原生核对未完成")
                    break
        for reader, msg in ((self._read_annular, "最小孔环尺寸读取未完成"),
                            (self._read_pth2c, "PTH to Copper 读取未完成")):
            try:
                reader(check, stamp, catalog)
            except (OSError, RuntimeError, ValueError):
                logger.debug(msg, exc_info=True)
                check.notes.append(msg)

    def _read_category_minima(self, check, stamp, catalog, category_key, label, target, tag, *, stop_on_first=False):
        """按升序读取勾选层附加分类最小值。首条后用 chklist_next_meas 顺移以避开全局 Index 偏移。"""
        key, screen, total = catalog_category(catalog, category_key)
        if not total:
            return
        bands = {name: counts for name, _, counts in _category_rows(catalog)}
        red = bands[key][0]
        selected = {name.casefold(): name for name in check.selected}
        directory = self._probe_dir()
        sequence = 0
        with self._vof_scope():
            for severity, count in (("3", red), ("0", total)):
                if not count:
                    continue
                if not (self._set_severity(severity) and self._try_com(
                        "chklist_res_sel_category", chklist=CHECKLIST, nact="1", category=screen)):
                    raise RuntimeError(f"{label}分类或严重度选择失败")
                minimum, places, visited = math.inf, [], set()
                for index in range(1, min(count, _MAX_MEASURES) + 1):
                    sequence += 1
                    stem = directory / f"xytd_snap_{stamp}_{tag}_{sequence}"
                    status = self._capture_measure(check.stats, stem, index, stepping=index > 1)
                    if status != "0":
                        raise RuntimeError(f"{label}第 {index} 处跳转失败（{status}）")
                    issues = []
                    native = self._read_snapshot(stem, key, None, index, issues, severity=severity)
                    if native is None:
                        raise ValueError(f"{label}第 {index} 处快照无效" + (f"（{issues[0]}）" if issues else ""))
                    location = _location(native)
                    if location in visited:
                        if places:
                            target.extend(places)
                            check.annular_count_capped |= category_key == ANNULAR_CATEGORY_KEY[0]
                            check.notes.append(f"{label}存在重复位置或结果视图未前进，已保留最小值与首处定位")
                            return
                        raise RuntimeError(f"{label}第 {index} 处与已读位置重复，结果视图未前进")
                    visited.add(location)
                    layer = selected.get(native.layer.casefold())
                    if not layer or native.value <= 0:
                        continue
                    if native.value > minimum + 1e-8:
                        break
                    minimum = min(minimum, native.value)
                    places.append(replace(native, layer=layer))
                    if stop_on_first:
                        break
                else:
                    if count > _MAX_MEASURES:
                        if not places:
                            raise RuntimeError(f"{label}前 {_MAX_MEASURES} 处均不在勾选层，读取未完成")
                        target.extend(places)
                        check.annular_count_capped |= category_key == ANNULAR_CATEGORY_KEY[0]
                        check.notes.append(f"{label}最小值超过 {_MAX_MEASURES} 处，已保留最小值与首处定位")
                        return
                if places:
                    target.extend(places)
                    return

    def _read_annular(self, check, stamp, catalog):
        self._read_category_minima(check, stamp, catalog, ANNULAR_CATEGORY_KEY[0], "孔环", check.annular, "ann")

    def _read_pth2c(self, check, stamp, catalog):
        self._read_category_minima(check, stamp, catalog, PTH2C_CATEGORY_KEY[0],
                                   "PTH to Copper", check.pth2c, "pth2c", stop_on_first=True)

    def _cleanup(self, job: str, step: str, stamp: str, execution: _ChecklistRun,
                 keep_results: bool = False) -> List[str]:
        """收起检查表与结果窗口，清理本轮新增的临时层和探针文件。"""
        client = self._client
        self._cleanup_probe_files(stamp)
        if execution.started:
            self._close_checklist_results("hide" if keep_results else "close")
        elif execution.opened:
            self._try_com("chklist_close", mode="hide", chklist=CHECKLIST)
        if not execution.created:
            return []
        try:
            after = client.list_layers(job)
            created = [layer.name for layer in after if layer in execution.created]
            if not created:
                return []
            require_active(client, job, step)
            return client.delete_layers_quietly(created, known_existing=(layer.name for layer in after))
        except (RuntimeError, ValueError, OSError) as exc:
            return [f"未能确认检查临时层的清理状态：{exc}"]
