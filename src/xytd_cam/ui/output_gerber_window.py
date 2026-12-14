"""输出 GBR 前端窗体（默认 0 选中、涨缩所见即所得、逐层镜像与正/负片）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtWidgets import QComboBox, QLineEdit, QWidget

from xytd_cam.modules.output_gerber import build_gerber_output_suffix, format_netlist_mismatch_lines, is_scale_active
from .base_dialog import (
    BaseToolDialog, LayerSelectRow, ToggleOptionRow, form_row, hbox, is_solder_mask_layer,
    make_btn, make_card, make_label, make_layer_type_badge, make_scale_spin, repolish, vbox,
)
from .contracts import GerberLayerOption, LayerMeta, OutputGerberContext, OutputGerberRequest, OutputGerberResult
from .export_widgets import OutputDirCard
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

_MAX_DIALOG_MISMATCH_LINES = 16
COMMON_SCALE_X, COMMON_SCALE_Y = 0.9998, 0.9995
COMMON_SCALE_LABEL = f"常用 {COMMON_SCALE_X:.4f}/{COMMON_SCALE_Y:.4f}"


def _format_netlist_block_detail(result: OutputGerberResult) -> str:
    rep = result.netlist_report
    if rep is None:
        return result.message or "网络检测未通过，已阻止 GBR 导出。"
    lines = [
        f"比对范围：{rep.ref_step} (cur) ↔ {rep.target_step} (cur)  ｜  短路 {rep.short_count} 处 · 开路 {rep.broken_count} 处",
        "已在 Genesis 打开 Netlist Compare 高亮视图，请直接在 Genesis 查看具体位置；本次未输出任何 GBR 文件。"
        if rep.genesis_page_opened else "本次未输出任何 GBR 文件，请在 Genesis 打开 Netlist Compare 定位具体位置。",
    ]
    ms = format_netlist_mismatch_lines(rep)
    if ms:
        lines.extend(("", *ms[:_MAX_DIALOG_MISMATCH_LINES]))
        if len(ms) > _MAX_DIALOG_MISMATCH_LINES:
            lines.append(f"… 其余 {len(ms) - _MAX_DIALOG_MISMATCH_LINES} 处请在 Genesis 比对视图中查看。")
    return "\n".join(lines)


class _GerberLayerRow(LayerSelectRow):
    def __init__(self, layer: LayerMeta, checked: bool, option: GerberLayerOption, custom: bool,
                 on_select, on_mirror, on_polarity, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, layer.name, checked, on_select, "gbrRow")
        self.layer, self._option, self._has_custom_scale = layer, option, custom
        self._scale_badge = make_label("", self, badge="brand")
        badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        self._mirror_btn = make_btn("", self, variant="inlineChip", tooltip="点击切换正向 / 镜像输出", clicked=lambda: on_mirror(self.layer.name))
        self._polarity_btn = make_btn("", self, variant="inlineChip", tooltip="点击切换正片 / 负片", clicked=lambda: on_polarity(self.layer.name))
        for w in (self._scale_badge, badge, self._mirror_btn, self._polarity_btn):
            if w is not None:
                self.layout().addWidget(w)
        self._refresh()

    def set_state(self, checked: bool, option: GerberLayerOption, custom: bool) -> None:
        self._checked, self._option, self._has_custom_scale = checked, option, custom
        self._refresh()

    def _refresh(self) -> None:
        super()._refresh()
        self._scale_badge.setVisible(self._has_custom_scale)
        if self._has_custom_scale:
            self._scale_badge.setText(f"{self._option.x_scale:.4f}/{self._option.y_scale:.4f}")
        self._mirror_btn.setText("镜像" if self._option.mirror else "正向")
        repolish(self._mirror_btn, chipTone="purple" if self._option.mirror else "neutral")
        neg = self._option.polarity == "negative"
        self._polarity_btn.setText("负片" if neg else "正片")
        repolish(self._polarity_btn, chipTone="warn" if neg else "neutral")


class OutputGerberWindow(BaseToolDialog):
    def __init__(self, service: Any, context: Optional[OutputGerberContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("输出 GBR", parent, version=module_version("output_gerber"))
        self._service, self._context = service, context
        self._layers: List[LayerMeta] = list(context.layers)
        self._selected: Set[str] = set()
        self._options: Dict[str, GerberLayerOption] = {l.name: GerberLayerOption(l.name) for l in self._layers}
        self._custom_scaled: Set[str] = set()
        self._rows: Dict[str, _GerberLayerRow] = {}
        self._prefix_touched = False

        header, self.step_combo = self._build_header_card("输出 GBR", "Gerber 274X · mm", context.job, step=context.step, steps=context.steps, on_step_changed=self._on_step_changed)
        left = self.bind_layer_card("导出图层", (
            ("线路", lambda: self._apply_selection(lambda l: l.context.lower() == "board" and l.layer_type.lower() in {"signal", "power_ground", "mixed"})),
            ("阻焊", lambda: self._apply_selection(is_solder_mask_layer)),
            ("板层", lambda: self._apply_selection(lambda l: l.context.lower() == "board")),
            ("清空", lambda: self._apply_selection(lambda _l: False)),
        ), empty="未匹配到符合条件的图层", search=True)
        vbox(header, (hbox((left, 6), (self._build_right_panel(), 4), spacing=SPACING.md), 1),
             self._build_result_banner(), self._build_footer("导出 GBR", on_ok=self._on_export), spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._rebuild_layer_list()
        self.finish_tool(self._on_export, 860, 648, min_w=720, min_h=540)

    def _build_right_panel(self) -> QWidget:
        panel = QWidget(self)
        self.dir_card = OutputDirCard(self._context.default_output_dir, title="GBR 输出目录", parent=panel, job=self._context.job, enable_auto_sort=True, on_changed=self.hide_result_banner)
        opt_card, opt_l = make_card(panel)
        self.prefix_input = QLineEdit(self._context.default_prefix, opt_card)
        self.prefix_input.setPlaceholderText("pnl 默认 料号-，edit 默认空")
        self.prefix_input.textEdited.connect(lambda _t: setattr(self, "_prefix_touched", True))
        self.prefix_input.textChanged.connect(lambda _t: self.hide_result_banner())
        self.suffix_input = QLineEdit(".gbr", opt_card)
        self.suffix_input.textChanged.connect(self._on_param_changed)
        self.x_scale_spin, self.y_scale_spin = make_scale_spin(opt_card), make_scale_spin(opt_card)
        for s in (self.x_scale_spin, self.y_scale_spin):
            s.valueChanged.connect(self._on_param_changed)
        self.scale_preview_label = make_label("", opt_card, badge="brand", wrap=True, tooltip="非 1:1 涨缩时将自动附加万分比后缀；单层固定涨缩按各自涨缩生成后缀")
        self.btn_pin_scale = make_btn("固定到已选层", opt_card, clicked=self._pin_scale_to_selected, tooltip="导出时默认应用上方涨缩；需单层差异涨缩时可勾选后点此固定")
        self.btn_common_scale = make_btn(COMMON_SCALE_LABEL, opt_card, clicked=self._apply_common_scale, tooltip=f"一键填入现场常用涨缩 X={COMMON_SCALE_X:.4f} / Y={COMMON_SCALE_Y:.4f}")
        self.btn_reset_scale = make_btn("重置 1.0", opt_card, variant="ghost", clicked=self._reset_scale)
        for it in (make_label("命名与涨缩设置", opt_card, role="sectionTitle"), form_row(opt_card, "文件前缀", self.prefix_input),
                   form_row(opt_card, "文件后缀", self.suffix_input),
                   form_row(opt_card, "X 涨缩", self.x_scale_spin, make_label("Y 涨缩", opt_card, role="secondary"), self.y_scale_spin, spacing=6, stretches=(1, 0, 1)),
                   self.scale_preview_label, hbox((self.btn_pin_scale, 1), (self.btn_common_scale, 1), self.btn_reset_scale, spacing=6)):
            (opt_l.addLayout if hasattr(it, "addWidget") else opt_l.addWidget)(it)
        self._refresh_scale_preview()

        nl_card, nl_l = make_card(panel)
        nl_l.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.md)
        self.netlist_toggle = ToggleOptionRow("导出前网络检测", checked=True, parent=nl_card, on_change=self._on_netlist_toggle_changed,
                                              tooltip="开启后每次导出 GBR 前先比对参考与目标 Step 的 cur 网络表，检出短路或开路时阻断导出并在 Genesis 高亮定位")
        self.netlist_ref_combo, self.netlist_cur_combo = QComboBox(nl_card), QComboBox(nl_card)
        steps = tuple(self._context.steps) or ((self._context.step,) if self._context.step else ())
        for combo, pref in ((self.netlist_ref_combo, "orig"), (self.netlist_cur_combo, "edit")):
            combo.setMinimumWidth(84)
            matched = next((n for n in steps if n.strip().lower() == pref), "")
            if not matched:
                combo.addItem("")
            combo.addItems(list(steps))
            combo.setCurrentText(matched)
            combo.currentTextChanged.connect(lambda _t: self._on_netlist_toggle_changed(True))
        self.netlist_hint_label = make_label("", nl_card, wrap=True)
        self.netlist_hint_label.setProperty("bannerTone", "warn")
        self.netlist_hint_label.setVisible(False)
        nl_l.addWidget(self.netlist_toggle)
        nl_l.addLayout(form_row(nl_card, "参考", self.netlist_ref_combo, make_label("↔", nl_card, role="muted"),
                                make_label("目标", nl_card, role="secondary"), self.netlist_cur_combo, spacing=6, stretches=(1, 0, 0, 1)))
        nl_l.addWidget(self.netlist_hint_label)
        self._refresh_netlist_controls()
        vbox(self.dir_card, opt_card, nl_card, None, spacing=SPACING.md, margins=0, parent=panel)
        return panel

    _on_netlist_toggle_changed = lambda self, _checked: (self.hide_result_banner(), self._refresh_netlist_controls())

    def _refresh_netlist_controls(self) -> None:
        on = self.netlist_toggle.is_checked()
        for c in (self.netlist_ref_combo, self.netlist_cur_combo):
            c.setEnabled(on and not self._busy)
        if not on:
            return self.netlist_hint_label.setVisible(False)
        ref, cur = self.netlist_ref_combo.currentText().strip(), self.netlist_cur_combo.currentText().strip()
        hint = ("未检测到 orig / edit，请手动选择比对 Step 或关闭检测" if not ref and not cur else
                "未检测到 orig，请手动选择参考 Step 或关闭检测" if not ref else
                "未检测到 edit，请手动选择目标 Step 或关闭检测" if not cur else
                "参考与目标 Step 不能相同" if ref == cur else "")
        self.netlist_hint_label.setText(hint)
        self.netlist_hint_label.setVisible(bool(hint))

    _on_param_changed = lambda self, *_a: (self.hide_result_banner(), self._refresh_scale_preview())
    _on_step_changed = lambda self, step: (self.hide_result_banner(), (not self._prefix_touched) and self.prefix_input.setText(f"{self._context.job.upper()}-" if step.strip().lower() == "pnl" else ""))

    def _rebuild_layer_list(self) -> None:
        self._rows = self._layer_card.populate(self._layers, lambda l: _GerberLayerRow(
            l, l.name in self._selected, self._options[l.name], l.name in self._custom_scaled,
            self._toggle_select, self._toggle_mirror, self._toggle_polarity, self.layer_list))
        self._update_count()

    _refresh_row = lambda self, name: self._rows.get(name) and self._rows[name].set_state(name in self._selected, self._options[name], name in self._custom_scaled)
    _mutate_option = lambda self, name, fn: (not self._busy) and (self.hide_result_banner(), self._options.__setitem__(name, fn(self._options[name])), self._refresh_row(name))

    _toggle_select = lambda self, name: self.toggle_layer_item(name, self._rows, hide_result=True)
    _toggle_mirror = lambda self, name: self._mutate_option(name, lambda c: GerberLayerOption(c.name, not c.mirror, c.polarity, c.x_scale, c.y_scale, c.angle))
    _toggle_polarity = lambda self, name: self._mutate_option(name, lambda c: GerberLayerOption(c.name, c.mirror, "negative" if c.polarity == "positive" else "positive", c.x_scale, c.y_scale, c.angle))

    def _set_layers_scale(self, targets, sx: float, sy: float, *, custom: bool) -> None:
        for n in targets:
            c = self._options[n]
            self._options[n] = GerberLayerOption(c.name, c.mirror, c.polarity, sx, sy, c.angle)
            (self._custom_scaled.add if custom else self._custom_scaled.discard)(n)
            self._refresh_row(n)

    def _pin_scale_to_selected(self) -> None:
        if self._busy or not self._selected:
            return
        sx, sy = round(float(self.x_scale_spin.value()), 4), round(float(self.y_scale_spin.value()), 4)
        self._set_layers_scale(self._selected, sx, sy, custom=abs(sx - 1.0) > 1e-6 or abs(sy - 1.0) > 1e-6)
        self.status_label.setText(f"已为 {len(self._selected)} 层固定涨缩 X={sx:.4f} / Y={sy:.4f}")

    def _refresh_scale_preview(self) -> None:
        sx, sy = float(self.x_scale_spin.value()), float(self.y_scale_spin.value())
        active = is_scale_active(sx, sy)
        self.scale_preview_label.setVisible(active)
        self.scale_preview_label.setText(f"后缀 {build_gerber_output_suffix(sx, sy, self.suffix_input.text())}" if active else "")

    def _reset_scale(self) -> None:
        if not self._busy:
            self.x_scale_spin.setValue(1.0)
            self.y_scale_spin.setValue(1.0)
            self._set_layers_scale(list(self._selected or self._custom_scaled), 1.0, 1.0, custom=False)
            self.status_label.setText("涨缩已重置为 1.0000")

    def _apply_common_scale(self) -> None:
        if self._busy:
            return
        sx, sy = round(COMMON_SCALE_X, 4), round(COMMON_SCALE_Y, 4)
        for s, v in ((self.x_scale_spin, sx), (self.y_scale_spin, sy)):
            s.blockSignals(True)
            s.setValue(v)
            s.blockSignals(False)
        self.hide_result_banner()
        self._refresh_scale_preview()
        self._set_layers_scale(list(self._selected or self._custom_scaled), sx, sy, custom=True)
        self.status_label.setText(f"已填入常用涨缩 X={sx:.4f} / Y={sy:.4f}")

    _apply_selection = lambda self, pred: self.apply_layer_selection(self._layers, pred, self._rows, hide_result=True)

    def get_selected_options(self) -> Tuple[GerberLayerOption, ...]:
        gsx, gsy = round(float(self.x_scale_spin.value()), 4), round(float(self.y_scale_spin.value()), 4)
        return tuple(self._options[l.name] if l.name in self._custom_scaled else GerberLayerOption(
            l.name, self._options[l.name].mirror, self._options[l.name].polarity, gsx, gsy, self._options[l.name].angle
        ) for l in self._layers if l.name in self._selected)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_footer(
            busy, "导出 GBR", "执行中…", (not busy) and bool(self._selected), text,
            self.dir_card, self._layer_card, self.prefix_input, self.suffix_input, self.x_scale_spin, self.y_scale_spin,
            self.btn_pin_scale, self.btn_common_scale, self.btn_reset_scale, self.netlist_toggle, self.step_combo, self.btn_cancel,
            default_busy_status="正在导出…",
        )
        self._refresh_netlist_controls()

    def _on_export(self) -> None:
        selected = self.get_selected_options()
        if self._busy or not selected:
            return
        out_dir = self.require_output_dir("请先选择料号文件夹或 GBR 输出目录。")
        if not out_dir:
            return
        nl_on = self.netlist_toggle.is_checked()
        ref, cur = self.netlist_ref_combo.currentText().strip(), self.netlist_cur_combo.currentText().strip()
        if nl_on and (not ref or not cur or ref == cur):
            self.show_error("网络检测配置无效", "网络检测的参考与目标 Step 不能相同。" if ref and ref == cur else "请先选择有效的参考与目标 Step，或关闭「导出前网络检测」。")
            return
        req = OutputGerberRequest(
            job=self._context.job, step=self.current_step(), output_dir=out_dir, layers=selected,
            prefix=self.prefix_input.text().strip(), suffix=self.suffix_input.text().strip() or ".gbr",
            netlist_check=nl_on, netlist_ref_step=ref, netlist_cur_step=cur, auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.result_card.setVisible(False)
        msg = f"正在网络检测（{ref} ↔ {cur}）并导出 {len(selected)} 层…" if nl_on else f"正在导出 {len(selected)} 个 GBR 图层…"

        def _on_ok(res: OutputGerberResult) -> None:
            self._set_busy(False, res.message or "导出完成")
            if not res.ok:
                self.show_error("网络检测未通过 · 已阻止导出", _format_netlist_block_detail(res)) if (res.netlist_report and res.netlist_report.has_defects) else self.show_error("导出失败", res.message or "GBR 导出失败。")
                return
            out = res.output_dir or out_dir
            pre = f"网络检测通过（{res.netlist_report.ref_step} ↔ {res.netlist_report.target_step}：0 短路 / 0 开路）· " if res.netlist_report else ""
            self.show_result_banner(f"{pre}成功导出 {len(res.exported_files) or len(selected)} 个 Gerber 文件 → {out}", out)

        self.exec_service(msg, lambda: self._service.run(req), _on_ok, err_title="导出失败", err_status="导出失败")
