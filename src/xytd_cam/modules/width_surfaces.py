"""Width surfaces."""

from __future__ import annotations

import math
from collections import defaultdict
from shapely.geometry import LineString, Point, Polygon

from .width_mesh import (
    _dot, _EPS, _MAX_SURFACE_PROJECTIONS, _MAX_SURFACE_SECTIONS, _offset, _pieces, _SURFACE_MIN_COS,
    _unit,
)


def _surface_edges(ring, reverse=False):
    """仅合并候选边上的共线分段，横截面始终用原铜面复核。"""
    # 给两侧边及闭合点各留浮点误差余量，避免旋转后拆成大量极短边。
    tol = _EPS / 4
    xy = list(ring.simplify(tol).coords)
    if reverse:
        xy.reverse()
    if len(xy) > 4 and LineString([xy[-2], xy[1]]).distance(Point(xy[0])) <= tol:
        xy = xy[1:-1] + xy[1:2]
    return [(a, b, _unit(a, b)) for a, b in zip(xy, xy[1:]) if math.dist(a, b) > _EPS]


def _surface_pairs(edges, diameter, holes):
    """按方向分组，沿两组边的角平分线扫描。只作保守粗筛，不限制线宽。"""
    if len(edges) <= 64:
        for i in range(len(edges)):
            for j in range(i + 1, len(edges)):
                if i not in holes or holes[i] != holes.get(j):
                    yield i, j
        return
    bins = defaultdict(list)
    for i, (_, _, (dx, dy)) in enumerate(edges):
        angle = math.atan2(dy, dx)
        bins[round(angle * 32 / math.pi)].append((angle, i))
    groups = sorted((min(g)[0], max(g)[0], g) for g in bins.values())
    limit = math.acos(_SURFACE_MIN_COS) + _EPS
    for k, (amin, amax, first) in enumerate(groups):
        for bmin, bmax, second in groups[k + 1:]:
            if bmax - amin < math.pi - limit or bmin - amax > math.pi + limit:
                continue
            angle = (amin + amax + bmin + bmax) / 4 - math.pi / 2
            axis = math.cos(angle), math.sin(angle)
            # 两边实际测量轴与分组轴的夹角不超过 delta。任意两点投影差
            # 的误差至多是包围盒对角线长乘 delta，均摊到两个区间。
            delta = (amax - amin + bmax - bmin) / 4
            margin = diameter * delta / 2 + _EPS
            events = []
            for side, group in enumerate((first, second)):
                for _, i in group:
                    a, b, _ = edges[i]
                    lo, hi = sorted((_dot(a, axis), _dot(b, axis)))
                    events.extend(((lo - margin, 0, side, i), (hi + margin, 1, side, i)))
            active = defaultdict(set), defaultdict(set)
            for _, end, side, i in sorted(events):
                hole = holes.get(i)
                if end:
                    active[side][hole].remove(i)
                    if not active[side][hole]:
                        del active[side][hole]
                    continue
                for other, indices in active[1 - side].items():
                    # 同一凸内孔两边之间没有铜，不枚举其大量相对弦。
                    if hole is not None and hole == other:
                        continue
                    for j in indices:
                        yield (i, j) if i < j else (j, i)
                active[side][hole].add(i)


def _surface_spans(poly, edges, holes):
    """按原边序保留精确重叠投影。候选过密时明确中止，避免二次方耗时。"""
    bounds = poly.bounds
    spans = defaultdict(list)
    count = 0
    pairs = _surface_pairs(edges, math.dist(bounds[:2], bounds[2:]), holes)
    for n, (i, j) in enumerate(pairs, 1):
        if n > _MAX_SURFACE_PROJECTIONS:
            return None
        a, b, d = edges[i]
        c, e, reverse = edges[j]
        if a == e or b == c or _dot(d, reverse) > -_SURFACE_MIN_COS:
            continue
        direction = _unit(reverse, d)
        lo = max(_dot(a, direction), _dot(e, direction))
        hi = min(_dot(b, direction), _dot(c, direction))
        if hi - lo <= _EPS:
            continue
        count += 1
        # 原来已完整检查的小轮廓继续穷尽所有候选。
        if len(edges) > 512 and count > _MAX_SURFACE_SECTIONS:
            return None
        spans[i].append((j, direction, lo, hi))
    return spans


def _surface_breaks(copper, start, end, w0, w1, direction):
    """投影条带内每块缺铜区的两端，防止中心截面漏掉偏置孔或跨孔计长。"""
    normal = -direction[1], direction[0]
    strip = Polygon([_offset(p, normal, sign * width / 2)
                     for p, width, sign in ((start, w0, -1), (end, w1, -1),
                                            (end, w1, 1), (start, w0, 1))])
    for gap in _pieces(strip.difference(copper)):
        if gap.geom_type == "Polygon":
            stations = [_dot(xy, direction) for xy in gap.exterior.coords]
            lo, hi = min(stations), max(stations)
            if gap.area > (hi - lo) * _EPS:
                yield lo
                yield hi


def _surface_expands(filled, bounds, beyond, normal, width):
    """两探点必须均在铜面内。任一超出包围盒即可排除，边界仍按原铜面判断。"""
    a = _offset(beyond, normal, -width * .7)
    b = _offset(beyond, normal, width * .7)
    x1, y1, x2, y2 = bounds
    if not (x1 <= a[0] <= x2 and y1 <= a[1] <= y2 and x1 <= b[0] <= x2 and y1 <= b[1] <= y2):
        return False
    return filled.covers(Point(a)) and filled.covers(Point(b))
