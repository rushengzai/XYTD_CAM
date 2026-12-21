"""Smoke cam tools."""

from __future__ import annotations

import logging
import os
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.ui.add_mark_smt_window import AddMarkSmtWindow
from xytd_cam.ui.align_frame_window import AlignFrameWindow, format_spec_preview
from xytd_cam.ui.base_dialog import BaseToolDialog, build_error_dialog, resolve_log_dir
from xytd_cam.ui.contracts import (
    GoldAreaContext, GoldAreaRequest, GoldAreaResult, LayerMeta, NetlistCompareContext,
    NetlistCompareRequest, NetlistCompareResult,
)
from PyQt5.QtWidgets import QLabel
from xytd_cam.ui.gold_area_window import GoldAreaWindow
from xytd_cam.ui.netlist_compare_window import NetlistCompareWindow
from xytd_cam.ui.preview import (
    _PreviewAddMarkSmtService, _PreviewAlignFrameService, _PreviewGoldAreaService,
    _PreviewStretchEdgeService,
)
from xytd_cam.ui.stretch_edge_window import StretchEdgeWindow
from xytd_cam.ui.tokens import module_version


class _SmokeCamTools:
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
                current = replace(ctx, vertical_lines=lines, frame_layers=layers)
                dlg = self._track(AlignFrameWindow(service, current))
                self.assertTrue(dlg.btn_ok.isEnabled())
                labels = {item.text(): item for item in dlg.findChildren(QLabel)}
                self.assertIn("全部 31 层", labels)
                self.assertIn("f01", labels[f"五点定位 · {len(ctx.reference_layers)} 层"].toolTip())
                self.assertEqual(labels[label].property("badge"), "neutral")
                self.assertIn("、".join(layers) if lines else "不新增框线", labels[label].toolTip())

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
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"XYTD_LOG_DIR": tmp}), \
                patch.object(logger, "handlers", []), patch.object(logger, "level", logging.NOTSET), \
                patch("xytd_cam.ui.base_dialog.open_in_explorer") as open_dir:
            setup_logging()
            path = Path(tmp) / datetime.now().strftime("xytd_cam_%Y%m%d.log")

            def check_dialog(box):
                self.assertTrue(path.is_file())
                box.btn_log.click()
                open_dir.assert_called_once_with(str(path.parent))
                box.accept()
                return box.result()

            with patch("xytd_cam.ui.base_dialog._ErrorDialog.exec_", check_dialog):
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

    def test_netlist_compare_window_opens_guards_missing_steps_and_runs(self):
        class _SwitchableNetlistService:
            def __init__(self) -> None:
                self.runs = []
                self.contexts = [
                    NetlistCompareContext("JOB_MISS", "edit", ("edit",), ("orig",)),
                    NetlistCompareContext("2P43217A0", "edit", ("orig", "edit"), ()),
                ]
                self.idx = 0

            def load_context(self, step=None) -> NetlistCompareContext:
                ctx = self.contexts[min(self.idx, len(self.contexts) - 1)]
                self.idx += 1
                return ctx

            def run(self, request: NetlistCompareRequest) -> NetlistCompareResult:
                self.runs.append(request.job)
                return NetlistCompareResult(True, request.job, message="已打开 Genesis 网络对比窗口（orig ↔ edit）。")

        svc = _SwitchableNetlistService()
        win = self._track(NetlistCompareWindow(svc))
        dlg = win.dialog
        self.assertIn(module_version("netlist_compare"), dlg.windowTitle())
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertIn("orig", dlg.state_label.text())
        self.assertIn("缺失", dlg.orig_badge.text())
        self.assertIn("就绪", dlg.edit_badge.text())
        self.assertIn("Netlist Compare", dlg.help_badge.toolTip())

        dlg.btn_refresh.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._context.job, "2P43217A0")
        self.assertIn("就绪", dlg.orig_badge.text())
        self.assertTrue(dlg.btn_ok.isEnabled())
        dlg.btn_ok.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(svc.runs, ["2P43217A0"])
        self.assertIn("网络对比窗口", dlg.status_label.text())
