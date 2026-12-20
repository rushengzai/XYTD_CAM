"""从最终铜面取横截面。原始线和弧只提供走向，不直接作为宽度结果。"""
from __future__ import annotations

import math
import warnings
from collections import defaultdict
from dataclasses import replace
from typing import NamedTuple

from .line_geometry import Finding
from shapely.errors import ShapelyDeprecationWarning, ShapelyError
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import nearest_points, unary_union
from shapely.strtree import STRtree
from shapely.prepared import prep


_EPS = 1e-9
_SURFACE_MIN_COS = .90
_MAX_SURFACE_PROJECTIONS = 1_000_000
_MAX_SURFACE_SECTIONS = 20_000


def _index(geoms):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ShapelyDeprecationWarning)
        return STRtree(geoms)


def _pieces(g):
    if g.is_empty:
        return
    if hasattr(g, "geoms"):
        for part in g.geoms:
            yield from _pieces(part)
    else:
        yield g


def _unit(a, b):
    length = math.dist(a, b)
    return (b[0] - a[0]) / length, (b[1] - a[1]) / length


def _offset(p, d, t):
    return p[0] + t * d[0], p[1] + t * d[1]


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _axis(path):
    return _unit(path.coords[0], path.coords[-1])


def _regular(items):
    distances = sorted(set(round(x, 7) for x in items))
    steps = [b - a for a, b in zip(distances, distances[1:])]
    return len(steps) >= 2 and min(steps) > 0 and max(steps) <= min(steps) * 1.05


class _Mesh(set):
    """集合只收录完整网格图元。跨越出口的图元另存从其起点量起的网格区间。"""
    def __init__(self):
        super().__init__()
        self.partial = {}
        self.exits = []

    def leads(self, f):
        if f.index not in self.partial:
            yield f
            return
        lo, hi = self.partial[f.index]
        # 只截取供测量的轴线，保留原始铜面、图元编号和网络。
        if lo > _EPS:
            yield replace(f, path=LineString([f.path.coords[0], f.path.interpolate(lo)]))
        if hi < f.path.length - _EPS:
            yield replace(f, path=LineString([f.path.interpolate(hi), f.path.coords[-1]]))


def _mesh(features, neighbours):
    """要求两组等距平行线交叉，且存在完整的至少 2×2 个重复闭合网孔。"""
    # 一条网格边可能在每个交点被拆分。先沿同方向、同宽的公共端点串接。
    members = defaultdict(list)
    merged = {}
    seen = set()
    axes = {}
    for f in features:
        if f.kind == "L" and f.path and f.path.length > _EPS and f.geom.covers(f.path):
            axes[f.index] = _axis(f.path)
    for f in features:
        if f.index not in axes or f.index in seen:
            continue
        group = [f]
        seen.add(f.index)
        axis = axes[f.index]
        for current in group:
            for other in neighbours(current):
                if other.index not in axes or other.index in seen or abs(other.width - f.width) > _EPS:
                    continue
                if abs(_dot(axis, axes[other.index])) < 1 - 1e-12:
                    continue
                if current.path.distance(other.path) <= _EPS:
                    group.append(other)
                    seen.add(other.index)
        for member in group:
            merged[member.index] = f.index
            members[f.index].append(member)
    crossings = defaultdict(dict)
    for f in features:
        if f.index not in axes:
            continue
        for other in neighbours(f):
            if (other.index <= f.index or other.index not in axes
                    or abs(other.width - f.width) > _EPS):
                continue
            if abs(_dot(axes[f.index], axes[other.index])) > 0.95:
                continue
            point = f.path.intersection(other.path)
            # 旋转后的端点与相交轴线可能只差浮点舍入量。
            if point.is_empty and f.path.distance(other.path) <= _EPS:
                point = nearest_points(f.path, other.path)[0]
            if point.geom_type == "Point" and not point.is_empty:
                i, j = merged[f.index], merged[other.index]
                xy = point.coords[0]
                crossings[i][j] = _dot(xy, axes[i])
                crossings[j][i] = _dot(xy, axes[j])
    grid = set()
    suspect = set()
    for i, row in crossings.items():
        if len(row) < 3 or i in grid:
            continue
        common = set.intersection(*(set(crossings[j]) for j in row))
        if len(common) < 3:
            continue
        group = common.union(row)
        if all(_regular(crossings[j].values()) for j in group):
            grid.update(group)
        else:
            suspect.update(group)

    # 网格出口上延续的独立同宽引线仍然是有效走线。
    confirmed = _Mesh()
    for group in grid:
        values = [x for j, x in crossings[group].items() if j in grid]
        lo, hi = min(values), max(values)
        for member in members[group]:
            a, b = (_dot(pt, axes[group]) for pt in member.path.coords)
            start, end = (lo - a, hi - a) if b > a else (a - hi, a - lo)
            length = member.path.length
            # 分段出口也需要在外露的连续直边上标记网格终点。
            if _EPS < start <= length + _EPS:
                confirmed.exits.append((member.geom, member.path.interpolate(min(length, start))))
            if -_EPS <= end < length - _EPS:
                confirmed.exits.append((member.geom, member.path.interpolate(max(0., end))))
            start, end = max(0., start), min(length, end)
            if end - start <= _EPS:
                continue
            if start <= _EPS and end >= length - _EPS:
                confirmed.add(member.index)
            else:
                confirmed.partial[member.index] = (start, end)
    uncertain = {member.index for group in suspect - grid for member in members[group]}
    return confirmed, uncertain


