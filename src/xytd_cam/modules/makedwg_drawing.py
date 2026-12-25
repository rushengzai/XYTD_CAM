"""Makedwg drawing."""

from __future__ import annotations

import math
import re
from dataclasses import replace
from typing import List, Mapping, Tuple
from xytd_cam.core.genesis_client import GenesisCommunicationError, Info
from xytd_cam.core.makedwg_frame import layout_aspect
from xytd_cam.core.makedwg_layout import (
    _adaptive_plan, clip_smt_outside, drawing_plan, group_layers_for_makedwg, is_smt_group_mirrored, SMT_FIXED_LAYERS,
)
from xytd_cam.ui.contracts import LayerMeta, MakeDwgRequest


GKO_SYMBOL = "r10"
_NEG_CONTOURIZE = {
    "accuracy": "6.35", "break_to_islands": "yes",
    "clean_hole_size": "0", "clean_hole_mode": "x_and_y",
}
_NEG_REF_TOUCH = {
    "use": "filter", "mode": "touch", "pads_as": "shape",
    "f_types": "line;pad;surface;arc;text", "polarity": "positive;negative",
    "include_syms": "", "exclude_syms": "",
}


def _limits(info: Info, prefix: str = "gLIMITS") -> tuple[float, float, float, float]:
    try:
        xmin, xmax, ymin, ymax = (
            float(info[prefix + field]) for field in ("xmin", "xmax", "ymin", "ymax")
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Genesis 图层边界 LIMITS 缺失或无效：{exc}") from exc
    if not all(map(math.isfinite, (xmin, xmax, ymin, ymax))) or xmax < xmin or ymax < ymin:
        raise RuntimeError("Genesis 图层边界 LIMITS 无效。")
    return xmin, xmax, ymin, ymax


def _drawing_layers(client, job, selected):
    # 缺列时默认的 document/none 会跳过轮廓化和镜像。无方向的内层仍允许空 side。
    layers = {layer.name: layer for layer in client.list_layers(job, strict_metadata=True)}
    for name in selected:
        if name in layers and not layers[name].layer_type:
            raise RuntimeError(f"矩阵图层 {name} 的 layer_type 为空，请刷新后重试。")
    return layers


def _profile_length(client, base):
    info = client.do_info(f"-t step -e {base} -d PROF_LENGTH", units="mm")
    try:
        value = float(info["gPROF_LENGTH"])
    except (KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("无法核实 PROFILE 长度。") from exc
    if not math.isfinite(value) or value < 0:
        raise RuntimeError("PROFILE 长度无效。")
    return value


def _preview_outline(client, job, step, length, bounds):
    # 实时 profile_to_rout 会写层。只读预览用已保存且尺寸和周长相符的轮廓作为示意。
    from .stretch_edge import _find_profile_path, parse_odb_profile, parse_reference_features

    x0, x1, y0, y1 = bounds
    try:
        if length:
            if any(not re.fullmatch(r"[\w+.-]+", s) or s in (".", "..") for s in (job, step)):
                return ()
            path = _find_profile_path(None, job, step)
            if not path or path.stat().st_size > 4_000_000:
                return ()
            edges = parse_odb_profile(path.read_text(encoding="ascii", errors="replace"))
        else:
            data = client.do_info_text(f"-t layer -e {job}/{step}/gko -d FEATURES", units="mm")
            edges = parse_reference_features(data)
        if not edges or len(edges) > 5000:
            return ()
        xs = [x for e in edges for x in (e.xs, e.xe)]
        ys = [y for e in edges for y in (e.ys, e.ye)]
        if not all(map(math.isfinite, xs + ys)):
            return ()
        if length:
            perimeter = sum(math.hypot(e.xe - e.xs, e.ye - e.ys) for e in edges)
            if (not math.isclose(length, perimeter, abs_tol=0.02, rel_tol=0.001)
                    or any(abs(v - b) > 0.02 for v, b in zip((min(xs), max(xs), min(ys), max(ys)), bounds))):
                return ()
        return tuple(((e.xs - x0) / (x1 - x0), (y1 - e.ys) / (y1 - y0),
                      (e.xe - x0) / (x1 - x0), (y1 - e.ye) / (y1 - y0)) for e in edges)
    except (OSError, ValueError, OverflowError):
        if client.communication_failed:
            raise
        return ()


def _rotation(angle, width, height):
    if width <= 0 or height <= 0:
        raise RuntimeError("外形边界 LIMITS 的宽和高必须大于零。")
    return (90 if height > width else 0) if angle is None else angle


def _output_layer_name(step: str, variant: str) -> str:
    return f"{step}-smt" if variant == "smt" else f"{step}-dwg"


def _drawing_title(variant: str) -> str:
    return "贴片图" if variant == "smt" else "单体图"


def _resolve_smt_selection(selected: Tuple[str, ...], layers: Mapping[str, LayerMeta], step: str) -> Tuple[str, ...]:
    """贴片图仅处理 GW-GTP/GW-GTO/GW-GBP/GW-GBO（大小写不敏感）；缺失部分层自动跳过，四层全缺报错。"""
    allowed = set(SMT_FIXED_LAYERS)
    invalid = [name for name in selected if name.strip().lower() not in allowed]
    if invalid:
        raise ValueError("贴片图仅支持固定源层 GW-GTP、GW-GTO、GW-GBP、GW-GBO。")
    by_lower = {}
    for actual in layers:
        key = actual.strip().lower()
        if key not in by_lower:
            by_lower[key] = actual
    resolved = tuple(dict.fromkeys(
        by_lower[name.strip().lower()] for name in selected if name.strip().lower() in by_lower
    ))
    if not resolved:
        raise RuntimeError(f"Step {step} 缺少贴片图固定源层（GW-GTP、GW-GTO、GW-GBP、GW-GBO），无法生成贴片图。")
    return resolved


class _MakedwgDrawing:
    def _bounds(self, base: str, layer: str) -> tuple[float, float, float, float]:
        return _limits(self._client.do_info(f"-t layer -e {base}/{layer} -d LIMITS", units="mm"))

    def _move(self, output: str, dx: float, dy: float) -> None:
        self._client.checked_com(
            "sel_move_other", rotation=0, x_anchor=0, dy=round(dy, 6), mirror="none",
            target_layer=output, dx=round(dx, 6), invert="no", y_anchor=0, size=0,
        )

    def _select_temporary(self, request, layer):
        self._publisher.verify_editor(request)
        if self._client.checked_com("get_affect_layer").split() != [layer]:
            raise RuntimeError(f"影响层与临时层 {layer} 不符，已停止处理。")
        self._client.checked_com("sel_all_feat")

    def _select_count(self) -> int:
        raw = self._client.checked_com("get_select_count").strip()
        if not raw.isdecimal():
            raise RuntimeError(f"无法核实临时层选区数量：{raw or '回显为空'}。")
        return int(raw)

    def _select_negative(self, request, layer: str) -> int:
        com = self._client.checked_com
        self._publisher.verify_editor(request)
        if com("get_affect_layer").split() != [layer]:
            raise RuntimeError(f"影响层与临时层 {layer} 不符，已停止处理。")
        com("sel_clear_feat")
        com("filter_reset", filter_name="popup")
        try:
            com("filter_set", filter_name="popup", update_popup="no", polarity="negative")
            com("filter_area_strt")
            com("filter_area_end", filter_name="popup", layer="", operation="select",
                inside_area="no", intersect_area="no", area_type="none")
            return self._select_count()
        finally:
            com("filter_reset", filter_name="popup")

    def _flatten_negative_features(
        self, request: MakeDwgRequest, tmp: str, neg_ref: str,
        cleanup_errors: List[str], created: List[str],
    ) -> None:
        """在叠加外形或轮廓化前清除临时层负片，避免导出 DXF 时负片扣减吞掉外形线。"""
        client = self._client
        com = client.checked_com
        with client.isolated_layer_scope(tmp, clear_selection=True, restore_state=False, errors=cleanup_errors):
            neg_count = self._select_negative(request, tmp)
            if neg_count == 0:
                return
            if neg_ref not in created:
                self._publisher.verify_editor(request)
                self._publisher.create(neg_ref)
                created.append(neg_ref)
                if self._select_count() != neg_count:
                    neg_count = self._select_negative(request, tmp)
            self._publisher.verify_editor(request)
            if com("get_affect_layer").split() != [tmp]:
                raise RuntimeError(f"影响层与临时层 {tmp} 不符，已停止处理。")
            # 负片反转成正片写入参考层，避免 Genesis 忽略纯负片参考图元。
            com("sel_copy_other", dest="layer_name", target_layer=neg_ref, invert="yes", size=0)
            com("sel_clear_feat")
            com("filter_reset", filter_name="popup")
            try:
                com("sel_ref_feat", layers=neg_ref, **_NEG_REF_TOUCH)
                com("filter_set", filter_name="popup", update_popup="no", polarity="negative")
                com("filter_area_strt")
                com("filter_area_end", filter_name="popup", layer="", operation="select",
                    inside_area="no", intersect_area="no", area_type="none")
                selected = self._select_count()
            finally:
                com("filter_reset", filter_name="popup")
            if selected < neg_count:
                raise RuntimeError(f"临时层 {tmp} 负片选区数量异常（预期至少 {neg_count}，实际 {selected}）。")
            self._publisher.verify_editor(request)
            if selected == neg_count:
                com("sel_delete")
            else:
                com("sel_contourize", **_NEG_CONTOURIZE)
            remaining = self._select_negative(request, tmp)
            if remaining > 0:
                self._publisher.verify_editor(request)
                com("sel_delete")
                if self._select_negative(request, tmp) != 0:
                    raise RuntimeError(f"临时层 {tmp} 负片清除未确认，已停止处理。")
        if cleanup_errors:
            raise RuntimeError("负片清除隔离收尾失败")
        with client.isolated_layer_scope(neg_ref, clear_selection=True, restore_state=False, errors=cleanup_errors):
            self._select_temporary(request, neg_ref)
            com("sel_delete")
        if cleanup_errors:
            raise RuntimeError("负片参考层清理失败")

    def _layout(self, request: MakeDwgRequest, output: str, cell_layers: Mapping[str, str],
                outline: str, layers: Mapping[str, LayerMeta],
                cleanup_errors: List[str], created: List[str], has_profile: bool, options,
                *, variant: str = "dwg", neg_ref: str = "",
                unit_defs: Tuple[Tuple[str, Tuple[str, ...]], ...] = (), drawing=(), frame_config=None):
        base = f"{request.job}/{request.step}"
        client = self._client
        com = client.checked_com
        col_gap, row_gap, cols, angle = options
        self._publisher.verify_editor(request)
        com("sel_clear_feat")
        if has_profile:
            # 在原始坐标下一次建立外形线，供所有单元复用。
            gx0, gx1, gy0, gy1 = self._bounds(base, "gko")
            _rotation(angle, gx1 - gx0, gy1 - gy0)
            self._publisher.verify_editor(request)
            try:
                com("profile_to_rout", layer=outline, width=1)
            except (GenesisCommunicationError, EOFError, OSError) as exc:
                raise RuntimeError(f"{outline} 外形创建结果未知，请核对现场：{exc}") from exc
            created.append(outline)
        else:
            self._publisher.verify_editor(request)
            self._publisher.create(outline)
            created.append(outline)
            self._publisher.copy("gko", outline, request)
            self._publisher.select(outline)
            self._publisher.verify_editor(request)
            com("sel_change_sym", symbol=GKO_SYMBOL, reset_angle="no")
            self._publisher.select(outline, "no")
        xmin, xmax, ymin, ymax = self._bounds(base, outline)
        angle = _rotation(angle, xmax - xmin, ymax - ymin)
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        clip = clip_smt_outside(request)
        if clip:
            with client.isolated_layer_scope(outline, restore_state=False, errors=cleanup_errors):
                self._select_temporary(request, outline)
                com("lyr_profile_create", apply_to="layers", layers=outline, oper="replace")
            if cleanup_errors:
                raise RuntimeError("外形层隔离收尾失败")

        a4 = frame_config is not None
        target_aspect = layout_aspect(variant, request.bom, a4)
        if variant == "smt":
            units = [(layers[rep], tuple(layers[member] for member in members)) for rep, members in unit_defs]
            groups = (("smt", "贴片图", tuple(rep for rep, _ in units)),)
        elif drawing:
            units = [(layers[u.members[0]], tuple(layers[n] for n in u.members)) for u in drawing]
            mirrored_by_rep = {u.members[0]: u.side == "bottom" for u in drawing}
        else:
            groups = group_layers_for_makedwg([layers[name] for name in cell_layers])
            units = [(layer, (layer,)) for _, _, members in groups for layer in members]
        cells = {}
        sizes = {}
        for layer_meta, members in units:
            name = layer_meta.name
            tmp = cell_layers[name]
            self._publisher.verify_editor(request)
            self._publisher.create(tmp)
            created.append(tmp)
            masks = [m for m in members if m.layer_type == "solder_mask"]
            has_solder_mask = bool(masks)
            if drawing and masks and len(masks) != len(members):
                # 同一辅料组可能混有阻焊和普通面。仅轮廓化阻焊副本，避免改变其它辅料的填充。
                for member in masks:
                    self._publisher.copy(member.name, tmp, request)
                com("clear_layers")
                if neg_ref:
                    self._flatten_negative_features(request, tmp, neg_ref, cleanup_errors, created)
                with client.isolated_layer_scope(tmp, restore_state=False, errors=cleanup_errors):
                    self._select_temporary(request, tmp)
                    com("sel_surf2outline", width=0)
                if cleanup_errors:
                    raise RuntimeError("辅料阻焊轮廓化收尾失败")
                members = tuple(m for m in members if m.layer_type != "solder_mask")
                has_solder_mask = False
            for member in members:
                self._publisher.copy(member.name, tmp, request)
            com("clear_layers")
            if neg_ref:
                self._flatten_negative_features(request, tmp, neg_ref, cleanup_errors, created)
            if clip or has_solder_mask:
                with client.isolated_layer_scope(tmp, restore_state=False, errors=cleanup_errors):
                    if has_solder_mask:
                        self._select_temporary(request, tmp)
                        com("sel_surf2outline", width=0)
                    if clip:
                        self._select_temporary(request, tmp)
                        com("lyr_profile_copy", apply_to="layers", layers=tmp, from_layer=outline)
                        com("clip_area_end", layers_mode="layer_name", layer=tmp, area="lyr_profile",
                            area_type="rectangle", inout="outside", contour_cut="no", margin=0)
                if cleanup_errors:
                    raise RuntimeError("临时层隔离收尾失败")
            # 单元内容处理完后叠加完整外形，一起镜像、旋转。
            self._publisher.copy(outline, tmp, request)
            if drawing:
                mirrored = mirrored_by_rep[name]
            else:
                mirrored = is_smt_group_mirrored(members) if variant == "smt" else (layer_meta.side == "bottom")
            if mirrored or angle:
                with client.isolated_layer_scope(tmp, restore_state=False, errors=cleanup_errors):
                    if mirrored:
                        self._select_temporary(request, tmp)
                        com("sel_transform", x_offset=0, mode="anchor", angle=0, x_scale=1,
                            y_offset=0, y_scale=1, x_anchor=cx, oper=request.mirror_mode, duplicate="no", y_anchor=cy)
                    if angle:
                        self._select_temporary(request, tmp)
                        com("sel_transform", x_offset=0, mode="anchor", angle=angle, x_scale=1,
                            y_offset=0, y_scale=1, x_anchor=cx, oper="rotate", duplicate="no", y_anchor=cy)
            left, right, bottom, top = self._bounds(base, tmp)
            if right <= left or top <= bottom:
                raise RuntimeError(f"{name} 排版单元边界无效。")
            cells[name] = (left, top)
            sizes[name] = (right - left, top - bottom)
            if cleanup_errors:
                raise RuntimeError("临时层隔离收尾失败")
        gaps = dict(col_gap_mm=col_gap, row_gap_mm=row_gap, max_cols=cols)
        labels = ()
        if drawing:
            plan, labels = drawing_plan(drawing, layers, sizes, request, target_aspect,
                                        a4_ratio=frame_config.max_fill_ratio if a4 else None, **gaps)
        else:
            plan = _adaptive_plan(groups, sizes, target_aspect, a4=a4, **gaps)
        first, dx, dy = plan[0]
        anchor_x, anchor_y = cells[first.name]
        anchor_x -= dx
        anchor_y -= dy
        labels = tuple(replace(label, x=anchor_x + label.x, y=anchor_y + label.y) for label in labels)
        for layer, x, y in plan:
            left, top = cells[layer.name]
            with client.isolated_layer_scope(
                cell_layers[layer.name], clear_selection=True, restore_state=False, errors=cleanup_errors,
            ):
                self._select_temporary(request, cell_layers[layer.name])
                self._move(output, anchor_x + x - left, anchor_y + y - top)
            if cleanup_errors:
                raise RuntimeError("临时层隔离收尾失败")
        if variant == "smt" or drawing:
            member_map = {rep.name: tuple(m.name for m in members) for rep, members in units}
            processed = tuple(member for layer, _, _ in plan for member in member_map[layer.name])
        else:
            processed = tuple(layer.name for layer, _, _ in plan)
        return angle == 90, processed, labels
