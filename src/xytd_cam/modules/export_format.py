"""DXF 和 Gerber 导出预览、服务共用的涨缩后缀与网络差异文本。"""

from __future__ import annotations

from typing import Tuple

from xytd_cam.ui.contracts import NetlistCompareReport

SCALE_EPSILON = 1e-9


def is_scale_active(x_scale: float, y_scale: float) -> bool:
    """判定是否需要实体涨缩；1:1 时返回 False，走零开销直通路径。"""
    return abs(x_scale - 1.0) > SCALE_EPSILON or abs(y_scale - 1.0) > SCALE_EPSILON


def build_dxf_scale_suffix(x_scale: float, y_scale: float) -> str:
    """生成万分比涨缩标识；1:1 或涨缩量不足 1e-6 ppm 时返回空串。"""
    if not is_scale_active(x_scale, y_scale):
        return ""
    x_ppm = round((x_scale - 1.0) * 10000.0, 1)
    y_ppm = round((y_scale - 1.0) * 10000.0, 1)
    if abs(x_ppm) < 1e-6 and abs(y_ppm) < 1e-6:
        return ""
    if abs(x_ppm) < 1e-6:
        x_ppm = 0.0
    if abs(y_ppm) < 1e-6:
        y_ppm = 0.0
    return f" X{x_ppm:+.1f}Y{y_ppm:+.1f}"


def build_dxf_output_suffix(x_scale: float, y_scale: float) -> str:
    """生成传给 COM output 的文件后缀；1:1 为 “.dxf”。"""
    return f"{build_dxf_scale_suffix(x_scale, y_scale)}.dxf"


def build_gerber_output_suffix(x_scale: float, y_scale: float, base_suffix: str = ".gbr") -> str:
    """按万分比涨缩规则拼接最终 Gerber 文件后缀；1:1 返回归一化基础后缀。"""
    base = base_suffix.strip() or ".gbr"
    return f"{build_dxf_scale_suffix(x_scale, y_scale)}{base}"


def format_netlist_mismatch_lines(report: NetlistCompareReport) -> Tuple[str, ...]:
    def format_nets(nets: Tuple[str, ...]) -> str:
        return nets[0] if len(nets) == 1 else f"[{', '.join(nets)}]"

    lines = []
    counts = {"short": 0, "broken": 0}
    labels = {"short": "短路", "broken": "开路"}
    for mismatch in report.mismatches:
        kind = mismatch.kind
        counts[kind] += 1
        lines.append(
            f"{labels[kind]} #{counts[kind]}：{report.ref_step} {format_nets(mismatch.ref_nets)} → "
            f"{report.target_step} {format_nets(mismatch.target_nets)}"
        )
    return tuple(lines)
