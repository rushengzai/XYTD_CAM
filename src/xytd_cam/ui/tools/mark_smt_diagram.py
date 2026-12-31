"""Mark smt diagram."""

from __future__ import annotations

import math
from typing import Optional, Tuple
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget
from xytd_cam.contracts import MarkSmtCorner
from ..theme.tokens import COLORS, FONTS, RADII


def _fmt_mm(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _estimate_conflict_points(
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
    edge_side: str,
    edge_x: float,
    edge_y: float,
) -> Tuple[Tuple[float, float, float, float, bool], ...]:
    """越界态下估算四角理论点位，用于绘制半透明红虚线冲突位置。"""
    from xytd_cam.modules.add_mark_smt import _DEFAULT_ASYM, _DEFAULT_SPACING

    if not all(math.isfinite(v) for v in (xmin, ymin, xmax, ymax, edge_x, edge_y)):
        return ()
    lx, rx = xmin + edge_x, xmax - edge_x
    by, ty = ymin + edge_y, ymax - edge_y
    if edge_side == "top_bottom":
        return (
            (lx, by, lx + _DEFAULT_SPACING, by, False),
            (lx, ty, lx + _DEFAULT_SPACING, ty, False),
            (rx, ty, rx - _DEFAULT_SPACING, ty, False),
            (rx, by, rx - _DEFAULT_SPACING - _DEFAULT_ASYM, by, True),
        )
    return (
        (lx, by, lx, by + _DEFAULT_SPACING, False),
        (lx, ty, lx, ty - _DEFAULT_SPACING, False),
        (rx, ty, rx, ty - _DEFAULT_SPACING, False),
        (rx, by, rx, by + _DEFAULT_SPACING + _DEFAULT_ASYM, True),
    )


class _MarkSmtBlueprintCanvas(QWidget):
    """自绘等比板框空间蓝图：实时呈现工艺边带、四角 SMT/MARK 靶点与右下角防呆偏置标尺。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_EDGE_X, _DEFAULT_EDGE_Y

        super().__init__(parent)
        self._xmin = 0.0
        self._ymin = 0.0
        self._xmax = 240.0
        self._ymax = 180.0
        self._edge_side = "left_right"
        self._edge_x = _DEFAULT_EDGE_X
        self._edge_y = _DEFAULT_EDGE_Y
        self._include_labels = True
        self._add_gko_frame = True
        self._corners: Tuple[MarkSmtCorner, ...] = ()
        self._error = ""
        self.setMinimumSize(320, 210)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_state(
        self,
        *,
        xmin: float,
        ymin: float,
        xmax: float,
        ymax: float,
        edge_side: str,
        edge_x: float,
        edge_y: float,
        corners: Tuple[MarkSmtCorner, ...],
        include_labels: bool = True,
        add_gko_frame: bool = True,
        error: str = "",
    ) -> None:
        self._xmin = float(xmin)
        self._ymin = float(ymin)
        self._xmax = float(xmax)
        self._ymax = float(ymax)
        self._edge_side = edge_side
        self._edge_x = float(edge_x)
        self._edge_y = float(edge_y)
        self._include_labels = bool(include_labels)
        self._add_gko_frame = bool(add_gko_frame)
        self._corners = tuple(corners)
        self._error = error or ""
        self.update()

    def paintEvent(self, _event) -> None:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_ASYM

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        outer = QRectF(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0))

        # 1. 同心内圆角底框与精密工程网格
        painter.setPen(QPen(QColor(COLORS.status_danger_border if self._error else COLORS.border), 1.0))
        painter.setBrush(QColor(COLORS.bg_canvas))
        painter.drawRoundedRect(outer, float(RADII.control), float(RADII.control))

        clip = QPainterPath()
        clip.addRoundedRect(outer.adjusted(1.0, 1.0, -1.0, -1.0), float(RADII.control - 1), float(RADII.control - 1))
        painter.setClipPath(clip)

        grid_color = QColor(COLORS.brand_fg)
        grid_color.setAlpha(20)
        painter.setPen(QPen(grid_color, 1.0))
        step = 18
        for x in range(step, int(w), step):
            painter.drawLine(QPointF(float(x), 0.0), QPointF(float(x), h))
        for y in range(step, int(h), step):
            painter.drawLine(QPointF(0.0, float(y)), QPointF(w, float(y)))

        prof_w = self._xmax - self._xmin
        prof_h = self._ymax - self._ymin
        if prof_w <= 0 or prof_h <= 0:
            painter.setPen(QColor(COLORS.status_danger_fg))
            painter.setFont(QFont(FONTS.ui, 10, QFont.Bold))
            painter.drawText(outer, Qt.AlignCenter, "未检测到有效 Profile 板框")
            painter.end()
            return

        # 2. 顶部简洁图例（纯 QPainter 矢量自绘，零字符图标）
        self._draw_legend(painter, w)

        # 3. 等比计算板框区域（限制极端纵横比以保四角可读）
        pad_x, pad_top, pad_bottom = 28.0, 28.0, 18.0
        avail_w = max(80.0, w - pad_x * 2.0)
        avail_h = max(80.0, h - pad_top - pad_bottom)
        ratio = max(0.45, min(2.4, prof_w / prof_h))
        if avail_w / avail_h > ratio:
            bh = avail_h
            bw = bh * ratio
        else:
            bw = avail_w
            bh = bw / ratio
        bx = (w - bw) / 2.0
        by = pad_top + (avail_h - bh) / 2.0
        board_rect = QRectF(bx, by, bw, bh)

        self._draw_board(painter, board_rect)

        # 3. 工艺边虚线带
        rail_fill = QColor(COLORS.accent_copper)
        rail_fill.setAlpha(28)
        rail_pen = QPen(QColor(COLORS.accent_copper), 1.0, Qt.DashLine)
        rail = min(22.0, min(bw, bh) * 0.16)
        painter.setPen(Qt.NoPen)
        painter.setBrush(rail_fill)
        if self._edge_side == "left_right":
            painter.drawRect(QRectF(bx + 1.0, by + 1.0, rail, bh - 2.0))
            painter.drawRect(QRectF(bx + bw - rail - 1.0, by + 1.0, rail, bh - 2.0))
            painter.setPen(rail_pen)
            painter.drawLine(QPointF(bx + rail, by + 1.0), QPointF(bx + rail, by + bh - 1.0))
            painter.drawLine(QPointF(bx + bw - rail, by + 1.0), QPointF(bx + bw - rail, by + bh - 1.0))
        else:
            painter.drawRect(QRectF(bx + 1.0, by + 1.0, bw - 2.0, rail))
            painter.drawRect(QRectF(bx + 1.0, by + bh - rail - 1.0, bw - 2.0, rail))
            painter.setPen(rail_pen)
            painter.drawLine(QPointF(bx + 1.0, by + rail), QPointF(bx + bw - 1.0, by + rail))
            painter.drawLine(QPointF(bx + 1.0, by + bh - rail), QPointF(bx + bw - 1.0, by + bh - rail))

        # 4. 板中心尺寸与方向标注
        center_title = "参数越界" if self._error else ("左右工艺边" if self._edge_side == "left_right" else "上下工艺边")
        painter.setPen(QColor(COLORS.status_danger_fg if self._error else COLORS.text_secondary))
        painter.setFont(QFont(FONTS.ui, 9, QFont.Bold))
        painter.drawText(QRectF(bx, by + bh / 2.0 - 18.0, bw, 18.0), Qt.AlignCenter, center_title)
        painter.setPen(QColor(COLORS.text_muted))
        painter.setFont(QFont(FONTS.mono, 8))
        dim_line = f"{_fmt_mm(prof_w)} × {_fmt_mm(prof_h)} mm"
        painter.drawText(QRectF(bx, by + bh / 2.0 + 1.0, bw, 16.0), Qt.AlignCenter, dim_line)

        if self._error:
            self._draw_conflict_overlay(painter, board_rect, prof_w, prof_h)
            painter.end()
            return
        if not self._corners:
            painter.end()
            return

        # 5. 四角 SMT 铜色十字孔 + MARK 松绿靶点 + 右下角防呆标尺
        def _map(x_mm: float, y_mm: float) -> QPointF:
            nx = max(0.0, min(1.0, (x_mm - self._xmin) / prof_w))
            ny = max(0.0, min(1.0, (y_mm - self._ymin) / prof_h))
            # 边缘视觉最小缩进，防止极小距边时贴死边框看不清靶点
            inset = 8.0
            px = bx + inset + nx * max(1.0, bw - inset * 2.0)
            py = by + bh - inset - ny * max(1.0, bh - inset * 2.0)
            return QPointF(px, py)

        copper = QColor(COLORS.accent_copper)
        brand = QColor(COLORS.brand_fg)
        warn_fg = QColor(COLORS.status_warn_fg)
        warn_bg = QColor(COLORS.status_warn_bg)
        warn_bd = QColor(COLORS.status_warn_border)
        vis_sep = 16.0

        for corner in self._corners:
            sp = _map(corner.smt_x, corner.smt_y)
            raw_mp = _map(corner.mark_x, corner.mark_y)
            dx = raw_mp.x() - sp.x()
            dy = raw_mp.y() - sp.y()
            dist = (dx * dx + dy * dy) ** 0.5
            if dist < vis_sep and (abs(corner.mark_x - corner.smt_x) > 1e-6 or abs(corner.mark_y - corner.smt_y) > 1e-6):
                ux = (1.0 if corner.mark_x > corner.smt_x else (-1.0 if corner.mark_x < corner.smt_x else 0.0))
                uy = (-1.0 if corner.mark_y > corner.smt_y else (1.0 if corner.mark_y < corner.smt_y else 0.0))
                mp = QPointF(sp.x() + ux * vis_sep, sp.y() + uy * vis_sep)
            else:
                mp = raw_mp

            # 右下角防呆偏置虚线与微角标
            if corner.is_asymmetric:
                if self._edge_side == "left_right":
                    base_pt = _map(self._xmax - self._edge_x, self._ymin + self._edge_y)
                    if abs(sp.y() - base_pt.y()) < 14.0:
                        sp = QPointF(sp.x(), base_pt.y() - 16.0)
                        mp = QPointF(sp.x(), sp.y() - vis_sep)
                else:
                    base_pt = _map(self._xmax - self._edge_x, self._ymin + self._edge_y)
                    if abs(base_pt.x() - sp.x()) < 14.0:
                        sp = QPointF(base_pt.x() - 16.0, sp.y())
                        mp = QPointF(sp.x() - vis_sep, sp.y())
                painter.setPen(QPen(warn_fg, 1.6, Qt.DashLine))
                painter.drawLine(base_pt, sp)
                tag_rect = QRectF(sp.x() - 62.0, sp.y() - 9.0, 50.0, 17.0)
                if self._edge_side == "top_bottom":
                    tag_rect = QRectF(sp.x() - 25.0, sp.y() - 28.0, 52.0, 17.0)
                painter.setPen(QPen(warn_bd, 1.0))
                painter.setBrush(warn_bg)
                painter.drawRoundedRect(tag_rect, 4.0, 4.0)
                painter.setPen(warn_fg)
                painter.setFont(QFont(FONTS.mono, 7, QFont.Bold))
                painter.drawText(tag_rect, Qt.AlignCenter, f"+{_fmt_mm(_DEFAULT_ASYM)}")

            # SMT 铜色十字圆环
            painter.setPen(QPen(copper, 1.8))
            painter.setBrush(QColor(COLORS.bg_surface))
            painter.drawEllipse(sp, 4.8, 4.8)
            cross = QPen(copper, 1.0)
            painter.setPen(cross)
            painter.drawLine(QPointF(sp.x() - 7.5, sp.y()), QPointF(sp.x() + 7.5, sp.y()))
            painter.drawLine(QPointF(sp.x(), sp.y() - 7.5), QPointF(sp.x(), sp.y() + 7.5))

            # MARK 松绿同心靶点
            ring = QColor(brand)
            ring.setAlpha(135)
            painter.setPen(QPen(ring, 1.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(mp, 6.8, 6.8)
            painter.setPen(Qt.NoPen)
            painter.setBrush(brand)
            painter.drawEllipse(mp, 3.2, 3.2)

            if self._include_labels:
                is_left = "L" in corner.corner.upper() or corner.mark_x < (self._xmin + self._xmax) / 2.0
                lx = mp.x() + (9.0 if is_left else -18.0)
                painter.setPen(brand)
                painter.setFont(QFont(FONTS.mono, 8, QFont.Bold))
                painter.drawText(QRectF(lx, mp.y() - 7.0, 14.0, 14.0), Qt.AlignCenter, "M")

        painter.end()

    def _draw_board(self, painter: QPainter, board_rect: QRectF) -> None:
        board_fill = QColor(COLORS.status_danger_bg if self._error else COLORS.bg_hover)
        board_stroke = QColor(COLORS.status_danger_fg if self._error else COLORS.brand_primary)
        painter.setPen(QPen(board_stroke, 1.8))
        painter.setBrush(board_fill)
        painter.drawRoundedRect(board_rect, 3.0, 3.0)
        if self._add_gko_frame and not self._error:
            painter.setPen(QPen(QColor(COLORS.status_info_fg), 1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(board_rect.adjusted(-3.0, -3.0, 3.0, 3.0))

    def _draw_legend(self, painter: QPainter, w: float) -> None:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_ASYM

        y_mid = 13.0
        painter.setFont(QFont(FONTS.ui, 7))
        if self._error:
            danger = QColor(COLORS.status_danger_fg)
            danger_soft = QColor(danger)
            danger_soft.setAlpha(185)
            x1 = 12.0
            painter.setPen(QPen(danger_soft, 1.4, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(x1 + 4.5, y_mid), 4.0, 4.0)
            painter.setPen(danger)
            painter.drawText(QRectF(x1 + 12.0, 5.0, 128.0, 16.0), Qt.AlignVCenter | Qt.AlignLeft, "冲突位置（越界）")

            x2 = min(w - 92.0, max(152.0, w * 0.56))
            painter.setPen(QPen(danger_soft, 1.3, Qt.DashLine))
            painter.drawLine(QPointF(x2, y_mid), QPointF(x2 + 12.0, y_mid))
            painter.setPen(QColor(COLORS.text_secondary))
            painter.drawText(QRectF(x2 + 16.0, 5.0, 80.0, 16.0), Qt.AlignVCenter | Qt.AlignLeft, "超界/重叠带")
            return

        x = 12.0
        copper = QColor(COLORS.accent_copper)
        painter.setPen(QPen(copper, 1.5))
        painter.setBrush(QColor(COLORS.bg_surface))
        painter.drawEllipse(QPointF(x + 4.0, y_mid), 3.6, 3.6)
        painter.setPen(QColor(COLORS.text_secondary))
        painter.drawText(QRectF(x + 11.0, 5.0, 34.0, 16.0), Qt.AlignVCenter | Qt.AlignLeft, "SMT")

        x += 48.0
        brand = QColor(COLORS.brand_fg)
        ring = QColor(brand)
        ring.setAlpha(135)
        painter.setPen(QPen(ring, 1.1))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(x + 4.5, y_mid), 4.4, 4.4)
        painter.setPen(Qt.NoPen)
        painter.setBrush(brand)
        painter.drawEllipse(QPointF(x + 4.5, y_mid), 2.1, 2.1)
        painter.setPen(QColor(COLORS.text_secondary))
        painter.drawText(QRectF(x + 12.0, 5.0, 42.0, 16.0), Qt.AlignVCenter | Qt.AlignLeft, "MARK")

        x += 58.0
        painter.setPen(QPen(QColor(COLORS.status_warn_fg), 1.4, Qt.DashLine))
        painter.drawLine(QPointF(x, y_mid), QPointF(x + 12.0, y_mid))
        painter.setPen(QColor(COLORS.text_secondary))
        painter.drawText(QRectF(x + 16.0, 5.0, 68.0, 16.0), Qt.AlignVCenter | Qt.AlignLeft, f"防呆 +{_fmt_mm(_DEFAULT_ASYM)}")
        if self._add_gko_frame:
            x += 88.0
            painter.setPen(QPen(QColor(COLORS.status_info_fg), 1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(x, y_mid - 3.5, 10.0, 7.0))
            painter.setPen(QColor(COLORS.text_secondary))
            painter.drawText(QRectF(x + 15.0, 5.0, w - x - 27.0, 16.0), Qt.AlignVCenter | Qt.AlignLeft, "gko 框")

    def _draw_conflict_overlay(
        self,
        painter: QPainter,
        board_rect: QRectF,
        prof_w: float,
        prof_h: float,
    ) -> None:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_ASYM, _DEFAULT_SPACING

        points = _estimate_conflict_points(
            self._xmin, self._ymin, self._xmax, self._ymax,
            self._edge_side, self._edge_x, self._edge_y,
        )
        if not points:
            return
        bx, by, bw, bh = board_rect.x(), board_rect.y(), board_rect.width(), board_rect.height()
        danger = QColor(COLORS.status_danger_fg)
        danger_line = QColor(danger)
        danger_line.setAlpha(185)
        danger_fill = QColor(danger)
        danger_fill.setAlpha(36)

        x_conflict = (
            self._edge_x <= 0.0
            or self._edge_x * 2.0 >= prof_w
            or (self._edge_side == "top_bottom" and self._edge_x * 2.0 + _DEFAULT_SPACING * 2.0 + _DEFAULT_ASYM >= prof_w)
        )
        y_conflict = (
            self._edge_y <= 0.0
            or self._edge_y * 2.0 >= prof_h
            or (self._edge_side == "left_right" and self._edge_y * 2.0 + _DEFAULT_SPACING * 2.0 + _DEFAULT_ASYM >= prof_h)
        )

        # 绘制超界/中线重叠半透明红虚线冲突带
        painter.setPen(QPen(danger_line, 1.2, Qt.DashLine))
        painter.setBrush(danger_fill)
        if x_conflict:
            band_w = max(18.0, bw * 0.24)
            painter.drawRect(QRectF(bx + (bw - band_w) / 2.0, by + 2.0, band_w, bh - 4.0))
        if y_conflict:
            band_h = max(18.0, bh * 0.24)
            painter.drawRect(QRectF(bx + 2.0, by + (bh - band_h) / 2.0, bw - 4.0, band_h))

        def _map_clamped(x_mm: float, y_mm: float) -> QPointF:
            nx = (x_mm - self._xmin) / prof_w
            ny = (y_mm - self._ymin) / prof_h
            px = max(10.0, min(float(self.width()) - 10.0, bx + nx * bw))
            py = max(26.0, min(float(self.height()) - 10.0, by + bh - ny * bh))
            return QPointF(px, py)

        dash_pen = QPen(danger_line, 1.4, Qt.DashLine)
        for sx, sy, mx, my, _asym in points:
            sp = _map_clamped(sx, sy)
            mp = _map_clamped(mx, my)
            painter.setPen(dash_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawLine(sp, mp)

            painter.setBrush(danger_fill)
            painter.drawEllipse(sp, 5.2, 5.2)
            painter.drawLine(QPointF(sp.x() - 6.5, sp.y()), QPointF(sp.x() + 6.5, sp.y()))
            painter.drawLine(QPointF(sp.x(), sp.y() - 6.5), QPointF(sp.x(), sp.y() + 6.5))

            painter.drawEllipse(mp, 6.4, 6.4)
            painter.setPen(Qt.NoPen)
            painter.setBrush(danger_line)
            painter.drawEllipse(mp, 2.6, 2.6)
