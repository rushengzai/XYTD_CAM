"""Line measurements."""

from __future__ import annotations

import logging
from functools import lru_cache
import math
import re
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple
from xytd_cam.core.chklist_utils import parse_category_catalog
from xytd_cam.modules.origin_common import copper_layers
from .line_analysis import LIMIT
from xytd_cam.ui.contracts import LayerMeta, LineCheckPlace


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
# `self_spacing` 不参与五类异网快照核对。同网间距另由几何测量，仍按 LIMIT 判定超限。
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
# 结果快照/分类清单的落盘目录（Genesis 现场可写目录）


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


_SIZE_FIELD = re.compile(r"([-+]?\d+(?:\.\d+)?)")


def _location(item):
    return item.layer, item.x, item.y, item.value


def catalog_category(text: str, category_key: str) -> Tuple[str, str, int]:
    for key, screen, total in parse_category_catalog(text):
        if key == category_key and total > 0:
            return key, screen, total
    return "", "", 0


def annular_category(text: str) -> Tuple[str, str, int]:
    return catalog_category(text, ANNULAR_CATEGORY_KEY[0])


def pth2c_category(text: str) -> Tuple[str, str, int]:
    return catalog_category(text, PTH2C_CATEGORY_KEY[0])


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


@dataclass
class _ChecklistRun:
    opened: bool = False
    started: bool = False
    created: Set[LayerMeta] = field(default_factory=set)
