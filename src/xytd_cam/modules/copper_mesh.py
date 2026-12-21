"""单只处理网格互转组：网格转铜皮（mesh_to_copper）与铜皮转网格（copper_to_mesh）。"""

from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.copper_common import (
    CONTOURIZE,
    COPY_OTHER,
    DEFAULT_GRID_SPACING,
    DEFAULT_GRID_WIDTH,
    DEFAULT_HOLE_THRESHOLD,
    MODE_PARTIAL,
    MODE_WHOLE,
    REF_FEAT_TOUCH,
    cleanup_layers,
    clip_text,
    ensure_layers_absent,
    get_select_count,
    parse_positive_number,
    validate_command_tokens,
)
from xytd_cam.ui.contracts import CopperRequest

FILL_GRID: Dict[str, str] = {
    "type": "standard",
    "std_type": "cross",
    "std_angle": "45",
    "std_line_width": "200",
    "outline_width": "200",
    "std_step_dist": "400",
    "outline_draw": "yes",
    "outline_invert": "no",
    "origin_type": "datum",
    "solid_type": "surface",
    "min_brush": "25.4",
    "use_arcs": "yes",
    "symbol": "",
    "dx": "2.54",
    "dy": "2.54",
    "std_indent": "odd",
    "break_partial": "yes",
    "cut_prims": "no",
}

HOLE_THRESHOLD_MAX = 50000.0
GRID_WIDTH_MAX = 10000.0
GRID_SPACING_MAX = 50000.0

__all__ = [
    "FILL_GRID",
    "GRID_SPACING_MAX",
    "GRID_WIDTH_MAX",
    "HOLE_THRESHOLD_MAX",
    "run_mesh_action",
]


def _validate_partial_mode(client: GenesisClient, layers: Sequence[str]) -> str:
    """局部模式通用防呆：仅允许单选且目标层必须与 Genesis 当前激活工作层一致。"""
    if len(layers) != 1:
        return "局部模式仅支持单选当前激活工作层，请取消多余勾选或改用整板模式。"
    target = layers[0].strip()
    if not target:
        return "局部模式仅支持单选当前激活工作层，请取消多余勾选或改用整板模式。"
    status, answer = client.com("get_work_layer")
    if status != "0":
        return f"读取当前工作层失败（状态码 {status}）：{clip_text(answer)}"
    live_work = (answer or "").strip()
    if not live_work:
        return f"当前 Genesis 未激活工作层，请先在 Genesis 切到目标工作层 {target} 并选中图元。"
    if live_work.casefold() != target.casefold():
        return (
            f"局部模式仅支持操作当前激活工作层（当前工作层为 {live_work}，所选为 {target}），"
            "请先在 Genesis 切到目标工作层。"
        )
    return ""


