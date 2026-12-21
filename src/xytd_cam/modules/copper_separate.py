"""单只处理铜皮工具：铜皮分离组（线性铜皮分离、Surface铜皮分离）。"""

from __future__ import annotations

from typing import List, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.copper_common import (
    MOVE_OTHER,
    REF_FEAT_COVER_LINE_ARC,
    clean_suffix,
    cleanup_layers,
    ensure_layers_absent,
    get_select_count,
    normalize_layers,
    present_layers,
    require_copper_targets,
    require_selection_count,
    stop_on_cleanup,
    verify_write_scope,
)
from xytd_cam.modules.copper_dfm import format_dfm_params, run_profile_checklist
from xytd_cam.ui.contracts import CopperRequest

FILL_TO_OUTLINE_CHECKLIST = "valor_dfm_fill_to_outline"

__all__ = [
    "FILL_TO_OUTLINE_CHECKLIST",
    "build_fill_to_outline_params",
    "run_separate_action",
    "separation_suffix",
]


def build_fill_to_outline_params(suffix: str) -> str:
    """构造 valor_dfm_fill_to_outline 的外层双括号参数串。"""
    cleaned = clean_suffix(suffix, max_len=10)
    return format_dfm_params((
        ("pp_layers", ".affected"),
        ("pp_suffix", cleaned),
        ("pp_clean_pinholes", "No"),
        ("pp_size", "76.2"),
        ("pp_brk_surface", "No"),
    ))


def _check_outline_layers(
    client: GenesisClient, job: str, step: str, action: str, layer: str, out_layer: str,
) -> None:
    matrix = require_copper_targets(client, job, action, (layer,))
    if not present_layers(client, job, (out_layer,), matrix=matrix):
        raise RuntimeError(f"输出层 {out_layer} 已不存在，已停止处理原层 {layer} 的线弧。")
    verify_write_scope(client, job, step, (layer,), work=layer)


