"""独立安装向导与采集器直接启动、短屏反馈和底栏可达性。"""

import html
import os
import unittest
from dataclasses import replace
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QObject, QPoint, QRect, Qt, pyqtSignal
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QScrollArea, QWidget

from xytd_cam.ui.apps.installer_window import InstallerWindow, _InstallWorker
from xytd_cam.ui.previews.preview import _PreviewInstallerService, _PreviewRecorderService
from xytd_cam.ui.apps.recorder_window import RecorderWindow
from xytd_cam.ui.theme.tokens import MOTION
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class _Screen(QObject):
    screenChanged = pyqtSignal(object)
    availableGeometryChanged = pyqtSignal(QRect)
    logicalDotsPerInchChanged = pyqtSignal(float)

    def __init__(self, area):
        super().__init__()
        self.area = QRect(area)

    def availableGeometry(self):
        return QRect(self.area)

    def geometry(self):
        return QRect(self.area)

    def devicePixelRatio(self):
        return 1.0

    def change(self, area):
        self.area = QRect(area)
        self.availableGeometryChanged.emit(self.area)


class StandaloneLayoutTests(unittest.TestCase):
    compact = QRect(0, 0, 960, 520)
    secondary = QRect(-960, -110, 960, 520)
    normal = QRect(0, 0, 1920, 1040)

    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    @contextmanager
    def _opened(self, service, area, *, display=None):
        target = display or _Screen(area)
        primary = _Screen(self.normal) if area == self.secondary else target
        with (patch.object(QWidget, "screen", return_value=target),
              patch.object(QApplication, "primaryScreen", return_value=primary),
              patch.object(QApplication, "screenAt", side_effect=lambda p: target if area.contains(p) else primary),
              patch("xytd_cam.ui.widgets.base_dialog.bring_to_front"),
              patch("xytd_cam.ui.widgets.base_dialog.apply_win10_window_chrome"),
              patch("xytd_cam.ui.apps.installer_window.is_verified_upgrade", return_value=False),
              patch("xytd_cam.ui.apps.recorder_window.show_confirm_dialog", return_value=True)):
            cls = InstallerWindow if isinstance(service, _PreviewInstallerService) else RecorderWindow
            window = cls(service)
            try:
                self.initial_width = window.width()
                if display is not None:
                    # 只向本窗绑定的模拟屏发通知，不改真实 QScreen。
                    handle = SimpleNamespace(screen=lambda: display, screenChanged=display.screenChanged)
                    window.windowHandle = lambda: handle
                window.show()
                QTest.qWait(120)
                yield window
            finally:
                window.close()
                self.app.processEvents()

    def _visible(self, widget, area):
        rect = QRect(widget.mapToGlobal(QPoint()), widget.size())
        self.assertTrue(widget.isVisible() and not rect.isEmpty(), widget)
        self.assertTrue(widget.visibleRegion().boundingRect().contains(widget.rect()), (widget, rect))
        self.assertTrue(area.contains(rect), (area, rect))
        return rect

    def _footer(self, window, area):
        frame = window.frameGeometry()
        self.assertTrue(area.contains(frame), (area, frame))
        buttons = [window.btn_ok, window.btn_cancel]
        if isinstance(window, InstallerWindow):
            buttons.append(window.btn_uninstall)
        elif window.btn_discard.isVisible():
            buttons[1] = window.btn_discard
        boxes = []
        for button in buttons:
            rect = self._visible(button, area)
            self.assertFalse(any(rect.intersects(other) for other in boxes))
            boxes.append(rect)

    def _check(self, window, area, *controls):
        self._footer(window, area)
        for scroll in window.findChildren(QScrollArea):
            if scroll.isVisible():
                self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
                if area == self.normal:
                    self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
        if area == self.normal:
            self.assertEqual(window.width(), self.initial_width)
        for control in controls:
            parent = control.parentWidget()
            while parent is not None:
                if isinstance(parent, QScrollArea):
                    parent.ensureWidgetVisible(control, 0, 0)
                    self.app.processEvents()
                parent = parent.parentWidget()
            self._visible(control, area)
            self._footer(window, area)

    def test_installer_open_notice_confirm_cancel_and_preview_result(self):
        for area in (self.compact, self.normal):
            service = _PreviewInstallerService()
            with (self.subTest(area=area), self._opened(service, area) as win,
                  patch.object(service, "uninstall") as uninstall,
                  patch.object(service, "install", wraps=service.install) as install,
                  patch.object(_InstallWorker, "start", new=lambda worker: worker.run())):
                paths = (win.install_dir_input, win.genesis_dir_input, win.password_input)
                with self.subTest(stage="initial"):
                    self._check(win, area, *paths, win.btn_browse_install, win.btn_browse_genesis)
                win.btn_ok.click()
                QTest.qWait(MOTION.normal + 100)
                with self.subTest(stage="notice"):
                    install.assert_not_called()
                    self.assertIn("口令", win.warning_banner.label.text())
                    self._check(win, area, win.warning_banner.label, *paths)
                win.btn_uninstall.click()
                QTest.qWait(MOTION.normal + 100)
                with self.subTest(stage="confirm"):
                    self._check(win, area, win.confirm_bar.label, win.btn_confirm_uninstall, win.btn_cancel_uninstall)
                win.btn_cancel_uninstall.click()
                QTest.qWait(MOTION.normal + 100)
                with self.subTest(stage="cancel"):
                    uninstall.assert_not_called()
                    self.assertFalse(win.confirm_bar.isVisible())
                    self._check(win, area, *paths)
                win.password_input.setText("preview-only")
                win.btn_ok.click()
                QTest.qWait(MOTION.normal + 100)
                with self.subTest(stage="result"):
                    install.assert_called_once()
                    self.assertIn("安装成功", win.result_text.text())
                    self._check(win, area, *paths, win.progress_label, win.result_text, win.btn_open_result)

    def test_recorder_edit_directory_record_and_preview_export(self):
        for area in (self.compact, self.normal):
            service = _PreviewRecorderService()
            with self.subTest(area=area), self._opened(service, area) as win:
                with self.subTest(stage="initial"):
                    self._check(win, area, win.name_input, win.desc_input, win.btn_toggle_log_dir)
                win.btn_toggle_log_dir.click()
                win.log_dir_input.setText("D:/preview-logs")
                QTest.qWait(120)
                with self.subTest(stage="edit"):
                    self._check(win, area, win.log_dir_input, win.btn_browse_log, win.btn_reset_log_dir)
                win.btn_reset_log_dir.click()
                win.btn_ok.click()
                QTest.qWait(120)
                with self.subTest(stage="recording"):
                    self.assertTrue(win.btn_discard.isVisible())
                    self._check(win, area, win.note_input, win.btn_add_note)
                win.btn_ok.click()
                QTest.qWait(MOTION.normal + 100)
                with self.subTest(stage="export"):
                    self.assertIn("已生成需求包", win.result_text.text())
                    self._check(win, area, win.log_dir_input, win.result_text, win.btn_open_result)

    def test_short_secondary_keeps_standalone_controls_on_target_screen(self):
        for service in (_PreviewInstallerService(), _PreviewRecorderService()):
            with self.subTest(service=type(service).__name__), self._opened(service, self.secondary) as win:
                control = win.password_input if isinstance(win, InstallerWindow) else win.btn_toggle_log_dir
                self._check(win, self.secondary, control)

    def test_recorder_notes_stay_below_monitor_and_scroll_into_view(self):
        with self._opened(_PreviewRecorderService(), self.compact) as win:
            win.btn_toggle_log_dir.click()
            QTest.qWait(120)
            win.btn_ok.click()
            for note in ("", "核对板边铜距", "检查两面阻焊开窗和焊盘间距，" * 6):
                if note:
                    win.note_input.setText(note)
                    win.btn_add_note.click()
                    self.assertIn(note, win.recent_box.text())
                QTest.qWait(120)
                # 不调用 ensureWidgetVisible，检验初次录制和提交后的自动滚动。
                row = QRect(win.note_row_widget.mapToGlobal(QPoint()), win.note_row_widget.size())
                scroll, = win.findChildren(QScrollArea)
                viewport = QRect(scroll.viewport().mapToGlobal(QPoint()), scroll.viewport().size())
                monitor = QRect(win.recent_box.mapToGlobal(QPoint()), win.recent_box.size())
                self.assertLess(monitor.bottom(), row.top(), (monitor, row))
                self.assertGreaterEqual(monitor.height(), win.recent_box.heightForWidth(monitor.width()))
                self.assertTrue(viewport.contains(row), (note, viewport, row))
                self._visible(win.note_input, self.compact)
                self._visible(win.btn_add_note, self.compact)
                self._footer(win, self.compact)
            win.btn_ok.click()

    def test_installer_focus_selection_direction_and_caret_survive_screen_shrink(self):
        for field, sample in (("password_input", "preview-only"), ("install_dir_input", "D:/preview-app")):
            for anchor, length in ((3, 5), (8, -5), (6, 0)):
                display = _Screen(self.normal)
                with (self.subTest(field=field, length=length),
                      self._opened(_PreviewInstallerService(), self.normal, display=display) as win):
                    edit = getattr(win, field)
                    edit.setText(sample)
                    edit.setFocus()
                    if length:
                        edit.setSelection(anchor, length)
                    else:
                        edit.setCursorPosition(anchor)
                    self.app.processEvents()
                    # 同一选区的活动端决定继续输入或扩展选区的方向，仅核对索引。
                    for area in (self.normal, self.compact):
                        if area == self.compact:
                            display.change(area)
                            QTest.qWait(120)
                        self.assertIs(win.focusWidget(), edit)
                        self.assertEqual(edit.selectionStart(), 3 if length else -1)
                        self.assertEqual(edit.selectionLength(), abs(length))
                        self.assertEqual(edit.cursorPosition(), anchor + length)
                        self._visible(edit, area)
                        self._footer(win, area)

    def test_long_monitor_text_wraps_without_changing_data_or_stealing_scroll(self):
        with self._opened(_PreviewRecorderService(), self.compact) as win:
            win.btn_toggle_log_dir.click()
            win.btn_ok.click()
            win._poll_timer.stop()
            QTest.qWait(120)
            command = "test," + "param=<a&b>,long=" + "A" * 260 + ",END_MARK"
            snap = replace(win._last_snapshot, recent_commands=(command,) * 3)
            win._refresh_recording_ui(snap)
            QTest.qWait(120)
            scroll, = win.findChildren(QScrollArea)
            box = win.recent_box
            self.assertEqual(win._last_snapshot.recent_commands, (command,) * 3)
            self.assertNotIn("<a&b>", box.text())
            self.assertEqual(html.unescape(box.text()).replace("\u200b", "").count(command), 3)
            self.assertLessEqual(box.minimumSizeHint().width(), box.width())
            self.assertGreaterEqual(box.height(), box.heightForWidth(box.width()))
            self.assertGreater(box.height(), 3 * box.fontMetrics().lineSpacing())
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            self._visible(win.note_input, self.compact)
            self._visible(win.btn_add_note, self.compact)
            vertical = scroll.verticalScrollBar()
            self.assertGreater(vertical.value(), 0)
            vertical.setValue(0)
            win._refresh_recording_ui(replace(snap, recent_commands=(command * 2,) * 3))
            QTest.qWait(120)
            self.assertEqual(vertical.value(), 0)
            self._footer(win, self.compact)
            win.btn_ok.click()

    def test_recorder_restore_preserves_manual_reading_position(self):
        for state in ("maximized", "minimized", "fullscreen"):
            with self.subTest(state=state), self._opened(_PreviewRecorderService(), self.compact) as win:
                win.btn_toggle_log_dir.click()
                QTest.qWait(80)
                # 保留 Qt 窗口状态切换和事件，避免平台屏幕覆盖 _opened 模拟的逻辑工作区。
                win.setAttribute(Qt.WA_DontShowOnScreen)
                if state == "maximized":
                    win.showMaximized()
                elif state == "fullscreen":
                    win.showFullScreen()
                win.btn_ok.click()
                win._poll_timer.stop()
                if state == "minimized":
                    # 开始录制后，在滚动请求被处理前最小化。
                    win.showMinimized()
                else:
                    QTest.qWait(120)
                snap = replace(win._last_snapshot, recent_commands=("cmd," + "A" * 340,) * 3)
                win._refresh_recording_ui(snap)
                QTest.qWait(120)
                self.assertEqual((win.isMaximized(), win.isMinimized(), win.isFullScreen()),
                                 (state == "maximized", state == "minimized", state == "fullscreen"))
                scroll, = win.findChildren(QScrollArea)
                bar = scroll.verticalScrollBar()
                self.assertGreater(bar.maximum(), 0)
                if state != "minimized":
                    row = win.note_row_widget
                    self.assertTrue(row.visibleRegion().boundingRect().contains(row.rect()))
                    QTest.keyClick(bar, Qt.Key_End)
                    self.assertGreater(bar.value(), 0)
                    QTest.keyClick(bar, Qt.Key_Home)
                self.assertEqual(bar.value(), 0)
                win.showNormal()
                QTest.qWait(120)
                self.assertEqual(bar.value(), 0)
                self.assertTrue(win.note_input.isEnabled())
                self.assertTrue(win._recording)
                self._footer(win, self.compact)

    def test_long_log_directory_keeps_note_row_following_only_while_visible(self):
        service = _PreviewRecorderService()
        path = "D:/preview/" + "p" * 96
        message = f"已检测到 2 份 Genesis 日志文件（{path}）"
        context = replace(service.load_context(), default_log_dir=path)
        area = QRect(0, 0, 640, 480)
        with (patch.object(service, "load_context", return_value=context),
              patch.object(service, "inspect_log_dir", return_value=(True, message)),
              patch.object(service, "start_recording", wraps=service.start_recording) as start,
              self._opened(service, area) as win):
            win.btn_toggle_log_dir.click()
            QTest.qWait(80)
            win.btn_ok.click()
            win._poll_timer.stop()
            QTest.qWait(120)
            scroll, = win.findChildren(QScrollArea)
            bar = scroll.verticalScrollBar()
            self.assertEqual(win.log_dir_input.text(), path)
            self.assertEqual(win.log_hint.text().replace("\u200b", ""), message)
            start.assert_called_once_with(path)
            self.assertGreater(bar.value(), 0)
            snap = replace(win._last_snapshot, recent_commands=("cmd," + "A" * 340,) * 3)
            win._refresh_recording_ui(snap)
            QTest.qWait(120)
            self._visible(win.note_input, area)
            self._visible(win.btn_add_note, area)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            QTest.keyClick(bar, Qt.Key_Home)
            win._refresh_recording_ui(replace(snap, recent_commands=("cmd," + "B" * 420,) * 3))
            QTest.qWait(120)
            self.assertEqual(bar.value(), 0)
            self._footer(win, area)

    def test_open_result_survives_screen_shrink_and_restore_without_repeating_action(self):
        for service in (_PreviewInstallerService(), _PreviewRecorderService()):
            display = _Screen(self.normal)
            installer = isinstance(service, _PreviewInstallerService)
            action = "install" if installer else "stop_and_export"
            with (self.subTest(action=action),
                  patch.object(service, "load_context", wraps=service.load_context) as loaded,
                  self._opened(service, self.normal, display=display) as win,
                  patch.object(_InstallWorker, "start", new=lambda worker: worker.run()),
                  patch.object(service, action, wraps=getattr(service, action)) as submitted):
                if installer:
                    win.password_input.setText("preview-only")
                else:
                    win.btn_toggle_log_dir.click()
                    win.btn_ok.click()
                win.btn_ok.click()
                QTest.qWait(MOTION.normal + 100)
                self._check(win, self.normal, win.result_text, win.btn_open_result)
                result = win.result_text.text()
                display.change(self.compact)
                QTest.qWait(120)
                self._visible(win.result_text, self.compact)
                self._visible(win.btn_open_result, self.compact)
                self._check(win, self.compact, win.result_text, win.btn_open_result)
                scrolls = win.findChildren(QScrollArea)
                self.assertEqual(len(scrolls), 1)
                display.change(self.normal)
                QTest.qWait(120)
                win.showMaximized()
                display.change(self.compact)
                QTest.qWait(120)
                self.assertTrue(win.isMaximized())
                win.showNormal()
                QTest.qWait(120)
                self._visible(win.result_text, self.compact)
                self._visible(win.btn_open_result, self.compact)
                control = win.password_input if installer else win.log_dir_input
                self._check(win, self.compact, control, win.result_text, win.btn_open_result)
                self.assertEqual(win.findChildren(QScrollArea), scrolls)
                self.assertEqual(win.result_text.text(), result)
                loaded.assert_called_once()
                submitted.assert_called_once()
