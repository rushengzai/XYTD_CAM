"""钻孔类型协议、计量换算、文字图元、Excellon 解析与文件命名。"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
from types import MappingProxyType
from typing import Dict, List, Optional, Tuple, Union

from xytd_cam.modules.export_format import build_dxf_scale_suffix

DRILL_SCALE_DECIMALS = 5


def format_drill_scale(value: float) -> str:
    """保留有效的第五位，其余系数沿用四位 NC 文本。"""
    text = f"{value:.{DRILL_SCALE_DECIMALS}f}"
    return text[:-1] if text.endswith("0") else text


def build_drill_filename(job: str, layer: str, x_scale: float, y_scale: float) -> str:
    # 文件名按注册值生成，避免高精度请求在两处独立舍入。
    suffix = build_dxf_scale_suffix(float(format_drill_scale(x_scale)), float(format_drill_scale(y_scale))) or "_"
    return f"{job.strip().upper()} {layer.strip().upper()}{suffix}.DRL"


# Genesis 钻孔层类型的协议单一真相源（2026-12-22 e105 实测对齐）。
# Genesis 钻孔层 TOOL（gTOOLtype）与特征 .drill 属性的主镀别全集
TOOL_TYPES = ("plated", "non_plated", "via")

# Genesis 钻孔层 TOOL（gTOOLtype2）与 tools_tab_add(type2=...) 的次类型全集
TOOL_TYPE2_VALUES = ("standard", "press_fit", "laser", "photo")

# ncd_tools_table 输出的 ncrepTYPE 全集：
# 实测 PTH - Pressfit（plated + press_fit）归 Plate，
# Via - Laser（via + laser）与 Via - Photo（via + photo）归 Via；
# 同径混合不同 type2 时 ncd_tools_table 自动合并为单行。
NC_REPORT_TYPES = ("Plate", "Nplate", "Via")
NC_REPORT_SHAPES = ("hole", "slot", "text")

TOOL_TYPE_TO_NC = MappingProxyType({
    "plated": "Plate",
    "non_plated": "Nplate",
    "via": "Via",
})

# tools_tab_add(type=...) 仅接受 plate / nplate / via，兼容 info 与外部别称输入
TOOLS_TAB_TYPE_PARAM = MappingProxyType({
    "plated": "plate",
    "plate": "plate",
    "non_plated": "nplate",
    "non-plated": "nplate",
    "nonplated": "nplate",
    "nplated": "nplate",
    "nplate": "nplate",
    "via": "via",
})

# valor_dfm_nfpr 删重孔（pp_drill）覆盖的 6 类钻孔
DFM_DRILL_TYPES = (
    "PTH",
    "NPTH",
    "Via",
    "PTH - Pressfit",
    "Via - Laser",
    "Via - Photo",
)
DFM_DRILL_PARAM = ";".join(DFM_DRILL_TYPES)


# 钻带十进制解析、定点换算与双单位数值核对。
_SCALE12 = 1_000_000_000_000
_POW10 = (
    1, 10, 100, 1000, 10000, 100000, 1000000,
    10000000, 100000000, 1000000000, 10000000000,
    100000000000, 1000000000000,
)
_MIL_DIV = 25_400_000_000       # 25.4 * 10**9
_MIL_HALF = 12_700_000_000
_MIL_UNIT = 1_000_000_000       # 0.001 * 10**12
_DECIMAL_RE = re.compile(r"-?(?:[0-9]{1,10}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})")


def _decimal(value: str, label: str) -> Decimal:
    if not isinstance(value, str) or not _DECIMAL_RE.fullmatch(value):
        raise ValueError(f"{label} 数值缺失或格式不明。")
    return Decimal(value)


def _parse_scaled12(value: str, _pow10=_POW10, _scale12=_SCALE12) -> Optional[int]:
    """将标准十进制字符串解析为精确的 10^-12 定点整数；非标准或科学计数法返回 None。"""
    if type(value) is not str or not value:
        return None
    neg = value[0] == "-"
    body = value[1:] if neg else value
    whole, dot, frac = body.partition(".")
    if dot:
        fl = len(frac)
        if not fl or fl > 12 or len(whole) > 10:
            return None
        digits = whole + frac
        if not digits.isascii() or not digits.isdigit():
            return None
        scaled = int(digits) * _pow10[12 - fl]
    else:
        if not whole or len(whole) > 10 or not whole.isascii() or not whole.isdigit():
            return None
        scaled = int(whole) * _scale12
    return -scaled if neg else scaled


def _mm_matches_mil_scaled(mm_scaled: int, mil_scaled: int) -> bool:
    """精确整数核验 (raw / 25.4).quantize(.001, ROUND_HALF_UP) == mil（raw >= 0）。"""
    return ((mm_scaled + _MIL_HALF) // _MIL_DIV) * _MIL_UNIT == mil_scaled


def _check_mm_mil(mm_txt: str, mil_txt: str, mm_dec: Decimal, label: str, err: str) -> None:
    mm_s = _parse_scaled12(mm_txt)
    mil_s = _parse_scaled12(mil_txt)
    if mm_s is not None and mil_s is not None:
        if not _mm_matches_mil_scaled(mm_s, mil_s):
            raise ValueError(err)
        return
    mil = _decimal(mil_txt, label)
    if (mm_dec / Decimal("25.4")).quantize(Decimal(".001"), rounding=ROUND_HALF_UP) != mil:
        raise ValueError(err)


def _decimal_ratio(value: Decimal) -> Optional[Tuple[int, int]]:
    sign, digits, exp = value.as_tuple()
    if not isinstance(exp, int) or exp < -12 or exp > 12:
        return None
    num = 0
    for digit in digits:
        num = num * 10 + digit
    if sign:
        num = -num
    if exp >= 0:
        return num * _POW10[exp], 1
    return num, _POW10[-exp]


def _um(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


# 从源工单的 canned_57 文字和调用方提供的点阵字体重建文字孔。
_COORD = r"-?[0-9]+(?:\.[0-9]+)?"
_TEXT_FEATURE = re.compile(r"^[ \t]*#?T[ \t]", re.MULTILINE)
_TEXT = re.compile(
    rf"T\s+({_COORD})\s+({_COORD})\s+canned_57\s+P\s+0\s+"
    r"0\.119\s+0\.166\s+1\.31234\s+'\$\$job \$\$layer -FK'\s+1(?:;[0-9,=]+)?"
)
_FONT_X = Decimal("0.060000")
_FONT_Y = Decimal("0.088800")
_STROKE = Decimal("0.012000")
_GRID = tuple(str(i * Decimal("0.014400")) for i in range(7))

# 原大和涨缩成品核对的有效字距与高度，单位为 inch。
# 只用于逐点核对过的模板，不由名义字号外推字距。
_ADVANCE = Decimal("0.095")
_HEIGHT = Decimal("0.133")
_DIAMETER = _STROKE * Decimal("1.31234")

# 新增字号按 R032 的 FEATURES 毫米、英寸回显成对核验，不能直接使用归档的英寸文本。
# 第二对仅供独立机台。归档解析和现有 LT 入口仍使用各自原模板。
VERIFIED_TEXT_SIZES = (
    (("3.0226", "4.2164"), ("0.119", "0.166")),
    (("2.5", "3.5"), ("0.0984252", "0.1377953")),
)
_ATTRS = "1;.canned_text,.nomenclature,.drill=non_plated"
# R061、R062 成对核实的独立模板。方向、字号和空格不能交叉组合。
_XYTD_LAYOUTS = (
    ("clockwise", "90", VERIFIED_TEXT_SIZES[1], "$$job $$layer -FK"),
    ("spaced", "0", (("3.048", "4.2672"), ("0.12", "0.168")), "$$job $$layer - FK"),
)


def _xytd_layout(line: str, *, inch: bool):
    # 引号内每个空格都占一列，不能将文字内容按任意空白切分后再拼接。
    fields = line.split(maxsplit=10)
    for layout, angle, sizes, label in _XYTD_LAYOUTS:
        expected = ["canned_57", "P", angle, "N", *sizes[int(inch)], "1.31234", f"'{label}' {_ATTRS}"]
        if fields[:1] == ["#T"] and fields[3:] == expected:
            return layout
    return None


def verified_text_size(line: str, *, inch: bool) -> tuple[str, str]:
    """只认当前单位的完整宽高对，调用方另验双单位配对、文字模板和逐孔坐标。"""
    fields = line.split()
    if len(fields) >= 9:
        size = fields[7], fields[8]
        if any(size == pair[int(inch)] for pair in VERIFIED_TEXT_SIZES):
            return size
    raise ValueError("未核实的钻孔文字格式、字号、方向或属性，须符合 canned_57 模板。")


def _text_origin(line: str, *, inch=False, xytd=False):
    parts = line.split()
    if xytd and _xytd_layout(line, inch=inch):
        return parts[1:3]
    width, height = verified_text_size(line, inch=inch) if xytd else VERIFIED_TEXT_SIZES[0][int(inch)]
    template = ["canned_57", "P", "0", "N", width, height, "1.31234", "'$$job", "$$layer",
                "-FK'", _ATTRS]
    if not _TEXT_FEATURE.match(line) or parts[3:] != template:
        raise ValueError("未核实的钻孔文字格式、字号、方向或属性，须符合 canned_57 模板。")
    return parts[1:3]


def paired_text_origins(mm: str, inch: str, *, xytd: bool):
    metric = _text_origin(mm, xytd=xytd)
    imperial = _text_origin(inch, inch=True, xytd=xytd)
    if xytd:
        layout = _xytd_layout(mm, inch=False)
        if layout != _xytd_layout(inch, inch=True):
            raise ValueError("双单位钻孔文字模板或方向不配套。")
        if not layout and (tuple(mm.split()[7:9]), tuple(inch.split()[7:9])) not in VERIFIED_TEXT_SIZES:
            raise ValueError("双单位钻孔文字宽高不配套。")
    if mm.split(None, 1)[0] != inch.split(None, 1)[0]:
        raise ValueError("双单位钻孔文字标记不一致。")
    return zip(metric, imperial)


def _glyphs(font: str) -> Dict[str, List[Tuple[Decimal, Decimal]]]:
    rows = iter(line.split() for line in font.splitlines() if line.strip())
    for name, value in (("XSIZE", _FONT_X), ("YSIZE", _FONT_Y), ("OFFSET", Decimal("0.000000"))):
        if next(rows, None) != [name, str(value)]:
            raise ValueError(f"canned_57 字体参数 {name} 与已核对的规格不符")

    result = {}
    for declaration in rows:
        if len(declaration) != 2 or declaration[0] != "CHAR" or len(declaration[1]) != 1:
            raise ValueError("canned_57 字符声明格式错误")
        char = declaration[1]
        if char in result:
            raise ValueError(f"canned_57 重复声明字符 {char!r}")
        dots = []
        for row in rows:
            if row == ["ECHAR"]:
                break
            if (len(row) != 8 or row[0] != "LINE" or row[1:3] != row[3:5]
                    or row[5:] != ["P", "R", str(_STROKE)]
                    or row[1] not in _GRID[:4] or row[2] not in _GRID):
                raise ValueError(f"canned_57 字符 {char!r} 含未验证的笔画或点阵")
            dots.append((Decimal(row[1]), Decimal(row[2])))
        else:
            raise ValueError(f"canned_57 字符 {char!r} 缺少 ECHAR")
        if not dots:
            raise ValueError(f"canned_57 字符 {char!r} 没有点阵")
        result[char] = dots
    return result


def expand_text(line: str, job: str, layer: str, font: str) -> Tuple[Tuple[Decimal, Decimal, Decimal], ...]:
    """返回 (X 英寸, Y 英寸, 刀径 mil)。layer 必须是实际展开时的层名，保留下划线。"""
    match = _TEXT.fullmatch(line.strip())
    if not match:
        raise ValueError("未验证的钻孔文字格式、字体、方向、字号或模板")
    return _expand(tuple(map(Decimal, match.groups())), job, layer, font)


def expand_lt_text(origin, job: str, layer: str, font: bytes, *, xytd_line: str | None = None):
    """只使用与隔离实导同版的点阵。调用方先核对模板、尺寸、属性及钻径。"""
    if hashlib.sha256(font).hexdigest() != "5ec9889fcf88e2ef22339ba539a1ae5b2d8a20f9fbea850648ba3602c33c90be":
        raise ValueError("canned_57 字体与实导核验版本不一致。")
    layout = None
    if xytd_line is not None:
        _text_origin(xytd_line, xytd=True)
        layout = _xytd_layout(xytd_line, inch=False)
    return _expand(origin, job, layer, font.decode("ascii"), clockwise=layout == "clockwise", spaced=layout == "spaced")


def _expand(origin, job: str, layer: str, font: str, *, clockwise=False, spaced=False):
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in (job, layer)):
        raise ValueError("钻孔文字中的工单名或层名含未验证的字符")
    glyphs = _glyphs(font)
    x0 = origin[0] + _DIAMETER / 2
    y0 = origin[1] + (-_DIAMETER if clockwise else _DIAMETER) / 2
    x_scale = (_ADVANCE - _DIAMETER) / _FONT_X
    y_scale = (_HEIGHT - _DIAMETER) / _FONT_Y
    holes = []
    suffix = "- FK" if spaced else "-FK"
    for i, char in enumerate(f"{job.upper()} {layer.upper()} {suffix}"):
        if char == " ":
            continue
        if char not in glyphs:
            raise ValueError(f"canned_57 缺少字符 {char!r}")
        for x, y in glyphs[char]:
            # 顺时针 90° 绕文字原点转动，半径偏移随点阵一起转，保留字库点序。
            if clockwise:
                point = x0 + y * y_scale, y0 - i * _ADVANCE - x * x_scale
            else:
                point = x0 + i * _ADVANCE + x * x_scale, y0 + y * y_scale
            holes.append((*point, _DIAMETER * 1000))
    return tuple(holes)


# 离线回读已核实的公制 Excellon 2 格式，所有尺寸和坐标均为整数微米。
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


def _parser_um(mm: str) -> int:
    # 语法已限定恰好三位小数，包含 -0.xxx 的负号也需保留。
    return int(mm.replace(".", ""))


def parse_drl(data: bytes, source: str = "<memory>") -> DrlFile:
    """按原始行读取。遇到不支持的格式时在第一处错误中止，不返回部分结果。"""
    stream = BytesIO(data)
    lines: List[DrlLine] = []
    tools: Dict[str, DrlTool] = {}
    sections: List[DrlSection] = []
    active: Optional[str] = None
    section_line = 0  # 选刀时与 active 一起更新为实际行号。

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
        diameter_um = _parser_um(diameter)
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
        start = _parser_um(x), _parser_um(y)
        end = (_parser_um(end_x), _parser_um(end_y)) if end_x is not None else None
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
