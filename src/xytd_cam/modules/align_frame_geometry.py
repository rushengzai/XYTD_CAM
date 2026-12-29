"""从 Genesis 毫米 FEATURES 识别模板定位孔和可安全重绘的边框。"""

from __future__ import annotations

import math
import re
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import isfinite
from typing import Dict, Iterator, List, Optional, Tuple, Union

from xytd_cam.contracts import AlignFrameContext, AlignFrameLine, AlignFrameResult, LayerMeta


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


_LAYER = "mk"
_TEXT = re.compile(r"^\s*(?:#\d+\s+)?#T\s+([^']+?)\s+'((?:\\.|[^'\\])*)'")
_LINE_MARGIN = 0.1
_TEXT_MARGIN = 0.3
_BREAK_LAYERS = {"ct", "cb", "ym-1", "ym-2"}
_NO_PROFILE = "当前 Step 未定义有效的拼板外形（Profile），无法计算目标高度。"


@dataclass(frozen=True)
class _Bounds:
    xmin: float
    ymin: float
    xmax: float
    ymax: float


@dataclass(frozen=True)
class _AlignmentPlan:
    profile: _Bounds
    layers: Tuple[str, ...]
    lines: Dict[str, Tuple[VerticalLine, ...]]
    reference_layers: Tuple[str, ...]
    top: float
    cut_y: float
    moving_groups: Dict[str, Tuple[Tuple[float, float], ...]] = field(default_factory=dict)
    horizontal_lines: Dict[str, Tuple[HorizontalLine, ...]] = field(default_factory=dict)
    left: float = 0.0
    right: float = 0.0
    cut_x: float = 0.0
    delta_x: float = 0.0


@dataclass(frozen=True)
class _TextFeature:
    x: float
    y: float
    fontname: str
    polarity: str
    angle: float
    mirror: str
    x_size: float
    y_size: float
    w_factor: float
    text: str


@dataclass
class _TextProgress:
    updated_layers: List[str] = field(default_factory=list)
    broken_layers: List[str] = field(default_factory=list)
    skipped_layers: List[str] = field(default_factory=list)
    spec_text: str = ""
    active_layer: str = ""
    active_action: str = ""
    completed_in_layer: int = 0


def _read_bounds(info: Dict[str, Union[str, List[str]]], prefix: str) -> Optional[_Bounds]:
    try:
        values = [float(info[prefix + field]) for field in ("xmin", "ymin", "xmax", "ymax")]
    except (KeyError, TypeError, ValueError):
        return None
    xmin, ymin, xmax, ymax = values
    if not all(isfinite(value) for value in values) or xmin > xmax or ymin > ymax:
        return None
    return _Bounds(xmin, ymin, xmax, ymax)


