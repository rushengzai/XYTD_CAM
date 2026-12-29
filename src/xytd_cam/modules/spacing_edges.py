"""Spacing edges."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.affinity import rotate
from shapely.geometry import box, LineString, Point
from shapely.ops import nearest_points
from shapely.prepared import prep
from shapely.strtree import STRtree

from . import width_mesh
from .line_geometry import TOL, aperture, _pad_angle, _rows, _xy, valid_net


_EPS = 1e-8
_LIMIT = 0.040
_MAX_CANDIDATES = 150000
_CATEGORIES = {"PP": "p2p", "LP": "p2c", "PS": "p2c", "SS": "c2c",
               "LL": "l2l", "LS": "c2l"}


class _Index:
    """Shapely 2.x STRtree 按索引返回，查表映射回原始记录。"""
    def __init__(self, pairs):
        buckets = defaultdict(list)
        geoms = []
        for shape, record in pairs:
            if not shape.is_empty:
                key = id(shape)
                if key not in buckets:
                    geoms.append(shape)
                buckets[key].append(record)
        self._records = [buckets[id(g)] for g in geoms]
        self.tree = STRtree(geoms)

    def query(self, shape):
        if not self._records:
            return
        for idx in self.tree.query(shape):
            yield from self._records[idx]


def _same_at(index, point, value, tol):
    """原生快照仅给中点，须在最近铜边的镜像位置找到同网铜边。"""
    half = value / 2
    if not math.isfinite(half) or half <= tol:
        return False
    x, y = point.coords[0]
    radius = half + tol
    nearby = []
    for poly, key in index.query(box(x-radius, y-radius, x+radius, y+radius)):
        distance = poly.distance(point)
        if distance < half - tol:
            return False
        if distance <= radius:
            nearby.append((poly, key))
    if len({key for _, key in nearby}) != 1:
        return False
    for poly, _ in nearby:
        p, _ = nearest_points(poly, point)
        opposite = Point(2*x-p.x, 2*y-p.y)
        if any(other.boundary.distance(opposite) <= 2*tol for other, _ in nearby):
            return True
    return False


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


def _column(matrix, name, key):
    names = matrix.get("gROWname", ())
    values = matrix.get("gROW" + key, ())
    if isinstance(names, list) and isinstance(values, list) and name in names:
        index = names.index(name)
        if index < len(values):
            return values[index].strip().lower()
    return ""


def _drill_span(matrix, drill, stack):
    """E105 的 drl_start/end 可指向阻焊或丝印层，只保留区间内的板内铜层。"""
    rows = [name.strip().lower() for name in matrix.get("gROWname", ())]
    copper = [name.lower() for name in stack]
    listed = [name for name in rows if name in copper]
    if listed and listed != copper:
        return ()
    order = rows if listed else copper
    span = None
    for prefix in ("drl", "drill"):
        if not any("gROW" + prefix + suffix in matrix for suffix in ("_start", "_end")):
            continue
        if rows.count(drill.lower()) != 1:
            return ()
        start = _column(matrix, drill, prefix + "_start")
        end = _column(matrix, drill, prefix + "_end")
        if not start or not end or start == end:
            return ()
        if order.count(start) != 1 or order.count(end) != 1:
            return ()
        i, j = sorted((order.index(start), order.index(end)))
        enclosed = set(order[i:j+1])
        current = tuple(name for name in stack if name.lower() in enclosed)
        if len(current) < 2 or (span is not None and span != current):
            return ()
        span = current
    return span if span is not None else (stack if len(stack) == 2 else ())


def _drill_plan(matrix_layers, matrix, selected):
    """仅预读可能与选层相连的铜层，孔跨未知时保守纳入全栈。"""
    stack = tuple(m.name for m in matrix_layers if m.context == "board" and
                  m.layer_type in ("signal", "mixed", "power_ground") and not m.name.endswith("+++"))
    drills = [m for m in matrix_layers if len(stack) >= 2 and m.context == "board" and m.layer_type == "drill"]
    spans = (_drill_span(matrix, m.name, stack) or stack for m in drills)
    candidates, _ = _reachable_spans(selected, spans)
    return stack, drills, candidates


def _via_geometry(raw, tools, drill, matrix, stack, *, issues=None):
    """从已读取的钻孔图元和刀具判断金属化属性、孔跨及槽孔轴线。"""
    span = _drill_span(matrix, drill, stack)
    vias = []
    for kind, row in _rows(raw):
        if kind != "P" or row[4] != "P":
            raise ValueError("钻孔图元不支持或含负片孔")
        shape, w, h = aperture(row[3])
        if shape not in ("r", "oval") or (shape == "oval" and w == h):
            raise ValueError(f"钻孔形状未确认 {row[3]}")
        diameter = min(w, h)
        tool_shape = "slot" if shape == "oval" else "hole"
        types = {t.type.lower() for t in tools if t.tool.shape == tool_shape and any(
            size > 0 and abs(size - diameter * 1000) < 0.51
            for size in (t.tool.finish_size_um, t.tool.drill_size_um))}
        if types and types <= {"nplate", "nplated", "non-plated", "non_plated", "nonplated"}:
            continue
        if not types or not types <= {"plate", "plated", "via"}:
            reason = f"{row[3]} 金属化属性缺失或同形同径刀具冲突"
            if issues is None:
                raise ValueError(reason)
            issues.add(reason)
            continue
        if not span:
            raise ValueError("钻孔起止层未确认")
        x, y = _xy(row)
        if shape == "r":
            vias.append((x, y, diameter, span))
        else:
            dx, dy = (w - diameter) / 2, (h - diameter) / 2
            axis = LineString([(x - dx, y - dy), (x + dx, y + dy)])
            vias.append(SlotVia(rotate(axis, -_pad_angle(row), origin=(x, y)), diameter, span))
    return vias


def _reachable_copper(selected, vias):
    """从选中层沿过孔跨度做层间 BFS，返回可达铜层集合与各层过孔计数。"""
    spans = (via.layers if isinstance(via, SlotVia) else via[3] for via in vias)
    return _reachable_spans(selected, spans)


def _reachable_spans(selected, spans):
    hits = defaultdict(int)
    adj = defaultdict(set)
    for span in spans:
        for name in span:
            hits[name] += 1
        if len(span) >= 2:
            for a in span:
                adj[a].update(span)
    seen = set(selected)
    queue = list(seen)
    while queue:
        cur = queue.pop()
        for nxt in adj.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen, hits


def _touches_wall(poly, axis, radius, window):
    if poly.distance(axis) > radius:
        return False
    # 孔内的孤立铜会被钻掉。圆和长圆均为凸集，外环顶点全在孔内即可排除。
    return not window.covers(poly) or any(
        axis.distance(Point(v)) > radius for v in poly.exterior.coords)


def _round_gap(board, pads, value):
    cores = []
    for pad in pads:
        g = pad.geom
        if g.geom_type != "Polygon" or not g.equals(g.convex_hull):
            return None
        if re.fullmatch(r"r\d+(?:\.\d+)?", pad.symbol, re.I):
            center = g.centroid
            radius = pad.width / 2
            xy = center.coords[0]
            if any(abs(math.dist(xy, p) - radius) > 1e-8 for p in g.exterior.coords):
                return None
            cores.append((center, radius))
        elif len(g.exterior.coords) == 5:
            cores.append((g, 0.))
        else:
            return None
    (a, r), (b, s) = cores
    axis = LineString(nearest_points(a, b))
    gap = axis.length - r - s
    if not (r or s) or gap <= 0 or abs(gap - value) > 3*TOL:
        return None
    mid = axis.interpolate(r + gap / 2)
    segment = LineString([axis.interpolate(r), axis.interpolate(r + gap)])
    if board.profile is not None and not board.profile.covers(segment):
        return None
    if board.copper.intersects(LineString([segment.interpolate(1e-8), segment.interpolate(-1e-8)])):
        return None
    return gap, mid, segment


def _network_index(islands):
    return _Index((poly, (poly, net)) for poly, net in islands)


def _networks(layers, vias):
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


def _island_labels(layers, islands, selected):
    labels = defaultdict(dict)
    anchors = {}
    for name, group in islands.items():
        tagged = [f for f in layers[name].features if valid_net(f.net)]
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
    return labels, anchors


def _selected_labels(layers, selected, vias):
    """只追踪在选层有落点的网络，包含经孔壁连接到选层的标签。"""
    names = {f.net for name in selected & layers.keys() for f in layers[name].features if valid_net(f.net)}
    extra = vias and any(valid_net(f.net) and f.net not in names
                         for name in layers.keys() - selected for f in layers[name].features)
    if not extra and (not names or not any(layer.profile is not None for layer in layers.values())):
        return names
    labels, anchors = _island_labels(layers, _networks(layers, vias), selected)
    return {net for key in anchors for net in labels.get(key, ())}


def _linked_layers(layers, omitted, labels, vias):
    """同名标签经过正负片处理后仍有实铜，才追踪该层相连的其他铜层。"""
    roots = {name for name in omitted if name in layers and any(f.net in labels for f in layers[name].features)}
    return _reachable_copper(roots, vias)[0] if roots else set()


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
        yield LineString(coords), None, None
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
        yield LineString(path), points[start-1], points[(end+1) % len(points)]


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
    island: int
    ring: int
    straight: bool
    ccw: bool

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


def _owner(index, point):
    probe = Point(point)
    matches = _owners(index, point, probe)
    kinds = {f.kind for f in matches}
    return "P" if "P" in kinds else "L" if kinds.intersection(("L", "A")) else "S" if "S" in kinds else "?"


def _empty_mesh_holes(poly, net, holes, tree, nets):
    """先按包围盒查异网铜岛，仅对命中的孔做精确相交判断。孔号从零开始。"""
    ids = np.fromiter(holes, dtype=np.intp)
    rings = shapely.get_interior_ring(poly, ids)
    i, j = tree.query(rings)
    other = nets[j] != net
    if not other.any():
        return holes
    i, j = i[other], j[other]
    occupied = shapely.intersects(shapely.polygons(rings[i]), tree.geometries[j])
    return holes.difference(ids[i[occupied]])


def _edges(layer, islands, index):
    profile = layer.profile
    tree = nets = None
    for poly, net in islands:
        interiors = poly.interiors
        holes = width_mesh._mesh_holes(poly) if len(interiors) >= 4 else set()
        if holes:
            if tree is None:
                tree = STRtree([p for p, _ in islands])
                nets = np.asarray([key for _, key in islands])
            holes = _empty_mesh_holes(poly, net, holes, tree, nets)
        for n in range(len(interiors) + 1):
            if n - 1 in holes:
                continue
            ring = interiors[n-1] if n else poly.exterior
            coords = list(ring.coords)
            ccw = _ring_ccw(coords)
            for path, before, after in _chains(coords, n == 0, ccw):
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
                    kind = _owner(index, part.interpolate(0.5, normalized=True).coords[0])
                    vertices = part.coords
                    start, end = vertices[0], vertices[-1]
                    yield _Edge(part, net, start, end,
                                before if clipped is path or start == path.coords[0] else None,
                                after if clipped is path or end == path.coords[-1] else None,
                                part.bounds, kind, id(poly), n, straight, ccw)
