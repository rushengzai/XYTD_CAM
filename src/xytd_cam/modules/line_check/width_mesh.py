"""Width mesh."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import replace
from typing import NamedTuple
import numpy as np
import shapely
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


def _hole_rows(centers, direction, tolerance):
    """在孔阵自身坐标系归并同行孔，避免将斜向排列误作离散孔。"""
    x, y = direction
    u, v = (centers @ np.array([[x, -y], [y, x]])).T
    order = np.argsort(v)
    rows, row = [], []
    for i in order:
        if row and v[i] - v[row[0]] > tolerance:
            rows.append(sorted(row, key=u.__getitem__))
            row = []
        row.append(i)
    rows.append(sorted(row, key=u.__getitem__))
    return [row for row in rows if len(row) >= 2], u, v


def _regular_hole_cells(rows, u, v, sizes, tolerance):
    cells = []
    for upper, lower in zip(rows, rows[1:]):
        # 两行中至少两列相互对齐，构成非退化的 2×2 重复单元。
        j = 0
        previous = None
        for i in upper:
            while j < len(lower) and u[lower[j]] < u[i] - tolerance:
                j += 1
            if j == len(lower) or abs(u[lower[j]] - u[i]) > tolerance:
                continue
            if previous is not None:
                cells.append((*previous, i, lower[j]))
            previous = i, lower[j]
            j += 1
    if not cells:
        return set()
    cells = np.asarray(cells)
    dimensions = sizes[cells]
    same_size = dimensions.max(axis=1) <= dimensions.min(axis=1) * (1.05, 1.05, 1.10)
    cells = cells[np.all(same_size, axis=1)]
    # 多排或多列时还要核对相邻单元节距，排除间隔不规则的避让孔。
    for positions, end in ((u, 2), (v, 1)):
        if not len(cells):
            return set()
        pitch = positions[cells[:, end]] - positions[cells[:, 0]]
        cells = cells[np.isclose(pitch, np.median(pitch), rtol=.05, atol=_EPS)]
    return set(cells.ravel().tolist())


def _mesh_holes(poly):
    """返回参与二维规则孔阵的内环编号。其他内环（包括孤立避让孔）不省略。"""
    count = len(poly.interiors)
    if count < 4:
        return set()
    holes = shapely.polygons(shapely.get_interior_ring(poly, np.arange(count)))
    bounds = shapely.bounds(holes)
    sizes = np.column_stack((bounds[:, 2:] - bounds[:, :2], shapely.area(holes)))
    points = shapely.centroid(holes)
    centers = shapely.get_coordinates(points)
    # 主方向取重复最多的近邻方向，正交方向等价。圆孔不依赖轮廓起点。
    a, b = STRtree(points).query_nearest(points, exclusive=True, all_matches=False)
    if not len(a):
        return set()
    vectors = centers[b] - centers[a]
    angles = np.arctan2(vectors[:, 1], vectors[:, 0])
    bins = np.rint(np.degrees(angles)).astype(int) % 90
    dominant = np.bincount(bins).argmax()
    angle = np.angle(np.mean(np.exp(4j * angles[bins == dominant]))) / 4
    tolerance = .05 * np.median(np.min(sizes[:, :2], axis=1))
    rows, u, v = _hole_rows(centers, (math.cos(angle), math.sin(angle)), tolerance)
    return _regular_hole_cells(rows, u, v, sizes, tolerance)


class _Mesh(set):
    """集合只收录完整网格图元。跨越出口的图元另存从其起点量起的网格区间。"""
    def __init__(self):
        super().__init__()
        self.partial = {}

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


def _crossings(features, neighbours):
    # 一条网格边可能在每个交点被拆分。先沿同方向、同宽的公共端点串接。
    members = defaultdict(list)
    merged = {}
    seen = set()
    axes = {}
    paths = {}
    for f in features:
        if f.kind != "L" or not f.path or f.path.length <= _EPS:
            continue
        path = f.path if f.geom.covers(f.path) else f.path.intersection(f.geom)
        # 负片裁去端部时只数实铜交点，不跨断口拼成闭合网孔。
        if path.geom_type == "LineString" and path.length > _EPS:
            axes[f.index] = _axis(f.path)
            paths[f.index] = path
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
                if paths[current.index].distance(paths[other.index]) <= _EPS:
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
            a, b = paths[f.index], paths[other.index]
            point = a.intersection(b)
            # 旋转后的端点与相交轴线可能只差浮点舍入量。
            if point.is_empty and a.distance(b) <= _EPS:
                point = nearest_points(a, b)[0]
            if point.geom_type == "Point" and not point.is_empty:
                i, j = merged[f.index], merged[other.index]
                xy = point.coords[0]
                crossings[i][j] = _dot(xy, axes[i])
                crossings[j][i] = _dot(xy, axes[j])
    return members, axes, crossings


def _adjacent(axes, crossings):
    """相邻交点按交叉线方向分组。不同方向的引线不会打断周期。"""
    adjacent = {}
    for i, row in crossings.items():
        directions = defaultdict(list)
        for j in row:
            x, y = axes[j]
            directions[round(math.atan2(y, x) * 1e6 / math.pi) % 1_000_000].append(j)
        for parallel in directions.values():
            parallel.sort(key=row.__getitem__)
            for n, j in enumerate(parallel):
                adjacent[i, j] = [(k, abs(row[k] - row[j]))
                                  for k in parallel[max(n - 1, 0):n + 2]
                                  if k != j and abs(row[k] - row[j]) > _EPS]
    return adjacent


def _grid_nodes(axes, crossings):
    """先确认 3×3 交点，再沿同节距闭合单元扩展到只有两个交点的外围线。"""
    adjacent = _adjacent(axes, crossings)
    grid = defaultdict(set)
    for (i, j), cols in adjacent.items():
        rows = adjacent[j, i]
        if i > j or j in grid.get(i, ()) or len(cols) != 2 or len(rows) != 2:
            continue
        dx, dy = min(d for _, d in cols), min(d for _, d in rows)
        if any(d > dx * 1.05 for _, d in cols) or any(d > dy * 1.05 for _, d in rows):
            continue
        if not all(c in crossings[r] for c, _ in cols for r, _ in rows):
            continue
        pending = {(i, j)}
        while pending:
            a, b = pending.pop()
            if b in grid[a]:
                continue
            grid[a].add(b)
            grid[b].add(a)
            for c, x in adjacent[a, b]:
                if not math.isclose(x, dx, rel_tol=.05):
                    continue
                for r, y in adjacent[b, a]:
                    if c in crossings[r] and math.isclose(y, dy, rel_tol=.05):
                        pending.update(((a, c), (r, b), (r, c)))
    return grid


def _mesh(features, neighbours):
    members, axes, crossings = _crossings(features, neighbours)
    grid = _grid_nodes(axes, crossings)

    # 网格出口上延续的独立同宽引线仍然是有效走线。
    confirmed = _Mesh()
    for group in grid:
        values = [crossings[group][j] for j in grid[group]]
        lo, hi = min(values), max(values)
        for member in members[group]:
            a, b = (_dot(pt, axes[group]) for pt in member.path.coords)
            start, end = (lo - a, hi - a) if b > a else (a - hi, a - lo)
            length = member.path.length
            start, end = max(0., start), min(length, end)
            if end - start <= _EPS:
                continue
            if start <= _EPS and end >= length - _EPS:
                confirmed.add(member.index)
            else:
                confirmed.partial[member.index] = (start, end)
    return confirmed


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
