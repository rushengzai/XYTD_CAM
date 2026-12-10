"""前端 PyQt5 无头回归冒烟测试（纳入 unittest discover，防止 UI 回归零覆盖）。"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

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
    build_error_dialog,
    is_bottom_layer,
    is_solder_mask_layer,
    make_layer_type_badge,
    resolve_log_dir,
)
from xytd_cam.ui.contracts import LayerMeta
from xytd_cam.ui.dock_window import DockWindow, _PreviewDockService
from xytd_cam.ui.endhole_window import EndholeWindow, _PreviewEndholeService
from xytd_cam.ui.fengbian_window import FengbianWindow, _PreviewFengbianService
from xytd_cam.ui.installer_window import InstallerWindow, _PreviewInstallerService
from xytd_cam.ui.makedwg_window import MakeDwgWindow, _PreviewMockService
from xytd_cam.ui.output_drl_window import OutputDrlWindow, _PreviewOutputDrlService
from xytd_cam.ui.output_dxf_window import OutputDxfWindow, _PreviewOutputDxfService
from xytd_cam.ui.output_gerber_window import OutputGerberWindow, _PreviewOutputGerberService
from xytd_cam.ui.output_tgz_window import OutputTgzWindow, _PreviewOutputTgzService
from xytd_cam.ui.recorder_window import RecorderWindow, _PreviewRecorderService
from xytd_cam.ui.tokens import APP_VERSION, MODULE_VERSIONS, RECORDER_VERSION, module_version
from xytd_cam.ui.window_utils import ensure_qt_app

ROOT = Path(__file__).resolve().parents[1]


class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._windows = []

    def tearDown(self) -> None:
        for win in reversed(self._windows):
            widget = getattr(win, "dialog", None) or getattr(win, "widget", None)
            if widget is not None:
                if hasattr(widget, "_poll_timer"):
                    widget._poll_timer.stop()
                widget.close()
        self._windows.clear()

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
        self.assertTrue(dxf.dialog._mirrors.get("cb"))
        self.assertTrue(dxf.dialog._mirrors.get("ym-2"))
        self.assertFalse(dxf.dialog._mirrors.get("ct"))

    def test_makedwg_step_switcher_and_grouped_layer_order(self):
        win = self._track(MakeDwgWindow(_PreviewMockService()))
        dlg = win.dialog
        self.assertIn(module_version("makedwg"), dlg.windowTitle())
        self.assertIsNotNone(dlg.step_combo)
        self.assertEqual(dlg._current_step(), "edit")
        dlg.step_combo.setCurrentText("set")
        self.assertEqual(dlg._current_step(), "set")
        self.assertIn("set-dwg", dlg._header_subtitle_label.text())

        # 验证乱序输入已被按 10 大工艺分组自动归组，且线路层在最前、辅料在最后
        ordered_names = [layer.name for layer in dlg._layers]
        self.assertEqual(
            ordered_names,
            [
                "gtl", "l2", "gbl",
                "ct", "cb",
                "gts", "gbs",
                "ly1", "ly2",
                "gto", "gbo",
                "ym-1", "ym-2",
                "drl",
                "gko",
                "steel", "tape",
            ],
        )
        self.assertEqual(
            dlg._group_headers,
            ["线路层", "阻焊（覆盖膜）", "阻焊油墨", "绿油", "丝印", "电磁膜", "钻孔", "外形 / 成型", "其他 / 辅料"],
        )

        # 搜索筛选时仅保留命中的分组标题，且勾选结果严格保序
        dlg.search_input.setText("ym-")
        self.assertEqual(dlg._group_headers, ["电磁膜"])
        dlg._toggle_layer("ym-2")
        dlg._toggle_layer("ym-1")
        dlg.search_input.setText("")
        dlg._toggle_layer("gbl")
        dlg._toggle_layer("gtl")
        self.assertEqual(dlg.get_selected_layers(), ["gtl", "gbl", "ym-1", "ym-2"])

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
        self.assertEqual(dlg._context.step, "edit")
        self.assertFalse(dlg._base_ready)
        dlg.step_combo.setCurrentText("pnl")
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
        self.assertIsNotNone(dlg._non_set_guard)
        self.assertFalse(dlg.btn_ok.isEnabled())
        dlg._non_set_guard.set_checked(True)
        dlg._update_action_state()
        self.assertTrue(dlg.btn_ok.isEnabled())
        dlg.step_combo.setCurrentText("set")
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


if __name__ == "__main__":
    unittest.main()
