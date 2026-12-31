"""Smoke tests for the dot character editor."""

from __future__ import annotations

from dataclasses import replace

from xytd_cam.ui.widgets.base_dialog import SegmentedControl
from xytd_cam.ui.tools.char_edit_window import CharEditWindow
from xytd_cam.contracts import CharEditContext, CharEditRequest, CharEditResult, CharSelectionInfo, LayerMeta
from xytd_cam.ui.theme.tokens import module_version


class _SelectionService:
    def __init__(self):
        self.selection = CharSelectionInfo(
            work_layer="gtl", selected_count=12, selection_token="gtl:12:first", status="ok",
            source_kind="strokes", char_count=4, group_count=1, height=1.125, dot_diameter=0.135,
            spacing=0.175, orientation_label="横排 0°",
        )
        self.polls = []
        self.runs = []

    def load_context(self):
        return CharEditContext("TEST", "edit", (), ("edit",), "gtl", 12, selection=self.selection)

    def inspect_selection(self, job, step, last_token):
        self.polls.append((job, step, last_token))
        if last_token == self.selection.selection_token:
            return CharSelectionInfo(selection_token=last_token, changed=False)
        return self.selection

    def run(self, request):
        self.runs.append(request)
        return CharEditResult(True, work_layer="gtl", processed_chars=4, message="字符编辑完成")


def _values(widget):
    return tuple(round(spin.value(), spin.decimals()) for spin in (widget.height_spin, widget.dot_spin, widget.spacing_spin))


