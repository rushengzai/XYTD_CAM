"""Makedwg groups."""

from __future__ import annotations

import re
from typing import Sequence, Tuple
from xytd_cam.ui.contracts import LayerMeta


_Groups = Tuple[Tuple[str, str, Tuple[LayerMeta, ...]], ...]
_Plan = Tuple[Tuple[LayerMeta, float, float], ...]

MAX_COLS_PER_GROUP_ROW = 4
GAP_MM = 20.0
GROUP_GAP_MM = 40.0

# 贴片图固定四层与两组合并规则：顶层 GW-GTP+GW-GTO 为一组，底层 GW-GBP+GW-GBO 为一组。
SMT_FIXED_LAYERS: Tuple[str, ...] = ("gw-gtp", "gw-gto", "gw-gbp", "gw-gbo")
SMT_MERGE_PAIRS: Tuple[Tuple[str, ...], ...] = (
    ("gw-gtp", "gw-gto"),
    ("gw-gbp", "gw-gbo"),
)
# 贴片图按工艺分两层：丝印（GTO/GBO）与锡膏（GTP/GBP）。
SMT_PROCESS_LAYERS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("silk", "丝印", ("gw-gto", "gw-gbo")),
    ("paste", "锡膏", ("gw-gtp", "gw-gbp")),
)
SMT_PROCESS_KEYS: Tuple[str, ...] = tuple(key for key, _, _ in SMT_PROCESS_LAYERS)
_SMT_PROCESS_BY_NAME = {
    name: key for key, _, members in SMT_PROCESS_LAYERS for name in members
}
_SMT_BOTTOM_LAYERS = frozenset(("gw-gbp", "gw-gbo"))


def filter_smt_layers(layers: Sequence[LayerMeta]) -> Tuple[LayerMeta, ...]:
    """按固定四层顺序筛选贴片图源层（大小写不敏感）。"""
    by_key = {}
    for layer in layers:
        key = layer.name.strip().lower()
        if key not in by_key:
            by_key[key] = layer
    return tuple(by_key[key] for key in SMT_FIXED_LAYERS if key in by_key)


def smt_cell_groups(names: Sequence[str]) -> Tuple[Tuple[str, Tuple[str, ...]], ...]:
    """按贴片图两组合并口径分组，返回 (代表层名, 成员层名元组)。"""
    lowered = {}
    for name in names:
        key = name.strip().lower()
        if key not in lowered:
            lowered[key] = name
    groups = []
    for pair in SMT_MERGE_PAIRS:
        members = tuple(lowered[key] for key in pair if key in lowered)
        if members:
            groups.append((members[0], members))
    used = {name for _, members in groups for name in members}
    for name in names:
        if name not in used:
            groups.append((name, (name,)))
    return tuple(groups)


def is_smt_group_mirrored(members: Sequence[LayerMeta]) -> bool:
    """组内任一层为底层（side=bottom 或属于 GW-GBP/GW-GBO）则整组镜像。"""
    return any(
        member.side.strip().lower() == "bottom" or member.name.strip().lower() in _SMT_BOTTOM_LAYERS
        for member in members
    )


def smt_output_layers(step: str) -> Tuple[str, ...]:
    """贴片图按工艺生成的独立输出层：丝印层与锡膏层。"""
    return tuple(f"{step}-smt-{key}" for key in SMT_PROCESS_KEYS)


def protected_drawing_layers(step: str) -> Tuple[str, ...]:
    """返回单体图与贴片图的全部受保护画布与参考框层名。"""
    return (
        f"{step}-dwg", f"{step}-dwg-frame",
        f"{step}-smt", f"{step}-smt-frame",
        *smt_output_layers(step),
    )


def smt_process_key(name: str) -> str:
    """返回固定源层所属的贴片图工艺层键（silk/paste）。"""
    key = _SMT_PROCESS_BY_NAME.get(name.strip().lower())
    if key is None:
        raise ValueError(f"非贴片图固定源层，无法归属丝印/锡膏工艺层：{name}")
    return key


