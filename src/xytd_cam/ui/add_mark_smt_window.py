"""加 MARK 点与定位孔 前端窗体（等比板框空间蓝图、2 列目标层芯片矩阵、非 set 确认防呆）。"""

from __future__ import annotations

import os
import sys
from typing import Any, List, Optional, Tuple

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.step_naming import ROLE_SET, primary_step_name
from xytd_cam.modules.add_mark_smt import calculate_corners

from .base_dialog import (
    BaseToolDialog,
    SegmentedControl,
    StatusBanner,
    ToggleOptionRow,
    make_help_badge,
    make_layer_type_badge,
    make_scale_spin,
    repolish,
)
from .contracts import (
    AddMarkSmtContext,
    AddMarkSmtRequest,
    AddMarkSmtResult,
    MarkSmtCorner,
    MarkSmtLayerTarget,
)
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app

__all__ = [
    "AddMarkSmtContext",
    "AddMarkSmtRequest",
    "AddMarkSmtResult",
    "AddMarkSmtWindow",
    "MarkSmtCorner",
    "MarkSmtLayerTarget",
    "compute_mark_smt_corners",
]

_DEFAULT_EDGE_X = 2.5
_DEFAULT_EDGE_Y = 2.5
_DEFAULT_SPACING = 5.0
_DEFAULT_ASYM = 5.0

_ROLE_FALLBACK_TYPE = {
    "drill": "drill",
    "copper": "signal",
    "solder_mask": "solder_mask",
    "emi": "solder_mask",
    "outline": "rout",
}

_RULE_TOOLTIP = (
    "按板框 Profile 四角排布 SMT 定位孔与 MARK 点（MARK 固定距 SMT 5 mm，右下角防呆 +5 mm）；\n"
    "字符标注严格写入 t / b 层，不回退 gtl / gbl；缺失图层自动跳过。"
)