def _run_mesh_to_copper(
    client: GenesisClient,
    job: str,
    step: str,
    layers: Tuple[str, ...],
    mode: str,
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    try:
        threshold_str, _ = parse_positive_number(
            request.hole_threshold, DEFAULT_HOLE_THRESHOLD, "最大填孔阈值", max_value=HOLE_THRESHOLD_MAX,
        )
        per_layer = [
            (
                work,
                f"xytd_m2c_tmp_{work}",
                f"xytd_m2c_isl_{work}",
                f"xytd_m2c_hol_{work}",
                f"xytd_m2c_shr_{work}",
            )
            for work in layers
        ]
        all_temps = [name for _, temp, islands, holes, shrunk in per_layer for name in (temp, islands, holes, shrunk)]
        validate_command_tokens(job, step, *layers, *all_temps)
        ensure_layers_absent(client, job, all_temps, "网格转铜皮临时层")
    except (ValueError, RuntimeError, OSError, EOFError) as exc:
        return 0, False, str(exc)

    total_selected = 0
    attempted = False
    failure = ""
    try:
        for work, temp, islands, holes, shrunk in per_layer:
            # 1. 采集源图元到临时层（先试算，确认产物有效再动原层）
            if mode == MODE_PARTIAL:
                with client.isolated_layer_scope(
                    work, work_layer=work, clear_selection=False, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    count = get_select_count(client)
                    if count <= 0:
                        return total_selected, attempted, "局部模式请先在 Genesis 选中要转换的网格图元。"
                    client.checked_com("sel_copy_other", target_layer=temp, **COPY_OTHER)
            else:
                with client.isolated_layer_scope(
                    work, work_layer=work, clear_selection=True, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    client.checked_com(
                        "sel_multi_feat", operation="select",
                        feat_types="line;pad;surface;arc;text", include_syms="",
                    )
                    count = get_select_count(client)
                    if count <= 0:
                        notes.append(f"图层 {work} 无可转换图元，已跳过。")
                        continue
                    client.checked_com("sel_copy_other", target_layer=temp, **COPY_OTHER)
            total_selected += count

            # 2. 临时层轮廓化并分离岛与孔
            with client.isolated_layer_scope(
                temp, work_layer=temp, clear_selection=True, restore_state=True,
                strict_snapshot=True, errors=errors,
            ):
                client.checked_com("sel_contourize", **CONTOURIZE)
                client.checked_com("sel_break_isl_hole", islands_layer=islands, holes_layer=holes)

            # 3. 识别并保留大于阈值的真实大开窗
            with client.isolated_layer_scope(
                holes, work_layer=holes, clear_selection=True, restore_state=True,
                strict_snapshot=True, errors=errors,
            ):
                client.checked_com(
                    "sel_multi_feat", operation="select",
                    feat_types="surface;line;arc;pad", include_syms="",
                )
                hole_count = get_select_count(client)
                if hole_count > 0:
                    client.checked_com("sel_copy_other", target_layer=shrunk, **COPY_OTHER)

            if hole_count > 0:
                with client.isolated_layer_scope(
                    shrunk, work_layer=shrunk, clear_selection=True, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    client.checked_com("sel_resize", size=f"-{threshold_str}", corner_ctl="no")

                with client.isolated_layer_scope(
                    holes, work_layer=holes, clear_selection=True, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    client.checked_com("sel_ref_feat", layers=shrunk, **REF_FEAT_TOUCH)
                    big_holes = get_select_count(client)
                    if big_holes > 0:
                        client.checked_com(
                            "sel_copy_other", target_layer=islands, **{**COPY_OTHER, "invert": "yes"},
                        )

                if big_holes > 0:
                    with client.isolated_layer_scope(
                        islands, work_layer=islands, clear_selection=True, restore_state=True,
                        strict_snapshot=True, errors=errors,
                    ):
                        client.checked_com("sel_contourize", **CONTOURIZE)

            # 4. 校验产物有效后再写回原层
            with client.isolated_layer_scope(
                islands, work_layer=islands, clear_selection=True, restore_state=True,
                strict_snapshot=True, errors=errors,
            ):
                client.checked_com(
                    "sel_multi_feat", operation="select",
                    feat_types="surface;line;arc;pad", include_syms="",
                )
                out_count = get_select_count(client)
            if out_count <= 0:
                raise RuntimeError(f"临时层 {islands} 未生成有效实心铜皮，已中止写回以保护原层 {work}。")

            if mode == MODE_PARTIAL:
                with client.isolated_layer_scope(
                    work, work_layer=work, clear_selection=False, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    if get_select_count(client) <= 0:
                        raise RuntimeError(f"局部模式原层 {work} 预选区已丢失，已中止写回以保护原层。")
                    attempted = True
                    client.checked_com("sel_delete")
                with client.isolated_layer_scope(
                    islands, work_layer=islands, clear_selection=True, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    client.checked_com(
                        "sel_multi_feat", operation="select",
                        feat_types="surface;line;arc;pad", include_syms="",
                    )
                    client.checked_com("sel_copy_other", target_layer=work, **COPY_OTHER)
            else:
                attempted = True
                client.checked_com(
                    "copy_layer",
                    source_job=job, source_step=step, source_layer=islands,
                    dest="layer_name", dest_layer=work, mode="replace", invert="no",
                )
    except (RuntimeError, OSError, EOFError, ValueError) as exc:
        failure = str(exc)
    finally:
        cleanup_layers(client, job, all_temps, notes, errors)

    return total_selected, attempted, failure


def _run_copper_to_mesh(
    client: GenesisClient,
    job: str,
    step: str,
    layers: Tuple[str, ...],
    mode: str,
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    try:
        width_str, width_val = parse_positive_number(
            request.grid_width, DEFAULT_GRID_WIDTH, "网格线宽", max_value=GRID_WIDTH_MAX,
        )
        spacing_str, spacing_val = parse_positive_number(
            request.grid_spacing, DEFAULT_GRID_SPACING, "网格步距", max_value=GRID_SPACING_MAX,
        )
        if spacing_val <= width_val:
            return 0, False, f"网格步距必须大于网格线宽（当前步距 {spacing_str} µm，线宽 {width_str} µm）。"
        per_layer = [(work, f"xytd_c2m_tmp_{work}") for work in layers]
        all_temps = [temp for _, temp in per_layer]
        validate_command_tokens(job, step, *layers, *all_temps)
        ensure_layers_absent(client, job, all_temps, "铜皮转网格临时层")
    except (ValueError, RuntimeError, OSError, EOFError) as exc:
        return 0, False, str(exc)

    total_selected = 0
    attempted = False
    failure = ""
    try:
        for work, temp in per_layer:
            # 1. 源铜皮复制到临时层（整板仅选 surface，绝不触碰走线/焊盘）
            if mode == MODE_PARTIAL:
                with client.isolated_layer_scope(
                    work, work_layer=work, clear_selection=False, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    count = get_select_count(client)
                    if count <= 0:
                        return total_selected, attempted, "局部模式请先在 Genesis 选中要转换的铜皮图元。"
                    client.checked_com("sel_copy_other", target_layer=temp, **COPY_OTHER)
            else:
                with client.isolated_layer_scope(
                    work, work_layer=work, clear_selection=True, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    client.checked_com(
                        "sel_multi_feat", operation="select",
                        feat_types="surface", include_syms="",
                    )
                    count = get_select_count(client)
                    if count <= 0:
                        notes.append(f"图层 {work} 无可转换铜皮（surface），已跳过。")
                        continue
                    client.checked_com("sel_copy_other", target_layer=temp, **COPY_OTHER)
            total_selected += count

            # 2. 临时层独立隔离转网格，并按需清除残留旧轮廓（禁止 0 选区删图元）
            with client.isolated_layer_scope(
                temp, work_layer=temp, clear_selection=True, restore_state=True,
                strict_snapshot=True, errors=errors,
            ):
                client.checked_com("sel_contourize", **CONTOURIZE)
                grid = dict(FILL_GRID)
                grid["std_line_width"] = width_str
                grid["outline_width"] = width_str
                grid["std_step_dist"] = spacing_str
                client.checked_com("fill_params", **grid)
                client.checked_com("sel_fill")
                if get_select_count(client) > 0:
                    client.checked_com("sel_delete")
                client.checked_com("sel_clear_feat")
                client.checked_com(
                    "sel_multi_feat", operation="select",
                    feat_types="line;arc;surface", include_syms="",
                )
                mesh_count = get_select_count(client)
            if mesh_count <= 0:
                raise RuntimeError("临时层未生成有效网格，已中止写回以保护原层。")

            # 3. 删除原层旧铜皮并追加写回新网格，完整保留原层走线与焊盘
            if mode == MODE_PARTIAL:
                with client.isolated_layer_scope(
                    work, work_layer=work, clear_selection=False, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    if get_select_count(client) <= 0:
                        raise RuntimeError(f"局部模式原层 {work} 预选区已丢失，已中止写回以保护原层。")
                    attempted = True
                    client.checked_com("sel_delete")
            else:
                with client.isolated_layer_scope(
                    work, work_layer=work, clear_selection=True, restore_state=True,
                    strict_snapshot=True, errors=errors,
                ):
                    client.checked_com(
                        "sel_multi_feat", operation="select",
                        feat_types="surface", include_syms="",
                    )
                    if get_select_count(client) <= 0:
                        raise RuntimeError(f"原层 {work} 未找到待替换铜皮（surface），已中止写回以保护原层。")
                    attempted = True
                    client.checked_com("sel_delete")

            with client.isolated_layer_scope(
                temp, work_layer=temp, clear_selection=True, restore_state=True,
                strict_snapshot=True, errors=errors,
            ):
                client.checked_com(
                    "sel_multi_feat", operation="select",
                    feat_types="line;arc;surface", include_syms="",
                )
                client.checked_com("sel_copy_other", target_layer=work, **COPY_OTHER)
    except (RuntimeError, OSError, EOFError, ValueError) as exc:
        failure = str(exc)
    finally:
        cleanup_layers(client, job, all_temps, notes, errors)

    return total_selected, attempted, failure


def run_mesh_action(
    client: GenesisClient,
    job: str,
    step: str,
    action: str,
    layers: Sequence[str],
    mode: str,
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    """执行网格互转动作（mesh_to_copper / copper_to_mesh），返回 (selected_count, attempted, failure)。"""
    if action not in ("mesh_to_copper", "copper_to_mesh"):
        return 0, False, f"不支持的网格互转动作：{action}"
    if mode not in (MODE_WHOLE, MODE_PARTIAL):
        return 0, False, f"不支持的执行模式：{mode}"

    if mode == MODE_PARTIAL:
        try:
            guard = _validate_partial_mode(client, layers)
        except (RuntimeError, OSError, EOFError, ValueError) as exc:
            return 0, False, str(exc)
        if guard:
            return 0, False, guard

    targets = tuple(dict.fromkeys(name.strip() for name in layers if name and name.strip()))
    if not targets:
        return 0, False, "请至少选择一个目标图层。"

    if action == "mesh_to_copper":
        return _run_mesh_to_copper(client, job, step, targets, mode, request, notes, errors)
    return _run_copper_to_mesh(client, job, step, targets, mode, request, notes, errors)
