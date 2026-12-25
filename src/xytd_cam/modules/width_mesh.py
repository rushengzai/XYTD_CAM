"""Width mesh."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import replace
from typing import NamedTuple
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points
from shapely.strtree import STRtree


_EPS = 1e-9
_SURFACE_MIN_COS = .90
_MAX_SURFACE_PROJECTIONS = 1_000_000
_MAX_SURFACE_SECTIONS = 20_000


class _GeomIndex:
    """Shapely 2.x STRtree 几何索引封装，按索引映射回原几何对象。"""
    __slots__ = ("_geoms", "_tree")

    def __init__(self, geoms):
        self._geoms = tuple(geoms)
        self._tree = STRtree(self._geoms)

    def query(self, geom):
        if not self._geoms:
            return ()
        return [self._geoms[i] for i in self._tree.query(geom)]


def _index(geoms):
    return _GeomIndex(geoms)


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
    normal: tuple = ()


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
            for shape in (geom, geom.buffer(half, quad_segs=4)):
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
