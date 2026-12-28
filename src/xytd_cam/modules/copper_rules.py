"""铜处理窗口、预览与服务共享的入口定义、参数上限、候选层和分离后缀。"""

from __future__ import annotations

from typing import Dict, Iterator, Sequence, Tuple, TypedDict

from xytd_cam.ui.contracts import COPPER_TOOLS, DEFAULT_SUFFIX, LayerMeta


MODE_WHOLE = "whole"
MODE_PARTIAL = "partial"
BAD_SUFFIX_CHARS = "/\\,=;()'\"\0"

HOLE_THRESHOLD_MAX = 50000.0
GRID_WIDTH_MAX = 10000.0
GRID_SPACING_MAX = 50000.0

# E105 工艺上限（单位 µm）：20 mil / 270 mil / 200 mil / 200 mil
TEARDROP_SPACING_MAX = 508.0
TEARDROP_HOLE_SPACING_MAX = 6858.0
FILL_GAP_SIZE_MAX = 5080.0
CHAMFER_RADIUS_MAX = 5080.0


class _ToolDefinition(TypedDict):
    title: str
    kind: str
    modes: Tuple[str, ...]
    pool: str


TOOL_DEFS: Dict[str, _ToolDefinition] = {
    "linear_separate": {
        "title": "分离线性铜皮", "kind": "separate", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "surface_separate": {
        "title": "分离面铜", "kind": "separate", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "copper_to_mesh": {
        "title": "铜皮转网格", "kind": "mesh", "modes": (MODE_WHOLE, MODE_PARTIAL), "pool": "interchange",
    },
    "mesh_to_copper": {
        "title": "网格转铜皮", "kind": "mesh", "modes": (MODE_WHOLE, MODE_PARTIAL), "pool": "interchange",
    },
    "fill_gap": {
        "title": "填充网络间隙", "kind": "dfm", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "teardrop": {
        "title": "加泪滴", "kind": "dfm", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "chamfer": {
        "title": "倒角", "kind": "dfm", "modes": (MODE_WHOLE,), "pool": "signal",
    },
    "smooth_copper": {
        "title": "铜皮平滑", "kind": "smooth", "modes": (MODE_WHOLE,), "pool": "signal",
    },
}

INTERCHANGE_ACTIONS = tuple(key for key in COPPER_TOOLS if TOOL_DEFS[key]["pool"] == "interchange")
SIGNAL_ACTIONS = tuple(key for key in COPPER_TOOLS if TOOL_DEFS[key]["pool"] == "signal")


def _board_layers(layers: Sequence[LayerMeta]) -> Iterator[Tuple[str, str]]:
    for layer in layers:
        name = layer.name.strip()
        if (name and layer.context.strip().lower() == "board"
                and not name.endswith("+++") and not name.lower().startswith("xytd_")):
            yield name, layer.layer_type.strip().lower()


def copper_layer_names(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    return tuple(name for name, kind in _board_layers(layers) if kind in ("signal", "mixed"))


def interchange_layer_names(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    return tuple(
        layer.name.strip()
        for layer in layers
        if layer.name.strip() and not layer.name.strip().lower().startswith("xytd_")
    )


def candidate_layer_names(action: str, layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    if action in INTERCHANGE_ACTIONS:
        return interchange_layer_names(layers)
    return copper_layer_names(layers) if action in SIGNAL_ACTIONS else ()


def pool_label(action: str) -> str:
    return "图层" if action in INTERCHANGE_ACTIONS else "信号层"


def pool_empty_message(action: str) -> str:
    if action in INTERCHANGE_ACTIONS:
        return "当前料号没有可用的图层，无法执行。"
    return "当前料号没有可用的信号/混合层，无法执行。"


def clean_suffix(value: str, *, default: str = DEFAULT_SUFFIX, max_len: int = 10) -> str:
    """校验铜皮层后缀：去空白、禁分隔符、限制长度（兼容 valor_dfm_fill_to_outline 上限）。"""
    suffix = (value or "").strip()
    if not suffix:
        return default
    if suffix.endswith("+++"):
        raise ValueError("铜皮层后缀不能以 DFM 备份层标记 +++ 结尾。")
    if any(ch.isspace() or ch in BAD_SUFFIX_CHARS for ch in suffix):
        raise ValueError(f"铜皮层后缀包含非法字符：{suffix}")
    if len(suffix) > max_len:
        raise ValueError(f"铜皮层后缀长度不能超过 {max_len} 个字符：{suffix}")
    return suffix


def separation_suffix(value: str, layers: Sequence[str]) -> str:
    suffix = clean_suffix(value)
    if any((layer + suffix).endswith("+++") for layer in layers):
        raise ValueError("输出层名称不能以保留的 +++ 结尾。")
    return suffix
