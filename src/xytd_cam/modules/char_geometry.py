"""字符图元解析、几何连通性、包围盒与缩放排版计算。"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from xytd_cam.contracts import CharEditRequest


VALID_DIRECTIONS = ("AUTO", "X", "Y")
# 保留原有导入名，统一沿用请求契约的默认值。
DEFAULT_DOT_DIAMETER = CharEditRequest.dot_diameter
DEFAULT_SPACING = CharEditRequest.spacing

_TEMP_KINDS = ("cesrc", "cestg", "ceorg")
_FEATURE_LINE_RE = re.compile(r"^\s*(?:#\d+\s+#?|#)([A-Za-z]{1,2})\b(.*)$")
_TEXT_LINE_RE = re.compile(r"^\s*(?:#\d+\s+)?#?T\s+([^']+?)(?:\s+'|\s*$)")
_ORIENT_ANGLES = (0.0, 90.0, 180.0, 270.0, 0.0, 90.0, 180.0, 270.0)
_ARC_EPS = 1e-9
_DEFAULT_SELECT_PAD = 0.005
_MIN_SELECT_PAD = 1e-4


def dot_symbol(diameter_mm: float) -> str:
    """D 码毫米换算 Genesis 圆点符号名：0.12 -> r120。"""
    if not math.isfinite(diameter_mm) or diameter_mm <= 0:
        raise ValueError("字符 D 码必须为正数。")
    code = int(round(diameter_mm * 1000))
    if code <= 0:
        raise ValueError("字符 D 码过小，无法换算圆点符号。")
    return f"r{code}"


def validate_params(
    height: float,
    dot_diameter: float,
    spacing: float,
    direction: str,
) -> Optional[str]:
    """校验字符编辑参数，返回错误文案或 None。"""
    if not math.isfinite(height) or height <= 0:
        return "字符高度必须为大于 0 的数值。"
    if not math.isfinite(dot_diameter) or dot_diameter <= 0:
        return "字符 D 码必须为大于 0 的数值。"
    if dot_diameter >= height:
        return "字符 D 码必须小于字符高度。"
    if not math.isfinite(spacing) or spacing < 0:
        return "字符间距不能为负数。"
    if (direction or "").strip().upper() not in VALID_DIRECTIONS:
        return "字符方向只能是 AUTO、X 或 Y。"
    return None


def scale_for_char(target_height: float, measured_height: float, ink_pad: float = 0.0) -> Optional[float]:
    """扣除不随中心坐标缩放的油墨外扩高度。"""
    effective_target = target_height - ink_pad
    if (
        not math.isfinite(target_height)
        or not math.isfinite(ink_pad)
        or ink_pad < 0
        or effective_target <= 0
        or not math.isfinite(measured_height)
        or measured_height <= 1e-6
    ):
        return None
    ratio = effective_target / measured_height
    return ratio if math.isfinite(ratio) and ratio > 0 else None


def _parse_floats(tokens: Sequence[str], count: int) -> Optional[Tuple[float, ...]]:
    if len(tokens) < count:
        return None
    values: List[float] = []
    for raw in tokens[:count]:
        try:
            num = float(raw)
        except ValueError:
            return None
        if not math.isfinite(num):
            return None
        values.append(num)
    return tuple(values)


def _detect_arc_cw(tokens: Sequence[str]) -> Optional[bool]:
    for raw in reversed(tokens):
        key = raw.strip().upper()
        if key in ("Y", "YES", "CW"):
            return True
        if key in ("N", "NO", "CCW"):
            return False
    return None


def _arc_points(
    xs: float,
    ys: float,
    xe: float,
    ye: float,
    xc: float,
    yc: float,
    cw: Optional[bool],
) -> Tuple[Tuple[float, float], ...]:
    """抽取圆弧起终点及弧上关键极值/采样点，用于准确包络盒与连通判断。"""
    pts: List[Tuple[float, float]] = [(xs, ys), (xe, ye)]
    radius = math.hypot(xs - xc, ys - yc)
    if radius <= _ARC_EPS:
        return tuple(pts)

    full_circle = math.hypot(xs - xe, ys - ye) <= max(1e-6, radius * 1e-5)
    if full_circle:
        pts.extend([
            (xc + radius, yc),
            (xc, yc + radius),
            (xc - radius, yc),
            (xc, yc - radius),
        ])
        return tuple(pts)

    if cw is None:
        # 无法判定方向时，至少保留起终点，避免把反方向大弧误计入极值。
        return tuple(pts)

    tau = 2.0 * math.pi
    start = math.atan2(ys - yc, xs - xc) % tau
    end = math.atan2(ye - yc, xe - xc) % tau
    if cw:
        sweep = (start - end) % tau
        if sweep <= _ARC_EPS:
            sweep = tau
        mid_angle = (start - sweep / 2.0) % tau
    else:
        sweep = (end - start) % tau
        if sweep <= _ARC_EPS:
            sweep = tau
        mid_angle = (start + sweep / 2.0) % tau

    pts.append((xc + radius * math.cos(mid_angle), yc + radius * math.sin(mid_angle)))
    for axis_angle in (0.0, math.pi / 2.0, math.pi, 1.5 * math.pi):
        delta = (start - axis_angle) % tau if cw else (axis_angle - start) % tau
        if _ARC_EPS < delta < sweep - _ARC_EPS:
            pts.append((xc + radius * math.cos(axis_angle), yc + radius * math.sin(axis_angle)))
    return tuple(pts)


@dataclass(frozen=True)
class _FeatureGeom:
    kind: str
    bbox: Tuple[float, float, float, float]
    segments: Tuple[Tuple[float, float, float, float], ...]
    points: Tuple[Tuple[float, float], ...]


def _bbox_from_points(points: Sequence[Tuple[float, float]]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), max(xs), min(ys), max(ys)


def _parse_feature_geoms(text: str) -> Tuple[_FeatureGeom, ...]:
    """解析 Genesis ``info -d FEATURES``，正确剥离行号并按图元类型抽取完整几何。"""
    geoms: List[_FeatureGeom] = []
    in_surface = False
    surface_points: List[Tuple[float, float]] = []
    surface_segments: List[Tuple[float, float, float, float]] = []
    contour_cursor: Optional[Tuple[float, float]] = None

    def flush_surface() -> None:
        nonlocal in_surface, contour_cursor
        if surface_points:
            geoms.append(
                _FeatureGeom(
                    "S",
                    _bbox_from_points(surface_points),
                    tuple(surface_segments),
                    tuple(surface_points),
                )
            )
        surface_points.clear()
        surface_segments.clear()
        contour_cursor = None
        in_surface = False

    for line in text.splitlines():
        match = _FEATURE_LINE_RE.match(line)
        if not match:
            continue
        kind = match.group(1).upper()
        tokens = match.group(2).split()

        if kind == "S":
            if in_surface:
                flush_surface()
            in_surface = True
            continue
        if kind == "SE":
            flush_surface()
            continue
        if kind == "OE":
            contour_cursor = None
            continue

        if kind == "L":
            nums = _parse_floats(tokens, 4)
            if nums is None:
                continue
            xs, ys, xe, ye = nums
            pts = ((xs, ys), (xe, ye))
            geoms.append(_FeatureGeom("L", _bbox_from_points(pts), ((xs, ys, xe, ye),), pts))
            continue

        if kind == "A":
            nums = _parse_floats(tokens, 6)
            if nums is None:
                continue
            xs, ys, xe, ye, xc, yc = nums
            cw = _detect_arc_cw(tokens[6:])
            pts = _arc_points(xs, ys, xe, ye, xc, yc, cw)
            # 用弦/分段折线近似弧段连通，确保端点和弧身均能参与邻近判断。
            ordered_pts = [pts[0]]
            if len(pts) > 2:
                ordered_pts.extend(pts[2:])
            ordered_pts.append(pts[1])
            segs = tuple(
                (p[0], p[1], q[0], q[1]) for p, q in zip(ordered_pts, ordered_pts[1:])
            )
            geoms.append(_FeatureGeom("A", _bbox_from_points(pts), segs, pts))
            continue

        if kind in ("P", "T", "B"):
            nums = _parse_floats(tokens, 2)
            if nums is None:
                continue
            x, y = nums
            pts = ((x, y),)
            geoms.append(_FeatureGeom(kind, (x, x, y, y), (), pts))
            continue

        if kind in ("OB", "OS", "OC"):
            if kind == "OC":
                nums = _parse_floats(tokens, 4)
                if nums is None:
                    continue
                xe, ye, xc, yc = nums
                cw = _detect_arc_cw(tokens[4:])
                if contour_cursor is not None:
                    arc_pts = _arc_points(contour_cursor[0], contour_cursor[1], xe, ye, xc, yc, cw)
                else:
                    arc_pts = ((xe, ye),)
                if in_surface:
                    if contour_cursor is not None:
                        surface_segments.append((contour_cursor[0], contour_cursor[1], xe, ye))
                    surface_points.extend(arc_pts)
                else:
                    segs = (
                        ((contour_cursor[0], contour_cursor[1], xe, ye),)
                        if contour_cursor is not None else ()
                    )
                    geoms.append(_FeatureGeom("OC", _bbox_from_points(arc_pts), segs, arc_pts))
                contour_cursor = (xe, ye)
            else:
                nums = _parse_floats(tokens, 2)
                if nums is None:
                    continue
                x, y = nums
                if kind == "OB":
                    contour_cursor = (x, y)
                    if in_surface:
                        surface_points.append((x, y))
                    else:
                        geoms.append(_FeatureGeom("OB", (x, x, y, y), (), ((x, y),)))
                else:
                    if in_surface:
                        if contour_cursor is not None:
                            surface_segments.append((contour_cursor[0], contour_cursor[1], x, y))
                        surface_points.append((x, y))
                    else:
                        segs = (
                            ((contour_cursor[0], contour_cursor[1], x, y),)
                            if contour_cursor is not None else ()
                        )
                        pts = ((contour_cursor, (x, y)) if contour_cursor is not None else ((x, y),))
                        geoms.append(_FeatureGeom("OS", _bbox_from_points(pts), segs, pts))
                    contour_cursor = (x, y)

    if in_surface:
        flush_surface()
    return tuple(geoms)


@dataclass(frozen=True)
class _TextMeta:
    x: float
    y: float
    angle_deg: float
    mirror: bool = False


def _parse_text_metas(text: str) -> Tuple[_TextMeta, ...]:
    """解析 Genesis #T 文字位置与顺时针旋转角，兼容 0..7 朝向枚举与任意小数角。"""
    metas: List[_TextMeta] = []
    for line in text.splitlines():
        match = _TEXT_LINE_RE.match(line)
        if not match:
            continue
        tokens = match.group(1).split()
        if len(tokens) < 5:
            continue
        xy = _parse_floats(tokens, 2)
        if xy is None:
            continue
        raw_orient = tokens[4]
        if len(tokens) >= 6 and tokens[5].upper() in ("Y", "N"):
            try:
                angle = float(raw_orient)
            except ValueError:
                continue
            if not math.isfinite(angle):
                continue
            mirror = tokens[5].upper() == "Y"
            metas.append(_TextMeta(xy[0], xy[1], angle % 360.0, mirror))
            continue
        if raw_orient.isdigit():
            code = int(raw_orient)
            if 0 <= code <= 7:
                metas.append(_TextMeta(xy[0], xy[1], _ORIENT_ANGLES[code], code >= 4))
    return tuple(metas)


