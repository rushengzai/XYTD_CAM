"""鑫盈通达 CAM 52px 半透明圆形悬浮球组件。"""

from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen, QRegion
from PyQt5.QtWidgets import QAction, QApplication, QMenu, QWidget

from .tokens import BRAND_SHORT, COLORS, FONTS, MOTION
from .window_effects import motion_duration
from .window_utils import load_logo_pixmap

BALL_DIAMETER = 52
IDLE_OPACITY = 0.75
HOVER_OPACITY = 1.0
DRAG_THRESHOLD_PX = 5


class _FloatingBallWidget(QWidget):
    """可自由拖动的 52px 半透明圆形悬浮球：平时 75% 透明，悬停变实心，单击展开，右键快捷菜单。"""

    expand_requested = pyqtSignal()
    exit_requested = pyqtSignal()
    position_changed = pyqtSignal(QPoint, str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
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
            if was_dragging:
                screen = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
                screen_name = ""
                if screen is not None:
                    geo = screen.availableGeometry()
                    cx = max(geo.x(), min(self.x(), geo.x() + max(0, geo.width() - self.width())))
                    cy = max(geo.y(), min(self.y(), geo.y() + max(0, geo.height() - self.height())))
                    if cx != self.x() or cy != self.y():
                        self.move(cx, cy)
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

        # 球体底盘（不透明底色配合 QRegion 椭圆裁剪与 windowOpacity，兼容 Win7/Win10/Win11）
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
            painter.fillRect(badge_rect, QColor("#FFFFFF"))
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
