"""共享矢量图标绘制、像素与 QSS 箭头缓存及刷新动效兼容导出。"""

from __future__ import annotations

import math
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Dict, Optional, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QApplication

from .tokens import COLORS, ThemeSpec, get_active_theme, get_theme_colors, normalize_theme
from .window_effects import _RefreshSpinController, install_refresh_spin

__all__ = [
    "ensure_qss_arrow_icons", "render_vector_pixmap", "make_vector_icon", "_RefreshSpinController",
    "install_refresh_spin",
]


_ARROW_CACHE: Dict[Tuple[Path, str, str, str], Dict[str, str]] = {}


def _resolve_icon_cache_root() -> Path:
    """优先使用指定目录，受限时依次尝试用户缓存和临时目录。"""
    candidates = []
    if override := os.environ.get("XYTD_ICON_CACHE_DIR"):
        candidates.append(Path(override))
    if os.name == "nt" and (local := os.environ.get("LOCALAPPDATA")):
        candidates.append(Path(local) / "XYTD_CAM" / "cache" / "icons_v3")
    for root in candidates:
        try:
            root.mkdir(parents=True, exist_ok=True)
            return root
        except OSError:
            continue
    return Path(tempfile.gettempdir()) / "xytd_cam_icons_v3"


def ensure_qss_arrow_icons(
    theme: Optional[str] = None,
    *,
    spec: Optional[ThemeSpec] = None,
) -> Dict[str, str]:
    """按实际色板缓存 2x 抗锯齿下拉/微调箭头 PNG，供全局 QSS url() 稳定渲染。"""
    theme_key = spec.mode if spec is not None else (normalize_theme(theme) if theme is not None else get_active_theme())
    palette = get_theme_colors(theme_key, spec=spec)
    specs = {
        "down": ("chevron_down", 12, palette.text_secondary, 1.8),
        "down_disabled": ("chevron_down", 12, palette.border_strong, 1.8),
        "up_sm": ("chevron_up", 10, palette.text_secondary, 2.0),
        "down_sm": ("chevron_down", 10, palette.text_secondary, 2.0),
        "up_sm_disabled": ("chevron_up", 10, palette.border_strong, 2.0),
        "down_sm_disabled": ("chevron_down", 10, palette.border_strong, 2.0),
    }
    result: Dict[str, str] = {}
    try:
        root = _resolve_icon_cache_root()
        cache_key = (root, theme_key, palette.text_secondary, palette.border_strong)
        cached = _ARROW_CACHE.get(cache_key)
        if cached is not None and all(Path(p).is_file() for p in cached.values()):
            return cached
        tag = f"{theme_key}_{palette.text_secondary.lstrip('#')}_{palette.border_strong.lstrip('#')}"
        cache_dir = root / tag
        cache_dir.mkdir(parents=True, exist_ok=True)
        for key, (shape, size, color, stroke) in specs.items():
            out = cache_dir / f"{key}.png"
            if not out.is_file():
                pix = render_vector_pixmap(shape, size, color, stroke_width=stroke, dpr=2.0)
                pix.save(str(out), "PNG")
            if out.is_file():
                result[key] = out.as_posix()
    except Exception:
        return {}
    _ARROW_CACHE[cache_key] = result
    return result


def _screen_dpr() -> float:
    screen = QApplication.primaryScreen()
    return max(1.0, float(screen.devicePixelRatio())) if screen is not None else 1.0


def render_vector_pixmap(
    name: str,
    size: int = 16,
    color: Optional[str] = None,
    *,
    filled: bool = False,
    stroke_width: float = 1.6,
    dpr: float = 0.0,
) -> QPixmap:
    """使用 QPainter 绘制高分屏抗锯齿单色矢量图标（零 QtSvg 依赖，Win7/Win10/Win11 一致）。"""
    resolved_color = color if color is not None else COLORS.text_secondary
    ratio = float(dpr) if dpr > 0 else _screen_dpr()
    return QPixmap(_cached_vector_pixmap(name, int(size), resolved_color, bool(filled), float(stroke_width), ratio))


