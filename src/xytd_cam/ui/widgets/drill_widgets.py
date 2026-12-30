"""槽孔加量与钻孔补整共用的图层行。勾选区和预览区分别派发点击。"""

from __future__ import annotations

from typing import Optional, Union

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from xytd_cam.contracts import DrillResizeLayerInfo, SlotLayerInfo
from .dialog_prompts import InlineConfirmBar
from .layer_controls import _PoppingCheckMixin
from ..theme.tokens import COLORS, RADII, SPACING
from ..theme.window_effects import _ScalarTrack, lerp_color


class DrillConfirmMixin:
    def _build_confirm_bar(self) -> InlineConfirmBar:
        bar = self.confirm_bar = InlineConfirmBar(self)
        bar.cancelled.connect(self._cancel_confirm)
        self.confirm_badge = bar.badge
        self.confirm_label = bar.label
        self.btn_cancel_confirm = bar.btn_cancel
        return bar

    def _cancel_confirm(self) -> None:
        if not self._confirming:
            return
        self._confirming = False
        self.confirm_bar.clear_prompt()
        self._refresh_summary()


class DrillLayerCheckBox(_PoppingCheckMixin, QWidget):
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
        self._on_toggle = on_toggle
        self.setFixedSize(34, 34)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip(self.tooltip)

        self._init_press_animation()

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self._checked != checked:
            self._checked = checked
            self._animate_check(checked)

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
        self._paint_check(
            pop_t=self._pop_t, press_t=self._press_t, check_color=self.check_colors.switch_knob,
            hovered=self._hovered and (self.isEnabled() or self.hover_when_disabled),
        )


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

        row = QHBoxLayout(self)
        row.setContentsMargins(15, SPACING.xs, 10, SPACING.xs)
        row.setSpacing(6)
        self.check_box = self.check_type(info.name, checked, on_toggle, self)
        row.addWidget(self.check_box, 0, Qt.AlignVCenter)
        self.name_label = QLabel(info.name, self)
        self.name_label.setProperty("role", "mono")
        row.addWidget(self.name_label, 1)

    _preview_track = _ScalarTrack("preview", "_preview_t", 120)
    _checked_track = _ScalarTrack("checked", "_checked_t", 120)
    _hover_track = _ScalarTrack("hover", "_hover_t", 120)
    _preview_anim = property(_preview_track.animation)
    _checked_anim = property(_checked_track.animation)
    _hover_anim = property(_hover_track.animation)

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self.is_checked() != checked:
            self.check_box.set_checked(checked)
            self._checked_track.play(self, 1.0 if checked else 0.0)

    def is_checked(self) -> bool:
        return self.check_box.is_checked()

    def set_previewing(self, previewing: bool) -> None:
        previewing = bool(previewing)
        if self._previewing != previewing:
            self._previewing = previewing
            self._preview_track.play(self, 1.0 if previewing else 0.0)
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
        if not self._checked_track.running(self) and abs(self._checked_t - target_checked) > 0.001:
            self._checked_t = target_checked
        self.check_box.update()
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._hover_track.play(self, 1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._hover_track.play(self, 0.0)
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
