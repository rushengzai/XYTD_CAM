"""阻抗线的实铜分组、开放中心线还原和双向唯一配对。"""
from __future__ import annotations

from collections import defaultdict
from itertools import pairwise
from math import dist, isfinite

from shapely import LineString, Point as GeoPoint, Polygon, STRtree, line_merge, union_all

from .model import Issue, Line, Pair, Trace


_JOIN = 0.0005  # mm，限定于铜面已连通的共线小断口
_EPS = 1e-9


def _components(lines, axes, tree):
    """按圆头线实际接触分组。非共线断口、分叉等整组交给拓扑检查。"""
    remaining = set(range(len(lines)))
    max_width = max(line.width for line in lines)
    for root in range(len(lines)):
        if root not in remaining:
            continue
        remaining.remove(root)
        ids = [root]
        for i in ids:
            search = (lines[i].width + max_width) / 2 + _EPS
            for index in tree.query(axes[i], predicate="dwithin", distance=search):
                j = int(index)
                if j not in remaining:
                    continue
                if axes[i].distance(axes[j]) <= (lines[i].width + lines[j].width) / 2 + _EPS:
                    remaining.remove(j)
                    ids.append(j)
        yield tuple(sorted(ids))


def _bridges(parts):
    """只连接两个相向伸出且严格共线的端点，原有断开的实铜不能跨越。"""
    ends = []
    for path in parts:
        ends.extend(((path.coords[0], path.coords[1]), (path.coords[-1], path.coords[-2])))
    tree = STRtree([GeoPoint(p) for p, _ in ends])
    for i, (a, before) in enumerate(ends):
        for j in tree.query(GeoPoint(a), predicate="dwithin", distance=_JOIN + _EPS):
            if j <= i or i // 2 == j // 2:
                continue
            b, after = ends[j]
            if a == b:
                continue
            axis = LineString([before, after])
            if (axis.distance(GeoPoint(a)) <= _EPS and axis.distance(GeoPoint(b)) <= _EPS
                    and dist(before, a) < dist(before, b)):
                yield LineString([a, b])


def _path(ids, axes):
    if any(axes[i].length <= _EPS for i in ids):
        return None
    # 对原图元做几何并集，消除同轴重复回描，同时保留原编号供精确写回。
    merged = line_merge(union_all([axes[i] for i in ids]))
    if merged.geom_type == "MultiLineString":
        parts = list(merged.geoms)
        merged = line_merge(union_all(parts + list(_bridges(parts))))
    if merged.geom_type != "LineString" or merged.is_closed or not merged.is_simple:
        return None
    points = tuple(merged.simplify(_EPS).coords)
    for a, b, c in zip(points, points[1:], points[2:]):
        dot = (b[0]-a[0])*(c[0]-b[0]) + (b[1]-a[1])*(c[1]-b[1])
        if dot < -0.9 * dist(a, b) * dist(b, c):
            return None
    return Trace(ids, min(points, points[::-1]))


def _support(a, b, c, d, limit, tree, own):
    """在局部切向轴上求共同投影，排除中间被第三条线路挡住的段。"""
    length = dist(a, b)
    dx, dy = (b[0]-a[0])/length, (b[1]-a[1])/length
    s = (c[0]-a[0])*dx + (c[1]-a[1])*dy
    t = (d[0]-a[0])*dx + (d[1]-a[1])*dy
    lo, hi = max(0., min(s, t)), min(length, max(s, t))
    if hi - lo <= _EPS:
        return None
    offset = (c[1]-a[1])*dx - (c[0]-a[0])*dy
    delta = (d[1]-c[1])*dx - (d[0]-c[0])*dy
    if abs(delta) > 0.005 * dist(c, d):
        return None
    gap_lo = offset + delta * (lo-s) / (t-s)
    gap_hi = offset + delta * (hi-s) / (t-s)
    if gap_lo * gap_hi <= 0 or max(abs(gap_lo), abs(gap_hi)) > limit:
        return None
    # 检查整个投影重合区，以免跨过不在中点的短线。
    x, y = a[0]+lo*dx, a[1]+lo*dy
    u, v = a[0]+hi*dx, a[1]+hi*dy
    strip = Polygon([(x, y), (u, v), (u-gap_hi*dy, v+gap_hi*dx), (x-gap_lo*dy, y+gap_lo*dx)])
    if any(j not in own for j in tree.query(strip, predicate="intersects")):
        return None
    return abs(gap_lo + gap_hi)/2, hi-lo, s > t


