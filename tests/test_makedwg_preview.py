"""单体图画布的几何缓存和方向回归。"""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QImage, QMouseEvent, QWheelEvent

from xytd_cam.ui.tools import makedwg_preview
from xytd_cam.contracts import MakeDwgLayoutPreview, MakeDwgPreviewCell
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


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
