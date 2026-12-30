"""单体图画布的几何缓存和方向回归。"""

import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QImage, QMouseEvent, QWheelEvent

from xytd_cam.ui.tools import makedwg_preview
from xytd_cam.contracts import MakeDwgLayoutPreview, MakeDwgPreviewCell
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from xytd_cam.contracts import MakeDwgRequest, SmtBom
from xytd_cam.ui.tools.makedwg_smt_window import MakeDwgSmtWindow
from xytd_cam.ui.previews.preview import _PreviewMockService
from tests.temp_paths import temp_dir


class SmtPositionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        self.tmp = temp_dir()
        self.addCleanup(self.tmp.cleanup)
        env = patch.dict(os.environ, {
            "XYTD_EXPORT_STATE_PATH": str(Path(self.tmp.name) / "export.json"),
            "XYTD_THEME_PREFS_PATH": str(Path(self.tmp.name) / "prefs.json"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.bom = SmtBom(rows=(("位号", "规格"), ("J1", "连接器")))

    def dialog(self, bom):
        def preview(request):
            position = request.bom_placement
            if position == "auto":
                position = "right" if bom and not bom.reserve_pct else ("top" if bom else "")
            return MakeDwgLayoutPreview(ok=True, resolved_bom_placement=position)

        request = MakeDwgRequest("job", "edit", ("gw-gtp",), frame_variant="smt", bom=bom)
        dialog = makedwg_preview.MakeDwgLayoutPreviewDialog(
            None, preview=preview(request), request=request, preview_fn=preview,
        )
        self.addCleanup(dialog.close)
        return dialog

    def test_smt_position_only_for_excel_and_debounced_reset(self):
        self.assertIsNone(self.dialog(None).bom_placement)
        self.assertIsNone(self.dialog(SmtBom(reserve_pct=40)).bom_placement)
        dialog = self.dialog(self.bom)
        self.assertIn("BOM 右侧（自动）", dialog.details_label.text())
        for position, text in (("top", "BOM 上方"), ("right", "BOM 右侧"), ("auto", "BOM 右侧（自动）")):
            if position == "auto":
                dialog.reset_btn.click()
            else:
                dialog.bom_placement.setCurrentData(position)
            self.assertTrue(dialog._preview_timer.isActive())
            dialog._refresh_preview()
            self.assertTrue(dialog.wait_for_idle())
            self.assertEqual(dialog.preview_request.bom_placement, position)
            self.assertIn(text, dialog.details_label.text())
            self.assertEqual("（自动）" in dialog.details_label.text(), position == "auto")

    def test_smt_resume_locks_auto_export_to_generated_position(self):
        class Service(_PreviewMockService):
            def run(self, request):
                return replace(super().run(request), resolved_bom_placement="right")

        service = Service(frame_variant="smt")
        progress = {}
        win = MakeDwgSmtWindow(service, progress=progress)
        self.addCleanup(win.close)
        win._select_all_visible()
        win._apply_bom(self.bom)
        self.assertIn("BOM 自动", win.layout_summary.text())
        win._on_confirm()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._resolved_bom_placement, "right")
        win.close()
        resumed = MakeDwgSmtWindow(service, progress=progress)
        self.addCleanup(resumed.close)
        self.assertEqual(resumed._generated_options.bom_placement, "auto")
        resumed.dir_card.path_input.setText(self.tmp.name)
        with patch.object(service, "export_dwg", wraps=service.export_dwg) as export:
            resumed._on_export_dwg()
            self.assertTrue(resumed.wait_for_idle())
            self.assertEqual(export.call_args.args[0].bom_placement, "right")
        self.assertNotIn("BOM", resumed.layout_summary.text())


class MakeDwgPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        self.preview = MakeDwgLayoutPreview(
            ok=True, width=340, height=60, outline_width=90, outline_height=50,
            cells=tuple(MakeDwgPreviewCell(str(i), 120 * i, 0, 100, 60,
                                           mirrored=i == 1, outline_x=2 * i, outline_y=i)
                        for i in range(3)),
            outline_segments=((0.1, 0.2, 0.8, 0.5), (0.8, 0.5, 0.1, 0.7)),
        )
        self.canvas = makedwg_preview._LayoutPreviewCanvas(self.preview)
        self.addCleanup(self.canvas.close)
        self.canvas.resize(600, 360)

    def render(self):
        image = QImage(self.canvas.size(), QImage.Format_ARGB32)
        image.fill(0)
        self.canvas.render(image)
        return image

    def test_only_two_orientations_cached_and_resize_replaces_geometry(self):
        with patch.object(makedwg_preview, "_outline_point", wraps=makedwg_preview._outline_point) as point:
            initial = self.render()
            self.assertEqual(point.call_count, 8)
            self.assertEqual(self.render(), initial)
            self.assertEqual(point.call_count, 8)
            self.canvas.resize(810, 410)
            larger = self.render()
            self.assertEqual(point.call_count, 16)
            self.assertEqual(self.render(), larger)
            self.assertEqual(point.call_count, 16)
            self.canvas.resize(600, 360)
            self.assertEqual(self.render(), initial)
            self.assertEqual(point.call_count, 24)

    def test_same_size_refresh_rebuilds_mirror_then_rotation_and_handles_rectangle(self):
        initial = self.render()
        for mirrored, mode, expected in (
            (False, "mirror", ((0.1, 0.2), (0.8, 0.1), (0.9, 0.8), (0.2, 0.9))),
            (True, "mirror", ((0.9, 0.2), (0.8, 0.9), (0.1, 0.8), (0.2, 0.1))),
            (True, "y_mirror", ((0.1, 0.8), (0.2, 0.1), (0.9, 0.2), (0.8, 0.9))),
        ):
            for angle, (x, y) in zip((0, 90, 180, 270), expected):
                with self.subTest(mirrored=mirrored, mode=mode, angle=angle):
                    self.canvas.set_preview(replace(self.preview, rotation_deg=angle, mirror_mode=mode))
                    self.render()
                    start = self.canvas._outline_lines[mirrored][0].p1()
                    self.assertAlmostEqual(start.x(), self.canvas._outline_size.width() * x)
                    self.assertAlmostEqual(start.y(), self.canvas._outline_size.height() * y)
        self.canvas.set_preview(replace(self.preview, outline_segments=()))
        self.assertNotEqual(self.render(), initial)
        self.assertFalse(self.canvas._outline_lines)
        self.canvas.set_preview(self.preview)
        self.assertEqual(self.render(), initial)

    def test_canvas_wheel_zoom_and_double_click_reset(self):
        initial = self.render()
        self.assertEqual(self.canvas.zoom_factor, 1.0)
        center = QPointF(self.canvas.rect().center())
        wheel_in = QWheelEvent(
            center, center, QPoint(0, 0), QPoint(0, 120),
            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False,
        )
        self.canvas.wheelEvent(wheel_in)
        self.assertGreater(self.canvas.zoom_factor, 1.0)
        self.assertNotEqual(self.render(), initial)

        dbl = QMouseEvent(
            QMouseEvent.MouseButtonDblClick, center, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier,
        )
        self.canvas.mouseDoubleClickEvent(dbl)
        self.assertEqual(self.canvas.zoom_factor, 1.0)
        self.assertEqual(self.render(), initial)
