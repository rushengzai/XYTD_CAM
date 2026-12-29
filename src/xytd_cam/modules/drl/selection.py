"""钻层选择、源图元解析与比对、交付前检查。"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path, PureWindowsPath
from typing import Callable, Dict, Iterator, List, Optional, Sequence, TYPE_CHECKING, Tuple

from xytd_cam.core.export_sorter import resolve_version_root, sorted_drl_path
from xytd_cam.core.gateway_client import GENESIS_ROOTS, configured_genesis_dir

from .basics import DrlFile, DrlOperation
from .compare import DrlIssue, DrlLocation, SourceHole, duplicate_warnings, expand_panel
from .delivery import DrillArchive
from .drl_machine import MACHINE
from .registration import _lines


# 核实独立机台适用范围、矩阵归属及所选 Step 可排除的钻层。
if TYPE_CHECKING:
    from xytd_cam.contracts import LayerMeta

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


# 只读 Genesis 归档格式的单层 tools / features。坐标用 inch，刀具与符号尺寸用 mil。
#
# 不适用于 Genesis info 回显。图元缺失可靠关联时保留符号几何与疑点，不猜测刀径。
_Point = Tuple[Decimal, Decimal]
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")
_SIZE = r"([0-9]+(?:\.[0-9]+)?)"
_ROUND = re.compile("r" + _SIZE)
_OVAL = re.compile("oval" + _SIZE + "x" + _SIZE)
# r / oval 尺寸以 0.001 mil 显示，半个末位仅用于核对刀表显示舍入。
_SYMBOL_HALF_STEP = Decimal("0.0005")
_TOOL_KEYS = {"NUM", "SHAPE", "TYPE", "TYPE2", "MIN_TOL", "MAX_TOL", "BIT", "FREEZE",
              "FINISH_SIZE", "DRILL_SIZE", "ORIG_SIZE", "SLOT_LENGTH"}


@dataclass(frozen=True)
class DrillTool:
    number: int
    line: int
    fields: Dict[str, str]
    drill_size: Decimal
    finish_size: Decimal


@dataclass(frozen=True)
class DrillFeature:
    line: int
    start: _Point
    end: Optional[_Point]
    tool_number: int
    diameter: Optional[Decimal]
    last: bool
    text: Optional[str] = None
    symbol_size: Optional[Decimal] = None
    issue: str = ""
    symbol: str = ""
    attributes: Dict[str, Optional[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class DrillLayer:
    tools: Dict[int, DrillTool]
    features: Tuple[DrillFeature, ...]
    coordinate_unit: str = "inch"
    size_unit: str = "mil"


def _rows(data: str, source: str) -> Iterator[Tuple[int, str]]:
    for line, raw in enumerate(data.splitlines(), 1):
        row = raw.strip()
        if not row or row.startswith("#"):
            continue
        if row.startswith("UNITS="):
            if row != "UNITS=INCH":
                raise ValueError(f"{source}:{line} 不支持的单位声明 {row!r}")
            continue
        yield line, row


def _decimal(value: str, where: str) -> Decimal:
    if not _NUMBER.fullmatch(value):
        raise ValueError(f"{where} 数值无效 {value!r}")
    return Decimal(value)


def _index(value: str, where: str) -> int:
    if not re.fullmatch("[0-9]+", value):
        raise ValueError(f"{where} 编号无效 {value!r}")
    return int(value)


def _parse_tools(data: str) -> Dict[int, DrillTool]:
    result: Dict[int, DrillTool] = {}
    rows = _rows(data, "tools")
    for line, row in rows:
        if row.startswith(("SLOTS=", "THICKNESS=", "USER_PARAMS=")):
            continue
        if row != "TOOLS {":
            raise ValueError(f"tools:{line} 不支持的刀表行 {row!r}")
        fields: Dict[str, str] = {}
        for n, item in rows:
            if item == "}":
                break
            key, sep, value = item.partition("=")
            if not sep or key not in _TOOL_KEYS or key in fields:
                raise ValueError(f"tools:{n} 未知或重复刀具字段 {item!r}")
            fields[key] = value
            if key in {"MIN_TOL", "MAX_TOL", "ORIG_SIZE", "SLOT_LENGTH"}:
                _decimal(value, f"tools:{n} {key}")
        else:
            raise ValueError(f"tools:{line} 刀具记录未闭合")
        missing = {"NUM", "SHAPE", "FINISH_SIZE", "DRILL_SIZE"} - fields.keys()
        if missing:
            raise ValueError(f"tools:{line} 缺少字段 {', '.join(sorted(missing))}")
        number = _index(fields["NUM"], f"tools:{line} NUM")
        if number in result or not number:
            raise ValueError(f"tools:{line} 刀号重复或无效 {number}")
        if fields["SHAPE"] not in {"HOLE", "SLOT"}:
            raise ValueError(f"tools:{line} 不支持的刀具形状 {fields['SHAPE']!r}")
        result[number] = DrillTool(number, line, fields,
                                   _decimal(fields["DRILL_SIZE"], f"tools:{line} DRILL_SIZE"),
                                   _decimal(fields["FINISH_SIZE"], f"tools:{line} FINISH_SIZE"))
    return result


def _attributes(suffix: str, names: Dict[int, str], strings: Dict[int, str],
                where: str) -> Dict[str, Optional[str]]:
    result: Dict[str, Optional[str]] = {}
    if suffix:
        for item in suffix.split(","):
            key, sep, value = item.partition("=")
            name = names.get(_index(key, where))
            if not name or name in result:
                raise ValueError(f"{where} 未定义或重复的属性 {key!r}")
            if name == ".bit":
                index = _index(value, where)
                if index not in strings:
                    raise ValueError(f"{where} 未定义的 .bit 文本 {index}")
                value = strings[index]
            result[name] = value if sep else None
    if result.get(".drill_first_last", "0") not in {"0", "1", "2", "first", "last"}:
        raise ValueError(f"{where} 无法识别 .drill_first_last")
    return result


def _geometry(symbol: str, start: _Point, end: Optional[_Point], orientation: str,
              where: str) -> Tuple[_Point, Optional[_Point], Decimal]:
    circle = _ROUND.fullmatch(symbol)
    if circle and Decimal(circle[1]) > 0:
        if orientation not in {"0", "1", "2", "3", "4", "5", "6", "7"}:
            raise ValueError(f"{where} 不支持的圆孔方向 {orientation!r}")
        if start == end:
            raise ValueError(f"{where} 槽孔起终点重合")
        return start, end, Decimal(circle[1])

    # 仅核对过未旋转的 oval 焊盘。由外形还原中心线，端点次序不代表加工方向。
    oval = _OVAL.fullmatch(symbol)
    if not oval or end is not None or orientation != "0":
        raise ValueError(f"{where} 不支持的符号或方向 {symbol!r} {orientation!r}")
    width, height = Decimal(oval[1]), Decimal(oval[2])
    size = min(width, height)
    if size <= 0 or width == height:
        raise ValueError(f"{where} 槽孔外形无效 {symbol!r}")
    dx, dy = (width - size) / 2000, (height - size) / 2000
    x, y = start
    return (x - dx, y - dy), (x + dx, y + dy), size


def _candidate_note(tools: Dict[int, DrillTool], shape: str, size: Decimal) -> str:
    candidates = []
    for tool in tools.values():
        if (tool.fields["SHAPE"] != shape or tool.drill_size <= 0
                or abs(tool.drill_size - size) > _SYMBOL_HALF_STEP):
            continue
        if len(candidates) == 3:
            candidates.append("…")
            break
        candidates.append(f"NUM={tool.number} DRILL_SIZE={tool.drill_size} mil")
    if not candidates:
        return "未找到同形同径候选"
    return "同形同径候选 " + "、".join(candidates) + "，仅供核查，不据此配刀"


def _diameter(tools: Dict[int, DrillTool], number: int, size: Decimal,
              is_slot: bool) -> Tuple[Optional[Decimal], str]:
    shape = "SLOT" if is_slot else "HOLE"
    tool = tools.get(number)
    if not tool:
        reason = "图元刀号为 0，无法确认关联刀具" if not number else "图元刀号在刀表中不存在"
        return None, f"{reason}。{_candidate_note(tools, shape, size)}"
    if tool.fields["SHAPE"] != shape:
        return None, "图元与刀表形状冲突"
    if tool.drill_size <= 0:
        return None, "实际钻刀径无效"
    if tool.finish_size > 0 and tool.finish_size != tool.drill_size:
        return None, "成品径与实际钻刀径不同，优先级待核验"
    if abs(size - tool.drill_size) > _SYMBOL_HALF_STEP:
        return None, "符号与实际钻刀径冲突"
    return tool.drill_size, ""


def parse_layer(tools: str, features: str) -> DrillLayer:
    """解析同一层的原始文本，保留刀号、属性与图元顺序。空层可由子 Step 提供图元。"""
    table = _parse_tools(tools)
    symbols: Dict[int, str] = {}
    names: Dict[int, str] = {}
    strings: Dict[int, str] = {}
    dictionaries = {"$": symbols, "@": names, "&": strings}
    records: List[DrillFeature] = []
    for line, row in _rows(features, "features"):
        where = f"features:{line}"
        if row[0] in dictionaries:
            mapping = dictionaries[row[0]]
            key, _, value = row[1:].partition(" ")
            index = _index(key, where)
            if not value or index in mapping:
                raise ValueError(f"{where} 空值或重复定义 {row!r}")
            mapping[index] = value
            continue

        body, _, suffix = row.partition(";")
        parts = body.split()
        if not parts or parts[0] not in {"P", "L", "T"}:
            raise ValueError(f"{where} 不支持的图元 {row!r}")
        kind = parts[0]
        if ((kind == "P" and len(parts) != 7) or (kind == "L" and len(parts) != 8)
                or (kind == "T" and len(parts) < 11)):
            raise ValueError(f"{where} 图元字段不完整或不支持")
        sym_pos = 5 if kind == "L" else 3
        if parts[sym_pos + 1] != "P":
            raise ValueError(f"{where} 不支持非正极性图元")
        attrs = _attributes(suffix, names, strings, where)
        last = attrs.get(".drill_first_last") in {"2", "last"}
        start = _decimal(parts[1], where), _decimal(parts[2], where)
        if kind == "T":
            # T 行末尾数字不是已知的图元刀号，字形与孔径由文字展开器单独核验。
            records.append(DrillFeature(line, start, None, 0, None, last, text=row, attributes=attrs))
            continue

        symbol = symbols.get(_index(parts[sym_pos], where))
        if not symbol:
            raise ValueError(f"{where} 未定义的图元符号 {parts[sym_pos]!r}")
        number = _index(parts[sym_pos + 2], where)
        end = (_decimal(parts[3], where), _decimal(parts[4], where)) if kind == "L" else None
        orientation = parts[6] if kind == "P" else "0"
        start, end, size = _geometry(symbol, start, end, orientation, where)
        diameter, issue = _diameter(table, number, size, end is not None)
        records.append(DrillFeature(line, start, end, number, diameter, last,
                                    symbol_size=size, issue=issue, symbol=symbol, attributes=attrs))
    return DrillLayer(table, tuple(records))


# 源钻层与成品的离线对照。源 NUM 不等于 NC 刀号，源遍历顺序也不代表优化路径。
@dataclass(frozen=True)
class SourceComparison:
    job: str
    source_count: int
    matched: int
    source_order_equal: bool
    tails: int
    matched_tails: int
    text_count: int
    differences: Tuple[DrlIssue, ...]
    warnings: Tuple[DrlIssue, ...]

    @property
    def geometry_equal(self) -> bool:
        return not self.differences


@dataclass(frozen=True)
class _Cut:
    location: DrlLocation
    diameter_um: int
    op: DrlOperation


def _shape(hole):
    if hole.end is None:
        return (hole.start,)
    return tuple(sorted((hole.start, hole.end)))


def _neighbors(key):
    def points(point):
        x, y = point
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                yield x + dx, y + dy

    diameter, shape = key
    for a in points(shape[0]):
        if len(shape) == 1:
            yield diameter, (a,)
        else:
            for b in points(shape[1]):
                yield diameter, tuple(sorted((a, b)))


def _pair_near(holes, cuts, pairs, used):
    """仅对遗留差异分组。1 μm 仍是差异，不能算作精确匹配或生产公差。"""
    available = defaultdict(deque)
    for c in cuts:
        if c.op.line not in used:
            available[c.diameter_um, _shape(c.op)].append(c)
    if not available:
        return

    # 相邻候选可能重叠。按几何分桶，用增广路径把已占用的候选让给只能匹配它的孔。
    links = {}
    assigned = defaultdict(dict)
    for index, h in enumerate(holes):
        if index in pairs:
            continue
        root = h.diameter_um, _shape(h)
        queue, previous = deque([root]), {root: None}
        while queue:
            key = queue.popleft()
            if key not in links:
                links[key] = [k for k in _neighbors(key) if k in available]
            free = next((k for k in links[key] if available[k]), None)
            if free is not None:
                cut = available[free].popleft()
                used.add(cut.op.line)
                while previous[key] is not None:
                    parent, occupied = previous[key]
                    moved = assigned[occupied][key].pop()
                    assigned[free].setdefault(key, []).append(moved)
                    old_cut = pairs[moved][1]
                    pairs[moved] = "near", cut
                    key, free, cut = parent, occupied, old_cut
                assigned[free].setdefault(root, []).append(index)
                pairs[index] = "near", cut
                break
            for occupied in links[key]:
                for other, indices in assigned[occupied].items():
                    if indices and other not in previous:
                        previous[other] = key, occupied
                        queue.append(other)


def _pair(holes, cuts):
    """优先同刀径同向，再查反向、同位置异径，最后分析微米差异。"""
    used = set()
    pairs = {}
    for mode in ("exact", "reverse", "diameter"):
        if len(pairs) == len(holes) or len(used) == len(cuts):
            break
        buckets = defaultdict(deque)
        for cut in cuts:
            if cut.op.line in used:
                continue
            key = (_shape(cut.op) if mode == "diameter"
                   else (cut.diameter_um, cut.op.start, cut.op.end))
            buckets[key].append(cut)
        for index, h in enumerate(holes):
            if index in pairs:
                continue
            if mode == "reverse":
                if h.end is None:
                    continue
                key = h.diameter_um, h.end, h.start
            elif mode == "exact":
                key = h.diameter_um, h.start, h.end
            else:
                key = _shape(h)
            if buckets.get(key):
                cut = buckets[key].popleft()
                pairs[index] = mode, cut
                used.add(cut.op.line)

    if len(pairs) < len(holes) and len(used) < len(cuts):
        _pair_near(holes, cuts, pairs, used)
    return pairs, used


def _location(layer: str, hole: SourceHole) -> DrlLocation:
    feature = hole.feature
    label = "文字" if feature.text else f"NUM={feature.tool_number}"
    return DrlLocation(f"{hole.step}/{layer}/features", feature.line, label)


def compare_source(drl: DrlFile, path: Path, *, step: str, layer: str,
                   x_scale: Decimal = Decimal(1), y_scale: Decimal = Decimal(1),
                   font: Optional[Path] = None, mirror_x_before_nc: bool = False) -> SourceComparison:
    """以显式指定的导出 Step、源层及涨缩为准，原大和涨缩均从高精度源坐标产生。"""
    with DrillArchive(path) as archive:
        job = archive.job
        holes = expand_panel(archive, step, layer, x_scale, y_scale, font,
                             mirror_x_before_nc=mirror_x_before_nc)
    return compare_holes(drl, job, layer, holes)


def compare_holes(drl: DrlFile, job: str, layer: str, holes: Tuple[SourceHole, ...]) -> SourceComparison:
    """共用同一套精确匹配、方向、尾孔和告警规则，坐标变换须在调用前完成。"""
    if not holes:
        raise ValueError("源钻层展开后没有加工记录")
    cuts = [_Cut(DrlLocation(drl.source, op.line, section.tool.number), section.tool.diameter_um, op)
            for section in drl.sections for op in section.operations]
    source_order_equal = len(holes) == len(cuts) and all(
        (h.diameter_um, h.start, h.end) == (c.diameter_um, c.op.start, c.op.end)
        for h, c in zip(holes, cuts))
    # 末孔独立计重，多个同径刀段不可共用一次末孔命中。
    ends = Counter((s.tool.diameter_um, _shape(s.operations[-1])) for s in drl.sections)
    pairs, used = _pair(holes, cuts)
    differences = []
    warnings = list(duplicate_warnings(drl, actual=True))
    matched = tails = matched_tails = text_count = 0
    text_lines = set()
    for index, h in enumerate(holes):
        mode, cut = pairs.get(index, ("missing", None))
        old = _location(layer, h)
        new = cut.location if cut else None
        if h.feature.issue:
            warnings.append(DrlIssue("source_tool", f"{h.feature.issue}，仅按符号 {h.feature.symbol} 核对几何",
                                     old, new))
        if h.feature.text:
            text_count += 1
            if old not in text_lines:
                text_lines.add(old)
                warnings.append(DrlIssue("text_fit", f"按 canned_57 样本拟合展开，使用临时层 {layer}_", old, None))
        if mode in ("exact", "reverse"):
            matched += 1
            if mode == "reverse":
                warnings.append(DrlIssue("slot_reversed", "G85 方向与源端点顺序相反", old, new))
        elif mode == "diameter":
            detail = f"同位置刀径不同，源 {h.diameter_um} μm，成品 {cut.diameter_um} μm，{drl.lines[cut.op.line - 1].text}"
            differences.append(DrlIssue(mode, detail, old, new))
        elif mode == "near":
            detail = f"逐轴差异在 1 μm 内，源端点 {_shape(h)}，成品 {_shape(cut.op)}，单位 μm"
            differences.append(DrlIssue("rounding_delta", detail, old, new))
        else:
            differences.append(DrlIssue("missing", f"未匹配源图元，刀径 {h.diameter_um}，端点 {_shape(h)}，单位 μm",
                                        old, None))
        if h.feature.last:
            tails += 1
            key = h.diameter_um, _shape(h)
            if ends[key]:
                matched_tails += 1
                ends[key] -= 1
            else:
                warnings.append(DrlIssue("tail", "标记尾孔未精确命中同径刀段末孔", old, new))
    for c in cuts:
        if c.op.line not in used:
            detail = f"未匹配成品记录，刀径 {c.diameter_um} μm，{drl.lines[c.op.line - 1].text}"
            differences.append(DrlIssue("extra", detail, None, c.location))
    return SourceComparison(job, len(holes), matched, source_order_equal, tails, matched_tails,
                            text_count, tuple(differences), tuple(warnings))


# 清重孔前检查 Genesis 钻带机台、已知 LT 布局和交付路径，不执行 Hook。
PROTOTYPE_MACHINE = "xytd_excellon_proto"
_LT_MACHINE = "lt_excellon"
_NCD = Path("sys/hooks/ncd")
_LT_DEPENDENCIES = (
    _NCD / "set_table",
    _NCD / "out_file",
    Path("AutoCAM.LT/ncd_set_table.LT.exe"),
    Path("AutoCAM.LT/ncd_out_file.LT.exe"),
)


def _genesis_root() -> Path:
    """以本次会话为准，不能借用另一套安装的文件补全缺件。"""
    directory = os.getenv("GENESIS_DIR", "").strip()
    if not directory:
        program = Path(os.getenv("GENESIS_EDIR", "").strip())
        if program.is_absolute():
            return program.parent  # GENESIS_EDIR 指向 e105 等程序目录。
        directory = configured_genesis_dir()
    if directory:
        root = Path(directory)
        if not root.is_absolute():
            raise RuntimeError("Genesis 根目录必须为绝对路径")
        return root
    roots = [root for root in GENESIS_ROOTS if (root / "sys").is_dir()]
    if len(roots) != 1:
        raise RuntimeError("无法确定唯一的 Genesis 根目录，请核对 GENESIS_DIR 和安装配置")
    return roots[0]


def read_drill_font() -> bytes:
    """只从当前 Genesis 根目录读取同版钻孔字体，禁止从其他安装补缺。"""
    return (_genesis_root() / "fw/lib/fonts/canned_57").read_bytes()


def _file_issue(path: Path) -> str:
    try:
        if not path.is_file():
            return "未找到文件"
        with path.open("rb") as stream:
            return "" if stream.read(1) else "空文件"
    except OSError as exc:
        return f"无法读取（{exc}）"


def _invalid_component(name: str) -> bool:
    # NTFS 的单个目录项上限为 255 个 UTF-16 代码单元。
    return (not name or name.endswith((".", " ")) or bool(re.search(r'[\x00-\x1f<>:"/\\|?*]', name))
            or PureWindowsPath(name).is_reserved() or len(name.encode("utf-16-le")) > 255 * 2)


def check_drl_dependencies(machine: str, *, deployment: Optional[Path] = None) -> Optional[Dict[str, dict]]:
    """常规机台只读检查已知依赖。显式指定隔离站清单时另核实部署并返回已验证的工单基准。"""
    name = machine.strip()
    if _invalid_component(name) or "," in name or "=" in name:
        raise RuntimeError("钻带机台名无效，请填写机台名称，勿使用路径或命令分隔符。")
    if name.casefold() == PROTOTYPE_MACHINE:
        if deployment is not None and name == PROTOTYPE_MACHINE:
            from .machine_runtime import check_deployment

            return check_deployment(deployment)
        raise RuntimeError(
            f"机台 {PROTOTYPE_MACHINE} 仅供离线原型使用，专用 set_table 和 out_file 接入尚未验证，禁止正式导出。"
        )
    if deployment is not None:
        raise RuntimeError("专用机台部署清单不能用于其他机台。")
    if name.casefold() == _LT_MACHINE and name != _LT_MACHINE:
        raise RuntimeError(f"LT Hook 按机台名精确匹配，请使用 {_LT_MACHINE}。")
    if name.casefold() == MACHINE and name != MACHINE:
        raise RuntimeError(f"独立机台 Hook 按机台名精确匹配，请使用 {MACHINE}。")

    try:
        root = _genesis_root()
    except (OSError, RuntimeError) as exc:
        raise RuntimeError(f"钻带机台 {name} 预检失败：{exc}。") from exc
    if name == MACHINE:
        from .drl_machine_site import check_site

        check_site(root)
        return None
    required = [_NCD / "config/machines" / name]
    if name == _LT_MACHINE:
        required.extend(_LT_DEPENDENCIES)
    issues = []
    for item in required:
        issue = _file_issue(root / item)
        if issue:
            issues.append(f"{item.as_posix()}（{issue}）")
    if issues:
        raise RuntimeError(
            f"钻带机台 {name} 依赖预检失败，按标准布局检查 {root.as_posix()}："
            + "、".join(issues) + "。如使用自定义布局，请核对实际部署路径。"
        )


def _probe_directory(directory: Path) -> None:
    """仅在最近已有的上级目录试写，不能因清重孔失败而留下新目录。"""
    parent = directory
    while not parent.exists():
        if parent.is_symlink() or parent == parent.parent:
            raise RuntimeError(f"钻带输出目录不可用：{directory}")
        parent = parent.parent
    if not parent.is_dir():
        raise RuntimeError(f"钻带输出目录被文件占用：{parent}")
    with tempfile.TemporaryFile(dir=parent, prefix=".xytd_drl_") as probe:
        probe.write(b"0")


def drl_output_paths(target: Path, job: str, filenames: Sequence[str], *,
                     auto_sort: bool, scaled: bool) -> Tuple[Path, ...]:
    """预检与交付共用带料号前缀的目标路径，不受 Genesis 中转策略影响。"""
    root = (resolve_version_root(target, job) if auto_sort else target).absolute()
    return tuple(sorted_drl_path(root, name, scaled=scaled) if auto_sort else root / name
                 for name in filenames)


def check_drl_output(target: Path, job: str, filenames: Sequence[str], *, auto_sort: bool, scaled: bool) -> None:
    """核对本批带料号前缀的钻带目标，不创建正式目录或打开旧成品写入。"""
    parts = target.parts[1:] if target.anchor else target.parts
    if (target.anchor and not target.is_absolute()) or any(_invalid_component(part) for part in parts):
        raise RuntimeError(f"钻带输出目录无效：{target}")
    if not filenames or not job.strip():
        raise RuntimeError(f"钻带输出缺少工单或文件名：{target}")
    folders = set()
    seen = set()
    path = target
    try:
        paths = drl_output_paths(target, job, filenames, auto_sort=auto_sort, scaled=scaled)
        for name, path in zip(filenames, paths):
            if _invalid_component(name) or "," in name or not name.lower().endswith(".drl"):
                raise RuntimeError(f"钻带输出文件名无效：{name!r}")
            if name.casefold() in seen:
                raise RuntimeError(f"钻带输出文件名重复：{name}")
            seen.add(name.casefold())
            folders.add(path.parent)
            try:
                mode = path.lstat().st_mode
            except (FileNotFoundError, NotADirectoryError):
                continue
            if not stat.S_ISREG(mode):
                raise RuntimeError(f"钻带输出文件路径已被占用：{path}")
            if not mode & 0o222 or not os.access(path, os.W_OK):
                raise RuntimeError(f"钻带输出文件只读或不可写：{path}")
        for path in folders:
            _probe_directory(path)
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"钻带输出路径预检失败：{path}（{exc}）") from exc