def _alignment_plan(
    profile: _Bounds, geometry: Dict[str, LayerGeometry], frame_layer: str,
) -> _AlignmentPlan:
    references = {name: layer.references for name, layer in geometry.items() if layer.references}
    if references:
        reference = next(iter(references.values()))[0]
        for name, candidates in references.items():
            for candidate in candidates:
                if any(abs(a - b) > 0.01 for a, b in (
                    (reference.xmin, candidate.xmin), (reference.xmax, candidate.xmax),
                    (reference.ymax, candidate.ymax), (reference.inset, candidate.inset),
                )):
                    raise ValueError(f"{name} 层五点定位基准冲突，请核对模板位置。")
        delta_x = round(profile.xmax - reference.xmax, 6)
        need_x = abs(delta_x) >= 0.01
        cut_x = max((reference.xmin + reference.xmax) / 2, reference.xmax - 53.0)
        if abs(reference.xmin - profile.xmin) > 0.01:
            raise ValueError("模板左边界与当前 Profile 左边界不一致，无法安全对齐宽度，请核对模板位置。")
        if need_x:
            if profile.xmax - profile.xmin < 100:
                raise ValueError("目标板宽小于 100 mm，无法安全对齐宽度。")
            if cut_x + min(0.0, delta_x) <= reference.xmin + 65:
                raise ValueError("右侧结构随宽度缩窄后将进入左侧固定区域，请核对目标板宽。")
        lines = {}
        horizontal_lines = {}
        for name, layer in geometry.items():
            try:
                pair, horizontal = frame_edges(layer, reference)
            except ValueError as exc:
                raise ValueError(f"{name} 层{exc}") from exc
            if pair:
                lines[name] = pair
                horizontal_lines[name] = horizontal
            if need_x and has_x_cut_crossing_line(
                layer, cut_x, reference.ymin - 15, reference.ymax + 15, horizontal,
            ):
                raise ValueError(f"{name} 层存在跨越 X 切分线的非框线线段，无法安全自动拉宽，请核对图层。")
        groups = {}
        fixed_group = False
        for name, layer in geometry.items():
            moving, fixed = middle_groups(layer, reference)
            if moving:
                groups[name] = moving
            fixed_group |= fixed
        cut = (reference.ymin + reference.ymax) / 2
        if groups:
            # 整组跟随顶部。框选边界留出最大孔半径和余量，避免中线穿过同一组。
            lowest = min(y for points in groups.values() for _, y in points)
            cut = min(cut, lowest - 2.0)
            # 底部组含相邻标记笔画。缩短后必须仍有空间将两组分开。
            fixed_height = 62.5 if reference.inset > 3 else 94.5
            fixed_top = reference.ymin + (fixed_height if fixed_group else 5.0)
            if lowest - 2.0 + min(0.0, profile.ymax - reference.ymax) <= fixed_top:
                raise ValueError("中部孔组随顶边移动后将进入底部固定区域，请核对目标板高。")
        return _AlignmentPlan(profile, tuple(geometry), lines, tuple(references), reference.ymax, cut, groups,
                              horizontal_lines, reference.xmin, reference.xmax, cut_x, delta_x)

    # 兼容仅有旧 mk 竖框线的模板，不能将任意层的长线当作边框。
    legacy = geometry.get(frame_layer)
    candidates = [
        item for item in (legacy.verticals if legacy else ())
        if min(abs(item.line.x - x) for x in (profile.xmin, profile.xmax)) <= 2.0
    ]
    if not candidates:
        raise ValueError("未识别到五点定位孔，也未检测到从底边延伸的旧模板竖框线。")
    top = max(item.line.y_top for item in candidates)
    selected = tuple(sorted((item for item in candidates if abs(item.line.y_top - top) <= 0.01),
                            key=lambda item: item.line.x))
    if len(selected) > 2 or (len(selected) == 2 and selected[1].line.x - selected[0].line.x < 4):
        raise ValueError(f"{frame_layer} 层存在重叠或不唯一的旧模板竖框线。")
    width = profile.xmax - profile.xmin
    if len(selected) == 2:
        mismatch = abs(round(selected[1].line.x - selected[0].line.x - width, 6)) >= 0.01
    else:
        mismatch = any(abs(v.line.y_top - top) <= 0.01 and abs(v.line.x - selected[0].line.x) >= 4
                       for v in legacy.verticals)
    if mismatch:
        raise ValueError("未识别到五点定位孔，仅五点定位模板支持宽度 X 自动对齐，请核对定位孔。")
    return _AlignmentPlan(profile, tuple(geometry), {frame_layer: selected}, (), top, (profile.ymin + top) / 2,
                          left=profile.xmin, right=profile.xmax)


def _coord(value: float) -> str:
    return f"{value:.15g}"


def _parse_text_features(text: str) -> Tuple[_TextFeature, ...]:
    features = []
    for record in text.splitlines():
        match = _TEXT.match(record)
        if not match:
            continue
        raw_fields, content = match.groups()
        fields = raw_fields.split()
        if len(fields) not in (8, 9):
            continue
        x, y, font, polarity, orientation, *mirror_field, x_size, y_size, w_factor = fields
        try:
            tx, ty, xs, ys, weight = map(float, (x, y, x_size, y_size, w_factor))
            if mirror_field:
                mirror_code = mirror_field[0].upper()
                if mirror_code not in ("Y", "N"):
                    continue
                angle = float(orientation) % 360
                mirrored = mirror_code == "Y"
            else:
                orient = int(orientation)
                if not 0 <= orient <= 7:
                    continue
                angle = (orient % 4) * 90
                mirrored = orient >= 4
        except ValueError:
            continue
        if not all(isfinite(value) for value in (tx, ty, xs, ys, weight, angle)):
            continue
        features.append(_TextFeature(tx, ty, font, "negative" if polarity.upper() == "N" else "positive",
                                     angle, "yes" if mirrored else "no", xs, ys, weight, content))
    return tuple(features)


