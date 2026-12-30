"""删除重孔的离屏工单切换和二次确认回归。"""

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.contracts import DeleteDupHoleContext, DeleteDupHoleResult
from xytd_cam.ui.tools.delete_dup_hole_window import DeleteDupHoleWindow
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class DeleteDupHoleWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        self.service = Mock()
        self.first = DeleteDupHoleContext("JobA", "edit", ("edit", "pnl"), ("f01", "f02"))
        self.window = DeleteDupHoleWindow(self.service, self.first)
        self.window._on_toggle_layer("f01")

    def tearDown(self):
        from PyQt5.QtCore import QEvent
        from PyQt5.QtWidgets import QApplication
        try:
            self.window.close()
            self.window.deleteLater()
        except RuntimeError:
            pass
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_same_named_layer_does_not_follow_new_job(self):
        self.service.load_context.return_value = replace(self.first, job="JobB")
        self.window._on_refresh()
        self.assertTrue(self.window.wait_for_idle())
        self.assertEqual(self.window._context.job, "JobB")
        self.assertEqual(self.window._selected_layers(), ())
        self.assertFalse(self.window._rows["f01"].is_checked())
        self.assertFalse(self.window.btn_ok.isEnabled())

    def test_same_job_step_change_keeps_valid_selection_only(self):
        self.window._select_all()
        self.service.load_context.return_value = replace(self.first, step="pnl", layers=("f01", "f03"))
        self.window.step_combo.setCurrentText("pnl")
        self.assertTrue(self.window.wait_for_idle())
        self.assertEqual(self.window._selected_layers(), ("f01",))
        self.assertFalse(self.window._rows["f03"].is_checked())
        self.assertTrue(self.window.btn_ok.isEnabled())

    def test_changed_selection_during_confirmation_is_not_written(self):
        def change(*_args, **_kwargs):
            self.window._on_toggle_layer("f02")
            return True

        with patch("xytd_cam.ui.tools.delete_dup_hole_window.show_confirm_dialog", side_effect=change):
            self.window._on_run()
        self.service.run.assert_not_called()

    def test_job_change_at_minimum_width_in_both_themes(self):
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT, get_active_theme

        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, get_active_theme(), persist=False)
        self.window.resize(self.window.minimumSize())
        self.window.show()
        for theme, job in ((THEME_LIGHT, "JobB"), (THEME_DARK, "JobC")):
            manager.apply_theme(theme, persist=False)
            self.window._select_all()
            self.service.load_context.return_value = replace(self.first, job=job)
            self.window._on_refresh()
            self.assertTrue(self.window.wait_for_idle())
            self.app.processEvents()
            self.assertFalse(self.window.btn_ok.isEnabled())
            self.assertEqual(self.window.layer_list.horizontalScrollBar().maximum(), 0)
            label = self.window.count_label
            self.assertEqual(label.text(), "已选 0 / 2 层")
            self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))

    def test_confirmation_lists_exact_targets_and_cancellation_sends_nothing(self):
        with patch("xytd_cam.ui.tools.delete_dup_hole_window.show_confirm_dialog", return_value=False) as question:
            self.window._on_run()
        self.assertEqual(question.call_args.kwargs.get("tone"), "danger")
        self.assertEqual(question.call_args.kwargs.get("confirm_text"), "确认删除")
        self.assertEqual(question.call_args.kwargs.get("cancel_text"), "取消")
        prompt = question.call_args.args[2]
        for value in ("JobA", "edit", "f01", "不可撤销"):
            self.assertIn(value, prompt)
        self.assertNotIn("f02", prompt)
        self.service.run.assert_not_called()

    def test_empty_selection_shows_warn_banner_and_clears_on_select(self):
        self.window._clear_selection()
        with patch("xytd_cam.ui.tools.delete_dup_hole_window.shake_widget") as shake:
            self.window._on_run()
        shake.assert_called_once_with(self.window._layer_card)
        self.assertFalse(self.window.feedback_banner.isHidden())
        self.assertEqual(self.window.feedback_banner.level, "warn")
        self.assertIn("至少勾选", self.window.feedback_banner.label.text())
        self.window._on_toggle_layer("f01")
        self.assertTrue(self.window.feedback_banner.isHidden())

    def test_reload_failure_locks_stale_target_until_successful_refresh(self):
        self.service.load_context.side_effect = [RuntimeError("断管"), self.first]
        self.window._on_refresh()
        self.assertTrue(self.window.wait_for_idle())
        self.assertFalse(self.window.btn_ok.isEnabled())
        with patch("xytd_cam.ui.tools.delete_dup_hole_window.show_confirm_dialog", return_value=False) as prompt:
            self.window._on_run()
            prompt.assert_not_called()
        self.service.run.assert_not_called()
        self.window._on_refresh()
        self.assertTrue(self.window.wait_for_idle())
        self.assertEqual(self.window._selected_layers(), ())
        self.window._on_toggle_layer("f01")
        self.assertTrue(self.window.btn_ok.isEnabled())

    def test_unconfirmed_run_requires_manual_refresh(self):
        self.service.run.return_value = DeleteDupHoleResult(False, "edit", message="已执行删除重孔，恢复单位失败")
        with patch("xytd_cam.ui.tools.delete_dup_hole_window.show_confirm_dialog", return_value=True), \
                patch.object(self.window, "show_error") as error:
            self.window._on_run()
            self.assertTrue(self.window.wait_for_idle())
            self.assertFalse(self.window.btn_ok.isEnabled())
            self.assertTrue(self.window.feedback_banner.isHidden())
            self.window._on_run()
            self.assertTrue(self.window.wait_for_idle())
        self.service.run.assert_called_once()
        self.service.load_context.assert_not_called()
        self.assertIn("已执行删除重孔", error.call_args.args[1])

    def test_timeout_does_not_suggest_repeating_the_deletion(self):
        exc = RuntimeError("超时，请重试")
        exc.code = "timeout"
        self.service.run.side_effect = exc
        with patch("xytd_cam.ui.tools.delete_dup_hole_window.show_confirm_dialog", return_value=True), \
                patch.object(self.window, "show_error") as error:
            self.window._on_run()
            self.assertTrue(self.window.wait_for_idle())
        message = error.call_args.args[1]
        self.assertNotIn("重试", message)
        self.assertRegex(message, "JobA.*edit.*f01")
        self.assertIn("核对", message)
        self.assertFalse(self.window.btn_ok.isEnabled())

    def test_no_drill_badge_count_active_and_local_sync_refresh(self):
        row = self.window._rows["f01"]
        self.assertFalse(hasattr(row, "drill_badge"))
        self.assertEqual(row.badges(), (("参与检查", "brand"),))
        self.assertEqual(self.window.count_label.property("badge"), "countActive")
        self.window._clear_selection()
        self.assertEqual(row.badges(), (("不参与", "monoNeutral"),))
        self.assertEqual(self.window.count_label.property("badge"), "count")
        self.window._on_toggle_layer("f01")
        self.assertEqual(self.window.count_label.property("badge"), "countActive")

        # 同层集合刷新时复用现有行对象，不闪白销毁重建
        before_rows = dict(self.window._rows)
        self.service.load_context.return_value = self.first
        self.window._on_refresh()
        self.assertTrue(self.window.wait_for_idle())
        self.assertIs(self.window._rows["f01"], before_rows["f01"])
        self.assertIs(self.window._rows["f02"], before_rows["f02"])
        self.assertEqual(self.window._selected_layers(), ("f01",))

        # 层集合变更时正常重建
        self.service.load_context.return_value = replace(self.first, layers=("f01", "f03"))
        self.window._on_refresh()
        self.assertTrue(self.window.wait_for_idle())
        self.assertEqual(tuple(self.window._rows.keys()), ("f01", "f03"))
        self.assertEqual(self.window._selected_layers(), ("f01",))
