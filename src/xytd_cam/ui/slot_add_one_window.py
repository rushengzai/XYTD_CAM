"""槽孔尾数+1 前端窗体：勾选钻孔层 → 预览槽孔刀改动 → 一步写回刀具表。"""
from __future__ import annotations

from typing import Any, Dict, Optional, Set, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import QFrame, QListWidgetItem, QMessageBox, QWidget

from .base_dialog import BaseToolDialog, LayerSelectRow, hbox, make_card, make_help_badge, make_label, make_readonly_list, repolish, vbox
from .contracts import SlotAddOneContext, SlotAddOneRequest, SlotAddOneResult, SlotLayerInfo, SlotTool
from .tokens import SPACING, module_version
from .window_utils import ensure_qt_app

_RULE_TOOLTIP = (
    "仅修改 shape=slot 的槽孔刀：drill_size 末位 +1 µm（如 500 → 501），\n"
    "finish_size 及其它刀具属性不变，层同步置 slots=yes；圆孔刀不动。\n"
    "若 +1 后与同层已有刀径冲突，整批中止不写入。"
)


class _SlotLayerRow(LayerSelectRow):
    def __init__(self, info: SlotLayerInfo, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, info.name, checked, on_click, "slotRow")
        self.info = info
        self.slot_badge = make_label("", self, badge="brand" if info.slot_count else "monoNeutral")
        self.layout().addWidget(self.slot_badge)
        self.layout().addWidget(make_label(f"{info.tool_count} 把刀", self, badge="monoNeutral"))
        self.set_info(info)
        self._refresh()

    def set_info(self, info: SlotLayerInfo) -> None:
        self.info = info
        self.slot_badge.setText(f"槽孔 {info.slot_count}" if info.slot_count else "无槽孔刀")


