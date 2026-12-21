"""Drl hook table."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


Fields = Dict[str, Tuple[str, ...]]
_TO_MM = {"mm": Decimal(1), "μm": Decimal("0.001"), "mil": Decimal("0.0254"), "inch": Decimal("25.4")}


@dataclass
class Report:
    details: List[str] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)


def check_hook_log(report: Report, hook: str, path: Path) -> None:
    """从控制台实录中单独保留错误。外层脚本的退出码可能仍为 0。"""
    # 控制台会混用本机代码页和 CRCRLF，只匹配已见的 ASCII 标记，不输出日志中的路径。
    first = None
    diagnostics = 0
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    for number, line in enumerate(data.split(b"\n"), 1):
        marker = re.match(br"\s*(file/dir causing error|WINDOWS fopen call error|Assertion failed"
                          br"|Status raised|csl_com\s*-\s*[0-9]+\s*-\s*Internal Error)\b", line, re.I)
        if marker:
            diagnostics += 1
            text = f"{hook} 控制台第 {number} 行 {marker[1].decode('ascii')}"
            if first is None:
                first = text
            report.details.append(text)
    if first:
        report.issues.append(f"{first}，共 {diagnostics} 条异常提示，不能用外层退出码判定成功")
    else:
        report.details.append(f"{hook} 控制台未见已知错误标记")


def _scalar(data: Fields, name: str) -> str:
    values = data.get(name, ())
    if len(values) != 1 or not values[0].strip():
        raise ValueError(f"{name} 须有一个非空值")
    return values[0]


def _columns(data: Fields, count: int, required: Sequence[str], optional: Sequence[str]) -> None:
    if not count:
        raise ValueError(f"{required[0]} 缺失或为空")
    for name in (*required, *optional):
        if name in required or name in data:
            if len(data.get(name, ())) != count:
                raise ValueError(f"{name} 缺失或长度不符，应为 {count} 项")


def _integer(value: str, where: str, *, zero: bool = False) -> int:
    if not re.fullmatch(r"[0-9]{1,12}", value) or (not zero and not int(value)):
        raise ValueError(f"{where} 整数值无效")
    return int(value)


def _size(value: str, where: str) -> Decimal:
    if (len(value) > 21 or not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value)
            or Decimal(value) <= 0):
        raise ValueError(f"{where} 刀径须为正十进制数")
    return Decimal(value)


def _candidates(value: Decimal, mm: Decimal, *, rounded: bool) -> set:
    # 只在对照最终三位小数声明时试算舍入。用独立基准核对中间刀表时必须精确。
    result = set()
    for unit, factor in _TO_MM.items():
        actual = value * factor
        if rounded:
            actual = actual.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if actual == mm:
            result.add(unit)
    return result


def _units(report: Report, name: str, matches: Sequence[Tuple[str, set]], basis: str = "独立刀径") -> None:
    common = set(_TO_MM)
    for where, candidates in matches:
        common.intersection_update(candidates)
        if not candidates:
            report.issues.append(f"{where} {name} 与{basis}不符，需核对补偿、单位或对应关系")
    if len(common) != 1:
        report.issues.append(f"{name} 无法确定全表一致的唯一候选单位")
        for where, candidates in matches:
            if candidates:
                report.details.append(f"{where} {name} 候选单位 {'、'.join(sorted(candidates))}")
    report.details.append(f"{name} 全表候选单位 {'、'.join(sorted(common)) or '无'}")


_COLUMN = re.compile(r"""(?:'[^']*'|"[^"]*"|[^ \t'"]+)(?=[ \t]|$)""")


def _table_rows(text: str, count: int):
    """按说明只解释原行号、刀径和引孔标记。保留其余列，不把扩展字段套用为 LT 参数。"""
    seen = set()
    for line, raw in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        where = f"结果第 {line} 行"
        if re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]", raw):
            raise ValueError(f"{where} 含非法控制符")
        columns = []
        pos = 0
        while pos < len(raw):
            if raw[pos] in " \t":
                pos += 1
                continue
            match = _COLUMN.match(raw, pos)
            if not match:
                raise ValueError(f"{where} 引号或分隔不完整")
            token = match.group()
            columns.append(token[1:-1] if token[0] in "'\"" else token)
            pos = match.end()
        if not columns:
            continue
        if len(columns) < 11:
            raise ValueError(f"{where} 结果列不足，无法按已知示例核对")
        index = _integer(columns[0], where)
        if index > count:
            raise ValueError(f"{where} 原行号 {index} 越界")
        size = _size(columns[1], where)
        if columns[2] not in ("y", "n"):
            raise ValueError(f"{where} 引孔标记须为 y 或 n")
        pilot = columns[2] == "y"
        if not pilot:
            if index in seen:
                raise ValueError(f"{where} 原行号 {index} 重复返回主刀")
            seen.add(index)
        yield line, index, size, pilot, columns
    missing = sorted(set(range(1, count + 1)) - seen)
    if missing:
        raise ValueError(f"配刀结果缺少原行号 {missing} 的主刀")


