"""槽刀 +2μm 前端窗体：勾选钻孔层 → 预览槽孔刀改动 → 一步写回刀具表。"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import replace
from typing import Any, Dict, Optional, Set, Tuple

from PyQt5.QtCore import QEvent, QSize, Qt
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.slot_add_one import plan_increment, verify_slot_table

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    StatusBanner,
    make_help_badge,
    repolish,
)
from .contracts import (
    SlotAddOneContext,
    SlotAddOneRequest,
    SlotAddOneResult,
    SlotLayerInfo,
    SlotTool,
)
from .drill_widgets import DrillLayerCheckBox, DrillLayerRow
from .tokens import COLORS, FONTS, LIGHT_COLORS, SPACING, module_version
from .window_utils import ensure_qt_app, install_smooth_scroll

from .slot_add_one_layout import _RULE_TOOLTIP, _SlotAddOneLayout, _SlotCheckBox, _SlotLayerRow


__all__ = [
    "SlotAddOneContext",
    "SlotAddOneRequest",
    "SlotAddOneResult",
    "SlotAddOneWindow",
    "plan_increment",
]

logger = logging.getLogger(__name__)

class SlotAddOneWindow(_SlotAddOneLayout, BaseToolDialog):
    """槽刀 +2μm 对话框：勾层 → 预览 → 写入。"""

    def __init__(
        self,
        service: Any,
        context: Optional[SlotAddOneContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("槽刀 +2μm", parent, version=module_version("slot_add_one"))
        self._service = service
        self._context = resolved_context
        self._selected: Set[str] = set(resolved_context.default_layers)
        self._rows: Dict[str, _SlotLayerRow] = {}
        self._preview_layer = ""
        self._preview_tools: Tuple[SlotTool, ...] = ()
        self._preview_rows = []
        self._needs_refresh = False

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(780, 520, min_w=660, min_h=440)
        self._pick_initial_preview()

    # ---------- 布局 ----------

    def _selected_layers(self) -> Tuple[str, ...]:
        order = [info.name for info in self._context.layers]
        return tuple(name for name in order if name in self._selected)

    def _rebuild_layer_list(self) -> None:
        infos = self._context.layers
        self._selected &= {info.name for info in infos}
        self._rows = self._layer_card.populate(
            infos,
            lambda info: _SlotLayerRow(
                info,
                info.name in self._selected,
                info.name == self._preview_layer,
                self._on_toggle_layer,
                self._on_preview_layer,
                self.layer_list,
            ),
        )
        tables = dict(self._context.tools_by_layer)
        for name, row in self._rows.items():
            if name not in tables:
                row.show_unread()
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        total_slot = sum(info.slot_count for info in self._context.layers if info.name in self._selected)
        self.count_label.setText(f"已选 {len(self._selected)} 层")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not self._busy and not self._needs_refresh and total_slot > 0)
            self.btn_ok.setText("执行槽刀 +2μm" if not self._busy else "写入中…")
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif self._needs_refresh:
            self.status_label.setText("请核对 Genesis 刀具表后刷新，不要重复执行。")
        elif total_slot == 0:
            self.status_label.setText("所选层没有 shape=slot 的槽孔刀")
        elif not self._busy:
            self.status_label.setText(f"待改写 {total_slot} 把槽孔刀")

    def _sync_preview_highlight(self) -> None:
        for name, row in self._rows.items():
            row.set_previewing(name == self._preview_layer)

    def _pick_initial_preview(self) -> None:
        defaults = [info.name for info in self._context.layers if info.name in self._selected] \
            or [info.name for info in self._context.layers]
        if self._context.default_layers:
            self._preview_layer = self._context.default_layers[0]
        elif defaults:
            self._preview_layer = defaults[0]
        self._sync_preview_highlight()
        if self._preview_layer:
            self._load_preview(self._preview_layer)

    # ---------- 交互 ----------

    def _on_preview_layer(self, name: str) -> None:
        """点击行主体仅切换右侧刀具预览，不改动该层勾选状态。"""
        if self._busy or not name:
            return
        self._load_preview(name)

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy:
            return
        self.feedback_banner.set_banner("info", "")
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
        self.feedback_banner.set_banner("info", "")
        self._selected = {info.name for info in self._context.layers if info.slot_count}
        for name, row in self._rows.items():
            row.set_checked(name in self._selected)
        self._refresh_summary()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self.feedback_banner.set_banner("info", "")
        self._selected.clear()
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(busy, self._layer_card, self.step_combo, self.btn_cancel, self.btn_refresh)
        for row in self._rows.values():
            row.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy and not self._needs_refresh and bool(self._selected))
            self.btn_ok.setText("写入中…" if busy else "执行槽刀 +2μm")
        self.status_label.setText(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _load_preview(self, layer: str) -> None:
        if not layer:
            return
        self._preview_layer = layer
        self._sync_preview_highlight()
        step = self._current_step()
        job = self._context.job
        prefetched = dict(self._context.tools_by_layer)
        if self._context.step == step and layer in prefetched:
            self._render_preview(layer, tuple(prefetched[layer]))
            self._refresh_summary()
            return
        self._set_busy(True, f"正在读取 {layer} 刀具表…")

        def _on_ok(tools: Tuple[SlotTool, ...]) -> None:
            info = SlotLayerInfo(layer, len(tools), sum(t.shape == "slot" for t in tools))
            prefetched[layer] = tools
            self._context = replace(self._context, tools_by_layer=tuple(prefetched.items()),
                                    layers=tuple(info if t.name == layer else t for t in self._context.layers))
            self._rows[layer].set_info(info)
            self._set_busy(False, "")
            self._render_preview(layer, tools)
            self._refresh_summary()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"读取 {layer} 刀具表失败：{exc}")
            self._render_preview(layer, ())

        self.run_async(lambda: self._service.load_tools(job, step, layer), on_success=_on_ok, on_error=_on_err)

    def _render_preview(self, layer: str, tools: Tuple[SlotTool, ...]) -> None:
        self._preview_tools = tuple(tools)
        self._preview_rows.clear()
        for idx in range(self.preview_list.count()):
            old_widget = self.preview_list.itemWidget(self.preview_list.item(idx))
            if old_widget is not None:
                old_widget.setParent(None)
                old_widget.deleteLater()
        self.preview_list.clear()
        changed = sum(1 for tool in tools if tool.changed)
        self.preview_badge.setText(f"{layer} · 改 {changed} 把" if tools else "无刀具")
        repolish(self.preview_badge, badge="countActive" if changed else "count")
        self.preview_list.setVisible(bool(tools))
        self.preview_empty.setVisible(not tools)
        if not tools:
            self.preview_empty.setText(f"图层 {layer} 未读到刀具（可能非钻孔层或刀具表为空）")
            return

        for tool in tools:
            row_w = QFrame(self.preview_list)
            rl = QGridLayout(row_w)
            rl.setContentsMargins(SPACING.sm, 5, SPACING.sm, 5)
            rl.setHorizontalSpacing(SPACING.sm)
            rl.setVerticalSpacing(SPACING.xs)
            rl.setColumnStretch(2, 1)

            num = QLabel(f"#{tool.number}", row_w)
            num.setProperty("role", "monoSmall")
            rl.addWidget(num, 0, 0)

            shape = QLabel(tool.shape or "-", row_w)
            shape.setProperty("badge", "brand" if tool.shape == "slot" else "monoNeutral")
            rl.addWidget(shape, 0, 1)

            if tool.shape == "slot":
                size_text = f"finish {tool.finish_size_um} / drill {tool.drill_size_um} µm"
            else:
                size_text = f"drill {tool.drill_size_um} µm"
            size = QLabel(size_text, row_w)
            size.setProperty("role", "mono")
            rl.addWidget(size, 0, 2)

            result = None
            if tool.changed:
                result = QLabel(f"→ {tool.new_drill_size_um} µm", row_w)
                result.setStyleSheet(
                    f"color: {COLORS.brand_fg}; font-family: '{FONTS.mono}', monospace; "
                    "font-weight: 700; background: transparent; border: none;"
                )
            elif tool.shape == "slot":
                result = QLabel("无改动", row_w)
                result.setProperty("badge", "monoNeutral")
            if result is not None:
                rl.addWidget(result, 0, 3, Qt.AlignVCenter)

            item = QListWidgetItem(self.preview_list)
            self.preview_list.setItemWidget(item, row_w)
            self._preview_rows.append((item, rl, num, shape, size, result))
        self._fit_preview_rows()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and watched is self.preview_list.viewport():
            self._fit_preview_rows()
            self.preview_list.scheduleDelayedItemsLayout()
        return super().eventFilter(watched, event)

    def _fit_preview_rows(self) -> None:
        if not self._preview_rows:
            return
        # 原刀号可跳至四位以上。按当前字体统一列宽，窄栏把完整尺寸移至下一行。
        width = self.preview_list.viewport().width()
        number_width = max(30, max(num.sizeHint().width() for _, _, num, *_ in self._preview_rows))
        shape_width = max(shape.sizeHint().width() for _, _, _, shape, *_ in self._preview_rows)
        for item, grid, num, shape, size, result in self._preview_rows:
            num.setFixedWidth(number_width)
            shape.setFixedWidth(shape_width)
            needed = number_width + shape_width + 2 * SPACING.sm + grid.horizontalSpacing()
            if result is not None:
                needed += grid.horizontalSpacing() + result.sizeHint().width()
                if (width < needed) != (grid.itemAtPosition(0, 3) is None):
                    grid.removeWidget(result)
                    if width < needed:
                        grid.addWidget(result, 2, 0, 1, 4, Qt.AlignRight)
                    else:
                        grid.addWidget(result, 0, 3, Qt.AlignVCenter)
            narrow = width < needed + grid.horizontalSpacing() + size.fontMetrics().horizontalAdvance(size.text())
            if size.wordWrap() != narrow:
                grid.removeWidget(size)
                size.setWordWrap(narrow)
                if narrow:
                    grid.addWidget(size, 1, 0, 1, 4)
                else:
                    grid.addWidget(size, 0, 2)
            height = grid.heightForWidth(width) if narrow else grid.sizeHint().height()
            item.setSizeHint(QSize(0, max(2 * SPACING.lg, height) + SPACING.xs))

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self.feedback_banner.set_banner("info", "")
        self._reload_context(self._current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self.feedback_banner.set_banner("info", "")
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        def _on_loaded(context: SlotAddOneContext) -> None:
            # 公共刷新会保留同料号的下拉选项，刀具表也必须取自该 Step。
            if not step and context.ready and self._current_step() != context.step:
                self._reload_context(self._current_step())
                return
            self._display_context(context)

        self.reload_step_context(step, "正在读取钻孔层与刀具表…", _on_loaded)

    def _display_context(self, context: SlotAddOneContext) -> None:
        self._context = context
        self._needs_refresh = not context.ready
        self._selected = set(context.default_layers)
        self._preview_layer = ""
        self._preview_tools = ()
        self._preview_rows.clear()
        self._rebuild_layer_list()
        self.preview_list.clear()
        self._pick_initial_preview()

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row.refresh_visuals()
        if self._preview_layer:
            self._render_preview(self._preview_layer, self._preview_tools)

    def _on_apply(self) -> None:
        if self._busy or self._needs_refresh:
            return
        layers = self._selected_layers()
        if not layers:
            return
        request = SlotAddOneRequest(job=self._context.job, step=self._current_step(), layers=layers)
        preview = {name: table for name, table in self._context.tools_by_layer if name in layers}
        if request.step != self._context.step or any(name not in preview for name in layers):
            self.show_error("刀具表未就绪", "当前 Step 或所选层的刀具表未完整读取，请刷新后重新确认。")
            return
        self.feedback_banner.set_banner("info", "")
        self._set_busy(True, f"正在改写 {len(layers)} 层的槽孔刀径…")

        def _apply_and_read_back():
            result = self._service.apply(request, preview=preview)
            if not result.ok:
                return result, None
            # 等写入 Runner 退出，再用原有的刷新 RPC 读取实际刀具表。
            fresh = self._service.load_context(request.step)
            if not fresh.ready:
                raise ValueError(fresh.error_message or "未读取到工单和 Step。")
            if (fresh.job.casefold(), fresh.step.casefold()) != (request.job.casefold(), request.step.casefold()):
                raise ValueError(f"刷新后工单或 Step 不一致，实际 {fresh.job}/{fresh.step}。")
            tables = dict(fresh.tools_by_layer)
            expected_layers = tuple(name for name in layers if any(t.changed for t in preview[name]))
            if (result.step.casefold() != request.step.casefold() or not expected_layers
                    or result.layers != expected_layers):
                raise ValueError(f"写入范围与预览不一致，期望 {request.step} {expected_layers}，"
                                 f"实际 {result.step} {result.layers}。")
            for name in result.layers:
                if name not in tables:
                    raise ValueError(f"刷新后未读到 {name} 刀具表。")
                verify_slot_table(f"{request.job}/{request.step}/{name}", preview[name], tables[name], "刷新复核")
            return result, fresh

        def _on_ok(response) -> None:
            result, fresh = response
            if not result.ok:
                # 首层 tools_set 丢失回执时，已确认层也为空。失败后须重新读取刀具表。
                self._needs_refresh = True
                self._set_busy(False, "请核对 Genesis 刀具表后刷新，不要重复执行。")
                self.show_error("改写失败", result.message or "槽刀 +2μm 失败。")
                return
            self._display_context(fresh)
            self._set_busy(False, "刀具表已复核")
            message = (result.message or "已改写槽孔刀径。") + "\n已重新读取并核对刀具表。"
            self.feedback_banner.set_banner("success", message)

        def _on_err(exc: Exception) -> None:
            self._needs_refresh = True
            message = (f"{request.job}/{request.step} 层 {'、'.join(layers)}：{exc}\n"
                       "刀具表可能已写入。请先在 Genesis 核对 Drill Size，再刷新，不要重复执行。")
            logger.error("槽孔+2 复核未通过 %s", message)
            self._set_busy(False, "写入结果未确认，请核对后刷新")
            self.show_error("写入结果未确认", message)

        self.run_async(_apply_and_read_back, on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewSlotAddOneService

        SlotAddOneWindow(_PreviewSlotAddOneService()).show_modal()
