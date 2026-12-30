"""原稿处理 8 工具阶段 3.1 UI 精修专项测试。"""
import os
from pathlib import Path
import re
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from xytd_cam.ui.widgets.base_dialog import _ElidedStatusLabel
from xytd_cam.contracts import LayerMeta, OriginContext, OriginResult
from xytd_cam.ui.tools.origin_diagram import OriginDiagram
from xytd_cam.ui.tools.origin_window import OriginWindow, _OUTLINES
from xytd_cam.ui.theme.tokens import COLORS, build_app_stylesheet, get_active_theme, set_active_theme


ROOT = Path(__file__).resolve().parents[1]


class OriginUiPolishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ctx = OriginContext(
            "very-long-pcb-job-name-2026-rev-final", "NET_STEP_LONG_NAME", ("NET_STEP_LONG_NAME", "PCS_LONG_TARGET"),
            (
                LayerMeta("gko"),
                LayerMeta("top", "board", "signal", "top"),
                LayerMeta("l2", "board", "signal", "inner"),
                LayerMeta("l3", "board", "mixed", "inner"),
                LayerMeta("l4", "board", "signal", "inner"),
                LayerMeta("bot", "board", "signal", "bottom"),
                LayerMeta("a+++"),
                LayerMeta("b+++"),
                LayerMeta("c+++"),
            ),
            "gko", "PCS_LONG_TARGET",
        )
        self.service = Mock()
        self.service.load_context.return_value = self.ctx
        self.preview = OriginResult(
            True, "检查完成", token="v1",
            segments=((0, 0, 10, 0), (10, 0, 10, 6), (10, 6, 0, 6), (0, 6, 0, 0)),
            old_segments=((0, 1, 10, 1),),
        )
        self.service.preview.return_value = self.preview
        self.service.run.return_value = OriginResult(True, "删除完成")
        self.progress = {}
        self.addCleanup(_OUTLINES.clear)

    def window(self, action):
        win = OriginWindow(self.service, self.ctx, action=action, progress=self.progress)
        self.addCleanup(win.close)
        self.assertTrue(win.wait_for_idle())
        return win

    def test_prepare_origin_numbered_step_cards_and_badges(self):
        win = self.window("prepare_origin")
        self.assertEqual([win._stages[k].step_badge.text() for k in ("tidy_outline", "zero_point", "build_profile")],
                         ["1", "2", "3"])
        self.assertEqual(win._stages["tidy_outline"].state_badge.property("badge"), "brand")
        self.assertEqual(win._stages["zero_point"].state_badge.property("badge"), "neutral")
        self.assertEqual(win.stage_progress.text(), "共 3 步")

        win._stages["build_profile"]._trigger_toggle()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._stages["build_profile"].state_badge.text(), "已跳过")
        self.assertEqual(win._stages["build_profile"].state_badge.property("badge"), "count")
        self.assertEqual(win.stage_progress.text(), "共 2 步")

        self.service.run.return_value = replace(self.preview, ok=False, completed=("tidy_outline",))
        win.btn_ok.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._stages["tidy_outline"].state_badge.text(), "已完成")
        self.assertEqual(win._stages["tidy_outline"].state_badge.property("badge"), "board")
        self.assertIsNotNone(win._stages["tidy_outline"].step_badge.pixmap())
        self.assertEqual(win._stages["zero_point"].state_badge.text(), "下一步")
        self.assertEqual(win._stages["zero_point"].state_badge.property("badge"), "brand")
        self.assertEqual(win.stage_progress.text(), "进度 1/2")
        self.assertEqual(win.stage_progress.property("badge"), "countActive")

    def test_elided_status_labels_replace_hardcoded_pixels(self):
        self.service.preview.return_value = replace(
            self.preview, issues=("这是一条很长的异常位置说明用于验证动态省略不会撑爆右栏宽度" * 2,),
            points=((1.0, 2.0),),
        )
        geo = self.window("tidy_outline")
        self.assertIsInstance(geo._header_job_badge, _ElidedStatusLabel)
        self.assertIsInstance(geo.status_label, _ElidedStatusLabel)
        self.assertIsInstance(geo.issue, _ElidedStatusLabel)
        self.assertEqual(geo._header_job_badge.text(), f"JOB: {self.ctx.job.upper()}")
        self.assertIn("很长的异常位置说明", geo.issue.text())

        copy_win = self.window("copy_edit")
        self.assertIsInstance(copy_win.source, _ElidedStatusLabel)
        self.assertIsInstance(copy_win.destination, _ElidedStatusLabel)
        self.assertEqual(copy_win.source.text(), self.ctx.step)
        self.assertEqual(copy_win.destination.text(), self.ctx.target)
        self.assertLessEqual(copy_win.minimumSizeHint().width(), 624)

    def test_origin_diagram_clips_grid_and_draws_anchor_and_marker_separately(self):
        self.addCleanup(set_active_theme, get_active_theme())
        for theme in ("light", "dark"):
            set_active_theme(theme)
            diagram = OriginDiagram(None)
            diagram.setStyleSheet(build_app_stylesheet(theme=theme))
            diagram.resize(320, 220)
            diagram.display(self.preview.segments, self.preview.old_segments, anchor=(0.0, 0.0))
            img_anchor_only = diagram.grab().toImage()

            diagram.marker = (10.0, 6.0)
            diagram.update()
            img_both = diagram.grab().toImage()
            self.assertNotEqual(img_anchor_only.bits().asstring(img_anchor_only.byteCount()),
                                img_both.bits().asstring(img_both.byteCount()))

            # 顶栏角落（远离居中文字）应保持独立遮挡底色，无网格线穿入。
            bg_expected = COLORS.bg_surface.lower()
            sample = img_both.pixelColor(16, 4).name().lower()
            self.assertEqual(sample, bg_expected)

    def test_delete_plus_layers_auto_refresh_no_hint_and_danger_tone(self):
        win = self.window("delete_plus_layers")
        self.assertEqual(win.layer_card.warning.property("badge"), "danger")
        self.assertEqual(win.layer_card.count.property("badge"), "danger")
        # 去掉了常驻占行提示文字
        for idx in range(win.layer_card.layout().count()):
            widget = win.layer_card.layout().itemAt(idx).widget()
            if widget is not None and hasattr(widget, "text"):
                self.assertNotIn("删除范围", widget.text())

        win._toggle("a+++")
        refreshed_ctx = replace(self.ctx, layers=(LayerMeta("gko"), LayerMeta("a+++")))
        self.service.load_context.return_value = refreshed_ctx
        with patch("xytd_cam.ui.tools.origin_window.show_confirm_dialog", return_value=True) as confirm:
            win.btn_ok.click()
            self.assertTrue(win.wait_for_idle())
        self.assertEqual(confirm.call_args.kwargs["tone"], "danger")
        self.service.load_context.assert_called_once()
        self.assertTrue(win.body.isEnabled())
        self.assertEqual(tuple(win._rows), ("a+++",))
        self.assertEqual(win.banner.level, "success")
        self.assertEqual(win.banner.label.text(), "删除完成")

    def test_construct_pads_shift_range_and_count_active_badge(self):
        win = self.window("construct_pads")
        self.assertEqual(win.layer_card.count.property("badge"), "countActive")
        win._select(False)
        self.assertEqual(win.layer_card.count.property("badge"), "count")

        win._toggle("top")
        with patch.object(QApplication, "keyboardModifiers", return_value=Qt.ShiftModifier):
            win._toggle("l4")
        self.assertEqual(win._request().layers, ("top", "l2", "l3", "l4"))
        self.assertEqual(win.layer_card.count.property("badge"), "countActive")

        # 过滤后 Shift 连选仅作用于可见行
        win._select(False)
        win.layer_card.search.setText("l")
        win._toggle("l2")
        with patch.object(QApplication, "keyboardModifiers", return_value=Qt.ShiftModifier):
            win._toggle("l4")
        self.assertEqual(win._request().layers, ("l2", "l3", "l4"))

    def test_origin_ui_source_hygiene(self):
        files = [
            ROOT / "src/xytd_cam/ui/tools/origin_window.py",
            ROOT / "src/xytd_cam/ui/tools/origin_layout.py",
            ROOT / "src/xytd_cam/ui/tools/origin_diagram.py",
        ]
        forbidden_chars = ("▾", "▴", "●", "✓", "━", "┄", "→")
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("font-size", text, f"发现内联字号: {path.name}")
            self.assertNotIn("QMessageBox", text)
            self.assertNotIn("QtSvg", text)
            self.assertNotIn("WA_TranslucentBackground", text)
            for ch in forbidden_chars:
                self.assertNotIn(ch, text, f"发现字符图标 {ch}: {path.name}")
        win_text = (ROOT / "src/xytd_cam/ui/tools/origin_window.py").read_text(encoding="utf-8")
        self.assertNotIn("elidedText", win_text)
        self.assertIsNone(re.search(r"elidedText\([^)]*,\s*\d+\)", (ROOT / "src/xytd_cam/ui/tools/origin_layout.py").read_text(encoding="utf-8")))
