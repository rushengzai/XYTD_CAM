"""单片处理铜皮/DFM 八工具共享前端窗体。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtWidgets import QFrame, QLabel, QLineEdit, QPushButton, QWidget

from xytd_cam.modules.copper_common import MODE_PARTIAL, MODE_WHOLE, pool_label
from xytd_cam.modules.copper_separate import separation_suffix
from .base_dialog import LayerSelectionDialog, SegmentedControl, ToggleOptionRow, repolish
from .char_controls import _SelectionBar, _SelectionBarMixin
from .contracts import (
    DEFAULT_CHAMFER_RADIUS, DEFAULT_GAP_SIZE, DEFAULT_GRID_SPACING, DEFAULT_GRID_WIDTH,
    DEFAULT_HOLE_THRESHOLD, DEFAULT_SMOOTH_MODE, DEFAULT_SUFFIX, DEFAULT_TEARDROP_COPPER,
    DEFAULT_TEARDROP_HOLE, CopperContext, CopperRequest, CopperResult, LayerMeta,
)
from .copper_script_layout import (
    COPPER_WINDOW_DEFS, _CopperLayerRow, _CopperNumberSpin, _CopperScriptLayout,
    _SELECTION_ONLY_TOOLS, _SMOOTH_DESCS,
)
from .tokens import module_version
from .window_utils import bring_to_front, ensure_qt_app, shake_widget

__all__ = ["CopperScriptWindow", "COPPER_WINDOW_DEFS"]


class CopperScriptWindow(_SelectionBarMixin, _CopperScriptLayout, LayerSelectionDialog):
    """单片处理铜皮/DFM 共享弹窗：左卡选层 + 右卡参数 + 底栏异步执行反馈。"""

    def __init__(
        self, service: Any, context: Optional[CopperContext] = None,
        parent: Optional[QWidget] = None, *, tool_id: str = "",
    ) -> None:
        resolved_tool_id = (tool_id or getattr(service, "action", "") or "").strip()
        if resolved_tool_id not in COPPER_WINDOW_DEFS:
            raise ValueError(f"未知的铜皮/DFM 工具标识：{resolved_tool_id!r}")

        self._app = ensure_qt_app()
        self.tool_id = self.action = resolved_tool_id
        self._selection_only = resolved_tool_id in _SELECTION_ONLY_TOOLS
        self._spec = COPPER_WINDOW_DEFS[resolved_tool_id]
        self._service = service
        self._context: CopperContext = context if context is not None else service.load_context()

        super().__init__(self._spec["title"], parent, version=module_version(resolved_tool_id))

        self._param_controls: List[QWidget] = []
        self._number_fields: List[_CopperNumberSpin] = []
        self._preset_groups: List[Tuple[QWidget, List[Tuple[Any, QPushButton]]]] = []

        self.suffix_edit: Optional[QLineEdit] = None
        self.outline_toggle: Optional[ToggleOptionRow] = None
        self.mode_control: Optional[SegmentedControl] = None
        self.partial_hint_box: Optional[QFrame] = None
        self.partial_hint_label: Optional[QLabel] = None
        self.partial_select_button: Optional[QPushButton] = None
        self.separate_preview_box: Optional[QFrame] = None
        self.separate_preview_badge: Optional[QLabel] = None
        self.separate_preview_label: Optional[QLabel] = None
        self.grid_width_edit: Optional[_CopperNumberSpin] = None
        self.grid_spacing_edit: Optional[_CopperNumberSpin] = None
        self.hole_threshold_edit: Optional[_CopperNumberSpin] = None
        self.gap_size_edit: Optional[_CopperNumberSpin] = None
        self.tear_copper_edit: Optional[_CopperNumberSpin] = None
        self.tear_hole_edit: Optional[_CopperNumberSpin] = None
        self.chamfer_radius_edit: Optional[_CopperNumberSpin] = None
        self.smooth_mode_control: Optional[SegmentedControl] = None
        self.smooth_desc_label: Optional[QLabel] = None
        self._selection_bar: Optional[_SelectionBar] = None
        self._done_count = 0

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        if self.partial_select_button is not None:
            self.partial_select_button.clicked.connect(self._on_partial_select)
        self._update_partial_hint(); self._sync_preset_chips(); self._refresh_summary()
        if self._selection_only:
            self.finalize_window(480, min_w=440, min_h=380, auto_height=True)
            self._fit_dynamic_content()
        else:
            self.finalize_window(690, 480, min_w=620, min_h=410)
            self._fit_dynamic_content(self._param_card)

    # ---------- 图层列表 ----------

    def _layer_meta_map(self) -> Dict[str, LayerMeta]:
        return {meta.name: meta for meta in self._context.layers}

    def _layer_names(self) -> Tuple[str, ...]:
        return self._context.copper_layers

    def _rebuild_layer_list(self) -> None:
        if self._selection_only:
            return
        layers = self._layer_names()
        meta_map = self._layer_meta_map()
        self._selected = {name for name in self._selected if name in layers}
        self._rows = self._layer_card.populate(
            layers,
            lambda name: _CopperLayerRow(name, meta_map.get(name), name in self._selected, self._on_toggle_layer, self.layer_list),
        )
        for _key, item in self._layer_card.items:
            hint = item.sizeHint()
            item.setSizeHint(hint.__class__(0, hint.height()))

    # ---------- 模式、预设与实时预览 ----------

    def _current_mode(self) -> str:
        return MODE_PARTIAL if self._selection_only else MODE_WHOLE

    def _apply_number_preset(self, spin: _CopperNumberSpin, value: float) -> None:
        spin.setValue(value)
        self._on_param_edited()

    def _apply_suffix_preset(self, edit: QLineEdit, value: str) -> None:
        edit.setText(value)
        self._on_param_edited()

    def _sync_preset_chips(self) -> None:
        for target, buttons in self._preset_groups:
            if isinstance(target, _CopperNumberSpin):
                raw = target.raw_number_text()
                try:
                    cur_val = float(raw) if raw else None
                except ValueError:
                    cur_val = None
                for val, btn in buttons:
                    tone = "brand" if (cur_val is not None and abs(cur_val - float(val)) < 1e-6) else ""
                    if btn.property("chipTone") != tone:
                        btn.setProperty("chipTone", tone)
                        repolish(btn)
            elif isinstance(target, QLineEdit):
                cur_text = target.text().strip()
                for val, btn in buttons:
                    tone = "brand" if cur_text == str(val) else ""
                    if btn.property("chipTone") != tone:
                        btn.setProperty("chipTone", tone)
                        repolish(btn)

    def _on_param_edited(self) -> None:
        self.hide_result_banner()
        self._sync_preset_chips()
        self._update_separate_preview()

    def _on_smooth_mode_changed(self) -> None:
        self.hide_result_banner()
        if self.smooth_desc_label is not None and self.smooth_mode_control is not None:
            key = str(self.smooth_mode_control.currentData() or DEFAULT_SMOOTH_MODE)
            self.smooth_desc_label.setText(_SMOOTH_DESCS.get(key, _SMOOTH_DESCS["small"]))

    def _set_preview_badge(self, text: str, badge_style: str) -> None:
        if self.separate_preview_badge is None:
            return
        self.separate_preview_badge.setText(text)
        if self.separate_preview_badge.property("badge") != badge_style:
            self.separate_preview_badge.setProperty("badge", badge_style)
            repolish(self.separate_preview_badge)

    def _update_separate_preview(self) -> None:
        if self.separate_preview_label is None or self.suffix_edit is None:
            return
        raw_suffix = self.suffix_edit.text().strip()
        picked = self._selected_layers()
        if not raw_suffix:
            self._set_preview_badge("后缀为空", "warn")
            self.separate_preview_label.setText("请输入铜皮层后缀（如 _cu、_tp），不能为空。")
            self.separate_preview_label.setToolTip("")
            return
        try:
            suffix = separation_suffix(raw_suffix, picked)
        except ValueError as exc:
            self._set_preview_badge("后缀无效", "warn")
            msg = str(exc)
            self.separate_preview_label.setText(msg)
            self.separate_preview_label.setToolTip(msg)
            return

        existing = {meta.name.strip().casefold() for meta in self._context.layers}
        if not picked:
            sample = self._context.copper_layers[0] if self._context.copper_layers else "gtl"
            text = f"勾选图层后预览输出名（示例：{sample} → {sample}{suffix}）"
            self._set_preview_badge("待选层", "monoNeutral")
            self.separate_preview_label.setText(text)
            self.separate_preview_label.setToolTip(text)
            return

        lines: List[str] = []
        conflicts = 0
        for layer in picked:
            out_layer = f"{layer}{suffix}"
            if out_layer.casefold() in existing:
                conflicts += 1
                lines.append(f"{layer} → {out_layer}（已存在）")
            else:
                lines.append(f"{layer} → {out_layer}")
        full_text = "\n".join(lines)
        shown = "\n".join(lines[:5] + [f"… 等共 {len(lines)} 层"]) if len(lines) > 5 else full_text
        self._set_preview_badge(f"冲突 {conflicts} 层" if conflicts else f"输出 {len(lines)} 层", "warn" if conflicts else "countActive")
        self.separate_preview_label.setText(shown)
        self.separate_preview_label.setToolTip(full_text)

    def _update_partial_hint(self) -> None:
        if self.partial_hint_label is None:
            return
        work_layer = (self._context.work_layer or "").strip()
        work_hint = (
            f"（当前工作层：{work_layer}，执行时以 Genesis 实时工作层为准）"
            if work_layer else "（执行时自动读取 Genesis 实时激活工作层）"
        )
        self.partial_hint_label.setText(f"在 Genesis 当前激活工作层点选或框选目标图元，确认参数后点「确定」执行{work_hint}")
        self.partial_hint_label.setVisible(self._selection_only)
        if self.partial_hint_box is not None:
            self.partial_hint_box.setVisible(self._selection_only)

    def _on_toggle_layer(self, name: str) -> None:
        self.hide_result_banner()
        super()._on_toggle_layer(name)

    def _select_all(self) -> None:
        self.hide_result_banner()
        super()._select_all()

    def _clear_selection(self) -> None:
        self.hide_result_banner()
        super()._clear_selection()

    def _refresh_summary(self) -> None:
        locked = self._busy or self._needs_refresh
        self._update_separate_preview()
        if self._selection_only:
            enabled = not locked and self._context.ready
            if self.btn_ok is not None:
                self.btn_ok.setEnabled(enabled)
            if self.partial_select_button is not None:
                self.partial_select_button.setEnabled(enabled)
            if self._context.error_message:
                self._set_status(self._context.error_message)
            elif not locked:
                self._set_status("在 Genesis 当前激活工作层选中目标图元，确认参数后点「确定」执行")
            return

        total = len(self._context.copper_layers)
        picked = len(self._selected_layers())
        self.count_label.setText(f"已选 {picked} / {total} 层")
        badge_name = "countActive" if picked > 0 else "count"
        if self.count_label.property("badge") != badge_name:
            self.count_label.setProperty("badge", badge_name)
            repolish(self.count_label)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not locked and self._context.ready and picked > 0)
        if self._context.error_message:
            self._set_status(self._context.error_message)
        elif not locked:
            self._set_status(
                f"待处理 {picked} 个{pool_label(self.tool_id)}"
                if picked > 0 else f"请至少勾选一个{pool_label(self.tool_id)}（共 {total} 层）"
            )

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        locked = busy or self._needs_refresh
        self.set_busy_controls(busy, self.btn_cancel, self.btn_refresh)
        if hasattr(self, "_layer_card"):
            self._layer_card.set_enabled(not locked)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not locked)
        for ctrl in self._param_controls:
            (ctrl.set_enabled if hasattr(ctrl, "set_enabled") else ctrl.setEnabled)(not locked)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not locked and self._context.ready and (True if self._selection_only else len(self._selected_layers()) > 0))
            self.btn_ok.setText("执行中…" if busy else "确定")
        if self.partial_select_button is not None:
            self.partial_select_button.setEnabled(not locked and self._context.ready)
        self._set_status(text or ("执行中…" if busy else ""))

    # ---------- 刷新与切 Step ----------

    def _reload_context(self, step: Optional[str]) -> None:
        previous_job = self._context.job.strip().casefold()
        selected = set(self._selected)
        self.hide_result_banner()
        if not self._selection_only:
            self._clear_selection()
        self._needs_refresh = True

        def _on_loaded(context: CopperContext) -> None:
            self._needs_refresh = False
            if not self._selection_only:
                if context.ready and previous_job and previous_job == context.job.strip().casefold():
                    self._selected = {name for name in selected if name in context.copper_layers}
                else:
                    self._selected.clear()
                self._rebuild_layer_list()
            self._update_partial_hint()
            self._set_busy(False)
            self._refresh_summary()

        self.reload_step_context(step, "正在读取图层…", _on_loaded)

    # ---------- 参数校验与请求构建 ----------

    def _fail_param(self, widget: QWidget, msg: str) -> bool:
        self._set_status(msg)
        shake_widget(widget)
        self.show_error("参数设置错误", msg)
        return False

    def _validate_params(self, layers: Tuple[str, ...]) -> bool:
        if self.suffix_edit is not None:
            raw_suffix = self.suffix_edit.text().strip()
            if not raw_suffix:
                return self._fail_param(self.suffix_edit, "请输入铜皮层后缀（如 _cu、_tp），不能为空。")
            try:
                separation_suffix(raw_suffix, layers)
            except ValueError as exc:
                return self._fail_param(self.suffix_edit, str(exc))

        parsed: Dict[_CopperNumberSpin, float] = {}
        for spin in self._number_fields:
            text, err = spin.validate_value()
            if err or text is None:
                return self._fail_param(spin, err)
            parsed[spin] = float(text)

        if self.grid_width_edit is not None and self.grid_spacing_edit is not None:
            if parsed[self.grid_spacing_edit] <= parsed[self.grid_width_edit]:
                return self._fail_param(
                    self.grid_spacing_edit,
                    f"网格步距必须大于网格线宽（当前步距 {self.grid_spacing_edit.raw_number_text()} µm，"
                    f"线宽 {self.grid_width_edit.raw_number_text()} µm）。",
                )
        return True

    def _spin_value(self, spin: Optional[_CopperNumberSpin], default: str) -> str:
        if spin is None:
            return default
        text, err = spin.validate_value()
        if err or text is None:
            raise ValueError(err)
        return text

    def _build_request(self, layers: Tuple[str, ...]) -> CopperRequest:
        if self.suffix_edit is not None:
            suffix = self.suffix_edit.text().strip()
            if not suffix:
                raise ValueError("请输入铜皮层后缀（如 _cu、_tp），不能为空。")
        else:
            suffix = DEFAULT_SUFFIX
        return CopperRequest(
            job=self._context.job, step=self.current_step(), action=self.tool_id, mode=self._current_mode(),
            work_layer="" if self._selection_only else self._context.work_layer,
            layers=() if self._selection_only else layers, suffix=suffix,
            outline=self.outline_toggle.is_checked() if self.outline_toggle is not None else False,
            grid_width=self._spin_value(self.grid_width_edit, DEFAULT_GRID_WIDTH),
            grid_spacing=self._spin_value(self.grid_spacing_edit, DEFAULT_GRID_SPACING),
            hole_threshold=self._spin_value(self.hole_threshold_edit, DEFAULT_HOLE_THRESHOLD),
            teardrop_copper=self._spin_value(self.tear_copper_edit, DEFAULT_TEARDROP_COPPER),
            teardrop_hole=self._spin_value(self.tear_hole_edit, DEFAULT_TEARDROP_HOLE),
            gap_size=self._spin_value(self.gap_size_edit, DEFAULT_GAP_SIZE),
            chamfer_radius=self._spin_value(self.chamfer_radius_edit, DEFAULT_CHAMFER_RADIUS),
            smooth_mode=str(self.smooth_mode_control.currentData() or DEFAULT_SMOOTH_MODE) if self.smooth_mode_control is not None else DEFAULT_SMOOTH_MODE,
        )

    def _validate_run_layers(self) -> Optional[Tuple[str, ...]]:
        if self._selection_only:
            return ()
        layers = self._selected_layers()
        if not layers:
            self.show_error("未选择图层", f"请至少勾选一个要处理的{pool_label(self.tool_id)}。")
            return None
        return layers

    # ---------- 连续框选（保留阶段 1 HUD 实时层同步与参数摘要） ----------

    def _selection_exit_summary(self, count: int) -> str:
        return f"框选完成，共转换 {count} 组" if count else "已退出框选，未执行转换"

    def _on_partial_select(self) -> None:
        if self._busy or self._needs_refresh or not self._context.ready or not self._selection_only:
            return
        if not self._validate_params(()):
            return
        self.hide_result_banner()
        title = self._spec["title"]
        if self.tool_id == "copper_to_mesh":
            gw = self._spin_value(self.grid_width_edit, DEFAULT_GRID_WIDTH)
            gs = self._spin_value(self.grid_spacing_edit, DEFAULT_GRID_SPACING)
            summary = f"{title} · 线宽 {gw} µm · 步距 {gs} µm"
        elif self.tool_id == "mesh_to_copper":
            summary = f"{title} · 最大填孔 {self._spin_value(self.hole_threshold_edit, DEFAULT_HOLE_THRESHOLD)} µm"
        else:
            summary = f"{title} · 局部模式 · 当前工作层"
        self._open_selection_bar(
            summary, work_layer="", on_execute=self._on_selection_execute, on_cancel=self._on_selection_cancel,
            status_message="已让位到 Genesis，请在图形上框选目标图元",
            title=f"连续框选 · {title}",
            hint="请在 Genesis 图形上框选目标图元，选好后按 Space 或点「执行转换」。",
            execute_text="执行转换", busy_text="转换中…", done_prefix="已转换", done_unit="组",
            idle_tip="可继续框选下一组", object_name="copperPartialSelectionBar", window_title=f"{title} · 框选栏",
        )

    def _on_selection_execute(self) -> None:
        if self._busy or self._needs_refresh or not self._selection_only or self._selection_bar is None:
            return
        bar, title = self._selection_bar, self._spec["title"]
        try:
            request = self._build_request(())
        except ValueError as exc:
            bar.set_done_count(self._done_count, str(exc), is_error=True)
            return
        self._set_busy(True, f"正在执行{title}…")
        bar.set_busy(True)

        def _finish(ok: bool, raw: str, actual_layer: str = "") -> None:
            self._set_busy(False)
            if self._selection_bar is not bar:
                return
            bar.set_busy(False)
            if ok:
                self._done_count += 1
                shown_layer = (actual_layer or "").strip()
                if shown_layer:
                    bar.set_work_layer(shown_layer)
                bar.set_done_count(self._done_count, f"{f'层 {shown_layer} ' if shown_layer else ''}已转换，可继续框选")
            else:
                bar.set_done_count(self._done_count, f"上组失败：{self._format_selection_error(raw)}", is_error=True)
            bring_to_front(bar, keep_on_top=True)

        self.run_async(
            lambda: self._service.run(request),
            on_success=lambda result: _finish(result.ok, result.message or "执行失败", result.work_layer),
            on_error=lambda exc: _finish(False, str(exc) or exc.__class__.__name__),
        )

    def _on_selection_cancel(self) -> None:
        if self._busy:
            return
        count = self._done_count
        summary = self._selection_exit_summary(count)
        self._restore_from_selection(summary)
        if count > 0:
            self.show_result_banner(summary, "")

    def _on_run(self) -> None:
        if self._busy or self._needs_refresh or not self._context.ready:
            return
        layers = self._validate_run_layers()
        if layers is None or not self._validate_params(layers):
            return
        self.hide_result_banner()
        title = self._spec["title"]
        request = self._build_request(layers)
        self._set_busy(True, f"正在执行{title}…")

        def _on_ok(result: CopperResult) -> None:
            raw_msg = (result.message or "").strip()
            if not result.ok:
                detail = raw_msg or f"{title}执行失败。"
                self._set_busy(False, detail.splitlines()[0])
                self.status_label.setToolTip(detail)
                self.show_error(f"{title}失败", detail)
                return
            lines = [line.strip() for line in raw_msg.splitlines() if line.strip()]
            summary = lines[0] if lines else f"{title}完成"
            banner_text = "\n".join(lines[:3]) if len(lines) <= 3 else "\n".join(lines[:2] + [f"… 共 {len(lines)} 条详情"])
            self._set_busy(False, summary)
            self.status_label.setToolTip(raw_msg or summary)
            self.show_result_banner(banner_text, "")
            self.result_text.setToolTip(raw_msg or summary)

        def _on_err(exc: Exception) -> None:
            detail = str(exc).strip() or exc.__class__.__name__
            self._set_busy(False, f"{title}失败：{detail.splitlines()[0]}")
            self.status_label.setToolTip(detail)
            self.show_error(f"{title}失败", detail)

        self.run_async(lambda: self._service.run(request), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        if self.smooth_mode_control is not None:
            self.smooth_mode_control._sync_styles()
            self.smooth_mode_control.update()
        if self.outline_toggle is not None:
            self.outline_toggle.update()
        for _target, buttons in self._preset_groups:
            for _val, btn in buttons:
                repolish(btn)
        if self.separate_preview_badge is not None:
            repolish(self.separate_preview_badge)
        self._refresh_selection_bar_theme()

    def _cleanup_on_close(self) -> None:
        self._close_selection_bar()
        super()._cleanup_on_close()
