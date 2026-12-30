"""仅验证悬浮球的离屏同步与交互，不依赖实际显示器或系统缩放。"""

import ctypes
from ctypes import wintypes
import unittest
from unittest import mock

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QMouseEvent, QRegion
from PyQt5.QtWidgets import QApplication

from xytd_cam.ui.dock.dock_ball import BALL_DIAMETER, _FloatingBallWidget
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class _Screen(QObject):
    logicalDotsPerInchChanged = pyqtSignal(float)
    availableGeometryChanged = pyqtSignal(QRect)

    def __init__(self, area, dpr):
        super().__init__()
        self.area = area
        self.dpr = dpr

    def devicePixelRatio(self):
        return self.dpr

    def availableGeometry(self):
        return self.area

    def name(self):
        return "LEFT" if self.area.x() < 0 else "RIGHT"


class _Window(QObject):
    screenChanged = pyqtSignal(QObject)

    def screen(self):
        return self.current


class BallDpiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        self.ball = ball = _FloatingBallWidget()
        self.addCleanup(ball.close)
        ball.setAttribute(Qt.WA_DontShowOnScreen)
        self.screen = _Screen(QRect(0, 0, 1600, 860), 1)
        self.window = _Window()
        self.window.current = self.screen
        ball.windowHandle = mock.Mock(return_value=self.window)
        self.requests = []
        ball.expand_requested.connect(lambda: self.requests.append("expand"))
        ball.exit_requested.connect(lambda: self.requests.append("exit"))
        ball.position_changed.connect(lambda *args: self.requests.append(args))
        ball.move(1500, 800)
        ball.show()
        self.flush()

    def flush(self):
        timer = self.ball._display_timer
        self.assertTrue(timer.isActive())
        timer.stop()
        timer.timeout.emit()

    def notify(self, code=0x02E0):
        msg = wintypes.MSG(message=code)
        self.ball.nativeEvent(b"windows_generic_MSG", sip.voidptr(ctypes.addressof(msg)))

    def test_native_change_before_first_timer_keeps_full_circle(self):
        ball = _FloatingBallWidget()
        self.addCleanup(ball.close)
        ball.setAttribute(Qt.WA_DontShowOnScreen)
        ball.show()
        msg = wintypes.MSG(message=0x02E0)
        ball.nativeEvent(b"windows_generic_MSG", sip.voidptr(ctypes.addressof(msg)))
        self.assertTrue(ball._display_timer.isActive())
        ball._display_timer.stop()
        with mock.patch.object(ball, "repaint", wraps=ball.repaint) as paint:
            ball._display_timer.timeout.emit()
            self.assertEqual(paint.call_count, 2)
        self.assertEqual(ball.mask(), QRegion(0, 0, 52, 52, QRegion.Ellipse))
        self.assertEqual(ball.size(), QSize(52, 52))

    def test_dpi_round_trip_rebuilds_buffer_and_native_mask_before_hover(self):
        ball = self.ball
        frames = []
        with (mock.patch.object(ball, "repaint", side_effect=lambda: frames.append(ball.size())),
              mock.patch.object(ball, "clearMask", wraps=ball.clearMask) as clear,
              mock.patch.object(ball, "setMask", wraps=ball.setMask) as mask):
            self.notify(0x0003)
            self.assertFalse(ball._display_timer.isActive())
            for scale, area in [(1.5, QRect(0, 0, 1067, 560)), (1, QRect(0, 0, 1600, 860))]:
                frames.clear()
                self.notify()
                self.screen.dpr = scale
                self.screen.area = area
                self.screen.logicalDotsPerInchChanged.emit(scale * 96)
                self.screen.availableGeometryChanged.emit(area)
                self.assertEqual(frames, [])
                self.flush()
                self.assertEqual(frames, [QSize(52, 51), QSize(52, 52)])
                self.assertTrue(area.contains(ball.frameGeometry()))
                self.assertEqual(ball.minimumSize(), ball.maximumSize())
                self.assertEqual(ball.mask(), QRegion(0, 0, 52, 52, QRegion.Ellipse))
                self.assertFalse(ball.mask().contains(QPoint(0, 0)))
                self.assertTrue(ball.mask().contains(QPoint(26, 26)))
            self.assertEqual(clear.call_count, 2)
            self.assertEqual(mask.call_count, 2)
            self.assertEqual(self.requests, [])

    def test_screen_rebind_and_work_area_only_change(self):
        left = _Screen(QRect(-1200, -400, 1200, 700), 2)
        self.ball.move(-900, -300)
        self.window.current = left
        self.window.screenChanged.emit(left)
        self.flush()
        self.assertEqual(self.ball.pos(), QPoint(-900, -300))
        self.screen.logicalDotsPerInchChanged.emit(144)
        self.assertFalse(self.ball._display_timer.isActive())
        with mock.patch.object(self.ball, "clearMask") as clear:
            left.area = QRect(-800, -200, 800, 520)
            left.availableGeometryChanged.emit(left.area)
            self.flush()
            self.assertEqual(self.ball.pos(), left.area.topLeft())
            clear.assert_not_called()
        self.assertEqual(self.requests, [])

    def test_hidden_then_reshown_at_new_dpr(self):
        self.notify()
        self.ball.hide()
        self.assertFalse(self.ball._display_timer.isActive())
        self.ball._sync_display()
        self.assertFalse(self.ball.isVisible())
        self.ball.show()
        self.flush()
        self.ball.hide()
        self.screen.dpr = 1.5
        self.screen.logicalDotsPerInchChanged.emit(144)
        self.assertFalse(self.ball._display_timer.isActive())
        with mock.patch.object(self.ball, "clearMask", wraps=self.ball.clearMask) as clear:
            self.ball.show()
            self.flush()
            clear.assert_called_once()
        self.assertEqual(self.requests, [])

    def test_drag_defers_sync_until_release_and_persists_only_user_move(self):
        ball = self.ball
        center = QPointF(BALL_DIAMETER / 2, BALL_DIAMETER / 2)

        def send(kind, point, button, buttons):
            QApplication.sendEvent(ball, QMouseEvent(kind, center, point, button, buttons, Qt.NoModifier))

        send(QEvent.MouseButtonPress, QPointF(ball.pos()) + center, Qt.LeftButton, Qt.LeftButton)
        send(QEvent.MouseMove, QPointF(1200, 650), Qt.NoButton, Qt.LeftButton)
        self.assertTrue(ball._dragging)
        before = ball.pos()
        self.screen.dpr = 1.5
        self.screen.area = QRect(0, 0, 1067, 560)
        self.notify()
        self.flush()
        self.assertEqual(ball.pos(), before)
        self.assertEqual(self.requests, [])
        with mock.patch.object(QApplication, "screenAt", return_value=self.screen):
            send(QEvent.MouseButtonRelease, QPointF(1200, 650), Qt.LeftButton, Qt.NoButton)
        self.flush()
        # x=1015 会使原生右沿变成 1523 + 78 = 1601，越过 1600 像素的屏幕。
        self.assertEqual(ball.pos(), QPoint(1014, 508))
        self.assertLessEqual(int(ball.x() * 1.5 + 0.5) + int(ball.width() * 1.5 + 0.5), 1600)
        self.assertEqual(self.requests, [(ball.pos(), "RIGHT")])
        self.assertFalse(ball._dpi_pending)
