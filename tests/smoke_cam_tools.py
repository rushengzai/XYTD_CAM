"""Smoke cam tools."""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.ui.tools.add_mark_smt_window import AddMarkSmtWindow
from xytd_cam.ui.tools.align_frame_window import AlignFrameWindow, format_spec_preview
from xytd_cam.ui.widgets.base_dialog import BaseToolDialog, build_error_dialog, resolve_log_dir
from xytd_cam.contracts import (
    GoldAreaContext, GoldAreaRequest, GoldAreaResult, LayerMeta,
)
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QLabel
from xytd_cam.ui.tools.gold_area_window import GoldAreaWindow
from xytd_cam.ui.previews.preview import (
    _PreviewAddMarkSmtService, _PreviewAlignFrameService, _PreviewGoldAreaService,
    _PreviewStretchEdgeService,
)
from xytd_cam.ui.tools.stretch_edge_window import StretchEdgeWindow
from xytd_cam.ui.theme.tokens import module_version
from tests.temp_paths import temp_dir


class _SmokeCamTools:
    def test_add_mark_smt_gko_frame_submission_and_reset(self):
        service = _PreviewAddMarkSmtService("set")
        dlg = self._track(AddMarkSmtWindow(service)).dialog
        toggle = dlg.gko_frame_toggle
        for enabled, count in ((True, 80), (False, 76)):
            if not enabled:
                QTest.keyClick(toggle, Qt.Key_Space)
            self.assertIs(toggle.is_checked(), enabled)
            tips = [dlg._chips_grid.itemAt(i).widget().toolTip() for i in range(dlg._chips_grid.count())]
            self.assertEqual(sum("r1 外形框" in tip for tip in tips), int(enabled))
            with patch.object(service, "run", wraps=service.run) as run:
                dlg.btn_ok.click()
                self.assertTrue(dlg.wait_for_idle())
                run.assert_called_once()
                request = run.call_args.args[0]
                self.assertIs(request.include_labels, True)
                self.assertIs(request.add_gko_frame, enabled)
            self.assertIn(f"{count} 个图元", dlg.status_label.text())
            self.assertEqual("gko 外形框" in dlg.status_label.text(), enabled)
        dlg.btn_reset.click()
        self.assertTrue(toggle.is_checked())
        self.assertTrue(dlg._build_request().add_gko_frame)

    def test_align_frame_step_switch_and_text_controls(self):
        self.assertEqual(
            format_spec_preview(250.0, 645.0, 10, "250*200*0PCS/PNL $$yyyy -$$mm -$$dd  FW"),
            "250*645*10PCS/PNL $$yyyy -$$mm -$$dd  FW",
        )
        win = self._track(AlignFrameWindow(_PreviewAlignFrameService("grow")))
        dlg = win.dialog
        self.assertIn(module_version("align_frame"), dlg.windowTitle())
        self.assertTrue(dlg.btn_ok.isEnabled())
        dlg.pcs_spin.setValue(18)
        self.assertIn("250*645*18PCS/PNL", dlg.spec_preview_lbl.text())

        dlg.step_combo.setCurrentText("edit")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._context.step, "edit")
        self.assertFalse(dlg._base_ready)
        self.assertNotIn("mk", dlg._context.error_message.lower())
        dlg.step_combo.setCurrentText("pnl")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._context.step, "pnl")
        self.assertTrue(dlg._base_ready)

        aligned = self._track(AlignFrameWindow(_PreviewAlignFrameService("aligned")))
        adlg = aligned.dialog
        self.assertTrue(adlg.btn_ok.isEnabled())
        adlg.spec_toggle.set_checked(False)
        adlg.break_toggle.set_checked(False)
        adlg._on_option_changed()
        self.assertFalse(adlg.btn_ok.isEnabled())

    def test_align_frame_all_layers_with_and_without_frame_lines(self):
        from dataclasses import replace
        from PyQt5.QtWidgets import QLabel

        service = _PreviewAlignFrameService("shrink")
        ctx = service.load_context()
        self.assertFalse(ctx.frame_layer_exists)
        for lines, layers, label in (
            (ctx.vertical_lines, ctx.frame_layers, "12 条竖框线"),
            ((), (), "无竖框线"),
        ):
            with self.subTest(label=label):
                current = replace(ctx, vertical_lines=lines, frame_layers=layers, horizontal_line_count=len(lines))
                dlg = self._track(AlignFrameWindow(service, current))
                self.assertTrue(dlg.btn_ok.isEnabled())
                labels = {item.text(): item for item in dlg.findChildren(QLabel)}
                self.assertIn("全部 31 层", labels)
                self.assertIn("f01", labels[f"五点定位 · {len(ctx.reference_layers)} 层"].toolTip())
                self.assertEqual(labels[label].property("badge"), "neutral")
                self.assertIn("、".join(layers) if lines else "不新增框线", labels[label].toolTip())

    def test_align_frame_width_alignment_displays_x_delta_and_diagram(self):
        from PyQt5.QtWidgets import QLabel

        for mode, expected_x, expected_y, expected_right_x, expected_pill in (
            ("widen", "→ +10 mm", "↑ +295 mm", "右 X：250 → 260 mm", "2 横 / 2 竖框线"),
            ("widen_only", "→ +10 mm", "0 mm · 已对齐", "右 X：250 → 260 mm", "2 条横框线"),
            ("shrink", "0 mm · 已对齐", "↓ -70 mm", "右 X：250 mm（与 PNL 一致）", "12 条竖框线"),
            ("aligned", "0 mm · 已对齐", "0 mm · 已对齐", "右 X：250 mm（与 PNL 一致）", "2 条竖框线"),
        ):
            with self.subTest(mode=mode):
                win = self._track(AlignFrameWindow(_PreviewAlignFrameService(mode)))
                dlg = win.dialog
                self.assertTrue(dlg.btn_ok.isEnabled())
                self.assertEqual(dlg._delta_x_lbl.text(), expected_x)
                self.assertEqual(dlg._delta_y_lbl.text(), expected_y)
                self.assertFalse(dlg._diagram.grab().isNull())
                labels = {item.text() for item in dlg.findChildren(QLabel)}
                self.assertIn("水平 X（宽）", labels)
                self.assertIn("垂直 Y（高）", labels)
                self.assertIn(expected_right_x, labels)
                self.assertIn(expected_pill, labels)
                if mode in ("widen", "widen_only"):
                    self.assertIn("260*", dlg.spec_preview_lbl.text())

    def test_add_mark_smt_margins_linkage_and_non_set_guard(self):
        win = self._track(AddMarkSmtWindow(_PreviewAddMarkSmtService("set")))
        dlg = win.dialog
        self.assertIn(module_version("add_mark_smt"), dlg.windowTitle())
        self.assertFalse(hasattr(dlg, "spacing_spin"))
        self.assertFalse(hasattr(dlg, "asym_spin"))
        self.assertTrue(dlg.btn_ok.isEnabled())

        dlg.edge_x_spin.setValue(4.0)
        dlg.edge_y_spin.setValue(3.0)
        req = dlg._build_request()
        self.assertEqual((req.edge_x_mm, req.edge_y_mm, req.mark_spacing_mm, req.asymmetric_offset_mm), (4.0, 3.0, 5.0, 5.0))

        dlg.step_combo.setCurrentText("pnl")
        self.assertTrue(dlg.wait_for_idle())
        self.assertIsNotNone(dlg._non_set_guard)
        self.assertFalse(dlg.btn_ok.isEnabled())
        dlg._non_set_guard.set_checked(True)
        dlg._update_action_state()
        self.assertTrue(dlg.btn_ok.isEnabled())
        dlg.step_combo.setCurrentText("set")
        self.assertTrue(dlg.wait_for_idle())
        self.assertIsNone(dlg._non_set_guard)
        self.assertTrue(dlg.btn_ok.isEnabled())

    def test_mark_and_frame_failed_load_blocks_old_request_until_refresh(self):
        for window, preview in ((AddMarkSmtWindow, _PreviewAddMarkSmtService),
                                (AlignFrameWindow, _PreviewAlignFrameService)):
            for switch in (True, False):
                with self.subTest(window=window.__name__, switch=switch):
                    service = preview()
                    dlg = self._track(window(service)).dialog
                    self.assertTrue(dlg.btn_ok.isEnabled())
                    with patch.object(dlg, "show_error"), patch.object(
                        service, "load_context", side_effect=RuntimeError("读取 Step 中断")
                    ) as load:
                        if switch:
                            dlg.step_combo.setCurrentText("edit")
                        else:
                            dlg.btn_refresh.click()
                        self.assertTrue(dlg.wait_for_idle())
                        load.assert_called_once()
                        if switch:
                            load.assert_called_once_with("edit")
                        else:
                            load.assert_called_once_with()
                    self.assertFalse(dlg._context.ready)
                    self.assertEqual(dlg._context.step, dlg.step_combo.currentText())
                    self.assertIn("读取 Step 中断", dlg.status_label.text())
                    with patch.object(service, "run", wraps=service.run) as run:
                        enabled = dlg.btn_ok.isEnabled()
                        dlg.btn_ok.click()
                        self.assertTrue(dlg.wait_for_idle())
                        self.assertEqual((enabled, run.call_count), (False, 0))
                        # 即使绕开按钮直接进入提交处理，也不能发出旧请求。
                        if window is AddMarkSmtWindow:
                            dlg._on_apply()
                        else:
                            dlg._on_confirm()
                        self.assertTrue(dlg.wait_for_idle())
                        run.assert_not_called()
                    self.assertTrue(dlg.btn_refresh.isEnabled())
                    dlg.btn_refresh.click()
                    self.assertTrue(dlg.wait_for_idle())
                    self.assertEqual(dlg.step_combo.currentText(), dlg._context.step)
                    dlg.step_combo.setCurrentText("set" if window is AddMarkSmtWindow else "pnl")
                    self.assertTrue(dlg.wait_for_idle())
                    self.assertTrue(dlg.btn_ok.isEnabled())

    def test_mark_and_frame_discard_reply_for_a_different_step(self):
        for window, service in ((AddMarkSmtWindow, _PreviewAddMarkSmtService()),
                                (AlignFrameWindow, _PreviewAlignFrameService())):
            with self.subTest(window=window.__name__):
                dlg = self._track(window(service)).dialog
                with patch.object(service, "load_context", return_value=dlg._context):
                    dlg.step_combo.setCurrentText("edit")
                    self.assertTrue(dlg.wait_for_idle())
                self.assertFalse(dlg._context.ready)
                self.assertEqual(dlg.step_combo.currentText(), "edit")
                self.assertFalse(dlg.btn_ok.isEnabled())

    def test_mark_refresh_replaces_previous_non_set_confirmation(self):
        dlg = self._track(AddMarkSmtWindow(_PreviewAddMarkSmtService("non-set"))).dialog
        dlg._non_set_guard.set_checked(True)
        dlg._update_action_state()
        self.assertTrue(dlg.btn_ok.isEnabled())
        dlg.btn_refresh.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg._non_set_guard.is_checked())
        self.assertFalse(dlg.btn_ok.isEnabled())

    def test_mark_and_frame_send_only_the_explicitly_selected_step(self):
        for window, service, target in ((AddMarkSmtWindow, _PreviewAddMarkSmtService(), "pnl"),
                                        (AlignFrameWindow, _PreviewAlignFrameService(), "set")):
            with self.subTest(window=window.__name__):
                dlg = self._track(window(service)).dialog
                self.assertNotEqual(dlg._context.step, target)
                dlg.step_combo.setCurrentText(target)
                self.assertTrue(dlg.wait_for_idle())
                self.assertEqual((dlg.step_combo.currentText(), dlg._context.step), (target, target))
                if window is AddMarkSmtWindow:
                    self.assertFalse(dlg.btn_ok.isEnabled())
                    dlg._non_set_guard.set_checked(True)
                    dlg._update_action_state()
                self.assertTrue(dlg.btn_ok.isEnabled())
                with patch.object(service, "run", wraps=service.run) as run:
                    dlg.btn_ok.click()
                    self.assertTrue(dlg.wait_for_idle())
                    run.assert_called_once()
                    self.assertEqual(run.call_args.args[0].step, target)

    def test_error_dialog_provides_copy_and_open_logs_buttons(self):
        log_dir = resolve_log_dir()
        self.assertTrue(log_dir.endswith("logs") or bool(log_dir))
        box = build_error_dialog(None, "执行失败", "模拟测试错误详情")
        try:
            texts = [btn.text() for btn in box.buttons()]
            self.assertIn("复制报错", texts)
            self.assertIn("打开日志目录", texts)
            self.assertIn("关闭", texts)
        finally:
            box.close()

    def test_tool_error_is_logged_before_opening_log_directory(self):
        tool = self._track(BaseToolDialog("测试工具"))
        logger = logging.getLogger("xytd_cam")
        message = "未收到回执，进度 50%\n请核对输出文件。"
        with temp_dir() as tmp, patch.dict(os.environ, {"XYTD_LOG_DIR": tmp}), \
                patch.object(logger, "handlers", []), patch.object(logger, "level", logging.NOTSET), \
                patch("xytd_cam.ui.widgets.base_dialog.open_in_explorer") as open_dir:
            setup_logging()
            path = Path(tmp) / datetime.now().strftime("xytd_cam_%Y%m%d.log")

            def check_dialog(box):
                self.assertTrue(path.is_file())
                box.btn_log.click()
                open_dir.assert_called_once_with(str(path.parent))
                box.accept()
                return box.result()

            with patch("xytd_cam.ui.widgets.base_dialog._ErrorDialog.exec_", check_dialog):
                self.assertEqual(tool.show_error("导出失败", message), 1)
            text = path.read_text(encoding="utf-8")
            self.assertIn("ERROR", text)
            self.assertIn("测试工具", text)
            self.assertIn("导出失败", text)
            self.assertEqual(text.count(message), 1)

    def test_stretch_edge_inputs_keep_height_when_banner_appears(self):
        dlg = self._track(StretchEdgeWindow(_PreviewStretchEdgeService("ready"))).dialog
        dlg.show()
        dlg.ref_type_combo.setCurrentIndex(1)
        self._app.processEvents()
        dlg.step_combo.setCurrentText("pnl")
        self.assertTrue(dlg.wait_for_idle())
        self._app.processEvents()
        dlg.resize(680, 430)
        self._app.processEvents()
        for field in (dlg.threshold_spin, dlg.ref_layer_combo):
            self.assertTrue(field.isVisible())
            self.assertGreaterEqual(field.height(), field.minimumSizeHint().height())

    def test_stretch_edge_modes_reference_and_validation(self):
        win = self._track(StretchEdgeWindow(_PreviewStretchEdgeService("ready")))
        dlg = win.dialog
        self.assertTrue(dlg.btn_ok.isEnabled())
        self.assertEqual(dlg._current_step(), "edit")
        req = dlg._build_request()
        self.assertEqual((req.mode, req.ref_type, req.direction, req.offset_mm), ("auto_near", "profile", "out", 0.3))

        # 切换到指定参考层，默认选中 gko，且窗口与画布尺寸保持稳定不突兀撑大
        dlg.show()
        self._app.processEvents()
        size_before = dlg.size()
        canvas_before = dlg.edge_canvas.size()
        dlg.ref_type_combo.setCurrentIndex(1)
        self._app.processEvents()
        self.assertEqual(dlg.size(), size_before)
        self.assertEqual(dlg.edge_canvas.size(), canvas_before)
        self.assertEqual(dlg.ref_layer_combo.currentText(), "gko")
        req_layer = dlg._build_request()
        self.assertEqual((req_layer.ref_type, req_layer.ref_layer), ("layer", "gko"))

        # 选择无基准时自动切到手动指定边，且偏移为 0 时拦截执行
        dlg.ref_type_combo.setCurrentIndex(2)
        self.assertEqual(dlg._mode, "manual_edges")
        dlg.offset_spin.setValue(0.0)
        self.assertFalse(dlg.btn_ok.isEnabled())
        dlg.offset_spin.setValue(0.5)
        self.assertTrue(dlg.btn_ok.isEnabled())

        # 清空所有目标边时禁用执行
        dlg._toggle_edge("left")
        self.assertFalse(dlg.btn_ok.isEnabled())
        dlg._toggle_edge("top")
        self.assertTrue(dlg.btn_ok.isEnabled())

        # 切换到未选中图元的 step 时自动禁用
        dlg.step_combo.setCurrentText("pnl")
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.btn_ok.isEnabled())

    def test_gold_area_auto_compute_step_switch_and_copy(self):
        win = self._track(GoldAreaWindow(_PreviewGoldAreaService()))
        dlg = win.dialog
        self.assertIn(module_version("gold_area"), dlg.windowTitle())
        self.assertIsNotNone(dlg.step_combo)
        self.assertEqual(dlg._current_step(), "pnl")

        # 打开即自动算一次，大号 dm² 主值与 mm² 副值同时就位
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.area_unit_label.text(), "dm²")
        self.assertEqual(dlg.area_value_label.text(), "1.2846")
        self.assertIn("12,845.62 mm²", dlg.area_sub_label.text())
        self.assertTrue(dlg.btn_copy.isEnabled())
        self.assertIn("PNL", dlg.step_hint_label.text())
        self.assertIn("ct/cb", dlg.step_hint_label.text())
        self.assertIn("ct-/cb-", dlg.help_badge.toolTip())
        self.assertIn("不碰 GTL/GBL", dlg.help_badge.toolTip())

        # 切 Step 先清空旧结果再重算，并在提示行标注当前口径
        dlg.step_combo.setCurrentText("edit")
        self.assertTrue(dlg.wait_for_idle())
        self.assertIn("按 edit 计算", dlg.step_hint_label.text())
        self.assertEqual(dlg.area_value_label.text(), "1.2846")

        dlg.btn_copy.click()
        self.assertIn("金面积", self._app.clipboard().text())
        self.assertIn(module_version("gold_area"), dlg.windowTitle())

    def test_gold_area_missing_layers_skips_auto_compute_and_refresh_syncs_job_steps(self):
        class _SwitchableGoldAreaService:
            def __init__(self) -> None:
                self.compute_calls = []
                self.contexts = [
                    GoldAreaContext("JOB_A", "pnl", ("edit", "pnl"), (), True, ("ct", "cb")),
                    GoldAreaContext("JOB_B", "PNL", ("EDIT", "PNL"), (), True, ()),
                    GoldAreaContext("JOB_B", "PNL", ("EDIT", "PNL"), (), True, ()),
                ]
                self.idx = 0

            def load_context(self, step=None) -> GoldAreaContext:
                ctx = self.contexts[min(self.idx, len(self.contexts) - 1)]
                self.idx += 1
                return ctx

            def compute(self, request: GoldAreaRequest) -> GoldAreaResult:
                self.compute_calls.append((request.job, request.step))
                return GoldAreaResult(True, request.step, 2000.0, 0.2, "mm2", "2000 1.0", (),
                                      f"{request.step} 裸露铜面积 0.2000 dm²（2,000.00 mm²）")

        svc = _SwitchableGoldAreaService()
        win = self._track(GoldAreaWindow(svc))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(svc.compute_calls, [])
        self.assertEqual(dlg.area_value_label.text(), "—")
        self.assertIn("缺少必需层", dlg.step_hint_label.text())

        dlg.btn_refresh.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._header_job_badge.text(), "JOB: JOB_B")
        combo_items = [dlg.step_combo.itemText(i) for i in range(dlg.step_combo.count())]
        self.assertEqual(combo_items, ["EDIT", "PNL"])
        self.assertEqual(dlg._current_step(), "PNL")
        self.assertEqual(svc.compute_calls, [("JOB_B", "PNL")])
        self.assertEqual(dlg.area_value_label.text(), "0.2000")

        dlg.step_combo.setCurrentText("EDIT")
        self.assertTrue(dlg.wait_for_idle())
        dlg.btn_refresh.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._current_step(), "EDIT")
        self.assertEqual(svc.compute_calls[-1], ("JOB_B", "EDIT"))

        # 单面板上下文：仅一面齐全时自动就绪并展示单面口径
        single_ctx = GoldAreaContext(
            "1S43586A0", "pnl", ("edit", "pnl"),
            (LayerMeta("gtl", "board", "signal", "top"), LayerMeta("ct", "board", "solder_mask", "top")),
            True, (), active_sides=(("gtl", "ct"),),
        )
        single_svc = _SwitchableGoldAreaService()
        single_svc.contexts = [single_ctx]
        single_win = self._track(GoldAreaWindow(single_svc))
        single_dlg = single_win.dialog
        self.assertTrue(single_dlg.wait_for_idle())
        self.assertIn("单面 gtl/ct 开窗", single_dlg.step_hint_label.text())
        self.assertEqual(single_svc.compute_calls, [("1S43586A0", "pnl")])
        self.assertEqual(single_dlg.area_value_label.text(), "0.2000")
