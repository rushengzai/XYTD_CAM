"""Smoke drawing."""

from __future__ import annotations

from dataclasses import replace
from unittest import mock
from unittest.mock import patch
from xytd_cam.contracts import LayerMeta, MakeDwgExportResult, MakeDwgResult
from xytd_cam.ui.tools.makedwg_window import MakeDwgFrameDialog, MakeDwgWindow
from xytd_cam.ui.previews.preview import _PreviewMockService
from xytd_cam.ui.theme.tokens import module_version


class _SmokeDrawing:
    def test_makedwg_step_switcher_and_matrix_order(self):
        service = _PreviewMockService()
        service._select_drawing_step = mock.Mock()
        expected_order = [layer.name for layer in service.load_context().layers]
        win = self._track(MakeDwgWindow(service))
        dlg = win.dialog
        self.assertIn(module_version("makedwg"), dlg.windowTitle())
        self.assertIsNotNone(dlg.step_combo)
        self.assertEqual(dlg._current_step(), "edit")
        service._select_drawing_step.assert_called_once_with(dlg._context)
        dlg.step_combo.setCurrentText("set")
        self.assertEqual(dlg._current_step(), "set")
        self.assertEqual([c.args[0].step for c in service._select_drawing_step.call_args_list], ["edit", "set"])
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
        from xytd_cam.modules.makedwg.layout import load_makedwg_frame_config, save_makedwg_frame_config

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