def rotate_point_cw(x: float, y: float, cx: float, cy: float, angle_deg: float) -> Tuple[float, float]:
    """按 Genesis sel_transform(oper='rotate') 顺时针角度约定旋转二维点。"""
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    dx = x - cx
    dy = y - cy
    return cx + dx * cos_a + dy * sin_a, cy - dx * sin_a + dy * cos_a


def rotate_coords_cw(
    coords: Sequence[float],
    cx: float,
    cy: float,
    angle_deg: float,
) -> Tuple[float, ...]:
    """按顺时针角度旋转成对坐标序列 (x0, y0, x1, y1, ...)。"""
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    out: List[float] = []
    for idx in range(0, len(coords) - 1, 2):
        dx = coords[idx] - cx
        dy = coords[idx + 1] - cy
        out.append(cx + dx * cos_a + dy * sin_a)
        out.append(cy - dx * sin_a + dy * cos_a)
    if len(coords) % 2:
        out.append(coords[-1])
    return tuple(out)


@dataclass(frozen=True)
class _CharBox:
    xmin: float
    xmax: float
    ymin: float
    ymax: float
    members: Tuple[int, ...] = ()
    pad_left: float = 0.0
    pad_right: float = 0.0
    pad_bottom: float = 0.0
    pad_top: float = 0.0

    @property
    def x(self) -> float:
        return (self.xmin + self.xmax) / 2.0

    @property
    def y(self) -> float:
        return (self.ymin + self.ymax) / 2.0

    @property
    def width(self) -> float:
        return max(0.0, self.xmax - self.xmin)

    @property
    def height(self) -> float:
        return max(0.0, self.ymax - self.ymin)

    @property
    def ink_xmin(self) -> float:
        return self.xmin - self.pad_left

    @property
    def ink_xmax(self) -> float:
        return self.xmax + self.pad_right

    @property
    def ink_ymin(self) -> float:
        return self.ymin - self.pad_bottom

    @property
    def ink_ymax(self) -> float:
        return self.ymax + self.pad_top

    @property
    def ink_width(self) -> float:
        return max(0.0, self.ink_xmax - self.ink_xmin)

    @property
    def ink_height(self) -> float:
        return max(0.0, self.ink_ymax - self.ink_ymin)


