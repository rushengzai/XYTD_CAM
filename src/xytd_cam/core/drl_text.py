"""从源工单的 canned_57 文字和调用方提供的点阵字体重建文字孔。"""

from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from typing import Dict, List, Tuple


_COORD = r"-?[0-9]+(?:\.[0-9]+)?"
_TEXT = re.compile(
    rf"T\s+({_COORD})\s+({_COORD})\s+canned_57\s+P\s+0\s+"
    r"0\.119\s+0\.166\s+1\.31234\s+'\$\$job \$\$layer -FK'\s+1(?:;[0-9,=]+)?"
)
_FONT_X = Decimal("0.060000")
_FONT_Y = Decimal("0.088800")
_STROKE = Decimal("0.012000")
_GRID = tuple(str(i * Decimal("0.014400")) for i in range(7))

# 此字号下从原大和涨缩成品拟合的有效字距与高度，单位为 inch。
# 只用于上述已核对的文字规格，不据此推算其他字号或加工路径。
_ADVANCE = Decimal("0.095")
_HEIGHT = Decimal("0.133")
_DIAMETER = _STROKE * Decimal("1.31234")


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


def expand_lt_text(origin, job: str, layer: str, font: bytes):
    """只使用与隔离实导同版的点阵。调用方先核对模板、尺寸、属性及钻径。"""
    if hashlib.sha256(font).hexdigest() != "5ec9889fcf88e2ef22339ba539a1ae5b2d8a20f9fbea850648ba3602c33c90be":
        raise ValueError("canned_57 字体与实导核验版本不一致。")
    return _expand(origin, job, layer, font.decode("ascii"))


def _expand(origin, job: str, layer: str, font: str):
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", name) for name in (job, layer)):
        raise ValueError("钻孔文字中的工单名或层名含未验证的字符")
    glyphs = _glyphs(font)
    x0, y0 = (value + _DIAMETER / 2 for value in origin)
    x_scale = (_ADVANCE - _DIAMETER) / _FONT_X
    y_scale = (_HEIGHT - _DIAMETER) / _FONT_Y
    holes = []
    for i, char in enumerate(f"{job.upper()} {layer.upper()} -FK"):
        if char == " ":
            continue
        if char not in glyphs:
            raise ValueError(f"canned_57 缺少字符 {char!r}")
        for x, y in glyphs[char]:
            holes.append((x0 + i * _ADVANCE + x * x_scale, y0 + y * y_scale, _DIAMETER * 1000))
    return tuple(holes)