@lru_cache(maxsize=256)
def _cached_vector_pixmap(
    name: str,
    size: int,
    resolved_color: str,
    filled: bool,
    stroke_width: float,
    ratio: float,
) -> QPixmap:
    px = max(8, int(round(size * ratio)))
    pix = QPixmap(px, px)
    pix.fill(Qt.transparent)

    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.scale(px / 16.0, px / 16.0)

    qcolor = QColor(resolved_color)
    pen = QPen(qcolor, stroke_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(qcolor if filled else Qt.NoBrush)

    if name == "pin":
        # 极简直立精密图钉：未激活线框，激活态实心填充
        head = QPainterPath()
        head.moveTo(5.2, 3.0)
        head.lineTo(10.8, 3.0)
        head.lineTo(9.8, 6.8)
        head.lineTo(11.6, 9.2)
        head.lineTo(4.4, 9.2)
        head.lineTo(6.2, 6.8)
        head.closeSubpath()
        painter.drawPath(head)
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(8.0, 9.2), QPointF(8.0, 13.5))
    elif name == "lock":
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(3.0, 6.7, 10.0, 7.2), 1.5, 1.5)
        shackle = QPainterPath(QPointF(5.0, 6.7))
        shackle.lineTo(5.0, 5.0)
        shackle.arcTo(QRectF(5.0, 2.0, 6.0, 6.0), 180, -180)
        shackle.lineTo(11.0, 6.7)
        painter.drawPath(shackle)
        painter.drawLine(QPointF(8.0, 9.6), QPointF(8.0, 11.0))
    elif name == "swap":
        # 左右停靠切换双箭头
        painter.drawLine(QPointF(3.0, 5.5), QPointF(12.5, 5.5))
        painter.drawLine(QPointF(10.0, 3.2), QPointF(12.5, 5.5))
        painter.drawLine(QPointF(10.0, 7.8), QPointF(12.5, 5.5))
        painter.drawLine(QPointF(13.0, 10.5), QPointF(3.5, 10.5))
        painter.drawLine(QPointF(6.0, 8.2), QPointF(3.5, 10.5))
        painter.drawLine(QPointF(6.0, 12.8), QPointF(3.5, 10.5))
    elif name == "collapse_right":
        # 双折线向右收起
        for dx in (0.0, 4.2):
            path = QPainterPath()
            path.moveTo(4.0 + dx, 4.0)
            path.lineTo(7.8 + dx, 8.0)
            path.lineTo(4.0 + dx, 12.0)
            painter.drawPath(path)
    elif name == "collapse_left":
        # 双折线向左收起
        for dx in (0.0, 4.2):
            path = QPainterPath()
            path.moveTo(7.8 + dx, 4.0)
            path.lineTo(4.0 + dx, 8.0)
            path.lineTo(7.8 + dx, 12.0)
            painter.drawPath(path)
    elif name == "close":
        painter.drawLine(QPointF(4.2, 4.2), QPointF(11.8, 11.8))
        painter.drawLine(QPointF(11.8, 4.2), QPointF(4.2, 11.8))
    elif name == "refresh":
        painter.drawArc(QRectF(3.0, 3.0, 10.0, 10.0), 40 * 16, 290 * 16)
        painter.drawLine(QPointF(11.6, 2.8), QPointF(12.3, 5.6))
        painter.drawLine(QPointF(9.5, 5.3), QPointF(12.3, 5.6))
    elif name == "chevron_down":
        path = QPainterPath()
        path.moveTo(3.8, 5.8)
        path.lineTo(8.0, 10.2)
        path.lineTo(12.2, 5.8)
        painter.drawPath(path)
    elif name == "chevron_up":
        path = QPainterPath()
        path.moveTo(3.8, 10.2)
        path.lineTo(8.0, 5.8)
        path.lineTo(12.2, 10.2)
        painter.drawPath(path)
    elif name == "chevron_right":
        path = QPainterPath()
        path.moveTo(5.8, 3.8)
        path.lineTo(10.2, 8.0)
        path.lineTo(5.8, 12.2)
        painter.drawPath(path)
    elif name == "check":
        path = QPainterPath()
        path.moveTo(3.4, 8.3)
        path.lineTo(6.6, 11.5)
        path.lineTo(12.6, 4.7)
        painter.drawPath(path)
    elif name == "pulse":
        path = QPainterPath()
        path.moveTo(1.0, 8.5)
        for x, y in ((4.0, 8.5), (6.5, 2.0), (9.5, 14.0), (12.0, 8.5), (15.0, 8.5)):
            path.lineTo(x, y)
        painter.drawPath(path)
    elif name == "error":
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(2.0, 2.0, 12.0, 12.0))
        painter.drawLine(QPointF(8.0, 5.0), QPointF(8.0, 8.8))
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor)
        painter.drawEllipse(QRectF(7.1, 10.4, 1.8, 1.8))
    elif name == "moon":
        # 精致线性新月图标（浅色模式下提示切换至深色主题）
        outer = QPainterPath()
        outer.addEllipse(QRectF(2.8, 2.8, 10.4, 10.4))
        cut = QPainterPath()
        cut.addEllipse(QRectF(6.4, 1.8, 8.6, 8.6))
        crescent = outer.subtracted(cut)
        painter.drawPath(crescent)
    elif name == "sun":
        # 精致线性太阳图标（深色模式下提示切换至浅色主题）
        painter.drawEllipse(QRectF(5.2, 5.2, 5.6, 5.6))
        painter.setBrush(Qt.NoBrush)
        for idx in range(8):
            angle = idx * (math.pi / 4.0)
            x1 = 8.0 + 4.3 * math.cos(angle)
            y1 = 8.0 + 4.3 * math.sin(angle)
            x2 = 8.0 + 6.0 * math.cos(angle)
            y2 = 8.0 + 6.0 * math.sin(angle)
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    elif name == "settings":
        # 精密线性齿轮图标（工作台 Step 命名规范设置）
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(5.7, 5.7, 4.6, 4.6))
        painter.drawEllipse(QRectF(3.9, 3.9, 8.2, 8.2))
        for idx in range(8):
            angle = idx * (math.pi / 4.0)
            x1 = 8.0 + 4.4 * math.cos(angle)
            y1 = 8.0 + 4.4 * math.sin(angle)
            x2 = 8.0 + 6.2 * math.cos(angle)
            y2 = 8.0 + 6.2 * math.sin(angle)
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    elif name == "palette":
        # 极简调色盘图标（工作台外观与自定义换肤入口）
        painter.setBrush(Qt.NoBrush)
        path = QPainterPath()
        path.moveTo(8.0, 2.2)
        path.cubicTo(11.6, 2.2, 13.8, 4.7, 13.8, 7.6)
        path.cubicTo(13.8, 9.6, 12.4, 10.6, 10.9, 10.6)
        path.cubicTo(9.9, 10.6, 9.4, 11.2, 9.6, 12.1)
        path.cubicTo(9.8, 13.0, 9.1, 13.8, 7.8, 13.8)
        path.cubicTo(4.4, 13.8, 2.2, 11.3, 2.2, 8.0)
        path.cubicTo(2.2, 4.6, 4.6, 2.2, 8.0, 2.2)
        painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor)
        for dx, dy in ((5.4, 6.2), (8.0, 4.9), (10.7, 6.4), (5.7, 9.4)):
            painter.drawEllipse(QPointF(dx, dy), 1.0, 1.0)
    elif name == "floating_ball":
        # 收起为悬浮球图标：清晰外圆环 + 居中实心圆点
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(2.6, 2.6, 10.8, 10.8))
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor)
        painter.drawEllipse(QPointF(8.0, 8.0), 2.3, 2.3)
    elif name == "more":
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor)
        for dx in (3.8, 8.0, 12.2):
            painter.drawEllipse(QPointF(dx, 8.0), 1.25, 1.25)

    painter.end()
    pix.setDevicePixelRatio(ratio)
    return pix


