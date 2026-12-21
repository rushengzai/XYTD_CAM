"""由最终铜面计算线宽和线距，并核对 Genesis 五类原生测量。"""

from __future__ import annotations

import logging
from functools import lru_cache
import math
import os
import re
import shutil
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple
from uuid import uuid4

from xytd_cam.core.genesis_client import GenesisClient, StepService
from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_ORIG, resolve_step_by_role
from xytd_cam.modules.origin_common import copper_layers, live_editor, require_active
from .line_analysis import Inspection, LIMIT, timed
from .line_geometry import Finding, TOL
from xytd_cam.ui.contracts import (
    LayerMeta, LineCheckContext, LineCheckLocateRequest, LineCheckLocateResult,
    LineCheckPlace, LineCheckRequest, LineCheckResult,
)

logger = logging.getLogger(__name__)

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
# `self_spacing` 不参与五类异网快照核对。同网间距另由几何测量，仍按 LIMIT 判定超限。
SPACING_CATEGORY_KEYS: Tuple[Tuple[str, str], ...] = (
    ("p2p", "Pad to pad"),
    ("p2c", "Pad to circuit"),
    ("c2c", "Circuit to circuit"),
    ("l2l", "Line to Line"),
    ("c2l", "Circuit to Line"),
)
WIDTH_CATEGORY_KEY: Tuple[str, str] = ("conductor_width", "Conductor width")
_MAX_MEASURES = 128
# 结果快照/分类清单的落盘目录（Genesis 现场可写目录）
_DEFAULT_PROBE_DIR = Path("C:/genesis/share/tmp")
PROBE_DIR = _DEFAULT_PROBE_DIR
RAW_TEXT_LIMIT = 2000

INCH_TO_MM = 25.4
MIL_TO_MM = 0.0254
# features 图元行里「符号索引」所在的列（0 基）
_SYMBOL_FIELD = {"L": 5, "A": 7}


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


_CATEGORY_LINE = re.compile(r"^\.category\s+['\"]([^'\"]*)['\"]\s+['\"]([^'\"]*)['\"]\s+(.+)$", re.I)
_SIZE_FIELD = re.compile(r"([-+]?\d+(?:\.\d+)?)")


def _location(item):
    return item.layer, item.x, item.y, item.value


def _category_rows(text: str) -> Iterator[Tuple[str, str, Tuple[int, ...]]]:
    for raw_line in (text or "").splitlines():
        match = _CATEGORY_LINE.match(raw_line.strip())
        if not match:
            continue
        key = match.group(1).strip()
        screen = match.group(2).strip()
        if not key or not screen:
            continue
        fields = match.group(3).split()
        if fields and all(value.isascii() and value.isdecimal() for value in fields):
            yield key, screen, tuple(map(int, fields))


def parse_category_catalog(text: str) -> List[Tuple[str, str, int]]:
    """汇总各档计数。损坏的分类行按缺失处理，不得将其当成零处。"""
    return [(key, screen, sum(counts)) for key, screen, counts in _category_rows(text)]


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


def size_from_snapshot(text: str) -> Tuple[str, str]:
    """快照按空格分列，分类在第 4 列，第 8 列尺寸通常为微米，小于 1 时按毫米处理。"""
    lines = (text or "").strip().splitlines()
    if not lines:
        return "", ""
    fields = lines[0].split()
    if len(fields) < 8:
        return "", ""
    match = _SIZE_FIELD.search(fields[7])
    if not match:
        return fields[3], ""
    value = float(match.group(1))
    millimetres = value if value < 1.0 else value / 1000.0
    return fields[3], f"{millimetres:.3f}"


def place_from_snapshot(text: str, category: str = "", index: int = 1) -> LineCheckPlace:
    """从快照首行取位置（层 + mm 坐标），供「查看栏」显示与定位。"""
    lines = (text or "").strip().splitlines()
    if not lines:
        return LineCheckPlace()
    fields = lines[0].split()
    if len(fields) < 8:
        return LineCheckPlace()
    try:
        x, y = float(fields[5]), float(fields[6])
    except (TypeError, ValueError):
        return LineCheckPlace()
    return LineCheckPlace(
        category=category or fields[3], layer=fields[4],
        x=f"{x:.4f}", y=f"{y:.4f}", index=index,
    )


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


