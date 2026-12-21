"""全模块复用 UI 基座：统一自适应弹窗、顶栏/底栏、结果横幅、勾选行与层类型徽章。"""

from __future__ import annotations

import logging
import math
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from PyQt5.QtCore import QEasingCurve, QObject, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFontMetrics, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QAbstractSpinBox,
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
    QPushButton,
    QShortcut,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .export_widgets import open_in_explorer
from .liquid_theme import get_theme_manager, is_reduced_motion_enabled
from .tokens import APP_VERSION, BRAND_NAME, COLORS, FONTS, RADII, SPACING
from .window_utils import (
    apply_win10_window_chrome,
    bring_to_front,
    install_smooth_scroll,
    load_logo_pixmap,
    make_vector_icon,
    render_vector_pixmap,
)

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


def repolish(widget: QWidget, **props: object) -> None:
    """更新动态属性并刷新 Qt QSS 样式。"""
    for key, value in props.items():
        if widget.property(key) != value:
            widget.setProperty(key, value)
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class CopyButton(QPushButton):
    """统一剪贴板复制按钮：点击后锁宽切柔和成功色阶显示「已复制 ✓」，1.5 秒后复位零位移。"""

    def __init__(self, title: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(title, parent)
        self._default_title = title
        self._saved_min_width: Optional[int] = None
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self._reset_timer = QTimer(self)
        self._reset_timer.setSingleShot(True)
        self._reset_timer.timeout.connect(self._restore)

    def copy(self, text: str) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        if self._saved_min_width is None:
            self._saved_min_width = self.minimumWidth()
            cur_w = max(self.width(), self.sizeHint().width())
            if cur_w > 0:
                self.setMinimumWidth(cur_w)
        self.setText("已复制 ✓")
        repolish(self, copied="true")
        self._reset_timer.start(1500)

    def _restore(self) -> None:
        self.setText(self._default_title)
        repolish(self, copied="false")
        if self._saved_min_width is not None:
            self.setMinimumWidth(self._saved_min_width)
            self._saved_min_width = None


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
            "border: none; border-radius: 16px;"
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

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_win10_window_chrome(self)


def build_error_dialog(parent: Optional[QWidget], title: str, message: str) -> _ErrorDialog:
    """构建带「复制报错」与「打开日志目录」快捷按钮的统一报错弹窗（操作不关窗）。"""
    return _ErrorDialog(parent, title, message)


def show_error_dialog(parent: Optional[QWidget], title: str, message: str) -> int:
    """展示统一报错弹窗，便于产线一键复制详情或定位日志目录。"""
    return build_error_dialog(parent, title, message).exec_()


class ConfirmDialog(QDialog):
    """统一护眼双主题确认弹窗：用于不可逆高危操作前确认，默认聚焦取消按钮防误触。"""

    def __init__(
        self,
        parent: Optional[QWidget],
        title: str,
        message: str,
        *,
        confirm_text: str = "确认执行",
        cancel_text: str = "取消",
        tone: str = "warn",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setProperty("canvas", True)
        self.setMinimumWidth(400)
        self.setMaximumWidth(580)

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        card = QFrame(self)
        card.setProperty("card", True)
        card_row = QHBoxLayout(card)
        card_row.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        card_row.setSpacing(SPACING.md)

        is_danger = tone == "danger"
        badge_bg = COLORS.status_danger_bg if is_danger else COLORS.status_warn_bg
        badge_fg = COLORS.status_danger_fg if is_danger else COLORS.status_warn_fg
        icon_lbl = QLabel(card)
        icon_lbl.setFixedSize(32, 32)
        icon_lbl.setAlignment(Qt.AlignCenter)
        icon_lbl.setStyleSheet(f"background-color: {badge_bg}; border: none; border-radius: 16px;")
        icon_lbl.setPixmap(render_vector_pixmap("error", 18, badge_fg, stroke_width=1.8))
        card_row.addWidget(icon_lbl, 0, Qt.AlignTop)

        msg_col = QVBoxLayout()
        msg_col.setContentsMargins(0, 0, 0, 0)
        msg_col.setSpacing(4)
        head_lbl = QLabel(title, card)
        head_lbl.setProperty("role", "sectionTitle")
        head_lbl.setStyleSheet(f"color: {badge_fg}; font-weight: 700; background: transparent;")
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
        btn_row.addStretch(1)
        self.btn_cancel = QPushButton(cancel_text, self)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.setDefault(True)
        self.btn_confirm = QPushButton(confirm_text, self)
        self.btn_confirm.setProperty("variant", "primary")
        self.btn_confirm.setAutoDefault(False)
        self.btn_confirm.setDefault(False)
        self.btn_confirm.setCursor(QCursor(Qt.PointingHandCursor))
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_confirm)
        root.addLayout(btn_row)

        self.btn_cancel.clicked.connect(self.reject)
        self.btn_confirm.clicked.connect(self.accept)
        self.btn_cancel.setFocus()
        self.adjustSize()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_win10_window_chrome(self)


def show_confirm_dialog(
    parent: Optional[QWidget],
    title: str,
    message: str,
    *,
    confirm_text: str = "确认执行",
    cancel_text: str = "取消",
    tone: str = "warn",
) -> bool:
    """弹出统一护眼确认框，用户显式确认返回 True。"""
    dlg = ConfirmDialog(
        parent,
        title,
        message,
        confirm_text=confirm_text,
        cancel_text=cancel_text,
        tone=tone,
    )
    return dlg.exec_() == QDialog.Accepted


class InlineConfirmBar(QFrame):
    """共享内联二次确认条（对齐无框色阶分层，配合 BaseToolDialog Esc 退避自动取消）。"""

    cancelled = pyqtSignal()

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        badge_text: str = "待确认 · 不可撤销",
        cancel_text: str = "取消确认",
    ) -> None:
        super().__init__(parent)
        self.setProperty("ruleBox", True)
        self.setVisible(False)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        row.setSpacing(SPACING.sm)

        self.badge = QLabel(badge_text, self)
        self.badge.setProperty("badge", "warn")
        row.addWidget(self.badge, 0, Qt.AlignVCenter)

        self.label = QLabel("", self)
        self.label.setWordWrap(True)
        self.label.setProperty("role", "secondary")
        row.addWidget(self.label, 1)

        self.btn_cancel = QPushButton(cancel_text, self)
        self.btn_cancel.setProperty("variant", "ghost")
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(self.cancelled.emit)
        row.addWidget(self.btn_cancel, 0, Qt.AlignVCenter)

    def show_prompt(self, text: str) -> None:
        self.label.setText(text)
        self.setVisible(True)

    def clear_prompt(self) -> None:
        self.setVisible(False)
        self.label.clear()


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


