"""钻带输出前端窗体（默认 0 选中、仅显示钻孔属性图层、涨缩预设与文件名实时预览）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtWidgets import QLineEdit, QMessageBox, QPushButton, QWidget

from .base_dialog import (
    BaseToolDialog, LayerSelectRow, SegmentedControl, ToggleOptionRow, form_row, hbox,
    make_btn, make_card, make_label, make_layer_type_badge, make_scale_spin, vbox,
)
from .contracts import LayerMeta, OutputDrlContext, OutputDrlRequest, OutputDrlResult
from .export_widgets import OutputDirCard
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app


def format_drill_filename(job: str, layer: str, x_scale: float, y_scale: float) -> str:
    """按料号、层名与万分比涨缩标识生成钻带文件名。"""
    x_ppm, y_ppm = round((x_scale - 1.0) * 10000.0, 1), round((y_scale - 1.0) * 10000.0, 1)
    base = f"{job.strip().upper()} {layer.strip().upper()}_"
    return f"{base}.DRL" if abs(x_ppm) < 1e-6 and abs(y_ppm) < 1e-6 else f"{base}X{x_ppm:+.1f}Y{y_ppm:+.1f}.DRL"


class _DrlLayerRow(LayerSelectRow):
    def __init__(self, layer: LayerMeta, checked: bool, on_toggle, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, layer.name, checked, on_toggle, "drlRow")
        self.layer = layer
        badge = make_label("钻孔", self, badge="board") if layer.layer_type.lower() == "drill" else make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        if badge is not None:
            self.layout().addWidget(badge)
        self._refresh()


class OutputDrlWindow(BaseToolDialog):
    """钻带输出对话框：默认 0 选中、仅显示钻孔属性图层，支持快捷全选与涨缩预设。"""

    def __init__(self, service: Any, context: Optional[OutputDrlContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("钻带输出", parent, version=module_version("output_drl"))
        self._service, self._context = service, context
        self._layers: List[LayerMeta] = [i for i in context.layers if i.layer_type.lower() == "drill"]
        self._selected: Set[str] = set()
        self._rows: Dict[str, _DrlLayerRow] = {}
        self._preset_btns: List[QPushButton] = []

        header, self.step_combo = self._build_header_card("钻带输出", "Excellon NC · mm", context.job, step=context.step, steps=context.steps)
        left = self.bind_layer_card(
            "钻孔图层", (("全选", self._select_drill_layers), ("清空", self._clear_selection)),
            empty="未匹配到符合条件的钻孔图层", search=True,
        )
        self._quick_btns = list(left.buttons)
        self.dedup_hint = make_label("导出前只对已勾选的钻孔层，在 edit、pnl 各执行一次删除重孔（不可撤销）", left, role="muted", wrap=True)
        left.insert_hint(self.dedup_hint)
        vbox(header, (hbox((left, 4), (self._build_right_panel(), 5), spacing=SPACING.md), 1),
             self._build_result_banner(), self._build_footer("导出钻带", on_ok=self._on_export),
             spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._rebuild_layer_list()
        self._update_filename_preview()
        self.finish_tool(self._on_export, 820, 600, min_w=680, min_h=500)

    def _build_right_panel(self) -> QWidget:
        panel = QWidget(self)
        self.dir_card = OutputDirCard(
            self._context.default_output_dir, title="钻带输出目录", parent=panel,
            job=self._context.job, enable_auto_sort=True, on_changed=self.hide_result_banner,
        )
        opt_card, opt_l = make_card(panel)
        opt_l.addWidget(make_label("机台与涨缩参数", opt_card, role="sectionTitle"))
        self.machine_input = QLineEdit(self._context.default_machine or "lt_excellon", opt_card)
        self.machine_input.textChanged.connect(lambda _t: self.hide_result_banner())
        opt_l.addLayout(form_row(opt_card, "钻孔机台", self.machine_input))
        self.x_scale_spin, self.y_scale_spin = make_scale_spin(opt_card), make_scale_spin(opt_card)
        for s in (self.x_scale_spin, self.y_scale_spin):
            s.valueChanged.connect(self._on_param_changed)
        opt_l.addLayout(form_row(opt_card, "X 涨缩", self.x_scale_spin, make_label("Y 涨缩", opt_card, role="secondary"), self.y_scale_spin, spacing=6, stretches=(1, 0, 1)))
        b_orig = make_btn("原大 1.0000", opt_card, variant="pill", clicked=lambda: self._apply_preset(1.0, 1.0))
        b_com = make_btn("常用 X+1.0 / Y+3.0", opt_card, variant="pill", clicked=lambda: self._apply_preset(1.0001, 1.0003))
        self._preset_btns.extend((b_orig, b_com))
        self._quick_btns.extend((b_orig, b_com))
        opt_l.addLayout(hbox(b_orig, (b_com, 1), spacing=6))
        self.angle_combo = SegmentedControl((("0°", 0), ("90°", 90), ("180°", 180), ("270°", 270)), opt_card)
        self.angle_combo.changed.connect(lambda _v: self.hide_result_banner())
        opt_l.addLayout(form_row(opt_card, "旋转角度", self.angle_combo))
        self.opt_mirror = ToggleOptionRow("镜像输出钻带", checked=False, on_change=lambda _c: self.hide_result_banner(), parent=opt_card)
        opt_l.addWidget(self.opt_mirror)
        prev_box, pl = make_card(opt_card, margin=SPACING.sm, spacing=4, prop="ruleBox")
        pl.addWidget(make_label("输出文件名预览", prev_box, role="secondary"))
        self.preview_label = make_label("", prev_box, role="mono", wrap=True)
        self.preview_label.setProperty("bannerTone", "success")
        pl.addWidget(self.preview_label)
        opt_l.addWidget(prev_box)
        vbox(self.dir_card, opt_card, None, spacing=SPACING.md, margins=0, parent=panel)
        return panel

    _on_param_changed = lambda self, *_a: (self.hide_result_banner(), self._update_filename_preview())
    _apply_preset = lambda self, sx, sy: (self.hide_result_banner(), self.x_scale_spin.setValue(sx), self.y_scale_spin.setValue(sy), self._update_filename_preview())

    def _update_filename_preview(self) -> None:
        selected = self.get_selected_layers()
        if not selected:
            return self.preview_label.setText("请在左侧勾选钻孔图层")
        sx, sy = float(self.x_scale_spin.value()), float(self.y_scale_spin.value())
        names = [format_drill_filename(self._context.job, l, sx, sy) for l in selected[:3]] + ([f"… 共 {len(selected)} 个文件"] if len(selected) > 3 else [])
        self.preview_label.setText("\n".join(names))

    def _rebuild_layer_list(self) -> None:
        self._rows = self._layer_card.populate(self._layers, lambda l: _DrlLayerRow(l, l.name in self._selected, self._toggle_select, self.layer_list))
        self.empty_label is not None and self.empty_label.setText("未匹配到符合条件的钻孔图层" if self._layers else "当前工单未检测到钻孔属性图层")
        self._update_count()

    _after_pick = lambda self: (self._update_count(), self._update_filename_preview())
    _toggle_select = lambda self, name: self.toggle_layer_item(name, self._rows, after=self._after_pick, hide_result=True)
    _select_drill_layers = lambda self: self.apply_layer_selection(self._layers, lambda l: l.layer_type.lower() == "drill", self._rows, after=self._after_pick, hide_result=True)
    _clear_selection = lambda self: self.apply_layer_selection(self._layers, lambda _l: False, self._rows, after=self._after_pick, hide_result=True)
    get_selected_layers = lambda self: tuple(l.name for l in self._layers if l.name in self._selected)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_footer(
            busy, "导出钻带", "导出中…", (not busy) and bool(self._selected), text,
            self.dir_card, self._layer_card, self.opt_mirror, *self._preset_btns,
            self.machine_input, self.x_scale_spin, self.y_scale_spin, self.angle_combo, self.step_combo, self.btn_cancel,
            default_busy_status="正在导出…",
        )

    def _on_export(self) -> None:
        selected = self.get_selected_layers()
        if self._busy or not selected:
            return
        output_dir = self.require_output_dir("请先选择料号文件夹或钻带输出目录。")
        if not output_dir:
            return
        machine = self.machine_input.text().strip()
        if not machine:
            QMessageBox.warning(self, "提示", "请填写钻孔机台名称（如 lt_excellon）。")
            return
        req = OutputDrlRequest(
            job=self._context.job, step=self.current_step(), output_dir=output_dir, layers=selected, machine=machine,
            x_scale=round(float(self.x_scale_spin.value()), 4), y_scale=round(float(self.y_scale_spin.value()), 4),
            mirror=self.opt_mirror.is_checked(), angle=int(self.angle_combo.currentData() or 0),
            auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.exec_export(
            f"正在导出 {len(selected)} 个钻孔层…", lambda: self._service.run(req),
            lambda res: (f"成功导出 {len(res.exported_files) or len(selected)} 个钻带文件 → {res.output_dir or output_dir}", res.output_dir or output_dir),
            default_err="钻带导出失败。",
        )
