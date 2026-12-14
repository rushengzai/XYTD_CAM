"""前端 PyQt5 无头回归冒烟测试（纳入 unittest discover，防止 UI 回归零覆盖）。"""
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QLabel, QMessageBox, QWidget

from xytd_cam.modules.dock import TOOLS
from xytd_cam.ui import contracts as C
from xytd_cam.ui.add_mark_smt_window import AddMarkSmtWindow
from xytd_cam.ui.align_frame_window import AlignFrameWindow, format_spec_preview
from xytd_cam.ui.base_dialog import (
    LAYER_NAME_BADGES, AnimatedSwitch, LayerSelectCard, LayerSelectRow, SegmentedControl, ToggleOptionRow,
    build_error_dialog, is_bottom_layer, is_solder_mask_layer, make_layer_type_badge, resolve_log_dir,
)
from xytd_cam.ui.delete_dup_hole_window import DeleteDupHoleWindow
from xytd_cam.ui.dock_window import DockWindow, _load_dock_prefs, _save_dock_prefs
from xytd_cam.ui.endhole_window import EndholeWindow
from xytd_cam.ui.export_widgets import OutputDirCard
from xytd_cam.ui.fengbian_window import FengbianWindow
from xytd_cam.ui.gold_area_window import GoldAreaWindow
from xytd_cam.ui.installer_window import InstallerWindow
from xytd_cam.ui.line_check_window import LineCheckWindow
from xytd_cam.ui.liquid_theme import get_theme_manager
from xytd_cam.ui.makedwg_window import MakeDwgWindow
from xytd_cam.ui.netlist_compare_window import NetlistCompareWindow
from xytd_cam.ui.output_drl_window import OutputDrlWindow
from xytd_cam.ui.output_dxf_window import OutputDxfWindow
from xytd_cam.ui.output_gerber_window import COMMON_SCALE_X, COMMON_SCALE_Y, OutputGerberWindow
from xytd_cam.ui.output_tgz_window import OutputTgzWindow
from xytd_cam.ui.preview import (
    _PreviewAddMarkSmtService, _PreviewAlignFrameService, _PreviewDeleteDupHoleService, _PreviewDockService,
    _PreviewEndholeService, _PreviewFengbianService, _PreviewGoldAreaService, _PreviewInstallerService,
    _PreviewLineCheckService, _PreviewMockService, _PreviewNetlistCompareService, _PreviewOutputDrlService,
    _PreviewOutputDxfService, _PreviewOutputGerberService, _PreviewOutputTgzService, _PreviewRecorderService,
    _PreviewSlotAddOneService, _PreviewStretchEdgeService,
)
from xytd_cam.ui.recorder_window import RecorderWindow
from xytd_cam.ui.slot_add_one_window import SlotAddOneWindow
from xytd_cam.ui.stretch_edge_window import StretchEdgeWindow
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
            os.environ, {"XYTD_EXPORT_STATE_PATH": str(Path(self._export_state_dir.name) / "export_dir_state.json")}
        )
        self._export_state_patch.start()

    def tearDown(self) -> None:
        for win in reversed(self._windows):
            w = getattr(win, "dialog", None) or getattr(win, "widget", None)
            if w is not None:
                hasattr(w, "_poll_timer") and w._poll_timer.stop()
                w.close()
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
        self.assertEqual(backend_ids, [t.tool_id for t in _PreviewDockService().list_tools()])
        self.assertEqual(set(backend_ids), set(MODULE_VERSIONS.keys()))
        for t in TOOLS:
            self.assertEqual(t.badge, module_version(t.tool_id))

    def test_factory_layer_naming_and_no_deprecated_term(self):
        expected = {"ct": "阻焊", "cb": "阻焊", "gts": "阻焊油墨", "gbs": "阻焊油墨", "ly1": "绿油", "ly2": "绿油", "ym-1": "电磁膜", "ym-2": "电磁膜"}
        for name, label in expected.items():
            self.assertEqual(LAYER_NAME_BADGES[name][0], label)
        self.assertTrue(is_solder_mask_layer(C.LayerMeta("ct", "board", "solder_mask", "top")))
        self.assertTrue(is_solder_mask_layer(C.LayerMeta("gts", "board", "document", "top")))
        self.assertFalse(is_solder_mask_layer(C.LayerMeta("ym-1", "board", "solder_mask", "top")))
        self.assertTrue(is_bottom_layer(C.LayerMeta("cb", "board", "solder_mask", "none")))
        self.assertTrue(is_bottom_layer(C.LayerMeta("ym-2", "board", "solder_mask", "none")))
        self.assertFalse(is_bottom_layer(C.LayerMeta("ct", "board", "solder_mask", "top")))
        badge = make_layer_type_badge("solder_mask", layer_name="ym-2")
        self.assertTrue(badge is not None and badge.text() == "电磁膜")
        for path in list((ROOT / "src").rglob("*.py")) + [ROOT / "design.md"]:
            self.assertNotIn("防焊", path.read_text(encoding="utf-8"), f"发现已废弃术语：{path}")

    def test_all_windows_construct_and_version_badges_match(self):
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertEqual(len(dock.widget._tools), len(TOOLS))
        self.assertIn(APP_VERSION, self._track(InstallerWindow(_PreviewInstallerService())).dialog.windowTitle())
        rec = self._track(RecorderWindow(_PreviewRecorderService()))
        self.assertIn(RECORDER_VERSION, rec.dialog.windowTitle())
        self.assertFalse(rec.dialog.log_editor_row.isVisible())
        for tid, win in (
            ("output_tgz", OutputTgzWindow(_PreviewOutputTgzService())),
            ("output_gerber", OutputGerberWindow(_PreviewOutputGerberService())),
            ("endhole", EndholeWindow(_PreviewEndholeService())),
            ("fengbian_2l", FengbianWindow(_PreviewFengbianService("2l"))),
            ("fengbian_4l", FengbianWindow(_PreviewFengbianService("4l"))),
        ):
            self.assertIn(module_version(tid), self._track(win).dialog.windowTitle())

    def test_drl_filters_drill_only_and_dxf_mirrors_bottom_by_default(self):
        drl = self._track(OutputDrlWindow(_PreviewOutputDrlService()))
        self.assertTrue(drl.dialog._layers and all(l.layer_type.lower() == "drill" for l in drl.dialog._layers))

        dxf = self._track(OutputDxfWindow(_PreviewOutputDxfService())).dialog
        self.assertIn(module_version("output_dxf"), dxf.windowTitle())
        self.assertEqual((dxf._mirrors.get("cb"), dxf._mirrors.get("ym-2"), dxf._mirrors.get("ct")), (True, True, False))
        self.assertEqual((dxf.x_scale_spin.decimals(), dxf.y_scale_spin.decimals()), (4, 4))
        self.assertAlmostEqual(dxf.x_scale_spin.singleStep(), 0.0001, places=6)
        self.assertTrue(dxf.scale_preview_label.isHidden())
        dxf.y_scale_spin.setValue(1.0002)
        self.assertIn("_X+0.0Y+2.0.dxf", dxf.scale_preview_label.text())
        dxf.x_scale_spin.setValue(0.9995)
        dxf.y_scale_spin.setValue(1.0003)
        self.assertIn("_X-5.0Y+3.0.dxf", dxf.scale_preview_label.text())
        dxf._toggle_select("ct")
        res = _PreviewOutputDxfService().run(C.OutputDxfRequest("1s43463a0", "pnl", "D:/job/1S43463A0/1S43463A0_DXF/", dxf.get_selected_options(), "1S43463A0-", x_scale=0.9995, y_scale=1.0003))
        self.assertEqual(res.exported_files, ("1S43463A0-ct-_X-5.0Y+3.0.dxf",))
        dxf.btn_reset_scale.click()
        self.assertAlmostEqual(dxf.x_scale_spin.value(), 1.0, places=6)
        self.assertAlmostEqual(dxf.y_scale_spin.value(), 1.0, places=6)
        self.assertTrue(dxf.scale_preview_label.isHidden())

    def test_gerber_scale_common_scale_and_netlist_check(self):
        dlg = self._track(OutputGerberWindow(_PreviewOutputGerberService())).dialog
        self.assertIn(module_version("output_gerber"), dlg.windowTitle())
        self.assertTrue(dlg.scale_preview_label.isHidden())
        self.assertIn(f"{COMMON_SCALE_X:.4f}", dlg.btn_common_scale.text())
        self.assertIn(f"{COMMON_SCALE_Y:.4f}", dlg.btn_common_scale.text())

        dlg.y_scale_spin.setValue(1.0002)
        self.assertIn("_X+0.0Y+2.0.gbr", dlg.scale_preview_label.text())
        dlg.suffix_input.setText(".art")
        self.assertIn("_X+0.0Y+2.0.art", dlg.scale_preview_label.text())
        dlg._toggle_select("gtl")
        dlg.btn_common_scale.click()
        self.assertAlmostEqual(dlg.x_scale_spin.value(), COMMON_SCALE_X, places=6)
        self.assertAlmostEqual(dlg.y_scale_spin.value(), COMMON_SCALE_Y, places=6)
        self.assertIn("gtl", dlg._custom_scaled)
        self.assertAlmostEqual(dlg._options["gtl"].y_scale, COMMON_SCALE_Y, places=6)
        dlg.btn_reset_scale.click()
        self.assertAlmostEqual(dlg.x_scale_spin.value(), 1.0, places=6)
        self.assertTrue(dlg.scale_preview_label.isHidden())

        res = _PreviewOutputGerberService().run(C.OutputGerberRequest(
            "4s43456a0", "pnl", "D:/job/4S43456A0/4S43456A0/",
            (C.GerberLayerOption("gtl", x_scale=1.0, y_scale=1.0002), C.GerberLayerOption("gbl")), "4S43456A0-", ".gbr",
        ))
        self.assertEqual(res.exported_files, ("4S43456A0-gtl_X+0.0Y+2.0.gbr", "4S43456A0-gbl.gbr"))

        captured, shown_errors = [], []

        def _make_stub(steps=("orig", "edit", "pnl"), block=False):
            def _run(req):
                captured.append(req)
                if block and req.netlist_check:
                    rep = C.NetlistCompareReport(
                        req.netlist_ref_step, req.netlist_cur_step, 2, 1,
                        (C.NetlistMismatchGroup("short", ("NET0", "NET4"), ("NET0",)), C.NetlistMismatchGroup("broken", ("NET9",), ("NET9", "NET12"))), True,
                    )
                    return C.OutputGerberResult(False, req.output_dir, (), "网络检测阻断", netlist_report=rep)
                rep = C.NetlistCompareReport(req.netlist_ref_step, req.netlist_cur_step, 0, 0) if req.netlist_check else None
                return C.OutputGerberResult(True, req.output_dir, ("2S43556A0-gtl.gbr",), "ok", netlist_report=rep)
            return SimpleNamespace(
                load_context=lambda: C.OutputGerberContext("2s43556a0", "pnl", steps, (C.LayerMeta("gtl", "board", "signal", "top"),), "D:/job/2S43556A0/2S43556A0/", "2S43556A0-"),
                run=_run,
            )

        gdlg = self._track(OutputGerberWindow(_make_stub(block=True))).dialog
        self.assertTrue(gdlg.netlist_toggle.is_checked() and gdlg.netlist_hint_label.isHidden())
        self.assertEqual((gdlg.netlist_ref_combo.currentText(), gdlg.netlist_cur_combo.currentText()), ("orig", "edit"))
        gdlg._toggle_select("gtl")
        gdlg.dir_card.path_input.setText("D:/Desktop/2S43556A0/")
        gdlg.show_error = lambda t, m: shown_errors.append((t, m)) or 0
        gdlg._on_export()
        self.assertTrue(gdlg.wait_for_idle())
        self.assertTrue(captured[0].netlist_check and captured[0].auto_sort and gdlg.result_card.isHidden())
        self.assertIn("阻止导出", shown_errors[0][0])
        self.assertIn("短路 2 处 · 开路 1 处", shown_errors[0][1])
        self.assertIn("NET0, NET4", shown_errors[0][1])

        gdlg.netlist_toggle.set_checked(False)
        gdlg._on_netlist_toggle_changed(False)
        self.assertFalse(gdlg.netlist_ref_combo.isEnabled() or gdlg.netlist_cur_combo.isEnabled())
        gdlg._on_export()
        self.assertTrue(gdlg.wait_for_idle())
        self.assertFalse(captured[-1].netlist_check or gdlg.result_card.isHidden())

        mdlg = self._track(OutputGerberWindow(_make_stub(steps=("edit", "pnl")))).dialog
        self.assertEqual((mdlg.netlist_ref_combo.currentText(), mdlg.netlist_cur_combo.currentText()), ("", "edit"))
        self.assertFalse(mdlg.netlist_hint_label.isHidden())
        mdlg._toggle_select("gtl")
        mdlg.dir_card.path_input.setText("D:/Desktop/2S43556A0/")
        miss_errs = []
        mdlg.show_error = lambda t, m: miss_errs.append((t, m)) or 0
        before = len(captured)
        mdlg._on_export()
        self.assertEqual(len(captured), before)
        self.assertIn("配置无效", miss_errs[0][0])

    def test_endhole_flat_select_and_refresh_reloads_context(self):
        dlg = self._track(EndholeWindow(_PreviewEndholeService())).dialog
        self.assertEqual({i.name for i in dlg._layers}, {"f01", "pth"})
        self.assertFalse(hasattr(dlg, "layer_combo"))
        self.assertEqual(dlg._current_layer(), "")
        dlg._on_select_layer("pth")
        self.assertEqual((dlg._current_layer(), dlg._tool_sizes), ("pth", (300, 500, 1000)))
        dlg._service.load_tools = mock.Mock(side_effect=AssertionError("首屏选层不应再发 RPC"))
        dlg._on_select_layer("f01")
        self.assertEqual(dlg._build_request().drill_layer, "f01")
        dlg._service.load_tools.assert_not_called()

        # 回归：顶栏刷新须真实调用 service.load_context() 刷新工单与钻孔层
        ctxs = [
            C.EndholeContext("JOB_1", "pnl", ("edit", "pnl"), (C.LayerMeta("f01", "board", "drill", "none"),), tools_by_layer=(("f01", (200.0,)),)),
            C.EndholeContext("JOB_2", "pnl", ("edit", "pnl"), (C.LayerMeta("pth", "board", "drill", "none"),), tools_by_layer=(("pth", (350.0, 500.0)),)),
        ]
        calls = [0]

        def _load():
            i = min(calls[0], len(ctxs) - 1)
            calls[0] += 1
            return ctxs[i]

        svc = SimpleNamespace(load_context=_load, load_tools=lambda _j, _s, _l: (350.0, 500.0), apply=lambda r: C.EndholeResult(True, r.drill_layer, (), "ok"))
        rdlg = self._track(EndholeWindow(svc)).dialog
        self.assertEqual({i.name for i in rdlg._layers}, {"f01"})
        rdlg.btn_refresh.click()
        self.assertTrue(rdlg.wait_for_idle())
        self.assertGreaterEqual(calls[0], 2)
        self.assertEqual(rdlg._header_job_badge.text(), "JOB: JOB_2")
        self.assertEqual({i.name for i in rdlg._layers}, {"pth"})

    def test_makedwg_and_output_dir_card_auto_sort(self):
        card_a1 = OutputDirCard("D:/job/2S43556A0/2S43556A0/", job="2s43556a0", enable_auto_sort=True)
        self.assertTrue(card_a1.auto_sort_enabled() and card_a1.output_dir() == "")
        card_a1.path_input.setText("C:/Users/Test/Desktop/2S43556A0/")
        card_a1.remember_current_dir()
        card_a1.close()

        card_a2 = OutputDirCard("D:/job/2S43556A0/2S43556A0_DXF/", job="2S43556A0", enable_auto_sort=True)
        self.assertEqual(card_a2.output_dir(), "C:/Users/Test/Desktop/2S43556A0/")
        card_a2.close()

        card_b = OutputDirCard("D:/job/1S99999A0/1S99999A0_CAM/", job="1s99999a0", enable_auto_sort=True)
        self.assertEqual(card_b.output_dir(), "")
        card_b.set_auto_sort(False)
        self.assertEqual((card_b.auto_sort_enabled(), card_b.output_dir()), (False, "D:/job/1S99999A0/1S99999A0_CAM/"))
        card_b.close()

        svc = _PreviewMockService()
        expected_order = [l.name for l in svc.load_context().layers]
        dlg = self._track(MakeDwgWindow(svc)).dialog
        self.assertIn(module_version("makedwg"), dlg.windowTitle())
        self.assertEqual(dlg._current_step(), "edit")
        dlg.step_combo.setCurrentText("set")
        self.assertIn("set-dwg", dlg._header_subtitle_label.text())
        self.assertEqual([l.name for l in dlg._layers], expected_order)
        dlg.search_input.setText("fr4")
        vis = [dlg.layer_list.itemWidget(dlg.layer_list.item(i)).name for i in range(dlg.layer_list.count()) if not dlg.layer_list.item(i).isHidden()]
        self.assertEqual(vis, ["fr4-b"])
        dlg._toggle_layer("fr4-b")
        dlg.search_input.setText("")
        dlg._toggle_layer("gtl")
        self.assertEqual(dlg.get_selected_layers(), ["gtl", "fr4-b"])

        self.assertTrue(dlg.export_panel.isHidden())
        dlg._on_confirm()
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.export_panel.isHidden())
        self.assertEqual(dlg.export_layer_badge.text(), "set-dwg")
        dlg.dir_card.path_input.setText("C:/Users/Test/Desktop/XYTD-2026-0088/")
        dlg._on_export_dwg()
        self.assertTrue(dlg.wait_for_idle())
        self.assertIn("DWG", dlg.result_text.text())

    def test_align_frame_add_mark_smt_and_stretch_edge(self):
        self.assertEqual(format_spec_preview(250.0, 645.0, 10, "250*200*0PCS/PNL $$yyyy -$$mm -$$dd  FW"), "250*645*10PCS/PNL $$yyyy -$$mm -$$dd  FW")
        af = self._track(AlignFrameWindow(_PreviewAlignFrameService("grow"))).dialog
        self.assertIn(module_version("align_frame"), af.windowTitle())
        af.pcs_spin.setValue(18)
        self.assertIn("250*645*18PCS/PNL", af.spec_preview_lbl.text())
        af.step_combo.setCurrentText("edit")
        self.assertTrue(af.wait_for_idle() and not af._base_ready)
        af.step_combo.setCurrentText("pnl")
        self.assertTrue(af.wait_for_idle() and af._base_ready)
        af2 = self._track(AlignFrameWindow(_PreviewAlignFrameService("aligned"))).dialog
        af2.spec_toggle.set_checked(False)
        af2.break_toggle.set_checked(False)
        af2._on_option_changed()
        self.assertFalse(af2.btn_ok.isEnabled())

        ms = self._track(AddMarkSmtWindow(_PreviewAddMarkSmtService("set"))).dialog
        self.assertFalse(hasattr(ms, "spacing_spin") or hasattr(ms, "asym_spin"))
        ms.edge_x_spin.setValue(4.0)
        ms.edge_y_spin.setValue(3.0)
        req = ms._build_request()
        self.assertEqual((req.edge_x_mm, req.edge_y_mm, req.mark_spacing_mm, req.asymmetric_offset_mm), (4.0, 3.0, 5.0, 5.0))
        ms.step_combo.setCurrentText("pnl")
        self.assertTrue(ms.wait_for_idle() and ms._non_set_guard is not None and not ms.btn_ok.isEnabled())
        ms._non_set_guard.set_checked(True)
        ms._update_action_state()
        self.assertTrue(ms.btn_ok.isEnabled())
        ms.step_combo.setCurrentText("set")
        self.assertTrue(ms.wait_for_idle() and ms._non_set_guard is None and ms.btn_ok.isEnabled())

        se = self._track(StretchEdgeWindow(_PreviewStretchEdgeService("ready"))).dialog
        self.assertEqual((se._build_request().mode, se._build_request().ref_type, se._build_request().offset_mm), ("auto_near", "profile", 0.3))
        se.ref_type_combo.setCurrentIndex(1)
        self.assertEqual((se.ref_layer_combo.currentText(), se._build_request().ref_type), ("gko", "layer"))
        se.ref_type_combo.setCurrentIndex(2)
        self.assertEqual(se._mode, "manual_edges")
        se.offset_spin.setValue(0.0)
        self.assertFalse(se.btn_ok.isEnabled())
        se.offset_spin.setValue(0.5)
        self.assertTrue(se.btn_ok.isEnabled())
        se._toggle_edge("left")
        self.assertFalse(se.btn_ok.isEnabled())
        se._toggle_edge("top")
        self.assertTrue(se.btn_ok.isEnabled())
        se.step_combo.setCurrentText("pnl")
        self.assertTrue(se.wait_for_idle() and not se.btn_ok.isEnabled())

    def test_gold_area_and_netlist_compare(self):
        ga = self._track(GoldAreaWindow(_PreviewGoldAreaService())).dialog
        self.assertTrue(ga.wait_for_idle())
        self.assertEqual((ga.area_unit_label.text(), ga.area_value_label.text()), ("dm²", "1.2846"))
        self.assertIn("12,845.62 mm²", ga.area_sub_label.text())
        self.assertIn("不碰 GTL/GBL", ga.help_badge.toolTip())
        ga.step_combo.setCurrentText("edit")
        self.assertTrue(ga.wait_for_idle() and "按 edit 计算" in ga.step_hint_label.text())
        ga.btn_copy.click()
        self.assertIn("金面积", self._app.clipboard().text())

        calls, gctxs = [], [C.GoldAreaContext("JOB_A", "pnl", ("edit", "pnl"), (), True, ("ct", "cb")), C.GoldAreaContext("JOB_B", "PNL", ("EDIT", "PNL"), (), True, ())]
        git = iter(gctxs)
        gsvc = SimpleNamespace(
            load_context=lambda step=None: next(git, gctxs[-1]),
            compute=lambda r: (calls.append((r.job, r.step)), C.GoldAreaResult(True, r.step, 2000.0, 0.2, "mm2", "2000", (), "ok"))[1],
        )
        ga2 = self._track(GoldAreaWindow(gsvc)).dialog
        self.assertTrue(ga2.wait_for_idle() and calls == [] and "缺少必需层" in ga2.step_hint_label.text())
        ga2.btn_refresh.click()
        self.assertTrue(ga2.wait_for_idle() and ga2._header_job_badge.text() == "JOB: JOB_B" and calls == [("JOB_B", "PNL")])
        ga2.step_combo.setCurrentText("EDIT")
        self.assertTrue(ga2.wait_for_idle())
        ga2.btn_refresh.click()
        self.assertTrue(ga2.wait_for_idle() and ga2._current_step() == "EDIT" and calls[-1] == ("JOB_B", "EDIT"))

        nruns = []
        nctxs = [C.NetlistCompareContext("JOB_MISS", "edit", ("edit",), ("orig",)), C.NetlistCompareContext("2P43217A0", "edit", ("orig", "edit"), ())]
        nit = iter(nctxs)
        nsvc = SimpleNamespace(
            load_context=lambda step=None: next(nit, nctxs[-1]),
            run=lambda r: (nruns.append(r.job), C.NetlistCompareResult(True, r.job, message="已打开 Genesis 网络对比窗口（orig ↔ edit）。"))[1],
        )
        nc = self._track(NetlistCompareWindow(nsvc)).dialog
        self.assertFalse(nc.btn_ok.isEnabled())
        self.assertIn("缺失", nc.orig_badge.text())
        nc.btn_refresh.click()
        self.assertTrue(nc.wait_for_idle() and nc.btn_ok.isEnabled())
        nc.btn_ok.click()
        self.assertTrue(nc.wait_for_idle() and nruns == ["2P43217A0"])

    def test_slot_add_one_and_delete_dup_hole(self):
        sl = self._track(SlotAddOneWindow(_PreviewSlotAddOneService())).dialog
        self.assertTrue(sl.wait_for_idle() and sl._selected_layers() == ("f01",) and sl._preview_layer == "f01")
        sl._service.load_tools = mock.Mock(side_effect=AssertionError("首屏选层不应再发 RPC"))
        sl._on_toggle_layer("pth")
        sl._service.load_tools.assert_not_called()
        self.assertEqual((sl._selected_layers(), sl._preview_layer), (("f01", "pth"), "pth"))
        sl._on_toggle_layer("f01")
        self.assertEqual((sl._selected_layers(), sl._preview_layer), (("pth",), "f01"))
        sl._select_slot_layers()
        self.assertEqual(sl._selected_layers(), ("f01",))
        sl._clear_selection()
        self.assertFalse(sl.btn_ok.isEnabled())

        dsvc, seen = _PreviewDeleteDupHoleService(), []
        orig_run = dsvc.run
        dsvc.run = lambda r: (seen.append(tuple(r.layers)), orig_run(r))[1]
        dd = self._track(DeleteDupHoleWindow(dsvc)).dialog
        self.assertTrue(dd.wait_for_idle())
        self.assertEqual((dd.warn_label.text(), dd._selected_layers(), dd.btn_ok.isEnabled()), ("不可撤销", (), False))
        dd._rebuild_layer_list()
        self.assertEqual(dd._selected_layers(), ())
        dd._on_toggle_layer("f01")
        self.assertEqual((dd._selected_layers(), dd.btn_ok.isEnabled()), (("f01",), True))
        with patch("xytd_cam.ui.delete_dup_hole_window.QMessageBox.question", return_value=QMessageBox.No):
            dd._on_run()
            self.assertTrue(dd.wait_for_idle() and seen == [])
        shown = []
        with patch("xytd_cam.ui.delete_dup_hole_window.QMessageBox.question", return_value=QMessageBox.Yes), \
             patch("xytd_cam.ui.delete_dup_hole_window.QMessageBox.information", side_effect=lambda _p, _t, txt: shown.append(txt)):
            dd._on_run()
            self.assertTrue(dd.wait_for_idle())
        self.assertEqual(seen, [("f01",)])
        self.assertTrue(shown and "已执行删除重孔" in shown[0])

    def test_line_check_results_alerts_locate_and_cleanup(self):
        svc, seen, located = _PreviewLineCheckService(), [], []
        orig_run, orig_loc = svc.run, svc.locate
        svc.run = lambda r: (seen.append(tuple(r.layers)), orig_run(r))[1]
        svc.locate = lambda r: (located.append(r), orig_loc(r))[1]
        lc = self._track(LineCheckWindow(svc)).dialog
        self.assertTrue(lc.wait_for_idle() and len(lc._selected_layers()) == 12 and lc.btn_ok.isEnabled())
        lc._clear_selection()
        self.assertFalse(lc.btn_ok.isEnabled())
        lc._select_all()
        lc._on_run()
        self.assertTrue(lc.wait_for_idle())
        self.assertEqual((lc.spacing_value.text(), lc.width_value.text()), ("0.045", "0.070"))
        self.assertEqual(lc.spacing_place.text(), "最小线距：Circuit to circuit · gtl")
        self.assertNotIn("7.5498", lc.spacing_place.text())
        lc.btn_view_spacing.click()
        self.assertTrue(lc.wait_for_idle() and len(located) == 1 and located[0].kind == "spacing")

        ctx = C.LineCheckContext("1S43579A0", "edit", ("orig", "edit"), ("gtl", "gbl"), empty_layers=("gbl",))
        cur_res = [C.LineCheckResult(True, "edit", ("gtl", "gbl"), "", 0, "2.500", 13, empty_layers=("gbl",), spacing_threshold_mm="0.508", warning_banner="未检出 ≤ 0.508 mm", warning_level="warn", message="ok")]
        asvc = SimpleNamespace(load_context=lambda step=None: ctx, run=lambda r: cur_res[0], locate=lambda r: None)
        alc = self._track(LineCheckWindow(asvc)).dialog
        self.assertTrue(alc.wait_for_idle() and alc._rows["gbl"].empty_badge.isVisibleTo(alc) and not alc.alert_banner.isHidden())
        alc._on_run()
        self.assertTrue(alc.wait_for_idle() and (alc.spacing_value.text(), alc._spacing_tone, alc._width_tone) == ("> 0.508", "warn", "normal"))
        cur_res[0] = C.LineCheckResult(True, "edit", ("gtl", "gbl"), empty_layers=("gtl", "gbl"), warning_banner="均为空层", warning_level="danger", message="empty")
        alc._on_run()
        self.assertTrue(alc.wait_for_idle() and (alc.spacing_value.text(), alc.width_value.text(), alc._alert_level) == ("空层", "空层", "danger"))
        cur_res[0] = C.LineCheckResult(True, "edit", ("gtl", "gbl"), empty_layers=("gbl",), no_trace_layers=("gtl",), spacing_threshold_mm="0.508", warning_banner="无走线", warning_level="warn", message="ok")
        alc._on_run()
        self.assertTrue(alc.wait_for_idle() and (alc.width_value.text(), alc._width_tone) == ("无走线", "warn"))
        alc.on_theme_changed("dark")
        alc.on_theme_changed("light")

        closed, rec = threading.Event(), {"locate": [], "close": []}
        csvc = SimpleNamespace(
            load_context=lambda step=None: C.LineCheckContext("1S43579A0", step or "edit", ("orig", "edit", "pnl"), ("gtl", "gbl")),
            run=lambda r: C.LineCheckResult(True, r.step, tuple(r.layers), "0.064", 12, "2.530", 13,
                                            spacing_place=C.LineCheckPlace("C2C", "gtl", "10", "20", job=r.job, step=r.step),
                                            width_place=C.LineCheckPlace("r99", "gtl", "12", "15", job=r.job, step=r.step), message="ok"),
            locate=lambda r: (rec["locate"].append((r.kind, r.job, r.step)), C.LineCheckLocateResult(True, "ok"))[1],
            close_results=lambda j="", s="": (rec["close"].append((j, s)), closed.set()),
        )
        clc = self._track(LineCheckWindow(csvc)).dialog
        clc._on_run()
        self.assertTrue(clc.wait_for_idle())
        clc._on_locate("spacing")
        self.assertTrue(clc.wait_for_idle())
        clc._on_locate("width")
        self.assertTrue(clc.wait_for_idle())
        self.assertEqual(rec["locate"], [("spacing", "1S43579A0", "edit"), ("width", "1S43579A0", "edit")])
        clc.close()
        self.assertTrue(closed.wait(timeout=2.0) and rec["close"] == [("1S43579A0", "edit")])

    def test_shared_widgets_dock_modeless_and_polish(self):
        self.assertTrue(bool(resolve_log_dir()))
        for name in ("pin", "swap", "collapse_left", "collapse_right", "close", "refresh", "check", "error"):
            self.assertFalse(render_vector_pixmap(name, 16).isNull(), name)
        arrows = ensure_qss_arrow_icons()
        self.assertTrue("down" in arrows and "up_sm" in arrows)

        err = build_error_dialog(None, "导出失败", "测试错误内容")
        try:
            self.assertEqual([b.text() for b in err.buttons()], ["复制报错", "打开日志目录", "关闭"])
            err.show()
            err.btn_copy.click()
            self.assertTrue(err.isVisible() and "已复制" in err.btn_copy.text())
            self.assertEqual(self._app.clipboard().text(), "导出失败\n测试错误内容")
        finally:
            err.close()

        sw = AnimatedSwitch(checked=False)
        sw.set_checked(True, animate=False)
        self.assertTrue(sw.is_checked())
        sw.grab()
        sw.close()

        seg, recv = SegmentedControl((("A", "a"), ("B", "b"), ("C", "c"))), []
        seg.changed.connect(recv.append)
        seg.setCurrentData("c")
        self.assertEqual((seg.currentIndex(), seg.currentData(), recv), (2, "c", ["c"]))
        seg.setEnabled(False)
        self.assertFalse(seg.isEnabled())
        seg.close()

        row = ToggleOptionRow("测试开关", checked=False)
        row.set_enabled(False)
        self.assertEqual(row.cursor().shape(), Qt.ArrowCursor)
        row.close()

        dc = OutputDirCard("D:/job/test/")
        dc.set_enabled(False)
        self.assertFalse(dc.btn_reset.isEnabled())
        dc.close()

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"APPDATA": tmp}):
            payload = {"dock_side": "left", "group_collapsed": {"资料输出": True}}
            _save_dock_prefs(payload)
            self.assertEqual(_load_dock_prefs(), payload)
        for path in (ROOT / "src/xytd_cam/ui").glob("*_window.py"):
            self.assertNotIn("QMessageBox.critical", path.read_text(encoding="utf-8"), path.name)

        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True)).widget
        self.assertFalse(hasattr(dock, "recent_card") or any("最近常用" in l.text() for l in dock.findChildren(QLabel)))
        self.assertEqual(list(dock._group_sections), ["原稿处理", "单只处理", "钻孔处理", "SET处理", "PNL处理", "资料输出"])
        self.assertEqual(dock._group_sections["原稿处理"]["buttons"], [])
        self.assertEqual([b[0].name for b in dock._group_sections["钻孔处理"]["buttons"]], ["槽孔尾数+1", "删除重孔"])
        dock.search_input.setText("tgz")
        dock._filter_groups()
        self.assertTrue(dock._group_sections["原稿处理"]["card"].isHidden() and not dock._group_sections["资料输出"]["card"].isHidden())
        dock.search_input.setText("")
        dock._filter_groups()

        first_card, exp_w = next(iter(dock._group_sections.values()))["card"], dock.width()
        dock._toggle_group("单只处理")
        self.assertIs(next(iter(dock._group_sections.values()))["card"], first_card)
        dock._set_collapsed(True)
        self.assertEqual(dock.width(), 44)
        dock._set_collapsed(False)
        self.assertEqual(dock.width(), exp_w)

        inst = self._track(InstallerWindow(_PreviewInstallerService())).dialog
        inst.progress_bar.setValue(75)
        self.assertEqual((inst.progress_bar.isTextVisible(), inst.progress_pct_label.text()), (False, "75%"))

        dock._on_click_tool(dock._tools_by_id["makedwg"])
        dock._on_click_tool(dock._tools_by_id["output_gerber"])
        self.assertTrue(dock.wait_for_launches())
        dwg_win = dock._open_windows["makedwg"]
        self.assertFalse(dwg_win.dialog.isModal())
        dock._on_click_tool(dock._tools_by_id["makedwg"])
        self.assertIs(dock._open_windows["makedwg"], dwg_win)
        dwg_win.dialog._on_refresh()
        self.assertTrue(dwg_win.dialog.wait_for_idle())
        dwg_win.dialog.close()
        self.assertNotIn("makedwg", dock._open_windows)
        mgr = get_theme_manager()
        orig = mgr.current_theme
        try:
            mgr.apply_theme("dark" if orig == "light" else "light", persist=False)
            mgr.apply_theme(orig, persist=False)
        finally:
            mgr.current_theme != orig and mgr.apply_theme(orig, persist=False)

        class _ReadyFengbianDockService(_PreviewDockService):
            def create_tool_service(self, tid: str):
                return _PreviewFengbianService("2l", simulate_missing=False) if tid == "fengbian_2l" else super().create_tool_service(tid)

        dock2 = self._track(DockWindow(_ReadyFengbianDockService(), preview_mode=True)).widget
        dock2._on_click_tool(dock2._tools_by_id["fengbian_2l"])
        self.assertTrue(dock2.wait_for_launches() and "fengbian_2l" not in dock2._open_windows and "预览执行成功" in dock2.feedback_label.text())

    def test_bugfix_regressions_layer_card_and_busy_locks(self):
        # 回归 1：LayerSelectCard 无 search 时 populate / filter_rows 不崩溃
        host = QWidget()
        card = LayerSelectCard(host, "钻孔层", empty="无匹配层")
        rows = card.populate(["gtl", "gbl"], lambda n: LayerSelectRow(card.layers, n, False, lambda _x: None, "tRow"))
        self.assertEqual(set(rows), {"gtl", "gbl"})
        self.assertTrue(card.empty is not None and card.empty.isHidden())
        card.filter_rows("not_found")
        self.assertFalse(card.empty.isHidden())
        host.close()

        # 回归 3：忙态锁定 btn_common_scale、layer_list 与选层快捷按钮，空闲后恢复
        gbr = self._track(OutputGerberWindow(_PreviewOutputGerberService())).dialog
        gbr.search_input.setText("not_exist_layer_xyz")
        self.assertFalse(gbr.empty_label.isHidden())
        gbr.show_result_banner("导出成功", "D:/job/")
        gbr.x_scale_spin.setValue(1.0005)
        self.assertTrue(gbr.result_card.isHidden())
        gbr._set_busy(True, "忙态检查")
        self.assertFalse(gbr.btn_common_scale.isEnabled())
        self.assertFalse(gbr.layer_list.isEnabled())
        self.assertTrue(all(not b.isEnabled() for b in gbr._filter_btns))
        gbr._set_busy(False, "")
        self.assertTrue(gbr.btn_common_scale.isEnabled() and gbr.layer_list.isEnabled())

        for cls, svc in (
            (LineCheckWindow, _PreviewLineCheckService),
            (DeleteDupHoleWindow, _PreviewDeleteDupHoleService),
            (SlotAddOneWindow, _PreviewSlotAddOneService),
        ):
            dlg = self._track(cls(svc())).dialog
            dlg.wait_for_idle()
            dlg._set_busy(True, "忙态检查")
            self.assertFalse(dlg.layer_list.isEnabled(), cls.__name__)
            self.assertTrue(all(not b.isEnabled() for b in dlg._filter_btns), cls.__name__)
            dlg._set_busy(False, "")
            self.assertTrue(dlg.layer_list.isEnabled(), cls.__name__)


if __name__ == "__main__":
    unittest.main()
