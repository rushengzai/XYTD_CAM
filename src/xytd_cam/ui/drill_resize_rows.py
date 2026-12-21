"""取整窗口的图层行、刀具选择框和预览行。"""

from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QEvent, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from xytd_cam.modules.drill_resize import compensated_size, format_mm, needs_compensation

from .base_dialog import repolish
from .contracts import DrillResizeLayerInfo, SlotTool
from .drill_widgets import DrillLayerCheckBox, DrillLayerRow
from .tokens import COLORS, FONTS, RADII, SPACING
from .window_utils import render_vector_pixmap


class _ResizeCheckBox(DrillLayerCheckBox):
    tooltip = "勾选后选中该层全部需要补偿的刀"


class _ResizeLayerRow(DrillLayerRow):
    row_name = "resizeLayerRow"
    check_type = _ResizeCheckBox

    def __init__(
        self,
        info: DrillResizeLayerInfo,
        need_count: int,
        valid_count: int,
        checked: bool,
        previewing: bool,
        unread: bool,
        on_toggle,
        on_preview,
        parent: Optional[QWidget] = None,
        *,
        read_only: bool = False,
    ) -> None:
        super().__init__(info, checked, previewing, on_toggle, on_preview, parent)
        self._read_only = read_only
        self._need_count = int(need_count)
        self._valid_count = int(valid_count)
        self._unread = bool(unread)
        row = self.layout()
        self.need_badge = QLabel("", self)
        row.addWidget(self.need_badge)

        self.total_badge = QLabel("", self)
        self.total_badge.setProperty("badge", "monoNeutral")
        row.addWidget(self.total_badge)

        self._apply_badges()

    def _apply_badges(self) -> None:
        if self._unread:
            self.need_badge.setText("读取失败")
            repolish(self.need_badge, badge="danger")
            self.need_badge.setToolTip("该层刀具表读取失败，请刷新重试")
            self.total_badge.setText("请刷新")
            self.setToolTip("该层刀具表读取失败，无法勾选补偿")
        elif self._read_only:
            self.need_badge.setText("只读")
            repolish(self.need_badge, badge="warn")
            self.total_badge.setText(f"{self._valid_count} 把刀")
        elif self._need_count:
            self.need_badge.setText(f"需补偿 {self._need_count}")
            repolish(self.need_badge, badge="brand")
            self.need_badge.setToolTip("该层有非 0.05 mm 整数倍的钻孔刀需要就近取整")
            self.total_badge.setText(f"{self._valid_count} 把刀")
            self.setToolTip("")
        else:
            self.need_badge.setText("无需补偿")
            repolish(self.need_badge, badge="monoNeutral")
            self.need_badge.setToolTip("该层没有可安全取整的圆孔刀")
            self.total_badge.setText(f"{self._valid_count} 把刀" if self._valid_count else "无钻刀")
            self.setToolTip("该层没有可安全取整的圆孔刀，点击行查看各刀状态")
        self.check_box.setEnabled(self.isEnabled() and self._can_check())

    def set_metrics(self, info: DrillResizeLayerInfo, need_count: int, valid_count: int, unread: bool = False) -> None:
        self.info = info
        self._need_count = int(need_count)
        self._valid_count = int(valid_count)
        self._unread = bool(unread)
        self._apply_badges()
        self.refresh_visuals()

    def _can_check(self) -> bool:
        return not self._read_only and not self._unread and self._need_count > 0


class _ToolCheckBox(QWidget):
    """单刀勾选自绘复选框：与 DrillLayerCheckBox 一致的护眼双主题视觉与松手触发交互。"""

    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._hovered = False
        self._pressed = False
        self.setFixedSize(28, 28)
        self.setCursor(QCursor(Qt.PointingHandCursor))

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        target = bool(checked)
        if self._checked != target:
            self._checked = target
            self.update()
            self.toggled.emit(self._checked)

    def is_checked(self) -> bool:
        return self._checked

    def set_checked(self, checked: bool) -> None:
        self.setChecked(checked)

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        if not enabled:
            self._hovered = False
            self._pressed = False
        self.setCursor(QCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor))
        self.update()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.EnabledChange:
            if not self.isEnabled():
                self._hovered = False
                self._pressed = False
            self.setCursor(QCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor))
            self.update()
        super().changeEvent(event)

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered or self._pressed:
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
                self.setChecked(not self._checked)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        enabled = self.isEnabled()
        side = 16.0 if (self._pressed and enabled) else 17.0
        x = (float(self.width()) - side) / 2.0
        y = (float(self.height()) - side) / 2.0
        box = QRectF(x, y, side, side)
        if self._checked:
            if not enabled:
                fill = COLORS.brand_disabled
            elif self._hovered:
                fill = COLORS.brand_hover
            else:
                fill = COLORS.brand_primary
            painter.setPen(QPen(QColor(fill), 1.0))
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))
            if not enabled:
                painter.setOpacity(0.75)
            check_pix = render_vector_pixmap("check", 12, COLORS.switch_knob, stroke_width=2.2)
            painter.drawPixmap(int(round(box.center().x() - 6.0)), int(round(box.center().y() - 6.0)), check_pix)
        else:
            if not enabled:
                border = COLORS.border
                bg = COLORS.bg_subtle
                width = 1.0
            elif self._hovered:
                border = COLORS.brand_primary
                bg = COLORS.bg_surface
                width = 1.2
            else:
                border = COLORS.border_strong
                bg = COLORS.bg_surface
                width = 1.0
            painter.setPen(QPen(QColor(border), width))
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))
        painter.end()