def _is_break_text(feature: _TextFeature, mid_y: float) -> bool:
    return feature.y > mid_y and "-fk" in feature.text.lower()


def _is_break_layer(layer: LayerMeta) -> bool:
    return layer.name.lower() in _BREAK_LAYERS and (layer.layer_type or "").lower() != "drill"


def _as_list(value: Optional[object]) -> List[str]:
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, str) and value else []


def _selection_box(plan: _AlignmentPlan, limits: _Bounds) -> Tuple[str, str, str, str]:
    # X 已先行移动，最右侧辅助图元也可能超出原 LIMITS。
    return (_coord(limits.xmin - 500), _coord(plan.cut_y),
            _coord(limits.xmax + max(0.0, plan.delta_x) + 500), _coord(limits.ymax + 500))


def _selection_box_x(plan: _AlignmentPlan, limits: _Bounds) -> Tuple[str, str, str, str]:
    # 下方存放板外备件，不能沿用其他方向的 500 mm 余量。
    return (_coord(plan.cut_x), _coord(plan.profile.ymin - 15),
            _coord(limits.xmax + 500), _coord(max(limits.ymax, plan.profile.ymax) + 500))


def _after_width_move(plan: _AlignmentPlan) -> _AlignmentPlan:
    def moved(x: float) -> float:
        return x + plan.delta_x if x >= plan.cut_x else x

    lines = {name: tuple(replace(v, xs=moved(v.xs), xe=moved(v.xe),
                                line=replace(v.line, x=moved(v.line.x))) for v in pair)
             for name, pair in plan.lines.items()}
    groups = {name: tuple((moved(x), y) for x, y in points) for name, points in plan.moving_groups.items()}
    return replace(plan, lines=lines, moving_groups=groups, right=plan.profile.xmax)


def _verify_width_layer(plan: _AlignmentPlan, name: str, geometry: LayerGeometry) -> None:
    if name in plan.reference_layers and not any(
        max(abs(ref.xmin - plan.left), abs(ref.xmax - plan.profile.xmax),
            abs(ref.ymax - plan.top)) <= 0.01 for ref in geometry.references
    ):
        raise RuntimeError(f"右侧已移动，但 {name} 层五点定位孔未对齐，请核对现场。")
    for x, y in plan.moving_groups.get(name, ()):
        if not any(abs(a - x) <= 0.01 and abs(b - y) <= 0.01 for a, b in geometry.pads):
            raise RuntimeError(f"右侧已移动，但 {name} 层中部孔组位置不符，请核对现场。")
    pair = plan.horizontal_lines.get(name)
    if pair:
        if not matches_moved_right(geometry, pair, plan.profile.xmax, plan.profile.ymin, plan.top):
            raise RuntimeError(f"右侧已移动，但 {name} 层右竖框线未正确对齐，已停止重绘。")
        if not unchanged_horizontals(geometry, pair):
            raise RuntimeError(f"右侧已移动，但 {name} 层原横框线发生变化，已停止重绘。")


def _verify_height_layer(plan: _AlignmentPlan, layer: str, geometry: LayerGeometry, delta_y: float) -> None:
    if layer in plan.reference_layers and not any(
        abs(ref.ymax - plan.profile.ymax) <= 0.01 for ref in geometry.references
    ):
        raise RuntimeError(f"上半区已移动，但 {layer} 层五点定位孔未对齐，请核对现场。")
    for x, y in plan.moving_groups.get(layer, ()):
        if not any(abs(a - x) <= 0.01 and abs(b - y - delta_y) <= 0.01
                   for a, b in geometry.pads):
            raise RuntimeError(f"上半区已移动，但 {layer} 层中部孔组未完整随动，请核对现场。")
    expected = plan.lines.get(layer)
    if not expected:
        return
    if plan.reference_layers and not matches_moved_top(geometry, expected, plan.profile.ymax):
        raise RuntimeError(f"上半区已移动，但 {layer} 层顶横线未正确对齐，已停止重绘。")
    found = [item for item in geometry.verticals if abs(item.line.y_top - plan.top) <= 0.01
             and any(abs(item.line.x - old.line.x) <= 0.01 for old in expected)]
    if not found:
        raise RuntimeError(f"上半区已移动，但在 {layer} 层未重新定位到待调整的贯穿竖线，请检查图层。")
    if len(found) != len(expected):
        raise RuntimeError(f"上半区已移动，但 {layer} 层贯穿竖线数量发生变化，请检查图层。")
    for old in expected:
        if not any(replace(item, line=replace(item.line, index=old.line.index)) == old for item in found):
            raise RuntimeError(f"上半区已移动，但 {layer} 层原竖框线发生变化，已停止重绘。")


