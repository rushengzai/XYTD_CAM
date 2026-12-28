"""钻带注册文本、文件名及预览共用的格式规则。"""

from __future__ import annotations

from .export_format import build_dxf_scale_suffix

DRILL_SCALE_DECIMALS = 5


def format_drill_scale(value: float) -> str:
    """保留有效的第五位，其余系数沿用四位 NC 文本。"""
    text = f"{value:.{DRILL_SCALE_DECIMALS}f}"
    return text[:-1] if text.endswith("0") else text


def build_drill_filename(job: str, layer: str, x_scale: float, y_scale: float) -> str:
    # 文件名按注册值生成，避免高精度请求在两处独立舍入。
    suffix = build_dxf_scale_suffix(float(format_drill_scale(x_scale)), float(format_drill_scale(y_scale))) or "_"
    return f"{job.strip().upper()} {layer.strip().upper()}{suffix}.DRL"
