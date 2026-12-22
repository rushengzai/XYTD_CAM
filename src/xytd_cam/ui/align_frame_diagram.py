"""Align frame diagram."""

from __future__ import annotations

from typing import Optional
from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import QSizePolicy, QWidget
from xytd_cam.modules.align_frame import replace_spec_text
from .tokens import COLORS, FONTS, RADII


_DEFAULT_SPEC_TEMPLATE = "0*0*0PCS/PNL $$yyyy -$$mm -$$dd  FW"


def _fmt_mm(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _fmt_delta(delta: float) -> str:
    if abs(delta) < 0.01:
        return "0 mm（已对齐）"
    if delta > 0:
        return f"↑ +{_fmt_mm(delta)} mm"
    return f"↓ -{_fmt_mm(abs(delta))} mm"


def _fmt_delta_x(delta: float) -> str:
    if abs(delta) < 0.01:
        return "0 mm（已对齐）"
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
    """自绘高度视差标尺图：直观对比 PNL 外形框与当前模板框高度差、目标对齐线与位移方向。"""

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
        self.setFixedWidth(174)
        self.setMinimumHeight(118)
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

    def _draw_arrow(self, painter: QPainter, x: float, y_from: float, y_to: float, color: QColor) -> None:
        if abs(y_to - y_from) < 4.0:
            return
        going_up = y_to < y_from
        head_h = min(7.0, abs(y_to - y_from) * 0.45)
        head_w = 4.2
        shaft_end = y_to + head_h if going_up else y_to - head_h

        painter.setPen(QPen(color, 2.0, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(x, y_from), QPointF(x, shaft_end))

        tip = QPointF(x, y_to)
        left = QPointF(x - head_w, shaft_end)
        right = QPointF(x + head_w, shaft_end)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(QPolygonF([tip, left, right]))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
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

        # 极浅水平标尺参考线
        ruler_color = QColor(COLORS.status_danger_fg if invalid_data else COLORS.brand_fg)
        ruler_color.setAlpha(20)
        painter.setPen(QPen(ruler_color, 1.0))
        has_width_delta = (not invalid_data) and abs(self._delta_x) >= 0.01
        top_pad = 30.0 if has_width_delta else 16.0
        base_y = h - 24.0
        max_bar_h = max(44.0, base_y - top_pad)
        for step_idx in range(1, 4):
            gy = base_y - max_bar_h * (step_idx / 4.0)
            painter.drawLine(QPointF(6.0, gy), QPointF(w - 6.0, gy))

        if has_width_delta:
            w_accent = QColor(COLORS.brand_fg if self._delta_x > 0 else COLORS.accent_copper)
            w_bg = QColor(w_accent)
            w_bg.setAlpha(28)
            badge_r = QRectF(8.0, 6.0, w - 16.0, 18.0)
            painter.setPen(QPen(w_accent, 1.0))
            painter.setBrush(w_bg)
            painter.drawRoundedRect(badge_r, 6.0, 6.0)
            painter.setPen(w_accent)
            painter.setFont(QFont(FONTS.mono, 7, QFont.Bold))
            sign = "+" if self._delta_x > 0 else "-"
            w_label = (
                f"W {_fmt_mm(self._template_width)}→{_fmt_mm(self._profile_width)} "
                f"({sign}{_fmt_mm(abs(self._delta_x))})"
            )
            painter.drawText(badge_r, Qt.AlignCenter, w_label)

        # 公共底基准线
        painter.setPen(QPen(QColor(COLORS.border_strong), 1.0))
        painter.drawLine(QPointF(10.0, base_y), QPointF(w - 10.0, base_y))

        bar_w = 46.0
        left_x = w * 0.25 - bar_w / 2.0
        right_x = w * 0.75 - bar_w / 2.0
        mid_x = w * 0.5

        # 底部文字标注
        painter.setPen(QColor(COLORS.text_secondary))
        painter.setFont(QFont(FONTS.ui, 8))
        painter.drawText(QRectF(4.0, base_y + 3.0, w * 0.5 - 4.0, 18.0), Qt.AlignCenter, "PNL 外形")
        painter.drawText(QRectF(w * 0.5, base_y + 3.0, w * 0.5 - 4.0, 18.0), Qt.AlignCenter, "当前模板")

        # 情况 1：完全无有效 Profile
        if self._profile_height <= 0:
            painter.setPen(QColor(COLORS.status_danger_fg))
            painter.setFont(QFont(FONTS.ui, 9, QFont.Bold))
            painter.drawText(QRectF(8.0, 10.0, w - 16.0, base_y - 16.0), Qt.AlignCenter, "无有效 Profile")
            painter.end()
            return

        # 情况 2：异常或无法确定模板高度（柔和红态）
        if invalid_data:
            pnl_h = max_bar_h * 0.74
            pnl_rect = QRectF(left_x, base_y - pnl_h, bar_w, pnl_h)
            painter.setPen(QPen(QColor(COLORS.border_strong), 1.4))
            painter.setBrush(QColor(COLORS.bg_subtle))
            painter.drawRoundedRect(pnl_rect, 3.0, 3.0)
            self._draw_bar_value(painter, pnl_rect, _fmt_mm(self._profile_height), QColor(COLORS.text_primary))

            miss_h = max_bar_h * 0.58
            miss_rect = QRectF(right_x, base_y - miss_h, bar_w, miss_h)
            painter.setPen(QPen(QColor(COLORS.status_danger_fg), 1.4, Qt.DashLine))
            painter.setBrush(QColor(COLORS.status_danger_bg))
            painter.drawRoundedRect(miss_rect, 3.0, 3.0)
            painter.setPen(QColor(COLORS.status_danger_fg))
            painter.setFont(QFont(FONTS.ui, 8, QFont.Bold))
            miss_text = "未识别" if self._template_height <= 0 else "异常"
            painter.drawText(miss_rect, Qt.AlignCenter, miss_text)
            painter.end()
            return

        # 情况 3：宽高已对齐
        if self._already_aligned or (abs(self._delta_y) < 0.01 and not has_width_delta):
            eq_h = max_bar_h * 0.74
            eq_y = base_y - eq_h
            pnl_rect = QRectF(left_x, eq_y, bar_w, eq_h)
            tpl_rect = QRectF(right_x, eq_y, bar_w, eq_h)
            ok_fg = QColor(COLORS.brand_fg)
            ok_fill = QColor(COLORS.status_success_bg)

            painter.setPen(QPen(ok_fg, 1.5))
            painter.setBrush(ok_fill)
            painter.drawRoundedRect(pnl_rect, 3.0, 3.0)
            painter.drawRoundedRect(tpl_rect, 3.0, 3.0)
            self._draw_bar_value(painter, pnl_rect, _fmt_mm(self._profile_height), ok_fg)
            self._draw_bar_value(painter, tpl_rect, _fmt_mm(self._template_height), ok_fg)

            # 顶部绿色等高对齐线与中间等号标记
            painter.setPen(QPen(ok_fg, 1.6))
            painter.drawLine(QPointF(left_x - 6.0, eq_y), QPointF(right_x + bar_w + 6.0, eq_y))
            pill = QRectF(mid_x - 9.0, eq_y - 8.5, 18.0, 17.0)
            painter.setPen(QPen(ok_fg, 1.2))
            painter.setBrush(QColor(COLORS.bg_surface))
            painter.drawRoundedRect(pill, 8.5, 8.5)
            painter.setPen(ok_fg)
            painter.setFont(QFont(FONTS.mono, 9, QFont.Bold))
            painter.drawText(pill, Qt.AlignCenter, "=")
            painter.end()
            return

        # 情况 3b：高度已对齐，仅调整宽度
        if abs(self._delta_y) < 0.01 and has_width_delta:
            eq_h = max_bar_h * 0.78
            eq_y = base_y - eq_h
            w_accent = QColor(COLORS.brand_fg if self._delta_x > 0 else COLORS.accent_copper)
            w_fill = QColor(w_accent)
            w_fill.setAlpha(38)
            pnl_rect = QRectF(left_x, eq_y, bar_w, eq_h)
            tpl_w = bar_w - 10.0 if self._delta_x > 0 else bar_w
            tpl_rect = QRectF(right_x, eq_y, tpl_w, eq_h)

            painter.setPen(QPen(QColor(COLORS.brand_primary), 1.5))
            painter.setBrush(QColor(COLORS.bg_selected))
            painter.drawRoundedRect(pnl_rect, 3.0, 3.0)
            self._draw_bar_value(painter, pnl_rect, _fmt_mm(self._profile_width), QColor(COLORS.brand_fg))

            painter.setPen(QPen(QColor(COLORS.border_strong if self._delta_x > 0 else COLORS.accent_copper), 1.4))
            painter.setBrush(QColor(COLORS.bg_subtle))
            painter.drawRoundedRect(tpl_rect, 3.0, 3.0)
            if self._delta_x > 0:
                ext_rect = QRectF(right_x + tpl_w, eq_y, 10.0, eq_h)
                painter.setPen(QPen(w_accent, 1.2, Qt.DashLine))
                painter.setBrush(w_fill)
                painter.drawRoundedRect(ext_rect, 2.0, 2.0)
                self._draw_bar_value(painter, tpl_rect, _fmt_mm(self._template_width), QColor(COLORS.text_secondary))
            else:
                trim_rect = QRectF(right_x + bar_w - 10.0, eq_y + 0.8, 9.2, eq_h - 1.6)
                painter.setPen(Qt.NoPen)
                painter.setBrush(w_fill)
                painter.drawRect(trim_rect)
                keep_rect = QRectF(right_x, eq_y, bar_w - 10.0, eq_h)
                self._draw_bar_value(painter, keep_rect, _fmt_mm(self._template_width), QColor(COLORS.text_secondary))
            painter.setPen(w_accent)
            painter.setFont(QFont(FONTS.mono, 9, QFont.Bold))
            painter.drawText(
                QRectF(mid_x - 10.0, eq_y + eq_h * 0.5 - 9.0, 20.0, 18.0),
                Qt.AlignCenter,
                "→" if self._delta_x > 0 else "←",
            )
            painter.end()
            return

        # 情况 4：待对齐（向上拉伸或向下收缩）
        tall_h = max_bar_h * 0.86
        min_short_h = max_bar_h * 0.34
        max_short_h = tall_h - 16.0
        ratio = min(self._profile_height, self._template_height) / max(self._profile_height, self._template_height)
        short_h = max(min_short_h, min(max_short_h, tall_h * ratio))

        growing = self._delta_y > 0
        pnl_h = tall_h if growing else short_h
        tpl_h = short_h if growing else tall_h
        pnl_top = base_y - pnl_h
        tpl_top = base_y - tpl_h

        pnl_rect = QRectF(left_x, pnl_top, bar_w, pnl_h)
        tpl_rect = QRectF(right_x, tpl_top, bar_w, tpl_h)
        accent = QColor(COLORS.brand_fg if growing else COLORS.accent_copper)

        # 左侧 PNL 基准框
        painter.setPen(QPen(QColor(COLORS.brand_primary), 1.5))
        painter.setBrush(QColor(COLORS.bg_selected))
        painter.drawRoundedRect(pnl_rect, 3.0, 3.0)
        self._draw_bar_value(painter, pnl_rect, _fmt_mm(self._profile_height), QColor(COLORS.brand_fg))

        # 右侧当前模板框
        painter.setPen(QPen(QColor(COLORS.border_strong if growing else COLORS.accent_copper), 1.4))
        painter.setBrush(QColor(COLORS.bg_subtle))
        painter.drawRoundedRect(tpl_rect, 3.0, 3.0)

        # 拉伸增量区或收缩裁剪区高亮
        delta_fill = QColor(accent)
        delta_fill.setAlpha(38)
        if growing:
            grow_rect = QRectF(right_x, pnl_top, bar_w, tpl_top - pnl_top)
            painter.setPen(QPen(accent, 1.2, Qt.DashLine))
            painter.setBrush(delta_fill)
            painter.drawRoundedRect(grow_rect, 3.0, 3.0)
            self._draw_bar_value(painter, tpl_rect, _fmt_mm(self._template_height), QColor(COLORS.text_secondary))
        else:
            trim_rect = QRectF(right_x + 0.8, tpl_top + 0.8, bar_w - 1.6, max(2.0, pnl_top - tpl_top - 0.8))
            painter.setPen(Qt.NoPen)
            painter.setBrush(delta_fill)
            painter.drawRect(trim_rect)
            keep_rect = QRectF(right_x, pnl_top, bar_w, base_y - pnl_top)
            self._draw_bar_value(painter, keep_rect, _fmt_mm(self._template_height), QColor(COLORS.text_secondary))

        # 目标对齐顶边虚线（从 PNL 顶边水平贯穿到右侧模板框外缘）
        painter.setPen(QPen(accent, 1.3, Qt.DashLine))
        painter.drawLine(QPointF(left_x - 4.0, pnl_top), QPointF(right_x + bar_w + 6.0, pnl_top))

        # 当前模板顶边短参考虚线（引导至中央位移箭头起点）
        ref_color = QColor(COLORS.text_muted)
        ref_color.setAlpha(170)
        painter.setPen(QPen(ref_color, 1.0, Qt.DotLine))
        painter.drawLine(QPointF(mid_x - 3.0, tpl_top), QPointF(right_x, tpl_top))

        # 中央醒目位移方向箭头
        self._draw_arrow(painter, mid_x, tpl_top, pnl_top, accent)
        painter.end()

    @staticmethod
    def _draw_bar_value(painter: QPainter, rect: QRectF, value_text: str, color: QColor) -> None:
        painter.setPen(color)
        painter.setFont(QFont(FONTS.mono, 8, QFont.Bold))
        if rect.height() >= 34.0:
            top_r = QRectF(rect.x(), rect.center().y() - 12.0, rect.width(), 13.0)
            bot_r = QRectF(rect.x(), rect.center().y() + 1.0, rect.width(), 11.0)
            painter.drawText(top_r, Qt.AlignCenter, value_text)
            painter.setFont(QFont(FONTS.mono, 7))
            painter.drawText(bot_r, Qt.AlignCenter, "mm")
        else:
            painter.drawText(rect, Qt.AlignCenter, value_text)
