"""原稿、单只线检只在本窗口确实定位后清理选中。"""

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.ui.contracts import (
    LineCheckContext, LineCheckLocateResult, LineCheckPlace, LineCheckResult, LineFinding,
)
from xytd_cam.ui.line_check_window import LineCheckWindow
from xytd_cam.ui.window_utils import ensure_qt_app


class LineCheckOwnershipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        self.service = Mock()
        self.ctx = LineCheckContext("job", "edit", ("edit", "orig"), ("gtl",))
        self.service.locate.return_value = LineCheckLocateResult(True, "已选中")
        # 在测试线程中同步执行关窗任务，使断言不依赖后台线程调度。
        thread_patch = patch("xytd_cam.ui.line_check_window.threading")
        worker = thread_patch.start()
        self.addCleanup(thread_patch.stop)
        worker.Thread.side_effect = lambda **opts: Mock(start=opts["target"])

    def run_check(self, *, origin=False, native=False):
        ctx = replace(self.ctx, step="orig") if origin else self.ctx
        place = LineCheckPlace("Circuit to circuit", "gtl", "1", "2", int(native),
                               job=ctx.job, step=ctx.step, size_mm="0.064")
        item = LineFinding("spacing", "c2c", place, "Genesis + 几何验证" if native else "几何")
        self.service.run.return_value = LineCheckResult(
            True, ctx.step, ctx.layers, "0.064", 1, spacing_place=place, findings=(item,))
        dlg = LineCheckWindow(self.service, ctx, origin=origin)
        self.addCleanup(dlg.close)
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertTrue(dlg.btn_view_spacing.isEnabled())
        return dlg

    def test_geometric_spacing_alone_does_not_own_any_selection(self):
        for origin in (False, True):
            with self.subTest(origin=origin):
                self.run_check(origin=origin).close()
                self.service.close_results.assert_not_called()

    def test_unlocated_native_results_are_unloaded_without_clearing_selection(self):
        self.run_check(native=True).close()
        self.service.close_results.assert_called_once_with("job", "edit", clear_markers=False)

    def test_located_geometric_result_is_released_only_on_accepted_close(self):
        dlg = self.run_check()
        dlg._on_locate("spacing")
        self.assertTrue(dlg.wait_for_idle())
        dlg._set_busy(True)
        self.assertFalse(dlg.close())
        self.service.close_results.assert_not_called()
        dlg._set_busy(False)
        dlg.close()
        self.service.close_results.assert_called_once_with("job", "edit")

    def test_switching_step_invalidates_marker_ownership(self):
        dlg = self.run_check(native=True)
        dlg._on_locate("spacing")
        self.assertTrue(dlg.wait_for_idle())
        self.service.load_context.return_value = replace(self.ctx, step="orig")
        dlg.step_combo.setCurrentText("orig")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._current_step(), "orig")
        dlg.close()
        self.service.close_results.assert_not_called()

    def test_same_net_limit_renders_as_info_hint_without_process_error(self):
        place = LineCheckPlace("l2l", "gtl", "1.2000", "3.4000", job="job", step="edit", size_mm="0.018300000")
        self.service.run.return_value = LineCheckResult(
            True, "edit", ("gtl",), "0.120", 1, "0.200", 1,
            spacing_place=LineCheckPlace("c2c", "gtl", "5.0000", "6.0000", 0, "job", "edit", "0.120"),
            width_place=LineCheckPlace("r8", "gtl", "5.0000", "6.0000", 0, "job", "edit", "0.200"),
            findings=(LineFinding("same_limit", "l2l", place, "自主几何"),),
            states=("检查通过", "同网提示"),
            warning_banner="检查通过 · 同网提示",
            warning_level="info",
        )
        dlg = LineCheckWindow(self.service, self.ctx)
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._alert_level, "info")
        self.assertIn("检查通过 · 同网提示", dlg._alert_text)
        self.assertIn("同网提示 1 处", dlg._alert_text)
        self.assertIn("same_limit", dlg._groups)
        dlg.close()
