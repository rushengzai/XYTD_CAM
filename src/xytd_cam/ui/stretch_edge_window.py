"""批量拉边前端窗体（支持自动贴边与手动指定边，对齐 Profile 或参考层边缘）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import (
    BaseToolDialog,
    SegmentedControl,
    StatusBanner,
    make_help_badge,
    repolish,
)
from .contracts import (
    StretchEdgeContext,
    StretchEdgeRequest,
    StretchEdgeResult,
)
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app

__all__ = [
    "StretchEdgeContext",
    "StretchEdgeRequest",
    "StretchEdgeResult",
    "StretchEdgeWindow",
]

_EDGE_BUTTONS: Tuple[Tuple[str, str], ...] = (
    ("top", "上"),
    ("bottom", "下"),
    ("left", "左"),
    ("right", "右"),
)

_EDGE_LABELS: Dict[str, str] = dict(_EDGE_BUTTONS)

_REF_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Profile", "profile"),
    ("参考图层", "layer"),
    ("固定增量", "none"),
)

_RULE_TOOLTIP = (
    "自动贴边：仅拉动距离参考边 ≤ 贴边范围且无相邻框遮挡的边；\n"
    "手动指定边：直接在左侧画布点击上 / 下 / 左 / 右四边切换目标边；\n"
    "固定增量模式按原闭合框边向外扩或向内缩指定距离。"
)


def _fmt_mm(value: float) -> str:
    return f"{float(value):.3f}"


def _set_choice_active(btn: QPushButton, active: bool) -> None:
    repolish(btn, variant="choice", active="true" if active else "false")


def _make_mm_spin(
    parent: Optional[QWidget],
    *,
    low: float,
    high: float,
    default: float,
    step: float = 0.05,
) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setDecimals(3)
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setSuffix(" mm")
    spin.setValue(default)
    return spin


class _StretchEdgeCanvas(QWidget):
    """自绘拉边方位交互画布：空间映射四边点选、自动贴边容差感知带与等宽公式摘要。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        on_toggle_edge: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._mode = "auto_near"
        self._ref_type = "profile"
        self._ref_layer = ""
        self._direction = "out"
        self._offset_mm = 0.3
        self._threshold_mm = 1.0
        self._selected_edges: Tuple[str, ...] = ("left",)
        self._profile_available = True
        self._interactive = True
        self._hovered_edge: Optional[str] = None
        self._on_toggle_edge = on_toggle_edge

        self.setMouseTracking(True)
        self.setMinimumSize(290, 260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_interactive(self, enabled: bool) -> None:
        self._interactive = bool(enabled)
        if not self._interactive:
            self._hovered_edge = None
            self.setCursor(Qt.ArrowCursor)
        self.update()

    def set_state(
        self,
        *,
        mode: str,
        ref_type: str,
        ref_layer: str,
        direction: str,
        offset_mm: float,
        threshold_mm: float,
        selected_edges: Sequence[str],
        profile_available: bool,
    ) -> None:
        self._mode = mode
        self._ref_type = ref_type
        self._ref_layer = (ref_layer or "").strip()
        self._direction = direction
        self._offset_mm = float(offset_mm)
        self._threshold_mm = float(threshold_mm)
        self._selected_edges = tuple(selected_edges)
        self._profile_available = bool(profile_available)
        if self._mode != "manual_edges":
            self._hovered_edge = None
            self.setCursor(Qt.ArrowCursor)
        self.setToolTip(self.formula_text())
        self.update()

    def formula_text(self) -> str:
        val = _fmt_mm(self._offset_mm)
        if self._ref_type == "none":
            verb = "向外扩" if self._direction == "out" else "向内缩"
            return f"目标：固定增量{verb} {val} mm"
        verb = "向外" if self._direction == "out" else "向内"
        if self._ref_type == "layer":
            ref_name = self._ref_layer or "参考层"
        else:
            ref_name = "Profile"
        return f"目标：相对 {ref_name} 边{verb} {val} mm"

    def _layout_geometry(self) -> Tuple[QRectF, QRectF, QRectF, QRectF, Dict[str, QRectF]]:
        w = float(self.width())
        h = float(self.height())
        outer = QRectF(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0))
        formula_h = 30.0
        legend_h = 24.0
        formula_rect = QRectF(1.0, max(1.0, h - formula_h), max(1.0, w - 2.0), formula_h - 1.0)

        stage = QRectF(
            14.0,
            legend_h + 6.0,
            max(80.0, w - 28.0),
            max(80.0, h - formula_h - legend_h - 14.0),
        )
        margin_x = 34.0
        margin_y = 26.0
        avail_w = max(92.0, stage.width() - margin_x * 2.0)
        avail_h = max(76.0, stage.height() - margin_y * 2.0)
        rect_w = min(avail_w, avail_h * 1.32)
        rect_h = min(avail_h, rect_w / 1.15)
        cx, cy = stage.center().x(), stage.center().y()
        ref_rect = QRectF(cx - rect_w / 2.0, cy - rect_h / 2.0, rect_w, rect_h)

        inset = max(18.0, min(rect_w, rect_h) * 0.21)
        box_rect = ref_rect.adjusted(inset, inset, -inset, -inset)

        # 四边热区严格分离，确保四角零重叠
        horiz_w = max(44.0, box_rect.width() - 28.0)
        vert_h = max(36.0, box_rect.height() - 24.0)
        edge_rects = {
            "top": QRectF(cx - horiz_w / 2.0, box_rect.top() - 13.0, horiz_w, 26.0),
            "bottom": QRectF(cx - horiz_w / 2.0, box_rect.bottom() - 13.0, horiz_w, 26.0),
            "left": QRectF(box_rect.left() - 14.0, cy - vert_h / 2.0, 28.0, vert_h),
            "right": QRectF(box_rect.right() - 14.0, cy - vert_h / 2.0, 28.0, vert_h),
        }
        return outer, formula_rect, ref_rect, box_rect, edge_rects

    def _hit_edge(self, pos: QPointF) -> Optional[str]:
        if self._mode != "manual_edges" or not self._interactive:
            return None
        _outer, _formula, _ref, _box, edge_rects = self._layout_geometry()
        for key, rect in edge_rects.items():
            if rect.contains(pos):
                return key
        return None

    def mouseMoveEvent(self, event) -> None:
        hit = self._hit_edge(QPointF(event.pos()))
        if hit != self._hovered_edge:
            self._hovered_edge = hit
            self.update()
        self.setCursor(Qt.PointingHandCursor if hit is not None else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_edge is not None:
            self._hovered_edge = None
            self.update()
        self.setCursor(Qt.ArrowCursor)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._mode == "manual_edges" and self._interactive:
            hit = self._hit_edge(QPointF(event.pos()))
            if hit is not None and self._on_toggle_edge is not None:
                self._on_toggle_edge(hit)
                event.accept()
                return
        super().mousePressEvent(event)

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

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        outer, formula_rect, ref_rect, box_rect, edge_rects = self._layout_geometry()

        # 1. 同心圆角底框与工程网格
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

        grid_color = QColor(COLORS.brand_fg)
        grid_color.setAlpha(18)
        painter.setPen(QPen(grid_color, 1.0))
        step = 18
        w_int, h_int = self.width(), int(formula_rect.top())
        for x in range(step, w_int, step):
            painter.drawLine(QPointF(float(x), 0.0), QPointF(float(x), float(h_int)))
        for y in range(step, h_int, step):
            painter.drawLine(QPointF(0.0, float(y)), QPointF(float(w_int), float(y)))

        # 2. 图例、外层参考边界、核心模式图形与底部公式
        self._draw_legend(painter, float(self.width()))
        self._draw_reference_frame(painter, ref_rect)
        if self._mode == "auto_near":
            self._draw_auto_mode(painter, ref_rect, box_rect)
        else:
            self._draw_manual_mode(painter, ref_rect, box_rect, edge_rects)
        self._draw_formula_bar(painter, formula_rect)
        painter.end()


class StretchEdgeWindow(BaseToolDialog):
    """批量拉边对话框：自动贴边 / 手动指定边，对齐 Profile 或参考层边缘。"""

    def __init__(
        self,
        service: Any,
        context: Optional[StretchEdgeContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("批量拉边", parent, version=module_version("stretch_edge"))
        self._service = service
        self._context = resolved_context
        self._mode = "auto_near"
        self._direction = "out"
        self._selected_edges: List[str] = ["left"]
        self._edge_btns: Dict[str, QPushButton] = {}
        self._syncing_step = False

        self._build_layout()
        self._apply_context(resolved_context)
        # 按全参数行展开态预估初始高度，避免从 Profile 切到参考图层时整窗与左侧画布被突然撑大
        self.threshold_row_widget.setVisible(True)
        self.ref_layer_row.setVisible(True)
        self.ensurePolished()
        if self.layout() is not None:
            self.layout().activate()
        full_params_h = self.minimumSizeHint().height() + 12
        self._sync_mode_ui()
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        self.finalize_window(760, max(510, full_params_h), min_w=680, min_h=max(430, full_params_h))
        # 提示条和参考图层行会动态展开，最小尺寸需随可见内容更新。
        self.layout().setSizeConstraint(QLayout.SetMinimumSize)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "批量拉边",
            "",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        # 异常/警告统一横幅（位于顶栏正下方，无告警自动隐藏）
        self.status_banner = StatusBanner(self)
        root.addWidget(self.status_banner)

        # 精简上下文状态行（零多余外层卡片）
        root.addLayout(self._build_context_strip())

        # 主体左右双栏
        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_canvas_card(), 11)
        body.addWidget(self._build_params_card(), 10)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "执行拉边",
                cancel_text="关闭",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
            )
        )

    def _build_context_strip(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(SPACING.xs, 0, SPACING.xs, 0)
        row.setSpacing(SPACING.sm)

        work_lbl = QLabel("工作层", self)
        work_lbl.setProperty("role", "secondary")
        self.work_layer_badge = QLabel("", self)
        self.work_layer_badge.setProperty("badge", "brand")
        self.box_count_badge = QLabel("", self)
        self.box_count_badge.setProperty("badge", "neutral")
        self.profile_badge = QLabel("", self)
        self.profile_badge.setProperty("badge", "neutral")

        row.addWidget(work_lbl)
        row.addWidget(self.work_layer_badge)
        row.addWidget(self.box_count_badge)
        row.addWidget(self.profile_badge)
        row.addStretch(1)
        return row

    def _build_canvas_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        head = QHBoxLayout()
        head.setSpacing(6)
        title = QLabel("方位与贴边预览", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.edge_summary_badge = QLabel("", card)
        self.edge_summary_badge.setProperty("badge", "countActive")
        head.addWidget(title)
        head.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        head.addStretch(1)
        head.addWidget(self.edge_summary_badge, 0, Qt.AlignVCenter)
        layout.addLayout(head)

        self.edge_canvas = _StretchEdgeCanvas(card, on_toggle_edge=self._toggle_edge)
        layout.addWidget(self.edge_canvas, 1)
        return card

    def _build_params_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setMinimumWidth(300)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        # 1. 拉伸模式（从属参数「贴边范围」紧跟模式区块内折叠显隐）
        mode_box = QVBoxLayout()
        mode_box.setSpacing(SPACING.sm)
        mode_lbl = QLabel("1. 拉伸模式", card)
        mode_lbl.setProperty("role", "sectionTitle")
        mode_box.addWidget(mode_lbl)

        self.mode_control = SegmentedControl(
            (("自动贴边", "auto_near"), ("手动指定边", "manual_edges")),
            card,
        )
        self.mode_control.changed.connect(lambda val: self._set_mode(str(val)))
        self.btn_mode_auto = self.mode_control._buttons[0]
        self.btn_mode_manual = self.mode_control._buttons[1]
        mode_box.addWidget(self.mode_control)

        self.threshold_row_widget = QFrame(card)
        self.threshold_row_widget.setProperty("ruleBox", True)
        t_row = QHBoxLayout(self.threshold_row_widget)
        t_row.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        t_row.setSpacing(SPACING.sm)
        t_lbl = QLabel("贴边范围", self.threshold_row_widget)
        t_lbl.setProperty("role", "secondary")
        self.threshold_spin = _make_mm_spin(
            self.threshold_row_widget, low=0.05, high=50.0, default=1.0, step=0.1
        )
        self.threshold_spin.setToolTip("仅拉距离参考边 ≤ 此值且无相邻框遮挡的边")
        self.threshold_spin.valueChanged.connect(lambda _v: self._on_param_value_changed())
        t_row.addWidget(t_lbl)
        t_row.addWidget(self.threshold_spin, 1)
        mode_box.addWidget(self.threshold_row_widget)
        layout.addLayout(mode_box)

        # 2. 参考对象（SegmentedControl 保持属性名 ref_type_combo 兼容单测）
        ref_box = QVBoxLayout()
        ref_box.setSpacing(SPACING.sm)
        ref_lbl = QLabel("2. 参考对象", card)
        ref_lbl.setProperty("role", "sectionTitle")
        ref_box.addWidget(ref_lbl)

        self.ref_type_combo = SegmentedControl(_REF_OPTIONS, card)
        self.ref_type_combo.changed.connect(lambda _val: self._on_ref_type_changed())
        ref_box.addWidget(self.ref_type_combo)

        self.ref_layer_row = QFrame(card)
        self.ref_layer_row.setProperty("ruleBox", True)
        rl_row = QHBoxLayout(self.ref_layer_row)
        rl_row.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        rl_row.setSpacing(SPACING.sm)
        rl_lbl = QLabel("参考图层", self.ref_layer_row)
        rl_lbl.setProperty("role", "secondary")
        self.ref_layer_combo = QComboBox(self.ref_layer_row)
        self.ref_layer_combo.setMinimumWidth(120)
        self.ref_layer_combo.currentIndexChanged.connect(self._on_ref_layer_changed)
        rl_row.addWidget(rl_lbl)
        rl_row.addWidget(self.ref_layer_combo, 1)
        ref_box.addWidget(self.ref_layer_row)
        layout.addLayout(ref_box)

        # 3. 方向与距离
        dir_box = QVBoxLayout()
        dir_box.setSpacing(SPACING.sm)
        self.offset_title_lbl = QLabel("3. 目标位置", card)
        self.offset_title_lbl.setProperty("role", "sectionTitle")
        dir_box.addWidget(self.offset_title_lbl)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(SPACING.sm)
        self.dir_control = SegmentedControl(
            (("向外", "out"), ("向内", "in")),
            card,
        )
        self.dir_control.changed.connect(lambda val: self._set_direction(str(val)))
        self.btn_dir_out = self.dir_control._buttons[0]
        self.btn_dir_in = self.dir_control._buttons[1]

        self.offset_spin = _make_mm_spin(card, low=0.0, high=100.0, default=0.3, step=0.05)
        self.offset_spin.valueChanged.connect(lambda _v: self._on_param_value_changed())

        dir_row.addWidget(self.dir_control, 1)
        dir_row.addWidget(self.offset_spin, 1)
        dir_box.addLayout(dir_row)
        layout.addLayout(dir_box)

        layout.addStretch(1)
        return card

    def _apply_context(self, context: StretchEdgeContext) -> None:
        self._context = context

        self.work_layer_badge.setText(context.work_layer or "未检测")
        self.box_count_badge.setText(f"已选 {context.selected_box_count} 个闭合框")
        if context.profile_source == "live_profile" and context.profile_available:
            self.profile_badge.setText("Profile 实时轮廓")
            repolish(self.profile_badge, badge="board")
        elif context.profile_source == "disk_profile" and context.profile_available:
            self.profile_badge.setText("Profile 异形轮廓")
            repolish(self.profile_badge, badge="board")
        elif context.profile_available:
            self.profile_badge.setText("Profile 矩形回退")
            repolish(self.profile_badge, badge="mask")
        else:
            self.profile_badge.setText("无 Profile")
            repolish(self.profile_badge, badge="neutral")

        current_ref = self.ref_layer_combo.currentText().strip()
        self.ref_layer_combo.blockSignals(True)
        self.ref_layer_combo.clear()
        layer_names = [layer.name for layer in context.layers]
        for name in layer_names:
            self.ref_layer_combo.addItem(name)
        if current_ref and current_ref in layer_names:
            self.ref_layer_combo.setCurrentText(current_ref)
        elif "gko" in layer_names:
            self.ref_layer_combo.setCurrentText("gko")
        self.ref_layer_combo.blockSignals(False)

        if context.error_message:
            self.status_banner.set_banner("danger", context.error_message)
        elif context.warning_message:
            self.status_banner.set_banner("warn", context.warning_message)
        else:
            self.status_banner.set_banner("info", "")

        self._sync_canvas()
        self._update_action_state()

    def _current_ref_type(self) -> str:
        return str(self.ref_type_combo.currentData() or "profile")

    def _set_mode(self, mode: str) -> None:
        if self._busy or self._mode == mode:
            return
        self._mode = mode
        if mode == "auto_near" and self._current_ref_type() == "none":
            self.ref_type_combo.setCurrentIndex(0, emit_signal=False)
        self._sync_mode_ui()

    def _toggle_edge(self, edge_key: str) -> None:
        if self._busy:
            return
        if edge_key in self._selected_edges:
            self._selected_edges.remove(edge_key)
        else:
            self._selected_edges.append(edge_key)
        self._sync_mode_ui()

    def _set_direction(self, direction: str) -> None:
        if self._busy:
            return
        self._direction = direction
        self._sync_mode_ui()

    def _on_ref_type_changed(self) -> None:
        ref_type = self._current_ref_type()
        if ref_type == "none" and self._mode == "auto_near":
            self._mode = "manual_edges"
        self._sync_mode_ui()

    def _on_ref_layer_changed(self) -> None:
        self._sync_canvas()
        self._update_action_state()

    def _on_param_value_changed(self) -> None:
        self._sync_canvas()
        self._update_action_state()

    def _sync_canvas(self) -> None:
        ordered = [k for k, _ in _EDGE_BUTTONS if k in self._selected_edges]
        if self._mode == "auto_near":
            self.edge_summary_badge.setText(f"自动吸附 · ≤ {_fmt_mm(self.threshold_spin.value())} mm")
            repolish(self.edge_summary_badge, badge="countActive")
        elif ordered:
            names = " ".join(_EDGE_LABELS[k] for k in ordered)
            self.edge_summary_badge.setText(f"已选 {len(ordered)}/4 边 · {names}")
            repolish(self.edge_summary_badge, badge="countActive")
        else:
            self.edge_summary_badge.setText("未选目标边")
            repolish(self.edge_summary_badge, badge="danger")

        self.edge_canvas.set_state(
            mode=self._mode,
            ref_type=self._current_ref_type(),
            ref_layer=self.ref_layer_combo.currentText().strip(),
            direction=self._direction,
            offset_mm=self.offset_spin.value(),
            threshold_mm=self.threshold_spin.value(),
            selected_edges=ordered,
            profile_available=self._context.profile_available,
        )

    def _sync_mode_ui(self) -> None:
        is_auto = self._mode == "auto_near"
        self.mode_control.setCurrentData(self._mode, emit_signal=False)
        self.threshold_row_widget.setVisible(is_auto)

        for key, btn in self._edge_btns.items():
            _set_choice_active(btn, key in self._selected_edges)

        ref_type = self._current_ref_type()
        self.ref_layer_row.setVisible(ref_type == "layer")
        self.offset_title_lbl.setText("3. 推拉增量" if ref_type == "none" else "3. 目标位置")
        self.dir_control.setItemText(0, "向外扩" if ref_type == "none" else "向外")
        self.dir_control.setItemText(1, "向内缩" if ref_type == "none" else "向内")
        self.dir_control.setCurrentData(self._direction, emit_signal=False)
        self._sync_canvas()
        self._update_action_state()

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._syncing_step:
            return
        prev_step = self._context.step
        self._syncing_step = True
        self._set_busy(True, f"正在读取 {step or prev_step} 选中线框…")

        def _on_ok(new_ctx: StretchEdgeContext) -> None:
            self._syncing_step = False
            self._set_busy(False)
            self._apply_context(new_ctx)
            if new_ctx.job:
                self.update_header_job(new_ctx.job)

        def _on_err(exc: Exception) -> None:
            self._syncing_step = False
            self._set_busy(False, "刷新失败")
            self.show_error("读取选区失败", str(exc))
            if self.step_combo is not None and prev_step:
                self.step_combo.blockSignals(True)
                self.step_combo.setCurrentText(prev_step)
                self.step_combo.blockSignals(False)
            self._update_action_state()

        self.run_async(
            lambda: self._service.load_context(step=step) if step else self._service.load_context(),
            on_success=_on_ok,
            on_error=_on_err,
        )

    def _on_refresh(self) -> None:
        self._reload_context(self._current_step() or None)

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or self._syncing_step or not clean or clean == self._context.step:
            return
        self._reload_context(clean)

    def _build_request(self) -> StretchEdgeRequest:
        ref_type = self._current_ref_type()
        ordered_edges = tuple(k for k, _ in _EDGE_BUTTONS if k in self._selected_edges)
        return StretchEdgeRequest(
            job=self._context.job,
            step=self._current_step(),
            work_layer=self._context.work_layer,
            mode=self._mode,
            ref_type=ref_type,
            ref_layer=self.ref_layer_combo.currentText().strip() if ref_type == "layer" else "",
            direction=self._direction,
            offset_mm=round(self.offset_spin.value(), 6),
            near_threshold_mm=round(self.threshold_spin.value(), 6),
            edges=ordered_edges if self._mode == "manual_edges" else (),
        )

    def _update_action_state(self) -> None:
        if self._busy or self.btn_ok is None:
            return
        ref_type = self._current_ref_type()
        can_run = self._context.ready and self._context.selected_box_count > 0
        reason = ""
        if not can_run:
            reason = self._context.error_message or "请先在当前工作层框选闭合线框"
        elif self._mode == "manual_edges" and not self._selected_edges:
            can_run = False
            reason = "请至少点选一条目标边"
        elif ref_type == "layer" and not self.ref_layer_combo.currentText().strip():
            can_run = False
            reason = "请选择参考图层"
        elif ref_type == "profile" and not self._context.profile_available:
            can_run = False
            reason = "当前 STEP 缺少可用 Profile"
        elif ref_type == "none" and self.offset_spin.value() <= 0:
            can_run = False
            reason = "无基准模式下推拉增量须大于 0"

        self.btn_ok.setEnabled(can_run)
        self.status_label.setText("" if can_run else reason)

    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        for widget in (
            self.mode_control,
            self.threshold_spin,
            self.ref_type_combo,
            self.ref_layer_combo,
            self.dir_control,
            self.offset_spin,
            self.btn_cancel,
        ):
            widget.setEnabled(not busy)
        self.edge_canvas.set_interactive(not busy)
        for btn in self._edge_btns.values():
            btn.setEnabled(not busy)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy)
            self.btn_ok.setText("执行中…" if busy else "执行拉边")
        self.status_label.setText(status_text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_confirm(self) -> None:
        if self._busy or self.btn_ok is None or not self.btn_ok.isEnabled():
            return
        if self.status_banner.level == "success":
            self.status_banner.set_banner("info", "")
        req = self._build_request()
        self._set_busy(True, f"正在拉伸 {req.work_layer}（{self._context.selected_box_count} 个闭合框）…")

        def _on_ok(result: StretchEdgeResult) -> None:
            self._set_busy(False, result.message or "完成")
            if not result.ok:
                self.show_error("执行失败", result.message or "批量拉边失败。")
                self._update_action_state()
                return
            msg = (result.message or "批量拉边完成。").strip()
            self.status_banner.set_banner("success", msg)
            self._update_action_state()
            if not self.status_label.text():
                self.status_label.setText(msg.splitlines()[0])
                self.status_label.setToolTip(msg)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))
            self._update_action_state()

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        self.status_banner.refresh()
        self.edge_canvas.update()
        self.mode_control.update()
        self.ref_type_combo.update()
        self.dir_control.update()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewStretchEdgeService

        scenario = "empty" if "--empty" in sys.argv else "ready"
        StretchEdgeWindow(_PreviewStretchEdgeService(scenario)).show_modal()
