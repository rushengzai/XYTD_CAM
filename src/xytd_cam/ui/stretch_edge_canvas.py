"""Stretch edge canvas."""

from __future__ import annotations

from typing import Callable, Dict, Optional, Sequence, Tuple
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget
from .tokens import COLORS, RADII

from .stretch_edge_paint import _fmt_mm, _StretchEdgePaint


class _StretchEdgeCanvas(_StretchEdgePaint, QWidget):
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
