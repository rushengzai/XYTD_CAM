import ctypes
import unittest
from ctypes import wintypes
from types import SimpleNamespace
from unittest import mock

from PyQt5 import sip
from PyQt5.QtCore import QObject, QPoint, QRect, Qt, pyqtSignal
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QDialog

from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.dock.line_check_placement import place_line_dialog
from xytd_cam.ui.tools.line_check_window import LineCheckWindow
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.dock.tool_skeleton_dialog import _ToolLoadingSkeletonDialog
from xytd_cam.ui.widgets.window_utils import ensure_qt_app

if __package__:
    from .dock_display_cases import _DockDisplayCases
else:
    from dock_display_cases import _DockDisplayCases


class _Screen(QObject):
    availableGeometryChanged = pyqtSignal(QRect)
    logicalDotsPerInchChanged = pyqtSignal(float)

    def __init__(self, name, area, scale):
        super().__init__()
        self.label, self.area, self.scale = name, area, scale

    def name(self):
        return self.label

    def availableGeometry(self):
        return QRect(self.area)

    def devicePixelRatio(self):
        return self.scale


class _Window(QObject):
    screenChanged = pyqtSignal(object)

    def screen(self):
        return self.current


class DockDisplayTests(_DockDisplayCases, unittest.TestCase):
    def setUp(self):
        self.app = ensure_qt_app()
        self.screen = _Screen("A", QRect(0, 0, 1600, 860), 1.0)
        self.window = _Window()
        self.window.current = self.screen
        self.front = self.enterContext(mock.patch("xytd_cam.ui.dock.dock_window.bring_to_front"))
        self.enterContext(mock.patch.object(DockWindow, "_refresh_connection_async"))
        self.enterContext(mock.patch.object(DockWindow, "_target_screen", return_value=self.screen))
        dock = self.dock = DockWindow(_PreviewDockService(), preview_mode=True)
        self.addCleanup(dock.close)
        dock.setAttribute(Qt.WA_DontShowOnScreen)
        self.enterContext(mock.patch.object(dock, "windowHandle", return_value=self.window))
        dock.show()
        self.app.processEvents()
        self.front.reset_mock()
        self.sync = dock._display_sync

    def flush(self):
        timer = self.sync._timer
        self.assertTrue(timer.isActive())
        timer.stop()
        timer.timeout.emit()

    def set_display(self, scale, width, height):
        self.screen.scale = scale
        self.screen.area = QRect(0, 0, width, height)
        self.screen.logicalDotsPerInchChanged.emit(96 * scale)
        self.screen.availableGeometryChanged.emit(self.screen.area)
        self.flush()

    def show_tool(self, dialog, area):
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.screen = mock.Mock(return_value=self.screen)
        dialog.setGeometry(area)
        dialog.show()
        self.addCleanup(lambda: None if sip.isdeleted(dialog) else dialog.close())
        return dialog

    def assert_placed(self, dialog):
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.isMinimized())
        self.assertTrue(self.screen.area.contains(dialog.frameGeometry()))
        self.assertFalse(self.dock.frameGeometry().intersects(dialog.frameGeometry()))

    def place_on_virtual_screen(self, dialog, rect, *, loading=False):
        handle = _Window()
        handle.current = self.screen
        self.show_tool(dialog, rect)
        dialog.screen.side_effect = handle.screen
        self.enterContext(mock.patch.object(dialog, "windowHandle", return_value=handle))
        place_line_dialog(dialog, self.dock, self.screen, dialog.frameGeometry().topLeft(), loading=loading)
        return handle

    def open_line(self, key):
        self.enterContext(mock.patch("xytd_cam.ui.widgets.base_dialog.apply_win10_window_chrome"))
        service = _PreviewDockService().create_tool_service(key)
        calls = [self.enterContext(mock.patch.object(service, name, wraps=getattr(service, name)))
                 for name in ("load_context", "run", "locate")]
        dialog = LineCheckWindow(service, origin=key == "analyze_width_spacing")
        handle = self.place_on_virtual_screen(dialog, QRect(40, 30, 1040, 740))
        self.dock._open_windows[key] = dialog
        self.addCleanup(self.dock._open_windows.pop, key, None)
        return dialog, handle, calls

    def assert_line_fits(self, dialog, area, calls):
        self.assertEqual([call.call_count for call in calls], [1, 0, 0])
        self.assertTrue(dialog.isVisible())
        self.assertTrue(area.contains(dialog.frameGeometry()), dialog.frameGeometry())
        for button in (dialog.btn_ok, dialog.btn_cancel):
            self.assertTrue(button.isVisible())
            self.assertTrue(area.contains(QRect(button.mapToGlobal(QPoint()), button.size())))

    def collapse(self):
        self.enterContext(mock.patch("xytd_cam.ui.dock.dock_status.set_window_topmost"))
        ball = self.dock.floating_ball
        ball.setAttribute(Qt.WA_DontShowOnScreen)
        self.enterContext(mock.patch.object(ball, "windowHandle", return_value=self.window))
        self.dock._set_collapsed(True)
        return ball

    def test_line_result_fits_shorter_screen_while_dock_stays_collapsed(self):
        dialog, _, calls = self.open_line("line_check")
        margins = dialog.layout().contentsMargins()
        ball = self.collapse()
        QTest.qWait(180)
        short = QRect(0, 0, 960, 520)
        self.assertFalse(short.contains(dialog.frameGeometry()))
        self.screen.area, self.screen.scale = short, 2.0
        self.screen.logicalDotsPerInchChanged.emit(192)
        self.screen.availableGeometryChanged.emit(short)
        QTest.qWait(180)
        self.assertTrue(ball.isVisible())
        self.assertFalse(self.dock.isVisible())
        self.assertTrue(short.contains(ball.frameGeometry()))
        self.assert_line_fits(dialog, short, calls)
        self.assertFalse(ball.frameGeometry().intersects(dialog.frameGeometry()))
        for button in (dialog.btn_view_width, dialog.btn_view_spacing, dialog.btn_view_annular):
            self.assertTrue(button.text().startswith("Genesis 定位"))
            self.assertGreaterEqual(button.width(), button.minimumSizeHint().width())
        self.screen.area = QRect(0, 0, 1600, 860)
        self.screen.availableGeometryChanged.emit(self.screen.area)
        QTest.qWait(180)
        dialog.resize(1040, dialog.height())
        self.app.processEvents()
        self.assertEqual(dialog.layout().contentsMargins(), margins)
        self.assertEqual([call.call_count for call in calls], [1, 0, 0])
        self.front.assert_not_called()

    def test_growing_line_window_near_screen_edge_keeps_actions_reachable(self):
        dialog, _, calls = self.open_line("line_check")
        self.collapse()
        QTest.qWait(180)
        ball = self.dock.floating_ball
        ball.move(1020, 70)
        dialog.setGeometry(5, 30, 950, 600)
        dialog.resize(1040, dialog.height())
        QTest.qWait(180)
        self.assertFalse(ball.frameGeometry().intersects(dialog.frameGeometry()))
        self.assert_line_fits(dialog, self.screen.area, calls)
        ball.move(1520, 70)
        dialog.setGeometry(640, 30, 950, 600)
        self.assertTrue(self.screen.area.contains(dialog.frameGeometry()))
        dialog.resize(1040, dialog.height())
        QTest.qWait(180)
        self.assert_line_fits(dialog, self.screen.area, calls)
        self.front.assert_not_called()

    def test_pending_reposition_ignores_closed_minimized_and_deleted_dialogs(self):
        dialogs = [QDialog() for _ in range(3)]
        for dialog in dialogs:
            self.place_on_virtual_screen(dialog, QRect(580, 180, 520, 340), loading=True)
            listener = dialog._line_display
            place_line_dialog(dialog, self.dock, self.screen, dialog.pos(), loading=True)
            self.assertIs(dialog._line_display, listener)
        self.collapse()
        self.screen.area = QRect(0, 0, 960, 520)
        self.screen.availableGeometryChanged.emit(self.screen.area)
        closed, minimized, deleted = dialogs
        closed.close()
        minimized.showMinimized()
        before = minimized.frameGeometry()
        sip.delete(deleted)
        with mock.patch("xytd_cam.ui.dock.line_check_placement._place") as place:
            QTest.qWait(180)
            place.assert_not_called()
        self.assertFalse(closed.isVisible())
        self.assertTrue(minimized.isMinimized())
        self.assertEqual(minimized.frameGeometry(), before)
        self.assertTrue(sip.isdeleted(deleted))

    def test_secondary_line_result_tracks_own_screen_after_move(self):
        dialog, handle, calls = self.open_line("analyze_width_spacing")
        other = _Screen("B", QRect(-1920, 0, 1920, 1040), 1.0)
        dialog.move(-1820, 90)
        handle.current = other
        handle.screenChanged.emit(other)
        QTest.qWait(180)
        before = dialog.frameGeometry()
        self.assertTrue(other.area.contains(before))
        self.set_display(1.25, 1280, 680)
        QTest.qWait(180)
        self.assertEqual(dialog.frameGeometry(), before)
        panel = self.dock.frameGeometry()
        other.area, other.scale = QRect(-1920, 0, 960, 520), 2.0
        self.assertFalse(other.area.contains(before))
        other.availableGeometryChanged.emit(other.area)
        QTest.qWait(180)
        self.assertEqual(self.dock.frameGeometry(), panel)
        self.assert_line_fits(dialog, other.area, calls)
        self.front.assert_not_called()

    def test_ball_conflict_moves_only_covered_error_window_without_retry(self):
        self.enterContext(mock.patch("xytd_cam.ui.widgets.base_dialog.apply_win10_window_chrome"))
        self.enterContext(mock.patch("xytd_cam.ui.dock.tool_skeleton_dialog.apply_win10_window_chrome"))
        retry = mock.Mock()
        windows = []
        for i, key in enumerate(("line_check", "analyze_width_spacing")):
            dialog = _ToolLoadingSkeletonDialog(key, self.dock._tools_by_id[key].name)
            dialog.retry_requested.connect(retry)
            self.place_on_virtual_screen(dialog, QRect(30 + i * 620, 60, 520, 340), loading=True)
            dialog.show_error_state("未连接", fault_note="故障编号 XY-TEST")
            self.dock._skeleton_windows[key] = dialog
            self.addCleanup(self.dock._skeleton_windows.pop, key, None)
            windows.append(dialog)
        clear, covered = windows
        ball = self.collapse()
        QTest.qWait(180)
        ball.move(1000, 100)
        before = clear.frameGeometry()
        self.screen.area = QRect(0, 0, 1280, 680)
        self.assertTrue(self.screen.area.contains(covered.frameGeometry()))
        self.assertTrue(ball.frameGeometry().intersects(covered.frameGeometry()))
        self.assertFalse(ball.frameGeometry().intersects(before))
        self.screen.availableGeometryChanged.emit(self.screen.area)
        QTest.qWait(180)
        self.assertTrue(ball.isVisible())
        self.assertFalse(self.dock.isVisible())
        self.assertEqual(ball.pos(), QPoint(1000, 100))
        self.assertEqual(clear.frameGeometry(), before)
        self.assertTrue(covered.is_error)
        self.assertEqual(covered.fault_note_label.text(), "故障编号 XY-TEST")
        retry.assert_not_called()
        self.assertTrue(self.screen.area.contains(covered.frameGeometry()))
        self.assertFalse(ball.frameGeometry().intersects(covered.frameGeometry()))

    def test_loading_and_error_line_skeletons_follow_live_dpi_without_retry(self):
        self.enterContext(mock.patch("xytd_cam.ui.widgets.base_dialog.apply_win10_window_chrome"))
        self.enterContext(mock.patch("xytd_cam.ui.dock.tool_skeleton_dialog.apply_win10_window_chrome"))
        retry = mock.Mock()
        windows = self.dock._skeleton_windows
        for tool in ("line_check", "analyze_width_spacing"):
            dialog = _ToolLoadingSkeletonDialog(tool, self.dock._tools_by_id[tool].name)
            dialog.retry_requested.connect(retry)
            windows[tool] = self.show_tool(dialog, QRect(520, 20, 520, 340))
        error = windows["analyze_width_spacing"]
        error.show_error_state("未找到原稿 Step", fault_note="故障编号 XY-TEST")
        for scale, width, height in ((1.5, 1067, 560), (1.25, 1280, 672), (1.0, 1600, 860)):
            # 模拟系统改动原生窗框后，窗口仍落在工作台下方。
            for dialog in windows.values():
                dialog.move(520, 20)
            self.set_display(scale, width, height)
            for tool, dialog in windows.items():
                with self.subTest(scale=scale, tool=tool):
                    self.assert_placed(dialog)
            self.assertTrue(windows["line_check"].is_loading)
            self.assertTrue(error.is_error)
            self.assertEqual(error.error_banner.label.text(), "未找到原稿 Step")
            self.assertEqual(error.fault_note_label.text(), "故障编号 XY-TEST")
            retry.assert_not_called()
        self.front.assert_not_called()

    def test_open_line_windows_shrink_inside_work_area_and_avoid_dock(self):
        direct = self.show_tool(QDialog(), QRect(470, 90, 1050, 740))
        wrapped = self.show_tool(QDialog(), QRect(550, 60, 490, 400))
        self.dock._open_windows.update(line_check=direct, analyze_width_spacing=SimpleNamespace(dialog=wrapped))
        self.set_display(1.5, 1067, 560)
        for dialog in (direct, wrapped):
            with self.subTest(dialog=dialog):
                self.assert_placed(dialog)
        self.assertLess(direct.width(), 1050)
        self.assertLess(direct.height(), 740)

    def test_open_results_fit_shorter_screen_after_scrolling_window_was_sized_on_tall_screen(self):
        dock = self.dock
        dock._tool_buttons["line_check"].click()
        self.assertTrue(dock.wait_for_launches())
        dialog = dock._open_windows["line_check"].dialog
        try:
            self.enterContext(mock.patch.object(dialog, "screen", return_value=self.screen))
            dialog._content_height._floor = 520
            dialog._sync_content_height()
            dialog.setGeometry(150, 100, 1040, 740)
            self.set_display(2.0, 960, 520)
            dialog._sync_content_height()
            self.app.processEvents()
            self.assertTrue(self.screen.area.contains(dialog.frameGeometry()), dialog.frameGeometry())
            for button in (dialog.btn_ok, dialog.btn_cancel):
                self.assertTrue(self.screen.area.contains(QRect(button.mapToGlobal(QPoint()), button.size())))
            self.assertTrue(dock.isVisible())
        finally:
            dialog.close()
            self.app.processEvents()

    def test_waking_from_ball_rechecks_covered_window_even_at_same_dpi(self):
        dock = self.dock
        ball = dock.floating_ball
        ball.setAttribute(Qt.WA_DontShowOnScreen)
        tool = self.show_tool(QDialog(), QRect(520, 30, 520, 340))
        dock._open_windows["line_check"] = tool
        self.assert_placed(tool)
        with (mock.patch("xytd_cam.ui.dock.dock_status.set_window_topmost"),
              mock.patch("xytd_cam.ui.dock.dock_status.bring_to_front"),
              mock.patch.object(dock, "_screen_for_point", return_value=self.screen)):
            dock._set_collapsed(True)
            ball.move(930, 80)
            anchor = ball.frameGeometry().topRight()
            dock._wake_from_single_instance()
            self.flush()
            self.assertEqual(dock.frameGeometry().topRight(), anchor)
            self.assert_placed(tool)

    def test_leave_clear_other_screen_minimized_hidden_and_deleted_windows_alone(self):
        opened = self.dock._open_windows
        clear = self.show_tool(QDialog(), QRect(85, 55, 430, 280))
        opened["line_check"] = clear
        before = clear.frameGeometry()
        other = self.show_tool(QDialog(), QRect(-1050, 20, 450, 370))
        other.screen.return_value = _Screen("B", QRect(-1200, 0, 1200, 760), 1)
        opened["analyze_width_spacing"] = other
        far = other.frameGeometry()
        self.set_display(1.5, 1067, 560)
        self.assertEqual(clear.frameGeometry(), before)
        self.assertEqual(other.frameGeometry(), far)
        clear.move(560, 20)
        clear.showMinimized()
        other.hide()
        other.screen.return_value = self.screen
        old = clear.frameGeometry()
        self.set_display(1.25, 1280, 672)
        self.assertTrue(clear.isMinimized())
        self.assertEqual(clear.frameGeometry(), old)
        self.assertFalse(other.isVisible())
        self.assertEqual(other.frameGeometry(), far)
        sip.delete(other)
        try:
            self.set_display(1.0, 1600, 860)
            self.assertTrue(sip.isdeleted(other))
        finally:
            opened.pop("analyze_width_spacing", None)

    def test_same_screen_100_150_100_preserves_search_and_fits_work_area(self):
        dock = self.dock
        dock._show_search()
        dock._overlay.search_edit.setText("makedwg")
        self.assertEqual((dock.width(), dock.height()), (356, 588))
        with mock.patch.object(dock, "_apply_geometry", wraps=dock._apply_geometry) as apply:
            msg = wintypes.MSG(message=0x02E0)
            self.sync.native_event(b"windows_generic_MSG", ctypes.addressof(msg))
            self.assertTrue(self.sync._timer.isActive())
            self.screen.scale = 1.5
            self.screen.logicalDotsPerInchChanged.emit(144)
            self.screen.area = QRect(0, 0, 1067, 560)
            self.screen.availableGeometryChanged.emit(self.screen.area)
            apply.assert_not_called()
            self.flush()
            apply.assert_called_once_with(self.screen)
        self.assertEqual((dock.width(), dock.height()), (356, 540))
        self.assertTrue(self.screen.area.contains(dock.frameGeometry()))
        self.assertLessEqual((dock.x() + dock.width()) * 1.5, 1600)
        self.assertEqual((dock.y() + dock.height()) * 1.5, 840)
        self.assertEqual(dock._overlay.search_edit.text(), "makedwg")
        self.front.assert_not_called()
        self.screen.scale, self.screen.area = 1.0, QRect(0, 0, 1600, 860)
        self.screen.availableGeometryChanged.emit(self.screen.area)
        self.flush()
        self.assertEqual(dock.height(), 588)
        self.assertTrue(self.screen.area.contains(dock.frameGeometry()))

    def test_same_logical_size_repaints_at_new_scale_only(self):
        dock = self.dock
        before = dock.geometry()
        frames = []
        with mock.patch.object(dock, "repaint", side_effect=lambda: frames.append(dock.size())):
            self.screen.scale = 1.5
            self.screen.logicalDotsPerInchChanged.emit(144)
            self.flush()
            self.assertEqual(len(frames), 1)
            self.assertNotEqual(frames[0], before.size())
            self.assertEqual(dock.geometry(), before)
            dock._wake_from_single_instance()
            self.flush()
            self.assertEqual(len(frames), 1)
            self.front.assert_called_once()

    def test_rebind_on_screen_change_and_ignore_old_screen(self):
        target = _Screen("B", QRect(-1280, 0, 1280, 720), 1.25)
        self.window.current = target
        self.window.screenChanged.emit(target)
        self.flush()
        self.assertTrue(target.area.contains(self.dock.frameGeometry()))
        self.screen.availableGeometryChanged.emit(self.screen.area)
        self.assertFalse(self.sync._timer.isActive())
        target.area = QRect(-1280, 0, 1280, 530)
        target.availableGeometryChanged.emit(target.area)
        self.flush()
        self.assertEqual(self.dock.height(), 510)
        self.assertTrue(target.area.contains(self.dock.frameGeometry()))

    def test_dialog_releases_old_signals_when_handle_disappears_or_is_deleted(self):
        dialog = QDialog()
        handle = self.place_on_virtual_screen(dialog, QRect(30, 30, 520, 340))
        display = dialog._line_display
        dialog.windowHandle.return_value = None
        self.assertIsNone(display._bind())
        display._timer.stop()
        handle.screenChanged.emit(self.screen)
        self.screen.availableGeometryChanged.emit(self.screen.area)
        self.screen.logicalDotsPerInchChanged.emit(120.0)
        self.assertFalse(display._timer.isActive())
        handle.current = _Screen("B", self.screen.area, 1.25)
        dialog.windowHandle.return_value = handle
        self.assertIs(display._bind(), handle.current)
        sip.delete(handle.current)
        sip.delete(handle)
        dialog.windowHandle.return_value = None
        self.assertIsNone(display._bind())

    def test_no_reposition_while_dragging_or_hidden(self):
        dock = self.dock
        before = dock.geometry()
        dock._drag_offset = QPoint(5, 5)
        self.screen.area = QRect(0, 0, 1067, 560)
        self.screen.availableGeometryChanged.emit(self.screen.area)
        self.flush()
        self.assertEqual(dock.geometry(), before)
        dock._drag_offset = None
        dock.hide()
        self.sync.schedule()
        self.flush()
        self.assertFalse(dock.isVisible())
        self.assertEqual(dock.geometry(), before)
        self.front.assert_not_called()
        dock.show()
        self.flush()
        self.assertTrue(self.screen.area.contains(dock.frameGeometry()))

    def test_collapsed_dpi_change_waits_for_wake_and_keeps_ball_anchor(self):
        dock = self.dock
        ball = dock.floating_ball
        ball.setAttribute(Qt.WA_DontShowOnScreen)
        with (mock.patch("xytd_cam.ui.dock.dock_status.set_window_topmost"),
              mock.patch("xytd_cam.ui.dock.dock_status.bring_to_front"),
              mock.patch.object(dock, "_screen_for_point", return_value=self.screen)):
            dock._set_collapsed(True)
            self.screen.scale, self.screen.area = 1.5, QRect(0, 0, 1067, 560)
            self.screen.logicalDotsPerInchChanged.emit(144)
            self.flush()
            self.assertTrue(ball.isVisible())
            self.assertFalse(dock.isVisible())
            self.front.assert_not_called()
            ball.move(900, 20)
            anchor = ball.frameGeometry().topRight()
            dock._wake_from_single_instance()
            self.flush()
            self.assertEqual(dock.frameGeometry().topRight(), anchor)
            self.assertEqual(dock.height(), 540)
            self.assertFalse(ball.isVisible())

    def test_separately_rounded_window_height_and_position_stay_inside(self):
        self.screen.scale, self.screen.area = 1.5, QRect(-1200, 0, 1200, 690)
        dock = self.dock
        dock._dock_pos = QPoint(-356, 111)
        # 特意使用奇数高度，分别取整会多占一个物理像素。
        with mock.patch.object(dock, "_expanded_size", return_value=(356, 579)):
            dock._apply_geometry(self.screen)
        self.assertEqual(dock.geometry(), QRect(-356, 110, 356, 579))
        self.assertLessEqual(int(dock.y() * 1.5 + 0.5) + int(dock.height() * 1.5 + 0.5), 1035)

    def test_cold_restore_keeps_integral_edges_and_insets_fractional_edge(self):
        self.screen.scale, self.screen.area = 1.5, QRect(0, 0, 1067, 560)
        self.dock._dock_pos = QPoint(711, 20)
        self.dock._apply_geometry(self.screen)
        self.assertEqual(self.dock.geometry(), QRect(710, 20, 356, 540))
        self.screen.scale, self.screen.area = 1.0, QRect(0, 0, 1600, 860)
        self.dock._dock_pos = QPoint(1244, 272)
        self.dock._apply_geometry(self.screen)
        self.assertEqual(self.dock.geometry(), QRect(1244, 272, 356, 588))
