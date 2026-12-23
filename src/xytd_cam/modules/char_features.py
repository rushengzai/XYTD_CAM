"""Char features."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple
from xytd_cam.ui.contracts import CharEditRequest


VALID_DIRECTIONS = ("AUTO", "X", "Y")
# 保留原有导入名，统一沿用请求契约的默认值。
DEFAULT_HEIGHT = CharEditRequest.height
DEFAULT_DOT_DIAMETER = CharEditRequest.dot_diameter
DEFAULT_SPACING = CharEditRequest.spacing

_TEMP_KINDS = ("cesrc", "cestg", "ceorg")
_FEATURE_LINE_RE = re.compile(r"^\s*(?:#\d+\s+#?|#)([A-Za-z]{1,2})\b(.*)$")
_TEXT_LINE_RE = re.compile(r"^\s*(?:#\d+\s+)?#?T\s+([^']+?)(?:\s+'|\s*$)")
_ORIENT_ANGLES = (0.0, 90.0, 180.0, 270.0, 0.0, 90.0, 180.0, 270.0)
_ARC_EPS = 1e-9
_DEFAULT_SELECT_PAD = 0.005
_MIN_SELECT_PAD = 1e-4


def dot_symbol(diameter_mm: float) -> str:
    """D 码毫米换算 Genesis 圆点符号名：0.12 -> r120。"""
    if not math.isfinite(diameter_mm) or diameter_mm <= 0:
        raise ValueError("字符 D 码必须为正数。")
    code = int(round(diameter_mm * 1000))
    if code <= 0:
        raise ValueError("字符 D 码过小，无法换算圆点符号。")
    return f"r{code}"


def validate_params(
    height: float,
    dot_diameter: float,
    spacing: float,
    direction: str,
) -> Optional[str]:
    """校验字符编辑参数，返回错误文案或 None。"""
    if not math.isfinite(height) or height <= 0:
        return "字符高度必须为大于 0 的数值。"
    if not math.isfinite(dot_diameter) or dot_diameter <= 0:
        return "字符 D 码必须为大于 0 的数值。"
    if dot_diameter >= height:
        return "字符 D 码必须小于字符高度。"
    if not math.isfinite(spacing) or spacing < 0:
        return "字符间距不能为负数。"
    if (direction or "").strip().upper() not in VALID_DIRECTIONS:
        return "字符方向只能是 AUTO、X 或 Y。"
    return None


def scale_for_char(target_height: float, measured_height: float, ink_pad: float = 0.0) -> Optional[float]:
    """扣除不随中心坐标缩放的油墨外扩高度。"""
    effective_target = target_height - ink_pad
    if (
        not math.isfinite(target_height)
        or not math.isfinite(ink_pad)
        or ink_pad < 0
        or effective_target <= 0
        or not math.isfinite(measured_height)
        or measured_height <= 1e-6
    ):
        return None
    ratio = effective_target / measured_height
    return ratio if math.isfinite(ratio) and ratio > 0 else None


def _parse_floats(tokens: Sequence[str], count: int) -> Optional[Tuple[float, ...]]:
    if len(tokens) < count:
        return None
    values: List[float] = []
    for raw in tokens[:count]:
        try:
            num = float(raw)
        except ValueError:
            return None
        if not math.isfinite(num):
            return None
        values.append(num)
    return tuple(values)


def _detect_arc_cw(tokens: Sequence[str]) -> Optional[bool]:
    for raw in reversed(tokens):
        key = raw.strip().upper()
        if key in ("Y", "YES", "CW"):
            return True
        if key in ("N", "NO", "CCW"):
            return False
    return None


def _arc_points(
    xs: float,
    ys: float,
    xe: float,
    ye: float,
    xc: float,
    yc: float,
    cw: Optional[bool],
) -> Tuple[Tuple[float, float], ...]:
    """抽取圆弧起终点及弧上关键极值/采样点，用于准确包络盒与连通判断。"""
    pts: List[Tuple[float, float]] = [(xs, ys), (xe, ye)]
    radius = math.hypot(xs - xc, ys - yc)
    if radius <= _ARC_EPS:
        return tuple(pts)

    full_circle = math.hypot(xs - xe, ys - ye) <= max(1e-6, radius * 1e-5)
    if full_circle:
        pts.extend([
            (xc + radius, yc),
            (xc, yc + radius),
            (xc - radius, yc),
            (xc, yc - radius),
        ])
        return tuple(pts)

    if cw is None:
        # 无法判定方向时，至少保留起终点，避免把反方向大弧误计入极值。
        return tuple(pts)

    tau = 2.0 * math.pi
    start = math.atan2(ys - yc, xs - xc) % tau
    end = math.atan2(ye - yc, xe - xc) % tau
    if cw:
        sweep = (start - end) % tau
        if sweep <= _ARC_EPS:
            sweep = tau
        mid_angle = (start - sweep / 2.0) % tau
    else:
        sweep = (end - start) % tau
        if sweep <= _ARC_EPS:
            sweep = tau
        mid_angle = (start + sweep / 2.0) % tau

    pts.append((xc + radius * math.cos(mid_angle), yc + radius * math.sin(mid_angle)))
    for axis_angle in (0.0, math.pi / 2.0, math.pi, 1.5 * math.pi):
        delta = (start - axis_angle) % tau if cw else (axis_angle - start) % tau
        if _ARC_EPS < delta < sweep - _ARC_EPS:
            pts.append((xc + radius * math.cos(axis_angle), yc + radius * math.sin(axis_angle)))
    return tuple(pts)


@dataclass(frozen=True)
class _FeatureGeom:
    kind: str
    bbox: Tuple[float, float, float, float]
    segments: Tuple[Tuple[float, float, float, float], ...]
    points: Tuple[Tuple[float, float], ...]


def _bbox_from_points(points: Sequence[Tuple[float, float]]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), max(xs), min(ys), max(ys)


def _parse_feature_geoms(text: str) -> Tuple[_FeatureGeom, ...]:
    """解析 Genesis ``info -d FEATURES``，正确剥离行号并按图元类型抽取完整几何。"""
    geoms: List[_FeatureGeom] = []
    in_surface = False
    surface_points: List[Tuple[float, float]] = []
    surface_segments: List[Tuple[float, float, float, float]] = []
    contour_cursor: Optional[Tuple[float, float]] = None

    def flush_surface() -> None:
        nonlocal in_surface, contour_cursor
        if surface_points:
            geoms.append(
                _FeatureGeom(
                    "S",
                    _bbox_from_points(surface_points),
                    tuple(surface_segments),
                    tuple(surface_points),
                )
            )
        surface_points.clear()
        surface_segments.clear()
        contour_cursor = None
        in_surface = False

    for line in text.splitlines():
        match = _FEATURE_LINE_RE.match(line)
        if not match:
            continue
        kind = match.group(1).upper()
        tokens = match.group(2).split()

        if kind == "S":
            if in_surface:
                flush_surface()
            in_surface = True
            continue
        if kind == "SE":
            flush_surface()
            continue
        if kind == "OE":
            contour_cursor = None
            continue

        if kind == "L":
            nums = _parse_floats(tokens, 4)
            if nums is None:
                continue
            xs, ys, xe, ye = nums
            pts = ((xs, ys), (xe, ye))
            geoms.append(_FeatureGeom("L", _bbox_from_points(pts), ((xs, ys, xe, ye),), pts))
            continue

        if kind == "A":
            nums = _parse_floats(tokens, 6)
            if nums is None:
                continue
            xs, ys, xe, ye, xc, yc = nums
            cw = _detect_arc_cw(tokens[6:])
            pts = _arc_points(xs, ys, xe, ye, xc, yc, cw)
            # 用弦/分段折线近似弧段连通，确保端点和弧身均能参与邻近判断。
            ordered_pts = [pts[0]]
            if len(pts) > 2:
                ordered_pts.extend(pts[2:])
            ordered_pts.append(pts[1])
            segs = tuple(
                (p[0], p[1], q[0], q[1]) for p, q in zip(ordered_pts, ordered_pts[1:])
            )
            geoms.append(_FeatureGeom("A", _bbox_from_points(pts), segs, pts))
            continue

        if kind in ("P", "T", "B"):
            nums = _parse_floats(tokens, 2)
            if nums is None:
                continue
            x, y = nums
            pts = ((x, y),)
            geoms.append(_FeatureGeom(kind, (x, x, y, y), (), pts))
            continue

        if kind in ("OB", "OS", "OC"):
            if kind == "OC":
                nums = _parse_floats(tokens, 4)
                if nums is None:
                    continue
                xe, ye, xc, yc = nums
                cw = _detect_arc_cw(tokens[4:])
                if contour_cursor is not None:
                    arc_pts = _arc_points(contour_cursor[0], contour_cursor[1], xe, ye, xc, yc, cw)
                else:
                    arc_pts = ((xe, ye),)
                if in_surface:
                    if contour_cursor is not None:
                        surface_segments.append((contour_cursor[0], contour_cursor[1], xe, ye))
                    surface_points.extend(arc_pts)
                else:
                    segs = (
                        ((contour_cursor[0], contour_cursor[1], xe, ye),)
                        if contour_cursor is not None else ()
                    )
                    geoms.append(_FeatureGeom("OC", _bbox_from_points(arc_pts), segs, arc_pts))
                contour_cursor = (xe, ye)
            else:
                nums = _parse_floats(tokens, 2)
                if nums is None:
                    continue
                x, y = nums
                if kind == "OB":
                    contour_cursor = (x, y)
                    if in_surface:
                        surface_points.append((x, y))
                    else:
                        geoms.append(_FeatureGeom("OB", (x, x, y, y), (), ((x, y),)))
                else:
                    if in_surface:
                        if contour_cursor is not None:
                            surface_segments.append((contour_cursor[0], contour_cursor[1], x, y))
                        surface_points.append((x, y))
                    else:
                        segs = (
                            ((contour_cursor[0], contour_cursor[1], x, y),)
                            if contour_cursor is not None else ()
                        )
                        pts = ((contour_cursor, (x, y)) if contour_cursor is not None else ((x, y),))
                        geoms.append(_FeatureGeom("OS", _bbox_from_points(pts), segs, pts))
                    contour_cursor = (x, y)

    if in_surface:
        flush_surface()
    return tuple(geoms)


def parse_feature_points(text: str) -> Tuple[Tuple[float, float], ...]:
    """从 Genesis ``info -d FEATURES`` 抽取所有图元的几何坐标点（自动剥离行号）。"""
    points: List[Tuple[float, float]] = []
    for geom in _parse_feature_geoms(text):
        points.extend(geom.points)
    return tuple(points)


@dataclass(frozen=True)
class _TextMeta:
    x: float
    y: float
    angle_deg: float
    mirror: bool = False


def _parse_text_metas(text: str) -> Tuple[_TextMeta, ...]:
    """解析 Genesis #T 文字位置与顺时针旋转角，兼容 0..7 朝向枚举与任意小数角。"""
    metas: List[_TextMeta] = []
    for line in text.splitlines():
        match = _TEXT_LINE_RE.match(line)
        if not match:
            continue
        tokens = match.group(1).split()
        if len(tokens) < 5:
            continue
        xy = _parse_floats(tokens, 2)
        if xy is None:
            continue
        raw_orient = tokens[4]
        if len(tokens) >= 6 and tokens[5].upper() in ("Y", "N"):
            try:
                angle = float(raw_orient)
            except ValueError:
                continue
            if not math.isfinite(angle):
                continue
            mirror = tokens[5].upper() == "Y"
            metas.append(_TextMeta(xy[0], xy[1], angle % 360.0, mirror))
            continue
        if raw_orient.isdigit():
            code = int(raw_orient)
            if 0 <= code <= 7:
                metas.append(_TextMeta(xy[0], xy[1], _ORIENT_ANGLES[code], code >= 4))
    return tuple(metas)


