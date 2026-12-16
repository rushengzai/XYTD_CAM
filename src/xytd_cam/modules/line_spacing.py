"""按最终铜面外露边界测量间距，网络连通性在裁剪前建立。"""
from __future__ import annotations

import math
import warnings
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations_with_replacement

from .line_geometry import Finding, TOL

from shapely.errors import ShapelyDeprecationWarning
from shapely.geometry import LineString, Point, box
from shapely.ops import nearest_points
from shapely.prepared import prep
from shapely.strtree import STRtree


_EPS = 1e-8
_LIMIT = 0.040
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
    for x, y, diameter, names in vias:
        if diameter <= 0:
            continue
        centre = Point(x, y)
        r = diameter / 2 + _EPS
        window = box(x-r, y-r, x+r, y+r)
        connected = [id(p) for name in names if name in indexes for p in indexes[name].query(window)
                     if p.distance(centre) <= r]
        for key in connected[1:]:
            parent[root(key)] = root(connected[0])
    return {name: [(p, root(id(p))) for p in polys] for name, polys in islands.items()}


def _sub(a, b):
    return a[0]-b[0], a[1]-b[1]


def _dot(a, b):
    return a[0]*b[0] + a[1]*b[1]


def _length(a):
    return math.hypot(*a)


def _chains(ring, outer):
    """以凹角及尖角分段，圆弧保留为连续折线，避免逐个离散点重复计数。"""
    points = list(ring.coords)[:-1]
    breaks = []
    direction = 1 if ring.is_ccw == outer else -1
    bend = 0.
    for i, b in enumerate(points):
        a, c = points[i-1], points[(i+1) % len(points)]
        u, v = _sub(b, a), _sub(c, b)
        turn = math.atan2(direction*(u[0]*v[1]-u[1]*v[0]), _dot(u, v))
        # 圆弧内侧每个离散顶点都是凹角，按累计转角切分，避免平方级伪候选。
        bend += min(turn, 0.)
        tangent = abs(turn) > 1e-7 and max(_length(u), _length(v)) > 6*min(_length(u), _length(v))
        if turn < -math.pi/12 or turn > math.pi/6 or tangent or bend < -math.pi/2:
            breaks.append(i)
            bend = 0.
    if not breaks:
        yield LineString(ring.coords), None, None, None
        return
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

    def supports(self, p, q):
        # 端点沿相邻边还能继续靠近对侧的，属于自然收敛，非局部极小。
        for corner, adjacent in ((self.start, self.before), (self.end, self.after)):
            if adjacent is not None and _length(_sub(p, corner)) < _EPS:
                if _dot(_sub(q, p), _sub(adjacent, corner)) > _EPS * _length(_sub(q, p)):
                    return False
        return True


def _owner(index, point, grids):
    x, y = point
    probe = Point(x, y)
    matches = [f for f in index.query(box(x-_EPS, y-_EPS, x+_EPS, y+_EPS))
               if f.geom.distance(probe) < _EPS]
    kinds = {f.kind for f in matches}
    kind = "P" if "P" in kinds else "L" if kinds.intersection(("L", "A")) else "S" if "S" in kinds else "?"
    return kind, bool(matches) and all(f.index in grids for f in matches)


def _edges(layer, islands, index, grids, findings):
    profile = layer.profile
    for poly, net in islands:
        for n, ring in enumerate((poly.exterior, *poly.interiors)):
            for path, before, after, tip in _chains(ring, n == 0):
                if profile is not None and not profile.covers(path):
                    clipped = path.intersection(profile)
                else:
                    clipped = path
                for part in _parts(clipped, "LineString"):
                    if part.length <= _EPS:
                        continue
                    # 合并相邻直线图元在连续边界上的共线顶点，保留平行区域全长。
                    if len(part.coords) > 2 and not part.is_ring:
                        part = part.simplify(1e-12)
                    kind, grid = _owner(index, part.interpolate(0.5, normalized=True).coords[0], grids)
                    if tip and not grid and tip[1] > _EPS and part.coords[0] == tip[0]:
                        findings.append(Finding("acid", "unknown", layer.name, 0., *tip[0],
                                                tip[1], note="铜面凹角小于45°，复核酸陷阱风险"))
                    start, end = part.coords[0], part.coords[-1]
                    yield _Edge(part, net, start, end, before if start == path.coords[0] else None,
                                after if end == path.coords[-1] else None, part.bounds, kind, grid, id(poly), n)


