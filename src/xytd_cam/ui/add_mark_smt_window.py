"""加 MARK/SMT 前端窗体（四角坐标实时预览、9 层命中一览、非 set 确认防呆）。"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QGridLayout, QLabel, QMessageBox, QScrollArea, QSizePolicy, QWidget

from xytd_cam.modules.add_mark_smt import calculate_corners
from .base_dialog import (
    BaseToolDialog, SegmentedControl, StatusBanner, ToggleOptionRow, clear_layout, form_row, hbox, make_btn,
    make_card, make_label, make_layer_type_badge, make_rule_row, make_scale_spin, repolish, vbox,
)
from .contracts import AddMarkSmtContext, AddMarkSmtRequest, AddMarkSmtResult, MarkSmtCorner, MarkSmtLayerTarget
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app, install_smooth_scroll

_DEFAULT_EDGE_X, _DEFAULT_EDGE_Y, _DEFAULT_SPACING, _DEFAULT_ASYM = 2.5, 2.5, 5.0, 5.0
_ROLE_FALLBACK_TYPE = {"drill": "drill", "copper": "signal", "solder_mask": "solder_mask", "emi": "solder_mask", "outline": "rout"}
_fmt_mm = lambda v: f"{v:.3f}".rstrip("0").rstrip(".")


def compute_mark_smt_corners(
    xmin: float, ymin: float, xmax: float, ymax: float, *, edge_side: str = "left_right",
    edge_x_mm: float = _DEFAULT_EDGE_X, edge_y_mm: float = _DEFAULT_EDGE_Y,
    mark_spacing_mm: float = _DEFAULT_SPACING, asymmetric_offset_mm: float = _DEFAULT_ASYM,
) -> Tuple[Tuple[MarkSmtCorner, ...], str]:
    try:
        return calculate_corners(xmin, ymin, xmax, ymax, edge_side=edge_side, edge_x_mm=edge_x_mm, edge_y_mm=edge_y_mm,
                                 mark_spacing_mm=mark_spacing_mm, asymmetric_offset_mm=asymmetric_offset_mm), ""
    except ValueError as exc:
        return (), str(exc)


class AddMarkSmtWindow(BaseToolDialog):
    def __init__(self, service: Any, context: Optional[AddMarkSmtContext] = None, *,
                 initial_edge_side: str = "left_right", parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("加 MARK/SMT", parent, version=module_version("add_mark_smt"))
        self._service, self._context, self._initial_edge_side = service, context, initial_edge_side
        self._reloading, self._non_set_guard, self._param_error = False, None, ""
        self._corner_views: List[Tuple[QLabel, QLabel, QLabel, QLabel]] = []
        self._current_corners: Tuple[MarkSmtCorner, ...] = ()

        header, self.step_combo = self._build_header_card("加 MARK/SMT", "", context.job, step=context.step, steps=context.steps,
                                                          on_step_changed=self._on_step_changed, on_refresh=self._on_refresh)
        self._notice_host = QWidget(self)
        self._notice_layout = vbox(spacing=0, margins=0, parent=self._notice_host)
        vbox(header, self._notice_host, (hbox((self._build_left_card(), 11), (self._build_right_card(), 9), spacing=SPACING.md), 1),
             self._build_footer("添加 MARK 与 SMT 孔", on_ok=self._on_apply), spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._rebuild_notice()
        self._refresh_preview()
        self.finish_tool(self._on_apply, 840, 680, min_w=720, min_h=560)

    def _rebuild_notice(self) -> None:
        clear_layout(self._notice_layout)
        self._non_set_guard, ctx, notice = None, self._context, None
        if ctx.error_message:
            notice = StatusBanner(self, ctx.error_message, "danger")
        elif ctx.warning_message or (ctx.step and not ctx.is_set_step):
            box = QWidget(self)
            msg = ctx.warning_message or f"当前 Step 为 {ctx.step}（非 set），请确认是否需要在此 Step 添加 MARK 点与 SMT 孔。"
            self._non_set_guard = ToggleOptionRow(f"确认在当前 Step（{ctx.step}）继续添加", checked=False, tooltip="默认仅推荐在 set 中执行",
                                                  on_change=lambda _c: self._update_action_state(), parent=box)
            vbox(StatusBanner(box, msg, "warn"), self._non_set_guard, margins=0, parent=box)
            notice = box
        notice is not None and self._notice_layout.addWidget(notice)
        self._notice_host.setVisible(notice is not None)
        self.btn_ok is not None and self.btn_ok.setVisible(not bool(ctx.error_message))

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._reloading:
            return
        self._reloading = True
        self._set_busy(True, f"正在读取 {step or self._context.step} 板框与图层…")

        def _on_ok(new_ctx: AddMarkSmtContext) -> None:
            self._context = replace(new_ctx, steps=self._context.steps) if (not new_ctx.steps and self._context.steps) else new_ctx
            if self._context.job:
                self.update_header_job(self._context.job)
            self._reloading = False
            self._set_busy(False)
            self._rebuild_notice()
            self.profile_label.setText(self._format_profile())
            self._refresh_preview()

        self.run_async(lambda: self._service.load_context(step) if step else self._service.load_context(),
                       on_success=_on_ok, on_error=lambda exc: (setattr(self, "_reloading", False), self._set_busy(False, f"切换 Step 失败：{exc}")))

    _on_refresh = lambda self: self._reload_context(self.current_step() or None)
    _on_step_changed = lambda self, step: (not (self._busy or self._reloading) and step.strip() and step.strip() != self._context.step) and self._reload_context(step.strip())
    _format_profile = lambda self: (lambda c: f"板框外形：{_fmt_mm(c.profile_width)} × {_fmt_mm(c.profile_height)} mm（X: {_fmt_mm(c.profile_xmin)}..{_fmt_mm(c.profile_xmax)}, Y: {_fmt_mm(c.profile_ymin)}..{_fmt_mm(c.profile_ymax)}）" if c.profile_width > 0 and c.profile_height > 0 else "板框外形：未检测到有效 Profile")(self._context)

    def _build_left_card(self) -> QFrame:
        card, lay = make_card(self)
        self.btn_reset = make_btn("恢复默认", card, variant="ghost", clicked=self._reset_defaults)
        lay.addLayout(hbox(make_label("排布参数", card, role="sectionTitle"), None, self.btn_reset))
        self.edge_side_combo = SegmentedControl((("左右工艺边", "left_right"), ("上下工艺边", "top_bottom")), card)
        if self._initial_edge_side == "top_bottom":
            self.edge_side_combo.setCurrentIndex(1)
        self.edge_side_combo.changed.connect(lambda _v: self._refresh_preview())
        lay.addLayout(form_row(card, "工艺边", self.edge_side_combo))
        self.edge_x_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_X)
        self.edge_y_spin = make_scale_spin(card, low=0.1, high=200.0, step=0.5, decimals=3, default=_DEFAULT_EDGE_Y)
        grid = QGridLayout()
        grid.setSpacing(SPACING.sm)
        for text, spin, col_i in (("距边 X (mm)", self.edge_x_spin, 0), ("距边 Y (mm)", self.edge_y_spin, 2)):
            spin.setToolTip("四角统一按此距边排布（MARK 固定距 SMT 5 mm，右下角防呆 +5 mm）")
            spin.valueChanged.connect(lambda _v: self._refresh_preview())
            grid.addWidget(make_label(text, card, role="secondary"), 0, col_i)
            grid.addWidget(spin, 0, col_i + 1)
        lay.addLayout(grid)
        self.labels_toggle = ToggleOptionRow("添加 SMT / M 字符标注", checked=True, tooltip="写入 t / b 层，不回退 gtl / gbl",
                                             on_change=lambda _c: self._refresh_preview(), parent=card)
        lay.addWidget(self.labels_toggle)
        mcnt = len(self._context.matched_layers)
        self.layer_count_badge = make_label(f"命中 {mcnt} / {len(self._context.targets)}", card, badge="board" if mcnt > 0 else "neutral")
        lay.addLayout(hbox(make_label("目标图层命中一览", card, role="sectionTitle"), None, self.layer_count_badge))
        scroll = QScrollArea(card)
        scroll.setWidgetResizable(True)
        install_smooth_scroll(scroll, step_px=36)
        cont = QWidget()
        vbox(*([self._build_target_row(t, cont) for t in self._context.targets] or [make_label("未检测到可写入的目标图层", cont, role="muted")]),
             None, spacing=6, margins=(0, 0, 2, 0), parent=cont)
        scroll.setWidget(cont)
        lay.addWidget(scroll, 1)
        return card

    def _build_target_row(self, t: MarkSmtLayerTarget, parent: QWidget) -> QFrame:
        detail = f"SMT {t.smt_symbol}" if not t.mark_symbol else f"SMT {t.smt_symbol} · M {t.mark_symbol}"
        dlbl = make_label(detail, parent, role="muted", tooltip=detail)
        dlbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        badge = make_layer_type_badge(_ROLE_FALLBACK_TYPE.get(t.role, ""), parent, layer_name=t.layer_name)
        items = [make_label(t.layer_name, parent, role="mono" if t.exists else "monoSmall")] + ([badge] if badge else []) + [(dlbl, 1), make_label("写入" if t.exists else "缺失跳过", parent, badge="board" if t.exists else "planned")]
        return make_rule_row(parent, *items, margins=(SPACING.sm, 6, SPACING.sm, 6))

    def _build_right_card(self) -> QFrame:
        card, lay = make_card(self)
        self.preview_badge = make_label("就绪", card, badge="board")
        lay.addLayout(hbox(make_label("四角坐标实时预览", card, role="sectionTitle"), None, self.preview_badge))
        self.profile_label = make_label(self._format_profile(), card, role="secondary", wrap=True)
        self.param_error_banner = StatusBanner(card)
        self.param_error_label = self.param_error_banner.label
        lay.addWidget(self.profile_label)
        lay.addWidget(self.param_error_banner)
        scroll = QScrollArea(card)
        scroll.setWidgetResizable(True)
        install_smooth_scroll(scroll, step_px=38)
        host, self._corner_views, citems = QWidget(), [], []
        for _ in range(4):
            cf, cfl = make_card(host, spacing=4, prop="ruleBox")
            cfl.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
            cf.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            nlbl, tlbl, slbl, mlbl = make_label("", cf, role="sectionTitle"), make_label("", cf, badge="neutral"), make_label("", cf, role="mono"), make_label("", cf, role="mono")
            cfl.addLayout(hbox(nlbl, None, tlbl))
            cfl.addWidget(slbl)
            cfl.addWidget(mlbl)
            citems.append(cf)
            self._corner_views.append((nlbl, tlbl, slbl, mlbl))
        sbox, sl = make_card(host, spacing=2, prop="ruleBox")
        sl.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        self.spec_summary = make_label("", sbox, role="secondary", wrap=True)
        sl.addWidget(self.spec_summary)
        vbox(*citems, sbox, None, margins=(0, 0, 2, 0), parent=host)
        scroll.setWidget(host)
        lay.addWidget(scroll, 1)
        return card

    _current_edge_side = lambda self: str(self.edge_side_combo.currentData() or "left_right")
    _build_request = lambda self: AddMarkSmtRequest(
        job=self._context.job, step=self._context.step, edge_side=self._current_edge_side(),
        edge_x_mm=float(self.edge_x_spin.value()), edge_y_mm=float(self.edge_y_spin.value()),
        mark_spacing_mm=_DEFAULT_SPACING, asymmetric_offset_mm=_DEFAULT_ASYM, include_labels=self.labels_toggle.is_checked(),
    )

    def _reset_defaults(self) -> None:
        self.edge_side_combo.setCurrentIndex(0)
        self.edge_x_spin.setValue(_DEFAULT_EDGE_X)
        self.edge_y_spin.setValue(_DEFAULT_EDGE_Y)
        self.labels_toggle.set_checked(True)
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        c = self._context
        corners, err = compute_mark_smt_corners(c.profile_xmin, c.profile_ymin, c.profile_xmax, c.profile_ymax,
                                                edge_side=self._current_edge_side(), edge_x_mm=float(self.edge_x_spin.value()), edge_y_mm=float(self.edge_y_spin.value()))
        self._current_corners, self._param_error = corners, err
        self.param_error_banner.set_banner("danger", err)
        self.preview_badge.setText("参数越界" if err else "4 组已计算")
        repolish(self.preview_badge, badge="danger" if err else "board")
        for idx, (nlbl, tlbl, slbl, mlbl) in enumerate(self._corner_views):
            cn = None if err else corners[idx]
            nlbl.setText("—" if cn is None else f"{cn.label}（{cn.corner}）")
            tlbl.setText("未就绪" if cn is None else (f"防呆 +{_fmt_mm(_DEFAULT_ASYM)} mm" if cn.is_asymmetric else "标准位"))
            repolish(tlbl, badge="mask" if (cn is not None and cn.is_asymmetric) else "neutral")
            slbl.setText("SMT: —" if cn is None else f"SMT  : ({_fmt_mm(cn.smt_x)}, {_fmt_mm(cn.smt_y)}) mm")
            mlbl.setText("MARK: —" if cn is None else f"MARK : ({_fmt_mm(cn.mark_x)}, {_fmt_mm(cn.mark_y)}) mm")
        self.spec_summary.setText(f"当前模式：{'左右工艺边' if self._current_edge_side() == 'left_right' else '上下工艺边'} · {'含 SMT/M 字符' if self.labels_toggle.is_checked() else '不含字符标注'} · 严格匹配 t/b（不回退 gtl/gbl）· 共命中 {len(c.matched_layers)} 层，跳过 {len(c.missing_layers)} 层。")
        self._update_action_state()

    _can_submit = lambda self: (not self._busy and not self._context.error_message and self._context.ready and bool(self._context.matched_layers)
                                and not self._param_error and bool(self._current_corners) and (self._non_set_guard is None or self._non_set_guard.is_checked()))

    def _update_action_state(self) -> None:
        self.btn_ok is not None and self.btn_ok.setEnabled(self._can_submit())
        self.status_label.setText(
            "前置检查未通过，无法执行" if self._context.error_message else
            "参数越界，请调整后重试" if self._param_error else
            f"当前为非 set Step（{self._context.step}），勾选确认后可执行" if (self._non_set_guard and not self._non_set_guard.is_checked()) else ""
        )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_footer(
            busy, "添加 MARK 与 SMT 孔", "写入中…", False, text,
            self.edge_side_combo, self.edge_x_spin, self.edge_y_spin, self.btn_reset,
            self.btn_cancel, self.step_combo, self.btn_refresh, self.labels_toggle, self._non_set_guard,
        )
        self.btn_ok is not None and self.btn_ok.setEnabled(self._can_submit())

    def _on_apply(self) -> None:
        if not self._can_submit():
            return
        req = self._build_request()
        self.exec_service(
            f"正在向 {len(self._context.matched_layers)} 层写入 MARK 点与 SMT 孔…", lambda: self._service.run(req),
            lambda res: (self._set_busy(False, res.message or "完成"),
                         (QMessageBox.information(self, "添加完成", res.message or f"已向 {len(res.written_layers)} 个图层写入 MARK 点与 SMT 孔。"), self.accept()) if res.ok
                         else self.show_error("执行失败", res.message or "添加 MARK 点与 SMT 孔失败。")),
            err_status="写入失败",
        )
