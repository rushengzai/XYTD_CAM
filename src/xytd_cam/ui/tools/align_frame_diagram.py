"""Align frame diagram."""

from __future__ import annotations

from typing import Optional
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import QSizePolicy, QWidget
from xytd_cam.modules.align_frame_geometry import replace_spec_text
from ..theme.tokens import COLORS, FONTS, RADII


_DEFAULT_SPEC_TEMPLATE = "0*0*0PCS/PNL $$yyyy -$$mm -$$dd  FW"


def _fmt_mm(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _fmt_delta(delta: float) -> str:
    if abs(delta) < 0.01:
        return "0 mm · 已对齐"
    if delta > 0:
        return f"↑ +{_fmt_mm(delta)} mm"
    return f"↓ -{_fmt_mm(abs(delta))} mm"


def _fmt_delta_x(delta: float) -> str:
    if abs(delta) < 0.01:
        return "0 mm · 已对齐"
    if delta > 0:
        return f"→ +{_fmt_mm(delta)} mm"
    return f"← -{_fmt_mm(abs(delta))} mm"


def format_spec_preview(width: float, height: float, pcs: int, sample: str = "") -> str:
    """复用后端 replace_spec_text 单一真源预览即将填入模板底边的板规格字符串。"""
    target_pcs = max(0, int(pcs))
    if sample:
        replaced = replace_spec_text(sample, width, height, target_pcs)
        if replaced != sample:
            return replaced
    return replace_spec_text(_DEFAULT_SPEC_TEMPLATE, width, height, target_pcs)


class _AlignHeightDiagram(QWidget):
    """二维左下锚点叠加蓝图：以左下角为共同基准对比 PNL 外形与当前模板的 X 宽 / Y 高变化。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._profile_height = 0.0
        self._template_height = 0.0
        self._delta_y = 0.0
        self._profile_width = 0.0
        self._template_width = 0.0
        self._delta_x = 0.0
        self._already_aligned = False
        self._error = False
        self.setFixedWidth(188)
        self.setMinimumHeight(148)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)

    def set_state(
        self,
        *,
        profile_height: float,
        template_height: float,
        delta_y: float,
        already_aligned: bool,
        error: bool,
        profile_width: float = 0.0,
        template_width: float = 0.0,
        delta_x: float = 0.0,
    ) -> None:
        self._profile_height = float(profile_height)
        self._template_height = float(template_height)
        self._delta_y = float(delta_y)
        self._profile_width = float(profile_width)
        self._template_width = float(template_width)
        self._delta_x = float(delta_x)
        self._already_aligned = bool(already_aligned)
        self._error = bool(error)
        self.update()

    @staticmethod
    def _draw_arrow_v(painter: QPainter, x: float, y_from: float, y_to: float, color: QColor) -> None:
        dist = abs(y_to - y_from)
        if dist < 5.0:
            return
        going_up = y_to < y_from
        head_h = min(6.5, dist * 0.45)
        head_w = 3.8
        shaft_end = y_to + head_h if going_up else y_to - head_h

        painter.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(x, y_from), QPointF(x, shaft_end))

        tip = QPointF(x, y_to)
        left = QPointF(x - head_w, shaft_end)
        right = QPointF(x + head_w, shaft_end)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([tip, left, right]))

    @staticmethod
    def _draw_arrow_h(painter: QPainter, x_from: float, x_to: float, y: float, color: QColor) -> None:
        dist = abs(x_to - x_from)
        if dist < 5.0:
            return
        going_right = x_to > x_from
        head_w = min(6.5, dist * 0.45)
        head_h = 3.8
        shaft_end = x_to - head_w if going_right else x_to + head_w

        painter.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(x_from, y), QPointF(shaft_end, y))

        tip = QPointF(x_to, y)
        top = QPointF(shaft_end, y - head_h)
        bot = QPointF(shaft_end, y + head_h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([tip, top, bot]))

    @staticmethod
    def _axis_spans(env_px: float, pnl_mm: float, tpl_mm: float, delta_mm: float, min_band: float) -> tuple:
        if abs(delta_mm) < 0.01 or pnl_mm <= 0 or tpl_mm <= 0:
            return env_px, env_px
        ratio = min(pnl_mm, tpl_mm) / max(pnl_mm, tpl_mm)
        small = max(env_px * 0.42, min(env_px - min_band, env_px * ratio))
        if delta_mm > 0:
            return env_px, small
        return small, env_px

    @staticmethod
    def _draw_legend(painter: QPainter, w: float) -> None:
        y_mid = 12.0
        font = QFont(FONTS.ui, 7)
        painter.setFont(font)

        # 左：PNL 外形（松绿）
        x1 = 12.0
        painter.setPen(QPen(QColor(COLORS.brand_primary), 1.3))
        painter.setBrush(QColor(COLORS.bg_selected))
        painter.drawRoundedRect(QRectF(x1, y_mid - 4.0, 8.0, 8.0), 2.0, 2.0)
        painter.setPen(QColor(COLORS.text_secondary))
        painter.drawText(QRectF(x1 + 11.0, 4.0, 56.0, 16.0), Qt.AlignVCenter | Qt.AlignLeft, "PNL 目标")

        # 右：当前模板（中性/铜棕轮廓）
        x2 = w * 0.5 + 4.0
        painter.setPen(QPen(QColor(COLORS.border_strong), 1.3, Qt.DashLine))
        painter.setBrush(QColor(COLORS.bg_subtle))
        painter.drawRoundedRect(QRectF(x2, y_mid - 4.0, 8.0, 8.0), 2.0, 2.0)
        painter.setPen(QColor(COLORS.text_secondary))
        painter.drawText(QRectF(x2 + 11.0, 4.0, 62.0, 16.0), Qt.AlignVCenter | Qt.AlignLeft, "当前模板")

    @staticmethod
    def _draw_anchor_corner(painter: QPainter, ox: float, oy: float, color: QColor) -> None:
        arm = 8.0
        painter.setPen(QPen(color, 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawLine(QPointF(ox, oy - arm), QPointF(ox, oy))
        painter.drawLine(QPointF(ox, oy), QPointF(ox + arm, oy))
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(ox, oy), 2.3, 2.3)

    @staticmethod
    def _draw_axis_labels(
        painter: QPainter,
        *,
        ox: float,
        oy: float,
        env_w: float,
        env_h: float,
        h: float,
        x_text: str,
        x_color: QColor,
        y_text: str,
        y_color: QColor,
    ) -> None:
        font = QFont(FONTS.mono, 7, QFont.Bold)
        painter.setFont(font)

        # 底边下方：水平 X 尺寸（严格以框体水平中心对称）
        x_center = ox + env_w * 0.5
        painter.setPen(x_color)
        painter.drawText(
            QRectF(x_center - 70.0, oy + 3.0, 140.0, max(14.0, h - oy - 4.0)),
            Qt.AlignHCenter | Qt.AlignVCenter,
            x_text,
        )

        # 左边外侧竖向标注：垂直 Y 尺寸
        painter.save()
        cy = oy - env_h * 0.5
        cx = max(9.5, ox * 0.48)
        painter.translate(cx, cy)
        painter.rotate(-90.0)
        painter.setPen(y_color)
        painter.drawText(QRectF(-env_h * 0.6, -8.0, env_h * 1.2, 16.0), Qt.AlignCenter, y_text)
        painter.restore()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        invalid_data = self._draw_background(painter, w, h)

        # 情况 1：无有效 Profile
        if self._profile_height <= 0:
            painter.setPen(QColor(COLORS.status_danger_fg))
            painter.setFont(QFont(FONTS.ui, 9, QFont.Bold))
            painter.drawText(QRectF(8.0, 8.0, w - 16.0, h - 16.0), Qt.AlignCenter, "无有效 Profile")
            painter.end()
            return

        # 情况 2：异常或未识别模板
        if invalid_data:
            self._draw_legend(painter, w)
            box = QRectF(28.0, 30.0, w - 44.0, h - 56.0)
            painter.setPen(QPen(QColor(COLORS.status_danger_fg), 1.4, Qt.DashLine))
            painter.setBrush(QColor(COLORS.status_danger_bg))
            painter.drawRoundedRect(box, 4.0, 4.0)
            painter.setPen(QColor(COLORS.status_danger_fg))
            painter.setFont(QFont(FONTS.ui, 8, QFont.Bold))
            miss_text = "模板未识别" if self._template_height <= 0 else "模板检测异常"
            painter.drawText(box, Qt.AlignCenter, miss_text)
            if self._profile_width > 0:
                painter.setPen(QColor(COLORS.text_secondary))
                painter.setFont(QFont(FONTS.mono, 7))
                painter.drawText(
                    QRectF(8.0, h - 21.0, w - 16.0, 16.0),
                    Qt.AlignCenter,
                    f"PNL {_fmt_mm(self._profile_width)}×{_fmt_mm(self._profile_height)}",
                )
            painter.end()
            return

        self._draw_legend(painter, w)
        self._draw_overlay(painter, w, h)
        painter.end()

    def _draw_background(self, painter: QPainter, w: float, h: float) -> bool:
        outer = QRectF(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0))

        invalid_data = self._error or self._profile_height <= 0 or self._template_height <= 0
        border_color = COLORS.status_danger_border if invalid_data else COLORS.border
        bg_color = COLORS.status_danger_bg if (invalid_data and self._profile_height <= 0) else COLORS.bg_canvas

        painter.setPen(QPen(QColor(border_color), 1.0))
        painter.setBrush(QColor(bg_color))
        painter.drawRoundedRect(outer, float(RADII.control), float(RADII.control))

        clip = QPainterPath()
        clip.addRoundedRect(
            outer.adjusted(1.0, 1.0, -1.0, -1.0),
            float(RADII.control - 1),
            float(RADII.control - 1),
        )
        painter.setClipPath(clip)

        # 轻工程网格背景
        grid_color = QColor(COLORS.status_danger_fg if invalid_data else COLORS.brand_fg)
        grid_color.setAlpha(15)
        painter.setPen(QPen(grid_color, 1.0))
        for idx in range(1, 4):
            gy = 22.0 + (h - 44.0) * (idx / 4.0)
            painter.drawLine(QPointF(8.0, gy), QPointF(w - 8.0, gy))
        for idx in range(1, 4):
            gx = 20.0 + (w - 30.0) * (idx / 4.0)
            painter.drawLine(QPointF(gx, 22.0), QPointF(gx, h - 20.0))
        return invalid_data

    def _overlay_bounds(
        self, w: float, h: float, prof_w_mm: float, tpl_w_mm: float,
    ) -> tuple[float, float, float, float]:
        avail_left = 26.0
        avail_right = w - 14.0
        avail_top = 26.0
        avail_bottom = h - 24.0
        avail_w = max(60.0, avail_right - avail_left)
        avail_h = max(56.0, avail_bottom - avail_top)

        max_w_mm = max(prof_w_mm, tpl_w_mm, 1.0)
        max_h_mm = max(self._profile_height, self._template_height, 1.0)
        # 温和压缩真实长宽比，避免细长拼板在预览框内过窄
        soft_aspect = max(0.80, min(1.45, (max_w_mm / max_h_mm) ** 0.42))
        if avail_w / avail_h > soft_aspect:
            env_h = avail_h * 0.90
            env_w = min(avail_w * 0.92, env_h * soft_aspect)
        else:
            env_w = avail_w * 0.92
            env_h = min(avail_h * 0.90, env_w / soft_aspect)
        env_w = max(84.0, env_w)
        env_h = max(64.0, env_h)

        ox = avail_left + (avail_w - env_w) * 0.5
        oy = avail_bottom - (avail_h - env_h) * 0.5
        return ox, oy, env_w, env_h

    def _draw_overlay(self, painter: QPainter, w: float, h: float) -> None:
        # 有效数据：二维左下锚点叠加框
        prof_w_mm = self._profile_width if self._profile_width > 0 else self._profile_height
        tpl_w_mm = self._template_width if self._template_width > 0 else prof_w_mm
        need_x = abs(self._delta_x) >= 0.01
        need_y = abs(self._delta_y) >= 0.01

        ox, oy, env_w, env_h = self._overlay_bounds(w, h, prof_w_mm, tpl_w_mm)
        pnl_w, tpl_w = self._axis_spans(env_w, prof_w_mm, tpl_w_mm, self._delta_x, min_band=25.0)
        pnl_h, tpl_h = self._axis_spans(env_h, self._profile_height, self._template_height, self._delta_y, min_band=22.0)

        pnl_rect = QRectF(ox, oy - pnl_h, pnl_w, pnl_h)
        tpl_rect = QRectF(ox, oy - tpl_h, tpl_w, tpl_h)
        common_rect = QRectF(ox, oy - min(pnl_h, tpl_h), min(pnl_w, tpl_w), min(pnl_h, tpl_h))

        x_accent = QColor(COLORS.brand_fg if self._delta_x >= 0 else COLORS.accent_copper)
        y_accent = QColor(COLORS.brand_fg if self._delta_y >= 0 else COLORS.accent_copper)

        # 1) 公共重叠稳定区底色
        all_aligned = self._already_aligned or (not need_x and not need_y)
        base_fill = QColor(COLORS.status_success_bg if all_aligned else COLORS.bg_selected)
        painter.setPen(Qt.NoPen)
        painter.setBrush(base_fill)
        painter.drawRoundedRect(common_rect, 2.0, 2.0)

        # 2) X 轴变化带（右侧拉宽增量或缩窄裁剪）
        if need_x:
            x_fill = QColor(x_accent)
            x_fill.setAlpha(42)
            band_x = min(pnl_w, tpl_w)
            band_w = abs(pnl_w - tpl_w)
            band_h = pnl_h if self._delta_x > 0 else tpl_h
            x_band = QRectF(ox + band_x, oy - band_h, band_w, band_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(x_fill)
            painter.drawRect(x_band)

        # 3) Y 轴变化带（顶部拉高增量或缩矮裁剪）
        if need_y:
            y_fill = QColor(y_accent)
            y_fill.setAlpha(42)
            band_top = oy - max(pnl_h, tpl_h)
            band_h = abs(pnl_h - tpl_h)
            # 若两轴同向扩张，横向带宽止于公共宽，避免右上角双层叠加发暗
            if need_x and (self._delta_x > 0) == (self._delta_y > 0):
                band_w = min(pnl_w, tpl_w)
            else:
                band_w = pnl_w if self._delta_y > 0 else tpl_w
            y_band = QRectF(ox, band_top, band_w, band_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(y_fill)
            painter.drawRect(y_band)

        # 4) 当前模板外框（虚线轮廓）与 PNL 目标外框（松绿实线轮廓）
        if all_aligned:
            ok_fg = QColor(COLORS.brand_fg)
            painter.setPen(QPen(ok_fg, 1.6))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(pnl_rect, 2.5, 2.5)
            pill = QRectF(pnl_rect.center().x() - 10.0, pnl_rect.center().y() - 9.0, 20.0, 18.0)
            painter.setPen(QPen(ok_fg, 1.2))
            painter.setBrush(QColor(COLORS.bg_surface))
            painter.drawRoundedRect(pill, 9.0, 9.0)
            painter.setPen(ok_fg)
            painter.setFont(QFont(FONTS.mono, 9, QFont.Bold))
            painter.drawText(pill, Qt.AlignCenter, "=")
        else:
            tpl_border = QColor(COLORS.accent_copper if (self._delta_x < 0 or self._delta_y < 0) else COLORS.border_strong)
            painter.setPen(QPen(tpl_border, 1.3, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(tpl_rect, 2.0, 2.0)

            painter.setPen(QPen(QColor(COLORS.brand_primary), 1.6))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(pnl_rect, 2.0, 2.0)

            # X 轴方向箭头（置于右侧变化带中部）
            if need_x:
                arrow_y = oy - min(pnl_h, tpl_h) * 0.5
                if self._delta_x > 0:
                    self._draw_arrow_h(painter, ox + tpl_w + 3.0, ox + pnl_w - 3.0, arrow_y, x_accent)
                else:
                    self._draw_arrow_h(painter, ox + tpl_w - 3.0, ox + pnl_w + 3.0, arrow_y, x_accent)

            # Y 轴方向箭头（置于顶部变化带中部）
            if need_y:
                arrow_x = ox + min(pnl_w, tpl_w) * 0.5
                if self._delta_y > 0:
                    self._draw_arrow_v(painter, arrow_x, oy - tpl_h - 3.0, oy - pnl_h + 3.0, y_accent)
                else:
                    self._draw_arrow_v(painter, arrow_x, oy - tpl_h + 3.0, oy - pnl_h - 3.0, y_accent)

        # 5) 左下角固定锚点标记（直觉体现左边与底边固定不动）
        self._draw_anchor_corner(painter, ox, oy, QColor(COLORS.brand_fg))

        # 6) 底边 X 尺寸 & 左边 Y 尺寸标注
        x_text = (
            f"X {_fmt_mm(tpl_w_mm)}→{_fmt_mm(prof_w_mm)}"
            if need_x
            else f"X {_fmt_mm(prof_w_mm)} ="
        )
        y_text = (
            f"Y {_fmt_mm(self._template_height)}→{_fmt_mm(self._profile_height)}"
            if need_y
            else f"Y {_fmt_mm(self._profile_height)} ="
        )
        self._draw_axis_labels(
            painter,
            ox=ox,
            oy=oy,
            env_w=env_w,
            env_h=env_h,
            h=h,
            x_text=x_text,
            x_color=x_accent if need_x else QColor(COLORS.brand_fg if all_aligned else COLORS.text_secondary),
            y_text=y_text,
            y_color=y_accent if need_y else QColor(COLORS.brand_fg if all_aligned else COLORS.text_secondary),
        )
