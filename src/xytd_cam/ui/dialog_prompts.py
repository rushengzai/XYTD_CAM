"""二次确认、内联确认与操作状态提示。"""

from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter
from PyQt5.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .liquid_theme import get_theme_manager
from .tokens import COLORS, FONTS, RADII, SPACING
from .window_utils import apply_win10_window_chrome, render_vector_pixmap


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
