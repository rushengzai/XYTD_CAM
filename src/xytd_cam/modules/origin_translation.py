"""原稿图层快照、轮廓和位移复核。只允许连续同极性图元在段内换序。"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from itertools import groupby
import logging
import math
import re

from .origin_common import fingerprint
from .origin_contours import Edge, bounds, outer_profile, read_edges

from .origin_snapshots import (
    _arcs, _BOUNDARY, _direction_independent, _error, _FEATURE, _geometry, _geometry_polarity, _groups,
    layer_snapshot, LayerSnapshot, _LENGTHS, logger, _match, _match_layer, _ordered, _polarity,
    profile_edges, _PROFILE_JOINT_LIMIT, _raw_polarity, _records, revision, _same_arcs, _sweep, _TOL,
)


def verify_translation(layer, source, result, dx, dy):
    before, actual = source.geometry, result.geometry
    expected = [(k, tuple(v + (dx if i % 2 == 0 else dy) for i, v in enumerate(p)))
                for k, p in before]
    try:
        if source.count != result.count:
            raise ValueError(f"图元数量变化，预期 {source.count}，实际 {result.count}")
        if source.headers != result.headers:
            raise ValueError("面数量或面属性发生变化")
        if source.headers and (source.count != 1 or not before or not actual):
            raise ValueError("面摘要缺少可复核的轮廓")
        if max(abs(dx), abs(dy)) <= _TOL and Counter(before) == Counter(actual):
            raise ValueError("图元未移动")
        match = _match_layer(expected, actual, before=before)
        maximum = 0.
        for i, j in match.items():
            maximum = max(maximum, _error(expected[i][1], actual[j][1]))
    except ValueError as exc:
        logger.error("归零复核失败 图层=%s 移动前=%d 移动后=%d dx=%.9f dy=%.9f %s",
                     layer, source.count, result.count, dx, dy, exc)
        raise RuntimeError(f"{layer} {exc}") from exc
    logger.info("归零复核通过 图层=%s 移动前=%d 移动后=%d 最大偏差=%.9f mm",
                layer, source.count, result.count, maximum)


def _merge_lines(edges):
    """只消除两条同极性直线之间的共线分点，保留分叉、折返及重复边。"""
    links = defaultdict(set)
    live = dict(enumerate(edges))
    for i, edge in live.items():
        links[edge.a].add(i)
        links[edge.b].add(i)
    for point, ids in links.items():
        if len(ids) != 2:
            continue
        i, j = ids
        a, b = live[i], live[j]
        if a.center or b.center or a.negative != b.negative:
            continue
        start = a.b if point == a.a else a.a
        end = b.b if point == b.a else b.a
        x, y = point[0]-start[0], point[1]-start[1]
        u, v = end[0]-point[0], end[1]-point[1]
        if x*u + y*v <= 0 or abs(x*v-y*u) > 1e-9 * math.dist(start, end):
            continue
        links[end].remove(j)
        links[end].add(i)
        live[i] = Edge(start, end, negative=a.negative)
        del live[j]
    return tuple(live.values())


def _edge_geometry(edge):
    return ((("A" if edge.center else "L", edge.cw, edge.negative),),
            edge.a + edge.b + (edge.center or ()))


def _profile_records(edges):
    records = []
    for edge in edges:
        if edge.center and edge.a == edge.b:
            records.append(((("circle", edge.negative),), edge.center + (math.dist(edge.a, edge.center),)))
        elif edge.center:
            key, points = _edge_geometry(edge if edge.cw else edge.reverse())
            records.append((key, points + bounds((edge,))))
        else:
            # 近垂直线的端点按 x 排序时会因舍入反转，双向匹配避免误判。
            records.extend((_edge_geometry(edge), _edge_geometry(edge.reverse())))
    return records


def _ordered_frame(edges):
    """单一闭环按首尾连接定向。拒绝被 outer_profile 去重或排除的额外图元。"""
    ring, issues = outer_profile(edges)
    if issues or not ring or len(ring) != len(edges):
        return ()
    ordered = [ring[0]]
    for edge in ring[1:]:
        ordered.append(edge if edge.a == ordered[-1].b else edge.reverse())
    return tuple(ordered)


def _same_support(a, b):
    """核对两条有向边的支撑直线或圆，限制垂直于轮廓的偏差。"""
    if a.negative != b.negative or bool(a.center) != bool(b.center) or a.cw != b.cw:
        return False
    dx, dy = a.b[0] - a.a[0], a.b[1] - a.a[1]
    ux, uy = b.b[0] - b.a[0], b.b[1] - b.a[1]
    if dx * ux + dy * uy <= 0:
        return False
    if not a.center:
        for p, q in ((a.a, b.a), (a.b, b.b)):
            x, y = q[0] - p[0], q[1] - p[1]
            if (abs(x * dy - y * dx) > (_TOL + 1e-12) * math.hypot(dx, dy)
                    or abs(x * uy - y * ux) > (_TOL + 1e-12) * math.hypot(ux, uy)):
                return False
        return True

    # 圆心距离与半径差之和是同角度下两条弧的距离上界。排除短弧变成长弧。
    radius_error = max(abs(math.dist(p, a.center) - math.dist(q, b.center))
                       for p, q in ((a.a, b.a), (a.b, b.b)))
    return (math.dist(a.center, b.center) + radius_error <= _TOL + 1e-12
            and abs(_sweep(a) - _sweep(b)) < math.pi)


def _along_joint(incoming, outgoing, other_point):
    """超出普通坐标容差时，两边必须顺接，接点只能沿两边的切向微调。"""
    if not (incoming.center or outgoing.center):
        return False
    x, y = incoming.b
    dx, dy = other_point[0] - x, other_point[1] - y
    if math.hypot(dx, dy) > _PROFILE_JOINT_LIMIT + 1e-12:
        return False

    def tangent(edge):
        if not edge.center:
            return edge.b[0] - edge.a[0], edge.b[1] - edge.a[1]
        u, v = x - edge.center[0], y - edge.center[1]
        return (v, -u) if edge.cw else (-v, u)

    a, b = tangent(incoming), tangent(outgoing)
    return (a[0] * b[0] + a[1] * b[1] > 0
            and all(abs(dx * v - dy * u) <= (_TOL + 1e-12) * math.hypot(u, v)
                    for u, v in (a, b)))


def _adjusted_joints_match(actual, expected):
    """Genesis 建框可能重算近相切的交点。只允许同一闭环上对应的圆弧接点微调。"""
    if not actual or len(actual) != len(expected) or not any(e.center for e in expected):
        return False

    def limits(edges):
        x, y, u, v = bounds(edges)
        return x, y, u, v, u - x, v - y

    try:
        if _error(limits(actual), limits(expected)) > _TOL + 1e-12:
            return False
        source, result = _ordered_frame(expected), _ordered_frame(actual)
    except ValueError:
        # 半径异常等无效图元仍由严格匹配路径报告。
        return False
    if not source or not result:
        return False

    # 从最长弦的圆弧对齐，允许换起点与整圈反向，禁止局部重排或逐点吸附。
    anchor = max((e for e in source if e.center), key=lambda e: math.dist(e.a, e.b))
    start = source.index(anchor)
    source = source[start:] + source[:start]
    for ring in (result, tuple(e.reverse() for e in reversed(result))):
        for offset, edge in enumerate(ring):
            if not edge.center or math.dist(anchor.a, edge.a) > _PROFILE_JOINT_LIMIT + 1e-12:
                continue
            adjusted = False
            for i, a in enumerate(source):
                j = (offset + i) % len(ring)
                b = ring[j]
                if not _same_support(a, b):
                    break
                if _error(a.a, b.a) > _TOL + 1e-12:
                    if not (_along_joint(source[i - 1], a, b.a) and _along_joint(ring[j - 1], b, a.a)):
                        break
                    adjusted = True
            else:
                if adjusted:
                    return True
    return False


def _profile_matches(actual, expected, stage="", log=logger, *, final_frame=False):
    try:
        _match(_profile_records(expected), _profile_records(actual))
        return True
    except ValueError:
        pass
    source, result = _merge_lines(expected), _merge_lines(actual)
    try:
        _match(_profile_records(source), _profile_records(result))
    except ValueError as exc:
        if final_frame and _adjusted_joints_match(result, source):
            if stage:
                log.info("%s：圆弧接点微调，闭合轮廓、位置与尺寸复核通过", stage)
            return True
        if stage:
            log.error("%s：预期 %d 条边，实际 %d 条边，%s", stage, len(expected), len(actual), exc)
        return False
    return True
