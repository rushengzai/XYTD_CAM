"""侧栏微交互、减动效与液体换肤精修单测。"""

from __future__ import annotations

import math
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRect, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QImage, QMouseEvent, QPainter, QPainterPath
from PyQt5.QtTest import QSignalSpy, QTest
from PyQt5.QtWidgets import QApplication, QLabel, QWidget

from xytd_cam.ui.theme import liquid_theme, window_effects
from xytd_cam.contracts import DockToolItem, GenesisConnectionStatus
from xytd_cam.ui.dock.dock_controls import STAGE_ICONS, _StageButton, _StatusDot, _ToolButton
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.theme.liquid_geometry import LiquidFrameState, LiquidGeometryEngine, LiquidRevealConfig
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import COLORS, MOTION, THEME_DARK, THEME_LIGHT
from xytd_cam.ui.theme.window_effects import CollapsibleReveal, _RefreshSpinController
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class _FakeScreen:
    def __init__(self, name: str, rect: QRect) -> None:
        self._name = name
        self._rect = rect

    def name(self) -> str:
        return self._name

    def availableGeometry(self) -> QRect:
        return QRect(self._rect)

    def devicePixelRatio(self) -> float:
        return 1.0


def _reference_united_clip_path(state: LiquidFrameState) -> QPainterPath:
    """历史 united() 几何并集参考实现，用于逐像素对照验证零反色空洞。"""
    path = QPainterPath()
    path.setFillRule(Qt.WindingFill)
    if state.fully_covered:
        path.addRect(0.0, 0.0, state.width, state.height)
        return path

    if len(state.wave_points) >= 2:
        wave_p = QPainterPath()
        pts = state.wave_points
        wave_p.moveTo(0.0, state.height + 6.0)
        wave_p.lineTo(pts[0][0], pts[0][1])
        for i in range(1, len(pts)):
            px, py = pts[i - 1]
            cx, cy = pts[i]
            wave_p.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
        wave_p.lineTo(pts[-1][0], pts[-1][1])
        wave_p.lineTo(state.width, state.height + 6.0)
        wave_p.closeSubpath()
        path = wave_p if path.isEmpty() else path.united(wave_p)

    if len(state.stream_left) >= 2 and len(state.stream_left) == len(state.stream_right):
        stream = QPainterPath()
        left = state.stream_left
        right = state.stream_right
        top_cx = (left[0][0] + right[0][0]) * 0.5
        top_r = max(1.5, abs(right[0][0] - left[0][0]) * 0.5)
        stream.moveTo(left[0][0], left[0][1])
        for i in range(1, len(left)):
            px, py = left[i - 1]
            cx, cy = left[i]
            stream.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
        stream.lineTo(left[-1][0], left[-1][1])
        tip_cx = (left[-1][0] + right[-1][0]) * 0.5
        tip_r = max(1.5, abs(right[-1][0] - left[-1][0]) * 0.5)
        stream.quadTo(tip_cx, left[-1][1] + tip_r * 1.45, right[-1][0], right[-1][1])
        for i in range(len(right) - 2, -1, -1):
            px, py = right[i + 1]
            cx, cy = right[i]
            stream.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
        stream.lineTo(right[0][0], right[0][1])
        stream.quadTo(top_cx, right[0][1] - top_r * 0.75, left[0][0], left[0][1])
        stream.closeSubpath()
        path = stream if path.isEmpty() else path.united(stream)

    for lobe in state.splash_lobes:
        if len(lobe) >= 5:
            lp = QPainterPath()
            lp.moveTo(lobe[0][0], lobe[0][1])
            lp.quadTo(lobe[1][0], lobe[1][1], lobe[2][0], lobe[2][1])
            lp.quadTo(lobe[3][0], lobe[3][1], lobe[4][0], lobe[4][1])
            lp.closeSubpath()
            path = lp if path.isEmpty() else path.united(lp)

    for drop in state.droplets:
        if drop.rx < 0.6 or drop.ry < 0.6:
            continue
        dp = QPainterPath()
        if abs(drop.angle_deg) < 1.0:
            dp.addEllipse(QPointF(drop.x, drop.y), drop.rx, drop.ry)
        else:
            rad = math.radians(drop.angle_deg)
            cos_a = math.cos(rad)
            sin_a = math.sin(rad)
            segs = 12
            for k in range(segs + 1):
                th = (2.0 * math.pi * k) / segs
                lx = drop.rx * math.cos(th)
                ly = drop.ry * math.sin(th)
                gx = drop.x + lx * cos_a - ly * sin_a
                gy = drop.y + lx * sin_a + ly * cos_a
                if k == 0:
                    dp.moveTo(gx, gy)
                else:
                    dp.lineTo(gx, gy)
            dp.closeSubpath()
        path = dp if path.isEmpty() else path.united(dp)

    return path


