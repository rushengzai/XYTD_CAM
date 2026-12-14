"""删除重孔前端窗体：确认参与检查的钻孔层 → 一次执行 DFM 重孔删除。"""
from __future__ import annotations

from typing import Any, Dict, Optional, Set, Tuple

from PyQt5.QtWidgets import QMessageBox, QWidget

from .base_dialog import BaseToolDialog, LayerSelectRow, make_label, vbox
from .contracts import DeleteDupHoleContext, DeleteDupHoleRequest, DeleteDupHoleResult
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

_RULE_TOOLTIP = (
    "对所选钻孔层执行 Genesis DFM 检查表 valor_dfm_nfpr，删除类型为 Duplicate（重复孔）的特征；\n"
    "钻孔类型含 PTH / NPTH / Via / PTH - Pressfit / Via - Laser / Via - Photo，\n"
    "非钻孔图元不动，重复孔标记一并清除，执行后不留临时层。"
)
_WARN_TOOLTIP = "直接删除 STEP 内的重复孔图元，Genesis 侧无撤销通道，执行前请确认料号已备份。"


class _DupLayerRow(LayerSelectRow):
    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, name, checked, on_click, "dupLayerRow")
        self.drill_badge = make_label("drill", self, badge="brand")
        self.state_label = make_label("", self, badge="monoNeutral")
        self.layout().addWidget(self.drill_badge)
        self.layout().addWidget(self.state_label)
        self._refresh()

    def _refresh(self) -> None:
        super()._refresh()
        self.state_label.setText("参与检查" if self._checked else "不参与")


class DeleteDupHoleWindow(BaseToolDialog):
    """删除重孔对话框：列钻孔层 → 确认 → 执行 → 报结果。"""

    def __init__(self, service: Any, context: Optional[DeleteDupHoleContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("删除重孔", parent, version=module_version("delete_dup_hole"))
        self._service, self._context = service, context
        self._selected: Set[str] = set()
        self._rows: Dict[str, _DupLayerRow] = {}

        header, self.step_combo = self._build_header_card(
            "删除重孔", "DFM · Duplicate", context.job,
            step=context.step, steps=context.steps, on_step_changed=self._on_step_changed, on_refresh=self._on_refresh,
        )
        card = self.bind_layer_card(
            "参与检查的钻孔层", (("全选", self._select_all), ("清空", self._clear_selection)),
            empty="当前料号没有钻孔层", help_text=_RULE_TOOLTIP, warning=_WARN_TOOLTIP,
        )
        self._rebuild_layer_list()
        vbox(header, (card, 1), self._build_footer("执行删除重孔", on_ok=self._on_run),
             spacing=SPACING.md, margins=SPACING.md, parent=self)
        self.finish_tool(self._on_run, 640, 460, min_w=580, min_h=400)
        self._refresh_summary()

    def _rebuild_layer_list(self) -> None:
        self._selected &= set(self._context.layers)
        self._rows = self._layer_card.populate(self._context.layers, lambda n: _DupLayerRow(n, n in self._selected, self._on_toggle_layer, self.layer_list))

    _on_toggle_layer = lambda self, name: self.toggle_layer_item(name, self._rows, after=self._refresh_summary)
    _select_all = lambda self: self.apply_layer_selection(self._context.layers, lambda _n: True, self._rows, after=self._refresh_summary)
    _clear_selection = lambda self: self.apply_layer_selection(self._context.layers, lambda _n: False, self._rows, after=self._refresh_summary)
    _selected_layers = lambda self: tuple(n for n in self._context.layers if n in self._selected)
    _set_busy = lambda self, busy, text="": self.set_busy_footer(busy, "执行删除重孔", "执行中…", (not busy) and self._context.ready and bool(self._selected_layers()), text, self._layer_card, self.step_combo, self.btn_cancel, self.btn_refresh, default_busy_status="执行中…")
    _on_step_changed = lambda self, _s="": None if self._busy else self._reload_context(self.current_step())
    _on_refresh = lambda self: None if self._busy else self._reload_context(None)
    _reload_context = lambda self, step: self.reload_step_context(step, "正在读取钻孔层…", lambda _c: (self._rebuild_layer_list(), self._refresh_summary()))

    def _refresh_summary(self) -> None:
        total, picked = len(self._context.layers), len(self._selected_layers())
        self.count_label.setText(f"已选 {picked} / {total} 层")
        self.btn_ok is not None and self.btn_ok.setEnabled((not self._busy) and self._context.ready and picked > 0)
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif not self._busy:
            self.status_label.setText(f"待检查 {picked} 个钻孔层" if picked else f"请至少勾选一个钻孔层（共 {total} 层）")

    def _on_run(self) -> None:
        if self._busy or not self._context.ready:
            return
        layers = self._selected_layers()
        if not layers:
            QMessageBox.warning(self, "未选择钻孔层", "请至少勾选一个要参与删除重孔的钻孔层。")
            return
        step = self.current_step()
        if QMessageBox.question(
            self, "确认删除重孔",
            f"将在 {step} 的以下 {len(layers)} 个钻孔层中删除重复孔：\n\n{'、'.join(layers)}\n\n该操作不可撤销，确定继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        req = DeleteDupHoleRequest(job=self._context.job, step=step, layers=layers)

        def _on_ok(res: DeleteDupHoleResult) -> None:
            self._set_busy(False, "")
            self.status_label.setText((res.message or ("完成" if res.ok else "删除重孔失败")).splitlines()[0])
            if not res.ok:
                self.show_error("删除重孔失败", res.message or "删除重孔失败。")
                return
            QMessageBox.information(self, "删除重孔完成", res.message or "已完成删除重孔。")
            self._reload_context(self.current_step())

        self.exec_service(f"正在删除 {len(layers)} 个钻孔层的重孔…", lambda: self._service.run(req), _on_ok,
                          err_title="删除重孔失败", err_status="删除重孔失败")
