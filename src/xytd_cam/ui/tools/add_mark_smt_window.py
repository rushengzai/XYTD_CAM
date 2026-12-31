"""加 MARK 点与定位孔 前端窗体（等比板框空间蓝图、2 列目标层芯片矩阵、非 set 确认防呆）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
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

from xytd_cam.contracts import (
    AddMarkSmtContext,
    AddMarkSmtRequest,
    AddMarkSmtResult,
    MarkSmtCorner,
    MarkSmtLayerTarget,
)
from xytd_cam.core.step_naming import ROLE_SET, primary_step_name

from ..widgets.base_dialog import (
    BaseToolDialog,
    SegmentedControl,
    StatusBanner,
    ToggleOptionRow,
    make_help_badge,
    make_layer_type_badge,
    make_scale_spin,
    repolish,
)
from ..theme.liquid_theme import get_theme_manager
from .mark_smt_diagram import _fmt_mm, _MarkSmtBlueprintCanvas
from ..theme.tokens import COLORS, RADII, SPACING, module_version
from ..widgets.window_utils import ensure_qt_app

if TYPE_CHECKING:
    from xytd_cam.modules.add_mark_smt import compute_mark_smt_corners


__all__ = [
    "AddMarkSmtContext",
    "AddMarkSmtRequest",
    "AddMarkSmtResult",
    "AddMarkSmtWindow",
    "MarkSmtCorner",
    "MarkSmtLayerTarget",
    "compute_mark_smt_corners",
]

def __getattr__(name: str):
    """按需保留窗口原有的规则导出，解析工厂时不加载服务。"""
    if name == "compute_mark_smt_corners":
        from xytd_cam.modules.add_mark_smt import compute_mark_smt_corners
        return compute_mark_smt_corners
    raise AttributeError(name)


_ROLE_FALLBACK_TYPE = {
    "drill": "drill",
    "copper": "signal",
    "solder_mask": "solder_mask",
    "emi": "solder_mask",
    "outline": "rout",
}

_RULE_TOOLTIP = (
    "按板框 Profile 四角排布 SMT 定位孔与 MARK 点（MARK 固定距 SMT 5 mm，右下角防呆 +5 mm）；\n"
    "t / b 层默认写入 SMT / M 字符标注，不回退 gtl / gbl；\n"
    "可选在 gko 层按 Profile 四边绘制 r1 外形框；缺失图层自动跳过。"
)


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
        self._non_set_banner: Optional[StatusBanner] = None
        self._non_set_label: Optional[QLabel] = None
        self._corner_views: List[Tuple[QLabel, QLabel, QLabel, QLabel]] = []
        self._current_corners: Tuple[MarkSmtCorner, ...] = ()
        self._param_error = ""

        self._build_layout()
        self._refresh_preview()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(860, 620, min_w=740, min_h=540)
        self.setMinimumWidth(min(self.width(), max(self.minimumWidth(), self.minimumSizeHint().width())))
        self._fit_dynamic_content()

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
        policy = self.status_label.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.status_label.setSizePolicy(policy)
        self._rebuild_notice()

    def _build_notice_section(self) -> Optional[QWidget]:
        ctx = self._context
        if ctx.error_message:
            return StatusBanner(self, ctx.error_message, level="danger")

        if ctx.warning_message or (ctx.step and not ctx.is_set_step):
            box = QFrame(self)
            box.setProperty("ruleBox", True)
            self._non_set_box = box
            col = QVBoxLayout(box)
            col.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
            col.setSpacing(SPACING.xs)

            expected_set = primary_step_name(ROLE_SET)
            msg = ctx.warning_message or f"当前 Step 为 {ctx.step}（非连片 {expected_set}），请确认是否需要在此 Step 添加 MARK 点与 SMT 孔。"
            warn_banner = StatusBanner(box, msg, level="warn")
            self._non_set_banner = warn_banner
            self._non_set_label = warn_banner.label
            col.addWidget(warn_banner)

            self._non_set_guard = ToggleOptionRow(
                f"确认在当前 Step（{ctx.step}）继续添加",
                checked=False,
                tooltip=f"默认仅推荐在连片 Step（{expected_set}）中执行",
                on_change=lambda _c: self._update_action_state(),
                parent=box,
            )
            col.addWidget(self._non_set_guard)
            return box

        return None

    def _build_left_card(self) -> QFrame:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_EDGE_X, _DEFAULT_EDGE_Y

        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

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

        edge_params = QVBoxLayout()
        edge_params.setSpacing(6)
        side_row = QHBoxLayout()
        side_row.setSpacing(6)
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
        edge_params.addLayout(side_row)

        self.edge_x_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_X)
        self.edge_y_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_Y)
        edge_tip = "四角统一按此距边排布（MARK 固定距 SMT 5 mm，右下角防呆 +5 mm）"
        for spin in (self.edge_x_spin, self.edge_y_spin):
            spin.setToolTip(edge_tip)
            spin.valueChanged.connect(lambda _v: self._refresh_preview())

        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING.md)
        grid.setVerticalSpacing(SPACING.xs)
        for col_idx, (text, spin) in enumerate((("距边 X (mm)", self.edge_x_spin), ("距边 Y (mm)", self.edge_y_spin))):
            lbl = QLabel(text, card)
            lbl.setProperty("role", "secondary")
            grid.addWidget(lbl, 0, col_idx)
            grid.addWidget(spin, 1, col_idx)
            grid.setColumnStretch(col_idx, 1)
        edge_params.addLayout(grid)
        layout.addLayout(edge_params)

        self.gko_frame_toggle = ToggleOptionRow(
            "gko 层添加外形框",
            subtitle="按 Profile 四边画 r1 线，仅写入 gko 层",
            checked=True,
            tooltip="仅在 gko 层按当前 Profile 绘制 4 条 r1 直线；缺失 gko 层时自动跳过",
            on_change=lambda _c: self._on_gko_frame_toggled(),
            parent=card,
        )
        layout.addWidget(self.gko_frame_toggle)

        # 2 列紧凑目标图层芯片矩阵（一屏全览、零滚动条）
        layer_head = QHBoxLayout()
        ltitle = QLabel("目标图层命中", card)
        ltitle.setProperty("role", "sectionTitle")
        self.layer_count_badge = QLabel("", card)
        layer_head.addWidget(ltitle)
        layer_head.addStretch(1)
        layer_head.addWidget(self.layer_count_badge)
        targets = QVBoxLayout()
        targets.setSpacing(6)
        targets.addLayout(layer_head)

        self._chips_host = QWidget(card)
        self._chips_host.setStyleSheet("background: transparent;")
        self._chips_grid = QGridLayout(self._chips_host)
        self._chips_grid.setContentsMargins(0, 0, 0, 0)
        self._chips_grid.setHorizontalSpacing(6)
        self._chips_grid.setVerticalSpacing(6)
        targets.addWidget(self._chips_host)
        layout.addLayout(targets)
        layout.addStretch(1)

        self._rebuild_target_chips()
        return card

    def _rebuild_target_chips(self) -> None:
        while self._chips_grid.count():
            item = self._chips_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                self._disconnect_theme_signals(widget)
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

    def _on_gko_frame_toggled(self) -> None:
        for idx, target in enumerate(self._context.targets):
            if target.add_frame:
                chip = self._chips_grid.itemAtPosition(idx // 2, idx % 2).widget()
                chip.setToolTip(self._target_tooltip(target))
        self._refresh_preview()

    def _target_tooltip(self, target: MarkSmtLayerTarget) -> str:
        detail = (
            f"{target.layer_name}：SMT {target.smt_symbol}"
            if not target.mark_symbol
            else f"{target.layer_name}：SMT {target.smt_symbol} · M {target.mark_symbol}"
        )
        if target.add_frame and self.gko_frame_toggle.is_checked():
            detail += " · r1 外形框"
        return detail if target.exists else f"{detail}（当前 Step 缺失，自动跳过）"

    def _build_target_chip(self, target: MarkSmtLayerTarget, parent: QWidget) -> QFrame:
        chip = QFrame(parent)
        chip.setProperty("ruleBox", True)
        chip.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        chip.setToolTip(self._target_tooltip(target))
        if not target.exists:
            chip.setStyleSheet(  # qss-exempt: 标记块主题虚线边框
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
        layout.setSpacing(SPACING.md)

        top = QHBoxLayout()
        top.setSpacing(6)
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
        matrix.setHorizontalSpacing(SPACING.md)
        matrix.setVerticalSpacing(SPACING.md)
        self._corner_views = []
        for idx in range(4):
            cframe = QFrame(card)
            cframe.setProperty("ruleBox", True)
            cframe.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            clayout = QVBoxLayout(cframe)
            clayout.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
            clayout.setSpacing(SPACING.xs)

            head = QHBoxLayout()
            head.setSpacing(SPACING.xs)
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

    @staticmethod
    def _disconnect_theme_signals(widget: QWidget) -> None:
        theme_signal = get_theme_manager().theme_changed
        for child in (widget, *widget.findChildren(QWidget)):
            for slot_name in ("refresh", "_on_theme_changed"):
                slot = getattr(child, slot_name, None)
                if callable(slot):
                    try:
                        theme_signal.disconnect(slot)
                    except (TypeError, RuntimeError):
                        pass

    def _rebuild_notice(self) -> None:
        while self._notice_layout.count():
            item = self._notice_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                self._disconnect_theme_signals(widget)
                widget.setParent(None)
                widget.deleteLater()
        self._non_set_guard = None
        self._non_set_box = None
        self._non_set_banner = None
        self._non_set_label = None
        notice = self._build_notice_section()
        if notice is not None:
            self._notice_layout.addWidget(notice)
            self._notice_host.setVisible(True)
        else:
            self._notice_host.setVisible(False)
        if self.btn_ok is not None:
            self.btn_ok.setVisible(not bool(self._context.error_message))

    def _set_success(self, message: str = "") -> None:
        self.status_banner.set_banner("success" if message else "info", message)
        # 横幅显示完整回执时，保留底栏占位及状态原文，不重复显示摘要。
        self.status_label.setVisible(not message)
        self.status_label.setToolTip(message)

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._reloading:
            return
        self._set_success()
        self._reloading = True
        self._set_busy(True, f"正在读取 {step or self._context.step} 板框与图层…")

        def _read() -> AddMarkSmtContext:
            ctx = self._service.load_context(step) if step else self._service.load_context()
            if step and ctx.ready and ctx.step.casefold() != step.casefold():
                raise RuntimeError(f"请求 {step}，实际返回 {ctx.step}。")
            return ctx

        def _loaded(new_ctx: AddMarkSmtContext, detail: str = "") -> None:
            if not new_ctx.steps and self._context.steps:
                from dataclasses import replace
                new_ctx = replace(new_ctx, steps=self._context.steps)
            self._context = new_ctx
            if new_ctx.job:
                self.update_header_job(new_ctx.job)
            self.sync_step_combo(self.step_combo, new_ctx.steps, new_ctx.step)
            self._rebuild_notice()
            self._rebuild_target_chips()
            self._refresh_profile_label()
            self._refresh_preview()
            # 重建非连片确认和预览后才允许处理下一次点击或快捷键。
            self._reloading = False
            self._set_busy(False, detail or self.status_label.text())

        def _on_err(exc: Exception) -> None:
            _loaded(AddMarkSmtContext(self._context.job, step or self._context.step,
                                      error_message="未能读取 Step，板框和图层尚未确认，请刷新后重试。"), str(exc))

        self.run_async(_read, on_success=_loaded, on_error=_on_err)

    def _on_refresh(self) -> None:
        self._reload_context(None)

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

    def _current_edge_side(self) -> str:
        return str(self.edge_side_combo.currentData() or "left_right")

    def _build_request(self) -> AddMarkSmtRequest:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_ASYM, _DEFAULT_SPACING

        return AddMarkSmtRequest(
            job=self._context.job,
            step=self._context.step,
            edge_side=self._current_edge_side(),
            edge_x_mm=float(self.edge_x_spin.value()),
            edge_y_mm=float(self.edge_y_spin.value()),
            mark_spacing_mm=_DEFAULT_SPACING,
            asymmetric_offset_mm=_DEFAULT_ASYM,
            include_labels=True,
            add_gko_frame=self.gko_frame_toggle.is_checked(),
        )

    def _reset_defaults(self) -> None:
        from xytd_cam.modules.add_mark_smt import _DEFAULT_EDGE_X, _DEFAULT_EDGE_Y

        self.edge_side_combo.setCurrentIndex(0)
        self.edge_x_spin.setValue(_DEFAULT_EDGE_X)
        self.edge_y_spin.setValue(_DEFAULT_EDGE_Y)
        self.gko_frame_toggle.set_checked(True)
        self._on_gko_frame_toggled()

    def _refresh_preview(self) -> None:
        from xytd_cam.modules.add_mark_smt import compute_mark_smt_corners, _DEFAULT_ASYM, _DEFAULT_SPACING

        self._set_success()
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
            include_labels=True,
            add_gko_frame=self.gko_frame_toggle.is_checked(),
            corners=corners,
            error=err,
        )

        if err:
            # 没有可用板框时，不能据此判定距边参数越界。
            self.param_error_banner.set_banner("danger", "" if ctx.error_message else err)
            self.preview_badge.setText("未就绪" if ctx.error_message else "参数越界")
            repolish(self.preview_badge, badge="neutral" if ctx.error_message else "danger")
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
        if self._busy or self.current_step() != self._context.step:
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
        self.gko_frame_toggle.set_enabled(not busy)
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
        self._set_success()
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
            self._set_success(msg)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "写入失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        self.status_banner.refresh()
        if self._non_set_banner is not None:
            self._non_set_banner.refresh()
        self._rebuild_target_chips()
        self.blueprint_canvas.update()
