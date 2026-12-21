"""只读 Genesis 归档格式的单层 tools / features。坐标用 inch，刀具与符号尺寸用 mil。

不适用于 Genesis info 回显。图元缺失可靠关联时保留符号几何与疑点，不猜测刀径。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, Iterator, List, Optional, Tuple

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
