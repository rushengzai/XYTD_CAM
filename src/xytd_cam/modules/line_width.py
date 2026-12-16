"""从最终铜面取横截面。原始线和弧只提供走向，不直接作为宽度结果。"""
from __future__ import annotations

import math
import warnings
from collections import defaultdict
from typing import NamedTuple

from .line_geometry import Finding
from shapely.errors import ShapelyDeprecationWarning, ShapelyError
from shapely.geometry import LineString, Point
from shapely.ops import unary_union
from shapely.strtree import STRtree
from shapely.prepared import prep


_EPS = 1e-9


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
    confirmed = set()
    for group in grid:
        values = crossings[group].values()
        for member in members[group]:
            a, b = sorted(_dot(pt, axes[group]) for pt in member.path.coords)
            if min(b, max(values)) - max(a, min(values)) > _EPS:
                confirmed.add(member.index)
    uncertain = {member.index for group in suspect - grid for member in members[group]}
    return confirmed, uncertain


class _Strip(NamedTuple):
    path: LineString
    value: float
    category: str
    kind: str = "width"
    note: str = ""


def _cuts(path, near, half):
    """用两侧边缘和轴线与相邻铜的交点分段，保留任意短的独立段。"""
    length = path.length
    stations = {0., length}
    for geom in near:
        for piece in _pieces(path.intersection(geom)):
            coords = piece.coords
            for xy in (coords[0], coords[-1]):
                stations.add(path.project(Point(xy)))
    if len(path.coords) == 2:
        dx, dy = _axis(path)
        for side in (half, -half):
            edge = LineString([_offset(p, (-dy, dx), side) for p in path.coords])
            for geom in near:
                for piece in _pieces(edge.intersection(geom)):
                    coords = piece.coords
                    for xy in (coords[0], coords[-1]):
                        stations.add(edge.project(Point(xy)))
    else:
        # 弧的细分点只控制绘制误差。仅在两侧铜边接触关系改变处切分，
        # 不能把每条离散弦都当成一次独立测量。
        for geom in near:
            for piece in _pieces(path.intersection(geom.buffer(half, resolution=4))):
                for xy in (piece.coords[0], piece.coords[-1]):
                    stations.add(path.project(Point(xy)))
    return sorted(stations)


def _section(copper, center, direction, reach):
    normal = -direction[1], direction[0]
    ray = LineString([_offset(center, normal, -reach), _offset(center, normal, reach)])
    for piece in _pieces(ray.intersection(copper)):
        if piece.geom_type != "LineString":
            continue
        ends = sorted(ray.project(Point(p)) - reach for p in (piece.coords[0], piece.coords[-1]))
        if ends[0] < 0 < ends[1] and max(abs(e) for e in ends) < reach - _EPS:
            return ends
    return None


def _strokes(f, near, profile, cache):
    if not near or not f.path or f.path.length <= _EPS or f.width <= 0:
        return
    active = f.path.intersection(profile) if profile is not None else f.path
    half = f.width / 2
    key = frozenset([f.index] + [other.index for other in near])
    if key not in cache:
        cache[key] = unary_union([f.geom] + [other.geom for other in near])
    copper = cache[key]
    axis = _axis(f.path) if f.kind == "L" else None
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
        cuts = _cuts(path, [g.geom for g in near] + [f.geom], half)
        for lo, hi in zip(cuts, cuts[1:]):
            if hi - lo <= _EPS:
                continue
            a, b = path.interpolate(lo).coords[0], path.interpolate(hi).coords[0]
            distance = (lo + hi) / 2
            point = path.interpolate(distance)
            if f.kind == "A":
                step = min((hi - lo) / 3, 0.000001)
                tangent = (path.interpolate(distance - step).coords[0],
                           path.interpolate(distance + step).coords[0])
                if math.dist(*tangent) <= _EPS:
                    continue
                d = _unit(*tangent)
            else:
                d = _unit(a, b)
            if not f.geom.covers(point):
                continue
            center = point.coords[0]
            if any(g.covers(point) for g in other_copper):
                continue
            edges = _section(copper, center, d, reach)
            if not edges:
                continue
            width = edges[1] - edges[0]
            if width > f.width + max(1e-7, f.width * 1e-4):
                if not parallel:
                    continue
                merged = edges if bundle is copper else _section(bundle, center, d, reach)
                if not merged or any(abs(x - y) > _EPS for x, y in zip(edges, merged)):
                    continue
            normal = -d[1], d[0]
            offset = sum(edges) / 2
            coords = (a, center, b) if f.kind == "A" else (a, b)
            segment = LineString([_offset(p, normal, offset) for p in coords])
            if profile is not None and not profile.covers(segment.interpolate(0.5, normalized=True)):
                continue
            yield _Strip(segment, width, f.symbol if width <= f.width + _EPS else "组合线路")


