"""纸扇换肤的交互、动效和工作台预览回归。"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QAbstractAnimation, QPoint, Qt, QVariantAnimation
from PyQt5.QtTest import QTest

from tests.temp_paths import temp_dir
from xytd_cam.ui.theme.liquid_theme import get_theme_manager, load_persisted_theme_spec
from xytd_cam.ui.theme.theme_palette import (
    PRESET_CUSTOM, SURFACE_WARM, THEME_DARK, THEME_PRESETS, ThemeSpec, normalize_theme_spec,
)
from xytd_cam.ui.theme.tokens import DOCK_EXPANDED_WIDTH
from xytd_cam.ui.theme.window_effects import get_performance_mode, set_performance_mode
from xytd_cam.ui.widgets.theme_dialog import ThemeSettingsDialog
from xytd_cam.ui.widgets.theme_fan import FAN_COLORS, ThemeFan
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class ThemeFanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        folder = temp_dir()
        self.addCleanup(folder.cleanup)
        self.prefs = Path(folder.name) / "dock_prefs.json"
        self.enterContext(mock.patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self.prefs)}))
        self.manager = get_theme_manager()
        self.addCleanup(self.manager.apply_theme_spec, self.manager.current_spec, persist=False)
        self.addCleanup(set_performance_mode, get_performance_mode())
        self.manager.apply_theme_spec(ThemeSpec(), persist=False)
        set_performance_mode(False)
        self.enterContext(mock.patch("xytd_cam.ui.theme.window_effects._query_reduced_motion_win32", return_value=False))
        self.enterContext(mock.patch("xytd_cam.ui.theme.window_effects._REDUCED_MOTION_CACHE", None))
        self.dialog = dlg = ThemeSettingsDialog()
        self.addCleanup(self.app.processEvents)
        self.addCleanup(dlg.deleteLater)
        self.addCleanup(dlg.close)
        dlg.resize(870, 666)
        dlg.show()
        self.app.processEvents()
        self.fan = dlg.fan

    def test_all_swatches_update_the_preview_and_cancel_restores_without_saving(self):
        dlg = self.dialog
        self.assertEqual(dlg.preview.width(), DOCK_EXPANDED_WIDTH)
        self.assertEqual(dlg.preview.focusPolicy(), Qt.NoFocus)
        self.assertGreater(dlg.preview.x(), dlg.settings.geometry().right())
        self.assertEqual(dlg.scroll.verticalScrollBar().maximum(), 0)
        self.assertEqual(len(FAN_COLORS), 7)
        self.assertEqual({accent for _, accent in FAN_COLORS},
                         {preset.accent for preset in THEME_PRESETS} | {"#0F766E", "#BE185D"})
        dlg.mode_segment.setCurrentData(THEME_DARK)
        dlg.surface_segment.setCurrentData(SURFACE_WARM)
        self.fan.finish_motion()
        for index, (label, accent) in enumerate(FAN_COLORS):
            with self.subTest(label=label):
                point = self.fan.swatch_center(index)
                self.assertEqual(self.fan.color_at(point), accent)
                before = dlg.preview.grab().toImage()
                QTest.mouseClick(self.fan, Qt.LeftButton, pos=point)
                self.fan.finish_motion()
                expected = normalize_theme_spec(THEME_DARK, preset=PRESET_CUSTOM, accent=accent, surface=SURFACE_WARM)
                self.assertEqual(self.manager.current_spec, expected)
                self.assertEqual(dlg.preview.spec, expected)
                self.assertNotEqual(before, dlg.preview.grab().toImage())
                self.assertEqual(dlg.color_name.text(), label)
                self.assertEqual(dlg.hex_input.text(), accent)
                self.assertIn(label, dlg.summary_badge.text())
        QTest.keyClick(dlg, Qt.Key_Escape)
        self.assertEqual(self.manager.current_spec, ThemeSpec())
        self.assertFalse(self.prefs.exists())

    def test_fold_reversal_and_selection_continue_from_intermediate_frame(self):
        fan = self.fan
        fan.finish_motion()
        initial = fan.swatch_center(0)
        pin = fan.pivot_center()
        self.assertEqual(fan.color_at(pin), "")
        QTest.mouseClick(fan, Qt.LeftButton, pos=pin)
        self.assertFalse(fan.is_expanded())
        spread = self._running_animation(fan._spread_track)
        spread.setCurrentTime(spread.duration() // 3)
        middle = fan.swatch_center(0)
        self.assertGreater(middle.x(), initial.x())
        self.assertLess(middle.x(), pin.x())
        QTest.mouseClick(fan, Qt.LeftButton, pos=pin)
        self.assertTrue(fan.is_expanded())
        self.assertEqual(fan.swatch_center(0), middle)
        fan.finish_motion()
        self.assertEqual(fan.swatch_center(0), initial)
        QTest.mouseClick(fan, Qt.LeftButton, pos=initial)
        lift = self._running_animation(fan._lift_track)
        lift.setCurrentTime(lift.duration() // 2)
        frame = fan.grab().toImage()
        fan.finish_motion()
        self.assertNotEqual(frame, fan.grab().toImage())
        self.assertEqual(self.dialog.preview.spec.accent, FAN_COLORS[0][1])

    def test_system_reduced_motion(self):
        fan = self.fan
        fan.finish_motion()
        full = fan.swatch_center(0)
        with mock.patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            fan.set_expanded(False)
            self.assertEqual(fan.swatch_center(0), fan.swatch_center(6))
            fan.set_expanded(True)
            self.assertEqual(fan.swatch_center(0), full)
            fan.set_accent(FAN_COLORS[0][1])
            self.assertFalse(fan._lift_track.running(fan))
            self.assertFalse(fan._spread_track.running(fan))

    def test_first_show_spreads_from_a_single_stack(self):
        fan = ThemeFan(self.dialog)
        fan.resize(fan.sizeHint())
        fan.show()
        self.assertTrue(fan._spread_track.running(fan))
        self.assertEqual(fan.swatch_center(0), fan.swatch_center(6))
        fan.finish_motion()
        self.assertLess(fan.swatch_center(0).x(), fan.swatch_center(6).x())
        fan.hide()
        fan.show()
        self.assertFalse(fan._spread_track.running(fan))

    def _running_animation(self, track):
        # 指针落在转轴上时，悬停高光与扇面收展可以同时播放。
        self.assertTrue(track.running(self.fan))
        return track.animation(self.fan)

    def test_motion_switch_finishes_in_flight_fold_and_keyboard_reopens(self):
        fan = self.fan
        fan.finish_motion()
        QTest.keyClick(fan, Qt.Key_Space)
        self._running_animation(fan._spread_track)
        self.dialog.perf_mode_row._trigger_toggle()
        self.assertFalse(fan.is_expanded())
        self.assertEqual(fan.swatch_center(0), fan.swatch_center(6))
        self.assertEqual(fan.color_at(fan.swatch_center(0)), "")
        self.assertEqual(self.manager.current_spec, ThemeSpec())
        QTest.keyClick(fan, Qt.Key_Left)
        self.assertTrue(fan.is_expanded())
        self.assertEqual(self.manager.current_spec.accent, FAN_COLORS[1][1])
        for anim in fan.findChildren(QVariantAnimation):
            self.assertEqual(anim.state(), QAbstractAnimation.Stopped)

    def test_custom_input_navigation_and_persistence(self):
        dlg = self.dialog
        dlg.hex_input.setFocus()
        dlg.hex_input.selectAll()
        QTest.keyClicks(dlg.hex_input, "3456ab")
        self.assertEqual(dlg.preview.spec.accent, "#3456AB")
        self.assertEqual(dlg.color_name.text(), "自定义")
        dlg.btn_prev.click()
        self.assertEqual(dlg.preview.spec.accent, FAN_COLORS[-1][1])
        dlg.btn_next.click()
        self.assertEqual(dlg.preview.spec.accent, FAN_COLORS[0][1])
        self.assertEqual(dlg.preview.spec.preset, PRESET_CUSTOM)
        self.assertEqual(dlg.hex_input.text(), FAN_COLORS[0][1])
        dlg.btn_ok.click()
        self.assertEqual(dlg.saved_spec, dlg.preview.spec)
        self.assertEqual(load_persisted_theme_spec(), dlg.saved_spec)

    def test_drag_off_a_swatch_or_clicking_empty_space_does_not_pick(self):
        fan = self.fan
        fan.finish_motion()
        blank = QPoint(2, 2)
        QTest.mousePress(fan, Qt.LeftButton, pos=fan.swatch_center(0))
        QTest.mouseRelease(fan, Qt.LeftButton, pos=blank)
        QTest.mouseClick(fan, Qt.LeftButton, pos=blank)
        self.assertEqual(self.manager.current_spec, ThemeSpec())
