"""槽孔加量与钻孔补整共用的图层行。勾选区和预览区分别派发点击。"""

from __future__ import annotations

from typing import Optional, Union

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from .contracts import DrillResizeLayerInfo, SlotLayerInfo
from .tokens import COLORS, RADII, SPACING
from .window_utils import render_vector_pixmap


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
        self._on_toggle = on_toggle
        self.setFixedSize(34, 34)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip(self.tooltip)

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self._checked != checked:
            self._checked = checked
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
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed:
            self._pressed = False
            self.update()
            if event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.pos()):
                self._on_toggle(self._layer_name)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        side = 16.0 if self._pressed else 17.0
        x = (float(self.width()) - side) / 2.0
        y = (float(self.height()) - side) / 2.0
        box = QRectF(x, y, side, side)
        if self._checked:
            fill = COLORS.brand_hover if (self._hovered and self.isEnabled()) else COLORS.brand_primary
            painter.setPen(QPen(QColor(fill), 1.0))
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))
            check_pix = render_vector_pixmap("check", 12, self.check_colors.switch_knob, stroke_width=2.2)
            painter.drawPixmap(int(round(box.center().x() - 6.0)), int(round(box.center().y() - 6.0)), check_pix)
        else:
            enabled = self.isEnabled()
            border = COLORS.brand_primary if (self._hovered and enabled) else COLORS.border_strong
            highlight = self._hovered and (enabled or self.hover_when_disabled)
            painter.setPen(QPen(QColor(border), 1.2 if highlight else 1.0))
            painter.setBrush(QColor(COLORS.bg_surface))
            painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))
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

    def set_checked(self, checked: bool) -> None:
        if self.is_checked() != bool(checked):
            self.check_box.set_checked(checked)
            self.update()

    def is_checked(self) -> bool:
        return self.check_box.is_checked()

    def set_previewing(self, previewing: bool) -> None:
        if self._previewing != bool(previewing):
            self._previewing = bool(previewing)
            self.refresh_visuals()

    def is_previewing(self) -> bool:
        return self._previewing

    def _can_check(self) -> bool:
        return True

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        self.check_box.setEnabled(enabled and self._can_check())
        self.update()

    def refresh_visuals(self) -> None:
        self.check_box.update()
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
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
        rect = QRectF(0.75, 0.75, max(1.0, w - 1.5), max(1.0, h - 1.5))
        if self._previewing:
            bg = COLORS.bg_selected if self.is_checked() else COLORS.bg_hover
            painter.setPen(QPen(QColor(COLORS.brand_fg), 1.5))
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(rect, float(RADII.badge), float(RADII.badge))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.brand_fg))
            bar_h = min(22.0, max(14.0, h - 10.0))
            painter.drawRoundedRect(QRectF(7.0, (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)
        elif self.is_checked():
            painter.setPen(QPen(QColor(COLORS.border_brand), 1.0))
            painter.setBrush(QColor(COLORS.bg_selected))
            painter.drawRoundedRect(rect, float(RADII.badge), float(RADII.badge))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.border_brand))
            bar_h = min(18.0, max(12.0, h - 12.0))
            painter.drawRoundedRect(QRectF(7.0, (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)
        elif self._hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_hover))
            painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), float(RADII.badge), float(RADII.badge))
        painter.end()
