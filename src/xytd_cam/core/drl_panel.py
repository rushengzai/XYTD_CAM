"""按 Genesis 工单的 Step 层级展开钻层。坐标始终用 inch，最后一次性转成微米。"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from xytd_cam.core.drl_archive import DrillArchive
from xytd_cam.core.drl_layer import DrillFeature, parse_layer
from xytd_cam.core.drl_text import expand_text

_Point = Tuple[Decimal, Decimal]
_DATUM = {"X_DATUM", "Y_DATUM", "X_ORIGIN", "Y_ORIGIN"}
_REPEAT = {"NAME", "X", "Y", "DX", "DY", "NX", "NY", "ANGLE", "MIRROR"}
_MAX_RECORDS = 1_000_000


@dataclass(frozen=True)
class _Repeat:
    step: str
    x: Decimal
    y: Decimal
    dx: Decimal
    dy: Decimal
    nx: int
    ny: int
    angle: int
    mirror: bool = False

    def place(self, point: _Point, i: int, j: int) -> _Point:
        x, y = point
        # 子 Step 的正角为顺时针，阵列间距在父 Step 坐标系中。
        x, y = ((x, y), (y, -x), (-x, -y), (-y, x))[self.angle // 90]
        if self.mirror:  # 仅试验核查器可启用，局部镜像不改变父级阵列间距。
            x = -x
        return x + self.x + i * self.dx, y + self.y + j * self.dy


def _number(value: str) -> Decimal:
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,2})?", value):
        raise ValueError(f"stephdr 数值不受支持 {value!r}")
    return Decimal(value)


def _parse_repeat(block: Dict[str, str], allow_mirror: bool = False) -> _Repeat:
    if block.keys() != _REPEAT:
        raise ValueError(f"STEP-REPEAT 字段不完整或不支持 {sorted(_REPEAT ^ block.keys())}")
    mirror = block["MIRROR"] == "YES" and allow_mirror and block["ANGLE"] == "0"
    if (block["MIRROR"] != "NO" and not mirror) or block["ANGLE"] not in ("0", "90", "180", "270"):
        raise ValueError("未验证的子 Step 镜像或角度")
    if not all(re.fullmatch(r"[1-9][0-9]{0,6}", block[k]) for k in ("NX", "NY")):
        raise ValueError("阵列 NX、NY 应为有效正整数")
    return _Repeat(block["NAME"].lower(), *(_number(block[k]) for k in ("X", "Y", "DX", "DY")),
                   int(block["NX"]), int(block["NY"]), int(block["ANGLE"]), mirror)


def _parse_header(header: str, *, allow_mirror: bool = False) -> List[_Repeat]:
    repeats = []
    origin = {}
    block = None
    for number, raw in enumerate(header.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "STEP-REPEAT {" and block is None:
            block = {}
            continue
        if line == "}" and block is not None:
            repeats.append(_parse_repeat(block, allow_mirror))
            block = None
            continue
        key, sep, value = line.partition("=")
        if not sep or key != key.strip() or key.startswith("STEP-REPEAT"):
            raise ValueError(f"stephdr 第 {number} 行格式不支持")
        if block is not None:
            if key in block:
                raise ValueError(f"STEP-REPEAT 重复字段 {key}")
            block[key] = value
        elif key in _DATUM:
            if key in origin or _number(value) != 0:
                raise ValueError(f"重复或非零的 Step 原点 {key}")
            origin[key] = value
        elif key in ("UNITS", "UNIT"):
            if value != "INCH":
                raise ValueError("stephdr 坐标单位不是 inch")
        elif not (key in ("TOP_ACTIVE", "BOTTOM_ACTIVE", "LEFT_ACTIVE", "RIGHT_ACTIVE")
                  or key.startswith(("ONLINE_DRC_", "ONLINE_NET_"))):
            raise ValueError(f"stephdr 第 {number} 行不支持的字段 {key}")
    if block is not None or origin.keys() != _DATUM:
        raise ValueError("stephdr 缺少原点信息或 STEP-REPEAT 未结束")
    return repeats


@dataclass(frozen=True)
class _Feature:
    step: str
    feature: DrillFeature
    diameter: Decimal
    start: _Point
    end: Optional[_Point]


@dataclass(frozen=True)
class SourceHole:
    step: str
    feature: DrillFeature
    diameter_um: int
    start: Tuple[int, int]
    end: Optional[Tuple[int, int]]


def _round(value: Decimal) -> int:
    if not value.is_finite() or abs(value) >= Decimal("999999.5"):
        raise ValueError("源坐标或尺寸超出已支持的公制 3.3 格式")
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def _panel_features(archive: DrillArchive, step: str, layer: str, font: Optional[Path],
                    *, mirrored_repeat: Optional[_Repeat] = None) -> List[_Feature]:
    """保留展开后的英寸坐标。仅允许核查器显式指定已核实的顶层镜像阵列。"""
    cache: Dict[str, List[_Feature]] = {}

    def visit(name: str, parents: Tuple[str, ...]) -> List[_Feature]:
        if name in parents or len(parents) >= 64:
            raise ValueError("Step 循环或嵌套过深 " + " → ".join((*parents, name)))
        if name in cache:
            return cache[name]
        header, tools, features = archive.read_step(name, layer)
        try:
            check_mirror = not parents and mirrored_repeat is not None
            repeats = _parse_header(header, allow_mirror=check_mirror)
            if check_mirror and repeats != [mirrored_repeat]:
                raise ValueError("子 Step 与预先核实的镜像阵列不符")
            parsed = parse_layer(tools, features)
        except ValueError as exc:
            raise ValueError(f"{name}/{layer} {exc}") from exc
        result = []

        def check_count(added: int) -> None:
            if len(result) + added > _MAX_RECORDS:
                raise ValueError(f"Step {name} 展开超过 {_MAX_RECORDS} 条，停止离线诊断")

        font_text = None
        for f in parsed.features:
            if f.text is not None:
                if font is None or parents:
                    raise ValueError(f"{name}/{layer}/features:{f.line} 文字需提供 --font 且须位于导出 Step")
                try:
                    if font_text is None:
                        font_text = font.read_text(encoding="ascii")
                    dots = expand_text(f.text, archive.job, layer + "_", font_text)
                except (OSError, ValueError) as exc:
                    raise ValueError(f"{name}/{layer}/features:{f.line} {exc}") from exc
                check_count(len(dots))
                result.extend(_Feature(name, f, diameter, (x, y), None) for x, y, diameter in dots)
            else:
                diameter = f.diameter if f.diameter is not None else f.symbol_size
                if diameter is None or diameter <= 0:
                    raise ValueError(f"{name}/{layer}/features:{f.line} 缺少可核对的刀径")
                check_count(1)
                result.append(_Feature(name, f, diameter, f.start, f.end))
        for repeat in repeats:
            child = visit(repeat.step, parents + (name,))
            if not child:
                continue
            check_count(repeat.nx * repeat.ny * len(child))
            for j in range(repeat.ny):
                for i in range(repeat.nx):
                    for record in child:
                        end = repeat.place(record.end, i, j) if record.end else None
                        result.append(replace(record, start=repeat.place(record.start, i, j), end=end))
        cache[name] = result
        return result

    records = visit(step.lower(), ())
    if not records:
        raise ValueError("源钻层展开后没有加工记录")
    return records


def _panel_holes(records: List[_Feature], scaled: Callable[[_Point], Tuple[int, int]]) -> Tuple[SourceHole, ...]:
    return tuple(SourceHole(r.step, r.feature, _round(r.diameter * Decimal("25.4")),
                            scaled(r.start), scaled(r.end) if r.end else None) for r in records)


def expand_panel(archive: DrillArchive, step: str, layer: str, x_scale: Decimal,
                 y_scale: Decimal, font: Optional[Path], *,
                 mirror_x_before_nc: bool = False) -> Tuple[SourceHole, ...]:
    """只用于回查。刀号关联有疑点时保留 issue，以图元符号作独立几何对照。"""
    for scale in (x_scale, y_scale):
        if not scale.is_finite() or scale <= 0:
            raise ValueError("涨缩系数必须为有限正数")
    if mirror_x_before_nc and (x_scale != 1 or y_scale != 1):
        raise ValueError("仅核对过原大钻层展平后、NC 前按原点将 X 取反")

    def scaled(point: _Point):
        x = -point[0] if mirror_x_before_nc else point[0]
        return _round(x * 25400 * x_scale), _round(point[1] * 25400 * y_scale)

    return _panel_holes(_panel_features(archive, step, layer, font), scaled)
