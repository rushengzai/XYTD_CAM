"""Smoke window layout."""

from __future__ import annotations

from xytd_cam.ui.tools.add_mark_smt_window import AddMarkSmtWindow
from xytd_cam.ui.tools.align_frame_window import AlignFrameWindow
from xytd_cam.ui.widgets.base_dialog import AnimatedSwitch, SegmentedControl
from xytd_cam.ui.dock.dock_window import DockWindow, StepNamingDialog
from xytd_cam.ui.tools.endhole_window import EndholeWindow
from xytd_cam.ui.tools.fengbian_window import FengbianWindow
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from xytd_cam.contracts import COPPER_TOOLS
from xytd_cam.ui.tools.line_check_window import LineCheckWindow
from xytd_cam.ui.tools.gold_area_window import GoldAreaWindow
from xytd_cam.ui.tools.slot_add_one_window import SlotAddOneWindow
from xytd_cam.ui.apps.installer_window import InstallerWindow
from xytd_cam.ui.tools.makedwg_window import MakeDwgWindow
from xytd_cam.ui.tools.output_drl_window import OutputDrlWindow
from xytd_cam.ui.tools.output_dxf_window import OutputDxfWindow
from xytd_cam.ui.tools.output_gerber_window import OutputGerberWindow
from xytd_cam.ui.tools.output_tgz_window import OutputTgzWindow
from xytd_cam.ui.previews.preview import (
    _PreviewAddMarkSmtService, _PreviewAlignFrameService, _PreviewDockService, _PreviewEndholeService,
    _PreviewFengbianService, _PreviewGoldAreaService, _PreviewInstallerService, _PreviewLineCheckService,
    _PreviewMockService, _PreviewOutputDrlService, _PreviewOutputDxfService, _PreviewOutputGerberService,
    _PreviewOutputTgzService, _PreviewRecorderService, _PreviewSlotAddOneService,
    _PreviewStretchEdgeService,
)
from xytd_cam.ui.apps.recorder_window import RecorderWindow
from xytd_cam.ui.tools.stretch_edge_window import StretchEdgeWindow
from xytd_cam.ui.theme.tokens import build_app_stylesheet