def make_vector_icon(
    name: str,
    size: int = 15,
    *,
    color: Optional[str] = None,
    active_color: Optional[str] = None,
    disabled_color: Optional[str] = None,
    filled_when_active: bool = False,
    stroke_width: float = 1.6,
) -> QIcon:
    """构建带 Normal / Active(Hover) / On(Checked) / Disabled 状态的单色矢量 QIcon。"""
    base_c = color if color is not None else COLORS.text_secondary
    hover_c = active_color if active_color is not None else COLORS.brand_fg
    off_c = disabled_color if disabled_color is not None else COLORS.text_muted
    return QIcon(
        _cached_vector_icon(
            name, int(size), base_c, hover_c, off_c, bool(filled_when_active), float(stroke_width), _screen_dpr()
        )
    )


@lru_cache(maxsize=128)
def _cached_vector_icon(
    name: str,
    size: int,
    base_c: str,
    hover_c: str,
    off_c: str,
    filled_when_active: bool,
    stroke_width: float,
    ratio: float,
) -> QIcon:
    icon = QIcon()
    normal_pix = render_vector_pixmap(name, size, base_c, filled=False, stroke_width=stroke_width, dpr=ratio)
    icon.addPixmap(normal_pix, QIcon.Normal, QIcon.Off)
    active_pix = render_vector_pixmap(name, size, hover_c, filled=False, stroke_width=stroke_width, dpr=ratio)
    icon.addPixmap(active_pix, QIcon.Active, QIcon.Off)
    on_pix = render_vector_pixmap(
        name, size, hover_c, filled=filled_when_active, stroke_width=stroke_width, dpr=ratio
    )
    icon.addPixmap(on_pix, QIcon.Normal, QIcon.On)
    icon.addPixmap(on_pix, QIcon.Active, QIcon.On)
    disabled_pix = render_vector_pixmap(name, size, off_c, filled=False, stroke_width=stroke_width, dpr=ratio)
    icon.addPixmap(disabled_pix, QIcon.Disabled, QIcon.Off)
    icon.addPixmap(disabled_pix, QIcon.Disabled, QIcon.On)
    return icon