def _check_lt_groups(report: Report, rows: Sequence[Tuple[str, str, Sequence[str]]]) -> None:
    """只比较受控 LT 主刀样例中的两个候选序号，保留 ncSIZE 原文和原行号。"""
    report.details.append("LT 样例第 13、14 列仅作候选序号比较，不能据此确定最终刀号或合并原行")
    by_group: Dict[int, Tuple[Decimal, str]] = {}
    by_size: Dict[Decimal, Tuple[int, str]] = {}
    for where, raw, columns in rows:
        location = f"{where} ncSIZE={raw}"
        if len(columns) < 15:
            # 连续空白按通用规则分隔，无法从剩余字段判断空列位置。
            report.issues.append(f"{location} LT 样例仅 {len(columns)} 列，疑似缺列，"
                                 "无法定位第 13、14 列候选序号")
            continue
        pair = columns[12:14]
        report.details.append(f"{location} 第 13、14 列候选序号 {pair[0]!r}、{pair[1]!r}")
        try:
            first, second = (_integer(value, where) for value in pair)
        except ValueError:
            report.issues.append(f"{location} 第 13、14 列候选序号缺失或不是有效正整数")
            continue
        if first != second:
            report.issues.append(f"{location} 第 13、14 列候选序号不同，需分别核对")
            continue
        size = Decimal(raw)
        other_size, source = by_group.setdefault(first, (size, location))
        if size != other_size:
            report.issues.append(f"候选序号 {first} 同组不同原始刀径，{source}，{location}")
        other_group, source = by_size.setdefault(size, (first, location))
        if first != other_group:
            report.issues.append(f"ncSIZE 同数值不同组，{source} 候选序号 {other_group}，"
                                 f"{location} 候选序号 {first}")


def check_table(data: Fields, result: Optional[str] = None,
                diameters_mm: Optional[Sequence[str]] = None, *, nc_references: bool = False) -> Report:
    """按输入原序提供独立的实际刀径。行号不代表源 NUM，也不代表最终刀号。"""
    machine, layer = _scalar(data, "ncMACHINE"), _scalar(data, "ncLAYER")
    count = len(data.get("ncSIZE", ()))
    _columns(data, count, ("ncSIZE", "ncSHAPE", "ncCOUNT"),
             ("ncTYPE", "ncTOUCH_COPPER", "ncFLAG", "ncPLUS_TOL", "ncMINUS_TOL", "ncDESIGNATOR"))
    report = Report([f"set_table 机台 {machine}，层 {layer}，输入 {count} 行"])
    basis = "NC 刀表" if nc_references else "独立刀径"
    if diameters_mm is not None and len(diameters_mm) != count:
        raise ValueError(f"独立刀径须按输入原序给足 {count} 行，不能按刀径合并")
    references = []
    matches = []
    for i, value in enumerate(data["ncSIZE"]):
        where = f"原行 {i + 1}"
        size = _size(value, f"{where} ncSIZE")
        hits = _integer(data["ncCOUNT"][i], f"{where} ncCOUNT", zero=True)
        shape = data["ncSHAPE"][i]
        if not shape.strip():
            raise ValueError(f"{where} ncSHAPE 为空")
        detail = f"{where} {shape} ncSIZE={value} ncCOUNT={hits}"
        if diameters_mm is not None:
            mm = _size(diameters_mm[i], f"{where} 独立基准")
            references.append(mm)
            matches.append((where, _candidates(size, mm, rounded=False)))
            detail += f" {basis} {mm} mm"
        report.details.append(detail)
    if matches:
        _units(report, "ncSIZE", matches, basis)
    else:
        report.issues.append("未提供逐行独立刀径，不能判断中间单位")
    if result is None:
        report.issues.append("未提供 set_table 结果，无法核对对应行和列")
        return report
    matches = []
    widths = set()
    pilots = []
    lt_rows = []
    for line, index, size, pilot, columns in _table_rows(result, count):
        where = f"结果第 {line} 行 → 原行 {index}"
        widths.add(len(columns))
        report.details.append(f"{where} {'引孔' if pilot else '主刀'} tool_size={columns[1]}，"
                              f"{len(columns)} 列，第 4 列起 {columns[3:]!r}")
        if pilot:
            pilots.append(line)
            continue
        if references:
            matches.append((where, _candidates(size, references[index - 1], rounded=False)))
        if (machine == "lt_excellon" and 13 <= len(columns) <= 15 and columns[3] in ("regular", "nibble")
                and (columns[6], columns[8]) == ("machine", "sep")):
            lt_rows.append((where, data["ncSIZE"][index - 1], columns))
            if columns[3] == "nibble":
                report.issues.append(f"{where} 为 nibble，返回刀径和原孔径须分开核实，尚未验证实际加工路径")
    if len(widths) > 1:
        report.issues.append("配刀结果列数不一致，需核对原始空列和引孔格式")
    report.details.append("通用结果仅解释前三列，列数不能证明 LT 记录完整或工艺参数正确")
    if lt_rows:
        _check_lt_groups(report, lt_rows)
    if pilots:
        report.issues.append(f"结果行 {pilots} 为引孔，未用主刀基准推定引孔刀径或单位")
    if matches:
        _units(report, "主刀 tool_size" if pilots else "tool_size", matches, basis)
    return report