def _union_boxes(items: Sequence[_CharBox]) -> _CharBox:
    """分别合并中心和油墨边界，轮廓与圆点混排时各侧外扩量可能不同。"""
    xmin = min(b.xmin for b in items)
    xmax = max(b.xmax for b in items)
    ymin = min(b.ymin for b in items)
    ymax = max(b.ymax for b in items)
    return _CharBox(
        xmin, xmax, ymin, ymax, tuple(i for b in items for i in b.members),
        pad_left=max(0.0, xmin - min(b.ink_xmin for b in items)),
        pad_right=max(0.0, max(b.ink_xmax for b in items) - xmax),
        pad_bottom=max(0.0, ymin - min(b.ink_ymin for b in items)),
        pad_top=max(0.0, max(b.ink_ymax for b in items) - ymax),
    )


def _point_to_segment_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-18:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _segments_intersect(
    a1x: float, a1y: float, a2x: float, a2y: float,
    b1x: float, b1y: float, b2x: float, b2y: float,
) -> bool:
    def orient(ox: float, oy: float, px: float, py: float, qx: float, qy: float) -> float:
        return (px - ox) * (qy - oy) - (py - oy) * (qx - ox)

    def on_seg(ox: float, oy: float, px: float, py: float, qx: float, qy: float) -> bool:
        return (
            min(ox, qx) - 1e-9 <= px <= max(ox, qx) + 1e-9
            and min(oy, qy) - 1e-9 <= py <= max(oy, qy) + 1e-9
        )

    o1 = orient(a1x, a1y, a2x, a2y, b1x, b1y)
    o2 = orient(a1x, a1y, a2x, a2y, b2x, b2y)
    o3 = orient(b1x, b1y, b2x, b2y, a1x, a1y)
    o4 = orient(b1x, b1y, b2x, b2y, a2x, a2y)
    if (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0):
        return True
    if abs(o1) <= 1e-9 and on_seg(a1x, a1y, b1x, b1y, a2x, a2y):
        return True
    if abs(o2) <= 1e-9 and on_seg(a1x, a1y, b2x, b2y, a2x, a2y):
        return True
    if abs(o3) <= 1e-9 and on_seg(b1x, b1y, a1x, a1y, b2x, b2y):
        return True
    if abs(o4) <= 1e-9 and on_seg(b1x, b1y, a2x, a2y, b2x, b2y):
        return True
    return False


