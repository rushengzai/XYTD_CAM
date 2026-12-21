"""侧栏微交互、减动效与液体换肤精修单测。"""

from __future__ import annotations

import math
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QRect, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QImage, QMouseEvent, QPainter, QPainterPath
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLabel, QWidget

from xytd_cam.ui import liquid_theme, window_effects
from xytd_cam.ui.contracts import DockToolItem, GenesisConnectionStatus
from xytd_cam.ui.dock_controls import _CollapsibleSection, _LoadingSpinnerLabel, _StatusDot, _ToolCardButton
from xytd_cam.ui.dock_window import DockWindow
from xytd_cam.ui.liquid_geometry import LiquidFrameState, LiquidGeometryEngine, LiquidRevealConfig
from xytd_cam.ui.preview import _PreviewDockService
from xytd_cam.ui.tokens import COLORS, MOTION, THEME_LIGHT
from xytd_cam.ui.window_effects import CollapsibleReveal, _RefreshSpinController
from xytd_cam.ui.window_utils import ensure_qt_app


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
        self._theme_mgr.apply_theme(THEME_LIGHT, persist=False)

    def tearDown(self) -> None:
        for widget in reversed(self._tracked):
            try:
                widget.close()
            except RuntimeError:
                pass
        self._app.processEvents()
        self._theme_mgr.apply_theme(self._orig_theme, persist=False)

    def _track(self, widget):
        self._tracked.append(widget)
        return widget

    def test_loading_spinner_timer_lifecycle_and_reduced_motion(self) -> None:
        host = self._track(QWidget())
        host.resize(80, 40)
        spinner = _LoadingSpinnerLabel(host)
        spinner.setVisible(False)

        # 单测兼容红线属性
        self.assertEqual(spinner.text(), "…")
        self.assertEqual(spinner.property("role"), "monoSmall")
        self.assertEqual((spinner.width(), spinner.height()), (16, 16))
        self.assertFalse(spinner._timer.isActive())

        # 正常模式下：可见启动定时器并推进角度，隐藏立即停止
        with mock.patch("xytd_cam.ui.dock_controls.is_reduced_motion_enabled", return_value=False):
            host.show()
            self._app.processEvents()
            self.assertFalse(spinner._timer.isActive())

            spinner.setVisible(True)
            self._app.processEvents()
            self.assertTrue(spinner._timer.isActive())
            start_angle = spinner._angle
            QTest.qWait(45)
            self.assertNotEqual(spinner._angle, start_angle)
            # 自绘无异常
            self.assertFalse(spinner.grab().isNull())

            spinner.setVisible(False)
            self._app.processEvents()
            self.assertFalse(spinner._timer.isActive())

            # 父窗隐藏时自动停表，零后台 CPU
            spinner.setVisible(True)
            self._app.processEvents()
            self.assertTrue(spinner._timer.isActive())
            host.hide()
            self._app.processEvents()
            self.assertFalse(spinner._timer.isActive())

        # 减动效模式下：可见不启动定时器，仍可静态绘制
        with mock.patch("xytd_cam.ui.dock_controls.is_reduced_motion_enabled", return_value=True):
            host.show()
            spinner.setVisible(True)
            self._app.processEvents()
            self.assertFalse(spinner._timer.isActive())
            self.assertFalse(spinner.grab().isNull())

    def test_status_dot_single_pulse_only_on_offline_to_online_transition(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertIsInstance(dock.status_dot, _StatusDot)
        self.assertEqual((dock.status_dot.width(), dock.status_dot.height()), (16, 16))

        # 兼容 setStyleSheet 颜色解析
        dock.status_dot.setStyleSheet(f"background-color: {COLORS.brand_accent}; border-radius: 4px;")
        self.assertEqual(dock.status_dot._dot_color, QColor(COLORS.brand_accent))

        # 不可见时离线 -> 在线不启动脉冲
        dock._last_connected = False
        with mock.patch("xytd_cam.ui.dock_controls.is_reduced_motion_enabled", return_value=False):
            dock._apply_connection_status(GenesisConnectionStatus(connected=True, message="在线"))
            self.assertFalse(dock.status_dot.is_pulsing)

        # 显示后测试状态转移矩阵
        dock.show()
        self._app.processEvents()
        with mock.patch("xytd_cam.ui.dock_controls.is_reduced_motion_enabled", return_value=False):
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
            QTest.qWait(600)
            self.assertFalse(dock.status_dot.is_pulsing)
            self.assertEqual(dock.status_dot._pulse_anim.state(), QVariantAnimation.Stopped)

            # 在线 -> 在线（周期轮询）：不再重复触发脉冲
            dock._apply_connection_status(GenesisConnectionStatus(connected=True, message="持续在线"))
            self.assertFalse(dock.status_dot.is_pulsing)

        # 减动效开启时：离线 -> 在线不触发脉冲
        with mock.patch("xytd_cam.ui.dock_controls.is_reduced_motion_enabled", return_value=True):
            dock._apply_connection_status(GenesisConnectionStatus(connected=False, message="离线"))
            dock._apply_connection_status(GenesisConnectionStatus(connected=True, message="上线"))
            self.assertFalse(dock.status_dot.is_pulsing)

    def test_collapsible_section_and_tool_bar_respect_reduced_motion(self) -> None:
        host = self._track(QWidget())
        host.resize(260, 200)
        section = _CollapsibleSection(host)
        tool = DockToolItem("demo", "演示工具", "测试", enabled=True, badge="V1.0")
        btn = _ToolCardButton(tool, section.content_widget)
        section.content_layout.addWidget(btn)
        section.sync_static_state(expanded=True)
        host.show()
        self._app.processEvents()

        with mock.patch("xytd_cam.ui.dock_controls.is_reduced_motion_enabled", return_value=True), \
             mock.patch("xytd_cam.ui.window_effects.is_reduced_motion_enabled", return_value=True):
            section.set_expanded(False, animate=True)
            self.assertEqual(section._anim.state(), QVariantAnimation.Stopped)
            self.assertTrue(section.isHidden())

            section.set_expanded(True, animate=True)
            self.assertEqual(section._anim.state(), QVariantAnimation.Stopped)
            self.assertFalse(section.isHidden())

            btn.set_keyboard_active(True)
            self.assertEqual(btn._bar_anim.state(), QVariantAnimation.Stopped)
            self.assertEqual(btn._accent_bar.height(), 20)

        with mock.patch("xytd_cam.ui.dock_controls.is_reduced_motion_enabled", return_value=False), \
             mock.patch("xytd_cam.ui.window_effects.is_reduced_motion_enabled", return_value=False):
            section.set_expanded(False, animate=True)
            self.assertEqual(section._anim.state(), QVariantAnimation.Running)
            self.assertLessEqual(section._anim.duration(), MOTION.fast + 45)
            section._anim.stop()
            section.sync_static_state(expanded=False)

            section.set_expanded(True, animate=True)
            self.assertEqual(section._anim.state(), QVariantAnimation.Running)
            self.assertGreaterEqual(section._anim.duration(), MOTION.panel)
            section._anim.stop()
            section.sync_static_state(expanded=True)

            btn.set_keyboard_active(False)
            self.assertEqual(btn._bar_anim.state(), QVariantAnimation.Running)
            self.assertEqual(btn._bar_anim.duration(), MOTION.fast)
            btn._bar_anim.stop()

    def test_dock_feedback_reveal_and_refresh_spin_wired(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        self.assertIsInstance(dock._feedback_reveal, CollapsibleReveal)
        self.assertIs(dock._feedback_reveal.child_widget, dock.feedback_label)
        self.assertIsInstance(dock.feedback_label, QLabel)
        self.assertIsInstance(dock.btn_refresh.property("_xytd_refresh_spin"), _RefreshSpinController)

    @staticmethod
    def _mouse_ev(kind: QEvent.Type, local: QPointF, global_pt: QPointF, buttons=Qt.NoButton) -> QMouseEvent:
        return QMouseEvent(kind, local, global_pt, Qt.LeftButton, buttons, Qt.NoModifier)

    def test_drag_release_magnetic_snap_visible_vs_hidden_and_interrupt(self) -> None:
        screen = _FakeScreen("DISPLAY1", QRect(0, 0, 1920, 1080))
        with mock.patch.object(QApplication, "screens", return_value=[screen]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=screen), \
             mock.patch.object(QApplication, "screenAt", return_value=screen):
            # 1. 未显示态松手：必须立即同步 setGeometry 到位，不启动磁吸动画
            hidden_dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
            hidden_dock._drag_offset = QPoint(10, 10)
            hidden_dock.move(260, 120)
            with mock.patch("xytd_cam.ui.window_effects.is_reduced_motion_enabled", return_value=False):
                hidden_dock.mouseReleaseEvent(self._mouse_ev(QEvent.MouseButtonRelease, QPointF(10, 10), QPointF(270, 130)))
            self.assertEqual(hidden_dock._dock_side, "left")
            self.assertEqual(hidden_dock.x(), 10)
            self.assertTrue(hidden_dock._snap_anim is None or hidden_dock._snap_anim.state() != QPropertyAnimation.Running)

            # 2. 可见态且非减动效松手：触发 OutQuint 磁吸动画，中途可被再次按下拖拽打断
            dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
            dock.show()
            self._app.processEvents()
            dock._drag_offset = QPoint(10, 10)
            dock.move(340, 120)
            with mock.patch("xytd_cam.ui.window_effects.is_reduced_motion_enabled", return_value=False):
                dock.mouseReleaseEvent(self._mouse_ev(QEvent.MouseButtonRelease, QPointF(10, 10), QPointF(350, 130)))
                self.assertIsNotNone(dock._snap_anim)
                self.assertEqual(dock._snap_anim.state(), QPropertyAnimation.Running)
                self.assertEqual(dock._snap_anim.duration(), MOTION.panel)
                self.assertEqual(dock._snap_anim.easingCurve().type(), QEasingCurve.OutQuint)
                self.assertEqual(dock._snap_anim.endValue().x(), 10)

                bar_pt = dock.drag_bar.geometry().center()
                dock.mousePressEvent(self._mouse_ev(QEvent.MouseButtonPress, QPointF(bar_pt), QPointF(dock.mapToGlobal(bar_pt)), Qt.LeftButton))
                self.assertEqual(dock._snap_anim.state(), QPropertyAnimation.Stopped)

                dock.mouseReleaseEvent(self._mouse_ev(QEvent.MouseButtonRelease, QPointF(bar_pt), QPointF(dock.mapToGlobal(bar_pt))))
                QTest.qWait(MOTION.panel + 80)
                self.assertEqual(dock._snap_anim.state(), QPropertyAnimation.Stopped)
                self.assertEqual(dock.x(), 10)

            # 3. 减动效开启时：即便可见也立即同步到位
            dock._drag_offset = QPoint(10, 10)
            dock.move(320, 120)
            with mock.patch("xytd_cam.ui.window_effects.is_reduced_motion_enabled", return_value=True):
                dock.mouseReleaseEvent(self._mouse_ev(QEvent.MouseButtonRelease, QPointF(10, 10), QPointF(330, 130)))
            self.assertEqual(dock._snap_anim.state(), QPropertyAnimation.Stopped)
            self.assertEqual(dock.x(), 10)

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
