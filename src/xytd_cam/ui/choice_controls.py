"""开关、分段选择器及可整行切换的选项。"""

from __future__ import annotations

import math
from typing import Any, Callable, List, Optional, Sequence, Tuple

from PyQt5.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .liquid_theme import get_theme_manager
from .tokens import COLORS, FONTS, MOTION, RADII, SPACING
from .window_effects import lerp_color, motion_duration


class AnimatedSwitch(QWidget):
    """抗锯齿自绘弹性滑块开关（OutBack 轻过冲 + Squash & Stretch 圆球微拉伸，支持独立松手切换与键盘操作）。"""

    toggled = pyqtSignal(bool)
    clicked = pyqtSignal()

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None, *, interactive: bool = True) -> None:
        super().__init__(parent)
        self._checked, self._interactive, self._hovered, self._pressed = bool(checked), bool(interactive), False, False
        self._pos, self._press_t = (1.0 if self._checked else 0.0), 0.0
        self.setFixedSize(40, 22)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setFocusPolicy(Qt.TabFocus if self._interactive else Qt.NoFocus)
        if not self._interactive:
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(MOTION.normal)
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(1.05)
        self._anim.setEasingCurve(curve)
        self._anim.valueChanged.connect(self._on_anim_value)
        self._press_anim = QVariantAnimation(self)
        self._press_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._press_anim.valueChanged.connect(self._on_press_value)
        get_theme_manager().subscribe(self, "_on_theme_changed")

    def _on_theme_changed(self, _theme: str) -> None:
        self.update()

    def _on_press_value(self, value: object) -> None:
        self._press_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _animate_press(self, pressed: bool) -> None:
        target = 1.0 if (pressed and self.isEnabled()) else 0.0
        self._press_anim.stop()
        dist = abs(target - self._press_t)
        dur = motion_duration(MOTION.micro, ratio=0.8 * dist, min_ms=50) if (self.isVisible() and dist > 0.001) else 0
        if dur > 0:
            self._press_anim.setDuration(dur)
            self._press_anim.setStartValue(self._press_t)
            self._press_anim.setEndValue(target)
            self._press_anim.start()
        else:
            self._press_t = target
            self.update()

    def set_pressed(self, pressed: bool) -> None:
        pressed = bool(pressed)
        if self._pressed != pressed:
            self._pressed = pressed
            self._animate_press(pressed)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.set_pressed(False)
        self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:
        if self._interactive and self.isEnabled() and event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._interactive and event.button() == Qt.LeftButton and self.isEnabled():
            self.set_pressed(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed:
            self.set_pressed(False)
            if self._interactive and event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.pos()):
                self.clicked.emit()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def _on_anim_value(self, value: object) -> None:
        self._pos = float(value)
        self.update()

    def is_checked(self) -> bool:
        return self._checked

    def set_checked(self, checked: bool, *, animate: bool = True) -> None:
        checked = bool(checked)
        if self._checked == checked:
            return
        self._checked = checked
        target = 1.0 if checked else 0.0
        self._anim.stop()
        dur = motion_duration(MOTION.normal, ratio=abs(target - self._pos), min_ms=85) if animate else 0
        if dur > 0:
            self._anim.setDuration(dur)
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._pos = target
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0
        en = self.isEnabled()
        off_color = COLORS.switch_off_hover if (self._hovered and en) else (COLORS.border_strong if en else COLORS.border)
        on_color = COLORS.brand_hover if (self._hovered and en) else (COLORS.brand_primary if en else COLORS.brand_disabled)
        t_color = max(0.0, min(1.0, self._pos))
        painter.setPen(Qt.NoPen)
        painter.setBrush(lerp_color(off_color, on_color, t_color))
        painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), r, r)

        # 卡通微拉伸（按住时平滑过渡或滑动中段圆球横向轻微拉长）
        knob_h = h - 6.0
        motion_stretch = 3.2 * math.sin(math.pi * t_color) if 0.02 < t_color < 0.98 else 0.0
        press_stretch = 3.5 * max(0.0, min(1.0, self._press_t)) if en else 0.0
        knob_w = knob_h + max(motion_stretch, press_stretch)
        travel = max(0.0, (w - 6.0) - knob_w)
        knob_x = max(2.2, min(w - 2.2 - knob_w, 3.0 + travel * max(-0.06, min(1.06, self._pos))))
        painter.setBrush(QColor(0, 0, 0, 32))
        painter.drawRoundedRect(QRectF(knob_x, 4.0, knob_w, knob_h), knob_h / 2.0, knob_h / 2.0)
        painter.setBrush(QColor(COLORS.switch_knob))
        painter.drawRoundedRect(QRectF(knob_x, 3.0, knob_w, knob_h), knob_h / 2.0, knob_h / 2.0)
        painter.end()


