"""普通工具窗已打开后，工作区缩小也要保留原生框和底栏。"""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, QRect, Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog

from xytd_cam.ui.dock.dock_window import DockWindow, _default_window_factory
from xytd_cam.ui.dock.line_check_placement import place_tool_dialog
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import MOTION
from xytd_cam.ui.dock.tool_skeleton_dialog import align_dialog_to_skeleton
from xytd_cam.ui.widgets.window_utils import ensure_qt_app

if __package__:
    from .test_dock_display import _Screen, _Window
else:
    from test_dock_display import _Screen, _Window


class ToolDisplayTests(unittest.TestCase):
    large = QRect(0, 0, 1920, 1040)
    small = QRect(0, 0, 960, 520)

    def setUp(self):
        self.app = ensure_qt_app()
        self.screen = _Screen("A", QRect(self.large), 1.0)
        self.handle = _Window()
        self.handle.current = self.screen
        self.enterContext(patch.object(QApplication, "primaryScreen", return_value=self.screen))
        self.enterContext(patch.object(QApplication, "screenAt", return_value=self.screen))
        self.enterContext(patch("xytd_cam.ui.widgets.base_dialog.bring_to_front"))
        self.enterContext(patch("xytd_cam.ui.dock.dock_window.bring_to_front"))
        self.enterContext(patch.object(DockWindow, "_refresh_connection_async"))
        self.enterContext(patch.object(DockWindow, "_target_screen", return_value=self.screen))
        self.dock = DockWindow(_PreviewDockService(), preview_mode=True)
        self.addCleanup(self.dock.close)
        self.dock.setAttribute(Qt.WA_DontShowOnScreen)
        self.enterContext(patch.object(self.dock, "windowHandle", return_value=self.handle))
        self.dock.show()
        self.app.processEvents()

    @contextmanager
    def opened(self, key):
        service = _PreviewDockService().create_tool_service(key)
        window = _default_window_factory(key)(service, service.load_context())
        dialog = getattr(window, "dialog", window)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        self.dock._open_windows[key] = window
        try:
            with (patch.object(dialog, "screen", return_value=self.screen),
                  patch.object(dialog, "windowHandle", return_value=self.handle),
                  patch.object(service, "load_context", wraps=service.load_context) as reload):
                place_tool_dialog(dialog, self.dock, self.screen, QPoint(450, 220))
                QTest.qWait(30)
                yield dialog
                reload.assert_not_called()
        finally:
            self.dock._open_windows.pop(key, None)
            dialog.close()
            self.app.processEvents()

    def resize_area(self, area, *, native_only=False):
        self.screen.area = QRect(area)
        if native_only:
            self.dock._display_sync._dpi_pending = True
            self.dock._display_sync.schedule()
        else:
            self.screen.availableGeometryChanged.emit(area)
        QTest.qWait(280)

    def assert_reachable(self, dialog):
        area = self.screen.area
        self.assertTrue(area.contains(dialog.frameGeometry()), (area, dialog.frameGeometry()))
        for button in (dialog.btn_ok, dialog.btn_cancel):
            self.assertTrue(button.isVisible())
            self.assertTrue(button.visibleRegion().contains(button.rect()))
            rect = QRect(button.mapToGlobal(QPoint()), button.size())
            self.assertTrue(area.contains(rect), rect)
            self.assertIs(dialog.childAt(dialog.mapFromGlobal(rect.center())), button)

    def test_direct_open_ignores_old_position_and_limits_late_minimum(self):
        dialog = QDialog()
        self.addCleanup(dialog.close)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.resize(520, 340)
        dialog.show()
        dialog.move(-900, 10)
        with (patch.object(dialog, "screen", return_value=self.screen),
              patch.object(dialog, "windowHandle", return_value=self.handle)):
            align_dialog_to_skeleton(dialog, None, self.dock)
            frame = dialog.frameGeometry()
            self.assertTrue(self.large.contains(frame))
            self.assertFalse(self.dock.frameGeometry().intersects(frame))
            self.assertLessEqual(abs(frame.center().y() - self.large.center().y()), 1)
            QTimer.singleShot(0, lambda: dialog.setMinimumSize(2200, 1200))
            QTest.qWait(60)
            self.assertTrue(self.large.contains(dialog.frameGeometry()), dialog.frameGeometry())

    def test_opening_rechecks_delayed_growth_until_user_parks_window(self):
        center = QPoint(740, 580)
        for parked in (False, True):
            with self.subTest(parked=parked):
                dialog = QDialog()
                self.addCleanup(dialog.close)
                dialog.setAttribute(Qt.WA_DontShowOnScreen)
                dialog.resize(520, 340)
                dialog.show()
                with (patch.object(dialog, "screen", return_value=self.screen),
                      patch.object(dialog, "windowHandle", return_value=self.handle)):
                    place_tool_dialog(dialog, self.dock, self.screen, anchor_center=center)
                    if parked:
                        dialog.move(180, 120)
                    QTimer.singleShot(0, lambda: dialog.setMinimumSize(840, 700))
                    QTest.qWait(60)
                    frame = dialog.frameGeometry()
                    self.assertTrue(self.screen.area.contains(frame), frame)
                    self.assertFalse(self.dock.frameGeometry().intersects(frame))
                    if parked:
                        self.assertEqual(frame.topLeft(), QPoint(180, 120))
                    else:
                        delta = frame.center() - center
                        self.assertLessEqual(max(abs(delta.x()), abs(delta.y())), 1)
                    dialog.move(230, 150)
                    dialog.resize(880, 710)
                    QTest.qWait(35)
                    self.assertEqual(dialog.pos(), QPoint(230, 150))
                dialog.close()

    def test_open_tools_fit_after_work_area_shrinks_without_dpi_change(self):
        for key in ("output_gerber", "output_drl", "makedwg", "drill_resize", "endhole",
                    "align_frame", "add_mark_smt", "stretch_edge"):
            with self.subTest(key=key), self.opened(key) as dialog:
                self.assertFalse(hasattr(dialog, "_compact_body"))
                self.assertFalse(self.small.contains(dialog.frameGeometry()))
                try:
                    self.resize_area(self.small)
                    self.assert_reachable(dialog)
                finally:
                    self.resize_area(self.large)

    def test_staged_shrink_reuses_scroll_and_preserves_input(self):
        with self.opened("output_gerber") as dialog:
            field = dialog.prefix_input
            field.setFocus()
            field.setText("ab12345")
            field.setSelection(5, -3)
            commits = []
            field.editingFinished.connect(lambda: commits.append(True))
            self.resize_area(QRect(0, 0, 1280, 600))
            scroll = dialog._compact_body
            self.assert_reachable(dialog)
            self.resize_area(self.small, native_only=True)
            self.assert_reachable(dialog)
            self.assertIs(dialog._compact_body, scroll)
            self.assertIs(dialog.focusWidget(), field)
            self.assertEqual((field.text(), field.selectedText(), field.cursorPosition()), ("ab12345", "123", 2))
            self.assertEqual(commits, [])
            dialog.show_result_banner("已生成图层。\n请核对输出目录内的文件。", "")
            QTest.qWait(MOTION.normal + 100)
            self.assert_reachable(dialog)
            self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
            self.resize_area(self.large)
            dialog.move(180, 120)
            parked = dialog.frameGeometry()
            self.dock._display_sync.schedule()
            QTest.qWait(270)
            self.assertEqual(dialog.frameGeometry(), parked)

    def test_numeric_selection_and_uncommitted_value_survive_body_reparenting(self):
        for key, name, draft in (("add_mark_smt", "edge_x_spin", "12.4"),
                                 ("align_frame", "pcs_spin", "3125")):
            with self.subTest(key=key), self.opened(key) as dialog:
                spin = getattr(dialog, name)
                spin.setKeyboardTracking(False)
                field = spin.lineEdit()
                QApplication.setActiveWindow(dialog)
                field.setFocus()
                spin.selectAll()
                QTest.keyClicks(spin, draft)
                field.setSelection(len(draft), -3)
                original = spin.value()
                self.assertNotEqual(original, float(draft))
                self.assertEqual(field.text(), draft)
                events = []
                spin.editingFinished.connect(lambda: events.append("spin"))
                spin.valueChanged.connect(lambda _: events.append("value"))
                field.editingFinished.connect(lambda: events.append("edit"))
                try:
                    self.resize_area(self.small)
                    self.assert_reachable(dialog)
                    self.assertIs(dialog.focusWidget(), spin)
                    self.assertEqual((spin.value(), field.text(), field.selectedText(), field.cursorPosition(), events),
                                     (original, draft, draft[-3:], len(draft) - 3, []))
                    scroll = dialog._compact_body
                    viewport = scroll.viewport()
                    self.assertTrue(viewport.rect().contains(QRect(spin.mapTo(viewport, QPoint()), spin.size())))
                    self.resize_area(self.large)
                    dialog.resize(dialog.width(), 760)
                    scroll.verticalScrollBar().setValue(0)
                    # 比标准短屏再矮一档，离屏字体下也必须滚动才能看到完整的 PCS 数值框。
                    self.resize_area(QRect(0, 0, 960, 440))
                    self.assertTrue(viewport.rect().contains(QRect(spin.mapTo(viewport, QPoint()), spin.size())))
                    self.assertEqual((spin.value(), field.text(), field.selectedText(), field.cursorPosition(), events),
                                     (original, draft, draft[-3:], len(draft) - 3, []))
                    dialog.btn_cancel.setFocus()
                    self.assertEqual(spin.value(), float(draft))
                    self.assertEqual(events.count("spin"), 1)
                    self.assertEqual(events.count("value"), 1)
                finally:
                    self.resize_area(self.large)

    def test_incomplete_signed_input_stays_editable_at_original_caret(self):
        with self.opened("endhole") as dialog:
            spin = dialog.x_spin
            field = spin.lineEdit()
            QApplication.setActiveWindow(dialog)
            spin.setFocus()
            spin.selectAll()
            QTest.keyClicks(spin, "-")
            original = spin.value()
            self.assertEqual(field.text(), "-")
            events = []
            field.editingFinished.connect(lambda: events.append("edit"))
            spin.editingFinished.connect(lambda: events.append("spin"))
            spin.valueChanged.connect(lambda _: events.append("value"))
            self.resize_area(self.small)
            self.assertEqual((field.text(), field.cursorPosition(), spin.value(), events), ("-", 1, original, []))
            QTest.keyClicks(spin, "17")
            dialog.btn_cancel.setFocus()
            self.assertEqual(spin.value(), -17)
            self.assertEqual(events.count("spin"), 1)

    def test_collapsed_dock_and_minimized_tool_wait_for_restore(self):
        with self.opened("align_frame") as dialog, patch("xytd_cam.ui.dock.dock_status.set_window_topmost"):
            ball = self.dock.floating_ball
            ball.setAttribute(Qt.WA_DontShowOnScreen)
            with patch.object(ball, "windowHandle", return_value=self.handle):
                self.dock._set_collapsed(True)
                dialog.showMinimized()
                before = dialog.frameGeometry()
                self.resize_area(self.small)
                self.assertTrue(dialog.isMinimized())
                self.assertEqual(dialog.frameGeometry(), before)
                dialog.showNormal()
                QTest.qWait(210)
                self.assertTrue(ball.isVisible())
                self.assertFalse(self.dock.isVisible())
                self.assert_reachable(dialog)
                self.assertFalse(ball.frameGeometry().intersects(dialog.frameGeometry()))