def _render_exact_union_mask(state: LiquidFrameState, width: int, height: int) -> QImage:
    """逐个子轮廓独立绘制取几何像素并集（不受 united() 折线展平影响，零空洞真值基准）。"""
    img = QImage(width, height, QImage.Format_ARGB32)
    img.fill(Qt.black)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, False)
    painter.setPen(Qt.NoPen)
    painter.setBrush(Qt.white)
    if state.fully_covered:
        painter.drawRect(0, 0, width, height)
        painter.end()
        return img

    if len(state.wave_points) >= 2:
        p = QPainterPath()
        pts = state.wave_points
        p.moveTo(0.0, state.height + 6.0)
        p.lineTo(pts[0][0], pts[0][1])
        for i in range(1, len(pts)):
            px, py = pts[i - 1]
            cx, cy = pts[i]
            p.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
        p.lineTo(pts[-1][0], pts[-1][1])
        p.lineTo(state.width, state.height + 6.0)
        p.closeSubpath()
        painter.drawPath(p)

    if len(state.stream_left) >= 2 and len(state.stream_left) == len(state.stream_right):
        p = QPainterPath()
        left = state.stream_left
        right = state.stream_right
        top_cx = (left[0][0] + right[0][0]) * 0.5
        top_r = max(1.5, abs(right[0][0] - left[0][0]) * 0.5)
        p.moveTo(left[0][0], left[0][1])
        for i in range(1, len(left)):
            px, py = left[i - 1]
            cx, cy = left[i]
            p.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
        p.lineTo(left[-1][0], left[-1][1])
        tip_cx = (left[-1][0] + right[-1][0]) * 0.5
        tip_r = max(1.5, abs(right[-1][0] - left[-1][0]) * 0.5)
        p.quadTo(tip_cx, left[-1][1] + tip_r * 1.45, right[-1][0], right[-1][1])
        for i in range(len(right) - 2, -1, -1):
            px, py = right[i + 1]
            cx, cy = right[i]
            p.quadTo(px, py, (px + cx) * 0.5, (py + cy) * 0.5)
        p.lineTo(right[0][0], right[0][1])
        p.quadTo(top_cx, right[0][1] - top_r * 0.75, left[0][0], left[0][1])
        p.closeSubpath()
        painter.drawPath(p)

    for lobe in state.splash_lobes:
        if len(lobe) >= 5:
            p = QPainterPath()
            p.moveTo(lobe[0][0], lobe[0][1])
            p.quadTo(lobe[1][0], lobe[1][1], lobe[2][0], lobe[2][1])
            p.quadTo(lobe[3][0], lobe[3][1], lobe[4][0], lobe[4][1])
            p.closeSubpath()
            painter.drawPath(p)

    for drop in state.droplets:
        if drop.rx < 0.6 or drop.ry < 0.6:
            continue
        p = QPainterPath()
        if abs(drop.angle_deg) < 1.0:
            p.addEllipse(QPointF(drop.x, drop.y), drop.rx, drop.ry)
        else:
            rad = math.radians(drop.angle_deg)
            cos_a = math.cos(rad)
            sin_a = math.sin(rad)
            segs = 12
            for k in range(segs + 1):
                th = (2.0 * math.pi * k) / segs
                lx = drop.rx * math.cos(th)
                ly = drop.ry * math.sin(th)
                gx = drop.x + lx * cos_a - ly * sin_a
                gy = drop.y + lx * sin_a + ly * cos_a
                if k == 0:
                    p.moveTo(gx, gy)
                else:
                    p.lineTo(gx, gy)
            p.closeSubpath()
        painter.drawPath(p)

    painter.end()
    return img


