"""Char controls."""

from __future__ import annotations

from typing import Callable, Optional
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout,
    QWidget,
)
from .base_dialog import repolish
from .tokens import SPACING
from .window_utils import apply_win10_window_chrome


_TIPS = (
    "1. 请先在 Genesis 当前工作层框选一组文字再执行",
    "2. 连续框选期间切换工作层时，后端将实时按活动工作层处理",
)


def _mm_spin(parent: QWidget, default: float, maximum: float = 50.0) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setDecimals(3)
    spin.setRange(0.0, maximum)
    spin.setSingleStep(0.01)
    spin.setValue(default)
    spin.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return spin


class _SelectionBar(QWidget):
    """右上角置顶悬浮连续框选栏：纯 UI 组件，完整支持浅/深双主题。"""

    def __init__(
        self,
        summary: str,
        work_layer: str = "",
        parent: Optional[QWidget] = None,
        on_closed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._on_closed = on_closed
        self._closing_silently = False
        self.setWindowTitle("转圆点字 · 框选栏")
        self.setWindowFlags(Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setProperty("canvas", True)
        self.setObjectName("charEditSelectionBar")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        outer.setSpacing(0)

        self._card = QFrame(self)
        self._card.setProperty("card", True)
        root = QVBoxLayout(self._card)
        root.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        root.setSpacing(SPACING.xs)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACING.sm)
        title = QLabel("连续框选 · 转圆点字", self._card)
        title.setProperty("role", "sectionTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.layer_badge = QLabel(f"层: {work_layer or '实时读取'}", self._card)
        self.layer_badge.setProperty("badge", "brand")
        self.layer_badge.setObjectName("charEditSelectionLayer")
        head.addWidget(self.layer_badge)
        root.addLayout(head)

        hint = QLabel("请在 Genesis 图形上框选一组文字，选好后点「执行修正」。", self._card)
        hint.setProperty("role", "muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.summary_label = QLabel(summary, self._card)
        self.summary_label.setProperty("role", "monoSmall")
        self.summary_label.setWordWrap(True)
        self.summary_label.setObjectName("charEditSelectionSummary")
        root.addWidget(self.summary_label)

        self.status_label = QLabel("已修正 0 组 · 可继续框选下一组文字", self._card)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("charEditSelectionStatus")
        root.addWidget(self.status_label)

        row = QHBoxLayout()
        row.setContentsMargins(0, SPACING.xs, 0, 0)
        row.setSpacing(SPACING.sm)
        row.addStretch(1)
        self.cancel_button = QPushButton("完成退出", self._card)
        self.cancel_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.cancel_button.setObjectName("charEditSelectCancel")
        row.addWidget(self.cancel_button)
        self.execute_button = QPushButton("执行修正", self._card)
        self.execute_button.setProperty("variant", "primary")
        self.execute_button.setDefault(True)
        self.execute_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.execute_button.setObjectName("charEditSelectExecute")
        row.addWidget(self.execute_button)
        root.addLayout(row)

        outer.addWidget(self._card)
        self.setMinimumWidth(330)
        self.refresh_theme()

    def set_summary(self, summary: str) -> None:
        self.summary_label.setText(summary)

    def set_work_layer(self, work_layer: str) -> None:
        self.layer_badge.setText(f"层: {work_layer or '实时读取'}")

    def set_busy(self, busy: bool) -> None:
        self.execute_button.setEnabled(not busy)
        self.cancel_button.setEnabled(not busy)
        self.execute_button.setText("修正中…" if busy else "执行修正")
        QApplication.processEvents()

    def set_done_count(self, count: int, message: str = "", *, is_error: bool = False) -> None:
        if message:
            text = f"已修正 {count} 组 · {message}"
        else:
            text = f"已修正 {count} 组 · 可继续框选下一组文字"
        self.status_label.setText(text)
        self.status_label.setToolTip(message or text)
        self.status_label.setProperty("role", "secondary" if not is_error else "muted")
        self.status_label.setProperty("badge", "danger" if is_error else "")
        repolish(self.status_label)

    def refresh_theme(self) -> None:
        apply_win10_window_chrome(self)
        repolish(self)
        repolish(self._card)
        repolish(self.layer_badge)
        repolish(self.status_label)
        self.update()

    def place_top_right(self, margin: int = 16) -> None:
        """固定到主屏幕可用区域右上角，避免遮挡 Genesis 图形中央。"""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        x = geo.right() - self.width() - margin
        y = geo.top() + margin
        self.move(max(geo.left(), x), max(geo.top(), y))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_theme()
        self.place_top_right()

    def closeEvent(self, event) -> None:
        if not self._closing_silently and self._on_closed is not None:
            self._on_closed()
        super().closeEvent(event)