def _segment_to_segment_dist(
    s1: Tuple[float, float, float, float],
    s2: Tuple[float, float, float, float],
) -> float:
    a1x, a1y, a2x, a2y = s1
    b1x, b1y, b2x, b2y = s2
    if _segments_intersect(a1x, a1y, a2x, a2y, b1x, b1y, b2x, b2y):
        return 0.0
    return min(
        _point_to_segment_dist(a1x, a1y, b1x, b1y, b2x, b2y),
        _point_to_segment_dist(a2x, a2y, b1x, b1y, b2x, b2y),
        _point_to_segment_dist(b1x, b1y, a1x, a1y, a2x, a2y),
        _point_to_segment_dist(b2x, b2y, a1x, a1y, a2x, a2y),
    )


def _geoms_connected(a: _FeatureGeom, b: _FeatureGeom, tol: float) -> bool:
    ax0, ax1, ay0, ay1 = a.bbox
    bx0, bx1, by0, by1 = b.bbox
    if ax1 + tol < bx0 or bx1 + tol < ax0 or ay1 + tol < by0 or by1 + tol < ay0:
        return False

    if a.segments and b.segments:
        for s1 in a.segments:
            for s2 in b.segments:
                if _segment_to_segment_dist(s1, s2) <= tol:
                    return True
        return False
    if a.segments and b.points:
        for px, py in b.points:
            for s1 in a.segments:
                if _point_to_segment_dist(px, py, *s1) <= tol:
                    return True
        return False
    if b.segments and a.points:
        for px, py in a.points:
            for s2 in b.segments:
                if _point_to_segment_dist(px, py, *s2) <= tol:
                    return True
        return False
    for ax, ay in a.points:
        for bx, by in b.points:
            if math.hypot(ax - bx, ay - by) <= tol:
                return True
    return False


