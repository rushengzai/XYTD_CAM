"""只依据矩阵归属和所选 Step 的完整展开回显判断可排除的钻层。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Sequence

from .drl_registration import _lines

if TYPE_CHECKING:
    from xytd_cam.ui.contracts import LayerMeta

_EMPTY_COLUMNS = frozenset((
    "num", "count", "shape", "type", "type2", "min_tol", "max_tol", "finish_size",
    "drill_size", "bit", "slot_len", "user_des",
))
_EMPTY_ROW = re.compile(r"set\s+gTOOL([a-z0-9_]+)\s*=\s*\(\s*\)")


def is_empty_drill_layer(name: str, features: str, tools: str) -> bool:
    """无回显、错层、列缺失或截断不能证明空层。"""
    if not name or not features or not tools:
        return False
    try:
        if any(line.strip() for line in _lines(features, name)):
            return False
    except ValueError:
        return False
    seen = set()
    for line in tools.splitlines():
        if not line.strip():
            continue
        match = _EMPTY_ROW.fullmatch(line.strip())
        if not match or match[1] in seen:
            return False
        seen.add(match[1])
    return seen == _EMPTY_COLUMNS


def board_drill_names(layers: Sequence[LayerMeta]) -> tuple[str, ...]:
    return tuple(row.name for row in layers
                 if row.layer_type.strip().casefold() == "drill" and row.context.strip().casefold() == "board")
