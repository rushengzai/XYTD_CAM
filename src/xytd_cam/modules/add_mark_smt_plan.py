"""MARK 与定位孔共用的四角坐标计算。"""

from __future__ import annotations

from math import isfinite
from typing import Tuple

from xytd_cam.ui.contracts import MarkSmtCorner


_NO_PROFILE = "当前 Step 未定义有效的板框外形（Profile），无法自动计算四角坐标。"
_DEFAULT_EDGE_X = 2.5
_DEFAULT_EDGE_Y = 2.5
_DEFAULT_SPACING = 5.0
_DEFAULT_ASYM = 5.0


def calculate_corners(
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
    *,
    edge_side: str = "left_right",
    edge_x_mm: float = _DEFAULT_EDGE_X,
    edge_y_mm: float = _DEFAULT_EDGE_Y,
    mark_spacing_mm: float = _DEFAULT_SPACING,
    asymmetric_offset_mm: float = _DEFAULT_ASYM,
) -> Tuple[MarkSmtCorner, ...]:
    width, height = xmax - xmin, ymax - ymin
    if not all(isfinite(size) and size > 0 for size in (width, height)):
        raise ValueError(_NO_PROFILE)
    if edge_side not in ("left_right", "top_bottom"):
        raise ValueError("请选择左右工艺边或上下工艺边。")

    spacing, offset = mark_spacing_mm, asymmetric_offset_mm
    if not all(isfinite(value) for value in (edge_x_mm, edge_y_mm, spacing, offset)):
        raise ValueError("边距、MARK 间距和防呆偏移必须为有限数值。")
    if edge_x_mm <= 0 or edge_y_mm <= 0:
        raise ValueError("X / Y 边距必须大于 0 mm。")
    if spacing <= 0:
        raise ValueError("MARK 距 SMT 间距必须大于 0 mm。")
    if offset < 0:
        raise ValueError("右下角防呆偏移不能为负数。")
    if 2 * edge_x_mm >= width:
        raise ValueError(f"X 边距过大（2 × {edge_x_mm:g} ≥ 板宽 {width:g} mm）。")
    if 2 * edge_y_mm >= height:
        raise ValueError(f"Y 边距过大（2 × {edge_y_mm:g} ≥ 板高 {height:g} mm）。")

    horizontal = edge_side == "top_bottom"
    if horizontal and 2 * (edge_x_mm + spacing) + offset >= width:
        raise ValueError(f"上下工艺边参数超出板宽 {width:g} mm。")
    if not horizontal and 2 * (edge_y_mm + spacing) + offset >= height:
        raise ValueError(f"左右工艺边参数超出板高 {height:g} mm。")

    left, right = xmin + edge_x_mm, xmax - edge_x_mm
    bottom, top = ymin + edge_y_mm, ymax - edge_y_mm
    positions = (("BL", "左下", left, bottom), ("TL", "左上", left, top),
                 ("TR", "右上", right, top), ("BR", "右下", right, bottom))
    corners = []
    for corner, label, x, y in positions:
        asymmetric = corner == "BR" and offset > 0
        mark_x, mark_y = x, y
        if horizontal:
            mark_x = x + spacing if corner in ("BL", "TL") else x - spacing
            if asymmetric:
                mark_x -= offset
        else:
            mark_y = y + spacing if corner in ("BL", "BR") else y - spacing
            if asymmetric:
                mark_y += offset
        if asymmetric:
            label += "（防呆）"
        corners.append(MarkSmtCorner(corner, label, round(x, 6), round(y, 6),
                                     round(mark_x, 6), round(mark_y, 6), asymmetric))
    return tuple(corners)


def compute_mark_smt_corners(
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
    *,
    edge_side: str = "left_right",
    edge_x_mm: float = _DEFAULT_EDGE_X,
    edge_y_mm: float = _DEFAULT_EDGE_Y,
    mark_spacing_mm: float = _DEFAULT_SPACING,
    asymmetric_offset_mm: float = _DEFAULT_ASYM,
) -> Tuple[Tuple[MarkSmtCorner, ...], str]:
    """预览使用相同的四角坐标计算，越界时返回错误文案。"""
    try:
        corners = calculate_corners(
            xmin,
            ymin,
            xmax,
            ymax,
            edge_side=edge_side,
            edge_x_mm=edge_x_mm,
            edge_y_mm=edge_y_mm,
            mark_spacing_mm=mark_spacing_mm,
            asymmetric_offset_mm=asymmetric_offset_mm,
        )
    except ValueError as exc:
        return (), str(exc)
    return corners, ""
