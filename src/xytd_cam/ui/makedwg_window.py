"""跑单体图前端窗体（默认 0 选中、单栏极简选层、平滑滚轮）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QWidget

from .base_dialog import BaseToolDialog, LayerSelectRow, hbox, make_btn, make_label, make_layer_type_badge, repolish, vbox
from .contracts import LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgRequest, MakeDwgResult
from .export_widgets import OutputDirCard
from .tokens import APP_TITLE_MAKEDWG, SPACING, module_version
from .window_utils import ensure_qt_app


class _LayerRowWidget(LayerSelectRow):
    def __init__(self, layer: LayerMeta, checked: bool, on_toggle, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, layer.name, checked, on_toggle, "layerRow")
        self.layer = layer
        for w in (make_label("板层", self, badge="board") if layer.context.lower() == "board" else None,
                  make_layer_type_badge(layer.layer_type, self, layer_name=layer.name),
                  make_label("镜像", self, badge="mirror") if layer.side.lower() == "bottom" else None):
            w is not None and self.layout().addWidget(w)
        self._refresh()


class MakeDwgWindow(BaseToolDialog):
    """跑单体图对话框：清爽单栏、默认 0 选中、快捷一键勾层。"""

    def __init__(self, service: Any, context: Optional[MakeDwgContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__(APP_TITLE_MAKEDWG, parent, version=module_version("makedwg"))
        self._service, self._context = service, context
        self._layers: List[LayerMeta] = list(context.layers)
        self._selected: Set[str] = set()
        self._row_widgets: Dict[str, _LayerRowWidget] = {}
        self._generated_step = self._generated_layer = ""

        header, self.step_combo = self._build_header_card(
            APP_TITLE_MAKEDWG, f"输出 {context.step.lower()}-dwg", context.job,
            step=context.step, steps=context.steps, on_step_changed=self._on_step_changed, on_refresh=self._on_refresh,
        )
        layers_card = self.bind_layer_card(
            "选择输出图层", (("线路", self._select_signal_layers), ("板层", self._select_board_layers), ("清空", self._clear_selection)),
            empty="未匹配到符合条件的图层", search=True,
        )
        vbox(header, (layers_card, 1), self._build_export_panel(), self._build_result_banner(),
             self._build_footer("生成单体图", on_ok=self._on_confirm), spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._rebuild_layer_list()
        self.finish_tool(self._on_confirm, 620, 560, min_w=540, min_h=460)

    def _build_export_panel(self) -> QWidget:
        self.export_panel = QWidget(self)
        self.export_panel.setVisible(False)
        self.dir_card = OutputDirCard("", title="导出单体图 DXF（→ DWG）", parent=self.export_panel,
                                      job=self._context.job, enable_auto_sort=True, on_changed=self.hide_result_banner)
        self.export_layer_badge = make_label("", self.export_panel, badge="brand")
        self.btn_export_dwg = make_btn("导出单体图", self.export_panel, variant="primary", clicked=self._on_export_dwg)
        ar = hbox((self.export_layer_badge, 0, Qt.AlignVCenter),
                  (make_label("可在 Genesis 中检查微调后导出", self.export_panel, role="muted"), 1, Qt.AlignVCenter),
                  (self.btn_export_dwg, 0, Qt.AlignVCenter), margins=(2, 0, 2, 0))
        vbox(self.dir_card, ar, spacing=SPACING.sm, margins=0, parent=self.export_panel)
        return self.export_panel

    def _rebuild_layer_list(self) -> None:
        self._row_widgets = self._layer_card.populate(
            self._layers, lambda l: _LayerRowWidget(l, l.name in self._selected, self._toggle_layer, self.layer_list),
        )
        self._update_count()

    _toggle_layer = lambda self, name: self.toggle_layer_item(name, self._row_widgets)
    _select_board_layers = lambda self: self.apply_layer_selection(self._layers, lambda l: l.context.lower() == "board", self._row_widgets)
    _select_signal_layers = lambda self: self.apply_layer_selection(
        self._layers, lambda l: l.context.lower() == "board" and l.layer_type.lower() in {"signal", "power_ground", "mixed"}, self._row_widgets
    )
    _clear_selection = lambda self: self.apply_layer_selection(self._layers, lambda _l: False, self._row_widgets)
    get_selected_layers = lambda self: [l.name for l in self._layers if l.name in self._selected]

    _on_step_changed = lambda self, step: step.strip() and getattr(self, "_header_subtitle_label", None) and self._header_subtitle_label.setText(f"输出 {step.strip().lower()}-dwg")

    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self.btn_export_dwg.setEnabled((not busy) and bool(self._generated_layer))
        self.set_busy_footer(
            busy, "重新生成单体图" if self._generated_layer else "生成单体图", "处理中…",
            (not busy) and bool(self._selected), status_text,
            self._layer_card, self.step_combo, self.btn_refresh, self.btn_cancel, self.dir_card,
        )

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self.hide_result_banner()

        def _on_ok(ctx: MakeDwgContext) -> None:
            old_job = self._context.job
            self._context, self._layers = ctx, list(ctx.layers)
            self._selected &= {l.name for l in self._layers}
            self.update_header_job(ctx.job)
            self.sync_step_combo(self.step_combo, ctx.steps, ctx.step)
            self._on_step_changed(self.current_step())
            if old_job.lower() != ctx.job.lower():
                self._generated_step = self._generated_layer = ""
                self.export_panel.setVisible(False)
                self.dir_card.set_job(ctx.job)
            self._rebuild_layer_list()
            self._set_busy(False, f"已刷新：{ctx.job.upper()} / {ctx.step}（{len(self._layers)} 层）")

        self.exec_service("正在从 Genesis 刷新工单与图层列表…", self._service.load_context, _on_ok, err_title="刷新失败", err_status="刷新失败")

    def _on_confirm(self) -> None:
        selected = self.get_selected_layers()
        if self._busy or not selected:
            return
        target_step = self.current_step()
        req = MakeDwgRequest(job=self._context.job, step=target_step, selected_layers=tuple(selected))
        self.hide_result_banner()

        def _on_ok(res: MakeDwgResult) -> None:
            if not res.ok:
                self._set_busy(False, res.message or "执行失败")
                self.show_error("执行失败", res.message or "生成单体图失败。")
                return
            self._generated_step, self._generated_layer = target_step, res.output_layer or f"{target_step}-dwg"
            self.export_layer_badge.setText(self._generated_layer)
            self.export_panel.setVisible(True)
            if self.btn_ok is not None:
                self.btn_ok.setDefault(False)
                repolish(self.btn_ok, variant="")
            self.btn_export_dwg.setDefault(True)
            scr = QApplication.primaryScreen()
            target_h = min(max(self.height(), 680), int(scr.availableGeometry().height() * 0.88) if scr is not None else 760)
            if target_h > self.height():
                self.resize(self.width(), target_h)
            self._set_busy(False, f"已生成 {self._generated_layer}，可在 Genesis 自由调整后再点击下方导出")

        self.exec_service(f"正在生成 {target_step} 单体图（{len(selected)} 层）…", lambda: self._service.run(req), _on_ok)

    def _on_export_dwg(self) -> None:
        if self._busy or not self._generated_layer:
            return
        output_dir = self.require_output_dir("请先选择料号文件夹或导出目录。")
        if not output_dir:
            return
        req = MakeDwgExportRequest(
            job=self._context.job, step=self._generated_step or self.current_step(),
            output_layer=self._generated_layer, output_dir=output_dir, auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.exec_export(
            f"正在导出 {self._generated_layer}.dxf…", lambda: self._service.export_dwg(req),
            lambda res: (f"单体图已导出 → {res.exported_file or res.output_dir or output_dir}", res.exported_file or res.output_dir or output_dir),
            default_err="单体图 DXF 导出失败。",
        )