def _alignment_result(
    context: Optional[AlignFrameContext], moved_delta_x: float, moved_delta: float, stretched_h: int,
    stretched: int, progress: _TextProgress, failure: str, cleanup_errors: List[str],
) -> AlignFrameResult:
    messages = []
    if moved_delta_x:
        status = "目标尺寸" if failure or cleanup_errors else "模板框已对齐至"
        messages.append(f"{status} {context.profile_width:g}×{context.profile_height:g} mm"
                        f"（已移动 dx={moved_delta_x:+g} mm，dy={moved_delta:+g} mm，"
                        f"已重绘 {stretched_h} 条横框线、{stretched} 条竖框线）")
    elif moved_delta:
        if failure:
            messages.append(f"已平移上半区 {moved_delta:+g} mm，已调整 {stretched} 条竖框线")
        else:
            messages.append(f"模板框已对齐至 {context.profile_height:g} mm"
                            f"（移动 {moved_delta:+g} mm，已调整 {stretched} 条竖框线）")
    if progress.updated_layers:
        messages.append(f"已更新 {len(progress.updated_layers)} 层规格文字（{'、'.join(progress.updated_layers)}）")
    if progress.broken_layers:
        messages.append(f"已打散并转焊盘 {len(progress.broken_layers)} 层顶边文字（{'、'.join(progress.broken_layers)}）")
    if progress.spec_text:
        messages.append(f"已写入规格文字：{progress.spec_text}")
    if progress.skipped_layers:
        messages.append(f"未能确认待处理文字，已跳过 {'、'.join(progress.skipped_layers)}")

    ok = not (failure or cleanup_errors)
    if not ok:
        details = messages
        messages = [failure] if failure else []
        if cleanup_errors:
            messages.append("收尾失败：" + "、".join(cleanup_errors))
        if progress.active_layer:
            details.append(f"{progress.active_layer} 层{progress.active_action}已完成 {progress.completed_in_layer} 条")
        if details:
            hint = "，请核对现场，未自动重试。" if moved_delta_x else "，请核对现场后再执行。"
            messages.append("；".join(details) + hint)
    return AlignFrameResult(ok, moved_delta, stretched, "\n".join(messages) if not ok else "；".join(messages),
                            tuple(progress.updated_layers), tuple(progress.broken_layers), progress.spec_text,
                            delta_x=moved_delta_x, stretched_horizontal_lines=stretched_h)


# 拉边与单体图预览共用的 ODB 轮廓和 Genesis FEATURES 解析。
_INDEX = re.compile(r"^#\d+\s+")


@dataclass(frozen=True)
class RefSegment:
    xs: float
    ys: float
    xe: float
    ye: float
    radius: float


def _near(a, b, tol):
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= tol


def _prof_limits_segments(xmin: float, ymin: float, xmax: float, ymax: float) -> Tuple[RefSegment, ...]:
    return (
        RefSegment(xmin, ymin, xmax, ymin, 0.0),
        RefSegment(xmax, ymin, xmax, ymax, 0.0),
        RefSegment(xmax, ymax, xmin, ymax, 0.0),
        RefSegment(xmin, ymax, xmin, ymin, 0.0),
    )


def _discretize_arc(xs, ys, xe, ye, xc, yc, clockwise, radius=0.0):
    start = math.atan2(ys - yc, xs - xc)
    sign = -1 if clockwise else 1
    r = radius if radius > 0 else math.hypot(xs - xc, ys - yc)

    def position(angle):
        delta = sign * (angle - start)
        return delta + math.tau if delta < 0 else delta

    sweep = position(math.atan2(ye - yc, xe - xc))
    steps = max(1, math.ceil(sweep / math.radians(5)))
    angles = [start + sign * (i / steps) * sweep for i in range(steps + 1)]
    # 保留跨象限时的极值点，避免参考边缩水。
    angles.extend(q for q in (0.0, math.pi / 2, math.pi, 3 * math.pi / 2)
                  if position(q) % math.tau <= sweep + 1e-9)
    points = [(xc + r * math.cos(a), yc + r * math.sin(a)) for a in angles]
    return sorted(points, key=lambda p: position(math.atan2(p[1] - yc, p[0] - xc)))