def _fmt_mm(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def compute_mark_smt_corners(
    xmin: float,
    ymin: float,
    xmax: float,
    ymax: float,
    *,
    edge_side: str = "left_right",
    edge_x_mm: float = _DEFAULT_EDGE_X,
    edge_y_mm: float = _DEFAULT_EDGE_Y,
    mark_spacing_mm: float = _DEFAULT_SPACING,
    asymmetric_offset_mm: float = _DEFAULT_ASYM,
) -> Tuple[Tuple[MarkSmtCorner, ...], str]:
    """直接复用后端 calculate_corners 单一真源计算四角坐标；越界返回错误文案。"""
    try:
        corners = calculate_corners(
            xmin,
            ymin,
            xmax,
            ymax,
            edge_side=edge_side,
            edge_x_mm=edge_x_mm,
            edge_y_mm=edge_y_mm,
            mark_spacing_mm=mark_spacing_mm,
            asymmetric_offset_mm=asymmetric_offset_mm,
        )
    except ValueError as exc:
        return (), str(exc)
    return corners, ""


class _MarkSmtBlueprintCanvas(QWidget):
    """自绘等比板框空间蓝图：实时呈现工艺边带、四角 SMT/MARK 靶点与右下角防呆偏置标尺。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._xmin = 0.0
        self._ymin = 0.0
        self._xmax = 240.0
        self._ymax = 180.0
        self._edge_side = "left_right"
        self._edge_x = _DEFAULT_EDGE_X
        self._edge_y = _DEFAULT_EDGE_Y
        self._include_labels = True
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
        include_labels: bool,
        corners: Tuple[MarkSmtCorner, ...],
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
        self._corners = tuple(corners)
        self._error = error or ""
        self.update()

    def paintEvent(self, _event) -> None:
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

        # 2. 等比计算板框区域（限制极端纵横比以保四角可读）
        pad_x, pad_y = 32.0, 24.0
        avail_w = max(80.0, w - pad_x * 2.0)
        avail_h = max(80.0, h - pad_y * 2.0)
        ratio = max(0.45, min(2.4, prof_w / prof_h))
        if avail_w / avail_h > ratio:
            bh = avail_h
            bw = bh * ratio
        else:
            bw = avail_w
            bh = bw / ratio
        bx = (w - bw) / 2.0
        by = (h - bh) / 2.0
        board_rect = QRectF(bx, by, bw, bh)

        board_fill = QColor(COLORS.status_danger_bg if self._error else COLORS.bg_hover)
        board_stroke = QColor(COLORS.status_danger_fg if self._error else COLORS.brand_primary)
        painter.setPen(QPen(board_stroke, 1.8))
        painter.setBrush(board_fill)
        painter.drawRoundedRect(board_rect, 3.0, 3.0)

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

        if self._error or not self._corners:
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


class AddMarkSmtWindow(BaseToolDialog):
    """加 MARK 点与定位孔 参数配置与等比空间蓝图实时预览弹窗。"""

    def __init__(
        self,
        service: Any,
        context: Optional[AddMarkSmtContext] = None,
        *,
        initial_edge_side: str = "left_right",
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("加 MARK 点与定位孔", parent, version=module_version("add_mark_smt"))
        self._service = service
        self._context = resolved_context
        self._initial_edge_side = initial_edge_side
        self._reloading = False
        self.step_combo = None
        self._non_set_guard: Optional[ToggleOptionRow] = None
        self._non_set_box: Optional[QFrame] = None
        self._non_set_label: Optional[QLabel] = None
        self._corner_views: List[Tuple[QLabel, QLabel, QLabel, QLabel]] = []
        self._current_corners: Tuple[MarkSmtCorner, ...] = ()
        self._param_error = ""

        self._build_layout()
        self._refresh_preview()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(860, 620, min_w=740, min_h=540)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "加 MARK 点与定位孔",
            "",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self.status_banner = StatusBanner(self)
        root.addWidget(self.status_banner)

        self._notice_host = QWidget(self)
        self._notice_layout = QVBoxLayout(self._notice_host)
        self._notice_layout.setContentsMargins(0, 0, 0, 0)
        self._notice_layout.setSpacing(0)
        root.addWidget(self._notice_host)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 10)
        body.addWidget(self._build_right_card(), 12)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "添加 MARK 与 SMT 孔",
                cancel_text="关闭",
                on_ok=self._on_apply,
                on_cancel=self._on_cancel,
                show_ok=True,
            )
        )
        self._rebuild_notice()

    def _rebuild_notice(self) -> None:
        while self._notice_layout.count():
            item = self._notice_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._non_set_guard = None
        self._non_set_box = None
        self._non_set_label = None
        notice = self._build_notice_section()
        if notice is not None:
            self._notice_layout.addWidget(notice)
            self._notice_host.setVisible(True)
        else:
            self._notice_host.setVisible(False)
        if self.btn_ok is not None:
            self.btn_ok.setVisible(not bool(self._context.error_message))

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._reloading:
            return
        self.status_banner.set_banner("info", "")
        self._reloading = True
        self._set_busy(True, f"正在读取 {step or self._context.step} 板框与图层…")

        def _on_ok(new_ctx: AddMarkSmtContext) -> None:
            if not new_ctx.steps and self._context.steps:
                from dataclasses import replace
                new_ctx = replace(new_ctx, steps=self._context.steps)
            self._context = new_ctx
            if new_ctx.job:
                self.update_header_job(new_ctx.job)
            self._reloading = False
            self._set_busy(False)
            self._rebuild_notice()
            self._rebuild_target_chips()
            self._refresh_profile_label()
            self._refresh_preview()

        def _on_err(exc: Exception) -> None:
            self._reloading = False
            self._set_busy(False, f"切换 Step 失败：{exc}")

        self.run_async(
            lambda: self._service.load_context(step) if step else self._service.load_context(),
            on_success=_on_ok,
            on_error=_on_err,
        )

    def _on_refresh(self) -> None:
        step = self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step
        self._reload_context(step or None)

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or self._reloading or not clean or clean == self._context.step:
            return
        self._reload_context(clean)

    def _refresh_profile_label(self) -> None:
        ctx = self._context
        prof_text = (
            f"{_fmt_mm(ctx.profile_width)} × {_fmt_mm(ctx.profile_height)} mm"
            if ctx.profile_width > 0 and ctx.profile_height > 0
            else "未检测到 Profile"
        )
        self.profile_label.setText(prof_text)
        self.profile_label.setToolTip(
            f"X: {_fmt_mm(ctx.profile_xmin)}..{_fmt_mm(ctx.profile_xmax)} mm, "
            f"Y: {_fmt_mm(ctx.profile_ymin)}..{_fmt_mm(ctx.profile_ymax)} mm"
            if ctx.profile_width > 0 and ctx.profile_height > 0
            else "当前 Step 未检测到有效 Profile 外形"
        )

    def _style_non_set_box(self) -> None:
        if self._non_set_box is not None:
            self._non_set_box.setStyleSheet(
                f"background-color: {COLORS.status_warn_bg};"
                f"border: none; border-left: 4px solid {COLORS.status_warn_fg}; border-radius: {RADII.control}px;"
            )
        if self._non_set_label is not None:
            self._non_set_label.setStyleSheet(
                f"color: {COLORS.status_warn_fg}; font-size: {FONTS.small_size}px; font-weight: 600;"
                "background: transparent; border: none;"
            )

    def _build_notice_section(self) -> Optional[QWidget]:
        ctx = self._context
        if ctx.error_message:
            return StatusBanner(self, ctx.error_message, level="danger")

        if ctx.warning_message or (ctx.step and not ctx.is_set_step):
            box = QFrame(self)
            self._non_set_box = box
            col = QVBoxLayout(box)
            col.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
            col.setSpacing(SPACING.sm)

            expected_set = primary_step_name(ROLE_SET)
            msg = ctx.warning_message or f"当前 Step 为 {ctx.step}（非连片 {expected_set}），请确认是否需要在此 Step 添加 MARK 点与 SMT 孔。"
            warn_lbl = QLabel(msg, box)
            warn_lbl.setWordWrap(True)
            self._non_set_label = warn_lbl
            col.addWidget(warn_lbl)

            self._non_set_guard = ToggleOptionRow(
                f"确认在当前 Step（{ctx.step}）继续添加",
                checked=False,
                tooltip=f"默认仅推荐在连片 Step（{expected_set}）中执行",
                on_change=lambda _c: self._update_action_state(),
                parent=box,
            )
            col.addWidget(self._non_set_guard)
            self._style_non_set_box()
            return box

        return None

    def _build_left_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("排布参数", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.btn_reset = QPushButton("恢复默认", card)
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self._reset_defaults)
        top.addWidget(title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_reset)
        layout.addLayout(top)

        side_row = QHBoxLayout()
        side_row.setSpacing(SPACING.sm)
        side_lbl = QLabel("工艺边", card)
        side_lbl.setProperty("role", "secondary")
        self.edge_side_combo = SegmentedControl(
            (("左右工艺边", "left_right"), ("上下工艺边", "top_bottom")),
            card,
        )
        if self._initial_edge_side == "top_bottom":
            self.edge_side_combo.setCurrentIndex(1)
        self.edge_side_combo.changed.connect(lambda _v: self._refresh_preview())
        side_row.addWidget(side_lbl)
        side_row.addWidget(self.edge_side_combo, 1)
        layout.addLayout(side_row)

        self.edge_x_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_X)
        self.edge_y_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_Y)
        edge_tip = "四角统一按此距边排布（MARK 固定距 SMT 5 mm，右下角防呆 +5 mm）"
        for spin in (self.edge_x_spin, self.edge_y_spin):
            spin.setToolTip(edge_tip)
            spin.valueChanged.connect(lambda _v: self._refresh_preview())

        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING.sm)
        grid.setVerticalSpacing(SPACING.sm)
        for text, spin, col_idx in (("距边 X (mm)", self.edge_x_spin, 0), ("距边 Y (mm)", self.edge_y_spin, 2)):
            lbl = QLabel(text, card)
            lbl.setProperty("role", "secondary")
            grid.addWidget(lbl, 0, col_idx)
            grid.addWidget(spin, 0, col_idx + 1)
        layout.addLayout(grid)

        self.labels_toggle = ToggleOptionRow(
            "添加 SMT / M 字符标注",
            subtitle="写入 t / b 层，不回退 gtl / gbl",
            checked=True,
            tooltip="写入 t / b 层，不回退 gtl / gbl",
            on_change=lambda _c: self._refresh_preview(),
            parent=card,
        )
        layout.addWidget(self.labels_toggle)

        # 2 列紧凑目标图层芯片矩阵（一屏全览、零滚动条）
        layer_head = QHBoxLayout()
        ltitle = QLabel("目标图层命中", card)
        ltitle.setProperty("role", "sectionTitle")
        self.layer_count_badge = QLabel("", card)
        layer_head.addWidget(ltitle)
        layer_head.addStretch(1)
        layer_head.addWidget(self.layer_count_badge)
        layout.addLayout(layer_head)

        self._chips_host = QWidget(card)
        self._chips_host.setStyleSheet("background: transparent;")
        self._chips_grid = QGridLayout(self._chips_host)
        self._chips_grid.setContentsMargins(0, 0, 0, 0)
        self._chips_grid.setHorizontalSpacing(6)
        self._chips_grid.setVerticalSpacing(6)
        layout.addWidget(self._chips_host)
        layout.addStretch(1)

        self._rebuild_target_chips()
        return card

    def _rebuild_target_chips(self) -> None:
        while self._chips_grid.count():
            item = self._chips_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        matched_cnt = len(self._context.matched_layers)
        total_cnt = len(self._context.targets)
        self.layer_count_badge.setText(f"命中 {matched_cnt} / {total_cnt}")
        repolish(self.layer_count_badge, badge="board" if matched_cnt > 0 else "neutral")

        if not self._context.targets:
            empty = QLabel("未检测到可写入的目标图层", self._chips_host)
            empty.setProperty("role", "muted")
            self._chips_grid.addWidget(empty, 0, 0, 1, 2)
            return

        for idx, target in enumerate(self._context.targets):
            chip = self._build_target_chip(target, self._chips_host)
            self._chips_grid.addWidget(chip, idx // 2, idx % 2)

    def _build_target_chip(self, target: MarkSmtLayerTarget, parent: QWidget) -> QFrame:
        chip = QFrame(parent)
        chip.setProperty("ruleBox", True)
        chip.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        detail = (
            f"{target.layer_name}：SMT {target.smt_symbol}"
            if not target.mark_symbol
            else f"{target.layer_name}：SMT {target.smt_symbol} · M {target.mark_symbol}"
        )
        chip.setToolTip(detail if target.exists else f"{detail}（当前 Step 缺失，自动跳过）")
        if not target.exists:
            chip.setStyleSheet(
                f"background-color: {COLORS.bg_canvas}; border: 1px dashed {COLORS.border_strong};"
                f"border-radius: {RADII.control}px;"
            )

        row = QHBoxLayout(chip)
        row.setContentsMargins(SPACING.sm, 5, SPACING.sm, 5)
        row.setSpacing(6)

        name_lbl = QLabel(target.layer_name, chip)
        name_lbl.setProperty("role", "mono" if target.exists else "monoSmall")
        row.addWidget(name_lbl, 1)

        if target.exists:
            fallback_type = _ROLE_FALLBACK_TYPE.get(target.role, "")
            type_badge = make_layer_type_badge(fallback_type, chip, layer_name=target.layer_name)
            if type_badge is not None:
                row.addWidget(type_badge)
        else:
            skip = QLabel("跳过", chip)
            skip.setProperty("badge", "planned")
            row.addWidget(skip)
        return chip

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        top.setSpacing(SPACING.sm)
        title = QLabel("板框四角空间蓝图", card)
        title.setProperty("role", "sectionTitle")
        self.profile_label = QLabel("", card)
        self.profile_label.setProperty("role", "monoSmall")
        self.preview_badge = QLabel("就绪", card)
        self.preview_badge.setProperty("badge", "board")
        top.addWidget(title)
        top.addWidget(self.profile_label)
        top.addStretch(1)
        top.addWidget(self.preview_badge)
        layout.addLayout(top)
        self._refresh_profile_label()

        self.param_error_banner = StatusBanner(card, "", level="danger")
        self.param_error_label = self.param_error_banner.label
        layout.addWidget(self.param_error_banner)

        # 等比空间蓝图画布（QPainter 自绘）
        self.blueprint_canvas = _MarkSmtBlueprintCanvas(card)
        layout.addWidget(self.blueprint_canvas, 1)

        # 紧凑 2×2 坐标矩阵（零滚动条，精确数值辅助）
        matrix = QGridLayout()
        matrix.setContentsMargins(0, 0, 0, 0)
        matrix.setHorizontalSpacing(6)
        matrix.setVerticalSpacing(6)
        self._corner_views = []
        for idx in range(4):
            cframe = QFrame(card)
            cframe.setProperty("ruleBox", True)
            cframe.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            clayout = QVBoxLayout(cframe)
            clayout.setContentsMargins(SPACING.sm, 6, SPACING.sm, 6)
            clayout.setSpacing(2)

            head = QHBoxLayout()
            head.setSpacing(4)
            name_lbl = QLabel("", cframe)
            name_lbl.setProperty("role", "sectionTitle")
            tag_lbl = QLabel("", cframe)
            tag_lbl.setProperty("badge", "neutral")
            head.addWidget(name_lbl)
            head.addStretch(1)
            head.addWidget(tag_lbl)
            clayout.addLayout(head)

            smt_lbl = QLabel("", cframe)
            smt_lbl.setProperty("role", "monoSmall")
            mark_lbl = QLabel("", cframe)
            mark_lbl.setProperty("role", "monoSmall")
            clayout.addWidget(smt_lbl)
            clayout.addWidget(mark_lbl)

            matrix.addWidget(cframe, idx // 2, idx % 2)
            self._corner_views.append((name_lbl, tag_lbl, smt_lbl, mark_lbl))
        layout.addLayout(matrix)
        return card

    def _current_edge_side(self) -> str:
        return str(self.edge_side_combo.currentData() or "left_right")

    def _build_request(self) -> AddMarkSmtRequest:
        return AddMarkSmtRequest(
            job=self._context.job,
            step=self._context.step,
            edge_side=self._current_edge_side(),
            edge_x_mm=float(self.edge_x_spin.value()),
            edge_y_mm=float(self.edge_y_spin.value()),
            mark_spacing_mm=_DEFAULT_SPACING,
            asymmetric_offset_mm=_DEFAULT_ASYM,
            include_labels=self.labels_toggle.is_checked(),
        )

    def _reset_defaults(self) -> None:
        self.edge_side_combo.setCurrentIndex(0)
        self.edge_x_spin.setValue(_DEFAULT_EDGE_X)
        self.edge_y_spin.setValue(_DEFAULT_EDGE_Y)
        self.labels_toggle.set_checked(True)
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        self.status_banner.set_banner("info", "")
        ctx = self._context
        edge_side = self._current_edge_side()
        edge_x = float(self.edge_x_spin.value())
        edge_y = float(self.edge_y_spin.value())
        corners, err = compute_mark_smt_corners(
            ctx.profile_xmin,
            ctx.profile_ymin,
            ctx.profile_xmax,
            ctx.profile_ymax,
            edge_side=edge_side,
            edge_x_mm=edge_x,
            edge_y_mm=edge_y,
            mark_spacing_mm=_DEFAULT_SPACING,
            asymmetric_offset_mm=_DEFAULT_ASYM,
        )
        self._current_corners = corners
        self._param_error = err

        self.blueprint_canvas.set_state(
            xmin=ctx.profile_xmin,
            ymin=ctx.profile_ymin,
            xmax=ctx.profile_xmax,
            ymax=ctx.profile_ymax,
            edge_side=edge_side,
            edge_x=edge_x,
            edge_y=edge_y,
            include_labels=self.labels_toggle.is_checked(),
            corners=corners,
            error=err,
        )

        if err:
            self.param_error_banner.set_banner("danger", err)
            self.preview_badge.setText("参数越界")
            repolish(self.preview_badge, badge="danger")
            for name_lbl, tag_lbl, smt_lbl, mark_lbl in self._corner_views:
                name_lbl.setText("—")
                tag_lbl.setText("未就绪")
                repolish(tag_lbl, badge="neutral")
                smt_lbl.setText("SMT : —")
                mark_lbl.setText("MARK: —")
        else:
            self.param_error_banner.set_banner("danger", "")
            self.preview_badge.setText("4 组已计算")
            repolish(self.preview_badge, badge="board")

            for (name_lbl, tag_lbl, smt_lbl, mark_lbl), corner in zip(self._corner_views, corners):
                name_lbl.setText(corner.label)
                if corner.is_asymmetric:
                    tag_lbl.setText(f"防呆 +{_fmt_mm(_DEFAULT_ASYM)}")
                    repolish(tag_lbl, badge="warn")
                else:
                    tag_lbl.setText("标准")
                    repolish(tag_lbl, badge="neutral")
                smt_lbl.setText(f"SMT  ({_fmt_mm(corner.smt_x)}, {_fmt_mm(corner.smt_y)})")
                mark_lbl.setText(f"MARK ({_fmt_mm(corner.mark_x)}, {_fmt_mm(corner.mark_y)})")

        self._update_action_state()

    def _can_submit(self) -> bool:
        if self._busy:
            return False
        if self._context.error_message or not self._context.ready:
            return False
        if not self._context.matched_layers:
            return False
        if self._param_error or not self._current_corners:
            return False
        if self._non_set_guard is not None and not self._non_set_guard.is_checked():
            return False
        return True

    def _update_action_state(self) -> None:
        can = self._can_submit()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can)
        if self._context.error_message:
            self.status_label.setText("前置检查未通过，无法执行")
        elif self._param_error:
            self.status_label.setText("参数越界，请调整后重试")
        elif self._non_set_guard is not None and not self._non_set_guard.is_checked():
            self.status_label.setText(f"当前为非连片 Step（{self._context.step}），勾选确认后可执行")
        else:
            self.status_label.setText(
                f"命中 {len(self._context.matched_layers)} 层，跳过 {len(self._context.missing_layers)} 层"
            )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for w in (
            self.edge_side_combo,
            self.edge_x_spin,
            self.edge_y_spin,
            self.btn_reset,
            self.btn_cancel,
        ):
            w.setEnabled(not busy)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        self.labels_toggle.set_enabled(not busy)
        if self._non_set_guard is not None:
            self._non_set_guard.set_enabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(self._can_submit())
            self.btn_ok.setText("写入中…" if busy else "添加 MARK 与 SMT 孔")
        self.status_label.setText(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_apply(self) -> None:
        if not self._can_submit():
            return
        self.status_banner.set_banner("info", "")
        req = self._build_request()
        self._set_busy(True, f"正在向 {len(self._context.matched_layers)} 层写入 MARK 点与 SMT 孔…")

        def _on_ok(result: AddMarkSmtResult) -> None:
            msg = (result.message or f"已向 {len(result.written_layers)} 个图层写入 MARK 点与 SMT 孔。").strip()
            if not result.ok:
                self._set_busy(False, result.message or "执行失败")
                self.show_error("执行失败", result.message or "添加 MARK 点与 SMT 孔失败。")
                return
            summary = msg.splitlines()[0]
            self._set_busy(False, summary)
            self.status_label.setToolTip(msg)
            self.status_banner.set_banner("success", msg)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "写入失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        self.status_banner.refresh()
        self._style_non_set_box()
        self._rebuild_target_chips()
        self.blueprint_canvas.update()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewAddMarkSmtService

        mode_arg = "set"
        for candidate in ("non-set", "missing"):
            if f"--{candidate}" in sys.argv:
                mode_arg = candidate
                break
        side_arg = "top_bottom" if "--top-bottom" in sys.argv else "left_right"
        AddMarkSmtWindow(_PreviewAddMarkSmtService(mode_arg), initial_edge_side=side_arg).show_modal()