class _Strip(NamedTuple):
    path: LineString
    value: float
    category: str
    kind: str = "width"
    note: str = ""


def _cuts(path, near, half, index=None):
    """用两侧边缘和轴线与相邻铜的交点分段，保留任意短的独立段。"""
    length = path.length
    stations = {0., length}

    def add_straight(line, a, b):
        for geom in (index.query(line) if index else near):
            for piece in _pieces(line.intersection(geom)):
                coords = piece.coords
                for xy in (coords[0], coords[-1]):
                    # 仅精确重合的直线端点可直接取里程。平移后的侧边用自身长度。
                    if xy != a:
                        stations.add(line.length if xy == b else line.project(Point(xy)))

    if len(path.coords) == 2:
        a, b = path.coords
        add_straight(path, a, b)
        dx, dy = _unit(a, b)
        for side in (half, -half):
            # 仅接触侧边的图元也会改变截面，不能沿用轴线命中的集合。
            endpoints = [_offset(p, (-dy, dx), side) for p in (a, b)]
            add_straight(LineString(endpoints), *endpoints)
    else:
        # 弧的细分点只控制绘制误差。仅在两侧铜边接触关系改变处切分，
        # 不能把每条离散弦都当成一次独立测量。
        for geom in near:
            for shape in (geom, geom.buffer(half, resolution=4)):
                for piece in _pieces(path.intersection(shape)):
                    coords = piece.coords
                    for xy in (coords[0], coords[-1]):
                        stations.add(path.project(Point(xy)))
    return sorted(stations)


def _sections(copper, center, direction, reach):
    normal = -direction[1], direction[0]
    ray = LineString([_offset(center, normal, -reach), _offset(center, normal, reach)])
    for piece in _pieces(ray.intersection(copper)):
        if piece.geom_type != "LineString":
            continue
        yield sorted(ray.project(Point(p)) - reach for p in (piece.coords[0], piece.coords[-1]))


def _section(copper, center, direction, reach, anchor=0.):
    for ends in _sections(copper, center, direction, reach):
        if ends[0] < anchor < ends[1] and max(abs(e) for e in ends) < reach - _EPS:
            return ends
    return None


def _notch_stations(geom, path, axis, half):
    """原走线带内的顶点投影。侧边与轴线的交点无法覆盖偏心缺口和渐变尖端。"""
    start = path.coords[0]
    length = path.length
    for poly in _pieces(geom):
        for ring in [poly.exterior] + list(poly.interiors):
            for xy in ring.coords:
                if axis:
                    delta = xy[0] - start[0], xy[1] - start[1]
                    # 斜向走线的浮点误差可能让侧边与切口肩点不再精确相交。
                    if abs(_dot(delta, (-axis[1], axis[0]))) > half + _EPS:
                        continue
                    t = _dot(delta, axis)
                else:
                    vertex = Point(xy)
                    if path.distance(vertex) >= half - _EPS:
                        continue
                    t = path.project(vertex)
                if _EPS < t < length - _EPS:
                    yield t


