"""Smoke endhole."""

from __future__ import annotations

from dataclasses import replace
from unittest import mock
from unittest.mock import patch
from xytd_cam.contracts import EndholeContext, EndholeResult, LayerMeta
from xytd_cam.ui.tools.endhole_window import EndholeWindow
from PyQt5.QtWidgets import QLabel
from xytd_cam.ui.previews.preview import _PreviewEndholeService
from xytd_cam.ui.theme.tokens import get_active_theme


class _SmokeEndhole:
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
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT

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

    def test_endhole_splits_layer_and_preview_lists_into_independent_cards(self):
        dlg = self._track(EndholeWindow(_PreviewEndholeService()))
        self.assertIsNot(dlg._layer_card, dlg._preview_card)
        self.assertTrue(dlg._layer_card.property("card"))
        self.assertTrue(dlg._preview_card.property("card"))
        self.assertIs(dlg.layer_list.parentWidget(), dlg._layer_card)
        self.assertIs(dlg.preview_list.parentWidget(), dlg._preview_card)

    def test_endhole_locked_and_missing_prereq_states_sync_right_controls(self):
        # 1. 缺失钻孔层（缺前置条件）→ 右栏控件同步禁用
        empty_ctx = EndholeContext("JOB_EMPTY", "pnl", ("pnl",), (LayerMeta("gtl", "board", "signal", "top"),))
        empty_dlg = self._track(EndholeWindow(_PreviewEndholeService(), empty_ctx))
        for widget in (empty_dlg.x_spin, empty_dlg.y_spin, empty_dlg.gap_spin, empty_dlg.dir_combo, empty_dlg.btn_reset):
            self.assertFalse(widget.isEnabled())
        self.assertFalse(empty_dlg.btn_ok.isEnabled())
        self.assertFalse(empty_dlg.param_lock_badge.isHidden())

        # 2. 执行中 / 待刷新锁定态 → 右栏控件同步禁用，手动刷新恢复后解锁
        service = mock.Mock()
        ctx = _PreviewEndholeService().load_context()
        service.load_context.return_value = ctx
        service.apply.side_effect = RuntimeError("lost reply")
        dlg = self._track(EndholeWindow(service, ctx))
        dlg._on_select_layer("f01")
        for widget in (dlg.x_spin, dlg.y_spin, dlg.gap_spin, dlg.dir_combo, dlg.btn_reset):
            self.assertTrue(widget.isEnabled())
        with patch.object(dlg, "show_error"):
            dlg._on_apply()
            self.assertTrue(dlg.wait_for_idle())
        self.assertTrue(dlg._needs_refresh)
        for widget in (dlg.x_spin, dlg.y_spin, dlg.gap_spin, dlg.dir_combo, dlg.btn_reset):
            self.assertFalse(widget.isEnabled())
        self.assertEqual(dlg.param_lock_badge.text(), "待刷新锁定")

        dlg._on_refresh()
        self.assertTrue(dlg.wait_for_idle())
        for widget in (dlg.x_spin, dlg.y_spin, dlg.gap_spin, dlg.dir_combo, dlg.btn_reset):
            self.assertTrue(widget.isEnabled())
        self.assertTrue(dlg.param_lock_badge.isHidden())

    def test_endhole_vertical_diagram_flips_layout_for_negative_start_x(self):
        dlg = self._track(EndholeWindow(_PreviewEndholeService()))
        dlg._on_select_layer("f01")
        dlg.dir_combo.setCurrentData("vertical")
        canvas = dlg.diagram_canvas
        canvas.resize(260, 160)

        dlg.x_spin.setValue(20.0)
        pos_board, pos_axis, pos_left = canvas._vertical_layout(260.0, 160.0)
        self.assertFalse(pos_left)
        self.assertGreater(pos_axis, pos_board.right())
        pos_img = canvas.grab().toImage()

        dlg.x_spin.setValue(-12.5)
        neg_board, neg_axis, neg_left = canvas._vertical_layout(260.0, 160.0)
        self.assertTrue(neg_left)
        self.assertLess(neg_axis, neg_board.left())
        neg_img = canvas.grab().toImage()
        self.assertFalse(neg_img.isNull())
        self.assertNotEqual(pos_img, neg_img)
