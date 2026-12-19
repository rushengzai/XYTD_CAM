"""模板框对齐与模板文字联动窗体（视差标尺图 + 高度对齐 + 父子折叠规格文字 + 顶边打散）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Optional

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.align_frame import replace_spec_text

from .base_dialog import BaseToolDialog, StatusBanner, ToggleOptionRow
from .contracts import (
    AlignFrameContext,
    AlignFrameLine,
    AlignFrameRequest,
    AlignFrameResult,
)
from .liquid_theme import get_theme_manager
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app

__all__ = [
    "AlignFrameContext",
    "AlignFrameLine",
    "AlignFrameRequest",
    "AlignFrameResult",
    "AlignFrameWindow",
    "format_spec_preview",
]

_DEFAULT_SPEC_TEMPLATE = "0*0*0PCS/PNL $$yyyy -$$mm -$$dd  FW"


def _fmt_mm(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _fmt_delta(delta: float) -> str:
    if abs(delta) < 0.01:
        return "0 mm（已对齐）"
    if delta > 0:
        return f"↑ +{_fmt_mm(delta)} mm"
    return f"↓ -{_fmt_mm(abs(delta))} mm"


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
    ) -> None:
        self._profile_height = float(profile_height)
        self._template_height = float(template_height)
        self._delta_y = float(delta_y)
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
        top_pad = 16.0
        base_y = h - 24.0
        max_bar_h = max(44.0, base_y - top_pad)
        for step_idx in range(1, 4):
            gy = base_y - max_bar_h * (step_idx / 4.0)
            painter.drawLine(QPointF(6.0, gy), QPointF(w - 6.0, gy))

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

        # 情况 3：高度已对齐
        if self._already_aligned or abs(self._delta_y) < 0.01:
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


class AlignFrameWindow(BaseToolDialog):
    """模板框高度对齐、底边规格文字自动填入与顶边文字打散联动确认弹窗。"""

    def __init__(
        self,
        service: Any,
        context: Optional[AlignFrameContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("模板框对齐", parent, version=module_version("align_frame"))
        self._service = service
        self._context = resolved_context
        self._reloading = False
        self._initialized = False
        self.step_combo = None
        self._notice_banner: Optional[StatusBanner] = None
        self._diagram: Optional[_AlignHeightDiagram] = None
        self._delta_value_lbl: Optional[QLabel] = None
        self._text_card: Optional[QFrame] = None
        self._spec_group_box: Optional[QFrame] = None
        self._spec_detail_box: Optional[QWidget] = None
        self._spec_divider: Optional[QFrame] = None
        self._has_spec_layers = bool(resolved_context.spec_text_layers)
        self._has_break_layers = bool(resolved_context.break_text_layers)
        self._base_ready = resolved_context.ready and (not resolved_context.error_message)

        self._build_layout()
        self._refresh_text_preview()
        self._update_action_state()
        self.bind_standard_shortcuts(
            on_confirm=self._on_confirm,
            on_cancel=self._on_cancel,
        )
        self.finalize_window(600, min_w=540, auto_height=True)
        self._initialized = True

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "模板框对齐",
            "高度 · 规格 · 打散",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self._body_host = QWidget(self)
        self._body_layout = QVBoxLayout(self._body_host)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(SPACING.md)
        root.addWidget(self._body_host)

        root.addLayout(
            self._build_footer(
                "确认执行",
                cancel_text="取消",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
                show_ok=True,
            )
        )
        self._rebuild_body()

    def _clear_body_widgets(self) -> None:
        theme_signal = get_theme_manager().theme_changed
        while self._body_layout.count():
            item = self._body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 销毁前安全断开动态子控件的主题订阅，避免排队析构期间触发回调
                for child in (widget, *widget.findChildren(StatusBanner), *widget.findChildren(ToggleOptionRow)):
                    slot = getattr(child, "refresh", None) if isinstance(child, StatusBanner) else getattr(child, "_on_theme_changed", None)
                    if slot is not None:
                        try:
                            theme_signal.disconnect(slot)
                        except (TypeError, RuntimeError):
                            pass
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_body(self) -> None:
        self._clear_body_widgets()
        for attr in ("spec_toggle", "pcs_spin", "spec_preview_lbl", "break_toggle"):
            if hasattr(self, attr):
                delattr(self, attr)
        self._notice_banner = None
        self._diagram = None
        self._delta_value_lbl = None
        self._text_card = None
        self._spec_group_box = None
        self._spec_detail_box = None
        self._spec_divider = None

        self._has_spec_layers = bool(self._context.spec_text_layers)
        self._has_break_layers = bool(self._context.break_text_layers)
        self._base_ready = self._context.ready and (not self._context.error_message)

        # 状态横幅置于顶栏正下方（_body_layout 第一项），避免“下方勾选”方位倒置
        banner = self._build_notice_banner()
        if banner is not None:
            self._notice_banner = banner
            self._body_layout.addWidget(banner)

        self._body_layout.addWidget(self._build_summary_card())
        if self._base_ready:
            self._text_card = self._build_text_card()
            self._body_layout.addWidget(self._text_card)

        if self.btn_ok is not None:
            self.btn_ok.setVisible(self._base_ready)
        self.btn_cancel.setText("关闭" if not self._base_ready else "取消")
        self._refresh_text_preview()
        self._apply_dynamic_styles()
        self._update_action_state()

    def _sync_window_height(self) -> None:
        if not self._initialized:
            return
        screen = QApplication.primaryScreen()
        max_h = max(320, int(screen.availableGeometry().height() * 0.88)) if screen is not None else 720
        cur_w = max(self.width(), self.minimumWidth())
        self.setMinimumHeight(0)
        for widget in (self._spec_group_box, self._text_card, self._body_host, self):
            if widget is not None and widget.layout() is not None:
                widget.layout().invalidate()
                widget.layout().activate()
        layout = self.layout()
        if layout is not None and layout.hasHeightForWidth():
            hint_h = layout.totalHeightForWidth(cur_w)
        else:
            hint_h = max(self.sizeHint().height(), self.minimumSizeHint().height())
        target_h = min(max(hint_h, self.minimumSizeHint().height()), max_h)
        self.setMinimumHeight(target_h)
        self.resize(cur_w, target_h)

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._reloading:
            return
        self._reloading = True
        self._set_busy(True, f"正在检测 {step or self._context.step}…")

        def _on_ok(new_ctx: AlignFrameContext) -> None:
            if not new_ctx.steps and self._context.steps:
                from dataclasses import replace
                new_ctx = replace(new_ctx, steps=self._context.steps)
            self._context = new_ctx
            if new_ctx.job:
                self.update_header_job(new_ctx.job)
            self._reloading = False
            self._set_busy(False)
            self._rebuild_body()
            self._sync_window_height()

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

    def _build_summary_card(self) -> QFrame:
        ctx = self._context
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("高度契合预览", card)
        title.setProperty("role", "sectionTitle")
        self.state_badge = QLabel(card)
        if ctx.error_message:
            self.state_badge.setText("无法执行")
            self.state_badge.setProperty("badge", "danger")
        elif ctx.already_aligned:
            self.state_badge.setText("高度已对齐")
            self.state_badge.setProperty("badge", "board")
        else:
            self.state_badge.setText("待对齐")
            self.state_badge.setProperty("badge", "signal")
        top.addWidget(title)
        if self._base_ready:
            if ctx.reference_layers:
                source = QLabel(f"五点定位 · {len(ctx.reference_layers)} 层", card)
                source.setToolTip("五点定位图层：" + "、".join(ctx.reference_layers))
            else:
                source = QLabel("框线定位", card)
                source.setToolTip("框线定位图层：" + "、".join(ctx.frame_layers or (ctx.frame_layer,)))
            source.setProperty("badge", "neutral")
            top.addWidget(source, 0, Qt.AlignVCenter)
        top.addStretch(1)
        layers_pill_text = f"全部 {ctx.all_layer_count} 层" if ctx.all_layer_count else "全部图层"
        layers_pill = QLabel(layers_pill_text, card)
        layers_pill.setProperty("badge", "neutral")
        layers_pill.setToolTip("当前 Step 全部图层参与移动，包括钻孔层和辅助层。识别到的中部孔组随顶边整体移动。")
        top.addWidget(layers_pill, 0, Qt.AlignVCenter)
        top.addWidget(self.state_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACING.md)

        # 左侧：自绘高度视差标尺图
        self._diagram = _AlignHeightDiagram(card)
        self._diagram.set_state(
            profile_height=ctx.profile_height,
            template_height=ctx.template_height,
            delta_y=ctx.delta_y,
            already_aligned=ctx.already_aligned,
            error=bool(ctx.error_message),
        )
        body.addWidget(self._diagram, 0)

        # 右侧：大号位移向量 + 顶 Y 变化对比 + 紧凑状态胶囊行
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(SPACING.sm)

        kpi_box = QFrame(card)
        kpi_box.setProperty("ruleBox", True)
        kpi_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        kpi_col = QVBoxLayout(kpi_box)
        kpi_col.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        kpi_col.setSpacing(4)

        kpi_title = QLabel("预计垂直位移", kpi_box)
        kpi_title.setProperty("role", "secondary")
        kpi_col.addWidget(kpi_title)

        has_heights = (not ctx.error_message) and ctx.template_height > 0 and ctx.profile_height > 0
        delta_text = _fmt_delta(ctx.delta_y) if has_heights else "—"
        self._delta_value_lbl = QLabel(delta_text, kpi_box)
        self._delta_value_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._delta_value_lbl.setToolTip(delta_text)
        kpi_col.addWidget(self._delta_value_lbl)

        if has_heights and ctx.already_aligned:
            top_y_text = f"顶 Y：{_fmt_mm(ctx.template_ymax)} mm（与 PNL 一致）"
        elif has_heights:
            top_y_text = f"顶 Y：{_fmt_mm(ctx.template_ymax)} → {_fmt_mm(ctx.profile_ymax)} mm"
        elif ctx.profile_height > 0:
            top_y_text = f"PNL 顶 Y：{_fmt_mm(ctx.profile_ymax)} mm · 模板未识别"
        else:
            top_y_text = "未检测到有效 Profile 外形"
        top_y_lbl = QLabel(top_y_text, kpi_box)
        top_y_lbl.setProperty("role", "monoSmall")
        top_y_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top_y_lbl.setToolTip(top_y_text)
        kpi_col.addWidget(top_y_lbl)
        kpi_col.addStretch(1)
        right.addWidget(kpi_box, 1)

        # 下方紧凑状态胶囊行（拼板外形、贯穿竖线数，完整 X 坐标收进 Tooltip）
        pills_row = QHBoxLayout()
        pills_row.setContentsMargins(0, 0, 0, 0)
        pills_row.setSpacing(6)

        pnl_pill_text = (
            f"{_fmt_mm(ctx.profile_width)}×{_fmt_mm(ctx.profile_height)} mm"
            if ctx.profile_height > 0
            else "无 Profile"
        )
        pnl_tip = (
            f"当前拼板外形：{_fmt_mm(ctx.profile_width)} × {_fmt_mm(ctx.profile_height)} mm（顶 Y = {_fmt_mm(ctx.profile_ymax)} mm）"
            if ctx.profile_height > 0
            else "未检测到有效 Profile 外形"
        )
        pnl_pill = QLabel(pnl_pill_text, card)
        pnl_pill.setProperty("badge", "monoNeutral" if ctx.profile_height > 0 else "danger")
        pnl_pill.setToolTip(pnl_tip)

        lines_count = len(ctx.vertical_lines)
        if lines_count:
            lines_pill_text = f"{lines_count} 条竖框线"
            frame_layers = "、".join(ctx.frame_layers or (ctx.frame_layer,))
            xs = ", ".join(_fmt_mm(x) for x in sorted({item.x for item in ctx.vertical_lines}))
            lines_tip = f"框线图层：{frame_layers}\n贯穿竖框线 X = {xs} mm"
            if self._want_align():
                lines_tip += f"\n将 {lines_count} 条竖框线调整至 PNL 顶边。"
        elif self._base_ready:
            lines_pill_text = "无竖框线"
            lines_tip = "调整高度时移动顶部图元和已识别的中部孔组，不新增框线。"
        else:
            lines_pill_text = "框线待确认"
            lines_tip = ctx.error_message
        lines_pill = QLabel(lines_pill_text, card)
        lines_pill.setProperty("badge", "neutral")
        lines_pill.setToolTip(lines_tip)

        pills_row.addWidget(pnl_pill)
        pills_row.addWidget(lines_pill)
        pills_row.addStretch(1)
        right.addLayout(pills_row)

        body.addLayout(right, 1)
        layout.addLayout(body)
        return card

    def _build_text_card(self) -> QFrame:
        ctx = self._context
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        title = QLabel("模板文字更新与打散", card)
        title.setProperty("role", "sectionTitle")
        layout.addWidget(title)

        # 父子层级折叠联动容器（内圆角 10px：包含 spec_toggle 与其从属 pcs_box）
        self._spec_group_box = QFrame(card)
        self._spec_group_box.setObjectName("specGroupBox")
        self._spec_group_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        group_col = QVBoxLayout(self._spec_group_box)
        group_col.setContentsMargins(SPACING.xs, SPACING.xs, SPACING.xs, SPACING.xs)
        group_col.setSpacing(0)

        spec_layers_full = ", ".join(ctx.spec_text_layers)
        if self._has_spec_layers:
            if len(ctx.spec_text_layers) > 5:
                spec_sub = f"命中 {len(ctx.spec_text_layers)} 层（{', '.join(ctx.spec_text_layers[:5])} 等）"
            else:
                spec_sub = f"命中 {len(ctx.spec_text_layers)} 层（{spec_layers_full}）"
        else:
            spec_sub = "未检测到 PCS/PNL 规格文字"
        self.spec_toggle = ToggleOptionRow(
            "自动填入板宽 / 板高 / PCS",
            spec_sub,
            checked=self._has_spec_layers,
            tooltip=f"命中图层：{spec_layers_full}" if self._has_spec_layers else spec_sub,
            on_change=lambda _c: self._on_option_changed(),
            parent=self._spec_group_box,
        )
        self.spec_toggle.set_enabled(self._has_spec_layers)
        group_col.addWidget(self.spec_toggle)

        self._spec_detail_box = QWidget(self._spec_group_box)
        self._spec_detail_box.setStyleSheet("background: transparent;")
        pcs_col = QVBoxLayout(self._spec_detail_box)
        pcs_col.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        pcs_col.setSpacing(SPACING.sm)

        self._spec_divider = QFrame(self._spec_detail_box)
        self._spec_divider.setFixedHeight(1)
        pcs_col.addWidget(self._spec_divider)

        pcs_row = QHBoxLayout()
        pcs_row.setContentsMargins(0, 0, 0, 0)
        pcs_row.setSpacing(SPACING.sm)
        pcs_lbl = QLabel("PCS / PNL 数量", self._spec_detail_box)
        pcs_lbl.setProperty("role", "secondary")

        self.pcs_spin = QSpinBox(self._spec_detail_box)
        self.pcs_spin.setRange(0, 99999)
        self.pcs_spin.setValue(max(0, int(ctx.detected_pcs)))
        self.pcs_spin.setMinimumWidth(104)
        self.pcs_spin.valueChanged.connect(lambda _v: self._refresh_text_preview())

        source_badge = QLabel(
            "SR 自动统计（可改）" if ctx.detected_pcs > 0 else "未检出 SR，请手动填写",
            self._spec_detail_box,
        )
        source_badge.setProperty("badge", "board" if ctx.detected_pcs > 0 else "mask")

        pcs_row.addWidget(pcs_lbl)
        pcs_row.addWidget(self.pcs_spin)
        pcs_row.addStretch(1)
        pcs_row.addWidget(source_badge)
        pcs_col.addLayout(pcs_row)

        self.spec_preview_lbl = QLabel("", self._spec_detail_box)
        self.spec_preview_lbl.setWordWrap(True)
        pcs_col.addWidget(self.spec_preview_lbl)

        group_col.addWidget(self._spec_detail_box)
        layout.addWidget(self._spec_group_box)

        break_layers_full = ", ".join(ctx.break_text_layers)
        if self._has_break_layers:
            if len(ctx.break_text_layers) > 5:
                break_sub = f"命中 {len(ctx.break_text_layers)} 层（{', '.join(ctx.break_text_layers[:5])} 等）"
            else:
                break_sub = f"命中 {len(ctx.break_text_layers)} 层（{break_layers_full}）"
        else:
            break_sub = "顶边 -FK 文字已打散或不存在"
        self.break_toggle = ToggleOptionRow(
            "自动打散顶边文字并转焊盘",
            break_sub,
            checked=self._has_break_layers,
            tooltip=f"命中图层：{break_layers_full}" if self._has_break_layers else break_sub,
            on_change=lambda _c: self._on_option_changed(),
            parent=card,
        )
        self.break_toggle.set_enabled(self._has_break_layers)
        layout.addWidget(self.break_toggle)

        return card

    def _build_notice_banner(self) -> Optional[StatusBanner]:
        ctx = self._context
        if ctx.error_message:
            return StatusBanner(self, ctx.error_message, level="danger")
        if ctx.warning_message:
            return StatusBanner(self, ctx.warning_message, level="warn")
        if ctx.already_aligned and not self._has_spec_layers and not self._has_break_layers:
            return StatusBanner(
                self,
                "模板框高度已对齐，且未检测到待处理的模板文字，无需操作。",
                level="success",
            )
        if ctx.already_aligned:
            return StatusBanner(
                self,
                "模板框高度已与当前 PNL 一致（跳过高度移动），仍可直接执行下方勾选的文字更新与打散。",
                level="success",
            )
        return None

    def _apply_dynamic_styles(self) -> None:
        if self._delta_value_lbl is not None:
            has_error = bool(self._context.error_message) or self._context.profile_height <= 0 or self._context.template_height <= 0
            delta_color = COLORS.status_danger_fg if has_error else COLORS.brand_fg
            self._delta_value_lbl.setStyleSheet(
                f"color: {delta_color}; font-family: '{FONTS.mono}', '{FONTS.ui}';"
                "font-size: 20px; font-weight: 700; background: transparent;"
            )

        active = self._want_spec()
        if self._spec_group_box is not None:
            border_c = COLORS.border_brand if active else COLORS.border
            self._spec_group_box.setStyleSheet(
                f"QFrame#specGroupBox {{ background-color: {COLORS.bg_canvas};"
                f"border: 1px solid {border_c}; border-radius: {RADII.control}px; }}"
            )

        if self._spec_divider is not None:
            self._spec_divider.setStyleSheet(f"background-color: {COLORS.border}; border: none;")

        if hasattr(self, "spec_preview_lbl"):
            fg_c = COLORS.brand_fg if active else COLORS.text_muted
            bd_c = COLORS.border_brand if active else COLORS.border
            self.spec_preview_lbl.setStyleSheet(
                f"font-family: '{FONTS.mono}', monospace; font-size: {FONTS.small_size}px;"
                f"font-weight: 600; color: {fg_c}; background-color: {COLORS.bg_surface};"
                f"border: 1px dashed {bd_c}; border-radius: {RADII.badge}px; padding: 6px 10px;"
            )

        if self._diagram is not None:
            self._diagram.update()

    def on_theme_changed(self, _theme: str = "") -> None:
        self._apply_dynamic_styles()
        if self._notice_banner is not None:
            self._notice_banner.refresh()

    def _want_spec(self) -> bool:
        return hasattr(self, "spec_toggle") and self._has_spec_layers and self.spec_toggle.is_checked()

    def _want_break(self) -> bool:
        return hasattr(self, "break_toggle") and self._has_break_layers and self.break_toggle.is_checked()

    def _want_align(self) -> bool:
        return self._base_ready and (not self._context.already_aligned)

    def _can_run(self) -> bool:
        if not self._base_ready or self._busy:
            return False
        return self._want_align() or self._want_spec() or self._want_break()

    def _ok_button_label(self) -> str:
        align = self._want_align()
        spec = self._want_spec()
        brk = self._want_break()
        if align and (spec or brk):
            return "确认对齐并处理文字"
        if align:
            return "确认对齐模板框"
        if spec and brk:
            return "更新文字并打散"
        if spec:
            return "更新规格文字"
        if brk:
            return "打散顶边文字"
        return "无需执行"

    def _on_option_changed(self) -> None:
        self._refresh_text_preview()
        self._update_action_state()

    def _refresh_text_preview(self) -> None:
        if not hasattr(self, "pcs_spin"):
            return
        active = self._want_spec()
        self.pcs_spin.setEnabled(active and not self._busy)
        if active:
            text = format_spec_preview(
                self._context.profile_width,
                self._context.profile_height,
                int(self.pcs_spin.value()),
                self._context.current_spec_sample,
            )
            self.spec_preview_lbl.setText(f"将写入：{text}")
        else:
            self.spec_preview_lbl.setText("已关闭规格文字更新" if self._has_spec_layers else "当前板层无 PCS/PNL 文字")

        if self._spec_detail_box is not None:
            prev_visible = self._spec_detail_box.isVisible()
            self._spec_detail_box.setVisible(active)
            self._apply_dynamic_styles()
            if self._initialized and prev_visible != active:
                self._sync_window_height()
        else:
            self._apply_dynamic_styles()

    def _update_action_state(self) -> None:
        can = self._can_run()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can)
            self.btn_ok.setText(self._ok_button_label())
        if self._context.error_message:
            self.status_label.setText("检查未通过，无法执行")
        elif not can:
            self.status_label.setText("当前无需执行任何操作")
        else:
            self.status_label.setText("")

    def _build_request(self) -> AlignFrameRequest:
        pcs = int(self.pcs_spin.value()) if hasattr(self, "pcs_spin") else self._context.detected_pcs
        return AlignFrameRequest(
            job=self._context.job,
            step=self._context.step,
            frame_layer=self._context.frame_layer,
            update_spec_text=self._want_spec(),
            pcs_count=pcs,
            break_top_text=self._want_break(),
        )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        if hasattr(self, "spec_toggle"):
            self.spec_toggle.set_enabled((not busy) and self._has_spec_layers)
        if hasattr(self, "break_toggle"):
            self.break_toggle.set_enabled((not busy) and self._has_break_layers)
        if hasattr(self, "pcs_spin"):
            self.pcs_spin.setEnabled((not busy) and self._want_spec())
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(self._can_run())
            self.btn_ok.setText("执行中…" if busy else self._ok_button_label())
        self.btn_cancel.setEnabled(not busy)
        self.status_label.setText(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_confirm(self) -> None:
        if not self._can_run():
            return
        req = self._build_request()
        self._set_busy(True, "正在执行模板框对齐与文字处理…")

        def _on_ok(result: AlignFrameResult) -> None:
            self._set_busy(False, result.message or "完成")
            if not result.ok:
                self.show_error("执行失败", result.message or "模板框对齐失败。")
                return
            self.accept()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewAlignFrameService

        mode_arg = "grow"
        for candidate in ("shrink", "aligned", "missing"):
            if f"--{candidate}" in sys.argv:
                mode_arg = candidate
                break
        AlignFrameWindow(_PreviewAlignFrameService(mode_arg)).show_modal()
