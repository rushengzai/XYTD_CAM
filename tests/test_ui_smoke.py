"""前端 PyQt5 无头回归冒烟测试（纳入 unittest discover，防止 UI 回归零覆盖）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.modules.dock import TOOLS
from xytd_cam.ui.add_mark_smt_window import AddMarkSmtWindow, _PreviewAddMarkSmtService
from xytd_cam.ui.align_frame_window import (
    AlignFrameWindow,
    _PreviewAlignFrameService,
    format_spec_preview,
)
from xytd_cam.ui.base_dialog import (
    LAYER_NAME_BADGES,
    AnimatedSwitch,
    SegmentedControl,
    ToggleOptionRow,
    build_error_dialog,
    is_bottom_layer,
    is_solder_mask_layer,
    make_layer_type_badge,
    resolve_log_dir,
)
from xytd_cam.ui.export_widgets import OutputDirCard
from xytd_cam.ui.contracts import (
    GerberLayerOption,
    GoldAreaContext,
    GoldAreaRequest,
    GoldAreaResult,
    LayerMeta,
    NetlistCompareReport,
    NetlistMismatchGroup,
    OutputDxfRequest,
    OutputGerberContext,
    OutputGerberRequest,
    OutputGerberResult,
)
from xytd_cam.ui.dock_window import (
    DockWindow,
    _PreviewDockService,
    _load_dock_prefs,
    _save_dock_prefs,
)
from xytd_cam.ui.endhole_window import EndholeWindow, _PreviewEndholeService
from xytd_cam.ui.fengbian_window import FengbianWindow, _PreviewFengbianService
from xytd_cam.ui.gold_area_window import GoldAreaWindow, _PreviewGoldAreaService
from xytd_cam.ui.installer_window import InstallerWindow, _PreviewInstallerService
from xytd_cam.ui.makedwg_window import MakeDwgWindow, _PreviewMockService
from xytd_cam.ui.output_drl_window import OutputDrlWindow, _PreviewOutputDrlService
from xytd_cam.ui.output_dxf_window import OutputDxfWindow, _PreviewOutputDxfService
from xytd_cam.ui.output_gerber_window import OutputGerberWindow, _PreviewOutputGerberService
from xytd_cam.ui.output_tgz_window import OutputTgzWindow, _PreviewOutputTgzService
from xytd_cam.ui.recorder_window import RecorderWindow, _PreviewRecorderService
from xytd_cam.ui.stretch_edge_window import StretchEdgeWindow, _PreviewStretchEdgeService
from xytd_cam.ui.tokens import APP_VERSION, MODULE_VERSIONS, RECORDER_VERSION, module_version
from xytd_cam.ui.window_utils import ensure_qss_arrow_icons, ensure_qt_app, render_vector_pixmap

ROOT = Path(__file__).resolve().parents[1]


class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._windows = []
        self._export_state_dir = tempfile.TemporaryDirectory()
        self._export_state_patch = mock.patch.dict(
            os.environ,
            {"XYTD_EXPORT_STATE_PATH": str(Path(self._export_state_dir.name) / "export_dir_state.json")},
        )
        self._export_state_patch.start()

    def tearDown(self) -> None:
        for win in reversed(self._windows):
            widget = getattr(win, "dialog", None) or getattr(win, "widget", None)
            if widget is not None:
                if hasattr(widget, "_poll_timer"):
                    widget._poll_timer.stop()
                widget.close()
        self._windows.clear()
        self._export_state_patch.stop()
        self._export_state_dir.cleanup()

    def _track(self, win):
        self._windows.append(win)
        return win

    def test_version_source_and_dock_catalog_consistency(self):
        self.assertRegex(APP_VERSION, r"^V\d+\.\d+$")
        self.assertRegex(RECORDER_VERSION, r"^V\d+\.\d+$")
        backend_ids = [t.tool_id for t in TOOLS]
        preview_ids = [t.tool_id for t in _PreviewDockService().list_tools()]
        self.assertEqual(backend_ids, preview_ids)
        self.assertEqual(set(backend_ids), set(MODULE_VERSIONS.keys()))
        for tool in TOOLS:
            self.assertEqual(tool.badge, module_version(tool.tool_id))

    def test_factory_layer_naming_and_no_deprecated_term(self):
        self.assertEqual(LAYER_NAME_BADGES["ct"][0], "阻焊")
        self.assertEqual(LAYER_NAME_BADGES["cb"][0], "阻焊")
        self.assertEqual(LAYER_NAME_BADGES["gts"][0], "阻焊油墨")
        self.assertEqual(LAYER_NAME_BADGES["gbs"][0], "阻焊油墨")
        self.assertEqual(LAYER_NAME_BADGES["ly1"][0], "绿油")
        self.assertEqual(LAYER_NAME_BADGES["ly2"][0], "绿油")
        self.assertEqual(LAYER_NAME_BADGES["ym-1"][0], "电磁膜")
        self.assertEqual(LAYER_NAME_BADGES["ym-2"][0], "电磁膜")

        self.assertTrue(is_solder_mask_layer(LayerMeta("ct", "board", "solder_mask", "top")))
        self.assertTrue(is_solder_mask_layer(LayerMeta("gts", "board", "document", "top")))
        self.assertFalse(is_solder_mask_layer(LayerMeta("ym-1", "board", "solder_mask", "top")))
        self.assertTrue(is_bottom_layer(LayerMeta("cb", "board", "solder_mask", "none")))
        self.assertTrue(is_bottom_layer(LayerMeta("ym-2", "board", "solder_mask", "none")))
        self.assertFalse(is_bottom_layer(LayerMeta("ct", "board", "solder_mask", "top")))

        badge = make_layer_type_badge("solder_mask", layer_name="ym-2")
        self.assertIsNotNone(badge)
        self.assertEqual(badge.text(), "电磁膜")

        for path in list((ROOT / "src").rglob("*.py")) + [ROOT / "design.md"]:
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("防焊", content, f"发现已废弃术语“防焊”：{path}")

    def test_all_windows_construct_and_version_badges_match(self):
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertEqual(len(dock.widget._tools), len(TOOLS))

        inst = self._track(InstallerWindow(_PreviewInstallerService()))
        self.assertIn(APP_VERSION, inst.dialog.windowTitle())

        rec = self._track(RecorderWindow(_PreviewRecorderService()))
        self.assertIn(RECORDER_VERSION, rec.dialog.windowTitle())
        self.assertFalse(rec.dialog.log_editor_row.isVisible())

        simple_windows = (
            ("output_tgz", self._track(OutputTgzWindow(_PreviewOutputTgzService()))),
            ("output_gerber", self._track(OutputGerberWindow(_PreviewOutputGerberService()))),
            ("endhole", self._track(EndholeWindow(_PreviewEndholeService()))),
            ("fengbian_2l", self._track(FengbianWindow(_PreviewFengbianService("2l")))),
            ("fengbian_4l", self._track(FengbianWindow(_PreviewFengbianService("4l")))),
        )
        for tool_id, win in simple_windows:
            self.assertIn(module_version(tool_id), win.dialog.windowTitle())

    def test_drl_filters_drill_only_and_dxf_mirrors_bottom_by_default(self):
        drl = self._track(OutputDrlWindow(_PreviewOutputDrlService()))
        self.assertTrue(all(layer.layer_type.lower() == "drill" for layer in drl.dialog._layers))
        self.assertGreater(len(drl.dialog._layers), 0)

        dxf = self._track(OutputDxfWindow(_PreviewOutputDxfService()))
        self.assertIn(module_version("output_dxf"), dxf.dialog.windowTitle())
        self.assertTrue(dxf.dialog._mirrors.get("cb"))
        self.assertTrue(dxf.dialog._mirrors.get("ym-2"))
        self.assertFalse(dxf.dialog._mirrors.get("ct"))
        self.assertEqual(dxf.dialog.x_scale_spin.decimals(), 4)
        self.assertEqual(dxf.dialog.y_scale_spin.decimals(), 4)
        self.assertAlmostEqual(dxf.dialog.x_scale_spin.singleStep(), 0.0001, places=6)
        self.assertTrue(dxf.dialog.scale_preview_label.isHidden())

        dxf.dialog.y_scale_spin.setValue(1.0002)
        self.assertFalse(dxf.dialog.scale_preview_label.isHidden())
        self.assertIn("_X+0.0Y+2.0.dxf", dxf.dialog.scale_preview_label.text())
        dxf.dialog.x_scale_spin.setValue(0.9995)
        dxf.dialog.y_scale_spin.setValue(1.0003)
        self.assertIn("_X-5.0Y+3.0.dxf", dxf.dialog.scale_preview_label.text())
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
        self.assertEqual(preview_res.exported_files, ("1S43463A0-ct-_X-5.0Y+3.0.dxf",))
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
        self.assertIn("_X+0.0Y+2.0.gbr", dlg.scale_preview_label.text())

        dlg.suffix_input.setText(".art")
        self.assertIn("_X+0.0Y+2.0.art", dlg.scale_preview_label.text())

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
            ("4S43456A0-gtl_X+0.0Y+2.0.gbr", "4S43456A0-gbl.gbr"),
        )

    def test_makedwg_step_switcher_and_matrix_order(self):
        service = _PreviewMockService()
        expected_order = [layer.name for layer in service.load_context().layers]
        win = self._track(MakeDwgWindow(service))
        dlg = win.dialog
        self.assertIn(module_version("makedwg"), dlg.windowTitle())
        self.assertIsNotNone(dlg.step_combo)
        self.assertEqual(dlg._current_step(), "edit")
        dlg.step_combo.setCurrentText("set")
        self.assertEqual(dlg._current_step(), "set")
        self.assertIn("set-dwg", dlg._header_subtitle_label.text())

        # 弹窗列表严格按 Genesis Matrix 原始顺序平铺，不重排、不插分组标题
        self.assertEqual([layer.name for layer in dlg._layers], expected_order)
        self.assertEqual(dlg.layer_list.count(), len(expected_order))

        dlg.search_input.setText("fr4")
        self.assertEqual(dlg.layer_list.count(), 1)
        dlg._toggle_layer("fr4-b")
        dlg.search_input.setText("")
        dlg._toggle_layer("gtl")
        self.assertEqual(dlg.get_selected_layers(), ["gtl", "fr4-b"])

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

    def test_stretch_edge_modes_reference_and_validation(self):
        win = self._track(StretchEdgeWindow(_PreviewStretchEdgeService("ready")))
        dlg = win.dialog
        self.assertTrue(dlg.btn_ok.isEnabled())
        self.assertEqual(dlg._current_step(), "edit")
        req = dlg._build_request()
        self.assertEqual((req.mode, req.ref_type, req.direction, req.offset_mm), ("auto_near", "profile", "out", 0.3))

        # 切换到指定参考层，默认选中 gko
        dlg.ref_type_combo.setCurrentIndex(1)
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
        self.assertIn("整板 pnl", dlg.step_hint_label.text())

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
        # 缺层时打开不触发必败 compute RPC，直接给出补层刷新提示
        self.assertEqual(svc.compute_calls, [])
        self.assertEqual(dlg.area_value_label.text(), "—")
        self.assertIn("缺少必需层", dlg.step_hint_label.text())

        # 点击刷新切换到新工单 JOB_B：同步更新 JOB 徽章与 STEP 下拉列表并自动重算
        dlg.btn_refresh.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._header_job_badge.text(), "JOB: JOB_B")
        combo_items = [dlg.step_combo.itemText(i) for i in range(dlg.step_combo.count())]
        self.assertEqual(combo_items, ["EDIT", "PNL"])
        self.assertEqual(dlg._current_step(), "PNL")
        self.assertEqual(svc.compute_calls, [("JOB_B", "PNL")])
        self.assertEqual(dlg.area_value_label.text(), "0.2000")

        # 同工单切换到 EDIT 后再点刷新：保留当前选中的 EDIT
        dlg.step_combo.setCurrentText("EDIT")
        self.assertTrue(dlg.wait_for_idle())
        dlg.btn_refresh.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._current_step(), "EDIT")
        self.assertEqual(svc.compute_calls[-1], ("JOB_B", "EDIT"))

    def test_animated_switch_and_segmented_control(self):
        sw = AnimatedSwitch(checked=False)
        self.assertFalse(sw.is_checked())
        sw.set_checked(True, animate=False)
        self.assertTrue(sw.is_checked())
        sw.grab()  # 验证 QPainter 自绘无报错
        sw.close()

        seg = SegmentedControl((("选项A", "a"), ("选项B", "b"), ("选项C", "c")))
        received = []
        seg.changed.connect(received.append)
        self.assertEqual(seg.currentData(), "a")
        seg.setCurrentData("c")
        self.assertEqual(seg.currentIndex(), 2)
        self.assertEqual(seg.currentData(), "c")
        self.assertEqual(received, ["c"])
        seg.setEnabled(False)
        self.assertFalse(seg.isEnabled())
        seg.close()

    def test_dock_recent_tools_prefs_and_no_raw_critical_dialogs(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"APPDATA": tmp}):
                payload = {"dock_side": "left", "group_collapsed": {"资料输出": True}, "recent_tools": ["output_dxf"]}
                _save_dock_prefs(payload)
                self.assertEqual(_load_dock_prefs(), payload)

        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock.widget._record_recent("endhole")
        self.assertEqual(dock.widget._recent_ids[0], "endhole")
        self.assertLessEqual(len(dock.widget._recent_ids), 3)

        # 全仓 UI 窗体不允许残留裸 QMessageBox.critical（必须走 BaseToolDialog.show_error）
        ui_dir = ROOT / "src" / "xytd_cam" / "ui"
        for path in ui_dir.glob("*_window.py"):
            self.assertNotIn("QMessageBox.critical", path.read_text(encoding="utf-8"), path.name)

    def test_dock_empty_group_placeholder_and_group_order(self):
        from PyQt5.QtWidgets import QLabel

        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        widget = dock.widget
        self.assertEqual(list(widget._group_sections),
                         ["原稿处理", "单只处理", "SET处理", "PNL处理", "资料输出"])

        # 空分组「原稿处理」保留组头、计数 0 与待接入占位，且默认可见
        empty = widget._group_sections["原稿处理"]
        self.assertEqual(empty["buttons"], [])
        self.assertEqual(empty["count_lbl"].text(), "0")
        labels = [label.text() for label in empty["items_host"].findChildren(QLabel)]
        self.assertTrue(any("待接入" in text for text in labels), labels)
        self.assertFalse(empty["card"].isHidden())

        # 搜索命中期只显示有命中的分组，空分组自动让位；清空搜索后恢复常驻
        widget.search_input.setText("tgz")
        widget._filter_groups()
        hidden = {name: sec["card"].isHidden() for name, sec in widget._group_sections.items()}
        self.assertTrue(hidden["原稿处理"] and hidden["单只处理"] and hidden["SET处理"])
        self.assertFalse(hidden["资料输出"])
        widget.search_input.setText("")
        widget._filter_groups()
        self.assertFalse(any(sec["card"].isHidden() for sec in widget._group_sections.values()))

    def test_ui_polish_interactions_and_vector_icons(self):
        # 1. 矢量图标与 QSS 下拉/微调箭头生成正常
        for name in ("pin", "swap", "collapse_left", "collapse_right", "close", "refresh", "check", "error"):
            pix = render_vector_pixmap(name, 16)
            self.assertFalse(pix.isNull(), name)
        arrows = ensure_qss_arrow_icons()
        self.assertIn("down", arrows)
        self.assertIn("up_sm", arrows)

        # 2. 报错弹窗点「复制报错」更新提示且不关闭弹窗
        err = build_error_dialog(None, "导出失败", "测试错误内容")
        try:
            err.show()
            err.btn_copy.click()
            self.assertTrue(err.isVisible())
            self.assertIn("已复制", err.btn_copy.text())
            self.assertEqual(self._app.clipboard().text(), "导出失败\n测试错误内容")
        finally:
            err.close()

        # 3. Dock 折叠严格收拢至 44px，且折叠分组/更新常用不销毁重建卡片对象
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        first_group_card = next(iter(dock.widget._group_sections.values()))["card"]
        dock.widget._toggle_group("单只处理")
        dock.widget._record_recent("output_gerber")
        self.assertIs(next(iter(dock.widget._group_sections.values()))["card"], first_group_card)
        expanded_w = dock.widget.width()
        dock.widget._set_collapsed(True)
        self.assertEqual(dock.widget.width(), 44)
        dock.widget._set_collapsed(False)
        self.assertEqual(dock.widget.width(), expanded_w)

        # 4. ToggleOptionRow 禁用切回普通光标；OutputDirCard 忙时同步禁用恢复默认
        from PyQt5.QtCore import Qt

        row = ToggleOptionRow("测试开关", checked=False)
        row.set_enabled(False)
        self.assertEqual(row.cursor().shape(), Qt.ArrowCursor)
        row.close()

        dir_card = OutputDirCard("D:/job/test/")
        dir_card.set_enabled(False)
        self.assertFalse(dir_card.btn_reset.isEnabled())
        dir_card.close()

        # 5. 搜索无匹配显示空态提示，修改导出参数自动隐藏过期成功横幅
        gbr = self._track(OutputGerberWindow(_PreviewOutputGerberService()))
        gbr.dialog.search_input.setText("not_exist_layer_xyz")
        self.assertEqual(gbr.dialog.layer_list.count(), 0)
        self.assertFalse(gbr.dialog.empty_label.isHidden())
        gbr.dialog.show_result_banner("导出成功", "D:/job/")
        self.assertFalse(gbr.dialog.result_card.isHidden())
        gbr.dialog.x_scale_spin.setValue(1.0005)
        self.assertTrue(gbr.dialog.result_card.isHidden())

        # 6. 安装器进度条百分比标签联动且不遮挡
        inst = self._track(InstallerWindow(_PreviewInstallerService()))
        self.assertFalse(inst.dialog.progress_bar.isTextVisible())
        inst.dialog.progress_bar.setValue(75)
        self.assertEqual(inst.dialog.progress_pct_label.text(), "75%")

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

        # 3. 料号缺少 orig 时提示用户手选并在未选满时前置阻断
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
        self.assertEqual(len(missing_errors), 1)
        self.assertIn("配置无效", missing_errors[0][0])

    def test_export_auto_sort_remembered_dir_and_makedwg_two_step_export(self):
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
        card_b.close()

        # 2. 跑单体图两段式：生成前隐藏导出区，生成后不关窗并展开导出区，可导出入 DWG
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

    def test_modeless_multi_window_theme_sync_and_async_lifecycle(self):
        from xytd_cam.ui.liquid_theme import get_theme_manager

        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        w = dock.widget

        tool_dwg = w._tools_by_id["makedwg"]
        tool_gbr = w._tools_by_id["output_gerber"]
        w._on_click_tool(tool_dwg)
        w._on_click_tool(tool_gbr)
        self.assertTrue(w.wait_for_launches())

        self.assertIn("makedwg", w._open_windows)
        self.assertIn("output_gerber", w._open_windows)
        dwg_win = w._open_windows["makedwg"]
        gbr_win = w._open_windows["output_gerber"]
        self.assertFalse(dwg_win.dialog.isModal())
        self.assertFalse(gbr_win.dialog.isModal())

        # 重复点击已打开工具直接切回原窗体，不重复创建
        w._on_click_tool(tool_dwg)
        self.assertTrue(w.wait_for_launches())
        self.assertIs(w._open_windows["makedwg"], dwg_win)

        # 顶栏刷新可异步重拉上下文
        self.assertIsNotNone(dwg_win.dialog.btn_refresh)
        dwg_win.dialog._on_refresh()
        self.assertTrue(dwg_win.dialog.wait_for_idle())

        # 关闭单体图窗体后自动从 Dock 注销，且切换液体主题对剩余窗体实时同步且不报错
        dwg_win.dialog.close()
        self.assertNotIn("makedwg", w._open_windows)
        mgr = get_theme_manager()
        orig_theme = mgr.current_theme
        try:
            mgr.apply_theme("dark" if orig_theme == "light" else "light", persist=False)
            mgr.apply_theme(orig_theme, persist=False)
        finally:
            if mgr.current_theme != orig_theme:
                mgr.apply_theme(orig_theme, persist=False)

        # 封边无缺层时后台直跑不弹窗
        class _ReadyFengbianDockService(_PreviewDockService):
            def create_tool_service(self, tool_id: str) -> object:
                if tool_id == "fengbian_2l":
                    return _PreviewFengbianService("2l", simulate_missing=False)
                return super().create_tool_service(tool_id)

        dock2 = self._track(DockWindow(_ReadyFengbianDockService(), preview_mode=True))
        dock2.widget._on_click_tool(dock2.widget._tools_by_id["fengbian_2l"])
        self.assertTrue(dock2.widget.wait_for_launches())
        self.assertNotIn("fengbian_2l", dock2.widget._open_windows)
        self.assertFalse(dock2.widget.feedback_label.isHidden())
        self.assertIn("预览执行成功", dock2.widget.feedback_label.text())


if __name__ == "__main__":
    unittest.main()
