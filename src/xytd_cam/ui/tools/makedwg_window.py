"""生成单体图前端窗体（默认 0 选中、单栏极简选层、平滑滚轮）。"""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from PyQt5.QtCore import QEvent
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QWidget,
)

from xytd_cam.modules.makedwg.layout import (
    DEFAULT_FRAME_CONFIG,
    save_makedwg_layout_defaults,
)

from xytd_cam.modules.makedwg.rules import default_rules, load_rules
from ..widgets.base_dialog import (
    show_confirm_dialog,
    BaseToolDialog,
    progress_key,
    repolish,
    tool_progress,
)
from xytd_cam.contracts import (
    LayerMeta,
    MakeDwgContext,
    MakeDwgExportRequest,
    MakeDwgExportResult,
    MakeDwgFrameConfig,
    MakeDwgRequest,
    MakeDwgResult,
    SmtBom,
)
from .makedwg_preview_params import _BOM_POSITIONS
from .makedwg_preview import MakeDwgLayoutPreviewDialog, _LayoutOptions
from ..theme.tokens import APP_TITLE_MAKEDWG, module_version
from ..widgets.window_utils import ensure_qt_app, shake_widget

from .makedwg_controls import _LayerRowWidget, MakeDwgFrameDialog
from .makedwg_panels import _MakedwgPanels
from .makedwg_progress import _DwgProgress, _MakedwgProgress


__all__ = [
    "LayerMeta",
    "MakeDwgContext",
    "MakeDwgFrameConfig",
    "MakeDwgFrameDialog",
    "MakeDwgLayoutPreviewDialog",
    "MakeDwgRequest",
    "MakeDwgResult",
    "MakeDwgWindow",
]


