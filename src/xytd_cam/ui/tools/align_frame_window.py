"""对齐模板框与模板文字联动窗体（视差标尺图 + 高度对齐 + 父子折叠规格文字 + 顶边打散）。"""

from __future__ import annotations

from typing import Any, Optional

from PyQt5.QtCore import Qt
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

from xytd_cam.contracts import (
    AlignFrameContext,
    AlignFrameLine,
    AlignFrameRequest,
    AlignFrameResult,
)

from .align_frame_diagram import _AlignHeightDiagram, _fmt_delta, _fmt_delta_x, _fmt_mm, format_spec_preview
from ..widgets.base_dialog import BaseToolDialog, StatusBanner, ToggleOptionRow, repolish
from ..theme.liquid_theme import get_theme_manager
from ..theme.tokens import COLORS, FONTS, MOTION, SPACING, module_version
from ..widgets.window_utils import CollapsibleReveal, ensure_qt_app

__all__ = [
    "AlignFrameContext",
    "AlignFrameLine",
    "AlignFrameRequest",
    "AlignFrameResult",
    "AlignFrameWindow",
    "format_spec_preview",
]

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
        super().__init__("对齐模板框", parent, version=module_version("align_frame"))
        self._service = service
        self._context = resolved_context
        self._reloading = False
        self._initialized = False
        self._compact_before_toggle = False
        self.step_combo = None
        self._notice_banner: Optional[StatusBanner] = None
        self._diagram: Optional[_AlignHeightDiagram] = None
        self._delta_x_lbl: Optional[QLabel] = None
        self._delta_y_lbl: Optional[QLabel] = None
        self._text_card: Optional[QFrame] = None
        self._spec_group_box: Optional[QFrame] = None
        self._spec_detail_box: Optional[QWidget] = None
        self._spec_detail_reveal: Optional[CollapsibleReveal] = None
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
            "对齐模板框",
            "宽 · 高 · 规格 · 打散",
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

        result_banner = self._build_result_banner()
        self.btn_open_result.setVisible(False)
        root.addWidget(result_banner)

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

    def _build_summary_card(self) -> QFrame:
        ctx = self._context
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        layout.addLayout(self._build_summary_header(card))

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACING.md)

        # 左侧：自绘宽高视差标尺图
        self._diagram = _AlignHeightDiagram(card)
        self._diagram.set_state(
            profile_height=ctx.profile_height,
            template_height=ctx.template_height,
            delta_y=ctx.delta_y,
            already_aligned=ctx.already_aligned,
            error=bool(ctx.error_message),
            profile_width=ctx.profile_width,
            template_width=ctx.template_width,
            delta_x=ctx.delta_x,
        )
        body.addWidget(self._diagram, 0)

        # 右侧：X/Y 双轴位移与拼板信息
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(SPACING.sm)

        has_dims = (not ctx.error_message) and ctx.template_height > 0 and ctx.profile_height > 0
        need_x = has_dims and abs(ctx.delta_x) >= 0.01
        need_y = has_dims and abs(ctx.delta_y) >= 0.01

        right.addWidget(self._build_axis_box(card, has_dims, need_x, need_y), 1)
        right.addLayout(self._build_frame_details(card, need_x, need_y))

        body.addLayout(right, 1)
        layout.addLayout(body)
        return card

    def _build_summary_header(self, card: QFrame) -> QHBoxLayout:
        ctx = self._context
        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("尺寸契合预览", card)
        title.setProperty("role", "sectionTitle")
        self.state_badge = QLabel(card)
        if ctx.error_message:
            self.state_badge.setText("无法执行")
            self.state_badge.setProperty("badge", "danger")
        elif ctx.already_aligned:
            self.state_badge.setText("宽高已对齐")
            self.state_badge.setProperty("badge", "board")
        else:
            self.state_badge.setText("待对齐")
            self.state_badge.setProperty("badge", "signal")
        top.addWidget(title)
        top.addStretch(1)
        if self._base_ready:
            if ctx.reference_layers:
                source = QLabel(f"五点定位 · {len(ctx.reference_layers)} 层", card)
                source.setToolTip("五点定位图层：" + "、".join(ctx.reference_layers))
            else:
                source = QLabel("框线定位", card)
                source.setToolTip("框线定位图层：" + "、".join(ctx.frame_layers or (ctx.frame_layer,)))
            source.setProperty("role", "metaInline")
            top.addWidget(source, 0, Qt.AlignVCenter)
            separator = QLabel("·", card)
            separator.setProperty("role", "metaInline")
            top.addWidget(separator)
        layers_pill_text = f"全部 {ctx.all_layer_count} 层" if ctx.all_layer_count else "全部图层"
        layers_pill = QLabel(layers_pill_text, card)
        layers_pill.setProperty("role", "metaInline")
        layers_pill.setToolTip("当前 Step 全部图层参与移动，包括钻孔层和辅助层。识别到的中部孔组随顶边整体移动。")
        top.addWidget(layers_pill, 0, Qt.AlignVCenter)
        top.addWidget(self.state_badge, 0, Qt.AlignVCenter)
        return top

    def _build_axis_box(self, card: QFrame, has_dims: bool, need_x: bool, need_y: bool) -> QFrame:
        ctx = self._context
        kpi_box = QFrame(card)
        kpi_box.setProperty("ruleBox", True)
        kpi_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        kpi_col = QVBoxLayout(kpi_box)
        kpi_col.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        kpi_col.setSpacing(0)
        kpi_col.addStretch(1)

        # 水平 X（宽）分区
        x_top = QHBoxLayout()
        x_top.setContentsMargins(0, 0, 0, 0)
        x_top.setSpacing(SPACING.xs)
        x_title = QLabel("水平 X（宽）", kpi_box)
        x_title.setProperty("role", "secondary")
        delta_x_text = _fmt_delta_x(ctx.delta_x) if has_dims else "—"
        self._delta_x_lbl = QLabel(delta_x_text, kpi_box)
        self._delta_x_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._delta_x_lbl.setToolTip(delta_x_text)
        x_top.addWidget(x_title)
        x_top.addStretch(1)
        x_top.addWidget(self._delta_x_lbl)
        kpi_col.addLayout(x_top)

        if has_dims and need_x:
            right_x_text = f"右 X：{_fmt_mm(ctx.template_xmax)} → {_fmt_mm(ctx.profile_xmax)} mm"
        elif has_dims:
            right_x_text = f"右 X：{_fmt_mm(ctx.template_xmax)} mm（与 PNL 一致）"
        elif ctx.profile_width > 0:
            right_x_text = f"PNL 右 X：{_fmt_mm(ctx.profile_xmax)} mm · 模板未识别"
        else:
            right_x_text = "未检测到有效 Profile 外形"
        right_x_lbl = QLabel(right_x_text, kpi_box)
        right_x_lbl.setProperty("role", "monoSmall")
        right_x_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        right_x_lbl.setToolTip(right_x_text)
        kpi_col.addSpacing(SPACING.xs)
        kpi_col.addWidget(right_x_lbl)
        kpi_col.addSpacing(14)

        # 垂直 Y（高）分区
        y_top = QHBoxLayout()
        y_top.setContentsMargins(0, 0, 0, 0)
        y_top.setSpacing(SPACING.xs)
        y_title = QLabel("垂直 Y（高）", kpi_box)
        y_title.setProperty("role", "secondary")
        delta_y_text = _fmt_delta(ctx.delta_y) if has_dims else "—"
        self._delta_y_lbl = QLabel(delta_y_text, kpi_box)
        self._delta_y_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self._delta_y_lbl.setToolTip(delta_y_text)
        y_top.addWidget(y_title)
        y_top.addStretch(1)
        y_top.addWidget(self._delta_y_lbl)
        kpi_col.addLayout(y_top)

        if has_dims and need_y:
            top_y_text = f"顶 Y：{_fmt_mm(ctx.template_ymax)} → {_fmt_mm(ctx.profile_ymax)} mm"
        elif has_dims:
            top_y_text = f"顶 Y：{_fmt_mm(ctx.template_ymax)} mm（与 PNL 一致）"
        elif ctx.profile_height > 0:
            top_y_text = f"PNL 顶 Y：{_fmt_mm(ctx.profile_ymax)} mm · 模板未识别"
        else:
            top_y_text = "未检测到有效 Profile 外形"
        top_y_lbl = QLabel(top_y_text, kpi_box)
        top_y_lbl.setProperty("role", "monoSmall")
        top_y_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top_y_lbl.setToolTip(top_y_text)
        kpi_col.addSpacing(SPACING.xs)
        kpi_col.addWidget(top_y_lbl)
        kpi_col.addStretch(1)
        return kpi_box

    def _build_frame_details(self, card: QFrame, need_x: bool, need_y: bool) -> QHBoxLayout:
        ctx = self._context
        # 拼板外形与待重绘框线数分别保留完整坐标提示。
        pills_row = QHBoxLayout()
        pills_row.setContentsMargins(0, 0, 0, 0)
        pills_row.setSpacing(6)

        pnl_pill_text = (
            f"{_fmt_mm(ctx.profile_width)}×{_fmt_mm(ctx.profile_height)} mm"
            if ctx.profile_height > 0
            else "无 Profile"
        )
        pnl_tip = (
            f"当前拼板外形：{_fmt_mm(ctx.profile_width)} × {_fmt_mm(ctx.profile_height)} mm"
            f"（右 X = {_fmt_mm(ctx.profile_xmax)} mm，顶 Y = {_fmt_mm(ctx.profile_ymax)} mm）"
            if ctx.profile_height > 0
            else "未检测到有效 Profile 外形"
        )
        pnl_pill = QLabel(pnl_pill_text, card)
        if ctx.profile_height > 0:
            pnl_pill.setProperty("role", "metaInline")
        else:
            pnl_pill.setProperty("badge", "danger")
        pnl_pill.setToolTip(pnl_tip)

        lines_count = len(ctx.vertical_lines)
        h_count = int(ctx.horizontal_line_count)
        if lines_count or h_count:
            frame_layers = "、".join(ctx.frame_layers or (ctx.frame_layer,))
            xs = ", ".join(_fmt_mm(x) for x in sorted({item.x for item in ctx.vertical_lines}))
            if need_x and need_y and h_count and lines_count:
                lines_pill_text = f"{h_count} 横 / {lines_count} 竖框线"
                lines_tip = (
                    f"框线图层：{frame_layers}\n贯穿竖框线 X = {xs} mm\n"
                    f"将重绘 {h_count} 条横框线至右 X={_fmt_mm(ctx.profile_xmax)} mm，"
                    f"并重绘 {lines_count} 条竖框线至顶 Y={_fmt_mm(ctx.profile_ymax)} mm。"
                )
            elif need_x and not need_y and h_count:
                lines_pill_text = f"{h_count} 条横框线"
                lines_tip = (
                    f"框线图层：{frame_layers}\n"
                    f"将 {h_count} 条横框线调整至 PNL 右边（X={_fmt_mm(ctx.profile_xmax)} mm）。"
                )
            else:
                lines_pill_text = f"{lines_count} 条竖框线"
                lines_tip = f"框线图层：{frame_layers}\n贯穿竖框线 X = {xs} mm"
                if self._want_align():
                    lines_tip += f"\n将 {lines_count} 条竖框线调整至 PNL 顶边。"
        elif self._base_ready:
            lines_pill_text = "无竖框线"
            lines_tip = "调整尺寸时移动对应区域图元和已识别的中部孔组，不新增框线。"
        else:
            lines_pill_text = "框线待确认"
            lines_tip = ctx.error_message
        lines_pill = QLabel(lines_pill_text, card)
        # 保留框线状态的 neutral 属性，外观与同行元信息一致。
        lines_pill.setProperty("badge", "neutral")
        lines_pill.setProperty("role", "metaInline")
        lines_pill.setToolTip(lines_tip)

        pills_row.addWidget(pnl_pill)
        separator = QLabel("·", card)
        separator.setProperty("role", "metaInline")
        pills_row.addWidget(separator)
        pills_row.addWidget(lines_pill)
        pills_row.addStretch(1)
        return pills_row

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

        # 规格开关与从属 PCS 参数共用柔底。
        self._spec_group_box = QFrame(card)
        self._spec_group_box.setObjectName("specGroupBox")
        self._spec_group_box.setProperty("ruleBox", True)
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

        self._add_spec_details(group_col)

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

    def _add_spec_details(self, group_col: QVBoxLayout) -> None:
        ctx = self._context
        self._spec_detail_box = QWidget(self._spec_group_box)
        self._spec_detail_box.setAutoFillBackground(False)
        pcs_col = QVBoxLayout(self._spec_detail_box)
        pcs_col.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        pcs_col.setSpacing(6)

        pcs_row = QHBoxLayout()
        pcs_row.setContentsMargins(0, 0, 0, 0)
        pcs_row.setSpacing(6)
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
        self.spec_preview_lbl.setProperty("role", "monoSmall")
        self.spec_preview_lbl.setProperty("emphasis", True)
        self.spec_preview_lbl.setWordWrap(True)
        pcs_col.addWidget(self.spec_preview_lbl)

        self._spec_detail_reveal = CollapsibleReveal(
            self._spec_detail_box,
            self._spec_group_box,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
            on_progress=self._on_spec_reveal_progress,
        )
        group_col.addWidget(self._spec_detail_reveal)

    def _build_notice_banner(self) -> Optional[StatusBanner]:
        ctx = self._context
        if ctx.error_message:
            return StatusBanner(self, ctx.error_message, level="danger")
        if ctx.warning_message:
            return StatusBanner(self, ctx.warning_message, level="warn")
        if ctx.already_aligned and not self._has_spec_layers and not self._has_break_layers:
            return StatusBanner(
                self,
                "模板框宽高已对齐，且未检测到待处理的模板文字，无需操作。",
                level="success",
            )
        if ctx.already_aligned:
            return StatusBanner(
                self,
                "模板框宽高已与当前 PNL 一致（跳过框线移动），仍可直接执行下方勾选的文字更新与打散。",
                level="success",
            )
        return None

    def _clear_body_widgets(self) -> None:
        theme_signal = get_theme_manager().theme_changed
        while self._body_layout.count():
            item = self._body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 销毁前安全断开动态子控件的主题订阅，避免排队析构期间触发回调
                for child in (widget, *widget.findChildren(QWidget)):
                    for slot_name in ("refresh", "_on_theme_changed"):
                        slot = getattr(child, slot_name, None)
                        if callable(slot):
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
        self._delta_x_lbl = None
        self._delta_y_lbl = None
        self._text_card = None
        self._spec_group_box = None
        self._spec_detail_box = None
        self._spec_detail_reveal = None

        self._has_spec_layers = bool(self._context.spec_text_layers)
        self._has_break_layers = bool(self._context.break_text_layers)
        self._base_ready = self._context.ready and (not self._context.error_message)

        # 状态横幅置于顶栏正下方（_body_layout 第一项），避免“下方勾选”方位倒置
        banner = self._build_notice_banner()
        if banner is not None:
            self._notice_banner = banner
            self._body_layout.addWidget(banner)
            if self.isVisible():
                banner.show()

        summary_card = self._build_summary_card()
        self._body_layout.addWidget(summary_card)
        if self.isVisible():
            summary_card.show()
        if self._base_ready:
            self._text_card = self._build_text_card()
            self._body_layout.addWidget(self._text_card)
            if self.isVisible():
                self._text_card.show()

        if self.btn_ok is not None:
            self.btn_ok.setVisible(self._base_ready)
        self.btn_cancel.setText("关闭" if not self._base_ready else "取消")
        self._refresh_text_preview()
        self._apply_dynamic_styles()
        self._update_action_state()

    def _sync_window_height(self, *, shrink_if_compact: bool = False) -> None:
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
        if shrink_if_compact and target_h < self.height():
            self.resize(self.width(), target_h)

    def _on_spec_reveal_progress(self, _progress: float) -> None:
        if self._initialized:
            self._sync_window_height(shrink_if_compact=self._compact_before_toggle)

    def _clear_result_banner(self) -> None:
        if hasattr(self, "_result_reveal") and self._result_reveal.is_revealed():
            was_compact = self.height() <= self.minimumHeight() + 4
            self.hide_result_banner()
            self._sync_window_height(shrink_if_compact=was_compact)

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._reloading:
            return
        self._clear_result_banner()
        self._reloading = True
        self._set_busy(True, f"正在检测 {step or self._context.step}…")

        def _read() -> AlignFrameContext:
            ctx = self._service.load_context(step) if step else self._service.load_context()
            if step and ctx.ready and ctx.step.casefold() != step.casefold():
                raise RuntimeError(f"请求 {step}，实际返回 {ctx.step}。")
            return ctx

        def _loaded(new_ctx: AlignFrameContext, detail: str = "") -> None:
            if not new_ctx.steps and self._context.steps:
                from dataclasses import replace
                new_ctx = replace(new_ctx, steps=self._context.steps)
            self._context = new_ctx
            if new_ctx.job:
                self.update_header_job(new_ctx.job)
            self.sync_step_combo(self.step_combo, new_ctx.steps, new_ctx.step)
            self._rebuild_body()
            self._sync_window_height()
            self._reloading = False
            self._set_busy(False, detail)

        def _on_err(exc: Exception) -> None:
            _loaded(AlignFrameContext(self._context.job, step or self._context.step,
                                      error_message="未能读取 Step，板框和图层尚未确认，请刷新后重试。"), str(exc))

        self.run_async(_read, on_success=_loaded, on_error=_on_err)

    def _on_refresh(self) -> None:
        self._reload_context(None)

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or self._reloading or not clean or clean == self._context.step:
            return
        self._reload_context(clean)

    def _apply_dynamic_styles(self) -> None:
        has_error = bool(self._context.error_message) or self._context.profile_height <= 0 or self._context.template_height <= 0
        all_aligned = (not has_error) and self._context.already_aligned

        def _style_axis(lbl: Optional[QLabel], delta: float) -> None:
            if lbl is None:
                return
            if has_error:
                color, role, weight = COLORS.status_danger_fg, "pageTitle", 700
            elif abs(delta) >= 0.01:
                color = COLORS.brand_fg if delta > 0 else COLORS.accent_copper
                role, weight = "pageTitle", 700
            else:
                color = COLORS.brand_fg if all_aligned else COLORS.text_secondary
                role, weight = "mono", 600
            repolish(lbl, role=role)
            lbl.setStyleSheet(  # qss-exempt: 对位数值动态颜色与字重
                f"color: {color}; font-family: '{FONTS.mono}', '{FONTS.ui}';"
                f"font-weight: {weight}; background: transparent;"
            )

        _style_axis(self._delta_x_lbl, self._context.delta_x)
        _style_axis(self._delta_y_lbl, self._context.delta_y)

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
        if not self._base_ready or self._busy or self.current_step() != self._context.step:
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
        self._clear_result_banner()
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

        self._apply_dynamic_styles()
        if self._spec_detail_reveal is not None:
            if not self._initialized:
                self._spec_detail_reveal.set_revealed(active, animate=False)
            elif active != self._spec_detail_reveal.is_revealed():
                self._compact_before_toggle = self.height() <= self.minimumHeight() + 4
                self._spec_detail_reveal.set_revealed(active, animate=self.isVisible())
            elif active:
                self._spec_detail_reveal.sync_height()
                self._sync_window_height()
        elif self._spec_detail_box is not None:
            prev_visible = self._spec_detail_box.isVisible()
            self._spec_detail_box.setVisible(active)
            if self._initialized and prev_visible != active:
                self._sync_window_height()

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
        self._clear_result_banner()
        req = self._build_request()
        self._set_busy(True, "正在对齐模板框并处理文字…")

        def _on_ok(result: AlignFrameResult) -> None:
            if not result.ok:
                self._set_busy(False, result.message or "执行失败")
                self.show_error("执行失败", result.message or "对齐模板框失败。")
                return
            msg = (result.message or "对齐模板框完成").strip()
            self._set_busy(False, "")
            self.btn_cancel.setText("关闭")
            self.show_result_banner(msg, "")
            self._sync_window_height()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)