def _remaining(owner, copper, center, direction, reach, half):
    """只从连到相邻图元的原线余铜出发，沿法线量到最终铜边。"""
    anchors = [(a + b) / 2 for a, b in _sections(owner, center, direction, reach)
               if min(half, b) - max(-half, a) > _EPS]
    spans = [(a, b) for a, b in _sections(copper, center, direction, reach)
             if any(a < x < b for x in anchors)]
    if not spans:
        return None, False
    a, b = min(spans, key=lambda edges: edges[1] - edges[0])
    if max(abs(a), abs(b)) >= reach - _EPS:
        return None, False
    return (a, b), len(spans) > 1


def _cut_strips(segment, width, category, profile, ambiguous, slope=0.):
    """先把中心移到余铜内，再按 Profile 截取。裁剪边不作为新铜边。"""
    visible = segment.intersection(profile) if profile is not None else segment
    for part in _pieces(visible):
        if part.length <= _EPS:
            continue
        if ambiguous:
            yield _Strip(part, width, category, "review", "负片切口存在多条余铜路径")
        elif abs(slope) > _EPS:
            pos = part.coords[0 if slope > 0 else -1]
            t = segment.project(Point(pos), normalized=True)
            value = width + slope * (2 * t - 1)
            if value > _EPS:
                yield _Strip(LineString([pos, pos]), value, category)
        else:
            yield _Strip(part, width, category)


def _strokes(f, near, profile, cache):
    if not near or not f.path or f.path.length <= _EPS or f.width <= 0:
        return
    half = f.width / 2
    key = frozenset([f.index] + [other.index for other in near])
    if key not in cache:
        cache[key] = unary_union([f.geom] + [other.geom for other in near])
    copper = cache[key]
    axis = _axis(f.path) if f.kind == "L" else None
    intact = f.geom.covers(f.path)
    stations = set(_notch_stations(f.geom, f.path, axis, half)) if axis or not intact else set()
    owner = None
    if stations or not intact:
        # 一根线被完全切断后，各残段独立判断，不能把单独留下的碎铜当成走线。
        connected = [part for part in _pieces(f.geom) if any(part.intersects(g.geom) for g in near)]
        if not connected:
            return
        owner = unary_union(connected)
        stations.update(_notch_stations(copper, f.path, axis, half))
    active = f.path.intersection(profile) if profile is not None and owner is None else f.path
    parallel, other_copper = [], []
    for other in near:
        if (axis and other.kind == "L" and other.path and other.path.length > _EPS
                and abs(_dot(_axis(other.path), axis)) > 0.999999):
            parallel.append(other)
        else:
            other_copper.append(other.geom)
    bundle = None
    if parallel:
        group = frozenset([f.index] + [g.index for g in parallel])
        if group not in cache:
            cache[group] = unary_union([f.geom] + [g.geom for g in parallel])
        bundle = cache[group]
    reach = f.width * 1.5 + sum(g.width for g in parallel)
    # 单侧被大铜面覆盖时，不把另一侧的裸露边缘当成独立细线。
    for path in _pieces(active):
        if path.length <= _EPS:
            continue
        adjacent = [g.geom for g in near]
        if owner is None or not axis:
            adjacent.append(f.geom)
        cuts = _cuts(path, adjacent, half)
        if stations:
            cuts = sorted(stations.union(cuts))
        for lo, hi in zip(cuts, cuts[1:]):
            if hi - lo <= _EPS:
                continue
            distance = (lo + hi) / 2
            point = path.interpolate(distance)
            # 完整走线可先排除已覆盖的区间。切口必须等取到偏移后的余铜中心。
            if owner is None and (not f.geom.covers(point) or any(g.covers(point) for g in other_copper)):
                continue
            a, b = path.interpolate(lo).coords[0], path.interpolate(hi).coords[0]
            if f.kind == "A":
                step = min((hi - lo) / 3, 0.000001)
                tangent = (path.interpolate(distance - step).coords[0],
                           path.interpolate(distance + step).coords[0])
                if math.dist(*tangent) <= _EPS:
                    continue
                d = _unit(*tangent)
            else:
                d = _unit(a, b)
            center = point.coords[0]
            normal = -d[1], d[0]
            ambiguous = False
            anchor = 0.
            if owner is not None:
                edges, ambiguous = _remaining(owner, copper, center, d, reach, half)
                if not edges:
                    continue
                anchor = sum(edges) / 2
                point = Point(_offset(center, normal, anchor))
                if any(g.covers(point) for g in other_copper):
                    continue
            if owner is None:
                edges = _section(copper, center, d, reach)
                if not edges:
                    continue
            width = edges[1] - edges[0]
            if width > f.width + max(1e-7, f.width * 1e-4):
                if not parallel:
                    continue
                merged = edges if bundle is copper else _section(bundle, center, d, reach, anchor)
                if not merged or any(abs(x - y) > _EPS for x, y in zip(edges, merged)):
                    continue
            offset = sum(edges) / 2
            coords = (a, center, b) if f.kind == "A" else (a, b)
            segment = LineString([_offset(p, normal, offset) for p in coords])
            category = f.symbol if width <= f.width + _EPS else "组合线路"
            if owner is None:
                if profile is None or profile.covers(segment.interpolate(0.5, normalized=True)):
                    yield _Strip(segment, width, category)
                continue
            slope = 0.
            if axis and width < f.width - _EPS and not ambiguous:
                # 两个相邻顶点投影之间的铜边是直线。用区间内的截面外推单侧极限，
                # 避免在垂直台阶上直接截到相邻的宽铜。
                quarter = _offset(center, d, (lo - hi) / 4)
                left, multiple = _remaining(owner, copper, quarter, d, reach, half)
                if left and not multiple:
                    slope = 2 * (width - (left[1] - left[0]))
                    shift = 2 * (offset - (left[0] + left[1]) / 2)
                    segment = LineString([_offset(a, normal, offset - shift),
                                          _offset(b, normal, offset + shift)])
            yield from _cut_strips(segment, width, category, profile, ambiguous, slope)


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


