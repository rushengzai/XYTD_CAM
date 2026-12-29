"""Align frame layout."""

from __future__ import annotations

from typing import Optional
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QSpinBox, QVBoxLayout, QWidget
from .base_dialog import StatusBanner, ToggleOptionRow
from .tokens import MOTION, SPACING
from .window_utils import CollapsibleReveal

from .align_frame_diagram import _AlignHeightDiagram, _fmt_delta, _fmt_delta_x, _fmt_mm


class _AlignFrameLayout:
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
        lines_pill.setStyleSheet("background: transparent; padding: 0;")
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
        self.spec_preview_lbl.setStyleSheet("font-weight: 600;")
        self.spec_preview_lbl.setWordWrap(True)
        pcs_col.addWidget(self.spec_preview_lbl)

        self._spec_detail_reveal = CollapsibleReveal(
            self._spec_detail_box,
            self._spec_group_box,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
            on_progress=self._on_spec_reveal_progress,
        )
        self._spec_detail_reveal.setStyleSheet("")
        self._spec_detail_reveal.setAutoFillBackground(False)
        group_col.addWidget(self._spec_detail_reveal)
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