def _scan_disk(text, *, locate=False):
    """按符号索引计数并保存首个有效位置，符号表允许出现在图元之后。"""
    symbols, used, lines, positions = {}, {}, {}, {}
    total = traces = 0
    for raw in (text or "").splitlines():
        fields = raw.split()
        if not fields:
            continue
        token = fields[0]
        if token.startswith("$"):
            if len(fields) > 1 and token[1:].isdigit():
                symbols[int(token[1:])] = raw.split(None, 1)[1].strip()
            continue
        kind = token.upper()
        if locate:
            record = _record_kind(fields)
            total += record is not None
            traces += record == "L"
        # ODB++ 的末列是 D 码，符号列由线段、圆弧各自的坐标数决定。
        column = _SYMBOL_FIELD.get(kind[0])
        if column is None or len(fields) <= column:
            continue
        key = fields[column].lstrip("-")
        if not key.isdigit():
            continue
        index = int(key)
        used[index] = used.get(index, 0) + 1
        if kind[0] == "L":
            lines[index] = lines.get(index, 0) + 1
        if locate and index not in positions and kind == "L":
            point = _feature_position(kind, fields[1:column])
            if point[0]:
                positions[index] = point
    if not locate:
        return symbols, used, lines
    minimum = _disk_minimum(symbols, used, lines)
    point = next((p for i, p in positions.items() if symbols.get(i) == minimum[1]), ("", "", ""))
    return _LayerFeatures(total, traces, *minimum, *point)


def parse_features(text: str) -> Tuple[Dict[int, str], Dict[int, int], Dict[int, int]]:
    return _scan_disk(text)


def min_width_from_features(text: str) -> Tuple[str, str, int]:
    return _disk_minimum(*parse_features(text))


def _disk_minimum(symbols, used, lines):
    candidates = ((size, symbols[i], count) for i, count in lines.items()
                  if (size := symbol_size_mil(symbols.get(i, ""))) is not None)
    best = min(candidates, key=lambda row: row[0], default=None)
    return (mil_to_mm_text(best[0]), best[1], best[2]) if best else ("", "", 0)


def _feature_position(kind: str, coordinates: Sequence[str]) -> Tuple[str, str, str]:
    """线段定位到中点，圆弧定位到起点，统一换算为 mm。"""
    has_end = len(coordinates) >= 4
    span = 0.0
    try:
        xs, ys = map(float, coordinates[:2])
        if has_end:
            xe, ye = map(float, coordinates[2:4])
            span = math.hypot(xe - xs, ye - ys)
            if kind == "L":
                xs, ys = (xs + xe) / 2, (ys + ye) / 2
            elif len(coordinates) >= 6:
                xc, yc = map(float, coordinates[4:6])
                diameter = 2 * math.hypot(xc - xs, yc - ys)
                if not math.isfinite(diameter):
                    return "", "", ""
                span = max(span, diameter)
    except ValueError:
        return "", "", ""
    values_mm = (xs * INCH_TO_MM, ys * INCH_TO_MM, span * INCH_TO_MM)
    if not all(map(math.isfinite, values_mm)):
        return "", "", ""
    x_mm, y_mm, span_mm = values_mm
    return f"{x_mm:.4f}", f"{y_mm:.4f}", f"{span_mm:.4f}" if has_end else ""


def min_width_place(text: str) -> Tuple[str, str, int, str, str, str]:
    return _scan_disk(text, locate=True)[2:]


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


def _trace_symbol(kind, fields):
    # 短记录省略线段终点或圆弧圆心。
    if kind == "L":
        column = _SYMBOL_FIELD[kind]
        for index in (column, column - 2):
            if len(fields) > index and (size := symbol_size_mil(fields[index])) is not None:
                return index, fields[index], size
    return 0, "", None


