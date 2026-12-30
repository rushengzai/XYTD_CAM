"""Phase 4 低配精简动效模式全局开关专项单元测试。"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtWidgets import QApplication, QLabel, QScrollArea, QVBoxLayout, QWidget

from xytd_cam.core.step_naming import load_performance_mode, save_performance_mode
from xytd_cam.ui.theme import window_effects
from xytd_cam.ui.theme.liquid_theme import LiquidRevealConfig, LiquidThemeController, get_theme_manager
from xytd_cam.ui.widgets.theme_dialog import ThemeSettingsDialog
from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT, ThemeSpec
from xytd_cam.ui.theme.window_effects import (
    CollapsibleReveal,
    get_performance_mode,
    install_smooth_scroll,
    is_reduced_motion_enabled,
    motion_duration,
    set_performance_mode,
    shake_widget,
)
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir


class Phase4PerformanceModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._tmpdir = temp_dir()
        self._prefs_path = Path(self._tmpdir.name) / "dock_prefs.json"
        self._env_patch = mock.patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self._prefs_path)})
        self._env_patch.start()
        self._widgets = []
        self._mgr = get_theme_manager()
        self._orig_spec = self._mgr.current_spec
        if self._orig_spec != ThemeSpec():
            self._mgr.apply_theme_spec(ThemeSpec(), persist=False)
        window_effects._reset_reduced_motion_cache()

    def tearDown(self) -> None:
        for w in reversed(self._widgets):
            try:
                w.close()
                w.deleteLater()
            except RuntimeError:
                pass
        self._app.processEvents()
        window_effects._reset_reduced_motion_cache()
        if self._mgr.current_spec != self._orig_spec:
            self._mgr.apply_theme_spec(self._orig_spec, persist=False)
        self._env_patch.stop()
        self._tmpdir.cleanup()

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def test_prefs_roundtrip_default_false_and_preserves_other_keys(self) -> None:
        self.assertFalse(load_performance_mode())

        self._prefs_path.write_text(
            json.dumps({"dock_side": "left", "theme": "dark", "recent_tools": ["makedwg"]}),
            encoding="utf-8",
        )
        self.assertFalse(load_performance_mode())

        save_performance_mode(True)
        self.assertTrue(load_performance_mode())
        raw = json.loads(self._prefs_path.read_text(encoding="utf-8"))
        self.assertTrue(raw["performance_mode"])
        self.assertEqual(raw["dock_side"], "left")
        self.assertEqual(raw["theme"], "dark")
        self.assertEqual(raw["recent_tools"], ["makedwg"])

        save_performance_mode(False)
        self.assertFalse(load_performance_mode())

        # 非布尔脏值安全回退为 False
        self._prefs_path.write_text('{"performance_mode": "true"}', encoding="utf-8")
        self.assertFalse(load_performance_mode())

    def test_performance_mode_overrides_reduced_motion_immediately_and_restores(self) -> None:
        window_effects._reset_reduced_motion_cache()

        # 首次懒加载只读盘一次，后续 O(1) 内存读取
        with mock.patch.object(window_effects, "load_performance_mode", return_value=False) as load_mock:
            self.assertFalse(get_performance_mode())
            self.assertFalse(get_performance_mode())
            self.assertEqual(load_mock.call_count, 1)

        # 即使 Win32 TTL 缓存此前已缓存为 False，开启性能模式仍立即生效
        with mock.patch.object(window_effects, "_query_reduced_motion_win32", return_value=False) as win32_mock:
            self.assertFalse(is_reduced_motion_enabled())
            self.assertGreaterEqual(win32_mock.call_count, 0)

            self.assertTrue(set_performance_mode(True, persist=False))
            self.assertTrue(is_reduced_motion_enabled())
            self.assertEqual(motion_duration(220), 0)

            # 非 Windows 平台也生效
            with mock.patch.object(window_effects.sys, "platform", "linux"):
                self.assertTrue(is_reduced_motion_enabled())

            # 切回 False 后立即恢复原行为
            self.assertFalse(set_performance_mode(False, persist=False))
            self.assertFalse(is_reduced_motion_enabled())
            self.assertGreater(motion_duration(220), 0)

        # shake_widget 在开启时静默跳过，不挂动画
        box = self._track(QWidget())
        box.resize(120, 40)
        box.show()
        self._app.processEvents()
        set_performance_mode(True, persist=False)
        shake_widget(box)
        self.assertIsNone(box.property("_xytd_shake_anim"))

    def test_liquid_theme_zero_grab_direct_switch_under_performance_mode(self) -> None:
        host = self._track(QWidget())
        host.resize(320, 420)
        QVBoxLayout(host).addWidget(QLabel("Perf Host", host))
        host.show()
        self._app.processEvents()

        applied = []
        ctrl = LiquidThemeController(
            host,
            initial_theme=THEME_LIGHT,
            config=LiquidRevealConfig(duration_ms=820, reduced_motion=False),
            apply_theme_fn=applied.append,
        )
        self.addCleanup(ctrl.cleanup)

        # 开启性能模式：即使 config.reduced_motion=False 也零抓拍直切、零遮罩
        set_performance_mode(True, persist=False)
        with mock.patch.object(host, "grab", wraps=host.grab) as grab_mock:
            ctrl.toggle(origin_pos=QPointF(160.0, 24.0))
            self.assertEqual(ctrl.theme, THEME_DARK)
            self.assertEqual(applied[-1], THEME_DARK)
            self.assertFalse(ctrl.is_animating)
            self.assertIsNone(ctrl._overlay)
            self.assertEqual(grab_mock.call_count, 0)

        # 关闭性能模式：显式 reduced_motion=False 恢复液体揭示动画
        set_performance_mode(False, persist=False)
        ctrl.toggle(origin_pos=QPointF(160.0, 24.0))
        self.assertTrue(ctrl.is_animating)
        self.assertIsNotNone(ctrl._overlay)
        ctrl.cancel_and_commit()

    def test_collapsible_reveal_and_smooth_scroll_snap_zero_frame(self) -> None:
        set_performance_mode(True, persist=False)

        # CollapsibleReveal 展开与收起均零定时帧动画、收起零抓拍
        parent = self._track(QWidget())
        parent.resize(320, 240)
        lay = QVBoxLayout(parent)
        child = QLabel("抽屉内容\n第二行", parent)
        child.setFixedHeight(64)
        reveal = CollapsibleReveal(child, parent)
        lay.addWidget(reveal)
        parent.show()
        self._app.processEvents()

        reveal.set_revealed(True, animate=True)
        self.assertTrue(reveal.is_revealed())
        self.assertFalse(reveal.is_animating)
        self.assertTrue(reveal.isVisible())
        self.assertGreaterEqual(reveal.height(), 64)

        with mock.patch.object(child, "grab", wraps=child.grab) as child_grab:
            reveal.set_revealed(False, animate=True)
            self.assertFalse(reveal.is_revealed())
            self.assertFalse(reveal.is_animating)
            self.assertFalse(reveal.isVisible())
            self.assertEqual(reveal.height(), 0)
            self.assertIsNone(reveal._exit_snapshot)
            self.assertEqual(child_grab.call_count, 0)

        # _SmoothScrollFilter 滚轮一步到位、定时器保持静止
        area = self._track(QScrollArea())
        area.resize(260, 120)
        content = QWidget()
        content.setFixedSize(240, 800)
        area.setWidget(content)
        install_smooth_scroll(area, step_px=44)
        area.show()
        self._app.processEvents()

        filt = area.property("_xytd_smooth_scroll")
        self.assertIsNotNone(filt)
        bar = area.verticalScrollBar()
        self.assertEqual(bar.value(), 0)

        ev = QWheelEvent(
            QPointF(60.0, 60.0),
            QPointF(60.0, 60.0),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.NoButton,
            Qt.NoModifier,
            Qt.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(area.viewport(), ev)
        self.assertEqual(bar.value(), 44)
        self.assertFalse(filt._timer.isActive())

    def test_theme_dialog_performance_mode_live_cancel_reset_and_save(self) -> None:
        self.assertFalse(get_performance_mode())

        # 1. 切换开关即时生效，取消无损还原且不落盘
        dlg = self._track(ThemeSettingsDialog())
        self.assertFalse(dlg.perf_mode_row.is_checked())
        dlg.perf_mode_row._trigger_toggle()
        self.assertTrue(dlg.perf_mode_row.is_checked())
        self.assertTrue(get_performance_mode())
        self.assertFalse(load_performance_mode())

        dlg._on_cancel_restore()
        self.assertFalse(get_performance_mode())
        self.assertFalse(load_performance_mode())

        # 2. 直接关闭弹窗同样无损还原
        dlg_close = self._track(ThemeSettingsDialog())
        dlg_close.perf_mode_row._trigger_toggle()
        self.assertTrue(get_performance_mode())
        dlg_close.close()
        self._app.processEvents()
        self.assertFalse(get_performance_mode())

        # 3. 恢复默认同步复位开关与内存状态，取消仍可还原打开前状态
        save_performance_mode(True)
        window_effects._reset_reduced_motion_cache()
        self.assertTrue(get_performance_mode())
        dlg_reset = self._track(ThemeSettingsDialog())
        self.assertTrue(dlg_reset.perf_mode_row.is_checked())
        dlg_reset._on_reset_default()
        self.assertFalse(dlg_reset.perf_mode_row.is_checked())
        self.assertFalse(get_performance_mode())
        dlg_reset._on_cancel_restore()
        self.assertTrue(get_performance_mode())

        # 4. 保存外观持久化写入，清缓存后重新加载仍为 True
        save_performance_mode(False)
        window_effects._reset_reduced_motion_cache()
        dlg_save = self._track(ThemeSettingsDialog())
        dlg_save.perf_mode_row._trigger_toggle()
        dlg_save._on_save()
        self.assertIsNotNone(dlg_save.saved_spec)
        self.assertTrue(get_performance_mode())
        self.assertTrue(load_performance_mode())

        window_effects._reset_reduced_motion_cache()
        self.assertTrue(get_performance_mode())
        self.assertTrue(is_reduced_motion_enabled())


if __name__ == "__main__":
    unittest.main()