def rotate_point_cw(x: float, y: float, cx: float, cy: float, angle_deg: float) -> Tuple[float, float]:
    """按 Genesis sel_transform(oper='rotate') 顺时针角度约定旋转二维点。"""
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    dx = x - cx
    dy = y - cy
    return cx + dx * cos_a + dy * sin_a, cy - dx * sin_a + dy * cos_a


def rotate_coords_cw(
    coords: Sequence[float],
    cx: float,
    cy: float,
    angle_deg: float,
) -> Tuple[float, ...]:
    """按顺时针角度旋转成对坐标序列 (x0, y0, x1, y1, ...)。"""
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    out: List[float] = []
    for idx in range(0, len(coords) - 1, 2):
        dx = coords[idx] - cx
        dy = coords[idx + 1] - cy
        out.append(cx + dx * cos_a + dy * sin_a)
        out.append(cy - dx * sin_a + dy * cos_a)
    if len(coords) % 2:
        out.append(coords[-1])
    return tuple(out)


def bounds_of(points: Iterable[Tuple[float, float]]) -> Optional[Tuple[float, float, float, float]]:
    """返回 (xmin, xmax, ymin, ymax)；无点时返回 None。"""
    pts = tuple(points)
    if not pts:
        return None
    return _bbox_from_points(pts)
