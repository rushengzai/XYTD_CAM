"""尾孔预览与写入共用的刀径筛选、排布和坐标格式。"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Iterable, Tuple

from xytd_cam.ui.contracts import EndholePlacement


def format_endhole_coordinate(value: float) -> str:
    """排孔按毫米保留六位小数，预览与 Genesis 共用同一份定点文本。"""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _valid_sizes(values: Iterable[float]) -> Tuple[float, ...]:
    return tuple(sorted({value for value in values if math.isfinite(value) and value > 0}))


def calculate_placements(tool_sizes_um: Iterable[float], start_x: float = 20.0,
                         start_y: float = -10.0, gap_mm: float = 1.0,
                         direction: str = "horizontal") -> Tuple[EndholePlacement, ...]:
    if direction not in ("horizontal", "vertical"):
        raise ValueError("尾孔方向必须为 horizontal 或 vertical。")
    sizes = _valid_sizes(tool_sizes_um)
    x, y = round(start_x, 6), round(start_y, 6)
    placements = []
    for index, size in enumerate(sizes):
        if index:
            distance = (sizes[index - 1] + size) / 2000.0 + gap_mm
            if direction == "horizontal":
                x = round(x + distance, 6)
            else:
                y = round(y + distance, 6)
        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("尾孔坐标超出有限范围。")
        # 刀径是微米值，不受毫米坐标的六位小数限制。
        diameter = format(Decimal(str(size)), "f")
        if "." in diameter:
            diameter = diameter.rstrip("0").rstrip(".")
        placements.append(EndholePlacement(f"r{diameter}", size, x, y))
    return tuple(placements)
