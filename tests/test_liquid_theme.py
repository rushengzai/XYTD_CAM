"""Liquid Theme Reveal（液体主题切换）几何引擎、控制器与全窗体双主题测试。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from xytd_cam.ui.dock_window import DockWindow
from xytd_cam.ui.liquid_theme import (
    LiquidGeometryEngine, LiquidRevealConfig, LiquidThemeController, get_theme_manager,
    load_persisted_theme, save_persisted_theme,
)
from xytd_cam.ui.preview import _PreviewDockService
from xytd_cam.ui.tokens import (
    COLORS, DARK_COLORS, LIGHT_COLORS, THEME_DARK, THEME_LIGHT, build_app_stylesheet, get_active_theme,
)
from xytd_cam.ui.window_utils import ensure_qss_arrow_icons, ensure_qt_app, render_vector_pixmap


class LiquidGeometryEngineTests(unittest.TestCase):
    def test_four_stages_stream_splash_wave_and_full_cover(self) -> None:
        w, h, ox, oy = 300.0, 680.0, 150.0, 40.0
        s1 = LiquidGeometryEngine.compute_state(w, h, ox, oy, 0.18)
        self.assertFalse(s1.fully_covered)
        self.assertGreaterEqual(len(s1.stream_left), 10)
        self.assertEqual(len(s1.stream_left), len(s1.stream_right))
        widths = [r[0] - l[0] for l, r in zip(s1.stream_left, s1.stream_right)]
        self.assertGreater(max(widths) - min(widths), 1.0)
        self.assertTrue(any(d.kind == "detached" for d in s1.droplets))
        self.assertEqual(len(s1.wave_points), 0)

        s2 = LiquidGeometryEngine.compute_state(w, h, ox, oy, 0.36)
        self.assertGreater(len(s2.splash_lobes), 0)
        self.assertTrue(any(d.kind == "splash" for d in s2.droplets))
        self.assertGreater(len(s2.wave_points), 10)

        s3 = LiquidGeometryEngine.compute_state(w, h, ox, oy, 0.62)
        wave_ys = [pt[1] for pt in s3.wave_points]
        self.assertGreater(max(wave_ys) - min(wave_ys), 4.0)
        self.assertTrue(h * 0.15 < s3.wave_mean_y < h * 0.8)
        self.assertFalse(LiquidGeometryEngine.build_clip_path(s3).isEmpty())

        s4 = LiquidGeometryEngine.compute_state(w, h, ox, oy, 0.99)
        self.assertTrue(s4.fully_covered)
        p4 = LiquidGeometryEngine.build_clip_path(s4)
        self.assertTrue(p4.contains(QPointF(1.0, 1.0)) and p4.contains(QPointF(w - 1.0, h - 1.0)))
        self.assertEqual(p4.boundingRect(), QRectF(0.0, 0.0, w, h))


class LiquidThemeControllerAndIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prefs_path = Path(self._tmpdir.name) / "dock_prefs.json"
        self._env_patch = mock.patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self._prefs_path)})
        self._env_patch.start()
        get_theme_manager().apply_theme(THEME_LIGHT, persist=False)

    def tearDown(self) -> None:
        get_theme_manager().apply_theme(THEME_LIGHT, persist=False)
        self._env_patch.stop()
        self._tmpdir.cleanup()

    def test_tokens_proxy_and_vector_icons(self) -> None:
        self.assertEqual((get_active_theme(), COLORS.bg_canvas), (THEME_LIGHT, LIGHT_COLORS.bg_canvas))
        get_theme_manager().apply_theme(THEME_DARK, persist=False)
        self.assertEqual(COLORS.bg_canvas, DARK_COLORS.bg_canvas)
        self.assertIn(DARK_COLORS.bg_canvas, build_app_stylesheet(1.0, theme=THEME_DARK))
        self.assertFalse(render_vector_pixmap("moon", 16).isNull() or render_vector_pixmap("sun", 16).isNull())
        la, da = ensure_qss_arrow_icons(THEME_LIGHT), ensure_qss_arrow_icons(THEME_DARK)
        self.assertTrue(la and da and la["down"] != da["down"])

    def test_persistence_preserves_other_dock_prefs_and_restores_on_boot(self) -> None:
        self._prefs_path.write_text('{"dock_side": "left", "recent_tools": ["makedwg"]}', encoding="utf-8")
        save_persisted_theme(THEME_DARK)
        self.assertEqual(load_persisted_theme(), THEME_DARK)
        saved = self._prefs_path.read_text(encoding="utf-8")
        self.assertIn('"dock_side": "left"', saved)
        self.assertIn('"makedwg"', saved)
        get_theme_manager().apply_theme(THEME_LIGHT, persist=False)
        self.assertEqual(get_theme_manager().init_app_theme(self.app, force_reload=True), THEME_DARK)
        self.assertEqual(COLORS.bg_canvas, DARK_COLORS.bg_canvas)

    def test_standalone_controller_interrupt_resize_reduced_motion(self) -> None:
        host = QWidget()
        host.resize(320, 480)
        QVBoxLayout(host).addWidget(QLabel("Independent Host", host))
        host.show()
        QApplication.processEvents()
        applied, changed = [], []
        ctrl = LiquidThemeController(
            host, initial_theme=THEME_LIGHT, config=LiquidRevealConfig(duration_ms=900, reduced_motion=False),
            apply_theme_fn=applied.append, on_theme_change=changed.append,
        )
        ctrl.toggle(origin_pos=QPointF(200.0, 28.0))
        self.assertTrue(ctrl.is_animating and ctrl.theme == THEME_DARK and ctrl._overlay is not None)
        self.assertEqual(ctrl._overlay.focusPolicy(), Qt.NoFocus)
        self.assertTrue(ctrl._overlay.testAttribute(Qt.WA_TransparentForMouseEvents))

        ctrl.set_progress_for_preview(0.45)
        ctrl.toggle(origin_pos=QPointF(200.0, 28.0))
        self.assertTrue(ctrl.is_animating and ctrl.theme == THEME_LIGHT)

        host.resize(360, 520)
        QApplication.processEvents()
        self.assertFalse(ctrl.is_animating)
        self.assertIsNone(ctrl._overlay)

        ctrl.set_config(LiquidRevealConfig(duration_ms=900, reduced_motion=True))
        ctrl.toggle()
        self.assertFalse(ctrl.is_animating)
        self.assertIsNone(ctrl._overlay)
        self.assertEqual((ctrl.theme, applied[-1], changed[-1]), (THEME_DARK, THEME_DARK, THEME_DARK))
        ctrl.cleanup()
        host.close()

    def test_dock_liquid_toggle_preserves_state_and_syncs_open_subwindows(self) -> None:
        dsvc = _PreviewDockService()
        w = DockWindow(dsvc, preview_mode=True).widget
        w.show()
        w.search_input.setText("gbr")
        QApplication.processEvents()
        sub_ids = ("output_gerber", "output_dxf", "output_drl", "makedwg", "stretch_edge", "align_frame",
                   "endhole", "gold_area", "slot_add_one", "delete_dup_hole", "line_check", "netlist_compare")
        sub_windows = tuple(DockWindow._window_factory(tid)(dsvc.create_tool_service(tid), parent=w) for tid in sub_ids)
        w._liquid_controller.set_config(LiquidRevealConfig(duration_ms=800, reduced_motion=False))
        w.btn_theme.click()
        self.assertEqual((get_active_theme(), w.search_input.text(), load_persisted_theme()), (THEME_DARK, "gbr", THEME_DARK))
        self.assertTrue(w._liquid_controller.is_animating and w._liquid_controller._overlay is not None)
        ov = w._liquid_controller._overlay
        bi, ai = ov._before.toImage(), ov._after.toImage()
        bc = {bi.pixel(x, y) for x in range(8, bi.width(), 16) for y in range(8, bi.height(), 16)}
        ac = {ai.pixel(x, y) for x in range(8, ai.width(), 16) for y in range(8, ai.height(), 16)}
        self.assertTrue(len(bc) > 3 and len(ac) > 3 and bc != ac)

        w._set_collapsed(True)
        self.assertFalse(w._liquid_controller.is_animating)
        self.assertIsNone(w._liquid_controller._overlay)
        w._set_collapsed(False)
        w.btn_theme.click()
        self.assertEqual((get_active_theme(), w.search_input.text()), (THEME_LIGHT, "gbr"))
        w._liquid_controller.cancel_and_commit()

        for win in sub_windows:
            hasattr(win.dialog, "wait_for_idle") and win.dialog.wait_for_idle()
            win.dialog.close()
        w.close()
        w.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    unittest.main()
