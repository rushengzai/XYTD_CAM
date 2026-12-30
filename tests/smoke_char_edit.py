"""Smoke tests for the dot character editor."""

from __future__ import annotations

from xytd_cam.ui.widgets.base_dialog import SegmentedControl
from xytd_cam.ui.tools.char_edit_window import CharEditWindow
from xytd_cam.contracts import CharEditContext, CharEditRequest, CharEditResult, LayerMeta
from xytd_cam.ui.theme.tokens import module_version


class _SmokeCharEdit:
    def test_char_edit_compact_layout_and_refresh(self):
        from PyQt5.QtWidgets import QApplication, QLabel, QPushButton
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT

        class _ContextService:
            def load_context(self, step=None):
                return CharEditContext("JOB-" + "A" * 80, step or "pnl", (), ("edit", "pnl"), "layer_" * 16, 27)

        context = CharEditContext("2S43243A0-S", "e", (), ("e", "orig"), "gtl", 12)
        win = self._track(CharEditWindow(_ContextService(), context))
        win.resize(win.minimumWidth(), win.height())
        win.show()
        manager = get_theme_manager()
        try:
            for theme in (THEME_LIGHT, THEME_DARK):
                manager.apply_theme(theme, persist=False)
                QApplication.processEvents()
                self.assertFalse(win.grab().isNull())
                subtitle = win._header_subtitle_label
                job = win._header_job_badge
                self.assertEqual(subtitle.text(), "当前层 gtl · 已选 12 项")
                self.assertEqual(job.text(), "JOB: 2S43243A0-S")
                self.assertLess(subtitle.geometry().bottom(), job.y())
                for label in (subtitle, job):
                    self.assertGreaterEqual(label.contentsRect().width(), label.fontMetrics().horizontalAdvance(label.text()))
                for spin in (win.height_spin, win.dot_spin, win.spacing_spin):
                    self.assertEqual(spin.y(), win.height_spin.y())
                    self.assertGreaterEqual(spin.width(), spin.minimumSizeHint().width())
        finally:
            manager.apply_theme(THEME_LIGHT, persist=False)

        self.assertFalse(any(b.text() == "关于" for b in win.findChildren(QPushButton)))
        self.assertEqual([win.btn_select.text(), win.btn_cancel.text(), win.btn_ok.text()], ["连续框选", "关闭", "确定"])
        # 连续框选已移至参数卡底部，底栏仅保留状态、关闭、确定，且预览条正常渲染与风险联动
        self.assertNotEqual(win.btn_select.parentWidget(), win)
        self.assertGreater(win.height_spin.minimum(), 0.0)
        self.assertGreater(win.dot_spin.minimum(), 0.0)
        self.assertEqual(win.spacing_spin.minimum(), 0.0)
        self.assertEqual(win.preview_bar.height(), 52)
        self.assertEqual(win.preview_bar.risk_level, "ok")
        self.assertFalse(win.preview_bar.grab().isNull())
        win.dot_spin.setValue(0.25)
        self.assertEqual(win.preview_bar.risk_level, "warn")
        self.assertIn("糊字", win.preview_bar.risk_headline)
        self.assertFalse(win.preview_bar.grab().isNull())
        win.dot_spin.setValue(0.9)
        self.assertEqual(win.preview_bar.risk_level, "danger")
        win.dot_spin.setValue(0.12)
        self.assertEqual(win.preview_bar.risk_level, "ok")
        labels = win.findChildren(QLabel)
        help_badge = next(label for label in labels if label.property("badge") == "help")
        self.assertIn("框选一组", help_badge.toolTip())
        self.assertIn("工作层", help_badge.toolTip())
        self.assertFalse(any("框选一组" in label.text() for label in labels))

        width = win.width()
        win.btn_refresh.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.width(), width)
        self.assertEqual(job.toolTip(), job.text())
        self.assertIn("已选 27 项", subtitle.text())
        self.assertEqual(subtitle.toolTip(), subtitle.text())
        self.assertEqual(win.step_combo.toolTip(), "pnl")
        win.step_combo.setCurrentText("edit")
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.step_combo.toolTip(), "edit")

    def test_char_edit_feedback_preserves_controls_and_restores_compact_height(self):
        from PyQt5.QtWidgets import QApplication
        from unittest.mock import Mock, patch

        service = Mock()
        detail = "工作层 gtl 当前未选中任何文字，请先在 Genesis 中框选一组文字。"
        err_msg = detail + "\n请核对原字备份 xytd_ceorg_12345678 后再处理。"
        service.run.side_effect = [
            CharEditResult(True, message="转圆点字完成（gtl），已处理 5 个字符，圆点符号 r120。"),
            CharEditResult(False, message=detail),
            RuntimeError(err_msg),
        ]
        win = self._track(CharEditWindow(service, CharEditContext("2S43243A0-S", "edit", (), ("edit",), "gtl", 1)))
        win.resize(win.minimumWidth(), win.height())
        win.show()
        QApplication.processEvents()
        compact = win.height()
        controls = (win.height_spin, win.dot_spin, win.spacing_spin, win.direction_control, win.btn_select)
        heights = [widget.height() for widget in controls]
        for banner in (win.result_card, win.feedback_banner):
            win.btn_ok.click()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
            self.assertTrue(banner.isVisible())
            self.assertGreaterEqual(banner.height(), banner.heightForWidth(banner.width()))
            self.assertGreater(win.height(), compact)
            self.assertEqual([widget.height() for widget in controls], heights)
            self.assertEqual(win.status_label.text(), "")
            win.spacing_spin.stepUp()
            QApplication.processEvents()
            self.assertTrue(banner.isHidden())
            self.assertEqual(win.height(), compact)

        # 后端异常改走 BaseToolDialog.show_error()，支持复制报错与导出诊断包
        with patch.object(win, "show_error") as mock_err:
            win.btn_ok.click()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
        mock_err.assert_called_once_with("字符编辑失败", err_msg)
        self.assertTrue(win.feedback_banner.isHidden())
        self.assertEqual(win.height(), compact)

    def test_char_edit_window_selection_bar_and_dual_theme(self):
        from PyQt5.QtWidgets import QApplication, QRadioButton, QSizePolicy
        from xytd_cam.ui.tools.char_edit_window import _SelectionBar
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT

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
        win.show()
        QApplication.processEvents()
        compact_size = win.size()
        controls = (win.height_spin, win.dot_spin, win.spacing_spin, win.direction_control)
        heights = [widget.height() for widget in controls]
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

        # 主窗体默认方向为自动识别（AUTO），支持切换至 Y 纵向并动态回传 work_layer
        self.assertEqual(win.current_direction(), "AUTO")
        win.height_spin.setValue(1.2)
        win.dot_spin.setValue(0.15)
        win.spacing_spin.setValue(0.2)
        win.direction_control.setCurrentIndex(2)
        win.btn_ok.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(len(captured), 1)
        self.assertEqual((captured[0].height, captured[0].dot_diameter, captured[0].spacing), (1.2, 0.15, 0.2))
        self.assertEqual(captured[0].direction, "Y")
        self.assertEqual(win._context.work_layer, "gbo")
        self.assertIn("gbo", win._header_subtitle_label.text())

        # 进入右上角悬浮连续框选栏
        win.btn_select.click()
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
            self.assertTrue(win.result_card.isHidden())
            self.assertTrue(win.feedback_banner.isHidden())
            self.assertEqual(win.size(), compact_size)
            self.assertEqual([widget.height() for widget in controls], heights)
        finally:
            mgr.apply_theme(THEME_LIGHT, persist=False)

        # 上次成功参数已持久化记忆，新开窗自动回填
        reopened = self._track(CharEditWindow(_StubCharEditService()))
        self.assertEqual(
            (reopened.height_spin.value(), reopened.dot_spin.value(), reopened.spacing_spin.value()),
            (1.2, 0.15, 0.2),
        )
        self.assertEqual(reopened.current_direction(), "Y")
