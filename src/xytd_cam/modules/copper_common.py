"""单只处理铜皮/DFM 六入口的公共校验、层筛选与安全辅助。"""

from __future__ import annotations

import logging
import math
import re
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.ui.contracts import COPPER_TOOLS, LayerMeta

logger = logging.getLogger(__name__)

MODE_WHOLE = "whole"
MODE_PARTIAL = "partial"
RAW_TEXT_LIMIT = 400
BAD_COMMAND_CHARS = ",=/\r\n\0"
BAD_SUFFIX_CHARS = "/\\ ,=;\r\n\0"
_DECIMAL_RE = re.compile(r"^\d+(?:\.\d+)?$")

TOOL_DEFS: Dict[str, Dict[str, object]] = {
    "linear_separate": {
        "title": "线性铜皮分离", "kind": "separate", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "surface_separate": {
        "title": "Surface铜皮分离", "kind": "separate", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "copper_to_mesh": {
        "title": "铜皮转网格", "kind": "mesh", "modes": (MODE_WHOLE, MODE_PARTIAL), "pool": "interchange",
    },
    "mesh_to_copper": {
        "title": "网格转铜皮", "kind": "mesh", "modes": (MODE_WHOLE, MODE_PARTIAL), "pool": "interchange",
    },
    "fill_gap": {
        "title": "快速填充网络间隙", "kind": "dfm", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "teardrop": {
        "title": "加泪滴", "kind": "dfm", "modes": (MODE_WHOLE,), "pool": "signal",
    },
}

INTERCHANGE_ACTIONS: Tuple[str, ...] = ("copper_to_mesh", "mesh_to_copper")
SIGNAL_ACTIONS: Tuple[str, ...] = ("linear_separate", "surface_separate", "fill_gap", "teardrop")

DEFAULT_SUFFIX = "_cu"
DEFAULT_GRID_WIDTH = "200"
DEFAULT_GRID_SPACING = "400"
DEFAULT_HOLE_THRESHOLD = "500"
DEFAULT_TEARDROP_COPPER = "100"
DEFAULT_TEARDROP_HOLE = "100"
DEFAULT_GAP_SIZE = "100"

CONTOURIZE = {
    "accuracy": "6.35", "break_to_islands": "yes",
    "clean_hole_size": "76.2", "clean_hole_mode": "x_and_y",
}
COPY_OTHER = {
    "dest": "layer_name", "invert": "no", "dx": "0", "dy": "0", "size": "0",
    "x_anchor": "0", "y_anchor": "0", "rotation": "0", "mirror": "none",
}
MOVE_OTHER = {
    "invert": "no", "dx": "0", "dy": "0", "size": "0",
    "x_anchor": "0", "y_anchor": "0", "rotation": "0", "mirror": "none",
}
REF_FEAT_TOUCH = {
    "use": "filter", "mode": "touch", "pads_as": "shape",
    "f_types": "line;pad;surface;arc;text", "polarity": "positive;negative",
    "include_syms": "", "exclude_syms": "",
}
REF_FEAT_COVER_LINE_ARC = {
    "use": "filter", "mode": "cover", "pads_as": "shape",
    "f_types": "line;arc", "polarity": "positive;negative",
    "include_syms": "", "exclude_syms": "",
}

__all__ = [
    "BAD_COMMAND_CHARS",
    "CONTOURIZE",
    "COPPER_TOOLS",
    "COPY_OTHER",
    "DEFAULT_GAP_SIZE",
    "DEFAULT_GRID_SPACING",
    "DEFAULT_GRID_WIDTH",
    "DEFAULT_HOLE_THRESHOLD",
    "DEFAULT_SUFFIX",
    "DEFAULT_TEARDROP_COPPER",
    "DEFAULT_TEARDROP_HOLE",
    "INTERCHANGE_ACTIONS",
    "MODE_PARTIAL",
    "MODE_WHOLE",
    "MOVE_OTHER",
    "RAW_TEXT_LIMIT",
    "REF_FEAT_COVER_LINE_ARC",
    "REF_FEAT_TOUCH",
    "SIGNAL_ACTIONS",
    "TOOL_DEFS",
    "candidate_layer_names",
    "clean_suffix",
    "cleanup_command",
    "cleanup_layers",
    "clip_text",
    "copper_layer_names",
    "ensure_layers_absent",
    "get_select_count",
    "interchange_layer_names",
    "parse_positive_number",
    "pool_empty_message",
    "pool_label",
    "present_layers",
    "validate_command_tokens",
    "verify_active_context",
]


def clip_text(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= RAW_TEXT_LIMIT else text[:RAW_TEXT_LIMIT] + "…"


def validate_command_tokens(*values: str) -> None:
    if any(ch in part for part in values for ch in BAD_COMMAND_CHARS):
        raise ValueError("工单、Step 或图层名含无效的命令分隔符。")


def clean_suffix(value: str, *, default: str = DEFAULT_SUFFIX, max_len: int = 10) -> str:
    """校验铜皮层后缀：去空白、禁分隔符、限制长度（兼容 valor_dfm_fill_to_outline 上限）。"""
    suffix = (value or "").strip()
    if not suffix:
        return default
    if any(ch in suffix for ch in BAD_SUFFIX_CHARS):
        raise ValueError(f"铜皮层后缀包含非法字符：{suffix}")
    if len(suffix) > max_len:
        raise ValueError(f"铜皮层后缀长度不能超过 {max_len} 个字符：{suffix}")
    return suffix


def parse_positive_number(
    value: str, default: str, label: str, *, max_value: Optional[float] = None,
) -> Tuple[str, float]:
    """严格解析正十进制数值字符串（拒绝 NaN/Inf/科学计数法/越界），返回 (规范文本, 浮点值)。"""
    text = (value or "").strip()
    if not text:
        text = default
    if not _DECIMAL_RE.match(text):
        raise ValueError(f"{label} 必须是正数：{text}")
    number = float(text)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{label} 必须大于 0：{text}")
    if max_value is not None and number > max_value:
        limit_str = str(int(max_value)) if float(max_value).is_integer() else str(max_value)
        raise ValueError(f"{label} 不能超过 {limit_str} µm：{text}")
    return text, number


def copper_layer_names(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    """筛选板内信号/混合层（排除 +++ 与 xytd_ 临时层，保持矩阵原序）。"""
    return tuple(
        layer.name.strip() for layer in layers
        if layer.name.strip()
        and layer.context.strip().lower() == "board"
        and layer.layer_type.strip().lower() in ("signal", "mixed")
        and not layer.name.endswith("+++")
        and not layer.name.lower().startswith("xytd_")
    )


def interchange_layer_names(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    """筛选网格/铜皮互转候选板层（context=board 且排除 drill/rout 及临时层，保持矩阵原序）。"""
    return tuple(
        layer.name.strip() for layer in layers
        if layer.name.strip()
        and layer.context.strip().lower() == "board"
        and layer.layer_type.strip().lower() not in ("drill", "rout")
        and not layer.name.endswith("+++")
        and not layer.name.lower().startswith("xytd_")
    )


def candidate_layer_names(action: str, layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    if action in INTERCHANGE_ACTIONS:
        return interchange_layer_names(layers)
    return copper_layer_names(layers)


def pool_label(action: str) -> str:
    return "板层" if action in INTERCHANGE_ACTIONS else "信号层"


def pool_empty_message(action: str) -> str:
    if action in INTERCHANGE_ACTIONS:
        return "当前料号没有可用的非钻孔/非外形板层，无法执行。"
    return "当前料号没有可用的信号/混合层，无法执行。"


def get_select_count(client: GenesisClient) -> int:
    status, answer = client.com("get_select_count")
    if status != "0":
        raise RuntimeError(f"读取选区数量失败（状态码 {status}）：{clip_text(answer)}")
    digits = "".join(ch for ch in (answer or "") if ch.isdigit())
    return int(digits) if digits else 0


def present_layers(client: GenesisClient, job: str, expected: Sequence[str]) -> List[str]:
    if not expected:
        return []
    keys = {name.strip().casefold() for name in expected if name and name.strip()}
    matrix = client.list_layers(job)
    return [layer.name.strip() for layer in matrix if layer.name.strip().casefold() in keys]


def ensure_layers_absent(client: GenesisClient, job: str, expected: Sequence[str], label: str) -> None:
    occupied = present_layers(client, job, expected)
    if occupied:
        raise ValueError(f"{label}已存在：{'、'.join(occupied)}。请先核对图层归属或调整后缀。")


def cleanup_command(
    client: GenesisClient, errors: List[str], label: str, command: str, **params: object,
) -> bool:
    if client.communication_failed:
        errors.append(f"通信中断，未能{label}")
        return False
    try:
        client.checked_com(command, **params)
        return True
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        message = f"{label}失败：{exc}"
        errors.append(message)
        logger.warning("%s", message)
        return False


def cleanup_layers(
    client: GenesisClient, job: str, expected: Sequence[str],
    notes: List[str], errors: List[str], *, label: str = "临时层",
) -> None:
    if not expected:
        return
    if client.communication_failed:
        errors.append(f"通信中断，未能核实或清理{label}：{'、'.join(expected)}")
        return
    try:
        found = present_layers(client, job, expected)
    except (OSError, RuntimeError, EOFError, ValueError) as exc:
        errors.append(f"读取{label}清单失败：{exc}")
        return
    if not found:
        return
    removed: List[str] = []
    for name in found:
        if cleanup_command(client, errors, f"清理{label} {name}", "delete_layer", layer=name):
            removed.append(name)
    if removed:
        notes.append(f"已清理{label}：{'、'.join(removed)}")


def verify_active_context(
    client: GenesisClient, job: str, step: str, *, check_step: bool = False,
) -> Tuple[str, str]:
    active_job, active_step = client.get_active_context(live=True)
    if active_job.casefold() != job.casefold():
        raise ValueError(f"当前料号为 {active_job}，未处理 {job}。请刷新后重新选层。")
    if check_step and active_step.casefold() != step.casefold():
        raise RuntimeError(f"未确认当前编辑页为 {job}/{step}（当前为 {active_job}/{active_step}），已停止操作。")
    return active_job, active_step
