"""从 Genesis 毫米 FEATURES 识别模板定位孔和可安全重绘的边框。"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from typing import Iterator, List, Optional, Tuple, Union

from xytd_cam.ui.contracts import AlignFrameLine


_SPEC_RE = re.compile(r"\d+(?:\.\d+)?\*\d+(?:\.\d+)?\*\d+(?=\s*PCS/PNL\b)", re.IGNORECASE)
_RECORD = re.compile(r"^\s*(?:#(\d+)\s+)?#([A-Z])(?:\s+|$)")
_WIDTH = re.compile(r"[rs](\d+(?:\.\d+)?)", re.I)
_RING = re.compile(r"donut_[rs]\d+(?:\.\d+)?x\d+(?:\.\d+)?")
_POINT_TOL = 0.02
_EDGE_TOL = 0.01
_SIDE_INSET = 2.5
_EXTRA_SPACING = 13.0


def _fmt_dim(value: float) -> str:
    if abs(value - round(value)) < 0.005:
        return str(round(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def replace_spec_text(original: str, width: float, height: float, pcs: int) -> str:
    return _SPEC_RE.sub(f"{_fmt_dim(width)}*{_fmt_dim(height)}*{pcs}", original, count=1)


@dataclass(frozen=True)
class FrameReference:
    xmin: float
    ymin: float
    xmax: float
    ymax: float
    inset: float


@dataclass(frozen=True)
class VerticalLine:
    line: AlignFrameLine
    xs: float
    xe: float
    symbol: str
    polarity: str

    @property
    def width_mm(self) -> float:
        match = _WIDTH.fullmatch(self.symbol)
        width = float(match.group(1)) / 1000 if match else 0.0
        if not isfinite(width) or width <= 0:
            raise ValueError(f"无法确认竖框线符号 {self.symbol} 的线宽，已停止调整。")
        return width


@dataclass(frozen=True)
class HorizontalLine:
    y: float
    xs: float
    xe: float
    symbol: str
    polarity: str

    @property
    def x_left(self) -> float:
        return min(self.xs, self.xe)

    @property
    def x_right(self) -> float:
        return max(self.xs, self.xe)

    @property
    def start_at_right(self) -> bool:
        return self.xs > self.xe

    @property
    def width_mm(self) -> float:
        match = _WIDTH.fullmatch(self.symbol)
        width = float(match.group(1)) / 1000 if match else 0.0
        if not isfinite(width) or width <= 0:
            raise ValueError(f"无法确认横框线符号 {self.symbol} 的线宽，已停止调整。")
        return width


@dataclass(frozen=True)
class _Segment:
    xs: float
    ys: float
    xe: float
    ye: float
    symbol: str
    polarity: str


@dataclass(frozen=True)
class LayerGeometry:
    references: Tuple[FrameReference, ...]
    verticals: Tuple[VerticalLine, ...]
    horizontals: Tuple[_Segment, ...]
    pads: Tuple[Tuple[float, float], ...]
    segments: Tuple[_Segment, ...] = ()


def _records(text: str) -> Iterator[Tuple[int, str, List[str]]]:
    for raw in text.splitlines():
        match = _RECORD.match(raw)
        if match:
            yield int(match[1] or 0), match[2], raw[match.end():].partition(";")[0].split()


def _segment(fields: List[str]) -> Optional[_Segment]:
    try:
        xs, ys, xe, ye = map(float, fields[:4])
    except ValueError:
        return None
    if not all(isfinite(v) for v in (xs, ys, xe, ye)):
        return None
    symbol = fields[4] if len(fields) >= 5 else "r50.8"
    polarity = "negative" if len(fields) >= 6 and fields[5].upper() == "N" else "positive"
    return _Segment(xs, ys, xe, ye, symbol, polarity)


def _near_x(points: List[Tuple[float, float]], x: float) -> Iterator[float]:
    """只查找同一列附近的点，避免在整层孔中枚举五点组合。"""
    pos = bisect_left(points, (x - _POINT_TOL,))
    while pos < len(points) and points[pos][0] <= x + _POINT_TOL:
        yield points[pos][1]
        pos += 1


def _references(points: List[Tuple[float, float]], ymin: float) -> Iterator[FrameReference]:
    if len(points) < 5:
        return
    points = sorted(set(points))
    base = [(x, y) for x, y in points if min(abs(y - ymin - d) for d in (2.5, 3.5)) <= _POINT_TOL]
    for left, bottom in base:
        if not any(abs(y - bottom) <= _POINT_TOL for y in _near_x(points, left + _EXTRA_SPACING)):
            continue
        inset = bottom - ymin
        for top in _near_x(points, left):
            if top + inset - ymin < 50:
                continue
            for right, y in base:
                if right <= left + _EXTRA_SPACING + _POINT_TOL or abs(y - bottom) > _POINT_TOL:
                    continue
                if any(abs(v - top) <= _POINT_TOL for v in _near_x(points, right)):
                    yield FrameReference(left - _SIDE_INSET, ymin, right + _SIDE_INSET, top + inset, inset)


def scan_geometry(text: str, profile_ymin: float) -> LayerGeometry:
    pads = defaultdict(list)
    positions = []
    segments = []
    verticals, horizontals = [], []
    for index, kind, fields in _records(text):
        if kind == "P" and len(fields) >= 4 and fields[3].upper() == "P":
            try:
                x, y = map(float, fields[:2])
            except ValueError:
                continue
            if not (isfinite(x) and isfinite(y)):
                continue
            positions.append((x, y))
            symbol = fields[2].lower()
            # f01 定位孔约 2.01 mm，其他层为 2 mm 圆或同心环。
            size = _WIDTH.fullmatch(symbol)
            if _RING.fullmatch(symbol) or (size and symbol.startswith("r") and 1990 <= float(size[1]) <= 2020):
                pads[symbol].append((x, y))
        if kind != "L":
            continue
        item = _segment(fields)
        if item is None:
            continue
        segments.append(item)
        dx = abs(item.xs - item.xe)
        bottom, top = sorted((item.ys, item.ye))
        if dx <= 0.05 and abs(bottom - profile_ymin) <= 2.0 and top - bottom >= 50:
            reverse = item.ys > item.ye
            line = AlignFrameLine(index, item.xs if reverse else item.xe, bottom, top, reverse)
            verticals.append(VerticalLine(line, item.xs, item.xe, item.symbol, item.polarity))
        elif dx > _EXTRA_SPACING and top - bottom <= _EDGE_TOL:
            horizontals.append(item)
    references = dict.fromkeys(ref for points in pads.values() for ref in _references(points, profile_ymin))
    return LayerGeometry(tuple(references), tuple(verticals), tuple(horizontals), tuple(positions), tuple(segments))


def middle_groups(layer: LayerGeometry, ref: FrameReference) -> Tuple[Tuple[Tuple[float, float], ...], bool]:
    """按标准模板的相对孔位区分随顶边移动的中部组和底部固定组，单位 mm。"""
    if ref.inset > 3:
        # mb+4 两侧各两列、每列四行，孔心行距 3 mm。
        columns = (ref.xmin + 5.75, ref.xmin + 7.25, ref.xmax - 5.75, ref.xmax - 7.25)
        offsets = [(x, row * 3.0) for x in columns for row in range(4)]
        upper, lower = ref.ymax - 124.9851, ref.ymin + 52.4619
    else:
        # mb 左右两处标记相差 5 mm。
        offsets = [(ref.xmin + 2.7457, 0.0), (ref.xmax - 3.0669, 5.0)]
        upper, lower = ref.ymax - 152.7122, ref.ymin + 82.2878
    moving = []
    fixed = False
    for x, y in layer.pads:
        for col, dy in offsets:
            if abs(x - col) <= _POINT_TOL:
                if abs(y - upper - dy) <= _POINT_TOL:
                    moving.append((x, y))
                if abs(y - lower - dy) <= _POINT_TOL:
                    fixed = True
    return tuple(moving), fixed


def _spans(geometry: LayerGeometry, xmin: float, xmax: float) -> List[_Segment]:
    return [h for h in geometry.horizontals
            if max(abs(min(h.xs, h.xe) - xmin), abs(max(h.xs, h.xe) - xmax)) <= _EDGE_TOL]


def _same_style(*edges: Union[_Segment, VerticalLine, HorizontalLine]) -> bool:
    return len({(edge.symbol.lower(), edge.polarity) for edge in edges}) == 1


def frame_lines(geometry: LayerGeometry, reference: FrameReference) -> Tuple[VerticalLine, ...]:
    return frame_edges(geometry, reference)[0]


def frame_edges(
    geometry: LayerGeometry, reference: FrameReference,
) -> Tuple[Tuple[VerticalLine, ...], Tuple[HorizontalLine, ...]]:
    """孤立长线不参与修复。已有四边时必须确认高度、样式和每条边的唯一性。"""
    columns = []
    for x in (reference.xmin, reference.xmax):
        hits = [v for v in geometry.verticals
                if max(abs(v.xs - x), abs(v.xe - x), abs(v.line.y_bottom - reference.ymin)) <= _EDGE_TOL]
        if not hits:
            return (), ()
        columns.append(hits)
    spans = _spans(geometry, reference.xmin, reference.xmax)
    bottoms = [h for h in spans if max(abs(h.ys - reference.ymin), abs(h.ye - reference.ymin)) <= _EDGE_TOL]
    tops = []
    for h in spans:
        if min(h.ys, h.ye) - reference.ymin < 50 - _EDGE_TOL:
            continue
        if max(abs(h.ys - reference.ymax), abs(h.ye - reference.ymax)) <= _EDGE_TOL:
            tops.append(h)
        elif all(any(abs(v.line.y_top - h.ys) <= _EDGE_TOL for v in column) for column in columns):
            raise ValueError("模板线框高度与五点定位结果不一致，请核对框线。")
    if not bottoms or not tops:
        # X 移动中断时，两根竖线可能已到位，而旧横线仍止于原右边界。
        if any(abs(min(h.xs, h.xe) - reference.xmin) <= _EDGE_TOL
               and min(abs(h.ys - reference.ymin), abs(h.ys - reference.ymax)) <= _EDGE_TOL
               for h in geometry.horizontals):
            raise ValueError("模板横框线与右竖线未闭合，请核对上次调整结果。")
        return (), ()
    # 上次移动后若只重绘了一侧，顶横线已对齐，但另一侧竖线仍停在旧高度。
    sides = [[v for v in column if abs(v.line.y_top - reference.ymax) <= _EDGE_TOL] for column in columns]
    if not all(sides):
        raise ValueError("模板竖框线与顶横线未闭合，请核对上次调整结果。")
    if any(len(group) != 1 for group in (bottoms, tops, *sides)):
        raise ValueError("模板边框存在重叠或不唯一的线段，请核对框线。")
    left, right = (group[0] for group in sides)
    if not _same_style(left, right, bottoms[0], tops[0]):
        raise ValueError("模板边框的线宽、符号或极性不一致，请核对框线。")
    return (left, right), tuple(HorizontalLine(h.ys, h.xs, h.xe, h.symbol, h.polarity)
                                for h in (bottoms[0], tops[0]))


def _matches_horizontal(segment: _Segment, item: HorizontalLine) -> bool:
    return _same_style(segment, item) and max(
        abs(segment.xs - item.xs), abs(segment.xe - item.xe),
        abs(segment.ys - item.y), abs(segment.ye - item.y),
    ) <= 1e-5


def has_x_cut_crossing_line(
    geometry: LayerGeometry, cut_x: float, y_min: float, y_max: float,
    exclude: Tuple[HorizontalLine, ...] = (),
) -> bool:
    for seg in geometry.segments:
        if not (min(seg.xs, seg.xe) < cut_x - _EDGE_TOL and max(seg.xs, seg.xe) > cut_x + _EDGE_TOL):
            continue
        y = seg.ys + (cut_x - seg.xs) / (seg.xe - seg.xs) * (seg.ye - seg.ys)
        if y_min <= y <= y_max and not any(_matches_horizontal(seg, h) for h in exclude):
            return True
    return False


def matches_moved_right(
    geometry: LayerGeometry, pair: Tuple[HorizontalLine, ...], target_x: float, y_bottom: float, y_top: float,
) -> bool:
    hits = [v for v in geometry.verticals if max(
        abs(v.xs - target_x), abs(v.xe - target_x), abs(v.line.y_bottom - y_bottom),
        abs(v.line.y_top - y_top)) <= _EDGE_TOL]
    return len(pair) == 2 and len(hits) == 1 and _same_style(hits[0], *pair)


def unchanged_horizontals(geometry: LayerGeometry, pair: Tuple[HorizontalLine, ...]) -> bool:
    return all(sum(_matches_horizontal(seg, h) for seg in geometry.horizontals) == 1 for h in pair)


def matches_selected_horizontal(text: str, item: HorizontalLine) -> bool:
    records = list(_records(text))
    if len(records) != 1 or records[0][1] != "L":
        return False
    fields = records[0][2]
    if len(fields) < 6 or fields[5].upper() not in ("P", "N"):
        return False
    seg = _segment(fields)
    return seg is not None and _matches_horizontal(seg, item)


def matches_moved_top(geometry: LayerGeometry, pair: Tuple[VerticalLine, ...], target_y: float) -> bool:
    """平移后、重绘前，确认新顶边唯一并且仍可连接原来的两根竖线。"""
    if len(pair) != 2:
        return False
    xmin, xmax = sorted(v.line.x for v in pair)
    hits = [h for h in _spans(geometry, xmin, xmax)
            if max(abs(h.ys - target_y), abs(h.ye - target_y)) <= _EDGE_TOL]
    return len(hits) == 1 and _same_style(hits[0], *pair)


def matches_selected(text: str, item: VerticalLine) -> bool:
    """删除前核对唯一选中线的方向、端点、线型与极性。移动后图元索引可能变化。"""
    records = list(_records(text))
    if len(records) != 1 or records[0][1] != "L":
        return False
    selected = _segment(records[0][2])
    if selected is None or selected.symbol.lower() != item.symbol.lower() or selected.polarity != item.polarity:
        return False
    ys, ye = item.line.y_bottom, item.line.y_top
    if item.line.start_at_top:
        ys, ye = ye, ys
    return max(abs(selected.xs - item.xs), abs(selected.xe - item.xe),
               abs(selected.ys - ys), abs(selected.ye - ye)) <= 0.00001