def _shortest(a, b):
    """平行边按重叠区中点定位，返回整段连续范围。"""
    if len(a.geom.coords) == len(b.geom.coords) == 2:
        u, v = _sub(a.end, a.start), _sub(b.end, b.start)
        length = _length(u)
        if abs(u[0]*v[1]-u[1]*v[0]) <= 1e-10*length*_length(v):
            axis = u[0]/length, u[1]/length
            c, d = sorted(_dot(_sub(pt, a.start), axis) for pt in (b.start, b.end))
            lo, hi = max(c, 0.), min(d, length)
            if hi-lo > _EPS:
                mid = (lo+hi)/2
                offset = mid - _dot(_sub(b.start, a.start), axis)
                p = (a.start[0]+axis[0]*mid, a.start[1]+axis[1]*mid)
                q = (b.start[0]+axis[0]*offset, b.start[1]+axis[1]*offset)
                return p, q, hi-lo
    p, q = nearest_points(a.geom, b.geom)
    return p.coords[0], q.coords[0], 0.


def _measure(layer, a, b, copper, radius):
    p, q, span = _shortest(a, b)
    delta = _sub(q, p)
    gap = _length(delta)
    if gap <= _EPS or gap > radius or not a.supports(p, q) or not b.supports(q, p):
        return None
    trim = min(0.01, _EPS/gap)
    connector = LineString([(p[0]+delta[0]*t, p[1]+delta[1]*t) for t in (trim, 1-trim)])
    if copper.intersects(connector) or (layer.profile is not None and not layer.profile.covers(connector)):
        return None
    category = _CATEGORIES.get("".join(sorted((a.kind, b.kind))), "unknown")
    kind = "same" if a.net == b.net else "spacing"
    x, y = (p[0]+q[0])/2, (p[1]+q[1])/2
    direction = _sub(a.end, a.start)
    axis = tuple(v/_length(direction) for v in direction) if span > _EPS else ()
    if gap <= 2*TOL:
        return Finding("review", category, layer.name, gap, x, y, span, axis=axis,
                       note="同网细槽接近曲线离散精度，复核实际铜面" if kind == "same" else "异网细缝接近曲线离散精度")
    return Finding(kind, category, layer.name, gap, x, y, span, axis=axis)


def _scan(layer, islands, grids, findings, errors):
    index = _Index((f.geom, f) for f in layer.features)
    edges = list(_edges(layer, islands, index, grids, findings))
    if not edges:
        return
    tree = _Index((e.geom, i) for i, e in enumerate(edges))
    copper = prep(layer.copper)
    groups = defaultdict(set)
    for e in edges:
        groups[e.kind].add(e.net)
    needed = {_CATEGORIES.get("".join(sorted((a, b))), "unknown")
              for a, b in combinations_with_replacement(groups, 2)
              if len(groups[a] | groups[b]) > 1}
    left, bottom, right, top = layer.copper.bounds
    diagonal = math.hypot(right-left, top-bottom)
    radius = _LIMIT + 5*TOL
    previous = -1.
    span_ends = set()
    collected = {}

    def identity(kind, x, y, value):
        return kind, round(x, 7), round(y, 7), round(value, 7)

    best = {}
    counts = defaultdict(int)
    for _, net in islands:
        counts[net] += 1
    non_convex = {n for p, n in islands if counts[n] > 1 or not p.equals(p.convex_hull)}
    same_possible = bool(non_convex)
    # 半径倍增，首次找到某类合格结果后仍完成该轮，避免仅取首条。
    attempts = 0
    while True:
        for i, a in enumerate(edges):
            x1, y1, x2, y2 = a.bounds
            for j in tree.query(box(x1-radius, y1-radius, x2+radius, y2+radius)):
                if j <= i:
                    continue
                b = edges[j]
                # 同一铜岛的不同内孔之间必有铜面阻隔。
                if a.island == b.island and a.ring != b.ring:
                    continue
                if a.net == b.net and (a.net not in non_convex or (a.grid and b.grid)):
                    continue
                key = "same" if a.net == b.net else _CATEGORIES.get("".join(sorted((a.kind, b.kind))), "unknown")
                if key in best and previous >= best[key]:
                    continue
                u1, v1, u2, v2 = b.bounds
                lower = max(x1-u2, u1-x2, y1-v2, v1-y2, 0.)
                if lower > radius or (previous >= 0 and a.geom.distance(b.geom) <= previous):
                    continue
                attempts += 1
                if attempts > 150000:
                    errors.append(f"{layer.name} 铜边候选过多，远距搜索未完成")
                    findings.extend(val for key, val in collected.items() if key not in span_ends)
                    return
                result = _measure(layer, a, b, copper, radius)
                if result is None:
                    continue
                ident = identity(result.kind, result.x, result.y, result.value)
                if ident in collected:
                    continue
                collected[ident] = result
                if result.span > _EPS:
                    u = result.axis
                    for offset in (-result.span/2, result.span/2):
                        span_ends.add(identity(result.kind, result.x+u[0]*offset,
                                               result.y+u[1]*offset, result.value))
                if result.value >= _LIMIT + 2*TOL or key == "same":
                    best[key] = min(best.get(key, math.inf), result.value)
        if radius >= diagonal or (needed.issubset(best) and ("same" in best or not same_possible)):
            findings.extend(val for key, val in collected.items() if key not in span_ends)
            return
        previous, radius = radius, radius*2