def _surface_candidates(surface, near, profile, incomplete):
    """查找朝向相反的两侧边界，在重叠投影区复核完整横截面和端部扩张。"""
    adjacent = [f.geom for f in near]
    pads = [f.geom for f in near if f.kind == "P"]
    # 邻接图元较多时复用空间索引，少量图元直接遍历。索引只筛包围盒。
    near_index = _index(adjacent) if len(adjacent) > 8 else None
    pad_index = near_index if len(pads) == len(adjacent) else None
    if pad_index is None and len(pads) > 8:
        pad_index = _index(pads)
    copper = None
    for poly in _pieces(surface.geom):
        if poly.geom_type != "Polygon":
            continue
        edges, holes = [], {}
        exterior_ccw = poly.exterior.is_ccw
        for index, ring in enumerate([poly.exterior] + list(poly.interiors)):
            start = len(edges)
            # 让所有边的铜侧一致，输入内孔的点序不能改变余铜测量。
            edges.extend(_surface_edges(ring, index > 0 and ring.is_ccw == exterior_ccw))
            if index and ring.convex_hull.exterior.equals(ring):
                holes.update(dict.fromkeys(range(start, len(edges)), index))
        if len(edges) <= 4 and not any(poly.intersects(f.geom) for f in near):
            # 孤立的矩形或梯形条带与孤立单根 Line 相同。
            continue
        spans = _surface_spans(poly, edges, holes)
        if spans is None:
            origin = f"Surface #{surface.index}"
            incomplete.append(f"{origin} 对边候选过多，需复核线宽和颈缩")
            continue
        bounds = poly.bounds
        filled = prep(poly)
        for i, (a, _, d) in enumerate(edges):
            for j, direction, lo, hi in sorted(spans.get(i, ())):
                c, _, reverse = edges[j]
                normal = (-direction[1], direction[0])

                def at(station):
                    left = _offset(a, d, (station - _dot(a, direction)) / _dot(d, direction))
                    right = _offset(c, reverse, (station - _dot(c, direction)) / _dot(reverse, direction))
                    return ((left[0] + right[0]) / 2, (left[1] + right[1]) / 2), math.dist(left, right)

                start, w0 = at(lo)
                end, w1 = at(hi)
                if min(w0, w1) <= _EPS:
                    continue
                middle = (w0 + w1) / 2
                # 无焊盘时先按长度和端部扩张分类，未入选的短弦无需构造轴线。
                axis = None
                contacts = 0
                if pads:
                    axis = LineString((start, end))
                    if not filled.intersects(axis):
                        continue
                    candidates = pad_index.query(axis) if pad_index else pads
                    contacts = sum(p.intersects(axis) for p in candidates)
                expanded = 0
                # 已接触焊盘时不按端部扩张分类。否则短段只有两端扩张才是颈缩。
                if not contacts:
                    for pt, sign, width in ((start, -1, w0), (end, 1, w1)):
                        beyond = _offset(pt, direction, width * 0.05 * sign)
                        expanded += _surface_expands(filled, bounds, beyond, normal, width)
                        if not expanded and hi - lo <= middle * 1.5:
                            break
                if expanded == 2 and contacts == 0:
                    kind, note = "neck", "两端铜面扩张"
                elif hi - lo > middle * 1.5 or contacts >= 2 or contacts and hi - lo >= middle:
                    kind, note = "width", ""
                else:
                    continue
                if axis is None:
                    axis = LineString((start, end))
                    if not filled.intersects(axis):
                        continue
                # 焊盘或局部覆盖物可能遮住轴线中点，分段复核，保留外露的极短桥。
                visible = axis if profile is None else axis.intersection(profile)
                if visible.is_empty:
                    continue
                # 同一 Surface 被负片切成多块时，各块复核使用相同的完整铜面。
                if copper is None:
                    copper = unary_union([surface.geom] + adjacent) if near else surface.geom
                breaks = list(_surface_breaks(copper, start, end, w0, w1, direction))
                for sub in _pieces(visible):
                    if sub.length <= _EPS:
                        continue
                    cuts = _cuts(sub, adjacent, middle / 2, near_index) if adjacent else [0., sub.length]
                    if breaks:
                        first, last = (_dot(sub.coords[k], direction) for k in (0, -1))
                        cuts = sorted(set(cuts).union(abs(t - first) for t in breaks
                                                     if min(first, last) < t < max(first, last)))
                    for left, right in zip(cuts, cuts[1:]):
                        if right - left <= _EPS:
                            continue
                        point = sub.interpolate((left + right) / 2)
                        candidates = pad_index.query(point) if pad_index else pads
                        if not filled.contains(point) or any(p.covers(point) for p in candidates):
                            continue
                        center, width = at(_dot(point.coords[0], direction))
                        section = _section(copper, center, direction, width * 1.5)
                        if not section or abs(section[1] - section[0] - width) > _EPS:
                            continue
                        endpoints = [sub.interpolate(pos).coords[0] for pos in (left, right)]
                        if abs(w0 - w1) > _EPS:
                            station = min((_dot(xy, direction) for xy in endpoints),
                                          key=lambda x: at(x)[1])
                            center, width = at(station)
                            endpoints = [center, center]
                        measured = LineString(endpoints)
                        yield _Strip(measured, width, "Surface", kind, note)
                        if kind == "width" and expanded == 1 and not contacts:
                            yield _Strip(measured, width, "Surface", "review", "单侧扩张，走线或铜面颈缩待复核")


