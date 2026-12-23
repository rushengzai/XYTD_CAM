"""按最终铜面外露边界测量间距，网络连通性在裁剪前建立。"""
from __future__ import annotations

import math
import warnings
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import combinations_with_replacement
from typing import Optional

from .line_geometry import Finding, TOL, _resolution, _sweep

from shapely.errors import ShapelyDeprecationWarning
from shapely.geometry import LineString, Point, box
from shapely.ops import nearest_points
from shapely.prepared import prep
from shapely.strtree import STRtree

from .spacing_edges import (
    _CATEGORIES, _chains, _dot, _Edge, _edges, _EPS, _Index, _length, _LIMIT, _MAX_CANDIDATES, _networks,
    _outer_leads, _owner, _owners, _parts, _ring_ccw, _single_owner, SlotVia, _sub, _touches_wall,
)


def _shortest(a, b, radius):
    """平行边保留重叠区中点与连续范围，点测量只为可能命中的候选取坐标。"""
    if a.straight and b.straight:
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
    # 共端点的最近距离为零。两条曲边重复测距成本高，直接取最近点。
    # 起点对已在半径内或距离接近边界时，仍按最近点坐标复核。
    if a.start == b.start or a.start == b.end or a.end == b.start or a.end == b.end:
        return None
    if not a.straight and not b.straight:
        # 两轴投影均分离且最近框角正好是弧边端点时，包围盒下界已由实点取到。
        x1, y1, x2, y2 = a.bounds
        u1, v1, u2, v2 = b.bounds
        if (x2 < u1 or u2 < x1) and (y2 < v1 or v2 < y1):
            px, qx = (x2, u1) if x2 < u1 else (x1, u2)
            py, qy = (y2, v1) if y2 < v1 else (y1, v2)
            p, q = (px, py), (qx, qy)
            if math.dist(p, q) > radius + _EPS:
                return None
            if p in (a.start, a.end) and q in (b.start, b.end):
                return p, q, 0.
    elif (math.dist(a.start, b.start) > radius
            and a.geom.distance(b.geom) > radius + _EPS):
        return None
    p, q = nearest_points(a.geom, b.geom)
    return p.coords[0], q.coords[0], 0.


def _measure(layer, a, b, copper, radius):
    result = _shortest(a, b, radius)
    if result is None:
        return None
    p, q, span = result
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
        return Finding("review", category, layer.name, gap, x, y, span, axis=axis, p1=p, p2=q,
                       note="同网细槽接近曲线离散精度，复核实际铜面" if kind == "same" else "异网细缝接近曲线离散精度")
    return Finding(kind, category, layer.name, gap, x, y, span, axis=axis, p1=p, p2=q)


def _outside_grid(a, b, result):
    """同网时仅排除两侧均为网格的区间，连续的引出区域合并计数。"""
    if a.net != b.net or not (a.grid or a.leads) or not (b.grid or b.leads):
        yield result
        return
    if not result.span:
        p, q = nearest_points(a.geom, b.geom)
        for edge, point in ((a, p.coords[0]), (b, q.coords[0])):
            if any(_dot(_sub(u, point), _sub(v, point)) <= _EPS**2 for u, v in edge.leads):
                yield result
                return
        return
    # 两侧的引线投影到同一距离轴，取并集再限制在真实重叠范围内。
    mid, axis, half = (result.x, result.y), result.axis, result.span/2
    spans = []
    intervals = sorted(sorted(_dot(_sub(p, mid), axis) for p in pair)
                       for pair in a.leads + b.leads)
    for lo, hi in intervals:
        lo, hi = max(lo, -half), min(hi, half)
        if hi - lo <= _EPS:
            continue
        if spans and lo <= spans[-1][1] + _EPS:
            spans[-1] = spans[-1][0], max(hi, spans[-1][1])
        else:
            spans.append((lo, hi))
    for lo, hi in spans:
        offset = (lo + hi) / 2
        dx, dy = axis[0] * offset, axis[1] * offset
        p1, p2 = (((result.p1[0] + dx, result.p1[1] + dy), (result.p2[0] + dx, result.p2[1] + dy))
                  if result.p1 and result.p2 else ((), ()))
        yield replace(result, x=result.x + dx, y=result.y + dy, span=hi - lo, p1=p1, p2=p2)


@dataclass
class _ScanRound:
    """可选的逐轮诊断，默认不建记录。added 按去重后、合并连续段端点前计。"""
    layer: str
    radius: float
    missing: tuple
    hits: int = 0
    distances: int = 0
    measurements: int = 0
    added: int = 0
    capped: bool = False


