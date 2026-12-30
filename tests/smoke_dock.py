"""Smoke dock."""

from __future__ import annotations

import os
from unittest.mock import Mock, call, patch
from xytd_cam.core.rpc_bridge import create_rpc_service
from xytd_cam.modules.dock import TOOLS
from xytd_cam.modules.fengbian import FengbianService
from xytd_cam.contracts import FengbianContext, FengbianLayerStatus, FengbianResult, LayerMeta
from xytd_cam.ui.dock.dock_window import DockWindow, _load_dock_prefs, _save_dock_prefs
from xytd_cam.ui.tools.fengbian_window import FengbianWindow
from PyQt5.QtWidgets import QLabel
from xytd_cam.ui.previews.preview import _PreviewDockService, _PreviewFengbianService

from pathlib import Path
from tests.fakes import local_rpc_bridge
from tests.temp_paths import temp_dir

ROOT = Path(__file__).resolve().parents[1]


class _SmokeDock:
    def test_preview_main_dispatches_shared_windows_and_scenarios(self):
        from xytd_cam.ui.widgets.base_dialog import BaseToolDialog
        from xytd_cam.ui.previews.preview import main

        with patch.object(BaseToolDialog, "show_modal", lambda window: self._track(window)):
            self.assertEqual(main("prepare_origin").action, "prepare_origin")
            self.assertTrue(main("analyze_width_spacing")._origin)
            self.assertFalse(main("line_check")._origin)
            self.assertEqual(main("stretch_edge", "--empty")._context.selected_box_count, 0)
            self.assertEqual(main("align_frame", "--shrink")._service._mode, "shrink")
            mark = main("add_mark_smt", "--non-set", "--top-bottom")
            self.assertEqual(mark._service._mode, "non-set")
            self.assertEqual(mark._initial_edge_side, "top_bottom")
            edge = main("fengbian", "--set", "--missing")
            self.assertEqual(edge._context.mode, "set")
            self.assertTrue(edge._context.missing_layers)

    def test_dock_prefs_no_recent_card_and_no_raw_critical_dialogs(self):

        with temp_dir() as tmp:
            with patch.dict(os.environ, {"APPDATA": tmp}):
                payload = {"dock_side": "left", "group_collapsed": {"资料输出": True}}
                _save_dock_prefs(payload)
                self.assertEqual(_load_dock_prefs(), payload)

        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertFalse(hasattr(dock.widget, "recent_card"))
        self.assertFalse(any("最近常用" in lbl.text() for lbl in dock.widget.findChildren(QLabel)))

        # 全仓 UI 窗体不允许残留裸 QMessageBox.critical（必须走 BaseToolDialog.show_error）
        ui_dir = ROOT / "src" / "xytd_cam" / "ui"
        for path in ui_dir.rglob("*_window.py"):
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
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        widget = dock.widget
        self.assertEqual(list(widget._group_sections),
                         ["原稿处理", "单片处理", "钻孔处理", "SET 处理", "PNL 处理", "资料导出"])

        origin = widget._group_sections["原稿处理"]
        self.assertEqual(origin["count_lbl"].text(), "9")
        self.assertEqual(origin["buttons"][0][0].name, "一键整理")
        self.assertEqual(origin["buttons"][-1][0].name, "创建单片")
        self.assertFalse(origin["card"].isHidden())

        # 孔径、孔距标尺定位和取整共用一个入口。
        drill = widget._group_sections["钻孔处理"]
        self.assertEqual(
            [button[0].name for button in drill["buttons"]],
            ["槽刀 +2μm", "删除重孔", "钻孔取整"],
        )
        self.assertEqual(drill["count_lbl"].text(), "3")
        for term in ("最大孔", "孔径", "检测最大孔和最小孔", "最小孔",
                     "钻孔距离", "最小钻孔距离", "最小孔距", "钻孔距离分析检查"):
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

    def test_dock_reopens_paused_origin_with_a_new_service_and_live_geometry(self):
        from tests.origin_geometry_fake import Fake, rectangle
        from xytd_cam.modules.origin.geometry import OriginGeometryService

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

    def test_dock_line_check_memory_restores_and_clears_on_dock_close(self):
        service = _PreviewDockService()

        def launch(dock):
            dock._on_click_tool(dock._tools_by_id["line_check"])
            self.assertTrue(dock.wait_for_launches())
            return dock._open_windows["line_check"].dialog

        dock = self._track(DockWindow(service, preview_mode=True)).widget
        first = launch(dock)
        self.assertEqual(first.btn_ok.text(), "开始扫描")
        first._on_run()
        self.assertTrue(first.wait_for_idle())
        self.assertEqual(first.btn_ok.text(), "重新扫描")
        first._next.click()
        saved_pos = first._position.text()
        self.assertTrue(first.close())

        reopened = launch(dock)
        self.assertEqual(reopened.btn_ok.text(), "重新扫描")
        self.assertEqual(reopened.spacing_value.text(), "0.032")
        self.assertEqual(reopened._position.text(), saved_pos)
        self.assertIn("已恢复", reopened.status_label.text())
        self.assertTrue(reopened.close())
        dock.close()

        fresh = launch(self._track(DockWindow(service, preview_mode=True)).widget)
        self.assertEqual(fresh.btn_ok.text(), "开始扫描")
        self.assertEqual(fresh.spacing_value.text(), "—")

    def test_modeless_multi_window_theme_sync_and_async_lifecycle(self):
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager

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

    def test_fengbian_rpc_refresh_after_missing_layer_is_added(self):
        for mode in ("pnl", "set"):
            with self.subTest(mode=mode):
                tool_id = f"fengbian_{mode}"
                client = Mock()
                client.get_active_context.return_value = ("JobX", "pnl")
                client.list_steps.return_value = ("edit", "set", "pnl")
                client.list_layers.return_value = (LayerMeta("t", "board", "signal", "top"),)
                client.exists.return_value = True
                dispatch = Mock(side_effect=lambda _id, action, args, kwargs: getattr(
                    FengbianService(client, mode), action
                )(*args, **kwargs))
                bridge = local_rpc_bridge(self, dispatch, steps=client.list_steps.return_value)
                service = create_rpc_service(tool_id, bridge)
                context, result = service.run_if_ready()
                self.assertIsNone(result)
                self.assertEqual(context.missing_layers, ("gtl",))
                win = self._track(FengbianWindow(service, context))
                self.assertFalse(win.btn_ok.isEnabled())

                client.list_layers.return_value += (LayerMeta("gtl", "board", "signal", "top"),)
                with patch.object(win, "show_error") as error:
                    win.btn_refresh.click()
                    self.assertTrue(win.wait_for_idle())
                    error.assert_not_called()
                self.assertEqual(dispatch.call_args_list, [
                    call(tool_id, "run_if_ready", (), {}), call(tool_id, "load_context", (), {}),
                ])
                self.assertEqual(win.current_step(), mode)
                self.assertFalse(win._context.missing_layers)
                self.assertTrue(win.btn_ok.isEnabled())
                self.assertFalse(win.btn_ok.isHidden())
