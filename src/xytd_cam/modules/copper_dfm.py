"""铜皮工具共用 DFM 检查表，以及加泪滴、快速填充网络间隙与倒角的工艺参数。"""

from __future__ import annotations

import logging
from contextlib import ExitStack
from typing import List, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.copper_common import (
    DEFAULT_CHAMFER_RADIUS,
    DEFAULT_GAP_SIZE,
    DEFAULT_TEARDROP_COPPER,
    DEFAULT_TEARDROP_HOLE,
    cleanup_command,
    cleanup_layers,
    clip_text,
    ensure_layers_absent,
    normalize_layers,
    parse_positive_number,
    require_copper_targets,
    verify_write_scope,
)
from xytd_cam.ui.contracts import CopperRequest

logger = logging.getLogger(__name__)

TEARDROP_CHECKLIST = "frontline_dfm_tear_drop"
FILL_GAP_CHECKLIST = "valor_dfm_clean_holes"
CHAMFER_CHECKLIST = "smooth_joints"

# E105 工艺上限（单位 µm）：20 mil / 270 mil / 200 mil / 200 mil
TEARDROP_SPACING_MAX = 508.0
TEARDROP_HOLE_SPACING_MAX = 6858.0
FILL_GAP_SIZE_MAX = 5080.0
CHAMFER_RADIUS_MAX = 5080.0

__all__ = [
    "CHAMFER_CHECKLIST",
    "CHAMFER_RADIUS_MAX",
    "FILL_GAP_CHECKLIST",
    "FILL_GAP_SIZE_MAX",
    "TEARDROP_CHECKLIST",
    "TEARDROP_HOLE_SPACING_MAX",
    "TEARDROP_SPACING_MAX",
    "build_chamfer_params",
    "build_fill_gap_params",
    "build_teardrop_params",
    "dfm_parameters",
    "format_dfm_params",
    "run_dfm_action",
    "run_profile_checklist",
]


def format_dfm_params(items: Sequence[Tuple[str, str]]) -> str:
    """按 Genesis chklist_cupd 参数组规范拼装外层双括号参数串（少外层括号会触发 58010）。"""
    return "(" + "".join(f"({key}={value})" for key, value in items) + ")"


def build_teardrop_params(tear_copper: str, tear_hole: str) -> str:
    """构造加泪滴（frontline_dfm_tear_drop）的外层双括号参数串。"""
    return format_dfm_params((
        ("pp_layer", ".affected"),
        ("pp_type", "Filleted"),
        ("pp_target", "Drilled Pads;Undrilled Pads"),
        ("pp_ar", "200"),
        ("pp_min_hole", "0"),
        ("pp_max_hole", "3175"),
        ("pp_spacing", tear_copper),
        ("pp_hole_spacing", tear_hole),
        ("pp_del_old", "No"),
        ("pp_selected", "All"),
        ("pp_work_mode", "Repair"),
    ))


def build_fill_gap_params(gap_size: str) -> str:
    """构造快速填充网络间隙（valor_dfm_clean_holes）的外层双括号参数串。"""
    return format_dfm_params((
        ("pp_layer", ".affected"),
        ("pp_size", gap_size),
        ("pp_overlap", "20"),
        ("pp_mode", "Width"),
        ("pp_hi", "Cover holes"),
        ("pp_cover_f", "Lines"),
    ))


def build_chamfer_params(chamfer_radius: str) -> str:
    """构造倒角（smooth_joints）的外层双括号参数串。"""
    return format_dfm_params((
        ("pp_layer", ".affected"),
        ("pp_selected", "All"),
        ("pp_fix", "Fix angles ; Fix bottlenecks"),
        ("pp_max_angle", "179"),
        ("pp_min_spacing", "70"),
        ("pp_drill_spacing", "70"),
        ("pp_rout_spacing", "70"),
        ("pp_optimal_radius", chamfer_radius),
    ))