def _run_linear_separate(
    client: GenesisClient,
    job: str,
    step: str,
    layers: Sequence[str],
    suffix: str,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    params = build_fill_to_outline_params(suffix)
    selected_count = 0
    attempted = False
    try:
        for layer in layers:
            out_layer = layer + suffix

            # 阶段 A：单层隔离下运行 valor_dfm_fill_to_outline 生成线性铜皮层
            with stop_on_cleanup(errors):
                _, layer_attempted, failure = run_profile_checklist(
                    client, job, step, "linear_separate", (layer,), FILL_TO_OUTLINE_CHECKLIST,
                    params, notes, errors, output_layer=out_layer,
                )
                attempted = attempted or layer_attempted
                if failure:
                    raise RuntimeError(failure)

            # 阶段 B：核验产出层；有图元则保留并移除原层被包络线/弧，无图元则清理空层
            if not present_layers(client, job, (out_layer,)):
                notes.append(f"{layer}：未识别到线性铺铜，已跳过")
                continue

            with stop_on_cleanup(errors), client.isolated_layer_scope(
                out_layer, work_layer=out_layer, clear_selection=True,
                restore_state=True, strict_snapshot=True, errors=errors,
            ):
                client.checked_com(
                    "sel_multi_feat",
                    operation="select",
                    feat_types="surface;line;arc",
                    include_syms="",
                )
                out_count = get_select_count(client)

            if out_count == 0:
                # 没有选中线、弧或面不代表整层为空，另查未经过图元类型筛选的总数。
                hist = client.do_info(f"-t layer -e {job}/{step}/{out_layer} -d FEAT_HIST", units="mm")
                if hist.get("gFEAT_HISTtotal") != "0":
                    raise RuntimeError(f"无法确认输出层 {out_layer} 为空，已保留该层并停止分离。")
                with stop_on_cleanup(errors):
                    cleanup_layers(client, job, (out_layer,), notes, errors, label="空输出层", step=step)
                notes.append(f"{layer}：未识别到线性铺铜（输出层 {out_layer} 为空），已跳过")
                continue

            with stop_on_cleanup(errors), client.isolated_layer_scope(
                layer, work_layer=layer, clear_selection=True,
                restore_state=True, strict_snapshot=True, errors=errors,
            ):
                client.checked_com("sel_ref_feat", layers=out_layer, **REF_FEAT_COVER_LINE_ARC)
                removed = get_select_count(client)
                if removed > 0:
                    _check_outline_layers(client, job, step, "linear_separate", layer, out_layer)
                    require_selection_count(client, removed)
                    client.checked_com("sel_delete")

            selected_count += out_count
            if removed > 0:
                notes.append(
                    f"{layer} -> {out_layer}：分离保留 {out_count} 个线性铜皮图元，原层移除 {removed} 个被包络线/弧"
                )
            else:
                notes.append(
                    f"{layer} -> {out_layer}：分离保留 {out_count} 个线性铜皮图元，原层无被包络线/弧"
                )
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        return selected_count, attempted, str(exc)

    return selected_count, attempted, ""


def _run_surface_separate(
    client: GenesisClient,
    job: str,
    step: str,
    layers: Sequence[str],
    suffix: str,
    outline: bool,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    selected_count = 0
    attempted = False
    try:
        for layer in layers:
            out_layer = layer + suffix
            with stop_on_cleanup(errors), client.isolated_layer_scope(
                layer, work_layer=layer, clear_selection=True,
                restore_state=True, strict_snapshot=True, errors=errors,
            ):
                client.checked_com(
                    "sel_multi_feat",
                    operation="select",
                    feat_types="surface",
                    include_syms="",
                )
                count = get_select_count(client)
                if count == 0:
                    notes.append(f"{layer}：未找到 surface 图元，已跳过")
                    continue

                matrix = require_copper_targets(client, job, "surface_separate", (layer,))
                ensure_layers_absent(client, job, (out_layer,), "目标铜皮层", matrix=matrix)
                verify_write_scope(client, job, step, (layer,), work=layer)
                require_selection_count(client, count)
                attempted = True
                client.checked_com("sel_move_other", target_layer=out_layer, **MOVE_OTHER)
                selected_count += count

                if outline:
                    client.checked_com("sel_clear_feat")
                    client.checked_com("sel_ref_feat", layers=out_layer, **REF_FEAT_COVER_LINE_ARC)
                    outline_count = get_select_count(client)
                    if outline_count > 0:
                        _check_outline_layers(client, job, step, "surface_separate", layer, out_layer)
                        require_selection_count(client, outline_count)
                        client.checked_com("sel_move_other", target_layer=out_layer, **MOVE_OTHER)
                        notes.append(
                            f"{layer} -> {out_layer}：移出 {count} 个 surface 图元及 {outline_count} 个被包络外框线/弧"
                        )
                    else:
                        notes.append(f"{layer} -> {out_layer}：移出 {count} 个 surface 图元（无被包络外框线/弧）")
                else:
                    notes.append(f"{layer} -> {out_layer}：移出 {count} 个 surface 图元")
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        return selected_count, attempted, str(exc)

    return selected_count, attempted, ""


def separation_suffix(value: str, layers: Sequence[str]) -> str:
    suffix = clean_suffix(value)
    if any((layer + suffix).endswith("+++") for layer in layers):
        raise ValueError("输出层名称不能以保留的 +++ 结尾。")
    return suffix


def run_separate_action(
    client: GenesisClient,
    job: str,
    step: str,
    action: str,
    layers: Sequence[str],
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    """执行铜皮分离组动作（linear_separate / surface_separate）。"""
    if action not in ("linear_separate", "surface_separate"):
        return 0, False, f"不支持的铜皮分离动作：{action}"

    target_layers = normalize_layers(layers)
    if not target_layers:
        return 0, False, "未指定目标图层。"

    try:
        suffix = separation_suffix(request.suffix, target_layers)
    except ValueError as exc:
        return 0, False, f"参数设置错误：{exc}"

    outputs = tuple(layer + suffix for layer in target_layers)
    try:
        matrix = require_copper_targets(client, job, action, target_layers)
        ensure_layers_absent(client, job, outputs, "目标铜皮层", matrix=matrix)
        if action == "linear_separate":
            backups = tuple(layer + "+++" for layer in target_layers)
            ensure_layers_absent(client, job, backups, "DFM 备份层", matrix=matrix)
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        return 0, False, str(exc)

    if action == "linear_separate":
        return _run_linear_separate(client, job, step, target_layers, suffix, notes, errors)
    return _run_surface_separate(client, job, step, target_layers, suffix, bool(request.outline), notes, errors)