def _merge(strips, layer):
    """同宽中心线连通分组，避免把一个弧或重叠填充的各条扫描线重复计数。"""
    if not strips:
        return
    paths = [item.path for item in strips]
    tree = _index(paths)
    positions = {id(path): i for i, path in enumerate(paths)}
    seen = set()
    for i, strip in enumerate(strips):
        if i in seen:
            continue
        stack, group = [i], []
        seen.add(i)
        while stack:
            pos = stack.pop()
            path = paths[pos]
            group.append(path)
            for candidate in tree.query(path.envelope.buffer(_EPS, resolution=1)):
                j = positions[id(candidate)]
                if (j not in seen and strips[j].kind == strip.kind
                        and abs(strips[j].value - strip.value) <= _EPS
                        and path.distance(candidate) < _EPS):
                    seen.add(j)
                    stack.append(j)
        representative = max(group, key=lambda p: p.length)
        point = representative.interpolate(representative.length / 2) if representative.length else Point(representative.coords[0])
        span = max(math.dist(point.coords[0], xy) for path in group for xy in path.coords) * 2
        yield Finding(strip.kind, strip.category, layer, strip.value, point.x, point.y,
                      span=span, note=strip.note)


def _raster(features, neighbours):
    """相邻横竖扫描线的节距不超过线宽时，按连续填充区整体测量。"""
    strokes = {f.index: f for f in features if f.kind == "L" and f.path and f.path.length > _EPS}
    axes = {i: _axis(f.path) for i, f in strokes.items()}
    same = defaultdict(set)
    dense = set()
    for i, f in strokes.items():
        d = axes[i]
        crossings = []
        for g in neighbours(f):
            j = g.index
            if j not in axes or abs(g.width - f.width) > _EPS:
                continue
            cosine = abs(_dot(axes[j], d))
            if cosine > .999999:
                separation = abs(_dot((-d[1], d[0]), g.path.coords[0]) -
                                 _dot((-d[1], d[0]), f.path.coords[0]))
                if _EPS < separation <= f.width * 1.01:
                    same[i].add(j)
            elif cosine < .001 and f.path.intersects(g.path):
                crossings.append((_dot(d, g.path.coords[0]), j))
        crossings.sort()
        close = [(a, b) for (x, a), (y, b) in zip(crossings, crossings[1:])
                 if f.width * .5 < y - x <= f.width * 1.01]
        if len(close) >= 3:
            dense.add(i)
            for a, b in close:
                dense.update((a, b))
    pending = list(dense)
    for i in pending:
        for j in same[i] - dense:
            dense.add(j)
            pending.append(j)
    return dense


