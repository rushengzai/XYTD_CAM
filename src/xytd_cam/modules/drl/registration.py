"""钻带注册、双单位坐标换算与 S&R 阵列复核。"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import zip_longest
from typing import Tuple

from .basics import (
    _SCALE12,
    _check_mm_mil,
    _decimal,
    _decimal_ratio,
    _parse_scaled12,
    _um,
    paired_text_origins,
)

_PER_MM = 400000  # 一个网格单位为 0.0025 µm
_PER_INCH = 10160000
_INV_PER_INCH = 1.0 / _PER_INCH
_MM_TICK_DIV = 2_500_000        # 10**12 / 400_000
_MM_MUL = (400000, 40000, 4000, 400, 40, 4)
_IMP_MUL = 1016                 # 10_160_000 / 10_000
_IMP_DEN = 100_000_000          # 10**8
_IMP_HALF = 50_000_000
_IMP_TOL = 50_800_000           # 0.508 * 10**8
_IMP_UNIQUE = _IMP_DEN - _IMP_TOL  # 49_200_000
_LT_UM_FAST_LIMIT = 1_000_000_000_000
_SR_COUNT_RE = re.compile(r"[1-9][0-9]{0,5}")
_QUOTED_ATTR_RE = re.compile(r"'[^']*'|\"[^\"]*\"")
_ATTR_TOKEN_SEP_RE = re.compile(r"[,;\s]+")
_ROUND_SYMBOL_RE = re.compile(r"r[0-9.]+")


def _valid_tail_attrs(attrs: str) -> bool:
    return ('"' not in attrs and "'" not in attrs and attrs.casefold().count(".drill_first_last") == 1
            and ".drill_first_last=last" in _ATTR_TOKEN_SEP_RE.split(attrs))


def _is_zero_length_tail_line(parts, attrs: str) -> bool:
    """只接受精确重合的正圆尾孔线，不对坐标取整或套用加工公差。"""
    if (len(parts) != 8 or parts[0] not in ("#L", "L") or parts[6] != "P" or not parts[7].isdecimal()
            or not _ROUND_SYMBOL_RE.fullmatch(parts[5]) or ".canned_text" in attrs.casefold()
            or not _valid_tail_attrs(attrs)):
        return False
    try:
        xs, ys, xe, ye = (_decimal(value, "图元坐标") for value in parts[1:5])
        return xs == xe and ys == ye and _decimal(parts[5][1:], "图元刀径") > 0
    except ValueError:
        return False


def _feature_attr_tokens(attrs: str) -> set[str]:
    """仅解析非引号包裹的属性名/键值，避免注释文本误触属性匹配。"""
    stripped = _QUOTED_ATTR_RE.sub("", attrs)
    if "'" in stripped or '"' in stripped:
        return set()
    return {token.casefold() for token in _ATTR_TOKEN_SEP_RE.split(stripped) if token}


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

    def _repeated_xy(self, mx, my, ix, iy, ascii_ok, axes, line):
        """同层同向两轴独立。仅复用原串完全相同且已独立确定的双单位加工坐标。"""
        xs, ys = axes
        kx, ky = (mx, ix), (my, iy)
        x, y = xs.get(kx), ys.get(ky)
        if x is not None and y is not None:
            return x, y
        # 歧义或异常不入缓存，仍由上层按图元行号单独查证。
        point = self._paired_xy(mx, my, ix, iy, ascii_ok)
        xs[kx], ys[ky] = point
        # 开头 256 行两轴均已有 128 种取值，或任一轴达到上限，本层余下记录直接换算。
        if (line <= 256 and len(xs) >= 128 and len(ys) >= 128) or len(xs) >= 2048 or len(ys) >= 2048:
            axes.clear()
        return point


def _lines(features: str, layer: str):
    lines = iter(features.splitlines())
    if next(lines, "").strip().casefold() != f"### Layer - {layer} features data ###".casefold():
        raise ValueError("FEATURES 层名缺失或与指定图层不一致。")
    return lines


class AmbiguousPosition(ValueError):
    """同一对回显跨越了加工舍入边界，需要同次 S&R 佐证。"""


def _repeat_rows(metric, imperial, *, source=False):
    for a, b in zip_longest(metric, imperial):
        if a is None or b is None:
            raise ValueError("S&R 双单位图元数量不一致。")
        body, _, attrs = a.partition(";")
        other, _, other_attrs = b.partition(";")
        p, q = body.split(), other.split()
        slot = bool(p and p[0] in ("#L", "L"))
        idx = 5 if slot else 3
        if (len(p) not in ((8,) if slot else (6, 8)) or p[0] not in ("#P", "#L", "P", "L")
                or p[idx + 1] != "P" or not p[idx + 2].isdecimal()):
            raise ValueError("S&R 补充核验仅支持有序正极性焊盘和直槽。")
        # 仅层级之间许可重新编号，同层双单位的源刀号、属性和方向须完全相同。
        if (len(q) != len(p) or p[0] != q[0] or p[idx + 1:] != q[idx + 1:] or attrs != other_attrs):
            raise ValueError("S&R 双单位图元类型、刀号、属性或方向不一致。")
        if p[idx].startswith("r") and q[idx].startswith("r"):
            sizes = [(p[idx][1:], q[idx][1:])]
        elif not slot and p[idx].startswith("oval") and q[idx].startswith("oval"):
            # 长圆焊盘保留既有中心与属性核对，实际槽端点仍由逐孔核验器独立求出。
            widths = p[idx][4:].split("x"), q[idx][4:].split("x")
            if any(len(pair) != 2 for pair in widths):
                raise ValueError("S&R 长圆槽尺寸未核实。")
            sizes = zip(*widths)
        else:
            raise ValueError("S&R 图元刀具符号未核实。")
        for size_mm, size_in in sizes:
            raw = _decimal(size_mm, "图元刀径")
            if raw <= 0:
                raise ValueError("S&R 图元刀径必须为正。")
            _check_mm_mil(size_mm, size_in, raw, "英制图元刀径", "S&R 双单位图元刀径不一致。")
        if slot and ".drill_first_last" in attrs.casefold():
            if not (source and _is_zero_length_tail_line(p, attrs) and _is_zero_length_tail_line(q, other_attrs)):
                raise ValueError("S&R 尾孔线属性或双单位端点无法确认。")
            yield tuple(zip(p[1:3], q[1:3])), (p[idx], q[idx]), ("tail_line", attrs)
            continue
        meta = ("#L" if slot else "#P", *p[idx + 3:], attrs)
        yield tuple(zip(p[1:idx], q[1:idx])), (p[idx], q[idx]), meta


def _is_canned_text_dot(parts, attrs: str) -> bool:
    """只认带真实钻字属性的正极性零长线，普通直槽不参与转换。"""
    if not parts or parts[0] not in ("#L", "L") or ".canned_text" not in _feature_attr_tokens(attrs):
        return False
    if len(parts) != 8 or parts[6] != "P" or not parts[7].isdecimal():
        raise ValueError("钻字线字段数、刀号或极性无效。")
    xs, ys, xe, ye = (_decimal(value, "图元坐标") for value in parts[1:5])
    if xs != xe or ys != ye:
        raise ValueError("带 .canned_text 的非零长钻字线无法安全转为圆孔。")
    return True


def _text_signature(line):
    body, _, attrs = line.partition(";")
    p = body.split()
    if p[:1] == ["#T"]:
        return ("#T", *line.split(maxsplit=3)[3:])
    if _is_canned_text_dot(p, attrs):
        return "#L", p[5], attrs
    return None


def _split_text(metric, imperial):
    mm, inch, converted = [], [], []
    for a, b in zip(metric, imperial, strict=True):
        signature = _text_signature(a)
        if not signature:
            mm.append(a)
            inch.append(b)
            continue
        if signature[0] == "#T":
            pair = [re.sub(r"\$\$layer\b", "$$layer", line, flags=re.I) for line in (a, b)]
            coords = paired_text_origins(*pair, xytd=True)
        else:
            _text_signature(b)
            coords = next(_repeat_rows([a], [b]))[0][:2]
        converted.append((signature, tuple(_axis_ticks(*axis) for axis in coords)))
    return mm, inch, converted


def _check_converted_sources(sources, pads, child, own, nx, ny, x0, y0, dx, dy):
    if not sources or len(pads) < len(sources) or len(sources) != nx * ny * len(child) + len(own):
        raise ValueError("S&R 钻字转换源图元数量不一致。")
    dots = Counter()
    for i, line in enumerate(sources):
        if i < nx * ny * len(child):
            copy, pos = divmod(i, len(child))
            col, row = divmod(copy, ny)
            offset = x0 + col * dx, y0 + row * dy
            signature, axes = child[pos]
        else:
            offset = (0, 0)
            signature, axes = own[i - nx * ny * len(child)]
        if _text_signature(line) != signature:
            raise ValueError("S&R 钻字转换源图元类型或属性不一致。")
        if signature[0] == "#L":
            dots[tuple(_decimal(v, "钻字坐标") for v in line.split()[1:3])] += 1
        for v, ticks, delta in zip(line.split()[1:3], axes, offset, strict=True):
            value = _decimal(v, "钻字坐标") * _PER_MM
            span = 12 if value % 400 == 0 else 0
            if value % 1 or not any(abs(value - t - delta) <= span for t in ticks):
                raise ValueError("S&R 钻字转换源坐标不一致。")
    if dots:
        centers = Counter(tuple(_decimal(v, "钻字坐标") for v in pad.split()[1:3]) for pad in pads)
        if dots - centers or (dots.total() == len(sources) and dots != centers):
            raise ValueError("S&R 零长钻字线与转换焊盘的位置或数量不一致。")


def _non_plated_text(attrs):
    tokens = _feature_attr_tokens(attrs)
    return ".canned_text" in tokens and {t for t in tokens if t.startswith(".drill=")} == {".drill=non_plated"}


def _pad_key(line):
    body, _, attrs = line.partition(";")
    p = body.split()
    if (len(p) in (6, 8) and p[0] == "#P" and p[3:5] == ["r400", "P"] and p[5].isdecimal()
            and _non_plated_text(attrs)):
        return (*p[1:3], *p[6:], attrs)
    return None


def _remove_converted_pads(mm, inch, pads):
    pending = Counter(map(_pad_key, pads))
    if not pending or None in pending or len(mm) != len(inch):
        raise ValueError("S&R 钻字转换焊盘证据不完整。")
    # 移回的焊盘追加在末尾。同位同属性时保留先前已有的图元及其真实行号。
    keep = []
    for i in reversed(range(len(mm))):
        key = _pad_key(mm[i])
        if not pending[key]:
            keep.append(i)
            continue
        coords, symbols, _ = next(_repeat_rows([mm[i]], [inch[i]]))
        if symbols != ("r400", "r15.748"):
            raise ValueError("S&R 转换钻字焊盘刀径不一致。")
        for axis in coords:
            _axis_ticks(*axis)
        pending[key] -= 1
    if any(pending.values()):
        raise ValueError("S&R 转换钻字焊盘与展平层不一致。")
    keep.reverse()
    return [mm[i] for i in keep], [inch[i] for i in keep], [i + 2 for i in keep]


def _align_tail_pads(child, own, copies, mm, inch, indices):
    """只接受原位转换或按源顺序整组追加，普通孔槽相对顺序与展平行号不变。"""
    child_pos = [i for i, row in enumerate(child) if row[2][0] == "tail_line"]
    positions = ([k * len(child) + i for k in range(copies) for i in child_pos] if child_pos else [])
    positions.extend(copies * len(child) + i for i, row in enumerate(own) if row[2][0] == "tail_line")
    if all(".drill_first_last=last" in mm[i] for i in positions):
        return mm, inch, indices
    tail = iter(range(len(mm) - len(positions), len(mm)))
    ordinary = iter(range(len(mm) - len(positions)))
    moved = set(positions)
    order = [next(tail if i in moved else ordinary) for i in range(len(mm))]
    return [mm[i] for i in order], [inch[i] for i in order], [indices[i] for i in order]


@dataclass(frozen=True)
class DrillRepeat:
    metric: dict
    imperial: dict
    child_mm: str
    child_inch: str
    local_mm: str
    local_inch: str
    normalized_canned_text: Tuple[str, ...] = ()
    converted_sources: Tuple[str, ...] = ()
    converted_pads: Tuple[str, ...] = ()

    def _grid(self):
        def field(name):
            a, b = self.metric.get("gSR" + name), self.imperial.get("gSR" + name)
            if (not isinstance(a, list) or not isinstance(b, list) or len(a) != 1 or len(b) != 1
                    or not isinstance(a[0], str) or not isinstance(b[0], str)):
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
        if not all(_SR_COUNT_RE.fullmatch(value) for value in sizes):
            raise ValueError("S&R 阵列行列数无效。")
        nx, ny = map(int, sizes)
        x0, y0, dx, dy = (ticks(key) for key in ("xa", "ya", "dx", "dy"))
        if (nx > 1 and not dx) or (ny > 1 and not dy):
            raise ValueError("S&R 重复间距为零。")

        return nx, ny, x0, y0, dx, dy

    def resolve(self, layer: str, mm: str, inch: str):
        """仅按单引用平移阵列的源坐标、间距和原顺序复核每个网格点。"""
        nx, ny, x0, y0, dx, dy = self._grid()
        normalized = set(self.normalized_canned_text)

        def matches(flat, origin):
            if origin[2][0] == "tail_line":
                return flat[1] == origin[1] and flat[2][0] == "#P" and flat[2][-1] == origin[2][-1]
            if flat[2] != origin[2]:
                return False
            if flat[1] == origin[1]:
                return True
            # 仅本次已确认的非镀钻字圆孔可以规范成 r400，直槽不得借用该规则。
            if (flat[2][0] != "#P" or flat[1] != ("r400", "r15.748")
                    or not origin[1][0].startswith("r") or origin[1][0] not in normalized):
                return False
            return _non_plated_text(flat[2][-1])

        if not layer.endswith("_"):
            raise ValueError("无法确定 S&R 源图层。")
        source = layer[:-1]
        full_mm, full_in = tuple(_lines(mm, layer)), tuple(_lines(inch, layer))
        child_mm, child_in = _lines(self.child_mm, source), _lines(self.child_inch, source)
        own_mm, own_in = _lines(self.local_mm, source), _lines(self.local_inch, source)
        indices = range(2, len(full_mm) + 2)
        if self.converted_sources or self.converted_pads:
            child_mm, child_in, child_text = _split_text(child_mm, child_in)
            own_mm, own_in, own_text = _split_text(own_mm, own_in)
            _check_converted_sources(self.converted_sources, self.converted_pads, child_text, own_text,
                                     nx, ny, x0, y0, dx, dy)
            full_mm, full_in, indices = _remove_converted_pads(full_mm, full_in, self.converted_pads)
        child = list(_repeat_rows(child_mm, child_in, source=True))
        own = list(_repeat_rows(own_mm, own_in, source=True))
        if not child:
            raise ValueError("S&R 子板无加工记录。")
        count = nx * ny * len(child)
        if len(full_mm) != count + len(own) or len(full_in) != len(full_mm):
            raise ValueError("S&R 展开数量与展平层不一致。")
        full_mm, full_in, indices = _align_tail_pads(child, own, nx * ny, full_mm, full_in, indices)
        for current, item in zip(_repeat_rows(full_mm[count:], full_in[count:]), own, strict=True):
            if current[0] != item[0] or not matches(current, item):
                raise ValueError("S&R 本层圆孔与展平层不一致，或本层直槽有差异。")
            for pair in item[0]:
                _axis_ticks(*pair)
        # 单引用展开按列排列，列内先走 Y。只按源顺序正算，不重排或从钻带选择匹配。
        resolved, chosen = {}, {}
        flat = _repeat_rows(full_mm, full_in)
        for i in range(count):
            index, pos = divmod(i, len(child))
            col, row = divmod(index, ny)
            offset = x0 + col * dx, y0 + row * dy
            current = next(flat)
            if not matches(current, child[pos]):
                raise ValueError(f"S&R 第 {indices[i]} 行图元属性或顺序不一致。")
            local = []
            for axis, (target, origin) in enumerate(zip(current[0], child[pos][0], strict=True)):
                delta = offset[axis % 2]
                common = set(_axis_ticks(*origin)).intersection(t - delta for t in _axis_ticks(*target))
                if len(common) != 1:
                    raise ValueError(f"S&R 第 {indices[i]} 行与展平层无法确定唯一网格位置。")
                local.append(common.pop())
            if chosen.setdefault(pos, local) != local:
                raise ValueError(f"S&R 第 {indices[i]} 行与其他副本的子板网格位置不一致。")
            # 直槽在此核对有向起终点，仍须由逐孔核验器独立确认两端的加工位置。
            if len(local) == 2 and current[1][0].startswith("r"):
                resolved[indices[i]] = local[0] + offset[0], local[1] + offset[1]
        return resolved
