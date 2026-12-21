"""Spacing edges."""

from __future__ import annotations

import math
import warnings
from collections import defaultdict
from dataclasses import dataclass
from .line_geometry import Finding
from shapely.errors import ShapelyDeprecationWarning
from shapely.geometry import box, LineString, Point
from shapely.strtree import STRtree


_EPS = 1e-8
_LIMIT = 0.040
_MAX_CANDIDATES = 150000
_CATEGORIES = {"PP": "p2p", "LP": "p2c", "PS": "p2c", "SS": "c2c",
               "LL": "l2l", "LS": "c2l"}


class _Index:
    """Shapely 1.8 STRtree 按原几何对象返回。"""
    def __init__(self, pairs):
        self.items = defaultdict(list)
        objects = {}
        for shape, record in pairs:
            if not shape.is_empty:
                objects[id(shape)] = shape
                self.items[id(shape)].append(record)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", ShapelyDeprecationWarning)
            self.tree = STRtree(list(objects.values()))

    def query(self, shape):
        for geom in self.tree.query(shape):
            yield from self.items[id(geom)]


def _parts(shape, kind):
    if shape.is_empty:
        return
    if shape.geom_type == kind:
        yield shape
    elif hasattr(shape, "geoms"):
        for item in shape.geoms:
            yield from _parts(item, kind)


@dataclass(frozen=True)
class SlotVia:
    """金属化长圆孔。两端圆心间的线段和刀径唯一确定孔壁。"""
    axis: LineString
    diameter: float
    layers: tuple


def _touches_wall(poly, axis, radius, window):
    if poly.distance(axis) > radius:
        return False
    # 孔内的孤立铜会被钻掉。圆和长圆均为凸集，外环顶点全在孔内即可排除。
    return not window.covers(poly) or any(
        axis.distance(Point(v)) > radius for v in poly.exterior.coords)


