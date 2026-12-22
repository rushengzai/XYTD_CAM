"""线宽线距定位虚拟标尺：纯几何双端卡尺规划与 Genesis 临时辅助层绘制/清理。"""

from __future__ import annotations

import logging
import math
import re
from typing import List, NamedTuple, Optional, Tuple

from xytd_cam.modules.origin_common import require_active, temporary_name
from xytd_cam.ui.contracts import LineCheckPlace

logger = logging.getLogger("xytd_cam.modules.line_ruler")

RULER_KIND = "lr"
_RULER_NAME = re.compile(r"^xytd_lr_[a-f0-9]{8}$", re.IGNORECASE)
# Genesis add_text 的 w_factor 以 12 mil (0.3048 mm) 为 1.0 单位，而非字高比例。
GENESIS_TEXT_UNIT_MM = 0.3048


class RulerSegment(NamedTuple):
    xs: float
    ys: float
    xe: float
    ye: float
    symbol: str


class RulerLabel(NamedTuple):
    text: str
    x: float
    y: float
    x_size: float
    y_size: float
    w_factor: float
    angle: int = 0


class RulerPlan(NamedTuple):
    segments: Tuple[RulerSegment, ...]
    label: RulerLabel
    span_mm: float


def is_ruler_layer(name: str) -> bool:
    """仅认本模块生成的 xytd_lr_<8位十六进制> 临时标尺层，绝不触碰用户图层。"""
    return bool(_RULER_NAME.fullmatch((name or "").strip()))


def format_ruler_text(size_mm: float) -> str:
    """将毫米测量值格式化为易读标尺文本（保留 3~4 位有效小数）。"""
    text = f"{size_mm:.4f}".rstrip("0")
    whole, _, frac = text.partition(".")
    return f"{whole}.{frac.ljust(3, '0')}mm"


def ruler_endpoints(place: LineCheckPlace) -> Optional[Tuple[float, float, float, float]]:
    """提取有效的标尺起止毫米坐标；无效或重合时返回 None。"""
    if not place.has_ruler:
        return None
    try:
        x1, y1, x2, y2 = float(place.x1), float(place.y1), float(place.x2), float(place.y2)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return None
    if math.hypot(x2 - x1, y2 - y1) <= 1e-7:
        return None
    return x1, y1, x2, y2


def plan_ruler(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    size_mm: float = 0.0,
    span_mm: float = 0.0,
) -> Optional[RulerPlan]:
    """根据铜边精确起止点生成双端卡尺、自适应箭头与数值文字（单位 mm）。"""
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return None
    dx, dy = x2 - x1, y2 - y1
    dist = math.hypot(dx, dy)
    if dist <= 1e-7:
        return None

    ux, uy = dx / dist, dy / dist
    nx, ny = -uy, ux
    # 让文字法向偏移优先朝上方，便于正向阅读。
    if ny < -1e-9 or (abs(ny) <= 1e-9 and nx < 0):
        nx, ny = -nx, -ny

    measured = size_mm if math.isfinite(size_mm) and size_mm > 0 else dist
    safe_span = span_mm if math.isfinite(span_mm) and span_mm > 0 else 0.0
    view_half = min(max(dist * 7.0, safe_span * 0.65, 0.5), 8.0)

    # mm 模式下 Genesis r<N> 符号单位为微米；线径取待测距离约 4%，清晰不遮铜边。
    line_um = max(2, min(15, round(min(dist, view_half * 0.1) * 1000.0 * 0.04)))
    symbol = f"r{line_um}"

    cap = max(dist * 0.35, min(view_half * 0.08, 0.14))
    arrow_len = max(min(dist * 0.28, 0.12), min(view_half * 0.045, 0.055))
    arrow_wing = arrow_len * 0.45

    segments: List[RulerSegment] = [
        # 主测距连线
        RulerSegment(x1, y1, x2, y2, symbol),
        # 两端垂直卡尺端帽（精准落在 P1 / P2 铜边上）
        RulerSegment(x1 - nx * cap, y1 - ny * cap, x1 + nx * cap, y1 + ny * cap, symbol),
        RulerSegment(x2 - nx * cap, y2 - ny * cap, x2 + nx * cap, y2 + ny * cap, symbol),
    ]

    if dist >= arrow_len * 2.6:
        # 空间足够：端内双箭头 <——>
        for px, py, sx, sy in ((x1, y1, ux, uy), (x2, y2, -ux, -uy)):
            bx, by = px + sx * arrow_len, py + sy * arrow_len
            segments.append(RulerSegment(px, py, bx + nx * arrow_wing, by + ny * arrow_wing, symbol))
            segments.append(RulerSegment(px, py, bx - nx * arrow_wing, by - ny * arrow_wing, symbol))
    else:
        # 极窄间距/细线宽：外侧对向箭头 →| |← + 短外延引线，避免在窄缝内重叠
        lead = arrow_len * 1.45
        for px, py, ox, oy in ((x1, y1, -ux, -uy), (x2, y2, ux, uy)):
            segments.append(RulerSegment(px, py, px + ox * lead, py + oy * lead, symbol))
            bx, by = px + ox * arrow_len, py + oy * arrow_len
            segments.append(RulerSegment(px, py, bx + nx * arrow_wing, by + ny * arrow_wing, symbol))
            segments.append(RulerSegment(px, py, bx - nx * arrow_wing, by - ny * arrow_wing, symbol))

    text = format_ruler_text(measured)
    text_h = max(0.035, min(0.32, view_half * 0.075))
    x_size = text_h * 0.72
    stroke_mm = max(line_um / 1000.0, min(x_size * 0.16, text_h * 0.10))
    w_factor = max(0.004, stroke_mm / GENESIS_TEXT_UNIT_MM)
    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    label_offset = cap + text_h * 0.75
    label_x = mx + nx * label_offset - len(text) * x_size * 0.45
    label_y = my + ny * label_offset
    label = RulerLabel(text, label_x, label_y, x_size, text_h, w_factor, angle=0)
    return RulerPlan(tuple(segments), label, view_half)


