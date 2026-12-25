"""钻带注册、双单位坐标换算与 S&R 阵列复核。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Tuple

_PER_MM = 400000  # 一个网格单位为 0.0025 µm
_PER_INCH = 10160000
_INV_PER_INCH = 1.0 / _PER_INCH
_SCALE12 = 1_000_000_000_000
_POW10 = (
    1, 10, 100, 1000, 10000, 100000, 1000000,
    10000000, 100000000, 1000000000, 10000000000,
    100000000000, 1000000000000,
)
_MM_TICK_DIV = 2_500_000        # 10**12 / 400_000
_MM_MUL = (400000, 40000, 4000, 400, 40, 4)
_IMP_MUL = 1016                 # 10_160_000 / 10_000
_IMP_DEN = 100_000_000          # 10**8
_IMP_HALF = 50_000_000
_IMP_TOL = 50_800_000           # 0.508 * 10**8
_IMP_UNIQUE = _IMP_DEN - _IMP_TOL  # 49_200_000
_MIL_DIV = 25_400_000_000       # 25.4 * 10**9
_MIL_HALF = 12_700_000_000
_MIL_UNIT = 1_000_000_000       # 0.001 * 10**12
_LT_UM_FAST_LIMIT = 1_000_000_000_000
_DECIMAL_RE = re.compile(r"-?(?:[0-9]{1,10}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})")
_SR_COUNT_RE = re.compile(r"[1-9][0-9]{0,5}")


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


def _axis_ticks_decimal(mm: str, inch: str) -> Tuple[int, ...]:
    """纯 Decimal 参考实现，同时作为非标准格式的回退路径。"""
    metric = _decimal(mm, "毫米坐标") * _PER_MM
    imperial = _decimal(inch, "英寸坐标") * _PER_INCH
    if metric % 1:
        raise ValueError("毫米坐标不在 Genesis 网格上。")
    # E105 的毫米回显会将距整数微米至多 12 个网格的点简写成整数微米。
    # 英寸回显保留七位小数，末位的半个单位是 0.508 个网格。
    span = 12 if metric % 400 == 0 else 0
    near = _um(imperial)
    candidates = tuple(t for t in range(near - 1, near + 2)
                       if abs(t - metric) <= span and abs(t - imperial) <= Decimal("0.508"))
    if not candidates:
        raise ValueError(f"毫米与英寸坐标不一致（{mm} mm，{inch} inch）。")
    return candidates


def _axis_ticks(mm: str, inch: str) -> Tuple[int, ...]:
    """只从两份 FEATURES 确定网格候选。不能用成品反选源坐标。"""
    mm_s = _parse_scaled12(mm)
    in_s = _parse_scaled12(inch)
    if mm_s is None or in_s is None:
        return _axis_ticks_decimal(mm, inch)
    m_tick, rem = divmod(mm_s, _MM_TICK_DIV)
    if rem:
        raise ValueError("毫米坐标不在 Genesis 网格上。")
    imp_num = in_s * _IMP_MUL
    if m_tick % 400:
        if abs(m_tick * _IMP_DEN - imp_num) <= _IMP_TOL:
            return (m_tick,)
        raise ValueError(f"毫米与英寸坐标不一致（{mm} mm，{inch} inch）。")
    near = (imp_num + _IMP_HALF) // _IMP_DEN if imp_num >= 0 else -((-imp_num + _IMP_HALF) // _IMP_DEN)
    diff = near * _IMP_DEN - imp_num
    if -_IMP_UNIQUE < diff < _IMP_UNIQUE:
        if abs(near - m_tick) <= 12:
            return (near,)
        raise ValueError(f"毫米与英寸坐标不一致（{mm} mm，{inch} inch）。")
    t0, t1, t2 = near - 1, near, near + 1
    c0 = abs(t0 - m_tick) <= 12 and abs(t0 * _IMP_DEN - imp_num) <= _IMP_TOL
    c1 = abs(t1 - m_tick) <= 12 and abs(diff) <= _IMP_TOL
    c2 = abs(t2 - m_tick) <= 12 and abs(t2 * _IMP_DEN - imp_num) <= _IMP_TOL
    if c1:
        if c0:
            return (t0, t1, t2) if c2 else (t0, t1)
        return (t1, t2) if c2 else (t1,)
    if c0:
        return (t0, t2) if c2 else (t0,)
    if c2:
        return (t2,)
    raise ValueError(f"毫米与英寸坐标不一致（{mm} mm，{inch} inch）。")


def _lt_um_decimal(ticks: int) -> int:
    # 与实导对照过的单位换算顺序。直接除法或先转十进制毫米都会改变半微米边界。
    mm = ticks * _INV_PER_INCH * 25.4
    return _um(Decimal(format(mm, ".17g")) * 1000)


def _lt_um(ticks: int) -> int:
    if ticks % 400 != 200 and -_LT_UM_FAST_LIMIT < ticks < _LT_UM_FAST_LIMIT:
        return (ticks + 200) // 400 if ticks >= 0 else -((-ticks + 200) // 400)
    return _lt_um_decimal(ticks)


@dataclass(frozen=True)
class DrillRegistration:
    x_scale: Decimal
    y_scale: Decimal
    width: Decimal
    height: Decimal
    angle: int
    mirror: bool
    profile_bounds: Tuple[Decimal, Decimal, Decimal, Decimal] = (
        Decimal(0), Decimal(0), Decimal(0), Decimal(0)
    )
    _xs_num: int = field(init=False, repr=False, compare=False)
    _xs_den: int = field(init=False, repr=False, compare=False)
    _ys_num: int = field(init=False, repr=False, compare=False)
    _ys_den: int = field(init=False, repr=False, compare=False)
    _width_ticks: int = field(init=False, repr=False, compare=False)
    _height_ticks: int = field(init=False, repr=False, compare=False)
    _pt_xs: int = field(init=False, repr=False, compare=False)
    _pt_ys: int = field(init=False, repr=False, compare=False)
    _pt_w: int = field(init=False, repr=False, compare=False)
    _pt_h: int = field(init=False, repr=False, compare=False)
    _pt_den: int = field(init=False, repr=False, compare=False)
    _pt_half: int = field(init=False, repr=False, compare=False)
    _fast_scale: bool = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        xr = _decimal_ratio(self.x_scale)
        yr = _decimal_ratio(self.y_scale)
        wr = _decimal_ratio(self.width)
        hr = _decimal_ratio(self.height)
        fast = (xr is not None and yr is not None and wr is not None and hr is not None
                and xr[0] > 0 and yr[0] > 0)
        object.__setattr__(self, "_fast_scale", fast)
        if fast:
            xn, xd = xr
            yn, yd = yr
            wn, wd = wr
            hn, hd = hr
            common = max(xd, yd, wd, hd)
            pt_den = common * 1_000_000_000
            object.__setattr__(self, "_xs_num", xn)
            object.__setattr__(self, "_xs_den", xd)
            object.__setattr__(self, "_ys_num", yn)
            object.__setattr__(self, "_ys_den", yd)
            object.__setattr__(self, "_width_ticks", int(self.width * _PER_MM))
            object.__setattr__(self, "_height_ticks", int(self.height * _PER_MM))
            object.__setattr__(self, "_pt_xs", xn * (common // xd))
            object.__setattr__(self, "_pt_ys", yn * (common // yd))
            object.__setattr__(self, "_pt_w", wn * (common // wd) * _SCALE12)
            object.__setattr__(self, "_pt_h", hn * (common // hd) * _SCALE12)
            object.__setattr__(self, "_pt_den", pt_den)
            object.__setattr__(self, "_pt_half", pt_den >> 1)
        else:
            for name in ("_xs_num", "_xs_den", "_ys_num", "_ys_den", "_width_ticks", "_height_ticks",
                         "_pt_xs", "_pt_ys", "_pt_w", "_pt_h", "_pt_den", "_pt_half"):
                object.__setattr__(self, name, 0)

    @classmethod
    def from_profile(cls, limits: dict, sx: str, sy: str, angle: int, mirror: bool) -> DrillRegistration:
        x0, y0, x1, y1 = (_decimal(limits.get("gPROF_LIMITS" + key), "Profile 边界")
                          for key in ("xmin", "ymin", "xmax", "ymax"))
        x_scale, y_scale = _decimal(sx, "X 涨缩"), _decimal(sy, "Y 涨缩")
        if x_scale <= 0 or y_scale <= 0 or angle not in (0, 90, 180, 270):
            raise ValueError("钻带注册参数无效。")
        if (angle or mirror) and (x0 or y0 or x1 <= 0 or y1 <= 0):
            raise ValueError("旋转或镜像导出仅支持零原点、宽高为正的 Profile。")
        return cls(x_scale, y_scale, x1 * x_scale, y1 * y_scale, angle, mirror, (x0, y0, x1, y1))

    def _orient(self, x, y, width, height):
        if self.angle == 90:
            x, y = y, width - x
        elif self.angle == 180:
            x, y = width - x, height - y
        elif self.angle == 270:
            x, y = height - y, x
        if self.mirror:
            x = (height if self.angle in (90, 270) else width) - x
        return x, y

    def point(self, x_mm: str, y_mm: str) -> Tuple[int, int]:
        """未指定 LT 双单位证据的机台保留原有十进制算法。"""
        if self._fast_scale:
            xs = _parse_scaled12(x_mm)
            ys = _parse_scaled12(y_mm)
            if xs is not None and ys is not None:
                x = xs * self._pt_xs
                y = ys * self._pt_ys
                if self.angle or self.mirror:
                    x, y = self._orient(x, y, self._pt_w, self._pt_h)
                den, half = self._pt_den, self._pt_half
                return (
                    (x + half) // den if x >= 0 else -((-x + half) // den),
                    (y + half) // den if y >= 0 else -((-y + half) // den),
                )
        x, y = _decimal(x_mm, "X") * self.x_scale, _decimal(y_mm, "Y") * self.y_scale
        x, y = self._orient(x, y, self.width, self.height)
        return _um(x * 1000), _um(y * 1000)

    def lt_point(self, x: int, y: int) -> Tuple[int, int]:
        """LT 先涨缩并向零截断回网格，再按注册方向变换有向端点。"""
        if self._fast_scale:
            xn, xd = self._xs_num, self._xs_den
            yn, yd = self._ys_num, self._ys_den
            if xn != xd:
                x = (x * xn) // xd if x >= 0 else -((-x * xn) // xd)
            if yn != yd:
                y = (y * yn) // yd if y >= 0 else -((-y * yn) // yd)
            width, height = self._width_ticks, self._height_ticks
        else:
            x, y = int(x * self.x_scale), int(y * self.y_scale)
            width, height = int(self.width * _PER_MM), int(self.height * _PER_MM)
        if self.angle or self.mirror:
            x, y = self._orient(x, y, width, height)
        return _lt_um(x), _lt_um(y)

    def _paired_xy(
        self, mx: str, my: str, ix: str, iy: str, ascii_ok: bool = False,
        _mm_mul=_MM_MUL, _lim=_LT_UM_FAST_LIMIT,
    ) -> Tuple[int, int]:
        if ascii_ok and self._fast_scale:
            tx = ty = None
            w, d, f = ix.partition(".")
            if d and len(f) == 7 and len(w) <= 10:
                dg = w + f
                if dg.isdigit():
                    imp = int(dg) * 1016
                    w, d, f = mx.partition(".")
                    fl = len(f)
                    if not d:
                        if len(w) <= 10 and w.isdigit():
                            tx = int(w) * 400000
                    elif 1 <= fl <= 5 and len(w) <= 10:
                        dg = w + f
                        if dg.isdigit():
                            tx = int(dg) * _mm_mul[fl]
                    elif fl == 6 and len(w) <= 10:
                        dg = w + f
                        if dg.isdigit():
                            v = int(dg)
                            if v % 5:
                                raise ValueError("毫米坐标不在 Genesis 网格上。")
                            tx = (v // 5) * 2
                    elif fl == 7 and len(w) <= 10:
                        dg = w + f
                        if dg.isdigit():
                            tx, rem = divmod(int(dg), 25)
                            if rem:
                                raise ValueError("毫米坐标不在 Genesis 网格上。")
                    if tx is not None:
                        if tx % 400:
                            if not (-508 <= tx * 1000 - imp <= 508):
                                raise ValueError(f"毫米与英寸坐标不一致（{mx} mm，{ix} inch）。")
                        else:
                            near = (imp + 500) // 1000
                            diff = near * 1000 - imp
                            if -492 < diff < 492:
                                if -12 <= near - tx <= 12:
                                    tx = near
                                else:
                                    raise ValueError(f"毫米与英寸坐标不一致（{mx} mm，{ix} inch）。")
                            else:
                                tx = None
            if tx is not None:
                w, d, f = iy.partition(".")
                if d and len(f) == 7 and len(w) <= 10:
                    dg = w + f
                    if dg.isdigit():
                        imp = int(dg) * 1016
                        w, d, f = my.partition(".")
                        fl = len(f)
                        if not d:
                            if len(w) <= 10 and w.isdigit():
                                ty = int(w) * 400000
                        elif 1 <= fl <= 5 and len(w) <= 10:
                            dg = w + f
                            if dg.isdigit():
                                ty = int(dg) * _mm_mul[fl]
                        elif fl == 6 and len(w) <= 10:
                            dg = w + f
                            if dg.isdigit():
                                v = int(dg)
                                if v % 5:
                                    raise ValueError("毫米坐标不在 Genesis 网格上。")
                                ty = (v // 5) * 2
                        elif fl == 7 and len(w) <= 10:
                            dg = w + f
                            if dg.isdigit():
                                ty, rem = divmod(int(dg), 25)
                                if rem:
                                    raise ValueError("毫米坐标不在 Genesis 网格上。")
                        if ty is not None:
                            if ty % 400:
                                if not (-508 <= ty * 1000 - imp <= 508):
                                    raise ValueError(f"毫米与英寸坐标不一致（{my} mm，{iy} inch）。")
                            else:
                                near = (imp + 500) // 1000
                                diff = near * 1000 - imp
                                if -492 < diff < 492:
                                    if -12 <= near - ty <= 12:
                                        ty = near
                                    else:
                                        raise ValueError(f"毫米与英寸坐标不一致（{my} mm，{iy} inch）。")
                                else:
                                    ty = None
            if tx is not None and ty is not None:
                xn, xd, yn, yd = self._xs_num, self._xs_den, self._ys_num, self._ys_den
                x = tx if xn == xd else (tx * xn) // xd
                y = ty if yn == yd else (ty * yn) // yd
                if self.angle or self.mirror:
                    x, y = self._orient(x, y, self._width_ticks, self._height_ticks)
                ux = ((x + 200) // 400 if x >= 0 else -((-x + 200) // 400)) if (
                    x % 400 != 200 and -_lim < x < _lim) else _lt_um_decimal(x)
                uy = ((y + 200) // 400 if y >= 0 else -((-y + 200) // 400)) if (
                    y % 400 != 200 and -_lim < y < _lim) else _lt_um_decimal(y)
                return ux, uy
        xs, ys = _axis_ticks(mx, ix), _axis_ticks(my, iy)
        if len(xs) == 1 and len(ys) == 1:
            return self.lt_point(xs[0], ys[0])
        first = self.lt_point(xs[0], ys[0])
        for x in xs:
            for y in ys:
                if self.lt_point(x, y) != first:
                    raise AmbiguousPosition("双单位坐标存在多个不同的加工位置，无法唯一核验。")
        return first

    def paired_point(self, mm, inch) -> Tuple[int, int]:
        return self._paired_xy(mm[0], mm[1], inch[0], inch[1])


def _lines(features: str, layer: str):
    lines = iter(features.splitlines())
    if next(lines, "").strip().casefold() != f"### Layer - {layer} features data ###".casefold():
        raise ValueError("FEATURES 层名缺失或与指定图层不一致。")
    return lines


class AmbiguousPosition(ValueError):
    """同一对回显跨越了加工舍入边界，需要同次 S&R 佐证。"""


@dataclass(frozen=True)
class DrillRepeat:
    metric: dict
    imperial: dict
    child_mm: str
    child_inch: str
    local_mm: str
    local_inch: str

    def resolve(self, layer: str, mm: str, inch: str):
        """用直接子板坐标和阵列偏移交叉核对每一行。只接受单条无旋转、无镜像的直线阵列。"""
        def field(name):
            a, b = self.metric.get("gSR" + name), self.imperial.get("gSR" + name)
            if not isinstance(a, list) or not isinstance(b, list) or len(a) != 1 or len(b) != 1:
                raise ValueError(f"S&R {name} 不是单行。")
            return a[0], b[0]

        def single(name):
            a, b = field(name)
            if a != b:
                raise ValueError(f"S&R {name} 双单位不一致。")
            return a

        def ticks(name):
            values = _axis_ticks(*field(name))
            if len(values) != 1:
                raise ValueError(f"S&R {name} 网格不唯一。")
            return values[0]

        if (not single("step") or single("angle") != "0" or single("mirror") != "no"
                or any(info.get("gSRflip") not in (None, [], ["no"]) for info in (self.metric, self.imperial))):
            raise ValueError("无法按平移阵列复核 S&R。")
        sizes = single("nx"), single("ny")
        if not all(_SR_COUNT_RE.fullmatch(value) for value in sizes) or "1" not in sizes:
            raise ValueError("S&R 不是单行或单列阵列。")
        nx, ny = map(int, sizes)
        x0, y0, dx, dy = (ticks(key) for key in ("xa", "ya", "dx", "dy"))
        if (nx > 1 and not dx) or (ny > 1 and not dy):
            raise ValueError("S&R 重复间距为零。")

        def pads(text, name):
            result = []
            for line in _lines(text, name):
                parts = line.split()
                if len(parts) < 6 or parts[0] != "#P" or not parts[5].isdecimal():
                    raise ValueError("S&R 补充核验仅支持有序圆孔。")
                # 展平后会重新编号，刀径、极性、角度、镜像和属性仍须一致。
                result.append((parts[1:3], parts[3:5] + parts[6:]))
            return result

        if not layer.endswith("_"):
            raise ValueError("无法确定 S&R 源图层。")
        source = layer[:-1]
        flat = pads(mm, layer), pads(inch, layer)
        child = pads(self.child_mm, source), pads(self.child_inch, source)
        local = pads(self.local_mm, source), pads(self.local_inch, source)
        if (not child[0] or any(len(a) != len(b) for a, b in (flat, child, local))
                or len(flat[0]) != nx * ny * len(child[0]) + len(local[0])):
            raise ValueError("S&R 展开数量与展平层不一致。")
        for full, own in zip(flat, local):
            if own and full[-len(own):] != own:
                raise ValueError("S&R 本层圆孔与展平层不一致。")
        resolved = {}
        for i in range(nx * ny * len(child[0])):
            index, pos = divmod(i, len(child[0]))
            offsets = x0 + (index % nx) * dx, y0 + (index // nx) * dy
            if any(full[i][1] != part[pos][1] for full, part in zip(flat, child)):
                raise ValueError("S&R 圆孔属性或顺序不一致。")
            point = []
            for axis, offset in enumerate(offsets):
                targets = _axis_ticks(*(rows[i][0][axis] for rows in flat))
                origins = _axis_ticks(*(rows[pos][0][axis] for rows in child))
                common = set(targets).intersection(t + offset for t in origins)
                if len(common) != 1:
                    raise ValueError("S&R 与展平层无法确定唯一网格位置。")
                point.append(common.pop())
            resolved[i + 2] = tuple(point)
        return resolved