class _Components:
    """连通图元和分体笔画使用相同的并查集，成员始终按原输入顺序收集。"""

    def __init__(self, count: int) -> None:
        self.parent = list(range(count))

    def find(self, i: int) -> int:
        parent = self.parent
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(self, i: int, j: int) -> None:
        ri, rj = self.find(i), self.find(j)
        if ri != rj:
            self.parent[rj] = ri


def _nearby_pairs(intervals: Sequence[Tuple[float, float]], gap: float) -> Iterable[Tuple[int, int]]:
    """按投影起点扫描，保留覆盖多个后续区间的长笔画和恰好接触的边界。"""
    ordered = sorted(range(len(intervals)), key=lambda i: intervals[i][0])
    for pos, i in enumerate(ordered):
        end = intervals[i][1]
        limit = end + gap
        for k in range(pos + 1, len(ordered)):
            j = ordered[k]
            start = intervals[j][0]
            # 连通判定用加法，分体笔画用差值。浮点临界处两者都超限才截断。
            if start > limit and end - start < -gap:
                break
            yield (i, j) if i < j else (j, i)


def _geometry_pairs(geoms: Sequence[_FeatureGeom], gap: float) -> Iterable[Tuple[int, int]]:
    """小选区直接配对。大选区沿包围盒起点分布更宽的轴扫描，与排版方向无关。"""
    if len(geoms) <= 8:
        return combinations(range(len(geoms)), 2)
    xs = [g.bbox[0] for g in geoms]
    ys = [g.bbox[2] for g in geoms]
    offset = 0 if max(xs) - min(xs) >= max(ys) - min(ys) else 2
    intervals = [(g.bbox[offset], g.bbox[offset + 1]) for g in geoms]
    return _nearby_pairs(intervals, gap)


