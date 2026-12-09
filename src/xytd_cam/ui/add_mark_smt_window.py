"""加 MARK/SMT 前端窗体（四角坐标实时预览、9 层命中一览、非 set 确认防呆）。"""

from __future__ import annotations

import os
import sys
from typing import List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog, ToggleOptionRow, make_layer_type_badge, make_scale_spin
from .contracts import (
    AddMarkSmtContext,
    AddMarkSmtRequest,
    AddMarkSmtResult,
    AddMarkSmtServiceProtocol,
    MarkSmtCorner,
    MarkSmtLayerTarget,
)
from .tokens import BRAND_NAME, COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app, install_smooth_scroll

__all__ = [
    "AddMarkSmtContext",
    "AddMarkSmtRequest",
    "AddMarkSmtResult",
    "AddMarkSmtServiceProtocol",
    "AddMarkSmtWindow",
    "MarkSmtCorner",
    "MarkSmtLayerTarget",
    "_PreviewAddMarkSmtService",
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
    """根据 Profile 范围与工艺边参数计算四角 SMT 孔与 MARK 点坐标；越界返回错误文案。"""
    width = xmax - xmin
    height = ymax - ymin
    if width <= 0 or height <= 0:
        return (), "当前 Step 未定义有效板框（Profile），无法计算四角坐标。"
    if edge_x_mm <= 0 or edge_y_mm <= 0:
        return (), "X / Y 边距必须大于 0 mm。"
    if mark_spacing_mm <= 0:
        return (), "MARK 距 SMT 间距必须大于 0 mm。"
    if asymmetric_offset_mm < 0:
        return (), "右下角防呆偏移不能为负数。"
    if 2.0 * edge_x_mm >= width:
        return (), f"X 边距过大（2 × {_fmt_mm(edge_x_mm)} >= 板宽 {_fmt_mm(width)} mm）。"
    if 2.0 * edge_y_mm >= height:
        return (), f"Y 边距过大（2 × {_fmt_mm(edge_y_mm)} >= 板高 {_fmt_mm(height)} mm）。"

    asym_active = asymmetric_offset_mm > 0.0
    br_label = "右下（防呆）" if asym_active else "右下"

    if edge_side == "top_bottom":
        needed_w = 2.0 * (edge_x_mm + mark_spacing_mm) + asymmetric_offset_mm
        if needed_w >= width:
            return (), f"上下工艺边参数超出板宽（所需 {_fmt_mm(needed_w)} >= 板宽 {_fmt_mm(width)} mm）。"
        corners = (
            MarkSmtCorner(
                "BL", "左下",
                round(xmin + edge_x_mm, 6), round(ymin + edge_y_mm, 6),
                round(xmin + edge_x_mm + mark_spacing_mm, 6), round(ymin + edge_y_mm, 6),
                False,
            ),
            MarkSmtCorner(
                "TL", "左上",
                round(xmin + edge_x_mm, 6), round(ymax - edge_y_mm, 6),
                round(xmin + edge_x_mm + mark_spacing_mm, 6), round(ymax - edge_y_mm, 6),
                False,
            ),
            MarkSmtCorner(
                "TR", "右上",
                round(xmax - edge_x_mm, 6), round(ymax - edge_y_mm, 6),
                round(xmax - edge_x_mm - mark_spacing_mm, 6), round(ymax - edge_y_mm, 6),
                False,
            ),
            MarkSmtCorner(
                "BR", br_label,
                round(xmax - edge_x_mm, 6), round(ymin + edge_y_mm, 6),
                round(xmax - edge_x_mm - mark_spacing_mm - asymmetric_offset_mm, 6), round(ymin + edge_y_mm, 6),
                asym_active,
            ),
        )
        return corners, ""

    needed_h = 2.0 * (edge_y_mm + mark_spacing_mm) + asymmetric_offset_mm
    if needed_h >= height:
        return (), f"左右工艺边参数超出板高（所需 {_fmt_mm(needed_h)} >= 板高 {_fmt_mm(height)} mm）。"
    corners = (
        MarkSmtCorner(
            "BL", "左下",
            round(xmin + edge_x_mm, 6), round(ymin + edge_y_mm, 6),
            round(xmin + edge_x_mm, 6), round(ymin + edge_y_mm + mark_spacing_mm, 6),
            False,
        ),
        MarkSmtCorner(
            "TL", "左上",
            round(xmin + edge_x_mm, 6), round(ymax - edge_y_mm, 6),
            round(xmin + edge_x_mm, 6), round(ymax - edge_y_mm - mark_spacing_mm, 6),
            False,
        ),
        MarkSmtCorner(
            "TR", "右上",
            round(xmax - edge_x_mm, 6), round(ymax - edge_y_mm, 6),
            round(xmax - edge_x_mm, 6), round(ymax - edge_y_mm - mark_spacing_mm, 6),
            False,
        ),
        MarkSmtCorner(
            "BR", br_label,
            round(xmax - edge_x_mm, 6), round(ymin + edge_y_mm, 6),
            round(xmax - edge_x_mm, 6), round(ymin + edge_y_mm + mark_spacing_mm + asymmetric_offset_mm, 6),
            asym_active,
        ),
    )
    return corners, ""


class _AddMarkSmtDialog(BaseToolDialog):
    """加 MARK/SMT 参数配置与四角实时预览弹窗。"""

    def __init__(
        self,
        service: AddMarkSmtServiceProtocol,
        context: AddMarkSmtContext,
        *,
        initial_edge_side: str = "left_right",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("加 MARK/SMT", parent, version=module_version("add_mark_smt"))
        self._service = service
        self._context = context
        self._initial_edge_side = initial_edge_side
        self._reloading = False
        self.step_combo = None
        self._non_set_guard: Optional[ToggleOptionRow] = None
        self._corner_views: List[Tuple[QLabel, QLabel, QLabel, QLabel]] = []
        self._current_corners: Tuple[MarkSmtCorner, ...] = ()
        self._param_error = ""

        self._build_layout()
        self._refresh_preview()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(800, 620, min_w=700, min_h=520)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "加 MARK/SMT",
            f"{BRAND_NAME} · {module_version('add_mark_smt')} · 四角 MARK 点与 SMT 定位孔",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
        )
        root.addWidget(header)

        self._notice_host = QWidget(self)
        self._notice_layout = QVBoxLayout(self._notice_host)
        self._notice_layout.setContentsMargins(0, 0, 0, 0)
        self._notice_layout.setSpacing(0)
        root.addWidget(self._notice_host)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 5)
        body.addWidget(self._build_right_card(), 5)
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
        notice = self._build_notice_section()
        if notice is not None:
            self._notice_layout.addWidget(notice)
            self._notice_host.setVisible(True)
        else:
            self._notice_host.setVisible(False)
        if self.btn_ok is not None:
            self.btn_ok.setVisible(not bool(self._context.error_message))

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or self._reloading or not clean or clean == self._context.step:
            return
        self._reloading = True
        self.status_label.setText(f"正在读取 {clean} 板框与图层…")
        QApplication.processEvents()
        try:
            new_ctx = self._service.load_context(clean)
        except TypeError:
            self._reloading = False
            return
        except Exception as exc:
            self._reloading = False
            self.status_label.setText(f"切换 Step 失败：{exc}")
            return
        if not new_ctx.steps and self._context.steps:
            from dataclasses import replace
            new_ctx = replace(new_ctx, steps=self._context.steps)
        self._context = new_ctx
        self._rebuild_notice()
        self._refresh_profile_label()
        self._refresh_preview()
        self._reloading = False

    def _refresh_profile_label(self) -> None:
        ctx = self._context
        prof_text = (
            f"板框外形：{_fmt_mm(ctx.profile_width)} × {_fmt_mm(ctx.profile_height)} mm"
            f"（X: {_fmt_mm(ctx.profile_xmin)}..{_fmt_mm(ctx.profile_xmax)}, "
            f"Y: {_fmt_mm(ctx.profile_ymin)}..{_fmt_mm(ctx.profile_ymax)}）"
            if ctx.profile_width > 0 and ctx.profile_height > 0
            else "板框外形：未检测到有效 Profile"
        )
        self.profile_label.setText(prof_text)

    def _build_notice_section(self) -> Optional[QWidget]:
        ctx = self._context
        if ctx.error_message:
            banner = QLabel(ctx.error_message, self)
            banner.setWordWrap(True)
            banner.setStyleSheet(
                f"background-color: {COLORS.status_danger_bg}; color: {COLORS.status_danger_fg};"
                f"border: 1px solid #FECACA; border-radius: {RADII.control}px;"
                f"padding: 10px 12px; font-size: {FONTS.small_size}px;"
            )
            return banner

        if ctx.warning_message or (ctx.step and not ctx.is_set_step):
            box = QFrame(self)
            box.setStyleSheet(
                f"background-color: {COLORS.status_warn_bg};"
                f"border: 1px solid #FDE68A; border-radius: {RADII.control}px;"
            )
            col = QVBoxLayout(box)
            col.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
            col.setSpacing(SPACING.sm)

            msg = ctx.warning_message or f"当前 Step 为 {ctx.step}（非 set），请确认是否需要在此 Step 添加 MARK 点与 SMT 孔。"
            warn_lbl = QLabel(msg, box)
            warn_lbl.setWordWrap(True)
            warn_lbl.setStyleSheet(
                f"color: {COLORS.status_warn_fg}; font-size: {FONTS.small_size}px;"
                "background: transparent; border: none;"
            )
            col.addWidget(warn_lbl)

            self._non_set_guard = ToggleOptionRow(
                f"确认在当前 Step（{ctx.step}）继续添加",
                "默认仅推荐在 set 中执行",
                checked=False,
                on_change=lambda _c: self._update_action_state(),
                parent=box,
            )
            col.addWidget(self._non_set_guard)
            return box

        return None

    def _build_left_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("排布参数", card)
        title.setProperty("role", "sectionTitle")
        btn_reset = QPushButton("恢复默认", card)
        btn_reset.setProperty("variant", "ghost")
        btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        btn_reset.clicked.connect(self._reset_defaults)
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(btn_reset)
        layout.addLayout(top)

        side_row = QHBoxLayout()
        side_lbl = QLabel("工艺边方向", card)
        side_lbl.setProperty("role", "secondary")
        self.edge_side_combo = QComboBox(card)
        self.edge_side_combo.addItem("左右工艺边（沿 Y 排布）", "left_right")
        self.edge_side_combo.addItem("上下工艺边（沿 X 排布）", "top_bottom")
        if self._initial_edge_side == "top_bottom":
            self.edge_side_combo.setCurrentIndex(1)
        self.edge_side_combo.currentIndexChanged.connect(lambda _i: self._refresh_preview())
        side_row.addWidget(side_lbl)
        side_row.addWidget(self.edge_side_combo, 1)
        layout.addLayout(side_row)

        self.edge_x_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_X)
        self.edge_y_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_Y)
        for spin in (self.edge_x_spin, self.edge_y_spin):
            spin.valueChanged.connect(lambda _v: self._refresh_preview())

        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING.sm)
        grid.setVerticalSpacing(SPACING.sm)
        fields = (
            ("距边 X (mm)", self.edge_x_spin, 0, 0),
            ("距边 Y (mm)", self.edge_y_spin, 0, 2),
        )
        for text, spin, row_idx, col_idx in fields:
            lbl = QLabel(text, card)
            lbl.setProperty("role", "secondary")
            grid.addWidget(lbl, row_idx, col_idx)
            grid.addWidget(spin, row_idx, col_idx + 1)
        layout.addLayout(grid)

        rule_hint = QLabel("四角统一按此距边自动排布（MARK 固定距 SMT 5 mm，右下防呆 +5 mm）", card)
        rule_hint.setProperty("role", "muted")
        rule_hint.setWordWrap(True)
        layout.addWidget(rule_hint)

        self.labels_toggle = ToggleOptionRow(
            "同时添加 SMT / M 字符标注",
            "写入 t / b 层",
            checked=True,
            on_change=lambda _c: self._refresh_preview(),
            parent=card,
        )
        layout.addWidget(self.labels_toggle)

        # 目标图层一览
        layer_head = QHBoxLayout()
        ltitle = QLabel("目标图层命中一览", card)
        ltitle.setProperty("role", "sectionTitle")
        matched_cnt = len(self._context.matched_layers)
        total_cnt = len(self._context.targets)
        self.layer_count_badge = QLabel(f"命中 {matched_cnt} / {total_cnt}", card)
        self.layer_count_badge.setProperty("badge", "board" if matched_cnt > 0 else "neutral")
        layer_head.addWidget(ltitle)
        layer_head.addStretch(1)
        layer_head.addWidget(self.layer_count_badge)
        layout.addLayout(layer_head)

        scroll = QScrollArea(card)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(scroll, step_px=36)
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        clayout = QVBoxLayout(container)
        clayout.setContentsMargins(0, 0, 2, 0)
        clayout.setSpacing(6)

        for target in self._context.targets:
            clayout.addWidget(self._build_target_row(target, container))
        if not self._context.targets:
            empty = QLabel("未检测到可写入的目标图层", container)
            empty.setProperty("role", "muted")
            clayout.addWidget(empty)
        clayout.addStretch(1)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)
        return card

    def _build_target_row(self, target: MarkSmtLayerTarget, parent: QWidget) -> QFrame:
        row_frame = QFrame(parent)
        row_frame.setProperty("ruleBox", True)
        row_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout(row_frame)
        row.setContentsMargins(SPACING.sm, 6, SPACING.sm, 6)
        row.setSpacing(SPACING.sm)

        name_lbl = QLabel(target.layer_name, row_frame)
        name_lbl.setProperty("role", "mono")
        if not target.exists:
            name_lbl.setStyleSheet(
                f"font-family: '{FONTS.mono}', monospace; color: {COLORS.text_muted}; background: transparent;"
            )
        row.addWidget(name_lbl)

        fallback_type = _ROLE_FALLBACK_TYPE.get(target.role, "")
        type_badge = make_layer_type_badge(fallback_type, row_frame, layer_name=target.layer_name)
        if type_badge is not None:
            row.addWidget(type_badge)

        detail = (
            f"SMT {target.smt_symbol}"
            if not target.mark_symbol
            else f"SMT {target.smt_symbol} · M {target.mark_symbol}"
        )
        detail_lbl = QLabel(detail, row_frame)
        detail_lbl.setProperty("role", "muted")
        row.addWidget(detail_lbl, 1)

        state_lbl = QLabel("写入" if target.exists else "缺失跳过", row_frame)
        state_lbl.setProperty("badge", "board" if target.exists else "planned")
        row.addWidget(state_lbl)
        return row_frame

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("四角坐标实时预览", card)
        title.setProperty("role", "sectionTitle")
        self.preview_badge = QLabel("就绪", card)
        self.preview_badge.setProperty("badge", "board")
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.preview_badge)
        layout.addLayout(top)

        ctx = self._context
        prof_text = (
            f"板框外形：{_fmt_mm(ctx.profile_width)} × {_fmt_mm(ctx.profile_height)} mm"
            f"（X: {_fmt_mm(ctx.profile_xmin)}..{_fmt_mm(ctx.profile_xmax)}, "
            f"Y: {_fmt_mm(ctx.profile_ymin)}..{_fmt_mm(ctx.profile_ymax)}）"
            if ctx.profile_width > 0 and ctx.profile_height > 0
            else "板框外形：未检测到有效 Profile"
        )
        self.profile_label = QLabel(prof_text, card)
        self.profile_label.setProperty("role", "secondary")
        self.profile_label.setWordWrap(True)
        layout.addWidget(self.profile_label)

        self.param_error_label = QLabel("", card)
        self.param_error_label.setWordWrap(True)
        self.param_error_label.setVisible(False)
        self.param_error_label.setStyleSheet(
            f"background-color: {COLORS.status_danger_bg}; color: {COLORS.status_danger_fg};"
            f"border: 1px solid #FECACA; border-radius: {RADII.control}px;"
            f"padding: 8px 10px; font-size: {FONTS.small_size}px;"
        )
        layout.addWidget(self.param_error_label)

        self._corner_views = []
        for _ in range(4):
            cframe = QFrame(card)
            cframe.setProperty("ruleBox", True)
            clayout = QVBoxLayout(cframe)
            clayout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
            clayout.setSpacing(4)

            head = QHBoxLayout()
            name_lbl = QLabel("", cframe)
            name_lbl.setProperty("role", "sectionTitle")
            tag_lbl = QLabel("", cframe)
            tag_lbl.setProperty("badge", "neutral")
            head.addWidget(name_lbl)
            head.addStretch(1)
            head.addWidget(tag_lbl)
            clayout.addLayout(head)

            smt_lbl = QLabel("", cframe)
            smt_lbl.setProperty("role", "mono")
            mark_lbl = QLabel("", cframe)
            mark_lbl.setProperty("role", "mono")
            clayout.addWidget(smt_lbl)
            clayout.addWidget(mark_lbl)

            layout.addWidget(cframe)
            self._corner_views.append((name_lbl, tag_lbl, smt_lbl, mark_lbl))

        spec_box = QFrame(card)
        spec_box.setProperty("ruleBox", True)
        slayout = QVBoxLayout(spec_box)
        slayout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        slayout.setSpacing(2)
        self.spec_summary = QLabel("", spec_box)
        self.spec_summary.setWordWrap(True)
        self.spec_summary.setProperty("role", "secondary")
        slayout.addWidget(self.spec_summary)
        layout.addWidget(spec_box)

        layout.addStretch(1)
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
        ctx = self._context
        corners, err = compute_mark_smt_corners(
            ctx.profile_xmin,
            ctx.profile_ymin,
            ctx.profile_xmax,
            ctx.profile_ymax,
            edge_side=self._current_edge_side(),
            edge_x_mm=float(self.edge_x_spin.value()),
            edge_y_mm=float(self.edge_y_spin.value()),
            mark_spacing_mm=_DEFAULT_SPACING,
            asymmetric_offset_mm=_DEFAULT_ASYM,
        )
        self._current_corners = corners
        self._param_error = err

        if err:
            self.param_error_label.setText(err)
            self.param_error_label.setVisible(True)
            self.preview_badge.setText("参数越界")
            self.preview_badge.setStyleSheet(
                f"background-color: {COLORS.status_danger_bg}; color: {COLORS.status_danger_fg};"
                f"border-radius: {RADII.badge}px; padding: 2px 7px; font-size: {FONTS.small_size}px;"
            )
            for name_lbl, tag_lbl, smt_lbl, mark_lbl in self._corner_views:
                name_lbl.setText("—")
                tag_lbl.setText("未就绪")
                smt_lbl.setText("SMT: —")
                mark_lbl.setText("MARK: —")
        else:
            self.param_error_label.setVisible(False)
            self.preview_badge.setText("4 组已计算")
            self.preview_badge.setStyleSheet("")
            self.preview_badge.setProperty("badge", "board")
            self.preview_badge.style().unpolish(self.preview_badge)
            self.preview_badge.style().polish(self.preview_badge)

            for (name_lbl, tag_lbl, smt_lbl, mark_lbl), corner in zip(self._corner_views, corners):
                name_lbl.setText(f"{corner.label}（{corner.corner}）")
                if corner.is_asymmetric:
                    tag_lbl.setText(f"防呆 +{_fmt_mm(_DEFAULT_ASYM)} mm")
                    tag_lbl.setStyleSheet(
                        f"background-color: {COLORS.status_warn_bg}; color: {COLORS.status_warn_fg};"
                        f"border-radius: {RADII.badge}px; padding: 2px 7px; font-size: {FONTS.small_size}px;"
                    )
                else:
                    tag_lbl.setText("标准位")
                    tag_lbl.setStyleSheet("")
                    tag_lbl.setProperty("badge", "neutral")
                    tag_lbl.style().unpolish(tag_lbl)
                    tag_lbl.style().polish(tag_lbl)
                smt_lbl.setText(f"SMT  : ({_fmt_mm(corner.smt_x)}, {_fmt_mm(corner.smt_y)}) mm")
                mark_lbl.setText(f"MARK : ({_fmt_mm(corner.mark_x)}, {_fmt_mm(corner.mark_y)}) mm")

        label_hint = "含 SMT/M 字符" if self.labels_toggle.is_checked() else "不含字符标注"
        side_hint = "左右工艺边" if self._current_edge_side() == "left_right" else "上下工艺边"
        self.spec_summary.setText(
            f"当前模式：{side_hint} · {label_hint} · 严格匹配 t/b（不回退 gtl/gbl）· "
            f"共命中 {len(ctx.matched_layers)} 层，跳过 {len(ctx.missing_layers)} 层。"
        )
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
            self.status_label.setText(f"当前为非 set Step（{self._context.step}），勾选确认后可执行")
        else:
            self.status_label.setText(f"就绪 · 将写入 {len(self._context.matched_layers)} 个目标层")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for w in (
            self.edge_side_combo,
            self.edge_x_spin,
            self.edge_y_spin,
            self.btn_cancel,
        ):
            w.setEnabled(not busy)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        self.labels_toggle.set_enabled(not busy)
        if self._non_set_guard is not None:
            self._non_set_guard.set_enabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(self._can_submit())
            self.btn_ok.setText("写入中…" if busy else "添加 MARK 与 SMT 孔")
        self.status_label.setText(text or ("处理中…" if busy else "就绪"))
        QApplication.processEvents()

    def _on_apply(self) -> None:
        if not self._can_submit():
            return
        req = self._build_request()
        self._set_busy(True, f"正在向 {len(self._context.matched_layers)} 层写入 MARK 点与 SMT 孔…")
        try:
            result = self._service.run(req)
        except Exception as exc:
            self._set_busy(False, "写入失败")
            QMessageBox.critical(self, "执行失败", str(exc))
            return

        self._set_busy(False, result.message or "完成")
        if not result.ok:
            QMessageBox.critical(self, "执行失败", result.message or "添加 MARK 点与 SMT 孔失败。")
            return
        QMessageBox.information(
            self,
            "添加完成",
            result.message or f"已向 {len(result.written_layers)} 个图层写入 MARK 点与 SMT 孔。",
        )
        self.accept()