def _locate_histogram_minimum(text: str, summary: _LayerFeatures) -> _LayerFeatures:
    """直方图已完成计数，只需第一处可定位的同符号走线。"""
    for kind, fields in _feature_records(text):
        column, symbol, _ = _trace_symbol(kind, fields)
        if symbol != summary.min_symbol:
            continue
        x, y, span = _feature_position(kind, fields[1:column])
        if x and y:
            return summary._replace(x_mm=x, y_mm=y, span_mm=span)
    return _parse_live_features(text)


def _parse_live_features(text: str) -> _LayerFeatures:
    total = traces = lines = 0
    best_size: Optional[float] = None
    best_symbol = x_mm = y_mm = span_mm = ""
    for kind, fields in _feature_records(text):
        total += 1
        if kind != "L":
            continue
        traces += 1
        symbol_at, symbol, size = _trace_symbol(kind, fields)
        if size is None:
            continue
        if best_size is None or size < best_size:
            best_size, best_symbol = size, symbol
            lines = 0
            x_mm = y_mm = span_mm = ""
        if symbol == best_symbol:
            if not x_mm:
                x_mm, y_mm, span_mm = _feature_position(kind, fields[1:symbol_at])
            lines += 1
    width = mil_to_mm_text(best_size) if best_size is not None else ""
    return _LayerFeatures(total, traces, width, best_symbol, lines, x_mm, y_mm, span_mm)


def genesis_roots() -> Tuple[Path, ...]:
    """猜 Genesis 的**数据根**（`fw/jobs` 所在目录）。

    现场 `GENESIS_EDIR` 指的是程序目录（`C:/genesis/e105`），数据其实在上一级
    `C:/genesis`，直接用它会拼出 `e105/fw/jobs/...` 这种不存在的路径。
    """
    roots: List[Path] = []
    for value in (os.environ.get("GENESIS_DIR"), os.environ.get("GENESIS_EDIR")):
        text = (value or "").strip()
        if not text:
            continue
        base = Path(text)
        for candidate in (base, base.parent):
            if candidate not in roots:
                roots.append(candidate)
    for candidate in (Path("C:/genesis"), Path("D:/genesis"), Path("E:/genesis")):
        if candidate not in roots:
            roots.append(candidate)
    return tuple(roots)


def _resolve_probe_dir() -> Path:
    if PROBE_DIR != _DEFAULT_PROBE_DIR:
        return PROBE_DIR
    for root in genesis_roots():
        for candidate in (root / "share" / "tmp", root / "tmp"):
            if candidate.is_dir():
                return candidate
    return PROBE_DIR


def layer_features_path(job: str, step: str, layer: str) -> Optional[Path]:
    """优先读取同名层目录，否则取最新的带矩阵行号前缀的目录。"""
    for root in genesis_roots():
        layers_dir = root / "fw" / "jobs" / job.lower() / "steps" / step / "layers"
        if not layers_dir.is_dir():
            continue
        exact = layers_dir / layer / "features"
        if exact.is_file():
            return exact
        prefixed = [candidate / "features" for candidate in layers_dir.iterdir()
                    if candidate.is_dir()
                    and candidate.name.lower().endswith(f".{layer.lower()}")
                    and (candidate / "features").is_file()]
        if prefixed:
            return max(prefixed, key=lambda path: path.stat().st_mtime)
    return None


@dataclass
class _ChecklistRun:
    opened: bool = False
    started: bool = False
    created: Set[LayerMeta] = field(default_factory=set)


