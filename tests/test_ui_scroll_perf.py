"""工作台滚动、工具项自绘及全局输入过滤回归。"""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QAbstractAnimation, QEvent, QPoint, QPointF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFocusEvent, QPalette, QWheelEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from xytd_cam.ui.dock import dock_controls
from xytd_cam.ui.widgets import window_utils
from xytd_cam.ui.theme import window_effects
from xytd_cam.ui.widgets.compact_tool_body import _wrap_body
from xytd_cam.contracts import DockToolItem
from xytd_cam.ui.dock.dock_controls import _ToolButton
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import COLORS, THEME_DARK, THEME_LIGHT
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


def _wheel(widget, pixels=0):
    pos = widget.rect().center()
    event = QWheelEvent(
        QPointF(pos), QPointF(widget.mapToGlobal(pos)), QPoint(0, -pixels), QPoint(0, -120),
        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False,
    )
    QApplication.sendEvent(widget, event)


class UiScrollPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def _show(self, widget):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        widget.show()
        self.app.processEvents()
        return widget

    def _button(self):
        return _ToolButton(DockToolItem("demo", "测试工具", "单片处理", enabled=True, badge=""))

    def test_tool_states_never_repolish_or_replace_stylesheet(self):
        btn = self._show(self._button())
        self.assertEqual(btn.findChildren(QWidget), [])
        self.assertIsNone(btn.layout())
        style = btn.style()
        with (
            patch.object(dock_controls, "repolish", create=True) as repolish,
            patch.object(style, "unpolish", wraps=style.unpolish) as unpolish,
            patch.object(btn, "setStyleSheet") as button_css,
            patch.object(btn._name_lbl, "setStyleSheet") as name_css,
        ):
            for kind in (QEvent.Enter, QEvent.Leave):
                QApplication.sendEvent(btn, QEvent(kind))
            QTest.keyPress(btn, Qt.Key_Tab)
            QApplication.sendEvent(btn, QFocusEvent(QEvent.FocusIn, Qt.TabFocusReason))
            self.assertTrue(btn.property("tabFocus"))
            QApplication.sendEvent(btn, QFocusEvent(QEvent.FocusOut))
            self.assertFalse(btn.property("tabFocus"))
            QTest.keyRelease(btn, Qt.Key_Tab)
            btn.set_runtime_state(opened=True)
            btn.set_runtime_state(loading=True)
            btn.set_runtime_state()
            self.app.processEvents()
            for spy in (repolish, unpolish, button_css, name_css):
                spy.assert_not_called()

    def test_loading_timer_is_lazy_and_stops_on_hide_or_completion(self):
        btn = self._button()
        with patch.object(dock_controls, "is_reduced_motion_enabled", return_value=False):
            btn.set_runtime_state(loading=True)
            self.assertEqual(btn.findChildren(QTimer), [])
            self._show(btn)
            timer, = btn.findChildren(QTimer)
            self.assertTrue(timer.isActive())
            self.assertEqual(timer.interval(), 16)
            self.assertEqual(timer.timerType(), Qt.PreciseTimer)
            btn.hide()
            self.assertFalse(timer.isActive())
            btn.show()
            self.assertTrue(timer.isActive())
            btn.set_runtime_state()
            self.assertFalse(timer.isActive())
        with patch.object(dock_controls, "is_reduced_motion_enabled", return_value=True):
            btn.set_runtime_state(loading=True)
            self.assertFalse(timer.isActive())

    def test_dock_widget_budget_and_scroll_palettes_follow_theme(self):
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme_spec, manager.current_spec, persist=False)
        dock = self._show(DockWindow(_PreviewDockService(), preview_mode=True))
        dock._poll_timer.stop()
        self.assertLess(len(dock.stage_body.findChildren(QWidget)), 80)
        dialog = QWidget()
        root = QVBoxLayout(dialog)
        root.addWidget(QPushButton("参数"))
        _wrap_body(dialog, root, QSize(360, 240), 0, 1, None, None)
        self._show(dialog)
        compact = dialog._compact_body
        for theme in (THEME_LIGHT, THEME_DARK, THEME_LIGHT):
            manager.apply_theme(theme, persist=False)
            self.app.processEvents()
            for widget in (compact.viewport(), compact.widget()):
                with self.subTest(theme=theme, widget=widget):
                    self.assertTrue(widget.autoFillBackground())
                    self.assertEqual(widget.palette().color(QPalette.Window), QColor(COLORS.bg_canvas))

    @patch.object(window_effects, "is_reduced_motion_enabled", return_value=False)
    def test_scroll_suppresses_transient_hover_then_allows_animation(self, _motion):
        area = QScrollArea()
        area.resize(260, 180)
        body = QWidget()
        body.setFixedSize(220, 800)
        layout = QVBoxLayout(body)
        buttons = [self._button() for _ in range(3)]
        for btn in buttons:
            layout.addWidget(btn)
        layout.addStretch()
        area.setWidget(body)
        window_effects.install_smooth_scroll(area)
        self._show(area)
        filt = area.property("_xytd_smooth_scroll")
        self.assertEqual(filt._timer.timerType(), Qt.PreciseTimer)
        self.assertFalse(filt.is_scrolling())
        for btn in buttons:
            QApplication.sendEvent(btn, QEvent(QEvent.Leave))
            btn._bar_anim.stop()
        _wheel(area.viewport())
        self.assertTrue(filt._timer.isActive())
        self.assertTrue(filt.is_scrolling())
        for btn in buttons:
            with patch.object(btn._bar_anim, "start", wraps=btn._bar_anim.start) as start:
                QApplication.sendEvent(btn, QEvent(QEvent.Enter))
                self.assertEqual(btn.property("hovered"), "false")
                QApplication.sendEvent(btn, QEvent(QEvent.Leave))
                start.assert_not_called()
        QTest.qWait(450)
        self.assertFalse(filt._timer.isActive())
        self.assertFalse(filt.is_scrolling())
        self.assertEqual(area.verticalScrollBar().value(), 44)
        QApplication.sendEvent(btn, QEvent(QEvent.Enter))
        self.assertEqual(btn.property("hovered"), "true")
        self.assertEqual(btn._bar_anim.state(), QAbstractAnimation.Running)

    @patch.object(window_effects, "is_reduced_motion_enabled", return_value=False)
    def test_stationary_pointer_resumes_hover_after_wheel_and_pixel_scroll(self, _motion):
        area = QScrollArea()
        area.resize(260, 180)
        body = QWidget()
        body.setFixedSize(220, 800)
        btn = self._button()
        btn.setParent(body)
        btn.setGeometry(0, 90, 200, 40)
        area.setWidget(body)
        window_effects.install_smooth_scroll(area)
        self._show(area)
        filt = area.property("_xytd_smooth_scroll")
        for pixels in (12, 0):
            QApplication.sendEvent(btn, QEvent(QEvent.Leave))
            _wheel(area.viewport(), pixels)
            with patch.object(btn, "underMouse", return_value=True):
                QApplication.sendEvent(btn, QEvent(QEvent.Enter))
                self.assertEqual(btn.property("hovered"), "false")
                QTest.qWait(350)
                self.assertEqual(btn.property("hovered"), "true")
                self.assertFalse(filt._timer.isActive())
        self.assertEqual(area.verticalScrollBar().value(), 56)

    def test_single_app_guard_for_wheel_forwarding_and_tab_focus(self):
        guard = self.app.property("_xytd_wheel_guard")
        self.assertIsInstance(guard, window_utils._AppInputGuardFilter)
        self.assertIs(window_utils.install_unfocused_wheel_guard(self.app), guard)
        guards = [obj for obj in self.app.children() if isinstance(obj, window_utils._AppInputGuardFilter)]
        self.assertEqual(guards, [guard])
        area = QScrollArea()
        area.resize(260, 200)
        body = QWidget()
        body.setFixedSize(220, 800)
        layout = QVBoxLayout(body)
        first, second = QPushButton("第一项"), QPushButton("第二项")
        spin, combo = QSpinBox(), QComboBox()
        spin.setValue(5)
        combo.addItems(["A", "B", "C"])
        combo.setCurrentIndex(1)
        for widget in (first, second, spin, combo):
            layout.addWidget(widget)
        layout.addStretch()
        area.setWidget(body)
        self._show(area)
        first.setFocus()
        QTest.keyClick(first, Qt.Key_Tab)
        self.assertTrue(second.hasFocus())
        self.assertTrue(second.property("tabFocus"))
        QTest.mouseClick(second, Qt.LeftButton)
        self.assertFalse(second.property("tabFocus"))
        bar = area.verticalScrollBar()
        for widget in (spin, combo):
            bar.setValue(0)
            self.assertFalse(widget.hasFocus())
            _wheel(widget)
            self.assertGreater(bar.value(), 0)
        self.assertEqual(spin.value(), 5)
        self.assertEqual(combo.currentIndex(), 1)
