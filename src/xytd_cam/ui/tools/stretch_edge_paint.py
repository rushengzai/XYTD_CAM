"""Stretch edge paint."""

from __future__ import annotations

from typing import Dict, List, Tuple
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from ..theme.tokens import COLORS, FONTS
from ..widgets.window_utils import lerp_color


_EDGE_BUTTONS: Tuple[Tuple[str, str], ...] = (
    ("top", "上"),
    ("bottom", "下"),
    ("left", "左"),
    ("right", "右"),
)

_EDGE_LABELS: Dict[str, str] = dict(_EDGE_BUTTONS)


def _fmt_mm(value: float) -> str:
    return f"{float(value):.3f}"


def _canvas_font(family: str, px: int, *, bold: bool = False) -> QFont:
    font = QFont(family)
    font.setPixelSize(max(FONTS.small_size, int(px)))
    font.setBold(bold)
    return font


class _StretchEdgePaint:
    def _is_flush_offset(self) -> bool:
        return abs(float(self._offset_mm)) <= 1e-6

    def _draw_flush_icon(
        self,
        painter: QPainter,
        center: QPointF,
        *,
        vertical: bool,
        color: QColor,
    ) -> None:
        """绘双线齐平吸附图标（两条平行齐平线 + 居中对齐刻度）。"""
        gap = 2.4
        half_len = 6.5
        tick = 2.5
        cx, cy = center.x(), center.y()
        painter.setPen(QPen(color, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if vertical:
            painter.drawLine(QPointF(cx - gap, cy - half_len), QPointF(cx - gap, cy + half_len))
            painter.drawLine(QPointF(cx + gap, cy - half_len), QPointF(cx + gap, cy + half_len))
            painter.drawLine(QPointF(cx - gap - tick, cy), QPointF(cx - gap, cy))
            painter.drawLine(QPointF(cx + gap, cy), QPointF(cx + gap + tick, cy))
        else:
            painter.drawLine(QPointF(cx - half_len, cy - gap), QPointF(cx + half_len, cy - gap))
            painter.drawLine(QPointF(cx - half_len, cy + gap), QPointF(cx + half_len, cy + gap))
            painter.drawLine(QPointF(cx, cy - gap - tick), QPointF(cx, cy - gap))
            painter.drawLine(QPointF(cx, cy + gap), QPointF(cx, cy + gap + tick))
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

    def _profile_style(self) -> Tuple[str, str]:
        if self._profile_available is None:
            return "Profile 未检测", COLORS.text_muted
        if not self._profile_available:
            return "Profile 不可用", COLORS.status_danger_fg
        return "Profile", COLORS.brand_fg

    def _draw_legend(self, painter: QPainter, w: float) -> None:
        painter.setFont(_canvas_font(FONTS.ui, FONTS.small_size))
        x = 12.0
        y = 16.0
        profile_missing = self._ref_type == "profile" and not self._profile_available
        items: List[Tuple[str, str, bool]] = []
        if self._ref_type == "profile":
            _, ref_color = self._profile_style()
            items.append(("Profile 参考边", ref_color, True))
        elif self._ref_type == "layer":
            items.append((f"参考层 {self._ref_layer or '未选'}", COLORS.status_info_fg, True))
        items.append(("待拉闭合框", COLORS.accent_copper, False))
        if self._mode == "auto_near" and not profile_missing:
            items.append((f"贴边 ≤ {_fmt_mm(self._threshold_mm)} mm", COLORS.brand_fg, False))

        right_reserve = float(self._right_action_reserve()) if hasattr(self, "_right_action_reserve") else 12.0
        max_x = max(80.0, w - right_reserve)
        fm = QFontMetrics(painter.font())
        for label, color_hex, is_dashed in items:
            tw = fm.horizontalAdvance(label)
            if x + 16.0 + tw > max_x:
                break
            pen = QPen(QColor(color_hex), 1.8, Qt.DashLine if is_dashed else Qt.SolidLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(x, y), QPointF(x + 12.0, y))
            x += 16.0
            painter.setPen(QColor(COLORS.text_muted))
            painter.drawText(QRectF(x, 5.0, tw + 4.0, 22.0), Qt.AlignVCenter | Qt.AlignLeft, label)
            x += tw + 12.0

    def _draw_reference_frame(self, painter: QPainter, ref_rect: QRectF) -> None:
        if self._ref_type == "none":
            return
        if self._ref_type == "profile":
            tag_text, color = self._profile_style()
            stroke = QColor(color)
        else:
            stroke = QColor(COLORS.status_info_fg)
            tag_text = f"参考: {self._ref_layer}" if self._ref_layer else "未选参考层"

        pen = QPen(stroke, 1.5, Qt.DashLine)
        pen.setDashPattern([5.0, 3.0])
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(ref_rect, 4.0, 4.0)

        painter.setFont(_canvas_font(FONTS.mono, FONTS.small_size, bold=True))
        fm = QFontMetrics(painter.font())
        tw = fm.horizontalAdvance(tag_text) + 12.0
        tag_rect = QRectF(ref_rect.left() + 6.0, ref_rect.top() - 20.0, tw, 18.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLORS.bg_canvas))
        painter.drawRoundedRect(tag_rect, 3.0, 3.0)
        painter.setPen(stroke)
        painter.drawText(tag_rect, Qt.AlignCenter, tag_text)

    def _draw_auto_mode(self, painter: QPainter, ref_rect: QRectF, box_rect: QRectF) -> None:
        cx, cy = box_rect.center().x(), box_rect.center().y()
        # 未检测时保留选框提示，不提前引导用户更换参考层。
        if self._ref_type == "profile" and not self._profile_available:
            unchecked = self._profile_available is None
            label, color = self._profile_style()
            painter.setPen(QPen(QColor(COLORS.border_strong), 1.5))
            painter.setBrush(QColor(COLORS.bg_surface))
            painter.drawRoundedRect(box_rect, 3.0, 3.0)

            painter.setPen(QColor(color))
            painter.setFont(_canvas_font(FONTS.ui, FONTS.body_size, bold=True))
            painter.drawText(
                QRectF(box_rect.left() + 8.0, cy - 19.0, max(20.0, box_rect.width() - 16.0), 19.0),
                Qt.AlignCenter,
                label if unchecked else "无可用 Profile",
            )
            painter.setPen(QColor(COLORS.text_muted))
            painter.setFont(_canvas_font(FONTS.ui, FONTS.small_size))
            painter.drawText(
                QRectF(box_rect.left() + 8.0, cy + 2.0, max(20.0, box_rect.width() - 16.0), 18.0),
                Qt.AlignCenter,
                "请确认选框后刷新" if unchecked else "请改选参考层",
            )
            return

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
        painter.setFont(_canvas_font(FONTS.mono, FONTS.small_size, bold=True))
        fm = QFontMetrics(painter.font())
        pill_w = fm.horizontalAdvance(thresh_text) + 12.0
        pill_rect = QRectF(ref_rect.right() - pill_w - 4.0, ref_rect.top() - 20.0, pill_w, 18.0)
        painter.setPen(QPen(QColor(COLORS.border_brand), 1.0))
        painter.setBrush(QColor(COLORS.bg_selected))
        painter.drawRoundedRect(pill_rect, 4.0, 4.0)
        painter.setPen(QColor(COLORS.brand_fg))
        painter.drawText(pill_rect, Qt.AlignCenter, thresh_text)

        # 4. 四边自动吸附虚线 + 偏移方向箭标（offset_mm == 0 改绘双线齐平吸附图标）
        is_out = self._direction == "out"
        is_flush = self._is_flush_offset()
        dir_t = max(0.0, min(1.0, float(getattr(self, "_dir_t", 0.0 if is_out else 1.0))))
        snap_pen = QPen(QColor(COLORS.brand_fg), 1.2, Qt.DotLine)
        painter.setPen(snap_pen)
        painter.drawLine(QPointF(box_rect.left(), cy), QPointF(ref_rect.left(), cy))
        painter.drawLine(QPointF(box_rect.right(), cy), QPointF(ref_rect.right(), cy))
        painter.drawLine(QPointF(cx, box_rect.top()), QPointF(cx, ref_rect.top()))
        painter.drawLine(QPointF(cx, box_rect.bottom()), QPointF(cx, ref_rect.bottom()))

        if is_flush:
            flush_color = QColor(COLORS.brand_fg)
            self._draw_flush_icon(painter, QPointF(ref_rect.left(), cy), vertical=True, color=flush_color)
            self._draw_flush_icon(painter, QPointF(ref_rect.right(), cy), vertical=True, color=flush_color)
            self._draw_flush_icon(painter, QPointF(cx, ref_rect.top()), vertical=False, color=flush_color)
            self._draw_flush_icon(painter, QPointF(cx, ref_rect.bottom()), vertical=False, color=flush_color)
        else:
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

            # 偏移箭头（以参考边为基准：dir_t=0 向外 +22/18，dir_t=1 向内 -17/15，中途平滑收缩翻转）
            h_vec = 22.0 + (-17.0 - 22.0) * dir_t
            v_vec = 18.0 + (-15.0 - 18.0) * dir_t
            self._draw_arrow(painter, QPointF(ref_rect.left(), cy), QPointF(ref_rect.left() - h_vec, cy), copper)
            self._draw_arrow(painter, QPointF(ref_rect.right(), cy), QPointF(ref_rect.right() + h_vec, cy), copper)
            self._draw_arrow(painter, QPointF(cx, ref_rect.top()), QPointF(cx, ref_rect.top() - v_vec), copper)
            self._draw_arrow(painter, QPointF(cx, ref_rect.bottom()), QPointF(cx, ref_rect.bottom() + v_vec), copper)

        # 5. 中央说明与偏移数值
        painter.setPen(QColor(COLORS.text_primary))
        painter.setFont(_canvas_font(FONTS.ui, FONTS.body_size, bold=True))
        painter.drawText(QRectF(box_rect.left(), cy - 19.0, box_rect.width(), 19.0), Qt.AlignCenter, "自动贴边")
        painter.setFont(_canvas_font(FONTS.mono, FONTS.small_size, bold=True))
        if is_flush:
            painter.setPen(QColor(COLORS.brand_fg))
            val_text = "齐平 0.000 mm"
        else:
            painter.setPen(copper)
            sign = "+" if is_out else "-"
            val_text = f"{sign}{_fmt_mm(self._offset_mm)} mm"
        painter.drawText(
            QRectF(box_rect.left(), cy + 2.0, box_rect.width(), 18.0),
            Qt.AlignCenter,
            val_text,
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

        # 3. 四边交互胶囊与铜色偏移箭头（悬停色阶按 _edge_hover_t 平滑插值，箭头按 _dir_t 平滑翻转）
        is_out = self._direction == "out"
        is_flush = self._is_flush_offset()
        dir_t = max(0.0, min(1.0, float(getattr(self, "_dir_t", 0.0 if is_out else 1.0))))
        hover_map = getattr(self, "_edge_hover_t", None)
        cx, cy = box_rect.center().x(), box_rect.center().y()
        for key, _label in _EDGE_BUTTONS:
            hit_rect = edge_rects[key]
            is_sel = key in selected
            if isinstance(hover_map, dict):
                ht = max(0.0, min(1.0, float(hover_map.get(key, 0.0))))
            else:
                ht = 1.0 if self._hovered_edge == key else 0.0

            pill_w, pill_h = 32.0, 24.0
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
                bd_w = 1.6 + 0.25 * ht
            else:
                bg = lerp_color(COLORS.bg_subtle, COLORS.bg_hover, ht)
                bd = lerp_color(COLORS.border_strong, COLORS.border_brand, ht)
                fg = lerp_color(COLORS.text_secondary, COLORS.brand_fg, ht)
                bd_w = 1.0 + 0.2 * ht

            painter.setPen(QPen(bd, bd_w))
            painter.setBrush(bg)
            painter.drawRoundedRect(pill, 6.0, 6.0)

            painter.setPen(fg)
            painter.setFont(_canvas_font(FONTS.ui, FONTS.body_size, bold=is_sel))
            painter.drawText(pill, Qt.AlignCenter, _EDGE_LABELS[key])

            if not is_sel:
                continue

            if is_flush:
                if self._ref_type != "none":
                    if key == "top":
                        self._draw_flush_icon(painter, QPointF(cx, ref_rect.top()), vertical=False, color=brand)
                    elif key == "bottom":
                        self._draw_flush_icon(painter, QPointF(cx, ref_rect.bottom()), vertical=False, color=brand)
                    elif key == "left":
                        self._draw_flush_icon(painter, QPointF(ref_rect.left(), cy), vertical=True, color=brand)
                    else:
                        self._draw_flush_icon(painter, QPointF(ref_rect.right(), cy), vertical=True, color=brand)
                continue

            # 已选中边绘出铜色偏移箭头（前半程从原侧回缩至胶囊边，后半程从对侧伸出）
            out_span, in_span, gap = 22.0, 18.0, 4.0
            if key == "top":
                s_out = QPointF(cx, pill.top() - gap)
                e_out = QPointF(cx, max(32.0, pill.top() - gap - out_span))
                s_in = QPointF(cx, pill.bottom() + gap)
                e_in = QPointF(cx, min(cy - 14.0, pill.bottom() + gap + in_span))
            elif key == "bottom":
                s_out = QPointF(cx, pill.bottom() + gap)
                e_out = QPointF(cx, min(ref_rect.bottom() + 24.0, pill.bottom() + gap + out_span))
                s_in = QPointF(cx, pill.top() - gap)
                e_in = QPointF(cx, max(cy + 14.0, pill.top() - gap - in_span))
            elif key == "left":
                s_out = QPointF(pill.left() - gap, cy)
                e_out = QPointF(max(12.0, pill.left() - gap - out_span), cy)
                s_in = QPointF(pill.right() + gap, cy)
                e_in = QPointF(min(cx - 26.0, pill.right() + gap + in_span), cy)
            else:
                s_out = QPointF(pill.right() + gap, cy)
                e_out = QPointF(min(self.width() - 12.0, pill.right() + gap + out_span), cy)
                s_in = QPointF(pill.left() - gap, cy)
                e_in = QPointF(max(cx + 26.0, pill.left() - gap - in_span), cy)

            if dir_t <= 0.5:
                u = 1.0 - dir_t * 2.0
                s = s_out
                e = QPointF(s_out.x() + (e_out.x() - s_out.x()) * u, s_out.y() + (e_out.y() - s_out.y()) * u)
            else:
                u = (dir_t - 0.5) * 2.0
                s = s_in
                e = QPointF(s_in.x() + (e_in.x() - s_in.x()) * u, s_in.y() + (e_in.y() - s_in.y()) * u)
            self._draw_arrow(painter, s, e, copper)

        # 4. 框内中心提示与偏移数值
        if selected:
            painter.setFont(_canvas_font(FONTS.mono, FONTS.body_size, bold=True))
            if is_flush and self._ref_type != "none":
                painter.setPen(brand)
                center_text = "齐平 0.000 mm"
            elif is_flush:
                painter.setPen(QColor(COLORS.status_danger_fg))
                center_text = "增量须 > 0"
            else:
                painter.setPen(copper)
                sign = "+" if is_out else "-"
                center_text = f"{sign}{_fmt_mm(self._offset_mm)} mm"
            painter.drawText(
                QRectF(box_rect.left() + 14.0, cy - 19.0, max(20.0, box_rect.width() - 28.0), 19.0),
                Qt.AlignCenter,
                center_text,
            )
            painter.setPen(QColor(COLORS.text_muted))
            painter.setFont(_canvas_font(FONTS.ui, FONTS.small_size))
            painter.drawText(
                QRectF(box_rect.left() + 14.0, cy + 2.0, max(20.0, box_rect.width() - 28.0), 18.0),
                Qt.AlignCenter,
                "点四边切换",
            )
        else:
            painter.setPen(QColor(COLORS.status_danger_fg))
            painter.setFont(_canvas_font(FONTS.ui, FONTS.body_size, bold=True))
            painter.drawText(
                QRectF(box_rect.left() + 12.0, cy - 10.0, max(20.0, box_rect.width() - 24.0), 20.0),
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

        hint = str(getattr(self, "_mutex_hint", "") or "").strip()
        font = _canvas_font(FONTS.mono, FONTS.small_size)
        painter.setFont(font)
        fm = QFontMetrics(font)
        if hint:
            top_rect = QRectF(formula_rect.left() + 10.0, formula_rect.top() + 3.0, max(20.0, formula_rect.width() - 20.0), 22.0)
            elided = fm.elidedText(self.formula_text(), Qt.ElideRight, int(max(20.0, top_rect.width())))
            painter.setPen(QColor(COLORS.brand_fg))
            painter.drawText(top_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)

            hint_font = _canvas_font(FONTS.ui, FONTS.small_size, bold=True)
            painter.setFont(hint_font)
            hfm = QFontMetrics(hint_font)
            bot_rect = QRectF(formula_rect.left() + 10.0, formula_rect.top() + 26.0, max(20.0, formula_rect.width() - 20.0), 22.0)
            elided_hint = hfm.elidedText(hint, Qt.ElideRight, int(max(20.0, bot_rect.width())))
            painter.setPen(QColor(COLORS.status_warn_fg))
            painter.drawText(bot_rect, Qt.AlignVCenter | Qt.AlignLeft, elided_hint)
            return

        text_rect = formula_rect.adjusted(10.0, 0.0, -10.0, 0.0)
        elided = fm.elidedText(self.formula_text(), Qt.ElideRight, int(max(20.0, text_rect.width())))
        painter.setPen(QColor(COLORS.brand_fg))
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)
