"""图层分类、徽章和可勾选图层卡片。"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PyQt5.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QToolTip, QVBoxLayout, QWidget,
)

from .tokens import COLORS, RADII, SPACING
from .window_utils import install_smooth_scroll, render_vector_pixmap


LAYER_NAME_BADGES = {
    "ct": ("阻焊", "mask"),
    "cb": ("阻焊", "mask"),
    "gts": ("阻焊油墨", "mask"),
    "gbs": ("阻焊油墨", "mask"),
    "ly1": ("绿油", "board"),
    "ly2": ("绿油", "board"),
    "ym-1": ("电磁膜", "signal"),
    "ym-2": ("电磁膜", "signal"),
}

LAYER_TYPE_BADGES = {
    "signal": ("线路", "signal"),
    "power_ground": ("电源", "signal"),
    "mixed": ("混合", "signal"),
    "solder_mask": ("阻焊", "mask"),
    "silk_screen": ("丝印", "neutral"),
    "solder_paste": ("锡膏", "neutral"),
    "drill": ("钻孔", "neutral"),
    "rout": ("外形", "neutral"),
}

_EMI_LAYER_NAMES = frozenset({"ym-1", "ym-2"})
_SOLDER_MASK_LAYER_NAMES = frozenset({"ct", "cb", "gts", "gbs"})
_BOTTOM_LAYER_NAMES = frozenset({
    "cb", "ym-2", "gbl", "gbs", "gbo", "gbp", "ly2", "b", "cad-b", "gw-gbo", "gw-gbp", "gko-gbl",
})


def is_solder_mask_layer(layer) -> bool:
    """判断是否为阻焊/阻焊油墨层（排除矩阵标为 solder_mask 的电磁膜层）。"""
    name = (getattr(layer, "name", "") or "").strip().lower()
    if name in _SOLDER_MASK_LAYER_NAMES:
        return True
    if name in _EMI_LAYER_NAMES:
        return False
    return (getattr(layer, "layer_type", "") or "").strip().lower() == "solder_mask"


def is_bottom_layer(layer) -> bool:
    """判断是否为底层（矩阵 side=bottom 或厂内标准底层命名）。"""
    side = (getattr(layer, "side", "") or "").strip().lower()
    if side == "bottom":
        return True
    name = (getattr(layer, "name", "") or "").strip().lower()
    return name in _BOTTOM_LAYER_NAMES


def make_checkbox_badge(parent: Optional[QWidget] = None) -> QLabel:
    """创建统一的 18x18 圆角复选框视觉标签。"""
    box = QLabel(parent)
    box.setFixedSize(18, 18)
    box.setAlignment(Qt.AlignCenter)
    return box


class _HelpBadge(QLabel):
    """视觉 18x18、可触发热区 26x26 的口径提示徽标：悬停可看，左键点击即时弹出说明。"""

    def __init__(self, tooltip: str, parent: Optional[QWidget] = None) -> None:
        super().__init__("?", parent)
        self._hovered = False
        self.setFixedSize(26, 26)
        self.setAlignment(Qt.AlignCenter)
        self.setProperty("badge", "help")
        self.setStyleSheet("background: transparent; border: none;")
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip(tooltip)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            tip = self.toolTip()
            if tip:
                QToolTip.showText(event.globalPos(), tip, self)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        radius = 9.0
        bg = COLORS.bg_selected if self._hovered else COLORS.bg_subtle
        fg = COLORS.brand_fg if self._hovered else COLORS.text_muted
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawEllipse(QPointF(cx, cy), radius, radius)
        font = self.font()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(fg))
        painter.drawText(QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0), Qt.AlignCenter, "?")
        painter.end()


def make_help_badge(tooltip: str, parent: Optional[QWidget] = None) -> QLabel:
    """创建统一的 26x26 热区（18x18 视觉圆）口径提示徽标，支持悬停与点击即显。"""
    return _HelpBadge(tooltip, parent)


def style_checkbox_badge(box: QLabel, checked: bool) -> None:
    """按勾选状态刷新复选框标签样式（使用抗锯齿矢量对勾保证光学居中）。"""
    if checked:
        box.setText("")
        box.setPixmap(render_vector_pixmap("check", 12, "#FFFFFF", stroke_width=2.2))
        box.setStyleSheet(
            f"background-color: {COLORS.brand_primary};"
            f"border: 1px solid {COLORS.brand_primary}; border-radius: {RADII.badge}px;"
        )
    else:
        box.clear()
        box.setStyleSheet(
            f"background-color: {COLORS.bg_surface};"
            f"border: 1px solid {COLORS.border_strong}; border-radius: {RADII.badge}px;"
        )


def make_layer_type_badge(
    layer_type: str,
    parent: Optional[QWidget] = None,
    *,
    layer_name: str = "",
) -> Optional[QLabel]:
    """返回层类型胶囊标签；优先按厂内标准层名精准映射，未命中时回退至矩阵类型。"""
    info = LAYER_NAME_BADGES.get((layer_name or "").strip().lower())
    if info is None:
        info = LAYER_TYPE_BADGES.get((layer_type or "").strip().lower())
    if info is None:
        return None
    label = QLabel(info[0], parent)
    label.setProperty("badge", info[1])
    return label


def make_scale_spin(
    parent: Optional[QWidget],
    *,
    low: float = 0.9,
    high: float = 1.1,
    step: float = 0.0001,
    decimals: int = 4,
    default: float = 1.0,
) -> QDoubleSpinBox:
    """创建统一精度与样式的浮点微调框。"""
    spin = QDoubleSpinBox(parent)
    spin.setDecimals(decimals)
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setValue(default)
    return spin


class LayerSelectCard(QFrame):
    """共享图层选择卡片（标题/口径提示/不可撤销警示/计数/搜索与快捷按钮/平滑列表）。"""

    def __init__(
        self,
        parent: QWidget,
        title: str,
        actions: Sequence[Tuple[str, Callable[[], None]]] = (),
        *,
        search: Optional[Callable[[str], None]] = None,
        enable_search: bool = False,
        empty: str = "",
        help_text: str = "",
        warning: str = "",
    ) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self.search: Optional[QLineEdit] = None
        self.help_badge: Optional[QLabel] = None
        self.warning: Optional[QLabel] = None
        self.empty: Optional[QLabel] = None
        self.buttons: List[QPushButton] = []
        self.items: List[Tuple[str, QListWidgetItem]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        heading = QLabel(title, self)
        heading.setProperty("role", "sectionTitle")
        top.addWidget(heading)
        if help_text:
            self.help_badge = make_help_badge(help_text, self)
            top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        if warning:
            self.warning = QLabel("不可撤销", self)
            self.warning.setProperty("badge", "warn")
            self.warning.setToolTip(warning)
            top.addWidget(self.warning, 0, Qt.AlignVCenter)
        top.addStretch(1)
        self.count = QLabel("", self)
        self.count.setProperty("badge", "count")
        top.addWidget(self.count, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        has_search = bool(enable_search or search is not None)
        if has_search or actions:
            filters = QHBoxLayout()
            filters.setSpacing(SPACING.sm)
            if has_search:
                self.search = QLineEdit(self)
                self.search.setPlaceholderText("筛选层名…")
                self.search.setClearButtonEnabled(True)
                self.search.textChanged.connect(search if search is not None else self.filter_rows)
                filters.addWidget(self.search, 1)
            for label, handler in actions:
                button = QPushButton(label, self)
                button.setProperty("variant", "pill")
                button.setCursor(QCursor(Qt.PointingHandCursor))
                button.clicked.connect(handler)
                filters.addWidget(button)
                self.buttons.append(button)
            if not has_search:
                filters.addStretch(1)
            layout.addLayout(filters)

        self.layers = QListWidget(self)
        self.layers.setSelectionMode(QListWidget.NoSelection)
        self.layers.setFocusPolicy(Qt.NoFocus)
        self.layers.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        if not has_search:
            self.layers.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(self.layers, step_px=38)
        layout.addWidget(self.layers, 1 if empty else 0)

        if empty:
            self.empty = QLabel(empty, self)
            self.empty.setAlignment(Qt.AlignCenter)
            self.empty.setProperty("role", "muted")
            self.empty.setWordWrap(True)
            self.empty.hide()
            layout.addWidget(self.empty, 1)

    def populate(self, layers: Sequence[Any], factory: Callable[[Any], QWidget]) -> Dict[str, Any]:
        self.layers.clear()
        self.items = []
        rows: Dict[str, Any] = {}
        for layer in layers:
            name = layer if isinstance(layer, str) else layer.name
            row = factory(layer)
            rows[name] = row
            item = QListWidgetItem(self.layers)
            hint = row.sizeHint()
            item.setSizeHint(hint if self.search is not None else QSize(0, hint.height()))
            self.layers.setItemWidget(item, row)
            self.items.append((name.lower(), item))
        self.filter_rows(self.search.text() if self.search is not None else "")
        return rows

    def filter_rows(self, text: str) -> None:
        keyword = (text or "").strip().lower()
        found = False
        for name, item in self.items:
            visible = keyword in name
            if item.isHidden() == visible:
                item.setHidden(not visible)
            found = found or visible
        self.layers.setVisible(found)
        if self.empty is not None:
            self.empty.setVisible(not found)

    def set_enabled(self, enabled: bool) -> None:
        for widget in (self.layers, self.search, *self.buttons):
            if widget is not None:
                widget.setEnabled(enabled)

    def insert_hint(self, hint: QWidget) -> None:
        layout = self.layout()
        if layout is not None:
            layout.insertWidget(layout.indexOf(self.layers), hint)


class LayerSelectRow(QFrame):
    """共享自绘选层行：悬停稳不抖动，点击复选框带微缩轻弹与对勾一笔画渐绘。"""

    def __init__(
        self,
        parent: Optional[QWidget],
        name: str,
        checked: bool,
        on_click: Callable[[str], None],
        object_name: str,
    ) -> None:
        super().__init__(parent)
        self.name = name
        self._on_click = on_click
        self._checked = bool(checked)
        self._hovered = False
        self._pressed = False
        self._check_progress = 1.0 if self._checked else 0.0
        self._pop_t = 0.0
        self.setObjectName(object_name)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setMinimumHeight(32)

        self._check_anim = QVariantAnimation(self)
        self._check_anim.setDuration(190)
        self._check_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._check_anim.valueChanged.connect(self._on_check_step)

        self._pop_anim = QVariantAnimation(self)
        self._pop_anim.setDuration(220)
        self._pop_anim.setEasingCurve(QEasingCurve.OutQuad)
        self._pop_anim.valueChanged.connect(self._on_pop_step)

        row = QHBoxLayout(self)
        # 8px 左边距 + 3px 指示条 + 8px 间距 + 18px 复选框 + 8px 间距 = 45px，与原 QSS 行几何一致
        row.setContentsMargins(45, 6, 10, 6)
        row.setSpacing(SPACING.sm)

        self._name_label = QLabel(name, self)
        self._name_label.setProperty("role", "mono")
        row.addWidget(self._name_label, 1)

    def _on_check_step(self, value: object) -> None:
        self._check_progress = float(value)
        self.update()

    def _on_pop_step(self, value: object) -> None:
        self._pop_t = float(value)
        self.update()

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self._checked != checked:
            self._checked = checked
            target = 1.0 if checked else 0.0
            self._check_anim.stop()
            if self.isVisible():
                self._check_anim.setStartValue(self._check_progress)
                self._check_anim.setEndValue(target)
                self._check_anim.start()
                if checked:
                    self._pop_anim.stop()
                    self._pop_anim.setStartValue(0.0)
                    self._pop_anim.setEndValue(1.0)
                    self._pop_anim.start()
            else:
                self._check_progress = target
                self._pop_t = 0.0
            self._refresh()

    def is_checked(self) -> bool:
        return self._checked

    def _refresh(self) -> None:
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        h = float(self.height())
        t = max(0.0, min(1.0, self._check_progress))

        if self._checked or self._hovered or t > 0.01:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_selected if self._checked else COLORS.bg_hover))
            painter.drawRoundedRect(
                QRectF(0.0, 0.0, float(self.width()), h),
                float(RADII.badge),
                float(RADII.badge),
            )
            full_h = min(20.0, max(12.0, h - 10.0))
            bar_h = max(10.0, full_h * (0.62 + 0.38 * t)) if (self._hovered or t > 0.01) else 0.0
            if bar_h > 0.5:
                painter.setBrush(QColor(COLORS.brand_primary if self._checked else COLORS.border_brand))
                painter.drawRoundedRect(QRectF(8.0, (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)

        scale = 0.94 if self._pressed else (1.0 + 0.12 * math.sin(math.pi * self._pop_t) if self._pop_t > 0.0 else 1.0)
        cx = 28.0
        cy = h / 2.0
        side = 17.0 * scale
        box = QRectF(cx - side / 2.0, cy - side / 2.0, side, side)

        # 实体键帽微底厚
        ledge = QRectF(box.x(), box.y() + 1.5, box.width(), box.height())
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS.brand_ledge if self._checked else COLORS.key_ledge))
        painter.drawRoundedRect(ledge, float(RADII.badge), float(RADII.badge))

        painter.setPen(QPen(QColor(COLORS.brand_primary if self._checked else COLORS.border_strong), 1.0))
        painter.setBrush(QColor(COLORS.brand_primary if self._checked else COLORS.bg_surface))
        painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))

        if t > 0.02:
            # 一笔画渐绘对勾（两段折线按进度插值，零位图闪烁）
            p0 = QPointF(box.x() + box.width() * 0.24, box.y() + box.height() * 0.53)
            p1 = QPointF(box.x() + box.width() * 0.43, box.y() + box.height() * 0.72)
            p2 = QPointF(box.x() + box.width() * 0.77, box.y() + box.height() * 0.31)
            path = QPainterPath(p0)
            split = 0.38
            if t <= split:
                u = t / split
                path.lineTo(QPointF(p0.x() + (p1.x() - p0.x()) * u, p0.y() + (p1.y() - p0.y()) * u))
            else:
                u = (t - split) / (1.0 - split)
                path.lineTo(p1)
                path.lineTo(QPointF(p1.x() + (p2.x() - p1.x()) * u, p1.y() + (p2.y() - p1.y()) * u))
            pen = QPen(QColor("#FFFFFF"), 2.1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
        painter.end()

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
            was_pressed = True
            self._pressed = False
            self.update()
            if was_pressed and event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.pos()):
                self._on_click(self.name)
                event.accept()
                return
        super().mouseReleaseEvent(event)
