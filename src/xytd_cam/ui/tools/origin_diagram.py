"""原稿外形及现有 Profile 的等比叠加预览。"""
from math import isfinite

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QWidget

from ..theme.tokens import COLORS, FONTS, RADII, SPACING


class OriginDiagram(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setMinimumSize(240, 180)
        self.outline = self.profile = ()
        self.bounds = None
        self.marker = None
        self.anchor = None

    def display(self, outline=(), profile=(), *, anchor=None):
        self.outline, self.profile = outline, profile
        self.anchor = anchor
        points = [(x, y) for line in (*outline, *profile)
                  for x, y in (line[:2], line[2:]) if isfinite(x) and isfinite(y)]
        self.bounds = None
        if points:
            xs, ys = zip(*points)
            self.bounds = min(xs), min(ys), max(xs), max(ys)
        self.update()

    def _draw_anchor(self, painter, center):
        halo = QColor(COLORS.bg_surface)
        halo.setAlpha(210)
        painter.setPen(QPen(halo, 3.6, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        arm = 9.0
        for dx, dy in ((arm, 0.0), (0.0, arm)):
            painter.drawLine(QPointF(center.x() - dx, center.y() - dy),
                             QPointF(center.x() + dx, center.y() + dy))
        painter.drawEllipse(center, 5.0, 5.0)

        fg = QColor(COLORS.text_primary)
        painter.setPen(QPen(fg, 1.6, Qt.SolidLine, Qt.RoundCap))
        for dx, dy in ((arm, 0.0), (0.0, arm)):
            painter.drawLine(QPointF(center.x() - dx, center.y() - dy),
                             QPointF(center.x() + dx, center.y() + dy))
        painter.drawEllipse(center, 5.0, 5.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS.brand_fg))
        painter.drawEllipse(center, 2.0, 2.0)

    def _draw_marker(self, painter, point):
        danger = QColor(COLORS.status_danger_fg)
        glow = QColor(danger)
        glow.setAlpha(56)
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(point, 9.5, 9.5)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(danger, 1.8, Qt.SolidLine, Qt.RoundCap))
        ring = 6.0
        tick = 3.5
        painter.drawEllipse(point, ring, ring)
        for sx, sy in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
            painter.drawLine(
                QPointF(point.x() + sx * ring, point.y() + sy * ring),
                QPointF(point.x() + sx * (ring + tick), point.y() + sy * (ring + tick)),
            )
        painter.setPen(Qt.NoPen)
        painter.setBrush(danger)
        painter.drawEllipse(point, 2.2, 2.2)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        panel = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(panel, RADII.control, RADII.control)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS.bg_header_tint))
        painter.drawPath(clip)

        if not self.bounds:
            empty_font = QFont(FONTS.ui)
            empty_font.setPixelSize(FONTS.body_size)
            painter.setFont(empty_font)
            painter.setPen(QColor(COLORS.text_secondary))
            painter.drawText(panel, Qt.AlignCenter, "暂无外形数据")
            painter.setPen(QPen(QColor(COLORS.border), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(panel, RADII.control, RADII.control)
            return

        font = QFont(FONTS.mono)
        font.setPixelSize(max(FONTS.small_size, 12))
        fm = QFontMetrics(font)
        bar_h = max(24.0, float(fm.height() + 8))

        top_bar = QRectF(panel.left(), panel.top(), panel.width(), bar_h)
        bot_bar = QRectF(panel.left(), panel.bottom() - bar_h, panel.width(), bar_h)
        canvas = QRectF(panel.left(), top_bar.bottom(), panel.width(),
                        max(1.0, bot_bar.top() - top_bar.bottom()))

        left, bottom, right, top = self.bounds
        pad = float(SPACING.md)
        frame = canvas.adjusted(pad, pad, -pad, -pad)
        w, h = right - left, top - bottom
        scale = min(max(frame.width(), 1.0) / max(w, 1e-9),
                    max(frame.height(), 1.0) / max(h, 1e-9))
        x0 = frame.center().x() - w * scale / 2.0
        y0 = frame.center().y() + h * scale / 2.0

        painter.save()
        painter.setClipPath(clip)

        # 仅在中间画布区绘制网格与几何图形，杜绝穿透顶底坐标栏。
        painter.save()
        painter.setClipRect(canvas)
        grid = QColor(COLORS.border_strong)
        grid.setAlpha(64)
        painter.setPen(QPen(grid, 1.0))
        step = SPACING.lg
        gx = int(canvas.left()) + step
        while gx < canvas.right():
            painter.drawLine(QPointF(gx, canvas.top()), QPointF(gx, canvas.bottom()))
            gx += step
        gy = int(canvas.top()) + step
        while gy < canvas.bottom():
            painter.drawLine(QPointF(canvas.left(), gy), QPointF(canvas.right(), gy))
            gy += step

        painter.setBrush(Qt.NoBrush)
        for points, color, style in (
            (self.outline, COLORS.brand_fg, Qt.SolidLine),
            (self.profile, COLORS.status_warn_fg, Qt.DashLine),
        ):
            path = QPainterPath()
            for x, y, x2, y2 in points:
                if not all(map(isfinite, (x, y, x2, y2))):
                    continue
                path.moveTo(QPointF(x0 + (x - left) * scale, y0 - (y - bottom) * scale))
                path.lineTo(QPointF(x0 + (x2 - left) * scale, y0 - (y2 - bottom) * scale))
            painter.setPen(QPen(QColor(color), 2.0, style, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)

        if self.anchor is not None and all(map(isfinite, self.anchor)):
            ax, ay = self.anchor
            self._draw_anchor(painter, QPointF(x0 + (ax - left) * scale, y0 - (ay - bottom) * scale))
        if self.marker is not None and all(map(isfinite, self.marker)):
            mx, my = self.marker
            self._draw_marker(painter, QPointF(x0 + (mx - left) * scale, y0 - (my - bottom) * scale))
        painter.restore()

        # 顶底坐标栏铺独立底色与细分割线，保证读数锐利清晰。
        bar_bg = QColor(COLORS.bg_surface)
        painter.fillRect(top_bar, bar_bg)
        painter.fillRect(bot_bar, bar_bg)
        painter.setPen(QPen(QColor(COLORS.border), 1.0))
        painter.drawLine(QPointF(panel.left(), top_bar.bottom()),
                         QPointF(panel.right(), top_bar.bottom()))
        painter.drawLine(QPointF(panel.left(), bot_bar.top()),
                         QPointF(panel.right(), bot_bar.top()))

        painter.setFont(font)
        painter.setPen(QColor(COLORS.text_primary))
        painter.drawText(top_bar.adjusted(SPACING.sm, 0, -SPACING.sm, 0), Qt.AlignCenter,
                         f"{w:.4f} × {h:.4f} mm")
        x, y = self.anchor if self.anchor is not None else (left, bottom)
        label = "基准 " if self.anchor is not None else ""
        painter.drawText(bot_bar.adjusted(SPACING.sm, 0, -SPACING.sm, 0), Qt.AlignCenter,
                         f"{label}X {x:.4f}   Y {y:.4f}")
        painter.restore()

        painter.setPen(QPen(QColor(COLORS.border), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(panel, RADII.control, RADII.control)
