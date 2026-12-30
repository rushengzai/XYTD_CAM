"""按最终铜面外露边界测量间距，网络连通性在裁剪前建立。"""
from __future__ import annotations

import math
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from itertools import combinations_with_replacement
from typing import Optional

from .geometry import Finding, TOL, _resolution, _sweep

import numpy as np
import shapely
from shapely.geometry import LineString, Point, box
from shapely.ops import nearest_points
from shapely.prepared import prep

from .spacing_edges import (
    _CATEGORIES, _dot, _Edge, _edges, _EPS, _Index, _length, _LIMIT, _MAX_CANDIDATES, _networks,
    _island_labels, _ring_ccw, _single_owner, SlotVia, _sub,
)


__all__ = [
    "analyze_spacing", "SlotVia", "_Edge", "_ring_ccw",
]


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
    x, y = (p[0]+q[0])/2, (p[1]+q[1])/2
    direction = _sub(a.end, a.start)
    axis = tuple(v/_length(direction) for v in direction) if span > _EPS else ()
    if gap <= 2*TOL:
        return Finding("review", category, layer.name, gap, x, y, span, axis=axis, p1=p, p2=q,
                       note="异网细缝接近曲线离散精度")
    return Finding("spacing", category, layer.name, gap, x, y, span, axis=axis, p1=p, p2=q)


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
        if feature.geom.equals(center.buffer(radius, quad_segs=_resolution(radius, TOL))):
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


class _Candidates:
    """每层只构建一次索引和边属性。各轮按 STRtree 的返回顺序筛选。"""

    def __init__(self, edges, copper, needed):
        self.geom = np.asarray([e.geom for e in edges], dtype=object)
        self.tree = shapely.STRtree(self.geom)
        self.bounds = np.array([e.bounds for e in edges]).T.copy()
        self.sx, self.sy = np.array([e.start for e in edges]).T.copy()
        self.net = np.array([e.net for e in edges], dtype=np.int64)
        kinds = sorted({e.kind for e in edges})
        self.kind = np.array([kinds.index(e.kind) for e in edges], dtype=np.int8)
        self.categories = np.array([[_CATEGORIES.get("".join(sorted((a, b))), "unknown")
                                     for b in kinds] for a in kinds])
        self.axes = None
        if "p2c" in needed:
            axes = [_recess_axis(e, copper, e.ccw) for e in edges]
            if any(axis is not None for axis in axes):
                self.axes = np.array([-1 if axis is None else axis for axis in axes], dtype=np.int8)
                self.curved = np.array([e.kind == "P" and not e.ring and not e.straight for e in edges])

    def _outside(self, i, j):
        axis = self.axes[i]
        bounds = self.bounds
        return ((axis >= 0) & self.curved[j] &
                ((bounds[axis+2, j] <= bounds[axis, i] + _EPS/8) |
                 (bounds[axis, j] >= bounds[axis+2, i] - _EPS/8)))

    def pairs(self, radius, previous, closed, row):
        x1, y1, x2, y2 = self.bounds
        windows = shapely.box(x1-radius, y1-radius, x2+radius, y2+radius)
        i, j = self.tree.query(windows)
        if row is not None:
            row.hits = len(i)
        keep = (i < j) & (self.net[i] != self.net[j])
        i, j = i[keep], j[keep]
        if closed:
            active = ~np.isin(self.categories, list(closed))
            keep = active[self.kind[i], self.kind[j]]
            i, j = i[keep], j[keep]
        lower = np.maximum.reduce((x1[i]-x2[j], x1[j]-x2[i], y1[i]-y2[j], y1[j]-y2[i]))
        keep = lower <= radius
        if self.axes is not None:
            keep &= ~((lower > 100*_EPS) & (self._outside(i, j) | self._outside(j, i)))
        if previous >= 0:
            # 起点距离为距离上界。其余跨轮重复候选由 GEOS 批量核对。
            old = keep & (lower <= previous)
            keep[old] = np.hypot(self.sx[i[old]]-self.sx[j[old]], self.sy[i[old]]-self.sy[j[old]]) >= previous-_EPS
            old &= keep
            if row is not None:
                row.distances = int(old.sum())
            keep[old] = shapely.distance(self.geom[i[old]], self.geom[j[old]]) > previous
        # 仅转换可能进入精算的索引，额外一对用来触发上限诊断。
        take = np.flatnonzero(keep)[:_MAX_CANDIDATES+1]
        return zip(i[take].tolist(), j[take].tolist())


def _identity(kind, x, y, value):
    return kind, round(x, 7), round(y, 7), round(value, 7)


