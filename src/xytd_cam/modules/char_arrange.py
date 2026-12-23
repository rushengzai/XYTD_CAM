"""字符编辑逐组隔离变换、整组等比缩放排版与旋转复核引擎。"""

from __future__ import annotations

from dataclasses import replace
from typing import List, Optional, Sequence, Tuple

from xytd_cam.modules.origin_translation import LayerSnapshot, layer_snapshot
from xytd_cam.ui.contracts import CharEditRequest

from .char_boxes import (
    _CharBox,
    _char_boxes_from_features,
    _group_uniform_scale,
    _plan_rearrange_moves,
    _safe_select_rect,
    _scale_box,
    _union_boxes,
)
from .char_features import _FeatureGeom, rotate_coords_cw, rotate_point_cw
from .char_groups import _CharGroupPlan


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
