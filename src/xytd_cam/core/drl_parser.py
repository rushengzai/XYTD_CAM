"""离线回读已核实的公制 Excellon 2 格式，所有尺寸和坐标均为整数微米。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

_TOOL = re.compile(r"T[0-9]{2,}")
_DECLARATION = re.compile(r"(T[0-9]{2,})C([0-9]{1,3}\.[0-9]{3})")
_AXIS = r"(-?[0-9]{1,3}\.[0-9]{3})"
_POINT = rf"X{_AXIS}Y{_AXIS}"
_OPERATION = re.compile(rf"{_POINT}(?:G85{_POINT})?")


@dataclass(frozen=True)
class DrlLine:
    number: int
    text: str
    ending: str


@dataclass(frozen=True)
class DrlTool:
    number: str
    diameter_um: int
    line: int


@dataclass(frozen=True)
class DrlOperation:
    line: int
    start: Tuple[int, int]
    end: Optional[Tuple[int, int]] = None


@dataclass(frozen=True)
class DrlSection:
    tool: DrlTool
    line: int
    operations: Tuple[DrlOperation, ...]


@dataclass(frozen=True)
class DrlFile:
    source: str
    lines: Tuple[DrlLine, ...]
    tools: Tuple[DrlTool, ...]
    sections: Tuple[DrlSection, ...]
    unit: str = "mm"


class DrlParseError(ValueError):
    def __init__(self, source: str, line: int, tool: Optional[str], message: str):
        self.source = source
        self.line = line
        self.tool = tool
        self.message = message
        where = f"{source}:{line}" + (f" {tool}" if tool else "")
        super().__init__(f"{where} {message}")


def _um(mm: str) -> int:
    # 语法已限定恰好三位小数，包含 -0.xxx 的负号也需保留。
    return int(mm.replace(".", ""))


def parse_drl(data: bytes, source: str = "<memory>") -> DrlFile:
    """按原始行读取。遇到不支持的格式时在第一处错误中止，不返回部分结果。"""
    stream = BytesIO(data)
    lines: List[DrlLine] = []
    tools: Dict[str, DrlTool] = {}
    sections: List[DrlSection] = []
    active: Optional[str] = None

    def take(expected: str) -> DrlLine:
        raw = stream.readline()
        number = len(lines) + 1
        if not raw:
            raise DrlParseError(source, number, active, f"文件提前结束，缺少 {expected}")
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError as exc:
            raise DrlParseError(source, number, active, "不支持非 ASCII 字符") from exc
        ending = ""
        if text.endswith("\n"):
            ending = "\r\n" if text.endswith("\r\n") else "\n"
            text = text[:-len(ending)]
        if "\r" in text:
            raise DrlParseError(source, number, active, "不支持单独的 CR 换行")
        line = DrlLine(number, text, ending)
        lines.append(line)
        return line

    def expect(*commands: str) -> None:
        for command in commands:
            line = take(command)
            if line.text != command:
                raise DrlParseError(source, line.number, active,
                                    f"缺少 {command} 或格式不支持，实际为 {line.text!r}")

    expect("M48", "METRIC,LZ", "VER,1", "FMAT,2")
    numbers = set()
    while True:
        line = take("刀具声明或 DETECT,ON")
        if line.text == "DETECT,ON":
            if not tools:
                raise DrlParseError(source, line.number, None, "缺少刀具声明")
            break
        declaration = _DECLARATION.fullmatch(line.text)
        if not declaration:
            prefix = _TOOL.match(line.text)
            raise DrlParseError(source, line.number, prefix.group() if prefix else None,
                                f"不支持的刀表行 {line.text!r}，预期刀具声明或 DETECT,ON")
        tool, diameter = declaration.groups()
        # T01 和 T001 不得作为两把不同的刀声明。后续选刀仍须逐字匹配。
        number = tool[1:].lstrip("0")
        diameter_um = _um(diameter)
        if not number or not diameter_um:
            raise DrlParseError(source, line.number, tool, "刀号和刀径必须为正数")
        if number in numbers:
            raise DrlParseError(source, line.number, tool, "重复声明刀号")
        numbers.add(number)
        tools[tool] = DrlTool(tool, diameter_um, line.number)

    expect("ATC,ON", "%", "G93X0Y0")
    operations: List[DrlOperation] = []
    while True:
        line = take("M30" if active else "选刀指令")
        if line.text == "M30" or _TOOL.fullmatch(line.text):
            if active:
                if not operations:
                    raise DrlParseError(source, section_line, active, "空刀段，缺少加工指令")
                sections.append(DrlSection(tools[active], section_line, tuple(operations)))
                operations.clear()
            if line.text == "M30":
                if not sections:
                    raise DrlParseError(source, line.number, None, "缺少加工刀段")
                break
            active = line.text
            section_line = line.number
            if active not in tools:
                raise DrlParseError(source, line.number, active, "未定义刀号")
            continue

        match = _OPERATION.fullmatch(line.text)
        if not match:
            raise DrlParseError(source, line.number, active, f"不支持的加工指令 {line.text!r}")
        if not active:
            raise DrlParseError(source, line.number, None, "加工前缺少选刀指令")
        x, y, end_x, end_y = match.groups()
        start = _um(x), _um(y)
        end = (_um(end_x), _um(end_y)) if end_x is not None else None
        if start == end:
            raise DrlParseError(source, line.number, active, "G85 槽孔起终点重合")
        operations.append(DrlOperation(line.number, start, end))

    if stream.read(1):
        raise DrlParseError(source, line.number + 1, active, "M30 后有多余内容")
    return DrlFile(source, tuple(lines), tuple(tools.values()), tuple(sections))


def read_drl(path: Union[str, Path]) -> DrlFile:
    """以二进制方式读文件，避免系统换行转换改变原始记录。"""
    path = Path(path)
    return parse_drl(path.read_bytes(), str(path))
