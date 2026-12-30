"""鑫盈通达 CAM 52px 半透明圆形悬浮球组件。"""

from __future__ import annotations

from ctypes import wintypes
from typing import Optional

from PyQt5 import sip
from PyQt5.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRectF, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen, QRegion
from PyQt5.QtWidgets import QAction, QApplication, QMenu, QWidget

from ..theme.tokens import BRAND_SHORT, COLORS, FONTS, LIGHT_COLORS, MOTION
from ..theme.window_effects import motion_duration
from ..widgets.window_utils import load_logo_pixmap

BALL_DIAMETER = 52
IDLE_OPACITY = 0.75
HOVER_OPACITY = 1.0
DRAG_THRESHOLD_PX = 5
_WM_DPICHANGED = 0x02E0


def clamp_dock_position(x: int, y: int, width: int, height: int, screen, *, margin: int = 0) -> QPoint:
    """按 Qt 分别换算位置与尺寸的方式，避免缩放后右沿或底沿多一个物理像素。"""
    area = screen.availableGeometry()
    scale = float(screen.devicePixelRatio())

    def bound(value, origin, span, size):
        last = span - size - margin
        # 1600 / 1.5 → 1067，且即便总长度是整数，位置、尺寸也可能各向上取整半像素。
        if not margin and (not (span * scale).is_integer()
                           or int(last * scale + 0.5) + int(size * scale + 0.5) > int(span * scale)):
            last -= 1
        return max(origin + margin, min(int(value), origin + last))

    return QPoint(bound(x, area.x(), area.width(), width), bound(y, area.y(), area.height(), height))


