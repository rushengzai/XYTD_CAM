"""Char boxes."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .char_features import (
    DEFAULT_DOT_DIAMETER, _DEFAULT_SELECT_PAD, _FeatureGeom, _MIN_SELECT_PAD, _parse_feature_geoms,
    scale_for_char, VALID_DIRECTIONS,
)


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
