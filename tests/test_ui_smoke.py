"""前端 PyQt5 无头回归冒烟测试（纳入 unittest discover，防止 UI 回归零覆盖）。"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import mock
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.core.step_naming import (
    PRESET_CUSTOM,
    PRESET_NET_PCS,
    PRESET_ORIG_EDIT,
    StepNamingConfig,
    load_step_naming_config,
)
from xytd_cam.modules.dock import TOOLS
from xytd_cam.ui.add_mark_smt_window import AddMarkSmtWindow
from xytd_cam.ui.align_frame_window import (
    AlignFrameWindow,
    format_spec_preview,
)
from xytd_cam.ui.base_dialog import (
    LAYER_NAME_BADGES,
    AnimatedSwitch,
    BaseToolDialog,
    LayerSelectCard,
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
    CharEditContext,
    CharEditRequest,
    CharEditResult,
    EndholeContext,
    EndholeResult,
    FengbianContext,
    FengbianLayerStatus,
    FengbianResult,
    GerberLayerOption,
    GoldAreaContext,
    GoldAreaRequest,
    GoldAreaResult,
    InstallerContext,
    LayerMeta,
    MakeDwgExportResult,
    MakeDwgResult,
    NetlistCompareContext,
    NetlistCompareReport,
    NetlistCompareRequest,
    NetlistCompareResult,
    NetlistMismatchGroup,
    OutputDxfRequest,
    OutputGerberContext,
    OutputGerberRequest,
    OutputGerberResult,
    SlotAddOneContext,
    SlotAddOneRequest,
    SlotAddOneResult,
    SlotLayerInfo,
    SlotTool,
)
from xytd_cam.ui.dock_window import (
    DockWindow,
    StepNamingDialog,
    _load_dock_prefs,
    _save_dock_prefs,
)
from xytd_cam.ui.endhole_window import EndholeWindow
from xytd_cam.ui.fengbian_window import FengbianWindow
from PyQt5.QtWidgets import QLabel, QMessageBox

from xytd_cam.ui.contracts import COPPER_TOOLS
from xytd_cam.ui.char_edit_window import CharEditWindow
from xytd_cam.ui.copper_script_window import CopperScriptWindow
from xytd_cam.ui.delete_dup_hole_window import DeleteDupHoleWindow
from xytd_cam.ui.line_check_window import LineCheckWindow
from xytd_cam.ui.gold_area_window import GoldAreaWindow
from xytd_cam.ui.netlist_compare_window import NetlistCompareWindow
from xytd_cam.ui.slot_add_one_window import SlotAddOneWindow
from xytd_cam.ui.installer_window import InstallerWindow
from xytd_cam.ui.makedwg_smt_window import MakeDwgSmtWindow
from xytd_cam.ui.makedwg_window import MakeDwgFrameDialog, MakeDwgLayoutPreviewDialog, MakeDwgWindow
from xytd_cam.ui.output_drl_window import OutputDrlWindow
from xytd_cam.ui.output_dxf_window import OutputDxfWindow
from xytd_cam.ui.output_gerber_window import (
    COMMON_SCALE_X,
    COMMON_SCALE_Y,
    OutputGerberWindow,
)
from xytd_cam.ui.output_tgz_window import OutputTgzWindow
from xytd_cam.ui.preview import (
    _PreviewAddMarkSmtService,
    _PreviewAlignFrameService,
    _PreviewCopperScriptService,
    _PreviewDeleteDupHoleService,
    _PreviewDockService,
    _PreviewEndholeService,
    _PreviewFengbianService,
    _PreviewGoldAreaService,
    _PreviewInstallerService,
    _PreviewLineCheckService,
    _PreviewMockService,
    _PreviewNetlistCompareService,
    _PreviewOutputDrlService,
    _PreviewOutputDxfService,
    _PreviewOutputGerberService,
    _PreviewOutputTgzService,
    _PreviewRecorderService,
    _PreviewSlotAddOneService,
    _PreviewStretchEdgeService,
)
from xytd_cam.ui.recorder_window import RecorderWindow
from xytd_cam.ui.stretch_edge_window import StretchEdgeWindow
from xytd_cam.ui.tokens import (
    APP_VERSION,
    MODULE_VERSIONS,
    RECORDER_VERSION,
    _build_app_stylesheet_cached,
    build_app_stylesheet,
    get_active_theme,
    module_version,
    set_active_theme,
)
from xytd_cam.ui.window_utils import (
    _cached_logo_pixmap,
    _cached_vector_icon,
    _cached_vector_pixmap,
    ensure_qss_arrow_icons,
    ensure_qt_app,
    load_logo_pixmap,
    make_vector_icon,
    render_vector_pixmap,
    single_instance_guard,
)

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
            {
                "XYTD_EXPORT_STATE_PATH": str(Path(self._export_state_dir.name) / "export_dir_state.json"),
                "XYTD_THEME_PREFS_PATH": str(Path(self._export_state_dir.name) / "dock_prefs.json"),
            },
        )
        self._export_state_patch.start()

    def tearDown(self) -> None:
        for win in reversed(self._windows):
            widget = getattr(win, "dialog", None) or getattr(win, "widget", None)
            if widget is not None:
                if hasattr(widget, "wait_for_idle"):
                    widget.wait_for_idle()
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
        self.assertEqual(len(backend_ids), len(set(backend_ids)))
        for tool in TOOLS:
            self.assertEqual(tool.badge, module_version(tool.tool_id))
            if tool.enabled and tool.tool_id != "select_pad":
                self.assertTrue(callable(DockWindow._window_factory(tool.tool_id)), tool.tool_id)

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
            ("makedwg_smt", self._track(MakeDwgSmtWindow(_PreviewMockService(frame_variant="smt")))),
            ("output_tgz", self._track(OutputTgzWindow(_PreviewOutputTgzService()))),
            ("output_gerber", self._track(OutputGerberWindow(_PreviewOutputGerberService()))),
            ("endhole", self._track(EndholeWindow(_PreviewEndholeService()))),
            ("fengbian_pnl", self._track(FengbianWindow(_PreviewFengbianService("pnl")))),
            ("fengbian_set", self._track(FengbianWindow(_PreviewFengbianService("set")))),
            ("char_edit", self._track(CharEditWindow(_PreviewDockService().create_tool_service("char_edit")))),
            *((name, self._track(CopperScriptWindow(_PreviewCopperScriptService(name), tool_id=name)))
              for name in COPPER_TOOLS),
        )
        for tool_id, win in simple_windows:
            self.assertIn(module_version(tool_id), win.dialog.windowTitle())

    def test_recorder_failed_package_retries_only_after_directory_selection(self):
        from PyQt5.QtWidgets import QFileDialog
        from xytd_cam.ui.contracts import RecorderExportResult
        service = _PreviewRecorderService()
        service.stop_and_export = mock.Mock(side_effect=[
            RecorderExportResult(False, message="locked"),
            RecorderExportResult(True, zip_path="test.zip", clean_command_count=1),
        ])
        service.cancel_recording = mock.Mock()
        window = self._track(RecorderWindow(service))
        window._on_primary_clicked()
        window._on_poll_tick()
        with mock.patch.object(window, "show_error"):
            window._on_primary_clicked()
        self.assertFalse(window._poll_timer.isActive())
        self.assertFalse(window.note_input.isEnabled())
        self.assertFalse(window.name_input.isEnabled())
        self.assertIn("重试", window.btn_ok.text())
        with mock.patch("xytd_cam.ui.recorder_window.show_confirm_dialog", return_value=False):
            self.assertFalse(window.close())
        service.cancel_recording.assert_not_called()
        with mock.patch.object(QFileDialog, "getExistingDirectory", side_effect=["", self._export_state_dir.name]):
            window._on_primary_clicked()
            self.assertEqual(service.stop_and_export.call_count, 1)
            window._on_primary_clicked()
        self.assertEqual(service.stop_and_export.call_count, 2)
        self.assertEqual(Path(service.stop_and_export.call_args.args[0].output_dir), Path(self._export_state_dir.name))
        self.assertEqual(window.btn_ok.text(), "开始录制")
        self.assertTrue(window.name_input.isEnabled())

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

    def test_endhole_drill_layers_are_flat_single_select(self):
        """加尾孔：目标层平铺单选、只显示 DRILL 属性层；点选后请求指向该层。"""
        win = self._track(EndholeWindow(_PreviewEndholeService()))
        dlg = win.dialog
        # 只保留 DRILL 属性层（f01/pth），非钻孔层（gtl/gbl）不显示
        self.assertEqual({item.name for item in dlg._layers}, {"f01", "pth"})
        self.assertEqual(set(dlg._layer_rows), {"f01", "pth"})
        self.assertFalse(hasattr(dlg, "layer_combo"), "不应再有下拉框")
        # 默认不选层
        self.assertEqual(dlg._current_layer(), "")
        self.assertFalse(any(row._checked for row in dlg._layer_rows.values()))
        # 单选：点 pth 后仅它勾选
        dlg._on_select_layer("pth")
        self.assertEqual(dlg._current_layer(), "pth")
        self.assertTrue(dlg._layer_rows["pth"]._checked)
        self.assertFalse(dlg._layer_rows["f01"]._checked)
        # 再点 f01 → 切换到 f01，pth 取消（异步刀径加载会置 busy，测试里先复位）
        dlg._set_busy(False)
        dlg._on_select_layer("f01")
        self.assertEqual(dlg._current_layer(), "f01")
        self.assertTrue(dlg._layer_rows["f01"]._checked)
        self.assertFalse(dlg._layer_rows["pth"]._checked)
        self.assertEqual(dlg._build_request().drill_layer, "f01")

    def test_endhole_same_layer_in_new_job_requires_explicit_selection(self):
        service = mock.Mock()
        first = _PreviewEndholeService().load_context()
        second = replace(first, job="JOB_B", tools_by_layer=(("f01", (410.0, 600.0)),))
        service.load_context.side_effect = [first, second]
        service.load_tools.return_value = (410.0, 600.0)
        dlg = self._track(EndholeWindow(service))
        dlg._on_select_layer("f01")
        self.assertTrue(dlg.btn_ok.isEnabled())
        dlg._on_refresh()
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg._layer_rows["f01"]._checked)
        self.assertEqual(dlg._current_layer(), "")
        self.assertEqual(dlg.preview_list.count(), 0)
        self.assertFalse(dlg.btn_ok.isEnabled())
        dlg._on_apply()
        service.apply.assert_not_called()
        dlg._on_select_layer("f01")
        self.assertEqual(dlg._tool_sizes, (410.0, 600.0))
        service.load_tools.assert_not_called()

    def test_endhole_refresh_failure_discards_previous_preview_and_blocks_apply(self):
        service = mock.Mock()
        service.load_context.side_effect = RuntimeError("context unavailable")
        dlg = self._track(EndholeWindow(service, _PreviewEndholeService().load_context()))
        dlg._on_select_layer("f01")
        with patch.object(dlg, "show_error") as error:
            dlg._on_refresh()
            self.assertTrue(dlg.wait_for_idle())
            error.assert_called_once()
        self.assertEqual(dlg.preview_list.count(), 0)
        self.assertFalse(dlg.btn_ok.isEnabled())
        dlg._on_select_layer("pth")
        dlg._on_apply()
        service.apply.assert_not_called()
        service.load_tools.assert_not_called()

    def test_endhole_changing_step_invalidates_preview_before_tool_read_finishes(self):
        service = mock.Mock()
        dlg = self._track(EndholeWindow(service, _PreviewEndholeService().load_context()))
        dlg._on_select_layer("f01")
        with patch.object(dlg, "run_async") as call:
            dlg.step_combo.setCurrentText("edit")
            self.assertEqual(dlg.preview_list.count(), 0)
            self.assertFalse(dlg.btn_ok.isEnabled())
            call.call_args.kwargs["on_error"](RuntimeError("tool read failed"))
        self.assertEqual(dlg._tool_sizes, ())
        dlg._on_apply()
        service.apply.assert_not_called()

    def test_endhole_stale_tool_read_cannot_follow_a_different_step(self):
        service = mock.Mock()
        dlg = self._track(EndholeWindow(service, _PreviewEndholeService().load_context()))
        dlg._on_select_layer("f01")
        with patch.object(dlg, "run_async") as call:
            dlg.step_combo.setCurrentText("edit")
            dlg.step_combo.setCurrentText("set")
            call.call_args.kwargs["on_success"]((200.0,))
        self.assertEqual(dlg.preview_list.count(), 0)
        self.assertFalse(dlg.btn_ok.isEnabled())
        dlg._on_apply()
        service.apply.assert_not_called()

    def test_endhole_preview_change_requires_refresh_and_a_second_user_action(self):
        service = mock.Mock()
        old = (200.0, 201.0)
        new = old + (300.0,)
        first = replace(_PreviewEndholeService().load_context(), tools_by_layer=(("f01", old),))
        service.load_context.side_effect = [first, replace(first, tools_by_layer=(("f01", new),))]
        service.load_tools.return_value = new
        service.apply.side_effect = [EndholeResult(False, "f01", message="刀径已变化，请刷新后重新确认。"),
                                     EndholeResult(True, "f01")]
        dlg = self._track(EndholeWindow(service))
        dlg._on_select_layer("f01")
        with patch.object(dlg, "show_error") as error:
            dlg._on_apply()
            self.assertTrue(dlg.wait_for_idle())
            error.assert_called_once()
            self.assertIn("刀径已变化", error.call_args.args[1])
            self.assertTrue(dlg.feedback_banner.isHidden())
            service.apply.assert_called_once_with(dlg._build_request(), expected_tool_sizes_um=old)
            self.assertEqual(dlg.preview_list.count(), 0)
            self.assertFalse(dlg.btn_ok.isEnabled())
            dlg._on_apply()
            self.assertEqual(service.apply.call_count, 1)
            dlg._on_refresh()
            self.assertTrue(dlg.wait_for_idle())
            self.assertEqual(dlg.preview_list.count(), 3)
            self.assertEqual(service.apply.call_count, 1)
            self.assertTrue(dlg.btn_ok.isEnabled())
            request = dlg._build_request()
            dlg._on_apply()
            self.assertTrue(dlg.wait_for_idle())
            service.apply.assert_called_with(request, expected_tool_sizes_um=new)
            self.assertFalse(dlg.feedback_banner.isHidden())
            self.assertEqual(dlg.feedback_banner.level, "success")
            self.assertIn("f01", dlg.feedback_banner.label.text())

    def test_endhole_lost_reply_locks_repeat_writes_until_manual_refresh(self):
        service = mock.Mock()
        service.apply.side_effect = RuntimeError("pipe broken")
        dlg = self._track(EndholeWindow(service, _PreviewEndholeService().load_context()))
        dlg._on_select_layer("f01")
        with patch.object(dlg, "show_error") as error:
            dlg._on_apply()
            self.assertTrue(dlg.wait_for_idle())
            self.assertIn("pipe broken", error.call_args.args[1])
            self.assertIn("核对", error.call_args.args[1])
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertEqual(dlg.preview_list.count(), 0)
        dlg._on_select_layer("pth")
        dlg._on_apply()
        self.assertEqual(service.apply.call_count, 1)
        service.load_tools.assert_not_called()

    def test_endhole_timeout_does_not_suggest_retrying_an_unconfirmed_write(self):
        from xytd_cam.core.rpc_bridge import RpcError

        service = mock.Mock()
        service.apply.side_effect = RpcError("timeout")
        dlg = self._track(EndholeWindow(service, _PreviewEndholeService().load_context()))
        dlg._on_select_layer("f01")
        with patch.object(dlg, "show_error") as error:
            dlg._on_apply()
            self.assertTrue(dlg.wait_for_idle())
        message = error.call_args.args[1]
        self.assertIn("超时", message)
        self.assertNotIn("重试", message)
        self.assertIn("不要重复执行", message)
        self.assertFalse(dlg.btn_ok.isEnabled())

    def test_endhole_preview_keeps_fractional_micron_diameters(self):
        service = _PreviewEndholeService()
        ctx = replace(service.load_context(), tools_by_layer=(("f01", (250.0, 250.5)),))
        dlg = self._track(EndholeWindow(service, ctx))
        dlg._on_select_layer("f01")
        for idx, expected in enumerate(("r250 (0.250mm)", "r250.5 (0.2505mm)")):
            row = dlg.preview_list.itemWidget(dlg.preview_list.item(idx))
            self.assertIn(expected, [label.text() for label in row.findChildren(QLabel)])

    def test_endhole_preview_keeps_submicron_coordinates_at_large_offsets(self):
        from xytd_cam.ui.liquid_theme import get_theme_manager
        from xytd_cam.ui.tokens import THEME_DARK, THEME_LIGHT

        ctx = replace(_PreviewEndholeService().load_context(), tools_by_layer=(("f01", (200.0, 201.0, 300.0)),))
        dlg = self._track(EndholeWindow(_PreviewEndholeService(), ctx))
        dlg._on_select_layer("f01")
        dlg.x_spin.setValue(1000.004)
        dlg.y_spin.setValue(-1000.004)
        for idx, x in enumerate(("1000.004", "1001.2045", "1002.455")):
            row = dlg.preview_list.itemWidget(dlg.preview_list.item(idx))
            text = " ".join(label.text() for label in row.findChildren(QLabel))
            self.assertIn(f"X={x}", text)
            self.assertIn("Y=-1000.004", text)
        self.assertIn("(1000.004, -1000.004)", dlg.span_label.text())
        self.assertIn("(1002.455, -1000.004)", dlg.span_label.text())
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, get_active_theme(), persist=False)
        dlg.resize(dlg.minimumSize())
        dlg.show()
        for theme in (THEME_LIGHT, THEME_DARK):
            manager.apply_theme(theme, persist=False)
            self._app.processEvents()
            self.assertEqual(dlg.preview_list.horizontalScrollBar().maximum(), 0)
            self.assertGreaterEqual(dlg.span_label.height(), dlg.span_label.heightForWidth(dlg.span_label.width()))
            for idx in range(dlg.preview_list.count()):
                row = dlg.preview_list.itemWidget(dlg.preview_list.item(idx))
                for label in row.findChildren(QLabel):
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), label.text())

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
        visible_items = [
            dlg.layer_list.item(i) for i in range(dlg.layer_list.count()) if not dlg.layer_list.item(i).isHidden()
        ]
        self.assertEqual(len(visible_items), 1)
        dlg._toggle_layer("fr4-b")
        dlg.search_input.setText("")
        dlg._toggle_layer("gtl")
        self.assertEqual(dlg.get_selected_layers(), ["gtl", "fr4-b"])

    def test_makedwg_frame_toggle_settings_dialog_and_request_payload(self):
        captured = []
        exported = []

        class _CaptureService(_PreviewMockService):
            def run(self, request):
                captured.append(request)
                return super().run(request)

            def export_dwg(self, request):
                exported.append(request)
                return super().export_dwg(request)

        service = _CaptureService()
        win = self._track(MakeDwgWindow(service))
        dlg = win.dialog
        self.assertTrue(dlg.frame_toggle.is_checked())
        self.assertIn("冯威", dlg.frame_toggle._sub.text())
        self.assertIn("A0", dlg.frame_toggle._sub.text())

        # 通过设置弹窗修改绘图姓名与版本并持久化
        frame_dlg = self._track(MakeDwgFrameDialog(dlg, job="2s43600a0", config=dlg._frame_config))
        frame_dlg._inputs["drawer"].setText("张三")
        frame_dlg._inputs["revision"].setText("A1")
        frame_dlg._inputs["change_note"].setText("二版修改")
        frame_dlg._on_save()
        self.assertIsNotNone(frame_dlg.saved_config)
        self.assertEqual(frame_dlg.saved_config.drawer, "张三")
        self.assertEqual(frame_dlg.saved_config.revision, "A1")

        # 重开主窗体应自动恢复记忆配置，且生成/导出请求均携带最新图框配置
        win2 = self._track(MakeDwgWindow(service))
        dlg2 = win2.dialog
        self.assertTrue(dlg2.frame_toggle.is_checked())
        self.assertIn("张三", dlg2.frame_toggle._sub.text())
        self.assertIn("A1", dlg2.frame_toggle._sub.text())
        dlg2._toggle_layer("gtl")
        dlg2._on_confirm()
        self.assertTrue(dlg2.wait_for_idle())
        self.assertEqual(len(captured), 1)
        self.assertTrue(captured[0].add_frame)
        self.assertIsNotNone(captured[0].frame_config)
        self.assertEqual(captured[0].frame_config.drawer, "张三")
        self.assertEqual(captured[0].frame_config.revision, "A1")
        self.assertIn("参考框", dlg2.status_label.text())

        dlg2.dir_card.path_input.setText(self._export_state_dir.name)
        dlg2._on_export_dwg()
        self.assertTrue(dlg2.wait_for_idle())
        self.assertEqual(len(exported), 1)
        self.assertTrue(exported[0].add_frame)
        self.assertIsNotNone(exported[0].frame_config)
        self.assertEqual(exported[0].frame_config.drawer, "张三")
        self.assertEqual(exported[0].frame_config.revision, "A1")

        # 关闭开关后持久化，生成与导出均走裸跑无框模式
        dlg2.frame_toggle._trigger_toggle()
        self.assertFalse(dlg2.frame_toggle.is_checked())
        self.assertIn("已关闭", dlg2.frame_toggle._sub.text())
        dlg2._on_confirm()
        self.assertTrue(dlg2.wait_for_idle())
        self.assertEqual(len(captured), 2)
        self.assertFalse(captured[1].add_frame)
        self.assertIsNone(captured[1].frame_config)

        dlg2._on_export_dwg()
        self.assertTrue(dlg2.wait_for_idle())
        self.assertEqual(len(exported), 2)
        self.assertFalse(exported[1].add_frame)
        self.assertIsNone(exported[1].frame_config)

    def test_makedwg_resume_export_after_failure_then_clear_on_success(self):
        progress = {}
        ctx = _PreviewMockService().load_context()
        service = mock.Mock(wraps=_PreviewMockService())
        first = self._track(MakeDwgWindow(service, ctx, progress=progress))
        first._toggle_layer("gtl")
        first.btn_ok.click()
        self.assertTrue(first.wait_for_idle())
        first.dir_card.path_input.setText(self._export_state_dir.name)
        first.dir_card.set_auto_sort(False)
        first.close()

        # 工作台再次启动同一工具会新建服务对象。仅允许使用新矩阵核实过的目标层。
        live = replace(ctx, job=ctx.job.lower(), layers=ctx.layers + (LayerMeta("edit-dwg"),))
        reopened_service = mock.Mock(wraps=_PreviewMockService())
        reopened_service.load_context.return_value = live
        resumed = self._track(MakeDwgWindow(reopened_service, progress=progress))
        reopened_service.load_context.assert_called_once_with(resume_keys=((ctx.job.lower(), "edit"),))
        self.assertEqual(resumed.get_selected_layers(), ["gtl"])
        self.assertEqual(resumed.dir_card.output_dir(), self._export_state_dir.name)
        self.assertFalse(resumed.dir_card.auto_sort_enabled())
        self.assertFalse(resumed.btn_export_dwg.isHidden())
        self.assertIn("已恢复", resumed.status_label.text())
        reopened_service.run.assert_not_called()
        reopened_service.export_dwg.assert_not_called()
        reopened_service.export_dwg.return_value = MakeDwgExportResult(False, message="目录不可写")
        with patch.object(resumed, "show_error") as error:
            resumed._on_primary_action()
            self.assertTrue(resumed.wait_for_idle())
            error.assert_called_once()
        request = reopened_service.export_dwg.call_args.args[0]
        self.assertEqual((request.job, request.step, request.output_layer), (live.job, "edit", "edit-dwg"))
        self.assertFalse(request.auto_sort)
        resumed.close()

        retry = self._track(MakeDwgWindow(service, live, progress=progress))
        self.assertFalse(retry.export_panel.isHidden())
        retry._on_primary_action()
        self.assertTrue(retry.wait_for_idle())
        self.assertEqual(progress, {})
        self.assertTrue(retry.export_panel.isHidden())
        self.assertNotIn("edit-dwg", [layer.name for layer in retry._layers])
        retry._on_export_dwg()
        self.assertEqual(service.export_dwg.call_count, 1)
        self.assertEqual(service.run.call_count, 1)
        retry.close()
        fresh = self._track(MakeDwgWindow(service, live, progress=progress))
        self.assertTrue(fresh.export_panel.isHidden())
        self.assertEqual(fresh.get_selected_layers(), [])
        self.assertTrue(fresh.btn_restart.isHidden())

    def test_makedwg_step_refresh_and_restart_are_isolated(self):
        service = mock.Mock(wraps=_PreviewMockService())
        ctx = _PreviewMockService().load_context()
        dlg = self._track(MakeDwgWindow(service, ctx))
        dlg._toggle_layer("gtl")
        dlg._on_confirm()
        self.assertTrue(dlg.wait_for_idle())
        dlg.step_combo.setCurrentText("set")
        self.assertTrue(dlg.export_panel.isHidden())
        self.assertEqual(dlg.get_selected_layers(), [])
        dlg._on_export_dwg()
        service.export_dwg.assert_not_called()
        dlg._toggle_layer("gbl")
        live = replace(ctx, layers=ctx.layers + (LayerMeta("edit-dwg"),))
        service.load_context.return_value = replace(live, step="set")
        dlg.step_combo.setCurrentText("edit")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.get_selected_layers(), ["gtl"])
        self.assertFalse(dlg.export_panel.isHidden())

        service.load_context.return_value = replace(live, job="other")
        dlg._on_refresh()
        self.assertTrue(dlg.wait_for_idle())
        self.assertTrue(dlg.export_panel.isHidden())
        self.assertEqual(dlg.get_selected_layers(), [])
        service.load_context.return_value = live
        dlg._on_refresh()
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.export_panel.isHidden())
        dlg.btn_restart.click()
        self.assertTrue(dlg.export_panel.isHidden())
        self.assertEqual(dlg.get_selected_layers(), [])
        dlg.close()
        fresh = self._track(MakeDwgWindow(service, live))
        self.assertTrue(fresh.export_panel.isHidden())
        fresh.step_combo.setCurrentText("set")
        self.assertEqual(fresh.get_selected_layers(), ["gbl"])
        self.assertEqual(service.run.call_count, 1)

    def test_makedwg_missing_output_or_failed_regeneration_invalidates_export(self):
        service = mock.Mock(wraps=_PreviewMockService())
        ctx = _PreviewMockService().load_context()
        live = replace(ctx, layers=ctx.layers + (LayerMeta("edit-dwg"),))
        for failure in ("missing", "result", "exception"):
            with self.subTest(failure=failure):
                progress = {}
                dlg = self._track(MakeDwgWindow(service, live, progress=progress))
                self.assertTrue(dlg.export_panel.isHidden())
                dlg._toggle_layer("gtl")
                dlg._toggle_layer("gbl")
                dlg._on_confirm()
                self.assertTrue(dlg.wait_for_idle())
                self.assertFalse(dlg.export_panel.isHidden())
                if failure == "missing":
                    service.load_context.return_value = replace(
                        ctx, layers=tuple(layer for layer in ctx.layers if layer.name != "gbl"),
                    )
                    dlg._on_refresh()
                    self.assertTrue(dlg.wait_for_idle())
                    self.assertEqual(dlg.get_selected_layers(), ["gtl"])
                    self.assertIn("失效", dlg.status_label.text())
                else:
                    reason = (RuntimeError("超时") if failure == "exception"
                              else lambda _: MakeDwgResult(False, "edit-dwg", message="生成中断"))
                    with patch.object(service, "run", side_effect=reason), patch.object(dlg, "show_error") as error:
                        dlg._on_confirm()
                        self.assertTrue(dlg.wait_for_idle())
                        error.assert_called_once()
                self.assertTrue(dlg.export_panel.isHidden())
                dlg.close()
                retry = self._track(MakeDwgWindow(service, live, progress=progress))
                self.assertTrue(retry.export_panel.isHidden())
                self.assertIn("gtl", retry.get_selected_layers())
                self.assertTrue(retry.btn_ok.isEnabled())
                retry.close()
        service.export_dwg.assert_not_called()

    def test_makedwg_preserves_frame_and_distinguishes_pending_selection_from_output(self):
        from xytd_cam.core.makedwg_frame import load_makedwg_frame_config, save_makedwg_frame_config

        service = mock.Mock(wraps=_PreviewMockService())
        first = self._track(MakeDwgWindow(service))
        frame = first._frame_config
        first._toggle_layer("gtl")
        first._on_confirm()
        self.assertTrue(first.wait_for_idle())
        first._toggle_layer("gbl")
        first.close()
        changed = save_makedwg_frame_config(replace(frame, enabled=False, drawer="李工", revision="A2"))
        resumed = self._track(MakeDwgWindow(service))
        self.assertEqual(resumed._frame_config, frame)
        self.assertTrue(resumed.frame_toggle.is_checked())
        self.assertEqual(load_makedwg_frame_config(), changed)
        self.assertEqual(resumed.get_selected_layers(), ["gbl", "gtl"])
        self.assertIn("选层已变", resumed.export_hint.text())
        self.assertIn("gtl", resumed.export_hint.toolTip())
        self.assertNotIn("gbl", resumed.export_hint.toolTip())
        resumed.dir_card.path_input.setText(self._export_state_dir.name)
        resumed._on_export_dwg()
        self.assertTrue(resumed.wait_for_idle())
        self.assertEqual(service.run.call_count, 1)
        self.assertEqual(service.export_dwg.call_args.args[0].frame_config, frame)

    def test_makedwg_refresh_failure_blocks_old_actions_until_successful_refresh(self):
        service = mock.Mock(wraps=_PreviewMockService())
        dlg = self._track(MakeDwgWindow(service))
        dlg._toggle_layer("gtl")
        dlg._on_confirm()
        self.assertTrue(dlg.wait_for_idle())
        dlg.dir_card.path_input.setText(self._export_state_dir.name)
        with patch.object(dlg, "show_error"), patch.object(service, "load_context", side_effect=RuntimeError("离线")):
            dlg._on_refresh()
            self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.btn_export_dwg.isEnabled())
        self.assertFalse(dlg.btn_ok.isEnabled())
        dlg._on_primary_action()
        dlg._on_confirm()
        self.assertEqual(service.run.call_count, 1)
        service.export_dwg.assert_not_called()
        dlg.btn_refresh.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertTrue(dlg.btn_export_dwg.isEnabled())
        self.assertEqual(dlg.dir_card.output_dir(), self._export_state_dir.name)

    def test_makedwg_preview_apply_resume_and_automatic_layer_deletion(self):
        from xytd_cam.core.makedwg_frame import load_makedwg_frame_config

        service = mock.Mock(wraps=_PreviewMockService())
        progress = {}
        win = self._track(MakeDwgWindow(service, progress=progress))
        win.btn_preview.click()
        service.preview_layout.assert_not_called()
        win._toggle_layer("gtl")
        win._toggle_layer("gbl")

        def tune(dialog):
            dialog.col_gap_spin.setValue(12.5)
            dialog.row_gap_spin.setValue(4.0)
            dialog.max_cols_spin.setValue(2)
            dialog.rotation_combo.setCurrentIndex(dialog.rotation_combo.findData(270))
            dialog.mirror.setCurrentIndex(1)
            dialog.clip_toggle._trigger_toggle()
            dialog.fill_ratio_spin.setValue(0.76)
            dialog._on_apply()
            dialog.wait_for_idle()
            return dialog.result()

        with patch.object(MakeDwgLayoutPreviewDialog, "show_modal", tune):
            win.btn_preview.click()
            self.assertTrue(win.wait_for_idle())
        self.assertEqual(service.preview_layout.call_count, 2)
        service.run.assert_not_called()
        self.assertEqual(load_makedwg_frame_config().max_fill_ratio, 0.76)
        edited = service.preview_layout.call_args.args[0]
        self.assertEqual((edited.row_gap_mm, edited.col_gap_mm, edited.max_cols, edited.rotation_deg),
                         (4.0, 12.5, 2, 270))
        self.assertFalse(edited.clip_outside)
        self.assertEqual(edited.mirror_mode, "y_mirror")
        win.step_combo.setCurrentText("set")
        self.assertTrue(win._options.clip_outside)
        self.assertEqual(win._options.mirror_mode, "mirror")
        self.assertEqual(win._options.rotation_deg, -1)
        self.assertEqual((win._options.col_gap_mm, win._options.row_gap_mm, win._options.max_cols), (12.5, 4, 2))
        win.step_combo.setCurrentText("edit")
        win._on_confirm()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(service.run.call_args.args[0], edited)
        self.assertFalse(hasattr(win, "cleanup_toggle"))
        self.assertIn("删除新建层", win.export_hint.text())
        win._on_confirm()
        self.assertTrue(win.wait_for_idle())
        win.close()
        resumed = self._track(MakeDwgWindow(service, progress=progress))
        self.assertEqual(resumed._options, win._options)
        self.assertIn("删除新建层", resumed.export_hint.text())
        resumed.dir_card.path_input.setText(self._export_state_dir.name)
        resumed._on_export_dwg()
        self.assertTrue(resumed.wait_for_idle())
        self.assertTrue(service.export_dwg.call_args.args[0].cleanup_after_export)
        self.assertEqual(service.export_dwg.call_args.args[0].created_layers, ("edit-dwg", "edit-dwg-frame"))
        self.assertFalse(resumed._generated_layer)
        self.assertTrue(resumed.export_panel.isHidden())
        self.assertFalse(progress)

    def test_makedwg_preview_enter_updates_in_place_and_only_apply_closes(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from PyQt5.QtWidgets import QPushButton

        service = _PreviewMockService()
        win = self._track(MakeDwgWindow(service))
        request = win._build_request(["gbl", "gtl"])
        preview = mock.Mock(wraps=service.preview_layout)
        dlg = self._track(MakeDwgLayoutPreviewDialog(
            win, preview=service.preview_layout(request), request=request, preview_fn=preview))
        dlg.show()
        self._app.processEvents()
        for count, (spin, text, key) in enumerate((
            (dlg.max_cols_spin, "1", Qt.Key_Return),
            (dlg.row_gap_spin, "12.5", Qt.Key_Enter),
            (dlg.col_gap_spin, "15", Qt.Key_Return),
            (dlg.fill_ratio_spin, "0.74", Qt.Key_Enter),
        ), 1):
            spin.setFocus()
            spin.selectAll()
            QTest.keyClicks(spin, text)
            self.assertEqual(preview.call_count, count - 1)
            QTest.keyClick(spin, key)
            self.assertTrue(dlg.wait_for_idle())
            self.assertTrue(dlg.isVisible())
            self.assertTrue(spin.hasFocus())
            self.assertEqual(preview.call_count, count)
            self.assertEqual(dlg.canvas._preview, service.preview_layout(dlg.preview_request))
        self.assertEqual(dlg.canvas._preview.columns, 1)
        self.assertEqual(dlg.preview_request.row_gap_mm, 12.5)
        self.assertEqual(dlg.preview_request.col_gap_mm, 15)
        self.assertEqual(dlg.preview_request.frame_config.max_fill_ratio, 0.74)
        self.assertNotIn("重新预览", [btn.text() for btn in dlg.findChildren(QPushButton)])
        dlg.btn_ok.click()
        self.assertEqual(dlg.result(), dlg.Accepted)
        self.assertEqual(preview.call_count, 4)

    def test_makedwg_preview_remembers_applied_numbers_per_tool_across_jobs(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest

        def open_job(job, smt=False):
            service = _PreviewMockService(frame_variant="smt" if smt else "dwg")
            cls = MakeDwgSmtWindow if smt else MakeDwgWindow
            win = self._track(cls(service, replace(service.load_context(), job=job), progress={}))
            win._toggle_layer("gw-gtp" if smt else "gtl")
            return win

        def edit(win, gap, *, cancel=False):
            def tune(dialog):
                dialog.show()
                dialog.col_gap_spin.setValue(gap)
                dialog.row_gap_spin.setValue(5)
                dialog.max_cols_spin.setValue(2)
                if cancel:
                    dialog.fill_ratio_spin.setValue(0.65)
                if not gap:
                    dialog.reset_btn.click()
                QTest.keyClick(dialog.row_gap_spin, Qt.Key_Return)
                dialog.wait_for_idle()
                (dialog.btn_cancel if cancel else dialog.btn_ok).click()
                return dialog.result()

            with patch.object(MakeDwgLayoutPreviewDialog, "show_modal", tune):
                win.btn_preview.click()
                self.assertTrue(win.wait_for_idle())

        edit(open_job("job1"), 12.5)
        smt = open_job("job1", smt=True)
        self.assertEqual(smt._options.col_gap_mm, 0)
        edit(smt, 4)
        other = open_job("job2")
        self.assertEqual((other._options.col_gap_mm, other._options.row_gap_mm, other._options.max_cols),
                         (12.5, 5, 2))
        edit(other, 20, cancel=True)
        reopened = open_job("job3")
        self.assertEqual(reopened._options.col_gap_mm, 12.5)
        self.assertEqual(reopened._frame_config.max_fill_ratio, 0.86)
        edit(reopened, 0)
        auto = open_job("job4")._options
        self.assertEqual((auto.col_gap_mm, auto.row_gap_mm, auto.max_cols), (0, 0, 0))
        self.assertEqual(open_job("job4", smt=True)._options.col_gap_mm, 4)

    def test_makedwg_preview_auto_updates_and_failed_enter_allows_retry(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest

        service = _PreviewMockService()
        win = self._track(MakeDwgWindow(service))
        request = win._build_request(["gtl", "gbl"])
        initial = service.preview_layout(request)
        preview = mock.Mock(wraps=service.preview_layout)
        dlg = self._track(MakeDwgLayoutPreviewDialog(
            win, preview=initial, request=request, preview_fn=preview))
        dlg.show()
        dlg.rotation_combo.setCurrentIndex(dlg.rotation_combo.findData(90))
        dlg.mirror.setCurrentIndex(1)
        dlg.clip_toggle._trigger_toggle()
        QTest.qWait(350)
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(preview.call_count, 1)
        self.assertEqual(dlg.canvas._preview.rotation_deg, 90)
        self.assertEqual(dlg.canvas._preview.mirror_mode, "y_mirror")
        self.assertFalse(dlg.preview_request.clip_outside)
        good = dlg.canvas._preview
        preview.return_value = replace(initial, ok=False, message="读取失败")
        dlg.max_cols_spin.setValue(1)
        QTest.keyClick(dlg.max_cols_spin, Qt.Key_Return)
        self.assertTrue(dlg.wait_for_idle())
        self.assertTrue(dlg.isVisible())
        self.assertEqual(dlg.status_label.text(), "读取失败")
        self.assertIs(dlg.canvas._preview, good)
        preview.side_effect = service.preview_layout
        QTest.keyClick(dlg.max_cols_spin, Qt.Key_Return)
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.canvas._preview.columns, 1)
        self.assertTrue(dlg.isVisible())
        dlg.reject()

    def test_makedwg_preview_narrow_themes_and_disabled_frame_after_refresh(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest

        self.addCleanup(set_active_theme, get_active_theme())
        service = _PreviewMockService()
        win = self._track(MakeDwgWindow(service))
        win.frame_toggle._trigger_toggle()
        request = win._build_request(["gbl", "gtl"])
        preview = service.preview_layout(request)
        for theme in ("dark", "light"):
            with self.subTest(theme=theme):
                set_active_theme(theme)
                dlg = self._track(MakeDwgLayoutPreviewDialog(
                    win, preview=preview, request=request, preview_fn=service.preview_layout))
                dlg.setStyleSheet(build_app_stylesheet(theme=theme))
                dlg.resize(680, 560)
                dlg.show()
                dlg.max_cols_spin.setValue(1)
                QTest.keyClick(dlg.max_cols_spin, Qt.Key_Return)
                self.assertTrue(dlg.wait_for_idle())
                self.assertEqual(dlg.canvas._preview.columns, 1)
                self.assertFalse(dlg.fill_ratio_spin.isEnabled())
                self.assertEqual(dlg.width(), 680)
                self.assertFalse(dlg.grab().isNull())
                for control in (dlg.clip_toggle, dlg.mirror, dlg.reset_btn, dlg.btn_ok):
                    self.assertTrue(control.isVisible())
                    self.assertGreater(control.width(), 0)
                dlg.reset_btn.click()
                self.assertEqual(dlg.layout_options().max_cols, 0)
                dlg.reject()
                self.assertEqual(win._options.max_cols, 0)

    def test_makedwg_resume_narrow_themes(self):
        self.addCleanup(set_active_theme, get_active_theme())
        ctx = _PreviewMockService().load_context()
        live = replace(ctx, layers=ctx.layers + (LayerMeta("edit-dwg"),))
        service = _PreviewMockService()
        first = self._track(MakeDwgWindow(service, ctx))
        first._toggle_layer("gtl")
        first._on_confirm()
        self.assertTrue(first.wait_for_idle())
        first.close()
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                set_active_theme(theme)
                dlg = self._track(MakeDwgWindow(service, live))
                dlg.setStyleSheet(build_app_stylesheet(theme=theme))
                dlg.resize(540, dlg.height())
                dlg.show()
                self._app.processEvents()
                self.assertEqual(dlg.width(), 540)
                self.assertFalse(dlg.grab().isNull())
                self.assertNotEqual(dlg.btn_preview.property("variant"), "ghost")
                self.assertGreaterEqual(dlg.export_hint.width(), dlg.export_hint.sizeHint().width())
                for control in (dlg.status_label, dlg.btn_restart, dlg.btn_ok, dlg.btn_export_dwg, dlg.btn_preview):
                    self.assertTrue(control.isVisible())
                    self.assertGreaterEqual(control.width(), control.sizeHint().width())
                dlg.close()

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

    def test_slot_add_one_layer_selection_and_preview(self):
        win = self._track(SlotAddOneWindow(_PreviewSlotAddOneService()))
        dlg = win.dialog
        self.assertIn("槽刀 +2μm", dlg.windowTitle())
        self.assertIn(module_version("slot_add_one"), dlg.windowTitle())
        self.assertIn("shape=slot", dlg.help_badge.toolTip())
        self.assertTrue(dlg.wait_for_idle())

        # 默认只勾选含槽孔刀的层，预览跟随默认层
        self.assertEqual(dlg._selected_layers(), ("f01",))
        self.assertEqual(dlg._preview_layer, "f01")
        rows = {label.text() for label in dlg.preview_list.findChildren(type(dlg.preview_badge))}
        self.assertIn("→ 502 µm", rows)

        # 勾选/取消按层独立生效，并切换该层刀具预览
        dlg._on_toggle_layer("pth")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._selected_layers(), ("f01", "pth"))
        self.assertEqual(dlg._preview_layer, "pth")
        self.assertEqual(dlg.count_label.text(), "已选 2 层")

        dlg._on_toggle_layer("f01")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._selected_layers(), ("pth",))
        # 点哪层看哪层：取消勾选 f01 后预览切到 f01（勾选态与预览互不影响）
        self.assertEqual(dlg._preview_layer, "f01")
        self.assertEqual(dlg.preview_badge.text(), "f01 · 改 1 把")

        # 只选槽孔层 / 清空
        dlg._select_slot_layers()
        self.assertEqual(dlg._selected_layers(), ("f01",))
        dlg._clear_selection()
        self.assertEqual(dlg._selected_layers(), ())
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertIn("没有 shape=slot", dlg.status_label.text())

    def test_slot_preview_sparse_numbers_and_dimensions_fit_after_resize(self):
        self.addCleanup(set_active_theme, get_active_theme())
        tools = (SlotTool(1, "hole", 250, 250), SlotTool(26, "slot", 1000, 1000, 1002),
                 SlotTool(1191, "slot", 1270, 1270, 1272))
        context = SlotAddOneContext("JobX", "edit", ("edit",), (SlotLayerInfo("f01", 3, 2),),
                                    ("f01",), tools_by_layer=(("f01", tools),))
        dlg = self._track(SlotAddOneWindow(mock.Mock(), context)).dialog
        dlg.show()
        for theme, scale in (("light", 1.0), ("dark", 1.25)):
            set_active_theme(theme)
            dlg.setStyleSheet(build_app_stylesheet(scale=scale, theme=theme))
            dlg.on_theme_changed(theme)
            for width in (660, 1720, 660):
                with self.subTest(theme=theme, width=width):
                    dlg.resize(width, dlg.height())
                    self._app.processEvents()
                    view = dlg.preview_list
                    self._app.processEvents()
                    self.assertEqual(dlg.width(), width)
                    self.assertEqual(view.count(), len(tools))
                    positions = set()
                    for index, tool in enumerate(tools):
                        row = view.itemWidget(view.item(index))
                        self.assertLessEqual(row.width(), view.viewport().width())
                        labels = {label.text(): label for label in row.findChildren(type(dlg.preview_badge))}
                        positions.add((labels[tool.shape].x(), labels[tool.shape].width()))
                        self.assertIn(f"#{tool.number}", labels)
                        prefix = f"finish {tool.finish_size_um} / " if tool.changed else ""
                        self.assertIn(f"{prefix}drill {tool.drill_size_um} µm", labels)
                        if tool.changed:
                            self.assertIn(f"→ {tool.new_drill_size_um} µm", labels)
                        for text, label in labels.items():
                            self.assertTrue(row.rect().contains(label.geometry()), text)
                            self.assertFalse(any(label.geometry().intersects(other.geometry())
                                                 for other in labels.values() if other is not label), text)
                            if label.wordWrap():
                                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), text)
                            else:
                                self.assertGreaterEqual(label.width(), label.sizeHint().width(), text)
                        if width == 1720:
                            self.assertFalse(any(label.wordWrap() for label in labels.values()))
                    self.assertEqual(len(positions), 1)
                    self.assertEqual(dlg._selected_layers(), ("f01",))

    @staticmethod
    def _slot_readback_context(drill, *, job="JobX", step="edit", layer="f01"):
        tools = (SlotTool(1, "hole", 200, 200), SlotTool(2, "slot", 500, drill, drill + 2))
        return SlotAddOneContext(
            job, step, ("edit", "pnl"), (SlotLayerInfo(layer, 2, 1),), (layer,),
            tools_by_layer=((layer, tools),),
        )

    def _apply_slot_with_readback(self, readback):
        service = mock.Mock()
        service.apply.return_value = SlotAddOneResult(True, "edit", layers=("f01",), changed=1)
        service.load_context.side_effect = [readback]
        dlg = self._track(SlotAddOneWindow(service, context=self._slot_readback_context(500))).dialog
        with patch.object(dlg, "show_error", return_value=0) as error:
            service.attach_mock(error, "error")
            dlg._on_apply()
            self.assertTrue(dlg.wait_for_idle())
        request = SlotAddOneRequest("JobX", "edit", ("f01",))
        preview = dict(self._slot_readback_context(500).tools_by_layer)
        service.apply.assert_called_once_with(request, preview=preview)
        service.load_context.assert_called_once_with("edit")
        self.assertEqual(service.method_calls[:2], [mock.call.apply(request, preview=preview),
                                                   mock.call.load_context("edit")])
        return dlg, error

    def test_slot_add_one_verifies_current_diameter_before_success_and_refreshes_preview(self):
        dlg, error = self._apply_slot_with_readback(self._slot_readback_context(502))
        error.assert_not_called()
        self.assertFalse(dlg.feedback_banner.isHidden())
        self.assertEqual(dlg.feedback_banner.level, "success")
        self.assertIn("已重新读取并核对刀具表", dlg.feedback_banner.label.text())
        # 本次实际刀径为 502，下一次的预览目标是 504。
        labels = {label.text() for label in dlg.preview_list.findChildren(type(dlg.preview_badge))}
        self.assertIn("finish 500 / drill 502 µm", labels)
        self.assertIn("→ 504 µm", labels)

    def _assert_slot_readback_warning(self, readback):
        dlg, error = self._apply_slot_with_readback(readback)
        self.assertTrue(dlg.feedback_banner.isHidden())
        error.assert_called_once()
        self.assertIn("不要重复执行", error.call_args.args[1])
        self.assertFalse(dlg.btn_ok.isEnabled())
        dlg._on_apply()
        self.assertEqual(dlg._service.apply.call_count, 1)

    def test_slot_lost_first_reply_blocks_reapply_until_successful_refresh(self):
        service = mock.Mock()
        service.apply.return_value = SlotAddOneResult(
            False, "edit", layers=(), message="f01 的 tools_set 未收到完整回复，写入结果未知",
        )
        service.load_context.side_effect = [RuntimeError("断管"), self._slot_readback_context(502)]
        dlg = self._track(SlotAddOneWindow(service, context=self._slot_readback_context(500))).dialog
        with patch.object(dlg, "show_error", return_value=0) as error:
            dlg._on_apply()
            self.assertTrue(dlg.wait_for_idle())
            self.assertIn("结果未知", error.call_args.args[1])
            self.assertIn("刷新", dlg.status_label.text())
            self.assertFalse(dlg.btn_ok.isEnabled())
            dlg._on_apply()
            dlg._on_refresh()
            self.assertTrue(dlg.wait_for_idle())
            self.assertFalse(dlg.btn_ok.isEnabled())
            dlg._on_apply()
            service.apply.assert_called_once()
            dlg._on_refresh()
            self.assertTrue(dlg.wait_for_idle())
            self.assertTrue(dlg.btn_ok.isEnabled())
            self.assertEqual(dlg._preview_tools[-1].drill_size_um, 502)

    def test_slot_add_one_warns_when_readback_still_has_old_diameter(self):
        self._assert_slot_readback_warning(self._slot_readback_context(500))

    def test_slot_add_one_rejects_matching_diameter_from_wrong_job_step_or_layer(self):
        for override in ({"job": "JobY"}, {"step": "pnl"}, {"layer": "f02"}):
            with self.subTest(**override):
                self._assert_slot_readback_warning(self._slot_readback_context(502, **override))

    def test_slot_add_one_warns_when_independent_readback_fails(self):
        self._assert_slot_readback_warning(RuntimeError("刀具表读取失败"))

    def test_slot_add_one_recovers_unread_layer_without_selecting_it(self):
        from dataclasses import replace

        service = mock.Mock()
        context = self._slot_readback_context(500)
        service.load_tools.return_value = (SlotTool(1, "slot", 700, 700, 702),)
        context = replace(context, layers=context.layers + (SlotLayerInfo("other"),))
        dlg = self._track(SlotAddOneWindow(service, context=context)).dialog
        self.assertIn("读取失败", dlg._rows["other"].slot_badge.text())
        dlg._on_preview_layer("other")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._rows["other"].slot_badge.text(), "槽孔 1")
        self.assertEqual(dlg._selected_layers(), ("f01",))
        self.assertEqual(dict(dlg._context.tools_by_layer)["other"], service.load_tools.return_value)

    def test_slot_add_one_refresh_reads_the_step_retained_in_combo(self):
        service = mock.Mock()
        service.load_context.side_effect = [self._slot_readback_context(600, step="pnl"),
                                            self._slot_readback_context(510)]
        dlg = self._track(SlotAddOneWindow(service, context=self._slot_readback_context(500))).dialog
        dlg._on_refresh()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._current_step(), "edit")
        self.assertEqual(dlg._context.step, "edit")
        self.assertEqual(dlg._preview_tools[-1].drill_size_um, 510)
        service.apply.assert_not_called()

    def test_copper_and_duplicate_hole_selection_locks_and_matrix_order(self):
        for dlg in (
            self._track(CopperScriptWindow(_PreviewCopperScriptService("copper_to_mesh"))),
            self._track(DeleteDupHoleWindow(_PreviewDeleteDupHoleService())),
        ):
            with self.subTest(window=type(dlg).__name__):
                names = tuple(dlg._rows)
                self.assertGreaterEqual(len(names), 2)
                self.assertEqual(dlg._selected_layers(), ())
                for name in reversed(names):
                    dlg._on_toggle_layer(name)
                self.assertEqual(dlg._selected_layers(), names)
                dlg._set_busy(True)
                dlg._clear_selection()
                dlg._on_toggle_layer(names[0])
                self.assertEqual(dlg._selected_layers(), names)
                dlg._needs_refresh = True
                dlg._set_busy(False)
                dlg._clear_selection()
                dlg._select_all()
                dlg._on_toggle_layer(names[0])
                self.assertEqual(dlg._selected_layers(), ())
                self.assertFalse(any(row.is_checked() for row in dlg._rows.values()))
                dlg._on_refresh()
                self.assertTrue(dlg.wait_for_idle())
                self.assertFalse(dlg._needs_refresh)
                dlg._select_all()
                self.assertEqual(dlg._selected_layers(), names)
                self.assertTrue(all(row.is_checked() for row in dlg._rows.values()))

    def test_delete_dup_hole_lists_drill_layers_and_requires_confirm(self):
        win = self._track(DeleteDupHoleWindow(_PreviewDeleteDupHoleService()))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        self.assertIn(module_version("delete_dup_hole"), dlg.windowTitle())
        self.assertEqual(dlg.warn_label.text(), "不可撤销")
        self.assertIn("valor_dfm_nfpr", dlg.help_badge.toolTip())
        self.assertEqual(dlg._context.layers, ("1.txt", "f01"))
        # 默认一个都不勾选（删除重孔不可撤销，必须显式指定层）
        self.assertEqual(dlg.count_label.text(), "已选 0 / 2 层")
        self.assertEqual(dlg._selected_layers(), ())
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertIn("请至少勾选一个钻孔层", dlg.status_label.text())
        self.assertFalse(dlg._rows["1.txt"].is_checked())
        self.assertFalse(dlg._rows["f01"].is_checked())

        # 刷新/换 Step 不会把新层自动补勾
        dlg._rebuild_layer_list()
        self.assertEqual(dlg._selected_layers(), ())
        self.assertFalse(dlg.btn_ok.isEnabled())

        # 勾一层后按钮才可用
        dlg._on_toggle_layer("1.txt")
        self.assertEqual(dlg._selected_layers(), ("1.txt",))
        self.assertEqual(dlg.count_label.text(), "已选 1 / 2 层")
        self.assertEqual(dlg.status_label.text(), "待检查 1 个钻孔层")
        self.assertTrue(dlg.btn_ok.isEnabled())
        self.assertTrue(dlg._rows["1.txt"].is_checked())
        self.assertFalse(dlg._rows["f01"].is_checked())

        # 再勾一层 → 两层都参与
        dlg._on_toggle_layer("f01")
        self.assertEqual(dlg._selected_layers(), ("1.txt", "f01"))
        self.assertEqual(dlg.count_label.text(), "已选 2 / 2 层")

        # 全清后按钮禁用，不允许空选执行
        dlg._clear_selection()
        self.assertEqual(dlg._selected_layers(), ())
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertIn("请至少勾选一个钻孔层", dlg.status_label.text())
        dlg._select_all()
        self.assertEqual(dlg._selected_layers(), ("1.txt", "f01"))
        self.assertTrue(dlg.btn_ok.isEnabled())
        self.assertEqual(dlg.btn_ok.text(), "执行删除重孔")

        # 用户点「取消」时绝不下发写入
        with patch("xytd_cam.ui.delete_dup_hole_window.show_confirm_dialog",
                   return_value=False):
            dlg._on_run()
            self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.status_label.text(), "待检查 2 个钻孔层")

        # 确认后才执行，并把结果展示在成功横幅中（写后重读上下文时保留横幅）
        with patch("xytd_cam.ui.delete_dup_hole_window.show_confirm_dialog",
                   return_value=True):
            dlg._on_run()
            self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.feedback_banner.isHidden())
        self.assertEqual(dlg.feedback_banner.level, "success")
        self.assertIn("已执行删除重孔", dlg.feedback_banner.label.text())
        self.assertIn("1.txt", dlg.feedback_banner.label.text())
        # 执行完会自动重读上下文，状态行回到待执行口径
        self.assertIn("待检查 2 个钻孔层", dlg.status_label.text())

    def test_delete_dup_hole_runs_only_selected_layers(self):
        service = _PreviewDeleteDupHoleService()
        seen = []
        original = service.run

        def spy(request):
            seen.append(tuple(request.layers))
            return original(request)

        service.run = spy
        win = self._track(DeleteDupHoleWindow(service))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        # 默认全不勾，只勾 f01
        self.assertEqual(dlg._selected_layers(), ())
        dlg._on_toggle_layer("f01")
        self.assertEqual(dlg._selected_layers(), ("f01",))

        with patch("xytd_cam.ui.delete_dup_hole_window.show_confirm_dialog",
                   return_value=True):
            dlg._on_run()
            self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.feedback_banner.isHidden())
        self.assertEqual(dlg.feedback_banner.level, "success")
        self.assertEqual(seen, [("f01",)])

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

    def test_segmented_control_keeps_text_stable_and_slides_without_overshoot(self):
        dlg = self._track(OutputDxfWindow(_PreviewOutputDxfService())).dialog
        dlg.show()
        self._app.processEvents()
        seg = dlg.mode_combo

        def text_metrics():
            return [
                (b.font().pixelSize(), b.font().weight(), b.fontMetrics().horizontalAdvance(b.text()))
                for b in seg._buttons
            ]

        initial = text_metrics()
        for index in (1, 0):
            start = seg._pill_x
            button = seg._buttons[index]
            button.click()
            anim = seg._slide_anim
            anim.pause()
            positions = [start]
            for step in range(1, 11):
                anim.setCurrentTime(anim.duration() * step // 10)
                self.assertEqual(text_metrics(), initial)
                positions.append(seg._pill_x)
            self.assertEqual(positions, sorted(positions, reverse=index == 0))
            self.assertAlmostEqual(positions[-1], button.x())
            self.assertNotEqual(positions[1], positions[-1])
            self.assertGreater(abs(positions[1] - start), abs(positions[-1] - positions[-2]))

    def test_dock_prefs_no_recent_card_and_no_raw_critical_dialogs(self):
        from PyQt5.QtWidgets import QLabel

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"APPDATA": tmp}):
                payload = {"dock_side": "left", "group_collapsed": {"资料输出": True}}
                _save_dock_prefs(payload)
                self.assertEqual(_load_dock_prefs(), payload)

        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertFalse(hasattr(dock.widget, "recent_card"))
        self.assertFalse(any("最近常用" in lbl.text() for lbl in dock.widget.findChildren(QLabel)))

        # 全仓 UI 窗体不允许残留裸 QMessageBox.critical（必须走 BaseToolDialog.show_error）
        ui_dir = ROOT / "src" / "xytd_cam" / "ui"
        for path in ui_dir.glob("*_window.py"):
            self.assertNotIn("QMessageBox.critical", path.read_text(encoding="utf-8"), path.name)

    def test_origin_tools_launch_through_dock(self):
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True)).widget
        for tool in dock._tools_by_id.values():
            if tool.group != "原稿处理":
                continue
            with self.subTest(tool=tool.name):
                dock._on_click_tool(tool)
                self.assertTrue(dock.wait_for_launches())
                if tool.tool_id == "select_pad":
                    self.assertNotIn(tool.tool_id, dock._open_windows)
                    self.assertIn("18 个 PAD", dock.feedback_label.text())
                    continue
                self.assertIn(tool.tool_id, dock._open_windows, dock.feedback_label.text())
                dialog = dock._open_windows[tool.tool_id].dialog
                self.assertTrue(dialog.wait_for_idle())
                self.assertIn(tool.name, dialog.windowTitle())
                self.assertEqual(dialog.step_combo.currentText(), "orig")
                dialog.close()

    def test_dock_group_counts_and_order(self):
        from PyQt5.QtCore import QEvent

        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        widget = dock.widget

        # tearDown 关闭侧栏后，在 Qt 事件循环退出前释放搜索控件和分组动画。
        def dispose_dock():
            widget.deleteLater()
            self._app.sendPostedEvents(widget, QEvent.DeferredDelete)

        self.addCleanup(dispose_dock)
        self.assertEqual(list(widget._group_sections),
                         ["原稿处理", "单片处理", "钻孔处理", "SET 处理", "PNL 处理", "资料导出"])

        origin = widget._group_sections["原稿处理"]
        self.assertEqual(origin["count_lbl"].text(), "9")
        self.assertEqual(origin["buttons"][0][0].name, "一键整理")
        self.assertEqual(origin["buttons"][-1][0].name, "创建单片")
        self.assertFalse(origin["card"].isHidden())

        # 孔径、孔距和补整共用一个入口。
        drill = widget._group_sections["钻孔处理"]
        self.assertEqual(
            [button[0].name for button in drill["buttons"]],
            ["槽刀 +2μm", "删除重孔", "钻孔检查与取整"],
        )
        self.assertEqual(drill["count_lbl"].text(), "3")
        for term in ("最大孔", "最小孔", "孔径", "检测最大孔和最小孔"):
            widget.search_input.setText(term)
            widget._filter_groups()
            self.assertEqual([tool.tool_id for tool, button in drill["buttons"] if not button.isHidden()],
                             ["drill_resize"])

        # 搜索命中期只显示有命中的分组，空分组自动让位；清空搜索后恢复常驻
        widget.search_input.setText("tgz")
        widget._filter_groups()
        hidden = {name: sec["card"].isHidden() for name, sec in widget._group_sections.items()}
        self.assertTrue(hidden["原稿处理"] and hidden["单片处理"]
                        and hidden["钻孔处理"] and hidden["SET 处理"])
        self.assertFalse(hidden["资料导出"])
        widget.search_input.setText("")
        widget._filter_groups()
        self.assertFalse(any(sec["card"].isHidden() for sec in widget._group_sections.values()))

    def test_dock_collapse_keeps_header_and_tool_text_in_place(self):
        from PyQt5.QtCore import QPoint

        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock.show()
        self._app.processEvents()
        section = dock._group_sections["原稿处理"]
        card = section["card"]
        host = section["items_host"]
        labels = (section["name_lbl"], section["buttons"][0][1]._name_lbl)
        initial = [label.mapTo(card, QPoint()) for label in labels]
        full_height = host.height()

        section["header_btn"].click()
        host._anim.pause()
        host._anim.setCurrentTime(host._anim.duration() // 4)
        # 模拟抽屉已缩短、外层菜单尚未调整卡片高度的中间帧。
        card.layout().activate()
        self.assertGreater(host.height(), 0)
        self.assertLess(host.height(), full_height)
        self.assertEqual([label.mapTo(card, QPoint()) for label in labels], initial)
        self.assertAlmostEqual(section["chevron"]._progress, host._progress)

    def test_result_banner_has_no_accent_bar_and_keeps_secondary_button(self):
        from PyQt5.QtGui import QColor
        from xytd_cam.ui.liquid_theme import get_theme_manager
        from xytd_cam.ui.tokens import COLORS, THEME_DARK, THEME_LIGHT

        def left_fill(widget):
            image = widget.grab().toImage()
            # 在圆角之外、文字之前取样，覆盖原来两条弧形左边框的位置。
            return image.pixelColor(round(2 * image.devicePixelRatioF()), image.height() // 2)

        dlg = self._track(OutputDxfWindow(_PreviewOutputDxfService())).dialog
        dlg.show_result_banner("成功导出 1 个 DXF 文件", "D:/job/")
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, manager.current_theme, persist=False)
        for theme in (THEME_LIGHT, THEME_DARK):
            with self.subTest(theme=theme):
                manager.apply_theme(theme, persist=False)
                self.assertEqual(left_fill(dlg.result_card), QColor(COLORS.status_success_bg))
                self.assertEqual(left_fill(dlg.btn_open_result), left_fill(dlg.btn_cancel))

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

        # 3. Dock 向上隐身收起至 40px 顶部细条，展开恢复原高度，且折叠分组不销毁重建卡片对象
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        first_group_card = next(iter(dock.widget._group_sections.values()))["card"]
        dock.widget._toggle_group("单片处理")
        self.assertIs(next(iter(dock.widget._group_sections.values()))["card"], first_group_card)
        expanded_w, expanded_h = dock.widget.width(), dock.widget.height()
        dock.widget._set_collapsed(True)
        self.assertEqual(dock.widget.height(), 40)
        self.assertEqual(dock.widget.width(), expanded_w)
        dock.widget._set_collapsed(False)
        self.assertEqual(dock.widget.width(), expanded_w)
        self.assertEqual(dock.widget.height(), expanded_h)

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

        # 5. 搜索无匹配显示空态提示（零重建隐藏行），修改导出参数自动隐藏过期成功横幅
        gbr = self._track(OutputGerberWindow(_PreviewOutputGerberService()))
        gbr.dialog.search_input.setText("not_exist_layer_xyz")
        visible_gbr = [
            gbr.dialog.layer_list.item(i)
            for i in range(gbr.dialog.layer_list.count())
            if not gbr.dialog.layer_list.item(i).isHidden()
        ]
        self.assertEqual(len(visible_gbr), 0)
        self.assertTrue(gbr.dialog.layer_list.isHidden())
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

    def test_dock_reopens_paused_origin_with_a_new_service_and_live_geometry(self):
        from test_origin_geometry import Fake, rectangle
        from xytd_cam.modules.origin_geometry import OriginGeometryService

        cam = Fake()
        cam.data["gko"] += "\n#L -3 -4 -2 -3 r100 P 0"
        service = _PreviewDockService()
        service.create_tool_service = lambda action: OriginGeometryService(cam, action=action)
        dock = self._track(DockWindow(service, preview_mode=True)).widget

        def launch():
            dock._on_click_tool(dock._tools_by_id["prepare_origin"])
            self.assertTrue(dock.wait_for_launches())
            dlg = dock._open_windows["prepare_origin"]
            self.assertTrue(dlg.wait_for_idle())
            return dlg

        first = launch()
        first.btn_ok.click()
        self.assertTrue(first.wait_for_idle())
        self.assertEqual(first._request().completed, ("tidy_outline",))
        self.assertTrue(first.close())
        cam.data["gko"] = rectangle().replace("r100", "r1")
        resumed = launch()
        self.assertIsNot(resumed._service, first._service)
        self.assertEqual(resumed._request().completed, ("tidy_outline",))
        self.assertEqual(resumed.btn_ok.text(), "继续执行")
        self.assertFalse(cam.moves)
        self.assertFalse(cam.profile)
        resumed.btn_ok.click()
        self.assertTrue(resumed.wait_for_idle())
        self.assertEqual(cam.log.count("sel_change_sym"), 1)
        self.assertEqual(cam.log.count("sel_create_profile"), 1)
        self.assertTrue(resumed.close())
        self.assertEqual(launch()._request().completed, ())

    def test_dock_dwg_resume_only_lasts_for_the_current_workbench(self):
        service = _PreviewDockService()

        def launch(dock):
            dock._on_click_tool(dock._tools_by_id["makedwg"])
            self.assertTrue(dock.wait_for_launches())
            return dock._open_windows["makedwg"]

        dock = self._track(DockWindow(service, preview_mode=True)).widget
        first = launch(dock)
        first._toggle_layer("gtl")
        first.btn_ok.click()
        self.assertTrue(first.wait_for_idle())
        self.assertTrue(first.close())
        resumed = launch(dock)
        self.assertFalse(resumed.export_panel.isHidden())
        self.assertEqual(resumed.get_selected_layers(), ["gtl"])
        dock.close()
        # 相同的模拟料号仍保留生成层，新工作台不能把它误判成未导出的任务。
        fresh = launch(self._track(DockWindow(service, preview_mode=True)).widget)
        self.assertIn("edit-dwg", fresh._row_widgets)
        self.assertTrue(fresh.export_panel.isHidden())
        self.assertEqual(fresh.get_selected_layers(), [])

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
                if tool_id == "fengbian_pnl":
                    return _PreviewFengbianService("pnl", simulate_missing=False)
                return super().create_tool_service(tool_id)

        dock2 = self._track(DockWindow(_ReadyFengbianDockService(), preview_mode=True))
        dock2.widget._on_click_tool(dock2.widget._tools_by_id["fengbian_pnl"])
        self.assertTrue(dock2.widget.wait_for_launches())
        self.assertNotIn("fengbian_pnl", dock2.widget._open_windows)
        self.assertFalse(dock2.widget.feedback_label.isHidden())
        self.assertIn("预览执行成功", dock2.widget.feedback_label.text())

    def test_line_check_defaults_to_all_matrix_copper_layers(self):
        win = self._track(LineCheckWindow(_PreviewLineCheckService()))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        self.assertIn(module_version("line_check"), dlg.windowTitle())
        self.assertIn("valor_analysis_signal", dlg.help_badge.toolTip())
        self.assertIn("勾选层", dlg.layer_help_badge.toolTip())
        self.assertEqual(len(dlg._context.layers), 12)
        self.assertEqual(dlg._context.layers[0], "GTL")
        # 只读检查，默认全选
        self.assertEqual(dlg._selected_layers(), dlg._context.layers)
        self.assertEqual(dlg.count_label.text(), "已选 12 / 12 层")
        self.assertTrue(dlg.btn_ok.isEnabled())
        self.assertEqual(dlg.btn_ok.text(), "开始检查")

        # 清空后禁用，全选恢复
        dlg._clear_selection()
        self.assertEqual(dlg._selected_layers(), ())
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertIn("请至少勾选一个线路层", dlg.status_label.text())
        dlg._select_all()
        self.assertTrue(dlg.btn_ok.isEnabled())

        # 单层取消不影响其他层
        dlg._on_toggle_layer("GTL")
        self.assertNotIn("GTL", dlg._selected_layers())
        self.assertEqual(dlg.count_label.text(), "已选 11 / 12 层")

    def test_line_check_finding_popup_uses_theme_surface(self):
        from PyQt5.QtGui import QColor
        from xytd_cam.ui.liquid_theme import get_theme_manager
        from xytd_cam.ui.tokens import COLORS, THEME_DARK, THEME_LIGHT

        dlg = self._track(LineCheckWindow(_PreviewLineCheckService())).dialog
        dlg.show()
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        combo = dlg._kind_combo
        self.assertGreater(combo.count(), 1)
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, manager.current_theme, persist=False)
        for theme in (THEME_LIGHT, THEME_DARK):
            with self.subTest(theme=theme):
                manager.apply_theme(theme, persist=False)
                combo.showPopup()
                try:
                    self._app.processEvents()
                    view = combo.view()
                    # 取未选中行右侧的空白，确认弹出层未继承滚动区的透明背景。
                    row = view.visualRect(combo.model().index(1, 0)).intersected(view.viewport().rect())
                    self.assertFalse(row.isEmpty())
                    image = view.viewport().grab().toImage()
                    scale = image.devicePixelRatioF()
                    fill = image.pixelColor(round(row.right() * 0.9 * scale), round(row.center().y() * scale))
                    self.assertEqual(fill.rgba(), QColor(COLORS.bg_surface).rgba())
                finally:
                    combo.hidePopup()

    def test_line_check_renders_min_spacing_and_width_side_by_side(self):
        service = _PreviewLineCheckService()
        seen = []
        original = service.run

        def spy(request):
            seen.append(tuple(request.layers))
            return original(request)

        service.run = spy
        win = self._track(LineCheckWindow(service))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(seen, [dlg._context.layers])
        self.assertEqual(dlg.spacing_value.text(), "0.045")
        self.assertEqual(dlg.spacing_count.text(), "最小值出现 2 处")
        self.assertEqual(dlg.width_value.text(), "0.070")
        self.assertEqual(dlg.width_count.text(), "出现 81 处")
        self.assertEqual(dlg.spacing_place.text(), "最小线距：Circuit to circuit · gtl")
        self.assertEqual(dlg.width_place.text(), "最小线宽：r2.754 · gtl")
        self.assertNotIn("7.5498", dlg.spacing_place.text(), "查看栏不显示坐标")
        self.assertIn("edit：GTL", dlg.detail_label.text())
        self.assertTrue(dlg.btn_copy.isEnabled())
        self.assertTrue(dlg.btn_view_spacing.isEnabled())
        self.assertTrue(dlg.btn_view_width.isEnabled())

        located = []
        original_locate = service.locate

        def locate_spy(request):
            located.append(request)
            return original_locate(request)

        service.locate = locate_spy
        dlg.btn_view_spacing.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(len(located), 1)
        self.assertEqual(located[0].kind, "spacing")
        self.assertEqual(located[0].place.layer, "gtl")
        self.assertIn("gtl", dlg.status_label.text())
        dlg._on_toggle_layer("GTL")
        self.assertFalse(dlg.btn_copy.isEnabled())
        self.assertFalse(dlg.btn_view_width.isEnabled())
        self.assertEqual(dlg.width_value.text(), "—")

    def test_line_check_timing_for_both_tools_and_failures(self):
        from xytd_cam.ui.contracts import LineCheckResult

        module = "xytd_cam.ui.line_check_window"
        for origin, status in ((False, "ok"), (True, "ok"), (False, "failed"), (True, "error")):
            with self.subTest(origin=origin, status=status):
                service = _PreviewLineCheckService()
                if status == "failed":
                    service.run = lambda req: LineCheckResult(False, req.step, req.layers, message="失败原文")
                elif status == "error":
                    service.run = mock.Mock(side_effect=RuntimeError("异常原文"))
                dlg = self._track(LineCheckWindow(service, origin=origin)).dialog
                # 点击、工作线程开始、服务返回、收到主线程信号、界面更新完成。
                with patch(module + ".perf_counter", side_effect=(1., 1.1, 1.6, 1.65, 1.68)), \
                        patch.object(dlg, "show_error") as error, self.assertLogs(module, "INFO") as logs:
                    dlg.btn_ok.click()
                    self.assertTrue(dlg.wait_for_idle())
                self.assertEqual(error.call_count, int(status != "ok"))
                tool = "analyze_width_spacing" if origin else "line_check"
                self.assertEqual([record.getMessage() for record in logs.records], [
                    f"线宽线距计时 tool={tool} service=_PreviewLineCheckService status={status} "
                    "layers=12 service_ms=500.000 click_to_return_ms=650.000 dispatch_ms=50.000 "
                    "ui_ms=30.000 total_ms=680.000"
                ])

    def test_line_check_finding_locations_and_reset(self):
        service = _PreviewLineCheckService("orig")
        service.locate = mock.Mock(wraps=service.locate)
        dlg = self._track(LineCheckWindow(service, origin=True)).dialog
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.alert_banner.level, "danger")
        self.assertIn("待复核", dlg.alert_label.text())
        self.assertIn("未建立 Profile", dlg.alert_label.text())
        self.assertEqual(len(dlg._category_rows), 5)
        minimum, count, locate = dlg._category_rows["p2p"]
        self.assertEqual((minimum.text(), count.text()), ("0.085", "2 处"))
        locate.click()
        self.assertTrue(dlg.wait_for_idle())
        request = service.locate.call_args.args[0]
        self.assertEqual((request.place.size_mm, request.index, request.step), ("0.085", 0, "orig"))
        dlg._next.click()
        dlg._locate_btn.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(service.locate.call_args.args[0].place.layer, "gbl")
        dlg._kind_combo.setCurrentIndex(dlg._kind_combo.findData("review"))
        self.assertIn("0.039999", dlg._finding_text.text())
        dlg._kind_combo.setCurrentIndex(dlg._kind_combo.findData("neck"))
        dlg._locate_btn.click()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(service.locate.call_args.args[0].kind, "width")
        dlg._kind_combo.setCurrentIndex(dlg._kind_combo.findData("short"))
        self.assertIn("网络短路", dlg._kind_combo.currentText())
        dlg._locate_btn.click()
        self.assertTrue(dlg.wait_for_idle())
        req = service.locate.call_args.args[0]
        self.assertEqual((req.kind, req.index, req.place.index), ("spacing", 0, 0))
        from dataclasses import replace
        dlg._render_result(replace(dlg._last_result, states=("检查不完整",),
                                   notes=("GTL 铜面解析失败", "GBL 网络未知")))
        self.assertIn("GTL 铜面解析失败", dlg.alert_label.text())
        self.assertIn("GBL 网络未知", dlg.detail_label.text())
        self.assertFalse(dlg._detail_box.isHidden())
        dlg._clear_selection()
        self.assertFalse(locate.isEnabled())
        self.assertTrue(dlg._finding_bar.isHidden())
        self.assertIsNone(dlg._finding)

    def test_line_check_prominent_alerts_for_empty_and_over_threshold(self):
        from xytd_cam.ui.contracts import LineCheckContext, LineCheckResult

        class _AlertLineCheckService:
            def __init__(self) -> None:
                self.ctx = LineCheckContext(
                    "1S43579A0", "edit", ("orig", "edit"), ("gtl", "gbl"), empty_layers=("gbl",),
                )
                self.result = LineCheckResult(
                    True, "edit", ("gtl", "gbl"),
                    min_spacing="", min_width="2.500", min_width_count=13,
                    empty_layers=("gbl",), spacing_threshold_mm="0.508",
                    warning_banner="未检出 ≤ 0.508 mm 的不同网络间距（实际间距大于 0.508 mm 或仅单网络）；空层：gbl",
                    warning_level="warn",
                    message="edit：已检查 gtl、gbl",
                )

            def load_context(self, step=None):
                return self.ctx

            def run(self, request):
                return self.result

            def locate(self, request):
                return None

        svc = _AlertLineCheckService()
        win = self._track(LineCheckWindow(svc))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        # 打开即见空层徽标与窗体内警示横幅
        self.assertFalse(dlg._rows["gtl"].empty_badge.isVisibleTo(dlg))
        self.assertTrue(dlg._rows["gbl"].empty_badge.isVisibleTo(dlg))
        self.assertFalse(dlg.alert_banner.isHidden())
        self.assertIn("gbl", dlg.alert_label.text())

        # 超阈值未检出线距 + 内存读出 2.500 mm 线宽
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.spacing_value.text(), "> 0.508")
        self.assertEqual(dlg.width_value.text(), "2.500")
        self.assertEqual(dlg._spacing_tone, "warn")
        self.assertEqual(dlg._width_tone, "normal")
        self.assertFalse(dlg.alert_banner.isHidden())
        self.assertIn("0.508 mm", dlg.alert_label.text())

        # 全空层检查：双指标卡转红色“空层”，横幅切 danger
        svc.result = LineCheckResult(
            True, "edit", ("gtl", "gbl"),
            empty_layers=("gtl", "gbl"),
            warning_banner="所选线路层均为空层（gtl、gbl），无图元可检查",
            warning_level="danger",
            message="edit：所选线路层均为空层",
        )
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.spacing_value.text(), "空层")
        self.assertEqual(dlg.width_value.text(), "空层")
        self.assertEqual((dlg._spacing_tone, dlg._width_tone), ("danger", "danger"))
        self.assertEqual(dlg._alert_level, "danger")
        self.assertFalse(dlg.alert_banner.isHidden())

        # 无直线层（Line）：线宽卡显示“无直线”琥珀态
        svc.result = LineCheckResult(
            True, "edit", ("gtl", "gbl"),
            empty_layers=("gbl",), no_trace_layers=("gtl",),
            spacing_threshold_mm="0.508",
            warning_banner="所选层无直线图元（Line），且 0.508 mm 阈值内无间距检出；空层：gbl",
            warning_level="warn",
            message="edit：已检查 gtl、gbl",
        )
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.spacing_value.text(), "> 0.508")
        self.assertEqual(dlg.width_value.text(), "无走线")
        self.assertEqual((dlg._spacing_tone, dlg._width_tone), ("warn", "warn"))
        dlg.on_theme_changed("dark")
        dlg.on_theme_changed("light")

    def test_line_check_locate_binds_step_and_closes_results_on_exit(self):
        import threading
        from xytd_cam.ui.contracts import (
            LineCheckContext,
            LineCheckLocateResult,
            LineCheckPlace,
            LineCheckResult,
        )

        closed = threading.Event()
        recorded = {"locate": [], "close": []}

        class _LocateCleanupService:
            def load_context(self, step=None):
                return LineCheckContext("1S43579A0", step or "edit", ("orig", "edit", "pnl"), ("gtl", "gbl"))

            def run(self, request):
                return LineCheckResult(
                    True, request.step, tuple(request.layers),
                    min_spacing="0.064", min_spacing_count=12,
                    min_width="2.530", min_width_count=13,
                    spacing_place=LineCheckPlace(
                        "Circuit to circuit", "gtl", "10.0000", "20.0000",
                        job=request.job, step=request.step, size_mm="0.064", span_mm="0.064",
                    ),
                    width_place=LineCheckPlace(
                        "r99.611", "gtl", "12.0000", "15.0000",
                        job=request.job, step=request.step, size_mm="2.530", span_mm="10.0000",
                    ),
                    message=f"{request.step}：已检查",
                )

            def locate(self, request):
                recorded["locate"].append(request)
                return LineCheckLocateResult(True, f"已在 {request.step} / {request.place.layer} 高亮定位")

            def close_results(self, job="", step=""):
                recorded["close"].append((job, step))
                closed.set()

        win = self._track(LineCheckWindow(_LocateCleanupService()))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        dlg._on_run()
        self.assertTrue(dlg.wait_for_idle())
        dlg._on_locate("spacing")
        self.assertTrue(dlg.wait_for_idle())
        dlg._on_locate("width")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual([(req.kind, req.job, req.step) for req in recorded["locate"]], [
            ("spacing", "1S43579A0", "edit"),
            ("width", "1S43579A0", "edit"),
        ])
        dlg.close()
        self.assertTrue(closed.wait(timeout=2.0))
        self.assertEqual(recorded["close"], [("1S43579A0", "edit")])

    def test_dock_fengbian_prefers_single_rpc_run_if_ready(self):
        calls = []

        class _SingleRpcFengbian:
            def load_context(self):
                calls.append("load_context")
                raise AssertionError("应优先走 run_if_ready 单次 RPC")

            def run(self, _req):
                calls.append("run")
                raise AssertionError("应优先走 run_if_ready 单次 RPC")

            def run_if_ready(self):
                calls.append("run_if_ready")
                ctx = FengbianContext(
                    "2S43456A0",
                    "PNL",
                    "pnl",
                    "PNL封边",
                    (
                        FengbianLayerStatus("t", "t++", "gtl", True, True),
                        FengbianLayerStatus("b", "b++", "gbl", True, True),
                    ),
                )
                return ctx, FengbianResult(True, "pnl", ("gtl", "gbl"), "单次 RPC 封边完成")

        class _DockSvc(_PreviewDockService):
            def create_tool_service(self, tool_id: str) -> object:
                if tool_id == "fengbian_pnl":
                    return _SingleRpcFengbian()
                return super().create_tool_service(tool_id)

        dock = self._track(DockWindow(_DockSvc(), preview_mode=True))
        tool = next(t for t in TOOLS if t.tool_id == "fengbian_pnl")
        dock.widget._on_click_tool(tool)
        self.assertTrue(dock.widget.wait_for_launches())
        self.assertEqual(calls, ["run_if_ready"])
        self.assertIn("单次 RPC 封边完成", dock.widget.feedback_label.text())

    def test_endhole_prefetched_tools_cache_and_header_refresh_reloads_job_and_layers(self):
        load_tools_calls = []
        contexts = [
            EndholeContext(
                "JOB_A",
                "pnl",
                ("edit", "pnl"),
                (LayerMeta("f01", "board", "drill", "none"), LayerMeta("gtl", "board", "signal", "top")),
                tools_by_layer=(("f01", (300.0, 500.0)),),
            ),
            EndholeContext(
                "JOB_B",
                "pnl",
                ("orig", "pnl"),
                (LayerMeta("f02", "board", "drill", "none"),),
                tools_by_layer=(("f02", (400.0, 800.0, 1200.0)),),
            ),
        ]

        class _EndholeSvc:
            def __init__(self):
                self._idx = 0

            def load_context(self):
                ctx = contexts[min(self._idx, len(contexts) - 1)]
                self._idx += 1
                return ctx

            def load_tools(self, job, step, layer):
                load_tools_calls.append((job, step, layer))
                return (500.0,)

            def apply(self, req):
                raise AssertionError("not called")

        win = self._track(EndholeWindow(_EndholeSvc()))
        dlg = win.dialog
        # 首次点选 f01 直接命中预取缓存，零 load_tools RPC
        dlg._on_select_layer("f01")
        self.assertEqual(load_tools_calls, [])
        self.assertEqual(dlg.tool_count_badge.text(), "共 2 把刀")

        # 点顶栏刷新后应重读新工单与新钻孔层列表
        dlg._on_refresh()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._header_job_badge.text(), "JOB: JOB_B")
        self.assertEqual([item.name for item in dlg._layers], ["f02"])
        self.assertEqual(dlg._selected_layer, "")
        dlg._on_select_layer("f02")
        self.assertEqual(load_tools_calls, [])
        self.assertEqual(dlg.tool_count_badge.text(), "共 3 把刀")

    def test_slot_add_one_prefetched_tools_skips_redundant_load_tools_rpc(self):
        load_tools_calls = []

        class _SlotSvc:
            def load_context(self, step=None):
                layers = (SlotLayerInfo("f01", 2, 1), SlotLayerInfo("1.txt", 1, 0))
                tables = (
                    ("f01", (SlotTool(1, "hole", 200, 200), SlotTool(2, "slot", 500, 500, 502))),
                    ("1.txt", (SlotTool(1, "hole", 0, 200),)),
                )
                return SlotAddOneContext(
                    "2P43217A0", step or "edit", ("edit", "pnl"), layers, ("f01",), tools_by_layer=tables
                )

            def load_tools(self, job, step, layer):
                load_tools_calls.append((job, step, layer))
                return ()

            def apply(self, req):
                raise AssertionError("not called")

        win = self._track(SlotAddOneWindow(_SlotSvc()))
        dlg = win.dialog
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(load_tools_calls, [])
        self.assertIn("f01", dlg.preview_badge.text())
        dlg._on_toggle_layer("1.txt")
        self.assertEqual(load_tools_calls, [])
        self.assertIn("1.txt", dlg.preview_badge.text())

    def test_output_gerber_busy_locks_common_scale_button(self):
        win = self._track(OutputGerberWindow(_PreviewOutputGerberService()))
        dlg = win.dialog
        self.assertTrue(dlg.btn_common_scale.isEnabled())
        dlg._set_busy(True, "导出中…")
        self.assertFalse(dlg.btn_common_scale.isEnabled())
        dlg._set_busy(False, "")
        self.assertTrue(dlg.btn_common_scale.isEnabled())

    def test_ui_caches_hit_for_stylesheet_vector_icons_and_logo(self):
        _build_app_stylesheet_cached.cache_clear()
        _cached_vector_pixmap.cache_clear()
        _cached_vector_icon.cache_clear()
        _cached_logo_pixmap.cache_clear()

        arrows = ensure_qss_arrow_icons("light")
        css1 = build_app_stylesheet(1.0, arrows=arrows, theme="light")
        css2 = build_app_stylesheet(1.0, arrows=arrows, theme="light")
        self.assertEqual(css1, css2)
        self.assertEqual(_build_app_stylesheet_cached.cache_info().hits, 1)

        p1 = render_vector_pixmap("check", 12, "#FFFFFF", stroke_width=2.2, dpr=1.0)
        p2 = render_vector_pixmap("check", 12, "#FFFFFF", stroke_width=2.2, dpr=1.0)
        self.assertFalse(p1.isNull())
        self.assertEqual(p1.size(), p2.size())
        self.assertGreaterEqual(_cached_vector_pixmap.cache_info().hits, 1)

        i1 = make_vector_icon("pin", 15, color="#1F6E43", active_color="#175835")
        i2 = make_vector_icon("pin", 15, color="#1F6E43", active_color="#175835")
        self.assertFalse(i1.isNull())
        self.assertFalse(i2.isNull())
        self.assertGreaterEqual(_cached_vector_icon.cache_info().hits, 1)

        l1 = load_logo_pixmap(28)
        l2 = load_logo_pixmap(28)
        self.assertIsNotNone(l1)
        self.assertIsNotNone(l2)
        self.assertGreaterEqual(_cached_logo_pixmap.cache_info().hits, 1)

    def test_layer_select_card_without_search_and_single_instance_guard_non_win32(self):
        card = LayerSelectCard(None, "无搜索选层卡", empty="暂无层")
        self.assertIsNone(card.search)
        rows = card.populate(("f01", "pth"), lambda name: QMessageBox(card))
        self.assertEqual(set(rows.keys()), {"f01", "pth"})
        card.set_enabled(False)
        self.assertFalse(card.layers.isEnabled())
        card.close()

        with mock.patch("xytd_cam.ui.window_utils.sys.platform", "linux"):
            with single_instance_guard("Local\\XYTD_TEST_MUTEX", "TEST") as first:
                self.assertTrue(first)

    def test_step_naming_dialog_rejects_explicit_role_collision_without_saving(self):
        dlg = self._track(StepNamingDialog())
        dlg._role_inputs["orig"].setText("PCS")
        dlg._role_inputs["edit"].setText("unit, pcs")
        with mock.patch.object(dlg, "show_error") as error:
            dlg._on_save()
        self.assertIn("pcs", error.call_args.args[1])
        self.assertIsNone(dlg.saved_config)
        self.assertFalse(Path(os.environ["XYTD_THEME_PREFS_PATH"]).exists())

    def test_step_naming_dialog_preset_custom_save_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "dock_prefs.json"
            prefs.write_text(json.dumps({"theme": "dark", "dock_side": "left"}), encoding="utf-8")
            with patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(prefs)}):
                dlg = self._track(StepNamingDialog())
                self.assertEqual(dlg.preset_badge.text(), "ORIG / EDIT / SET / PNL")

                dlg._apply_preset(PRESET_NET_PCS)
                self.assertEqual(dlg.preset_badge.text(), "NET / PCS / SET / PNL")
                self.assertEqual(dlg._role_inputs["orig"].text(), "net")
                self.assertEqual(dlg._role_inputs["edit"].text(), "pcs")

                dlg._role_inputs["orig"].setText("kh_orig, net")
                self.assertEqual(dlg.preset_badge.text(), "自定义映射")
                dlg._on_save()
                self.assertIsNotNone(dlg.saved_config)
                self.assertEqual(dlg.saved_config.preset, PRESET_CUSTOM)
                self.assertEqual(dlg.saved_config.orig, ("kh_orig", "net"))

                raw = json.loads(prefs.read_text(encoding="utf-8"))
                self.assertEqual(raw["theme"], "dark")
                self.assertEqual(raw["dock_side"], "left")
                loaded = load_step_naming_config()
                self.assertEqual(loaded.orig, ("kh_orig", "net"))
                self.assertEqual(loaded.edit, ("pcs",))

                dlg.btn_reset.click()
                self.assertEqual(dlg.preset_badge.text(), "ORIG / EDIT / SET / PNL")
                self.assertEqual(dlg.current_config().preset, PRESET_ORIG_EDIT)

                dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
                saved = StepNamingConfig.from_preset(PRESET_NET_PCS)
                with patch("xytd_cam.ui.dock_window.StepNamingDialog") as fake_cls:
                    fake_dlg = fake_cls.return_value
                    fake_dlg.show_modal.return_value = True
                    fake_dlg.saved_config = saved
                    dock._open_step_naming_dialog()
                self.assertIn("NET / PCS / SET / PNL", dock.feedback_label.text())
                self.assertFalse(dock._feedback_is_error)

    def test_installer_window_step_naming_preset_selection(self):
        ctx = InstallerContext(
            app_name="鑫盈通达 CAM 套件",
            version="V2.6",
            default_install_dir="D:/XYTD_CAM",
            detected_genesis_dir="C:/genesis",
            detected_genesis_dirs=("C:/genesis",),
            already_installed=True,
            step_naming_preset=PRESET_NET_PCS,
        )
        inst = self._track(InstallerWindow(_PreviewInstallerService(), context=ctx))
        self.assertTrue(inst.radio_preset_net.isChecked())
        self.assertEqual(inst._selected_step_naming_preset(), PRESET_NET_PCS)
        inst.radio_preset_orig.setChecked(True)
        self.assertEqual(inst._selected_step_naming_preset(), PRESET_ORIG_EDIT)

        # 首次安装口令为空时使用内联错误横幅拦截（无 QMessageBox），安装告警通过 warning_banner 展示
        inst.install_dir_input.setText("D:/NON_EXISTENT_XYTD_CAM_TEST_DIR")
        inst.password_input.setText("")
        self.assertFalse(inst._is_upgrade)
        self.assertFalse(inst.password_input.isHidden())
        inst._on_install()
        self.assertFalse(inst.warning_banner.isHidden())
        self.assertIn("口令", inst.warning_banner.label.text())

        from xytd_cam.ui.contracts import InstallResult
        inst._on_finished(
            InstallResult(True, "D:/XYTD_CAM", "C:/genesis", message="安装完成", warning="缺少 scr_start.csh"),
            uninstall=False,
        )
        self.assertFalse(inst.warning_banner.isHidden())
        self.assertIn("scr_start.csh", inst.warning_banner.label.text())

        # 卸载确认改用内联确认卡（零 QMessageBox）
        inst._on_uninstall()
        self.assertFalse(inst.uninstall_confirm_card.isHidden())
        inst._hide_uninstall_confirm()
        self.assertTrue(inst.uninstall_confirm_card.isHidden())

    def test_netlist_compare_window_net_pcs_badges_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefs = Path(tmp) / "dock_prefs.json"
            prefs.write_text(
                json.dumps({"step_naming": StepNamingConfig.from_preset(PRESET_NET_PCS).to_dict()}),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(prefs)}):
                ok_ctx = NetlistCompareContext(
                    "2P43217A0", "pcs", ("net", "pcs", "set", "pnl"), orig_step="net", edit_step="pcs",
                )
                win = self._track(NetlistCompareWindow(_PreviewNetlistCompareService(), context=ok_ctx))
                self.assertEqual(win.orig_badge.text(), "net · 就绪")
                self.assertEqual(win.edit_badge.text(), "pcs · 就绪")
                self.assertIn("net 与 pcs 已就绪", win.state_label.text())
                self.assertTrue(win.btn_ok.isEnabled())

                miss_ctx = NetlistCompareContext(
                    "2P43217A0", "pcs", ("pcs", "pnl"), missing_steps=("net",), orig_step="", edit_step="pcs",
                )
                win_miss = self._track(NetlistCompareWindow(_PreviewNetlistCompareService(), context=miss_ctx))
                self.assertEqual(win_miss.orig_badge.text(), "net · 缺失")
                self.assertEqual(win_miss.edit_badge.text(), "pcs · 就绪")
                self.assertIn("缺少对比 Step：net", win_miss.state_label.text())
                self.assertFalse(win_miss.btn_ok.isEnabled())

    def test_gerber_and_gold_area_windows_with_net_pcs_and_panel(self):
        gbr_ctx = OutputGerberContext(
            job="2s43556a0",
            step="panel",
            steps=("net", "pcs", "set", "panel"),
            layers=(LayerMeta("gtl", "board", "signal", "top"),),
            default_output_dir="D:/job/2S43556A0/",
            default_prefix="2S43556A0-",
        )
        gbr = self._track(OutputGerberWindow(_PreviewOutputGerberService(), context=gbr_ctx))
        self.assertEqual(gbr.netlist_ref_combo.currentText(), "net")
        self.assertEqual(gbr.netlist_cur_combo.currentText(), "pcs")
        self.assertTrue(gbr.netlist_hint_label.isHidden())
        gbr._on_step_changed("pcs")
        self.assertEqual(gbr.prefix_input.text(), "")
        gbr._on_step_changed("panel")
        self.assertEqual(gbr.prefix_input.text(), "2S43556A0-")

        gold_ctx = GoldAreaContext(
            job="2s43556a0",
            step="panel",
            steps=("net", "pcs", "panel"),
            layers=(LayerMeta("gtl", "board", "signal", "top"), LayerMeta("ct", "board", "solder_mask", "top")),
            pnl_available=True,
            active_sides=(("gtl", "ct"),),
        )
        gold = self._track(GoldAreaWindow(_PreviewGoldAreaService(), context=gold_ctx))
        self.assertTrue(gold.wait_for_idle())
        self.assertIn("PANEL", gold.step_hint_label.text())
        self.assertNotIn("可切换至拼板", gold.step_hint_label.text())
        gold.step_combo.setCurrentText("pcs")
        self.assertTrue(gold.wait_for_idle())
        gold._refresh_hint()
        self.assertIn("可切换至拼板", gold.step_hint_label.text())

    def test_batch1_redesigned_windows_blueprints_controls_and_dark_theme(self):
        from xytd_cam.ui.liquid_theme import get_theme_manager
        from xytd_cam.ui.tokens import DARK_COLORS, THEME_DARK, THEME_LIGHT

        mgr = get_theme_manager()
        try:
            # 1. 加 MARK 点与定位孔：等比蓝图自绘 + 2x2 坐标矩阵 + 深色刷新无异常
            mark = self._track(AddMarkSmtWindow(_PreviewAddMarkSmtService("set")))
            self.assertEqual(len(mark._corner_views), 4)
            self.assertFalse(mark.blueprint_canvas.grab().isNull())

            # 2. 批量拉边：参考对象已升级为 SegmentedControl + 十字画布自绘
            stretch = self._track(StretchEdgeWindow(_PreviewStretchEdgeService("ready")))
            self.assertIsInstance(stretch.ref_type_combo, SegmentedControl)
            self.assertFalse(stretch.edge_canvas.grab().isNull())

            # 3. 线宽线距：消除嵌套 card、暗夜主数字走 brand_fg、报告摘要默认折叠
            lc = self._track(LineCheckWindow(_PreviewLineCheckService()))
            self.assertIsNone(lc.spacing_card.property("card"))
            self.assertIsNone(lc.width_card.property("card"))
            self.assertTrue(lc._detail_box.isHidden())
            lc._toggle_detail()
            self.assertFalse(lc._detail_box.isHidden())
            mgr.apply_theme(THEME_DARK, persist=False)
            self.assertIn(DARK_COLORS.brand_fg, lc.spacing_value.styleSheet())
            self.assertIn(DARK_COLORS.brand_fg, lc.width_value.styleSheet())

            # 4. 对齐模板框：横幅置于首位、视差标尺可渲染且关闭规格开关折叠子配置区
            align = self._track(AlignFrameWindow(_PreviewAlignFrameService("aligned")))
            self.assertFalse(align._diagram.grab().isNull())
            first_item = align._body_layout.itemAt(0).widget()
            self.assertEqual(first_item.objectName(), "statusBanner")
            self.assertFalse(align._spec_detail_box.isHidden())
            align.spec_toggle.set_checked(False)
            align._on_option_changed()
            self.assertTrue(align._spec_detail_box.isHidden())

            # 5. 导出 GBR：顶栏热刷新 + 单层锁定涨缩芯片一键解除
            gbr = self._track(OutputGerberWindow(_PreviewOutputGerberService()))
            self.assertIsNotNone(gbr.btn_refresh)
            gbr._toggle_select("gtl")
            gbr.btn_common_scale.click()
            self.assertIn("gtl", gbr._custom_scaled)
            gbr._unpin_layer_scale("gtl")
            self.assertNotIn("gtl", gbr._custom_scaled)
            self.assertAlmostEqual(gbr._options["gtl"].x_scale, 1.0, places=6)
            gbr._on_refresh()
            self.assertTrue(gbr.wait_for_idle())
        finally:
            mgr.apply_theme(THEME_LIGHT, persist=False)

    def test_batch2_redesigned_windows_controls_refresh_and_dark_theme(self):
        from xytd_cam.ui.liquid_theme import get_theme_manager
        from xytd_cam.ui.tokens import DARK_COLORS, THEME_DARK, THEME_LIGHT

        mgr = get_theme_manager()
        try:
            # 1. Step 命名弹窗与安装器：SegmentedControl 预设 + 采集器录制态备注行
            step_dlg = self._track(StepNamingDialog())
            self.assertIsInstance(step_dlg.preset_segment, SegmentedControl)
            inst = self._track(InstallerWindow(_PreviewInstallerService()))
            self.assertIsInstance(inst.preset_segment, SegmentedControl)
            rec = self._track(RecorderWindow(_PreviewRecorderService()))
            self.assertTrue(rec.note_row_widget.isHidden())

            # 2. 沉镀金面积：单/双面芯片条 + 暗夜 brand_fg 高对比
            gold = self._track(GoldAreaWindow(_PreviewGoldAreaService()))
            self.assertTrue(gold.wait_for_idle())
            self.assertIn("GTL / CT", gold.top_side_chip.text())
            self.assertIn("GBL / CB", gold.bottom_side_chip.text())

            # 3. 槽刀 +2μm：点行预览与勾选解耦（_on_preview_layer 不改变勾选集）
            slot = self._track(SlotAddOneWindow(_PreviewSlotAddOneService()))
            self.assertTrue(slot.wait_for_idle())
            before_selected = slot._selected_layers()
            slot._on_preview_layer("pth")
            self.assertTrue(slot.wait_for_idle())
            self.assertEqual(slot._preview_layer, "pth")
            self.assertEqual(slot._selected_layers(), before_selected)

            # 4. 加尾孔：右卡尾孔排布示意图可渲染
            endhole = self._track(EndholeWindow(_PreviewEndholeService()))
            self.assertFalse(endhole.diagram_canvas.grab().isNull())

            # 5. 生成单体图：生成前导出按钮隐藏，生成后底栏主操作切至导出按钮
            dwg = self._track(MakeDwgWindow(_PreviewMockService()))
            self.assertTrue(dwg.btn_export_dwg.isHidden())
            self.assertEqual(dwg.btn_ok.property("variant"), "primary")
            dwg._toggle_layer("gtl")
            dwg._on_confirm()
            self.assertTrue(dwg.wait_for_idle())
            self.assertFalse(dwg.btn_export_dwg.isHidden())
            self.assertEqual(dwg.btn_export_dwg.property("variant"), "primary")
            self.assertNotEqual(dwg.btn_ok.property("variant"), "primary")

            # 6. 封边与三类资料导出：顶栏刷新按钮 + StatusBanner + DRL 不可撤销徽标
            fb = self._track(FengbianWindow(_PreviewFengbianService("2l")))
            self.assertIsNotNone(fb.btn_refresh)
            self.assertEqual(fb.notice_banner.objectName(), "statusBanner")
            fb._on_refresh()
            self.assertTrue(fb.wait_for_idle())

            drl = self._track(OutputDrlWindow(_PreviewOutputDrlService()))
            dxf = self._track(OutputDxfWindow(_PreviewOutputDxfService()))
            tgz = self._track(OutputTgzWindow(_PreviewOutputTgzService()))
            self.assertIsNotNone(drl.btn_refresh)
            self.assertIsNotNone(dxf.btn_refresh)
            self.assertIsNotNone(tgz.btn_refresh)
            self.assertIn("不可撤销", drl.warn_label.text())
            drl._on_refresh()
            dxf._on_refresh()
            tgz._on_refresh()
            self.assertTrue(drl.wait_for_idle())
            self.assertTrue(dxf.wait_for_idle())
            self.assertTrue(tgz.wait_for_idle())

            # 7. 全组切换深色主题刷新无异常且关键主数值走 brand_fg
            mgr.apply_theme(THEME_DARK, persist=False)
            self.assertIn(DARK_COLORS.brand_fg, gold.area_value_label.styleSheet())
            self.assertFalse(endhole.diagram_canvas.grab().isNull())
        finally:
            mgr.apply_theme(THEME_LIGHT, persist=False)

    def test_ui_ux_tactile_industrial_upgrade(self) -> None:
        """验证去边框套娃、移除业务弹窗与采集器置顶按钮（保留侧栏图钉）、保留原有色板与微动效组件。"""
        from xytd_cam.ui.base_dialog import LayerSelectRow, StatusBanner
        from xytd_cam.ui.liquid_theme import get_theme_manager
        from xytd_cam.ui.tokens import (
            DARK_COLORS,
            LIGHT_COLORS,
            THEME_DARK,
            THEME_LIGHT,
            build_app_stylesheet,
        )
        from xytd_cam.ui.window_utils import apply_win10_window_chrome, shake_widget

        # 1. 原有双主题核心配色完整保留，且 QSS 去除卡片/列表/工具项套边框、保留实体键帽底厚
        self.assertEqual(LIGHT_COLORS.bg_canvas, "#F4F6F1")
        self.assertEqual(LIGHT_COLORS.brand_primary, "#1F6E43")
        self.assertEqual(DARK_COLORS.bg_canvas, "#111814")
        self.assertEqual(DARK_COLORS.brand_primary, "#258550")
        qss_light = build_app_stylesheet(1.0, theme=THEME_LIGHT)
        self.assertIn("QFrame[card=\"true\"] {\n        background-color: #FFFFFF;\n        border: none;", qss_light)
        self.assertIn("QListWidget {\n        background-color: transparent;\n        border: none;", qss_light)
        self.assertIn(f"border-bottom: 3px solid {LIGHT_COLORS.brand_ledge};", qss_light)

        # 2. 业务弹窗与录屏器已移除置顶按钮，仅贴边侧栏保留图钉按钮
        dxf = self._track(OutputDxfWindow(_PreviewOutputDxfService()))
        rec = self._track(RecorderWindow(_PreviewRecorderService()))
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertFalse(hasattr(dxf, "btn_pin"))
        self.assertFalse(hasattr(rec, "btn_pin"))
        self.assertTrue(hasattr(dock.widget, "btn_pin"))
        self.assertTrue(dock.widget.btn_pin.isCheckable())

        # 3. 微动效组件与 Win10/11 标题栏辅助在浅/深双主题下均可安全渲染
        mgr = get_theme_manager()
        try:
            apply_win10_window_chrome(dxf, dark=False)
            sw = AnimatedSwitch(checked=False)
            sw.set_pressed(True)
            sw.set_checked(True, animate=True)
            self.assertFalse(sw.grab().isNull())
            sw.set_pressed(False)
            sw.close()

            row = LayerSelectRow(None, "gtl", False, lambda _n: None, "testRow")
            row.resize(260, 34)
            row.set_checked(True)
            self.assertFalse(row.grab().isNull())
            row.close()

            banner = StatusBanner(dxf, "", "info")
            banner.set_banner("success", "导出成功")
            self.assertFalse(banner.grab().isNull())
            shake_widget(dxf.btn_ok)

            # 侧栏液体换肤与深色标题栏联动无异常
            mgr.apply_theme(THEME_DARK, persist=False)
            apply_win10_window_chrome(dxf, dark=True)
            self.assertFalse(dock.widget.grab().isNull())
            self.assertFalse(dxf.grab().isNull())

            # 4. 侧栏长分组折叠/展开采用双层快照裁剪抽屉，不挤压子按钮高度且箭头同步
            origin_sec = dock.widget._group_sections.get("原稿处理")
            self.assertIsNotNone(origin_sec)
            items_host = origin_sec["items_host"]
            chevron = origin_sec["chevron"]
            items_host.sync_static_state(expanded=True)
            full_h = items_host.height()
            self.assertGreater(full_h, 200)
            items_host.sync_static_state(expanded=False)
            self.assertEqual(items_host.height(), 0)
            self.assertEqual(chevron._progress, 0.0)
            items_host.sync_static_state(expanded=True)
            self.assertEqual(items_host.height(), full_h)
            self.assertEqual(chevron._progress, 1.0)
        finally:
            mgr.apply_theme(THEME_LIGHT, persist=False)

    def test_copper_tools_launch_from_dock_with_rpc_style_proxy(self):
        class _RpcLikeDockService(_PreviewDockService):
            def create_tool_service(self, tool_id):
                base = super().create_tool_service(tool_id)
                if tool_id not in COPPER_TOOLS:
                    return base

                class _Proxy:
                    def load_context(self, step=None):
                        return base.load_context(step)

                    def run(self, request):
                        return base.run(request)

                return _Proxy()

        dock = self._track(DockWindow(_RpcLikeDockService(), preview_mode=True)).widget
        for tool in dock._tools_by_id.values():
            if tool.tool_id not in COPPER_TOOLS:
                continue
            with self.subTest(tool=tool.name):
                dock._on_click_tool(tool)
                self.assertTrue(dock.wait_for_launches())
                self.assertIn(tool.tool_id, dock._open_windows, dock.feedback_label.text())
                dialog = dock._open_windows[tool.tool_id].dialog
                self.assertIn(tool.name, dialog.windowTitle())
                dialog.close()

    def test_char_edit_window_selection_bar_and_dual_theme(self):
        from PyQt5.QtWidgets import QApplication, QRadioButton, QSizePolicy
        from xytd_cam.ui.char_edit_window import _SelectionBar
        from xytd_cam.ui.liquid_theme import get_theme_manager
        from xytd_cam.ui.tokens import THEME_DARK, THEME_LIGHT

        captured = []
        responses = [
            CharEditResult(True, work_layer="gbo", processed_chars=3, symbol="r150", message="字符编辑完成（gbo）"),
            CharEditResult(True, work_layer="gto", processed_chars=2, symbol="r150", message="字符编辑完成（gto）"),
            CharEditResult(False, work_layer="gto", message="工作层 gto 当前未选中任何文字"),
            CharEditResult(True, work_layer="gbo", processed_chars=5, symbol="r150", message="字符编辑完成（gbo）"),
        ]

        class _StubCharEditService:
            def load_context(self, step=None):
                return CharEditContext(
                    "2P43217A0", step or "edit",
                    (LayerMeta("gto", "board", "silk_screen", "top"), LayerMeta("gbo", "board", "silk_screen", "bottom")),
                    ("orig", "edit", "pnl"), "gto", 6,
                )

            def run(self, request):
                captured.append(request)
                return responses.pop(0)

        win = self._track(CharEditWindow(_StubCharEditService()))
        defaults = CharEditRequest("JobX", "edit")
        self.assertEqual((defaults.height, defaults.dot_diameter, defaults.spacing), (0.8, 0.12, 0.1))
        self.assertEqual((win.height_spin.value(), win.dot_spin.value(), win.spacing_spin.value()),
                         (defaults.height, defaults.dot_diameter, defaults.spacing))
        self.assertIn(module_version("char_edit"), win.windowTitle())
        self.assertFalse(hasattr(win, "btn_pin"))
        self.assertEqual(win.findChildren(QRadioButton), [])
        self.assertIsInstance(win.direction_control, SegmentedControl)
        self.assertEqual(win.height_spin.sizePolicy().horizontalPolicy(), QSizePolicy.Expanding)
        self.assertEqual(win.height_spin.sizePolicy().verticalPolicy(), QSizePolicy.Fixed)

        # 关于按钮动态版本号，零 QMessageBox
        win._on_about()
        self.assertIn(module_version("char_edit"), win.feedback_banner.label.text())

        # 主窗体单次执行：动态回传 work_layer 并刷新副标题
        win.height_spin.setValue(1.2)
        win.dot_spin.setValue(0.15)
        win.spacing_spin.setValue(0.2)
        win.direction_control.setCurrentIndex(1)
        win._on_confirm()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].direction, "Y")
        self.assertEqual(win._context.work_layer, "gbo")
        self.assertIn("gbo", win._header_subtitle_label.text())

        # 进入右上角悬浮连续框选栏
        win._on_select()
        bar = win._selection_bar
        self.assertIsInstance(bar, _SelectionBar)
        self.assertTrue(bar.isVisible())
        self.assertFalse(win.isVisible())
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.assertLessEqual(abs((geo.right() - bar.width() - 16) - bar.x()), 4)
            self.assertLessEqual(abs((geo.top() + 16) - bar.y()), 4)

        # 第 1 次连续执行成功：计数=1，同步层名 gto，不唤回主窗体
        bar.execute_button.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._done_count, 1)
        self.assertIn("已修正 1 组", bar.status_label.text())
        self.assertIn("gto", bar.layer_badge.text())
        self.assertTrue(bar.isVisible())
        self.assertFalse(win.isVisible())

        # 第 2 次失败：不弹弹窗、不递增计数、状态条提示失败
        bar.execute_button.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._done_count, 1)
        self.assertIn("上组失败", bar.status_label.text())
        self.assertTrue(bar.isVisible())
        self.assertFalse(win.isVisible())

        # 双主题切换：主窗体与悬浮框选栏均可正常刷新渲染
        mgr = get_theme_manager()
        try:
            mgr.apply_theme(THEME_DARK, persist=False)
            self.assertFalse(bar.grab().isNull())
            self.assertFalse(win.grab().isNull())
            # 第 3 次执行成功：计数=2，同步层名 gbo
            bar.execute_button.click()
            self.assertTrue(win.wait_for_idle())
            self.assertEqual(win._done_count, 2)
            self.assertIn("gbo", bar.layer_badge.text())
            # 完成退出：唤回主窗体且不额外下发请求
            before_count = len(captured)
            bar.cancel_button.click()
            QApplication.processEvents()
            self.assertEqual(len(captured), before_count)
            self.assertIsNone(win._selection_bar)
            self.assertTrue(win.isVisible())
            self.assertIn("共修正 2 组", win.status_label.text())
        finally:
            mgr.apply_theme(THEME_LIGHT, persist=False)


if __name__ == "__main__":
    unittest.main()
