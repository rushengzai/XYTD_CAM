"""Display changes deferred during minimization or a floating-ball drag."""

from unittest import mock

from PyQt5.QtCore import QEvent, QPointF, QRect, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication


class _DockDisplayCases:
    def test_secondary_line_result_rechecks_on_delayed_restore(self):
        dialog, handle, calls = self.open_line("analyze_width_spacing")
        other = type(self.screen)("B", QRect(-1920, 0, 1920, 1040), 1.0)
        panel = self.dock.frameGeometry()
        dialog.move(-1820, 90)
        handle.current = other
        handle.screenChanged.emit(other)
        QTest.qWait(180)
        self.assertTrue(other.area.contains(dialog.frameGeometry()))
        dialog.showMinimized()
        before = dialog.frameGeometry()
        other.area, other.scale = QRect(-1920, 0, 1067, 560), 1.5
        self.assertFalse(other.area.contains(before))
        other.availableGeometryChanged.emit(other.area)
        QTest.qWait(240)
        self.assertTrue(dialog.isMinimized())
        self.assertEqual(dialog.frameGeometry(), before)
        dialog.showNormal()
        QTest.qWait(200)
        self.assertFalse(dialog.isMinimized())
        self.assertEqual(self.dock.frameGeometry(), panel)
        self.assert_line_fits(dialog, other.area, calls)
        self.front.assert_not_called()

    def test_line_result_rechecks_after_ball_drag_outlasts_display_change(self):
        dialog, _, calls = self.open_line("line_check")
        ball = self.collapse()
        QTest.qWait(180)
        before = dialog.frameGeometry()
        center = QPointF(ball.rect().center())
        target = QPointF(1027, 126)
        self.enterContext(mock.patch.object(QApplication, "screenAt", return_value=self.screen))

        def send(kind, point, button, buttons):
            QApplication.sendEvent(ball, QMouseEvent(kind, center, point, button, buttons, Qt.NoModifier))

        send(QEvent.MouseButtonPress, QPointF(ball.pos()) + center, Qt.LeftButton, Qt.LeftButton)
        send(QEvent.MouseMove, target, Qt.NoButton, Qt.LeftButton)
        self.assertTrue(ball._dragging)
        self.screen.area, self.screen.scale = QRect(0, 0, 1067, 560), 1.5
        self.assertFalse(self.screen.area.contains(before))
        self.screen.availableGeometryChanged.emit(self.screen.area)
        QTest.qWait(240)
        self.assertEqual(dialog.frameGeometry(), before)
        send(QEvent.MouseButtonRelease, target, Qt.LeftButton, Qt.NoButton)
        QTest.qWait(200)
        self.assertFalse(ball._dragging)
        self.assertTrue(ball.isVisible())
        self.assertFalse(self.dock.isVisible())
        self.assert_line_fits(dialog, self.screen.area, calls)
        self.assertFalse(ball.frameGeometry().intersects(dialog.frameGeometry()))
        self.front.assert_not_called()