def _rail_pairs(segments):
    """按投影起止事件扫描，只枚举轴向投影有交集的两条直边。"""
    events = sorted((x, sign, i) for i, (lo, hi, _) in enumerate(segments)
                    for x, sign in ((lo, 1), (hi, -1)))
    active = set()
    for start, sign, i in events:
        if sign == -1:
            active.remove(i)
            continue
        _, hi, y = segments[i]
        for j in active:
            _, other_hi, z = segments[j]
            end = min(hi, other_hi)
            if end - start > _EPS and abs(y - z) > _EPS:
                yield start, end, min(y, z), max(y, z)
        active.add(i)


def _unbroken_sections(shape, rails, axis):
    """逐条原始边界投影，剔除中间穿过挖空区或离开填充区的截面。"""
    events = []
    for poly in _pieces(shape):
        for ring in [poly.exterior] + list(poly.interiors):
            coords = list(ring.coords)
            for a, b in zip(coords, coords[1:]):
                lo, hi = sorted((a, b), key=lambda p: p[axis])
                edge = lo[axis], hi[axis], lo[1-axis], hi[1-axis]
                events.extend(((edge[0], 0, edge), (edge[1], 2, edge)))
    events.extend(((lo+hi)/2, 1, (lo, hi, y, z)) for lo, hi, y, z in _rail_pairs(rails))
    active = set()
    for station, event, item in sorted(events):
        if event == 0:
            active.add(item)
        elif event == 2:
            active.discard(item)
        else:
            bottom, top = item[2:]
            for start, end, a, b in active:
                if end == start:
                    if min(a, b) < top and max(a, b) > bottom:
                        break
                elif bottom < a + (b - a) * ((station - start) / (end - start)) < top:
                    break
            else:
                yield item


