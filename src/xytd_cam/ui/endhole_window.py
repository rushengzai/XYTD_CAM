"""加尾孔前端窗体（默认不选层、选层即时算坐标、一步直接写入钻孔层）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QListWidgetItem, QMessageBox, QWidget

from xytd_cam.modules.endhole import calculate_placements as compute_endhole_placements
from .base_dialog import (
    BaseToolDialog, LayerSelectCard, LayerSelectRow, SegmentedControl, form_row, hbox, make_btn,
    make_card, make_label, make_readonly_list, make_scale_spin, repolish, vbox,
)
from .contracts import EndholeContext, EndholeRequest, EndholeResult, LayerMeta
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app


class _DrillLayerRow(LayerSelectRow):
    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, name, checked, on_click, "endholeDrillRow")
        self.state_label = make_label("", self, badge="monoNeutral")
        self.layout().addWidget(self.state_label)
        self._refresh()

    def _refresh(self) -> None:
        super()._refresh()
        self.state_label.setText("目标层" if self._checked else "")


class EndholeWindow(BaseToolDialog):
    def __init__(self, service: Any, context: Optional[EndholeContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("加尾孔", parent, version=module_version("endhole"))
        self._service, self._context = service, context
        self._layers: List[LayerMeta] = [i for i in context.layers if i.layer_type.lower() == "drill"]
        self._selected_layer, self._layer_rows, self._tool_sizes = "", {}, ()
        self._tool_cache: Dict[Tuple[str, str, str], Tuple[float, ...]] = {(context.job, context.step, n): s for n, s in context.tools_by_layer}

        header, self.step_combo = self._build_header_card("加尾孔", "", context.job, step=context.step, steps=context.steps,
                                                          on_step_changed=lambda _s="": self._reload_tools(), on_refresh=self._on_refresh)
        vbox(header, (hbox((self._build_left_card(), 5), (self._build_right_card(), 4), spacing=SPACING.md), 1),
             self._build_footer("添加尾孔", on_ok=self._on_apply), spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._refresh_preview_list()
        self.finish_tool(self._on_apply, 760, 560, min_w=640, min_h=480)

    def _build_left_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(self, "目标钻孔层")
        lay = card.layout()
        self.layer_count_badge, self.layer_list = card.count, card.layers
        self.layer_hint = make_label("点选一个 DRILL 钻孔层（单选，仅显示钻孔属性层）", card, role="muted")
        card.insert_hint(self.layer_hint)
        self.layer_list.setMaximumHeight(132)
        self._rebuild_layer_list()
        self.tool_count_badge = make_label("未选层", card, badge="count")
        lay.addLayout(hbox(make_label("尾孔刀径与坐标列表", card, role="sectionTitle"), None, (self.tool_count_badge, 0, Qt.AlignVCenter)))
        self.preview_list = make_readonly_list(card, horizontal_off=False)
        self.empty_label = make_label("请在上方选择目标钻孔层", card, role="muted")
        self.empty_label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.preview_list, 1)
        lay.addWidget(self.empty_label, 1)
        return card

    def _build_right_card(self) -> QFrame:
        card, lay = make_card(self)
        self.btn_reset = make_btn("恢复默认", card, variant="ghost", clicked=self._reset_defaults, tooltip="重置为起始 (20, -10) mm、净距 1.0 mm、水平向右")
        lay.addLayout(hbox(make_label("排布参数", card, role="sectionTitle"), None, self.btn_reset))
        self.x_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=20.0)
        self.y_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=-10.0)
        self.gap_spin = make_scale_spin(card, low=0.1, high=50.0, step=0.5, decimals=3, default=1.0)
        for lbl, spin in (("起始 X (mm)", self.x_spin), ("起始 Y (mm)", self.y_spin), ("孔边净距 (mm)", self.gap_spin)):
            spin.valueChanged.connect(lambda _v: self._refresh_preview_list())
            lay.addLayout(form_row(card, lbl, spin))
        self.dir_combo = SegmentedControl((("水平向右", "horizontal"), ("垂直向上", "vertical")), card)
        self.dir_combo.changed.connect(lambda _v: self._refresh_preview_list())
        lay.addLayout(form_row(card, "排布方向", self.dir_combo))
        sbox, sl = make_card(card, margin=SPACING.sm, prop="ruleBox")
        self.span_label = make_label("", sbox, role="secondary", wrap=True)
        sl.addWidget(self.span_label)
        lay.addWidget(sbox)
        lay.addStretch(1)
        return card

    def _rebuild_layer_list(self) -> None:
        if self._selected_layer not in {i.name for i in self._layers}:
            self._selected_layer = ""
        self._layer_rows = self._layer_card.populate(self._layers, lambda i: _DrillLayerRow(i.name, i.name == self._selected_layer, self._on_select_layer, self.layer_list))
        self.layer_count_badge.setText(f"DRILL {len(self._layers)} 层")
        self.layer_hint.setText("点选一个 DRILL 钻孔层（单选，仅显示钻孔属性层）" if self._layers else "当前工单无 DRILL 钻孔层（层属性 drill）")

    def _on_select_layer(self, name: str) -> None:
        if not self._busy and self._selected_layer != name:
            self._selected_layer = name
            for ln, row in self._layer_rows.items():
                row.set_checked(ln == name)
            self._reload_tools()

    _current_layer = lambda self: self._selected_layer.strip()
    _build_request = lambda self: EndholeRequest(self._context.job, self.current_step(), self._current_layer(), float(self.x_spin.value()), float(self.y_spin.value()), float(self.gap_spin.value()), str(self.dir_combo.currentData() or "horizontal"))

    def _reset_defaults(self) -> None:
        self.x_spin.setValue(20.0)
        self.y_spin.setValue(-10.0)
        self.gap_spin.setValue(1.0)
        self.dir_combo.setCurrentIndex(0)
        self._refresh_preview_list()

    def _on_refresh(self) -> None:
        if self._busy:
            return
        prev_job, prev_step = self._context.job, self.current_step()

        def _on_ok(ctx: EndholeContext) -> None:
            self._context = ctx
            self._layers = [i for i in ctx.layers if i.layer_type.lower() == "drill"]
            self._tool_cache = {(ctx.job, ctx.step, n): s for n, s in ctx.tools_by_layer}
            self.update_header_job(ctx.job)
            target = {n.strip().lower(): n.strip() for n in ctx.steps if n.strip()}.get(prev_step.lower(), ctx.step) if (prev_job and prev_job.strip().lower() == ctx.job.strip().lower()) else ctx.step
            self.sync_step_combo(self.step_combo, ctx.steps, target)
            self._rebuild_layer_list()
            self._set_busy(False, f"已刷新：{ctx.job.upper()} / {self.current_step()}（{len(self._layers)} 个钻孔层）")
            if self._selected_layer:
                self._reload_tools(force=True)
            else:
                self._tool_sizes = ()
                self._refresh_preview_list()

        self.exec_service("正在从 Genesis 刷新工单与钻孔层…", self._service.load_context, _on_ok, err_title="刷新失败", err_status="刷新失败")

    def _reload_tools(self, *, force: bool = False) -> None:
        if self._busy:
            return
        step, layer = self.current_step(), self._current_layer()
        if not step or not layer:
            self._tool_sizes = ()
            self.status_label.setText("请先选择目标钻孔层")
            self._refresh_preview_list()
            return
        job, key = self._context.job, (self._context.job, step, layer)
        if not force and key in self._tool_cache:
            self._tool_sizes = self._tool_cache[key]
            self.status_label.setText(f"已加载 {layer} · {len(self._tool_sizes)} 把刀")
            self._refresh_preview_list()
            return
        self._tool_cache.pop(key, None)
        self._set_busy(True, f"正在读取 {layer} 刀径…")
        self.run_async(
            lambda: self._service.load_tools(job, step, layer),
            on_success=lambda tools: (setattr(self, "_tool_sizes", tuple(tools)), self._tool_cache.__setitem__(key, tuple(tools)), self._set_busy(False, f"已加载 {layer} · {len(self._tool_sizes)} 把刀"), self._refresh_preview_list()),
            on_error=lambda exc: (setattr(self, "_tool_sizes", ()), self._set_busy(False, f"读取刀径失败：{exc}"), self._refresh_preview_list()),
        )

    def _refresh_preview_list(self) -> None:
        layer = self._current_layer()
        pl = compute_endhole_placements(self._tool_sizes, start_x=float(self.x_spin.value()), start_y=float(self.y_spin.value()),
                                        gap_mm=float(self.gap_spin.value()), direction=str(self.dir_combo.currentData() or "horizontal"))
        self.preview_list.clear()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(bool(layer) and bool(pl) and not self._busy)
        if not layer:
            self.tool_count_badge.setText("未选层")
            repolish(self.tool_count_badge, badge="count")
            self.preview_list.setVisible(False)
            self.empty_label.setText("请在上方选择目标钻孔层")
            self.empty_label.setVisible(True)
            self.span_label.setText("选择钻孔层后自动计算每把刀的尾孔坐标。")
            return
        self.tool_count_badge.setText(f"共 {len(pl)} 把刀")
        repolish(self.tool_count_badge, badge="countActive" if pl else "count")
        self.preview_list.setVisible(bool(pl))
        self.empty_label.setVisible(not pl)
        if not pl:
            self.empty_label.setText(f"图层 {layer} 未检测到有效钻孔刀径")
            self.span_label.setText("当前钻孔层无有效刀径，无法添加尾孔。")
            return
        for idx, p in enumerate(pl, 1):
            rw = QFrame(self.preview_list)
            num = make_label(f"#{idx}", rw, role="monoSmall")
            num.setFixedWidth(28)
            hbox(num, (make_label(f"{p.symbol} ({p.diameter_um / 1000.0:.3f}mm)", rw, role="mono"), 1),
                 (make_label(f"X={p.x:g}, Y={p.y:g}", rw, badge="monoNeutral"), 0, Qt.AlignVCenter), margins=(SPACING.sm, 5, SPACING.sm, 5), parent=rw)
            item = QListWidgetItem(self.preview_list)
            item.setSizeHint(rw.sizeHint())
            self.preview_list.setItemWidget(item, rw)
        span = abs(pl[-1].x - pl[0].x) if self.dir_combo.currentData() == "horizontal" else abs(pl[-1].y - pl[0].y)
        self.span_label.setText(f"首孔 ({pl[0].x:g}, {pl[0].y:g}) → 末孔 ({pl[-1].x:g}, {pl[-1].y:g})，中心跨度 {span:.3f} mm。")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_footer(
            busy, "添加尾孔", "写入中…", (not busy) and bool(self._current_layer()) and bool(self._tool_sizes), text,
            self._layer_card, self.x_spin, self.y_spin, self.gap_spin, self.dir_combo, self.btn_reset, self.step_combo, self.btn_refresh, self.btn_cancel,
        )

    def _on_apply(self) -> None:
        req = self._build_request()
        if self._busy or not req.drill_layer or not self._tool_sizes:
            return

        def _on_ok(res: EndholeResult) -> None:
            self._set_busy(False, res.message or "完成")
            if not res.ok:
                self.show_error("写入失败", res.message or "尾孔写入失败。")
                return
            QMessageBox.information(self, "添加尾孔完成", f"已向 {res.drill_layer} 写入 {len(res.placements)} 颗尾孔。")
            self.accept()

        self.exec_service(f"正在向 {req.drill_layer} 写入尾孔…", lambda: self._service.apply(req), _on_ok, err_title="写入失败", err_status="写入失败")
