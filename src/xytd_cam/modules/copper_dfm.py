"""铜皮工具 DFM 组：加泪滴（teardrop）与快速填充网络间隙（fill_gap）。"""

from __future__ import annotations

import logging
from typing import List, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.copper_common import (
    DEFAULT_GAP_SIZE,
    DEFAULT_TEARDROP_COPPER,
    DEFAULT_TEARDROP_HOLE,
    cleanup_command,
    cleanup_layers,
    clip_text,
    ensure_layers_absent,
    parse_positive_number,
)
from xytd_cam.ui.contracts import CopperRequest

logger = logging.getLogger(__name__)

TEARDROP_CHECKLIST = "frontline_dfm_tear_drop"
FILL_GAP_CHECKLIST = "valor_dfm_clean_holes"

# E105 工艺上限（单位 µm）：20 mil / 270 mil / 200 mil
TEARDROP_SPACING_MAX = 508.0
TEARDROP_HOLE_SPACING_MAX = 6858.0
FILL_GAP_SIZE_MAX = 5080.0

__all__ = [
    "FILL_GAP_CHECKLIST",
    "FILL_GAP_SIZE_MAX",
    "TEARDROP_CHECKLIST",
    "TEARDROP_HOLE_SPACING_MAX",
    "TEARDROP_SPACING_MAX",
    "build_fill_gap_params",
    "build_teardrop_params",
    "run_dfm_action",
]


def _format_dfm_params(items: Sequence[Tuple[str, str]]) -> str:
    """按 Genesis chklist_cupd 参数组规范拼装外层双括号参数串（少外层括号会触发 58010）。"""
    return "(" + "".join(f"({key}={value})" for key, value in items) + ")"


def build_teardrop_params(tear_copper: str, tear_hole: str) -> str:
    """构造加泪滴（frontline_dfm_tear_drop）的外层双括号参数串。"""
    return _format_dfm_params((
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
    return _format_dfm_params((
        ("pp_layer", ".affected"),
        ("pp_size", gap_size),
        ("pp_overlap", "20"),
        ("pp_mode", "Width"),
        ("pp_hi", "Cover holes"),
        ("pp_cover_f", "Lines"),
    ))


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
    """执行铜皮 DFM 检查表（teardrop / fill_gap），返回 (raw_echo, attempted, failure)。"""
    try:
        if action == "teardrop":
            checklist = TEARDROP_CHECKLIST
            tear_copper, _ = parse_positive_number(
                request.teardrop_copper,
                DEFAULT_TEARDROP_COPPER,
                "泪滴到铜间距",
                max_value=TEARDROP_SPACING_MAX,
            )
            tear_hole, _ = parse_positive_number(
                request.teardrop_hole,
                DEFAULT_TEARDROP_HOLE,
                "泪滴到孔间距",
                max_value=TEARDROP_HOLE_SPACING_MAX,
            )
            params = build_teardrop_params(tear_copper, tear_hole)
        elif action == "fill_gap":
            checklist = FILL_GAP_CHECKLIST
            gap_size, _ = parse_positive_number(
                request.gap_size,
                DEFAULT_GAP_SIZE,
                "间隙阈值",
                max_value=FILL_GAP_SIZE_MAX,
            )
            params = build_fill_gap_params(gap_size)
        else:
            return "", False, f"参数设置错误：不支持的 DFM 操作：{action}"
    except ValueError as exc:
        return "", False, f"参数设置错误：{exc}"

    target_layers = tuple(dict.fromkeys(name.strip() for name in layers if name and name.strip()))
    if not target_layers:
        return "", False, "请至少指定一个目标信号层。"

    plus_layers = tuple(name + "+++" for name in target_layers)
    opened = False
    attempted = False
    raw_echo = ""
    failure = ""

    try:
        ensure_layers_absent(client, job, plus_layers, "DFM 临时层")
        with client.isolated_layer_scope(
            target_layers,
            clear_selection=False,
            restore_state=True,
            strict_snapshot=True,
            errors=errors,
        ):
            client.checked_com("clear_layers")
            client.checked_com("chklist_single", show="no", action=checklist)
            opened = True
            client.checked_com("chklist_cupd", params=params, mode="regular", nact="1", chklist=checklist)
            # 配置检查表期间若并发出现同名临时层，必须立即拦截，避免误删非本次生成的图层。
            ensure_layers_absent(client, job, plus_layers, "DFM 临时层")
            attempted = True
            status, answer = client.com("chklist_run", area="profile", nact="1", chklist=checklist)
            raw_echo = clip_text(answer)
            if status != "0":
                failure = f"DFM 检查表 {checklist} 执行失败（状态码 {status}）：{raw_echo or '回显为空'}"
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        logger.warning("DFM 检查表 %s (%s/%s) 执行异常：%s", checklist, job, step, exc)
        failure = str(exc)
    finally:
        if opened:
            cleanup_command(client, errors, "关闭检查表", "chklist_close", mode="hide", chklist=checklist)
        if attempted:
            cleanup_layers(client, job, plus_layers, notes, errors, label="DFM 临时层")

    return raw_echo, attempted, failure
