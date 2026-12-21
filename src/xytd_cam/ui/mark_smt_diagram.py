"""Mark smt diagram."""

from __future__ import annotations

from typing import Optional, Tuple
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget
from xytd_cam.modules.add_mark_smt import calculate_corners
from .contracts import MarkSmtCorner
from .tokens import COLORS, FONTS, RADII


_DEFAULT_EDGE_X = 2.5
_DEFAULT_EDGE_Y = 2.5
_DEFAULT_SPACING = 5.0
_DEFAULT_ASYM = 5.0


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
