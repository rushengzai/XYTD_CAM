"""单只处理铜皮工具：铜皮分离组（线性铜皮分离、Surface铜皮分离）。"""

from __future__ import annotations

from typing import List, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.copper_common import (
    MOVE_OTHER,
    REF_FEAT_COVER_LINE_ARC,
    clean_suffix,
    cleanup_command,
    cleanup_layers,
    clip_text,
    ensure_layers_absent,
    get_select_count,
    present_layers,
)
from xytd_cam.ui.contracts import CopperRequest

FILL_TO_OUTLINE_CHECKLIST = "valor_dfm_fill_to_outline"

__all__ = [
    "FILL_TO_OUTLINE_CHECKLIST",
    "build_fill_to_outline_params",
    "run_separate_action",
]


def build_fill_to_outline_params(suffix: str) -> str:
    """构造 valor_dfm_fill_to_outline 的外层双括号参数串。"""
    cleaned = clean_suffix(suffix, max_len=10)
    return (
        f"((pp_layers=.affected)(pp_suffix={cleaned})"
        "(pp_clean_pinholes=No)(pp_size=76.2)(pp_brk_surface=No))"
    )


def _dedupe_layers(layers: Sequence[str]) -> Tuple[str, ...]:
    seen = set()
    ordered: List[str] = []
    for raw in layers:
        name = (raw or "").strip()
        if not name:
            continue
        key = name.casefold()
        if key not in seen:
            seen.add(key)
            ordered.append(name)
    return tuple(ordered)


def _run_linear_separate(
    client: GenesisClient,
    job: str,
    layers: Sequence[str],
    suffix: str,
    notes: List[str],
    errors: List[str],
) -> Tuple[int, bool, str]:
    plus_layers = tuple(layer + "+++" for layer in layers)
    try:
        ensure_layers_absent(client, job, plus_layers, "DFM 备份层")
    except ValueError as exc:
        return 0, False, str(exc)

    params = build_fill_to_outline_params(suffix)
    selected_count = 0
    attempted = False
    try:
        for layer in layers:
            out_layer = layer + suffix
            plus_layer = layer + "+++"
            opened = False
            status = ""
            answer = ""

            # 阶段 A：单层隔离下运行 valor_dfm_fill_to_outline 生成线性铜皮层
            with client.isolated_layer_scope(
                layer, work_layer=layer, clear_selection=True,
                restore_state=True, strict_snapshot=True, errors=errors,
            ):
                try:
                    client.checked_com("clear_layers")
                    client.checked_com("chklist_single", show="no", action=FILL_TO_OUTLINE_CHECKLIST)
                    opened = True
                    client.checked_com(
                        "chklist_cupd",
                        chklist=FILL_TO_OUTLINE_CHECKLIST,
                        nact="1",
                        params=params,
                        mode="regular",
                    )
                    attempted = True
                    status, answer = client.com(
                        "chklist_run",
                        chklist=FILL_TO_OUTLINE_CHECKLIST,
                        nact="1",
                        area="profile",
                    )
                finally:
                    if opened:
                        cleanup_command(
                            client, errors, "关闭检查表", "chklist_close",
                            chklist=FILL_TO_OUTLINE_CHECKLIST, mode="hide",
                        )
                    cleanup_layers(client, job, (plus_layer,), notes, errors, label="DFM 备份层")

            if status != "0":
                detail = clip_text(answer) or "检查表执行未返回成功状态。"
                return selected_count, attempted, f"线性铜皮分离失败（{layer}，状态码 {status}）：{detail}"

            # 阶段 B：核验产出层；有图元则保留并移除原层被包络线/弧，无图元则清理空层
            if not present_layers(client, job, (out_layer,)):
                notes.append(f"{layer}：未识别到线性铺铜，已跳过")
                continue

            with client.isolated_layer_scope(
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
                cleanup_layers(client, job, (out_layer,), notes, errors, label="空输出层")
                notes.append(f"{layer}：未识别到线性铺铜（输出层 {out_layer} 为空），已跳过")
                continue

            with client.isolated_layer_scope(
                layer, work_layer=layer, clear_selection=True,
                restore_state=True, strict_snapshot=True, errors=errors,
            ):
                client.checked_com("sel_ref_feat", layers=out_layer, **REF_FEAT_COVER_LINE_ARC)
                removed = get_select_count(client)
                if removed > 0:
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
            with client.isolated_layer_scope(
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

                attempted = True
                client.checked_com("sel_move_other", target_layer=out_layer, **MOVE_OTHER)
                selected_count += count

                if outline:
                    client.checked_com("sel_clear_feat")
                    client.checked_com("sel_ref_feat", layers=out_layer, **REF_FEAT_COVER_LINE_ARC)
                    outline_count = get_select_count(client)
                    if outline_count > 0:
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
    del step  # 活动 Step 已由调用方锁定，保留统一调度签名
    if action not in ("linear_separate", "surface_separate"):
        return 0, False, f"不支持的铜皮分离动作：{action}"

    target_layers = _dedupe_layers(layers)
    if not target_layers:
        return 0, False, "未指定目标图层。"

    try:
        suffix = clean_suffix(request.suffix, max_len=10)
    except ValueError as exc:
        return 0, False, f"参数设置错误：{exc}"

    outputs = tuple(layer + suffix for layer in target_layers)
    try:
        ensure_layers_absent(client, job, outputs, "目标铜皮层")
    except ValueError as exc:
        return 0, False, str(exc)

    if action == "linear_separate":
        return _run_linear_separate(client, job, target_layers, suffix, notes, errors)
    return _run_surface_separate(client, target_layers, suffix, bool(request.outline), notes, errors)