def _baseline(layers, islands, selected, findings):
    """用可靠网络名核对实际铜岛。先比较物理连通性，再按网络名归组。"""
    if not any(f.net for layer in layers.values() for f in layer.features):
        return islands
    labels = defaultdict(dict)
    anchors = {}
    for name, group in islands.items():
        tagged = [f for f in layers[name].features
                  if f.net.strip().lower() not in ("", "none", "n/a", "unknown", "$none$", "no_net", "n/c")]
        index = _Index((f.geom, f) for f in tagged)
        for poly, key in group:
            prepared = prep(poly)
            for f in index.query(poly):
                label = f.net.strip()
                if label in labels.get(key, {}):
                    continue
                if prepared.contains(f.geom.representative_point()) or poly.relate_pattern(f.geom, "T********"):
                    labels[key].setdefault(label, (name, f.geom))
            if name in selected and key not in anchors:
                profile = layers[name].profile
                visible = poly.intersection(profile) if profile is not None else poly
                if not visible.is_empty:
                    anchors[key] = name, visible.representative_point()
    named = {}
    alias = {}
    for key, nets in labels.items():
        if len(nets) > 1:
            if key in anchors:
                layer, point = anchors[key]
                first, second = list(nets)[:2]
                n1, g1 = nets[first]
                n2, g2 = nets[second]
                if layer == n1 == n2 and g1.intersects(g2):
                    common = g1.intersection(g2)
                    profile = layers[layer].profile
                    if profile is not None:
                        common = common.intersection(profile)
                    if not common.is_empty:
                        point = common.representative_point()
                findings.append(Finding("short", "unknown", layer, 0., point.x, point.y,
                                        note="同一导通铜岛包含不同网络名：" + "、".join(sorted(nets))))
            continue
        label = next(iter(nets))
        original = named.setdefault(label, key)
        alias[key] = original
        if key != original and (key in anchors or original in anchors):
            layer, point = anchors.get(key) or anchors[original]
            findings.append(Finding("review", "unknown", layer, 0., point.x, point.y,
                                    note=f"网络 {label} 未确认跨铜岛导通"))
    return {name: [(p, alias.get(key, key)) for p, key in group] for name, group in islands.items()}


def analyze_spacing(layers, selected, grids, vias):
    """全板建立铜岛和导通孔关系，按选层返回连续间距区域及未完成原因。"""
    findings, errors = [], []
    contacts = {name: set() for name in selected}
    islands = _networks(layers, vias, contacts)
    islands = _baseline(layers, islands, selected, findings)
    for name in selected:
        if name not in layers:
            errors.append(f"{name} 未取得线路铜面")
            continue
        for x, y in sorted(contacts[name]):
            findings.append(Finding("review", "unknown", name, 0., x, y, note="铜岛仅单点相接，复核连接意图"))
        _scan(layers[name], islands[name], grids.get(name, set()), findings, errors)
    return findings, errors
