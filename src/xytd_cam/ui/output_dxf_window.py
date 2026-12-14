"""DXF 输出前端窗体（默认 0 选中、全层默认正向/底层默认镜像）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtWidgets import QLineEdit, QWidget

from xytd_cam.modules.output_dxf import build_dxf_output_suffix, is_scale_active
from .base_dialog import (
    BaseToolDialog, LayerSelectRow, SegmentedControl, ToggleOptionRow, form_row, hbox,
    is_bottom_layer, is_solder_mask_layer, make_btn, make_card, make_label, make_layer_type_badge,
    make_scale_spin, repolish, vbox,
)
from .contracts import DxfLayerOption, LayerMeta, OutputDxfContext, OutputDxfRequest, OutputDxfResult
from .export_widgets import OutputDirCard
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app


class _DxfLayerRow(LayerSelectRow):
    def __init__(self, layer: LayerMeta, checked: bool, mirror: bool, on_select, on_mirror, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, layer.name, checked, on_select, "dxfRow")
        self.layer, self._mirror = layer, mirror
        badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        if badge is not None:
            self.layout().addWidget(badge)
        self._mirror_btn = make_btn("", self, variant="inlineChip", tooltip="点击切换正向 / 镜像输出", clicked=lambda: on_mirror(self.layer.name))
        self.layout().addWidget(self._mirror_btn)
        self._refresh()

    def set_state(self, checked: bool, mirror: bool) -> None:
        self._checked, self._mirror = checked, mirror
        self._refresh()

    def _refresh(self) -> None:
        super()._refresh()
        self._mirror_btn.setText("镜像" if self._mirror else "正向")
        repolish(self._mirror_btn, chipTone="purple" if self._mirror else "neutral")


class OutputDxfWindow(BaseToolDialog):
    """DXF 输出对话框：默认 0 选中、底层默认开启镜像，参数简洁直觉。"""

    def __init__(self, service: Any, context: Optional[OutputDxfContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("DXF 输出", parent, version=module_version("output_dxf"))
        self._service, self._context = service, context
        self._layers: List[LayerMeta] = list(context.layers)
        self._selected: Set[str] = set()
        self._mirrors: Dict[str, bool] = {l.name: is_bottom_layer(l) for l in self._layers}
        self._rows: Dict[str, _DxfLayerRow] = {}

        header, self.step_combo = self._build_header_card("DXF 输出", "AutoCAD 2002 · mm", context.job, step=context.step, steps=context.steps)
        left = self.bind_layer_card(
            "导出图层", (("阻焊", self._select_mask_layers), ("板层", self._select_board_layers), ("清空", self._clear_selection)),
            empty="未匹配到符合条件的图层", search=True,
        )
        vbox(header, (hbox((left, 5), (self._build_right_panel(), 4), spacing=SPACING.md), 1),
             self._build_result_banner(), self._build_footer("导出 DXF", on_ok=self._on_export),
             spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._rebuild_layer_list()
        self.finish_tool(self._on_export, 820, 620, min_w=680, min_h=520)

    def _build_right_panel(self) -> QWidget:
        panel = QWidget(self)
        self.dir_card = OutputDirCard(
            self._context.default_output_dir, title="DXF 输出目录", parent=panel,
            job=self._context.job, enable_auto_sort=True, on_changed=self.hide_result_banner,
        )
        opt_card, opt_l = make_card(panel)
        opt_l.addWidget(make_label("输出参数", opt_card, role="sectionTitle"))
        self.prefix_input = QLineEdit(self._context.default_prefix, opt_card)
        self.prefix_input.setPlaceholderText("如：1S43463A0-")
        self.prefix_input.textChanged.connect(lambda _t: self.hide_result_banner())
        opt_l.addLayout(form_row(opt_card, "文件前缀", self.prefix_input))
        self.mode_combo = SegmentedControl((("每层单独", "multiple"), ("合并单文件", "single")), opt_card)
        self.mode_combo.changed.connect(lambda _v: self.hide_result_banner())
        opt_l.addLayout(form_row(opt_card, "文件模式", self.mode_combo))
        self.x_scale_spin, self.y_scale_spin = make_scale_spin(opt_card, low=0.5, high=2.0), make_scale_spin(opt_card, low=0.5, high=2.0)
        for s in (self.x_scale_spin, self.y_scale_spin):
            s.valueChanged.connect(self._on_scale_changed)
        opt_l.addLayout(form_row(opt_card, "X 涨缩", self.x_scale_spin, make_label("Y 涨缩", opt_card, role="secondary"), self.y_scale_spin, stretches=(1, 0, 1)))
        self.scale_preview_label = make_label("", opt_card, badge="brand", tooltip="非 1:1 涨缩时将绕 Profile 中心执行实体缩放，并自动附加万分比后缀")
        self.btn_reset_scale = make_btn("重置 1.0", opt_card, variant="ghost", clicked=self._reset_scale)
        opt_l.addLayout(hbox(self.scale_preview_label, None, self.btn_reset_scale, spacing=6))
        self._refresh_scale_preview()
        self.opt_preprocess = ToggleOptionRow("轮廓预处理", checked=True, tooltip="自动按子 Step 转轮廓并去重后再导出",
                                              on_change=lambda _c: self.hide_result_banner(), parent=opt_card)
        opt_l.addWidget(self.opt_preprocess)
        vbox(self.dir_card, opt_card, None, spacing=SPACING.md, margins=0, parent=panel)
        return panel

    def _rebuild_layer_list(self) -> None:
        self._rows = self._layer_card.populate(
            self._layers,
            lambda l: _DxfLayerRow(l, l.name in self._selected, self._mirrors.get(l.name, False), self._toggle_select, self._toggle_mirror, self.layer_list),
        )
        self._update_count()

    _on_scale_changed = lambda self, *_a: (self.hide_result_banner(), self._refresh_scale_preview())
    _toggle_select = lambda self, name: self.toggle_layer_item(name, self._rows, hide_result=True)
    _toggle_mirror = lambda self, name: (not self._busy) and (self.hide_result_banner(), self._mirrors.__setitem__(name, not self._mirrors.get(name, False)), self._rows.get(name) and self._rows[name].set_state(name in self._selected, self._mirrors[name]))
    _select_mask_layers = lambda self: self.apply_layer_selection(self._layers, is_solder_mask_layer, self._rows, hide_result=True)
    _select_board_layers = lambda self: self.apply_layer_selection(self._layers, lambda l: l.context.lower() == "board", self._rows, hide_result=True)
    _clear_selection = lambda self: self.apply_layer_selection(self._layers, lambda _l: False, self._rows, hide_result=True)
    _reset_scale = lambda self: (not self._busy) and (self.x_scale_spin.setValue(1.0), self.y_scale_spin.setValue(1.0), self.status_label.setText("涨缩已重置为 1.0000"))

    def _refresh_scale_preview(self) -> None:
        sx, sy = float(self.x_scale_spin.value()), float(self.y_scale_spin.value())
        active = is_scale_active(sx, sy)
        self.scale_preview_label.setVisible(active)
        self.scale_preview_label.setText(f"后缀 {build_dxf_output_suffix(sx, sy)}" if active else "")

    get_selected_options = lambda self: tuple(DxfLayerOption(l.name, self._mirrors.get(l.name, False)) for l in self._layers if l.name in self._selected)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_footer(
            busy, "导出 DXF", "导出中…", (not busy) and bool(self._selected), text,
            self.dir_card, self._layer_card, self.opt_preprocess, self.prefix_input, self.mode_combo,
            self.x_scale_spin, self.y_scale_spin, self.btn_reset_scale, self.step_combo, self.btn_cancel,
            default_busy_status="正在导出…",
        )

    def _on_export(self) -> None:
        selected = self.get_selected_options()
        if self._busy or not selected:
            return
        output_dir = self.require_output_dir("请先选择料号文件夹或 DXF 输出目录。")
        if not output_dir:
            return
        req = OutputDxfRequest(
            job=self._context.job, step=self.current_step(), output_dir=output_dir, layers=selected,
            prefix=self.prefix_input.text().strip(), output_files=str(self.mode_combo.currentData() or "multiple"),
            x_scale=float(self.x_scale_spin.value()), y_scale=float(self.y_scale_spin.value()),
            outline_preprocess=self.opt_preprocess.is_checked(), auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.exec_export(
            f"正在导出 {len(selected)} 个 DXF 图层…", lambda: self._service.run(req),
            lambda res: (f"成功导出 {len(res.exported_files) or len(selected)} 个 DXF 文件 → {res.output_dir or output_dir}", res.output_dir or output_dir),
            default_err="DXF 导出失败。",
        )
