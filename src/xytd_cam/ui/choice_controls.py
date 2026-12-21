"""开关、分段选择器及可整行切换的选项。"""

from __future__ import annotations

import math
from typing import Any, Callable, List, Optional, Sequence, Tuple

from PyQt5.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .liquid_theme import get_theme_manager
from .tokens import COLORS, FONTS, RADII, SPACING


class AnimatedSwitch(QWidget):
    """抗锯齿自绘弹性滑块开关（OutBack 轻过冲 + Squash & Stretch 圆球微拉伸，支持独立松手切换与键盘操作）。"""

    toggled = pyqtSignal(bool)
    clicked = pyqtSignal()

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None, *, interactive: bool = True) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._interactive = bool(interactive)
        self._hovered = False
        self._pressed = False
        self._pos = 1.0 if self._checked else 0.0
        self.setFixedSize(40, 22)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        if self._interactive:
            self.setFocusPolicy(Qt.TabFocus)
        else:
            self.setFocusPolicy(Qt.NoFocus)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(185)
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(1.05)
        self._anim.setEasingCurve(curve)
        self._anim.valueChanged.connect(self._on_anim_value)

    def set_pressed(self, pressed: bool) -> None:
        pressed = bool(pressed)
        if self._pressed != pressed:
            self._pressed = pressed
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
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
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed:
            self._pressed = False
            self.update()
            if (
                self._interactive
                and event.button() == Qt.LeftButton
                and self.isEnabled()
                and self.rect().contains(event.pos())
            ):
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
        if animate:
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
        off_color = COLORS.switch_off_hover if (self._hovered and self.isEnabled()) else (
            COLORS.border_strong if self.isEnabled() else COLORS.border
        )
        on_color = COLORS.brand_hover if (self._hovered and self.isEnabled()) else (
            COLORS.brand_primary if self.isEnabled() else COLORS.brand_disabled
        )
        off_c = QColor(off_color)
        on_c = QColor(on_color)
        t_color = max(0.0, min(1.0, self._pos))
        track = QColor(
            int(off_c.red() + (on_c.red() - off_c.red()) * t_color),
            int(off_c.green() + (on_c.green() - off_c.green()) * t_color),
            int(off_c.blue() + (on_c.blue() - off_c.blue()) * t_color),
        )
        painter.setPen(Qt.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), r, r)

        # 卡通微拉伸（按住时或滑动中段圆球横向轻微拉长）
        knob_h = h - 6.0
        motion_stretch = 3.2 * math.sin(math.pi * t_color) if 0.02 < t_color < 0.98 else 0.0
        press_stretch = 3.5 if (self._pressed and self.isEnabled()) else 0.0
        knob_w = knob_h + max(motion_stretch, press_stretch)
        travel = max(0.0, (w - 6.0) - knob_w)
        pos_clamped = max(-0.06, min(1.06, self._pos))
        knob_x = max(2.2, min(w - 2.2 - knob_w, 3.0 + travel * pos_clamped))

        # 柔底影 + 纯净滑块球体
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 32))
        painter.drawRoundedRect(QRectF(knob_x, 4.0, knob_w, knob_h), knob_h / 2.0, knob_h / 2.0)
        painter.setBrush(QColor(COLORS.switch_knob))
        painter.drawRoundedRect(QRectF(knob_x, 3.0, knob_w, knob_h), knob_h / 2.0, knob_h / 2.0)
        painter.end()


