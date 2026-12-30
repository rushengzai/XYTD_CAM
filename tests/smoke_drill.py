"""Smoke drill."""

from __future__ import annotations

from dataclasses import replace
from unittest import mock
from unittest.mock import patch
from xytd_cam.contracts import (
    SlotAddOneContext, SlotAddOneRequest, SlotAddOneResult, SlotLayerInfo, SlotTool,
)
from xytd_cam.ui.tools.copper_script_window import CopperScriptWindow
from xytd_cam.ui.tools.delete_dup_hole_window import DeleteDupHoleWindow
from xytd_cam.ui.tools.slot_add_one_window import SlotAddOneWindow
from xytd_cam.ui.previews.preview import (
    _PreviewCopperScriptService, _PreviewDeleteDupHoleService, _PreviewSlotAddOneService,
)
from xytd_cam.ui.theme.tokens import build_app_stylesheet, get_active_theme, module_version, set_active_theme


class _SmokeDrill:
    def test_slot_add_one_layer_selection_and_preview(self):
        win = self._track(SlotAddOneWindow(_PreviewSlotAddOneService()))
        dlg = win.dialog
        self.assertIn("槽刀 +2μm", dlg.windowTitle())
        self.assertIn(module_version("slot_add_one"), dlg.windowTitle())
        self.assertIn("shape=slot", dlg.help_badge.toolTip())
        self.assertTrue(dlg.wait_for_idle())

        # 默认只勾选含槽孔刀的层，预览跟随默认层且列头可见
        self.assertEqual(dlg._selected_layers(), ("f01",))
        self.assertEqual(dlg._preview_layer, "f01")
        self.assertEqual(dlg.count_label.property("badge"), "countActive")
        self.assertFalse(dlg._preview_header.isHidden())
        rows = {label.text() for label in dlg.preview_list.findChildren(type(dlg.preview_badge))}
        self.assertIn("→ 502 µm", rows)

        # 无槽刀层禁止勾选但点击行可预览；预览区支持「仅看槽刀」快速切换
        self.assertFalse(dlg._rows["pth"].check_box.isEnabled())
        dlg._on_toggle_layer("pth")
        self.assertEqual(dlg._selected_layers(), ("f01",))
        self.assertEqual(dlg._preview_layer, "f01")

        dlg._on_preview_layer("pth")
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg._preview_layer, "pth")
        self.assertEqual(dlg._selected_layers(), ("f01",))
        self.assertEqual(dlg.preview_list.count(), 2)

        # 勾选/取消与预览解耦：取消 f01 勾选不会把预览从 pth 切回 f01
        dlg._on_toggle_layer("f01")
        self.assertEqual(dlg._selected_layers(), ())
        self.assertEqual(dlg._preview_layer, "pth")
        self.assertEqual(dlg.count_label.text(), "已选 0 层")
        self.assertEqual(dlg.count_label.property("badge"), "count")

        # 「仅看槽刀」在无槽刀层展示空态，在槽刀层只展示槽孔刀
        dlg.btn_only_slot.setChecked(True)
        self.assertTrue(dlg.preview_list.isHidden())
        self.assertIn("没有槽孔刀", dlg.preview_empty.text())
        dlg._on_preview_layer("f01")
        self.assertFalse(dlg.preview_list.isHidden())
        self.assertEqual(dlg.preview_list.count(), 1)
        self.assertEqual(dlg.preview_badge.text(), "f01 · 改 1 把")
        dlg.btn_only_slot.setChecked(False)
        self.assertEqual(dlg.preview_list.count(), 3)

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
            self.assertTrue(dlg._confirming)
            self.assertFalse(dlg.confirm_bar.isHidden())
            service.apply.assert_not_called()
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

    def test_copper_mesh_interchange_uses_live_genesis_selection_without_layer_list(self):
        for tool_id in ("copper_to_mesh", "mesh_to_copper"):
            dlg = self._track(CopperScriptWindow(_PreviewCopperScriptService(tool_id)))
            self.assertIsNone(dlg.count_label)
            self.assertIsNone(dlg.mode_control)
            self.assertEqual(dlg._selected_layers(), ())
            request = dlg._build_request(())
            self.assertEqual(request.mode, "partial")
            self.assertEqual(request.layers, ())
            self.assertEqual(request.work_layer, "")

    def test_copper_and_duplicate_hole_selection_locks_and_matrix_order(self):
        for dlg in (
            self._track(CopperScriptWindow(_PreviewCopperScriptService("fill_gap"))),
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
        with patch("xytd_cam.ui.tools.delete_dup_hole_window.show_confirm_dialog",
                   return_value=False):
            dlg._on_run()
            self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(dlg.status_label.text(), "待检查 2 个钻孔层")

        # 确认后才执行，并把结果展示在成功横幅中（写后重读上下文时保留横幅）
        with patch("xytd_cam.ui.tools.delete_dup_hole_window.show_confirm_dialog",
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

        with patch("xytd_cam.ui.tools.delete_dup_hole_window.show_confirm_dialog",
                   return_value=True):
            dlg._on_run()
            self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.feedback_banner.isHidden())
        self.assertEqual(dlg.feedback_banner.level, "success")
        self.assertEqual(seen, [("f01",)])

    def test_slot_add_one_inline_confirm_and_read_error_keeps_ok_disabled(self):
        service = mock.Mock()
        service.load_tools.side_effect = RuntimeError("读取失败")
        context = SlotAddOneContext(
            "JobX", "edit", ("edit",),
            (SlotLayerInfo("f01", 2, 1), SlotLayerInfo("bad", 0, 0)),
            ("f01",),
            tools_by_layer=(("f01", (SlotTool(1, "hole", 200, 200), SlotTool(2, "slot", 500, 500, 502))),),
        )
        dlg = self._track(SlotAddOneWindow(service, context=context)).dialog
        # 内联二次确认：首次点击仅展开警示条，取消确认或改选后自动收起
        dlg._on_apply()
        self.assertTrue(dlg._confirming)
        self.assertFalse(dlg.confirm_bar.isHidden())
        self.assertEqual(dlg.btn_ok.text(), "确认写入")
        dlg._cancel_confirm()
        self.assertFalse(dlg._confirming)
        self.assertTrue(dlg.confirm_bar.isHidden())
        self.assertEqual(dlg.btn_ok.text(), "执行槽刀 +2μm")
        dlg._on_apply()
        dlg._clear_selection()
        self.assertFalse(dlg._confirming)
        self.assertTrue(dlg.confirm_bar.isHidden())
        self.assertFalse(dlg.btn_ok.isEnabled())
        # 清空选择后点击未读层且读刀失败，绝不能误点亮主按钮
        dlg._on_preview_layer("bad")
        self.assertTrue(dlg.wait_for_idle())
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertEqual(dlg.preview_badge.property("badge"), "danger")
        self.assertFalse(dlg._rows["bad"].check_box.isEnabled())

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
        dlg._on_preview_layer("1.txt")
        self.assertEqual(load_tools_calls, [])
        self.assertIn("1.txt", dlg.preview_badge.text())
