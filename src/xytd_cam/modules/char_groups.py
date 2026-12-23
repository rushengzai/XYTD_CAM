"""字符编辑多组自动拆分、任意角度拟合与竖排朝向判别。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median
from typing import Dict, List, Optional, Sequence, Tuple

from .char_boxes import _CharBox, _connected_boxes, _union_boxes
from .char_features import (
    DEFAULT_DOT_DIAMETER,
    DEFAULT_SPACING,
    _FeatureGeom,
    _TextMeta,
    _parse_feature_geoms,
)


_AXIS_SNAP_DEG = 2.0
_LINE_ANGLE_TOL_DEG = 18.0


@dataclass(frozen=True)
class _CharGroupPlan:
    member_indices: Tuple[int, ...]
    component_boxes: Tuple[_CharBox, ...]
    arrange_axis: str
    rotate_to_align_deg: float
    anchor_x: float
    anchor_y: float


def _box_gap(a: _CharBox, b: _CharBox) -> float:
    dx = max(0.0, a.ink_xmin - b.ink_xmax, b.ink_xmin - a.ink_xmax)
    dy = max(0.0, a.ink_ymin - b.ink_ymax, b.ink_ymin - a.ink_ymax)
    return math.hypot(dx, dy)


def _angle_diff_180(a: float, b: float) -> float:
    diff = abs((a - b) % 180.0)
    return min(diff, 180.0 - diff)


def _norm_rotate_deg(angle: float) -> float:
    val = ((angle + 180.0) % 360.0) - 180.0
    if abs(val + 180.0) < 1e-6:
        val = 180.0
    return 0.0 if abs(val) < 1e-4 else round(val, 6)


def _pca_axis_deg(points: Sequence[Tuple[float, float]]) -> Optional[float]:
    """拟合点集主轴方向角（数学逆时针角，范围 (-90, 90]）。"""
    if len(points) < 2:
        return None
    mx = sum(p[0] for p in points) / len(points)
    my = sum(p[1] for p in points) / len(points)
    sxx = sum((p[0] - mx) ** 2 for p in points)
    syy = sum((p[1] - my) ** 2 for p in points)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in points)
    if sxx + syy <= 1e-12:
        return None
    deg = math.degrees(0.5 * math.atan2(2.0 * sxy, sxx - syy))
    if deg <= -90.0:
        deg += 180.0
    elif deg > 90.0:
        deg -= 180.0
    return deg


def _dominant_stroke_mod90(geoms: Sequence[_FeatureGeom], indices: Sequence[int]) -> Optional[float]:
    """用直笔画方向 mod 90° 的长度加权圆均值精修倾斜角（范围 (-45, 45]）。"""
    sum_cos = 0.0
    sum_sin = 0.0
    total_len = 0.0
    for idx in indices:
        geom = geoms[idx]
        if geom.kind == "A":
            continue
        for x1, y1, x2, y2 in geom.segments:
            length = math.hypot(x2 - x1, y2 - y1)
            if length < 0.02:
                continue
            theta = math.atan2(y2 - y1, x2 - x1)
            sum_cos += length * math.cos(4.0 * theta)
            sum_sin += length * math.sin(4.0 * theta)
            total_len += length
    if total_len <= 1e-9 or math.hypot(sum_cos, sum_sin) < total_len * 0.25:
        return None
    return math.degrees(math.atan2(sum_sin, sum_cos)) / 4.0


def _refine_line_angle(raw_deg: float, stroke_mod90: Optional[float]) -> float:
    deg = raw_deg
    if stroke_mod90 is not None:
        base_quad = round((deg - stroke_mod90) / 90.0) * 90.0
        refined = base_quad + stroke_mod90
        if _angle_diff_180(deg, refined) <= 8.0:
            deg = refined
    if deg <= -90.0:
        deg += 180.0
    elif deg > 90.0:
        deg -= 180.0
    if abs(deg) <= _AXIS_SNAP_DEG:
        return 0.0
    if abs(abs(deg) - 90.0) <= _AXIS_SNAP_DEG:
        return 90.0
    return round(deg, 4)


def _line_distance(point: Tuple[float, float], origin: Tuple[float, float], angle_deg: float) -> float:
    rad = math.radians(angle_deg)
    dx = point[0] - origin[0]
    dy = point[1] - origin[1]
    return abs(-dx * math.sin(rad) + dy * math.cos(rad))


def _merge_overlapping_components(components: Sequence[_CharBox]) -> Tuple[_CharBox, ...]:
    """合并包围盒显著重叠或内嵌套的连通组件（如带内笔画的字、汉字、Q/0 等）。"""
    current = list(components)
    while len(current) > 1:
        parent = list(range(len(current)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        merged_any = False
        for i in range(len(current)):
            bi = current[i]
            for j in range(i + 1, len(current)):
                bj = current[j]
                ox = min(bi.xmax, bj.xmax) - max(bi.xmin, bj.xmin)
                oy = min(bi.ymax, bj.ymax) - max(bi.ymin, bj.ymin)
                if ox < -1e-6 or oy < -1e-6:
                    continue
                min_w = min(bi.width, bj.width)
                min_h = min(bi.height, bj.height)
                x_hit = (min_w <= 1e-6 and ox >= -1e-6) or (min_w > 1e-6 and ox >= min_w * 0.85)
                y_hit = (min_h <= 1e-6 and oy >= -1e-6) or (min_h > 1e-6 and oy >= min_h * 0.85)
                center_inside = (
                    (bi.xmin - 1e-6 <= bj.x <= bi.xmax + 1e-6 and bi.ymin - 1e-6 <= bj.y <= bi.ymax + 1e-6)
                    or (bj.xmin - 1e-6 <= bi.x <= bj.xmax + 1e-6 and bj.ymin - 1e-6 <= bi.y <= bj.ymax + 1e-6)
                )
                if x_hit and y_hit and center_inside:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[rj] = ri
                        merged_any = True
        if not merged_any:
            break
        grouped: Dict[int, List[_CharBox]] = {}
        for idx, box in enumerate(current):
            grouped.setdefault(find(idx), []).append(box)
        current = [_union_boxes(items) for items in grouped.values()]
    return tuple(current)


def _split_component_groups(
    components: Sequence[_CharBox],
    *,
    dot_diameter: float,
    spacing: float,
) -> List[List[int]]:
    """按最近邻共线链式分组，将单次框选拆分为 1..N 组独立文字行。"""
    n = len(components)
    if n <= 1:
        return [list(range(n))] if n == 1 else []

    spans = [max(b.ink_width, b.ink_height) for b in components]
    sorted_spans = sorted(spans)
    ref_size = max(median(sorted_spans[len(sorted_spans) // 2:]), dot_diameter, 0.2)

    # 先识别附着在主字旁的小分体笔画（如 i 的点、:、.、短横），防止干扰主轴拟合。
    small_limit = ref_size * 0.55
    attach_gap = max(0.08, ref_size * 0.35)
    mains: List[int] = []
    smalls: List[int] = []
    for idx, span in enumerate(spans):
        if span < small_limit:
            smalls.append(idx)
        else:
            mains.append(idx)
    if not mains:
        mains = list(range(n))
        smalls = []

    attached: Dict[int, List[int]] = {i: [i] for i in mains}
    orphan_smalls: List[int] = []
    for s_idx in smalls:
        best_m = min(mains, key=lambda m: _box_gap(components[s_idx], components[m]))
        if _box_gap(components[s_idx], components[best_m]) <= attach_gap:
            attached[best_m].append(s_idx)
        else:
            orphan_smalls.append(s_idx)
    for s_idx in orphan_smalls:
        mains.append(s_idx)
        attached[s_idx] = [s_idx]

    if len(mains) <= 1:
        return [[idx for m in mains for idx in attached[m]]]

    # 为每个主节点构建合并后的局部包围盒，用于共线成行判断。
    node_boxes = {m: _union_boxes([components[i] for i in attached[m]]) for m in mains}
    max_gap = max(ref_size * 2.4, spacing * 3.0 + dot_diameter * 2.0 + 0.5)
    perp_limit = max(ref_size * 0.75, 0.35)

    edges: List[Tuple[float, int, int]] = []
    for a_pos in range(len(mains)):
        for b_pos in range(a_pos + 1, len(mains)):
            u, v = mains[a_pos], mains[b_pos]
            gap = _box_gap(node_boxes[u], node_boxes[v])
            if gap <= max_gap:
                edges.append((gap, u, v))
    edges.sort(key=lambda item: item[0])

    cluster_of: Dict[int, int] = {m: m for m in mains}
    clusters: Dict[int, List[int]] = {m: [m] for m in mains}

    def cluster_line(cid: int) -> Tuple[Tuple[float, float], Optional[float]]:
        members = clusters[cid]
        pts = [(node_boxes[m].x, node_boxes[m].y) for m in members]
        center = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
        return center, _pca_axis_deg(pts)

    for _gap, u, v in edges:
        cu, cv = cluster_of[u], cluster_of[v]
        if cu == cv:
            continue
        bu, bv = node_boxes[u], node_boxes[v]
        edge_deg = math.degrees(math.atan2(bv.y - bu.y, bv.x - bu.x)) % 180.0
        center_u, angle_u = cluster_line(cu)
        center_v, angle_v = cluster_line(cv)

        if angle_u is not None and _angle_diff_180(angle_u, edge_deg) > _LINE_ANGLE_TOL_DEG:
            continue
        if angle_v is not None and _angle_diff_180(angle_v, edge_deg) > _LINE_ANGLE_TOL_DEG:
            continue
        if angle_u is not None and angle_v is not None and _angle_diff_180(angle_u, angle_v) > _LINE_ANGLE_TOL_DEG:
            continue
        if angle_u is not None and any(
            _line_distance((node_boxes[m].x, node_boxes[m].y), center_u, angle_u) > perp_limit
            for m in clusters[cv]
        ):
            continue
        if angle_v is not None and any(
            _line_distance((node_boxes[m].x, node_boxes[m].y), center_v, angle_v) > perp_limit
            for m in clusters[cu]
        ):
            continue

        # 两个合并后所有成员也必须整体贴合新的主轴，防止弯折串行。
        merged_pts = [(node_boxes[m].x, node_boxes[m].y) for m in clusters[cu] + clusters[cv]]
        merged_center = (
            sum(p[0] for p in merged_pts) / len(merged_pts),
            sum(p[1] for p in merged_pts) / len(merged_pts),
        )
        merged_angle = _pca_axis_deg(merged_pts)
        if merged_angle is not None and any(
            _line_distance(p, merged_center, merged_angle) > perp_limit for p in merged_pts
        ):
            continue

        for m in clusters[cv]:
            cluster_of[m] = cu
        clusters[cu].extend(clusters[cv])
        del clusters[cv]

    result: List[List[int]] = []
    for members in clusters.values():
        group_indices = sorted(idx for m in members for idx in attached[m])
        result.append(group_indices)
    result.sort(key=lambda grp: (min(components[i].xmin for i in grp), min(components[i].ymin for i in grp)))
    return result


def _is_rotated_vertical(boxes: Sequence[_CharBox]) -> bool:
    """区分沿 Y 轴竖排的文字是「旋转 90°/270° 躺着排」还是「0° 正立上下排」。"""
    valid = [b for b in boxes if b.ink_width > 1e-6 and b.ink_height > 1e-6]
    if not valid:
        return False
    ratios = [b.ink_width / b.ink_height for b in valid]
    med_ratio = median(ratios)
    if med_ratio > 1.08:
        return True
    if med_ratio < 0.92:
        return False

    widths = [b.ink_width for b in valid]
    heights = [b.ink_height for b in valid]
    med_w = median(widths)
    med_h = median(heights)
    disp_w = median(abs(w - med_w) for w in widths) / med_w if med_w > 1e-9 else 0.0
    disp_h = median(abs(h - med_h) for h in heights) / med_h if med_h > 1e-9 else 0.0
    return disp_w + 0.03 < disp_h


def _match_text_angle(
    group_box: _CharBox,
    text_metas: Sequence[_TextMeta],
    group_count: int,
) -> Optional[float]:
    if not text_metas:
        return None
    if len(text_metas) == 1 and group_count == 1:
        return text_metas[0].angle_deg
    unique_angles = {round(t.angle_deg % 360.0, 3) for t in text_metas}
    if len(unique_angles) == 1:
        return text_metas[0].angle_deg

    margin = max(group_box.ink_width, group_box.ink_height, 0.5) * 0.6
    near = [
        t for t in text_metas
        if (group_box.ink_xmin - margin <= t.x <= group_box.ink_xmax + margin
            and group_box.ink_ymin - margin <= t.y <= group_box.ink_ymax + margin)
    ]
    if not near:
        return None
    best = min(near, key=lambda t: math.hypot(t.x - group_box.x, t.y - group_box.y))
    return best.angle_deg


def _decide_group_orientation(
    boxes: Sequence[_CharBox],
    geoms: Sequence[_FeatureGeom],
    member_indices: Sequence[int],
    *,
    direction: str,
    text_angle_cw: Optional[float],
) -> Tuple[str, float]:
    """返回 (arrange_axis, rotate_to_align_deg)。"""
    mode = (direction or "AUTO").strip().upper()
    pts = [(b.x, b.y) for b in boxes]
    raw_pca = _pca_axis_deg(pts)
    stroke_mod = _dominant_stroke_mod90(geoms, member_indices)

    if text_angle_cw is not None:
        cw = text_angle_cw % 360.0
        if abs(cw) <= _AXIS_SNAP_DEG or abs(cw - 360.0) <= _AXIS_SNAP_DEG:
            if mode == "Y":
                return "Y", 0.0
            if mode == "AUTO" and raw_pca is not None and abs(abs(raw_pca) - 90.0) <= _AXIS_SNAP_DEG:
                return "Y", 0.0
            return "X", 0.0
        if mode == "X" and abs(cw - 180.0) <= _AXIS_SNAP_DEG:
            return "X", 0.0
        # 顺时针旋转了 cw 度的文字，用 -cw 摆平到 0°（X 轴水平），还原时转回 +cw。
        rot = _norm_rotate_deg(-cw)
        if abs(abs(rot) - 180.0) <= _AXIS_SNAP_DEG:
            return "X", 0.0
        return "X", rot

    if mode == "X":
        return "X", 0.0

    if mode == "Y":
        if _is_rotated_vertical(boxes):
            return "X", -90.0
        return "Y", 0.0

    # AUTO 模式纯几何识别
    if raw_pca is not None:
        line_deg = _refine_line_angle(raw_pca, stroke_mod)
        if abs(line_deg) <= _AXIS_SNAP_DEG:
            return "X", 0.0
        if abs(abs(line_deg) - 90.0) <= _AXIS_SNAP_DEG:
            if _is_rotated_vertical(boxes):
                return "X", -90.0
            return "Y", 0.0
        # 数学逆时针角 line_deg（(-90, 90)）顺时针旋转 line_deg 度正好拍平到水平 0°。
        return "X", _norm_rotate_deg(line_deg)

    # 单字无 #T 角度
    if stroke_mod is not None and abs(stroke_mod) > _AXIS_SNAP_DEG:
        return "X", _norm_rotate_deg(stroke_mod)
    if _is_rotated_vertical(boxes):
        return "X", -90.0
    return "X", 0.0


def plan_char_groups(
    text: str,
    *,
    direction: str = "AUTO",
    dot_diameter: float = DEFAULT_DOT_DIAMETER,
    spacing: float = DEFAULT_SPACING,
    text_metas: Sequence[_TextMeta] = (),
) -> Tuple[_CharGroupPlan, ...]:
    """自动拆分选区中的 1..N 组文字行，并识别每组的排版轴与摆正旋转角。"""
    geoms = _parse_feature_geoms(text)
    if not geoms:
        return ()
    components = _merge_overlapping_components(_connected_boxes(geoms, dot_diameter=dot_diameter))
    if not components:
        return ()

    mode = (direction or "AUTO").strip().upper()
    if mode in ("X", "Y"):
        groups = [list(range(len(components)))]
    else:
        groups = _split_component_groups(components, dot_diameter=dot_diameter, spacing=spacing)

    plans: List[_CharGroupPlan] = []
    for comp_ids in groups:
        comp_boxes = tuple(components[i] for i in comp_ids)
        members = tuple(sorted(idx for box in comp_boxes for idx in box.members))
        group_box = _union_boxes(comp_boxes)
        text_angle = _match_text_angle(group_box, text_metas, len(groups))
        axis, rot_deg = _decide_group_orientation(
            comp_boxes,
            geoms,
            members,
            direction=mode,
            text_angle_cw=text_angle,
        )
        plans.append(
            _CharGroupPlan(
                member_indices=members,
                component_boxes=comp_boxes,
                arrange_axis=axis,
                rotate_to_align_deg=rot_deg,
                anchor_x=round(group_box.x, 6),
                anchor_y=round(group_box.y, 6),
            )
        )
    return tuple(plans)