def _render_clip_mask(path: QPainterPath, width: int, height: int, *, antialias: bool = False) -> QImage:
    img = QImage(width, height, QImage.Format_ARGB32)
    img.fill(Qt.black)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, antialias)
    painter.setClipPath(path)
    painter.fillRect(0, 0, width, height, Qt.white)
    painter.end()
    return img


class DockAndLiquidMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._tracked = []
        self._theme_mgr = liquid_theme.get_theme_manager()
        self._orig_theme = self._theme_mgr.current_theme
        if self._orig_theme != THEME_LIGHT:
            self._theme_mgr.apply_theme(THEME_LIGHT, persist=False)

    def tearDown(self) -> None:
        for widget in reversed(self._tracked):
            try:
                widget.close()
                windows = (widget.floating_ball, widget) if isinstance(widget, DockWindow) else (widget,)
                for window in windows:
                    window.deleteLater()
                    self._app.sendPostedEvents(window, QEvent.DeferredDelete)
            except RuntimeError:
                pass
        self._app.processEvents()
        if self._theme_mgr.current_theme != self._orig_theme:
            self._theme_mgr.apply_theme(self._orig_theme, persist=False)

    def _track(self, widget):
        self._tracked.append(widget)
        return widget

    def test_status_dot_single_pulse_only_on_offline_to_online_transition(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertIsInstance(dock.status_dot, _StatusDot)
        self.assertEqual((dock.status_dot.width(), dock.status_dot.height()), (16, 16))

        # 兼容 setStyleSheet 颜色解析
        dock.status_dot.setStyleSheet(f"background-color: {COLORS.brand_accent}; border-radius: 4px;")
        self.assertEqual(dock.status_dot._dot_color, QColor(COLORS.brand_accent))

        # 不可见时离线 -> 在线不启动脉冲
        dock._last_connected = False
        with mock.patch("xytd_cam.ui.dock.dock_controls.is_reduced_motion_enabled", return_value=False):
            dock._apply_connection_status(GenesisConnectionStatus(connected=True, message="在线"))
            self.assertFalse(dock.status_dot.is_pulsing)

        # 显示后测试状态转移矩阵
        dock.show()
        self._app.processEvents()
        with mock.patch("xytd_cam.ui.dock.dock_controls.is_reduced_motion_enabled", return_value=False):
            # 在线 -> 离线：不脉冲
            dock._apply_connection_status(GenesisConnectionStatus(connected=False, message="离线"))
            self.assertFalse(dock.status_dot.is_pulsing)

            # 离线 -> 离线：不脉冲
            dock._apply_connection_status(GenesisConnectionStatus(connected=False, message="仍离线"))
            self.assertFalse(dock.status_dot.is_pulsing)

            # 离线 -> 在线：触发单次 520ms OutCubic 脉冲
            dock._apply_connection_status(GenesisConnectionStatus(connected=True, message="重新上线"))
            self.assertTrue(dock.status_dot.is_pulsing)
            self.assertEqual(dock.status_dot._pulse_anim.duration(), 520)
            self.assertEqual(dock.status_dot._pulse_anim.easingCurve().type(), QEasingCurve.OutCubic)
            self.assertFalse(dock.status_dot.grab().isNull())

            # 等待脉冲自然结束后完全静止，绝不常驻循环
            self.assertTrue(QSignalSpy(dock.status_dot._pulse_anim.finished).wait(2000))
            self.assertFalse(dock.status_dot.is_pulsing)
            self.assertEqual(dock.status_dot._pulse_anim.state(), QVariantAnimation.Stopped)

            # 在线 -> 在线（周期轮询）：不再重复触发脉冲
            dock._apply_connection_status(GenesisConnectionStatus(connected=True, message="持续在线"))
            self.assertFalse(dock.status_dot.is_pulsing)

        # 减动效开启时：离线 -> 在线不触发脉冲
        with mock.patch("xytd_cam.ui.dock.dock_controls.is_reduced_motion_enabled", return_value=True):
            dock._apply_connection_status(GenesisConnectionStatus(connected=False, message="离线"))
            dock._apply_connection_status(GenesisConnectionStatus(connected=True, message="上线"))
            self.assertFalse(dock.status_dot.is_pulsing)

    def test_tool_bar_respects_reduced_motion(self) -> None:
        tool = DockToolItem("demo", "演示工具", "单片处理", enabled=True, badge="V1.0")
        btn = self._track(_ToolButton(tool))
        btn.show()
        self._app.processEvents()
        with mock.patch("xytd_cam.ui.dock.dock_controls.is_reduced_motion_enabled", return_value=True), \
             mock.patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            QApplication.sendEvent(btn, QEvent(QEvent.Enter))
            self.assertEqual(btn._bar_anim.state(), QVariantAnimation.Stopped)
            self.assertEqual(btn._accent_bar.height(), 20)

        with mock.patch("xytd_cam.ui.dock.dock_controls.is_reduced_motion_enabled", return_value=False), \
             mock.patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            QApplication.sendEvent(btn, QEvent(QEvent.Leave))
            self.assertEqual(btn._bar_anim.state(), QVariantAnimation.Running)
            self.assertEqual(btn._bar_anim.duration(), MOTION.fast)
            btn._bar_anim.stop()

    def _press_buttons(self):
        tool = DockToolItem("demo", "演示工具", "单片处理", enabled=True)
        for kind in ("tile", "primary", "single", "pin"):
            btn = self._track(_ToolButton(tool, kind=kind))
            btn.resize(128, btn.height())
            btn.show()
            yield kind, btn
        for selected in (False, True):
            stage = self._track(_StageButton("原稿", STAGE_ICONS[0]))
            stage.set_state(selected, True, True)
            stage.show()
            yield "selected" if selected else "stage", stage

    def _finish_press(self, btn, target):
        anim = btn._press_anim
        self.assertEqual(anim.state(), QVariantAnimation.Running)
        self.assertLessEqual(anim.duration(), MOTION.micro)
        self.assertEqual(anim.easingCurve().type(), QEasingCurve.OutCubic)
        anim.setCurrentTime(anim.duration())
        self.assertEqual(btn._press_t, target)

    def test_dock_press_rebounds_without_relayout_in_both_themes(self) -> None:
        with mock.patch.object(window_effects, "is_reduced_motion_enabled", return_value=False):
            for theme in (THEME_LIGHT, THEME_DARK):
                self._theme_mgr.apply_theme(theme, persist=False)
                for kind, btn in self._press_buttons():
                    with self.subTest(theme=theme, kind=kind):
                        before = btn.grab().toImage()
                        geometry = btn.geometry()
                        QTest.mousePress(btn, Qt.LeftButton)
                        self._finish_press(btn, 1.0)
                        pressed = btn.grab().toImage()
                        self.assertFalse(pressed.isNull())
                        self.assertNotEqual(pressed, before)
                        self.assertEqual(btn.geometry(), geometry)
                        QTest.mouseRelease(btn, Qt.LeftButton)
                        self._finish_press(btn, 0.0)
                        self.assertEqual(btn.geometry(), geometry)

    def test_dock_press_drag_keyboard_disabled_and_hide(self) -> None:
        with mock.patch.object(window_effects, "is_reduced_motion_enabled", return_value=False):
            for kind, btn in self._press_buttons():
                with self.subTest(kind=kind):
                    QTest.mousePress(btn, Qt.RightButton)
                    self.assertEqual(btn._press_anim.state(), QVariantAnimation.Stopped)
                    self.assertEqual(btn._press_t, 0.0)
                    QTest.mouseRelease(btn, Qt.RightButton)
                    QTest.mousePress(btn, Qt.LeftButton)
                    anim = btn._press_anim
                    anim.setCurrentTime(anim.duration() // 2)
                    halfway = btn._press_t
                    self.assertTrue(0.0 < halfway < 1.0)
                    for pos, target in ((QPointF(-5, -5), 0.0), (QPointF(btn.rect().center()), 1.0)):
                        move = QMouseEvent(QEvent.MouseMove, pos, Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
                        QApplication.sendEvent(btn, move)
                        if target == 0.0:
                            self.assertAlmostEqual(btn._press_t, halfway)
                        self._finish_press(btn, target)
                    QTest.mouseRelease(btn, Qt.LeftButton)
                    self._finish_press(btn, 0.0)
                    QTest.keyPress(btn, Qt.Key_Space)
                    self._finish_press(btn, 1.0)
                    QTest.keyRelease(btn, Qt.Key_Space)
                    self._finish_press(btn, 0.0)
                    btn.setEnabled(False)
                    QTest.mousePress(btn, Qt.LeftButton)
                    self.assertEqual(anim.state(), QVariantAnimation.Stopped)
                    self.assertEqual(btn._press_t, 0.0)
                    QTest.mouseRelease(btn, Qt.LeftButton)
                    btn.setEnabled(True)
                    QTest.mousePress(btn, Qt.LeftButton)
                    anim.setCurrentTime(anim.duration() // 2)
                    btn.hide()
                    self.assertEqual(anim.state(), QVariantAnimation.Stopped)
                    self.assertEqual(btn._press_t, 0.0)
                    self.assertFalse(btn._press_down)
                    QTest.mouseRelease(btn, Qt.LeftButton)

    def test_dock_press_immediate_in_reduced_motion_and_performance_mode(self) -> None:
        for setting in ("is_reduced_motion_enabled", "get_performance_mode"):
            with mock.patch.object(window_effects, setting, return_value=True):
                for kind, btn in self._press_buttons():
                    with self.subTest(setting=setting, kind=kind):
                        QTest.mousePress(btn, Qt.LeftButton)
                        self.assertEqual(btn._press_anim.state(), QVariantAnimation.Stopped)
                        self.assertEqual(btn._press_t, 1.0)
                        QTest.mouseRelease(btn, Qt.LeftButton)
                        self.assertEqual(btn._press_anim.state(), QVariantAnimation.Stopped)
                        self.assertEqual(btn._press_t, 0.0)

    def test_dock_feedback_reveal_and_refresh_spin_wired(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertIsInstance(dock._feedback_reveal, CollapsibleReveal)
        self.assertIs(dock._feedback_reveal.child_widget, dock.feedback_label)
        self.assertIsInstance(dock.feedback_label, QLabel)
        self.assertIsInstance(dock.btn_refresh.property("_xytd_refresh_spin"), _RefreshSpinController)

    @staticmethod
    def _mouse_ev(kind: QEvent.Type, local: QPointF, global_pt: QPointF, buttons=Qt.NoButton) -> QMouseEvent:
        return QMouseEvent(kind, local, global_pt, Qt.LeftButton, buttons, Qt.NoModifier)

    def test_drag_release_free_placement_and_ball_hover_opacity_motion(self) -> None:
        from xytd_cam.ui.dock.dock_ball import HOVER_OPACITY, IDLE_OPACITY

        screen = _FakeScreen("DISPLAY1", QRect(0, 0, 1920, 1080))
        with mock.patch.object(QApplication, "screens", return_value=[screen]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=screen), \
             mock.patch.object(QApplication, "screenAt", return_value=screen):
            # 1. 主窗口拖动释放后自由停放（不磁吸回左/右边缘），越界则钳位回屏幕内
            dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
            dock.show()
            self._app.processEvents()
            dock._drag_offset = QPoint(10, 10)
            dock.move(420, 140)
            dock.mouseReleaseEvent(self._mouse_ev(QEvent.MouseButtonRelease, QPointF(10, 10), QPointF(430, 150)))
            self.assertEqual((dock.x(), dock.y()), (420, 140))

            dock._drag_offset = QPoint(10, 10)
            dock.move(-80, -40)
            dock.mouseReleaseEvent(self._mouse_ev(QEvent.MouseButtonRelease, QPointF(10, 10), QPointF(-70, -30)))
            self.assertEqual((dock.x(), dock.y()), (0, 0))

            # 2. 悬浮球在非减动效下悬停触发 micro 透明度过渡，减动效开启时直达目标透明度
            dock._set_collapsed(True)
            ball = dock.floating_ball
            self._app.processEvents()
            with mock.patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
                QApplication.sendEvent(ball, QEvent(QEvent.Enter))
                self.assertIsNotNone(ball._opacity_anim)
                self.assertEqual(ball._opacity_anim.duration(), MOTION.micro)
                self.assertTrue(QSignalSpy(ball._opacity_anim.finished).wait(2000))
                self.assertAlmostEqual(ball.windowOpacity(), HOVER_OPACITY, places=2)

                QApplication.sendEvent(ball, QEvent(QEvent.Leave))
                self.assertTrue(QSignalSpy(ball._opacity_anim.finished).wait(2000))
                self.assertAlmostEqual(ball.windowOpacity(), IDLE_OPACITY, places=2)

            with mock.patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
                QApplication.sendEvent(ball, QEvent(QEvent.Enter))
                self.assertAlmostEqual(ball.windowOpacity(), HOVER_OPACITY, places=2)
                QApplication.sendEvent(ball, QEvent(QEvent.Leave))
                self.assertAlmostEqual(ball.windowOpacity(), IDLE_OPACITY, places=2)

    def test_liquid_config_default_duration_and_shared_reduced_motion(self) -> None:
        self.assertEqual(LiquidRevealConfig().duration_ms, MOTION.expressive)
        self.assertEqual(LiquidRevealConfig().duration_ms, 820)
        self.assertIs(liquid_theme.is_reduced_motion_enabled, window_effects.is_reduced_motion_enabled)

    def test_liquid_build_clip_path_pixel_parity_and_zero_holes(self) -> None:
        w, h = 308, 680
        origins = ((72.0, 32.0), (154.0, 32.0), (242.0, 32.0))
        keyframes = (0.15, 0.30, 0.36, 0.45, 0.62, 0.85, 0.99)

        for ox, oy in origins:
            for progress in keyframes:
                with self.subTest(ox=ox, progress=progress):
                    state = LiquidGeometryEngine.compute_state(float(w), float(h), ox, oy, progress)
                    fast_path = LiquidGeometryEngine.build_clip_path(state)
                    ref_path = _reference_united_clip_path(state)

                    # 1. 与逐子轮廓独立填充的精确真曲线并集严格 0 像素差异（直接证明重叠零反色空洞）
                    fast_img = _render_clip_mask(fast_path, w, h, antialias=False)
                    exact_img = _render_exact_union_mask(state, w, h)
                    self.assertEqual(
                        fast_img,
                        exact_img,
                        f"裁剪掩膜在 ox={ox}, progress={progress} 与真曲线并集存在像素差异",
                    )

                    # 2. 与历史 united() 抗锯齿渲染对比：杜绝任何内部高反差空洞像素
                    fast_aa = _render_clip_mask(fast_path, w, h, antialias=True)
                    ref_aa = _render_clip_mask(ref_path, w, h, antialias=True)
                    fast_bytes = fast_aa.bits().asstring(fast_aa.byteCount())
                    ref_bytes = ref_aa.bits().asstring(ref_aa.byteCount())
                    hole_pixels = 0
                    for idx in range(0, len(fast_bytes), 4):
                        if abs(fast_bytes[idx] - ref_bytes[idx]) >= 128:
                            hole_pixels += 1
                    self.assertEqual(
                        hole_pixels,
                        0,
                        f"抗锯齿渲染在 ox={ox}, progress={progress} 出现 {hole_pixels} 个高反差空洞像素",
                    )


if __name__ == "__main__":
    unittest.main()
