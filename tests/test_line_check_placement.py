"""线检加载窗切换与实际外框回归。"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, QRect, QSize
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QDialog

from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.dock.line_check_placement import _beside, place_line_dialog
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import SPACING
from xytd_cam.ui.dock.tool_skeleton_dialog import _ToolLoadingSkeletonDialog, align_dialog_to_skeleton
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class LinePlacementTests(unittest.TestCase):
    def test_right_dock_centers_skeleton_and_replacement_in_main_area(self):
        app = ensure_qt_app()
        area = QRect(0, 0, 1600, 920)
        panel = QRect(1280, 30, 308, 850)
        screen = SimpleNamespace(availableGeometry=lambda: area)
        dock = SimpleNamespace(isVisible=lambda: True, frameGeometry=lambda: panel)
        main = area.adjusted(SPACING.xs, SPACING.xs, -SPACING.xs, -SPACING.xs)
        main.setRight(panel.left() - 1)
        for tool, size in (("output_dxf", QSize(840, 620)), ("line_check", QSize(1042, 788))):
            with self.subTest(tool=tool):
                skeleton = _ToolLoadingSkeletonDialog(tool, "定位测试")
                dialog = QDialog()
                try:
                    skeleton.open_modeless()
                    dialog.resize(size)
                    dialog.show()
                    app.processEvents()
                    place_line_dialog(skeleton, dock, screen)
                    center = skeleton.frameGeometry().center()
                    delta = center - main.center()
                    self.assertLessEqual(max(abs(delta.x()), abs(delta.y())), 1)
                    with patch("xytd_cam.ui.dock.tool_skeleton_dialog.QApplication.screenAt", return_value=screen):
                        align_dialog_to_skeleton(dialog, skeleton, dock)
                    frame = dialog.frameGeometry()
                    self.assertEqual(dialog.size(), size)
                    self.assertTrue(main.contains(frame), (main, frame))
                    delta = frame.center() - center
                    self.assertLessEqual(max(abs(delta.x()), abs(delta.y())), 1)
                finally:
                    dialog.close()
                    skeleton.finish_and_replace()
                    app.processEvents()

    def test_dragged_skeleton_center_is_used_and_clamped_at_each_corner(self):
        app = ensure_qt_app()
        area = app.primaryScreen().availableGeometry()
        skeleton, dialog = QDialog(), QDialog()
        try:
            skeleton.resize(80, 80)
            dialog.resize(300, 250)
            skeleton.show()
            dialog.show()
            app.processEvents()
            for point in (QRect.center, QRect.topLeft, QRect.topRight, QRect.bottomLeft, QRect.bottomRight):
                with self.subTest(point=point):
                    center = point(area)
                    if center == area.center():
                        center += QPoint(50, -35)
                    small = skeleton.frameGeometry()
                    small.moveCenter(center)
                    skeleton.move(small.topLeft())
                    align_dialog_to_skeleton(dialog, skeleton)
                    actual = dialog.frameGeometry()
                    self.assertTrue(area.contains(actual), (area, actual))
                    delta = point(actual) - center
                    self.assertLessEqual(max(abs(delta.x()), abs(delta.y())), 1)
        finally:
            dialog.close()
            skeleton.close()

    def test_centered_dock_leaves_both_error_actions_clear(self):
        app = ensure_qt_app()
        for w, h in ((960, 520), (1097, 594)):
            with self.subTest(width=w):
                area = QRect(0, 0, w, h)
                panel = QRect((w - 308) // 2, 10, 308, h - 20)
                screen = SimpleNamespace(availableGeometry=lambda: area)
                dock = SimpleNamespace(
                    isVisible=lambda: True, frameGeometry=lambda: panel,
                    _ball_pos_from_expanded=lambda: (panel.topRight() - QPoint(51, 0), screen),
                )
                dialog = _ToolLoadingSkeletonDialog("line_check", "单片线宽线距")
                try:
                    dialog.open_modeless()
                    place_line_dialog(dialog, dock, screen)
                    dialog.show_error_state("未收到线检上下文回执（状态码 8008）")
                    app.processEvents()
                    self.assertTrue(area.contains(dialog.frameGeometry()))
                    for button in (dialog.btn_cancel, dialog.btn_retry):
                        self.assertTrue(button.isEnabled() and button.isVisible())
                        rect = QRect(button.mapToGlobal(QPoint()), button.size())
                        self.assertFalse(panel.intersects(rect), (panel, rect))
                finally:
                    dialog.finish_and_replace()
                    app.processEvents()

    def test_failed_context_explains_ball_without_changing_diagnostic(self):
        app = ensure_qt_app()
        dock = DockWindow(_PreviewDockService(), preview_mode=True)
        try:
            dock.show()
            for key in ("line_check", "analyze_width_spacing"):
                with self.subTest(key=key):
                    sk = _ToolLoadingSkeletonDialog(key, dock._tools_by_id[key].name)
                    dock._skeleton_windows[key] = sk
                    sk.open_modeless()
                    sk.move(dock.pos())
                    app.processEvents()
                    self.assertTrue(sk.frameGeometry().intersects(dock.frameGeometry()))
                    error = "未收到线检上下文回执（状态码 10004）"
                    with patch("xytd_cam.ui.dock.dock_status.record", return_value=None) as record:
                        dock._handle_launch_failure(key, error)
                    self.assertEqual(record.call_args.args[2], error)
                    self.assertIn("悬浮球", dock.feedback_label.text())
                    self.assertIn(error, dock.feedback_label.text())
                    self.assertTrue(dock.isVisible())
                    self.assertTrue(sk.btn_retry.isEnabled())
                    dock._skeleton_windows.pop(key).finish_and_replace()
                    app.processEvents()
        finally:
            dock.close()

    def test_shared_dialog_clamps_native_frame_at_bottom_right(self):
        app = ensure_qt_app()
        area = app.primaryScreen().availableGeometry()
        skeleton, dialog = QDialog(), QDialog()
        try:
            skeleton.resize(80, 80)
            skeleton.move(area.bottomRight() - QPoint(100, 100))
            skeleton.show()
            dialog.resize(300, 250)
            dialog.show()
            app.processEvents()
            align_dialog_to_skeleton(dialog, skeleton)
            self.assertTrue(area.contains(dialog.frameGeometry()))
        finally:
            dialog.close()
            skeleton.close()

    def test_old_anchor_avoids_taskbar_and_dock_on_either_side(self):
        area = QRect(0, 0, 1600, 860)
        frame = QSize(1042, 788)
        for dock in (QRect(1240, 84, 308, 722), QRect(10, 84, 308, 722)):
            with self.subTest(dock=dock):
                result = _beside(area, QPoint(540, 260), frame, QSize(882, 552), dock)
                self.assertEqual(result.size(), frame)
                self.assertTrue(area.contains(result))
                self.assertFalse(result.intersects(dock))

    def test_anchor_and_size_on_negative_secondary_screen(self):
        area = QRect(-1280, -70, 1280, 690)
        dock = QRect(-318, 0, 308, 550)
        r = _beside(area, QPoint(-810, 86), QSize(1042, 800), QSize(882, 552), dock)
        self.assertTrue(area.contains(r))
        self.assertFalse(r.intersects(dock))
        self.assertEqual(r.size(), QSize(962, 690))
        pos = QPoint(-1190, -50)
        self.assertEqual(_beside(area, pos, QSize(520, 340), QSize(440, 280), dock).topLeft(), pos)

    def test_compact_area_makes_room_for_ball(self):
        args = (QRect(0, 0, 960, 520), QPoint(210, 80), QSize(898, 474), QSize(882, 474))
        self.assertIsNone(_beside(*args, QRect(642, 10, 308, 500)))
        ball = QRect(898, 10, 52, 52)
        result = _beside(*args, ball)
        self.assertTrue(args[0].contains(result))
        self.assertFalse(result.intersects(ball))

    def test_both_entries_use_scroll_height_and_keep_manual_collapse(self):
        app = ensure_qt_app()
        dock = DockWindow(_PreviewDockService(), preview_mode=True)
        try:
            dock.show()
            for tool in ("line_check", "analyze_width_spacing"):
                with self.subTest(tool=tool):
                    dock._tool_buttons[tool].click()
                    self.assertTrue(dock.wait_for_launches())
                    w = dock._open_windows[tool].dialog
                    self.assertFalse(w.hasHeightForWidth())
                    self.assertTrue(w.isVisible())
                    self.assertTrue(dock.isVisible())
                    self.assertTrue(w.btn_ok.isEnabled())
                    if dock.frameGeometry().intersects(w.frameGeometry()):
                        self.assertIn("悬浮球", dock.feedback_label.text())
                        dock.btn_ball.click()
                        self.assertTrue(dock.floating_ball.isVisible())
                        dock._wake_from_single_instance()
                        self.assertTrue(dock.isVisible())
                    w.close()
                    app.processEvents()
                    self.assertNotIn(tool, dock._open_windows)
        finally:
            dock.close()
            QTest.qWait(10)
