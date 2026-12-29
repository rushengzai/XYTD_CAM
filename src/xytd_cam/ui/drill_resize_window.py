"""钻孔检查与取整前端窗体：左侧选钻孔层，右侧按层预览补偿前后孔径（mm），内联二次确认后安全写回并复核。"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtWidgets import QApplication, QWidget

from .base_dialog import BaseToolDialog, repolish
from xytd_cam.contracts import (
    DrillResizeContext, DrillResizePick, DrillResizeRequest, DrillResizeResult, SlotTool,
)
from .tokens import module_version
from .window_utils import ensure_qt_app
from .drill_resize_layout import _DrillResizeLayout, _valid_tools
from .drill_resize_rows import (
    _DrillResizeInteractionMixin, _ResizeLayerRow, _ToolCheckBox, _ResizePreviewRow,
)


__all__ = ["DrillResizeContext", "DrillResizePick", "DrillResizeRequest", "DrillResizeResult", "DrillResizeWindow"]
logger = logging.getLogger(__name__)


def __getattr__(name: str):
    """按需保留窗口原有的规则导出，解析工厂时不加载服务。"""
    if name in ("compensated_size", "needs_compensation", "plan_compensation", "select_safe", "write_order"):
        from xytd_cam.modules.drill import resize
        return getattr(resize, name)
    if name in ("format_mm", "verify_slot_table"):
        from xytd_cam.modules.drill import table
        return getattr(table, name)
    raise AttributeError(name)


def _need_numbers(tools: Tuple[SlotTool, ...]) -> Tuple[int, ...]:
    from xytd_cam.modules.drill.resize import needs_compensation

    return tuple(tool.number for tool in _valid_tools(tools) if tool.shape == "hole" and needs_compensation(tool.drill_size_um))


class _ToolIndex:
    """仅索引当前不可变上下文的预览数据。实际勾选和写后回读不进入索引。"""

    def __init__(self, context: DrillResizeContext) -> None:
        self.context = context
        self.tables = dict(context.tools_by_layer)
        self.order = {info.name: index for index, info in enumerate(context.layers)}
        self.needs = {layer: _need_numbers(tools) for layer, tools in self.tables.items()}
        self.empty = {(layer, n) for layer, n, count in context.counts if count <= 0}
        self.eligible = {(layer, number) for layer in self.order for number in self.needs.get(layer, ())} - self.empty
        self.editable_holes = {(layer, t.number) for layer in self.order
                               for t in _valid_tools(self.tables.get(layer, ())) if t.shape == "hole"} - self.empty
        self.diameters = dict(context.diameters)
        self.failed = tuple(name for name, values in context.diameters if values is None)
        self.all_sizes = tuple((name, number, size) for name, values in context.diameters
                               for number, size in values or ())


class DrillResizeWindow(_DrillResizeInteractionMixin, _DrillResizeLayout, BaseToolDialog):
    """钻孔检查与取整对话框：选层预览 → 内联确认 → 安全写回并全字段复核。"""

    def __init__(self, service: Any, context: Optional[DrillResizeContext] = None,
                 parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("钻孔取整", parent, version=module_version("drill_resize"))
        self._service = service
        self._context = resolved_context
        self._index = _ToolIndex(resolved_context)
        self._custom_targets: Dict[Tuple[str, int], int] = {}
        self._custom_errors: Dict[Tuple[str, int], str] = {}
        self._custom_inputs: Dict[Tuple[str, int], str] = {}
        self._ruler_layer = ""
        self._reset_selection()
        self._rows: Dict[str, _ResizeLayerRow] = {}
        self._preview_layer = ""
        self._preview_tools: Tuple[SlotTool, ...] = ()
        self._preview_rows: List[_ResizePreviewRow] = []
        self._needs_refresh = not resolved_context.ready
        self._diameters_stale = False
        self._confirming = False

        self._build_layout()
        self._rebuild_layer_list()
        self._sync_context_banner()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(940, 660, min_w=840, min_h=540)
        self._pick_initial_preview()
        if self._needs_refresh:
            self._set_busy(False, self._context.error_message)

    # ---------- 数据辅助 ----------

    @property
    def _tool_index(self) -> _ToolIndex:
        # 基类刷新和写后独立刷新都会替换上下文，同名工单或 Step 也必须重建。
        if self._index.context is not self._context:
            self._index = _ToolIndex(self._context)
        return self._index

    def _tables_map(self) -> Dict[str, Tuple[SlotTool, ...]]:
        return self._tool_index.tables.copy()

    def _is_unread(self, layer: str) -> bool:
        return layer not in self._tool_index.tables

    def _tools_of(self, layer: str) -> Tuple[SlotTool, ...]:
        return tuple(self._tool_index.tables.get(layer, ()))

    def _effective_eligible(self) -> set:
        return self._tool_index.eligible | (set(self._custom_targets) & self._tool_index.editable_holes)

    def _need_numbers(self, layer: str) -> Tuple[int, ...]:
        eligible = self._effective_eligible()
        nums = list(dict.fromkeys((*self._tool_index.needs.get(layer, ()),
                                   *(n for lyr, n in self._custom_targets if lyr == layer))))
        return tuple(n for n in nums if (layer, n) in eligible and (layer, n) not in self._reasons)

    def _layer_fully_selected(self, layer: str) -> bool:
        needs = self._need_numbers(layer)
        return bool(needs) and all((layer, number) in self._picked for number in needs)

    def _selected_layers(self) -> Tuple[str, ...]:
        return tuple(info.name for info in self._context.layers if self._layer_fully_selected(info.name))

    def _layer_selected_count(self, layer: str) -> int:
        return sum((layer, number) in self._picked for number in set(self._need_numbers(layer)))

    def _picked_picks(self) -> Tuple[DrillResizePick, ...]:
        from xytd_cam.modules.drill.resize import compensated_size, needs_compensation

        index = self._tool_index
        picked = sorted(self._picked & self._effective_eligible(), key=lambda item: (index.order[item[0]], item[1]))
        result = []
        for layer, number in picked:
            tool = next((t for t in self._tools_of(layer) if t.number == number), None)
            target = self._custom_targets.get((layer, number), 0)
            if tool is not None and needs_compensation(tool.drill_size_um) and target == compensated_size(tool.drill_size_um):
                target = 0
            result.append(DrillResizePick(layer, number, target))
        return tuple(result)

    def _reset_selection(self):
        from xytd_cam.modules.drill.resize import select_safe

        self._wanted = self._tool_index.eligible.copy() if self._context.ready else set()
        self._picked, self._reasons = select_safe(self._context, self._wanted, targets=self._custom_targets)

    # ---------- 确认态 ----------

    def _enter_confirm(self, picks: Tuple[DrillResizePick, ...]) -> None:
        layers = tuple(dict.fromkeys(pick.layer for pick in picks))
        mode_text = "按设定目标孔径补整" if any(p.target_um for p in picks) else "按 0.05 mm 就近取整"
        self._confirming = True
        self.confirm_bar.show_prompt(
            f"即将在 {self._current_step()} 对 {'、'.join(layers)} 共 {len(picks)} 把钻孔刀{mode_text}，"
            "写入后不可撤销。请再次点击「确认写入」执行。"
        )
        self._refresh_summary()

    # ---------- 交互 ----------

    def _on_preview_layer(self, name: str) -> None:
        """点击行主体仅切换右侧刀具预览，不改动该层勾选状态。"""
        if self._busy or self._needs_refresh or not name:
            return
        self._load_preview(name)

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy or self._needs_refresh:
            return
        needs = self._need_numbers(name)
        if not needs:
            return
        self._cancel_confirm()
        keys = {key for key in self._effective_eligible() if key[0] == name}
        if self._layer_fully_selected(name):
            self._wanted.difference_update(keys)
        else:
            self._wanted.update(keys)
        self._recalculate()
        if name != self._preview_layer:
            self._load_preview(name)

    def _on_toggle_tool(self, layer: str, number: int, checked: bool) -> None:
        if self._busy or self._needs_refresh:
            return
        self._cancel_confirm()
        key = layer, number
        if checked:
            self._wanted.add(key)
        else:
            self._wanted.discard(key)
        self._recalculate()

    def _select_all(self) -> None:
        if self._busy or self._needs_refresh:
            return
        self._cancel_confirm()
        self._wanted = self._effective_eligible().copy()
        self._recalculate()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._cancel_confirm()
        self._wanted.clear()
        self._recalculate()

    def _recalculate(self):
        from xytd_cam.modules.drill.resize import select_safe

        wanted = {key for key in self._wanted if key not in self._custom_errors}
        picked, reasons = select_safe(self._context, wanted, targets=self._custom_targets)
        self._picked = picked
        self._reasons = {**reasons, **{key: text for key, text in self._custom_errors.items() if key in self._wanted}}
        for name, row in self._rows.items():
            row.set_metrics(row.info, len(self._need_numbers(name)),
                            len(_valid_tools(self._tools_of(name))), self._is_unread(name))
        self._mark_risks()
        self._sync_layer_rows()
        self._apply_selection_to_preview()
        self._refresh_summary()

    def _apply_selection_to_preview(self) -> None:
        if not self._preview_layer:
            return
        self._sync_preview_checks(self._preview_layer)
        self._update_preview_badge(
            self._preview_layer,
            self._layer_selected_count(self._preview_layer),
            unread=self._is_unread(self._preview_layer),
        )

    # ---------- 状态 ----------

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _refresh_summary(self) -> None:
        self._update_analysis()
        self._update_diameters()
        picked = len(self._picked & self._effective_eligible())
        selected_layers = self._selected_layers()
        self.count_label.setText(f"已选 {len({k[0] for k in self._picked})} 层")
        locked = self._busy or self._needs_refresh
        can_apply = (not locked) and self._context.ready and picked > 0
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can_apply)
            if self._busy:
                self.btn_ok.setText("补偿中…")
            elif self._confirming and can_apply:
                self.btn_ok.setText("确认写入")
            else:
                self.btn_ok.setText("执行补偿")
        if self._context.error_message:
            self._set_status(self._context.error_message)
        elif self._needs_refresh:
            self._set_status("请核对 Genesis 刀具表后点击「刷新」，不要重复执行。")
        elif not self._busy:
            has_custom = any(k in self._custom_targets for k in self._picked)
            if self._confirming and picked:
                self._set_status(f"待确认：将补偿 {picked} 把钻孔刀（点击「确认写入」立即写回）")
            elif picked:
                note = "含自定义目标孔径" if has_custom else "按 0.05 mm 就近取整"
                self._set_status(f"待补偿 {picked} 把刀（{note}）")
            else:
                self._set_status("请勾选需要补偿的刀（左侧勾选整层或右侧逐刀勾选）")
        if hasattr(self, "btn_reset_targets"):
            has_edits = bool(self._custom_targets or self._custom_errors or self._custom_inputs)
            self.btn_reset_targets.setVisible(has_edits)
            self.btn_reset_targets.setEnabled(has_edits and not locked)
        repolish(self.count_label, badge="countActive" if selected_layers else "count")
        self._update_badges(picked)

    def _update_badges(self, picked: int) -> None:
        if self._preview_layer and self._is_unread(self._preview_layer):
            repolish(self.preview_badge, badge="danger")
        else:
            repolish(self.preview_badge, badge="countActive" if picked else "count")

    def _set_busy(self, busy: bool, text: str = "", *, stale_diameters: bool = True) -> None:
        locked = busy or self._needs_refresh
        if stale_diameters and (busy or (self._needs_refresh and self._context.ready)):
            self._diameters_stale = True
            self._update_diameters()
        self.set_busy_controls(busy, self.btn_cancel, self.btn_refresh)
        self._layer_card.setEnabled(not locked)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy and (not locked or not self._context.ready))
        for row in self._rows.values():
            row.setEnabled(not locked)
        for row in self._preview_rows:
            row.setEnabled(not locked)
        if self.btn_ok is not None:
            can_apply = (not locked) and self._context.ready and not self._picked.isdisjoint(self._effective_eligible())
            self.btn_ok.setEnabled(can_apply)
            if busy:
                self.btn_ok.setText("补偿中…")
            elif self._confirming and can_apply:
                self.btn_ok.setText("确认写入")
            else:
                self.btn_ok.setText("执行补偿")
        self._update_locate_state()
        if text or busy:
            self._set_status(text or "补偿中…")
        QApplication.processEvents()

    # ---------- 刷新与执行 ----------

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy or (self._needs_refresh and self._context.ready):
            return
        self._clear_active_ruler_quietly()
        self._picked.clear()
        self._cancel_confirm()
        self._reload_context(self._current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._clear_active_ruler_quietly()
        self._picked.clear()
        self._cancel_confirm()
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        def _on_loaded(context: DrillResizeContext) -> None:
            if not step and context.ready and self._current_step() != context.step:
                self._reload_context(self._current_step())
                return
            self._display_context(context)
            self._sync_context_banner()

        self.reload_step_context(step, "正在检查孔距并核对刀具表…", _on_loaded)

    def _display_context(self, context: DrillResizeContext) -> None:
        self._context = context
        self._custom_targets.clear()
        self._custom_errors.clear()
        self._custom_inputs.clear()
        self._diameters_stale = False
        self._needs_refresh = not context.ready
        self._confirming = False
        self.confirm_bar.clear_prompt()
        self._reset_selection()
        self._preview_layer = ""
        self._preview_tools = ()
        self._clear_preview_list()
        self._rebuild_layer_list()
        self._set_busy(False, "")
        self._pick_initial_preview()

    def _cleanup_on_close(self) -> None:
        self._clear_active_ruler_quietly()
        super()._cleanup_on_close()

    def _lock_after_failure(self, banner_text: str, status_text: str) -> None:
        self._needs_refresh = True
        self._confirming = False
        self.confirm_bar.clear_prompt()
        self._set_busy(False, status_text)
        self.feedback_banner.set_banner("danger", banner_text)
        self._set_status(status_text, banner_text)

    def _on_apply(self) -> None:
        from xytd_cam.modules.drill.resize import plan_compensation, write_order
        from xytd_cam.modules.drill.table import verify_slot_table

        if self._busy or self._needs_refresh or not self._context.ready:
            return
        self._commit_pending_targets()
        if any(key in self._wanted for key in self._custom_errors):
            self._set_status("目标孔径有误，请按提示修正后再执行")
            return
        picks = self._picked_picks()
        if not picks:
            self._set_status("请勾选需要补偿的刀（左侧勾选整层或右侧逐刀勾选）")
            return

        if not self._confirming:
            self._enter_confirm(picks)
            return

        step = self._current_step()
        layers = tuple(dict.fromkeys(pick.layer for pick in picks))
        tables_before = self._tables_map()
        if step != self._context.step or any(name not in tables_before for name in layers):
            self._cancel_confirm()
            self.feedback_banner.set_banner("warn", "当前 Step 或所选层的刀具表未完整读取，请刷新后重新确认。")
            self._set_status("刀具表未就绪，请先刷新")
            return

        pick_targets = {(pick.layer, pick.tool_number): pick.target_um for pick in picks if pick.target_um}
        try:
            layers = write_order(self._context, self._picked, layers, targets=pick_targets)
        except ValueError as exc:
            self._cancel_confirm()
            self.feedback_banner.set_banner("warn", str(exc))
            return
        preview = {name: tables_before[name] for name in layers}
        expected_plans: Dict[str, Tuple[SlotTool, ...]] = {}
        by_layer: Dict[str, List[int]] = {}
        for pick in picks:
            by_layer.setdefault(pick.layer, []).append(pick.tool_number)
        for name in layers:
            overrides = {n: pick_targets[(name, n)] for n in by_layer[name] if (name, n) in pick_targets}
            planned, _ = plan_compensation(preview[name], by_layer[name], overrides)
            expected_plans[name] = planned

        request = DrillResizeRequest(job=self._context.job, step=step, picks=picks, snapshot=self._context.snapshot)
        self._confirming = False
        self.confirm_bar.clear_prompt()
        self._set_busy(True, f"正在补偿 {len(picks)} 把钻孔刀…")

        def _apply_and_read_back():
            # 异常可能发生在 tools_set 之后，任何失败都交由下方的锁定流程处理。
            from xytd_cam.modules.drill.table import verify_slot_table

            result = self._service.apply(request, preview=preview)
            if not result.ok:
                return result, None
            fresh = self._service.load_context(request.step)
            if not fresh.ready:
                raise ValueError(fresh.error_message or "刷新后未读取到工单和 Step。")
            if (fresh.job.casefold(), fresh.step.casefold()) != (request.job.casefold(), request.step.casefold()):
                raise ValueError(f"刷新后工单或 Step 不一致，实际 {fresh.job}/{fresh.step}。")
            changed_keys = {(pick.layer, pick.tool_number) for pick in picks}
            for edge in fresh.clearances:
                if edge.gap_um < 100 and changed_keys.intersection((edge.first, edge.second)):
                    raise ValueError(f"写后孔距不足 {edge.gap_um:.4f} µm，{edge.location}。")
            fresh_tables = dict(fresh.tools_by_layer)
            expected_layers = tuple(name for name in layers if any(t.changed for t in expected_plans[name]))
            if (
                result.step.casefold() != request.step.casefold()
                or not expected_layers
                or result.layers != expected_layers
            ):
                raise ValueError(
                    f"写入范围与预览不一致，期望 {request.step} {expected_layers}，"
                    f"实际 {result.step} {result.layers}。"
                )
            for name in result.layers:
                if name not in fresh_tables:
                    raise ValueError(f"刷新后未读到 {name} 刀具表。")
                verify_slot_table(
                    f"{request.job}/{request.step}/{name}",
                    expected_plans[name],
                    fresh_tables[name],
                    "刷新复核",
                )
            return result, fresh

        def _on_ok(response) -> None:
            result, fresh = response
            if not result.ok:
                detail = (result.message or "钻孔检查与取整失败。").strip()
                self._lock_after_failure(
                    detail,
                    "请核对 Genesis 刀具表后点击「刷新」，不要重复执行。",
                )
                return
            self._display_context(fresh)
            summary = (result.message or "已完成钻孔检查与取整。").strip()
            self.feedback_banner.set_banner("success", f"{summary}\n已重新读取并核对刀具表。")
            self._set_status(summary.splitlines()[0], summary)

        def _on_err(exc: Exception) -> None:
            message = (
                f"{request.job}/{request.step} 层 {'、'.join(layers)}：{exc}\n"
                "刀具表可能已写入。请先在 Genesis 核对 Drill Size，再点击「刷新」，不要重复执行。"
            )
            logger.error("钻孔检查与补整复核未通过 %s", message)
            self._lock_after_failure(message, "写入结果未确认，请核对后刷新")

        self.run_async(_apply_and_read_back, on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row.refresh_visuals()
        for row in self._preview_rows:
            row.apply_theme_style()
            row.check_box.update()
        self.feedback_banner.refresh()
        self._refresh_summary()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewDrillResizeService

        DrillResizeWindow(_PreviewDrillResizeService()).show_modal()
