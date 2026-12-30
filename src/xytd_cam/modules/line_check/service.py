"""由最终铜面计算线宽和线距，并核对 Genesis 五类原生测量。"""

from __future__ import annotations

import logging
import math
import re
import shutil
from dataclasses import replace
from pathlib import Path
from typing import List, NamedTuple, Optional, Tuple
from uuid import uuid4

from xytd_cam.core.chklist_utils import (
    DEFAULT_PROBE_DIR as _DEFAULT_PROBE_DIR, category_rows as _category_rows,
    genesis_roots as _core_genesis_roots, parse_category_catalog, resolve_probe_dir,
)
from xytd_cam.core.genesis_client import StepService
from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_ORIG, resolve_step_by_role
from xytd_cam.modules.origin.common import live_editor, require_active, temporary_name
from xytd_cam.contracts import (
    LineCheckContext, LineCheckLocateRequest, LineCheckLocateResult,
    LineCheckPlace, LineCheckRequest, LineCheckResult,
)

from .actions import (
    _LineCheckActions,
    ANNULAR_CATEGORY_KEY, build_params, CHECKLIST, ERF, _feature_records, _histogram, line_layers,
    _location, logger, _MAX_MEASURES, _measurement_mm, PTH2C_CATEGORY_KEY, result_categories,
    SPACING_CATEGORY_KEYS, spacing_locate_half_span, symbol_size_mil, WIDTH_CATEGORY_KEY,
    width_locate_half_span,
)


__all__ = [
    "LineCheckService", "CHECKLIST", "ERF", "ANNULAR_CATEGORY_KEY", "PTH2C_CATEGORY_KEY",
    "SPACING_CATEGORY_KEYS", "WIDTH_CATEGORY_KEY", "build_params", "parse_category_catalog",
    "result_categories", "line_layers", "symbol_size_mil", "replace", "PROBE_DIR", "genesis_roots",
    "RULER_KIND", "GENESIS_TEXT_UNIT_MM", "RulerSegment", "RulerLabel", "RulerPlan",
    "is_ruler_layer", "format_ruler_text", "ruler_endpoints", "plan_ruler", "draw_ruler", "clear_ruler_layer",
]

_ruler_logger = logging.getLogger(__name__)

RULER_KIND = "lr"
_RULER_NAME = re.compile(r"^xytd_lr_[a-f0-9]{8}$", re.IGNORECASE)
# Genesis add_text 的 w_factor 以 12 mil (0.3048 mm) 为 1.0 单位，而非字高比例。
GENESIS_TEXT_UNIT_MM = 0.3048


class RulerSegment(NamedTuple):
    xs: float
    ys: float
    xe: float
    ye: float
    symbol: str


class RulerLabel(NamedTuple):
    text: str
    x: float
    y: float
    x_size: float
    y_size: float
    w_factor: float
    angle: int = 0


class RulerPlan(NamedTuple):
    segments: Tuple[RulerSegment, ...]
    label: RulerLabel
    span_mm: float


def is_ruler_layer(name: str) -> bool:
    """仅认本模块生成的 xytd_lr_<8位十六进制> 临时标尺层，绝不触碰用户图层。"""
    return bool(_RULER_NAME.fullmatch((name or "").strip()))


def format_ruler_text(size_mm: float) -> str:
    """将毫米测量值格式化为易读标尺文本（保留 3~4 位有效小数）。"""
    text = f"{size_mm:.4f}".rstrip("0")
    whole, _, frac = text.partition(".")
    return f"{whole}.{frac.ljust(3, '0')}mm"


def ruler_endpoints(place: LineCheckPlace) -> Optional[Tuple[float, float, float, float]]:
    """提取有效的标尺起止毫米坐标；无效或重合时返回 None。"""
    if not place.has_ruler:
        return None
    try:
        x1, y1, x2, y2 = float(place.x1), float(place.y1), float(place.x2), float(place.y2)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return None
    if math.hypot(x2 - x1, y2 - y1) <= 1e-7:
        return None
    return x1, y1, x2, y2