class AddMarkSmtWindow:
    """加 MARK/SMT 窗体封装。"""

    def __init__(
        self,
        service: AddMarkSmtServiceProtocol,
        context: Optional[AddMarkSmtContext] = None,
        *,
        initial_edge_side: str = "left_right",
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _AddMarkSmtDialog(
            self._service,
            self._context,
            initial_edge_side=initial_edge_side,
            parent=parent,
        )

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewAddMarkSmtService:
    """无 Genesis 环境下的加 MARK/SMT 预览服务。"""

    def __init__(self, mode: str = "set") -> None:
        self._mode = mode

    def load_context(self, step: Optional[str] = None) -> AddMarkSmtContext:
        steps = ("orig", "edit", "set", "pnl")
        targets = (
            MarkSmtLayerTarget("drill", "f01", True, "r2000", "", False),
            MarkSmtLayerTarget("copper", "t", True, "donut_r3200x2900", "donut_r2000x1000", True),
            MarkSmtLayerTarget("copper", "b", True, "donut_r3200x2900", "donut_r2000x1000", True),
            MarkSmtLayerTarget("solder_mask", "ct", True, "r2500", "r1500", False),
            MarkSmtLayerTarget("solder_mask", "cb", True, "r2500", "r1500", False),
            MarkSmtLayerTarget("emi", "ym-1", True, "r2500", "r2500", False),
            MarkSmtLayerTarget("emi", "ym-2", False, "r2500", "r2500", False),
            MarkSmtLayerTarget("outline", "gko", True, "r2000", "r1000", False),
            MarkSmtLayerTarget("outline", "mk", True, "r2000", "r1000", False),
        )
        mode = "set" if step == "set" else ("non-set" if step and step != "set" else self._mode)
        if mode == "missing":
            return AddMarkSmtContext(
                job="2S43484A0",
                step=step or "set",
                targets=tuple(
                    MarkSmtLayerTarget(t.role, t.layer_name, False, t.smt_symbol, t.mark_symbol, t.add_labels)
                    for t in targets
                ),
                ready=False,
                error_message="当前 Step（set）未定义有效板框（Profile），且未命中任何目标图层。",
                steps=steps,
            )
        if mode == "non-set":
            target_step = step or "pnl"
            return AddMarkSmtContext(
                job="2S43484A0",
                step=target_step,
                profile_xmin=0.0,
                profile_ymin=0.0,
                profile_xmax=240.0,
                profile_ymax=635.0,
                targets=targets,
                ready=True,
                warning_message=f"当前 Step 为 {target_step}（非 set），请确认是否需要在此 Step 添加 MARK 点与 SMT 孔。",
                steps=steps,
            )
        return AddMarkSmtContext(
            job="2S43484A0",
            step=step or "set",
            profile_xmin=0.0,
            profile_ymin=0.0,
            profile_xmax=240.0,
            profile_ymax=635.0,
            targets=targets,
            ready=True,
            steps=steps,
        )

    def run(self, request: AddMarkSmtRequest) -> AddMarkSmtResult:
        ctx = self.load_context()
        corners, err = compute_mark_smt_corners(
            ctx.profile_xmin,
            ctx.profile_ymin,
            ctx.profile_xmax,
            ctx.profile_ymax,
            edge_side=request.edge_side,
            edge_x_mm=request.edge_x_mm,
            edge_y_mm=request.edge_y_mm,
            mark_spacing_mm=request.mark_spacing_mm,
            asymmetric_offset_mm=request.asymmetric_offset_mm,
        )
        if err:
            return AddMarkSmtResult(ok=False, message=err)
        return AddMarkSmtResult(
            ok=True,
            written_layers=ctx.matched_layers,
            skipped_layers=ctx.missing_layers,
            corners=corners,
            total_features=64,
            message=f"预览完成：已向 {len(ctx.matched_layers)} 层写入 4 组 MARK 点与 SMT 孔。",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        mode_arg = "set"
        for candidate in ("non-set", "missing"):
            if f"--{candidate}" in sys.argv:
                mode_arg = candidate
                break
        side_arg = "top_bottom" if "--top-bottom" in sys.argv else "left_right"
        AddMarkSmtWindow(_PreviewAddMarkSmtService(mode_arg), initial_edge_side=side_arg).show()
