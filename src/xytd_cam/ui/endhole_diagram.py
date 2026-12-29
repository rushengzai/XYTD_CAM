"""Endhole diagram."""

from __future__ import annotations

from typing import List, Optional, Tuple
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import QSizePolicy, QWidget
from xytd_cam.contracts import EndholePlacement
from .tokens import COLORS, FONTS, RADII, SPACING


class _EndholeDiagramCanvas(QWidget):
    """自绘尾孔排布方向微缩示意图：实时映射排布方向、孔边净距、起孔坐标与刀径梯度。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._placements: Tuple[EndholePlacement, ...] = ()
        self._start_x: float = 20.0
        self._start_y: float = -10.0
        self._gap_mm: float = 1.0
        self._direction: str = "horizontal"
        self._layer_name: str = ""
        self.setMinimumHeight(144)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_state(
        self,
        *,
        placements: Tuple[EndholePlacement, ...],
        start_x: float,
        start_y: float,
        gap_mm: float,
        direction: str,
        layer_name: str,
    ) -> None:
        from xytd_cam.modules.endhole import format_endhole_coordinate

        self._placements = tuple(placements)
        self._start_x = float(start_x)
        self._start_y = float(start_y)
        self._gap_mm = float(gap_mm)
        self._direction = direction if direction == "vertical" else "horizontal"
        self._layer_name = layer_name
        self.setToolTip(f"起始坐标 ({format_endhole_coordinate(start_x)}, {format_endhole_coordinate(start_y)}) mm")
        self.update()

    @staticmethod
    def _sample_holes(placements: Tuple[EndholePlacement, ...]) -> Tuple[List[Tuple[str, float]], bool, bool]:
        """返回 ([(label, diameter_um), ...], is_placeholder, has_ellipsis)。"""
        if not placements:
            return [("r300", 300.0), ("r500", 500.0), ("r850", 850.0), ("r1200", 1200.0)], True, False
        if len(placements) <= 5:
            return [(p.symbol, max(1.0, float(p.diameter_um))) for p in placements], False, False
        picked = list(placements[:3]) + [placements[-1]]
        return [(p.symbol, max(1.0, float(p.diameter_um))) for p in picked], False, True

    @staticmethod
    def _map_radii(holes: List[Tuple[str, float]], min_r: float, max_r: float) -> List[float]:
        diams = [d for _, d in holes]
        lo, hi = min(diams), max(diams)
        if hi - lo < 1e-6:
            mid = (min_r + max_r) * 0.55
            return [mid for _ in holes]
        return [min_r + (max_r - min_r) * ((d - lo) / (hi - lo)) ** 0.55 for d in diams]

    @staticmethod
    def _draw_arrow_head(painter: QPainter, tip: QPointF, dx: float, dy: float, color: QColor) -> None:
        # (dx, dy) 为指向尖端的单位方向向量
        head_len = 7.5
        head_half_w = 4.0
        base = QPointF(tip.x() - dx * head_len, tip.y() - dy * head_len)
        left = QPointF(base.x() - dy * head_half_w, base.y() + dx * head_half_w)
        right = QPointF(base.x() + dy * head_half_w, base.y() - dx * head_half_w)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([tip, left, right]))

    def paintEvent(self, _event) -> None:
        from xytd_cam.modules.endhole import format_endhole_coordinate

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        outer = QRectF(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0))

        painter.setPen(QPen(QColor(COLORS.border), 1.0))
        painter.setBrush(QColor(COLORS.bg_canvas))
        painter.drawRoundedRect(outer, float(RADII.control), float(RADII.control))

        clip = QPainterPath()
        clip.addRoundedRect(
            outer.adjusted(1.0, 1.0, -1.0, -1.0),
            float(RADII.control - 1),
            float(RADII.control - 1),
        )
        painter.setClipPath(clip)

        # 极浅蓝图网格
        grid_c = QColor(COLORS.brand_fg)
        grid_c.setAlpha(18)
        painter.setPen(QPen(grid_c, 1.0))
        step = 18.0
        gx = step
        while gx < w:
            painter.drawLine(QPointF(gx, 0.0), QPointF(gx, h))
            gx += step
        gy = step
        while gy < h:
            painter.drawLine(QPointF(0.0, gy), QPointF(w, gy))
            gy += step

        # 顶部信息栏
        direction = "水平向右 →" if self._direction == "horizontal" else "垂直向上 ↑"
        title = f"排布示意 · {direction}"
        painter.setPen(QColor(COLORS.text_secondary))
        painter.setFont(QFont(FONTS.ui, 8, QFont.Bold))
        title_width = painter.fontMetrics().horizontalAdvance(title)
        header = outer.adjusted(SPACING.sm, SPACING.xs, -SPACING.sm, 0)
        header.setHeight(SPACING.lg)
        painter.drawText(header, Qt.AlignLeft | Qt.AlignVCenter, title)
        painter.setPen(QColor(COLORS.text_muted))
        painter.setFont(QFont(FONTS.mono, 8))
        start = f"({format_endhole_coordinate(self._start_x)}, {format_endhole_coordinate(self._start_y)})"
        if title_width + SPACING.sm + painter.fontMetrics().horizontalAdvance(start) <= header.width():
            painter.drawText(header, Qt.AlignRight | Qt.AlignVCenter, start)

        holes, is_placeholder, has_ellipsis = self._sample_holes(self._placements)
        brand = QColor(COLORS.brand_fg)
        copper = QColor(COLORS.accent_copper)
        board_fill = QColor(COLORS.bg_subtle)
        board_border = QColor(COLORS.border_strong)

        if self._direction == "horizontal":
            self._paint_horizontal(
                painter, w, h, holes, is_placeholder, has_ellipsis, brand, copper, board_fill, board_border
            )
        else:
            self._paint_vertical(
                painter, w, h, holes, is_placeholder, has_ellipsis, brand, copper, board_fill, board_border
            )

        # 底部状态微提示
        footer_text = (
            f"{self._layer_name} · {len(self._placements)} 颗实测刀径 · 净距 {self._gap_mm:g} mm"
            if not is_placeholder
            else f"示例预览（选层后映射真实刀径）· 净距 {self._gap_mm:g} mm"
        )
        painter.setPen(QColor(COLORS.text_muted))
        painter.setFont(QFont(FONTS.ui, 7))
        painter.drawText(QRectF(10.0, h - 18.0, w - 20.0, 14.0), Qt.AlignLeft | Qt.AlignVCenter, footer_text)
        painter.end()

    def _paint_horizontal(
        self,
        painter: QPainter,
        w: float,
        h: float,
        holes: List[Tuple[str, float]],
        is_placeholder: bool,
        has_ellipsis: bool,
        brand: QColor,
        copper: QColor,
        board_fill: QColor,
        board_border: QColor,
    ) -> None:
        # 示意 PCB 板底边（当 start_y < 0 时板边在尾孔上方；>= 0 时在尾孔下方）
        board_above = self._start_y < 0
        if board_above:
            board_rect = QRectF(12.0, 26.0, w - 24.0, 20.0)
            axis_y = max(72.0, min(h - 38.0, h * 0.56))
        else:
            board_rect = QRectF(12.0, h - 40.0, w - 24.0, 18.0)
            axis_y = max(48.0, min(h - 58.0, h * 0.44))

        painter.setPen(QPen(board_border, 1.0, Qt.DashLine))
        painter.setBrush(board_fill)
        painter.drawRoundedRect(board_rect, 4.0, 4.0)
        painter.setPen(QColor(COLORS.text_muted))
        painter.setFont(QFont(FONTS.ui, 7))
        painter.drawText(board_rect, Qt.AlignCenter, "PCB 板边参考")

        # 水平中心轴与向右箭头
        left_x = 24.0
        right_x = w - 20.0
        axis_color = QColor(brand)
        axis_color.setAlpha(150)
        painter.setPen(QPen(axis_color, 1.2, Qt.DashLine))
        painter.drawLine(QPointF(left_x - 6.0, axis_y), QPointF(right_x - 6.0, axis_y))
        self._draw_arrow_head(painter, QPointF(right_x, axis_y), 1.0, 0.0, brand)

        radii = self._map_radii(holes, 4.2, 10.5)
        avail = max(60.0, (right_x - 22.0) - (left_x + 8.0))
        gap_px = max(12.0, min(28.0, 11.0 + self._gap_mm * 5.0))
        ellipsis_px = 18.0 if has_ellipsis else 0.0
        total_w = sum(r * 2.0 for r in radii) + gap_px * max(0, len(radii) - 1) + ellipsis_px
        if total_w > avail:
            scale = avail / total_w
            radii = [max(3.2, r * scale) for r in radii]
            gap_px = max(7.0, gap_px * scale)
            ellipsis_px = ellipsis_px * scale

        centers: List[float] = []
        cursor = left_x + 8.0
        for idx, r in enumerate(radii):
            if has_ellipsis and idx == len(radii) - 1:
                el_x = cursor + ellipsis_px * 0.45
                painter.setPen(QColor(COLORS.text_muted))
                painter.setFont(QFont(FONTS.mono, 9, QFont.Bold))
                painter.drawText(QRectF(cursor - 4.0, axis_y - 10.0, ellipsis_px + 8.0, 20.0), Qt.AlignCenter, "…")
                cursor += ellipsis_px
            cx = cursor + r
            centers.append(cx)
            cursor = cx + r + gap_px

        self._draw_holes_and_marks(
            painter,
            [(cx, axis_y) for cx in centers],
            radii,
            holes,
            is_placeholder,
            brand,
            copper,
            horizontal=True,
        )

    def _vertical_layout(self, w: float, h: float) -> Tuple[QRectF, float, bool]:
        """按 start_x 符号计算垂直排布几何：start_x < 0 时尾孔在板左、PCB 板边在右。"""
        holes_on_left = self._start_x < 0
        board_w = max(54.0, w * 0.28)
        board_h = max(46.0, h - 52.0)
        if holes_on_left:
            board_rect = QRectF(w - 12.0 - board_w, 28.0, board_w, board_h)
            axis_x = min(board_rect.left() - 20.0, max(58.0, board_rect.left() - 34.0))
            axis_x = max(42.0, axis_x)
        else:
            board_rect = QRectF(12.0, 28.0, board_w, board_h)
            axis_x = max(board_rect.right() + 20.0, min(w - 58.0, board_rect.right() + 34.0))
            axis_x = min(w - 42.0, axis_x)
        return board_rect, axis_x, holes_on_left

    def _paint_vertical(
        self,
        painter: QPainter,
        w: float,
        h: float,
        holes: List[Tuple[str, float]],
        is_placeholder: bool,
        has_ellipsis: bool,
        brand: QColor,
        copper: QColor,
        board_fill: QColor,
        board_border: QColor,
    ) -> None:
        # start_x >= 0 时板边在左、尾孔在右；start_x < 0 时尾孔在左、板边在右
        board_rect, axis_x, holes_on_left = self._vertical_layout(w, h)
        painter.setPen(QPen(board_border, 1.0, Qt.DashLine))
        painter.setBrush(board_fill)
        painter.drawRoundedRect(board_rect, 4.0, 4.0)
        painter.setPen(QColor(COLORS.text_muted))
        painter.setFont(QFont(FONTS.ui, 7))
        painter.drawText(board_rect, Qt.AlignCenter, "PCB\n板边")

        top_y = 28.0
        bot_y = h - 26.0
        axis_color = QColor(brand)
        axis_color.setAlpha(150)
        painter.setPen(QPen(axis_color, 1.2, Qt.DashLine))
        painter.drawLine(QPointF(axis_x, bot_y), QPointF(axis_x, top_y + 6.0))
        self._draw_arrow_head(painter, QPointF(axis_x, top_y), 0.0, -1.0, brand)

        radii = self._map_radii(holes, 3.8, 9.0)
        avail = max(46.0, (bot_y - 6.0) - (top_y + 16.0))
        gap_px = max(7.0, min(16.0, 6.5 + self._gap_mm * 3.0))
        ellipsis_px = 14.0 if has_ellipsis else 0.0
        total_h = sum(r * 2.0 for r in radii) + gap_px * max(0, len(radii) - 1) + ellipsis_px
        if total_h > avail:
            scale = avail / total_h
            radii = [max(3.0, r * scale) for r in radii]
            gap_px = max(5.0, gap_px * scale)
            ellipsis_px = ellipsis_px * scale

        centers: List[float] = []
        cursor = bot_y - 6.0
        for idx, r in enumerate(radii):
            if has_ellipsis and idx == len(radii) - 1:
                painter.setPen(QColor(COLORS.text_muted))
                painter.setFont(QFont(FONTS.mono, 8, QFont.Bold))
                painter.drawText(
                    QRectF(axis_x - 10.0, cursor - ellipsis_px, 20.0, ellipsis_px),
                    Qt.AlignCenter,
                    "⋮",
                )
                cursor -= ellipsis_px
            cy = cursor - r
            centers.append(cy)
            cursor = cy - r - gap_px

        self._draw_holes_and_marks(
            painter,
            [(axis_x, cy) for cy in centers],
            radii,
            holes,
            is_placeholder,
            brand,
            copper,
            horizontal=False,
            vertical_label_left=holes_on_left,
        )

    def _draw_holes_and_marks(
        self,
        painter: QPainter,
        positions: List[Tuple[float, float]],
        radii: List[float],
        holes: List[Tuple[str, float]],
        is_placeholder: bool,
        brand: QColor,
        copper: QColor,
        *,
        horizontal: bool,
        vertical_label_left: bool = False,
    ) -> None:
        fill_c = QColor(brand)
        fill_c.setAlpha(28 if is_placeholder else 56)
        pen_style = Qt.DashLine if is_placeholder else Qt.SolidLine

        for idx, ((cx, cy), r, (sym, _d)) in enumerate(zip(positions, radii, holes)):
            painter.setPen(QPen(brand, 1.5 if idx == 0 else 1.3, pen_style))
            painter.setBrush(fill_c)
            painter.drawEllipse(QPointF(cx, cy), r, r)
            # 起点十字准星
            if idx == 0:
                painter.setPen(QPen(copper, 1.2))
                cross = max(3.0, r * 0.55)
                painter.drawLine(QPointF(cx - cross, cy), QPointF(cx + cross, cy))
                painter.drawLine(QPointF(cx, cy - cross), QPointF(cx, cy + cross))

            # 标注首孔与末孔符号
            if idx == 0 or idx == len(positions) - 1:
                painter.setPen(QColor(COLORS.text_secondary if not is_placeholder else COLORS.text_muted))
                painter.setFont(QFont(FONTS.mono, 7))
                if horizontal:
                    painter.drawText(QRectF(cx - 24.0, cy + r + 2.0, 48.0, 13.0), Qt.AlignCenter, sym)
                elif vertical_label_left:
                    label_w = max(24.0, min(56.0, cx - r - 9.0))
                    painter.drawText(
                        QRectF(cx - r - 5.0 - label_w, cy - 7.0, label_w, 14.0),
                        Qt.AlignRight | Qt.AlignVCenter,
                        sym,
                    )
                else:
                    painter.drawText(QRectF(cx + r + 5.0, cy - 7.0, 56.0, 14.0), Qt.AlignLeft | Qt.AlignVCenter, sym)

        # 相邻首两孔净距微标注（橙铜高亮）
        if len(positions) >= 2:
            (x1, y1), (x2, y2) = positions[0], positions[1]
            r1, r2 = radii[0], radii[1]
            painter.setPen(QPen(copper, 1.1))
            if horizontal:
                e1, e2 = x1 + r1, x2 - r2
                dim_y = y1 - max(r1, r2) - 5.0
                if e2 - e1 >= 3.0:
                    painter.drawLine(QPointF(e1, dim_y), QPointF(e2, dim_y))
                    painter.drawLine(QPointF(e1, dim_y - 2.5), QPointF(e1, dim_y + 2.5))
                    painter.drawLine(QPointF(e2, dim_y - 2.5), QPointF(e2, dim_y + 2.5))
                    painter.setFont(QFont(FONTS.mono, 7, QFont.Bold))
                    painter.drawText(
                        QRectF((e1 + e2) / 2.0 - 24.0, dim_y - 13.0, 48.0, 12.0),
                        Qt.AlignCenter,
                        f"{self._gap_mm:g}",
                    )
            else:
                e1, e2 = y1 - r1, y2 + r2
                dim_x = (x1 - max(r1, r2) - 8.0) if vertical_label_left else (x1 + max(r1, r2) + 8.0)
                if e1 - e2 >= 3.0:
                    painter.drawLine(QPointF(dim_x, e1), QPointF(dim_x, e2))
                    painter.drawLine(QPointF(dim_x - 2.5, e1), QPointF(dim_x + 2.5, e1))
                    painter.drawLine(QPointF(dim_x - 2.5, e2), QPointF(dim_x + 2.5, e2))
                    painter.setFont(QFont(FONTS.mono, 7, QFont.Bold))
                    if vertical_label_left:
                        text_w = max(20.0, min(42.0, dim_x - 6.0))
                        painter.drawText(
                            QRectF(dim_x - 3.0 - text_w, (e1 + e2) / 2.0 - 6.0, text_w, 12.0),
                            Qt.AlignRight | Qt.AlignVCenter,
                            f"{self._gap_mm:g}",
                        )
                    else:
                        painter.drawText(
                            QRectF(dim_x + 3.0, (e1 + e2) / 2.0 - 6.0, 42.0, 12.0),
                            Qt.AlignLeft | Qt.AlignVCenter,
                            f"{self._gap_mm:g}",
                        )