def _merge_split_strokes(boxes: List[_CharBox], direction: str) -> List[_CharBox]:
    """合并同一字符在主轴上投影重叠的分体笔画（如 i / = / :）。"""
    current = list(boxes)
    while len(current) > 1:
        groups = _Components(len(current))
        intervals = [(b.xmin, b.xmax) if direction == "X" else (b.ymin, b.ymax) for b in current]
        # 无宽度或高度的笔画允许 0.01 mm 间隙，其他笔画必须实际重叠。
        for i, j in _nearby_pairs(intervals, 0.01):
            bi, bj = current[i], current[j]
            if direction == "X":
                overlap = min(bi.xmax, bj.xmax) - max(bi.xmin, bj.xmin)
                min_span = min(bi.width, bj.width)
                sec_gap = max(0.0, max(bi.ymin - bj.ymax, bj.ymin - bi.ymax))
                sec_limit = max(bi.height, bj.height, 0.5) * 1.2
            else:
                overlap = min(bi.ymax, bj.ymax) - max(bi.ymin, bj.ymin)
                min_span = min(bi.height, bj.height)
                sec_gap = max(0.0, max(bi.xmin - bj.xmax, bj.xmin - bi.xmax))
                sec_limit = max(bi.width, bj.width, 0.5) * 1.2
            same_col = (
                (min_span <= 1e-6 and overlap >= -0.01)
                or (min_span > 1e-6 and overlap >= min_span * 0.4)
            )
            if same_col and sec_gap <= sec_limit:
                groups.union(i, j)

        grouped: Dict[int, List[_CharBox]] = {}
        for idx, box in enumerate(current):
            grouped.setdefault(groups.find(idx), []).append(box)
        if len(grouped) == len(current):
            break
        current = [_union_boxes(items) for items in grouped.values()]
    return current


def _connected_boxes(
    geoms: Sequence[_FeatureGeom],
    *,
    dot_diameter: float = DEFAULT_DOT_DIAMETER,
) -> Tuple[_CharBox, ...]:
    """按旋转不变的欧氏连通距离构建独立笔画组件包围盒。"""
    if not geoms:
        return ()
    seg_tol = max(0.02, min(dot_diameter * 0.35, 0.04))
    point_tol = max(0.02, dot_diameter + 0.01)

    n = len(geoms)
    groups = _Components(n)
    for i, j in _geometry_pairs(geoms, max(point_tol, seg_tol)):
        # 同一直接父节点足以确定已连通，其他情况仍按原几何精判。
        if groups.parent[i] == groups.parent[j]:
            continue
        gi, gj = geoms[i], geoms[j]
        tol = point_tol if (not gi.segments and not gj.segments) else seg_tol
        if _geoms_connected(gi, gj, tol):
            groups.union(i, j)

    components: Dict[int, List[int]] = {}
    for idx in range(n):
        components.setdefault(groups.find(idx), []).append(idx)

    def feature_box(i: int) -> _CharBox:
        geom = geoms[i]
        radius = dot_diameter / 2.0 if geom.kind in ("L", "A", "P", "T", "B") else 0.0
        return _CharBox(*geom.bbox, (i,), radius, radius, radius, radius)

    return tuple(_union_boxes([feature_box(i) for i in items]) for items in components.values())


def _char_boxes_from_features(
    text: str,
    direction: str = "X",
    *,
    dot_diameter: float = DEFAULT_DOT_DIAMETER,
) -> Tuple[_CharBox, ...]:
    """按几何连通组件与主轴投影构建字符包围盒，并按排版方向有序排列。"""
    geoms = _parse_feature_geoms(text)
    if not geoms:
        return ()

    axis = (direction or "X").strip().upper()
    if axis not in ("X", "Y"):
        axis = "X"

    boxes = list(_connected_boxes(geoms, dot_diameter=dot_diameter))
    boxes = _merge_split_strokes(boxes, axis)
    if axis == "X":
        boxes.sort(key=lambda b: (b.xmin, b.ymin))
    else:
        boxes.sort(key=lambda b: (b.ymin, b.xmin))
    return tuple(boxes)


def _scale_box(
    box: _CharBox,
    ratio: float,
    *,
    x_anchor: Optional[float] = None,
    y_anchor: Optional[float] = None,
) -> _CharBox:
    ax = box.x if x_anchor is None else x_anchor
    ay = box.y if y_anchor is None else y_anchor
    return replace(
        box,
        xmin=ax + (box.xmin - ax) * ratio,
        xmax=ax + (box.xmax - ax) * ratio,
        ymin=ay + (box.ymin - ay) * ratio,
        ymax=ay + (box.ymax - ay) * ratio,
    )