def dfm_parameters(action: str, request: CopperRequest) -> Tuple[str, str]:
    if action == "teardrop":
        copper, _ = parse_positive_number(
            request.teardrop_copper, DEFAULT_TEARDROP_COPPER, "泪滴到铜间距", max_value=TEARDROP_SPACING_MAX,
        )
        hole, _ = parse_positive_number(
            request.teardrop_hole, DEFAULT_TEARDROP_HOLE, "泪滴到孔间距", max_value=TEARDROP_HOLE_SPACING_MAX,
        )
        return TEARDROP_CHECKLIST, build_teardrop_params(copper, hole)
    if action == "fill_gap":
        gap, _ = parse_positive_number(
            request.gap_size, DEFAULT_GAP_SIZE, "间隙阈值", max_value=FILL_GAP_SIZE_MAX,
        )
        return FILL_GAP_CHECKLIST, build_fill_gap_params(gap)
    if action == "chamfer":
        radius, _ = parse_positive_number(
            request.chamfer_radius, DEFAULT_CHAMFER_RADIUS, "倒角半径", max_value=CHAMFER_RADIUS_MAX,
        )
        return CHAMFER_CHECKLIST, build_chamfer_params(radius)
    raise ValueError(f"不支持的 DFM 操作：{action}")


def run_dfm_action(
    client: GenesisClient,
    job: str,
    step: str,
    action: str,
    layers: Sequence[str],
    request: CopperRequest,
    notes: List[str],
    errors: List[str],
) -> Tuple[str, bool, str]:
    """执行铜皮 DFM 检查表（teardrop / fill_gap / chamfer），返回 (raw_echo, attempted, failure)。"""
    try:
        checklist, params = dfm_parameters(action, request)
    except ValueError as exc:
        return "", False, f"参数设置错误：{exc}"

    target_layers = normalize_layers(layers)
    if not target_layers:
        return "", False, "请至少指定一个目标信号层。"

    return run_profile_checklist(client, job, step, action, target_layers, checklist, params, notes, errors)


def run_profile_checklist(
    client: GenesisClient,
    job: str,
    step: str,
    action: str,
    target_layers: Sequence[str],
    checklist: str,
    params: str,
    notes: List[str],
    errors: List[str],
    *,
    output_layer: str = "",
) -> Tuple[str, bool, str]:
    """返回本次检查表的回显、是否已尝试运行及失败原因，备份清理只认本次尝试。"""
    if action == "linear_separate" and (not output_layer or len(target_layers) != 1):
        return "", False, "线性铜皮分离须逐层执行并指定输出层。"
    plus_layers = tuple(name + "+++" for name in target_layers)
    label = "DFM 备份层" if output_layer else "DFM 临时层"
    reserved = (output_layer, *plus_layers) if output_layer else plus_layers
    opened = False
    attempted = False
    raw_echo = ""
    failure = ""

    def finish() -> None:
        if opened:
            cleanup_command(client, errors, "关闭检查表", "chklist_close", mode="hide", chklist=checklist)
        if attempted:
            cleanup_layers(client, job, plus_layers, notes, errors, label=label, step=step)

    try:
        with ExitStack() as stack:
            # 逆序收尾。加泪滴/填缝先恢复编辑器，再关表清理；线性分离在单层隔离内关表清理。
            if not output_layer:
                matrix = require_copper_targets(client, job, action, target_layers)
                ensure_layers_absent(client, job, plus_layers, label, matrix=matrix)
                stack.callback(finish)
            stack.enter_context(client.isolated_layer_scope(
                target_layers, work_layer=target_layers[0] if output_layer else None,
                clear_selection=bool(output_layer), restore_state=True, strict_snapshot=True, errors=errors,
            ))
            if output_layer:
                stack.callback(finish)
            client.checked_com("clear_layers")
            client.checked_com("chklist_single", show="no", action=checklist)
            opened = True
            client.checked_com("chklist_cupd", params=params, mode="regular", nact="1", chklist=checklist)
            # 配置检查表期间若并发出现同名临时层，必须立即拦截，避免误删非本次生成的图层。
            matrix = require_copper_targets(client, job, action, target_layers)
            ensure_layers_absent(client, job, reserved, "输出层或备份层" if output_layer else label, matrix=matrix)
            verify_write_scope(client, job, step, target_layers)
            attempted = True
            status, answer = client.com("chklist_run", area="profile", nact="1", chklist=checklist)
            raw_echo = clip_text(answer)
            if status != "0":
                if output_layer:
                    detail = raw_echo or "检查表执行未返回成功状态。"
                    failure = f"线性铜皮分离失败（{target_layers[0]}，状态码 {status}）：{detail}"
                else:
                    failure = f"DFM 检查表 {checklist} 执行失败（状态码 {status}）：{raw_echo or '回显为空'}"
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        logger.warning("DFM 检查表 %s (%s/%s) 执行异常：%s", checklist, job, step, exc)
        failure = str(exc)

    return raw_echo, attempted, failure
