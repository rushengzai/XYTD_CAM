"""钻带十进制解析、定点换算与双单位数值核对。"""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Tuple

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
