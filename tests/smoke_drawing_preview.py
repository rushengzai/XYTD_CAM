"""Smoke drawing preview."""

from __future__ import annotations

from dataclasses import replace
from unittest import mock
from unittest.mock import patch
from xytd_cam.contracts import LayerMeta
from xytd_cam.ui.tools.makedwg_smt_window import MakeDwgSmtWindow
from xytd_cam.ui.tools.makedwg_window import MakeDwgLayoutPreviewDialog, MakeDwgWindow
from xytd_cam.ui.previews.preview import _PreviewMockService
from xytd_cam.ui.theme.tokens import build_app_stylesheet, get_active_theme, set_active_theme


class _SmokeDrawingPreview:
    def test_makedwg_preview_apply_resume_and_automatic_layer_deletion(self):
        from xytd_cam.modules.makedwg.layout import load_makedwg_frame_config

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
            self.assertIsNone(dialog.clip_toggle)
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
        self.assertIn("底层上下翻转", win.layout_summary.text())
        win.step_combo.setCurrentText("set")
        self.assertFalse(win._options.clip_outside)
        self.assertNotIn("板外", win.layout_summary.text())
        self.assertEqual(win._options.mirror_mode, "mirror")
        self.assertIn("底层左右翻转", win.layout_summary.text())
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
        self.assertEqual([btn.text() for btn in dlg.mirror.findChildren(QPushButton)], ["左右翻转", "上下翻转"])
        self.assertEqual(dlg.mirror.currentData(), "mirror")
        self.assertEqual(dlg.mirror.toolTip(), "底层先镜像再旋转。左右翻转使用 mirror（默认），上下翻转使用 y_mirror。")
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
                if win._frame_variant() == "smt":
                    self.assertTrue(dialog.clip_toggle.is_checked())
                    dialog.clip_toggle._trigger_toggle()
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
        self.assertEqual(smt._frame_config.max_fill_ratio, 0.99)
        edit(smt, 4)
        self.assertFalse(smt._options.clip_outside)
        self.assertIn("保留板外", smt.layout_summary.text())
        self.assertIn("底层左右翻转", smt.layout_summary.text())
        other = open_job("job2")
        self.assertEqual((other._options.col_gap_mm, other._options.row_gap_mm, other._options.max_cols),
                         (12.5, 5, 2))
        edit(other, 20, cancel=True)
        reopened = open_job("job3")
        self.assertEqual(reopened._options.col_gap_mm, 12.5)
        self.assertEqual(reopened._frame_config.max_fill_ratio, 0.99)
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
        self.assertIsNone(dlg.clip_toggle)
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
                self.assertIsNone(dlg.clip_toggle)
                for control in (dlg.mirror, dlg.reset_btn, dlg.btn_ok):
                    self.assertTrue(control.isVisible())
                    self.assertGreaterEqual(control.width(), control.minimumSizeHint().width())
                tree = dlg.editor.tree
                item = tree.topLevelItem(1)
                viewport = tree.viewport()
                rect = tree.visualItemRect(item)
                rect.setRight(tree.columnWidth(0) - 1)
                pos = rect.center()
                QTest.mouseMove(viewport, viewport.rect().bottomRight())
                normal = viewport.grab(rect).toImage()
                QTest.mouseMove(viewport, pos)
                self.assertEqual(viewport.grab(rect).toImage(), normal)
                QTest.mouseClick(viewport, Qt.LeftButton, pos=pos)
                self.assertFalse(tree.selectedItems())
                self.assertEqual(viewport.grab(rect).toImage(), normal)
                self.assertFalse(tree.itemWidget(item, 1).isReadOnly())
                self.assertTrue(tree.itemWidget(item, 2).isEnabled())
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
                for control in (
                    dlg.status_label, dlg.btn_restart, dlg.btn_ok, dlg.btn_export_dwg,
                    dlg.btn_preview, dlg.outline_control,
                ):
                    self.assertTrue(control.isVisible())
                    self.assertGreaterEqual(control.width(), control.sizeHint().width())
                dlg.close()

    def test_makedwg_outline_source_switch_preview_resume_and_smt_isolation(self):
        class _UnitsMockService(_PreviewMockService):
            def run(self, request):
                preview = self.preview_layout(request)
                return replace(super().run(request), units=preview.units, labels=preview.labels)

        service = mock.Mock(wraps=_UnitsMockService())
        progress = {}
        win = self._track(MakeDwgWindow(service, progress=progress))
        self.assertIsNotNone(win.outline_control)
        self.assertEqual(win.outline_control.currentData(), "profile")
        self.assertIn("外形 PROFILE", win.layout_summary.text())

        smt_service = _PreviewMockService(frame_variant="smt")
        smt_win = self._track(MakeDwgSmtWindow(smt_service, progress={}))
        self.assertIsNone(smt_win.outline_control)
        self.assertNotIn("外形", smt_win.layout_summary.text())

        win._toggle_layer("gtl")
        win.outline_control.setCurrentData("gko", animate=False)
        self.assertEqual(win._options.outline_source, "gko")
        self.assertIn("外形 GKO", win.layout_summary.text())

        def tune(dialog):
            self.assertFalse(hasattr(dialog, "outline_control"))
            self.assertEqual(dialog.preview_request.outline_source, "gko")
            dialog.col_gap_spin.setValue(8.0)
            dialog._on_apply()
            dialog.wait_for_idle()
            return dialog.result()

        with patch.object(MakeDwgLayoutPreviewDialog, "show_modal", tune):
            win.btn_preview.click()
            self.assertTrue(win.wait_for_idle())
        self.assertEqual(service.preview_layout.call_args.args[0].outline_source, "gko")
        self.assertEqual(win._options.outline_source, "gko")
        self.assertEqual(win.outline_control.currentData(), "gko")

        win._on_confirm()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(service.run.call_args.args[0].outline_source, "gko")

        # 生成后切换外形来源须拦截导出并提示重新生成
        win.outline_control.setCurrentData("profile", animate=False)
        self.assertIn("外形已变", win.export_hint.text())
        win.dir_card.path_input.setText(self._export_state_dir.name)
        win._on_export_dwg()
        service.export_dwg.assert_not_called()
        self.assertIn("外形已变", win.validation_banner.label.text())

        # 切回 GKO 后恢复当前任务进度，但不跨任务/新 Step 持久化记忆
        win.outline_control.setCurrentData("gko", animate=False)
        win.step_combo.setCurrentText("set")
        self.assertEqual(win._options.outline_source, "profile")
        self.assertEqual(win.outline_control.currentData(), "profile")
        win.step_combo.setCurrentText("edit")
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._options.outline_source, "gko")
        self.assertEqual(win.outline_control.currentData(), "gko")

        win.close()
        ctx = replace(service.load_context(), layers=service.load_context().layers + (LayerMeta("edit-dwg"),))
        resumed = self._track(MakeDwgWindow(service, ctx, progress=progress))
        self.assertEqual(resumed._options.outline_source, "gko")
        self.assertEqual(resumed.outline_control.currentData(), "gko")
        resumed.btn_restart.click()
        self.assertEqual(resumed._options.outline_source, "profile")
        self.assertEqual(resumed.outline_control.currentData(), "profile")

        fresh = self._track(MakeDwgWindow(service, replace(ctx, job="OTHER-JOB"), progress={}))
        self.assertEqual(fresh._options.outline_source, "profile")
        self.assertEqual(fresh.outline_control.currentData(), "profile")