def _group_uniform_scale(boxes: Sequence[_CharBox], target_height: float) -> float:
    """按组内正常全高基准字符计算整组统一缩放比，保护标点与大小写比例。"""
    candidates = [box for box in boxes if box.height > 1e-6]
    if not candidates:
        return 1.0
    ref = max(candidates, key=lambda b: (b.ink_height, b.height))
    ratio = scale_for_char(target_height, ref.height, ref.pad_bottom + ref.pad_top)
    if ratio is None or abs(ratio - 1.0) < 1e-6:
        return 1.0
    return round(ratio, 9)


def _safe_select_rect(
    box: _CharBox,
    boxes: Sequence[_CharBox],
    index: int,
    *,
    max_pad: Optional[float] = None,
) -> Tuple[float, float, float, float]:
    """为单字符计算安全的框选矩形，避免浮点舍入漏选边界，同时绝不跨入邻居字符。"""
    def phys(b: _CharBox) -> Tuple[float, float, float, float]:
        if max_pad is None:
            return b.ink_xmin, b.ink_xmax, b.ink_ymin, b.ink_ymax
        return (
            b.xmin - min(b.pad_left, max_pad),
            b.xmax + min(b.pad_right, max_pad),
            b.ymin - min(b.pad_bottom, max_pad),
            b.ymax + min(b.pad_top, max_pad),
        )

    def limit(pad: float, gap: float) -> float:
        return min(pad, max(_MIN_SELECT_PAD, gap * 0.3) if gap > 0 else 0.0)

    b_xmin, b_xmax, b_ymin, b_ymax = phys(box)
    pad_left = pad_right = pad_bottom = pad_top = _DEFAULT_SELECT_PAD
    for other_idx, other in enumerate(boxes):
        if other_idx == index:
            continue
        o_xmin, o_xmax, o_ymin, o_ymax = phys(other)
        left = b_xmin - o_xmax
        right = o_xmin - b_xmax
        bottom = b_ymin - o_ymax
        top = o_ymin - b_ymax
        if max(bottom, top) <= _DEFAULT_SELECT_PAD:
            if other.x < box.x:
                pad_left = limit(pad_left, left)
            elif other.x > box.x:
                pad_right = limit(pad_right, right)
        if max(left, right) <= _DEFAULT_SELECT_PAD:
            if other.y < box.y:
                pad_bottom = limit(pad_bottom, bottom)
            elif other.y > box.y:
                pad_top = limit(pad_top, top)
    return (
        b_xmin - pad_left,
        b_ymin - pad_bottom,
        b_xmax + pad_right,
        b_ymax + pad_top,
    )


def _plan_rearrange_moves(
    boxes: Sequence[_CharBox],
    direction: str,
    spacing: float,
) -> Tuple[Tuple[int, float], ...]:
    """计算每个字符相对当前包围盒的精确单次位移，并按防碰撞拓扑序返回 (index, delta)。"""
    if len(boxes) <= 1:
        return ()

    axis = direction.strip().upper()
    deltas: List[Tuple[int, float]] = []
    if axis == "X":
        prev_edge = boxes[0].ink_xmax
        for idx in range(1, len(boxes)):
            cur = boxes[idx]
            target_ink_xmin = prev_edge + spacing
            delta = target_ink_xmin - cur.ink_xmin
            prev_edge = target_ink_xmin + cur.ink_width
            if abs(delta) >= 1e-6:
                deltas.append((idx, delta))
    else:
        prev_edge = boxes[0].ink_ymax
        for idx in range(1, len(boxes)):
            cur = boxes[idx]
            target_ink_ymin = prev_edge + spacing
            delta = target_ink_ymin - cur.ink_ymin
            prev_edge = target_ink_ymin + cur.ink_height
            if abs(delta) >= 1e-6:
                deltas.append((idx, delta))

    # 数学防碰撞顺序：向左/下缩紧按升序先移，向右/上推开按降序先移。
    negatives = [(idx, d) for idx, d in deltas if d < 0]
    positives = list(reversed([(idx, d) for idx, d in deltas if d > 0]))
    return tuple(negatives + positives)
