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

            # 保持窗口打开并显示无打断成功横幅
            self.assertTrue(win.isVisible())
            self.assertTrue(win.status_banner.isVisible())
            self.assertEqual(win.status_banner.level, "success")
            self.assertIn("预览完成", win.status_banner.label.text())
            self.assertTrue(win.btn_ok.isEnabled())
            self.assertIn("预览完成", win.status_label.text())

            # 刷新与切 Step 后重置状态横幅
            win._on_refresh()
            self.assertTrue(win.wait_for_idle())
            QApplication.processEvents()
            self.assertFalse(win.status_banner.isVisible())
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()