def _recess_axis(edge, copper, ccw):
    """仅在两端都是明确凹角，且端点背后有实铜时允许按投影排除。"""
    if (edge.kind != "L" or edge.ring or edge.before is None or edge.after is None
            or not edge.straight):
        return None
    x1, y1, x2, y2 = edge.bounds
    if x1 != x2 and y1 != y2:
        return None
    axis = 0 if y1 == y2 else 1
    normal = 1 - axis
    # 按外环方向确定铜内侧。两条邻边都必须向端点以外延伸并明显折向铜外。
    forward = edge.end[axis] > edge.start[axis]
    inward = (1 if forward == ccw else -1) * (1 if axis == 0 else -1)
    d = 10*_EPS
    for pt, other, adj in ((edge.start, edge.end, edge.before), (edge.end, edge.start, edge.after)):
        v = _sub(adj, pt)
        length = _length(v)
        along = v[axis] if pt[axis] > other[axis] else -v[axis]
        if length <= 100*_EPS or min(along, -inward*v[normal]) <= .2*length:
            return None
        # 从端点向外的单位向量，若朝铜内的分量不足 0.1，与邻边单位向量的
        # 点积就大于 0.09，过不了 supports。其余连线在距端点 10*EPS 处
        # 必穿过下方矩形。先核实矩形有实铜，避免误剪极薄铜或附近镂空。
        a, b = pt[axis], pt[normal]
        lo, hi = (a-2*d, b+.05*d*inward), (a+2*d, b+2*d*inward)
        if axis:
            lo, hi = lo[::-1], hi[::-1]
        if not copper.contains(box(*lo, *hi)):
            return None
    return axis


def _outside(edge, axis, other):
    # 仅允许落入端点判定容差内的投影误差。跨入直边内部仍须精算。
    return (other.bounds[axis+2] <= edge.bounds[axis] + _EPS/8 or
            other.bounds[axis] >= edge.bounds[axis+2] - _EPS/8)


def _round_core(feature):
    """仅接受完整的圆头直线或圆焊盘，排除负片切口与未知形状。"""
    if feature.width <= 0:
        return None
    if (feature.kind == "L" and feature.path is not None
            and len(feature.path.coords) == 2 and feature.path.length > _EPS):
        if feature.geom.equals(_sweep(feature.path, "r", feature.width, feature.width, TOL)):
            return feature.path
    if feature.kind == "P" and feature.symbol.lower().startswith("r"):
        x, y, u, v = feature.geom.bounds
        center = Point((x+u)/2, (y+v)/2)
        radius = feature.width/2
        if feature.geom.equals(center.buffer(radius, resolution=_resolution(radius, TOL))):
            return center
    return None


def _joint_gap(center, contacts, index, profile, spacing_limit_mm: Optional[float] = None):
    """两次测量须由同一端圆和对侧同一图元支持，并有唯一的解析最短连线。"""
    (first, a, p, q), (last, b, u, v) = contacts
    opposite = _single_owner(index, q)
    if (opposite is None or _single_owner(index, v) is not opposite
            or first.category != _CATEGORIES.get("L"+opposite.kind)
            or len({a.index, b.index, opposite.index}) != 3):
        return None
    core = _round_core(opposite)
    if core is None:
        return None
    target = nearest_points(center, core)[1]
    axis = LineString([center, target])
    r, s = a.width/2, opposite.width/2
    gap = axis.length - r - s
    if gap <= 2*TOL or max(abs(first.value-gap), abs(last.value-gap)) > 2*TOL:
        return None
    if spacing_limit_mm is not None and min(
            abs(g - spacing_limit_mm) for g in (gap, first.value, last.value)) <= 4*TOL:
        return None
    # 两段都必须从公共端点严格远离对侧，排除平行等距边或真实的第二个线端。
    origin, end = axis.coords
    for line in (a, b):
        path = _round_core(line)
        if path is None or abs(path.distance(core) - axis.length) > _EPS:
            return None
        other = path.coords[-1] if path.coords[0] == origin else path.coords[0]
        if _dot(_sub(other, origin), _sub(end, origin)) >= -_EPS*axis.length:
            return None
    # 覆盖两条离散连线、解析连线及其间短弧，不能跨 Profile 缺口或第三方铜面。
    left, right = axis.interpolate(r), axis.interpolate(-s)
    reach = max(left.distance(p), left.distance(u), right.distance(q), right.distance(v))
    window = LineString([p, q, u, v, left, right]).convex_hull.buffer(reach + TOL)
    if profile is not None and not profile.covers(window):
        return None
    if any(f.index not in (a.index, b.index, opposite.index) and f.geom.intersects(window)
           for f in index.query(window)):
        return None
    mid = axis.interpolate(r + gap/2)
    return replace(first, value=gap, x=mid.x, y=mid.y,
                   p1=axis.interpolate(r).coords[0], p2=axis.interpolate(r + gap).coords[0])


