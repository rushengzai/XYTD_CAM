import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent
from PyQt5.QtWidgets import QApplication

from xytd_cam.contracts import LayerMeta, OriginContext, OriginResult
from xytd_cam.ui.tools.origin_window import OriginWindow, _OUTLINES, _TITLES
from xytd_cam.ui.theme.tokens import build_app_stylesheet, get_active_theme, set_active_theme


class OriginWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ctx = OriginContext(
            "job", "NET", ("NET", "PCS"), (
                LayerMeta("gko"), LayerMeta("customer-outline"),
                LayerMeta("top.art", "board", "signal", "top"),
                LayerMeta("mid", "board", "mixed", "inner"),
                LayerMeta("bot", "board", "signal", "bottom"),
                LayerMeta("top+++"), LayerMeta("bot+++"), LayerMeta("mid++++"),
            ), "gko", "PCS",
        )
        self.service = Mock()
        self.service.load_context.return_value = self.ctx
        self.preview = OriginResult(True, "检查完成", token="v1",
                                    segments=((0, 0, 5, 1),), old_segments=((0, 1, 5, 1),))
        self.service.preview.return_value = self.preview
        self.service.run.return_value = OriginResult(True, "完成")
        self.service.locate.return_value = OriginResult(True, "已定位")
        self.progress = {}
        self.addCleanup(_OUTLINES.clear)

    def window(self, action):
        window = OriginWindow(self.service, self.ctx, action=action, progress=self.progress)
        self.addCleanup(window.close)
        self.assertTrue(window.wait_for_idle())
        return window

    def click(self, window):
        window.btn_ok.click()
        self.assertTrue(window.wait_for_idle())

    def test_profile_recheck_in_same_window_never_sends_old_completion(self):
        self.service.run.return_value = OriginResult(True, "完成", completed=("build_profile",))
        window = self.window("build_profile")
        self.click(window)
        self.service.run.assert_called_once()
        self.service.preview.return_value = replace(self.preview, token="new", requires_confirmation=True)
        self.click(window)
        self.assertEqual(self.service.preview.call_args.args[0].completed, ())
        with patch("xytd_cam.ui.tools.origin_window.show_confirm_dialog", return_value=False) as question:
            self.click(window)
            question.assert_called_once()
        self.service.run.assert_called_once()

    def test_narrow_screens_and_both_themes(self):
        self.addCleanup(set_active_theme, get_active_theme())
        self.service.preview.return_value = replace(self.preview, dx=-1234.5678, dy=2025.901234)
        for theme in ("light", "dark"):
            set_active_theme(theme)
            for action in _TITLES:
                with self.subTest(theme=theme, action=action):
                    window = self.window(action)
                    window.setStyleSheet(build_app_stylesheet(theme=theme))
                    width = 680 if window.diagram or action == "construct_pads" else 624
                    window.resize(width, window.height())
                    window.show()
                    self.app.processEvents()
                    self.assertLessEqual(window.minimumSizeHint().width(), width)
                    self.assertGreaterEqual(window.btn_ok.width(), window.btn_ok.sizeHint().width())
                    self.assertFalse(window.grab().isNull())
                    if action in ("prepare_origin", "zero_point"):
                        self.assertEqual(window.width(), width)
                        stages = window._request().stages or (action,)
                        self.service.run.return_value = replace(self.service.preview.return_value, completed=stages)
                        self.click(window)
                        self.app.processEvents()
                        self.app.sendPostedEvents(None, QEvent.LayoutRequest)
                        self.assertLessEqual(window.minimumSizeHint().width(), width)
                        self.assertEqual(window.width(), width)
                        self.assertIn("-1234.567800", window.offset.text())
                        self.assertIn("+2025.901234", window.offset.text())
                        offset = window.offset
                        self.assertGreaterEqual(offset.height(), offset.heightForWidth(offset.width()))
                        for toggle in window._stages.values():
                            title = toggle._title
                            self.assertNotIn("✓", title.text())
                            self.assertGreaterEqual(title.width(), title.fontMetrics().horizontalAdvance(title.text()))
                            self.assertEqual(toggle.state_badge.text(), "已完成")
                            self.assertEqual(toggle.state_badge.property("badge"), "board")
                            self.assertGreaterEqual(
                                toggle.state_badge.width(),
                                toggle.state_badge.fontMetrics().horizontalAdvance(toggle.state_badge.text()),
                            )
                    window.close()

    def test_blank_role_does_not_silently_pick_first_step(self):
        self.ctx = replace(self.ctx, step="")
        window = self.window("zero_point")
        self.assertEqual(window.current_step(), "")
        self.assertFalse(window.btn_ok.isEnabled())
        self.service.preview.assert_not_called()

    def test_outline_memory_and_stage_preview(self):
        window = self.window("zero_point")
        self.assertEqual(window.outline_combo.currentText(), "gko")
        window.outline_combo.setCurrentText("customer-outline")
        window.wait_for_idle()
        combined = self.window("prepare_origin")
        self.assertEqual(combined.outline_combo.currentText(), "customer-outline")
        request = self.service.preview.call_args.args[0]
        self.assertEqual(request.outline, "customer-outline")
        self.assertEqual(request.stages, ("tidy_outline", "zero_point", "build_profile"))
        self.assertEqual(combined.diagram.bounds, (0, 0, 5, 1))
        self.ctx = replace(self.ctx, step="PCS")
        self.assertEqual(self.window("prepare_origin").outline_combo.currentText(), "gko")
        self.ctx = replace(self.ctx, step="NET")
        self.ctx = replace(self.ctx, job="other")
        self.assertEqual(self.window("build_profile").outline_combo.currentText(), "gko")

    def test_preview_marks_real_bottom_vertex_and_zero_after_move(self):
        self.service.preview.return_value = replace(
            self.preview, dx=-5, dy=0, segments=((5, 0, 9, 6), (9, 6, 0, 6), (0, 6, 5, 0)),
            old_segments=((-10, -3, 1, -3),))
        window = self.window("prepare_origin")
        self.assertEqual(window.diagram.anchor, (5, 0))
        self.assertEqual(window.diagram.bounds, (-10, -3, 9, 6))
        self.service.run.return_value = replace(
            self.service.preview.return_value, completed=window._request().stages,
            segments=((0, 0, 4, 6), (4, 6, -5, 6), (-5, 6, 0, 0)), old_segments=())
        self.click(window)
        self.assertEqual(window.diagram.anchor, (0, 0))
        self.assertEqual(window.diagram.bounds, (-5, 0, 4, 6))
        self.assertIsNone(self.window("build_profile").diagram.anchor)

    def test_resume_and_locate(self):
        window = self.window("prepare_origin")
        done = ("tidy_outline",)
        self.service.run.return_value = replace(self.preview, ok=False, message="需修复", token="x",
                                                completed=done, issues=("缺口", "交叉"), points=((1, 2), (3, 4)))
        self.click(window)
        self.assertFalse(window._stages["tidy_outline"].isEnabled())
        self.assertTrue(window._stages["zero_point"].isEnabled())
        self.assertIsNone(window.diagram.anchor)
        self.assertEqual(window.btn_ok.text(), "重新检查并继续")
        self.assertEqual(window.offset.text(), "")
        window.next.click()
        self.assertTrue(window.wait_for_idle())
        located = self.service.locate.call_args.args[0]
        self.assertEqual((located.index, located.completed, located.token), (1, done, "x"))
        self.service.preview.return_value = replace(self.preview, completed=done, token="fixed", dx=-12, dy=-8)
        self.click(window)
        self.assertEqual(self.service.preview.call_args.args[0].completed, done)
        self.assertEqual(self.service.preview.call_args.args[0].token, "")
        self.assertEqual(self.service.run.call_count, 1)
        self.assertIn("-12.000000", window.offset.text())
        self.service.run.return_value = replace(self.preview, completed=window._request().stages,
                                                segments=((0, 0, 5, 1),), old_segments=(), dx=-12, dy=-8)
        self.click(window)
        self.assertEqual(self.service.run.call_args.args[0].completed, done)
        self.assertEqual(self.service.run.call_args.args[0].token, "fixed")
        self.assertEqual(window.diagram.bounds, (0, 0, 5, 1))
        self.assertIn("-12.000000", window.offset.text())

    def test_recheck_reopens_tidy_after_outline_repair(self):
        window = self.window("prepare_origin")
        self.service.run.return_value = OriginResult(False, "待修复", token="paused", completed=("tidy_outline",))
        self.click(window)
        self.service.preview.return_value = replace(self.preview, token="replan", completed=())
        self.click(window)
        self.assertEqual(self.service.run.call_count, 1)
        self.assertTrue(window._stages["tidy_outline"].isEnabled())
        self.assertTrue(window._stages["tidy_outline"].is_checked())
        self.click(window)
        request = self.service.run.call_args.args[0]
        self.assertEqual(request.completed, ())
        self.assertEqual(request.stages, ("tidy_outline", "zero_point", "build_profile"))
        self.assertEqual(request.token, "replan")

    def test_reopen_resumes_checked_stages_with_fresh_preview_and_confirmation(self):
        window = self.window("prepare_origin")
        window.outline_combo.setCurrentText("customer-outline")
        self.assertTrue(window.wait_for_idle())
        window._stages["build_profile"]._trigger_toggle()
        self.assertTrue(window.wait_for_idle())
        done = ("tidy_outline",)
        self.service.run.return_value = OriginResult(False, "有缺口", token="old", completed=done)
        self.click(window)
        window.close()
        _OUTLINES.clear()
        saved = self.progress["job", "net"]
        self.assertEqual((saved.completed, saved.token, saved.confirmed), (done, "", False))

        self.service = Mock()
        self.service.load_context.return_value = replace(self.ctx, job="JOB", step="net", steps=("net", "PCS"))
        self.service.preview.return_value = replace(
            self.preview, token="fresh", completed=done, requires_confirmation=True)
        reopened = OriginWindow(self.service, action="prepare_origin", progress=self.progress)
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.wait_for_idle())
        self.service.load_context.assert_called_once_with(resume_keys=(("job", "net"),))
        check = self.service.preview.call_args.args[0]
        self.assertEqual((check.job, check.step, check.outline), ("JOB", "net", "customer-outline"))
        self.assertEqual(check.stages, ("tidy_outline", "zero_point"))
        self.assertEqual((check.completed, check.token, check.confirmed), (done, "", False))
        self.assertFalse(reopened._stages["tidy_outline"].isEnabled())
        self.assertIn("图形归零", reopened.status_label.text())
        self.assertEqual(reopened.btn_ok.text(), "继续执行")
        with patch("xytd_cam.ui.tools.origin_window.show_confirm_dialog", return_value=False):
            self.click(reopened)
        self.service.run.assert_not_called()
        self.service.run.return_value = OriginResult(True, "已完成", completed=check.stages)
        with patch("xytd_cam.ui.tools.origin_window.show_confirm_dialog", return_value=True):
            self.click(reopened)
        self.service.run.assert_called_once_with(replace(check, token="fresh", confirmed=True))
        self.assertEqual(self.progress, {})
        self.assertFalse(reopened.btn_ok.isEnabled())

    def test_step_switch_refresh_and_repair_update_only_the_matching_progress(self):
        window = self.window("prepare_origin")
        done = ("tidy_outline",)
        self.service.run.return_value = OriginResult(False, "待修复", completed=done)
        self.click(window)
        self.service.load_context.return_value = replace(self.ctx, step="PCS")
        window.step_combo.setCurrentText("PCS")
        self.assertTrue(window.wait_for_idle())
        self.assertEqual(self.service.preview.call_args.args[0].completed, ())
        window._stages["zero_point"]._trigger_toggle()
        self.assertTrue(window.wait_for_idle())
        self.service.load_context.return_value = self.ctx
        window.step_combo.setCurrentText("NET")
        self.assertTrue(window.wait_for_idle())
        # 后端发现修复后的线宽需要重新整理，退回的步骤也要记入下次进度。
        self.assertEqual(self.service.preview.call_args.args[0].completed, done)
        self.assertEqual(self.progress["job", "net"].completed, ())
        self.assertTrue(window._stages["tidy_outline"].isEnabled())
        self.assertTrue(window._stages["zero_point"].is_checked())
        window.btn_refresh.click()
        self.assertTrue(window.wait_for_idle())
        self.assertEqual(self.service.preview.call_args.args[0].completed, ())
        window.btn_restart.click()
        self.assertTrue(window.wait_for_idle())
        self.assertEqual(set(self.progress), {("job", "pcs")})
        self.assertEqual(self.progress["job", "pcs"].stages, ("tidy_outline", "build_profile"))
        self.ctx = replace(self.ctx, job="other", step="PCS")
        self.assertTrue(self.window("prepare_origin")._stages["zero_point"].is_checked())
        self.assertEqual(self.service.run.call_count, 1)

    def test_missing_outline_does_not_apply_progress_to_another_layer(self):
        window = self.window("prepare_origin")
        window.outline_combo.setCurrentText("customer-outline")
        self.assertTrue(window.wait_for_idle())
        self.service.run.return_value = OriginResult(False, "待修复", completed=("tidy_outline",))
        self.click(window)
        window.close()
        self.ctx = replace(self.ctx, layers=self.ctx.layers[:1])
        self.service.preview.reset_mock()
        reopened = self.window("prepare_origin")
        self.service.preview.assert_not_called()
        self.assertFalse(reopened.btn_ok.isEnabled())
        self.assertIn("已不存在", reopened.banner.label.text())
        self.assertEqual(self.progress, {})
        reopened.outline_combo.setCurrentText("gko")
        self.assertTrue(reopened.wait_for_idle())
        self.assertEqual(self.service.preview.call_args.args[0].completed, ())

    def test_stale_and_restart_require_fresh_checks_without_writing(self):
        window = self.window("prepare_origin")
        done = ("tidy_outline",)
        self.service.run.return_value = OriginResult(False, "待修复", completed=done)
        self.click(window)
        window.close()
        self.service.preview.return_value = OriginResult(False, "已变化", stale=True)
        reopened = self.window("prepare_origin")
        self.assertIn("已变化", reopened.banner.label.text())
        self.assertEqual(self.progress["job", "net"].completed, done)
        self.assertEqual(reopened._request().token, "")
        self.service.preview.return_value = replace(self.preview, token="new")
        reopened.btn_restart.click()
        self.assertTrue(reopened.wait_for_idle())
        self.assertEqual(self.progress, {})
        self.assertEqual(self.service.preview.call_args.args[0].completed, ())
        self.assertEqual(reopened._request().token, "new")
        self.assertEqual(self.service.run.call_count, 1)

    def test_conflicting_active_step_waits_for_manual_selection_before_restore(self):
        self.service.preview.return_value = OriginResult(False, "选区无效")
        window = self.window("prepare_origin")
        window._stages["zero_point"]._trigger_toggle()
        self.assertTrue(window.wait_for_idle())
        window.close()
        self.ctx = replace(self.ctx, step="", error_message="请选择要处理的 Step。")
        self.service.preview.reset_mock()
        reopened = self.window("prepare_origin")
        self.service.preview.assert_not_called()
        self.assertEqual(reopened.current_step(), "")
        self.assertFalse(reopened.btn_ok.isEnabled())
        self.service.preview.return_value = self.preview
        reopened.step_combo.setCurrentText("NET")
        self.assertTrue(reopened.wait_for_idle())
        check = self.service.preview.call_args.args[0]
        self.assertEqual(check.stages, ("tidy_outline", "build_profile"))
        self.assertEqual(check.completed, ())
        self.assertIn("已恢复", reopened.status_label.text())
        self.service.run.assert_not_called()

    def test_resume_controls_fit_both_themes_at_minimum_width(self):
        self.addCleanup(set_active_theme, get_active_theme())
        done = ("tidy_outline", "zero_point")
        window = self.window("prepare_origin")
        self.service.run.return_value = OriginResult(False, "建立失败", completed=done)
        self.click(window)
        window.close()
        self.service.preview.return_value = replace(self.preview, completed=done)
        for theme in ("light", "dark"):
            set_active_theme(theme)
            reopened = self.window("prepare_origin")
            reopened.setStyleSheet(build_app_stylesheet(theme=theme))
            reopened.resize(680, reopened.height())
            reopened.show()
            self.app.processEvents()
            self.assertEqual(reopened.width(), 680)
            self.assertIn("建立 Profile", reopened.status_label.text())
            for widget in (reopened.btn_restart, reopened.btn_ok, reopened.status_label):
                self.assertTrue(widget.isVisible())
                self.assertGreaterEqual(widget.width(), widget.fontMetrics().horizontalAdvance(widget.text()))
            reopened.close()

    def test_failed_locate_requires_fresh_preview(self):
        self.service.preview.return_value = replace(self.preview, issues=("缺口",), points=((1, 2),))
        window = self.window("prepare_origin")
        self.service.locate.return_value = OriginResult(False, "位置已变化")
        window.position.click()
        self.assertTrue(window.wait_for_idle())
        self.assertTrue(window.position.isHidden())
        self.assertIsNone(window.diagram.marker)
        self.service.preview.return_value = replace(self.preview, token="v2")
        self.click(window)
        self.assertEqual(self.service.preview.call_count, 2)
        self.service.run.assert_not_called()
        self.click(window)
        self.assertEqual(self.service.run.call_args.args[0].token, "v2")

    def test_stale_does_not_retry_in_loop(self):
        self.service.preview.return_value = OriginResult(False, "已变化", stale=True)
        window = self.window("zero_point")
        self.assertEqual(self.service.preview.call_count, 1)
        self.assertIn("变化", window.banner.label.text())

    def test_pad_differences_only_allow_recheck(self):
        window = self.window("construct_pads")
        self.service.preview.return_value = replace(self.preview, count=2)
        self.click(window)
        self.assertEqual(self.service.preview.call_args.args[0].layers, ("top.art", "bot"))
        self.assertEqual(window.btn_ok.text(), "重新检查")
        self.click(window)
        self.assertEqual(self.service.preview.call_count, 2)
        self.service.run.assert_not_called()

    def test_no_new_pads_only_allows_recheck(self):
        window = self.window("construct_pads")
        self.click(window)
        self.assertEqual(window.diff.text(), "无新增 PAD")
        self.click(window)
        self.service.run.assert_not_called()

    def test_added_pad_count_survives_rpc_and_controls_button(self):
        from xytd_cam.core.rpc_codec import decode_value, encode_value
        result = replace(self.preview, added_pads=12)
        self.service.preview.return_value = decode_value(encode_value(result))
        self.service.run.return_value = result
        window = self.window("construct_pads")
        self.click(window)
        self.assertEqual(window.btn_ok.text(), "写回 12 个")
        self.click(window)
        self.assertEqual(window.diff.text(), "已写回 12 个 PAD")

    def test_copy_blocks_existing_pcs(self):
        self.ctx = replace(self.ctx, target_exists=True)
        window = self.window("copy_edit")
        self.assertEqual(window.destination.text(), "PCS")
        self.assertFalse(window.btn_ok.isEnabled())

    def test_copy_warns_only_for_verified_differences_and_blocks_retry(self):
        from xytd_cam.core.rpc_codec import decode_value, encode_value
        detail = "PCS/1-1-.txt 图元数量变化，预期 2，实际 1。"
        warning = OriginResult(False, "单片 PCS 已创建，数据校验存在差异，未自动打开。\n" + detail,
                               issues=(detail,))
        for result, level in ((warning, "warn"), (OriginResult(False, "单片创建未确认"), "danger")):
            with self.subTest(level=level):
                self.service.run.return_value = decode_value(encode_value(result))
                window = self.window("copy_edit")
                self.click(window)
                self.assertEqual(window.banner.level, level)
                self.assertEqual(window.banner.label.text(), result.message)
                self.assertFalse(window.btn_ok.isEnabled())
                if result.issues:
                    self.assertIn("勿重复创建", window.status_label.text())

    def test_copy_long_coordinate_warning_fits_narrow_window(self):
        detail = ("PCS/1-1-1-1-1-1-1-1-1-1-1-1-1-.txt 图元 102465 (L) 无法一一匹配，"
                  "坐标项 4 预期 -1135.000000000，最近候选 -1135.001000000，"
                  "最大偏差 0.001000000 mm，容差 0.0001 mm。")
        self.service.run.return_value = OriginResult(
            False, "单片 PCS 已创建，数据校验存在差异，未自动打开。\n" + detail, issues=(detail,))
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                window = self.window("copy_edit")
                window.setStyleSheet(build_app_stylesheet(theme=theme))
                window.resize(window.minimumWidth(), window.height())
                window.show()
                self.app.processEvents()
                self.click(window)
                self.app.processEvents()
                label = window.banner.label
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                window.btn_refresh.click()
                self.assertTrue(window.wait_for_idle())
                self.assertEqual(window.banner.minimumHeight(), 0)
                window.close()

    def test_selective_delete(self):
        window = self.window("delete_plus_layers")
        self.assertEqual(window._request().layers, ("top+++", "bot+++"))
        window._toggle("top+++")
        with patch("xytd_cam.ui.tools.origin_window.show_confirm_dialog", return_value=True):
            self.click(window)
        request = self.service.run.call_args.args[0]
        self.assertEqual(request.layers, ("bot+++",))
        self.assertTrue(request.confirmed)