def _candidate(left, right, limit, tree):
    own = set(left.ids + right.ids)
    matches = []
    for a, b in pairwise(left.points):
        for c, d in pairwise(right.points):
            match = _support(a, b, c, d, limit, tree, own)
            if match:
                matches.append(match)
    if not matches:
        return None
    # 用共同投影长度加权的间距中位数，散开段和零星短段不主导配对。
    half = sum(m[1] for m in matches) / 2
    for pitch, length, _ in sorted(matches):
        half -= length
        if half <= 0:
            break
    spans = [0., 0.]
    for gap, length, reverse in matches:
        if abs(gap - pitch) <= max(_JOIN, pitch * 0.05):
            spans[reverse] += length
    total = max(LineString(left.points).length, LineString(right.points).length)
    support = max(spans)
    # 至少三分之一共同稳定并行，避免仅在拐角附近或短暂擦肩时误配。
    if support < max(total / 3, 2*pitch) or min(spans) > support / 2:
        return None
    return min(1., support/total) / pitch, spans[1] > spans[0]


def pair_lines(lines: tuple[Line, ...]) -> tuple[tuple[Pair, ...], tuple[Issue, ...]]:
    """输入仅含用户选中的正片圆头线段，输出编号始终对应原始输入下标。"""
    if not lines:
        return (), ()
    if any(l.width <= 0 or not all(map(isfinite, (*l.start, *l.end, l.width))) for l in lines):
        raise ValueError("阻抗线坐标或线宽无效")
    axes = [LineString([l.start, l.end]) if l.start != l.end else GeoPoint(l.start) for l in lines]
    tree = STRtree(axes)
    traces, issues = [], []
    for ids in _components(lines, axes, tree):
        trace = _path(ids, axes)
        if trace:
            traces.append(trace)
        else:
            issues.append(Issue(ids, lines[ids[0]].start, "无法还原单根开放走线，请检查分叉、断口或自交"))
    traces.sort(key=lambda t: t.points)
    widths = [min(lines[k].width for k in trace.ids) for trace in traces]
    paths = [LineString(t.points) for t in traces]
    index = STRtree(paths)
    candidates = defaultdict(list)
    for i, left in enumerate(traces):
        # 以原始线宽约束候选范围，避免漏选后强行跨较大空白配对。
        radius = max(0.4, 6 * widths[i])
        for other in index.query(paths[i], predicate="dwithin", distance=radius):
            j = int(other)
            if j <= i:
                continue
            match = _candidate(left, traces[j], min(radius, max(0.4, 6 * widths[j])), tree)
            if match:
                score, reverse = match
                candidates[i].append((score, j, reverse))
                candidates[j].append((score, i, reverse))
    best = {}
    for i, options in candidates.items():
        options.sort(reverse=True)
        if len(options) == 1 or options[0][0] > 1.2 * options[1][0]:
            best[i] = options[0][1:]
    pairs = []
    for i, left in enumerate(traces):
        j, reverse = best.get(i, (-1, False))
        if best.get(j) != (i, reverse):
            issues.append(Issue(left.ids, left.points[0], "未找到唯一且互相对应的差分线"))
        elif i < j:
            right = traces[j]
            if reverse:
                right = Trace(right.ids, right.points[::-1])
            pairs.append((left, right))
    return tuple(pairs), tuple(issues)