def _merge_round_joints(edge, keys, collected, index, profile, spacing_limit_mm: Optional[float] = None):
    """按原始端点及直径归组，不按中点距离合并相邻间距。"""
    if edge.kind == "L" and not edge.straight:
        return
    joints = defaultdict(list)
    for key in keys:
        item = collected[key]
        mid = Point(item.x, item.y)
        q = nearest_points(mid, edge.geom)[1]
        if abs(2*q.distance(mid) - item.value) > _EPS:
            continue
        p = Point(2*item.x-q.x, 2*item.y-q.y)
        line = _single_owner(index, p)
        if line is None or line.kind != "L" or line.path is None:
            continue
        point = p.coords[0]
        ends = [xy for xy in line.path.coords if abs(math.dist(xy, point)-line.width/2) < _EPS]
        if len(ends) == 1:
            joints[ends[0], line.width].append((key, line, p, q))
    for (xy, _), group in joints.items():
        if len(group) != 2:
            continue
        contacts = [(collected[key], line, p, q) for key, line, p, q in group]
        gap = _joint_gap(Point(xy), contacts, index, profile, spacing_limit_mm)
        if gap is not None:
            collected[group[0][0]] = gap
            del collected[group[1][0]]


def _scan(layer, islands, grids, findings, errors, stats=None, spacing_limit_mm: Optional[float] = None):
    index = _Index((f.geom, f) for f in layer.features)
    edges = list(_edges(layer, islands, index, grids, findings))
    if not edges:
        return
    groups = defaultdict(set)
    for e in edges:
        groups[e.kind].add(e.net)
    needed = {_CATEGORIES.get("".join(sorted((a, b))), "unknown")
              for a, b in combinations_with_replacement(groups, 2)
              if len(groups[a] | groups[b]) > 1}
    left, bottom, right, top = layer.copper.bounds
    diagonal = math.hypot(right-left, top-bottom)
    radius = max(spacing_limit_mm or 0.0, _LIMIT) + 5*TOL
    previous = -1.
    span_ends = set()
    collected = {}
    pad_points = defaultdict(list)
    line_points = defaultdict(list)

    def identity(kind, x, y, value):
        return kind, round(x, 7), round(y, 7), round(value, 7)

    def convex_pad(poly, net):
        # non_convex 还包含跨孔连通的多个凸岛，遇到这种网络再按单岛确认。
        if net in non_convex and (counts[net] == 1 or not poly.equals(poly.convex_hull)):
            return False
        return [f.kind for f in index.query(poly) if poly.intersects(f.geom)] == ["P"]

    def finish():
        # 两凸焊盘的最短连线互相平行，等距位置连续。直边与圆角交界处
        # 同一对离散弦的两端可能各被计一次，按弦中点定位，不虚报直边长度。
        shapes = {id(p): (p, n) for p, n in islands} if pad_points else {}
        for pair, keys in pad_points.items():
            if len(keys) < 2:
                continue
            points = [k for k in keys if k not in span_ends]
            if len(points) != 2:
                continue
            first, last = (collected[k] for k in points)
            if first.kind != last.kind or abs(first.value-last.value) > 1e-10:
                continue
            (a, n), (b, m) = (shapes[i] for i in pair)
            if not convex_pad(a, n) or not convex_pad(b, m) or abs(a.distance(b)-first.value) > 1e-10:
                continue
            middle = LineString([(first.x, first.y), (last.x, last.y)])
            radius = first.value/2 - _EPS
            window = middle.buffer(radius, cap_style=3)
            if layer.profile is not None and not layer.profile.covers(window):
                continue
            if any(middle.distance(f.geom) < radius for f in index.query(window)):
                continue
            nx, ny = (first.x + last.x) / 2, (first.y + last.y) / 2
            dx, dy = nx - first.x, ny - first.y
            p1, p2 = (((first.p1[0] + dx, first.p1[1] + dy), (first.p2[0] + dx, first.p2[1] + dy))
                      if first.p1 and first.p2 else ((), ()))
            collected[points[0]] = replace(first, x=nx, y=ny, p1=p1, p2=p2)
            del collected[points[1]]
        for (i, _, _), keys in line_points.items():
            if len(keys) < 2:
                continue
            points = [k for k in keys if k not in span_ends and k in collected]
            if len(points) >= 2:
                _merge_round_joints(edges[i], points, collected, index, layer.profile, spacing_limit_mm)
        findings.extend(val for key, val in collected.items() if key not in span_ends)

    best = {}
    counts = defaultdict(int)
    for _, net in islands:
        counts[net] += 1
    non_convex = {n for p, n in islands if counts[n] > 1 or not p.equals(p.convex_hull)}
    same_possible = any(e.net in non_convex and not e.grid for e in edges)
    if not needed and not same_possible:
        return
    tree = _Index((e.geom, i) for i, e in enumerate(edges))
    copper = prep(layer.copper)
    # 只优化走线直边与焊盘曲边的异网比较。内孔、斜线、裁断端及同网保持精算。
    if "p2c" in needed:
        axes = [_recess_axis(e, copper, e.ccw) for e in edges]
        curved = [e.kind == "P" and not e.ring and not e.straight for e in edges]
    categories = {(a, b): _CATEGORIES.get("".join(sorted((a, b))), "unknown")
                  for a in groups for b in groups}
    # 半径倍增，首次找到某类合格结果后仍完成该轮，避免仅取首条。
    attempts = 0
    all_hits = None
    while True:
        if stats is not None:
            missing = needed.difference(best)
            if same_possible and "same" not in best:
                missing.add("same")
            row = _ScanRound(layer.name, radius, tuple(sorted(missing)))
            stats.append(row)
        for i, a in enumerate(edges):
            x1, y1, x2, y2 = a.bounds
            xlo, ylo, xhi, yhi = x1-radius, y1-radius, x2+radius, y2+radius
            if xlo <= left and ylo <= bottom and xhi >= right and yhi >= top:
                # 查询框已覆盖全层。保留本棵树的实际遍历顺序，候选上限仍按原顺序触发。
                if all_hits is None:
                    all_hits = tuple(tree.query(box(xlo, ylo, xhi, yhi)))
                candidates = all_hits
            else:
                candidates = tree.query(box(xlo, ylo, xhi, yhi))
            for j in candidates:
                if stats is not None:
                    row.hits += 1
                if j <= i:
                    continue
                b = edges[j]
                # 同一铜岛的不同内孔之间必有铜面阻隔。
                if a.island == b.island and a.ring != b.ring:
                    continue
                if a.net == b.net and (a.net not in non_convex or (a.grid and b.grid)):
                    continue
                key = "same" if a.net == b.net else categories[a.kind, b.kind]
                if key in best and previous >= best[key]:
                    continue
                u1, v1, u2, v2 = b.bounds
                lower = max(x1-u2, u1-x2, y1-v2, v1-y2, 0.)
                if lower > radius:
                    continue
                if key == "p2c" and lower > 100*_EPS:
                    if axes[i] is not None and curved[j] and _outside(a, axes[i], b):
                        continue
                    if axes[j] is not None and curved[i] and _outside(b, axes[j], a):
                        continue
                if lower <= previous:
                    # 任意一对端点的距离都是最短距离的上界。上轮已覆盖时无需再问 GEOS。
                    if math.dist(a.start, b.start) < previous - _EPS:
                        continue
                    if stats is not None:
                        row.distances += 1
                    if a.geom.distance(b.geom) <= previous:
                        continue
                attempts += 1
                if attempts > _MAX_CANDIDATES:
                    if stats is not None:
                        row.capped = True
                    errors.append(f"{layer.name} 铜边候选过多，远距搜索未完成")
                    finish()
                    return
                if stats is not None:
                    row.measurements += 1
                measured = _measure(layer, a, b, copper, radius)
                if measured is None:
                    continue
                for result in _outside_grid(a, b, measured):
                    ident = identity(result.kind, result.x, result.y, result.value)
                    if ident in collected:
                        continue
                    collected[ident] = result
                    if (result.category == "p2p" and not result.span and
                            result.kind != "review" and a.island != b.island):
                        pad_points[a.island, b.island].append(ident)
                    if result.kind == "spacing" and not result.span:
                        if b.kind == "L" and a.kind in ("P", "L"):
                            line_points[i, b.island, b.ring].append(ident)
                        if a.kind == "L" and b.kind in ("P", "L"):
                            line_points[j, a.island, a.ring].append(ident)
                    if stats is not None:
                        row.added += 1
                    if result.span > _EPS:
                        u = result.axis
                        for offset in (-result.span/2, result.span/2):
                            span_ends.add(identity(result.kind, result.x+u[0]*offset,
                                                   result.y+u[1]*offset, result.value))
                    if spacing_limit_mm is None or result.value >= spacing_limit_mm + 2*TOL or key == "same":
                        best[key] = min(best.get(key, math.inf), result.value)
        if radius >= diagonal or (needed.issubset(best) and ("same" in best or not same_possible)):
            finish()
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


def analyze_spacing(layers, selected, grids, vias, stats=None, *, spacing_limit_mm: Optional[float] = None):
    """返回选层连续间距区域及未完成原因。传入列表时追加逐层逐轮的搜索统计。"""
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
        _scan(layers[name], islands[name], grids.get(name, set()), findings, errors, stats, spacing_limit_mm)
    return findings, errors