class SlotAddOneWindow(BaseToolDialog):
    """槽孔尾数+1 对话框：勾层 → 预览 → 写入。"""

    def __init__(self, service: Any, context: Optional[SlotAddOneContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("槽孔尾数+1", parent, version=module_version("slot_add_one"))
        self._service, self._context = service, context
        self._selected: Set[str] = set(context.default_layers)
        self._rows: Dict[str, _SlotLayerRow] = {}
        self._preview_layer = ""

        header, self.step_combo = self._build_header_card(
            "槽孔尾数+1", "shape=slot · +1 µm", context.job,
            step=context.step, steps=context.steps, on_step_changed=self._on_step_changed, on_refresh=self._on_refresh,
        )
        left = self.bind_layer_card(
            "钻孔层", (("只选槽孔层", self._select_slot_layers), ("清空", self._clear_selection)),
            empty="当前 Step 没有钻孔层",
        )
        vbox(header, (hbox((left, 4), (self._build_right_card(), 5), spacing=SPACING.md), 1),
             self._build_footer("执行尾数 +1", on_ok=self._on_apply), spacing=SPACING.md, margins=SPACING.md, parent=self)
        self._rebuild_layer_list()
        self.finish_tool(self._on_apply, 780, 520, min_w=660, min_h=440)
        self._pick_initial_preview()

    def _build_right_card(self) -> QFrame:
        card, lay = make_card(self)
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.preview_badge = make_label("未选层", card, badge="count")
        lay.addLayout(hbox(make_label("刀具预览", card, role="sectionTitle"), (self.help_badge, 0, Qt.AlignVCenter), None, (self.preview_badge, 0, Qt.AlignVCenter), spacing=6))
        self.preview_list = make_readonly_list(card)
        self.preview_empty = make_label("点左侧层名查看该层刀具与改动", card, role="muted")
        self.preview_empty.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.preview_list, 1)
        lay.addWidget(self.preview_empty, 1)
        return card

    _selected_layers = lambda self: tuple(i.name for i in self._context.layers if i.name in self._selected)

    def _rebuild_layer_list(self) -> None:
        self._selected &= {i.name for i in self._context.layers}
        self._rows = self._layer_card.populate(
            self._context.layers, lambda i: _SlotLayerRow(i, i.name in self._selected, self._on_toggle_layer, self.layer_list),
        )
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        total_slot = sum(i.slot_count for i in self._context.layers if i.name in self._selected)
        self.count_label.setText(f"已选 {len(self._selected)} 层")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not self._busy) and bool(self._selected) and total_slot > 0)
            self.btn_ok.setText("写入中…" if self._busy else "执行尾数 +1")
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif total_slot == 0:
            self.status_label.setText("所选层没有 shape=slot 的槽孔刀")
        elif not self._busy:
            self.status_label.setText(f"待改写 {total_slot} 把槽孔刀")

    def _pick_initial_preview(self) -> None:
        names = [i.name for i in self._context.layers if i.name in self._selected] or [i.name for i in self._context.layers]
        self._preview_layer = self._context.default_layers[0] if self._context.default_layers else (names[0] if names else "")
        if self._preview_layer:
            self._load_preview(self._preview_layer)

    _on_toggle_layer = lambda self, name: self.toggle_layer_item(name, self._rows, after=lambda: (self._refresh_summary(), self._load_preview(name)))
    _select_slot_layers = lambda self: self.apply_layer_selection(self._context.layers, lambda i: bool(i.slot_count), self._rows, after=self._refresh_summary)
    _clear_selection = lambda self: self.apply_layer_selection(self._context.layers, lambda _i: False, self._rows, after=self._refresh_summary)
    _set_busy = lambda self, busy, text="": self.set_busy_footer(busy, "执行尾数 +1", "写入中…", (not busy) and bool(self._selected), text, self._layer_card, self.step_combo, self.btn_cancel, self.btn_refresh)

    def _load_preview(self, layer: str) -> None:
        if not layer:
            return
        self._preview_layer = layer
        step, job = self.current_step(), self._context.job
        tables = dict(self._context.tools_by_layer)
        if self._context.step == step and layer in tables:
            self._render_preview(layer, tables[layer])
            self._refresh_summary()
            return
        self._set_busy(True, f"正在读取 {layer} 刀具表…")
        self.run_async(
            lambda: self._service.load_tools(job, step, layer),
            on_success=lambda tools: (self._set_busy(False, ""), self._render_preview(layer, tools), self._refresh_summary()),
            on_error=lambda exc: (self._set_busy(False, f"读取 {layer} 刀具表失败：{exc}"), self._render_preview(layer, ())),
        )

    def _render_preview(self, layer: str, tools: Tuple[SlotTool, ...]) -> None:
        self.preview_list.clear()
        changed = sum(1 for t in tools if t.changed)
        self.preview_badge.setText(f"{layer} · 改 {changed} 把" if tools else "无刀具")
        repolish(self.preview_badge, badge="countActive" if changed else "count")
        self.preview_list.setVisible(bool(tools))
        self.preview_empty.setVisible(not tools)
        if not tools:
            self.preview_empty.setText(f"图层 {layer} 未读到刀具（可能非钻孔层或刀具表为空）")
            return
        for tool in tools:
            row_w = QFrame(self.preview_list)
            num = make_label(f"#{tool.number}", row_w, role="monoSmall")
            num.setFixedWidth(30)
            sz = f"finish {tool.finish_size_um} / drill {tool.drill_size_um} µm" if tool.shape == "slot" else f"drill {tool.drill_size_um} µm"
            tail = ([(make_label(f"→ {tool.new_drill_size_um} µm", row_w, role="accentTitle"), 0, Qt.AlignVCenter)] if tool.changed
                    else [(make_label("无改动", row_w, badge="monoNeutral"), 0, Qt.AlignVCenter)] if tool.shape == "slot" else [])
            hbox(num, make_label(tool.shape or "-", row_w, badge="brand" if tool.shape == "slot" else "monoNeutral"),
                 (make_label(sz, row_w, role="mono"), 1), *tail, margins=(SPACING.sm, 5, SPACING.sm, 5), parent=row_w)
            item = QListWidgetItem(self.preview_list)
            item.setSizeHint(QSize(0, row_w.sizeHint().height()))
            self.preview_list.setItemWidget(item, row_w)

    _on_step_changed = lambda self, _s="": None if self._busy else self._reload_context(self.current_step())
    _on_refresh = lambda self: None if self._busy else self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        def on_loaded(ctx):
            self._selected = set(ctx.default_layers)
            self._rebuild_layer_list()
            self.preview_list.clear()
            self._preview_layer = ""
            self._pick_initial_preview()
        self.reload_step_context(step, "正在读取钻孔层与刀具表…", on_loaded)

    def _on_apply(self) -> None:
        layers = self._selected_layers()
        if self._busy or not layers:
            return
        req = SlotAddOneRequest(job=self._context.job, step=self.current_step(), layers=layers)

        def _on_ok(res: SlotAddOneResult) -> None:
            self._set_busy(False, "")
            self.status_label.setText((res.message or ("完成" if res.ok else "改写失败")).splitlines()[0])
            if not res.ok:
                self.show_error("改写失败", res.message or "槽孔尾数+1 失败。")
                return
            QMessageBox.information(self, "槽孔尾数+1 完成", res.message or "已改写槽孔刀径。")
            self._reload_context(self.current_step())

        self.exec_service(f"正在改写 {len(layers)} 层的槽孔刀径…", lambda: self._service.apply(req), _on_ok, err_title="改写失败", err_status="改写失败")