def plan_ruler(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    size_mm: float = 0.0,
    span_mm: float = 0.0,
) -> Optional[RulerPlan]:
    """根据铜边精确起止点生成双端卡尺、自适应箭头与数值文字（单位 mm）。"""
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return None
    dx, dy = x2 - x1, y2 - y1
    dist = math.hypot(dx, dy)
    if dist <= 1e-7:
        return None

    ux, uy = dx / dist, dy / dist
    nx, ny = -uy, ux
    # 让文字法向偏移优先朝上方，便于正向阅读。
    if ny < -1e-9 or (abs(ny) <= 1e-9 and nx < 0):
        nx, ny = -nx, -ny

    measured = size_mm if math.isfinite(size_mm) and size_mm > 0 else dist
    safe_span = span_mm if math.isfinite(span_mm) and span_mm > 0 else 0.0
    view_half = min(max(dist * 7.0, safe_span * 0.65, 0.5), 8.0)

    # mm 模式下 Genesis r<N> 符号单位为微米；线径取待测距离约 4%，清晰不遮铜边。
    line_um = max(2, min(15, round(min(dist, view_half * 0.1) * 1000.0 * 0.04)))
    symbol = f"r{line_um}"

    cap = max(dist * 0.35, min(view_half * 0.08, 0.14))
    arrow_len = max(min(dist * 0.28, 0.12), min(view_half * 0.045, 0.055))
    arrow_wing = arrow_len * 0.45

    segments: List[RulerSegment] = [
        # 主测距连线
        RulerSegment(x1, y1, x2, y2, symbol),
        # 两端垂直卡尺端帽（精准落在 P1 / P2 铜边上）
        RulerSegment(x1 - nx * cap, y1 - ny * cap, x1 + nx * cap, y1 + ny * cap, symbol),
        RulerSegment(x2 - nx * cap, y2 - ny * cap, x2 + nx * cap, y2 + ny * cap, symbol),
    ]

    if dist >= arrow_len * 2.6:
        # 空间足够：端内双箭头 <——>
        for px, py, sx, sy in ((x1, y1, ux, uy), (x2, y2, -ux, -uy)):
            bx, by = px + sx * arrow_len, py + sy * arrow_len
            segments.append(RulerSegment(px, py, bx + nx * arrow_wing, by + ny * arrow_wing, symbol))
            segments.append(RulerSegment(px, py, bx - nx * arrow_wing, by - ny * arrow_wing, symbol))
    else:
        # 极窄间距/细线宽：外侧对向箭头 →| |← + 短外延引线，避免在窄缝内重叠
        lead = arrow_len * 1.45
        for px, py, ox, oy in ((x1, y1, -ux, -uy), (x2, y2, ux, uy)):
            segments.append(RulerSegment(px, py, px + ox * lead, py + oy * lead, symbol))
            bx, by = px + ox * arrow_len, py + oy * arrow_len
            segments.append(RulerSegment(px, py, bx + nx * arrow_wing, by + ny * arrow_wing, symbol))
            segments.append(RulerSegment(px, py, bx - nx * arrow_wing, by - ny * arrow_wing, symbol))

    text = format_ruler_text(measured)
    text_h = max(0.035, min(0.32, view_half * 0.075))
    x_size = text_h * 0.72
    stroke_mm = max(line_um / 1000.0, min(x_size * 0.16, text_h * 0.10))
    w_factor = max(0.004, stroke_mm / GENESIS_TEXT_UNIT_MM)
    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    label_offset = cap + text_h * 0.75
    label_x = mx + nx * label_offset - len(text) * x_size * 0.45
    label_y = my + ny * label_offset
    label = RulerLabel(text, label_x, label_y, x_size, text_h, w_factor, angle=0)
    return RulerPlan(tuple(segments), label, view_half)