def _surface_candidates(surface, near, profile, incomplete):
    """查找朝向相反的两侧边界，在重叠投影区复核完整横截面和端部扩张。"""
    pads = [f.geom for f in near if f.kind == "P"]
    for poly in _pieces(surface.geom):
        if poly.geom_type != "Polygon":
            continue
        edges = []
        for ring in [poly.exterior] + list(poly.interiors):
            xy = list(ring.coords)
            for a, b in zip(xy, xy[1:]):
                if math.dist(a, b) > _EPS:
                    edges.append((a, b, _unit(a, b)))
        if len(edges) <= 4 and not any(poly.intersects(f.geom) for f in near):
            # 孤立的矩形或梯形条带与孤立单根 Line 相同。
            continue
        if len(edges) > 512:
            origin = f"Surface #{surface.index}"
            incomplete.append(f"{origin} 边界过多，需复核线宽和颈缩")
            continue
        copper = unary_union([surface.geom] + [f.geom for f in near])
        for i, (a, b, d) in enumerate(edges):
            for c, e, reverse in edges[i + 1:]:
                # 排除相邻边，允许线性渐变。
                if a == e or b == c or _dot(d, reverse) > -0.90:
                    continue
                direction = _unit(reverse, d)
                normal = (-direction[1], direction[0])
                lo = max(_dot(a, direction), _dot(e, direction))
                hi = min(_dot(b, direction), _dot(c, direction))
                if hi - lo <= _EPS:
                    continue
                def at(station):
                    left = _offset(a, d, (station - _dot(a, direction)) / _dot(d, direction))
                    right = _offset(c, reverse, (station - _dot(c, direction)) / _dot(reverse, direction))
                    return ((left[0] + right[0]) / 2, (left[1] + right[1]) / 2), math.dist(left, right)

                start, w0 = at(lo)
                end, w1 = at(hi)
                if min(w0, w1) <= _EPS:
                    continue
                mid, middle = at((lo + hi) / 2)
                if not poly.contains(Point(mid)):
                    continue
                centers = (start, end)
                axis = LineString(centers)
                contacts = sum(p.intersects(axis) for p in pads)
                expanded = 0
                for pt, sign, width in ((start, -1, w0), (end, 1, w1)):
                    beyond = _offset(pt, direction, width * 0.05 * sign)
                    expanded += all(poly.covers(Point(_offset(beyond, normal, s * width * .7)))
                                    for s in (-1, 1))
                if expanded == 2 and contacts == 0:
                    kind, note = "neck", "两端铜面扩张"
                elif hi - lo > middle * 1.5 or contacts >= 2 or contacts and hi - lo >= middle:
                    kind, note = "width", ""
                else:
                    continue
                # 焊盘或局部覆盖物可能遮住轴线中点，分段复核，保留外露的极短桥。
                visible = axis if profile is None else axis.intersection(profile)
                for sub in _pieces(visible):
                    if sub.length <= _EPS:
                        continue
                    cuts = _cuts(sub, [other.geom for other in near], middle / 2)
                    for left, right in zip(cuts, cuts[1:]):
                        if right - left <= _EPS:
                            continue
                        point = sub.interpolate((left + right) / 2)
                        if any(p.covers(point) for p in pads):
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
            strips.extend(_strokes(f, near, layer.profile, cache))
            if len(cache) > 128:
                cache.clear()
        except (ShapelyError, ValueError, ArithmeticError) as exc:
            incomplete.append(f"图元 #{f.index} 横截面计算失败：{exc}")
    return list(_merge(strips, layer.name)), mesh, incomplete
