"""基础高频控件动效升级专项单测（choice_controls / layer_controls / drill_widgets）。"""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPoint, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QPainter, QPixmap
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QWidget

from xytd_cam.ui.widgets.choice_controls import AnimatedSwitch, SegmentedControl, ToggleOptionRow
from xytd_cam.contracts import SlotLayerInfo
from xytd_cam.ui.widgets.drill_widgets import DrillLayerCheckBox, DrillLayerRow
from xytd_cam.ui.tools.drill_resize_rows import _ToolCheckBox
from xytd_cam.ui.tools.fengbian_controls import FengbianLayerCheckBox
from xytd_cam.ui.widgets.layer_controls import LayerSelectRow, _HelpBadge, paint_animated_checkbox
from xytd_cam.ui.theme.tokens import (
    LIGHT_COLORS,
    MOTION,
    THEME_DARK,
    THEME_LIGHT,
    get_active_theme,
    set_active_theme,
)
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class MotionControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def tearDown(self) -> None:
        set_active_theme(THEME_LIGHT)

    def test_animated_switch_interrupt_shortens_duration_and_press_stretch_animates(self) -> None:
        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            sw = AnimatedSwitch(checked=False)
            self.addCleanup(sw.close)
            sw.show()
            QApplication.processEvents()

            # 完整路程使用 MOTION.normal
            sw.set_checked(True, animate=True)
            self.assertEqual(sw._anim.state(), QVariantAnimation.Running)
            full_dur = sw._anim.duration()
            self.assertEqual(full_dur, MOTION.normal)

            # 中途在 0.5 处折返：剩余路程 0.5 -> 时长缩短（90ms < 180ms）
            sw._pos = 0.5
            sw.set_checked(False, animate=True)
            half_dur = sw._anim.duration()
            self.assertLess(half_dur, full_dur)
            self.assertGreaterEqual(half_dur, 85)
            self.assertFalse(sw.grab().isNull())

            # 按住拉伸不再瞬跳，走短时平滑动画
            sw.set_pressed(True)
            self.assertTrue(sw._pressed)
            self.assertEqual(sw._press_anim.state(), QVariantAnimation.Running)
            self.assertGreaterEqual(sw._press_anim.duration(), 50)
            self.assertLessEqual(sw._press_anim.duration(), MOTION.micro)
            sw._press_anim.pause()
            sw._press_anim.setCurrentTime(sw._press_anim.duration() // 2)
            self.assertGreater(sw._press_t, 0.0)
            self.assertLess(sw._press_t, 1.0)
            self.assertFalse(sw.grab().isNull())

            sw.set_pressed(False)
            self.assertFalse(sw._pressed)
            self.assertEqual(sw._press_anim.state(), QVariantAnimation.Running)

    def test_animated_switch_reduced_motion_snaps_immediately(self) -> None:
        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            sw = AnimatedSwitch(checked=False)
            self.addCleanup(sw.close)
            sw.show()
            QApplication.processEvents()

            sw.set_checked(True, animate=True)
            self.assertNotEqual(sw._anim.state(), QVariantAnimation.Running)
            self.assertAlmostEqual(sw._pos, 1.0)

            sw.set_pressed(True)
            self.assertNotEqual(sw._press_anim.state(), QVariantAnimation.Running)
            self.assertAlmostEqual(sw._press_t, 1.0)
            self.assertFalse(sw.grab().isNull())

    def test_segmented_control_adaptive_duration_color_sync_and_clean_finish(self) -> None:
        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            seg = SegmentedControl((("项1", 1), ("项2", 2), ("项3", 3), ("项4", 4)))
            self.addCleanup(seg.close)
            seg.resize(360, 36)
            seg.show()
            QApplication.processEvents()

            # 单格移动约 150ms
            seg.setCurrentIndex(1, animate=True)
            self.assertEqual(seg._buttons[1].property("active"), "true")
            self.assertEqual(seg._buttons[0].property("active"), "false")
            single_dur = seg._slide_anim.duration()
            self.assertGreaterEqual(single_dur, 140)
            self.assertLessEqual(single_dur, 160)

            # 结束归位后清空内联样式零残留
            seg._slide_anim.stop()
            seg._on_slide_finished()
            self.assertTrue(all(btn.styleSheet() == "" for btn in seg._buttons))

            # 重置到 0，跨 3 格到 3：长于单格且 <= 195ms
            seg.setCurrentIndex(0, animate=False)
            seg.setCurrentIndex(3, animate=True)
            multi_dur = seg._slide_anim.duration()
            self.assertGreater(multi_dur, single_dur)
            self.assertLessEqual(multi_dur, 195)

            # 动画中段文字颜色随滑块位置同步，不提前把终点字染满品牌绿
            seg._slide_anim.pause()
            seg._slide_anim.setCurrentTime(seg._slide_anim.duration() // 4)
            self.assertIn("color:", seg._buttons[0].styleSheet())
            self.assertIn("color:", seg._buttons[3].styleSheet())
            self.assertNotEqual(seg._buttons[3].styleSheet(), f"color: {LIGHT_COLORS.brand_fg.lower()};")
            self.assertFalse(seg.grab().isNull())

            # 折返按剩余距离缩时
            seg.setCurrentIndex(0, animate=True)
            return_dur = seg._slide_anim.duration()
            self.assertLess(return_dur, multi_dur)

            # 禁用态清空内联样式
            seg.setEnabled(False)
            self.assertTrue(all(btn.styleSheet() == "" for btn in seg._buttons))

    def test_segmented_control_reduced_motion_snaps_without_inline_residue(self) -> None:
        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            seg = SegmentedControl((("A", "a"), ("B", "b"), ("C", "c")))
            self.addCleanup(seg.close)
            seg.resize(270, 36)
            seg.show()
            QApplication.processEvents()

            seg.setCurrentIndex(2, animate=True)
            self.assertNotEqual(seg._slide_anim.state(), QVariantAnimation.Running)
            self.assertAlmostEqual(seg._pill_x, float(seg._buttons[2].x()))
            self.assertTrue(all(btn.styleSheet() == "" for btn in seg._buttons))
            self.assertFalse(seg.grab().isNull())

    def test_toggle_option_row_background_animation_and_reduced_motion(self) -> None:
        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            row = ToggleOptionRow("启用平滑", subtitle="背景插值", checked=False)
            self.addCleanup(row.close)
            row.resize(260, 48)
            row.show()
            QApplication.processEvents()

            row.set_checked(True)
            self.assertEqual(row._bg_anim.state(), QVariantAnimation.Running)
            self.assertEqual(row._bg_anim.duration(), MOTION.micro)
            row._bg_anim.pause()
            row._bg_anim.setCurrentTime(row._bg_anim.duration() // 2)
            self.assertFalse(row.grab().isNull())

        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            row_rm = ToggleOptionRow("减动效行", checked=False)
            self.addCleanup(row_rm.close)
            row_rm.resize(260, 44)
            row_rm.show()
            QApplication.processEvents()

            row_rm.set_checked(True)
            self.assertNotEqual(row_rm._bg_anim.state(), QVariantAnimation.Running)
            self.assertEqual(row_rm._bg_current.name().lower(), LIGHT_COLORS.bg_selected.lower())
            self.assertFalse(row_rm.grab().isNull())

    def test_help_badge_and_layer_select_row_motion_and_reduced_motion(self) -> None:
        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            badge = _HelpBadge("测试提示")
            self.addCleanup(badge.close)
            badge.show()
            QApplication.processEvents()
            QApplication.sendEvent(badge, QEvent(QEvent.Enter))
            self.assertEqual(badge._hover_anim.state(), QVariantAnimation.Running)
            self.assertFalse(badge.grab().isNull())

            row = LayerSelectRow(None, "gtl", False, lambda _n: None, "motionRow")
            self.addCleanup(row.close)
            row.resize(240, 34)
            row.show()
            QApplication.processEvents()

            row.set_checked(True)
            self.assertEqual(row._check_anim.state(), QVariantAnimation.Running)
            full_dur = row._check_anim.duration()
            self.assertEqual(full_dur, MOTION.normal)

            # 中途折返缩时（下限 70ms）
            row._check_progress = 0.45
            row.set_checked(False)
            short_dur = row._check_anim.duration()
            self.assertLess(short_dur, full_dur)
            self.assertGreaterEqual(short_dur, 70)
            self.assertFalse(row.grab().isNull())

        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            badge_rm = _HelpBadge("减动效提示")
            self.addCleanup(badge_rm.close)
            badge_rm.show()
            QApplication.sendEvent(badge_rm, QEvent(QEvent.Enter))
            self.assertNotEqual(badge_rm._hover_anim.state(), QVariantAnimation.Running)
            self.assertAlmostEqual(badge_rm._hover_t, 1.0)

            row_rm = LayerSelectRow(None, "gbl", False, lambda _n: None, "motionRowRm")
            self.addCleanup(row_rm.close)
            row_rm.resize(240, 34)
            row_rm.show()
            row_rm.set_checked(True)
            self.assertNotEqual(row_rm._check_anim.state(), QVariantAnimation.Running)
            self.assertAlmostEqual(row_rm._check_progress, 1.0)
            self.assertFalse(row_rm.grab().isNull())

    def test_drill_checkbox_and_row_progress_sync_contracts_and_reduced_motion(self) -> None:
        class _CustomCheck(DrillLayerCheckBox):
            check_colors = LIGHT_COLORS
            hover_when_disabled = True

        toggled = []
        previewed = []
        info = SlotLayerInfo(name="drl", slot_count=2, tool_count=5)

        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            chk = _CustomCheck("drl", False, toggled.append)
            self.addCleanup(chk.close)
            chk.show()
            QApplication.processEvents()

            chk.set_checked(True)
            self.assertTrue(chk.is_checked())
            self.assertEqual(chk._check_anim.state(), QVariantAnimation.Running)
            full_dur = chk._check_anim.duration()
            chk._check_progress = 0.5
            chk.set_checked(False)
            self.assertLess(chk._check_anim.duration(), full_dur)
            self.assertFalse(chk.grab().isNull())

            # 禁用态保留 hover_when_disabled 渲染安全
            chk.setEnabled(False)
            QApplication.sendEvent(chk, QEvent(QEvent.Enter))
            self.assertFalse(chk.grab().isNull())

            row = DrillLayerRow(info, False, False, toggled.append, previewed.append)
            self.addCleanup(row.close)
            row.resize(260, 36)
            row.show()
            QApplication.processEvents()

            # 预览与勾选各自启动 120ms 过渡
            row.set_previewing(True)
            self.assertEqual(row._preview_anim.state(), QVariantAnimation.Running)
            self.assertEqual(row._preview_anim.duration(), 120)
            row.set_checked(True)
            self.assertEqual(row._checked_anim.state(), QVariantAnimation.Running)
            self.assertEqual(row._checked_anim.duration(), 120)
            self.assertFalse(row.grab().isNull())

            # 点击行主体只触发预览，点击复选框只触发勾选
            QTest.mouseClick(row, Qt.LeftButton, Qt.NoModifier, QPoint(120, 18))
            self.assertEqual(previewed, ["drl"])
            self.assertEqual(toggled, [])
            QTest.mouseClick(row.check_box, Qt.LeftButton, Qt.NoModifier, QPoint(17, 17))
            self.assertEqual(toggled, ["drl"])

        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            row_rm = DrillLayerRow(info, False, False, toggled.append, previewed.append)
            self.addCleanup(row_rm.close)
            row_rm.resize(260, 36)
            row_rm.show()
            row_rm.set_previewing(True)
            row_rm.set_checked(True)
            self.assertNotEqual(row_rm._preview_anim.state(), QVariantAnimation.Running)
            self.assertNotEqual(row_rm._checked_anim.state(), QVariantAnimation.Running)
            self.assertAlmostEqual(row_rm._preview_t, 1.0)
            self.assertAlmostEqual(row_rm._checked_t, 1.0)
            self.assertAlmostEqual(row_rm.check_box._check_progress, 1.0)
            self.assertFalse(row_rm.grab().isNull())

    def test_checkbox_tracks_preserve_keyboard_signals_and_minimum_durations(self) -> None:
        parent = QWidget()
        self.addCleanup(parent.close)
        first, second = FengbianLayerCheckBox(parent), FengbianLayerCheckBox(parent)
        second.move(30, 0)
        tool = _ToolCheckBox(False, parent)
        tool.move(60, 0)
        changes = []
        tool.toggled.connect(changes.append)
        tool.set_checked(True)
        tool.setChecked(True)
        self.assertTrue(tool.is_checked() and tool.isChecked())
        self.assertIsNone(tool._check_anim_obj)
        self.assertEqual(tool._check_progress, 1.0)
        parent.show()
        first.setFocus()
        QApplication.processEvents()
        with patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            QTest.keyClick(first, Qt.Key_Tab)
            self.assertIs(parent.focusWidget(), second)
            QTest.keyClick(second, Qt.Key_Space)
            self.assertTrue(second.isChecked())
            self.assertEqual(second._animation.duration(), MOTION.normal)
            second._check_progress = 0.1
            QTest.keyClick(second, Qt.Key_Space)
            self.assertEqual(second._animation.duration(), 60)
            tool._check_progress = 0.1
            tool.setChecked(False)
            self.assertEqual(tool._check_anim.duration(), 65)
            self.assertEqual(changes, [True, False])

    def test_dual_theme_rendering_for_all_motion_controls(self) -> None:
        prev_theme = get_active_theme()
        self.addCleanup(set_active_theme, prev_theme)
        info = SlotLayerInfo(name="f01", slot_count=1, tool_count=3)

        for theme in (THEME_LIGHT, THEME_DARK):
            with self.subTest(theme=theme):
                set_active_theme(theme)

                # 直接验证共享复选框绘制函数各进度与状态
                pix = QPixmap(34, 34)
                pix.fill(QColor(0, 0, 0, 0))
                painter = QPainter(pix)
                for prog, pop_t, press_t, hovered, enabled in (
                    (0.0, 0.0, 0.0, False, True),
                    (0.3, 0.4, 0.5, True, True),
                    (1.0, 0.5, 0.0, False, True),
                    (1.0, 0.0, 0.0, True, False),
                ):
                    paint_animated_checkbox(
                        painter,
                        17.0,
                        17.0,
                        progress=prog,
                        pop_t=pop_t,
                        press_t=press_t,
                        hovered=hovered,
                        enabled=enabled,
                    )
                painter.end()
                self.assertFalse(pix.isNull())

                widgets = [
                    AnimatedSwitch(checked=True),
                    SegmentedControl((("甲", 1), ("乙", 2))),
                    ToggleOptionRow("选项", subtitle="副标题", checked=True),
                    _HelpBadge("帮助"),
                    LayerSelectRow(None, "gtl", True, lambda _n: None, "dualRow"),
                    DrillLayerCheckBox("f01", True, lambda _n: None),
                    DrillLayerRow(info, True, True, lambda _n: None, lambda _n: None),
                ]
                for widget in widgets:
                    self.addCleanup(widget.close)
                    widget.show()
                    QApplication.processEvents()
                    self.assertFalse(widget.grab().isNull())


if __name__ == "__main__":
    unittest.main()
