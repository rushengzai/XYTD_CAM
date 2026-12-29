"""核实独立机台适用范围、矩阵归属及所选 Step 可排除的钻层。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Callable, Sequence

from .drl_machine import MACHINE
from .drl_registration import _lines

if TYPE_CHECKING:
    from xytd_cam.ui.contracts import LayerMeta

DUAL_UNIT_MACHINES = ("lt_excellon", MACHINE)
_AUXILIARY_DRILL = re.compile(r"fr4(?:-[tb]|(?:-[1-9][0-9]*)+)?-f01|f02-jg")
_EMI_DRILLS = {"ym-1.drl", "ym-2.drl"}
_FR4_DRAWING = re.compile(r"(2[sp][0-9][a-z0-9_+-]*)-fr4-[1-9][0-9]*-[1-9][0-9]*-"
                          r"[1-9][0-9]*x[1-9][0-9]*x--[1-9][0-9]*pcs\.dxf")


def check_xytd_scope(job: str, step: str, layers: Sequence[str], angle: int, mirror: bool,
                     sx: float, sy: float) -> None:
    """在线请求与留存复核共用的常规双面板边界。"""
    if (not re.fullmatch(r"2[sSpP][0-9][A-Za-z0-9_+-]*", job) or step != "pnl"
            or tuple(layers) != ("f01",)):
        raise ValueError(f"{MACHINE} 仅支持常规 2S、2P 工单的 pnl/f01 单层主钻。")
    if type(angle) is not int or angle != 0 or mirror is not False:
        raise ValueError(f"{MACHINE} 仅支持 0°、无镜像注册。")
    if not all(type(scale) in (float, int) and 0.9 <= scale <= 1.1 and float(f"{scale:.5f}") == scale
               for scale in (sx, sy)):
        raise ValueError(f"{MACHINE} 涨缩系数须在 0.9 到 1.1 之间，最多五位小数。")


def _paired_drills(layers: Sequence[LayerMeta], drills: tuple[str, ...], job: str) -> set[str]:
    """仅识别本次可共存的整组未选辅钻，不改变用户选层、空层或清孔判据。"""
    rows = {row.name.casefold(): row for row in layers}
    if len(rows) != len(layers):
        raise ValueError(f"{MACHINE} 矩阵层名重复，无法确认辅助钻层。")
    extra = {n.casefold() for n in drills} - {"f01"}
    plain = "fr4" in rows and "fr4.dxf" in rows
    if not rows.keys() & (_EMI_DRILLS | {"fr4-drl"}) and "fr4" not in extra and not plain:
        return set()

    def role(name: str, context: str, kind: str) -> bool:
        row = rows.get(name)
        return row is not None and (row.context, row.layer_type, row.side) == (context, kind, "none")

    if not extra or not all(role(n, "board", "drill") for n in (*extra, "f01")):
        raise ValueError(f"{MACHINE} 辅助钻层的 BOARD 钻孔归属或面别不符。")
    if extra == _EMI_DRILLS and "fr4-drl" not in rows and not plain:
        if all(role(name, "misc", "drill") for name in ("ym-1", "ym-2")):
            return extra
    if extra in ({"fr4-drl"}, {"fr4"}) and not rows.keys() & _EMI_DRILLS:
        drawings = [n for n in rows if "fr4" in n and n.endswith(".dxf")]
        if len(drawings) == 1 and role(drawings[0], "misc", "signal"):
            if extra == {"fr4-drl"}:
                source = _FR4_DRAWING.fullmatch(drawings[0])
                if (source and source[1] in (job.casefold(), job.casefold().removesuffix("-s"))
                        and role("fr4-b", "misc", "signal")):
                    return extra
            elif ("fr4-drl" not in rows and drawings[0] == "fr4.dxf"
                  and all(role(n, "misc", "signal") for n in ("fr41-b", "fr42-b"))):
                return extra
    raise ValueError(f"{MACHINE} BOARD 辅钻不符合已核验的补强或电磁膜钻层与原资料层组合。")


def _check_drill_spans(layers: Sequence[LayerMeta], paired: set[str], info: dict, sides: list[str]) -> None:
    """辅钻不能凭名称与主钻共存。将同次完整 ROW 回显与刚读的投影逐行对齐。"""
    fields = ("row", "name", "context", "layer_type", "side", "drl_start", "drl_end")
    columns = [info.get("gROW" + key) for key in fields] if isinstance(info, dict) else []
    if (not columns or not all(isinstance(col, list) and col and len(col) == len(columns[0])
                               and all(isinstance(value, str) for value in col) for col in columns)):
        raise ValueError(f"{MACHINE} 完整矩阵缺列、列长不符或格式异常，无法核实钻孔起止层。")
    projection = []
    spans = {}
    for index, row in enumerate(zip(*columns, strict=True), 1):
        number, name, context, kind, side, start, end = (v.strip() for v in row)
        if number != str(index) or (not name and any((context, kind, side, start, end))):
            raise ValueError(f"{MACHINE} 完整矩阵第 {index} 行错位或空行有属性，无法核实钻孔起止层。")
        if name:  # 与 list_layers 一致，仅跳过真实空行。
            projection.append((name, context.lower(), kind.lower(), side.lower()))
            spans[name.casefold()] = (start, end)
    if projection != [(r.name, r.context, r.layer_type, r.side) for r in layers]:
        raise ValueError(f"{MACHINE} 完整矩阵与本次图层归属、类型、面别或顺序不符，请刷新。")
    start, end = spans["f01"]
    board = {r.name for r in layers if r.context == "board" and r.layer_type != "drill"}
    if not start or not end or start == end or not {start, end} <= board:
        raise ValueError(f"{MACHINE} 主钻 f01 起止层缺失、相同或不属于当前板层。")
    order = {row.name: i for i, row in enumerate(layers)}
    copper = [order[row.name] for row in layers
              if row.context == "board" and row.layer_type in ("signal", "mixed")]
    top, bottom = copper[sides.index("top")], copper[sides.index("bottom")]
    if not (order[start] <= top < bottom <= order[end] or order[start] >= top > bottom >= order[end]):
        raise ValueError(f"{MACHINE} 主钻 f01 起止层必须从顶面到底面覆盖双面铜层。")
    if any(spans[name] != (start, end) for name in paired):
        raise ValueError(f"{MACHINE} 辅钻起止层与主钻 f01 不一致，不能确认相同跨层。")


def check_xytd_matrix(layers: Sequence[LayerMeta], *, job: str = "",
                      empty: Callable[[str], bool] | None = None,
                      read_matrix: Callable[[], dict] | None = None) -> None:
    """手选与快捷选择均以本次矩阵为准。MISC 资料层不得算入板钻或铜层。"""
    # 允许已识别的补强及专项层共存。请求边界仍仅为 f01，不自动排除或加工其它层。
    drills = board_drill_names(layers)
    paired = _paired_drills(layers, drills, job)

    def auxiliary(name: str) -> bool:
        if name.casefold() in paired or _AUXILIARY_DRILL.fullmatch(name.casefold()):
            return True
        # FRL 的层名不能证明用途。同步前与展平前均须实读本步，缺证即停。
        return bool(empty and re.fullmatch(r"fr4-[1-9][0-9]*-frl", name.casefold()) and empty(name))

    if tuple(name for name in drills if not auxiliary(name)) != ("f01",):
        raise ValueError(f"{MACHINE} 仅支持 BOARD 主钻 f01，请核对板层、其它钻层和钻孔跨层。")
    sides = []
    for row in layers:
        if row.context == "misc":
            continue
        if row.context != "board" or not row.layer_type:
            raise ValueError(f"{MACHINE} 无法确认 {row.name} 的板层归属或类型。")
        if row.layer_type in ("signal", "mixed", "power_ground"):
            # 已有工单的 gtl / gbl 可用标准层名确认板面，回显给出相反面时不能覆盖。
            expected = {"gtl": "top", "gbl": "bottom"}.get(row.name.casefold())
            side = expected if row.side in ("", "none") else row.side
            if row.layer_type == "power_ground" or (expected and side != expected):
                raise ValueError(f"{MACHINE} 不支持电源地层或板面标识冲突，请核对 {row.name}。")
            sides.append(side)
    if len(sides) != 2 or set(sides) != {"top", "bottom"}:
        raise ValueError(f"{MACHINE} 需确认双面板顶、底铜层各一层，无法识别或多层板已拦截。")
    if paired:
        if read_matrix is None:
            raise ValueError(f"{MACHINE} 缺少完整矩阵，无法核实辅钻起止层。")
        _check_drill_spans(layers, paired, read_matrix(), sides)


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
