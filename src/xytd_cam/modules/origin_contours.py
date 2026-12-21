"""原稿外形中心线。原弧用于写回与极值计算，离散线段仅用于显示和拓扑检查。"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Optional, Tuple

Point = Tuple[float, float]
_TAU = 2 * math.pi
_INDEX = re.compile(r"^#\d+\s+")


def point(x, y):
    p = float(x), float(y)
    if not all(math.isfinite(v) for v in p):
        raise ValueError("外形坐标无效")
    return p


@dataclass(frozen=True)
class Edge:
    a: Point
    b: Point
    center: Optional[Point] = None
    cw: bool = False
    negative: bool = False

    def reverse(self):
        return Edge(self.b, self.a, self.center, not self.cw if self.center else False, self.negative)

    def normalized(self):
        if self.a > self.b or (self.a == self.b and self.cw):
            return self.reverse()
        return self

    def shift(self, dx, dy):
        def offset(p):
            return round(p[0] + dx, 6), round(p[1] + dy, 6)
        return Edge(offset(self.a), offset(self.b), offset(self.center) if self.center else None,
                    self.cw, self.negative)

    def points(self, extremes=False):
        yield self.a
        if self.center:
            cx, cy = self.center
            r = math.dist(self.a, self.center)
            if not r or abs(math.dist(self.b, self.center) - r) > 0.0001:
                raise ValueError("圆弧半径异常，请检查外形")
            sign = -1 if self.cw else 1
            start, end = (math.atan2(y - cy, x - cx) for x, y in (self.a, self.b))
            sweep = ((end - start) * sign) % _TAU or _TAU
            phases = {((i * math.pi / 2 - start) * sign) % _TAU for i in range(4)}
            if not extremes:
                count = max(4, math.ceil(sweep * max(16, math.sqrt(r / 0.008))))
                if count > 50000:
                    raise ValueError("圆弧异常过大")
                phases.update(i * sweep / count for i in range(1, count))
            for t in sorted(phases):
                if 1e-12 < t < sweep - 1e-12:
                    angle = start + sign * t
                    yield cx + r * math.cos(angle), cy + r * math.sin(angle)
        yield self.b


def read_edges(text):
    """保留线、弧、面边界；标注、焊盘等其它图元不参与轮廓建立。"""
    edges = []
    start = current = None
    surface_negative = False
    for raw in text.splitlines():
        fields = _INDEX.sub("", raw.split(";", 1)[0].strip()).split()
        if not fields:
            continue
        kind = fields[0]
        if kind in ("#L", "#A"):
            arc = kind == "#A"
            if len(fields) < (11 if arc else 7) or (arc and fields[-1] not in ("Y", "N")):
                raise ValueError("外形线或圆弧记录不完整")
            edges.append(Edge(point(*fields[1:3]), point(*fields[3:5]),
                              point(*fields[5:7]) if arc else None, arc and fields[-1] == "Y",
                              fields[8 if arc else 6] == "N"))
        elif kind == "#S":
            surface_negative = fields[1] == "N"
        elif kind == "#OB":
            if start is not None:
                raise ValueError("外形面记录未闭合")
            start = current = point(*fields[1:3])
        elif kind in ("#OS", "#OC", "#OE"):
            if current is None:
                raise ValueError("外形面缺少起点")
            end = start if kind == "#OE" else point(*fields[1:3])
            if kind == "#OC":
                if fields[5] not in ("Y", "N"):
                    raise ValueError("圆弧方向无效")
                edges.append(Edge(current, end, point(*fields[3:5]), fields[5] == "Y", surface_negative))
            elif current != end:
                edges.append(Edge(current, end, negative=surface_negative))
            current = end
            if kind == "#OE":
                start = current = None
    if start is not None:
        raise ValueError("外形面轮廓记录不完整")
    return tuple(edges)


def distinct(edges):
    return tuple(dict.fromkeys(e.normalized() for e in edges))


def bounds(edges):
    pts = [p for e in edges for p in e.points(True)]
    if not pts:
        raise ValueError("未检测到外形线、圆弧或面边界")
    xs, ys = zip(*pts)
    return min(xs), min(ys), max(xs), max(ys)


def bottom_left(edges):
    """闭合外框的实际最低点。同高取最左，圆弧包含弧内极值。"""
    points = [p for edge in edges for p in edge.points(extremes=True)]
    lowest = min(y for _, y in points)
    # 只消除三角函数的浮点误差，不能用平移复核容差合并不同高度的板边。
    return min(p for p in points if p[1] <= lowest + 1e-9)


def segments(edges):
    for edge in edges:
        points = list(edge.points())
        for a, b in zip(points, points[1:]):
            yield (*a, *b)


def _inside(p, shape):
    x, y = p
    inside = False
    for x1, y1, x2, y2 in shape:
        if (y1 > y) != (y2 > y) and x < x1 + (x2-x1)*(y-y1)/(y2-y1):
            inside = not inside
    return inside


def _crossings(edges):
    lines = []
    for seg in segments(edges):
        x, y, u, v = seg
        lines.append((min(x, u), max(x, u), min(y, v), max(y, v), seg))
    active = []
    for item in sorted(lines):
        left, _, low, high, (x, y, u, v) = item
        active = [row for row in active if row[1] >= left]
        dx, dy = u-x, v-y
        for _, _, bottom, top, (a, b, c, d) in active:
            if high < bottom or top < low:
                continue
            ex, ey = c-a, d-b
            det = dx*ey - dy*ex
            if not det:
                if dx*(b-y) == dy*(a-x) and (
                    (max(a,c) > left and min(a,c) < max(x,u)) if dx else (top > low and bottom < high)
                ):
                    yield ("重叠线段", x, y)
                continue
            t = ((a-x)*ey - (b-y)*ex) / det
            s = ((a-x)*dy - (b-y)*dx) / det
            if 0 <= t <= 1 and 0 <= s <= 1 and (
                    1e-9 < t < 1-1e-9 or 1e-9 < s < 1-1e-9):
                yield ("轮廓交叉", x + dx*t, y + dy*t)
        active.append(item)


def outer_profile(edges, selection=(), *, matches=None):
    """端点必须严格闭合，不吸附缺口。返回唯一外框或待定位的问题点。"""
    edges = distinct(edges)
    links = defaultdict(list)
    for edge in edges:
        links[edge.a].append(edge)
        links[edge.b].append(edge)
    issues = []
    for p, adjacent in links.items():
        if len(adjacent) != 2:
            label = "分叉" if len(adjacent) > 2 else "未闭合"
            e = adjacent[0]
            if len(adjacent) == 1 and len(links[e.b if e.a == p else e.a]) == 1:
                label = "孤立线段"
            issues.append((label, *p))
    issues.extend(_crossings(edges))
    if issues:
        return (), tuple(issues)
    contours = []
    seen = set()
    for edge in edges:
        if edge in seen:
            continue
        contour = []
        p = edge.a
        while edge not in seen:
            seen.add(edge)
            contour.append(edge)
            p = edge.b if edge.a == p else edge.a
            edge = next((e for e in links[p] if e not in seen), edge)
        shape = tuple(segments(contour))
        if not shape or all((x,y)==(u,v) for x,y,u,v in shape):
            return (), (("退化轮廓", *p),)
        contours.append((tuple(contour), shape))
    outer = [ring for ring, _ in contours if not any(
        _inside(ring[0].a, shape) for other, shape in contours if other is not ring)]
    if selection:
        requested = distinct(selection)
        if matches is None:
            wanted = set(requested)
            candidates = [ring for ring in outer if wanted == set(ring)]
        else:
            # 写回后 Genesis 可能反向、重排或舍入坐标，仍须唯一对应预检的完整外框。
            candidates = [ring for ring in outer if matches(ring, requested)]
        if len(candidates) == 1:
            return candidates[0], ()
        return (), (("选中图形不是独立外框，请重选", *selection[0].a),)
    if len(outer) != 1:
        return (), tuple(("多个独立外框，请选中目标外框", *r[0].a) for r in outer)
    return outer[0], ()
