"""Dock controls."""

from __future__ import annotations

import re
from typing import Optional
from PyQt5.QtCore import QEasingCurve, QElapsedTimer, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PyQt5.QtGui import QColor, QCursor, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import QSizePolicy, QLabel, QPushButton, QWidget
from xytd_cam.contracts import DockToolItem
from xytd_cam.modules.dock import GROUP_ORDER
from ..theme.tokens import COLORS, FONTS, MOTION, RADII, SPACING
from ..theme.window_effects import (
    PressAnimationMixin, is_reduced_motion_enabled, lerp_color, motion_duration, scroll_filter_for,
)
from ..theme.stylesheet_actions import _ToolPart, paint_spinner
from ..theme.vector_icons import render_vector_pixmap

_BG_COLOR_RE = re.compile(r"background-color\s*:\s*([^;]+)", re.IGNORECASE)


class _StatusDot(QLabel):
    """Genesis 连接状态圆点：中心绘制 8px 实心点，仅在离线→在线瞬间触发一次 520ms 扩散松绿光环。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        super().setStyleSheet("background: transparent; border: none;")
        self._dot_color = QColor(COLORS.text_muted)
        self._pulsing = False
        self._pulse_progress = 0.0
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setDuration(520)
        self._pulse_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._pulse_anim.valueChanged.connect(self._on_pulse_step)
        self._pulse_anim.finished.connect(self._on_pulse_finished)

    @property
    def is_pulsing(self) -> bool:
        return self._pulsing and self._pulse_anim.state() == QVariantAnimation.Running

    def set_color(self, color: str) -> None:
        parsed = QColor(color)
        if parsed.isValid():
            self._dot_color = parsed
            self.update()

    def setStyleSheet(self, style: str) -> None:
        match = _BG_COLOR_RE.search(style or "")
        if match:
            self.set_color(match.group(1).strip())
        super().setStyleSheet("background: transparent; border: none;")

    def trigger_pulse(self) -> bool:
        """在可见且非减动效时播放单次 520ms OutCubic 扩散光环，结束后完全静止。"""
        self._pulse_anim.stop()
        self._pulse_progress = 0.0
        if not self.isVisible() or is_reduced_motion_enabled():
            self._pulsing = False
            self.update()
            return False
        self._pulsing = True
        self._pulse_anim.setDuration(520)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.start()
        self.update()
        return True

    def stop_pulse(self) -> None:
        self._pulse_anim.stop()
        if self._pulsing or self._pulse_progress != 0.0:
            self._on_pulse_finished()

    def _on_pulse_step(self, value: object) -> None:
        self._pulse_progress = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_pulse_finished(self) -> None:
        self._pulsing, self._pulse_progress = False, 0.0
        self.update()

    def hideEvent(self, event) -> None:
        self.stop_pulse()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        if self._pulsing:
            t = self._pulse_progress
            ring_alpha = max(0, min(255, int(round(160.0 * (1.0 - t)))))
            if ring_alpha > 0:
                ring_color = QColor(self._dot_color)
                ring_color.setAlpha(ring_alpha)
                painter.setPen(QPen(ring_color, 1.6 - 0.8 * t))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(center, 4.0 + 3.4 * t, 4.0 + 3.4 * t)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._dot_color)
        painter.drawEllipse(center, 4.0, 4.0)
        painter.end()


STAGE_ICONS = ("stage_origin", "stage_edit", "stage_drill", "stage_set", "stage_pnl", "stage_export")
_GROUP_ICONS = dict(zip(GROUP_ORDER, STAGE_ICONS))
_PIN_NAMES = {
    "prepare_origin": "整理", "tidy_outline": "外形", "zero_point": "归零", "build_profile": "Profile",
    "construct_pads": "转PAD", "select_pad": "选PAD", "analyze_width_spacing": "原线距", "delete_plus_layers": "删+++",
    "copy_edit": "建单片", "makedwg": "单体图", "makedwg_smt": "贴片图", "output_tgz": "TGZ", "output_dxf": "DXF",
    "output_gerber": "GBR", "output_drl": "钻带", "stretch_edge": "拉边", "align_frame": "模板框",
    "add_mark_smt": "MARK", "fengbian_set": "SET边", "fengbian_pnl": "PNL边", "fengbian_mesh_pnl": "网格边",
    "fengbian_vent_pnl": "排气边", "fengbian_complex": "复杂边", "gold_area": "金面积", "slot_add_one": "槽刀",
    "delete_dup_hole": "删重孔", "drill_resize": "孔取整", "line_check": "线距", "linear_separate": "线性铜",
    "surface_separate": "面铜", "copper_to_mesh": "转网格", "mesh_to_copper": "转铜皮", "fill_gap": "填间隙",
    "smooth_copper": "平滑", "char_edit": "字符", "impedance_adjust": "阻抗线",
}


def _glyph(button, name, size, color):
    return render_vector_pixmap(name, size, color, stroke_width=1.5, dpr=button.devicePixelRatioF())


def _dot(painter, x, y, radius):
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(COLORS.brand_accent))
    painter.drawEllipse(QPointF(x, y), radius, radius)


def _face(button, painter, background, border=None, radius=RADII.control):
    if button.hasFocus() and button.property("tabFocus"):
        border = COLORS.brand_primary
    painter.setPen(QPen(QColor(border), 1) if border else Qt.NoPen)
    painter.setBrush(background)
    painter.drawRoundedRect(QRectF(button.rect()).adjusted(.5, .5, -.5, -.5), radius, radius)


class _DockPressButton(PressAnimationMixin, QPushButton):
    """跟随 Qt 的实际按下状态，仅对绘制内容做中心缩放。"""

    def __init__(self, label, parent=None):
        super().__init__(label, parent)
        self._init_press_animation()
        self._press_down = False
        self.pressed.connect(self._sync_press_state)
        self.released.connect(self._sync_press_state)

    def _sync_press_state(self) -> None:
        down = bool(self.isEnabled() and self.isDown())
        if down != self._press_down:
            self._press_down = down
            self._animate_press(down)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        self._sync_press_state()

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._sync_press_state()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._sync_press_state()

    def keyPressEvent(self, event):
        super().keyPressEvent(event)
        self._sync_press_state()

    def keyReleaseEvent(self, event):
        super().keyReleaseEvent(event)
        self._sync_press_state()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._sync_press_state()

    def changeEvent(self, event):
        super().changeEvent(event)
        self._sync_press_state()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._press_track.stop(self)
        self._press_t = 0.0
        self._press_down = False

    def _apply_press_transform(self, painter: QPainter) -> float:
        t = max(0.0, min(1.0, float(self._press_t)))
        if t > 1e-3:
            x, y = self.width() / 2.0, self.height() / 2.0
            scale = 1.0 - (1.0 - MOTION.press_scale) * t
            painter.translate(x, y)
            painter.scale(scale, scale)
            painter.translate(-x, -y)
        return t


class _StageButton(_DockPressButton):
    """浏览、目标 Step 和已有窗口三种状态彼此独立。"""

    def __init__(self, label, icon_name, parent=None):
        super().__init__(label, parent)
        self.icon_name = icon_name
        self.selected = self.live = self.running = False
        self.setFixedSize(54, 50)
        self.setCursor(Qt.PointingHandCursor)

    def set_state(self, selected, live, running):
        if (self.selected, self.live, self.running) != (selected, live, running):
            self.selected, self.live, self.running = selected, live, running
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        press_t = self._apply_press_transform(painter)
        center = self.width() // 2
        if self.selected:
            _face(self, painter, lerp_color(COLORS.bg_selected, COLORS.brand_primary, 0.10 * press_t))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.brand_primary))
            h = 26.0 * (1.0 - 0.15 * press_t)
            painter.drawRoundedRect(QRectF(0, (self.height() - h) / 2, 3, h), 1.5, 1.5)
        else:
            bg = QColor(COLORS.bg_selected)
            bg.setAlpha(0)
            _face(self, painter, lerp_color(COLORS.bg_hover if self.underMouse() else bg, COLORS.bg_selected, press_t))
        fg = COLORS.brand_fg if self.selected else COLORS.text_secondary
        painter.drawPixmap(center - 9, 6, _glyph(self, self.icon_name, 18, fg))
        font = self.font()
        font.setPixelSize(FONTS.small_size)
        font.setBold(self.selected)
        painter.setFont(font)
        painter.setPen(QColor(fg))
        painter.drawText(0, 25, self.width(), 21, Qt.AlignCenter, self.text())
        if self.live:
            _dot(painter, center + painter.fontMetrics().horizontalAdvance(self.text()) / 2 + SPACING.xs, 36, 2)
        if self.running:
            _dot(painter, center + 12, 6, 3)
        painter.end()


class _ToolButton(_DockPressButton):
    """磁贴、主操作、单步及固定槽统一使用单个自绘按钮。"""

    def __init__(self, spec: DockToolItem, parent: Optional[QWidget] = None, kind="tile") -> None:
        tool = spec
        super().__init__(_PIN_NAMES.get(tool.tool_id, tool.name) if kind == "pin" else tool.name, parent)
        self.kind = kind
        self.direct = tool.tool_id == "select_pad" or tool.tool_id.startswith("fengbian_")
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tool = tool
        self._hovered = self._opened = self._loading = False
        self._bar_height = 14.0
        self.setProperty("variant", "toolItem")
        self.setProperty("hovered", "false")
        self.setEnabled(tool.enabled)
        self.setCursor(QCursor(Qt.PointingHandCursor if tool.enabled else Qt.ArrowCursor))
        # 单片有八行磁贴，矮屏显示反馈条时允许收至单步按钮高度。
        self.setMinimumHeight(30)
        self.setMaximumHeight(30 if kind in ("single", "pin") else 38)
        self.setToolTip("\n".join(p for p in (f"{tool.name} {tool.badge}".strip(), tool.description) if p))

        self.setAccessibleName(tool.name)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._timer = None
        self._elapsed = QElapsedTimer()
        self._accent_bar = _ToolPart(self, "bar")
        self._name_lbl = _ToolPart(self, "name")
        self._open_dot = _ToolPart(self, "dot")
        self._loading_lbl = _ToolPart(self, "loading")
        self._bar_anim = QVariantAnimation(self)
        self._bar_anim.setDuration(MOTION.fast)
        self._bar_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bar_anim.valueChanged.connect(self._on_bar_height)

    def _title_font(self):
        font = self.font()
        small = self.kind in ("single", "pin") or self.tool.tool_id == "add_mark_smt"
        font.setPixelSize(FONTS.small_size if small else FONTS.body_size)
        font.setBold(self.kind == "primary")
        # 部分离屏平台将拉丁字符回退为全角字形，按实际字宽适配，不省略工具名。
        width = self._text_rect.width()
        advance = QFontMetrics(font).horizontalAdvance(self.text())
        if 0 < width < advance:
            font.setPixelSize(max(1, font.pixelSize() * width // advance))
        return font

    def _title_metrics(self):
        return QFontMetrics(self._title_font())

    def sizeHint(self):
        return QSize(0, self.maximumHeight())

    def minimumSizeHint(self):
        return QSize(0, self.minimumHeight())

    @property
    def _text_rect(self):
        left = SPACING.xs
        right = SPACING.xs
        if self.kind == "pin":
            left += 16
            right += SPACING.xs
        return self.rect().adjusted(left, 0, -right, 0)

    def set_running(self, running):
        self.set_runtime_state(opened=running, loading=self._loading)

    def set_loading(self, loading):
        self.set_runtime_state(opened=self._opened, loading=loading)

    def _sync_timer(self):
        if self._loading and self.isVisible() and not is_reduced_motion_enabled():
            if self._timer is None:
                self._timer = QTimer(self)
                self._timer.setTimerType(Qt.PreciseTimer)
                self._timer.timeout.connect(self._tick_spinner)
            if not self._timer.isActive():
                self._elapsed.start()
                self._timer.start(16)
        elif self._timer:
            self._timer.stop()

    def _tick_spinner(self):
        self._sync_timer()
        if self._press_t > 1e-3:
            self.update()
        else:
            self.update(self._indicator_rect())

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event):
        if self._timer:
            self._timer.stop()
        super().hideEvent(event)

    def _target_bar_height(self) -> int:
        return 20 if (self._hovered or self._opened) else 14

    def set_runtime_state(self, *, opened: bool = False, loading: bool = False) -> None:
        state = bool(self.tool.enabled and opened), bool(self.tool.enabled and loading)
        if state == (self._opened, self._loading):
            return
        self._opened, self._loading = state
        self._sync_timer()
        self.update()
        self._animate_bar(self._target_bar_height())

    def _on_bar_height(self, value: object) -> None:
        h = max(8.0, min(22.0, float(value)))
        if abs(h - self._bar_height) > 1e-3:
            self._bar_height = h
            self.update()

    def _animate_bar(self, target_h: int) -> None:
        self._bar_anim.stop()
        if self._bar_height == target_h:
            return
        dur = motion_duration(MOTION.fast) if self.isVisible() else 0
        if dur > 0:
            self._bar_anim.setDuration(dur)
            self._bar_anim.setStartValue(float(self._bar_height))
            self._bar_anim.setEndValue(float(target_h))
            self._bar_anim.start()
        else:
            self._bar_height = float(target_h)
            self.update()

    def _right_indicator_x(self) -> int:
        return max(0, self.width() - 16 - SPACING.xs)

    def _uses_centered_spinner(self) -> bool:
        if self.kind == "pin":
            return False
        rect = self._text_rect
        advance = self._title_metrics().horizontalAdvance(self.text())
        text_right = rect.x() + (rect.width() + advance) / 2.0
        spinner_left = self._right_indicator_x() + 2  # paint_spinner 的圆环内缩
        return text_right + SPACING.xs > spinner_left

    def _indicator_rect(self):
        if self.kind == "pin":
            x = SPACING.xs
        elif self._loading and self._uses_centered_spinner():
            x = (self.width() - 16) // 2
        else:
            x = self._right_indicator_x()
        return QRect(x, self.height() // 2 - 8, 16, 16)

    def _paint_face(self, painter, press_t):
        primary = self.kind == "primary"
        base = COLORS.bg_selected if primary else COLORS.bg_header_tint if self.kind == "single" else COLORS.bg_surface
        progress = max(0.0, (self._bar_height - 14) / 6)
        bg = lerp_color(base, COLORS.bg_hover, progress)
        if primary:
            bg = lerp_color(bg, COLORS.brand_primary, 0.12 * press_t)
        else:
            bg = lerp_color(bg, COLORS.bg_selected, press_t)
        border = COLORS.border_brand if primary or self._opened else COLORS.border
        border = lerp_color(border, COLORS.border_brand, press_t)
        radius = min(RADII.pill, self.height() // 2) if self.kind == "single" else RADII.control
        _face(self, painter, bg, border, radius)
        if progress and self.kind != "single":
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.brand_primary))
            h = progress * 20.0 * (1.0 - 0.15 * press_t)
            painter.drawRoundedRect(QRectF(0, (self.height() - h) / 2, 3, h), 1.5, 1.5)

    def _paint_indicator(self, painter):
        indicator = self._indicator_rect()
        if self._loading:
            painter.translate(indicator.topLeft())
            moving = self._timer and self._timer.isActive()
            paint_spinner(painter, self._elapsed.elapsed() * .48 if moving else 0)
            return
        if self.kind == "pin":
            icon = _GROUP_ICONS.get(self.tool.group, "pin")
            painter.drawPixmap(indicator.x() + 1, indicator.y() + 1, _glyph(self, icon, 14, COLORS.brand_fg))
        if self._opened:
            _dot(painter, self.width() - 7, 6, 3)
        elif self.direct:
            painter.setOpacity(.7)
            painter.drawPixmap(self.width() - 12, 2, _glyph(self, "bolt", 10, COLORS.text_muted))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        press_t = self._apply_press_transform(painter)
        self._paint_face(painter, press_t)
        painter.setFont(self._title_font())
        fg = COLORS.text_secondary if self.kind == "single" else COLORS.text_primary
        if self.kind == "primary" or self._hovered:
            fg = COLORS.brand_fg
        painter.setPen(QColor(fg if self.isEnabled() else COLORS.text_muted))
        if not (self._loading and self._uses_centered_spinner()):
            painter.drawText(self._text_rect, Qt.AlignCenter, self.text())
        self._paint_indicator(painter)
        painter.end()

    def _set_hovered(self, hovered):
        if self.tool.enabled and self._hovered != hovered:
            self._hovered = hovered
            self.setProperty("hovered", "true" if hovered else "false")
            self.update()
            self._animate_bar(self._target_bar_height())

    def enterEvent(self, event):
        filt = scroll_filter_for(self)
        if filt and filt.is_scrolling():
            filt.defer_hover(self)
        else:
            self._set_hovered(True)
        super().enterEvent(event)

    def mouseMoveEvent(self, event):
        if not self._hovered and event.source() == Qt.MouseEventNotSynthesized:
            self._set_hovered(True)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._set_hovered(False)
        super().leaveEvent(event)
