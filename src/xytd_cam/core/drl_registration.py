"""钻带注册、双单位坐标换算与 S&R 阵列复核。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from itertools import product
from typing import Tuple

_PER_MM = 400000  # 一个网格单位为 0.0025 µm
_PER_INCH = 10160000


def _decimal(value: str, label: str) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"-?(?:[0-9]{1,10}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})", value):
        raise ValueError(f"{label} 数值缺失或格式不明。")
    return Decimal(value)


def _um(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def _axis_ticks(mm: str, inch: str) -> Tuple[int, ...]:
    """只从两份 FEATURES 确定网格候选。不能用成品反选源坐标。"""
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


def _lt_um(ticks: int) -> int:
    # 与实导对照过的单位换算顺序。直接除法或先转十进制毫米都会改变半微米边界。
    mm = ticks * (1.0 / _PER_INCH) * 25.4
    return _um(Decimal(format(mm, ".17g")) * 1000)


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
        x, y = _decimal(x_mm, "X") * self.x_scale, _decimal(y_mm, "Y") * self.y_scale
        x, y = self._orient(x, y, self.width, self.height)
        return _um(x * 1000), _um(y * 1000)

    def lt_point(self, x: int, y: int) -> Tuple[int, int]:
        """LT 先涨缩并向零截断回网格，再按注册方向变换有向端点。"""
        x, y = int(x * self.x_scale), int(y * self.y_scale)
        width, height = int(self.width * _PER_MM), int(self.height * _PER_MM)
        x, y = self._orient(x, y, width, height)
        return _lt_um(x), _lt_um(y)

    def paired_point(self, mm, inch) -> Tuple[int, int]:
        xs, ys = (_axis_ticks(m, i) for m, i in zip(mm, inch))
        points = {self.lt_point(x, y) for x, y in product(xs, ys)}
        if len(points) != 1:
            raise AmbiguousPosition("双单位坐标存在多个不同的加工位置，无法唯一核验。")
        return points.pop()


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
        if not all(re.fullmatch("[1-9][0-9]{0,5}", value) for value in sizes) or "1" not in sizes:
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
