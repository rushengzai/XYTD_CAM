"""Smoke window layout."""

from __future__ import annotations

from xytd_cam.ui.add_mark_smt_window import AddMarkSmtWindow
from xytd_cam.ui.align_frame_window import AlignFrameWindow
from xytd_cam.ui.base_dialog import AnimatedSwitch, SegmentedControl
from xytd_cam.ui.contracts import CharEditContext, CharEditRequest, CharEditResult, LayerMeta
from xytd_cam.ui.dock_window import DockWindow, StepNamingDialog
from xytd_cam.ui.endhole_window import EndholeWindow
from xytd_cam.ui.fengbian_window import FengbianWindow
from PyQt5.QtWidgets import QMessageBox
from xytd_cam.ui.contracts import COPPER_TOOLS
from xytd_cam.ui.char_edit_window import CharEditWindow
from xytd_cam.ui.line_check_window import LineCheckWindow
from xytd_cam.ui.gold_area_window import GoldAreaWindow
from xytd_cam.ui.slot_add_one_window import SlotAddOneWindow
from xytd_cam.ui.installer_window import InstallerWindow
from xytd_cam.ui.makedwg_window import MakeDwgWindow
from xytd_cam.ui.output_drl_window import OutputDrlWindow
from xytd_cam.ui.output_dxf_window import OutputDxfWindow
from xytd_cam.ui.output_gerber_window import OutputGerberWindow
from xytd_cam.ui.output_tgz_window import OutputTgzWindow
from xytd_cam.ui.preview import (
    _PreviewAddMarkSmtService, _PreviewAlignFrameService, _PreviewDockService, _PreviewEndholeService,
    _PreviewFengbianService, _PreviewGoldAreaService, _PreviewInstallerService, _PreviewLineCheckService,
    _PreviewMockService, _PreviewOutputDrlService, _PreviewOutputDxfService, _PreviewOutputGerberService,
    _PreviewOutputTgzService, _PreviewRecorderService, _PreviewSlotAddOneService,
    _PreviewStretchEdgeService,
)
from xytd_cam.ui.recorder_window import RecorderWindow
from xytd_cam.ui.stretch_edge_window import StretchEdgeWindow
from xytd_cam.ui.tokens import build_app_stylesheet, module_version


class _SmokeWindowLayout:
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
