"""原稿外形及现有 Profile 的等比叠加预览。"""
from math import isfinite

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QWidget

from .tokens import COLORS, FONTS, RADII, SPACING


class OriginDiagram(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setMinimumSize(240, 164)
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

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        panel = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(QPen(QColor(COLORS.border)))
        painter.setBrush(QColor(COLORS.bg_header_tint))
        painter.drawRoundedRect(panel, RADII.control, RADII.control)
        if not self.bounds:
            painter.setPen(QColor(COLORS.text_secondary))
            painter.drawText(panel, Qt.AlignCenter, "暂无外形数据")
            return

        left, bottom, right, top = self.bounds
        margin = SPACING.lg * 2
        frame = panel.adjusted(margin, margin, -margin, -margin)
        w, h = right - left, top - bottom
        scale = min(frame.width() / max(w, 1e-9), frame.height() / max(h, 1e-9))
        x0 = frame.center().x() - w * scale / 2
        y0 = frame.center().y() + h * scale / 2
        grid = QColor(COLORS.border_strong)
        grid.setAlpha(80)
        painter.setPen(QPen(grid, 1))
        for x in range(SPACING.lg, self.width() - SPACING.sm, SPACING.lg):
            painter.drawLine(x, 1, x, self.height() - 1)
        for y in range(SPACING.lg, self.height() - SPACING.sm, SPACING.lg):
            painter.drawLine(1, y, self.width() - 1, y)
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
            painter.setPen(QPen(QColor(color), 2, style, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)
        if self.marker:
            x, y = self.marker
            point = QPointF(x0 + (x - left) * scale, y0 - (y - bottom) * scale)
            painter.setPen(QPen(QColor(COLORS.status_danger_fg), 2))
            painter.drawEllipse(point, RADII.badge, RADII.badge)
        elif self.anchor is not None:
            x, y = self.anchor
            center = QPointF(x0 + (x - left) * scale, y0 - (y - bottom) * scale)
            painter.setPen(QPen(QColor(COLORS.text_primary), 2))
            for arm in (QPointF(SPACING.sm, 0), QPointF(0, SPACING.sm)):
                painter.drawLine(center - arm, center + arm)
        painter.setPen(QColor(COLORS.text_secondary))
        font = QFont(FONTS.mono)
        font.setPixelSize(FONTS.small_size)
        painter.setFont(font)
        painter.drawText(QRectF(0, 0, panel.width(), margin), Qt.AlignCenter,
                         f"{w:.4f} × {h:.4f} mm")
        x, y = self.anchor if self.anchor is not None else (left, bottom)
        label = "基准 " if self.anchor is not None else ""
        painter.drawText(QRectF(0, panel.bottom() - margin, panel.width(), margin),
                         Qt.AlignCenter, f"{label}X {x:.4f}   Y {y:.4f}")