class _SmokeCharEdit:
    def _poll_char_selection(self, win, service, selection):
        from PyQt5.QtTest import QTest

        service.selection = selection
        before = len(service.polls)
        win._selection_timer.timeout.emit()
        for _ in range(200):
            QTest.qWait(5)
            if not win._poll_pending and len(service.polls) > before:
                return
        self.fail("选区轮询未完成")

    def test_char_edit_selection_polling_and_lock(self):
        service = _SelectionService()
        first = service.selection
        win = self._track(CharEditWindow(service))
        win.show()
        self.assertTrue(win._selection_timer.isActive())
        self.assertEqual(win._selection_timer.interval(), 650)
        self.assertFalse(win.lock_check.isChecked())
        self.assertEqual(_values(win), (1.125, 0.135, 0.175))
        self.assertIn("1.125", win.measured_strip.text())
        self.assertEqual(win.measured_strip.objectName(), "charEditMeasuredStrip")
        win.height_spin.setValue(1.35)
        self._poll_char_selection(win, service, first)
        self.assertEqual(service.polls[-1], ("TEST", "edit", first.selection_token))
        self.assertEqual(_values(win), (1.35, 0.135, 0.175))

        second = replace(first, selection_token="gtl:12:second", height=0.95, dot_diameter=0.2, spacing=0.22)
        self._poll_char_selection(win, service, second)
        self.assertEqual(_values(win), (0.95, 0.2, 0.22))
        win.lock_check.click()
        self._poll_char_selection(win, service, first)
        self.assertEqual(_values(win), (0.95, 0.2, 0.22))
        self.assertIn("锁定", win.measured_strip.text())
        self.assertIn("1.125", win.measured_strip.text())
        win.lock_check.click()
        single = replace(first, selection_token="gtl:1:single", selected_count=1, char_count=1,
                         height=0.78, dot_diameter=None, spacing=None)
        self._poll_char_selection(win, service, single)
        self.assertEqual(_values(win), (0.78, 0.2, 0.22))
        self._poll_char_selection(win, service, CharSelectionInfo(work_layer="gtl", selection_token="gtl:0"))
        self.assertEqual(_values(win), (0.78, 0.2, 0.22))
        self.assertIn("未选中", win.measured_strip.text())
        self.assertIn("已选 0 项", win._header_subtitle_label.text())
        win.close()
        self.assertFalse(win._selection_timer.isActive())

    def test_char_edit_rechecks_selection_on_return_from_genesis(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication
        from xytd_cam.modules.char_edit import CharEditService
        if __package__:
            from .char_edit_fake import _SimFeature, _SimGenesisClient
        else:
            from char_edit_fake import _SimFeature, _SimGenesisClient

        strokes = [
            _SimFeature("L", (x, 0, x, 0.68), "r120") for x in (0, 0.22, 0.44)
        ] + [
            _SimFeature("L", (x, 0, x, 0.85), "r150") for x in (10, 10.35, 10.7)
        ]
        client = _SimGenesisClient(work_layer="gbo", selected_source_features=[], extra_unselected_features=strokes)
        win = self._track(CharEditWindow(CharEditService(client)))
        win.show()
        win.btn_refresh.click()
        self.assertTrue(win.wait_for_idle())
        # 不等下一次定时器，同层同数量换选也要从模拟笔画重算三个值。
        for start, expected in ((0, (0.8, 0.12, 0.1)), (3, (1.0, 0.15, 0.2))):
            if start:
                win.btn_select.click()
            QApplication.processEvents()
            self._app.applicationStateChanged.emit(Qt.ApplicationInactive)
            self.assertEqual(win._selection_timer.interval(), 350)
            client._selected = [("gbo", i) for i in range(start, start + 3)]
            self._app.applicationStateChanged.emit(Qt.ApplicationActive)
            self.assertTrue(win._poll_pending)
            self.assertEqual(win._selection_timer.interval(), 650)
            for _ in range(200):
                QTest.qWait(5)
                if not win._poll_pending:
                    break
            self.assertEqual(_values(win), expected)
            self.assertIn("已选 3 项", win._header_subtitle_label.text())
            self.assertNotIn("已选 0 项", win.status_label.text())
            if start:
                self.assertEqual(_values(win._selection_bar), expected)
                win._selection_bar.cancel_button.click()

    def test_char_edit_drag_release_refreshes_without_waiting_for_timer(self):
        from unittest.mock import patch
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest

        service = _SelectionService()
        service.selection_editor = 42
        win = self._track(CharEditWindow(service))
        win.show()
        for _ in range(100):
            QTest.qWait(5)
            if not win._poll_pending:
                break
        win._on_application_state_changed(Qt.ApplicationInactive)
        self.assertTrue(win._mouse_timer.isActive())
        win._selection_timer.setInterval(60000)
        before = len(service.polls)
        service.selection = replace(service.selection, selection_token="new", height=1.854)
        with patch("xytd_cam.ui.tools.char_edit_window._editor_button_down") as button:
            button.return_value = True
            win._mouse_timer.timeout.emit()
            button.assert_called_once_with(42)
            win._selection_timer.timeout.emit()
            self.assertFalse(win._poll_pending)
            button.return_value = False
            win._mouse_timer.timeout.emit()
            self.assertTrue(win._poll_pending)
            for _ in range(100):
                QTest.qWait(5)
                if not win._poll_pending:
                    break
        self.assertEqual(_values(win), (1.854, 0.135, 0.175))
        self.assertEqual(len(service.polls), before + 1)
        win.hide()
        self.assertFalse(win._mouse_timer.isActive())
        win.close()

    def test_char_edit_reactivation_discards_old_read_and_rechecks_once(self):
        from threading import Event
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest

        service = _SelectionService()
        win = self._track(CharEditWindow(service))
        win.show()
        QTest.qWait(10)
        started, release = Event(), Event()
        inspect = service.inspect_selection

        def delayed(*args):
            result = inspect(*args)
            started.set()
            release.wait(2)
            return result

        service.inspect_selection = delayed
        self._app.applicationStateChanged.emit(Qt.ApplicationInactive)
        service.selection = replace(service.selection, selection_token="previous", spacing=0.333)
        win._poll_selection()
        try:
            self.assertTrue(started.wait(1))
            before = len(service.polls)
            service.selection = replace(service.selection, selection_token="latest", height=1.5, spacing=None)
            self._app.applicationStateChanged.emit(Qt.ApplicationActive)
            self.assertEqual(len(service.polls), before)
        finally:
            release.set()
        for _ in range(200):
            QTest.qWait(5)
            if not win._poll_pending:
                break
        self.assertEqual(len(service.polls), before + 1)
        # 最新选区缺少间距，不能留下迟到的 0.333。
        self.assertEqual(_values(win), (1.5, 0.135, 0.175))

    def test_char_edit_drag_precheck_is_off_ui_thread_and_only_used_at_release(self):
        from threading import Event, current_thread
        from unittest.mock import patch
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest

        service = _SelectionService()
        service.selection_editor = 42
        started = Event()
        prepares, reads = [], []
        original = service.inspect_selection

        def prepare(editor, stamp):
            prepares.append((editor, stamp, current_thread()))
            started.set()

        def inspect(*args, drag_started=None):
            reads.append(drag_started)
            return original(*args)

        service._prepare_selection_drag = prepare
        service.inspect_selection = inspect
        win = self._track(CharEditWindow(service))
        win.show()
        for _ in range(100):
            QTest.qWait(5)
            if not win._poll_pending:
                break
        win._on_application_state_changed(Qt.ApplicationInactive)
        reads.clear()
        with patch("xytd_cam.ui.tools.char_edit_window._editor_button_down") as button:
            button.return_value = True
            win._check_editor_mouse()
            win._check_editor_mouse()
            self.assertTrue(started.wait(1))
            self.assertEqual(len(prepares), 1)
            editor, stamp, worker = prepares[0]
            self.assertEqual(editor, 42)
            self.assertIsNot(worker, current_thread())
            self.assertEqual(reads, [])
            button.return_value = False
            win._check_editor_mouse()
            for _ in range(100):
                QTest.qWait(5)
                if not win._poll_pending:
                    break
            self.assertEqual(reads, [stamp])
            self._poll_char_selection(win, service, service.selection)
            self.assertEqual(reads, [stamp, None])

    def test_char_edit_polls_do_not_overlap_or_run_while_hidden_or_busy(self):
        from threading import Event
        from PyQt5.QtTest import QTest

        service = _SelectionService()
        started, release = Event(), Event()
        inspect = service.inspect_selection

        def blocked_inspection(job, step, last_token):
            result = inspect(job, step, last_token)
            started.set()
            release.wait(2)
            return result

        service.inspect_selection = blocked_inspection
        win = self._track(CharEditWindow(service))
        self.assertFalse(win._selection_timer.isActive())
        win._selection_timer.timeout.emit()
        self.assertFalse(win._poll_pending)
        win.show()
        win._busy = True
        try:
            win._selection_timer.timeout.emit()
            self.assertFalse(win._poll_pending)
        finally:
            win._busy = False
        try:
            win._selection_timer.timeout.emit()
            self.assertTrue(started.wait(1))
            self.assertTrue(win._poll_pending)
            win._selection_timer.timeout.emit()
            win.hide()
            self.assertFalse(win._selection_timer.isActive())
            win.show()
            self.assertTrue(win._selection_timer.isActive())
            win._selection_timer.timeout.emit()
        finally:
            release.set()
        for _ in range(200):
            QTest.qWait(5)
            if not win._poll_pending:
                break
        self.assertFalse(win._poll_pending)
        self.assertEqual(len(service.polls), 1)
        self._poll_char_selection(win, service, replace(service.selection, selection_token="new", height=2.0))
        self.assertEqual(win.height_spin.value(), 2.0)

    def test_char_edit_close_drops_pending_inspection(self):
        from threading import Event, current_thread
        from PyQt5.QtTest import QSignalSpy

        service = _SelectionService()
        started, release = Event(), Event()
        workers = []

        def delayed(*args):
            workers.append(current_thread())
            started.set()
            release.wait(2)
            return replace(service.selection, selection_token="late", height=2.0)

        service.inspect_selection = delayed
        win = self._track(CharEditWindow(service))
        win.show()
        received = QSignalSpy(win._selection_ready)
        win._poll_selection()
        try:
            self.assertTrue(started.wait(1))
            epoch = win._poll_epoch
            win.close()
            self.assertTrue(win._poll_stopped)
            self.assertGreater(win._poll_epoch, epoch)
            self.assertFalse(win._selection_timer.isActive())
        finally:
            release.set()
        workers[0].join(1)
        self.assertFalse(workers[0].is_alive())
        self.assertEqual(len(received), 0)

    def test_char_edit_bar_sync_and_warning(self):
        from PyQt5.QtWidgets import QApplication, QPushButton

        service = _SelectionService()
        win = self._track(CharEditWindow(service))
        win.show()
        win.btn_select.click()
        bar = win._selection_bar
        QApplication.processEvents()
        self.assertTrue(win._selection_timer.isActive())
        bar.hide()
        self.assertFalse(win._selection_timer.isActive())
        bar.show()
        self.assertTrue(win._selection_timer.isActive())
        for widget in (win, bar):
            self.assertIsInstance(widget.lock_check, QPushButton)
            self.assertEqual(widget.lock_check.property("variant"), "choice")
        self.assertEqual(_values(bar), _values(win))
        for name, value in (("height_spin", 1.2), ("dot_spin", 0.14), ("spacing_spin", 0.25)):
            spin = getattr(bar, name)
            editor = spin.lineEdit()
            available = editor.contentsRect().marginsRemoved(editor.textMargins()).width()
            self.assertGreaterEqual(available, editor.fontMetrics().horizontalAdvance(spin.textFromValue(spin.maximum())))
            spin.setValue(value)
            self.assertEqual(getattr(win, name).value(), value)
            getattr(win, name).stepUp()
            self.assertAlmostEqual(getattr(win, name).value(), spin.value(), places=10)
        for label in ("0.6", "0.8", "1.0"):
            next(b for b in bar.findChildren(QPushButton) if b.text() == label).click()
            self.assertEqual(win.height_spin.value(), float(label))
            self.assertEqual(_values(win), _values(bar))
        bar.lock_check.click()
        self.assertTrue(win.lock_check.isChecked())
        self.assertEqual(win.lock_check.property("active"), "true")
        before = _values(bar)
        changed = replace(service.selection, selection_token="gtl:12:changed", height=1.823)
        self._poll_char_selection(win, service, changed)
        self.assertIn("1.823", bar.measured_strip.text())
        self.assertEqual(_values(bar), before)
        win.lock_check.click()
        self.assertFalse(bar.lock_check.isChecked())
        self.assertEqual(bar.lock_check.property("active"), "false")
        multi = CharSelectionInfo(
            work_layer="gtl", selected_count=20, selection_token="gtl:20:multi", status="multi_group",
            group_count=2, message="检测到 2 组不同位置字符，请改为单组框选",
        )
        self._poll_char_selection(win, service, multi)
        for widget in (win, bar):
            self.assertIn("2 组", widget.measured_strip.text())
            self.assertIn("单组", widget.measured_strip.text())
            self.assertEqual(_values(widget), before)
        self._poll_char_selection(win, service, changed)
        self.assertEqual(_values(bar), (1.823, 0.135, 0.175))
        self.assertEqual(_values(bar), _values(win))
        bar.cancel_button.click()

    def test_char_edit_bar_input_shortcuts(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QApplication

        service = _SelectionService()
        win = self._track(CharEditWindow(service))
        win.show()
        win.btn_select.click()
        bar = win._selection_bar
        bar.activateWindow()
        QApplication.processEvents()
        for spin in (bar.height_spin, bar.dot_spin, bar.spacing_spin):
            spin.setFocus()
            self.assertTrue(spin.hasFocus())
            for key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
                QTest.keyClick(spin, key)
                self.assertTrue(win.wait_for_idle())
                self.assertEqual(service.runs, [])
        bar.height_spin.setValue(1.35)
        for count, key in enumerate((Qt.Key_Return, Qt.Key_Enter), 1):
            bar.height_spin.setFocus()
            QTest.keyClick(bar.height_spin, key, Qt.ControlModifier)
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(len(service.runs), count)
            self.assertEqual(service.runs[-1].height, 1.35)
        self._poll_char_selection(win, service, service.selection)
        self.assertEqual(bar.height_spin.value(), 1.35)
        bar.height_spin.setFocus()
        QTest.keyClick(bar.height_spin, Qt.Key_Escape)
        self.assertFalse(bar.height_spin.hasFocus())
        self.assertTrue(bar.isVisible())
        QTest.keyClick(bar, Qt.Key_Space)
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(len(service.runs), 3)
        bar.cancel_button.click()

    def test_char_edit_compact_layout_and_refresh(self):
        from PyQt5.QtWidgets import QApplication, QLabel, QPushButton, QWidget
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT

        class _ContextService:
            def load_context(self, step=None):
                return CharEditContext("JOB-" + "A" * 80, step or "pnl", (), ("edit", "pnl"), "layer_" * 16, 27)

        context = CharEditContext("2S43243A0-S", "e", (), ("e", "orig"), "gtl", 12)
        win = self._track(CharEditWindow(_ContextService(), context))
        win.resize(win.minimumWidth(), win.height())
        win.show()
        manager = get_theme_manager()
        try:
            for theme in (THEME_LIGHT, THEME_DARK):
                manager.apply_theme(theme, persist=False)
                QApplication.processEvents()
                self.assertFalse(win.grab().isNull())
                subtitle = win._header_subtitle_label
                job = win._header_job_badge
                self.assertEqual(subtitle.text(), "当前层 gtl · 已选 12 项")
                self.assertEqual(job.text(), "JOB: 2S43243A0-S")
                self.assertLess(subtitle.geometry().bottom(), job.y())
                for label in (subtitle, job):
                    self.assertGreaterEqual(label.contentsRect().width(), label.fontMetrics().horizontalAdvance(label.text()))
                for spin in (win.height_spin, win.dot_spin, win.spacing_spin):
                    self.assertEqual(spin.y(), win.height_spin.y())
                    self.assertGreaterEqual(spin.width(), spin.minimumSizeHint().width())
        finally:
            manager.apply_theme(THEME_LIGHT, persist=False)

        self.assertFalse(any(b.text() == "关于" for b in win.findChildren(QPushButton)))
        self.assertEqual([win.btn_select.text(), win.btn_cancel.text(), win.btn_ok.text()], ["连续框选", "关闭", "确定"])
        # 参数卡下方不再保留点阵预览或占位。
        self.assertNotEqual(win.btn_select.parentWidget(), win)
        self.assertGreater(win.height_spin.minimum(), 0.0)
        self.assertGreater(win.dot_spin.minimum(), 0.0)
        self.assertEqual(win.spacing_spin.minimum(), 0.0)
        self.assertIsNone(win.findChild(QWidget, "charEditDotPreview"))
        self.assertLessEqual(win.btn_ok.y() - win.btn_select.parentWidget().geometry().bottom(), win.layout().spacing() + 1)
        labels = win.findChildren(QLabel)
        help_badge = next(label for label in labels if label.property("badge") == "help")
        self.assertIn("框选一组", help_badge.toolTip())
        self.assertIn("工作层", help_badge.toolTip())
        self.assertIn("框选一组", win.measured_strip.toolTip())
        self.assertFalse(any("框选一组" in label.text() for label in labels if label is not win.measured_strip))

        width = win.width()
        win.btn_refresh.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.width(), width)
        self.assertEqual(job.toolTip(), job.text())
        self.assertIn("已选 27 项", subtitle.text())
        self.assertEqual(subtitle.toolTip(), subtitle.text())
        self.assertEqual(win.step_combo.toolTip(), "pnl")
        win.step_combo.setCurrentText("edit")
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.step_combo.toolTip(), "edit")

    def test_char_edit_feedback_preserves_controls_and_restores_compact_height(self):
        from PyQt5.QtWidgets import QApplication
        from unittest.mock import Mock, patch

        service = Mock()
        detail = "工作层 gtl 当前未选中任何文字，请先在 Genesis 中框选一组文字。"
        err_msg = detail + "\n请核对原字备份 xytd_ceorg_12345678 后再处理。"
        service.run.side_effect = [
            CharEditResult(True, message="转圆点字完成（gtl），已处理 5 个字符，圆点符号 r120。"),
            CharEditResult(False, message=detail),
            RuntimeError(err_msg),
        ]
        win = self._track(CharEditWindow(service, CharEditContext("2S43243A0-S", "edit", (), ("edit",), "gtl", 1)))
        win.resize(win.minimumWidth(), win.height())
        win.show()
        QApplication.processEvents()
        compact = win.height()
        controls = (win.height_spin, win.dot_spin, win.spacing_spin, win.direction_control, win.btn_select)
        heights = [widget.height() for widget in controls]
        for banner in (win.result_card, win.feedback_banner):
            win.btn_ok.click()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
            self.assertTrue(banner.isVisible())
            self.assertGreaterEqual(banner.height(), banner.heightForWidth(banner.width()))
            self.assertGreater(win.height(), compact)
            self.assertEqual([widget.height() for widget in controls], heights)
            self.assertEqual(win.status_label.text(), "")
            win.spacing_spin.stepUp()
            QApplication.processEvents()
            self.assertTrue(banner.isHidden())
            self.assertEqual(win.height(), compact)

        # 后端异常改走 BaseToolDialog.show_error()，支持复制报错与导出诊断包
        with patch.object(win, "show_error") as mock_err:
            win.btn_ok.click()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
        mock_err.assert_called_once_with("字符编辑失败", err_msg)
        self.assertTrue(win.feedback_banner.isHidden())
        self.assertEqual(win.height(), compact)

    def test_char_edit_window_selection_bar_and_dual_theme(self):
        from PyQt5.QtWidgets import QApplication, QRadioButton, QSizePolicy

        captured = []
        responses = [
            CharEditResult(True, work_layer="gbo", processed_chars=3, symbol="r150", message="字符编辑完成（gbo）"),
            CharEditResult(True, work_layer="gto", processed_chars=2, symbol="r150", message="字符编辑完成（gto）"),
            CharEditResult(False, work_layer="gto", message="工作层 gto 当前未选中任何文字"),
            CharEditResult(True, work_layer="gbo", processed_chars=5, symbol="r150", message="字符编辑完成（gbo）"),
        ]

        class _StubCharEditService:
            def load_context(self, step=None):
                return CharEditContext(
                    "2P43217A0", step or "edit",
                    (LayerMeta("gto", "board", "silk_screen", "top"), LayerMeta("gbo", "board", "silk_screen", "bottom")),
                    ("orig", "edit", "pnl"), "gto", 6,
                )

            def run(self, request):
                captured.append(request)
                return responses.pop(0)

        win = self._track(CharEditWindow(_StubCharEditService()))
        win.show()
        QApplication.processEvents()
        compact_size = win.size()
        controls = (win.height_spin, win.dot_spin, win.spacing_spin, win.direction_control)
        heights = [widget.height() for widget in controls]
        defaults = CharEditRequest("JobX", "edit")
        self.assertEqual((defaults.height, defaults.dot_diameter, defaults.spacing), (0.8, 0.12, 0.1))
        self.assertEqual((win.height_spin.value(), win.dot_spin.value(), win.spacing_spin.value()),
                         (defaults.height, defaults.dot_diameter, defaults.spacing))
        self.assertIn(module_version("char_edit"), win.windowTitle())
        self.assertFalse(hasattr(win, "btn_pin"))
        self.assertEqual(win.findChildren(QRadioButton), [])
        self.assertIsInstance(win.direction_control, SegmentedControl)
        self.assertEqual(win.height_spin.sizePolicy().horizontalPolicy(), QSizePolicy.Expanding)
        self.assertEqual(win.height_spin.sizePolicy().verticalPolicy(), QSizePolicy.Fixed)

        # 主窗体默认方向为自动识别（AUTO），支持切换至 Y 纵向并动态回传 work_layer
        self.assertEqual(win.current_direction(), "AUTO")
        win.height_spin.setValue(1.2)
        win.dot_spin.setValue(0.15)
        win.spacing_spin.setValue(0.2)
        win.direction_control.setCurrentIndex(2)
        win.btn_ok.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(len(captured), 1)
        self.assertEqual((captured[0].height, captured[0].dot_diameter, captured[0].spacing), (1.2, 0.15, 0.2))
        self.assertEqual(captured[0].direction, "Y")
        self.assertEqual(win._context.work_layer, "gbo")
        self.assertIn("gbo", win._header_subtitle_label.text())
        self._check_char_bar_feedback(win, captured, compact_size, controls, heights)

        # 上次成功参数已持久化记忆，新开窗自动回填
        reopened = self._track(CharEditWindow(_StubCharEditService()))
        self.assertEqual(_values(reopened), (1.2, 0.15, 0.2))
        self.assertEqual(reopened.current_direction(), "Y")

    def _check_char_bar_feedback(self, win, captured, compact_size, controls, heights):
        from PyQt5.QtWidgets import QApplication
        from xytd_cam.ui.tools.char_controls import _SelectionBar
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT

        # 进入右上角悬浮连续框选栏
        win.btn_select.click()
        bar = win._selection_bar
        self.assertIsInstance(bar, _SelectionBar)
        self.assertTrue(bar.isVisible())
        self.assertFalse(win.isVisible())
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.assertLessEqual(abs((geo.right() - bar.width() - 16) - bar.x()), 4)
            self.assertLessEqual(abs((geo.top() + 16) - bar.y()), 4)

        # 第 1 次连续执行成功：计数=1，同步层名 gto，不唤回主窗体
        bar.execute_button.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._done_count, 1)
        self.assertIn("已修正 1 组", bar.status_label.text())
        self.assertIn("gto", bar.layer_badge.text())
        self.assertTrue(bar.isVisible())
        self.assertFalse(win.isVisible())

        # 第 2 次失败：不弹弹窗、不递增计数、状态条提示失败
        bar.execute_button.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._done_count, 1)
        self.assertIn("上组失败", bar.status_label.text())
        self.assertTrue(bar.isVisible())
        self.assertFalse(win.isVisible())

        # 双主题切换：主窗体与悬浮框选栏均可正常刷新渲染
        mgr = get_theme_manager()
        try:
            mgr.apply_theme(THEME_DARK, persist=False)
            self.assertFalse(bar.grab().isNull())
            self.assertFalse(win.grab().isNull())
            # 第 3 次执行成功：计数=2，同步层名 gbo
            bar.execute_button.click()
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win._done_count, 2)
            self.assertIn("gbo", bar.layer_badge.text())
            # 完成退出：唤回主窗体且不额外下发请求
            before_count = len(captured)
            bar.cancel_button.click()
            QApplication.processEvents()
            self.assertEqual(len(captured), before_count)
            self.assertIsNone(win._selection_bar)
            self.assertTrue(win.isVisible())
            self.assertIn("共修正 2 组", win.status_label.text())
            self.assertTrue(win.result_card.isHidden())
            self.assertTrue(win.feedback_banner.isHidden())
            self.assertEqual(win.size(), compact_size)
            self.assertEqual([widget.height() for widget in controls], heights)
        finally:
            mgr.apply_theme(THEME_LIGHT, persist=False)
