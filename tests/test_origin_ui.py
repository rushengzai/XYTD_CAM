import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent
from PyQt5.QtWidgets import QApplication, QMessageBox

from xytd_cam.ui.contracts import LayerMeta, OriginContext, OriginResult
from xytd_cam.ui.origin_window import OriginWindow, _OUTLINES, _TITLES
from xytd_cam.ui.tokens import build_app_stylesheet, get_active_theme, set_active_theme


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
        self.addCleanup(_OUTLINES.clear)

    def window(self, action):
        window = OriginWindow(self.service, self.ctx, action=action)
        self.addCleanup(window.close)
        self.assertTrue(window.wait_for_idle())
        return window

    def click(self, window):
        window.btn_ok.click()
        self.assertTrue(window.wait_for_idle())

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
                            self.assertIn("已完成", title.text())
                            self.assertGreaterEqual(title.width(), title.fontMetrics().horizontalAdvance(title.text()))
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

    def test_resume_and_locate(self):
        window = self.window("prepare_origin")
        done = ("tidy_outline",)
        self.service.run.return_value = replace(self.preview, ok=False, message="需修复", token="x",
                                                completed=done, issues=("缺口", "交叉"), points=((1, 2), (3, 4)))
        self.click(window)
        self.assertFalse(window._stages["tidy_outline"].isEnabled())
        self.assertTrue(window._stages["zero_point"].isEnabled())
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

    def test_selective_delete(self):
        window = self.window("delete_plus_layers")
        self.assertEqual(window._request().layers, ("top+++", "bot+++"))
        window._toggle("top+++")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.click(window)
        request = self.service.run.call_args.args[0]
        self.assertEqual(request.layers, ("bot+++",))
        self.assertTrue(request.confirmed)