class StatusBanner(QFrame):
    """自绘无框状态提示横幅（支持 info/warn/danger/success，展示带轻弹展开动效，实时响应双主题）。"""

    def __init__(self, parent: Optional[QWidget] = None, text: str = "", level: str = "info") -> None:
        super().__init__(parent)
        self.setObjectName("statusBanner")
        self.level = level or "info"
        self._reveal = 1.0
        self._reveal_anim = QVariantAnimation(self)
        self._reveal_anim.setDuration(190)
        curve = QEasingCurve(QEasingCurve.OutBack)
        curve.setOvershoot(0.95)
        self._reveal_anim.setEasingCurve(curve)
        self._reveal_anim.valueChanged.connect(self._on_reveal_step)

        self.label = QLabel(text, self)
        self.label.setWordWrap(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.addWidget(self.label, 1)
        self.refresh()
        get_theme_manager().theme_changed.connect(self.refresh)
        if not text:
            self.hide()

    def _on_reveal_step(self, value: object) -> None:
        self._reveal = float(value)
        self.update()

    def set_banner(self, level: str, text: str) -> None:
        was_visible = self.isVisible()
        self.level = level or "info"
        self.label.setText(text)
        self.refresh()
        should_show = bool(text)
        self.setVisible(should_show)
        if should_show and not was_visible and self.parentWidget() is not None and self.parentWidget().isVisible():
            self._reveal_anim.stop()
            self._reveal = 0.0
            self._reveal_anim.setStartValue(0.0)
            self._reveal_anim.setEndValue(1.0)
            self._reveal_anim.start()
        else:
            self._reveal_anim.stop()
            self._reveal = 1.0
            self.update()

    def refresh(self, *_args) -> None:
        fg = getattr(COLORS, f"status_{self.level}_fg", COLORS.status_info_fg)
        self.label.setStyleSheet(
            f"color: {fg}; font-size: {FONTS.small_size}px; font-weight: 600;"
            "background: transparent; border: none;"
        )
        self.update()

    def paintEvent(self, _event) -> None:
        tone = f"status_{self.level}"
        bg = getattr(COLORS, f"{tone}_bg", COLORS.status_info_bg)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        t = max(0.0, min(1.0, self._reveal))
        painter.setOpacity(0.35 + 0.65 * t)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(
            QRectF(0.0, 0.0, w, h),
            float(RADII.control),
            float(RADII.control),
        )
        painter.end()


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


def tool_progress(service: Any, progress: Optional[dict]) -> dict:
    """工作台注入工具专属进度，独立打开时仅在同一个服务实例内共享。"""
    if progress is not None:
        return progress
    return getattr(service, "__dict__", {}).setdefault("_xytd_tool_progress", {})


def progress_key(job: str, step: str) -> Tuple[str, str]:
    return job.strip().casefold(), step.strip().casefold()


class _HeaderCard(QFrame):
    """自绘圆角裁切顶栏卡片：消除单边粗边框顶角毛刺，并内嵌 2px 忙碌态松绿流光进度条。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setProperty("headerCard", True)
        self.setProperty("headerPainted", True)
        self._busy = False
        self._phase = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(1150)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_step)

    def _on_step(self, value: object) -> None:
        self._phase = float(value)
        self.update()

    def set_busy(self, busy: bool) -> None:
        busy = bool(busy)
        if self._busy == busy:
            return
        self._busy = busy
        if busy and self.isVisible() and not is_reduced_motion_enabled():
            self._phase = 0.0
            self._anim.start()
        else:
            self._anim.stop()
            self._phase = 0.0
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._busy and not is_reduced_motion_enabled() and self._anim.state() != QVariantAnimation.Running:
            self._anim.start()

    def hideEvent(self, event) -> None:
        self._anim.stop()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        w, h = float(self.width()), float(self.height())
        if w <= 1.0 or h <= 1.0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.0, 0.0, w, h), float(RADII.card), float(RADII.card))
        painter.setClipPath(clip)

        grad = QLinearGradient(0.0, 0.0, 0.0, h)
        grad.setColorAt(0.0, QColor(COLORS.bg_header_tint))
        grad.setColorAt(1.0, QColor(COLORS.bg_surface))
        painter.fillRect(QRectF(0.0, 0.0, w, h), grad)

        # 顶部 3px 松林绿品牌识别边（严格随圆角裁切，无尖角毛刺）
        painter.fillRect(QRectF(0.0, 0.0, w, 3.0), QColor(COLORS.brand_primary))

        # 底部 1px 细分割线
        painter.fillRect(QRectF(0.0, h - 1.0, w, 1.0), QColor(COLORS.border))

        # 忙碌态 2px 松绿流光进度条（零布局占位跳动）
        if self._busy:
            bar_y = h - 2.0
            track = QColor(COLORS.brand_accent)
            track.setAlpha(48)
            painter.fillRect(QRectF(0.0, bar_y, w, 2.0), track)
            if is_reduced_motion_enabled():
                solid = QColor(COLORS.brand_accent)
                solid.setAlpha(180)
                painter.fillRect(QRectF(0.0, bar_y, w, 2.0), solid)
            else:
                seg_w = max(56.0, w * 0.28)
                x = -seg_w + (w + seg_w) * self._phase
                beam = QLinearGradient(x, 0.0, x + seg_w, 0.0)
                edge = QColor(COLORS.brand_accent)
                edge.setAlpha(0)
                core = QColor(COLORS.brand_accent)
                core.setAlpha(235)
                beam.setColorAt(0.0, edge)
                beam.setColorAt(0.5, core)
                beam.setColorAt(1.0, edge)
                painter.fillRect(QRectF(x, bar_y, seg_w, 2.0), beam)
        painter.end()


class _ElidedStatusLabel(QLabel):
    """自动右省略底栏状态标签：text() 始终返回完整原文，截断时自动挂接全文 Tooltip。"""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._custom_tooltip: Optional[str] = None
        self._auto_tooltip = ""

    def setText(self, text: str) -> None:  # type: ignore[override]
        super().setText(text)
        self._sync_auto_tooltip()
        self.update()

    def setToolTip(self, tip: str) -> None:  # type: ignore[override]
        self._custom_tooltip = tip if tip else None
        super().setToolTip(tip)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_auto_tooltip()

    def _sync_auto_tooltip(self) -> None:
        if self._custom_tooltip is not None:
            return
        raw = self.text()
        if not raw:
            if self._auto_tooltip:
                self._auto_tooltip = ""
                super().setToolTip("")
            return
        avail = max(0, self.contentsRect().width())
        elided = QFontMetrics(self.font()).elidedText(raw, Qt.ElideRight, avail) if avail > 0 else raw
        target = raw if (avail > 0 and elided != raw) else ""
        if target != self._auto_tooltip:
            self._auto_tooltip = target
            super().setToolTip(target)

    def paintEvent(self, _event) -> None:
        raw = self.text()
        if not raw:
            return
        painter = QPainter(self)
        rect = self.contentsRect()
        elided = QFontMetrics(self.font()).elidedText(raw, Qt.ElideRight, max(0, rect.width()))
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(rect, int(self.alignment()) | Qt.AlignVCenter | Qt.TextSingleLine, elided)
        painter.end()


class _AsyncTaskBridge(QObject):
    """跨线程将后台 RPC 任务结果安全派发回 Qt 主线程。"""

    completed = pyqtSignal(object, object)


class BaseToolDialog(QDialog):
    """统一子功能对话框基类：非模态多窗体、异步任务桥、顶栏/底栏/成功横幅与快捷键。"""

    window_closed = pyqtSignal()

    def __init__(
        self,
        window_title: str,
        parent: Optional[QWidget] = None,
        *,
        version: Optional[str] = None,
    ) -> None:
        super().__init__(parent)
        self._busy_flag = False
        self._pinned = False
        self._brought_once = False
        self._last_result_path = ""
        self._closed = False
        self._pending_tasks = 0
        self._task_bridges: Set[_AsyncTaskBridge] = set()
        self.btn_refresh: Optional[QPushButton] = None
        self._header_card: Optional[_HeaderCard] = None
        self._header_job_badge: Optional[QLabel] = None
        self.setWindowTitle(f"{window_title} {version or APP_VERSION} - {BRAND_NAME}")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        get_theme_manager().theme_changed.connect(self._on_theme_changed)

    @property
    def _busy(self) -> bool:
        return self._busy_flag

    @_busy.setter
    def _busy(self, value: bool) -> None:
        self._busy_flag = bool(value)
        self._sync_busy_indicator()

    def _sync_busy_indicator(self) -> None:
        card = getattr(self, "_header_card", None)
        if card is not None:
            card.set_busy(self._busy_flag or self._pending_tasks > 0)

    @property
    def dialog(self) -> "BaseToolDialog":
        """兼容历史 `*Window.dialog` 访问方式。"""
        return self

    def show_modal(self) -> int:
        """模态显示并强制前台唤醒（不覆写 QDialog.show()）。"""
        self.show()
        bring_to_front(self, keep_on_top=False)
        return self.exec_()

    def current_step(self) -> str:
        combo = getattr(self, "step_combo", None)
        if combo is not None:
            return combo.currentText().strip()
        ctx = getattr(self, "_context", None)
        return getattr(ctx, "step", "")

    def _current_step(self) -> str:
        """兼容沿用旧方法名的工具窗。"""
        return self.current_step()

    def set_busy_controls(self, busy: bool, *controls: object) -> None:
        self._busy = busy
        for control in controls:
            if control is None:
                continue
            if hasattr(control, "set_enabled"):
                control.set_enabled(not busy)
            else:
                control.setEnabled(not busy)

    def exec_service(
        self,
        busy_text: str,
        fn: Callable[[], Any],
        on_ok: Callable[[Any], None],
        *,
        err_title: str = "执行失败",
        err_status: str = "执行失败",
    ) -> None:
        self._set_busy(True, busy_text)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, err_status)
            self.show_error(err_title, str(exc))

        self.run_async(fn, on_success=on_ok, on_error=_on_err)

    def exec_export(
        self,
        busy_text: str,
        fn: Callable[[], Any],
        on_success_banner: Callable[[Any], Tuple[str, str]],
        *,
        err_title: str = "导出失败",
        default_err: str = "导出失败。",
    ) -> None:
        self.hide_result_banner()

        def _on_ok(result: Any) -> None:
            self._set_busy(False, getattr(result, "message", "") or "导出完成")
            if getattr(result, "ok", False):
                text, path = on_success_banner(result)
                self.show_result_banner(text, path)
            else:
                self.show_error(err_title, getattr(result, "message", "") or default_err)

        self.exec_service(busy_text, fn, _on_ok, err_title=err_title, err_status=err_title)

    def reload_step_context(
        self,
        step: Optional[str],
        message: str,
        on_loaded: Callable[[Any], None],
        *,
        resume_keys: Tuple[Tuple[str, str], ...] = (),
    ) -> None:
        prev_job = self._context.job
        prev_step = self.current_step()
        self._set_busy(True, message)

        def _loaded(context: Any) -> None:
            self._context = context
            self.update_header_job(context.job)
            target = context.step
            if not step and prev_job and prev_job.strip().lower() == context.job.strip().lower():
                step_map = {name.strip().lower(): name.strip() for name in context.steps if name.strip()}
                target = step_map.get(prev_step.lower(), target)
            self.sync_step_combo(getattr(self, "step_combo", None), context.steps, target)
            self._set_busy(False, "")
            on_loaded(context)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"刷新失败：{exc}")

        def _load():
            if step:
                return self._service.load_context(step)
            if resume_keys:
                return self._service.load_context(resume_keys=resume_keys)
            return self._service.load_context()

        self.run_async(_load, on_success=_loaded, on_error=_on_err)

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
        self._sync_busy_indicator()

        def _finish(result: Any, exc: Any) -> None:
            self._task_bridges.discard(bridge)
            bridge.deleteLater()
            self._pending_tasks = max(0, self._pending_tasks - 1)
            self._sync_busy_indicator()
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
        apply_win10_window_chrome(self)
        if self.btn_refresh is not None:
            self.btn_refresh.setIcon(
                make_vector_icon("refresh", size=13, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
            )
        if self._header_card is not None:
            self._header_card.update()
        self.on_theme_changed(theme)
        self.update()

    def on_theme_changed(self, _theme: str) -> None:
        """供子窗体按需覆写刷新局部内联样式。"""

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
        card = _HeaderCard(self)
        self._header_card = card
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
            self.btn_refresh.setIcon(
                make_vector_icon("refresh", size=13, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
            )
            self.btn_refresh.setIconSize(QSize(13, 13))
            self.btn_refresh.setAutoDefault(False)
            self.btn_refresh.setCursor(QCursor(Qt.PointingHandCursor))
            self.btn_refresh.setToolTip("从 Genesis 重新读取最新工单、图层与选区状态")
            self.btn_refresh.clicked.connect(on_refresh)
            layout.addWidget(self.btn_refresh, 0, Qt.AlignVCenter)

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
        self.result_card.setProperty("resultBanner", True)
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
        logging.getLogger(__name__).error("[%s] %s：%s", self.windowTitle(), title, message)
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

        self.status_label = _ElidedStatusLabel("", self)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.status_label, 1)

        self.btn_cancel = QPushButton(cancel_text, self)
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(on_cancel if on_cancel is not None else self._on_cancel)
        footer.addWidget(self.btn_cancel)

        self.btn_ok: Optional[QPushButton] = None
        if show_ok:
            self.btn_ok = QPushButton(ok_text, self)
            self.btn_ok.setProperty("variant", "primary")
            self.btn_ok.setAutoDefault(False)
            self.btn_ok.setDefault(False)
            self.btn_ok.setCursor(QCursor(Qt.PointingHandCursor))
            if on_ok is not None:
                self.btn_ok.clicked.connect(on_ok)
            footer.addWidget(self.btn_ok)
        return footer

    def _handle_escape(self, on_cancel: Callable[[], None]) -> None:
        """Esc 分层退避：优先取消内联确认态或清空聚焦搜索框，最后才关闭窗口。"""
        confirm_bar = getattr(self, "confirm_bar", None)
        cancel_confirm = getattr(self, "_cancel_confirm", None)
        if confirm_bar is not None and confirm_bar.isVisible() and callable(cancel_confirm):
            cancel_confirm()
            return
        focus = self.focusWidget()
        if isinstance(focus, QLineEdit) and focus.isClearButtonEnabled() and focus.text():
            focus.clear()
            return
        on_cancel()

    def keyPressEvent(self, event) -> None:
        # 禁止输入控件内普通回车冒泡到 QDialog 默认按钮造成误执行，统一用 Ctrl+Enter 确认。
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ControlModifier):
            focus = self.focusWidget()
            if isinstance(focus, QAbstractSpinBox):
                focus.interpretText()
                event.accept()
                return
            if isinstance(focus, (QLineEdit, QComboBox)):
                event.accept()
                return
        super().keyPressEvent(event)

    def bind_standard_shortcuts(
        self,
        on_confirm: Optional[Callable[[], None]] = None,
        on_cancel: Optional[Callable[[], None]] = None,
    ) -> None:
        cancel_fn = on_cancel if on_cancel is not None else self._on_cancel
        QShortcut(
            QKeySequence(Qt.Key_Escape),
            self,
            activated=lambda: self._handle_escape(cancel_fn),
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
            hint_h = max(self.sizeHint().height(), self.minimumSizeHint().height()) + 8
            h = min(max(hint_h, min_h), max_h)
            self.setMinimumHeight(min(h, max_h))
            self.resize(w, h)
        else:
            target_h = max(preferred_h or 600, self.minimumSizeHint().height() + 8)
            h = min(target_h, max_h)
            floor_h = min(min_h or 480, h)
            self.setMinimumHeight(floor_h)
            self.resize(w, h)

        if geo is not None:
            x = geo.x() + max(0, (geo.width() - self.width()) // 2)
            y = geo.y() + max(0, (geo.height() - self.height()) // 2)
            self.move(x, y)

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
        apply_win10_window_chrome(self)
        if not self._brought_once:
            self._brought_once = True
            QTimer.singleShot(0, lambda: self.isVisible() and bring_to_front(self, keep_on_top=False))


class LayerSelectionDialog(BaseToolDialog):
    """铜皮处理与删除重孔的显式多选。刷新锁定期间允许清空，禁止新增选择。"""

    def __init__(self, window_title: str, parent: Optional[QWidget] = None, *,
                 version: Optional[str] = None) -> None:
        super().__init__(window_title, parent, version=version)
        self._selected: Set[str] = set()
        self._needs_refresh = False
        self._rows: Dict[str, LayerSelectRow] = {}
        self._last_anchor_layer: Optional[str] = None

    def _layer_names(self) -> Tuple[str, ...]:
        """由工具提供当前矩阵顺序下的可选层名。"""
        raise NotImplementedError

    def _visible_layer_names(self) -> Tuple[str, ...]:
        names = self._layer_names()
        card = getattr(self, "_layer_card", None)
        if card is None or not getattr(card, "items", None):
            return names
        hidden = {key for key, item in card.items if item.isHidden()}
        if not hidden:
            return names
        return tuple(name for name in names if name.lower() not in hidden)

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy or self._needs_refresh:
            return
        select_target = name not in self._selected
        modifiers = QApplication.keyboardModifiers()
        anchor = self._last_anchor_layer
        visible_names = self._visible_layer_names()
        if (
            (modifiers & Qt.ShiftModifier)
            and anchor is not None
            and anchor in visible_names
            and name in visible_names
        ):
            start_idx = visible_names.index(anchor)
            end_idx = visible_names.index(name)
            low, high = (start_idx, end_idx) if start_idx <= end_idx else (end_idx, start_idx)
            for layer_name in visible_names[low : high + 1]:
                if select_target:
                    self._selected.add(layer_name)
                else:
                    self._selected.discard(layer_name)
                row = self._rows.get(layer_name)
                if row is not None:
                    row.set_checked(layer_name in self._selected)
        else:
            if select_target:
                self._selected.add(name)
            else:
                self._selected.discard(name)
            row = self._rows.get(name)
            if row is not None:
                row.set_checked(name in self._selected)
        self._last_anchor_layer = name
        self._refresh_summary()

    def _select_all(self) -> None:
        if self._busy or self._needs_refresh:
            return
        self._selected = set(self._layer_names())
        self._last_anchor_layer = None
        for row in self._rows.values():
            row.set_checked(True)
        self._refresh_summary()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._selected.clear()
        self._last_anchor_layer = None
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()

    def _selected_layers(self) -> Tuple[str, ...]:
        """严格按矩阵原序返回已勾选图层。"""
        return tuple(name for name in self._layer_names() if name in self._selected)

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy or self._needs_refresh:
            return
        self._reload_context(self.current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)
