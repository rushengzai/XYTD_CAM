"""加尾孔前端窗体（默认不选层、选层即时算坐标、一步直接写入钻孔层）。"""

from __future__ import annotations

import os
import sys
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.endhole import calculate_placements as compute_endhole_placements, format_endhole_coordinate

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
    SegmentedControl,
    StatusBanner,
    make_scale_spin,
    repolish,
)
from .contracts import (
    EndholeContext,
    EndholePlacement,
    EndholeRequest,
    EndholeResult,
    LayerMeta,
)
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app, install_smooth_scroll

__all__ = [
    "EndholeContext",
    "EndholePlacement",
    "EndholeRequest",
    "EndholeResult",
    "EndholeWindow",
    "compute_endhole_placements",
]


class _DrillLayerRow(LayerSelectRow):
    """DRILL 钻孔层单选行（制程指示条 + 单选圆点指示器 + 层名 + 目标层徽标）。"""

    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, name, checked, on_click, "endholeDrillRow")
        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "brand" if checked else "monoNeutral")
        self.layout().addWidget(self.state_label)
        self._refresh()

    def _refresh(self) -> None:
        self.state_label.setText("目标层" if self._checked else "")
        self.state_label.setVisible(self._checked)
        repolish(self.state_label, badge="brand" if self._checked else "monoNeutral")
        super()._refresh()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if self._checked or self._hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_selected if self._checked else COLORS.bg_hover))
            painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), float(RADII.badge), float(RADII.badge))
            painter.setBrush(QColor(COLORS.brand_fg if self._checked else COLORS.border_brand))
            bar_h = min(20.0, max(12.0, h - 10.0))
            painter.drawRoundedRect(QRectF(8.0, (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)

        # 单选圆点语义（Radio 环 + 选中实心圆点，区别于多选方形复选框）
        outer_d = 16.0
        cx = 28.0
        cy = h / 2.0
        outer_rect = QRectF(cx - outer_d / 2.0, cy - outer_d / 2.0, outer_d, outer_d)
        ring_color = COLORS.brand_fg if self._checked else (
            COLORS.border_brand if self._hovered else COLORS.border_strong
        )
        painter.setPen(QPen(QColor(ring_color), 1.8 if self._checked else 1.4))
        painter.setBrush(QColor(COLORS.bg_surface))
        painter.drawEllipse(outer_rect)
        if self._checked:
            inner_d = 8.0
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.brand_fg))
            painter.drawEllipse(QRectF(cx - inner_d / 2.0, cy - inner_d / 2.0, inner_d, inner_d))
        painter.end()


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
        # 左侧示意 PCB 板边，右侧自下而上排布尾孔
        board_rect = QRectF(12.0, 28.0, max(54.0, w * 0.28), max(46.0, h - 52.0))
        painter.setPen(QPen(board_border, 1.0, Qt.DashLine))
        painter.setBrush(board_fill)
        painter.drawRoundedRect(board_rect, 4.0, 4.0)
        painter.setPen(QColor(COLORS.text_muted))
        painter.setFont(QFont(FONTS.ui, 7))
        painter.drawText(board_rect, Qt.AlignCenter, "PCB\n板边")

        axis_x = min(w - 58.0, board_rect.right() + 34.0)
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
                dim_x = x1 + max(r1, r2) + 8.0
                if e1 - e2 >= 3.0:
                    painter.drawLine(QPointF(dim_x, e1), QPointF(dim_x, e2))
                    painter.drawLine(QPointF(dim_x - 2.5, e1), QPointF(dim_x + 2.5, e1))
                    painter.drawLine(QPointF(dim_x - 2.5, e2), QPointF(dim_x + 2.5, e2))
                    painter.setFont(QFont(FONTS.mono, 7, QFont.Bold))
                    painter.drawText(
                        QRectF(dim_x + 3.0, (e1 + e2) / 2.0 - 6.0, 42.0, 12.0),
                        Qt.AlignLeft | Qt.AlignVCenter,
                        f"{self._gap_mm:g}",
                    )