def _coord(value: float) -> str:
    return f"{value:.6f}"


def draw_ruler(
    client,
    job: str,
    step: str,
    target_layer: str,
    plan: RulerPlan,
    existing_layer: str = "",
) -> str:
    """在当前 Step 的临时 misc 层绘制标尺并叠加在目标线路层之上（绝不修改目标层）。"""
    require_active(client, job, step)
    com = client.checked_com
    matrix = client.list_layers(job)
    layer = ""
    if is_ruler_layer(existing_layer):
        matched = next(
            (item for item in matrix if item.name.casefold() == existing_layer.casefold()),
            None,
        )
        if matched is not None and (matched.context or "").lower() == "misc":
            layer = matched.name

    reused = bool(layer)
    if not layer:
        layer = temporary_name(client, job, RULER_KIND)
        com("create_layer", ins_layer="", layer=layer, context="misc", polarity="positive", type="signal")

    try:
        com("clear_layers")
        with client.isolated_layer_scope(
            layer, work_layer=layer, clear_selection=False, restore_state=False,
        ):
            if reused:
                com("sel_clear_feat")
                com("sel_reverse")
                if int(com("get_select_count")) > 0:
                    com("sel_delete")
            com("cur_atr_reset")
            for seg in plan.segments:
                com(
                    "add_line",
                    attributes="no",
                    xs=_coord(seg.xs),
                    ys=_coord(seg.ys),
                    xe=_coord(seg.xe),
                    ye=_coord(seg.ye),
                    symbol=seg.symbol,
                    polarity="positive",
                )
            lbl = plan.label
            try:
                com(
                    "add_text",
                    attributes="no",
                    type="string",
                    x=_coord(lbl.x),
                    y=_coord(lbl.y),
                    text=lbl.text,
                    x_size=_coord(lbl.x_size),
                    y_size=_coord(lbl.y_size),
                    w_factor=_coord(lbl.w_factor),
                    polarity="positive",
                    angle=lbl.angle,
                    mirror="no",
                    fontname="simple",
                    ver=1,
                )
            except (OSError, RuntimeError, ValueError):
                logger.debug("绘制标尺数值文字失败，已保留纯卡尺线条", exc_info=True)
    finally:
        com("clear_layers")
        com("display_layer", name=target_layer, display="yes", number="1")
        com("display_layer", name=layer, display="yes", number="2")
        com("work_layer", name=target_layer)
    return layer


def clear_ruler_layer(client, job: str, step: str, ruler_layer: str) -> List[str]:
    """安全删除本模块创建的 misc 临时标尺层；非标尺层或切页时直接跳过。"""
    if not is_ruler_layer(ruler_layer):
        return []
    require_active(client, job, step)
    matrix = client.list_layers(job)
    matched = next(
        (item for item in matrix if item.name.casefold() == ruler_layer.casefold()),
        None,
    )
    if matched is None or (matched.context or "").lower() != "misc":
        return []
    return client.delete_layers_quietly((matched.name,), known_existing=(item.name for item in matrix))
