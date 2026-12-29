"""钻带专用 Hook 的离线原型。合成记录不代表 Genesis 的文件格式或返回协议。"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Sequence, Tuple

from xytd_cam.modules.drl.selection import DrillLayer, DrillTool
from xytd_cam.modules.drl.selection import PROTOTYPE_MACHINE


@dataclass(frozen=True)
class Machine:
    """只描述原型能处理的机台选项，不作为可安装的 Genesis 机台文件。"""

    name: str
    hook_units: str
    units: str
    tool_units: str
    format: str
    nf: Tuple[int, int]
    decimal: bool
    modal_coords: bool
    incremental: bool
    break_sr: bool


PROTOTYPE = Machine(PROTOTYPE_MACHINE, hook_units="mm", units="mm", tool_units="mm",
                    format="excellon2", nf=(3, 3), decimal=True, modal_coords=False,
                    incremental=False, break_sr=True)


@dataclass(frozen=True)
class TableRow:
    """显式关联源 NUM 的合成刀表行。NUM、行号与最终 NC 刀号相互独立。"""

    num: int
    shape: str
    size_mm: Decimal
    count: int


@dataclass(frozen=True)
class Assignment:
    index: int
    tool: DrillTool
    size_mm: Decimal
    count: int


def select_machine(machine: Machine) -> None:
    if machine.name != PROTOTYPE_MACHINE:
        raise ValueError(f"离线 Hook 仅接受机台 {PROTOTYPE_MACHINE}，实际为 {machine.name!r}")
    if (machine.hook_units, machine.units, machine.tool_units) != ("mm", "mm", "mm"):
        raise ValueError("机台单位冲突，需明确 Hook、坐标和刀具单位均为 mm")
    if (machine.format != "excellon2" or machine.nf != (3, 3) or machine.decimal is not True
            or machine.modal_coords is not False or machine.incremental is not False or machine.break_sr is not True):
        raise ValueError("机台需使用公制 Excellon 2、3.3 显式小数、绝对双轴坐标并展开 SR")


def set_table(machine: Machine, layer: DrillLayer, rows: Sequence[TableRow]) -> Tuple[Assignment, ...]:
    """核对已展平的图元和实际刀表，按合成输入原序逐行返回，不推算机台工艺参数。"""
    select_machine(machine)
    if (layer.coordinate_unit, layer.size_unit) != ("inch", "mil"):
        raise ValueError("set_table 单位冲突，源坐标须为 inch、源刀径为 mil、合成 Hook 输入为 mm")
    if not layer.tools or not rows:
        raise ValueError("set_table 缺少实际刀表或合成输入行")
    if not layer.features:
        raise ValueError("set_table 展平后没有加工图元")

    counts = Counter()
    for feature in layer.features:
        num = feature.tool_number
        where = f"features:{feature.line} NUM={num}"
        if feature.text is not None:
            raise ValueError(f"{where} 文字未展开并关联刀具")
        if feature.issue:
            raise ValueError(f"{where} {feature.issue}")
        tool = layer.tools.get(num)
        if type(num) is not int or num <= 0 or not tool or tool.number != num:
            raise ValueError(f"{where} 无效刀号或缺少对应刀表项")
        if tool.fields.get("SHAPE") != ("SLOT" if feature.end is not None else "HOLE"):
            raise ValueError(f"{where} 图元与刀表形状冲突")
        if (not tool.drill_size.is_finite() or tool.drill_size <= 0 or feature.diameter != tool.drill_size
                or (tool.finish_size > 0 and tool.finish_size != tool.drill_size)):
            raise ValueError(f"{where} 刀径无效或冲突")
        counts[num] += 1

    result = []
    for index, row in enumerate(rows, 1):
        where = f"set_table 第 {index} 行 NUM={row.num}"
        if type(row.num) is not int or row.num not in counts:
            raise ValueError(f"{where} 刀号重复或无对应图元")
        tool = layer.tools[row.num]
        if row.shape != tool.fields["SHAPE"].lower():
            raise ValueError(f"{where} ncSHAPE 与刀表形状冲突")
        size_mm = tool.drill_size * Decimal("0.0254")
        if not isinstance(row.size_mm, Decimal) or not row.size_mm.is_finite() or row.size_mm != size_mm:
            raise ValueError(f"{where} ncSIZE 与实际 DRILL_SIZE 换算后的刀径不符")
        if type(row.count) is not int or row.count != counts.pop(row.num):
            raise ValueError(f"{where} ncCOUNT 与图元数量不符")
        result.append(Assignment(index, tool, size_mm, row.count))
    if counts:
        raise ValueError(f"set_table 缺少图元对应的刀表行 NUM={next(iter(counts))}")
    return tuple(result)


@dataclass(frozen=True)
class NcTool:
    """显式提供模拟 NC 的刀号、实际刀径、加工数和对应的 set_table 行号。"""

    number: int
    size_mm: Decimal
    hits: int
    indices: Tuple[int, ...]


@dataclass(frozen=True)
class OutputBlocks:
    header: bytes
    changes: Dict[int, bytes]
    eof: bytes


def out_file(machine: Machine, table: Sequence[Assignment], tools: Sequence[NcTool], *,
             stage: int, split: int, units: str, tool_units: str) -> OutputBlocks:
    """只生成已知的公制头、换刀和文件尾。实际路径、收刀及整步 SR 接口待取证。"""
    select_machine(machine)
    if type(stage) is not int or type(split) is not int or (stage, split) != (1, 1):
        raise ValueError("out_file 仅核对 stage=1、split=1")
    if (units, tool_units) != (machine.units, machine.tool_units):
        raise ValueError("out_file 单位冲突，ncUNITS 与 ncTOOL_UNITS 均须为 mm")
    if not table or not tools:
        raise ValueError("out_file 缺少配刀结果或实际 NC 刀表")

    for i, row in enumerate(table, 1):
        if type(row.index) is not int or row.index != i:
            raise ValueError("set_table 原始行号重复、缺失或顺序错误")
        if type(row.count) is not int or row.count <= 0:
            raise ValueError(f"配刀行 {i} 加工数无效")
    remaining = {row.index: row for row in table}
    changes = {}
    declarations = []
    special_count = 0
    for tool in tools:
        number, size = tool.number, tool.size_mm
        if type(number) is not int or number <= 0 or number in changes:
            raise ValueError(f"out_file NC 刀号无效或重复 {number}")
        label = f"T{number:02d}"
        if not isinstance(size, Decimal) or not size.is_finite() or not 0 < size < Decimal("999.9995"):
            raise ValueError(f"{label} 实际刀径超出公制 3.3 范围")
        if not tool.indices:
            raise ValueError(f"{label} 缺少配刀行关联")
        hits = 0
        for index in tool.indices:
            if type(index) is not int or index not in remaining:
                raise ValueError(f"{label} 配刀行 {index} 未定义或重复引用")
            row = remaining.pop(index)
            if size != row.size_mm:
                raise ValueError(f"{label} 与配刀行 {index} NUM={row.tool.number} 的实际刀径冲突")
            hits += row.count
        if type(tool.hits) is not int or tool.hits != hits:
            raise ValueError(f"{label} ncTOOL_HITS 与配刀行加工数不符")
        diameter = size.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if not diameter:
            raise ValueError(f"{label} 刀径按三位小数输出后为零")
        if diameter in (Decimal("0.201"), Decimal("2.010")):
            special_count += 1
        declarations.append(f"{label}C{diameter}")
        changes[number] = (label + "\n").encode("ascii")
    if remaining:
        raise ValueError(f"NC 刀表遗漏配刀行 {next(iter(remaining))}")
    # 仅核对成品中已观察到的配对，不能靠三位小数推算分刀、重排或补刀。
    if special_count and (special_count != 2 or declarations[:2] != ["T01C0.201", "T02C2.010"]):
        raise ValueError("特殊刀不全或编号、顺序无法确认，不能自动补刀或改号")
    header = ["M48", "METRIC,LZ", "VER,1", "FMAT,2", *declarations, "DETECT,ON", "ATC,ON", "%", "G93X0Y0"]
    return OutputBlocks(("\r\n".join(header) + "\r\n").encode("ascii"), changes, b"M30\r\n")
