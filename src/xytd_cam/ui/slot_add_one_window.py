"""槽孔尾数+1 前端窗体：勾选钻孔层 → 预览槽孔刀改动 → 一步写回刀具表。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.slot_add_one import plan_increment

from .base_dialog import LayerSelectCard, LayerSelectRow
from .base_dialog import (
    BaseToolDialog, make_checkbox_badge, make_help_badge, style_checkbox_badge,
)
from .contracts import (
    SlotAddOneContext,
    SlotAddOneRequest,
    SlotAddOneResult,
    SlotLayerInfo,
    SlotTool,
)
from .tokens import COLORS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app, install_smooth_scroll

_RULE_TOOLTIP = (
    "仅修改 shape=slot 的槽孔刀：drill_size 末位 +1 µm（如 500 → 501），\n"
    "finish_size 及其它刀具属性不变，层同步置 slots=yes；圆孔刀不动。\n"
    "若 +1 后与同层已有刀径冲突，整批中止不写入。"
)


class _SlotLayerRow(LayerSelectRow):
    """钻孔层勾选行（左侧制程指示条 + 统一复选框 + 刀数徽标）。"""

    def __init__(self, info: SlotLayerInfo, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, info.name, checked, on_click, "slotRow")
        self.info = info
        row = self.layout()

        self.slot_badge = QLabel("", self)
        self.slot_badge.setProperty("badge", "brand" if info.slot_count else "monoNeutral")
        row.addWidget(self.slot_badge)

        total = QLabel(f"{info.tool_count} 把刀", self)
        total.setProperty("badge", "monoNeutral")
        row.addWidget(total)

        self._refresh_badge()
        self._refresh()

    def _refresh_badge(self) -> None:
        self.slot_badge.setText(f"槽孔 {self.info.slot_count}" if self.info.slot_count else "无槽孔刀")

    def set_info(self, info: SlotLayerInfo) -> None:
        self.info = info
        self._refresh_badge()


class SlotAddOneWindow(BaseToolDialog):
    """槽孔尾数+1 对话框：勾层 → 预览 → 写入。"""

    def __init__(
        self,
        service: Any,
        context: Optional[SlotAddOneContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        if context is None:
            context = service.load_context()
        super().__init__("槽孔尾数+1", parent, version=module_version("slot_add_one"))
        self._service = service
        self._context = context
        self._selected: Set[str] = set(context.default_layers)
        self._rows: Dict[str, _SlotLayerRow] = {}
        self._preview_layer = ""

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(780, 520, min_w=660, min_h=440)
        self._pick_initial_preview()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "槽孔尾数+1",
            "shape=slot · +1 µm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 4)
        body.addWidget(self._build_right_card(), 5)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "执行尾数 +1",
                cancel_text="关闭",
                on_ok=self._on_apply,
                on_cancel=self._on_cancel,
            )
        )

    def _build_left_card(self) -> QFrame:
        card = LayerSelectCard(
            self, "钻孔层", (
                ("只选槽孔层", self._select_slot_layers),
                ("清空", self._clear_selection),
            ),
            empty="当前 Step 没有钻孔层",
        )
        self.count_label, self.layer_list, self.empty_label = card.count, card.layers, card.empty
        return card

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("刀具预览", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.preview_badge = QLabel("未选层", card)
        self.preview_badge.setProperty("badge", "count")
        top.addWidget(title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.preview_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.preview_list = QListWidget(card)
        self.preview_list.setSelectionMode(QListWidget.NoSelection)
        self.preview_list.setFocusPolicy(Qt.NoFocus)
        self.preview_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.preview_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(self.preview_list, step_px=38)
        layout.addWidget(self.preview_list, 1)

        self.preview_empty = QLabel("点左侧层名查看该层刀具与改动", card)
        self.preview_empty.setAlignment(Qt.AlignCenter)
        self.preview_empty.setProperty("role", "muted")
        layout.addWidget(self.preview_empty, 1)
        return card

    # ---------- 状态 ----------

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _selected_layers(self) -> Tuple[str, ...]:
        order = [info.name for info in self._context.layers]
        return tuple(name for name in order if name in self._selected)

    def _rebuild_layer_list(self) -> None:
        self._rows.clear()
        self.layer_list.clear()
        infos = self._context.layers
        self._selected &= {info.name for info in infos}
        for info in infos:
            row_w = _SlotLayerRow(info, info.name in self._selected, self._on_toggle_layer, self.layer_list)
            item = QListWidgetItem(self.layer_list)
            item.setSizeHint(QSize(0, row_w.sizeHint().height()))
            self.layer_list.addItem(item)
            self.layer_list.setItemWidget(item, row_w)
            self._rows[info.name] = row_w
        self.empty_label.setVisible(not infos)
        self.layer_list.setVisible(bool(infos))
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        total_slot = sum(info.slot_count for info in self._context.layers if info.name in self._selected)
        self.count_label.setText(f"已选 {len(self._selected)} 层")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not self._busy) and bool(self._selected) and total_slot > 0)
            self.btn_ok.setText("执行尾数 +1" if not self._busy else "写入中…")
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif total_slot == 0:
            self.status_label.setText("所选层没有 shape=slot 的槽孔刀")
        elif not self._busy:
            self.status_label.setText(f"待改写 {total_slot} 把槽孔刀")

    def _pick_initial_preview(self) -> None:
        defaults = [info.name for info in self._context.layers if info.name in self._selected] \
            or [info.name for info in self._context.layers]
        if self._context.default_layers:
            self._preview_layer = self._context.default_layers[0]
        elif defaults:
            self._preview_layer = defaults[0]
        if self._preview_layer:
            self._load_preview(self._preview_layer)

    # ---------- 交互 ----------

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy:
            return
        if name in self._selected:
            self._selected.discard(name)
        else:
            self._selected.add(name)
        row = self._rows.get(name)
        if row is not None:
            row.set_checked(name in self._selected)
        self._refresh_summary()
        self._load_preview(name)

    def _select_slot_layers(self) -> None:
        if self._busy:
            return
        self._selected = {info.name for info in self._context.layers if info.slot_count}
        for name, row in self._rows.items():
            row.set_checked(name in self._selected)
        self._refresh_summary()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._selected.clear()
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(busy, self.step_combo, self.btn_cancel, self.btn_refresh)
        for row in self._rows.values():
            row.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy and bool(self._selected))
            self.btn_ok.setText("写入中…" if busy else "执行尾数 +1")
        self.status_label.setText(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _load_preview(self, layer: str) -> None:
        if not layer:
            return
        self._preview_layer = layer
        step = self._current_step()
        job = self._context.job
        tables = dict(self._context.tools_by_layer)
        if self._context.step == step and layer in tables:
            self._render_preview(layer, tables[layer])
            self._refresh_summary()
            return
        self._set_busy(True, f"正在读取 {layer} 刀具表…")

        def _on_ok(tools: Tuple[SlotTool, ...]) -> None:
            self._set_busy(False, "")
            self._render_preview(layer, tools)
            self._refresh_summary()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"读取 {layer} 刀具表失败：{exc}")
            self._render_preview(layer, ())

        self.run_async(lambda: self._service.load_tools(job, step, layer), on_success=_on_ok, on_error=_on_err)

    def _render_preview(self, layer: str, tools: Tuple[SlotTool, ...]) -> None:
        self.preview_list.clear()
        changed = sum(1 for tool in tools if tool.changed)
        self.preview_badge.setText(f"{layer} · 改 {changed} 把" if tools else "无刀具")
        self.preview_badge.setProperty("badge", "countActive" if changed else "count")
        self.preview_badge.style().unpolish(self.preview_badge)
        self.preview_badge.style().polish(self.preview_badge)
        self.preview_list.setVisible(bool(tools))
        self.preview_empty.setVisible(not tools)
        if not tools:
            self.preview_empty.setText(f"图层 {layer} 未读到刀具（可能非钻孔层或刀具表为空）")
            return

        for tool in tools:
            row_w = QFrame(self.preview_list)
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(SPACING.sm, 5, SPACING.sm, 5)
            rl.setSpacing(SPACING.sm)

            num = QLabel(f"#{tool.number}", row_w)
            num.setProperty("role", "monoSmall")
            num.setFixedWidth(30)
            rl.addWidget(num)

            shape = QLabel(tool.shape or "-", row_w)
            shape.setProperty("badge", "brand" if tool.shape == "slot" else "monoNeutral")
            rl.addWidget(shape)

            if tool.shape == "slot":
                size_text = f"finish {tool.finish_size_um} / drill {tool.drill_size_um} µm"
            else:
                size_text = f"drill {tool.drill_size_um} µm"
            size = QLabel(size_text, row_w)
            size.setProperty("role", "mono")
            rl.addWidget(size, 1)

            if tool.changed:
                arrow = QLabel(f"→ {tool.new_drill_size_um} µm", row_w)
                arrow.setStyleSheet(
                    f"color: {COLORS.brand_primary}; font-weight: 700;"
                    "background: transparent; border: none;"
                )
                rl.addWidget(arrow, 0, Qt.AlignVCenter)
            elif tool.shape == "slot":
                skip = QLabel("无改动", row_w)
                skip.setProperty("badge", "monoNeutral")
                rl.addWidget(skip, 0, Qt.AlignVCenter)

            item = QListWidgetItem(self.preview_list)
            item.setSizeHint(QSize(0, row_w.sizeHint().height()))
            self.preview_list.addItem(item)
            self.preview_list.setItemWidget(item, row_w)

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self._reload_context(self._current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        def on_loaded(context):
            self._selected = set(context.default_layers)
            self._rebuild_layer_list()
            self.preview_list.clear()
            self._preview_layer = ""
            self._pick_initial_preview()

        self.reload_step_context(step, "正在读取钻孔层与刀具表…", on_loaded)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()

    def _on_apply(self) -> None:
        if self._busy:
            return
        layers = self._selected_layers()
        if not layers:
            return
        request = SlotAddOneRequest(job=self._context.job, step=self._current_step(), layers=layers)
        self._set_busy(True, f"正在改写 {len(layers)} 层的槽孔刀径…")

        def _on_ok(result: SlotAddOneResult) -> None:
            self._set_busy(False, "")
            if not result.ok:
                self.status_label.setText((result.message or "改写失败").splitlines()[0])
                self.show_error("改写失败", result.message or "槽孔尾数+1 失败。")
                return
            first_line = (result.message or "完成").splitlines()[0]
            self.status_label.setText(first_line)
            QMessageBox.information(self, "槽孔尾数+1 完成", result.message or "已改写槽孔刀径。")
            self._reload_context(self._current_step())

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "改写失败")
            self.show_error("改写失败", str(exc))

        self.run_async(lambda: self._service.apply(request), on_success=_on_ok, on_error=_on_err)
