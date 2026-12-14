"""全模块复用 UI 基座：统一自适应弹窗、顶栏/底栏、结果横幅、勾选行与层类型徽章。"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, List, Optional, Sequence, Set, Tuple

from PyQt5.QtCore import QEasingCurve, QObject, QRectF, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QKeySequence, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .export_widgets import open_in_explorer
from .liquid_theme import get_theme_manager
from .tokens import APP_VERSION, BRAND_NAME, COLORS, FONTS, RADII, SPACING
from .window_utils import install_smooth_scroll, bring_to_front, load_logo_pixmap, render_vector_pixmap, set_window_topmost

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


def resolve_log_dir() -> str:
    """解析应用日志目录（优先已挂载日志处理器，兜底环境变量与程序目录 logs）。"""
    for handler in logging.getLogger("xytd_cam").handlers:
        directory = getattr(handler, "directory", None)
        if directory:
            return str(directory)
    env_dir = os.environ.get("XYTD_LOG_DIR", "").strip()
    if env_dir:
        return env_dir
    root = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[3]
    )
    return str(root / "logs")


class CopyButton(QPushButton):
    def __init__(self, title, parent):
        super().__init__(title, parent)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self._reset = QTimer(self)
        self._reset.setSingleShot(True)
        self._reset.timeout.connect(lambda: self.setText(title))

    def copy(self, text):
        QApplication.clipboard().setText(text)
        self.setText("已复制 ✓")
        self._reset.start(1500)


class _ErrorDialog(QDialog):
    """统一报错弹窗：点「复制报错」「打开日志目录」不关窗，便于产线对照排障。"""

    def __init__(self, parent: Optional[QWidget], title: str, message: str) -> None:
        super().__init__(parent)
        self._title_text = title
        self._message_text = message
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setProperty("canvas", True)
        self.setMinimumWidth(420)
        self.setMaximumWidth(620)

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        card = QFrame(self)
        card.setProperty("card", True)
        card_row = QHBoxLayout(card)
        card_row.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        card_row.setSpacing(SPACING.md)

        icon_lbl = QLabel(card)
        icon_lbl.setFixedSize(32, 32)
        icon_lbl.setAlignment(Qt.AlignCenter)
        icon_lbl.setStyleSheet(
            f"background-color: {COLORS.status_danger_bg};"
            f"border: 1px solid {COLORS.status_danger_border}; border-radius: 16px;"
        )
        icon_lbl.setPixmap(render_vector_pixmap("error", 18, COLORS.status_danger_fg, stroke_width=1.8))
        card_row.addWidget(icon_lbl, 0, Qt.AlignTop)

        msg_col = QVBoxLayout()
        msg_col.setContentsMargins(0, 0, 0, 0)
        msg_col.setSpacing(4)
        head_lbl = QLabel(title, card)
        head_lbl.setProperty("role", "sectionTitle")
        head_lbl.setStyleSheet(f"color: {COLORS.status_danger_fg}; font-weight: 700; background: transparent;")
        msg_lbl = QLabel(message, card)
        msg_lbl.setWordWrap(True)
        msg_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        msg_lbl.setStyleSheet("background: transparent;")
        msg_col.addWidget(head_lbl)
        msg_col.addWidget(msg_lbl)
        card_row.addLayout(msg_col, 1)
        root.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(SPACING.sm)
        self.btn_copy = CopyButton("复制报错", self)
        self.btn_copy.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_log = QPushButton("打开日志目录", self)
        self.btn_log.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_close = QPushButton("关闭", self)
        self.btn_close.setProperty("variant", "primary")
        self.btn_close.setDefault(True)
        self.btn_close.setCursor(QCursor(Qt.PointingHandCursor))

        btn_row.addWidget(self.btn_copy)
        btn_row.addWidget(self.btn_log)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        self.btn_copy.clicked.connect(self._on_copy)
        self.btn_log.clicked.connect(self._on_open_logs)
        self.btn_close.clicked.connect(self.accept)
        self.adjustSize()

    def buttons(self) -> List[QPushButton]:
        """兼容 QMessageBox.buttons() 契约，供单测与调用方检索操作按钮。"""
        return [self.btn_copy, self.btn_log, self.btn_close]

    def _on_copy(self) -> None:
        self.btn_copy.copy(f"{self._title_text}\n{self._message_text}")

    def _on_open_logs(self) -> None:
        log_dir = resolve_log_dir()
        os.makedirs(log_dir, exist_ok=True)
        open_in_explorer(log_dir)


def build_error_dialog(parent: Optional[QWidget], title: str, message: str) -> _ErrorDialog:
    """构建带「复制报错」与「打开日志目录」快捷按钮的统一报错弹窗（操作不关窗）。"""
    return _ErrorDialog(parent, title, message)


def show_error_dialog(parent: Optional[QWidget], title: str, message: str) -> int:
    """展示统一报错弹窗，便于产线一键复制详情或定位日志目录。"""
    return build_error_dialog(parent, title, message).exec_()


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


def make_help_badge(tooltip: str, parent: Optional[QWidget] = None) -> QLabel:
    """创建统一的 18x18 圆形悬浮口径提示徽标（低频说明折入 ToolTip，不常驻占位）。"""
    badge = QLabel("?", parent)
    badge.setFixedSize(18, 18)
    badge.setAlignment(Qt.AlignCenter)
    badge.setProperty("badge", "help")
    badge.setCursor(QCursor(Qt.WhatsThisCursor))
    badge.setToolTip(tooltip)
    return badge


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


class StatusBanner(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("statusBanner")
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.addWidget(self.label, 1)
        self.level = "info"
        get_theme_manager().theme_changed.connect(self.refresh)
        self.hide()

    def refresh(self, *_):
        tone = "status_" + self.level
        bg, fg, border = (getattr(COLORS, tone + suffix) for suffix in ("_bg", "_fg", "_border"))
        self.setStyleSheet(
            f"QFrame#statusBanner {{ background-color: {bg}; border: 1px solid {border};"
            f" border-left: {SPACING.xs}px solid {fg}; border-radius: {RADII.control}px; }}"
        )
        self.label.setStyleSheet(
            f"color: {fg}; font-size: {FONTS.small_size}px; font-weight: 600;"
            "background: transparent; border: none;"
        )


class LayerSelectCard(QFrame):
    def __init__(self, parent, title, actions=(), *, search=None, empty="", help_text="", warning=""):
        super().__init__(parent)
        self.setProperty("card", True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*([SPACING.md] * 4))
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
        self.buttons = []
        if actions:
            filters = QHBoxLayout()
            filters.setSpacing(SPACING.sm)
            if search:
                self.search = QLineEdit(self)
                self.search.setPlaceholderText("筛选层名…")
                self.search.setClearButtonEnabled(True)
                self.search.textChanged.connect(self.filter_rows)
                filters.addWidget(self.search, 1)
            for label, handler in actions:
                button = QPushButton(label, self)
                button.setProperty("variant", "pill")
                button.setCursor(QCursor(Qt.PointingHandCursor))
                button.clicked.connect(handler)
                filters.addWidget(button)
                self.buttons.append(button)
            if not search:
                filters.addStretch(1)
            layout.addLayout(filters)
        self.layers = QListWidget(self)
        self.layers.setSelectionMode(QListWidget.NoSelection)
        self.layers.setFocusPolicy(Qt.NoFocus)
        self.layers.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        if not search:
            self.layers.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(self.layers, step_px=38)
        layout.addWidget(self.layers, int(bool(empty)))
        if empty:
            self.empty = QLabel(empty, self)
            self.empty.setAlignment(Qt.AlignCenter)
            self.empty.setProperty("role", "muted")
            self.empty.setWordWrap(True)
            self.empty.hide()
            layout.addWidget(self.empty, 1)

    def populate(self, layers, factory):
        self.layers.clear()
        self.items = []
        rows = {}
        for layer in layers:
            row = rows[layer.name] = factory(layer)
            item = QListWidgetItem(self.layers)
            item.setSizeHint(row.sizeHint())
            self.layers.setItemWidget(item, row)
            self.items.append((layer.name.lower(), item))
        self.filter_rows(self.search.text())
        return rows

    def filter_rows(self, text):
        keyword = text.strip().lower()
        found = False
        for name, item in self.items:
            visible = keyword in name
            if item.isHidden() == visible:
                item.setHidden(not visible)
            found |= visible
        self.layers.setVisible(found)
        self.empty.setVisible(not found)

    def insert_hint(self, hint):
        layout = self.layout()
        layout.insertWidget(layout.indexOf(self.layers), hint)


class LayerSelectRow(QFrame):
    """共享选层行。各工具只补充属性徽章和行内操作。"""

    def __init__(self, parent, name, checked, on_click, object_name):
        super().__init__(parent)
        self.name = name
        self._on_click = on_click
        self._checked = checked
        self._hovered = False
        self.setObjectName(object_name)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        row.setSpacing(SPACING.sm)
        row.addSpacing(SPACING.xs)
        self._check_box = make_checkbox_badge(self)
        row.addWidget(self._check_box)
        label = QLabel(name, self)
        label.setProperty("role", "mono")
        row.addWidget(label, 1)

    def set_checked(self, checked):
        if self._checked != checked:
            self._checked = checked
            self._refresh()

    def is_checked(self):
        return self._checked

    def _refresh(self):
        style_checkbox_badge(self._check_box, self._checked)
        self.update()

    def paintEvent(self, event):
        if not (self._checked or self._hovered):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS.bg_selected if self._checked else COLORS.bg_hover))
        painter.drawRoundedRect(self.rect(), RADII.badge, RADII.badge)
        painter.setBrush(QColor(COLORS.brand_primary if self._checked else COLORS.border_brand))
        bar = QRectF(SPACING.sm, (self.height() - SPACING.md - SPACING.sm) / 2, SPACING.xs - 1, SPACING.md + SPACING.sm)
        painter.drawRoundedRect(bar, SPACING.xs / 2, SPACING.xs / 2)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._on_click(self.name)
            event.accept()
        else:
            super().mousePressEvent(event)


class AnimatedSwitch(QWidget):
    """抗锯齿自绘滑块开关（140ms 平滑过渡，Win7/Win10/Win11 一致渲染）。"""

    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._hovered = False
        self._pos = 1.0 if self._checked else 0.0
        self.setFixedSize(38, 22)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_value)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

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
        t = max(0.0, min(1.0, self._pos))
        track = QColor(
            int(off_c.red() + (on_c.red() - off_c.red()) * t),
            int(off_c.green() + (on_c.green() - off_c.green()) * t),
            int(off_c.blue() + (on_c.blue() - off_c.blue()) * t),
        )
        painter.setPen(Qt.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), r, r)

        knob_d = h - 6.0
        knob_x = 3.0 + (w - h) * t
        painter.setPen(QPen(QColor(0, 0, 0, 38), 0.8))
        painter.setBrush(QColor(COLORS.switch_knob))
        painter.drawEllipse(QRectF(knob_x, 3.0, knob_d, knob_d))
        painter.end()


class SegmentedControl(QFrame):
    """分段胶囊切换器（带 140ms OutCubic 可打断平滑滑块，首次渲染无入场动画）。"""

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
        self._slide_anim.setDuration(140)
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
        rect = QRectF(self._pill_x + 0.5, target.y() + 0.5, max(0.0, self._pill_w - 1.0), max(0.0, target.height() - 1.0))
        border_c = COLORS.border_brand if self.isEnabled() else COLORS.border
        bg_c = COLORS.bg_surface if self.isEnabled() else COLORS.bg_canvas
        painter.setPen(QPen(QColor(border_c), 1.0))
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

        self._switch = AnimatedSwitch(checked=checked, parent=self)
        self._box = self._switch  # 兼容旧代码对 _box 的只读引用
        row.addWidget(self._switch, 0, Qt.AlignVCenter)

        self._refresh(animate=False)
        get_theme_manager().theme_changed.connect(self._on_theme_changed)

    def _on_theme_changed(self, _theme: str) -> None:
        self._refresh(animate=False)
        self._switch.update()

    def is_checked(self) -> bool:
        return self._checked

    def set_checked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self._refresh(animate=True)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.setEnabled(self._enabled)
        self._switch.setEnabled(self._enabled)
        self.setCursor(QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor))
        self._switch.setCursor(QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor))
        self._refresh(animate=False)

    def _refresh(self, *, animate: bool = True) -> None:
        self._switch.set_checked(self._checked, animate=animate)
        title_color = COLORS.text_primary if self._enabled else COLORS.text_muted
        self._title.setStyleSheet(
            f"font-weight: 600; color: {title_color}; background: transparent;"
        )
        if self._sub is not None:
            self._sub.setStyleSheet(
                f"font-size: {FONTS.small_size}px; color: {COLORS.text_muted}; background: transparent;"
            )
        if not self._enabled:
            bg, border = COLORS.bg_canvas, COLORS.border
        elif self._checked:
            bg = COLORS.bg_selected
            border = COLORS.brand_primary if self._hovered else COLORS.border_brand
        elif self._hovered:
            bg, border = COLORS.bg_hover, COLORS.border_strong
        else:
            bg, border = COLORS.bg_canvas, COLORS.border
        self.setStyleSheet(
            f"QFrame#toggleOpt {{ background-color: {bg};"
            f"border: 1px solid {border}; border-radius: {RADII.control}px; }}"
            f"QFrame#toggleOpt:focus {{ border: 2px solid {COLORS.brand_primary}; }}"
        )

    def _trigger_toggle(self) -> None:
        if not self._enabled:
            return
        self._checked = not self._checked
        self._refresh(animate=True)
        if self._on_change is not None:
            self._on_change(self._checked)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._refresh(animate=False)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._refresh(animate=False)
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:
        if self._enabled and event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self._trigger_toggle()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._enabled and event.button() == Qt.LeftButton:
            self._trigger_toggle()
            event.accept()
            return
        super().mousePressEvent(event)


class _AsyncTaskBridge(QObject):
    """跨线程将后台 RPC 任务结果安全派发回 Qt 主线程。"""

    completed = pyqtSignal(object, object)


class BaseToolDialog(QDialog):
    """统一子功能对话框基类：非模态多窗体、异步任务桥、顶栏/底栏/成功横幅、置顶与快捷键。"""

    window_closed = pyqtSignal()

    def __init__(
        self,
        window_title: str,
        parent: Optional[QWidget] = None,
        *,
        version: Optional[str] = None,
    ) -> None:
        super().__init__(parent)
        self._busy = False
        self._pinned = False
        self._brought_once = False
        self._last_result_path = ""
        self._closed = False
        self._pending_tasks = 0
        self._task_bridges: Set[_AsyncTaskBridge] = set()
        self.btn_refresh: Optional[QPushButton] = None
        self._header_job_badge: Optional[QLabel] = None
        self.setWindowTitle(f"{window_title} {version or APP_VERSION} - {BRAND_NAME}")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        get_theme_manager().theme_changed.connect(self._on_theme_changed)

    @property
    def dialog(self):
        return self

    def show_modal(self) -> int:
        self.show()
        bring_to_front(self, keep_on_top=False)
        return self.exec_()

    def _update_count(self):
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._layers)}")
        badge = "countActive" if count else "count"
        if badge != self.count_label.property("badge"):
            self.count_label.setProperty("badge", badge)
            self.count_label.style().unpolish(self.count_label)
            self.count_label.style().polish(self.count_label)
        if not self._busy:
            self.btn_ok.setEnabled(count > 0)
            self.status_label.clear()

    def set_busy_controls(self, busy, *controls):
        self._busy = busy
        for control in controls:
            if control is not None:
                control.setEnabled(not busy)

    def reload_step_context(self, step, message, on_loaded):
        previous_job, previous_step = self._context.job, self._current_step()
        self._set_busy(True, message)

        def loaded(context):
            self._context = context
            self.update_header_job(context.job)
            target = context.step
            if not step and previous_job and previous_job.strip().lower() == context.job.strip().lower():
                steps = {name.strip().lower(): name.strip() for name in context.steps if name.strip()}
                target = steps.get(previous_step.lower(), target)
            self.sync_step_combo(self.step_combo, context.steps, target)
            self._set_busy(False, "")
            on_loaded(context)

        self.run_async(lambda: self._service.load_context(step) if step else self._service.load_context(),
                       on_success=loaded, on_error=lambda exc: self._set_busy(False, f"刷新失败：{exc}"))

    def open_modeless(self) -> "BaseToolDialog":
        """以非模态独立顶层窗体打开，不阻塞侧栏与 Genesis 交互。"""
        self._closed = False
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        self.setWindowFlag(Qt.Window, True)
        self.show()
        self.raise_()
        self.activateWindow()
        bring_to_front(self, keep_on_top=self._pinned)
        return self

    def run_async(
        self,
        fn: Callable[[], Any],
        *,
        on_success: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        on_finally: Optional[Callable[[], None]] = None,
    ) -> None:
        """在后台线程执行耗时/RPC 任务，并安全切回主线程更新 UI。"""
        bridge = _AsyncTaskBridge(self)
        self._task_bridges.add(bridge)
        self._pending_tasks += 1

        def _finish(result: Any, exc: Any) -> None:
            self._task_bridges.discard(bridge)
            bridge.deleteLater()
            self._pending_tasks = max(0, self._pending_tasks - 1)
            if self._closed:
                return
            try:
                if exc is not None:
                    if on_error is not None:
                        on_error(exc)
                else:
                    if on_success is not None:
                        on_success(result)
            finally:
                if not self._closed and on_finally is not None:
                    on_finally()

        bridge.completed.connect(_finish, Qt.QueuedConnection)

        def _worker() -> None:
            try:
                value = fn()
            except Exception as exc:  # pragma: no cover - 透传回主线程统一处理
                bridge.completed.emit(None, exc)
            else:
                bridge.completed.emit(value, None)

        threading.Thread(target=_worker, daemon=True).start()

    def wait_for_idle(self, timeout_ms: int = 5000) -> bool:
        """等待当前窗体所有后台异步任务完成并派发完信号（主要供单测使用）。"""
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while self._pending_tasks > 0 and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        QApplication.processEvents()
        return self._pending_tasks == 0

    def _on_theme_changed(self, theme: str) -> None:
        if self._closed:
            return
        if hasattr(self, "result_card") and hasattr(self, "result_text"):
            self._refresh_result_banner_style()
        self.on_theme_changed(theme)
        self.update()

    def on_theme_changed(self, _theme: str) -> None:
        """供子窗体按需覆写刷新局部内联样式。"""

    def _refresh_result_banner_style(self) -> None:
        self.result_card.setStyleSheet(
            f"background-color: {COLORS.status_success_bg};"
            f"border: 1px solid {COLORS.status_success_border}; border-radius: {RADII.control}px;"
        )
        self.result_text.setStyleSheet(
            f"color: {COLORS.status_success_fg}; font-size: {FONTS.small_size}px; font-weight: 600;"
            "background: transparent; border: none;"
        )

    def _build_header_card(
        self,
        title: str,
        subtitle: str,
        job: str,
        *,
        step: str = "",
        steps: Sequence[str] = (),
        on_step_changed: Optional[Callable[[str], None]] = None,
        on_refresh: Optional[Callable[[], None]] = None,
    ) -> Tuple[QFrame, Optional[QComboBox]]:
        card = QFrame(self)
        card.setProperty("headerCard", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(SPACING.md, 10, SPACING.md, 10)
        layout.setSpacing(SPACING.sm)

        pix = load_logo_pixmap(28)
        if pix is not None:
            logo = QLabel(card)
            logo.setPixmap(pix)
            layout.addWidget(logo)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title_lbl = QLabel(title, card)
        title_lbl.setProperty("role", "pageTitle")
        sub_lbl = QLabel(subtitle, card)
        sub_lbl.setProperty("role", "muted")
        sub_lbl.setVisible(bool(subtitle.strip()))
        self._header_subtitle_label = sub_lbl
        col.addWidget(title_lbl)
        col.addWidget(sub_lbl)
        layout.addLayout(col)
        layout.addStretch(1)

        job_badge = QLabel(f"JOB: {job.upper()}", card)
        job_badge.setProperty("badge", "brand")
        self._header_job_badge = job_badge
        layout.addWidget(job_badge, 0, Qt.AlignVCenter)

        step_combo: Optional[QComboBox] = None
        if steps or on_step_changed is not None:
            step_lbl = QLabel("STEP:", card)
            step_lbl.setProperty("role", "secondary")
            layout.addWidget(step_lbl, 0, Qt.AlignVCenter)

            step_combo = QComboBox(card)
            items = list(steps) or ([step] if step else [])
            if step and step not in items:
                items.insert(0, step)
            step_combo.addItems(items)
            if step in items:
                step_combo.setCurrentText(step)
            step_combo.setMinimumWidth(92)
            if on_step_changed is not None:
                step_combo.currentTextChanged.connect(on_step_changed)
            layout.addWidget(step_combo, 0, Qt.AlignVCenter)
        elif step:
            step_badge = QLabel(f"STEP: {step.upper()}", card)
            step_badge.setProperty("badge", "brand")
            layout.addWidget(step_badge, 0, Qt.AlignVCenter)

        if on_refresh is not None:
            self.btn_refresh = QPushButton("刷新", card)
            self.btn_refresh.setProperty("variant", "pin")
            self.btn_refresh.setCursor(QCursor(Qt.PointingHandCursor))
            self.btn_refresh.setToolTip("从 Genesis 重新读取最新工单、图层与选区状态")
            self.btn_refresh.clicked.connect(on_refresh)
            layout.addWidget(self.btn_refresh, 0, Qt.AlignVCenter)

        self.btn_pin = QPushButton("置顶", card)
        self.btn_pin.setProperty("variant", "pin")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setChecked(False)
        self.btn_pin.setToolTip("开启后窗口保持在 Genesis 上方")
        self.btn_pin.toggled.connect(self._on_toggle_pin)
        layout.addWidget(self.btn_pin, 0, Qt.AlignVCenter)
        return card, step_combo

    def update_header_job(self, job: str) -> None:
        if self._header_job_badge is not None and job:
            self._header_job_badge.setText(f"JOB: {job.upper()}")

    @staticmethod
    def sync_step_combo(
        step_combo: Optional[QComboBox],
        steps: Sequence[str],
        target_step: str,
    ) -> None:
        """静默刷新顶栏 STEP 下拉列表并定位目标 Step，不触发切换回调。"""
        if step_combo is None:
            return
        items = [name for name in steps if name] or ([target_step] if target_step else [])
        if target_step and target_step not in items:
            items.insert(0, target_step)
        step_combo.blockSignals(True)
        try:
            step_combo.clear()
            step_combo.addItems(items)
            if target_step in items:
                step_combo.setCurrentText(target_step)
        finally:
            step_combo.blockSignals(False)

    def _build_result_banner(self) -> QFrame:
        self.result_card = QFrame(self)
        self.result_card.setVisible(False)
        self.result_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        row = QHBoxLayout(self.result_card)
        row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        row.setSpacing(SPACING.sm)

        self.result_text = QLabel("", self.result_card)
        self.result_text.setWordWrap(True)
        row.addWidget(self.result_text, 1)

        self.btn_open_result = QPushButton("打开目录", self.result_card)
        self.btn_open_result.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_open_result.clicked.connect(lambda: open_in_explorer(self._last_result_path))
        row.addWidget(self.btn_open_result)
        self._refresh_result_banner_style()
        return self.result_card

    def show_result_banner(self, text: str, open_path: str) -> None:
        self._last_result_path = open_path
        self.result_text.setText(text)
        self.result_card.setVisible(True)

    def hide_result_banner(self) -> None:
        if hasattr(self, "result_card"):
            self.result_card.setVisible(False)

    def show_error(self, title: str, message: str) -> int:
        """展示带复制详情与打开日志目录的统一报错框。"""
        return show_error_dialog(self, title, message)

    def _build_footer(
        self,
        ok_text: str,
        *,
        cancel_text: str = "关闭",
        on_ok: Optional[Callable[[], None]] = None,
        on_cancel: Optional[Callable[[], None]] = None,
        show_ok: bool = True,
    ) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)

        self.status_label = QLabel("", self)
        self.status_label.setProperty("role", "secondary")
        footer.addWidget(self.status_label)
        footer.addStretch(1)

        self.btn_cancel = QPushButton(cancel_text, self)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(on_cancel if on_cancel is not None else self._on_cancel)
        footer.addWidget(self.btn_cancel)

        self.btn_ok: Optional[QPushButton] = None
        if show_ok:
            self.btn_ok = QPushButton(ok_text, self)
            self.btn_ok.setProperty("variant", "primary")
            self.btn_ok.setDefault(True)
            self.btn_ok.setCursor(QCursor(Qt.PointingHandCursor))
            if on_ok is not None:
                self.btn_ok.clicked.connect(on_ok)
            footer.addWidget(self.btn_ok)
        return footer

    def bind_standard_shortcuts(
        self,
        on_confirm: Optional[Callable[[], None]] = None,
        on_cancel: Optional[Callable[[], None]] = None,
    ) -> None:
        QShortcut(
            QKeySequence(Qt.Key_Escape),
            self,
            activated=on_cancel if on_cancel is not None else self._on_cancel,
        )
        if on_confirm is not None:
            QShortcut(QKeySequence("Ctrl+Return"), self, activated=on_confirm)
            QShortcut(QKeySequence("Ctrl+Enter"), self, activated=on_confirm)

    def finalize_window(
        self,
        preferred_w: int,
        preferred_h: int = 0,
        *,
        min_w: int = 480,
        min_h: int = 0,
        auto_height: bool = False,
    ) -> None:
        """在布局全部构建完毕后再确定窗体尺寸，防止硬编码高度压扁内容行。"""
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            max_w = max(min_w, geo.width() - 64)
            max_h = max(320, int(geo.height() * 0.88))
        else:
            geo = None
            max_w = max(min_w, preferred_w)
            max_h = max(480, preferred_h or 640)

        self.ensurePolished()
        w = min(max(preferred_w, self.minimumSizeHint().width()), max_w)
        self.setMinimumWidth(min(min_w, w))

        if auto_height:
            self.resize(w, 100)
            if self.layout() is not None:
                self.layout().activate()
            hint_h = max(self.sizeHint().height(), self.minimumSizeHint().height()) + SPACING.sm
            h = min(max(hint_h, min_h), max_h)
            self.setMinimumHeight(min(h, max_h))
            self.resize(w, h)
        else:
            target_h = max(preferred_h or 600, self.minimumSizeHint().height() + SPACING.sm)
            h = min(target_h, max_h)
            floor_h = min(min_h or 480, h)
            self.setMinimumHeight(floor_h)
            self.resize(w, h)

        if geo is not None:
            x = geo.x() + max(0, (geo.width() - self.width()) // 2)
            y = geo.y() + max(0, (geo.height() - self.height()) // 2)
            self.move(x, y)

    def _on_toggle_pin(self, checked: bool) -> None:
        self._pinned = checked
        set_window_topmost(self, checked)

    def _cleanup_on_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except (TypeError, RuntimeError):
            pass
        self.window_closed.emit()

    def _on_cancel(self) -> None:
        if self._busy or self._pending_tasks > 0:
            if hasattr(self, "status_label"):
                self.status_label.setText("任务正在执行中，请稍候完成后再关闭")
            return
        self.close()

    def done(self, result: int) -> None:
        if self._busy or self._pending_tasks > 0:
            if hasattr(self, "status_label"):
                self.status_label.setText("任务正在执行中，请稍候完成后再关闭")
            return
        self._cleanup_on_close()
        super().done(result)

    def closeEvent(self, event) -> None:
        if self._busy or self._pending_tasks > 0:
            if hasattr(self, "status_label"):
                self.status_label.setText("任务正在执行中，请稍候完成后再关闭")
            event.ignore()
            return
        self._cleanup_on_close()
        super().closeEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._brought_once:
            self._brought_once = True
            QTimer.singleShot(0, self._activate_window)

    def _activate_window(self):
        if self.isVisible():
            bring_to_front(self, keep_on_top=self._pinned)
