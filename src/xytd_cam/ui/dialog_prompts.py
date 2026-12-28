"""二次确认、内联确认与操作状态提示。"""

from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter
from PyQt5.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QToolTip, QVBoxLayout, QWidget

from .liquid_theme import get_theme_manager
from .tokens import COLORS, FONTS, MOTION, RADII, SPACING
from .icon_paint import render_vector_pixmap
from .window_effects import is_reduced_motion_enabled, lerp_color, motion_duration
from .window_presentation import apply_win10_window_chrome


def _style_prompt_header(icon: QLabel, heading: QLabel, *, danger: bool) -> None:
    bg = COLORS.status_danger_bg if danger else COLORS.status_warn_bg
    fg = COLORS.status_danger_fg if danger else COLORS.status_warn_fg
    radius = min(RADII.pill, icon.width() // 2, icon.height() // 2)
    icon.setStyleSheet(f"background-color: {bg}; border: none; border-radius: {radius}px;")
    icon.setPixmap(render_vector_pixmap("error", 18, fg, stroke_width=1.8))
    heading.setStyleSheet(f"color: {fg}; font-weight: 700; background: transparent;")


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

        self._tone = tone
        self._icon_lbl = QLabel(card)
        self._icon_lbl.setFixedSize(32, 32)
        self._icon_lbl.setAlignment(Qt.AlignCenter)
        card_row.addWidget(self._icon_lbl, 0, Qt.AlignTop)

        msg_col = QVBoxLayout()
        msg_col.setContentsMargins(0, 0, 0, 0)
        msg_col.setSpacing(4)
        self._head_lbl = QLabel(title, card)
        self._head_lbl.setProperty("role", "sectionTitle")
        msg_lbl = QLabel(message, card)
        msg_lbl.setWordWrap(True)
        msg_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        msg_lbl.setStyleSheet("background: transparent;")
        msg_col.addWidget(self._head_lbl)
        msg_col.addWidget(msg_lbl)
        card_row.addLayout(msg_col, 1)
        root.addWidget(card)
        self._refresh_theme_styles()
        get_theme_manager().subscribe(self, "_on_theme_changed")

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

    def _refresh_theme_styles(self) -> None:
        _style_prompt_header(self._icon_lbl, self._head_lbl, danger=self._tone == "danger")

    def _on_theme_changed(self, _theme: str) -> None:
        apply_win10_window_chrome(self)
        self._refresh_theme_styles()
        self.update()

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
        self.setObjectName("inlineConfirmBar")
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

        self._reveal_full_h: int = 0
        self._reveal_anim = QVariantAnimation(self)
        self._reveal_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._reveal_anim.valueChanged.connect(self._on_reveal_step)
        self._reveal_anim.finished.connect(self._on_reveal_finished)
        self._apply_warn_style()
        get_theme_manager().subscribe(self, "_apply_warn_style")

    def _apply_warn_style(self, _theme: str = "") -> None:
        self.setStyleSheet(
            f"QFrame#inlineConfirmBar {{ background-color: {COLORS.status_warn_bg};"
            f" border: 1px solid {COLORS.status_warn_border}; border-radius: {RADII.control}px; }}"
        )

    def _calc_full_height(self) -> int:
        layout = self.layout()
        if layout is not None:
            layout.activate()
        width = self.width()
        if width <= 20:
            parent = self.parentWidget()
            if parent is not None and parent.width() > 20:
                width = max(20, parent.width() - 24)
            else:
                width = max(120, self.sizeHint().width())
        hfw = self.heightForWidth(width) if self.hasHeightForWidth() else -1
        return max(0, int(max(hfw, self.sizeHint().height(), self.minimumSizeHint().height())))

    def _on_reveal_step(self, value: object) -> None:
        t = max(0.0, min(1.0, float(value)))
        self.setMaximumHeight(max(0, int(round(self._reveal_full_h * t))))

    def _on_reveal_finished(self) -> None:
        self.setMaximumHeight(16777215)
        self.updateGeometry()

    def show_prompt(self, text: str) -> None:
        was_visible = self.isVisible()
        self.label.setText(text)
        self._reveal_anim.stop()
        self.setMaximumHeight(16777215)
        self.setVisible(True)
        parent = self.parentWidget()
        can_animate = (
            not was_visible
            and parent is not None
            and parent.isVisible()
            and not is_reduced_motion_enabled()
        )
        dur = motion_duration(MOTION.normal) if can_animate else 0
        if dur > 0:
            full_h = self._calc_full_height()
            if full_h > 0:
                self._reveal_full_h = full_h
                self.setMaximumHeight(0)
                self._reveal_anim.setDuration(dur)
                self._reveal_anim.setStartValue(0.0)
                self._reveal_anim.setEndValue(1.0)
                self._reveal_anim.start()

    def clear_prompt(self) -> None:
        self._reveal_anim.stop()
        self.setMaximumHeight(16777215)
        self.setVisible(False)
        self.label.clear()


class StatusBanner(QFrame):
    """自绘无框状态提示横幅（支持 info/warn/danger/success，展示带平滑舒展淡入动效，实时响应双主题）。"""

    def __init__(self, parent: Optional[QWidget] = None, text: str = "", level: str = "info") -> None:
        super().__init__(parent)
        self.setObjectName("statusBanner")
        self.level = level or "info"
        self._reveal = 1.0
        self._reveal_anim = QVariantAnimation(self)
        self._reveal_anim.setDuration(MOTION.normal)
        self._reveal_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._reveal_anim.valueChanged.connect(self._on_reveal_step)

        self.label = QLabel(text, self)
        self.label.setWordWrap(True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.addWidget(self.label, 1)
        self.refresh()
        get_theme_manager().subscribe(self, "refresh")
        if not text:
            self.hide()

    def _on_reveal_step(self, value: object) -> None:
        self._reveal = max(0.0, min(1.0, float(value)))
        self.update()

    def set_banner(self, level: str, text: str) -> None:
        was_visible = self.isVisible()
        self.level = level or "info"
        self.label.setText(text)
        self.refresh()
        should_show = bool(text)
        self.setVisible(should_show)
        self._reveal_anim.stop()
        parent = self.parentWidget()
        can_animate = (
            should_show
            and not was_visible
            and parent is not None
            and parent.isVisible()
            and not is_reduced_motion_enabled()
        )
        dur = motion_duration(MOTION.normal) if can_animate else 0
        if dur > 0:
            self._reveal = 0.0
            self._reveal_anim.setDuration(dur)
            self._reveal_anim.setStartValue(0.0)
            self._reveal_anim.setEndValue(1.0)
            self._reveal_anim.start()
        else:
            self._reveal = 1.0
            self.update()

    def refresh(self, *_args) -> None:
        fg = getattr(COLORS, f"status_{self.level}_fg", COLORS.status_info_fg)
        self.label.setProperty("role", "secondary")
        self.label.setStyleSheet(
            f"color: {fg}; font-weight: 600;"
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
        reveal_h = max(2.0, h * (0.28 + 0.72 * t))
        painter.setOpacity(0.25 + 0.75 * t)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(
            QRectF(0.0, 0.0, w, reveal_h),
            float(RADII.control),
            float(RADII.control),
        )
        painter.end()


class _HelpBadge(QLabel):
    """视觉 18x18、可触发热区 28x28 的口径提示徽标，悬停平滑变色，左键点击即时弹出说明。"""

    def __init__(self, tooltip: str, parent: Optional[QWidget] = None) -> None:
        super().__init__("?", parent)
        self._hovered = False
        self._hover_t = 0.0
        self.setFixedSize(28, 28)
        self.setAlignment(Qt.AlignCenter)
        self.setProperty("badge", "help")
        self.setStyleSheet("background: transparent; border: none;")
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip(tooltip)
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_step)
        get_theme_manager().subscribe(self, "_on_theme_changed")

    def _on_theme_changed(self, _theme: str) -> None:
        self.update()

    def _on_hover_step(self, value: object) -> None:
        self._hover_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _animate_hover(self, hovered: bool) -> None:
        target = 1.0 if hovered else 0.0
        self._hover_anim.stop()
        dist = abs(target - self._hover_t)
        dur = motion_duration(MOTION.micro, ratio=dist, min_ms=50) if (self.isVisible() and dist > 0.001) else 0
        if dur > 0:
            self._hover_anim.setDuration(dur)
            self._hover_anim.setStartValue(self._hover_t)
            self._hover_anim.setEndValue(target)
            self._hover_anim.start()
        else:
            self._hover_t = target
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._animate_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._animate_hover(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self.toolTip():
                QToolTip.showText(event.globalPos(), self.toolTip(), self)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        radius = 9.0
        t = max(0.0, min(1.0, self._hover_t))
        painter.setPen(Qt.NoPen)
        painter.setBrush(lerp_color(COLORS.bg_subtle, COLORS.bg_selected, t))
        painter.drawEllipse(QPointF(cx, cy), radius, radius)
        font = self.font()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(lerp_color(COLORS.text_muted, COLORS.brand_fg, t))
        painter.drawText(QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0), Qt.AlignCenter, "?")
        painter.end()


def make_help_badge(tooltip: str, parent: Optional[QWidget] = None) -> QLabel:
    """创建统一的 28x28 热区（18x18 视觉圆）口径提示徽标，支持悬停与点击即显。"""
    return _HelpBadge(tooltip, parent)
