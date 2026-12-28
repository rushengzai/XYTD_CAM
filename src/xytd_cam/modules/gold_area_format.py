"""金面积回执、窗口和离线预览共用的数值格式。"""

from __future__ import annotations

from typing import Tuple


def format_area_pair(area_mm2: float) -> Tuple[str, str]:
    """返回 (mm² 文本, dm² 文本)，千分位、mm² 两位小数、dm² 四位小数。"""
    value = max(0.0, float(area_mm2))
    return f"{value:,.2f}", f"{value / 10000.0:,.4f}"
