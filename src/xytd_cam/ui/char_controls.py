"""Char controls."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QCursor, QKeySequence
from PyQt5.QtWidgets import (
    QApplication, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QShortcut, QSizePolicy,
    QVBoxLayout, QWidget,
)
from .base_dialog import repolish
from .dialog_layout import _HeaderCard
from .liquid_theme import get_theme_manager
from .tokens import SPACING
from .window_utils import apply_win10_window_chrome, bring_to_front

_SAVED_BAR_POS: Dict[str, QPoint] = {}


_TIPS = (
    "1. 请先在 Genesis 当前工作层框选一组或多组文字（支持原文字、已打散线/圆点及 surface 实体）",
    "2. 默认「自动」识别横排、旋转竖排、正立竖排与任意斜角，整组统一等比缩放",
    "3. 字符高度与间距均按油墨外轮廓（表面到表面）计算，连续框选期间实时跟随活动工作层",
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
    """方案 B 精密 HUD 悬浮连续框选栏：多屏自适应、位置记忆、键盘直跑、可选预设快切与实时换肤。"""

    def __init__(
        self,
        summary: str,
        work_layer: str = "",
        parent: Optional[QWidget] = None,
        on_closed: Optional[Callable[[], None]] = None,
        *,
        title: str = "连续框选 · 转圆点字",
        hint: str = "请在 Genesis 图形上框选一组文字，选好后按 Space 或点「执行修正」。",
        execute_text: str = "执行修正",
        busy_text: str = "修正中…",
        done_prefix: str = "已修正",
        done_unit: str = "组",
        idle_tip: str = "可继续框选下一组文字",
        object_name: str = "charEditSelectionBar",
        window_title: str = "转圆点字 · 框选栏",
        quick_presets: Sequence[Tuple[str, Any]] = (),
        preset_label: str = "",
        active_preset: Any = None,
        on_preset_selected: Optional[Callable[[Any], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._on_closed = on_closed
        self._closing_silently = False
        self._placed_once = False
        self._user_moved = False
        self._execute_text = execute_text
        self._busy_text = busy_text
        self._done_prefix = done_prefix
        self._done_unit = done_unit
        self._idle_tip = idle_tip
        self._preset_buttons: List[Tuple[Any, QPushButton]] = []
        self._on_preset_selected = on_preset_selected
        self.setWindowTitle(window_title)
        self.setWindowFlags(Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setProperty("canvas", True)
        self.setObjectName(object_name)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        outer.setSpacing(0)

        self._card = _HeaderCard(self)
        root = QVBoxLayout(self._card)
        root.setContentsMargins(SPACING.md, 9, SPACING.md, SPACING.sm)
        root.setSpacing(6)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACING.sm)
        title_lbl = QLabel(title, self._card)
        title_lbl.setProperty("role", "sectionTitle")
        head.addWidget(title_lbl)
        head.addStretch(1)
        self.layer_badge = QLabel(f"层: {work_layer or '实时读取'}", self._card)
        self.layer_badge.setProperty("badge", "brand")
        self.layer_badge.setObjectName("charEditSelectionLayer")
        head.addWidget(self.layer_badge)
        root.addLayout(head)

        hint_lbl = QLabel(hint, self._card)
        hint_lbl.setProperty("role", "muted")
        hint_lbl.setWordWrap(True)
        root.addWidget(hint_lbl)

        self.summary_label = QLabel(summary, self._card)
        self.summary_label.setProperty("role", "monoSmall")
        self.summary_label.setWordWrap(True)
        self.summary_label.setObjectName("charEditSelectionSummary")
        root.addWidget(self.summary_label)

        if quick_presets and on_preset_selected is not None:
            preset_row = QHBoxLayout()
            preset_row.setContentsMargins(0, 0, 0, 0)
            preset_row.setSpacing(4)
            if preset_label:
                p_lbl = QLabel(preset_label, self._card)
                p_lbl.setProperty("role", "muted")
                preset_row.addWidget(p_lbl)
            for label, val in quick_presets:
                p_btn = QPushButton(label, self._card)
                p_btn.setProperty("variant", "choice")
                p_btn.setCursor(QCursor(Qt.PointingHandCursor))
                p_btn.setAutoDefault(False)
                p_btn.clicked.connect(lambda _c=False, v=val: self._trigger_preset(v))
                preset_row.addWidget(p_btn)
                self._preset_buttons.append((val, p_btn))
            preset_row.addStretch(1)
            root.addLayout(preset_row)
            self.set_active_preset(active_preset)

        self.status_label = QLabel(self._format_done_text(0), self._card)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("charEditSelectionStatus")
        root.addWidget(self.status_label)

        row = QHBoxLayout()
        row.setContentsMargins(0, SPACING.xs, 0, 0)
        row.setSpacing(6)
        kbd_tip = QLabel("Space 执行 · Esc 退出", self._card)
        kbd_tip.setProperty("badge", "kbd")
        row.addWidget(kbd_tip, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.cancel_button = QPushButton("完成退出", self._card)
        self.cancel_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setObjectName("charEditSelectCancel")
        row.addWidget(self.cancel_button)
        self.execute_button = QPushButton(execute_text, self._card)
        self.execute_button.setProperty("variant", "primary")
        self.execute_button.setDefault(True)
        self.execute_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.execute_button.setObjectName("charEditSelectExecute")
        row.addWidget(self.execute_button)
        root.addLayout(row)

        outer.addWidget(self._card)
        self.setMinimumWidth(348)

        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._trigger_execute_shortcut)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._trigger_execute_shortcut)
        QShortcut(QKeySequence(Qt.Key_Space), self, activated=self._trigger_execute_shortcut)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._trigger_cancel_shortcut)

        get_theme_manager().theme_changed.connect(self._on_theme_signal)
        self.refresh_theme()

    def _trigger_preset(self, value: Any) -> None:
        self.set_active_preset(value)
        if self._on_preset_selected is not None:
            self._on_preset_selected(value)

    def set_active_preset(self, value: Any) -> None:
        for preset_val, btn in self._preset_buttons:
            matched = (
                abs(float(preset_val) - float(value)) < 1e-6
                if isinstance(preset_val, (int, float)) and isinstance(value, (int, float))
                else preset_val == value
            )
            repolish(btn, active="true" if matched else "false")

    def _trigger_execute_shortcut(self) -> None:
        if self.execute_button.isEnabled():
            self.execute_button.click()

    def _trigger_cancel_shortcut(self) -> None:
        if self.cancel_button.isEnabled():
            self.cancel_button.click()

    def _on_theme_signal(self, _theme: str) -> None:
        self.refresh_theme()

    def _format_done_text(self, count: int, message: str = "") -> str:
        head = f"{self._done_prefix} {count} {self._done_unit}"
        return f"{head} · {message or self._idle_tip}"

    def set_summary(self, summary: str) -> None:
        self.summary_label.setText(summary)

    def set_work_layer(self, work_layer: str) -> None:
        self.layer_badge.setText(f"层: {work_layer or '实时读取'}")

    def set_busy(self, busy: bool) -> None:
        self.execute_button.setEnabled(not busy)
        self.cancel_button.setEnabled(not busy)
        for _val, btn in self._preset_buttons:
            btn.setEnabled(not busy)
        self.execute_button.setText(self._busy_text if busy else self._execute_text)
        QApplication.processEvents()

    def set_done_count(self, count: int, message: str = "", *, is_error: bool = False) -> None:
        text = self._format_done_text(count, message)
        self.status_label.setText(text)
        self.status_label.setToolTip(message or text)
        self.status_label.setProperty("role", "secondary" if not is_error else "muted")
        self.status_label.setProperty("badge", "danger" if is_error else "")
        repolish(self.status_label)

    def refresh_theme(self) -> None:
        apply_win10_window_chrome(self)
        repolish(self)
        repolish(self._card)
        self._card.update()
        repolish(self.layer_badge)
        repolish(self.status_label)
        self.update()

    def place_top_right(self, margin: int = 16) -> None:
        """优先恢复用户上次拖拽位置，否则定位至当前光标/活动屏幕可用区域右上角。"""
        saved = _SAVED_BAR_POS.get(self.objectName())
        self.adjustSize()
        if saved is not None:
            screen = QApplication.screenAt(saved)
            if screen is not None:
                geo = screen.availableGeometry()
                x = max(geo.left(), min(geo.right() - self.width(), saved.x()))
                y = max(geo.top(), min(geo.bottom() - self.height(), saved.y()))
                self.move(x, y)
                self._placed_once = True
                return
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        x = geo.right() - self.width() - margin
        y = geo.top() + margin
        self.move(max(geo.left(), x), max(geo.top(), y))
        self._placed_once = True

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self._placed_once and self.isVisible():
            self._user_moved = True
            _SAVED_BAR_POS[self.objectName()] = QPoint(self.pos())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_theme()
        if not self._placed_once:
            self.place_top_right()

    def closeEvent(self, event) -> None:
        if not self._closing_silently and self._on_closed is not None:
            self._on_closed()
        super().closeEvent(event)


class _SelectionBarMixin:
    """复用右上角悬浮连续框选栏的打开、关闭、唤回与主题联动生命周期。"""

    _selection_bar: Optional[_SelectionBar] = None
    _done_count: int = 0

    def _selection_exit_summary(self, count: int) -> str:
        return f"框选完成，共处理 {count} 组" if count else "已退出框选，未执行操作"

    @staticmethod
    def _format_selection_error(raw: str) -> str:
        first_line = (raw or "执行失败").splitlines()[0]
        return first_line if len(first_line) <= 36 else first_line[:35] + "…"

    def _open_selection_bar(
        self,
        summary: str,
        *,
        work_layer: str = "",
        on_execute: Callable[[], None],
        on_cancel: Callable[[], None],
        status_message: str = "",
        **bar_kwargs,
    ) -> _SelectionBar:
        self._close_selection_bar()
        self._done_count = 0
        bar = _SelectionBar(
            summary,
            work_layer=work_layer,
            parent=None,
            on_closed=self._on_selection_bar_closed,
            **bar_kwargs,
        )
        bar.set_done_count(self._done_count)
        bar.execute_button.clicked.connect(on_execute)
        bar.cancel_button.clicked.connect(on_cancel)
        self._selection_bar = bar
        bar.show()
        bring_to_front(bar, keep_on_top=True)
        self.hide()
        if status_message:
            self._set_status(status_message)
        return bar

    def _close_selection_bar(self) -> None:
        bar = getattr(self, "_selection_bar", None)
        if bar is None:
            return
        self._selection_bar = None
        try:
            bar._closing_silently = True
            bar.hide()
            bar.deleteLater()
        except RuntimeError:
            pass

    def _restore_from_selection(self, message: str = "") -> None:
        self._close_selection_bar()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        bring_to_front(self, keep_on_top=False)
        if message:
            self._set_status(message)

    def _on_selection_bar_closed(self) -> None:
        if self._selection_bar is None or getattr(self, "_closed", False):
            return
        self._selection_bar = None
        self._restore_from_selection(self._selection_exit_summary(self._done_count))

    def _refresh_selection_bar_theme(self) -> None:
        if self._selection_bar is not None:
            self._selection_bar.refresh_theme()