def _networks(layers, vias, contacts=None):
    islands = {name: list(_parts(layer.copper, "Polygon")) for name, layer in layers.items()}
    parent = {id(poly): id(poly) for polys in islands.values() for poly in polys}

    def root(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    indexes = {name: _Index((p, p) for p in polys) for name, polys in islands.items()}
    # 点接触的 MultiPolygon 在 GEOS 中仍是不同的多边形。
    for name, polys in islands.items():
        for poly in polys:
            for other in indexes[name].query(poly):
                if id(other) < id(poly) and poly.intersects(other):
                    parent[root(id(poly))] = root(id(other))
                    if contacts is not None and name in contacts:
                        profile = layers[name].profile
                        for point in _parts(poly.intersection(other), "Point"):
                            if profile is None or profile.covers(point):
                                contacts[name].add((point.x, point.y))
    for via in vias:
        if isinstance(via, SlotVia):
            axis, diameter, names = via.axis, via.diameter, via.layers
            x, y, u, v = axis.bounds
        else:
            x, y, diameter, names = via
            axis = Point(x, y)
            u, v = x, y
        if diameter <= 0:
            continue
        r = diameter / 2 + _EPS
        window = box(x-r, y-r, u+r, v+r)
        connected = [id(p) for name in names if name in indexes for p in indexes[name].query(window)
                     if _touches_wall(p, axis, r, window)]
        for key in connected[1:]:
            parent[root(key)] = root(connected[0])
    return {name: [(p, root(id(p))) for p in polys] for name, polys in islands.items()}


def _sub(a, b):
    return a[0]-b[0], a[1]-b[1]


def _dot(a, b):
    return a[0]*b[0] + a[1]*b[1]


def _length(a):
    return math.hypot(*a)


def _ring_ccw(coords):
    """按 Shapely 1.8 的有向面积顺序累加，复用闭环坐标，避免再次逐点读取。"""
    area = sum(coords[i][0]*(coords[i+1][1]-coords[i-1][1]) for i in range(1, len(coords)-1))
    return (area + coords[-1][0]*(coords[1][1]-coords[-2][1])) / 2 >= 0


def _chains(coords, outer, ccw):
    """以凹角及尖角分段，圆弧保留为连续折线，避免逐个离散点重复计数。"""
    points = coords[:-1]
    breaks = set()
    turns = []
    direction = 1 if ccw == outer else -1
    bend = 0.
    for i, b in enumerate(points):
        a, c = points[i-1], points[(i+1) % len(points)]
        u, v = _sub(b, a), _sub(c, b)
        turn = math.atan2(direction*(u[0]*v[1]-u[1]*v[0]), _dot(u, v))
        # 圆弧内侧每个离散顶点都是凹角，按累计转角切分，避免平方级伪候选。
        bend += min(turn, 0.)
        tangent = False
        if abs(turn) > 1e-7:
            turns.append((i, turn))
            lu, lv = _length(u), _length(v)
            tangent = max(lu, lv) > 6*min(lu, lv)
        if turn < -math.pi/12 or turn > math.pi/6 or tangent or bend < -math.pi/2:
            breaks.add(i)
            bend = 0.
    if not breaks:
        yield LineString(coords), None, None, None
        return
    # 短槽壁与圆底的弦长可能相近。只看非共线转角，在连续凹弧与相邻凸角
    # 之间分出直壁，否则两条槽壁各连半段圆弧，最近点就落在共用端点。
    for k, (i, turn) in enumerate(turns):
        if -math.pi/12 <= turn < 0:
            prev, before = turns[k-1]
            nxt, after = turns[(k+1) % len(turns)]
            if before > 0 and after < 0:
                breaks.update((prev, i))
            if before < 0 and after > 0:
                breaks.update((i, nxt))
    breaks = sorted(breaks)
    for k, start in enumerate(breaks):
        end = breaks[(k+1) % len(breaks)]
        path = points[start:end+1] if end > start else points[start:] + points[:end+1]
        a, b, c = points[start-1], path[0], path[1]
        u, v = _sub(a, b), _sub(c, b)
        # 仅对凹入的尖角提示酸陷阱风险，普通直角和自然连接不产生间距。
        acute = (direction*(u[0]*v[1]-u[1]*v[0]) > 0
                 and _dot(u, v) > math.cos(math.pi/4)*_length(u)*_length(v))
        tip = (b, min(_length(u), _length(v))) if acute else None
        yield LineString(path), a, points[(end+1) % len(points)], tip


@dataclass
class _Edge:
    geom: object
    net: int
    start: tuple
    end: tuple
    before: tuple
    after: tuple
    bounds: tuple
    kind: str
    grid: bool
    island: int
    ring: int
    straight: bool
    ccw: bool
    leads: tuple = ()

    def supports(self, p, q):
        # 端点沿相邻边还能继续靠近对侧的，属于自然收敛，非局部极小。
        for corner, adjacent in ((self.start, self.before), (self.end, self.after)):
            if adjacent is not None and _length(_sub(p, corner)) < _EPS:
                if _dot(_sub(q, p), _sub(adjacent, corner)) > _EPS * _length(_sub(q, p)):
                    return False
        return True


def _owners(index, point, probe):
    x, y = point
    return [f for f in index.query(box(x-_EPS, y-_EPS, x+_EPS, y+_EPS))
            if f.geom.distance(probe) < _EPS]


def _single_owner(index, probe):
    matches = _owners(index, probe.coords[0], probe)
    return matches[0] if len(matches) == 1 else None


def _owner(index, point, grids):
    probe = Point(point)
    matches = _owners(index, point, probe)
    kinds = {f.kind for f in matches}
    kind = "P" if "P" in kinds else "L" if kinds.intersection(("L", "A")) else "S" if "S" in kinds else "?"
    # 跨网格出口的长线沿原始轴线投影，和线宽剔除完全相同的区间。
    partial = getattr(grids, "partial", {})
    for f in matches:
        if f.index in grids:
            continue
        if f.index not in partial:
            return kind, False
        lo, hi = partial[f.index]
        if not lo - _EPS <= f.path.project(probe) <= hi + _EPS:
            return kind, False
    return kind, bool(matches)


def _outer_leads(part, exits, index, grids):
    """只在横跨网格出口的直边上记录引出区间。保持原边完整，异网仍按整段计数。"""
    if not exits or len(part.coords) != 2:
        return ()
    length = part.length
    cuts = {0., length}
    for geom, point in exits.query(part):
        station = part.project(point)
        if _EPS < station < length - _EPS and geom.distance(part.interpolate(station)) < _EPS:
            cuts.add(station)
    if len(cuts) == 2:
        return ()
    cuts = sorted(cuts)
    leads = []
    for lo, hi in zip(cuts, cuts[1:]):
        if hi - lo > _EPS and not _owner(index, part.interpolate((lo+hi)/2).coords[0], grids)[1]:
            leads.append((part.interpolate(lo).coords[0], part.interpolate(hi).coords[0]))
    return tuple(leads)


def _edges(layer, islands, index, grids, findings):
    profile = layer.profile
    cuts = getattr(grids, "exits", ())
    exits = _Index((g, (g, pt)) for g, pt in cuts) if cuts else None
    for poly, net in islands:
        for n, ring in enumerate((poly.exterior, *poly.interiors)):
            coords = list(ring.coords)
            ccw = _ring_ccw(coords)
            for path, before, after, tip in _chains(coords, n == 0, ccw):
                if profile is not None and not profile.covers(path):
                    clipped = path.intersection(profile)
                else:
                    clipped = path
                for part in _parts(clipped, "LineString"):
                    if part.length <= _EPS:
                        continue
                    # 合并相邻直线图元在连续边界上的共线顶点，保留平行区域全长。
                    straight = len(part.coords) == 2
                    if not straight and not part.is_ring:
                        part = part.simplify(1e-12)
                        straight = len(part.coords) == 2
                    kind, grid = _owner(index, part.interpolate(0.5, normalized=True).coords[0], grids)
                    leads = _outer_leads(part, exits, index, grids)
                    vertices = part.coords
                    start, end = vertices[0], vertices[-1]
                    if tip and not grid and tip[1] > _EPS and start == tip[0]:
                        findings.append(Finding("acid", "unknown", layer.name, 0., *tip[0],
                                                tip[1], note="铜面凹角小于45°，复核酸陷阱风险"))
                    yield _Edge(part, net, start, end,
                                before if clipped is path or start == path.coords[0] else None,
                                after if clipped is path or end == path.coords[-1] else None,
                                part.bounds, kind, grid and not leads, id(poly), n, straight, ccw, leads)
