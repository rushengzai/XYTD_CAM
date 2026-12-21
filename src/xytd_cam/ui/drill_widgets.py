"""槽孔加量与钻孔补整共用的图层行。勾选区和预览区分别派发点击。"""

from __future__ import annotations

from typing import Optional, Union

from PyQt5.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from .contracts import DrillResizeLayerInfo, SlotLayerInfo
from .layer_controls import paint_animated_checkbox
from .tokens import COLORS, MOTION, RADII, SPACING
from .window_effects import lerp_color, motion_duration


class DrillLayerCheckBox(QWidget):
    """仅派发勾选请求，勾选状态由所在窗口同步。"""

    tooltip = ""
    check_colors = COLORS
    hover_when_disabled = False

    def __init__(self, layer_name: str, checked: bool, on_toggle, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._layer_name = layer_name
        self._checked = bool(checked)
        self._hovered = False
        self._pressed = False
        self._check_progress = 1.0 if self._checked else 0.0
        self._pop_t = 0.0
        self._press_t = 0.0
        self._on_toggle = on_toggle
        self.setFixedSize(34, 34)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip(self.tooltip)

        self._check_anim = QVariantAnimation(self)
        self._check_anim.setDuration(MOTION.normal)
        self._check_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._check_anim.valueChanged.connect(self._on_check_step)

        self._pop_anim = QVariantAnimation(self)
        self._pop_anim.setDuration(MOTION.panel)
        self._pop_anim.setEasingCurve(QEasingCurve.OutQuad)
        self._pop_anim.valueChanged.connect(self._on_pop_step)

        self._press_anim = QVariantAnimation(self)
        self._press_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._press_anim.valueChanged.connect(self._on_press_step)

    def _on_check_step(self, value: object) -> None:
        self._check_progress = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_pop_step(self, value: object) -> None:
        self._pop_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_press_step(self, value: object) -> None:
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

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self._checked != checked:
            self._checked = checked
            target = 1.0 if checked else 0.0
            self._check_anim.stop()
            self._pop_anim.stop()
            dur = (
                motion_duration(MOTION.normal, ratio=abs(target - self._check_progress), min_ms=70)
                if self.isVisible()
                else 0
            )
            if dur > 0:
                self._check_anim.setDuration(dur)
                self._check_anim.setStartValue(self._check_progress)
                self._check_anim.setEndValue(target)
                self._check_anim.start()
                if checked:
                    pop_dur = motion_duration(MOTION.panel, ratio=1.0, min_ms=100)
                    if pop_dur > 0:
                        self._pop_anim.setDuration(pop_dur)
                        self._pop_anim.setStartValue(0.0)
                        self._pop_anim.setEndValue(1.0)
                        self._pop_anim.start()
                    else:
                        self._pop_t = 0.0
            else:
                self._check_progress = target
                self._pop_t = 0.0
                self.update()

    def is_checked(self) -> bool:
        return self._checked

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
        self._animate_press(False)
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._pressed = True
            self._animate_press(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed:
            self._pressed = False
            self._animate_press(False)
            if event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.pos()):
                self._on_toggle(self._layer_name)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        enabled = self.isEnabled()
        hovered = self._hovered and (enabled or self.hover_when_disabled)
        paint_animated_checkbox(
            painter,
            float(self.width()) / 2.0,
            float(self.height()) / 2.0,
            progress=self._check_progress,
            pop_t=self._pop_t,
            press_t=self._press_t,
            hovered=hovered,
            enabled=enabled,
            check_color=self.check_colors.switch_knob,
        )
        painter.end()


class DrillLayerRow(QFrame):
    """共享名称、独立勾选区和预览高亮。各工具自行填充徽章并决定能否勾选。"""

    row_name = ""
    check_type = DrillLayerCheckBox

    def __init__(
        self,
        info: Union[DrillResizeLayerInfo, SlotLayerInfo],
        checked: bool,
        previewing: bool,
        on_toggle,
        on_preview,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.name = info.name
        self.info = info
        self._previewing = bool(previewing)
        self._hovered = False
        self._preview_t = 1.0 if self._previewing else 0.0
        self._checked_t = 1.0 if bool(checked) else 0.0
        self._hover_t = 0.0
        self._on_preview = on_preview
        self.setObjectName(self.row_name)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setMinimumHeight(34)

        self._preview_anim = QVariantAnimation(self)
        self._preview_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._preview_anim.valueChanged.connect(self._on_preview_step)

        self._checked_anim = QVariantAnimation(self)
        self._checked_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._checked_anim.valueChanged.connect(self._on_checked_step)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_step)

        row = QHBoxLayout(self)
        row.setContentsMargins(15, SPACING.xs, 10, SPACING.xs)
        row.setSpacing(6)
        self.check_box = self.check_type(info.name, checked, on_toggle, self)
        row.addWidget(self.check_box, 0, Qt.AlignVCenter)
        self.name_label = QLabel(info.name, self)
        self.name_label.setProperty("role", "mono")
        row.addWidget(self.name_label, 1)

    def _on_preview_step(self, value: object) -> None:
        self._preview_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_checked_step(self, value: object) -> None:
        self._checked_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_hover_step(self, value: object) -> None:
        self._hover_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _animate_state(self, anim: QVariantAnimation, attr: str, target: float) -> None:
        current = float(getattr(self, attr))
        anim.stop()
        dist = abs(target - current)
        dur = motion_duration(120, ratio=dist, min_ms=50) if (self.isVisible() and dist > 0.001) else 0
        if dur > 0:
            anim.setDuration(dur)
            anim.setStartValue(current)
            anim.setEndValue(target)
            anim.start()
        else:
            setattr(self, attr, target)
            self.update()

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self.is_checked() != checked:
            self.check_box.set_checked(checked)
            self._animate_state(self._checked_anim, "_checked_t", 1.0 if checked else 0.0)

    def is_checked(self) -> bool:
        return self.check_box.is_checked()

    def set_previewing(self, previewing: bool) -> None:
        previewing = bool(previewing)
        if self._previewing != previewing:
            self._previewing = previewing
            self._animate_state(self._preview_anim, "_preview_t", 1.0 if previewing else 0.0)
            self.check_box.update()

    def is_previewing(self) -> bool:
        return self._previewing

    def _can_check(self) -> bool:
        return True

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        self.check_box.setEnabled(enabled and self._can_check())
        self.update()

    def refresh_visuals(self) -> None:
        target_checked = 1.0 if self.is_checked() else 0.0
        if self._checked_anim.state() != QVariantAnimation.Running and abs(self._checked_t - target_checked) > 0.001:
            self._checked_t = target_checked
        self.check_box.update()
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._animate_state(self._hover_anim, "_hover_t", 1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._animate_state(self._hover_anim, "_hover_t", 0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._on_preview(self.name)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        p = max(0.0, min(1.0, self._preview_t))
        c = max(0.0, min(1.0, self._checked_t))
        hv = max(0.0, min(1.0, self._hover_t))

        bg_clear = QColor(COLORS.bg_hover)
        bg_clear.setAlpha(0)
        base_bg = lerp_color(bg_clear, COLORS.bg_hover, max(hv, p))
        bg_color = lerp_color(base_bg, COLORS.bg_selected, c)

        border_t = max(c, p)
        if border_t > 0.01:
            rect = QRectF(0.75, 0.75, max(1.0, w - 1.5), max(1.0, h - 1.5))
            border_c = lerp_color(COLORS.border_brand, COLORS.brand_fg, p)
            if border_t < 1.0:
                border_c.setAlpha(int(round(border_c.alpha() * border_t)))
            painter.setPen(QPen(border_c, 1.0 + 0.5 * p))
            painter.setBrush(bg_color)
            painter.drawRoundedRect(rect, float(RADII.badge), float(RADII.badge))
        elif bg_color.alpha() > 0:
            painter.setPen(Qt.NoPen)
            painter.setBrush(bg_color)
            painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), float(RADII.badge), float(RADII.badge))

        if border_t > 0.01:
            checked_h = min(18.0, max(12.0, h - 12.0))
            preview_h = min(22.0, max(14.0, h - 10.0))
            bar_h = (checked_h + (preview_h - checked_h) * p) * border_t
            if bar_h > 0.5:
                bar_c = lerp_color(COLORS.border_brand, COLORS.brand_fg, p)
                bar_c.setAlpha(int(round(bar_c.alpha() * border_t)))
                painter.setPen(Qt.NoPen)
                painter.setBrush(bar_c)
                painter.drawRoundedRect(QRectF(7.0, (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)
        painter.end()
