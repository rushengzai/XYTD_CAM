"""Smoke exports."""

from __future__ import annotations

from unittest import mock
from xytd_cam.ui.widgets.export_widgets import OutputDirCard
from xytd_cam.contracts import (
    GerberLayerOption, LayerMeta, NetlistCompareReport, NetlistMismatchGroup, OutputDxfRequest,
    OutputGerberContext, OutputGerberRequest, OutputGerberResult,
)
from xytd_cam.ui.tools.makedwg_window import MakeDwgWindow
from xytd_cam.ui.tools.output_drl_window import OutputDrlWindow
from xytd_cam.ui.tools.output_dxf_window import OutputDxfWindow
from xytd_cam.ui.tools.output_gerber_window import COMMON_SCALE_X, COMMON_SCALE_Y, OutputGerberWindow
from xytd_cam.ui.previews.preview import (
    _PreviewMockService, _PreviewOutputDrlService, _PreviewOutputDxfService, _PreviewOutputGerberService,
)
from xytd_cam.ui.theme.tokens import module_version


class _SmokeExports:
    def test_drill_presets_update_preview_and_export(self):
        service = _PreviewOutputDrlService()
        service.run = mock.Mock(wraps=service.run)
        dlg = self._track(OutputDrlWindow(service))
        dlg.dir_card.path_input.setText(self._export_state_dir.name)
        dlg._toggle_select("f01")
        buttons = {btn.text(): btn for btn in dlg._preset_btns}
        for label, x, y, suffix in (
            ("常用 X+1 / Y+3", 1.0001, 1.0003, " X+1.0Y+3.0.DRL"),
            ("X+1 / Y+4", 1.0001, 1.0004, " X+1.0Y+4.0.DRL"),
            ("X+2 / Y+5", 1.0002, 1.0005, " X+2.0Y+5.0.DRL"),
            ("原大 1.0000", 1.0, 1.0, "_.DRL"),
        ):
            with self.subTest(label=label):
                buttons[label].click()
                self.assertEqual((dlg.x_scale_spin.value(), dlg.y_scale_spin.value()), (x, y))
                self.assertEqual(dlg.preview_label.text(), "4S43456A0 F01" + suffix)
                dlg._on_export()
                self.assertTrue(dlg.wait_for_idle())
                request = service.run.call_args.args[0]
                self.assertEqual((request.x_scale, request.y_scale), (x, y))

    def test_drill_five_digit_input_preview_and_request(self):
        from PyQt5.QtTest import QTest

        service = _PreviewOutputDrlService()
        service.run = mock.Mock(wraps=service.run)
        dlg = self._track(OutputDrlWindow(service))
        dlg.dir_card.path_input.setText(self._export_state_dir.name)
        dlg._toggle_select("f01")
        for spin, value in ((dlg.x_scale_spin, 1.00001), (dlg.y_scale_spin, 1.0003)):
            self.assertEqual(spin.decimals(), 5)
            self.assertEqual(spin.singleStep(), 0.00001)
            spin.selectAll()
            QTest.keyClicks(spin, spin.locale().toString(value, "f", 5))
        self.assertEqual(dlg.preview_label.text(), "4S43456A0 F01 X+0.1Y+3.0.DRL")
        dlg._on_export()
        self.assertTrue(dlg.wait_for_idle())
        request = service.run.call_args.args[0]
        self.assertEqual((request.x_scale, request.y_scale), (1.00001, 1.0003))
        dlg.x_scale_spin.stepDown()
        dlg.y_scale_spin.setValue(1.0)
        dlg.y_scale_spin.stepDown()
        self.assertEqual(dlg.preview_label.text(), "4S43456A0 F01 X+0.0Y-0.1.DRL")

    def test_drl_filters_drill_only_and_dxf_mirrors_bottom_by_default(self):
        drl = self._track(OutputDrlWindow(_PreviewOutputDrlService()))
        self.assertTrue(all(layer.layer_type.lower() == "drill" for layer in drl.dialog._layers))
        self.assertGreater(len(drl.dialog._layers), 0)

        dxf = self._track(OutputDxfWindow(_PreviewOutputDxfService()))
        self.assertIn(module_version("output_dxf"), dxf.dialog.windowTitle())
        self.assertTrue(dxf.dialog.opt_preprocess.is_checked())
        self.assertEqual(dxf.dialog.opt_preprocess._title.text(), "轮廓与去重预处理")
        self.assertIn("不修改原层", dxf.dialog.opt_preprocess.toolTip())
        self.assertTrue(dxf.dialog._mirrors.get("cb"))
        self.assertTrue(dxf.dialog._mirrors.get("ym-2"))
        self.assertFalse(dxf.dialog._mirrors.get("ct"))
        self.assertEqual(dxf.dialog.x_scale_spin.decimals(), 4)
        self.assertEqual(dxf.dialog.y_scale_spin.decimals(), 4)
        self.assertAlmostEqual(dxf.dialog.x_scale_spin.singleStep(), 0.0001, places=6)
        self.assertTrue(dxf.dialog.scale_preview_label.isHidden())

        dxf.dialog.y_scale_spin.setValue(1.0002)
        self.assertFalse(dxf.dialog.scale_preview_label.isHidden())
        self.assertIn(" X+0.0Y+2.0.dxf", dxf.dialog.scale_preview_label.text())
        dxf.dialog.x_scale_spin.setValue(0.9995)
        dxf.dialog.y_scale_spin.setValue(1.0003)
        self.assertIn(" X-5.0Y+3.0.dxf", dxf.dialog.scale_preview_label.text())
        dxf.dialog._toggle_select("ct")
        preview_res = _PreviewOutputDxfService().run(
            OutputDxfRequest(
                job="1s43463a0",
                step="pnl",
                output_dir="D:/job/1S43463A0/1S43463A0_DXF/",
                layers=dxf.dialog.get_selected_options(),
                prefix="1S43463A0-",
                x_scale=0.9995,
                y_scale=1.0003,
            )
        )
        self.assertEqual(preview_res.exported_files, ("1S43463A0-ct- X-5.0Y+3.0.dxf",))
        dxf.dialog.btn_reset_scale.click()
        self.assertAlmostEqual(dxf.dialog.x_scale_spin.value(), 1.0, places=6)
        self.assertAlmostEqual(dxf.dialog.y_scale_spin.value(), 1.0, places=6)
        self.assertTrue(dxf.dialog.scale_preview_label.isHidden())

    def test_gerber_scale_suffix_preview_and_reset(self):
        gbr = self._track(OutputGerberWindow(_PreviewOutputGerberService()))
        dlg = gbr.dialog
        self.assertIn(module_version("output_gerber"), dlg.windowTitle())
        self.assertTrue(dlg.scale_preview_label.isHidden())

        dlg.y_scale_spin.setValue(1.0002)
        self.assertFalse(dlg.scale_preview_label.isHidden())
        self.assertIn(" X+0.0Y+2.0.gbr", dlg.scale_preview_label.text())

        dlg.suffix_input.setText(".art")
        self.assertIn(" X+0.0Y+2.0.art", dlg.scale_preview_label.text())

        dlg.btn_reset_scale.click()
        self.assertAlmostEqual(dlg.x_scale_spin.value(), 1.0, places=6)
        self.assertAlmostEqual(dlg.y_scale_spin.value(), 1.0, places=6)
        self.assertTrue(dlg.scale_preview_label.isHidden())

        preview_res = _PreviewOutputGerberService().run(
            OutputGerberRequest(
                job="4s43456a0",
                step="pnl",
                output_dir="D:/job/4S43456A0/4S43456A0/",
                layers=(
                    GerberLayerOption("gtl", x_scale=1.0, y_scale=1.0002),
                    GerberLayerOption("gbl", x_scale=1.0, y_scale=1.0),
                ),
                prefix="4S43456A0-",
                suffix=".gbr",
            )
        )
        self.assertEqual(
            preview_res.exported_files,
            ("4S43456A0-gtl X+0.0Y+2.0.gbr", "4S43456A0-gbl.gbr"),
        )

    def test_gerber_common_scale_button(self):
        """「常用 0.9998/0.9995」按钮：一键填入 X/Y 涨缩并应用到已选层；默认仍为 1.0。"""
        gbr = self._track(OutputGerberWindow(_PreviewOutputGerberService()))
        dlg = gbr.dialog
        # 默认值仍是 1.0，需手工点按钮才应用
        self.assertAlmostEqual(dlg.x_scale_spin.value(), 1.0, places=6)
        self.assertAlmostEqual(dlg.y_scale_spin.value(), 1.0, places=6)
        self.assertIsNotNone(dlg.btn_common_scale)
        self.assertIn(f"{COMMON_SCALE_X:.4f}", dlg.btn_common_scale.text())
        self.assertIn(f"{COMMON_SCALE_Y:.4f}", dlg.btn_common_scale.text())

        # 选一层后点常用按钮 → spin 填入常用值，后缀预览出现，该层被标记为自定义涨缩
        dlg._toggle_select("gtl")
        dlg.btn_common_scale.click()
        self.assertAlmostEqual(dlg.x_scale_spin.value(), COMMON_SCALE_X, places=6)
        self.assertAlmostEqual(dlg.y_scale_spin.value(), COMMON_SCALE_Y, places=6)
        self.assertFalse(dlg.scale_preview_label.isHidden())
        self.assertIn("gtl", dlg._custom_scaled)
        self.assertAlmostEqual(dlg._options["gtl"].x_scale, COMMON_SCALE_X, places=6)
        self.assertAlmostEqual(dlg._options["gtl"].y_scale, COMMON_SCALE_Y, places=6)

        # 重置后回到 1.0，验证两种值可来回切
        dlg.btn_reset_scale.click()
        self.assertAlmostEqual(dlg.x_scale_spin.value(), 1.0, places=6)
        self.assertAlmostEqual(dlg.y_scale_spin.value(), 1.0, places=6)

    def test_gerber_netlist_check_ui_and_block_dialog(self):
        captured = []
        shown_errors = []

        class _StubGerberService:
            def __init__(self, steps=("orig", "edit", "pnl"), block=False):
                self._steps = steps
                self._block = block

            def load_context(self):
                return OutputGerberContext(
                    job="2s43556a0",
                    step="pnl",
                    steps=self._steps,
                    layers=(LayerMeta("gtl", "board", "signal", "top"),),
                    default_output_dir="D:/job/2S43556A0/2S43556A0/",
                    default_prefix="2S43556A0-",
                )

            def run(self, request):
                captured.append(request)
                if self._block and request.netlist_check:
                    rep = NetlistCompareReport(
                        ref_step=request.netlist_ref_step,
                        target_step=request.netlist_cur_step,
                        short_count=2,
                        broken_count=1,
                        mismatches=(
                            NetlistMismatchGroup("short", ("NET0", "NET4"), ("NET0",)),
                            NetlistMismatchGroup("broken", ("NET9",), ("NET9", "NET12")),
                        ),
                        genesis_page_opened=True,
                    )
                    return OutputGerberResult(False, request.output_dir, (), "网络检测阻断", netlist_report=rep)
                rep = (
                    NetlistCompareReport(request.netlist_ref_step, request.netlist_cur_step, 0, 0)
                    if request.netlist_check
                    else None
                )
                return OutputGerberResult(True, request.output_dir, ("2S43556A0-gtl.gbr",), "ok", netlist_report=rep)

        # 1. 默认开启且自动选中 orig / edit，检出开短路时弹出明细阻断框且不显示成功横幅
        gbr = self._track(OutputGerberWindow(_StubGerberService(block=True)))
        dlg = gbr.dialog
        self.assertTrue(dlg.netlist_toggle.is_checked())
        self.assertEqual(dlg.netlist_ref_combo.currentText(), "orig")
        self.assertEqual(dlg.netlist_cur_combo.currentText(), "edit")
        self.assertTrue(dlg.netlist_hint_label.isHidden())

        dlg._toggle_select("gtl")
        dlg.dir_card.path_input.setText("D:/Desktop/2S43556A0/")
        dlg.show_error = lambda title, msg: shown_errors.append((title, msg)) or 0
        dlg._on_export()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(len(captured), 1)
        self.assertTrue(captured[0].netlist_check)
        self.assertTrue(captured[0].auto_sort)
        self.assertEqual(captured[0].netlist_ref_step, "orig")
        self.assertEqual(captured[0].netlist_cur_step, "edit")
        self.assertEqual(len(shown_errors), 1)
        self.assertIn("阻止导出", shown_errors[0][0])
        self.assertIn("orig (ref) ↔ edit (ref)", shown_errors[0][1])
        self.assertIn("短路 2 处 · 开路 1 处", shown_errors[0][1])
        self.assertIn("NET0, NET4", shown_errors[0][1])
        self.assertIn("NET9, NET12", shown_errors[0][1])
        self.assertTrue(dlg.result_card.isHidden())

        # 2. 关闭开关后禁用 Step 下拉并跳过检测放行导出
        dlg.netlist_toggle.set_checked(False)
        dlg._on_netlist_toggle_changed(False)
        self.assertFalse(dlg.netlist_ref_combo.isEnabled())
        self.assertFalse(dlg.netlist_cur_combo.isEnabled())
        dlg._on_export()
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(captured[-1].netlist_check)
        self.assertFalse(dlg.result_card.isHidden())

        # 3. 料号缺少 orig 时提示用户手选并在未选满时归口 validation_banner 阻断
        missing_gbr = self._track(OutputGerberWindow(_StubGerberService(steps=("edit", "pnl"), block=False)))
        mdlg = missing_gbr.dialog
        self.assertEqual(mdlg.netlist_ref_combo.currentText(), "")
        self.assertEqual(mdlg.netlist_cur_combo.currentText(), "edit")
        self.assertFalse(mdlg.netlist_hint_label.isHidden())
        mdlg._toggle_select("gtl")
        mdlg.dir_card.path_input.setText("D:/Desktop/2S43556A0/")
        missing_errors = []
        mdlg.show_error = lambda title, msg: missing_errors.append((title, msg)) or 0
        before_calls = len(captured)
        mdlg._on_export()
        self.assertEqual(len(captured), before_calls)
        self.assertEqual(len(missing_errors), 0)
        self.assertFalse(mdlg.validation_banner.isHidden())
        self.assertEqual(mdlg.validation_banner.level, "warn")
        self.assertIn("参考与目标 Step", mdlg.validation_banner.label.text())

    def test_export_auto_sort_remembered_dir_and_makedwg_two_step_export(self):
        from PyQt5.QtWidgets import QPushButton

        # 1. 同料号记忆与换新料号清空
        card_a1 = OutputDirCard(
            "D:/job/2S43556A0/2S43556A0/",
            job="2s43556a0",
            enable_auto_sort=True,
        )
        self.assertTrue(card_a1.auto_sort_enabled())
        self.assertEqual(card_a1.output_dir(), "")
        card_a1.path_input.setText("C:/Users/Test/Desktop/2S43556A0/")
        card_a1.remember_current_dir()
        card_a1.close()

        # 同料号另一个输出窗体打开自动回填
        card_a2 = OutputDirCard(
            "D:/job/2S43556A0/2S43556A0_DXF/",
            job="2S43556A0",
            enable_auto_sort=True,
        )
        self.assertEqual(card_a2.output_dir(), "C:/Users/Test/Desktop/2S43556A0/")
        card_a2.close()

        # 换新料号自动清空，关闭自动分拣时自动回填默认目录
        card_b = OutputDirCard(
            "D:/job/1S99999A0/1S99999A0_CAM/",
            job="1s99999a0",
            enable_auto_sort=True,
        )
        self.assertEqual(card_b.output_dir(), "")
        card_b.set_auto_sort(False)
        self.assertFalse(card_b.auto_sort_enabled())
        self.assertEqual(card_b.output_dir(), "D:/job/1S99999A0/1S99999A0_CAM/")
        self.assertNotIn("恢复默认", [btn.text() for btn in card_b.findChildren(QPushButton)])
        card_b.path_input.setText("D:/job/custom/")
        card_b.set_enabled(False)
        card_b.set_enabled(True)
        card_b.set_auto_sort(True)
        card_b.set_auto_sort(False)
        self.assertEqual(card_b.output_dir(), "D:/job/custom/")
        self.assertTrue(card_b.btn_browse.isEnabled())
        card_b.close()

        # 2. 生成单体图两段式：生成前隐藏导出区，生成后不关窗并展开导出区，可导出入 DWG
        dwg = self._track(MakeDwgWindow(_PreviewMockService()))
        dlg = dwg.dialog
        self.assertTrue(dlg.export_panel.isHidden())
        dlg._toggle_layer("gtl")
        dlg._on_confirm()
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.export_panel.isHidden())
        self.assertEqual(dlg.export_layer_badge.text(), "edit-dwg")
        self.assertTrue(dlg.dir_card.auto_sort_enabled())

        dlg.dir_card.path_input.setText("C:/Users/Test/Desktop/XYTD-2026-0088/")
        dlg._on_export_dwg()
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.result_card.isHidden())
        self.assertIn("DWG", dlg.result_text.text())

    def test_output_gerber_busy_locks_common_scale_button(self):
        win = self._track(OutputGerberWindow(_PreviewOutputGerberService()))
        dlg = win.dialog
        self.assertTrue(dlg.btn_common_scale.isEnabled())
        dlg._set_busy(True, "导出中…")
        self.assertFalse(dlg.btn_common_scale.isEnabled())
        dlg._set_busy(False, "")
        self.assertTrue(dlg.btn_common_scale.isEnabled())
