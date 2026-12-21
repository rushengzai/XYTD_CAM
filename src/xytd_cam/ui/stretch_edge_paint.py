"""Stretch edge paint."""

from __future__ import annotations

from typing import Dict, List, Tuple
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from .tokens import COLORS, FONTS


_EDGE_BUTTONS: Tuple[Tuple[str, str], ...] = (
    ("top", "上"),
    ("bottom", "下"),
    ("left", "左"),
    ("right", "右"),
)

_EDGE_LABELS: Dict[str, str] = dict(_EDGE_BUTTONS)


def _fmt_mm(value: float) -> str:
    return f"{float(value):.3f}"


class _StretchEdgePaint:
    def _draw_arrow(
        self,
        painter: QPainter,
        start: QPointF,
        end: QPointF,
        color: QColor,
        *,
        width: float = 2.0,
        head_len: float = 7.0,
    ) -> None:
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        length = (dx * dx + dy * dy) ** 0.5
        if length < 2.0:
            return
        ux, uy = dx / length, dy / length
        shaft_end = QPointF(end.x() - ux * (head_len * 0.65), end.y() - uy * (head_len * 0.65))
        painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawLine(start, shaft_end)

        px, py = -uy, ux
        head = QPolygonF(
            [
                end,
                QPointF(end.x() - ux * head_len + px * (head_len * 0.45), end.y() - uy * head_len + py * (head_len * 0.45)),
                QPointF(end.x() - ux * head_len - px * (head_len * 0.45), end.y() - uy * head_len - py * (head_len * 0.45)),
            ]
        )
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(head)

    def _draw_legend(self, painter: QPainter, w: float) -> None:
        painter.setFont(QFont(FONTS.ui, 8))
        x = 12.0
        y = 14.0
        items: List[Tuple[str, str, bool]] = []
        if self._ref_type == "profile":
            ref_color = COLORS.brand_fg if self._profile_available else COLORS.status_danger_fg
            items.append(("Profile 参考边", ref_color, True))
        elif self._ref_type == "layer":
            items.append((f"参考层 {self._ref_layer or '未选'}", COLORS.status_info_fg, True))
        items.append(("待拉闭合框", COLORS.accent_copper, False))
        if self._mode == "auto_near":
            items.append((f"贴边 ≤ {_fmt_mm(self._threshold_mm)} mm", COLORS.brand_fg, False))

        fm = QFontMetrics(painter.font())
        for label, color_hex, is_dashed in items:
            if x > w - 60.0:
                break
            pen = QPen(QColor(color_hex), 1.8, Qt.DashLine if is_dashed else Qt.SolidLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(x, y), QPointF(x + 12.0, y))
            x += 16.0
            painter.setPen(QColor(COLORS.text_muted))
            tw = fm.horizontalAdvance(label)
            painter.drawText(QRectF(x, 4.0, tw + 4.0, 20.0), Qt.AlignVCenter | Qt.AlignLeft, label)
            x += tw + 12.0

    def _draw_reference_frame(self, painter: QPainter, ref_rect: QRectF) -> None:
        if self._ref_type == "none":
            return
        if self._ref_type == "profile":
            stroke = QColor(COLORS.brand_fg if self._profile_available else COLORS.status_danger_fg)
            tag_text = "Profile" if self._profile_available else "无 Profile"
        else:
            stroke = QColor(COLORS.status_info_fg)
            tag_text = f"参考: {self._ref_layer}" if self._ref_layer else "未选参考层"

        pen = QPen(stroke, 1.5, Qt.DashLine)
        pen.setDashPattern([5.0, 3.0])
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(ref_rect, 4.0, 4.0)

        painter.setFont(QFont(FONTS.mono, 8, QFont.Bold))
        fm = QFontMetrics(painter.font())
        tw = fm.horizontalAdvance(tag_text) + 10.0
        tag_rect = QRectF(ref_rect.left() + 6.0, ref_rect.top() - 18.0, tw, 16.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS.bg_canvas))
        painter.drawRoundedRect(tag_rect, 3.0, 3.0)
        painter.setPen(stroke)
        painter.drawText(tag_rect, Qt.AlignCenter, tag_text)

    def _draw_auto_mode(self, painter: QPainter, ref_rect: QRectF, box_rect: QRectF) -> None:
        # 1. 贴边容差感知带（外参考框与内闭合框之间的环形区域）
        band_path = QPainterPath()
        band_path.addRoundedRect(ref_rect.adjusted(1.0, 1.0, -1.0, -1.0), 3.0, 3.0)
        inner_hole = QPainterPath()
        inner_hole.addRoundedRect(box_rect, 2.0, 2.0)
        ring_path = band_path.subtracted(inner_hole)

        band_fill = QColor(COLORS.brand_fg)
        band_fill.setAlpha(24)
        painter.setPen(Qt.NoPen)
        painter.setBrush(band_fill)
        painter.drawPath(ring_path)

        # 2. 内层待拉闭合铜框
        copper = QColor(COLORS.accent_copper)
        copper_fill = QColor(COLORS.accent_copper)
        copper_fill.setAlpha(20)
        painter.setPen(QPen(copper, 1.8))
        painter.setBrush(copper_fill)
        painter.drawRoundedRect(box_rect, 3.0, 3.0)

        # 3. 容差感知标注胶囊（位于右上带内）
        thresh_text = f"容差 ≤ {_fmt_mm(self._threshold_mm)} mm"
        painter.setFont(QFont(FONTS.mono, 8, QFont.Bold))
        fm = QFontMetrics(painter.font())
        pill_w = fm.horizontalAdvance(thresh_text) + 12.0
        pill_rect = QRectF(ref_rect.right() - pill_w - 4.0, ref_rect.top() - 18.0, pill_w, 16.0)
        painter.setPen(QPen(QColor(COLORS.border_brand), 1.0))
        painter.setBrush(QColor(COLORS.bg_selected))
        painter.drawRoundedRect(pill_rect, 4.0, 4.0)
        painter.setPen(QColor(COLORS.brand_fg))
        painter.drawText(pill_rect, Qt.AlignCenter, thresh_text)

        # 4. 四边自动吸附虚线 + 偏移方向铜色箭头
        cx, cy = box_rect.center().x(), box_rect.center().y()
        is_out = self._direction == "out"
        arrow_len = 22.0 if is_out else 17.0
        snap_pen = QPen(QColor(COLORS.brand_fg), 1.2, Qt.DotLine)
        painter.setPen(snap_pen)
        painter.drawLine(QPointF(box_rect.left(), cy), QPointF(ref_rect.left(), cy))
        painter.drawLine(QPointF(box_rect.right(), cy), QPointF(ref_rect.right(), cy))
        painter.drawLine(QPointF(cx, box_rect.top()), QPointF(cx, ref_rect.top()))
        painter.drawLine(QPointF(cx, box_rect.bottom()), QPointF(cx, ref_rect.bottom()))

        # 四边自动吸附锚点
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS.brand_fg))
        for anchor in (
            QPointF(ref_rect.left(), cy),
            QPointF(ref_rect.right(), cy),
            QPointF(cx, ref_rect.top()),
            QPointF(cx, ref_rect.bottom()),
        ):
            painter.drawEllipse(anchor, 3.0, 3.0)

        # 偏移箭头（以参考边为基准向外或向内）
        if is_out:
            self._draw_arrow(painter, QPointF(ref_rect.left(), cy), QPointF(ref_rect.left() - arrow_len, cy), copper)
            self._draw_arrow(painter, QPointF(ref_rect.right(), cy), QPointF(ref_rect.right() + arrow_len, cy), copper)
            self._draw_arrow(painter, QPointF(cx, ref_rect.top()), QPointF(cx, ref_rect.top() - arrow_len + 4.0), copper)
            self._draw_arrow(painter, QPointF(cx, ref_rect.bottom()), QPointF(cx, ref_rect.bottom() + arrow_len - 4.0), copper)
        else:
            self._draw_arrow(painter, QPointF(ref_rect.left(), cy), QPointF(ref_rect.left() + arrow_len, cy), copper)
            self._draw_arrow(painter, QPointF(ref_rect.right(), cy), QPointF(ref_rect.right() - arrow_len, cy), copper)
            self._draw_arrow(painter, QPointF(cx, ref_rect.top()), QPointF(cx, ref_rect.top() + arrow_len - 2.0), copper)
            self._draw_arrow(painter, QPointF(cx, ref_rect.bottom()), QPointF(cx, ref_rect.bottom() - arrow_len + 2.0), copper)

        # 5. 中央说明与偏移数值
        painter.setPen(QColor(COLORS.text_primary))
        painter.setFont(QFont(FONTS.ui, 9, QFont.Bold))
        painter.drawText(QRectF(box_rect.left(), cy - 17.0, box_rect.width(), 17.0), Qt.AlignCenter, "自动贴边")
        painter.setPen(copper)
        painter.setFont(QFont(FONTS.mono, 8, QFont.Bold))
        sign = "+" if is_out else "-"
        painter.drawText(
            QRectF(box_rect.left(), cy + 1.0, box_rect.width(), 16.0),
            Qt.AlignCenter,
            f"{sign}{_fmt_mm(self._offset_mm)} mm",
        )

    def _draw_manual_mode(
        self,
        painter: QPainter,
        ref_rect: QRectF,
        box_rect: QRectF,
        edge_rects: Dict[str, QRectF],
    ) -> None:
        selected = set(self._selected_edges)
        brand = QColor(COLORS.brand_fg)
        copper = QColor(COLORS.accent_copper)

        # 1. 内层闭合铜框底框
        painter.setPen(QPen(QColor(COLORS.border_strong), 1.5))
        painter.setBrush(QColor(COLORS.bg_surface))
        painter.drawRoundedRect(box_rect, 3.0, 3.0)

        # 2. 选中边沿框松绿加粗高亮线
        edge_segments = {
            "top": (QPointF(box_rect.left() + 2.0, box_rect.top()), QPointF(box_rect.right() - 2.0, box_rect.top())),
            "bottom": (QPointF(box_rect.left() + 2.0, box_rect.bottom()), QPointF(box_rect.right() - 2.0, box_rect.bottom())),
            "left": (QPointF(box_rect.left(), box_rect.top() + 2.0), QPointF(box_rect.left(), box_rect.bottom() - 2.0)),
            "right": (QPointF(box_rect.right(), box_rect.top() + 2.0), QPointF(box_rect.right(), box_rect.bottom() - 2.0)),
        }
        for key, (p1, p2) in edge_segments.items():
            if key in selected:
                painter.setPen(QPen(brand, 2.8, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(p1, p2)

        # 3. 四边交互胶囊与铜色偏移箭头
        is_out = self._direction == "out"
        cx, cy = box_rect.center().x(), box_rect.center().y()
        for key, _label in _EDGE_BUTTONS:
            hit_rect = edge_rects[key]
            is_sel = key in selected
            is_hov = self._hovered_edge == key

            pill_w, pill_h = 30.0, 22.0
            pill = QRectF(
                hit_rect.center().x() - pill_w / 2.0,
                hit_rect.center().y() - pill_h / 2.0,
                pill_w,
                pill_h,
            )

            if is_sel:
                bg = QColor(COLORS.bg_selected)
                bd = brand
                fg = brand
                bd_w = 1.6
            elif is_hov:
                bg = QColor(COLORS.bg_hover)
                bd = QColor(COLORS.border_brand)
                fg = brand
                bd_w = 1.2
            else:
                bg = QColor(COLORS.bg_subtle)
                bd = QColor(COLORS.border_strong)
                fg = QColor(COLORS.text_secondary)
                bd_w = 1.0

            painter.setPen(QPen(bd, bd_w))
            painter.setBrush(bg)
            painter.drawRoundedRect(pill, 6.0, 6.0)

            painter.setPen(fg)
            painter.setFont(QFont(FONTS.ui, 9, QFont.Bold if is_sel else QFont.Normal))
            painter.drawText(pill, Qt.AlignCenter, _EDGE_LABELS[key])

            if not is_sel:
                continue

            # 已选中边绘出铜色偏移箭头与数值标注
            span = 22.0 if is_out else 18.0
            gap = 4.0
            if key == "top":
                if is_out:
                    s = QPointF(cx, pill.top() - gap)
                    e = QPointF(cx, max(28.0, pill.top() - gap - span))
                else:
                    s = QPointF(cx, pill.bottom() + gap)
                    e = QPointF(cx, min(cy - 14.0, pill.bottom() + gap + span))
                self._draw_arrow(painter, s, e, copper)
            elif key == "bottom":
                if is_out:
                    s = QPointF(cx, pill.bottom() + gap)
                    e = QPointF(cx, min(ref_rect.bottom() + 24.0, pill.bottom() + gap + span))
                else:
                    s = QPointF(cx, pill.top() - gap)
                    e = QPointF(cx, max(cy + 14.0, pill.top() - gap - span))
                self._draw_arrow(painter, s, e, copper)
            elif key == "left":
                if is_out:
                    s = QPointF(pill.left() - gap, cy)
                    e = QPointF(max(12.0, pill.left() - gap - span), cy)
                else:
                    s = QPointF(pill.right() + gap, cy)
                    e = QPointF(min(cx - 26.0, pill.right() + gap + span), cy)
                self._draw_arrow(painter, s, e, copper)
            elif key == "right":
                if is_out:
                    s = QPointF(pill.right() + gap, cy)
                    e = QPointF(min(self.width() - 12.0, pill.right() + gap + span), cy)
                else:
                    s = QPointF(pill.left() - gap, cy)
                    e = QPointF(max(cx + 26.0, pill.left() - gap - span), cy)
                self._draw_arrow(painter, s, e, copper)

        # 4. 框内中心提示与偏移数值
        if selected:
            painter.setPen(copper)
            painter.setFont(QFont(FONTS.mono, 9, QFont.Bold))
            sign = "+" if is_out else "-"
            painter.drawText(
                QRectF(box_rect.left() + 18.0, cy - 16.0, max(20.0, box_rect.width() - 36.0), 16.0),
                Qt.AlignCenter,
                f"{sign}{_fmt_mm(self._offset_mm)} mm",
            )
            painter.setPen(QColor(COLORS.text_muted))
            painter.setFont(QFont(FONTS.ui, 8))
            painter.drawText(
                QRectF(box_rect.left() + 14.0, cy + 1.0, max(20.0, box_rect.width() - 28.0), 15.0),
                Qt.AlignCenter,
                "点四边切换",
            )
        else:
            painter.setPen(QColor(COLORS.status_danger_fg))
            painter.setFont(QFont(FONTS.ui, 9, QFont.Bold))
            painter.drawText(
                QRectF(box_rect.left() + 12.0, cy - 9.0, max(20.0, box_rect.width() - 24.0), 18.0),
                Qt.AlignCenter,
                "请点选目标边",
            )

    def _draw_formula_bar(self, painter: QPainter, formula_rect: QRectF) -> None:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS.bg_subtle))
        painter.drawRect(formula_rect)
        painter.setPen(QPen(QColor(COLORS.border), 1.0))
        painter.drawLine(
            QPointF(formula_rect.left(), formula_rect.top()),
            QPointF(formula_rect.right(), formula_rect.top()),
        )

        font = QFont(FONTS.mono, 9)
        painter.setFont(font)
        fm = QFontMetrics(font)
        text_rect = formula_rect.adjusted(10.0, 0.0, -10.0, 0.0)
        elided = fm.elidedText(self.formula_text(), Qt.ElideRight, int(max(20.0, text_rect.width())))
        painter.setPen(QColor(COLORS.brand_fg))
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)