def _coord(value: float) -> str:
    return f"{value:.6f}"


def draw_ruler(
    client,
    job: str,
    step: str,
    target_layer: str,
    plan: RulerPlan,
    existing_layer: str = "",
) -> str:
    """在当前 Step 的临时 misc 层绘制标尺并叠加在目标线路层之上（绝不修改目标层）。"""
    require_active(client, job, step)
    com = client.checked_com
    matrix = client.list_layers(job)
    layer = ""
    if is_ruler_layer(existing_layer):
        matched = next(
            (item for item in matrix if item.name.casefold() == existing_layer.casefold()),
            None,
        )
        if matched is not None and (matched.context or "").lower() == "misc":
            layer = matched.name

    reused = bool(layer)
    if not layer:
        layer = temporary_name(client, job, RULER_KIND)
        com("create_layer", ins_layer="", layer=layer, context="misc", polarity="positive", type="signal")

    try:
        com("clear_layers")
        with client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=False, restore_state=False,
        ):
            if reused:
                com("sel_clear_feat")
                com("sel_reverse")
                if int(com("get_select_count")) > 0:
                    com("sel_delete")
            com("cur_atr_reset")
            for seg in plan.segments:
                com(
                    "add_line",
                    attributes="no",
                    xs=_coord(seg.xs),
                    ys=_coord(seg.ys),
                    xe=_coord(seg.xe),
                    ye=_coord(seg.ye),
                    symbol=seg.symbol,
                    polarity="positive",
                )
            lbl = plan.label
            try:
                com(
                    "add_text",
                    attributes="no",
                    type="string",
                    x=_coord(lbl.x),
                    y=_coord(lbl.y),
                    text=lbl.text,
                    x_size=_coord(lbl.x_size),
                    y_size=_coord(lbl.y_size),
                    w_factor=_coord(lbl.w_factor),
                    polarity="positive",
                    angle=lbl.angle,
                    mirror="no",
                    fontname="simple",
                    ver=1,
                )
            except (OSError, RuntimeError, ValueError):
                _ruler_logger.debug("绘制标尺数值文字失败，已保留纯卡尺线条", exc_info=True)
    finally:
        com("clear_layers")
        com("display_layer", name=target_layer, display="yes", number="1")
        com("display_layer", name=layer, display="yes", number="2")
        com("work_layer", name=target_layer)
    return layer


def clear_ruler_layer(client, job: str, step: str, ruler_layer: str) -> List[str]:
    """安全删除本模块创建的 misc 临时标尺层；非标尺层或切页时直接跳过。"""
    if not is_ruler_layer(ruler_layer):
        return []
    require_active(client, job, step)
    matrix = client.list_layers(job)
    matched = next(
        (item for item in matrix if item.name.casefold() == ruler_layer.casefold()),
        None,
    )
    if matched is None or (matched.context or "").lower() != "misc":
        return []
    return client.delete_layers_quietly((matched.name,), known_existing=(item.name for item in matrix))


PROBE_DIR = _DEFAULT_PROBE_DIR


def genesis_roots() -> Tuple[Path, ...]:
    """猜 Genesis 的**数据根**（`fw/jobs` 所在目录）。"""
    return _core_genesis_roots()


def _resolve_probe_dir() -> Path:
    return resolve_probe_dir(PROBE_DIR, default_dir=_DEFAULT_PROBE_DIR, roots=genesis_roots())