class LineCheckService(StepService):
    def __init__(self, client, job=None, step=None, *, origin=False):
        super().__init__(client, job, step)
        self._role = ROLE_ORIG if origin else ROLE_EDIT

    # ---------- 读取 ----------

    def load_context(self, step: Optional[str] = None) -> LineCheckContext:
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
                target = resolve_step_by_role(steps, self._role) or ""
            step_hint = target
            layers = line_layers(self._client.list_layers(job))
            if not target:
                return LineCheckContext(job, "", steps, layers, "未识别到对应的 Step，请手动选择。")
            if not layers:
                return LineCheckContext(
                    job, target, steps, layers,
                    error_message="当前料号没有可检查的线路层。",
                )
            try:
                empty_layers = tuple(
                    layer for layer in layers
                    if self._empty_layer(job, target, layer)
                )
            except Exception:
                logger.debug("无法实时探测空层", exc_info=True)
                empty_layers = ()
            return LineCheckContext(job, target, steps, layers, empty_layers=empty_layers)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取线宽线距检查上下文失败")
            return LineCheckContext(job, step_hint, error_message=str(exc))

    def _target_context(self, job: str, step: str) -> Tuple[str, str]:
        if job and step:
            return job, step
        try:
            active_job, active_step = self._client.get_active_context()
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法补齐工单与 Step", exc_info=True)
            return job, step
        return job or active_job.strip(), step or active_step.strip()

    def run(self, request: LineCheckRequest) -> LineCheckResult:
        """在请求指定的 Step 读取图元并执行检查表。"""
        stats = {"ok": False}
        try:
            with timed(stats, "total"):
                result = self._run(request, stats)
            stats.update(ok=result.ok, states=result.states, findings=len(result.findings),
                         min_width=result.min_width, min_spacing=result.min_spacing)
            return result
        finally:
            logger.info("线宽线距检查统计 %s", stats)

    def _run(self, request: LineCheckRequest, stats: dict) -> LineCheckResult:
        client = self._client
        job, step = self._target_context(request.job.strip(), request.step.strip())
        layers = tuple(name.strip() for name in request.layers if name and name.strip())
        if not job or not step:
            return LineCheckResult(False, step, message="请提供有效的工单与 Step。")
        if not layers:
            return LineCheckResult(False, step, message="请至少勾选一个要检查的线路层。")

        if any(re.search(r"[,;()=\s]", name) for name in layers):
            return LineCheckResult(False, step, message="图层名含检查表参数分隔符，无法安全检查。")
        stamp = uuid4().hex
        try:
            if request.check_job and live_editor(client)[0].casefold() != job.casefold():
                return LineCheckResult(False, step, message="当前料号已变化，请刷新后重新确认。")
            step_map = {name.lower(): name for name in client.list_steps(job)}
            actual_step = step_map.get(step.lower())
            if actual_step is None:
                return LineCheckResult(False, step, message=f"工单 {job} 中不存在 Step {step}。")
            step = actual_step
            matrix_layers = client.list_layers(job)
            all_layers = line_layers(matrix_layers)
            known = set(all_layers)
            unknown = [name for name in layers if name not in known]
            if unknown:
                return LineCheckResult(
                    False, step, message=f"Step {step} 中不存在可检查的线路层：{'、'.join(unknown)}。",
                )

            check = Inspection(job, step, layers)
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
                return LineCheckResult(True, step, layers, message=f"{step}：{banner}",
                                       notes=("已跳过 Genesis DFM 检查表",), empty_layers=layers,
                                       states=("检查不完整",), warning_banner=banner, warning_level="danger")
            client.open_step(job, step)
            vias = check.read(client, matrix_layers)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("读取线宽线距检查上下文失败")
            return LineCheckResult(False, step, layers=layers, message=f"线宽线距检查失败：{exc}")

        execution = _ChecklistRun()
        raw = threshold = ""
        try:
            raw, threshold = self._run_checklist(check, stamp, execution)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("Genesis 检查表执行失败")
            check.errors.append(f"Genesis 检查失败：{exc}")
        finally:
            stats["valid_snapshots"] = len(check.dfm)
            with timed(stats, "cleanup"):
                check.errors.extend(self._cleanup(job, step, stamp, execution, keep_results=bool(check.dfm)))
        check.calculate(vias)
        result = check.result(dict(SPACING_CATEGORY_KEYS), threshold, _clip(raw))
        if not result.findings and not check.boards.keys() & set(layers):
            return replace(result, ok=False)
        return result

    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult:
        """绑定结果所属 Step，隔离目标线路层并高亮测量位置。"""
        place = request.place
        label = {"spacing": "最小线距", "width": "最小线宽"}.get(request.kind, "")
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

                if request.kind == "width":
                    span = width_locate_half_span(size_mm, _measurement_mm(place.span_mm))
                    marker = self._mark_width(place, x, y, size_mm)
                else:
                    span = max(spacing_locate_half_span(size_mm), _measurement_mm(place.span_mm) * 0.65)
                    marker = self._mark_spacing(request, x, y, size_mm)
                com("zoom_area", x1=f"{x - span:.4f}", y1=f"{y - span:.4f}",
                    x2=f"{x + span:.4f}", y2=f"{y + span:.4f}")
        except (OSError, RuntimeError, ValueError) as exc:
            logger.exception("在 Genesis 线路层显示位置失败")
            return LineCheckLocateResult(False, f"Genesis 定位失败：{exc}")
        view = f"{span * 2:.1f}"
        message = f"已在 {step} / {place.layer} {marker}并缩放到 {view} × {view} mm 视野"
        if unit_errors:
            message += "；" + "；".join(unit_errors)
        return LineCheckLocateResult(True, message)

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
        if highlighted:
            return f"高亮最小线宽（{place.category}）"
        return "选中最小线宽图元" if selected else "定位到最小线宽位置"

    def _mark_spacing(self, request: LineCheckLocateRequest, x: float, y: float, size_mm: float) -> str:
        place = request.place
        com = self._client.checked_com
        with self._vof_scope():
            target = next(((k, s) for k, s in SPACING_CATEGORY_KEYS if place.category in (k, s)), None)
            # 旧请求的 index 默认为 1，也可传 0 表示沿用位置序号。其余冲突不尝试原生跳转。
            if (target and place.index > 0 and request.index in (0, 1, place.index) and size_mm > 0
                    and self._try_com("chklist_res_show", chklist=CHECKLIST, nact="1", x=0, y=0, w=0, h=0)):
                key, screen = target
                if self._verify_spacing_marker(place, key, screen, x, y, size_mm):
                    return "用 DFM 原生箭标高亮最小线距"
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
        return "选中最小线距附近图元作局部高亮" if selected else "定位到最小线距位置"

    def _verify_spacing_marker(self, place: LineCheckPlace, key: str, screen: str,
                               x: float, y: float, size_mm: float) -> bool:
        """按当前箭标重新导出快照。快照没有序号，核对该序号应对应的测量位置和尺寸。"""
        stamp = uuid4().hex
        try:
            offset = 0
            spacing_keys = dict(SPACING_CATEGORY_KEYS)
            for name, _, bands in _category_rows(self._category_catalog(stamp)):
                if name == key:
                    break
                if name in spacing_keys:
                    offset += sum(bands)
            else:
                return False
            if place.index > sum(bands):
                return False
            severity = self._severity_for(bands, place.index)
            if not (self._set_severity(severity)
                    and self._try_com("chklist_res_sel_category", chklist=CHECKLIST, nact="1", category=screen)
                    and self._try_com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind=str(place.index))):
                return False
            directory = _resolve_probe_dir()

            def read(attempt):
                stem = directory / f"xytd_snap_{stamp}_locate_{attempt}"
                if not self._try_com("chklist_res_snapshot", chklist=CHECKLIST, nact="1",
                                     mode="txt", note="xytd", dir_path=stem.as_posix()):
                    return None
                return self._read_snapshot(stem, key, None, place.index, severity=severity)

            def matches(native):
                # Inspection.result 保留原生坐标至 7 位小数，尺寸则来自几何核验。
                return (native.layer.casefold() == place.layer.casefold()
                        and round(native.x, 7) == round(x, 7) and round(native.y, 7) == round(y, 7)
                        and abs(native.value - size_mm) <= 3 * TOL and (native.value < LIMIT) == (size_mm < LIMIT))

            direct = read(0)
            if direct is None:
                return False
            if matches(direct):
                return True
            if not 1 < place.index <= _MAX_MEASURES:
                return False
            # 单一红档长列表的 Index 有时包含前面分类的测量数。只试一次短偏移，
            # 必须由目标快照独立证实。读取检查结果时没有目标坐标，不能这样跳读。
            if bands[0] == sum(bands) and 0 < offset < place.index:
                if not self._try_com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1",
                                     ind=str(place.index + offset)):
                    return False
                candidate = read("offset")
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
                native = read(rank)
                if native is None or _location(native) in visited:
                    return False
                visited.add(_location(native))
                # 全档的非红项可能排在已读红档前。其他情况下须依次读到目标项。
                if matches(native):
                    return mixed or rank == place.index
            return False
        except (OSError, RuntimeError, ValueError):
            logger.debug("校验 Genesis 线距箭标失败", exc_info=True)
            return False
        finally:
            self._cleanup_probe_files(stamp)

    def close_results(self, job: str = "", step: str = "", *, clear_markers: bool = True) -> None:
        try:
            job, step = job.strip(), step.strip()
            if job or step:
                # 关窗任务异步到达，不能把操作员切到旧工单，或清除新编辑页的选择。
                require_active(self._client, job, step)
                self._client.open_step(job, step)
                require_active(self._client, job, step)
            with self._vof_scope():
                self._close_checklist_results("close")
                if clear_markers:
                    if job and step:
                        require_active(self._client, job, step)
                    self._clear_markers()
        except Exception:
            logger.warning("卸载线宽线距结果失败", exc_info=True)

    @contextmanager
    def _vof_scope(self) -> Iterator[None]:
        try:
            self._client.vof()
            yield
        finally:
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

    def _run_checklist(self, check, stamp, execution: _ChecklistRun):
        com = self._client.checked_com
        layers, notes = check.selected, check.notes
        area = "global" if check.no_profile else "profile"
        with self._client.working_units("mm", check.errors):
            com("chklist_single", show="no", action=CHECKLIST)
            execution.opened = True
            com("chklist_erf", chklist=CHECKLIST, nact="1", erf=ERF)
            spacing_um = DEFAULT_SPACING_UM
            com("chklist_cupd", params=build_params(layers, spacing_um), mode="regular", nact="1", chklist=CHECKLIST)
            answer, catalog = self._run_spacing_check(stamp, area, spacing_um, check, execution)
            spacing_zero = self._spacing_counts_are_zero(catalog)
            if spacing_zero and any(not b.copper.is_empty for name, b in check.boards.items() if name in layers):
                self._client.vof()
                try:
                    status, _ = self._client.com(
                        "chklist_cupd", params=build_params(layers, EXPANDED_SPACING_UM),
                        mode="regular", nact="1", chklist=CHECKLIST,
                    )
                finally:
                    try:
                        self._client.von()
                    except (OSError, RuntimeError, ValueError):
                        logger.warning("复测参数更新后恢复 Genesis VON 失败", exc_info=True)
                if status != "0":
                    notes.append(f"自动放大至 0.508 mm 复测被 Genesis 拒绝（状态码 {status}），保留 0.254 mm 阈值结果")
                else:
                    spacing_um = EXPANDED_SPACING_UM
                    notes.append("默认 0.254 mm 阈值内无间距检出，已自动放大至 Genesis DFM 上限 0.508 mm（20 mil）复测")
                    answer, catalog = self._run_spacing_check(f"{stamp}_expanded", area, spacing_um, check, execution)
            with timed(check.stats, "snapshots"):
                self._read_results(check, stamp, catalog)
        return answer, f"{int(spacing_um) / 1000:.3f}"

    def _run_spacing_check(self, stamp: str, area: str, spacing_um: str, check: Inspection,
                           execution: _ChecklistRun) -> Tuple[str, str]:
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

    def _read_band(self, check, stamp, key, screen, selected, severity, count, known_red):
        """读一个筛选档。返回 True 仅表示该档全部读完且仍需后续档。"""
        com, stats = self._client.com, check.stats
        directory = _resolve_probe_dir()
        prefix = []
        visited = {}
        rank = 0
        stepping = False
        index = len(known_red or ()) + 1
        while rank < count and index <= min(_MAX_MEASURES, count):
            rank += 1
            if stepping and rank > 1:
                # E105 要求当前编辑器只有一个已选分类的结果窗，每移动一次均重读快照。
                stats["next"] += 1
                with self._vof_scope():
                    status, _ = com("chklist_next_meas")
            else:
                stats["goto"] += 1
                status, _ = com("chklist_res_goto_measure", chklist=CHECKLIST, nact="1", ind=str(rank))
            if status != "0":
                check.errors.append(f"{screen} 第 {index} 处无法读取（{status}）")
                return False
            stats["snapshots"] += 1
            stem = directory / f"xytd_snap_{stamp}_{stats['snapshots']}"
            status, _ = com("chklist_res_snapshot", chklist=CHECKLIST, nact="1",
                            mode="txt", note="xytd", dir_path=stem.as_posix())
            if status != "0":
                raise RuntimeError(f"测量快照导出失败（状态码 {status}）")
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
            if native.value >= LIMIT:
                return False
            index += 1
        return True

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
                                       severity, count, known_red):
                    break
                if len(check.dfm) - start >= _MAX_MEASURES:
                    if total > _MAX_MEASURES:
                        check.errors.append(f"{screen} 已核对 {_MAX_MEASURES} 处超限测量，原生核对未完成")
                    break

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
        native = Finding("spacing", key, layer, microns / 1000, x, y, source="Genesis", index=index)
        if known_red is not None and len(fields) > 8 and fields[8] in ("R", "Y", "G"):
            if (fields[8] == "R") != (_location(native) in known_red):
                return invalid("切换档位后红档测量与已读记录不符")
        return native

    def _empty_layer(self, job, step, layer):
        try:
            return not _histogram(self._client, f"{job}/{step}/{layer}", count_only=True).total_features
        except (KeyError, TypeError, ValueError, RuntimeError, OSError):
            return not any(_feature_records(self._query_layer_features(job, step, layer)))

    def _measure_layers(self, job, step, layers):
        results = {}
        pending = set()
        for layer in layers:
            try:
                results[layer] = _histogram(self._client, f"{job}/{step}/{layer}")
                pending.add(layer)
            except (KeyError, TypeError, ValueError, RuntimeError, OSError):
                data = self._inspect_layer_features(job, step, layer)
                if data is not None:
                    results[layer] = data
        while pending:
            best = self._min_width_by_dcode(results)[3]
            if best not in pending:
                break
            pending.remove(best)
            try:
                text = self._query_layer_features(job, step, best)
                results[best] = _locate_histogram_minimum(text, results[best])
            except (OSError, RuntimeError, ValueError):
                logger.warning("未取得 %s 的最小线宽位置", best, exc_info=True)
        return results

    def _query_layer_features(self, job: str, step: str, layer: str) -> str:
        return self._client.do_info_text(f"-t layer -e {job}/{step}/{layer} -d FEATURES", units="inch")

    def _inspect_layer_features(self, job: str, step: str, layer: str) -> Optional[_LayerFeatures]:
        try:
            text = self._query_layer_features(job, step, layer)
        except Exception:
            logger.debug("实时图元查询失败，尝试读取 %s 的 features 文件", layer, exc_info=True)
        else:
            return _parse_live_features(text)

        try:
            path = layer_features_path(job, step, layer)
            if path is None:
                return None
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            logger.warning("读取 %s features 失败", layer, exc_info=True)
            return None
        return _scan_disk(text, locate=True)

    @staticmethod
    def _min_width_by_dcode(features: Dict[str, _LayerFeatures]) -> Tuple[str, str, int, str, str, str, str]:
        """从已读取的全部线路层图元中取最小 D 码及其位置。"""
        widths = ((layer, data) for layer, data in features.items() if data.min_mm_text)
        best = min(widths, key=lambda candidate: float(candidate[1].min_mm_text), default=None)
        if best is None:
            return "", "", 0, "", "", "", ""
        layer, data = best
        return data.min_mm_text, data.min_symbol, data.min_count, layer, data.x_mm, data.y_mm, data.span_mm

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
