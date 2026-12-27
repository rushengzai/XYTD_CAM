"""单只处理铜皮工具：铜皮分离组（线性铜皮分离、Surface铜皮分离）。"""

from __future__ import annotations

from collections import Counter
from typing import List, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient, info_lines
from xytd_cam.modules.copper_common import (
    MOVE_OTHER,
    REF_FEAT_COVER_LINE_ARC,
    clean_suffix,
    cleanup_command,
    ensure_layers_absent,
    get_select_count,
    normalize_layers,
    present_layers,
    require_copper_targets,
    require_empty_steps,
    require_selection_count,
    stop_on_cleanup,
    validate_command_tokens,
    verify_active_context,
    verify_write_scope,
)
from xytd_cam.modules.copper_dfm import format_dfm_params, linear_output_names, require_fresh_matrix, run_profile_checklist
from xytd_cam.modules.origin_snapshots import LayerDigest, layer_snapshot_from_lines, snapshot_digest
from xytd_cam.ui.contracts import CopperRequest, LayerMeta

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


def _linear_digest(client: GenesisClient, job: str, step: str, output: str) -> LayerDigest:
    """完整输出仅允许面、线、弧。不能凭非空选区接受夹带其他图元的参考层。"""
    verify_active_context(client, job, step, check_step=True)
    entity = f"{job}/{step}/{output}"
    hist = client.do_info(f"-t layer -e {entity} -d FEAT_HIST", units="mm")
    with info_lines(client, f"-t layer -e {entity} -d FEATURES", units="mm") as lines:
        data = layer_snapshot_from_lines(lines, entity)
    counts = Counter(item[0][0][0] for item in data.geometry)
    allowed = counts["L"] + counts["A"] + counts["S"]
    if allowed != data.count:
        raise RuntimeError(f"无法确认输出层 {output}，面、线、弧仅占 {allowed}/{data.count}，"
                           "含焊盘、文字或其他非目标图元，已停止分离。")
    expected = {"total": data.count, "line": counts["L"], "arc": counts["A"], "surf": counts["S"],
                "pad": 0, "text": 0}
    for key, value in expected.items():
        if hist.get("gFEAT_HIST" + key) != str(value):
            raise RuntimeError(f"无法确认输出层 {output}，{key} 统计与图元回读不一致，已停止分离。")
    return snapshot_digest(data)


def _remove_empty_output(
    client: GenesisClient, job: str, step: str, output: str, snapshot: Sequence[LayerMeta],
    notes: List[str], errors: List[str],
) -> None:
    require_empty_steps(client, job, step, output, include_current=True)
    verify_active_context(client, job, step, check_step=True)
    require_fresh_matrix(client, job, snapshot)
    if cleanup_command(client, errors, f"清理空输出层 {output}", "delete_layer", layer=output):
        require_fresh_matrix(client, job, tuple(row for row in snapshot if row.name != output))
        notes.append(f"已清理空输出层：{output}")


def _run_linear_separate(
    client: GenesisClient,
    job: str,
    step: str,
    layers: Sequence[str],
    suffix: str,
    notes: List[str],
    errors: List[str],
    matrix: Sequence[LayerMeta],
) -> Tuple[int, bool, str]:
    params = build_fill_to_outline_params(suffix)
    selected_count = 0
    attempted = False
    try:
        for layer in layers:
            out_layer = layer + suffix

            # 阶段 A：单层隔离下运行 valor_dfm_fill_to_outline 生成线性铜皮层
            expected = list(matrix)
            initial: LayerDigest | None = None

            def capture() -> None:
                nonlocal initial
                initial = _linear_digest(client, job, step, out_layer)

            with stop_on_cleanup(errors):
                _, layer_attempted, failure = run_profile_checklist(
                    client, job, step, "linear_separate", (layer,), FILL_TO_OUTLINE_CHECKLIST,
                    params, notes, errors, output_layer=out_layer, linear_matrix=expected, capture_output=capture,
                )
                attempted = attempted or layer_attempted
                if failure:
                    raise RuntimeError(failure)

            # 阶段 B：核验产出层；有图元则保留并移除原层被包络线/弧，无图元则清理空层
            snapshot = require_fresh_matrix(client, job, expected)
            if not present_layers(client, job, (out_layer,), matrix=snapshot):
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

            if initial is None or initial.count != out_count:
                raise RuntimeError(f"无法确认输出层 {out_layer}，选区数量与检查表产出不符，已停止分离。")
            if out_count == 0:
                with stop_on_cleanup(errors):
                    if _linear_digest(client, job, step, out_layer) != initial:
                        raise RuntimeError(f"输出层 {out_layer} 已变化，已停止清理。")
                    _remove_empty_output(client, job, step, out_layer, snapshot, notes, errors)
                notes.append(f"{layer}：未识别到线性铺铜（输出层 {out_layer} 为空），已跳过")
                continue

            def verify_reference() -> None:
                try:
                    verify_active_context(client, job, step, check_step=True)
                    require_empty_steps(client, job, step, out_layer)
                    if _linear_digest(client, job, step, out_layer) != initial:
                        raise RuntimeError("图元已变化，已停止分离。")
                    _check_outline_layers(client, job, step, "linear_separate", layer, out_layer)
                    require_fresh_matrix(client, job, snapshot)
                except (OSError, RuntimeError, EOFError, ValueError) as exc:
                    detail = str(exc).strip() or type(exc).__name__
                    raise RuntimeError(f"输出层 {out_layer} 参考复核失败：{detail}") from exc

            with stop_on_cleanup(errors), client.isolated_layer_scope(
                layer, work_layer=layer, clear_selection=True,
                restore_state=True, strict_snapshot=True, errors=errors,
            ):
                verify_reference()
                client.checked_com("sel_ref_feat", layers=out_layer, **REF_FEAT_COVER_LINE_ARC)
                removed = get_select_count(client)
                verify_reference()
                if removed > 0:
                    require_selection_count(client, removed)
                    client.checked_com("sel_delete")

            matrix = snapshot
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
        return selected_count, attempted, str(exc).strip() or type(exc).__name__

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
                require_fresh_matrix(client, job, matrix)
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
        return selected_count, attempted, str(exc).strip() or type(exc).__name__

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

    try:
        matrix = require_copper_targets(client, job, action, target_layers)
        if action == "linear_separate":
            backups = tuple(layer + "+++" for layer in target_layers)
            outputs = tuple(name for layer in target_layers for name in linear_output_names(layer, suffix))
            reserved = set()
            for name in (*outputs, *backups):
                if name.casefold() in reserved:
                    raise ValueError(f"线性铜皮输出层或备份层名称冲突：{name}。请调整后缀或选层。")
                reserved.add(name.casefold())
            ensure_layers_absent(client, job, backups, "DFM 备份层", matrix=matrix)
        else:
            outputs = tuple(layer + suffix for layer in target_layers)
        ensure_layers_absent(client, job, outputs, "目标铜皮层", matrix=matrix)
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        return 0, False, str(exc).strip() or type(exc).__name__

    if action == "linear_separate":
        return _run_linear_separate(client, job, step, target_layers, suffix, notes, errors, matrix)
    return _run_surface_separate(client, job, step, target_layers, suffix, bool(request.outline), notes, errors)