class LineCheckService(_LineCheckActions, StepService):
    def __init__(self, client, job=None, step=None, *, origin=False):
        super().__init__(client, job, step)
        self._role = ROLE_ORIG if origin else ROLE_EDIT
        self._ruler_layer: str = ""

    # ---------- 读取 ----------

    def load_context(self, step: Optional[str] = None, *,
                     preferred_step: Optional[str] = None) -> LineCheckContext:
        job = step_hint = ""
        try:
            if self._job or self._step:
                job, active_step = self._client.resolve_context(self._job, self._step)
            else:
                job, active_step = live_editor(self._client)
            requested = (step or "").strip()
            target, steps = self._client.resolve_step_context(
                job, active_step, preferred=requested, strict=True,
            )
            if requested and target.casefold() != requested.casefold():
                return LineCheckContext(job, requested, steps,
                                       error_message=f"工单 {job} 中不存在 Step {requested}。")
            if not requested:
                preferred = preferred_step.strip() if isinstance(preferred_step, str) else ""
                matched = next((s for s in steps if s.casefold() == preferred.casefold()), "") if preferred else ""
                target = matched or resolve_step_by_role(steps, self._role) or ""
            step_hint = target
            layers = line_layers(self._client.list_layers(job))
            if not target:
                return LineCheckContext(job, "", steps, layers, "未识别到对应的 Step，请手动选择。")
            if not layers:
                return LineCheckContext(job, target, steps, layers, error_message="当前料号没有可检查的线路层。")
            try:
                empty_layers = tuple(layer for layer in layers if self._empty_layer(job, target, layer))
            except Exception:
                logger.debug("无法实时探测空层", exc_info=True)
                empty_layers = ()
            return LineCheckContext(job, target, steps, layers, empty_layers=empty_layers)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取线宽线距检查上下文失败")
            return LineCheckContext(job, step_hint, error_message=str(exc))

    @staticmethod
    def _spacing_limit(value: Optional[float]) -> Optional[float]:
        if value is None:
            return None
        limit = float(value)
        if isinstance(value, bool) or not math.isfinite(limit) or not 0 < limit <= 10:
            raise ValueError
        return limit

    def run(self, request: LineCheckRequest) -> LineCheckResult:
        """在请求指定的 Step 读取图元并执行检查表。"""
        from .analysis import timed

        stats = {"ok": False}
        try:
            with timed(stats, "total"):
                result = self._run(request, stats)
            stats.update(ok=result.ok, states=result.states, findings=len(result.findings),
                         min_width=result.min_width, min_spacing=result.min_spacing)
            return result
        finally:
            logger.info("线宽线距检查统计 %s", stats)

    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult:
        """绑定结果所属 Step，隔离目标线路层并高亮测量位置。"""
        place = request.place
        label = {
            "spacing": "最小线距", "width": "最小线宽",
            "annular": "最小孔环尺寸", "pth2c": "PTH to Copper",
        }.get(request.kind, "")
        if not label:
            return LineCheckLocateResult(False, f"未知的查看类型：{request.kind}")
        if not place.ready:
            return LineCheckLocateResult(False, f"没有可用的{label}位置，请重新跑一次检查。")
        try:
            x, y = float(place.x), float(place.y)
        except (TypeError, ValueError):
            return LineCheckLocateResult(False, f"{label}位置坐标无效，请重新跑一次检查。")
        if not (math.isfinite(x) and math.isfinite(y)):
            return LineCheckLocateResult(False, f"{label}位置坐标无效，请重新跑一次检查。")

        job, step = self._target_context((request.job or place.job).strip(), (request.step or place.step).strip())
        if not job or not step:
            return LineCheckLocateResult(False, "无法确定定位所需的工单与 Step，请重新跑一次检查。")
        size_mm = _measurement_mm(place.size_mm)
        span_mm = _measurement_mm(place.span_mm)
        endpoints = ruler_endpoints(place)
        ruler_plan = plan_ruler(*endpoints, size_mm, span_mm) if endpoints else None
        existing_ruler = (request.ruler_layer or self._ruler_layer).strip()
        ruler_layer = ""
        unit_errors: List[str] = []
        client = self._client
        com = client.checked_com
        try:
            client.open_step(job, step)
            with client.working_units("mm", unit_errors):
                com("affected_layer", mode="all", affected="no")
                com("clear_layers")
                com("display_layer", name=place.layer, display="yes", number="1")
                com("work_layer", name=place.layer)
                with self._vof_scope():
                    self._clear_markers()

                if ruler_plan is not None:
                    ruler_layer = draw_ruler(client, job, step, place.layer, ruler_plan, existing_ruler)
                    self._ruler_layer = ruler_layer
                    span = ruler_plan.span_mm
                    ruler_note = f"绘制虚拟标尺（{ruler_plan.label.text}，临时层 {ruler_layer}）"
                    if request.kind != "width" and place.index > 0:
                        native_note = self._mark_spacing(request, x, y, size_mm, label)
                        com("display_layer", name=place.layer, display="yes", number="1")
                        com("display_layer", name=ruler_layer, display="yes", number="2")
                        com("work_layer", name=place.layer)
                        marker = f"{native_note}并{ruler_note}" if "原生箭标" in native_note else ruler_note
                    else:
                        with self._vof_scope():
                            self._close_checklist_results("hide")
                        marker = ruler_note
                else:
                    if existing_ruler:
                        try:
                            clear_ruler_layer(client, job, step, existing_ruler)
                        except Exception:
                            logger.debug("清理旧虚拟标尺层未完成：%s", existing_ruler, exc_info=True)
                        self._ruler_layer = ""
                    if request.kind == "width":
                        span = width_locate_half_span(size_mm, span_mm)
                        marker = self._mark_width(place, x, y, size_mm)
                    else:
                        span = max(spacing_locate_half_span(size_mm), span_mm * 0.65)
                        marker = self._mark_spacing(request, x, y, size_mm, label)
                com("zoom_area", x1=f"{x - span:.4f}", y1=f"{y - span:.4f}",
                    x2=f"{x + span:.4f}", y2=f"{y + span:.4f}")
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("在 Genesis 线路层显示位置失败")
            return LineCheckLocateResult(False, f"Genesis 定位失败：{exc}", ruler_layer=self._ruler_layer)
        view = f"{span * 2:.1f}"
        message = f"已在 {step} / {place.layer} {marker}并缩放到 {view} × {view} mm 视野"
        if unit_errors:
            message += "；" + "；".join(unit_errors)
        return LineCheckLocateResult(True, message, ruler_layer=ruler_layer)

    def clear_ruler(self, job: str = "", step: str = "", ruler_layer: str = "") -> LineCheckLocateResult:
        """手动清除本次定位绘制的临时虚拟标尺层。"""
        target = (ruler_layer or self._ruler_layer).strip()
        if not target:
            return LineCheckLocateResult(True, "当前没有待清除的虚拟标尺。")
        job, step = self._target_context(job.strip(), step.strip())
        if not job or not step:
            return LineCheckLocateResult(False, "无法确定工单与 Step，未清除虚拟标尺。", ruler_layer=target)
        try:
            errors = clear_ruler_layer(self._client, job, step, target)
            with self._vof_scope():
                self._clear_markers()
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("清除虚拟标尺层失败", exc_info=True)
            return LineCheckLocateResult(False, f"清除虚拟标尺失败：{exc}", ruler_layer=target)
        if errors:
            return LineCheckLocateResult(False, "；".join(errors), ruler_layer=target)
        if self._ruler_layer.casefold() == target.casefold():
            self._ruler_layer = ""
        return LineCheckLocateResult(True, f"已清除虚拟标尺层 {target}")

    def close_results(self, job: str = "", step: str = "", *, clear_markers: bool = True,
                      ruler_layer: str = "") -> None:
        try:
            job, step = job.strip(), step.strip()
            if job or step:
                # 关窗任务异步到达，不能把操作员切到旧工单，或清除新编辑页的选择。
                require_active(self._client, job, step)
                self._client.open_step(job, step)
                require_active(self._client, job, step)
            target_ruler = (ruler_layer or self._ruler_layer).strip()
            if target_ruler and job and step:
                clear_ruler_layer(self._client, job, step, target_ruler)
                if self._ruler_layer.casefold() == target_ruler.casefold():
                    self._ruler_layer = ""
            with self._vof_scope():
                self._close_checklist_results("close")
                if clear_markers:
                    if job and step:
                        require_active(self._client, job, step)
                    self._clear_markers()
        except Exception:
            logger.warning("卸载线宽线距结果失败", exc_info=True)

    def _verify_spacing_marker(self, place: LineCheckPlace, key: str, screen: str,
                               x: float, y: float, size_mm: float, limit: Optional[float] = None) -> bool:
        """按当前箭标重新导出快照。快照没有序号，核对该序号应对应的测量位置和尺寸。"""
        stamp = uuid4().hex
        try:
            offset = 0
            spacing_keys = dict(SPACING_CATEGORY_KEYS)
            extra = key in (ANNULAR_CATEGORY_KEY[0], PTH2C_CATEGORY_KEY[0])
            for name, category, bands in _category_rows(self._category_catalog(stamp)):
                if name == key:
                    if extra:
                        screen = category
                    break
                if key in spacing_keys and name in spacing_keys:
                    offset += sum(bands)
            else:
                return False
            if place.index > sum(bands):
                return False
            directory = _resolve_probe_dir()

            def read(attempt):
                stem = directory / f"xytd_snap_{stamp}_locate_{attempt}"
                if not self._try_com("chklist_res_snapshot", chklist=CHECKLIST, nact="1",
                                     mode="txt", note="xytd", dir_path=stem.as_posix()):
                    return None
                return self._read_snapshot(stem, key, None, place.index, severity=severity)

            def matches(native):
                from .geometry import TOL

                # Inspection.result 保留原生坐标至 7 位小数，尺寸则来自几何核验。
                return (native.layer.casefold() == place.layer.casefold()
                        and round(native.x, 7) == round(x, 7) and round(native.y, 7) == round(y, 7)
                        and abs(native.value - size_mm) <= 3 * TOL
                        and (extra or limit is None or (native.value < limit) == (size_mm < limit)))

            # 红档仅有未勾选层时，孔环与孔到铜位置记录的是全档内的实际序号。
            first = self._severity_for(bands, place.index)
            levels = ("3", "0") if extra and first == "3" and bands[0] < sum(bands) else (first,)
            for attempt, severity in enumerate(levels):
                tag = "all_" if attempt else ""
                if not (self._set_severity(severity)
                        and self._try_com("chklist_res_sel_category", chklist=CHECKLIST, nact="1", category=screen)
                        and self._try_com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind=str(place.index))):
                    return False
                direct = read("all" if attempt else 0)
                if direct is None:
                    return False
                if matches(direct):
                    return True
                if not 1 < place.index <= _MAX_MEASURES:
                    continue
                # 单一红档长列表的 Index 有时包含前面分类的测量数。只试一次短偏移，
                # 必须由目标快照独立证实。读取检查结果时没有目标坐标，不能这样跳读。
                if bands[0] == sum(bands) and 0 < offset < place.index:
                    if not self._try_com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1",
                                         ind=str(place.index + offset)):
                        return False
                    candidate = read(f"{tag}offset")
                    if candidate is None:
                        return False
                    if matches(candidate):
                        return True
                # Index 可能在筛选后保留偏移。按可见顺序重放，最终仍须独立核对快照。
                if not self._try_com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind="1"):
                    return False
                mixed = severity == "0" and bands[0] > 0
                visited = set()
                for rank in range(1, place.index + 1):
                    if rank > 1 and not self._try_com("chklist_next_meas"):
                        return False
                    native = read(f"{tag}{rank}")
                    if native is None or _location(native) in visited:
                        return False
                    visited.add(_location(native))
                    # 全档的非红项可能排在已读红档前。其他情况下须依次读到目标项。
                    if matches(native):
                        if mixed or rank == place.index:
                            return True
                        break
            return False
        except (OSError, RuntimeError, ValueError):
            logger.debug("校验 Genesis 原生箭标失败", exc_info=True)
            return False
        finally:
            self._cleanup_probe_files(stamp)

    def _read_band(self, check, stamp, key, screen, selected, severity, count, known_red,
                   limit: Optional[float] = None):
        """读一个筛选档。返回 True 仅表示该档全部读完且仍需后续档。"""
        stats = check.stats
        directory = _resolve_probe_dir()
        prefix = []
        visited = {}
        rank = 0
        stepping = False
        index = len(known_red or ()) + 1
        while rank < count and index <= min(_MAX_MEASURES, count):
            rank += 1
            stem = directory / f"xytd_snap_{stamp}_{stats['snapshots'] + 1}"
            status = self._capture_measure(stats, stem, rank, stepping)
            if status != "0":
                check.errors.append(f"{screen} 第 {index} 处无法读取（{status}）")
                return False
            issues = []
            native = self._read_snapshot(stem, key, selected, index, issues, severity=severity,
                                         known_red=known_red)
            if native is not None:
                location = _location(native)
                if rank <= len(prefix):
                    if location == prefix[rank - 1]:
                        continue
                    issues.append("逐条重放时已读位置发生变化")
                elif location in visited:
                    if not stepping:
                        # 有些筛选结果的 Index 并非从 1 开始，goto(1)、goto(2) 会落到同一条。
                        # 回首条并核对已读前缀，防止从重复点直接前进而跳过真正重复的测量。
                        stepping = True
                        rank = 0
                        continue
                    issues.append(f"与第 {visited[location]} 处的图层、位置和尺寸重复")
            if issues:
                stats.setdefault("snapshot_errors", {})[key] = (index, issues[0])
                check.errors.append(f"{screen} 第 {index} 处快照重复或无效（{issues[0]}）")
                return False
            prefix.append(location)
            visited[location] = known_red.get(location, index) if known_red else index
            if known_red and location in known_red:
                continue
            check.dfm.append(native)
            if limit is None or native.value >= limit:
                return False
            index += 1
        return True

    def _probe_dir(self) -> Path:
        return _resolve_probe_dir()

    def _category_catalog(self, stamp: str) -> str:
        """用 `chklist_report_cat` 导出分类清单文本；失败返回空串。"""
        path = _resolve_probe_dir() / f"xytd_cat_{stamp}.txt"
        try:
            status, _ = self._client.com("chklist_report_cat", chklist=CHECKLIST, out_file=path.as_posix())
            if status != "0":
                return ""
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except (OSError, RuntimeError, ValueError):
            logger.debug("读取分类清单失败 %s", path, exc_info=True)
            return ""
        return text

    def _empty_layer(self, job, step, layer):
        try:
            return not _histogram(self._client, f"{job}/{step}/{layer}", count_only=True).total_features
        except (KeyError, TypeError, ValueError, RuntimeError, OSError):
            return not any(_feature_records(self._query_layer_features(job, step, layer)))

    def _query_layer_features(self, job: str, step: str, layer: str) -> str:
        return self._client.do_info_text(f"-t layer -e {job}/{step}/{layer} -d FEATURES", units="inch")

    @staticmethod
    def _cleanup_probe_files(stamp: Optional[str] = None) -> None:
        """按运行标识清理探针文件，省略标识时清理目录中的全部 xytd_*。"""
        try:
            directory = _resolve_probe_dir()
            if stamp is None:
                entries = list(directory.glob("xytd_*"))
            else:
                entries = [directory / f"xytd_cat_{stamp}.txt", directory / f"xytd_cat_{stamp}_expanded.txt"]
                entries.extend(directory.glob(f"xytd_snap_{stamp}_*"))
        except OSError:
            return
        for entry in entries:
            try:
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
            except OSError:
                logger.warning("清理临时文件失败：%s", entry, exc_info=True)
