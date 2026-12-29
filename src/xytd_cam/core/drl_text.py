"""从源工单的 canned_57 文字和调用方提供的点阵字体重建文字孔。"""

from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from typing import Dict, List, Tuple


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
