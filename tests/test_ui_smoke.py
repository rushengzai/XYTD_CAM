"""前端 PyQt5 无头回归冒烟测试（纳入 unittest discover，防止 UI 回归零覆盖）。"""

from __future__ import annotations

import json
import logging
import os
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
from xytd_cam.ui.tools.add_mark_smt_window import AddMarkSmtWindow
from xytd_cam.ui.tools.align_frame_window import (
    AlignFrameWindow,
    format_spec_preview,
)
from xytd_cam.ui.widgets.base_dialog import (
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
from xytd_cam.ui.widgets.export_widgets import OutputDirCard
from xytd_cam.contracts import (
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
    NetlistCompareReport,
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
from xytd_cam.ui.dock.dock_window import (
    DockWindow,
    StepNamingDialog,
    _load_dock_prefs,
    _save_dock_prefs,
)
from xytd_cam.ui.tools.endhole_window import EndholeWindow
from xytd_cam.ui.tools.fengbian_window import FengbianWindow
from PyQt5.QtWidgets import QLabel, QMessageBox

from xytd_cam.contracts import COPPER_TOOLS
from xytd_cam.ui.tools.char_edit_window import CharEditWindow
from xytd_cam.ui.tools.copper_script_window import CopperScriptWindow
from xytd_cam.ui.tools.delete_dup_hole_window import DeleteDupHoleWindow
from xytd_cam.ui.tools.line_check_window import LineCheckWindow
from xytd_cam.ui.tools.netlist_compare_window import NetlistCompareWindow
from xytd_cam.ui.tools.gold_area_window import GoldAreaWindow
from xytd_cam.ui.tools.slot_add_one_window import SlotAddOneWindow
from xytd_cam.ui.apps.installer_window import InstallerWindow
from xytd_cam.ui.tools.makedwg_smt_window import MakeDwgSmtWindow
from xytd_cam.ui.tools.makedwg_window import MakeDwgFrameDialog, MakeDwgLayoutPreviewDialog, MakeDwgWindow
from xytd_cam.ui.tools.output_drl_window import OutputDrlWindow
from xytd_cam.ui.tools.output_dxf_window import OutputDxfWindow
from xytd_cam.ui.tools.output_gerber_window import (
    COMMON_SCALE_X,
    COMMON_SCALE_Y,
    OutputGerberWindow,
)
from xytd_cam.ui.tools.output_tgz_window import OutputTgzWindow
from xytd_cam.ui.previews.preview import (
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
    _PreviewOutputDrlService,
    _PreviewOutputDxfService,
    _PreviewOutputGerberService,
    _PreviewOutputTgzService,
    _PreviewRecorderService,
    _PreviewSlotAddOneService,
    _PreviewStretchEdgeService,
)
from xytd_cam.ui.apps.recorder_window import RecorderWindow
from xytd_cam.ui.tools.stretch_edge_window import StretchEdgeWindow
from xytd_cam.ui.theme.tokens import (
    APP_VERSION,
    MODULE_VERSIONS,
    RECORDER_VERSION,
    _build_app_stylesheet_cached,
    build_app_stylesheet,
    get_active_theme,
    module_version,
    set_active_theme,
)
from xytd_cam.ui.widgets.window_utils import (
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
from tests.temp_paths import temp_dir

if __package__:
    from .smoke_exports import _SmokeExports
else:
    from smoke_exports import _SmokeExports
if __package__:
    from .smoke_endhole import _SmokeEndhole
else:
    from smoke_endhole import _SmokeEndhole
if __package__:
    from .smoke_drawing import _SmokeDrawing
else:
    from smoke_drawing import _SmokeDrawing
if __package__:
    from .smoke_drawing_preview import _SmokeDrawingPreview
else:
    from smoke_drawing_preview import _SmokeDrawingPreview
if __package__:
    from .smoke_cam_tools import _SmokeCamTools
else:
    from smoke_cam_tools import _SmokeCamTools
if __package__:
    from .smoke_drill import _SmokeDrill
else:
    from smoke_drill import _SmokeDrill
if __package__:
    from .smoke_dock import _SmokeDock
else:
    from smoke_dock import _SmokeDock
if __package__:
    from .smoke_line_check import _SmokeLineCheck
else:
    from smoke_line_check import _SmokeLineCheck
if __package__:
    from .smoke_preferences import _SmokePreferences
else:
    from smoke_preferences import _SmokePreferences
if __package__:
    from .smoke_char_edit import _SmokeCharEdit
    from .smoke_window_layout import _SmokeWindowLayout
else:
    from smoke_char_edit import _SmokeCharEdit
    from smoke_window_layout import _SmokeWindowLayout


ROOT = Path(__file__).resolve().parents[1]


class UiSmokeTests(
    _SmokeExports, _SmokeEndhole, _SmokeDrawing, _SmokeDrawingPreview, _SmokeCamTools, _SmokeDrill,
    _SmokeDock, _SmokeLineCheck, _SmokePreferences, _SmokeWindowLayout, _SmokeCharEdit, unittest.TestCase,
):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._windows = []
        self._export_state_dir = temp_dir()
        self._export_state_patch = mock.patch.dict(
            os.environ,
            {
                "XYTD_EXPORT_STATE_PATH": str(Path(self._export_state_dir.name) / "export_dir_state.json"),
                "XYTD_THEME_PREFS_PATH": str(Path(self._export_state_dir.name) / "dock_prefs.json"),
            },
        )
        self._export_state_patch.start()

    def tearDown(self) -> None:
        from PyQt5.QtCore import QEvent

        for win in reversed(self._windows):
            widget = getattr(win, "dialog", None) or getattr(win, "widget", None)
            if widget is not None:
                if hasattr(widget, "wait_for_idle"):
                    widget.wait_for_idle()
                if hasattr(widget, "_poll_timer"):
                    widget._poll_timer.stop()
                widget.close()
                # close 仅隐藏窗体，后续切换主题仍会刷新累积的控件树。
                widget.deleteLater()
                self._app.sendPostedEvents(widget, QEvent.DeferredDelete)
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

    def test_fengbian_mode_launch_and_preview(self):
        from xytd_cam.ui.dock.dock_window import direct_launch_action
        from xytd_cam.ui.dock.tool_skeleton_dialog import _DIRECT_EXEC_TOOLS

        service = _PreviewDockService()
        for mode in ("pnl", "set", "mesh_pnl", "vent_pnl", "complex"):
            tool_id = f"fengbian_{mode}"
            direct = mode in ("pnl", "set", "mesh_pnl")
            with self.subTest(tool_id=tool_id):
                preview = service.create_tool_service(tool_id)
                ctx = preview.load_context()
                self.assertEqual(ctx.mode, mode)
                self.assertEqual(ctx.title, next(t.name for t in TOOLS if t.tool_id == tool_id))
                self.assertEqual(ctx.missing_layers, ("l2",))
                self.assertIsNone(direct_launch_action(tool_id, ctx))
                self.assertEqual(tool_id in _DIRECT_EXEC_TOOLS, direct)
                ready, result = _PreviewFengbianService(mode).run_if_ready()
                self.assertEqual(result is not None, direct)
                self.assertEqual(direct_launch_action(tool_id, ready) is not None, direct)
                window = self._track(FengbianWindow(preview))
                self.assertIn(module_version(tool_id), window.dialog.windowTitle())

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
            ("netlist_compare", self._track(NetlistCompareWindow(
                _PreviewDockService().create_tool_service("netlist_compare")))),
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
        from xytd_cam.contracts import RecorderExportResult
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
        with mock.patch("xytd_cam.ui.apps.recorder_window.show_confirm_dialog", return_value=False):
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

    def test_result_banner_has_no_accent_bar_and_keeps_secondary_button(self):
        from PyQt5.QtGui import QColor
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import COLORS, THEME_DARK, THEME_LIGHT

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

        # 3. Dock 收起为 52px 圆形悬浮球，再展开恢复原尺寸，且折叠分组不销毁重建卡片对象
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        origin = dock.widget._tool_buttons["prepare_origin"]
        dock.widget._select_stage("单片处理")
        dock.widget._select_stage("原稿处理")
        self.assertIs(dock.widget._tool_buttons["prepare_origin"], origin)
        expanded_w, expanded_h = dock.widget.width(), dock.widget.height()
        dock.widget._set_collapsed(True)
        self.assertFalse(dock.widget.isVisible())
        self.assertTrue(dock.widget.floating_ball.isVisible())
        self.assertEqual((dock.widget.floating_ball.width(), dock.widget.floating_ball.height()), (52, 52))
        dock.widget._set_collapsed(False)
        self.assertFalse(dock.widget.floating_ball.isVisible())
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

if __name__ == "__main__":
    unittest.main()
