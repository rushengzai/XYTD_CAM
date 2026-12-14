"""Liquid Theme Reveal（液体主题切换）几何引擎、控制器与全窗体双主题测试。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from xytd_cam.ui.align_frame_window import AlignFrameWindow, _PreviewAlignFrameService
from xytd_cam.ui.delete_dup_hole_window import DeleteDupHoleWindow, _PreviewDeleteDupHoleService
from xytd_cam.ui.dock_window import DockWindow, _PreviewDockService
from xytd_cam.ui.endhole_window import EndholeWindow, _PreviewEndholeService
from xytd_cam.ui.gold_area_window import GoldAreaWindow, _PreviewGoldAreaService
from xytd_cam.ui.line_check_window import LineCheckWindow, _PreviewLineCheckService
from xytd_cam.ui.liquid_theme import (
    LiquidGeometryEngine,
    LiquidRevealConfig,
    LiquidThemeController,
    SoftWaterSoundAdapter,
    get_theme_manager,
    load_persisted_theme,
    save_persisted_theme,
)
from xytd_cam.ui.makedwg_window import MakeDwgWindow, _PreviewMockService
from xytd_cam.ui.netlist_compare_window import NetlistCompareWindow, _PreviewNetlistCompareService
from xytd_cam.ui.output_drl_window import OutputDrlWindow, _PreviewOutputDrlService
from xytd_cam.ui.output_dxf_window import OutputDxfWindow, _PreviewOutputDxfService
from xytd_cam.ui.output_gerber_window import OutputGerberWindow, _PreviewOutputGerberService
from xytd_cam.ui.slot_add_one_window import SlotAddOneWindow, _PreviewSlotAddOneService
from xytd_cam.ui.stretch_edge_window import StretchEdgeWindow, _PreviewStretchEdgeService
from xytd_cam.ui.tokens import (
    COLORS,
    DARK_COLORS,
    LIGHT_COLORS,
    THEME_DARK,
    THEME_LIGHT,
    build_app_stylesheet,
    get_active_theme,
)
from xytd_cam.ui.window_utils import ensure_qss_arrow_icons, ensure_qt_app, render_vector_pixmap


class _FakeSoundAdapter:
    def __init__(self) -> None:
        self.calls = []

    def play_reveal(self, from_theme: str, to_theme: str, volume: float) -> None:
        self.calls.append((from_theme, to_theme, volume))


class LiquidGeometryEngineTests(unittest.TestCase):
    def test_four_stages_stream_splash_wave_and_full_cover(self) -> None:
        w, h, ox, oy = 300.0, 680.0, 150.0, 40.0

        # 阶段 1：细长液柱从按钮下方流出，带摆动、粗细变化与分离液滴
        s1 = LiquidGeometryEngine.compute_state(w, h, ox, oy, 0.18)
        self.assertFalse(s1.fully_covered)
        self.assertGreaterEqual(len(s1.stream_left), 10)
        self.assertEqual(len(s1.stream_left), len(s1.stream_right))
        widths = [r[0] - l[0] for l, r in zip(s1.stream_left, s1.stream_right)]
        self.assertGreater(max(widths) - min(widths), 1.0)
        self.assertTrue(any(d.kind == "detached" for d in s1.droplets))
        self.assertEqual(len(s1.wave_points), 0)

        # 阶段 2：触底产生飞溅皇冠、抛物线小液滴与底部局部涟漪
        s2 = LiquidGeometryEngine.compute_state(w, h, ox, oy, 0.36)
        self.assertGreater(len(s2.splash_lobes), 0)
        self.assertTrue(any(d.kind == "splash" for d in s2.droplets))
        self.assertGreater(len(s2.wave_points), 10)

        # 阶段 3/4：底部波浪液面持续起伏并上涨
        s3 = LiquidGeometryEngine.compute_state(w, h, ox, oy, 0.62)
        wave_ys = [pt[1] for pt in s3.wave_points]
        self.assertGreater(max(wave_ys) - min(wave_ys), 4.0)
        self.assertLess(s3.wave_mean_y, h * 0.8)
        self.assertGreater(s3.wave_mean_y, h * 0.15)
        p3 = LiquidGeometryEngine.build_clip_path(s3)
        self.assertFalse(p3.isEmpty())

        # 阶段 4 完成：完全覆盖视口矩形
        s4 = LiquidGeometryEngine.compute_state(w, h, ox, oy, 0.99)
        self.assertTrue(s4.fully_covered)
        p4 = LiquidGeometryEngine.build_clip_path(s4)
        self.assertTrue(p4.contains(QPointF(1.0, 1.0)))
        self.assertTrue(p4.contains(QPointF(w - 1.0, h - 1.0)))
        self.assertEqual(p4.boundingRect(), QRectF(0.0, 0.0, w, h))

    def test_sound_adapter_synthesizes_valid_wav(self) -> None:
        adapter = SoftWaterSoundAdapter()
        wav_dark = adapter._synthesize_wav(THEME_DARK, 0.4)
        wav_light = adapter._synthesize_wav(THEME_LIGHT, 0.4)
        self.assertTrue(wav_dark.startswith(b"RIFF"))
        self.assertIn(b"WAVE", wav_dark[:16])
        self.assertNotEqual(wav_dark, wav_light)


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
        self.assertEqual(get_active_theme(), THEME_LIGHT)
        self.assertEqual(COLORS.bg_canvas, LIGHT_COLORS.bg_canvas)
        get_theme_manager().apply_theme(THEME_DARK, persist=False)
        self.assertEqual(COLORS.bg_canvas, DARK_COLORS.bg_canvas)
        self.assertIn(DARK_COLORS.bg_canvas, build_app_stylesheet(1.0, theme=THEME_DARK))

        moon = render_vector_pixmap("moon", 16)
        sun = render_vector_pixmap("sun", 16)
        self.assertFalse(moon.isNull())
        self.assertFalse(sun.isNull())

        light_arrows = ensure_qss_arrow_icons(THEME_LIGHT)
        dark_arrows = ensure_qss_arrow_icons(THEME_DARK)
        self.assertTrue(light_arrows and dark_arrows)
        self.assertNotEqual(light_arrows["down"], dark_arrows["down"])

    def test_persistence_preserves_other_dock_prefs_and_restores_on_boot(self) -> None:
        self._prefs_path.write_text(
            '{"dock_side": "left", "recent_tools": ["makedwg"]}',
            encoding="utf-8",
        )
        save_persisted_theme(THEME_DARK)
        self.assertEqual(load_persisted_theme(), THEME_DARK)
        saved_text = self._prefs_path.read_text(encoding="utf-8")
        self.assertIn('"dock_side": "left"', saved_text)
        self.assertIn('"makedwg"', saved_text)

        # 模拟重启首屏恢复
        get_theme_manager().apply_theme(THEME_LIGHT, persist=False)
        restored = get_theme_manager().init_app_theme(self.app, force_reload=True)
        self.assertEqual(restored, THEME_DARK)
        self.assertEqual(COLORS.bg_canvas, DARK_COLORS.bg_canvas)

    def test_standalone_controller_interrupt_resize_reduced_motion_and_sound(self) -> None:
        host = QWidget()
        host.resize(320, 480)
        layout = QVBoxLayout(host)
        lbl = QLabel("Independent Host", host)
        layout.addWidget(lbl)
        host.show()
        QApplication.processEvents()

        applied = []
        changed = []
        sound = _FakeSoundAdapter()
        ctrl = LiquidThemeController(
            host,
            initial_theme=THEME_LIGHT,
            config=LiquidRevealConfig(
                duration_ms=900,
                reduced_motion=False,
                sound_enabled=True,
                sound_volume=0.5,
            ),
            apply_theme_fn=lambda t: applied.append(t),
            on_theme_change=lambda t: changed.append(t),
            sound_adapter=sound,
        )

        # 1. 浅 -> 深，进入动画态且遮罩不进入焦点链
        ctrl.toggle(origin_pos=QPointF(200.0, 28.0))
        self.assertTrue(ctrl.is_animating)
        self.assertEqual(ctrl.theme, THEME_DARK)
        self.assertIsNotNone(ctrl._overlay)
        self.assertEqual(ctrl._overlay.focusPolicy(), Qt.NoFocus)
        self.assertTrue(ctrl._overlay.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(sound.calls, [(THEME_LIGHT, THEME_DARK, 0.5)])

        # 2. 中途 45% 再次点击（重复点击反向打断），保持平滑不崩溃、状态一致
        ctrl.set_progress_for_preview(0.45)
        ctrl.toggle(origin_pos=QPointF(200.0, 28.0))
        self.assertTrue(ctrl.is_animating)
        self.assertEqual(ctrl.theme, THEME_LIGHT)

        # 3. 窗口缩放立即安全中止并移除临时遮罩
        host.resize(360, 520)
        QApplication.processEvents()
        self.assertFalse(ctrl.is_animating)
        self.assertIsNone(ctrl._overlay)

        # 4. 减弱动态效果直接降级切换，不创建遮罩
        ctrl.set_config(LiquidRevealConfig(duration_ms=900, reduced_motion=True, sound_enabled=False))
        ctrl.toggle()
        self.assertFalse(ctrl.is_animating)
        self.assertEqual(ctrl.theme, THEME_DARK)
        self.assertIsNone(ctrl._overlay)
        self.assertEqual(applied[-1], THEME_DARK)
        self.assertEqual(changed[-1], THEME_DARK)

        ctrl.cleanup()
        host.close()

    def test_dock_liquid_toggle_preserves_state_and_syncs_open_subwindows(self) -> None:
        dock = DockWindow(_PreviewDockService(), preview_mode=True)
        w = dock.widget
        w.show()
        QApplication.processEvents()

        # 设置搜索关键词，验证液体切换后完整保留业务状态
        w.search_input.setText("gbr")
        QApplication.processEvents()

        # 打开代表性子窗体（含全部列表类窗体），验证主题切换同步与深色构造无报错
        sub_windows = (
            OutputGerberWindow(_PreviewOutputGerberService(), parent=w),
            OutputDxfWindow(_PreviewOutputDxfService(), parent=w),
            OutputDrlWindow(_PreviewOutputDrlService(), parent=w),
            MakeDwgWindow(_PreviewMockService(), parent=w),
            StretchEdgeWindow(_PreviewStretchEdgeService(), parent=w),
            AlignFrameWindow(_PreviewAlignFrameService(), parent=w),
            EndholeWindow(_PreviewEndholeService(), parent=w),
            GoldAreaWindow(_PreviewGoldAreaService(), parent=w),
            SlotAddOneWindow(_PreviewSlotAddOneService(), parent=w),
            DeleteDupHoleWindow(_PreviewDeleteDupHoleService(), parent=w),
            LineCheckWindow(_PreviewLineCheckService(), parent=w),
            NetlistCompareWindow(_PreviewNetlistCompareService(), parent=w),
        )

        w._liquid_controller.set_config(LiquidRevealConfig(duration_ms=800, reduced_motion=False))
        w.btn_theme.click()
        self.assertEqual(get_active_theme(), THEME_DARK)
        self.assertEqual(w.search_input.text(), "gbr")
        self.assertTrue(w._liquid_controller.is_animating)
        self.assertEqual(load_persisted_theme(), THEME_DARK)
        # 防回归：确认双层快照包含真实子控件像素（非纯色空画布）
        ov = w._liquid_controller._overlay
        self.assertIsNotNone(ov)
        before_img = ov._before.toImage()
        after_img = ov._after.toImage()
        before_colors = {before_img.pixel(x, y) for x in range(8, before_img.width(), 16) for y in range(8, before_img.height(), 16)}
        after_colors = {after_img.pixel(x, y) for x in range(8, after_img.width(), 16) for y in range(8, after_img.height(), 16)}
        self.assertGreater(len(before_colors), 3)
        self.assertGreater(len(after_colors), 3)
        self.assertNotEqual(before_colors, after_colors)

        # 折叠窄条自动安全中止动画，无残留遮罩
        w._set_collapsed(True)
        self.assertFalse(w._liquid_controller.is_animating)
        self.assertIsNone(w._liquid_controller._overlay)

        # 展开后在深色下反向切换回浅色
        w._set_collapsed(False)
        w.btn_theme.click()
        self.assertEqual(get_active_theme(), THEME_LIGHT)
        self.assertEqual(w.search_input.text(), "gbr")
        w._liquid_controller.cancel_and_commit()

        for win in sub_windows:
            if hasattr(win.dialog, "wait_for_idle"):
                win.dialog.wait_for_idle()
            win.dialog.close()
        w.close()


if __name__ == "__main__":
    unittest.main()