class _FloatingBallWidget(QWidget):
    """可自由拖动的 52px 半透明圆形悬浮球：平时 75% 透明，悬停变实心，单击展开，右键快捷菜单。"""

    expand_requested = pyqtSignal()
    exit_requested = pyqtSignal()
    position_changed = pyqtSignal(QPoint, str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._display_window = self._display_screen = None
        self._last_dpr = None
        self._dpi_pending = False
        self._display_timer = QTimer(self)
        self._display_timer.setSingleShot(True)
        self._display_timer.setInterval(80)
        self._display_timer.timeout.connect(self._sync_display)
        self.setObjectName("dockFloatingBall")
        self.setWindowTitle(f"{BRAND_SHORT} 悬浮球")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setFixedSize(BALL_DIAMETER, BALL_DIAMETER)
        self.setMask(QRegion(0, 0, BALL_DIAMETER, BALL_DIAMETER, QRegion.Ellipse))
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setWindowOpacity(IDLE_OPACITY)

        self._connected = False
        self._status_text = "检测连接中…"
        self._hovered = False
        self._pressing = False
        self._dragging = False
        self._press_global: Optional[QPoint] = None
        self._drag_offset: Optional[QPoint] = None
        self._opacity_anim: Optional[QPropertyAnimation] = None
        self._logo_pixmap = load_logo_pixmap(28)
        self._update_tooltip()

    @pyqtSlot()
    def _schedule_display(self) -> None:
        if self.isVisible():
            self._display_timer.start()

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG" and wintypes.MSG.from_address(int(message)).message == _WM_DPICHANGED:
            self._dpi_pending = True
            self._schedule_display()
        return super().nativeEvent(event_type, message)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._schedule_display()

    def _bind_screen(self):
        window = self.windowHandle()
        if window is None:
            return None
        if window is not self._display_window:
            if self._display_window is not None and not sip.isdeleted(self._display_window):
                self._display_window.screenChanged.disconnect(self._schedule_display)
            self._display_window = window
            window.screenChanged.connect(self._schedule_display)
        screen = window.screen()
        if screen is not self._display_screen:
            old = self._display_screen
            if old is not None and not sip.isdeleted(old):
                old.logicalDotsPerInchChanged.disconnect(self._schedule_display)
                old.availableGeometryChanged.disconnect(self._schedule_display)
            self._display_screen = screen
            if screen is not None:
                screen.logicalDotsPerInchChanged.connect(self._schedule_display)
                screen.availableGeometryChanged.connect(self._schedule_display)
        return screen

    def _clamp_to_screen(self, screen) -> None:
        geo = screen.availableGeometry()
        if not geo.isValid():
            return
        target = clamp_dock_position(self.x(), self.y(), self.width(), self.height(), screen)
        if self.pos() != target:
            self.move(target)

    def _sync_display(self) -> None:
        if not self.isVisible() or self._pressing or self._dragging:
            return
        screen = self._bind_screen()
        if screen is None:
            return
        self._clamp_to_screen(screen)
        dpr = screen.devicePixelRatio()
        if not self._dpi_pending and dpr == self._last_dpr:
            return
        rebuild = self._dpi_pending or self._last_dpr is not None
        self._dpi_pending = False
        # Qt 5 保留同一逻辑尺寸的后备缓冲和相同的遮罩。换倍率时先让缓冲
        # 重建，再重新下发原生圆形区域，避免等到悬停才刷新或留下方角。
        if rebuild:
            self.setFixedSize(BALL_DIAMETER, BALL_DIAMETER - 1)
            self.repaint()
            self.setFixedSize(BALL_DIAMETER, BALL_DIAMETER)
        self._last_dpr = dpr
        self.clearMask()
        self.setMask(QRegion(self.rect(), QRegion.Ellipse))
        self.repaint()

    def set_status(self, connected: bool, status_text: str) -> None:
        self._connected = bool(connected)
        self._status_text = (status_text or "").strip() or ("已连接" if self._connected else "未连接")
        self._update_tooltip()
        self.update()

    def refresh_theme(self) -> None:
        self._logo_pixmap = load_logo_pixmap(28)
        self.update()

    def _update_tooltip(self) -> None:
        self.setToolTip(f"{BRAND_SHORT}（{self._status_text}）\n单击展开 · 按住拖动 · 右键菜单")

    def _animate_opacity(self, target: float) -> None:
        target = max(0.1, min(1.0, float(target)))
        if self._opacity_anim is not None:
            self._opacity_anim.stop()
        dur = motion_duration(MOTION.micro) if self.isVisible() else 0
        if dur <= 0 or abs(self.windowOpacity() - target) < 1e-3:
            self.setWindowOpacity(target)
            return
        anim = self._opacity_anim
        if anim is None:
            anim = QPropertyAnimation(self, b"windowOpacity", self)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            self._opacity_anim = anim
        anim.setDuration(dur)
        anim.setStartValue(self.windowOpacity())
        anim.setEndValue(target)
        anim.start()

    def _sync_opacity(self) -> None:
        active = self._hovered or self._pressing or self._dragging
        self._animate_opacity(HOVER_OPACITY if active else IDLE_OPACITY)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._sync_opacity()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._sync_opacity()
        self.update()
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._display_timer.stop()
        self._hovered = False
        self._pressing = False
        self._dragging = False
        self._press_global = None
        self._drag_offset = None
        if self._opacity_anim is not None:
            self._opacity_anim.stop()
        self.setWindowOpacity(IDLE_OPACITY)
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._pressing = True
            self._dragging = False
            self._press_global = event.globalPos()
            self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            self._sync_opacity()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._pressing and self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            if not self._dragging and self._press_global is not None:
                delta = event.globalPos() - self._press_global
                if (delta.x() * delta.x() + delta.y() * delta.y()) >= DRAG_THRESHOLD_PX * DRAG_THRESHOLD_PX:
                    self._dragging = True
                    self.setCursor(QCursor(Qt.ClosedHandCursor))
            if self._dragging:
                self.move(event.globalPos() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._pressing:
            was_dragging = self._dragging
            self._pressing = False
            self._dragging = False
            self._press_global = None
            self._drag_offset = None
            self.setCursor(QCursor(Qt.PointingHandCursor))
            self._schedule_display()
            if was_dragging:
                screen = QApplication.screenAt(self.frameGeometry().center()) or self.screen() or QApplication.primaryScreen()
                screen_name = ""
                if screen is not None:
                    self._clamp_to_screen(screen)
                    if hasattr(screen, "name") and screen.name():
                        screen_name = screen.name().strip()
                self.position_changed.emit(self.pos(), screen_name)
                self._sync_opacity()
            else:
                self.expand_requested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_expand = QAction("展开工作台", menu)
        act_expand.triggered.connect(self.expand_requested.emit)
        menu.addAction(act_expand)
        menu.addSeparator()
        act_exit = QAction("退出工作台", menu)
        act_exit.triggered.connect(self.exit_requested.emit)
        menu.addAction(act_exit)
        menu.exec_(event.globalPos())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        # 球体底盘（不透明底色配合 QRegion 椭圆裁剪与 windowOpacity）
        bg_color = QColor(COLORS.bg_header_tint if (self._hovered or self._pressing) else COLORS.bg_surface)
        border_color = QColor(COLORS.brand_primary if (self._hovered or self._pressing) else COLORS.border_brand)
        border_w = 2.2 if (self._hovered or self._pressing) else 1.8

        painter.fillRect(self.rect(), bg_color)
        body_rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        painter.setPen(QPen(border_color, border_w))
        painter.setBrush(bg_color)
        painter.drawEllipse(body_rect)

        # 内层微装饰细环，提升精密仪控质感
        inner_rect = body_rect.adjusted(2.5, 2.5, -2.5, -2.5)
        ring_color = QColor(COLORS.brand_primary)
        ring_color.setAlpha(46 if (self._hovered or self._pressing) else 26)
        painter.setPen(QPen(ring_color, 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(inner_rect)

        # 居中品牌 Logo（圆形裁剪徽章承托，消除深色模式下原图白底方块感）
        if self._logo_pixmap is not None and not self._logo_pixmap.isNull():
            badge_d = 32.0
            badge_rect = QRectF(
                (self.width() - badge_d) / 2.0,
                (self.height() - badge_d) / 2.0,
                badge_d,
                badge_d,
            )
            painter.save()
            clip = QPainterPath()
            clip.addEllipse(badge_rect)
            painter.setClipPath(clip)
            painter.fillRect(badge_rect, QColor(LIGHT_COLORS.bg_surface))
            dpr = max(1.0, float(self._logo_pixmap.devicePixelRatio()))
            lw = self._logo_pixmap.width() / dpr
            lh = self._logo_pixmap.height() / dpr
            lx = (self.width() - lw) / 2.0
            ly = (self.height() - lh) / 2.0
            painter.drawPixmap(QRectF(lx, ly, lw, lh), self._logo_pixmap, QRectF(self._logo_pixmap.rect()))
            painter.restore()
            painter.setPen(QPen(ring_color, 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(badge_rect)
        else:
            painter.setPen(QColor(COLORS.brand_fg))
            font = QFont(FONTS.family, 9, QFont.Bold)
            painter.setFont(font)
            painter.drawText(body_rect, Qt.AlignCenter, "CAM")

        # 右下角 Genesis 在线状态圆点（完全落在 52px 椭圆遮罩内侧，带底色描边隔离）
        dot_d = 9.0
        dot_rect = QRectF(self.width() - dot_d - 7.5, self.height() - dot_d - 7.5, dot_d, dot_d)
        dot_color = QColor(COLORS.brand_accent if self._connected else COLORS.text_muted)
        painter.setPen(QPen(bg_color, 1.6))
        painter.setBrush(dot_color)
        painter.drawEllipse(dot_rect)
        painter.end()
