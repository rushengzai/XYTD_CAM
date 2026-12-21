"""字符编辑（char_edit）：将当前工作层选中文字重建为圆点阵列字符。

核心安全与工艺保障：
1. 实时校验活动工单/Step 并动态读取当前活动工作层（get_work_layer），杜绝连续框选串层。
2. 完整解析 Genesis ``info -d FEATURES``（剥离可选图元序号，提取线段起终点、弧段极值与轮廓顶点）。
3. 基于几何连通组件（Union-Find）与主轴投影重叠进行 X/Y 方向字符聚类，支持 0.8mm 密排与竖排文字。
4. 原字备份（orig）与打散换圆点（src -> stage）彻底分离，不叠加原文字、不建无用临时层。
5. 逐字符先清选区（sel_clear_feat）再精确框选与选区数量核验，分别单次缩放与防碰撞序精准位移重排。
6. 使用唯一隔离临时层名（origin_common.temporary_names），以 mode="cover" 精准删除原字，
   所有高危选区写命令均置于 isolated_layer_scope 内，收尾清理失败绝不返回 ok=True。
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from itertools import combinations
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.origin_common import require_active, temporary_names
from xytd_cam.modules.origin_translation import LayerSnapshot, layer_snapshot
from xytd_cam.ui.contracts import (
    CharEditContext,
    CharEditRequest,
    CharEditResult,
)

logger = logging.getLogger(__name__)

VALID_DIRECTIONS = ("X", "Y")
# 保留原有导入名，统一沿用请求契约的默认值。
DEFAULT_HEIGHT = CharEditRequest.height
DEFAULT_DOT_DIAMETER = CharEditRequest.dot_diameter
DEFAULT_SPACING = CharEditRequest.spacing

_TEMP_KINDS = ("cesrc", "cestg", "ceorg")
_FEATURE_LINE_RE = re.compile(r"^\s*(?:#\d+\s+#?|#)([A-Za-z]{1,2})\b(.*)$")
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
    if dot_diameter > height:
        return "字符 D 码不能大于字符高度。"
    if not math.isfinite(spacing) or spacing < 0:
        return "字符间距不能为负数。"
    if (direction or "").strip().upper() not in VALID_DIRECTIONS:
        return "字符方向只能是 X 或 Y。"
    return None


def scale_for_char(target_height: float, measured_height: float) -> Optional[float]:
    """按目标高度 / 单字符实测高度计算缩放比；实测无效时返回 None。"""
    if (
        not math.isfinite(target_height)
        or target_height <= 0
        or not math.isfinite(measured_height)
        or measured_height <= 1e-6
    ):
        return None
    ratio = target_height / measured_height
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


def parse_feature_points(text: str) -> Tuple[Tuple[float, float], ...]:
    """从 Genesis ``info -d FEATURES`` 抽取所有图元的几何坐标点（自动剥离行号）。"""
    points: List[Tuple[float, float]] = []
    for geom in _parse_feature_geoms(text):
        points.extend(geom.points)
    return tuple(points)


def bounds_of(points: Iterable[Tuple[float, float]]) -> Optional[Tuple[float, float, float, float]]:
    """返回 (xmin, xmax, ymin, ymax)；无点时返回 None。"""
    pts = tuple(points)
    if not pts:
        return None
    return _bbox_from_points(pts)


@dataclass(frozen=True)
class _CharBox:
    xmin: float
    xmax: float
    ymin: float
    ymax: float
    members: Tuple[int, ...] = ()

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
        current = [
            _CharBox(
                min(item.xmin for item in items),
                max(item.xmax for item in items),
                min(item.ymin for item in items),
                max(item.ymax for item in items),
                tuple(i for item in items for i in item.members),
            )
            for items in grouped.values()
        ]
    return current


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
    if axis not in VALID_DIRECTIONS:
        axis = "X"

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

    boxes = [
        _CharBox(
            min(geoms[i].bbox[0] for i in items),
            max(geoms[i].bbox[1] for i in items),
            min(geoms[i].bbox[2] for i in items),
            max(geoms[i].bbox[3] for i in items),
            tuple(items),
        )
        for items in components.values()
    ]
    boxes = _merge_split_strokes(boxes, axis)
    if axis == "X":
        boxes.sort(key=lambda b: (b.xmin, b.ymin))
    else:
        boxes.sort(key=lambda b: (b.ymin, b.xmin))
    return tuple(boxes)


def _scale_box(box: _CharBox, ratio: float) -> _CharBox:
    half_w = box.width * ratio / 2.0
    half_h = box.height * ratio / 2.0
    return _CharBox(box.x - half_w, box.x + half_w, box.y - half_h, box.y + half_h, box.members)


def _safe_select_rect(
    box: _CharBox,
    boxes: Sequence[_CharBox],
    index: int,
) -> Tuple[float, float, float, float]:
    """为单字符计算安全的框选矩形，避免浮点舍入漏选边界，同时绝不跨入邻居字符。"""
    pad_left = pad_right = pad_bottom = pad_top = _DEFAULT_SELECT_PAD
    for other_idx, other in enumerate(boxes):
        if other_idx == index:
            continue
        y_near = not (other.ymax + _DEFAULT_SELECT_PAD < box.ymin or other.ymin - _DEFAULT_SELECT_PAD > box.ymax)
        x_near = not (other.xmax + _DEFAULT_SELECT_PAD < box.xmin or other.xmin - _DEFAULT_SELECT_PAD > box.xmax)
        if y_near:
            if other.xmax <= box.xmin:
                gap = box.xmin - other.xmax
                pad_left = min(pad_left, max(_MIN_SELECT_PAD, gap * 0.3))
            elif other.xmin >= box.xmax:
                gap = other.xmin - box.xmax
                pad_right = min(pad_right, max(_MIN_SELECT_PAD, gap * 0.3))
        if x_near:
            if other.ymax <= box.ymin:
                gap = box.ymin - other.ymax
                pad_bottom = min(pad_bottom, max(_MIN_SELECT_PAD, gap * 0.3))
            elif other.ymin >= box.ymax:
                gap = other.ymin - box.ymax
                pad_top = min(pad_top, max(_MIN_SELECT_PAD, gap * 0.3))
    return (
        box.xmin - pad_left,
        box.ymin - pad_bottom,
        box.xmax + pad_right,
        box.ymax + pad_top,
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
        prev_edge = boxes[0].xmax
        for idx in range(1, len(boxes)):
            cur = boxes[idx]
            target_xmin = prev_edge + spacing
            delta = target_xmin - cur.xmin
            prev_edge = target_xmin + cur.width
            if abs(delta) >= 1e-6:
                deltas.append((idx, delta))
    else:
        prev_edge = boxes[0].ymax
        for idx in range(1, len(boxes)):
            cur = boxes[idx]
            target_ymin = prev_edge + spacing
            delta = target_ymin - cur.ymin
            prev_edge = target_ymin + cur.height
            if abs(delta) >= 1e-6:
                deltas.append((idx, delta))

    # 数学防碰撞顺序：向左/下缩紧按升序先移，向右/上推开按降序先移。
    negatives = [(idx, d) for idx, d in deltas if d < 0]
    positives = list(reversed([(idx, d) for idx, d in deltas if d > 0]))
    return tuple(negatives + positives)


def _parse_count(raw: str) -> int:
    try:
        return int(str(raw).strip())
    except (ValueError, TypeError):
        return 0


def _retained_features(original: LayerSnapshot, selected: LayerSnapshot) -> LayerSnapshot:
    """有重叠同形图元且仅选中其中一部分时，cover 无法唯一确定原字。"""
    available = Counter(original.geometry)
    remove = Counter(selected.geometry)
    if any(available[item] != count for item, count in remove.items()):
        raise RuntimeError("原字选区与工作层不一致或包含无法区分的重叠图元。")
    kept = tuple(item for item in original.geometry if item not in remove)
    return LayerSnapshot(len(kept), kept)


class CharEditService:
    """字符编辑后端：安全操作 Genesis 当前活动工作层选区。"""

    def __init__(
        self,
        client: GenesisClient,
        job: Optional[str] = None,
        step: Optional[str] = None,
    ) -> None:
        self._client = client
        self._job = job
        self._step = step

    def load_context(self, step: Optional[str] = None) -> CharEditContext:
        client = self._client
        job, active_step = client.resolve_context(
            self._job,
            step or self._step,
            error_message="未检测到 Genesis 环境变量 JOB/STEP，请在 Genesis 编辑器中运行此程序。",
        )
        resolved_step, steps = GenesisClient.resolve_step_context(
            client, job, active_step, preferred=step or "",
        )
        layers = client.list_layers(job)
        status_w, raw_work = client.com("get_work_layer")
        work_layer = raw_work.strip() if status_w == "0" else ""
        if work_layer:
            name_map = {layer.name.casefold(): layer.name for layer in layers}
            work_layer = name_map.get(work_layer.casefold(), work_layer)
        status_c, raw_count = client.com("get_select_count")
        selected = _parse_count(raw_count) if status_c == "0" else 0
        return CharEditContext(
            job=job,
            step=resolved_step,
            layers=tuple(layers),
            steps=tuple(steps),
            work_layer=work_layer,
            selected_count=selected,
        )

    def _create_temp_layer(self, layer: str) -> None:
        self._client.checked_com(
            "create_layer",
            ins_layer="",
            layer=layer,
            context="misc",
            polarity="positive",
            type="signal",
        )

    def _copy_layer(self, source: str, target: str) -> None:
        """将 source 层全部图元复制到 target 层，退出时取消 source 影响态。"""
        com = self._client.checked_com
        com("clear_layers")
        com("affected_layer", affected="no", mode="all")
        com("affected_layer", affected="yes", mode="single", name=source)
        com("sel_clear_feat")
        if com("get_affect_layer").strip().casefold() != source.casefold():
            raise RuntimeError(f"无法确认复制源层 {source}，已停止操作。")
        com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
        com("affected_layer", affected="no", mode="single", name=source)

    def _allocate_temp_layers(self, job: str) -> Tuple[str, str, str]:
        src, stage, orig = temporary_names(self._client, job, _TEMP_KINDS)
        return src, stage, orig

    def _select_single_box(
        self,
        box: _CharBox,
        boxes: Sequence[_CharBox],
        index: int,
        stage_desc: str,
    ) -> None:
        com = self._client.checked_com
        xmin, ymin, xmax, ymax = _safe_select_rect(box, boxes, index)
        com("sel_clear_feat")
        com("filter_area_strt")
        com("filter_area_xy", x=round(xmin, 6), y=round(ymin, 6))
        com("filter_area_xy", x=round(xmax, 6), y=round(ymax, 6))
        com(
            "filter_area_end",
            filter_name="popup",
            operation="select",
            inside_area="yes",
            intersect_area="no",
            area_type="rectangle",
        )
        selected = _parse_count(com("get_select_count"))
        if selected != len(box.members):
            raise RuntimeError(
                f"第 {index + 1} 个字符{stage_desc}选区不符（预期 {len(box.members)}，实际 {selected}），已中止。"
            )

    def _require_isolated(self, job: str, step: str, layer: str) -> None:
        require_active(self._client, job, step)
        work, affected = self._client.get_editor_layer_state(strict=True)
        if work.casefold() != layer.casefold() or tuple(n.casefold() for n in affected) != (layer.casefold(),):
            raise RuntimeError(f"工作层或影响层与 {layer} 不符，已停止操作。")

    def _snapshot(self, base: str, layer: str, selected: Optional[int] = None) -> LayerSnapshot:
        entity = f"{base}/{layer}"
        args = f"-t layer -e {entity} -d FEATURES"
        if selected is not None:
            args += " -o select"
        snapshot = layer_snapshot(self._client.do_info_text(args, units="mm"), entity)
        if selected is None:
            hist = self._client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
            selected = hist.get("gFEAT_HISTtotal")
        if str(snapshot.count) != str(selected):
            raise RuntimeError(f"{entity} 图元数量与回读不一致，已停止操作。")
        return snapshot

    def _arrange(self, request: CharEditRequest, stage: str, boxes: Tuple[_CharBox, ...],
                 source: LayerSnapshot, errors: List[str]) -> LayerSnapshot:
        """先缩小、后移位、最后放大。各次框选只覆盖当前字符的实际位置。"""
        client = self._client
        com = client.checked_com
        axis = request.direction.strip().upper()
        ratios = [scale_for_char(request.height, box.height) or 1.0 for box in boxes]
        ratios = [round(r, 9) if abs(r - 1.0) >= 1e-6 else 1.0 for r in ratios]
        final_sizes = [_scale_box(box, r) for box, r in zip(boxes, ratios)]
        moves = _plan_rearrange_moves(final_sizes, axis, request.spacing)
        current = list(boxes)
        if sum(len(box.members) for box in boxes) != source.count:
            raise RuntimeError("无法将打散图元逐一归属到字符，已中止。")
        expected = list(source.geometry)
        with client.isolated_layer_scope(
            stage, work_layer=stage, clear_selection=True, restore_state=False, errors=errors,
        ):
            self._require_isolated(request.job.strip(), request.step.strip(), stage)
            com("filter_reset", filter_name="popup")
            for enlarging in (False, True):
                if enlarging:
                    for idx, delta in moves:
                        box = current[idx]
                        self._select_single_box(box, current, idx, "重排")
                        dx = round(delta, 6) if axis == "X" else 0
                        dy = round(delta, 6) if axis == "Y" else 0
                        com("sel_move", dx=dx, dy=dy)
                        current[idx] = _CharBox(box.xmin + dx, box.xmax + dx,
                                                box.ymin + dy, box.ymax + dy, box.members)
                for idx, ratio in enumerate(ratios):
                    if ratio == 1 or (ratio > 1) != enlarging:
                        continue
                    box = current[idx]
                    self._select_single_box(box, current, idx, "缩放")
                    com("sel_transform", mode="anchor", oper="scale", duplicate="no",
                        x_anchor=round(box.x, 6), y_anchor=round(box.y, 6), angle=0,
                        x_scale=ratio, y_scale=ratio, x_offset=0, y_offset=0)
                    current[idx] = _scale_box(box, ratio)
            com("sel_clear_feat")
            com("filter_reset", filter_name="popup")

        # 以原始笔画归属独立推算目标坐标，数量相同也不能放过串字、断笔或静默失败。
        for old, new, ratio in zip(boxes, current, ratios):
            for index in old.members:
                signature, coords = source.geometry[index]
                transformed = tuple(
                    new.y + (v - old.y) * ratio if i % 2 else new.x + (v - old.x) * ratio
                    for i, v in enumerate(coords)
                )
                expected[index] = (signature, transformed)
        return LayerSnapshot(len(expected), tuple(expected))

    def run(self, request: CharEditRequest) -> CharEditResult:
        job = (request.job or "").strip()
        step = (request.step or "").strip()
        if not (job and step):
            return CharEditResult(False, message="请提供有效的工单与 Step。")

        error = validate_params(request.height, request.dot_diameter, request.spacing, request.direction)
        if error:
            return CharEditResult(False, work_layer=(request.work_layer or "").strip(), message=error)

        direction = request.direction.strip().upper()
        symbol = dot_symbol(request.dot_diameter)
        client = self._client
        com = client.checked_com
        cleanup_errors: List[str] = []
        created_temps: List[str] = []
        replacement_pending = False
        work = ""
        processed = 0

        try:
            # 1) 实时校验活动工单/Step 并动态读取当前活动工作层（彻底杜绝连续框选串层）。
            live_job, live_step = client.get_active_context(live=True)
            if (live_job.casefold(), live_step.casefold()) != (job.casefold(), step.casefold()):
                return CharEditResult(
                    False,
                    work_layer="",
                    message=(
                        f"活动料号或 Step 已切换（当前为 {live_job}/{live_step}，"
                        f"窗体为 {job}/{step}），已停止操作，请刷新或切回对应 Step。"
                    ),
                )

            raw_work = com("get_work_layer").strip()
            if not raw_work:
                return CharEditResult(
                    False,
                    work_layer="",
                    message="未检测到当前活动工作层，请先在 Genesis 设定工作层并选中文字。",
                )

            layer_map = {layer.name.casefold(): layer.name for layer in client.list_layers(job)}
            work = layer_map.get(raw_work.casefold(), "")
            if not work:
                return CharEditResult(
                    False,
                    work_layer=raw_work,
                    message=f"当前活动工作层 {raw_work} 不在料号 {job} 矩阵中，请刷新后重试。",
                )

            # 2) 在不破坏用户选区的前提下校验选区数量。
            selected = _parse_count(com("get_select_count"))
            if selected <= 0:
                return CharEditResult(
                    False,
                    work_layer=work,
                    message=f"工作层 {work} 当前未选中任何文字，请先在 Genesis 中框选一组文字。",
                )

            # 3) 分配独立临时层名（src / stage / orig，绝不使用固定前缀，也无无用 unit 死层）。
            src, stage, orig = self._allocate_temp_layers(job)
            base = f"{job}/{step}"

            with client.metric_units(cleanup_errors):
                with client.preserve_editor_state(
                    cleanup_errors, guard=lambda: require_active(client, job, step), strict_snapshot=True,
                ):
                    try:
                        original = self._snapshot(base, work)
                        selected_copy = self._snapshot(base, work, selected)
                        retained = _retained_features(original, selected_copy)
                        # 4) 先创建临时层（此步前绝不 clear_layers，保留用户在 Genesis 框选的选区）。
                        for temp_layer in (src, stage, orig):
                            self._create_temp_layer(temp_layer)
                            created_temps.append(temp_layer)

                        # 5) 首次复制：直接将用户框选选区复制到 src；再将未打散原字备份到 orig。
                        #    严禁将未打散原字拷入 stage！
                        require_active(client, job, step)
                        if (com("get_work_layer").strip().casefold() != work.casefold()
                                or _parse_count(com("get_select_count")) != selected):
                            raise RuntimeError("工作层或选区已变化，已停止复制。")
                        com("sel_copy_other", dest="layer_name", target_layer=src, invert="no", size=0)
                        if not selected_copy.matches(self._snapshot(base, src)):
                            raise RuntimeError("选区复制不一致，已停止加工。")
                        self._copy_layer(src, orig)

                        # 6) 在隔离作用域内对 src 打散并换圆点符号，再将干净圆点图元唯一一次拷入 stage。
                        with client.isolated_layer_scope(
                            src, work_layer=src, clear_selection=True, restore_state=False,
                            errors=cleanup_errors,
                        ):
                            self._require_isolated(job, step, src)
                            com("sel_break")
                            com("sel_change_sym", symbol=symbol, reset_angle="no")
                        self._copy_layer(src, stage)

                        # 7) 读取 stage 图元并按几何连通与排版方向聚类得到有序字符包围盒。
                        feature_text = client.do_info_text(
                            f"-t layer -e {job}/{step}/{stage} -d FEATURES",
                            units="mm",
                        )
                        boxes = _char_boxes_from_features(
                            feature_text,
                            direction=direction,
                            dot_diameter=request.dot_diameter,
                        )
                        if not boxes:
                            raise RuntimeError("未能从打散后的选中文字读取有效图元坐标，无法重建字符。")
                        processed = len(boxes)

                        # 8) 按原始笔画归属排版，复核临时层和原字备份后才进入替换阶段。
                        source = layer_snapshot(feature_text, stage)
                        if not source.count or not source.matches(self._snapshot(base, src)):
                            raise RuntimeError("打散图元与排版副本不一致，已中止。")
                        expected = self._arrange(request, stage, boxes, source, cleanup_errors)
                        product = self._snapshot(base, stage)
                        if cleanup_errors or not expected.matches(product):
                            raise RuntimeError("排版后笔画、尺寸或位置复核失败，原字未删除。")
                        require_active(client, job, step)
                        if not selected_copy.matches(self._snapshot(base, orig)):
                            raise RuntimeError("原字备份已变化，已停止替换。")

                        # 9) 在 work 隔离作用域内以 orig 精准匹配（mode="cover"）选中并核验原文字，再删旧写新。
                        with client.isolated_layer_scope(
                            work, work_layer=work, clear_selection=True, restore_state=False,
                            errors=cleanup_errors,
                        ):
                            com(
                                "sel_ref_feat",
                                layers=orig,
                                use="filter",
                                mode="cover",
                                pads_as="shape",
                                f_types="line;pad;surface;arc;text",
                                polarity="positive;negative",
                                include_syms="",
                                exclude_syms="",
                            )
                            matched = _parse_count(com("get_select_count"))
                            if matched <= 0:
                                raise RuntimeError(
                                    f"在工作层 {work} 未精准匹配到原文字（0 图元），已中止删除与写回，原图形未改动。"
                                )
                            if (matched != selected
                                    or not selected_copy.matches(self._snapshot(base, work, matched))
                                    or not original.matches(self._snapshot(base, work))):
                                raise RuntimeError("工作层或匹配原字与初始选区不一致，已中止删除。")
                            self._require_isolated(job, step, work)
                            if _parse_count(com("get_select_count")) != matched:
                                raise RuntimeError("工作层或选区已变化，已中止删除。")
                            replacement_pending = True
                            com("sel_delete")
                        require_active(client, job, step)
                        if (cleanup_errors or not retained.matches(self._snapshot(base, work))
                                or not product.matches(self._snapshot(base, stage))):
                            raise RuntimeError("删旧后工作层或加工层复核失败，已停止写回。")
                        self._copy_layer(stage, work)
                        require_active(client, job, step)
                        final = LayerSnapshot(retained.count + product.count, retained.geometry + product.geometry)
                        if not final.matches(self._snapshot(base, work)):
                            raise RuntimeError("写回图元与预期不一致。")
                        replacement_pending = False
                    finally:
                        if replacement_pending:
                            created_temps.remove(orig)
                            cleanup_errors.append(
                                f"{base}/{work} 写回未确认，已保留原字备份 {orig}，请人工核对恢复，不要重复执行。"
                            )
                        if created_temps:
                            try:
                                require_active(client, job, step)
                                cleanup_errors.extend(
                                    client.delete_layers_quietly(created_temps, known_existing=created_temps)
                                )
                            except (RuntimeError, ValueError, OSError, EOFError) as exc:
                                cleanup_errors.append(f"请核对临时层 {'、'.join(created_temps)}：{exc}")

                com("zoom_refresh")
        except Exception as exc:
            logger.exception("字符编辑失败")
            notes = tuple(cleanup_errors)
            suffix = f"\n收尾清理异常：{'；'.join(notes)}" if notes else ""
            return CharEditResult(
                False,
                work_layer=work,
                processed_chars=processed,
                symbol=symbol,
                message=f"字符编辑失败：{exc}{suffix}",
                cleanup_notes=notes,
            )

        if cleanup_errors:
            notes = tuple(cleanup_errors)
            logger.warning("字符编辑收尾清理未完成：%s", "；".join(notes))
            return CharEditResult(
                False,
                work_layer=work,
                processed_chars=processed,
                symbol=symbol,
                message=f"字符已写入 {work}，但收尾清理未完成，请核对临时层与编辑器状态：{'；'.join(notes)}",
                cleanup_notes=notes,
            )

        return CharEditResult(
            True,
            work_layer=work,
            processed_chars=processed,
            symbol=symbol,
            message=f"字符编辑完成（{work}），已处理 {processed} 个字符，圆点符号 {symbol}。",
        )
