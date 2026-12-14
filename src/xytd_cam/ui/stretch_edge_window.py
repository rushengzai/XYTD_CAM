"""批量拉边前端窗体（支持自动贴边与手动指定边，对齐 Profile 或参考层边缘）。"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from PyQt5.QtWidgets import QComboBox, QDoubleSpinBox, QFrame, QMessageBox, QPushButton, QWidget

from .base_dialog import (
    BaseToolDialog, SegmentedControl, StatusBanner, form_row, hbox, make_btn, make_card, make_label,
    make_scale_spin, repolish, vbox,
)
from .contracts import StretchEdgeContext, StretchEdgeRequest, StretchEdgeResult
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

_EDGE_BUTTONS: Tuple[Tuple[str, str], ...] = (("top", "上"), ("bottom", "下"), ("left", "左"), ("right", "右"))
_REF_OPTIONS: Tuple[Tuple[str, str], ...] = (("profile", "Profile（板外形）"), ("layer", "指定参考层图形边缘"), ("none", "无基准（固定增量推拉）"))


def _make_mm_spin(parent: Optional[QWidget], *, low: float, high: float, default: float, step: float = 0.05) -> QDoubleSpinBox:
    s = make_scale_spin(parent, low=low, high=high, step=step, decimals=3, default=default)
    s.setSuffix(" mm")
    return s


class StretchEdgeWindow(BaseToolDialog):
    def __init__(self, service: Any, context: Optional[StretchEdgeContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("批量拉边", parent, version=module_version("stretch_edge"))
        self._service, self._context = service, context
        self._mode, self._direction, self._selected_edges, self._syncing_step = "auto_near", "out", ["left"], False
        self._edge_btns: Dict[str, QPushButton] = {}

        header, self.step_combo = self._build_header_card("批量拉边", "", context.job, step=context.step, steps=context.steps,
                                                          on_step_changed=self._on_step_changed, on_refresh=lambda: self._reload_context(self.current_step() or None))
        vbox(header, self._build_status_card(), self._build_params_card(), self._build_footer("执行拉边", on_ok=self._on_confirm),
             spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._apply_context(context)
        self._sync_mode_ui()
        self.finish_tool(self._on_confirm, 560, min_w=500, auto_height=True)

    def _build_status_card(self) -> QFrame:
        card, lay = make_card(self)
        self.work_layer_badge = make_label("", card, badge="brand")
        self.box_count_badge = make_label("", card, badge="neutral")
        self.profile_badge = make_label("", card, badge="neutral")
        self.alert_frame = StatusBanner(card)
        self.alert_label = self.alert_frame.label
        lay.addLayout(hbox(make_label("工作层", card), self.work_layer_badge, self.box_count_badge, self.profile_badge, None, spacing=SPACING.md))
        lay.addWidget(self.alert_frame)
        return card

    def _build_params_card(self) -> QFrame:
        card, lay = make_card(self, spacing=SPACING.md)
        self.mode_control = SegmentedControl((("自动贴边", "auto_near"), ("手动指定边", "manual_edges")), card)
        self.mode_control.changed.connect(lambda v: self._set_mode(str(v)))
        self.btn_mode_auto, self.btn_mode_manual = self.mode_control._buttons

        self.threshold_row_widget = QWidget(card)
        self.threshold_spin = _make_mm_spin(self.threshold_row_widget, low=0.05, high=50.0, default=1.0, step=0.1)
        self.threshold_spin.setToolTip("仅拉距离参考边 ≤ 此值且无相邻框遮挡的边")
        tr = form_row(self.threshold_row_widget, "贴边范围", self.threshold_spin, label_width=72, role="")
        tr.setContentsMargins(0, 0, 0, 0)
        self.threshold_row_widget.setLayout(tr)

        self.edges_row_widget = QWidget(card)
        elbl = make_label("目标边", self.edges_row_widget)
        elbl.setFixedWidth(72)
        ebtns = []
        for key, text in _EDGE_BUTTONS:
            b = make_btn(text, self.edges_row_widget, variant="choice", clicked=lambda _c=False, k=key: self._toggle_edge(k))
            self._edge_btns[key] = b
            ebtns.append((b, 1))
        hbox(elbl, *ebtns, margins=0, parent=self.edges_row_widget)

        self.ref_type_combo, self.ref_layer_combo = QComboBox(card), QComboBox(card)
        for key, lbl in _REF_OPTIONS:
            self.ref_type_combo.addItem(lbl, key)
        self.ref_type_combo.currentIndexChanged.connect(self._on_ref_type_changed)
        self.ref_layer_combo.setMinimumWidth(120)
        self.ref_layer_combo.currentIndexChanged.connect(self._update_action_state)

        self.dir_control = SegmentedControl((("向外", "out"), ("向内", "in")), card)
        self.dir_control.changed.connect(lambda v: self._set_direction(str(v)))
        self.btn_dir_out, self.btn_dir_in = self.dir_control._buttons
        self.offset_spin = _make_mm_spin(card, low=0.0, high=100.0, default=0.3, step=0.05)
        self.offset_spin.valueChanged.connect(self._update_action_state)
        drow = form_row(card, "目标位置", self.dir_control, self.offset_spin, label_width=72, role="sectionTitle", stretches=(0, 1))
        self.offset_title_lbl = drow.itemAt(0).widget()  # type: ignore[assignment]
        for it in (form_row(card, "拉伸模式", self.mode_control, label_width=72, role="sectionTitle"),
                   self.threshold_row_widget, self.edges_row_widget,
                   form_row(card, "参考对象", self.ref_type_combo, self.ref_layer_combo, label_width=72, role="sectionTitle", stretches=(1, 0)), drow):
            (lay.addLayout if hasattr(it, "addWidget") else lay.addWidget)(it)
        return card

    def _apply_context(self, ctx: StretchEdgeContext) -> None:
        self._context = ctx
        self.work_layer_badge.setText(ctx.work_layer or "未检测")
        self.box_count_badge.setText(f"已选 {ctx.selected_box_count} 个闭合框")
        ptxt, pbadge = (
            ("Profile 实时轮廓", "board") if ctx.profile_source == "live_profile" and ctx.profile_available else
            ("Profile 异形轮廓", "board") if ctx.profile_source == "disk_profile" and ctx.profile_available else
            ("Profile 矩形回退", "mask") if ctx.profile_available else ("无 Profile", "neutral")
        )
        self.profile_badge.setText(ptxt)
        repolish(self.profile_badge, badge=pbadge)
        cur_ref, names = self.ref_layer_combo.currentText().strip(), [l.name for l in ctx.layers]
        self.sync_step_combo(self.ref_layer_combo, names, cur_ref if cur_ref in names else ("gko" if "gko" in names else ""))
        self.alert_frame.set_banner("danger" if ctx.error_message else "warn", ctx.error_message or ctx.warning_message or "")
        self._update_action_state()

    _current_ref_type = lambda self: str(self.ref_type_combo.currentData() or "profile")
    _set_mode = lambda self, mode: (not self._busy and self._mode != mode) and (setattr(self, "_mode", mode), mode == "auto_near" and self._current_ref_type() == "none" and self.ref_type_combo.setCurrentIndex(0), self._sync_mode_ui())
    _toggle_edge = lambda self, key: (not self._busy) and ((self._selected_edges.remove if key in self._selected_edges else self._selected_edges.append)(key), self._sync_mode_ui())
    _set_direction = lambda self, d: (not self._busy) and (setattr(self, "_direction", d), self._sync_mode_ui())
    _on_ref_type_changed = lambda self: (self._current_ref_type() == "none" and self._mode == "auto_near" and setattr(self, "_mode", "manual_edges"), self._sync_mode_ui())

    def _sync_mode_ui(self) -> None:
        is_auto, rt = self._mode == "auto_near", self._current_ref_type()
        self.mode_control.setCurrentData(self._mode, emit_signal=False)
        self.threshold_row_widget.setVisible(is_auto)
        self.edges_row_widget.setVisible(not is_auto)
        for key, btn in self._edge_btns.items():
            repolish(btn, variant="choice", active="true" if key in self._selected_edges else "false")
        self.ref_layer_combo.setVisible(rt == "layer")
        self.offset_title_lbl.setText("推拉增量" if rt == "none" else "目标位置")
        self.dir_control.setItemText(0, "向外扩" if rt == "none" else "向外")
        self.dir_control.setItemText(1, "向内缩" if rt == "none" else "向内")
        self.dir_control.setCurrentData(self._direction, emit_signal=False)
        self._update_action_state()

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._syncing_step:
            return
        prev_step, self._syncing_step = self._context.step, True
        self._set_busy(True, f"正在读取 {step or prev_step} 选中线框…")

        def _on_ok(ctx: StretchEdgeContext) -> None:
            self._syncing_step = False
            self._set_busy(False)
            self._apply_context(ctx)
            if ctx.job:
                self.update_header_job(ctx.job)

        def _on_err(exc: Exception) -> None:
            self._syncing_step = False
            self._set_busy(False, "刷新失败")
            self.show_error("读取选区失败", str(exc))
            if self.step_combo is not None and prev_step:
                self.sync_step_combo(self.step_combo, self._context.steps, prev_step)
            self._update_action_state()

        self.run_async(lambda: self._service.load_context(step=step) if step else self._service.load_context(), on_success=_on_ok, on_error=_on_err)

    _on_step_changed = lambda self, step: (not (self._busy or self._syncing_step) and step.strip() and step.strip() != self._context.step) and self._reload_context(step.strip())
    _build_request = lambda self: (lambda rt: StretchEdgeRequest(
        job=self._context.job, step=self.current_step(), work_layer=self._context.work_layer, mode=self._mode,
        ref_type=rt, ref_layer=self.ref_layer_combo.currentText().strip() if rt == "layer" else "",
        direction=self._direction, offset_mm=round(self.offset_spin.value(), 6), near_threshold_mm=round(self.threshold_spin.value(), 6),
        edges=tuple(k for k, _ in _EDGE_BUTTONS if k in self._selected_edges) if self._mode == "manual_edges" else (),
    ))(self._current_ref_type())

    def _update_action_state(self) -> None:
        if self._busy or self.btn_ok is None:
            return
        rt = self._current_ref_type()
        reason = (
            (self._context.error_message or "请先在当前工作层框选闭合线框") if not (self._context.ready and self._context.selected_box_count > 0) else
            "请至少勾选一条目标边" if (self._mode == "manual_edges" and not self._selected_edges) else
            "请选择参考图层" if (rt == "layer" and not self.ref_layer_combo.currentText().strip()) else
            "当前 STEP 缺少可用 Profile" if (rt == "profile" and not self._context.profile_available) else
            "无基准模式下推拉增量须大于 0" if (rt == "none" and self.offset_spin.value() <= 0) else ""
        )
        self.btn_ok.setEnabled(not reason)
        self.status_label.setText(reason)

    _set_busy = lambda self, busy, status_text="": self.set_busy_footer(
        busy, "执行拉边", "执行中…", not busy, status_text, self.mode_control, self.threshold_spin, self.ref_type_combo,
        self.ref_layer_combo, self.dir_control, self.offset_spin, self.btn_cancel, *self._edge_btns.values(), self.step_combo, self.btn_refresh,
    )

    def _on_confirm(self) -> None:
        if self._busy or self.btn_ok is None or not self.btn_ok.isEnabled():
            return
        req = self._build_request()
        self._set_busy(True, f"正在拉伸 {req.work_layer}（{self._context.selected_box_count} 个闭合框）…")
        self.run_async(
            lambda: self._service.run(req),
            on_success=lambda res: (self._set_busy(False, res.message or "完成"),
                                    (QMessageBox.information(self, "执行完成", res.message or "批量拉边完成。"), self.accept()) if res.ok
                                    else (self.show_error("执行失败", res.message or "批量拉边失败。"), self._update_action_state())),
            on_error=lambda exc: (self._set_busy(False, "执行失败"), self.show_error("执行失败", str(exc)), self._update_action_state()),
        )