class MakeDwgWindow(_MakedwgPanels, _MakedwgProgress, BaseToolDialog):
    """生成单体图对话框：清爽单栏、默认 0 选中、快捷一键勾层。"""

    def __init__(
        self,
        service: Any,
        context: Optional[MakeDwgContext] = None,
        parent: Optional[QWidget] = None,
        *,
        progress: Optional[Dict[Tuple[str, str], _DwgProgress]] = None,
    ) -> None:
        self._app = ensure_qt_app()
        super().__init__(self._title_text(), parent, version=module_version(self._tool_id()))
        self._service = service
        self._progress = tool_progress(service, progress)
        self._context = context if context is not None else self._load_context()
        self._layers: List[LayerMeta] = list(self._context.layers)
        self._selected: Set[str] = set()
        self._row_widgets: Dict[str, _LayerRowWidget] = {}
        self._generated_layer = ""
        self._generated_layers: Tuple[str, ...] = ()
        self._generated_from: FrozenSet[str] = frozenset()
        self._exported = False
        self._blocked = False
        self._options = self._generated_options = _LayoutOptions()
        self._canvas_digest = self._frame_digest = ""
        self._created_layers: Tuple[str, ...] = ()
        self._frame_config = DEFAULT_FRAME_CONFIG
        self._bom: Optional[SmtBom] = None
        self._resolved_bom_placement = ""
        self._overrides = self._units = self._labels = ()
        self._rules = None
        self._rule_error = ""
        if self._frame_variant() == "dwg":
            try:
                self._rules = load_rules()
            except (OSError, ValueError) as exc:
                self._rules = default_rules()
                self._rule_error = f"配置读取失败，请在图层规则设置中核对并保存或恢复备份。{exc}"

        self._build_layout()
        self._set_status(self._restore_progress())
        if self._rule_error:
            self.validation_banner.set_banner("warn", self._rule_error)
        self.window_closed.connect(self._save_progress)
        self.bind_standard_shortcuts(on_confirm=self._on_primary_action, on_cancel=self._on_cancel)
        width, height, min_w, min_h = self._window_size_spec()
        self.finalize_window(width, height, min_w=min_w, min_h=min_h)
        self._fit_dynamic_content(self.validation_banner)
        self.validation_banner.installEventFilter(self)

    def eventFilter(self, watched, event):
        # BOM 和导出区展开期间，常规高度同步会等动画结束。告警出现时先为横幅留出空间。
        if watched is self.validation_banner and event.type() == QEvent.Show:
            self._sync_content_height()
        return super().eventFilter(watched, event)

    def _window_size_spec(self) -> Tuple[int, int, int, int]:
        return (640, 700, 540, 600)

    def _tool_id(self) -> str:
        return "makedwg"

    def _title_text(self) -> str:
        return APP_TITLE_MAKEDWG

    def _drawing_label(self) -> str:
        return "单体图"

    def _frame_variant(self) -> str:
        return "dwg"

    def _output_suffix(self) -> str:
        return "-dwg"

    def _output_names(self, step: str) -> Tuple[str, ...]:
        return (f"{step}{self._output_suffix()}",)

    def _output_label(self, step: str) -> str:
        return " / ".join(self._output_names(step))

    def _export_busy_text(self) -> str:
        return f"正在导出 {self._context.job.upper()}-{self._drawing_label()}.dxf…"

    def _export_dir_title(self) -> str:
        return "导出单体图 DXF（→ DWG）"

    def _enable_layer_search(self) -> bool:
        return True

    def _layer_empty_text(self) -> str:
        return "未匹配到符合条件的图层"

    def _layer_card_actions(self):
        return (
            ("线路", self._select_signal_layers),
            ("板层", self._select_board_layers),
            ("清空", self._clear_selection),
        )

    def _visible_layers(self) -> List[LayerMeta]:
        return list(self._layers)

    def _make_layer_row(self, layer: LayerMeta) -> _LayerRowWidget:
        if self._rules is not None:
            layer = replace(layer, side=self._resolved_sides.get(layer.name, layer.side))
        return _LayerRowWidget(layer, layer.name in self._selected, self._toggle_layer, self.layer_list)

    def _clear_validation(self) -> None:
        if hasattr(self, "validation_banner"):
            self.validation_banner.set_banner("info", "")

    def hide_result_banner(self) -> None:
        super().hide_result_banner()
        self._clear_validation()

    def _on_dir_changed(self) -> None:
        self.hide_result_banner()

    def _warn_missing_output_dir(self) -> None:
        text = "请先选择料号文件夹或导出目录。"
        self.validation_banner.set_banner("warn", text)
        self._set_status(text)
        self.dir_card.path_input.setFocus()
        shake_widget(self.dir_card.path_input)

    def _toggle_layer(self, name: str) -> None:
        if self._busy:
            return
        self._clear_validation()
        if name in self._selected:
            self._selected.remove(name)
        else:
            self._selected.add(name)
        widget = self._row_widgets.get(name)
        if widget is not None:
            widget.set_checked(name in self._selected)
        self._update_count_state()

    def _apply_selection(self, predicate) -> None:
        if self._busy:
            return
        self._clear_validation()
        self._selected = {layer.name for layer in self._visible_layers() if predicate(layer)}
        for name, widget in self._row_widgets.items():
            widget.set_checked(name in self._selected)
        self._update_count_state()

    def _select_board_layers(self) -> None:
        self._apply_selection(lambda layer: layer.context.lower() == "board")

    def _select_signal_layers(self) -> None:
        self._apply_selection(
            lambda layer: layer.context.lower() == "board"
            and layer.layer_type.lower() in {"signal", "power_ground", "mixed"}
        )

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _layer: False)

    def _update_count_state(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._visible_layers())}")
        repolish(self.count_label, badge="countActive" if count > 0 else "count")
        self._update_export_hint()
        if not self._busy:
            self._sync_action_buttons()
            self._set_status("")

    def get_selected_layers(self) -> List[str]:
        return [layer.name for layer in self._visible_layers() if layer.name in self._selected]

    def _set_busy(self, busy: bool, status_text: str = "", *, action: str = "") -> None:
        self._busy = busy
        ready = not busy and not self._blocked
        self._layer_card.set_enabled(ready)
        if self.step_combo is not None:
            self.step_combo.setEnabled(ready)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)
        self.btn_restart.setEnabled(ready)
        self.frame_toggle.set_enabled(ready)
        self.btn_frame_settings.setEnabled(ready)
        self.btn_preview.setEnabled(ready)
        if getattr(self, "outline_control", None) is not None:
            self.outline_control.setEnabled(ready)
        if self._rules is not None:
            self.btn_rules.setEnabled(ready)
        self.dir_card.set_enabled(ready)
        self._sync_action_buttons(action)
        self._set_status(status_text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._save_progress()
        self._refresh_context()

    def _refresh_context(self, preferred_step: str = "") -> None:
        self.hide_result_banner()
        self._set_busy(True, "正在从 Genesis 刷新工单与图层列表…")

        def _on_ok(new_ctx: MakeDwgContext) -> None:
            self._blocked = False
            if (preferred_step and new_ctx.job.casefold() == self._context.job.casefold()
                    and preferred_step in new_ctx.steps):
                new_ctx = replace(new_ctx, step=preferred_step)
            self._context = new_ctx
            self._layers = list(new_ctx.layers)
            self.update_header_job(new_ctx.job)
            self.sync_step_combo(self.step_combo, new_ctx.steps, new_ctx.step)
            message = self._restore_progress()
            self._set_busy(False, message or f"已刷新：{new_ctx.job.upper()} / {new_ctx.step}（{len(self._layers)} 层）")

        def _on_err(exc: Exception) -> None:
            self._blocked = True
            self.sync_step_combo(self.step_combo, self._context.steps, self._context.step)
            self._set_busy(False, "请重新刷新料号")
            self.show_error("刷新失败", str(exc))

        self.run_async(self._load_context, on_success=_on_ok, on_error=_on_err)

    def _update_layout_summary(self):
        opt = self._options
        cols = f"最多 {opt.max_cols} 列" if opt.max_cols else "自动列数"
        rotation = f"{opt.rotation_deg}°" if opt.rotation_deg >= 0 else "自动旋转"
        mirror = "上下翻转" if opt.mirror_mode == "y_mirror" else "左右翻转"
        parts = [f"外形 {opt.outline_source.upper()}", cols, rotation] if self._frame_variant() == "dwg" else [cols, rotation]
        if self._frame_variant() == "smt":
            if self._bom and not self._bom.reserve_pct:
                parts.insert(0, f"BOM {_BOM_POSITIONS[opt.bom_placement]}")
            parts.append("裁剪板外" if opt.clip_outside else "保留板外")
        parts.append(f"底层{mirror}")
        text = " · ".join(parts)
        self.layout_summary.setText(text)
        self.layout_summary.setToolTip(
            f"{text}\n列间距 {opt.col_gap_mm or '自动'}，行间距 {opt.row_gap_mm or '自动'}（mm）"
            f"\n图框填充率 {self._frame_config.max_fill_ratio:.0%}"
        )

    def _build_request(self, selected):
        enabled = self.frame_toggle.is_checked()
        return MakeDwgRequest(self._context.job, self._context.step, tuple(selected), enabled,
                              replace(self._frame_config, enabled=True) if enabled else None,
                              **asdict(self._options), frame_variant=self._frame_variant(), bom=self._bom,
                              rules=self._rules, overrides=self._overrides)

    def _on_preview_layout(self):
        if self._busy or self._blocked or self._current_step() != self._context.step:
            return
        selected = self.get_selected_layers()
        if not selected:
            self._set_status("请先勾选需要预览的图层")
            return
        request = self._build_request(selected)
        self._set_busy(True, "正在读取外形并计算排版…")

        def failed(exc):
            self._set_busy(False, "预览失败")
            self.show_error("排版预览失败", str(exc))

        def show(result):
            if not result.ok:
                failed(result.message)
                return
            self._set_busy(False)
            dialog = MakeDwgLayoutPreviewDialog(self, preview=result, request=request,
                                                preview_fn=self._service.preview_layout)
            try:
                if dialog.show_modal() != QDialog.Accepted:
                    return
                self._options = dialog.layout_options()
                if self._overrides != dialog.preview_request.overrides:
                    self._overrides = dialog.preview_request.overrides
                    self._rebuild_layer_list()
                config = dialog.preview_request.frame_config
                note = f"已应用排版参数，请生成{self._drawing_label()}"
                ratio_changed = config is not None and config.max_fill_ratio != self._frame_config.max_fill_ratio
                if ratio_changed:
                    self._frame_config = config
                try:
                    save_makedwg_layout_defaults(dialog.preview_request, save_ratio=ratio_changed)
                except (OSError, ValueError):
                    note = "参数已应用到本次任务，但未能保存到偏好"
                self._update_layout_summary()
                self._update_export_hint()
                self._save_progress()
                self._clear_validation()
                self._set_status(note)
            finally:
                dialog.deleteLater()

        self.run_async(lambda: self._service.preview_layout(request), on_success=show, on_error=failed)

    def _on_confirm(self) -> None:
        if self._busy or self._blocked or self._current_step() != self._context.step:
            return
        selected = self.get_selected_layers()
        if not selected:
            return
        if self._rule_error:
            self.validation_banner.set_banner("warn", self._rule_error)
            return
        target_step = self._current_step()
        req = self._build_request(selected)
        self._clear_validation()
        self._canvas_digest = self._frame_digest = ""
        self.hide_result_banner()
        # 旧图可能仍在，但不能把它当作本轮生成的结果导出。
        self._exported = False
        self._generated_layer = ""
        self._generated_layers = ()
        self._generated_from = frozenset()
        self._units = self._labels = ()
        self._save_progress()
        self._sync_stage_ui()
        self.btn_restart.show()
        self._set_busy(True, f"正在生成 {target_step} {self._drawing_label()}（{len(selected)} 层）…", action="generate")

        def _on_ok(result: MakeDwgResult) -> None:
            if not result.ok:
                self._set_busy(False, result.message or "执行失败")
                self.show_error("执行失败", result.message or f"生成{self._drawing_label()}失败。")
                return
            layers = tuple(result.output_layers) or (
                (result.output_layer,) if result.output_layer else self._output_names(target_step)
            )
            self._generated_layers = layers
            self._generated_layer = layers[0]
            self._generated_from = frozenset(req.selected_layers)
            self._generated_options = self._options
            self._units, self._labels = result.units, result.labels
            self._canvas_digest = result.canvas_digest
            self._frame_digest = result.frame_digest
            self._resolved_bom_placement = result.resolved_bom_placement
            # 同一任务重新生成时，第一次新建的图层仍属于本任务。
            self._created_layers = tuple(dict.fromkeys(self._created_layers + result.created_layers))
            self._save_progress()
            self._sync_stage_ui()
            self._set_busy(False, "已生成画布和参考框" if result.frame_applied else "已生成画布，可微调")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def _on_export_dwg(self, checked=False, *, without_labels=False) -> None:
        if self._busy or self._blocked or not self._generated_layer or self._current_step() != self._context.step:
            return
        if self._rule_error:
            self.validation_banner.set_banner("warn", self._rule_error)
            return
        try:
            labels = self._export_labels()
        except (ValueError, RuntimeError) as exc:
            self.validation_banner.set_banner("warn", str(exc))
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            self._warn_missing_output_dir()
            return
        self.dir_card.remember_current_dir()
        add_frame = self.frame_toggle.is_checked()
        frame_cfg = replace(self._frame_config, enabled=add_frame) if add_frame else None
        req = MakeDwgExportRequest(
            job=self._context.job,
            step=self._context.step,
            output_layer=self._generated_layers[0] if self._generated_layers else self._generated_layer,
            output_layers=self._generated_layers,
            output_dir=output_dir,
            bom_placement=self._resolved_bom_placement or self._generated_options.bom_placement,
            auto_sort=self.dir_card.auto_sort_enabled(),
            add_frame=add_frame,
            frame_config=frame_cfg,
            created_layers=self._created_layers,
            canvas_digest=self._canvas_digest, frame_digest=self._frame_digest,
            frame_variant=self._frame_variant(), bom=self._bom, labels=() if without_labels else labels,
        )
        self._on_dir_changed()
        self._exported = False
        self._save_progress()
        self._set_busy(True, self._export_busy_text(), action="export")

        def _on_ok(result: MakeDwgExportResult) -> None:
            if result.ok:
                self._exported = True
                self._generated_layer = ""
                self._generated_layers = ()
                self._generated_from = frozenset()
                self._canvas_digest = self._frame_digest = ""
                self._created_layers = ()
                self._overrides = self._units = self._labels = ()
                self._bom = None
                self._resolved_bom_placement = ""
                if self._frame_variant() == "smt":
                    self._update_layout_summary()
                if result.deleted_layers:
                    self._selected.difference_update(result.deleted_layers)
                    self._layers = [item for item in self._layers if item.name not in result.deleted_layers]
                    self._context = replace(self._context, layers=tuple(self._layers))
                if result.deleted_layers or self._rules is not None:
                    self._rebuild_layer_list()
                self._sync_stage_ui()
                self._progress.pop(progress_key(req.job, req.step), None)
                self.btn_restart.hide()
            self._set_busy(False, result.message or "导出完成")
            if not result.ok:
                if result.labels_stale and req.labels:
                    if show_confirm_dialog(self, "名称位置需要核对", result.message,
                                           confirm_text="本次不带名称导出", cancel_text="返回检查"):
                        self._on_export_dwg(without_labels=True)
                    return
                self.show_error("导出失败", result.message or f"{self._drawing_label()} DXF 导出失败。")
                return
            if req.created_layers and not result.cleaned:
                self.show_error("DXF 已导出，请核对图层删除情况", result.message)
            target_open = result.exported_file or result.output_dir or output_dir
            self.show_result_banner(
                f"{self._drawing_label()}已导出 → {result.exported_file or result.output_dir or output_dir}",
                target_open,
            )

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.export_dwg(req), on_success=_on_ok, on_error=_on_err)