def _raster_sections(layer, rows, incomplete):
    """不简化铜面。按扫描方向找裸露直边，圆头弦不作为走线对边。"""
    if any(min(map(abs, _axis(f.path))) > _EPS for f in rows):
        incomplete.append("斜向密集扫描填充区需复核线宽和颈缩")
        return
    shape = unary_union([f.geom for f in rows])
    visible = shape.boundary.intersection(layer.copper.boundary)
    rails = [[], []]
    for edge in _pieces(visible):
        points = list(edge.coords)
        for a, b in zip(points, points[1:]):
            if math.dist(a, b) <= _EPS:
                continue
            for axis in (0, 1):
                if a[1-axis] == b[1-axis]:
                    rails[axis].append((min(a[axis], b[axis]), max(a[axis], b[axis]), a[1-axis]))
    filled, copper = prep(shape), prep(layer.copper)
    for axis in (0, 1):
        def xy(along, across):
            return (along, across) if axis == 0 else (across, along)
        for lo, hi, bottom, top in _unbroken_sections(shape, rails[axis], axis):
            width = top - bottom
            mid = (bottom + top) / 2
            station = (lo + hi) / 2
            # 真实连续的铜截面必须连通两条边，不能跨过镂空或另一块铜。
            cross = Point(xy(station, mid))
            if not filled.contains(cross) or not copper.contains(cross):
                continue
            if any(copper.covers(Point(xy(station, y))) for y in (bottom - _EPS, top + _EPS)):
                continue
            expanded = sum(all(copper.covers(Point(xy(x, mid + sign * width * .7))) for sign in (-1, 1))
                           for x in (lo - .05 * width, hi + .05 * width))
            if expanded == 2:
                kind = "neck"
            elif hi - lo > width * 1.5:
                kind = "width"
            else:
                continue
            path = LineString([xy(lo, mid), xy(hi, mid)])
            visible_axis = path if layer.profile is None else path.intersection(layer.profile)
            for part in _pieces(visible_axis):
                if part.length > _EPS:
                    yield _Strip(part, width, "组合线路", kind, "扫描填充区实际铜宽")


def analyze_width(layer):
    """只分析当前层。返回测量、已确认网格图元编号及未完整覆盖的原因。"""
    features = [f for f in layer.features if not f.geom.is_empty]
    if not features:
        return [], set(), []
    by_geom = defaultdict(list)
    for f in features:
        by_geom[id(f.geom)].append(f)
    tree = _index([items[0].geom for items in by_geom.values()])

    contacts = {}

    def neighbours(f):
        if f.index not in contacts:
            adjacent = []
            for g in tree.query(f.geom):
                if g is f.geom and len(by_geom[id(g)]) == 1:
                    continue
                if f.geom.intersects(g):
                    adjacent.extend(other for other in by_geom[id(g)] if other.index != f.index)
            contacts[f.index] = adjacent
        return contacts[f.index]

    strips, incomplete, cache = [], [], {}
    raster = _raster(features, neighbours)
    if raster:
        try:
            strips.extend(_raster_sections(layer, [f for f in features if f.index in raster], incomplete))
        except (ShapelyError, ValueError, ArithmeticError) as exc:
            incomplete.append(f"扫描填充区横截面计算失败：{exc}")
    mesh, suspect = _mesh([f for f in features if f.index not in raster], neighbours)
    for f in features:
        if f.index in mesh or f.index in raster or f.kind not in ("L", "A", "S"):
            continue
        try:
            near = list(neighbours(f))
            if f.kind == "S":
                strips.extend(_surface_candidates(f, near, layer.profile, incomplete))
                continue
            if not f.path or f.path.length <= _EPS or f.width <= 0:
                continue
            if f.index in suspect:
                strips.append(_Strip(f.path, f.width, f.symbol, "review", "疑似网格，保留线宽待复核"))
            if f.kind == "L" and near:
                seen = {f.index}.union(g.index for g in near)
                axis = _axis(f.path)
                for member in near:
                    if (member.kind == "L" and member.path and member.path.length > _EPS
                            and abs(_dot(axis, _axis(member.path))) > 0.999999
                            and member.path.distance(f.path) > _EPS):
                        for nxt in neighbours(member):
                            if nxt.index not in raster and nxt.index not in seen and nxt.kind == "L" and nxt.path and nxt.path.length > _EPS:
                                if abs(_dot(axis, _axis(nxt.path))) > 0.999999:
                                    near.append(nxt)
                                    seen.add(nxt.index)
            for lead in mesh.leads(f):
                strips.extend(_strokes(lead, near, layer.profile, cache))
            if len(cache) > 128:
                cache.clear()
        except (ShapelyError, ValueError, ArithmeticError) as exc:
            incomplete.append(f"图元 #{f.index} 横截面计算失败：{exc}")
    return list(_merge(strips, layer.name)), mesh, incomplete