def smt_process_members(members) -> Tuple[Tuple[str, Tuple[LayerMeta, ...]], ...]:
    """按丝印/锡膏工艺拆分单元内成员，保持工艺顺序。"""
    buckets = {key: [] for key in SMT_PROCESS_KEYS}
    for member in members:
        buckets[smt_process_key(member.name)].append(member)
    return tuple((key, tuple(buckets[key])) for key in SMT_PROCESS_KEYS)


def smt_group_title(members: Sequence[LayerMeta]) -> str:
    return "底层贴片" if is_smt_group_mirrored(members) else "顶层贴片"


def smt_group_label(members: Sequence[str]) -> str:
    return " + ".join(members)

MAKEDWG_LAYER_GROUPS: Tuple[Tuple[str, str], ...] = (
    ("signal", "线路层"),
    ("solder_mask_cover", "阻焊（覆盖膜）"),
    ("solder_mask_ink", "阻焊油墨"),
    ("green_oil", "绿油"),
    ("silk_screen", "丝印"),
    ("solder_paste", "锡膏"),
    ("emi", "电磁膜"),
    ("drill", "钻孔"),
    ("rout", "外形 / 成型"),
    ("other", "其他 / 辅料"),
)


def _classify(group_index: int, rank: Tuple[int, int]) -> Tuple[int, str, str, Tuple[int, int]]:
    group_id, group_title = MAKEDWG_LAYER_GROUPS[group_index]
    return group_index, group_id, group_title, rank


_LAYER_ALIASES = {
    name: _classify(group, rank)
    for aliases, group, rank in (
        ('ct', 1, (0, 0)),
        ('cb', 1, (2, 0)),
        ('ly1 ly-1 ly_1', 3, (0, 1)),
        ('ly2 ly-2 ly_2', 3, (2, 2)),
        ('ym-1 ym1 ym_1', 6, (0, 1)),
        ('ym-2 ym2 ym_2', 6, (2, 2)),
        ('gtl t top l1 g1 comp component', 0, (0, 0)),
        ('gbl b bot bottom sold solder', 0, (2, 0)),
        ('gts tsm sm-t sm_t mask-t mask_t solder_mask_top', 2, (0, 0)),
        ('gbs bsm sm-b sm_b mask-b mask_b solder_mask_bottom', 2, (2, 0)),
        ('gto to sst ss-t ss_t silk-t silk_t gw-gto', 4, (0, 0)),
        ('gbo bo ssb ss-b ss_b silk-b silk_b gw-gbo', 4, (2, 0)),
        ('gtp tp spt sp-t sp_t paste-t paste_t gw-gtp', 5, (0, 0)),
        ('gbp bp spb sp-b sp_b paste-b paste_b gw-gbp', 5, (2, 0)),
        ('drl drill pth npth slot via', 7, (1, 0)),
        ('gko', 8, (1, 0)),
        ('mk', 8, (1, 1)),
        ('ko outline rout profile mill vcut', 8, (1, 2)),
    )
    for name in aliases.split()
}


def classify_makedwg_layer(layer: LayerMeta) -> Tuple[int, str, str, Tuple[int, int]]:
    name = layer.name.strip().lower()
    if name in _LAYER_ALIASES:
        return _LAYER_ALIASES[name]
    for pattern, group, offset, minimum, maximum in (
        (r"[lg](\d+)", 0, 0, 2, None),
        (r"(?:in|inner|mid|sig)[-_]?(\d+)", 0, 0, 0, None),
        (r"(\d+)", 0, 0, 2, 99),
        (r"(?:vcc|gnd|pwr|plane)[-_]?(\d*)", 0, 10000, 0, None),
        (r"(?:f|(?:drl|drill)[-_]?)(\d+)", 7, 0, 0, None),
        (r"gm(\d+)", 8, 10, 0, None),
    ):
        match = re.fullmatch(pattern, name)
        if match:
            number = int(match[1] or 0)
            if minimum <= number and (maximum is None or number <= maximum):
                return _classify(group, (1, offset + number))
    # 未命中明确常规工艺命名，一律归入第 10 组「其他 / 辅料」，保持原 Matrix 相对顺序
    return _classify(9, (1, 0))
