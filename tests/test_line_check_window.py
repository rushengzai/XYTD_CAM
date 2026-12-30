"""原稿、单只线检只在本窗口确实定位后清理选中。"""

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.contracts import (
    LineCheckContext, LineCheckLocateResult, LineCheckPlace, LineCheckResult, LineFinding,
)
from xytd_cam.ui.tools.line_check_window import LineCheckWindow
from xytd_cam.ui.theme.tokens import COLORS
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class LineCheckOwnershipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        self.service = Mock()
        self.ctx = LineCheckContext("job", "edit", ("edit", "orig"), ("gtl",))
        self.service.locate.return_value = LineCheckLocateResult(True, "已选中")
        # 在测试线程中同步执行关窗任务，使断言不依赖后台线程调度。
        thread_patch = patch("xytd_cam.ui.tools.line_check_window.LineCleanupThread")
        worker = thread_patch.start()
        self.addCleanup(thread_patch.stop)
        worker.side_effect = lambda **opts: Mock(start=opts["target"])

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

    def test_stat_card_tone_updates_frame_metrics_and_label_palette(self):
        dlg = self.run_check()
        dlg.ensurePolished()
        for tone, value, px, color, border in (
            ("danger", "0.064", 20, COLORS.status_danger_fg, 1),
            ("warn", "0.05", 24, COLORS.status_warn_fg, 1),
            ("normal", "0.064", 24, COLORS.brand_fg, 0),
        ):
            with self.subTest(tone=tone):
                dlg._spacing_tone = tone
                dlg.spacing_value.setText(value)
                dlg._apply_theme_styles()
                self.assertEqual(dlg.spacing_card.contentsRect().left(), border)
                self.assertEqual(dlg.spacing_value.font().pixelSize(), px)
                self.assertEqual(dlg.spacing_value.palette().windowText().color().name(), color.lower())
                secondary = color if border else COLORS.text_secondary
                for label in (dlg._spacing_title, dlg._spacing_unit, dlg.spacing_count, dlg.spacing_place):
                    self.assertEqual(label.palette().windowText().color().name(), secondary.lower())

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

    def test_no_top_alert_banner_and_stat_card_order(self):
        dlg = self.run_check()
        self.assertFalse(hasattr(dlg, "alert_banner"))
        self.assertFalse(hasattr(dlg, "alert_label"))
        self.assertEqual(dlg._width_title.text(), "最小线宽")
        self.assertEqual(dlg._spacing_title.text(), "最小线距")
        self.assertEqual(dlg._annular_title.text(), "最小孔环尺寸")
        ordered = [dlg._stats_layout.itemAt(i).widget() for i in range(dlg._stats_layout.count())]
        self.assertEqual(ordered, [dlg.width_card, dlg.spacing_card, dlg.annular_card])

    def test_spacing_limit_default_unset_and_custom_threshold_in_table(self):
        p_small = LineCheckPlace("p2c", "gtl", "1.0", "2.0", 1, "job", "edit", "0.036000000")
        p_norm = LineCheckPlace("p2c", "gtl", "3.0", "4.0", 2, "job", "edit", "0.052000000")

        # 1) 默认留空：不设门禁，请求传 None，下框列显示「门禁(未设)」与「—」
        self.service.run.return_value = LineCheckResult(
            True, "edit", ("gtl",), "0.036", 1, "0.065", 5,
            spacing_place=p_small,
            width_place=LineCheckPlace("r2.564", "gtl", "5.0", "6.0", 0, "job", "edit", "0.065"),
            findings=(
                LineFinding("spacing", "p2c", p_small, "Genesis + 几何验证"),
                LineFinding("spacing", "p2c", p_norm, "Genesis + 几何验证"),
            ),
            states=("检查通过",),
            warning_banner="检查通过",
            warning_level="success",
            spacing_limit_mm=None,
        )
        dlg = LineCheckWindow(self.service, self.ctx)
        self.addCleanup(dlg.close)
        self.assertEqual(dlg.spacing_limit_input.text(), "")
        self.assertEqual(dlg.limit_state_badge.text(), "未启用")
        self.assertEqual(dlg._limit_col_header.text(), "门禁(未设)")
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertIsNone(self.service.run.call_args[0][0].spacing_limit_mm)
        self.assertEqual(dlg.spacing_value.text(), "0.036")
        minimum, count, locate = dlg._category_rows["p2c"]
        self.assertEqual((minimum.text(), count.text()), ("0.036", "—"))
        self.assertEqual(count.property("badge"), "")
        self.assertTrue(locate.isEnabled())

        # 2) 设置自定义门禁 0.050 mm：提示重新扫描；重扫后下框表头变为「低于 0.050 mm」，超限红字显示且最小值仍为 0.036
        dlg.spacing_limit_input.setText("0.050")
        self.assertEqual(dlg.spacing_limit_input.text(), "0.050")
        self.assertEqual(dlg.limit_state_badge.text(), "< 0.050 mm")
        self.assertFalse(dlg._limit_hint_label.isHidden())
        self.assertIn("重新扫描", dlg._limit_hint_label.text())

        self.service.run.return_value = LineCheckResult(
            True, "edit", ("gtl",), "0.036", 1, "0.065", 5,
            spacing_place=p_small,
            width_place=LineCheckPlace("r2.564", "gtl", "5.0", "6.0", 0, "job", "edit", "0.065"),
            findings=(
                LineFinding("limit", "p2c", p_small, "Genesis + 几何验证"),
                LineFinding("spacing", "p2c", p_norm, "Genesis + 几何验证"),
            ),
            states=("制程异常",),
            warning_banner="制程异常",
            warning_level="danger",
            spacing_limit_mm=0.050,
        )
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertAlmostEqual(self.service.run.call_args[0][0].spacing_limit_mm, 0.050, places=6)
        self.assertEqual(dlg.spacing_value.text(), "0.036")
        self.assertEqual(dlg._limit_col_header.text(), "低于 0.050 mm")
        self.assertEqual((minimum.text(), count.text()), ("0.036", "1 处"))
        self.assertEqual(count.property("badge"), "danger")
        self.assertTrue(dlg._limit_hint_label.isHidden())

        # 定位请求透传当前结果门禁
        dlg._on_locate("spacing")
        self.assertTrue(dlg.wait_for_idle())
        self.assertAlmostEqual(self.service.locate.call_args[0][0].spacing_limit_mm, 0.050, places=6)

        # 清空输入框恢复未启用门禁
        dlg.spacing_limit_input.clear()
        self.assertEqual(dlg.spacing_limit_input.text(), "")
        self.assertEqual(dlg.limit_state_badge.text(), "未启用")

        # 非法门禁阻断扫描并提示
        self.service.run.reset_mock()
        dlg.spacing_limit_input.setText("-0.04")
        self.assertEqual(dlg.limit_state_badge.text(), "格式无效")
        dlg._on_run()
        self.service.run.assert_not_called()
        self.assertIn("大于 0", dlg.status_label.text())

    def test_native_net_conflict_only_appears_as_review(self):
        place = LineCheckPlace("l2l", "gtl", "1.2000", "3.4000", job="job", step="edit", size_mm="0.018300000")
        self.service.run.return_value = LineCheckResult(
            True, "edit", ("gtl",), "0.120", 1, "0.200", 1,
            spacing_place=LineCheckPlace("c2c", "gtl", "5.0000", "6.0000", 0, "job", "edit", "0.120"),
            width_place=LineCheckPlace("r8", "gtl", "5.0000", "6.0000", 0, "job", "edit", "0.200"),
            findings=(LineFinding("review", "l2l", place, "Genesis", "原生与实铜同异网冲突"),),
            states=("待复核",),
            warning_banner="待复核",
            warning_level="warn",
            spacing_limit_mm=0.040,
        )
        dlg = LineCheckWindow(self.service, self.ctx)
        self.addCleanup(dlg.close)
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertNotIn("同网提示", dlg.status_label.text())
        self.assertNotIn("低于 0.040", dlg.status_label.text())
        self.assertEqual(set(dlg._groups), {"review"})
        self.assertEqual(dlg._kind_combo.currentData(), "review")
        self.assertIn("原生与实铜同异网冲突", dlg._finding_text.text())
        self.assertEqual(dlg._category_rows["l2l"][0].text(), "—")

    def test_status_summary_and_detail_after_rpc_roundtrip(self):
        from xytd_cam.core.rpc_codec import decode_response, encode_response
        from xytd_cam.modules.line_check.analysis import Inspection
        from xytd_cam.modules.line_check.geometry import Finding

        dlg = LineCheckWindow(self.service, self.ctx)
        self.addCleanup(dlg.close)
        for kinds, empty, expected in (
            ((), False, "success"), ((), True, "danger"), (("width",), False, "success"),
            (("review", "width"), False, "warn"), (("short", "width"), False, "danger"),
            (("review", "width"), True, "danger"),
        ):
            with self.subTest(kinds=kinds, empty=empty):
                run = Inspection("job", "edit", ("gtl",), spacing_limit_mm=0.040)
                if empty:
                    run.empty.append("gtl")
                run.findings.extend(Finding(kind, "l2l", "gtl", .02, 1, 2) for kind in kinds)
                report = run.result({}, "0.254")
                _, decoded, _, _ = decode_response(encode_response(True, report))
                dlg._render_result(decoded)
                self.assertEqual(decoded.warning_level, expected)
                self.assertEqual(dlg._limit_col_header.text(), "低于 0.040 mm")
        short = LineFinding("short", "unknown", LineCheckPlace(layer="gtl"), "自主几何")
        res = LineCheckResult(True, "edit", ("gtl",), states=("待复核",), findings=(short,))
        dlg._render_result(res)
        self.assertIn("网络短路", dlg._build_status_summary(res))

    def test_annular_card_renders_locates_copies_and_releases_native_results(self):
        annular = LineCheckPlace(
            "PTH (Comp) Annular ring", "gtl", "4.2000", "8.9000", 1,
            job="job", step="edit", size_mm="0.178000000",
        )
        self.service.run.return_value = LineCheckResult(
            True, "edit", ("gtl",), "0.120", 1, "0.200", 1,
            min_annular="0.178", min_annular_count=2, annular_place=annular,
        )
        dlg = LineCheckWindow(self.service, self.ctx)
        self.addCleanup(dlg.close)
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.annular_value.text(), "0.178")
        self.assertIn("2 处", dlg.annular_count.text())
        self.assertTrue(dlg.btn_view_annular.isEnabled())
        with patch.object(dlg.btn_copy, "copy") as copy_mock:
            dlg._on_copy()
        self.assertIn("最小孔环尺寸 0.178 mm", copy_mock.call_args[0][0])
        dlg._on_locate("annular")
        self.assertTrue(dlg.wait_for_idle())
        req = self.service.locate.call_args[0][0]
        self.assertEqual((req.kind, req.place), ("annular", annular))
        dlg.close()
        self.service.close_results.assert_called_once_with("job", "edit")

    def test_annular_absent_omits_placeholder_from_copied_summary(self):
        self.service.run.return_value = LineCheckResult(True, "edit", ("gtl",), "0.120", 1, "0.200", 1)
        dlg = LineCheckWindow(self.service, self.ctx)
        self.addCleanup(dlg.close)
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.annular_value.text(), "—")
        self.assertFalse(dlg.btn_view_annular.isEnabled())
        with patch.object(dlg.btn_copy, "copy") as copy_mock:
            dlg._on_copy()
        self.assertNotIn("最小孔环尺寸", copy_mock.call_args[0][0])

    def test_pth2c_row_renders_locates_copies_and_releases_native_results(self):
        pth2c = LineCheckPlace(
            "PTH to Copper", "gtl", "5.1280", "11.4020", 1,
            job="job", step="edit", size_mm="0.195100000",
        )
        self.service.run.return_value = LineCheckResult(
            True, "edit", ("gtl",), "0.120", 1, "0.200", 1,
            states=("检查通过",), warning_banner="检查通过", warning_level="success",
            min_pth2c="0.195", pth2c_place=pth2c,
        )
        dlg = LineCheckWindow(self.service, self.ctx)
        self.addCleanup(dlg.close)
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        minimum, count, locate = dlg._category_rows["pth2c"]
        self.assertEqual((minimum.text(), count.text()), ("0.1951", "—"))
        self.assertEqual(count.property("badge"), "")
        self.assertTrue(locate.isEnabled())
        with patch.object(dlg.btn_copy, "copy") as copy_mock:
            dlg._on_copy()
        copied = copy_mock.call_args[0][0]
        self.assertIn("PTH to Copper 0.195 mm", copied)
        self.assertIn("PTH to Copper  0.1951 mm", copied)
        locate.click()
        self.assertTrue(dlg.wait_for_idle())
        req = self.service.locate.call_args[0][0]
        self.assertEqual((req.kind, req.place), ("pth2c", pth2c))
        dlg.close()
        self.service.close_results.assert_called_once_with("job", "edit")

    def test_memory_restores_result_selection_finding_cursor_and_rescan_button_within_same_job(self):
        ctx = LineCheckContext("JobA", "edit", ("edit", "orig"), ("gtl", "gbl"))
        p1 = LineCheckPlace("l2l", "gtl", "1.0", "2.0", 0, "JobA", "edit", "0.035000000")
        p2 = LineCheckPlace("l2l", "gtl", "3.0", "4.0", 0, "JobA", "edit", "0.038000000")
        p3 = LineCheckPlace("c2c", "gtl", "5.0", "6.0", 1, "JobA", "edit", "0.120000000")
        self.service.run.return_value = LineCheckResult(
            True, "edit", ("gtl",), "0.035", 1, "0.200", 1,
            spacing_place=p1,
            findings=(
                LineFinding("limit", "l2l", p1, "自主几何"),
                LineFinding("limit", "l2l", p2, "自主几何"),
                LineFinding("spacing", "c2c", p3, "Genesis + 几何验证"),
            ),
            states=("制程异常",),
            warning_banner="制程异常",
            warning_level="danger",
            spacing_limit_mm=0.040,
        )
        progress = {}
        first = LineCheckWindow(self.service, ctx, progress=progress)
        self.assertEqual(first.btn_ok.text(), "开始扫描")
        first.spacing_limit_input.setText("0.040")
        first._on_toggle_layer("gbl")
        first._on_run()
        self.assertTrue(first.wait_for_idle())
        self.assertEqual(first.btn_ok.text(), "重新扫描")
        first._kind_combo.setCurrentIndex(first._kind_combo.findData("limit"))
        first._next.click()
        self.assertEqual(first._position.text(), "2/2")
        first.close()
        self.service.close_results.assert_called_once_with("JobA", "edit", clear_markers=False)
        self.service.close_results.reset_mock()

        # 同料号重开：恢复上次勾选层、门禁输入、结果、明细定位游标和「重新扫描」按钮
        reopened = LineCheckWindow(self.service, ctx, progress=progress)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened._selected_layers(), ("gtl",))
        self.assertEqual(reopened.spacing_limit_input.text(), "0.040")
        self.assertEqual(reopened._limit_col_header.text(), "低于 0.040 mm")
        self.assertEqual(reopened.spacing_value.text(), "0.035")
        self.assertEqual(reopened.btn_ok.text(), "重新扫描")
        self.assertEqual(reopened._kind_combo.currentData(), "limit")
        self.assertEqual(reopened._position.text(), "2/2")
        self.assertIn("已恢复", reopened.status_label.text())
        self.assertIn("重新扫描", reopened.status_label.text())
        reopened.close()
        # 刚恢复但未新定位时，不重复调用 close_results
        self.service.close_results.assert_not_called()

        # 改选层后清除旧结果、按钮恢复「开始扫描」
        edited = LineCheckWindow(self.service, ctx, progress=progress)
        self.addCleanup(edited.close)
        edited._on_toggle_layer("gbl")
        self.assertEqual(edited.btn_ok.text(), "开始扫描")
        self.assertEqual(edited.spacing_value.text(), "—")
        edited.close()

        # 切换其他料号时自动清空旧料号记忆
        other_ctx = LineCheckContext("JobB", "edit", ("edit",), ("gtl", "gbl"))
        other = LineCheckWindow(self.service, other_ctx, progress=progress)
        self.addCleanup(other.close)
        self.assertEqual(other.btn_ok.text(), "开始扫描")
        self.assertEqual(other.spacing_limit_input.text(), "")
        self.assertEqual(other._selected_layers(), ("gtl", "gbl"))
        self.assertEqual(progress.get("job"), "JobB")

    def test_memory_preserves_per_step_results_without_cross_contaminating_steps(self):
        ctx_edit = LineCheckContext("JobA", "edit", ("edit", "orig"), ("gtl",))
        ctx_orig = LineCheckContext("JobA", "orig", ("edit", "orig"), ("gtl",))
        place = LineCheckPlace("c2c", "gtl", "1.0", "2.0", 0, "JobA", "edit", "0.120000000")
        self.service.run.return_value = LineCheckResult(
            True, "edit", ("gtl",), "0.120", 1, "0.200", 1,
            spacing_place=place,
            findings=(LineFinding("spacing", "c2c", place, "自主几何"),),
            states=("检查通过",),
            warning_banner="检查通过",
            warning_level="success",
        )
        progress = {}
        dlg = LineCheckWindow(self.service, ctx_edit, progress=progress)
        self.addCleanup(dlg.close)
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.btn_ok.text(), "重新扫描")

        # 切到未扫描的 orig：不能把 edit 的结果串写到 orig
        self.service.load_context.return_value = ctx_orig
        dlg.step_combo.setCurrentText("orig")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.btn_ok.text(), "开始扫描")
        self.assertEqual(dlg.spacing_value.text(), "—")

        # 切回 edit：应自动恢复 edit 的扫描结果与「重新扫描」
        self.service.load_context.return_value = ctx_edit
        dlg.step_combo.setCurrentText("edit")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.btn_ok.text(), "重新扫描")
        self.assertEqual(dlg.spacing_value.text(), "0.120")
