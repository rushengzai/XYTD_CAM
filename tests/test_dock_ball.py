from __future__ import annotations

import unittest
from unittest import mock

from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication, QDialog

from xytd_cam.contracts import GenesisConnectionStatus
from xytd_cam.ui.dock.dock_ball import BALL_DIAMETER, HOVER_OPACITY, IDLE_OPACITY
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT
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


class DockFloatingBallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._tracked = []
        self._theme_mgr = get_theme_manager()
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

    def test_drag_to_shorter_screen_keeps_ball_and_wake_on_that_screen(self) -> None:
        primary = _FakeScreen("DISPLAY1", QRect(0, 0, 1920, 1040))
        target = QRect(-1280, 0, 1280, 680)
        secondary = _FakeScreen("DISPLAY2", target)
        screens = [primary, secondary]

        def screen_at(point):
            return next((s for s in screens if s.availableGeometry().contains(point)), None)

        with (
            mock.patch.object(QApplication, "screens", return_value=screens),
            mock.patch.object(QApplication, "primaryScreen", return_value=primary),
            mock.patch.object(QApplication, "screenAt", side_effect=screen_at),
            mock.patch("xytd_cam.ui.dock.dock_window.bring_to_front"),
            mock.patch("xytd_cam.ui.dock.dock_status.bring_to_front"),
            mock.patch("xytd_cam.ui.dock.dock_status.set_window_topmost"),
        ):
            # 第二次在副屏下部松手，此时旧窗口中心已落到屏外。
            for y in (40, 400):
                with self.subTest(y=y):
                    dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
                    ball = dock.floating_ball
                    for widget in (dock, ball):
                        widget.setAttribute(Qt.WA_DontShowOnScreen)
                    dock.show()
                    self._app.processEvents()
                    ball.move(100, 100)
                    offset = dock.drag_bar.geometry().center()
                    destination = QPoint(-400, y)
                    for kind, pos, button, buttons in (
                        (QEvent.MouseButtonPress, dock.pos(), Qt.LeftButton, Qt.LeftButton),
                        (QEvent.MouseMove, destination, Qt.NoButton, Qt.LeftButton),
                        (QEvent.MouseButtonRelease, destination, Qt.LeftButton, Qt.NoButton),
                    ):
                        QApplication.sendEvent(dock, QMouseEvent(
                            kind, QPointF(offset), QPointF(pos + offset), button, buttons, Qt.NoModifier,
                        ))
                    self.assertEqual(dock._dock_screen, secondary.name())
                    self.assertEqual((dock.width(), dock.height()), dock._expanded_size(secondary))
                    frame = dock.frameGeometry()
                    self.assertTrue(target.contains(frame))
                    self.assertFalse(ball.isVisible())
                    self.assertIs(screen_at(ball.frameGeometry().center()), primary)
                    dock.btn_ball.click()
                    self.assertTrue(ball.isVisible())
                    self.assertEqual(ball.frameGeometry().topRight(), frame.topRight())
                    dock._wake_from_single_instance()
                    self.assertTrue(dock.isVisible())
                    self.assertFalse(ball.isVisible())
                    self.assertEqual(dock.frameGeometry(), frame)

    def test_header_space_and_floating_ball_lifecycle(self) -> None:
        screen = _FakeScreen("DISPLAY1", QRect(0, 0, 1920, 1080))
        with mock.patch.object(QApplication, "screens", return_value=[screen]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=screen), \
             mock.patch.object(QApplication, "screenAt", return_value=screen):
            dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
            dock.show()
            self._app.processEvents()

            # 1. 顶栏精简：已移除置顶/贴边/收条 3 键，新增悬浮球键，标题完整不截断
            self.assertFalse(hasattr(dock, "btn_pin"))
            self.assertFalse(hasattr(dock, "btn_side"))
            self.assertFalse(hasattr(dock, "btn_collapse"))
            self.assertTrue(hasattr(dock, "btn_ball"))
            self.assertTrue(bool(dock.windowFlags() & Qt.WindowStaysOnTopHint))
            title_w = dock.title_label.fontMetrics().horizontalAdvance(dock.title_label.text())
            self.assertLessEqual(title_w, dock.title_label.width())

            # 2. 点击变小球：隐藏主窗、显示 52x52 圆形裁剪半透明悬浮球、支持双主题与状态点渲染
            orig_quit_policy = self._app.quitOnLastWindowClosed()
            dock.btn_ball.click()
            self._app.processEvents()
            ball = dock.floating_ball
            self.assertTrue(dock._collapsed)
            self.assertFalse(dock.isVisible())
            self.assertTrue(ball.isVisible())
            self.assertFalse(ball.mask().isEmpty())
            self.assertEqual((ball.width(), ball.height()), (BALL_DIAMETER, BALL_DIAMETER))
            self.assertAlmostEqual(ball.windowOpacity(), IDLE_OPACITY, places=2)
            self.assertFalse(self._app.quitOnLastWindowClosed())

            # 悬停变实心，移出恢复 75% 半透明（减动效直达方便断言）
            with mock.patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
                QApplication.sendEvent(ball, QEvent(QEvent.Enter))
                self.assertAlmostEqual(ball.windowOpacity(), HOVER_OPACITY, places=2)
                QApplication.sendEvent(ball, QEvent(QEvent.Leave))
                self.assertAlmostEqual(ball.windowOpacity(), IDLE_OPACITY, places=2)

            for theme in (THEME_LIGHT, THEME_DARK):
                self._theme_mgr.apply_theme(theme, persist=False)
                dock._apply_connection_status(GenesisConnectionStatus(connected=True, message="在线"))
                self.assertFalse(ball.grab().isNull())
                dock._apply_connection_status(GenesisConnectionStatus(connected=False, message="未连接"))
                self.assertFalse(ball.grab().isNull())

            # 3. 拖动小球自由停放（超过阈值不触发展开，出屏自动钳位）
            ball.move(400, 300)
            press_pt = QPointF(26, 26)
            QApplication.sendEvent(
                ball,
                QMouseEvent(QEvent.MouseButtonPress, press_pt, QPointF(426, 326), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier),
            )
            QApplication.sendEvent(
                ball,
                QMouseEvent(QEvent.MouseMove, press_pt, QPointF(1960, 1060), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier),
            )
            QApplication.sendEvent(
                ball,
                QMouseEvent(QEvent.MouseButtonRelease, press_pt, QPointF(1960, 1060), Qt.LeftButton, Qt.NoButton, Qt.NoModifier),
            )
            self.assertTrue(dock._collapsed)
            self.assertTrue(ball.isVisible())
            self.assertLessEqual(ball.x() + ball.width(), 1920)
            self.assertLessEqual(ball.y() + ball.height(), 1080)

            # 3.5 小球态期间打开并关闭子窗口不会误触发工作台退出
            sub = QDialog()
            sub.show()
            sub.close()
            self._app.processEvents()
            self.assertFalse(dock._closed)
            self.assertTrue(ball.isVisible())
            self.assertFalse(self._app.quitOnLastWindowClosed())

            # 4. 单击小球：在小球附近就近展开并自动防出屏，恢复退出策略
            cur_g = QPointF(ball.x() + 26, ball.y() + 26)
            QApplication.sendEvent(
                ball,
                QMouseEvent(QEvent.MouseButtonPress, press_pt, cur_g, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier),
            )
            QApplication.sendEvent(
                ball,
                QMouseEvent(QEvent.MouseButtonRelease, press_pt, cur_g, Qt.LeftButton, Qt.NoButton, Qt.NoModifier),
            )
            self._app.processEvents()
            self.assertFalse(dock._collapsed)
            self.assertTrue(dock.isVisible())
            self.assertFalse(ball.isVisible())
            self.assertEqual(self._app.quitOnLastWindowClosed(), orig_quit_policy)
            self.assertLessEqual(dock.x() + dock.width(), 1920)
            self.assertLessEqual(dock.y() + dock.height(), 1080)

            # 5. 外部单实例唤醒（主窗在小球态被 show）自动隐藏小球防止双窗并存
            dock._set_collapsed(True)
            self.assertTrue(ball.isVisible())
            dock.show()
            self._app.processEvents()
            self.assertFalse(dock._collapsed)
            self.assertFalse(ball.isVisible())
            self.assertEqual(self._app.quitOnLastWindowClosed(), orig_quit_policy)

            # 6. 小球态触发退出菜单彻底关闭主窗与小球
            dock._set_collapsed(True)
            ball.exit_requested.emit()
            self._app.processEvents()
            self.assertTrue(dock._closed)
            self.assertFalse(ball.isVisible())
            self.assertEqual(self._app.quitOnLastWindowClosed(), orig_quit_policy)


if __name__ == "__main__":
    unittest.main()