class EndholeWindow(BaseToolDialog):
    """加尾孔对话框：默认不预选钻孔层，选层后直接展示坐标并一步写入。"""

    def __init__(
        self,
        service: Any,
        context: Optional[EndholeContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("加尾孔", parent, version=module_version("endhole"))
        self._service = service
        self._context = resolved_context
        # 只保留 DRILL 钻孔层（层属性 layer_type == drill），非钻孔层一律不显示
        self._layers: List[LayerMeta] = [
            item for item in resolved_context.layers if item.layer_type.lower() == "drill"
        ]
        self._selected_layer: str = ""
        self._needs_refresh = False
        self._layer_rows: Dict[str, _DrillLayerRow] = {}
        self._tool_sizes: Tuple[float, ...] = ()
        self._preview_rows: List[Tuple[QListWidgetItem, QGridLayout, QLabel, QLabel, QLabel]] = []
        self._tool_cache: Dict[Tuple[str, str, str], Tuple[float, ...]] = {
            (resolved_context.job, resolved_context.step, name): tuple(sizes)
            for name, sizes in resolved_context.tools_by_layer
        }

        self._build_layout()
        self._refresh_preview_list()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(760, 560, min_w=640, min_h=480)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "加尾孔",
            "",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)
        self.feedback_banner = StatusBanner(self)
        root.addWidget(self.feedback_banner)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 5)
        body.addWidget(self._build_right_card(), 4)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "添加尾孔",
                cancel_text="关闭",
                on_ok=self._on_apply,
                on_cancel=self._on_cancel,
            )
        )

    def _build_left_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(self, "目标钻孔层")
        layout = card.layout()
        self.layer_count_badge = card.count
        self.layer_list = card.layers

        self.layer_hint = QLabel("点选一个 DRILL 钻孔层（单选，仅显示钻孔属性层）", card)
        self.layer_hint.setProperty("role", "muted")
        card.insert_hint(self.layer_hint)

        self.layer_list.setMaximumHeight(132)
        self._rebuild_layer_list()

        tool_top = QHBoxLayout()
        sub = QLabel("尾孔刀径与坐标列表", card)
        sub.setProperty("role", "sectionTitle")
        self.tool_count_badge = QLabel("未选层", card)
        self.tool_count_badge.setProperty("badge", "count")
        tool_top.addWidget(sub)
        tool_top.addStretch(1)
        tool_top.addWidget(self.tool_count_badge, 0, Qt.AlignVCenter)
        layout.addLayout(tool_top)

        self.preview_list = QListWidget(card)
        self.preview_list.setSelectionMode(QListWidget.NoSelection)
        self.preview_list.setFocusPolicy(Qt.NoFocus)
        self.preview_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.preview_list.viewport().installEventFilter(self)
        install_smooth_scroll(self.preview_list, step_px=38)
        layout.addWidget(self.preview_list, 1)

        self.empty_label = QLabel("请在上方选择目标钻孔层", card)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        layout.addWidget(self.empty_label, 1)
        return card

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("排布参数", card)
        title.setProperty("role", "sectionTitle")
        self.btn_reset = QPushButton("恢复默认", card)
        self.btn_reset.setToolTip("重置为起始 (20, -10) mm、净距 1.0 mm、水平向右")
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self._reset_defaults)
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.btn_reset)
        layout.addLayout(top)

        self.x_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=20.0)
        self.y_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=-10.0)
        self.gap_spin = make_scale_spin(card, low=0.1, high=50.0, step=0.5, decimals=3, default=1.0)
        for spin in (self.x_spin, self.y_spin, self.gap_spin):
            spin.valueChanged.connect(lambda _v: self._refresh_preview_list())

        for label, spin in (
            ("起始 X (mm)", self.x_spin),
            ("起始 Y (mm)", self.y_spin),
            ("孔边净距 (mm)", self.gap_spin),
        ):
            row = QHBoxLayout()
            l = QLabel(label, card)
            l.setProperty("role", "secondary")
            row.addWidget(l)
            row.addWidget(spin, 1)
            layout.addLayout(row)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(SPACING.sm)
        dl = QLabel("排布方向", card)
        dl.setProperty("role", "secondary")
        self.dir_combo = SegmentedControl(
            (("水平向右", "horizontal"), ("垂直向上", "vertical")),
            card,
        )
        self.dir_combo.changed.connect(lambda _v: self._refresh_preview_list())
        dir_row.addWidget(dl)
        dir_row.addWidget(self.dir_combo, 1)
        layout.addLayout(dir_row)

        summary_box = QFrame(card)
        summary_box.setProperty("ruleBox", True)
        s_layout = QVBoxLayout(summary_box)
        s_layout.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        self.span_label = QLabel("", summary_box)
        self.span_label.setWordWrap(True)
        self.span_label.setProperty("role", "secondary")
        s_layout.addWidget(self.span_label)
        layout.addWidget(summary_box)

        self.diagram_canvas = _EndholeDiagramCanvas(card)
        layout.addWidget(self.diagram_canvas, 1)
        return card

    def _rebuild_layer_list(self) -> None:
        """按 DRILL 层属性重建单选列表（默认不选；换 Step/刷新后只保留仍存在的选中项）。"""
        self._selected_layer = self._selected_layer if self._selected_layer in {
            item.name for item in self._layers
        } else ""
        self._layer_rows = self._layer_card.populate(
            self._layers,
            lambda item: _DrillLayerRow(
                item.name, item.name == self._selected_layer, self._on_select_layer, self.layer_list
            ),
        )
        has_layers = bool(self._layers)
        self.layer_list.setVisible(has_layers)
        self.layer_count_badge.setText(f"DRILL {len(self._layers)} 层")
        self.layer_hint.setText(
            "点选一个 DRILL 钻孔层（单选，仅显示钻孔属性层）" if has_layers
            else "当前工单无 DRILL 钻孔层（层属性 drill）"
        )

    def _on_select_layer(self, name: str) -> None:
        """单选：点选某 DRILL 层，取消其它层的勾选并重新加载刀径。"""
        if self._busy or self._needs_refresh:
            return
        self.feedback_banner.set_banner("info", "")
        if self._selected_layer == name:
            return
        self._selected_layer = name
        for layer_name, row in self._layer_rows.items():
            row.set_checked(layer_name == name)
        self._reload_tools()

    def _on_step_changed(self, _step: str = "") -> None:
        self.feedback_banner.set_banner("info", "")
        self._reload_tools()

    def _current_layer(self) -> str:
        return self._selected_layer.strip()

    def _build_request(self) -> EndholeRequest:
        return EndholeRequest(
            job=self._context.job,
            step=self._current_step(),
            drill_layer=self._current_layer(),
            start_x=float(self.x_spin.value()),
            start_y=float(self.y_spin.value()),
            gap_mm=float(self.gap_spin.value()),
            direction=str(self.dir_combo.currentData() or "horizontal"),
        )

    def _reset_defaults(self) -> None:
        self.x_spin.setValue(20.0)
        self.y_spin.setValue(-10.0)
        self.gap_spin.setValue(1.0)
        self.dir_combo.setCurrentIndex(0)
        self._refresh_preview_list()

    def _invalidate_preview(self) -> None:
        """工单读取或写入结果未确认时，禁用旧刀表和快捷键，等用户手动刷新。"""
        self._needs_refresh = True
        self._tool_cache.clear()
        self._tool_sizes = ()
        self._refresh_preview_list()

    def _on_refresh(self) -> None:
        """从 Genesis 重读最新工单、STEP 与钻孔层列表，并按需刷新已选层刀径。"""
        if self._busy:
            return
        self.feedback_banner.set_banner("info", "")
        prev_job = self._context.job
        prev_step = self._current_step()
        self._invalidate_preview()

        def _on_ok(ctx: EndholeContext) -> None:
            self._context = ctx
            self._needs_refresh = False
            self._layers = [item for item in ctx.layers if item.layer_type.lower() == "drill"]
            self._tool_cache = {
                (ctx.job, ctx.step, name): tuple(sizes) for name, sizes in ctx.tools_by_layer
            }
            self.update_header_job(ctx.job)
            if prev_job and prev_job.strip().lower() == ctx.job.strip().lower():
                step_map = {name.strip().lower(): name.strip() for name in ctx.steps if name.strip()}
                target_step = step_map.get(prev_step.lower(), ctx.step)
            else:
                target_step = ctx.step
                self._selected_layer = ""
            self.sync_step_combo(self.step_combo, ctx.steps, target_step)
            self._rebuild_layer_list()
            self._set_busy(
                False,
                f"已刷新：{ctx.job.upper()} / {self._current_step()}（{len(self._layers)} 个钻孔层）",
            )
            if self._selected_layer:
                self._reload_tools()
            else:
                self._tool_sizes = ()
                self._refresh_preview_list()

        self.exec_service(
            "正在从 Genesis 刷新工单与钻孔层…",
            self._service.load_context,
            _on_ok,
            err_title="刷新失败",
            err_status="刷新失败",
        )

    def _reload_tools(self) -> None:
        if self._busy or self._needs_refresh:
            return
        step = self._current_step()
        layer = self._current_layer()
        if not step or not layer:
            self._tool_sizes = ()
            self.status_label.setText("请先选择目标钻孔层")
            self._refresh_preview_list()
            return
        job = self._context.job
        cache_key = (job, step, layer)
        if cache_key in self._tool_cache:
            self._tool_sizes = self._tool_cache[cache_key]
            self.status_label.setText(f"已加载 {layer} · {len(self._tool_sizes)} 把刀")
            self._refresh_preview_list()
            return
        self._tool_sizes = ()
        self._refresh_preview_list()
        self._set_busy(True, f"正在读取 {layer} 刀径…")

        def _on_ok(tools) -> None:
            if cache_key != (self._context.job, self._current_step(), self._current_layer()):
                self._invalidate_preview()
                self._set_busy(False, "目标已变化，请刷新后重新确认")
                return
            resolved = tuple(tools)
            self._tool_sizes = resolved
            self._tool_cache[cache_key] = resolved
            self._set_busy(False, f"已加载 {layer} · {len(self._tool_sizes)} 把刀")
            self._refresh_preview_list()

        def _on_err(exc: Exception) -> None:
            self._tool_sizes = ()
            self._set_busy(False, f"读取刀径失败：{exc}")
            self._refresh_preview_list()

        self.run_async(lambda: self._service.load_tools(job, step, layer), on_success=_on_ok, on_error=_on_err)

    def _refresh_preview_list(self) -> None:
        layer = self._current_layer()
        start_x = float(self.x_spin.value())
        start_y = float(self.y_spin.value())
        gap_mm = float(self.gap_spin.value())
        direction = str(self.dir_combo.currentData() or "horizontal")
        placements = compute_endhole_placements(
            self._tool_sizes,
            start_x=start_x,
            start_y=start_y,
            gap_mm=gap_mm,
            direction=direction,
        )
        self.diagram_canvas.set_state(
            placements=placements if layer else (),
            start_x=start_x,
            start_y=start_y,
            gap_mm=gap_mm,
            direction=direction,
            layer_name=layer,
        )
        self._preview_rows.clear()
        self.preview_list.clear()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(bool(layer) and bool(placements) and not self._busy)

        if not layer:
            self.tool_count_badge.setText("未选层")
            repolish(self.tool_count_badge, badge="count")
            self.preview_list.setVisible(False)
            self.empty_label.setText("请在上方选择目标钻孔层")
            self.empty_label.setVisible(True)
            self.span_label.setText("选择钻孔层后自动计算每把刀的尾孔坐标。")
            return

        self.tool_count_badge.setText(f"共 {len(placements)} 把刀")
        repolish(self.tool_count_badge, badge="countActive" if placements else "count")
        if not placements:
            self.preview_list.setVisible(False)
            self.empty_label.setText("请刷新工单后重新核对刀径" if self._needs_refresh
                                     else f"图层 {layer} 未检测到有效钻孔刀径")
            self.empty_label.setVisible(True)
            self.span_label.setText("预览已失效，请核对现场后刷新。" if self._needs_refresh
                                    else "当前钻孔层无有效刀径，无法添加尾孔。")
            return

        self.preview_list.setVisible(True)
        self.empty_label.setVisible(False)
        for idx, p in enumerate(placements, 1):
            row_w = QFrame(self.preview_list)
            rl = QGridLayout(row_w)
            rl.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
            rl.setHorizontalSpacing(SPACING.sm)
            rl.setVerticalSpacing(SPACING.xs)
            rl.setColumnStretch(1, 1)

            num = QLabel(f"#{idx}", row_w)
            num.setProperty("role", "monoSmall")
            diameter_mm = Decimal(str(p.diameter_um)) / 1000
            size_text = format(diameter_mm, ".3f" if p.diameter_um % 1 == 0 else "f")
            sym = QLabel(f"{p.symbol} ({size_text}mm)", row_w)
            sym.setProperty("role", "mono")
            coord = QLabel(f"X={format_endhole_coordinate(p.x)}, Y={format_endhole_coordinate(p.y)}", row_w)
            coord.setProperty("badge", "monoNeutral")

            rl.addWidget(num, 0, 0)
            rl.addWidget(sym, 0, 1)
            rl.addWidget(coord, 0, 2, Qt.AlignVCenter)

            item = QListWidgetItem(self.preview_list)
            self.preview_list.setItemWidget(item, row_w)
            self._preview_rows.append((item, rl, num, sym, coord))
        self._fit_preview_rows()

        first, last = placements[0], placements[-1]
        span = abs(last.x - first.x) if self.dir_combo.currentData() == "horizontal" else abs(last.y - first.y)
        self.span_label.setText(
            f"首孔 ({format_endhole_coordinate(first.x)}, {format_endhole_coordinate(first.y)}) → "
            f"末孔 ({format_endhole_coordinate(last.x)}, {format_endhole_coordinate(last.y)})，"
            f"中心跨度 {format_endhole_coordinate(span)} mm。"
        )

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and watched is self.preview_list.viewport():
            self._fit_preview_rows()
            self.preview_list.scheduleDelayedItemsLayout()
        return super().eventFilter(watched, event)

    def _fit_preview_rows(self) -> None:
        """窄栏将坐标移至下一行，保留完整的小数位。"""
        if not self._preview_rows:
            return
        width = self.preview_list.viewport().width()
        number_width = max(num.sizeHint().width() for _, _, num, *_ in self._preview_rows)
        for item, grid, num, symbol, coord in self._preview_rows:
            num.setFixedWidth(number_width)
            needed = number_width + symbol.sizeHint().width() + 2 * SPACING.sm + 2 * grid.horizontalSpacing()
            narrow = width < needed + coord.fontMetrics().horizontalAdvance(coord.text()) + coord.frameWidth() * 2
            if coord.wordWrap() != narrow:
                grid.removeWidget(coord)
                coord.setWordWrap(narrow)
                if narrow:
                    grid.addWidget(coord, 1, 0, 1, 3)
                else:
                    grid.addWidget(coord, 0, 2, Qt.AlignVCenter)
            height = grid.heightForWidth(width) if narrow else grid.sizeHint().height()
            item.setSizeHint(QSize(0, max(2 * SPACING.lg, height) + SPACING.xs))

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        controls = [
            self.x_spin,
            self.y_spin,
            self.gap_spin,
            self.dir_combo,
            self.btn_reset,
            self.btn_cancel,
        ]
        self.layer_list.setEnabled(not busy and not self._needs_refresh)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy and not self._needs_refresh)
        if self.btn_refresh is not None:
            controls.append(self.btn_refresh)
        for w in controls:
            w.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy and not self._needs_refresh and bool(self._current_layer()) and bool(self._tool_sizes))
            self.btn_ok.setText("写入中…" if busy else "添加尾孔")
        self.status_label.setText(text or ("处理中…" if busy else ""))
        self.status_label.setToolTip(self.status_label.text())

    def _on_apply(self) -> None:
        if self._busy or self._needs_refresh:
            return
        req = self._build_request()
        preview = tuple(self._tool_sizes)
        if not req.drill_layer or not preview:
            return
        if self._tool_cache.get((req.job, req.step, req.drill_layer)) != preview:
            self._invalidate_preview()
            self._set_busy(False, "目标与预览不符，请刷新后重新确认")
            return
        self.feedback_banner.set_banner("info", "")
        self._set_busy(True, f"正在向 {req.drill_layer} 写入尾孔…")

        def _on_ok(result: EndholeResult) -> None:
            if not result.ok:
                self._invalidate_preview()
                self._set_busy(False, "写入未完成，请核对后刷新")
                self.show_error("写入失败", result.message or "尾孔写入失败。")
                return
            summary = f"已向 {result.drill_layer} 写入 {len(result.placements)} 颗尾孔。"
            self._set_busy(False, result.message or summary)
            self.feedback_banner.set_banner("success", summary)

        def _on_err(exc: Exception) -> None:
            self._invalidate_preview()
            self._set_busy(False, "写入结果未确认，请核对后刷新")
            detail = "Genesis 响应超时。" if getattr(exc, "code", None) == "timeout" else str(exc)
            self.show_error("写入结果未确认", f"{req.job}/{req.step}/{req.drill_layer}：{detail}\n"
                            "尾孔可能已写入，请先在 Genesis 核对后刷新，不要重复执行。")

        self.run_async(lambda: self._service.apply(req, expected_tool_sizes_um=preview),
                       on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._layer_rows.values():
            row._refresh()
        self.diagram_canvas.update()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewEndholeService

        EndholeWindow(_PreviewEndholeService()).show_modal()