class _SmokeWindowLayout:
    def test_batch1_redesigned_windows_blueprints_controls_and_dark_theme(self):
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import DARK_COLORS, THEME_DARK, THEME_LIGHT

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
            self.assertIsNone(lc.annular_card.property("card"))
            self.assertTrue(lc._detail_box.isHidden())
            lc._toggle_detail()
            self.assertFalse(lc._detail_box.isHidden())
            mgr.apply_theme(THEME_DARK, persist=False)
            for label in (lc.spacing_value, lc.width_value, lc.annular_value):
                label.ensurePolished()
                self.assertEqual(label.palette().windowText().color(), QColor(DARK_COLORS.brand_fg))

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
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import DARK_COLORS, THEME_DARK, THEME_LIGHT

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
            gold.area_value_label.ensurePolished()
            self.assertEqual(gold.area_value_label.palette().windowText().color(), QColor(DARK_COLORS.brand_fg))
            self.assertFalse(endhole.diagram_canvas.grab().isNull())
        finally:
            mgr.apply_theme(THEME_LIGHT, persist=False)

    def test_ui_ux_tactile_industrial_upgrade(self) -> None:
        """验证去边框套娃、移除业务弹窗与采集器置顶按钮（保留侧栏图钉）、保留原有色板与微动效组件。"""
        from xytd_cam.ui.widgets.base_dialog import LayerSelectRow, StatusBanner
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import (
            DARK_COLORS,
            LIGHT_COLORS,
            THEME_DARK,
            THEME_LIGHT,
        )
        from xytd_cam.ui.widgets.window_utils import apply_win10_window_chrome, shake_widget

        # 1. 方案 B 精密仪控默认双主题核心配色完整保留，QSS 采用 1px 精密结构边与利落按钮边框
        self.assertEqual(LIGHT_COLORS.bg_canvas, "#F2F5F0")
        self.assertEqual(LIGHT_COLORS.brand_primary, "#1F6E43")
        self.assertEqual(DARK_COLORS.bg_canvas, "#0E1411")
        self.assertEqual(DARK_COLORS.brand_primary, "#258550")
        qss_light = build_app_stylesheet(1.0, theme=THEME_LIGHT)
        self.assertIn(
            f"QFrame[card=\"true\"] {{\n        background-color: #FFFFFF;\n        border: 1px solid {LIGHT_COLORS.card_border};",
            qss_light,
        )
        self.assertIn("QListWidget {\n        background-color: transparent;\n        border: none;", qss_light)
        self.assertIn(f"border: 1px solid {LIGHT_COLORS.brand_primary};", qss_light)

        # 2. 业务弹窗、录屏器与工作台均不再放置图钉按钮，工作台提供悬浮球收起按钮并默认置顶
        dxf = self._track(OutputDxfWindow(_PreviewOutputDxfService()))
        rec = self._track(RecorderWindow(_PreviewRecorderService()))
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertFalse(hasattr(dxf, "btn_pin"))
        self.assertFalse(hasattr(rec, "btn_pin"))
        self.assertFalse(hasattr(dock.widget, "btn_pin"))
        self.assertFalse(hasattr(dock.widget, "btn_side"))
        self.assertFalse(hasattr(dock.widget, "btn_collapse"))
        self.assertTrue(hasattr(dock.widget, "btn_ball"))
        self.assertTrue(bool(dock.widget.windowFlags() & Qt.WindowStaysOnTopHint))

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

    def _run_at_minimum_size(self, win):
        from PyQt5.QtWidgets import QApplication

        win.show()
        self.assertTrue(win.wait_for_idle())
        win.resize(win.minimumSize())
        QApplication.processEvents()
        self.assertTrue(win.btn_ok.isEnabled())
        win.btn_ok.click()
        self.assertTrue(win.wait_for_idle())
        QApplication.processEvents()
        win.resize(win.minimumSize())
        QApplication.processEvents()

    def _assert_full_height(self, *controls):
        for control in controls:
            self.assertTrue(control.isVisible())
            self.assertGreaterEqual(control.height(), control.minimumSizeHint().height(), repr(control))
            self.assertGreaterEqual(control.height(), control.heightForWidth(control.width()), repr(control))

    def test_export_feedback_keeps_controls_readable(self):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QApplication

        for window, service in ((OutputGerberWindow, _PreviewOutputGerberService),
                                (OutputDxfWindow, _PreviewOutputDxfService)):
            with self.subTest(window=window.__name__):
                win = self._track(window(service()))
                win._select_board_layers()
                win.dir_card.path_input.setText("D:/CAM/" + "production/job/" * 8)
                with patch.object(win.dir_card, "remember_current_dir"):
                    self._run_at_minimum_size(win)
                self._assert_full_height(win.prefix_input, win.x_scale_spin, win.y_scale_spin,
                                         win.result_text, win.btn_open_result)
                if window is OutputGerberWindow:
                    self._assert_full_height(win.suffix_input, win.btn_pin_scale)
                else:
                    self._assert_full_height(win.mode_combo)
                self.assertEqual(win.status_label.text(), "")
                expanded = win.minimumHeight()
                win.prefix_input.setText("test-")
                QApplication.processEvents()
                self.assertTrue(win.result_card.isHidden())
                self.assertLess(win.minimumHeight(), expanded)

    def test_mark_and_endhole_feedback_preserves_layout(self):
        from PyQt5.QtWidgets import QApplication, QLabel

        mark = self._track(AddMarkSmtWindow(_PreviewAddMarkSmtService("set")))
        self._run_at_minimum_size(mark)
        self._assert_full_height(mark.status_banner, mark.labels_toggle, mark.edge_x_spin, mark.edge_y_spin)
        for name in ("f01", "跳过"):
            self._assert_full_height(next(label for label in mark.findChildren(QLabel) if label.text() == name))
        self.assertFalse(mark.status_label.isVisible())
        mark.edge_x_spin.stepUp()
        QApplication.processEvents()
        self.assertTrue(mark.status_label.isVisible())
        self.assertTrue(mark.status_banner.isHidden())

        tail = self._track(EndholeWindow(_PreviewEndholeService()))
        tail._on_select_layer("f01")
        self._run_at_minimum_size(tail)
        self._assert_full_height(tail.feedback_banner, tail.span_label, tail.dir_combo)
        self.assertEqual(tail.status_label.text(), "")
        canvas = tail.diagram_canvas
        self.assertEqual(canvas.visibleRegion().boundingRect().height(), canvas.height())

    def test_line_result_cards_keep_values_and_location_buttons_visible(self):
        for step in ("orig", "edit"):
            with self.subTest(step=step):
                win = self._track(LineCheckWindow(_PreviewLineCheckService(step)))
                win.spacing_limit_input.setText("0.040")
                self._run_at_minimum_size(win)
                self.assertFalse(hasattr(win, "alert_banner"))
                self._assert_full_height(
                    win.spacing_limit_input, win._limit_col_header,
                    win.width_value, win.spacing_value, win.annular_value,
                    win.width_place, win.spacing_place, win.annular_place,
                    win.btn_view_width, win.btn_view_spacing, win.btn_view_annular,
                )
                self.assertGreaterEqual(win._results_scroll.height(), win._results_scroll.minimumSizeHint().height())

    def test_copper_partial_continuous_selection_bar_flow_and_validation(self):
        from unittest.mock import Mock
        from xytd_cam.modules.copper.common import MODE_PARTIAL
        from xytd_cam.contracts import CopperContext, CopperResult, LayerMeta
        from xytd_cam.ui.tools.copper_script_window import CopperScriptWindow

        service = Mock()
        ctx = CopperContext(
            job="job",
            step="edit",
            steps=("edit",),
            layers=(LayerMeta("gtl", "board", "signal", "top"), LayerMeta("gbl", "board", "signal", "bottom")),
            work_layer="gtl",
            copper_layers=("gtl", "gbl"),
        )
        service.run.return_value = CopperResult(True, "edit", ("gtl",), "完成", work_layer="gtl")
        win = self._track(CopperScriptWindow(service, ctx, tool_id="copper_to_mesh"))
        self.assertIsNone(win.count_label)
        self.assertIsNone(win.mode_control)
        self.assertEqual(win._current_mode(), MODE_PARTIAL)
        self.assertIsNotNone(win.partial_select_button)
        self.assertNotEqual(win.partial_select_button.property("variant"), "primary")
        self.assertIn("Genesis", win.partial_hint_label.text())
        self.assertNotIn("GenFlex", win.partial_hint_label.text())
        # 去掉板层列表后直接点确定执行，传空 layers/work_layer 由后端实时取激活工作层
        win._on_run()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(service.run.call_args[0][0].mode, MODE_PARTIAL)
        self.assertEqual(service.run.call_args[0][0].layers, ())
        self.assertEqual(service.run.call_args[0][0].work_layer, "")
        # 连续框选同样不依赖侧栏勾选
        win._on_partial_select()
        bar = win._selection_bar
        self.assertIsNotNone(bar)
        self.assertTrue(win.isHidden())
        bar.execute_button.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._done_count, 1)
        self.assertIn("已转换 1 组", bar.status_label.text())
        self.assertEqual(service.run.call_args[0][0].layers, ())
        self.assertEqual(service.run.call_args[0][0].work_layer, "")
        bar.cancel_button.click()
        self.assertIsNone(win._selection_bar)
        self.assertFalse(win.isHidden())
        self.assertIn("共转换 1 组", win.status_label.text())

    def test_windows_keep_size_and_result_banner_after_success_and_refresh(self):
        from unittest.mock import patch
        from PyQt5.QtWidgets import QApplication
        from xytd_cam.contracts import InstallResult, OutputTgzContext, OutputTgzResult

        class _TgzSvc:
            def load_context(self):
                return OutputTgzContext("2S43710A0", "orig", "D:/CAM/2S43710A0", "2s43710a0.tgz")

            def run(self, req):
                return OutputTgzResult(
                    ok=True, message="TGZ 导出完成", output_dir=req.output_dir,
                    output_file="D:/CAM/2S43710A0/2s43710a0.tgz", file_size_bytes=462827,
                )

        with patch("xytd_cam.ui.widgets.export_widgets.OutputDirCard.remember_current_dir"):
            # 1. 导出 TGZ：执行成功与二次导出不缩宽、不覆盖用户拉大尺寸、结果横幅不丢失
            tgz = self._track(OutputTgzWindow(_TgzSvc()))
            tgz.dir_card.path_input.setText("D:/CAM/2S43710A0")
            tgz.show(); QApplication.processEvents()
            init_w, init_h = tgz.width(), tgz.height()
            tgz.btn_ok.click(); self.assertTrue(tgz.wait_for_idle()); QApplication.processEvents()
            self.assertEqual(tgz.width(), init_w)
            self.assertGreaterEqual(tgz.height(), init_h)
            self.assertTrue(tgz.result_card.isVisible())
            tgz.resize(init_w + 80, tgz.height() + 60); QApplication.processEvents()
            big_size = (tgz.width(), tgz.height())
            tgz.btn_ok.click(); self.assertTrue(tgz.wait_for_idle()); QApplication.processEvents()
            self.assertEqual((tgz.width(), tgz.height()), big_size)
            self.assertTrue(tgz.result_card.isVisible())

            # 2. 导出 DRL / DXF / GBR 二次导出结果横幅仍可见
            for factory, prep in (
                (lambda: OutputDrlWindow(_PreviewOutputDrlService()), lambda w: w._toggle_select(w._layers[0].name)),
                (lambda: OutputDxfWindow(_PreviewOutputDxfService()), lambda w: w._select_board_layers()),
                (lambda: OutputGerberWindow(_PreviewOutputGerberService()), lambda w: w._select_board_layers()),
            ):
                win = self._track(factory()); win.show(); prep(win)
                win.dir_card.path_input.setText("D:/CAM/OUT")
                for _ in range(2):
                    win.btn_ok.click(); self.assertTrue(win.wait_for_idle()); QApplication.processEvents()
                    self.assertTrue(win.result_card.isVisible(), type(win).__name__)

        # 3. 安装器与采集器：用户拉大或拉窄至最小宽时，完成后不缩高不弹宽且结果条可见
        inst = self._track(InstallerWindow(_PreviewInstallerService()))
        inst.show(); QApplication.processEvents()
        inst.resize(inst.minimumWidth(), inst.height() + 60); QApplication.processEvents()
        inst_size = (inst.width(), inst.height())
        inst._on_finished(InstallResult(ok=True, message="完成", install_dir="D:/XYTD", genesis_dir="C:/genesis"), uninstall=False)
        QApplication.processEvents()
        self.assertEqual(inst.width(), inst_size[0])
        self.assertGreaterEqual(inst.height(), inst_size[1])
        self.assertTrue(inst.result_card.isVisible())

        rec = self._track(RecorderWindow(_PreviewRecorderService()))
        rec.show(); QApplication.processEvents()
        rec.resize(rec.minimumWidth(), rec.height() + 80); QApplication.processEvents()
        rec_size = (rec.width(), rec.height())
        for _ in range(2):
            rec._start_recording(); rec._stop_and_export(); QApplication.processEvents()
            self.assertEqual(rec.width(), rec_size[0])
            self.assertGreaterEqual(rec.height(), rec_size[1])
            self.assertTrue(rec.result_card.isVisible())

        # 4. 对齐模板框与封边：刷新与切换选项不塌陷也不把用户拉大的窗体缩回
        af = self._track(AlignFrameWindow(_PreviewAlignFrameService("aligned")))
        af.show(); QApplication.processEvents()
        af_init_h = af.height()
        af._reload_context(None); self.assertTrue(af.wait_for_idle()); QApplication.processEvents()
        self.assertGreaterEqual(af.height(), af_init_h)
        af.resize(af.width() + 60, af.height() + 60); QApplication.processEvents()
        af_big = (af.width(), af.height())
        af.spec_toggle.set_checked(False); af._on_option_changed(); QApplication.processEvents()
        self.assertEqual((af.width(), af.height()), af_big)

        fb = self._track(FengbianWindow(_PreviewFengbianService("2l")))
        fb.show(); QApplication.processEvents()
        fb.resize(fb.width() + 60, fb.height() + 60); QApplication.processEvents()
        fb_big = (fb.width(), fb.height())
        fb._on_refresh(); self.assertTrue(fb.wait_for_idle()); QApplication.processEvents()
        self.assertEqual((fb.width(), fb.height()), fb_big)