class SegmentedControl(QFrame):
    """分段切换器，文字位置固定，滑块平滑减速，首次渲染无入场动画。"""

    changed = pyqtSignal(object)

    def __init__(
        self,
        items: Sequence[Tuple[str, Any]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("segmentedShell", True)
        self._items: List[Tuple[str, Any]] = list(items)
        self._buttons: List[QPushButton] = []
        self._index = 0
        self._pill_x = 3.0
        self._pill_w = 0.0
        self._pill_initialized = False

        self._slide_anim = QVariantAnimation(self)
        self._slide_anim.setDuration(160)
        self._slide_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._slide_anim.valueChanged.connect(self._on_slide_step)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)

        for idx, (label, _data) in enumerate(self._items):
            btn = QPushButton(label, self)
            btn.setProperty("variant", "segment")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(lambda _checked=False, i=idx: self.setCurrentIndex(i))
            layout.addWidget(btn, 1)
            self._buttons.append(btn)
        self._sync_styles()

    def _on_slide_step(self, value: object) -> None:
        rect = value
        if isinstance(rect, QRectF):
            self._pill_x = rect.x()
            self._pill_w = rect.width()
            self.update()

    def _target_pill_rect(self) -> QRectF:
        if 0 <= self._index < len(self._buttons):
            geo = self._buttons[self._index].geometry()
            if geo.width() > 0:
                return QRectF(geo)
        return QRectF()

    def _sync_pill(self, *, animate: bool) -> None:
        target = self._target_pill_rect()
        if target.width() <= 0:
            return
        if not animate or not self._pill_initialized:
            self._slide_anim.stop()
            self._pill_x = target.x()
            self._pill_w = target.width()
            self._pill_initialized = True
            self.update()
            return
        start = QRectF(self._pill_x, target.y(), self._pill_w or target.width(), target.height())
        self._slide_anim.stop()
        self._slide_anim.setStartValue(start)
        self._slide_anim.setEndValue(target)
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
            self._pill_x = target.x()
            self._pill_w = target.width()
            self._pill_initialized = True
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        x = max(2.0, min(float(self.width()) - max(0.0, self._pill_w) - 2.0, self._pill_x))
        rect = QRectF(x, target.y(), max(0.0, self._pill_w), max(0.0, target.height() - 1.5))
        bg_c = COLORS.bg_surface if self.isEnabled() else COLORS.bg_canvas
        painter.setPen(Qt.NoPen)
        if self.isEnabled():
            painter.setBrush(QColor(COLORS.key_ledge))
            painter.drawRoundedRect(QRectF(rect.x(), rect.y() + 1.5, rect.width(), rect.height()), 7.0, 7.0)
        painter.setBrush(QColor(bg_c))
        painter.drawRoundedRect(rect, 7.0, 7.0)
        painter.end()

    def currentIndex(self) -> int:
        return self._index

    def currentData(self) -> Any:
        if 0 <= self._index < len(self._items):
            return self._items[self._index][1]
        return None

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

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        for btn in self._buttons:
            btn.setEnabled(enabled)
        self.update()

    def _sync_styles(self) -> None:
        for idx, btn in enumerate(self._buttons):
            btn.setProperty("active", "true" if idx == self._index else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)


class ToggleOptionRow(QFrame):
    """可整行点击切换的滑块开关行（右侧配平滑滑块 AnimatedSwitch，低频说明折入 tooltip）。"""

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        *,
        checked: bool = False,
        tooltip: str = "",
        on_change: Optional[Callable[[bool], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._checked = checked
        self._enabled = True
        self._hovered = False
        self._on_change = on_change
        self.setObjectName("toggleOpt")
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.setMinimumHeight(40)
        if tooltip:
            self.setToolTip(tooltip)

        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        row.setSpacing(SPACING.sm)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self._title = QLabel(title, self)
        self._title.setStyleSheet(
            f"font-weight: 600; color: {COLORS.text_primary}; background: transparent;"
        )
        text_col.addWidget(self._title)

        if subtitle:
            self._sub: Optional[QLabel] = QLabel(subtitle, self)
            self._sub.setProperty("role", "muted")
            text_col.addWidget(self._sub)
        else:
            self._sub = None
        row.addLayout(text_col, 1)

        self._switch = AnimatedSwitch(checked=checked, parent=self, interactive=False)
        self._box = self._switch  # 兼容旧代码对 _box 的只读引用
        self._pressed = False
        row.addWidget(self._switch, 0, Qt.AlignVCenter)

        self._refresh(animate=False)
        get_theme_manager().theme_changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, _theme: str) -> None:
        self._refresh_text_styles()
        self._switch.update()
        self.update()

    def is_checked(self) -> bool:
        return self._checked

    def set_checked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self._switch.set_checked(self._checked, animate=True)
            self.update()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.setEnabled(self._enabled)
        self._switch.setEnabled(self._enabled)
        self.setCursor(QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor))
        self._switch.setCursor(QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor))
        self._refresh_text_styles()
        self.update()

    def _refresh_text_styles(self) -> None:
        title_color = COLORS.text_primary if self._enabled else COLORS.text_muted
        self._title.setStyleSheet(
            f"font-weight: 600; color: {title_color}; background: transparent;"
        )
        if self._sub is not None:
            self._sub.setStyleSheet(
                f"font-size: {FONTS.small_size}px; color: {COLORS.text_muted}; background: transparent;"
            )

    def _refresh(self, *, animate: bool = True) -> None:
        self._switch.set_checked(self._checked, animate=animate)
        self._refresh_text_styles()
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self._enabled:
            bg = COLORS.bg_canvas
        elif self._checked:
            bg = COLORS.bg_selected
        elif self._hovered:
            bg = COLORS.bg_hover
        else:
            bg = COLORS.bg_canvas

        if self.hasFocus() and self._enabled:
            pen_w = 2.0
            painter.setPen(QPen(QColor(COLORS.brand_primary), pen_w))
            rect = QRectF(pen_w / 2.0, pen_w / 2.0, self.width() - pen_w, self.height() - pen_w)
        else:
            painter.setPen(Qt.NoPen)
            rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, float(RADII.control), float(RADII.control))
        painter.end()

    def _trigger_toggle(self) -> None:
        if not self._enabled:
            return
        self._checked = not self._checked
        self._switch.set_checked(self._checked, animate=True)
        self.update()
        if self._on_change is not None:
            self._on_change(self._checked)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
        self._switch.set_pressed(False)
        self.update()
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
        was_pressed = self._pressed
        self._pressed = False
        self._switch.set_pressed(False)
        if was_pressed and self._enabled and event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._trigger_toggle()
            event.accept()
            return
        super().mouseReleaseEvent(event)