class SegmentedControl(QFrame):
    """分段切换器，文字位置固定，滑块平滑减速，首次渲染无入场动画。"""

    changed = pyqtSignal(object)

    def __init__(self, items: Sequence[Tuple[str, Any]], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setProperty("segmentedShell", True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._items: List[Tuple[str, Any]] = list(items)
        self._buttons: List[QPushButton] = []
        self._index, self._pill_x, self._pill_w, self._pill_initialized = 0, 3.0, 0.0, False
        self._btn_color_cache: List[str] = []
        self._slide_anim = QVariantAnimation(self)
        self._slide_anim.setDuration(150)
        self._slide_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._slide_anim.valueChanged.connect(self._on_slide_step)
        self._slide_anim.finished.connect(self._on_slide_finished)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)
        for idx, (label, _data) in enumerate(self._items):
            btn = QPushButton(label, self)
            btn.setProperty("variant", "segment"); btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(lambda _checked=False, i=idx: self.setCurrentIndex(i))
            layout.addWidget(btn, 1)
            self._buttons.append(btn)
            self._btn_color_cache.append("")
        self._sync_styles()
        get_theme_manager().subscribe(self, "_on_theme_changed")

    def _on_theme_changed(self, _theme: str) -> None:
        if self._slide_anim.state() == QVariantAnimation.Running and self.isEnabled():
            self._sync_slide_text_colors()
        else:
            self._clear_button_color_overrides()
            self._sync_styles()
        self.update()

    def _clear_button_color_overrides(self) -> None:
        for idx, btn in enumerate(self._buttons):
            if self._btn_color_cache[idx]:
                self._btn_color_cache[idx] = ""
                btn.setStyleSheet("")

    def _sync_slide_text_colors(self) -> None:
        if not self.isEnabled() or self._pill_w <= 0.0:
            self._clear_button_color_overrides()
            return
        pill_left, pill_right = self._pill_x, self._pill_x + self._pill_w
        for idx, btn in enumerate(self._buttons):
            geo = btn.geometry()
            bw = float(geo.width())
            if bw <= 0.0:
                continue
            overlap = max(0.0, min(1.0, (min(pill_right, float(geo.x()) + bw) - max(pill_left, float(geo.x()))) / bw))
            color_hex = lerp_color(COLORS.text_secondary, COLORS.brand_fg, overlap).name()
            if self._btn_color_cache[idx] != color_hex:
                self._btn_color_cache[idx] = color_hex
                btn.setStyleSheet(f"color: {color_hex};")

    def _on_slide_step(self, value: object) -> None:
        if isinstance(value, QRectF):
            self._pill_x, self._pill_w = value.x(), value.width()
            self._sync_slide_text_colors()
            self.update()

    def _on_slide_finished(self) -> None:
        self._clear_button_color_overrides()
        self.update()

    def _target_pill_rect(self) -> QRectF:
        geo = self._buttons[self._index].geometry() if 0 <= self._index < len(self._buttons) else None
        return QRectF(geo) if (geo is not None and geo.width() > 0) else QRectF()

    def _snap_pill(self, target: QRectF) -> None:
        self._slide_anim.stop()
        self._pill_x, self._pill_w = target.x(), target.width()
        self._pill_initialized = True
        self._clear_button_color_overrides()
        self.update()

    def _sync_pill(self, *, animate: bool) -> None:
        target = self._target_pill_rect()
        if target.width() <= 0:
            return
        if not animate or not self._pill_initialized:
            self._snap_pill(target)
            return
        cur_w = self._pill_w if self._pill_w > 0.0 else target.width()
        steps = abs((target.x() + target.width() / 2.0) - (self._pill_x + cur_w / 2.0)) / max(1.0, target.width())
        ratio = steps if steps <= 1.0 else min(1.3, 1.0 + 0.15 * (steps - 1.0))
        dur = motion_duration(150, ratio=ratio, min_ms=70) if steps > 0.01 else 0
        if dur <= 0:
            self._snap_pill(target)
            return
        self._slide_anim.stop()
        self._slide_anim.setDuration(dur)
        self._slide_anim.setStartValue(QRectF(self._pill_x, target.y(), cur_w, target.height()))
        self._slide_anim.setEndValue(target)
        self._sync_slide_text_colors()
        self._slide_anim.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_pill(animate=False)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_pill(animate=False)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        target = self._target_pill_rect()
        if target.width() <= 0:
            return
        if not self._pill_initialized:
            self._pill_x, self._pill_w, self._pill_initialized = target.x(), target.width(), True
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        x = max(2.0, min(float(self.width()) - max(0.0, self._pill_w) - 2.0, self._pill_x))
        rect = QRectF(x, target.y(), max(0.0, self._pill_w), max(0.0, target.height()))
        painter.setPen(QPen(QColor(COLORS.border_strong), 1.0) if self.isEnabled() else Qt.NoPen)
        painter.setBrush(QColor(COLORS.bg_surface if self.isEnabled() else COLORS.bg_canvas))
        painter.drawRoundedRect(QRectF(rect.x() + 0.5, rect.y() + 0.5, max(0.0, rect.width() - 1.0), max(0.0, rect.height() - 1.0)), float(RADII.badge), float(RADII.badge))
        painter.end()

    def currentIndex(self) -> int:
        return self._index

    def currentData(self) -> Any:
        return self._items[self._index][1] if 0 <= self._index < len(self._items) else None

    def setItemText(self, index: int, text: str) -> None:
        if 0 <= index < len(self._buttons):
            self._items[index] = (text, self._items[index][1])
            self._buttons[index].setText(text)

    def setCurrentIndex(self, index: int, *, animate: bool = True, emit_signal: bool = True) -> None:
        if not (0 <= index < len(self._items)) or index == self._index:
            return
        self._index = index
        self._sync_styles()
        self._sync_pill(animate=animate and self.isVisible())
        if emit_signal:
            self.changed.emit(self._items[index][1])

    def setCurrentData(self, value: Any, *, animate: bool = True, emit_signal: bool = True) -> None:
        for idx, (_label, data) in enumerate(self._items):
            if data == value:
                self.setCurrentIndex(idx, animate=animate, emit_signal=emit_signal)
                return

    def clearSelection(self) -> None:
        """清除当前分段选中态（用于自定义覆盖态）。"""
        self._slide_anim.stop()
        self._index = -1
        self._pill_initialized = False
        self._sync_styles()
        self.update()

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        if not enabled:
            self._clear_button_color_overrides()
        for btn in self._buttons:
            btn.setEnabled(enabled)
        self.update()

    def _sync_styles(self) -> None:
        if self._slide_anim.state() != QVariantAnimation.Running:
            self._clear_button_color_overrides()
        for idx, btn in enumerate(self._buttons):
            btn.setProperty("active", "true" if idx == self._index else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)


class ToggleOptionRow(QFrame):
    """可整行点击切换的滑块开关行（右侧配平滑滑块 AnimatedSwitch，低频说明折入 tooltip）。"""

    def __init__(
        self, title: str, subtitle: str = "", *, checked: bool = False,
        tooltip: str = "", on_change: Optional[Callable[[bool], None]] = None, parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._checked, self._enabled, self._hovered, self._pressed = checked, True, False, False
        self._on_change = on_change
        self.setObjectName("toggleOpt")
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        if tooltip:
            self.setToolTip(tooltip)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm); row.setSpacing(SPACING.sm)
        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0); text_col.setSpacing(2)
        self._title = QLabel(title, self)
        self._title.setStyleSheet(f"font-weight: 600; color: {COLORS.text_primary}; background: transparent;")
        text_col.addWidget(self._title)
        self._sub: Optional[QLabel] = QLabel(subtitle, self) if subtitle else None
        if self._sub is not None:
            self._sub.setProperty("role", "secondary")
            text_col.addWidget(self._sub)
        row.addLayout(text_col, 1)
        self._switch = AnimatedSwitch(checked=checked, parent=self, interactive=False)
        self._box = self._switch  # 兼容旧代码对 _box 的只读引用
        row.addWidget(self._switch, 0, Qt.AlignVCenter)
        init_bg = QColor(self._target_bg_color())
        self._bg_from, self._bg_to, self._bg_current = QColor(init_bg), QColor(init_bg), QColor(init_bg)
        self._bg_anim = QVariantAnimation(self)
        self._bg_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bg_anim.valueChanged.connect(self._on_bg_step)
        self._refresh(animate=False)
        get_theme_manager().subscribe(self, "_on_theme_changed")

    def sizeHint(self) -> QSize:
        hint = super().sizeHint(); return QSize(hint.width(), max(40, hint.height()))

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint(); return QSize(hint.width(), max(40, hint.height()))

    def _target_bg_color(self) -> str:
        if not self._enabled:
            return COLORS.bg_canvas
        if self._checked:
            return COLORS.bg_selected
        return COLORS.bg_hover if self._hovered else COLORS.bg_canvas

    def _on_bg_step(self, value: object) -> None:
        self._bg_current = lerp_color(self._bg_from, self._bg_to, float(value))
        self.update()

    def _sync_bg(self, *, animate: bool = True) -> None:
        target = QColor(self._target_bg_color())
        running = self._bg_anim.state() == QVariantAnimation.Running
        if running and self._bg_to == target:
            return
        if not running and self._bg_current == target:
            self.update()
            return
        self._bg_anim.stop()
        dur = motion_duration(MOTION.micro) if (animate and self.isVisible()) else 0
        if dur > 0:
            self._bg_from, self._bg_to = QColor(self._bg_current), QColor(target)
            self._bg_anim.setDuration(dur)
            self._bg_anim.setStartValue(0.0)
            self._bg_anim.setEndValue(1.0)
            self._bg_anim.start()
        else:
            self._bg_from = self._bg_to = self._bg_current = QColor(target)
            self.update()

    def _on_theme_changed(self, _theme: str) -> None:
        self._refresh_text_styles()
        self._sync_bg(animate=False)
        self._switch.update()
        self.update()

    def is_checked(self) -> bool:
        return self._checked

    def set_checked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self._switch.set_checked(self._checked, animate=True)
            self._sync_bg(animate=True)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.setEnabled(self._enabled)
        self._switch.setEnabled(self._enabled)
        cursor = QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor)
        self.setCursor(cursor)
        self._switch.setCursor(cursor)
        self._refresh_text_styles()
        self._sync_bg(animate=False)

    def _refresh_text_styles(self) -> None:
        self._title.setStyleSheet(f"font-weight: 600; color: {COLORS.text_primary if self._enabled else COLORS.text_muted}; background: transparent;")
        if self._sub is not None:
            self._sub.setStyleSheet(f"color: {COLORS.text_secondary if self._enabled else COLORS.text_muted}; background: transparent;")

    def _refresh(self, *, animate: bool = True) -> None:
        self._switch.set_checked(self._checked, animate=animate)
        self._refresh_text_styles()
        self._sync_bg(animate=animate)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if self._bg_anim.state() != QVariantAnimation.Running:
            self._bg_current = QColor(self._target_bg_color())
        focused = self.hasFocus() and self._enabled
        painter.setPen(QPen(QColor(COLORS.brand_primary), 2.0) if focused else Qt.NoPen)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0) if focused else QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        painter.setBrush(self._bg_current)
        painter.drawRoundedRect(rect, float(RADII.control), float(RADII.control))
        painter.end()

    def _trigger_toggle(self) -> None:
        if not self._enabled:
            return
        self._checked = not self._checked
        self._switch.set_checked(self._checked, animate=True)
        self._sync_bg(animate=True)
        if self._on_change is not None:
            self._on_change(self._checked)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._sync_bg(animate=True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = self._pressed = False
        self._switch.set_pressed(False)
        self._sync_bg(animate=True)
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:
        if self._enabled and event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self._trigger_toggle()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._enabled and event.button() == Qt.LeftButton:
            self._pressed = True
            self._switch.set_pressed(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        was_pressed, self._pressed = self._pressed, False
        self._switch.set_pressed(False)
        if was_pressed and self._enabled and event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._trigger_toggle()
            event.accept()
            return
        super().mouseReleaseEvent(event)