class _ResizePreviewRow(QFrame):
    """右侧刀具预览行：刀号 + 形状 + 补偿前孔径 → 补偿后孔径 + 单刀勾选。"""

    def __init__(
        self,
        layer: str,
        tool: SlotTool,
        checked: bool,
        on_toggle,
        parent: Optional[QWidget] = None,
        *,
        read_only: bool = False,
    ) -> None:
        super().__init__(parent)
        self.layer = layer
        self.tool = tool
        self._needs = not read_only and tool.shape == "hole" and needs_compensation(tool.drill_size_um)
        self._on_toggle = on_toggle

        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        self.setMinimumHeight(SPACING.lg * 2 + SPACING.xs)
        row.setSpacing(SPACING.sm)

        self.number_label = QLabel(f"#{tool.number}", self)
        self.number_label.setProperty("role", "monoSmall")
        self.number_label.setMinimumWidth(30)
        row.addWidget(self.number_label)

        self.shape_label = QLabel("槽孔" if tool.shape == "slot" else "圆孔", self)
        self.shape_label.setProperty("badge", "brand" if tool.shape == "slot" else "monoNeutral")
        row.addWidget(self.shape_label)

        self.before_label = QLabel(format_mm(tool.drill_size_um), self)
        self.before_label.setProperty("role", "mono")
        row.addWidget(self.before_label, 1)

        self.after_label = QLabel("", self)
        if self._needs:
            self.after_label.setText(f"→ {format_mm(compensated_size(tool.drill_size_um))} mm")
            row.addWidget(self.after_label, 0, Qt.AlignVCenter)
        else:
            self.after_label.setVisible(False)
            skip = "槽孔不改" if tool.shape == "slot" else (
                "目标为零" if compensated_size(tool.drill_size_um) == 0 else "整档")
            if read_only:
                skip = "只读"
            skip_badge = QLabel(skip, self)
            skip_badge.setProperty("badge", "monoNeutral")
            skip_badge.setToolTip(skip + "，保持原值")
            row.addWidget(skip_badge, 0, Qt.AlignVCenter)

        self.reason = QLabel(self)
        self.reason.setProperty("badge", "warn")
        self.reason.hide()
        row.addWidget(self.reason)
        self.check_box = _ToolCheckBox(bool(checked) and self._needs, self)
        self.check_box.setEnabled(self._needs)
        self.check_box.setToolTip(
            "勾选该刀按 0.05 mm 就近取整" if self._needs
            else "已是 0.05 mm 整数倍，无需补偿"
        )
        self.check_box.setVisible(self._needs)
        self.check_box.toggled.connect(self._on_toggled)
        row.addWidget(self.check_box, 0, Qt.AlignVCenter)
        self.apply_theme_style()

    def apply_theme_style(self) -> None:
        if self._needs:
            self.after_label.setStyleSheet(
                f"color: {COLORS.brand_fg}; font-family: '{FONTS.mono}', monospace; "
                "font-weight: 700; background: transparent; border: none;"
            )
        self.check_box.update()

    def set_reason(self, reason: str) -> None:
        self.reason.setText(reason.split(" · ")[0] if reason else "")
        self.reason.setVisible(bool(reason))
        self.setToolTip(reason)
        self.reason.setToolTip(reason)
        self.check_box.setEnabled(self._needs and not reason)
        self.check_box.setVisible(self._needs and not reason)
        delta = compensated_size(self.tool.drill_size_um) - self.tool.drill_size_um
        self.after_label.setToolTip(reason or f"变化 {delta:+g} µm")

    def _on_toggled(self, checked: bool) -> None:
        self._on_toggle(self.layer, self.tool.number, bool(checked))

    def set_checked(self, checked: bool) -> None:
        target = bool(checked) and self.needs_compensation
        if self.is_checked() != target:
            self.check_box.blockSignals(True)
            self.check_box.setChecked(target)
            self.check_box.blockSignals(False)

    def is_checked(self) -> bool:
        return self.check_box.isChecked()

    @property
    def needs_compensation(self) -> bool:
        return self._needs
