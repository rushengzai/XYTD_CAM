"""多工单启动的选择、取消、代次和线程边界。"""

import os
import uuid
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtTest import QTest

from xytd_cam.core.job_scope import JobChoiceRequired
from xytd_cam.core.rpc_bridge import RpcServiceProxy
from xytd_cam.ui.dock.dock_job_picker import JobPickerDialog
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class _Proxy(RpcServiceProxy):
    options = (("a", ("edit", "pnl")), ("b", ("pnl",)))

    def __init__(self):
        self.events = []
        self.choice = None
        self.automatic = False

    def _job_options(self):
        self.events.append(("query", threading.get_ident()))
        return () if self.automatic else self.options

    def _choose_job(self, job, step):
        self.choice = job, step
        self.events.append(("choose", threading.get_ident()))

    def load_context(self):
        self.events.append(("load", threading.get_ident()))
        if self.automatic and self.choice is None:
            raise JobChoiceRequired(self.options)
        job, step = self.choice or ("single", "edit")
        return SimpleNamespace(job=job, step=step, ready=True, work_layer="gtl")

    def run(self, request):
        self.events.append(("run", (request.job, request.step)))
        return SimpleNamespace(ok=True, message="完成")


class JobPickerTests(unittest.TestCase):
    def setUp(self):
        cache = Path(".pytest_cache")
        cache.mkdir(exist_ok=True)
        prefs = cache.resolve() / f"picker-{uuid.uuid4().hex}.json"
        self.addCleanup(prefs.unlink, missing_ok=True)
        self.enterContext(patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(prefs)}))
        self.app = ensure_qt_app()
        self.service = _Proxy()
        dock_service = _PreviewDockService()
        self.factory = dock_service.create_tool_service = Mock(return_value=self.service)
        self.dock = DockWindow(dock_service, preview_mode=True)
        self.report = self.enterContext(patch("xytd_cam.ui.dock.dock_status.record"))

    def tearDown(self):
        self.dock.close()
        self.app.processEvents()
        for window in (self.dock.floating_ball, self.dock):
            window.deleteLater()
            self.app.sendPostedEvents(window, QEvent.DeferredDelete)

    def _open(self, name="select_pad"):
        self.dock._on_click_tool(self.dock._tools_by_id[name])
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            self.app.processEvents()
            for picker in self.dock.findChildren(JobPickerDialog):
                if picker.isVisible():
                    self.app.processEvents()
                    return picker
            time.sleep(0.005)
        self.fail("未显示工单选择窗口")

    def test_explicit_selection_resets_step_and_runs_once(self):
        main = threading.get_ident()
        picker = self._open()
        self.assertFalse(picker.job_combo.isEditable())
        self.assertFalse(picker.step_combo.isEditable())
        self.assertEqual(picker.job_combo.currentIndex(), -1)
        self.assertFalse(picker.btn_ok.isEnabled())
        self.assertIn("执行", picker.btn_ok.text())
        picker.job_combo.setCurrentIndex(0)
        picker.step_combo.setCurrentText("pnl")
        self.assertTrue(picker.btn_ok.isEnabled())
        picker.job_combo.setCurrentIndex(1)
        self.assertEqual(picker.step_combo.currentIndex(), -1)
        self.assertFalse(picker.btn_ok.isEnabled())
        picker._confirm()
        self.assertTrue(picker.isVisible())
        picker.step_combo.setCurrentIndex(0)
        picker.step_combo.setFocus()
        QTest.keyClick(picker.step_combo, Qt.Key_Return)
        self.assertIsNone(self.service.choice)
        picker.btn_ok.click()
        self.assertTrue(self.dock.wait_for_launches())
        self.factory.assert_called_once_with("select_pad")
        self.assertEqual([name for name, _ in self.service.events], ["query", "choose", "load", "run"])
        self.assertNotEqual(self.service.events[0][1], main)
        self.assertEqual(self.service.events[1][1], main)
        self.assertNotEqual(self.service.events[2][1], main)
        self.assertEqual(self.service.events[3][1], ("b", "pnl"))
        self.report.assert_not_called()

    def test_cancel_releases_loading_and_skeleton_without_failure(self):
        picker = self._open("output_drl")
        self.assertFalse(self.dock._skeleton_timers)
        QTest.qWait(self.dock._skeleton_delay_ms + 50)
        self.assertTrue(picker.isVisible())
        self.assertFalse(self.dock._skeleton_windows)
        self.dock._on_click_tool(self.dock._tools_by_id["output_drl"])
        self.factory.assert_called_once()
        picker.btn_cancel.click()
        self.assertTrue(self.dock.wait_for_launches())
        self.assertEqual(len(self.service.events), 1)
        self.assertFalse(self.dock._skeleton_windows)
        self.assertFalse(self.dock._launch_tasks)
        self.report.assert_not_called()

    def test_cancelled_launch_cannot_resume_from_old_picker(self):
        picker = self._open()
        picker.job_combo.setCurrentIndex(0)
        picker.step_combo.setCurrentIndex(0)
        self.dock._on_skeleton_cancelled("select_pad")
        picker.btn_ok.click()
        self.assertIsNone(self.service.choice)
        self.assertEqual(len(self.service.events), 1)

    def test_dock_close_cancels_picker(self):
        picker = self._open()
        self.dock.close()
        self.assertFalse(picker.isVisible())
        self.assertEqual(len(self.service.events), 1)
        self.report.assert_not_called()

    def test_stale_choice_failure_never_falls_back_to_default(self):
        picker = self._open("output_drl")
        self.assertFalse(self.dock._skeleton_windows)
        self.service._choose_job = Mock(side_effect=RuntimeError("目标已关闭"))
        picker.job_combo.setCurrentIndex(0)
        picker.step_combo.setCurrentIndex(1)
        picker.btn_ok.click()
        self.assertTrue(self.dock.wait_for_launches())
        self.assertTrue(self.dock._skeleton_windows["output_drl"].is_error)
        self.assertTrue(self.dock._skeleton_windows["output_drl"].isVisible())
        self.assertFalse(self.dock._skeleton_timers)
        self.service._choose_job.assert_called_once_with("a", "pnl")
        self.assertEqual(len(self.service.events), 1)
        self.report.assert_called_once()

    def test_confirm_restarts_delay_and_slow_failure_reuses_skeleton(self):
        release = threading.Event()

        def load():
            release.wait(5)
            raise RuntimeError("读取工单失败")

        self.service.load_context = load
        picker = self._open("output_drl")
        picker.job_combo.setCurrentIndex(0)
        picker.step_combo.setCurrentIndex(1)
        try:
            picker.btn_ok.click()
            self.assertFalse(self.dock._skeleton_windows)
            timer = self.dock._skeleton_timers["output_drl"]
            self.assertTrue(timer.isActive())
            self.assertEqual(timer.interval(), 180)
            deadline = time.monotonic() + 3
            while not self.dock._skeleton_windows and time.monotonic() < deadline:
                QTest.qWait(10)
            skeleton = self.dock._skeleton_windows["output_drl"]
            self.assertTrue(skeleton.isVisible())
            self.assertFalse(skeleton.is_error)
        finally:
            release.set()
        self.assertTrue(self.dock.wait_for_launches())
        self.assertIs(self.dock._skeleton_windows["output_drl"], skeleton)
        self.assertTrue(skeleton.is_error)
        self.assertFalse(self.dock._skeleton_timers)
        self.report.assert_called_once()

    def test_closing_skeleton_while_choosing_cancels_dialog(self):
        self.dock._skeleton_delay_ms = 0
        picker = self._open("output_drl")
        self.dock._skeleton_windows["output_drl"].close()
        self.assertFalse(picker.isVisible())
        self.assertFalse(self.dock._loading_tools)
        self.assertEqual(len(self.service.events), 1)
        self.report.assert_not_called()

    def test_automatic_location_falls_back_and_runs_only_explicit_target(self):
        self.service.automatic = True
        picker = self._open()
        self.assertEqual([name for name, _ in self.service.events], ["query", "load"])
        self.assertEqual(picker.job_combo.currentIndex(), -1)
        picker.job_combo.setCurrentIndex(1)
        self.assertFalse(picker.btn_ok.isEnabled())
        picker.step_combo.setCurrentIndex(0)
        picker.btn_ok.click()
        self.assertTrue(self.dock.wait_for_launches())
        self.factory.assert_called_once_with("select_pad")
        self.assertEqual([name for name, _ in self.service.events], ["query", "load", "choose", "load", "run"])
        self.assertEqual(self.service.events[-1], ("run", ("b", "pnl")))
        self.report.assert_not_called()

    def test_cancel_after_automatic_location_failure_never_dispatches(self):
        self.service.automatic = True
        picker = self._open()
        picker.btn_cancel.click()
        self.assertTrue(self.dock.wait_for_launches())
        self.assertFalse(self.dock._launch_tasks)
        self.assertIsNone(self.service.choice)
        self.assertEqual([name for name, _ in self.service.events], ["query", "load"])
        self.report.assert_not_called()

    def test_business_failure_does_not_offer_selection_or_repeat(self):
        self.service.options = ()
        self.service.run = Mock(side_effect=RuntimeError("执行期间图层已改变"))
        self.dock._on_click_tool(self.dock._tools_by_id["select_pad"])
        self.assertTrue(self.dock.wait_for_launches())
        self.service.run.assert_called_once()
        self.assertFalse(self.dock.findChildren(JobPickerDialog))
        self.report.assert_called_once()

    def _target_picker(self):
        self.dock.context_strip.click()
        for _ in range(200):
            QTest.qWait(5)
            for picker in self.dock.findChildren(JobPickerDialog):
                if picker.isVisible():
                    return picker
        self.fail("目标选择窗未打开")

    def test_async_lock_bypasses_launch_picker_and_restores_auto(self):
        main = threading.get_ident()
        reads = []

        def query():
            reads.append(threading.get_ident())
            return self.service.options, ("a", "edit")

        self.dock._service.list_open_targets = query
        self.service._lock_target = Mock(side_effect=self.service._choose_job)
        picker = self._target_picker()
        self.assertNotEqual(reads, [main])
        self.assertEqual(picker.step_combo.currentText(), "edit")
        picker.job_combo.setCurrentText("b")
        picker.step_combo.setCurrentText("pnl")
        picker.btn_ok.click()
        self.assertEqual(self.dock._locked_target, ("b", "pnl"))
        self.assertNotIn("pnl", str(self.dock._build_prefs_payload()))
        self.dock._on_click_tool(self.dock._tools_by_id["select_pad"])
        self.assertTrue(self.dock.wait_for_launches())
        self.service._lock_target.assert_called_once_with("b", "pnl")
        self.assertEqual([e[0] for e in self.service.events], ["choose", "load", "run"])
        self._target_picker().reject()
        self.assertEqual(self.dock._locked_target, ("b", "pnl"))
        self._target_picker().btn_cancel.click()
        self.assertIsNone(self.dock._locked_target)
        self.assertEqual(self.dock.ctx_summary.text(), "A · EDIT")

    def test_offline_target_query_keeps_lock_and_allows_immediate_unlock(self):
        self.dock._locked_target = ("b", "pnl")
        self.dock._refresh_target_strip()
        self.dock._service.list_open_targets = Mock(side_effect=RuntimeError("未连接"))
        self.dock.context_strip.click()
        for _ in range(200):
            QTest.qWait(5)
            if self.dock._target_query is None:
                break
        self.assertIn("未连接", self.dock.feedback_label.text())
        self.assertEqual(self.dock._locked_target, ("b", "pnl"))
        self.dock.btn_unlock.click()
        self.assertIsNone(self.dock._locked_target)
        self.assertFalse(self.dock.findChildren(JobPickerDialog))

    def test_single_job_bypasses_picker(self):
        self.service.options = ()
        self.dock._on_click_tool(self.dock._tools_by_id["select_pad"])
        self.assertTrue(self.dock.wait_for_launches())
        self.assertEqual([name for name, _ in self.service.events], ["query", "load", "run"])
        self.assertFalse(self.dock.findChildren(JobPickerDialog))