class _Results:
    def __init__(self, edges):
        self.edges = edges
        self.island_ids = np.array([e.island for e in edges], dtype=np.int64)
        self.ring_ids = np.array([e.ring for e in edges], dtype=np.int32)
        self.span_ends = set()
        self.collected = {}
        self.pad_points = defaultdict(list)
        self.line_points = defaultdict(list)

    def add(self, i, j, result):
        ident = _identity(result.kind, result.x, result.y, result.value)
        if ident in self.collected:
            return False
        self.collected[ident] = result
        if result.span > _EPS:
            u = result.axis
            for offset in (-result.span/2, result.span/2):
                self.span_ends.add(_identity(result.kind, result.x+u[0]*offset, result.y+u[1]*offset, result.value))
        elif result.kind == "spacing":
            a, b = self.edges[i], self.edges[j]
            if result.category == "p2p":
                self.pad_points[self.island_ids[i], self.island_ids[j]].append(ident)
            if b.kind == "L" and a.kind in ("P", "L"):
                self.line_points[i, self.island_ids[j], self.ring_ids[j]].append(ident)
            if a.kind == "L" and b.kind in ("P", "L"):
                self.line_points[j, self.island_ids[i], self.ring_ids[i]].append(ident)
        return True

    def finish(self, layer, islands, index, findings, spacing_limit_mm):
        collected, span_ends = self.collected, self.span_ends

        def convex_pad(poly):
            return poly.equals(poly.convex_hull) and [f.kind for f in index.query(poly)
                                                      if poly.intersects(f.geom)] == ["P"]

        # 两凸焊盘的最短连线互相平行，等距位置连续。直边与圆角交界处
        # 同一对离散弦的两端可能各被计一次，按弦中点定位，不虚报直边长度。
        shapes = {id(p): p for p, _ in islands} if self.pad_points else {}
        for pair, keys in self.pad_points.items():
            if len(keys) < 2:
                continue
            points = [k for k in keys if k not in span_ends]
            if len(points) != 2:
                continue
            first, last = (collected[k] for k in points)
            if first.kind != last.kind or abs(first.value-last.value) > 1e-10:
                continue
            a, b = (shapes[i] for i in pair)
            if not convex_pad(a) or not convex_pad(b) or abs(a.distance(b)-first.value) > 1e-10:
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
        for (i, _, _), keys in self.line_points.items():
            if len(keys) < 2:
                continue
            points = [k for k in keys if k not in span_ends and k in collected]
            if len(points) >= 2:
                _merge_round_joints(self.edges[i], points, collected, index, layer.profile, spacing_limit_mm)
        findings.extend(val for key, val in collected.items() if key not in span_ends)


def _scan(layer, islands, findings, errors, stats=None, spacing_limit_mm: Optional[float] = None):
    if len({net for _, net in islands}) < 2:
        return
    index = _Index((f.geom, f) for f in layer.features)
    edges = list(_edges(layer, islands, index))
    groups = defaultdict(set)
    for e in edges:
        groups[e.kind].add(e.net)
    needed = {_CATEGORIES.get("".join(sorted((a, b))), "unknown")
              for a, b in combinations_with_replacement(groups, 2)
              if len(groups[a] | groups[b]) > 1}
    if not needed:
        return
    left, bottom, right, top = layer.copper.bounds
    diagonal = math.hypot(right-left, top-bottom)
    cap = max(spacing_limit_mm or 0.0, .508) + 5*TOL
    radius = max(spacing_limit_mm or 0.0, _LIMIT) + 5*TOL
    previous = -1.
    copper = prep(layer.copper)
    candidates = _Candidates(edges, copper, needed)
    results = _Results(edges)
    attempts = 0
    closed = set()
    best = {}
    while True:
        row = None
        if stats is not None:
            row = _ScanRound(layer.name, radius, tuple(sorted(needed - closed)))
            stats.append(row)
        for i, j in candidates.pairs(radius, previous, closed, row):
            if attempts >= _MAX_CANDIDATES:
                if row is not None:
                    row.capped = True
                errors.append(f"{layer.name} 铜边候选过多，远距搜索未完成")
                break
            attempts += 1
            if row is not None:
                row.measurements += 1
            result = _measure(layer, edges[i], edges[j], copper, radius)
            if result is None or not results.add(i, j, result):
                continue
            if row is not None:
                row.added += 1
            if result.kind == "spacing":
                key = result.category
                best[key] = min(best.get(key, math.inf), result.value)
                if spacing_limit_mm is None or result.value >= spacing_limit_mm + 2*TOL:
                    closed.add(key)
        else:
            # 本轮已覆盖门禁。仅命中超限也计入最小值，但在封顶前仍可寻找同类正常值。
            if radius < diagonal and not needed.issubset(closed) and (radius < cap or not best):
                previous, radius = radius, min(2*radius, cap) if radius < cap else 2*radius
                continue
        break
    results.finish(layer, islands, index, findings, spacing_limit_mm)


def _baseline(layers, islands, selected, findings):
    """用可靠网络名核对实际铜岛。先比较物理连通性，再按网络名归组。"""
    if not any(f.net for layer in layers.values() for f in layer.features):
        return islands
    labels, anchors = _island_labels(layers, islands, selected)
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


def analyze_spacing(layers, selected, grids, vias, stats=None, *, spacing_limit_mm: Optional[float] = None,
                    network_map=None):
    """网络统一建模后逐层独立扫描，按选层顺序合并结果和诊断。"""
    findings, errors = [], []
    islands = _baseline(layers, _networks(layers, vias), selected, findings)
    if network_map is not None:
        network_map.update((name, islands[name]) for name in selected if name in islands)
    groups = defaultdict(list)
    for item in findings:
        groups[item.layer].append(item)
    count = sum(bool(islands.get(name)) for name in selected)

    def scan_layer(name):
        rows = [] if count >= 2 and stats is not None else stats
        local, issues = list(groups.get(name, ())), []
        if name not in layers:
            issues.append(f"{name} 未取得线路铜面")
        elif islands[name]:
            _scan(layers[name], islands[name], local, issues, rows, spacing_limit_mm)
        return local, issues, rows

    if count >= 2:
        with ThreadPoolExecutor(max_workers=min(4, count)) as pool:
            results = list(pool.map(scan_layer, selected))
    else:
        results = map(scan_layer, selected)
    findings = []
    for local, issues, rows in results:
        findings.extend(local)
        errors.extend(issues)
        if stats is not None and rows is not stats:
            stats.extend(rows)
    return findings, errors
