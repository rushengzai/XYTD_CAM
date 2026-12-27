"""第三批工具窗体 UI/UX 升级专项单测：自绘单刀复选框与无打断成功横幅。"""

from __future__ import annotations

import os
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from xytd_cam.ui.add_mark_smt_window import AddMarkSmtWindow
from xytd_cam.ui.drill_resize_window import DrillResizeWindow, _ToolCheckBox
from xytd_cam.ui.preview import (
    _PreviewAddMarkSmtService,
    _PreviewDrillResizeService,
    _PreviewStretchEdgeService,
)
from xytd_cam.ui.stretch_edge_window import StretchEdgeWindow
from xytd_cam.ui.tokens import THEME_DARK, THEME_LIGHT, get_active_theme, set_active_theme
from xytd_cam.ui.window_utils import ensure_qt_app

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _widget_pixels(widget) -> bytes:
    image = widget.grab().toImage()
    ptr = image.bits()
    ptr.setsize(image.byteCount())
    return bytes(ptr)


class UiUxBatch3ToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def setUp(self) -> None:
        self._orig_theme = get_active_theme()

    def tearDown(self) -> None:
        set_active_theme(self._orig_theme)
        QApplication.processEvents()

    def test_source_hygiene_no_qmessagebox_and_no_qcheckbox(self) -> None:
        targets = (
            "src/xytd_cam/ui/drill_resize_window.py",
            "src/xytd_cam/ui/drill_resize_cards.py",
            "src/xytd_cam/ui/drill_resize_layout.py",
            "src/xytd_cam/ui/drill_resize_rows.py",
            "src/xytd_cam/ui/add_mark_smt_window.py",
            "src/xytd_cam/ui/mark_smt_diagram.py",
            "src/xytd_cam/ui/mark_smt_layout.py",
            "src/xytd_cam/ui/stretch_edge_window.py",
            "src/xytd_cam/ui/stretch_edge_canvas.py",
            "src/xytd_cam/ui/stretch_edge_layout.py",
            "src/xytd_cam/ui/stretch_edge_paint.py",
        )
        for rel in targets:
            source = (_REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("QMessageBox", source, rel)
            if "drill_resize_" in rel:
                self.assertNotIn("QCheckBox", source, rel)

    def test_tool_checkbox_release_drag_out_disabled_and_themes(self) -> None:
        events = []
        box = _ToolCheckBox(False)
        box.toggled.connect(events.append)
        box.show()
        try:
            self.assertEqual((box.width(), box.height()), (28, 28))
            self.assertFalse(box.isChecked())
            self.assertFalse(box.is_checked())

            # 右键点击不触发
            QTest.mouseClick(box, Qt.RightButton, Qt.NoModifier, QPoint(14, 14))
            self.assertFalse(box.isChecked())
            self.assertEqual(events, [])

            # 按下不立即触发，移出控件后松手取消
            QTest.mousePress(box, Qt.LeftButton, Qt.NoModifier, QPoint(14, 14))
            self.assertTrue(box._pressed)
            self.assertFalse(box.isChecked())
            self.assertEqual(events, [])
            QTest.mouseRelease(box, Qt.LeftButton, Qt.NoModifier, QPoint(-12, 14))
            self.assertFalse(box._pressed)
            self.assertFalse(box.isChecked())
            self.assertEqual(events, [])

            # 控件内松手触发选中与取消
            QTest.mouseClick(box, Qt.LeftButton, Qt.NoModifier, QPoint(14, 14))
            self.assertTrue(box.isChecked())
            self.assertTrue(box.is_checked())
            self.assertEqual(events, [True])

            QTest.mouseClick(box, Qt.LeftButton, Qt.NoModifier, QPoint(14, 14))
            self.assertFalse(box.isChecked())
            self.assertEqual(events, [True, False])

            # 兼容 API set_checked / setChecked
            box.set_checked(True)
            self.assertTrue(box.isChecked())
            self.assertEqual(events, [True, False, True])

            # 双主题渲染存在视觉区分且正常绘制
            set_active_theme(THEME_LIGHT)
            box.update()
            QApplication.processEvents()
            light_checked = _widget_pixels(box)

            set_active_theme(THEME_DARK)
            box.update()
            QApplication.processEvents()
            dark_checked = _widget_pixels(box)
            self.assertNotEqual(light_checked, dark_checked)

            # 禁用态不响应点击且呈现弱态
            box.setEnabled(False)
            QApplication.processEvents()
            disabled_checked = _widget_pixels(box)
            self.assertNotEqual(dark_checked, disabled_checked)
            QTest.mouseClick(box, Qt.LeftButton, Qt.NoModifier, QPoint(14, 14))
            self.assertTrue(box.isChecked())
            self.assertEqual(events, [True, False, True])
        finally:
            box.close()

    def test_drill_resize_window_preview_rows_use_tool_checkbox_and_theme_sync(self) -> None:
        win = DrillResizeWindow(_PreviewDrillResizeService())
        win.show()
        try:
            self.assertTrue(win.wait_for_idle())
            need_rows = [row for row in win._preview_rows if row.needs_compensation]
            self.assertTrue(need_rows)
            row = need_rows[0]
            self.assertIsInstance(row.check_box, _ToolCheckBox)
            self.assertTrue(row.check_box.isChecked())
            QTest.mouseClick(row.check_box, Qt.LeftButton, Qt.NoModifier, QPoint(14, 14))
            self.assertFalse(row.check_box.isChecked())

            QTest.mouseClick(row.check_box, Qt.LeftButton, Qt.NoModifier, QPoint(14, 14))
            QApplication.processEvents()
            self.assertTrue(row.check_box.isChecked())
            self.assertTrue(row.is_checked())
            self.assertTrue(win.btn_ok.isEnabled())

            set_active_theme(THEME_DARK)
            win.on_theme_changed(THEME_DARK)
            QApplication.processEvents()
            self.assertTrue(row.check_box.isChecked())
        finally:
            win.close()

    def test_add_mark_smt_non_blocking_success_banner(self) -> None:
        win = AddMarkSmtWindow(_PreviewAddMarkSmtService("set"))
        win.show()
        QApplication.processEvents()
        try:
            self.assertFalse(win.status_banner.isVisible())
            win._on_apply()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()

            # 无打断成功横幅且保持窗口打开
            self.assertTrue(win.isVisible())
            self.assertTrue(win.status_banner.isVisible())
            self.assertEqual(win.status_banner.level, "success")
            self.assertIn("预览完成", win.status_banner.label.text())
            self.assertIn("预览完成", win.status_label.text())

            # 双主题切换不报错且保持可见
            set_active_theme(THEME_DARK)
            win.on_theme_changed(THEME_DARK)
            QApplication.processEvents()
            self.assertTrue(win.status_banner.isVisible())

            # 调整参数触发刷新预览时隐藏成功横幅
            win.edge_x_spin.setValue(win.edge_x_spin.value() + 1.0)
            QApplication.processEvents()
            self.assertFalse(win.status_banner.isVisible())

            # 再次执行成功后，点击刷新与切换 Step 均隐藏成功横幅
            win._on_apply()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
            self.assertTrue(win.status_banner.isVisible())

            win._on_refresh()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
            self.assertFalse(win.status_banner.isVisible())

            win._on_apply()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
            self.assertTrue(win.status_banner.isVisible())

            win._on_step_changed("pnl")
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
            self.assertFalse(win.status_banner.isVisible())
        finally:
            win.close()

    def test_stretch_edge_non_blocking_success_banner(self) -> None:
        win = StretchEdgeWindow(_PreviewStretchEdgeService("ready"))
        win.show()
        QApplication.processEvents()
        try:
            self.assertFalse(win.status_banner.isVisible())
            win._on_confirm()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()

            # 保持窗口打开并由成功横幅唯一播报（不与底栏状态文字重复）
            self.assertTrue(win.isVisible())
            self.assertTrue(win.status_banner.isVisible())
            self.assertEqual(win.status_banner.level, "success")
            self.assertIn("预览完成", win.status_banner.label.text())
            self.assertTrue(win.btn_ok.isEnabled())
            self.assertEqual(win.status_label.text(), "")
            self.assertFalse(hasattr(win, "_edge_btns"))

            # 刷新与切 Step 后重置状态横幅
            win._on_refresh()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
            self.assertFalse(win.status_banner.isVisible())
        finally:
            win.close()

    def test_stretch_edge_profile_status_tracks_selection_and_refresh(self) -> None:
        from dataclasses import replace
        from unittest.mock import Mock

        empty = _PreviewStretchEdgeService("empty").load_context()
        self.assertFalse(empty.profile_available)
        self.assertEqual(empty.profile_source, "")
        ready = _PreviewStretchEdgeService("ready").load_context()
        missing = replace(ready, profile_available=False, profile_source="")
        service = Mock()
        service.load_context.side_effect = (empty, ready, missing, empty)
        win = StretchEdgeWindow(service)
        try:
            for index, (badge, enabled) in enumerate((
                ("Profile 未检测", False), ("Profile 异形轮廓", True),
                ("Profile 不可用", False), ("Profile 未检测", False),
            )):
                if index:
                    win._on_refresh()
                    self.assertTrue(win.wait_for_idle())
                self.assertEqual(win.profile_badge.text(), badge)
                self.assertEqual(win.btn_ok.isEnabled(), enabled)
                if enabled:
                    self.assertTrue(win.edge_canvas._profile_available)
                    continue
                self.assertEqual(win.edge_canvas._profile_style()[0], badge)
                painter = Mock()
                _, _, ref, box, _ = win.edge_canvas._layout_geometry()
                win.edge_canvas._draw_auto_mode(painter, ref, box)
                labels = [call.args[-1] for call in painter.drawText.call_args_list]
                if index == 2:
                    self.assertIn("无可用 Profile", labels)
                    self.assertIn("请改选参考层", labels)
                else:
                    self.assertIn("Profile 未检测", labels)
                    self.assertNotIn("请改选参考层", labels)
                    self.assertEqual(win.status_label.toolTip(), empty.error_message)
            service.run.assert_not_called()
        finally:
            win.close()

    def test_stretch_edge_stage23_refresh_presets_mutex_and_canvas_states(self) -> None:
        from xytd_cam.ui.contracts import LayerMeta, StretchEdgeContext
        from xytd_cam.ui.stretch_edge_paint import _canvas_font

        layers = (LayerMeta("gtl", "board", "signal", "top"), LayerMeta("gko", "board", "rout", "none"))
        ctx_a = StretchEdgeContext(
            job="JOB_A", step="edit", work_layer="ct", selected_feature_count=8,
            selected_box_count=2, layers=layers, steps=("orig", "edit", "pnl"),
            profile_available=True, profile_source="live_profile", ready=True,
        )
        ctx_b = StretchEdgeContext(
            job="JOB_B", step="pcs", work_layer="cb", selected_feature_count=4,
            selected_box_count=1, layers=layers, steps=("orig", "pcs", "set"),
            profile_available=False, profile_source="", ready=True,
        )

        class _SwitchableStretchService:
            def __init__(self) -> None:
                self.contexts = [ctx_a, ctx_b]
                self.idx = 0

            def load_context(self, step=None) -> StretchEdgeContext:
                ctx = self.contexts[min(self.idx, len(self.contexts) - 1)]
                self.idx += 1
                return ctx

        # 字体底线 >= 12px
        self.assertGreaterEqual(_canvas_font("Microsoft YaHei UI", 8).pixelSize(), 12)
        self.assertGreaterEqual(_canvas_font("Consolas", 10, bold=True).pixelSize(), 12)

        win = StretchEdgeWindow(_SwitchableStretchService())
        win.show()
        QApplication.processEvents()
        try:
            # 1. 目标偏移 0 / 0.1 / 0.2 / 0.3 预设胶囊（inlineChip）与齐平 0.000 mm
            preset_map = {val: btn for val, btn in win._offset_preset_btns}
            self.assertEqual(list(preset_map.keys()), [0.0, 0.1, 0.2, 0.3])
            for btn in preset_map.values():
                self.assertEqual(btn.property("variant"), "inlineChip")
            self.assertEqual(preset_map[0.3].property("chipTone"), "brand")

            preset_map[0.0].click()
            QApplication.processEvents()
            self.assertAlmostEqual(win.offset_spin.value(), 0.0)
            self.assertEqual(preset_map[0.0].property("chipTone"), "brand")
            self.assertIn("齐平 0.000 mm", win.edge_canvas.formula_text())
            self.assertTrue(win.btn_ok.isEnabled())
            flush_pixels = _widget_pixels(win.edge_canvas)

            preset_map[0.2].click()
            QApplication.processEvents()
            self.assertAlmostEqual(win.offset_spin.value(), 0.2)
            self.assertNotEqual(flush_pixels, _widget_pixels(win.edge_canvas))

            # 2. 自动贴边 <-> 固定增量互切在底部公式栏显性化因果说明
            win.ref_type_combo.setCurrentIndex(2)
            QApplication.processEvents()
            self.assertEqual(win._mode, "manual_edges")
            self.assertIn("固定增量无参考边", win.edge_canvas.mutex_hint())
            self.assertFalse(preset_map[0.0].isEnabled())

            # 手动模式右上角「全选 / 清空」胶囊显示且支持 TabFocus
            btn_all = win.edge_canvas.select_all_btn
            self.assertTrue(btn_all.isVisible())
            self.assertEqual(btn_all.focusPolicy(), Qt.TabFocus)
            self.assertEqual(btn_all.property("variant"), "inlineChip")
            self.assertEqual(btn_all.text(), "全选")
            btn_all.click()
            QApplication.processEvents()
            self.assertEqual(len(win._selected_edges), 4)
            self.assertEqual(btn_all.text(), "清空")
            btn_all.click()
            QApplication.processEvents()
            self.assertEqual(win._selected_edges, [])
            self.assertEqual(btn_all.text(), "全选")

            # 从固定增量切回自动贴边 -> 显性提示切回 Profile
            win.mode_control.setCurrentIndex(0)
            QApplication.processEvents()
            self.assertEqual(win._current_ref_type(), "profile")
            self.assertIn("自动贴边需参考边", win.edge_canvas.mutex_hint())
            self.assertFalse(btn_all.isVisible())
            self.assertTrue(preset_map[0.0].isEnabled())

            # 3. 切料号热刷新闭环：同步更新 step_combo、无 Profile 态禁用容差带且拦截执行
            win._on_refresh()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
            self.assertEqual(win._context.job, "JOB_B")
            self.assertEqual(
                [win.step_combo.itemText(i) for i in range(win.step_combo.count())],
                ["orig", "pcs", "set"],
            )
            self.assertEqual(win.step_combo.currentText(), "pcs")
            self.assertFalse(win.btn_ok.isEnabled())
            self.assertFalse(win.edge_canvas.grab().isNull())

            # 深色主题渲染不报错
            set_active_theme(THEME_DARK)
            win.on_theme_changed(THEME_DARK)
            QApplication.processEvents()
            self.assertFalse(win.edge_canvas.grab().isNull())
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()
