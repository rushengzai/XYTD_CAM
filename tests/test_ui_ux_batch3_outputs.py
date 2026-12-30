"""第三批输出与检查类窗体 UI/UX 专项单测（无阻塞内联校验反馈与行内键帽样式收口）。"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QMessageBox

from xytd_cam.ui.widgets.base_dialog import StatusBanner
from xytd_cam.contracts import (
    LayerMeta,
    LineCheckContext,
    MakeDwgContext,
    MakeDwgResult,
    OutputDrlContext,
    OutputDrlResult,
    OutputDxfContext,
    OutputGerberContext,
    OutputTgzContext,
)
from xytd_cam.ui.widgets.export_widgets import OutputDirCard
from xytd_cam.ui.tools.line_check_window import LineCheckWindow
from xytd_cam.ui.tools.makedwg_window import MakeDwgWindow
from xytd_cam.ui.tools.output_drl_window import OutputDrlWindow
from xytd_cam.ui.tools.output_dxf_window import OutputDxfWindow
from xytd_cam.ui.tools.output_gerber_window import OutputGerberWindow
from xytd_cam.ui.tools.output_tgz_window import OutputTgzWindow
from xytd_cam.ui.theme.tokens import SPACING
from xytd_cam.ui.theme.window_effects import CollapsibleReveal
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir

_REPO_ROOT = Path(__file__).resolve().parents[1]
_TARGET_UI_FILES = (
    "src/xytd_cam/ui/tools/output_gerber_window.py",
    "src/xytd_cam/ui/tools/output_gerber_layout.py",
    "src/xytd_cam/ui/tools/output_dxf_window.py",
    "src/xytd_cam/ui/tools/output_drl_window.py",
    "src/xytd_cam/ui/tools/output_drl_layout.py",
    "src/xytd_cam/ui/tools/output_tgz_window.py",
    "src/xytd_cam/ui/tools/makedwg_window.py",
    "src/xytd_cam/ui/tools/makedwg_controls.py",
    "src/xytd_cam/ui/tools/makedwg_panels.py",
    "src/xytd_cam/ui/tools/makedwg_progress.py",
    "src/xytd_cam/ui/tools/line_check_window.py",
    "src/xytd_cam/ui/tools/line_check_layout.py",
    "src/xytd_cam/ui/tools/line_check_report.py",
)


class UiUxBatch3OutputsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def setUp(self) -> None:
        self._windows = []
        self._tmp = temp_dir()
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

    def test_export_layer_checkmark_tracks_selection_and_inline_options(self) -> None:
        layers = (LayerMeta("ct", "board", "solder_mask", "top"), LayerMeta("gtl", "board", "signal", "top"))
        for window, context in ((OutputDxfWindow, OutputDxfContext), (OutputGerberWindow, OutputGerberContext)):
            with self.subTest(window=window.__name__), patch(
                "xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True
            ):
                win = self._track(window(Mock(), context("job1", "edit", ("edit",), layers, "", "JOB1-")))
                win.show()
                self.app.processEvents()
                row = win._rows["ct"]

                def check_selection(selected):
                    self.assertEqual(win.count_label.text(), f"已选 {len(selected)} / 2")
                    self.assertEqual({opt.name for opt in win.get_selected_options()}, selected)
                    for name, item in win._rows.items():
                        self.assertEqual(item.is_checked(), name in selected)
                        self.assertEqual(item._check_progress, float(name in selected), name)

                QTest.mouseClick(row, Qt.LeftButton)
                check_selection({"ct"})
                row._mirror_btn.click()
                self.assertEqual(row._mirror_btn.text(), "镜像")
                if window is OutputGerberWindow:
                    row._polarity_btn.click()
                    self.assertEqual(row._polarity_btn.text(), "负片")
                check_selection({"ct"})
                QTest.mouseClick(row, Qt.LeftButton)
                check_selection(set())
                win._select_board_layers()
                check_selection({"ct", "gtl"})
                win._select_mask_layers()
                check_selection({"ct"})
                win._clear_selection()
                check_selection(set())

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
            "xytd_cam.ui.tools.output_gerber_window.shake_widget"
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

    def test_gerber_scale_preview_keeps_controls_and_netlist_in_place(self) -> None:
        ctx = OutputGerberContext("job1", "edit", ("orig", "edit"), (LayerMeta("gtl"),), "", "")
        win = self._track(OutputGerberWindow(Mock(), ctx))
        win.resize(780, 648)
        win.show()

        def geometry():
            self.app.processEvents()
            return tuple(widget.geometry() for widget in (
                win.prefix_input, win.x_scale_spin, win.btn_common_scale, win.btn_pin_scale,
                win.netlist_toggle.parentWidget(),
            ))

        initial = geometry()
        for change in (
            win.btn_common_scale.click,
            lambda: win.x_scale_spin.setValue(0.9995),
            lambda: win.y_scale_spin.setValue(1.0001),
        ):
            change()
            self.assertEqual(geometry(), initial)
            self.assertTrue(win.scale_preview_label.isVisible())
            win.btn_reset_scale.click()
            self.assertEqual(geometry(), initial)
            self.assertTrue(win.scale_preview_label.isHidden())
            self.assertEqual(win.scale_preview_label.text(), "")

    def test_drl_presets_keep_one_preview_line_per_filename(self) -> None:
        layers = tuple(LayerMeta(f"drill-plated-through-hole-{i:02}", "board", "drill") for i in range(4))
        ctx = OutputDrlContext("4s43456a0", "edit", ("edit",), layers, "", "lt_excellon")
        win = self._track(OutputDrlWindow(Mock(), ctx))
        win.resize(720, 600)
        win.show()
        label = win.preview_label

        def geometry():
            self.app.processEvents()
            return (win.size(), win.x_scale_spin.parentWidget().geometry(), label.geometry())

        for count in (1, 4):
            win._apply_selection(lambda layer: layer in layers[:count])
            initial = geometry()
            for btn in win._preset_btns[1:] + win._preset_btns[:1]:
                with self.subTest(count=count, preset=btn.text()):
                    btn.click()
                    self.assertEqual(geometry(), initial)
                    self.assertFalse(label.wordWrap())
                    self.assertEqual(label.toolTip(), label.text())
                    self.assertIn(layers[0].name.upper(), label.text())
                    self.assertGreater(label.fontMetrics().horizontalAdvance(label.text().splitlines()[0]),
                                       label.contentsRect().width())
                    self.assertEqual(len(label.text().splitlines()), count)
                    if count == 4:
                        self.assertTrue(label.text().endswith("… 共 4 个文件"))
        win._clear_selection()
        self.assertEqual(label.toolTip(), "")

    def test_output_dxf_empty_dir_uses_inline_banner(self) -> None:
        svc = Mock()
        ctx = OutputDxfContext("job1", "edit", ("edit",), (LayerMeta("gtl", "board", "signal", "top"),), "", "JOB1-")
        win = self._track(OutputDxfWindow(svc, ctx))
        win._toggle_select("gtl")
        win.dir_card.path_input.setText("")

        with patch.object(QMessageBox, "warning") as warn_box, patch(
            "xytd_cam.ui.tools.output_dxf_window.shake_widget"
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
            "xytd_cam.ui.tools.output_drl_window.shake_widget"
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
            "xytd_cam.ui.tools.output_drl_window.shake_widget"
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
            "xytd_cam.ui.tools.output_tgz_window.shake_widget"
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
            "xytd_cam.ui.tools.makedwg_window.shake_widget"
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

    def test_line_check_unselected_layers_shakes_and_reports_in_status_bar(self) -> None:
        svc = Mock()
        ctx = LineCheckContext("job1", "edit", ("edit",), ("gtl", "gbl"))
        win = self._track(LineCheckWindow(svc, ctx))
        win._clear_selection()
        self.assertFalse(hasattr(win, "alert_banner"))

        with patch.object(QMessageBox, "warning") as warn_box, patch(
            "xytd_cam.ui.tools.line_check_window.shake_widget"
        ) as shake:
            win._on_run()
            warn_box.assert_not_called()
            shake.assert_called_once_with(win._layer_card)

        self.assertIn("请至少勾选一个要检查的线路层。", win.status_label.text())
        svc.run.assert_not_called()

        win._on_toggle_layer("gtl")
        self.assertIn("待检查 1 个线路层", win.status_label.text())

    def test_gerber_netlist_reveal_step_validation_and_same_job_default_dir(self) -> None:
        svc = Mock()
        ctx = OutputGerberContext(
            "job1", "pnl", ("orig", "edit", "pnl"),
            (LayerMeta("gtl", "board", "signal", "top"), LayerMeta("gbl", "board", "signal", "bottom")),
            "D:/JOB1/OLD/", "JOB1-",
        )
        win = self._track(OutputGerberWindow(svc, ctx))
        self.assertIsInstance(win._netlist_reveal, CollapsibleReveal)
        self.assertTrue(win._netlist_reveal.is_revealed())
        self.assertFalse(win._netlist_detail.isHidden())

        # 关闭网表检测开关平滑折叠子容器，开启恢复
        win.netlist_toggle.set_checked(False)
        win._on_netlist_toggle_changed(False)
        self.assertFalse(win._netlist_reveal.is_revealed())
        self.assertTrue(win._netlist_detail.isHidden())
        win.netlist_toggle.set_checked(True)
        win._on_netlist_toggle_changed(True)
        self.assertTrue(win._netlist_reveal.is_revealed())
        self.assertFalse(win._netlist_detail.isHidden())

        # 主按钮动态计数并在 busy 结束后恢复
        self.assertEqual(win.btn_ok.text(), "导出 GBR")
        win._select_board_layers()
        self.assertEqual(win.btn_ok.text(), "导出 2 层 GBR")
        win._set_busy(True, "执行中…")
        win._set_busy(False, "")
        self.assertEqual(win.btn_ok.text(), "导出 2 层 GBR")

        # 同料号刷新在关闭自动分拣且使用旧默认目录时同步切到新默认目录
        win.dir_card.set_auto_sort(False)
        self.assertEqual(win.dir_card.output_dir(), "D:/JOB1/OLD/")
        svc.load_context.return_value = OutputGerberContext(
            "JOB1", "pnl", ("orig", "edit", "pnl"), ctx.layers, "D:/JOB1/NEW/", "JOB1-",
        )
        win._on_refresh()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.dir_card.output_dir(), "D:/JOB1/NEW/")

        # 参考与目标 Step 相同归口 validation_banner，不弹 show_error
        win.netlist_cur_combo.setCurrentText("orig")
        with patch.object(win, "show_error") as err_box, patch(
            "xytd_cam.ui.tools.output_gerber_window.shake_widget"
        ) as shake:
            win._on_export()
            err_box.assert_not_called()
            shake.assert_called_once_with(win.netlist_cur_combo)
        self.assertFalse(win.validation_banner.isHidden())
        self.assertEqual(win.validation_banner.level, "warn")
        self.assertIn("不能相同", win.validation_banner.label.text())
        svc.run.assert_not_called()

    def test_dxf_badge_drl_empty_export_counts_and_dir_card_hit_targets(self) -> None:
        # DXF：涨缩后缀走 badge="brand"（零内联样式）+ 主按钮动态层数
        dxf_ctx = OutputDxfContext(
            "job1", "edit", ("edit",),
            (LayerMeta("gtl", "board", "signal", "top"), LayerMeta("ct", "board", "solder_mask", "top")),
            "", "JOB1-",
        )
        dxf = self._track(OutputDxfWindow(Mock(), dxf_ctx))
        self.assertEqual(dxf.scale_preview_label.property("badge"), "brand")
        dxf.x_scale_spin.setValue(0.9995)
        self.assertEqual(dxf.scale_preview_label.styleSheet(), "")
        self.assertEqual(dxf.btn_ok.text(), "导出 DXF")
        dxf._select_board_layers()
        self.assertEqual(dxf.btn_ok.text(), "导出 2 层 DXF")

        # DRL：文件名预览走 role="monoSmall" 无固定字号 + 空 exported_files 拦截 + 主按钮动态层数
        drl_svc = Mock()
        drl_svc.empty_drill_layers.return_value = ()
        drl_svc.run.return_value = OutputDrlResult(ok=True, output_dir=self._tmp.name, exported_files=(), message="ok")
        drl_ctx = OutputDrlContext(
            "job1", "edit", ("edit",),
            (LayerMeta("f01", "board", "drill"), LayerMeta("pth", "board", "drill")),
            self._tmp.name, "lt_excellon",
        )
        drl = self._track(OutputDrlWindow(drl_svc, drl_ctx))
        self.assertEqual(drl.preview_label.property("role"), "monoSmall")
        self.assertNotIn("font-size", drl.preview_label.styleSheet())
        self.assertEqual(drl.btn_ok.text(), "导出钻带")
        drl._select_drill_layers()
        self.assertTrue(drl.wait_for_idle())
        self.assertEqual(drl.btn_ok.text(), "导出 2 层钻孔")
        self.assertNotIn("font-size", drl.preview_label.styleSheet())
        drl.dir_card.path_input.setText(self._tmp.name)
        with patch.object(drl, "show_error") as err_box:
            drl._on_export()
            self.assertTrue(drl.wait_for_idle())
            err_box.assert_called_once()
        self.assertTrue(drl.result_card.isHidden())

        # OutputDirCard：顶部间距对齐 8px 且开关/操作热区 >= 28px
        auto_card = self._track(OutputDirCard("D:/job/", enable_auto_sort=True))
        self.assertEqual(auto_card.layout().itemAt(0).layout().spacing(), SPACING.sm)
        self.assertGreaterEqual(auto_card._auto_sort_hit.minimumHeight(), 28)
        self.assertGreaterEqual(auto_card.btn_browse.minimumHeight(), 28)
        plain_card = self._track(OutputDirCard("D:/job/", enable_auto_sort=False))
        self.assertGreaterEqual(plain_card.btn_reset.minimumHeight(), 28)


if __name__ == "__main__":
    unittest.main()