def _symbol_half_width_mm(sym: str) -> float:
    sym = (sym or "").strip().lower()
    if not sym:
        return 0.0
    match = re.fullmatch(r"[rs](\d+(?:\.\d+)?)", sym)
    if match:
        return float(match.group(1)) / 2000.0
    return 0.0


def _pad_size_mm(sym: str) -> Tuple[float, float]:
    sym = (sym or "").strip().lower()
    match = re.fullmatch(r"[rs](\d+(?:\.\d+)?)", sym)
    if match:
        d = float(match.group(1)) / 1000.0
        return d, d
    match = re.fullmatch(r"(?:rect|oval)(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)(?:x[rc]\d+(?:\.\d+)?(?:x\d+)?)?", sym)
    if match:
        return float(match.group(1)) / 1000.0, float(match.group(2)) / 1000.0
    match = re.fullmatch(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", sym)
    if match:
        return float(match.group(1)) / 1000.0, float(match.group(2)) / 1000.0
    return 0.0, 0.0


def _arc_segments(coords, clockwise, radius=0.0):
    points = _discretize_arc(*coords, clockwise)
    return (RefSegment(*a, *b, radius) for a, b in zip(points, points[1:]))


def _reference_shape(line):
    fields = _INDEX.sub("", line).split()
    kind = fields[0]
    count = {"#L": 4, "#A": 6, "#P": 2}.get(kind)
    if not count or len(fields) < count + 2:
        return ()
    try:
        coords = tuple(map(float, fields[1:count + 1]))
    except ValueError:
        return ()
    symbol = fields[count + 1]
    if kind == "#P":
        x, y = coords
        width, height = _pad_size_mm(symbol)
        if width <= 0 or height <= 0:
            return ()
        if len(fields) > 6 and fields[6].isdigit() and int(fields[6]) in (1, 3, 5, 7):
            width, height = height, width
        return _prof_limits_segments(x - width / 2, y - height / 2, x + width / 2, y + height / 2)
    radius = _symbol_half_width_mm(symbol)
    if kind == "#L":
        return (RefSegment(*coords, radius),)
    return _arc_segments(coords, len(fields) > 10 and fields[10].upper() == "Y", radius)


def _segments(text, *, profile):
    """ODB 轮廓默认英寸并在文件末尾闭合，实时图元使用毫米及显式 #OE。"""
    scale = 25.4 if profile else 1.0
    start = current = None
    in_surface = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("###", "//")):
            continue
        if profile:
            if line.upper().startswith(("UNITS=MM", "UNITS=INCH")):
                scale = 1.0 if line.upper().startswith("UNITS=MM") else 25.4
                continue
            kind = line.split(None, 1)[0]
            if kind.startswith("OE"):
                kind = "OE"
        else:
            kind = line[1:3].upper() if line.startswith("#") else ""
            if kind == "OB":
                in_surface = True
            elif not in_surface:
                yield from _reference_shape(line)
                continue
        parts = line.split()
        if kind == "OE":
            if start is not None and current is not None and not _near(current, start, 1e-6):
                yield RefSegment(*current, *start, 0.0)
            start = current = None
            in_surface = False
        elif kind == "OB" and len(parts) >= 3:
            start = current = (float(parts[1]) * scale, float(parts[2]) * scale)
        elif kind == "OS" and len(parts) >= 3 and (profile or current is not None):
            end = (float(parts[1]) * scale, float(parts[2]) * scale)
            if current is not None:
                yield RefSegment(*current, *end, 0.0)
            current = end
        elif kind == "OC" and len(parts) >= 6 and (profile or current is not None):
            arc = tuple(float(v) * scale for v in parts[1:5])
            if current is not None:
                yield from _arc_segments((*current, *arc), parts[5].upper() == "Y")
                current = arc[:2]
    if profile and start is not None and not _near(current, start, 1e-6):
        yield RefSegment(*current, *start, 0.0)


def parse_odb_profile(text: str) -> Tuple[RefSegment, ...]:
    return tuple(_segments(text, profile=True))


def parse_reference_features(text: str) -> Tuple[RefSegment, ...]:
    return tuple(_segments(text, profile=False))
