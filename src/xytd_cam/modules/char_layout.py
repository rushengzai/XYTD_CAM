"""字符编辑多组自动拆分、任意角度拟合、逐组排版与旋转复核。"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from statistics import median
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.contracts import CharEditRequest
from xytd_cam.modules.origin.translation import LayerSnapshot, layer_snapshot

from .char_geometry import (
    DEFAULT_DOT_DIAMETER, DEFAULT_SPACING, _CharBox, _FeatureGeom, _TextMeta,
    _char_boxes_from_features, _connected_boxes, _group_uniform_scale, _parse_feature_geoms,
    _plan_rearrange_moves, _safe_select_rect, _scale_box, _union_boxes, rotate_coords_cw, rotate_point_cw,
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
        plans.append(_CharGroupPlan(
            member_indices=members, component_boxes=comp_boxes,
            arrange_axis=axis, rotate_to_align_deg=rot_deg,
            anchor_x=round(group_box.x, 6), anchor_y=round(group_box.y, 6),
        ))
    return tuple(plans)


def _parse_count(raw: str) -> int:
    try:
        return int(str(raw).strip())
    except (ValueError, TypeError):
        return 0


def _snapshots_match_rotated(
    expected: LayerSnapshot,
    actual: LayerSnapshot,
    *,
    tol: float = 0.002,
) -> bool:
    """核对非 90° 旋转后的图元数量、类型/符号与坐标偏差（忽略圆点 PAD 旋转角字段漂移）。"""
    if expected.count != actual.count or len(expected.geometry) != len(actual.geometry):
        return False

    def base_key(sig: Tuple[Tuple[str, ...], ...]) -> Tuple[Tuple[str, ...], ...]:
        parts = []
        for row in sig:
            kind = row[0]
            tail = row[1].split() if len(row) > 1 else []
            if kind in ("P", "L", "A") and len(tail) >= 2:
                parts.append((kind, tail[0], tail[1]))
            else:
                parts.append((kind, tail[0] if tail else ""))
        return tuple(parts)

    pool = list(enumerate(actual.geometry))
    used: List[bool] = [False] * len(pool)
    for exp_sig, exp_coords in expected.geometry:
        exp_key = base_key(exp_sig)
        best_idx = -1
        best_err = tol + 1.0
        for idx, (act_sig, act_coords) in pool:
            if used[idx] or len(act_coords) != len(exp_coords) or base_key(act_sig) != exp_key:
                continue
            err = max((abs(a - b) for a, b in zip(exp_coords, act_coords)), default=0.0)
            if err <= tol and err < best_err:
                best_err = err
                best_idx = idx
        if best_idx < 0:
            return False
        used[best_idx] = True
    return True


class _CharArrangeMixin:
    def _select_single_box(
        self,
        box: _CharBox,
        boxes: Sequence[_CharBox],
        index: int,
        stage_desc: str,
        *,
        select_radius: Optional[float] = None,
    ) -> None:
        com = self._client.checked_com
        xmin, ymin, xmax, ymax = _safe_select_rect(box, boxes, index, max_pad=select_radius)
        com("sel_clear_feat")
        com("filter_area_strt")
        com("filter_area_xy", x=round(xmin, 6), y=round(ymin, 6))
        com("filter_area_xy", x=round(xmax, 6), y=round(ymax, 6))
        com(
            "filter_area_end",
            filter_name="popup",
            operation="select",
            inside_area="yes",
            intersect_area="no",
            area_type="rectangle",
        )
        selected = _parse_count(com("get_select_count"))
        if selected != len(box.members):
            raise RuntimeError(
                f"第 {index + 1} 个字符{stage_desc}选区不符（预期 {len(box.members)}，实际 {selected}），已中止。"
            )

    def _clear_layer(self, job: str, step: str, layer: str, errors: List[str]) -> None:
        com = self._client.checked_com
        with self._client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=True, restore_state=False, errors=errors,
        ):
            self._require_isolated(job, step, layer)
            com("filter_reset", filter_name="popup")
            com(
                "filter_area_end",
                filter_name="popup",
                operation="select",
                area_type="none",
                inside_area="no",
                intersect_area="no",
            )
            if _parse_count(com("get_select_count")) > 0:
                com("sel_delete")

    def _rotate_layer(
        self,
        job: str,
        step: str,
        layer: str,
        angle_deg: float,
        anchor_x: float,
        anchor_y: float,
        errors: List[str],
    ) -> None:
        angle_com = round(angle_deg % 360.0, 6)
        if angle_com >= 360.0 or angle_com <= 1e-6:
            return
        com = self._client.checked_com
        with self._client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=True, restore_state=False, errors=errors,
        ):
            self._require_isolated(job, step, layer)
            com("filter_reset", filter_name="popup")
            com(
                "filter_area_end",
                filter_name="popup",
                operation="select",
                area_type="none",
                inside_area="no",
                intersect_area="no",
            )
            if _parse_count(com("get_select_count")) <= 0:
                raise RuntimeError(f"旋转层 {layer} 未选中任何图元，已中止。")
            com(
                "sel_transform",
                mode="anchor",
                oper="rotate",
                duplicate="no",
                x_anchor=round(anchor_x, 6),
                y_anchor=round(anchor_y, 6),
                angle=angle_com,
                x_scale=1,
                y_scale=1,
                x_offset=0,
                y_offset=0,
            )
            com("sel_clear_feat")

    def _isolate_aligned_group(
        self,
        job: str,
        step: str,
        layer: str,
        plan: _CharGroupPlan,
        all_plans: Sequence[_CharGroupPlan],
        geoms: Sequence[_FeatureGeom],
        dot_diameter: float,
        errors: List[str],
        *,
        select_radius: Optional[float] = None,
    ) -> None:
        """在已旋转摆正的 layer 中精准选中本组，反选删除其他组，避免斜放组水平框选压角。"""
        rot = plan.rotate_to_align_deg
        ax, ay = plan.anchor_x, plan.anchor_y

        def rotated_box(box: _CharBox) -> _CharBox:
            xs: List[float] = []
            ys: List[float] = []
            ink_xmin = ink_ymin = float("inf")
            ink_xmax = ink_ymax = float("-inf")
            for idx in box.members:
                geom = geoms[idx]
                radius = dot_diameter / 2.0 if geom.kind in ("L", "A", "P", "T", "B") else 0.0
                for px, py in geom.points:
                    rx, ry = rotate_point_cw(px, py, ax, ay, rot) if abs(rot) >= 1e-4 else (px, py)
                    xs.append(rx)
                    ys.append(ry)
                    ink_xmin = min(ink_xmin, rx - radius)
                    ink_xmax = max(ink_xmax, rx + radius)
                    ink_ymin = min(ink_ymin, ry - radius)
                    ink_ymax = max(ink_ymax, ry + radius)
            xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
            return _CharBox(
                xmin, xmax, ymin, ymax, box.members,
                pad_left=max(0.0, xmin - ink_xmin),
                pad_right=max(0.0, ink_xmax - xmax),
                pad_bottom=max(0.0, ymin - ink_ymin),
                pad_top=max(0.0, ink_ymax - ymax),
            )

        target_boxes = [rotated_box(b) for b in plan.component_boxes]
        other_boxes = [
            rotated_box(b)
            for other in all_plans if other is not plan
            for b in other.component_boxes
        ]
        all_boxes = target_boxes + other_boxes
        total_features = sum(len(p.member_indices) for p in all_plans)

        com = self._client.checked_com
        with self._client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=True, restore_state=False, errors=errors,
        ):
            self._require_isolated(job, step, layer)
            com("filter_reset", filter_name="popup")
            com("sel_clear_feat")
            total = 0
            for idx, box in enumerate(target_boxes):
                xmin, ymin, xmax, ymax = _safe_select_rect(box, all_boxes, idx, max_pad=select_radius)
                com("filter_area_strt")
                com("filter_area_xy", x=round(xmin, 6), y=round(ymin, 6))
                com("filter_area_xy", x=round(xmax, 6), y=round(ymax, 6))
                com(
                    "filter_area_end",
                    filter_name="popup",
                    operation="select",
                    inside_area="yes",
                    intersect_area="no",
                    area_type="rectangle",
                )
                total += len(box.members)
                selected = _parse_count(com("get_select_count"))
                if selected != total:
                    raise RuntimeError(
                        f"多组字符拆分选区不符（预期 {total}，实际 {selected}），已中止，原图形未改动。"
                    )
            com("sel_reverse")
            expected_other = total_features - len(plan.member_indices)
            actual_other = _parse_count(com("get_select_count"))
            if actual_other != expected_other:
                raise RuntimeError(
                    f"多组字符反选数量不符（预期 {expected_other}，实际 {actual_other}），已中止，原图形未改动。"
                )
            if actual_other > 0:
                com("sel_delete")
            com("sel_clear_feat")

    def _arrange(
        self,
        request: CharEditRequest,
        stage: str,
        boxes: Tuple[_CharBox, ...],
        source: LayerSnapshot,
        errors: List[str],
        *,
        axis: str,
        select_radius: Optional[float] = None,
    ) -> LayerSnapshot:
        """整组统一等比缩放（基线对齐）+ 先缩、防碰撞移位、后放。"""
        client = self._client
        com = client.checked_com
        ratio = _group_uniform_scale(boxes, request.height)
        ratios = [ratio for _ in boxes]
        ref_boxes = [b for b in boxes if b.height > 1e-6] or list(boxes)
        group_box = _union_boxes(ref_boxes)
        group_cx, group_cy = round(group_box.x, 6), round(group_box.y, 6)

        def anchor_for(box: _CharBox) -> Tuple[float, float]:
            if axis == "X":
                return round(box.x, 6), group_cy
            return group_cx, round(box.y, 6)

        final_sizes = [
            _scale_box(box, r, x_anchor=anchor_for(box)[0], y_anchor=anchor_for(box)[1])
            for box, r in zip(boxes, ratios)
        ]
        moves = _plan_rearrange_moves(final_sizes, axis, request.spacing)
        current = list(boxes)
        if sum(len(box.members) for box in boxes) != source.count:
            raise RuntimeError("无法将打散图元逐一归属到字符，已中止。")
        expected = list(source.geometry)
        with client.isolated_layer_scope(
            stage, work_layer=stage, clear_selection=True, restore_state=False, errors=errors,
        ):
            self._require_isolated(request.job.strip(), request.step.strip(), stage)
            com("filter_reset", filter_name="popup")
            for enlarging in (False, True):
                if enlarging:
                    for idx, delta in moves:
                        box = current[idx]
                        self._select_single_box(box, current, idx, "重排", select_radius=select_radius)
                        dx = round(delta, 6) if axis == "X" else 0
                        dy = round(delta, 6) if axis == "Y" else 0
                        com("sel_move", dx=dx, dy=dy)
                        current[idx] = replace(
                            box, xmin=box.xmin + dx, xmax=box.xmax + dx,
                            ymin=box.ymin + dy, ymax=box.ymax + dy,
                        )
                for idx, cur_ratio in enumerate(ratios):
                    if cur_ratio == 1 or (cur_ratio > 1) != enlarging:
                        continue
                    box = current[idx]
                    ax, ay = anchor_for(box)
                    self._select_single_box(box, current, idx, "缩放", select_radius=select_radius)
                    com("sel_transform", mode="anchor", oper="scale", duplicate="no",
                        x_anchor=ax, y_anchor=ay, angle=0,
                        x_scale=cur_ratio, y_scale=cur_ratio, x_offset=0, y_offset=0)
                    current[idx] = _scale_box(box, cur_ratio, x_anchor=ax, y_anchor=ay)
            com("sel_clear_feat")
            com("filter_reset", filter_name="popup")

        move_map = {idx: round(delta, 6) for idx, delta in moves}
        for idx, (old, cur_ratio) in enumerate(zip(boxes, ratios)):
            ax_old, ay_old = anchor_for(old)
            delta = move_map.get(idx, 0.0)
            dx = delta if axis == "X" else 0.0
            dy = delta if axis == "Y" else 0.0
            for member_idx in old.members:
                signature, coords = source.geometry[member_idx]
                transformed = tuple(
                    (ay_old + (v - ay_old) * cur_ratio + dy) if i % 2
                    else (ax_old + (v - ax_old) * cur_ratio + dx)
                    for i, v in enumerate(coords)
                )
                expected[member_idx] = (signature, transformed)
        return LayerSnapshot(len(expected), tuple(expected))

    def _process_group_layer(
        self,
        request: CharEditRequest,
        base: str,
        layer: str,
        plan: _CharGroupPlan,
        errors: List[str],
        *,
        already_rotated: bool = False,
        select_radius: Optional[float] = None,
    ) -> Tuple[int, LayerSnapshot]:
        """在独立隔离层完成单组的摆正旋转、整组缩放排版与逆旋转还原。"""
        client = self._client
        job, step = request.job.strip(), request.step.strip()
        rot = plan.rotate_to_align_deg
        if abs(rot) >= 1e-4 and not already_rotated:
            self._rotate_layer(job, step, layer, rot, plan.anchor_x, plan.anchor_y, errors)

        aligned_text = client.do_info_text(f"-t layer -e {base}/{layer} -d FEATURES", units="mm")
        aligned_source = layer_snapshot(aligned_text, layer)
        if aligned_source.count != len(plan.member_indices):
            raise RuntimeError("分组或旋转摆正后图元数量不一致，已中止。")
        boxes = _char_boxes_from_features(
            aligned_text,
            direction=plan.arrange_axis,
            dot_diameter=request.dot_diameter,
        )
        if not boxes:
            raise RuntimeError("未能从打散后的选中文字读取有效图元坐标，无法重建字符。")

        expected = self._arrange(
            request, layer, boxes, aligned_source, errors,
            axis=plan.arrange_axis, select_radius=select_radius,
        )
        product = self._snapshot(base, layer)
        if errors or not expected.matches(product):
            raise RuntimeError("排版后笔画、尺寸或位置复核失败，原字未删除。")

        if abs(rot) >= 1e-4:
            self._rotate_layer(job, step, layer, -rot, plan.anchor_x, plan.anchor_y, errors)
            restored = self._snapshot(base, layer)
            expected_back = LayerSnapshot(
                product.count,
                tuple(
                    (sig, rotate_coords_cw(coords, plan.anchor_x, plan.anchor_y, -rot))
                    for sig, coords in product.geometry
                ),
            )
            if errors or not _snapshots_match_rotated(expected_back, restored):
                raise RuntimeError("旋转还原后笔画坐标复核失败，原字未删除。")
            product = restored

        return len(boxes), product
