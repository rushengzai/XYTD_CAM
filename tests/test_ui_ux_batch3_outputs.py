"""第三批输出与检查类窗体 UI/UX 专项单测（无阻塞内联校验反馈与行内键帽样式收口）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QMessageBox

from xytd_cam.ui.base_dialog import StatusBanner
from xytd_cam.ui.contracts import (
    LayerMeta,
    LineCheckContext,
    MakeDwgContext,
    MakeDwgResult,
    OutputDrlContext,
    OutputDxfContext,
    OutputGerberContext,
    OutputTgzContext,
)
from xytd_cam.ui.line_check_window import LineCheckWindow
from xytd_cam.ui.makedwg_window import MakeDwgWindow
from xytd_cam.ui.output_drl_window import OutputDrlWindow
from xytd_cam.ui.output_dxf_window import OutputDxfWindow
from xytd_cam.ui.output_gerber_window import OutputGerberWindow
from xytd_cam.ui.output_tgz_window import OutputTgzWindow
from xytd_cam.ui.window_utils import ensure_qt_app

_REPO_ROOT = Path(__file__).resolve().parents[1]
_TARGET_UI_FILES = (
    "src/xytd_cam/ui/output_gerber_window.py",
    "src/xytd_cam/ui/output_dxf_window.py",
    "src/xytd_cam/ui/output_drl_window.py",
    "src/xytd_cam/ui/output_tgz_window.py",
    "src/xytd_cam/ui/makedwg_window.py",
    "src/xytd_cam/ui/line_check_window.py",
)


class UiUxBatch3OutputsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def setUp(self) -> None:
        self._windows = []
        self._tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(self._tmp.cleanup)
        env = patch.dict(
            os.environ,
            {
                "XYTD_EXPORT_STATE_PATH": str(Path(self._tmp.name) / "export_dir_state.json"),
                "XYTD_THEME_PREFS_PATH": str(Path(self._tmp.name) / "dock_prefs.json"),
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self) -> None:
        for win in reversed(self._windows):
            if hasattr(win, "wait_for_idle"):
                win.wait_for_idle()
            win.close()
        self._windows.clear()

    def _track(self, win):
        self._windows.append(win)
        return win

    def test_six_target_files_contain_no_qmessagebox(self) -> None:
        for rel in _TARGET_UI_FILES:
            with self.subTest(file=rel):
                src = (_REPO_ROOT / rel).read_text(encoding="utf-8")
                self.assertNotIn("QMessageBox", src)

    def test_output_gerber_inline_validation_and_scale_badge_chip_tone(self) -> None:
        svc = Mock()
        ctx = OutputGerberContext(
            "job1", "pnl", ("pnl", "orig", "edit"), (LayerMeta("gtl", "board", "signal", "top"),), "", "JOB1-"
        )
        win = self._track(OutputGerberWindow(svc, ctx))
        self.assertIsInstance(win.validation_banner, StatusBanner)
        self.assertTrue(win.validation_banner.isHidden())

        win._toggle_select("gtl")
        win.dir_card.path_input.setText("")

        with patch.object(QMessageBox, "warning") as warn_box, patch(
            "xytd_cam.ui.output_gerber_window.shake_widget"
        ) as shake:
            win._on_export()
            warn_box.assert_not_called()
            shake.assert_called_once_with(win.dir_card.path_input)

        self.assertFalse(win.validation_banner.isHidden())
        self.assertEqual(win.validation_banner.level, "warn")
        self.assertIn("GBR 输出目录", win.validation_banner.label.text())
        svc.run.assert_not_called()

        # 修改目录后自动清除内联校验横幅
        win.dir_card.path_input.setText(self._tmp.name)
        self.assertTrue(win.validation_banner.isHidden())

        # 行内涨缩徽章走 chipTone="brand"，零手写 setStyleSheet，解除后无残留
        row = win._rows["gtl"]
        self.assertTrue(row._scale_badge.isHidden())
        self.assertEqual(row._scale_badge.styleSheet(), "")
        self.assertNotEqual(row._scale_badge.property("chipTone"), "brand")

        win.x_scale_spin.setValue(0.9995)
        win._pin_scale_to_selected()
        self.assertFalse(row._scale_badge.isHidden())
        self.assertEqual(row._scale_badge.property("variant"), "inlineChip")
        self.assertEqual(row._scale_badge.property("chipTone"), "brand")
        self.assertEqual(row._scale_badge.styleSheet(), "")

        win._unpin_layer_scale("gtl")
        self.assertTrue(row._scale_badge.isHidden())
        self.assertNotEqual(row._scale_badge.property("chipTone"), "brand")
        self.assertEqual(row._scale_badge.styleSheet(), "")

    def test_output_dxf_empty_dir_uses_inline_banner(self) -> None:
        svc = Mock()
        ctx = OutputDxfContext("job1", "edit", ("edit",), (LayerMeta("gtl", "board", "signal", "top"),), "", "JOB1-")
        win = self._track(OutputDxfWindow(svc, ctx))
        win._toggle_select("gtl")
        win.dir_card.path_input.setText("")

        with patch.object(QMessageBox, "warning") as warn_box, patch(
            "xytd_cam.ui.output_dxf_window.shake_widget"
        ) as shake:
            win._on_export()
            warn_box.assert_not_called()
            shake.assert_called_once_with(win.dir_card.path_input)

        self.assertFalse(win.validation_banner.isHidden())
        self.assertEqual(win.validation_banner.level, "warn")
        self.assertIn("DXF 输出目录", win.validation_banner.label.text())
        svc.run.assert_not_called()

        win.dir_card.path_input.setText(self._tmp.name)
        self.assertTrue(win.validation_banner.isHidden())

    def test_output_drl_empty_dir_and_empty_machine_use_inline_banner(self) -> None:
        svc = Mock()
        ctx = OutputDrlContext("job1", "edit", ("edit",), (LayerMeta("drl", "board", "drill", "none"),), "", "lt_excellon")
        win = self._track(OutputDrlWindow(svc, ctx))
        win._toggle_select("drl")
        win.dir_card.path_input.setText("")

        with patch.object(QMessageBox, "warning") as warn_box, patch(
            "xytd_cam.ui.output_drl_window.shake_widget"
        ) as shake:
            win._on_export()
            warn_box.assert_not_called()
            shake.assert_called_once_with(win.dir_card.path_input)

        self.assertFalse(win.validation_banner.isHidden())
        self.assertEqual(win.validation_banner.level, "warn")
        self.assertIn("钻带输出目录", win.validation_banner.label.text())
        svc.run.assert_not_called()

        # 补填目录后横幅自动隐藏；清空机台名触发机台校验
        win.dir_card.path_input.setText(self._tmp.name)
        self.assertTrue(win.validation_banner.isHidden())
        win.machine_input.setText("   ")

        with patch.object(QMessageBox, "warning") as warn_box, patch(
            "xytd_cam.ui.output_drl_window.shake_widget"
        ) as shake:
            win._on_export()
            warn_box.assert_not_called()
            shake.assert_called_once_with(win.machine_input)

        self.assertFalse(win.validation_banner.isHidden())
        self.assertEqual(win.validation_banner.level, "warn")
        self.assertIn("钻孔机台名称", win.validation_banner.label.text())
        svc.run.assert_not_called()

        win.machine_input.setText("lt_excellon")
        self.assertTrue(win.validation_banner.isHidden())

    def test_output_tgz_empty_dir_uses_inline_banner(self) -> None:
        svc = Mock()
        ctx = OutputTgzContext(job="job1", step="edit", default_output_dir="", archive_filename="job1.tgz")
        win = self._track(OutputTgzWindow(svc, ctx))
        win.dir_card.path_input.setText("")

        with patch.object(QMessageBox, "warning") as warn_box, patch(
            "xytd_cam.ui.output_tgz_window.shake_widget"
        ) as shake:
            win._on_export()
            warn_box.assert_not_called()
            shake.assert_called_once_with(win.dir_card.path_input)

        self.assertFalse(win.validation_banner.isHidden())
        self.assertEqual(win.validation_banner.level, "warn")
        self.assertIn("TGZ 输出目录", win.validation_banner.label.text())
        svc.run.assert_not_called()

        win.dir_card.path_input.setText(self._tmp.name)
        self.assertTrue(win.validation_banner.isHidden())

    def test_makedwg_empty_dir_uses_inline_banner(self) -> None:
        svc = Mock()
        svc.run.return_value = MakeDwgResult(ok=True, output_layer="edit-dwg", processed_layers=("gtl",), message="ok")
        ctx = MakeDwgContext("job1", "edit", (LayerMeta("gtl", "board", "signal", "top"),), ("edit",))
        win = self._track(MakeDwgWindow(svc, ctx))
        win._toggle_layer("gtl")
        win._on_confirm()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._generated_layer, "edit-dwg")

        win.dir_card.path_input.setText("")
        with patch.object(QMessageBox, "warning") as warn_box, patch(
            "xytd_cam.ui.makedwg_window.shake_widget"
        ) as shake:
            win._on_export_dwg()
            warn_box.assert_not_called()
            shake.assert_called_once_with(win.dir_card.path_input)

        self.assertFalse(win.validation_banner.isHidden())
        self.assertEqual(win.validation_banner.level, "warn")
        self.assertIn("请先选择料号文件夹或导出目录", win.validation_banner.label.text())
        svc.export_dwg.assert_not_called()

        win.dir_card.path_input.setText(self._tmp.name)
        self.assertTrue(win.validation_banner.isHidden())

    def test_line_check_unselected_layers_reuses_alert_banner(self) -> None:
        svc = Mock()
        ctx = LineCheckContext("job1", "edit", ("edit",), ("gtl", "gbl"))
        win = self._track(LineCheckWindow(svc, ctx))
        win._clear_selection()
        self.assertTrue(win.alert_banner.isHidden())

        with patch.object(QMessageBox, "warning") as warn_box, patch(
            "xytd_cam.ui.line_check_window.shake_widget"
        ) as shake:
            win._on_run()
            warn_box.assert_not_called()
            shake.assert_called_once_with(win._layer_card)

        self.assertFalse(win.alert_banner.isHidden())
        self.assertEqual(win.alert_banner.level, "warn")
        self.assertIn("请至少勾选一个要检查的线路层。", win.alert_banner.label.text())
        svc.run.assert_not_called()

        win._on_toggle_layer("gtl")
        self.assertTrue(win.alert_banner.isHidden())


if __name__ == "__main__":
    unittest.main()
