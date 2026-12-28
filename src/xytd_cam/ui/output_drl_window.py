"""导出钻带前端窗体（默认 0 选中、仅显示钻孔属性图层、涨缩预设与文件名实时预览）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtWidgets import QPushButton, QWidget

from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_PNL, load_step_naming_config, primary_step_name
from xytd_cam.modules.output_drl_format import (
    DRILL_SCALE_DECIMALS, build_drill_filename as format_drill_filename, format_drill_scale,
)

from .base_dialog import (
    BaseToolDialog, LayerSelectCard, LayerSelectRow, SegmentedControl, StatusBanner, ToggleOptionRow,
    make_layer_type_badge, make_scale_spin, repolish, show_confirm_dialog, show_error_dialog,
)
from .contracts import LayerMeta, OutputDrlContext, OutputDrlRequest, OutputDrlResult
from .export_widgets import OutputDirCard
from .layer_controls import _VirtualRowProxy
from .tokens import module_version
from .window_utils import ensure_qt_app, shake_widget
from .output_drl_layout import _DrlLayout, _DrlLayerRow, _FilenamePreview
from .output_drl_selection import _DrlSelection, _display_group


__all__ = [
    "OutputDrlContext",
    "OutputDrlRequest",
    "OutputDrlResult",
    "OutputDrlWindow",
    "format_drill_filename",
]

_CHECK_FIRST = "先复核，确认现场后刷新再导出。"


class OutputDrlWindow(_DrlLayout, _DrlSelection, BaseToolDialog):
    """导出钻带对话框，默认不勾选，支持主钻与本步板层选择。"""

    def __init__(
        self,
        service: Any,
        context: Optional[OutputDrlContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("导出钻带", parent, version=module_version("output_drl"))
        self._service = service
        self._context = resolved_context
        self._layers: List[LayerMeta] = [
            item for item in resolved_context.layers if item.layer_type.strip().casefold() == "drill"
        ]
        self._selected: Set[str] = set()
        self._automatic: Set[str] = set()
        self._board_layers: Tuple[str, ...] = ()
        self._auto_excluded: Set[str] = set()
        self._empty_drill_layers: Set[str] = set()
        self._probing = False
        self._rows: Dict[str, _VirtualRowProxy] = {}
        self._quick_btns: List[QPushButton] = []
        self._preset_btns: List[QPushButton] = []
        self._machine_touched = False
        self._manual_step = ""
        self._refreshing = False
        self._confirming = False
        self._hold = ""
        self._review_message = ""

        self._build_layout()
        if self._step_conflict():
            self._sync_export_step()
            self._clear_validation()
        self._selection_step = self.current_step()
        self._rebuild_layer_list()
        self._update_filename_preview()
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(840, 600, min_w=720, min_h=500)
        self._fit_dynamic_content()

    def _step_conflict(self) -> Optional[Tuple[str, str]]:
        conflict = getattr(self._service, "drill_step_conflict", None)
        if isinstance(conflict, tuple) and len(conflict) == 2 and all(isinstance(s, str) and s for s in conflict):
            return conflict
        return None

    def _sync_export_step(self) -> None:
        conflict = self._step_conflict()
        target = self._manual_step or (conflict[1] if conflict else self._context.step)
        self.sync_step_combo(self.step_combo, self._context.steps, target)

    def _on_step_selected(self, *_args) -> None:
        if not self._busy:
            self._manual_step = self.current_step()
            if self._selection_step != self._manual_step:
                self._invalidate_selection()
            self.hide_result_banner()

    def _on_refresh(self) -> None:
        if self._busy or self._refreshing or self._confirming or self._closed:
            return
        self._refreshing = True
        self._invalidate_selection()
        self.hide_result_banner()
        prev_job = self._context.job

        def _on_loaded(new_ctx: OutputDrlContext) -> None:
            job_changed = (prev_job or "").strip().lower() != (new_ctx.job or "").strip().lower()
            # 通用刷新保留同料号旧选项。钻带只保留明确手选且仍在本次清单内的 Step。
            names = {name.strip().casefold(): name for name in new_ctx.steps}
            self._manual_step = "" if job_changed else names.get(self._manual_step.casefold(), "")
            self._sync_export_step()
            self._selection_step = self.current_step()
            prev_default_dir = self.dir_card._default_dir
            if new_ctx.default_output_dir:
                self.dir_card._default_dir = new_ctx.default_output_dir
            if job_changed:
                self.dir_card.set_job(new_ctx.job)
            if (
                not self.dir_card.auto_sort_enabled()
                and new_ctx.default_output_dir
                and (not self.dir_card.output_dir() or self.dir_card.output_dir() == prev_default_dir)
            ):
                self.dir_card.reset_default()
            if not self._machine_touched and new_ctx.default_machine:
                self.machine_input.setText(new_ctx.default_machine)

            self._layers = [
                item for item in new_ctx.layers if item.layer_type.strip().casefold() == "drill"
            ]
            valid_names = {layer.name for layer in self._layers}
            self._selected = set() if job_changed else (self._selected & valid_names)
            self._rebuild_layer_list()
            self._update_filename_preview()
            self._clear_receipt()
            self._refreshing = False
            self._hold = ""
            self._clear_validation()
            msg = f"已刷新：{new_ctx.job.upper()} · {self.current_step()} · {len(self._layers)} 个钻孔层"
            self._set_busy(False, msg)

        self.reload_step_context(None, "正在刷新工单与钻孔层…", _on_loaded)

    def _refresh_preview_style(self, *, has_selection: Optional[bool] = None) -> None:
        active = bool(self._selected) if has_selection is None else bool(has_selection)
        if active:
            self.preview_label.setStyleSheet("font-weight: 600; background: transparent;")
        else:
            self.preview_label.setStyleSheet("background: transparent;")

    def _on_param_changed(self, *_args) -> None:
        self.hide_result_banner()
        self._update_filename_preview()

    def _apply_preset(self, sx: float, sy: float) -> None:
        self.hide_result_banner()
        self.x_scale_spin.setValue(sx)
        self.y_scale_spin.setValue(sy)
        self._update_filename_preview()

    def _update_filename_preview(self) -> None:
        selected = self.get_selected_layers()
        sx = float(self.x_scale_spin.value())
        sy = float(self.y_scale_spin.value())
        if not selected:
            self._refresh_preview_style(has_selection=False)
            self.preview_label.setText("请在左侧勾选钻孔图层")
            self.preview_label.setToolTip("")
            return
        self._refresh_preview_style(has_selection=True)
        names = [format_drill_filename(self._context.job, layer, sx, sy) for layer in selected[:3]]
        if len(selected) > 3:
            names.append(f"… 共 {len(selected)} 个文件")
        self.preview_label.setText("\n".join(names))
        self.preview_label.setToolTip(self.preview_label.text())

    def _rebuild_layer_list(self) -> None:
        if not self._layers:
            self.layer_list.clear()
            self._rows.clear()
            self._layer_card.items = []
            self.layer_list.setVisible(False)
            self.empty_label.setText("当前工单未检测到钻孔属性图层")
            self.empty_label.setVisible(True)
            self._update_count()
            return
        self.empty_label.setText("未匹配到符合条件的钻孔图层")
        self._rows = self._layer_card.populate_virtual(
            sorted(self._layers, key=_display_group),
            checked=self._selected,
            on_toggle=self._toggle_select,
            badge_resolver=self._drill_badge,
            tooltip_resolver=self._drill_tooltip,
        )
        self._update_count()

    def _toggle_select(self, name: str) -> None:
        if self._selection_locked() or name not in self._rows:
            return
        self.hide_result_banner()
        self._auto_excluded.discard(name)
        self._automatic.discard(name)
        if not self._automatic and not self._auto_excluded:
            self._board_layers = ()
        if name in self._selected:
            self._selected.remove(name)
        else:
            self._selected.add(name)
        row = self._rows.get(name)
        if row is not None:
            row.set_checked(name in self._selected)
        self._update_count()
        self._update_filename_preview()
        self._show_manual_hint()

    def _apply_selection(self, predicate) -> None:
        if self._selection_locked():
            return
        self.hide_result_banner()
        self._board_layers = ()
        self._auto_excluded.clear()
        self._automatic.clear()
        self._selected = {layer.name for layer in self._layers if predicate(layer)}
        if not self._selected:
            self._layer_card.clear_selection()
        elif len(self._selected) == len(self._layers):
            self._layer_card.select_all()
        else:
            for name, row in self._rows.items():
                row.set_checked(name in self._selected)
        self._update_count()
        self._update_filename_preview()

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _l: False)

    def on_theme_changed(self, _theme: str) -> None:
        self.layer_list.viewport().update()
        self._refresh_preview_style()
        self.angle_combo.update()
        if self.dir_card.auto_sort_switch is not None:
            self.dir_card.auto_sort_switch.update()

    def _primary_button_text(self) -> str:
        if self._hold:
            return "请先刷新"
        count = len(self._selected)
        return f"导出 {count} 层钻孔" if count > 0 else "导出钻带"

    def _update_count(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._layers)}")
        repolish(self.count_label, badge="countActive" if count > 0 else "count")
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setEnabled(count > 0 and not self._hold)
            self.btn_ok.setText(self._primary_button_text())
        if not self._busy and not self._hold and not self._review_message:
            self.status_label.setText("")
            self.status_label.setToolTip("")

    def get_selected_layers(self) -> Tuple[str, ...]:
        return tuple(layer.name for layer in self._layers if layer.name in self._selected)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        if self._refreshing and not busy:
            # reload_step_context 成功时先请求解忙，等 _on_loaded 完成矩阵和选择同步再启用控件。
            if not text:
                return
            self._refreshing = False
            self._hold = self._hold or "刷新失败，旧工单信息已失效。请核对现场后重新刷新。"
        self.set_busy_controls(
            busy,
            self.dir_card,
            self._layer_card,
            self.opt_mirror,
            *self._preset_btns,
            self.machine_input,
            self.x_scale_spin,
            self.y_scale_spin,
            self.angle_combo,
            self.btn_refresh,
            self.btn_review,
            self.btn_cancel,
            self.step_combo,
        )
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy and not self._hold and bool(self._selected))
            active = "刷新中…" if self._refreshing else "导出中…"
            if self._probing:
                active = "查询中…"
            self.btn_ok.setText(active if busy else self._primary_button_text())
        status_text = text or ("正在导出…" if busy else "")
        summary = status_text
        if not busy and self._hold:
            self.validation_banner.set_banner("warn", self._hold)
            summary = status_text.splitlines()[0] if status_text else self._hold
        self.status_label.setText(summary)
        self.status_label.setToolTip(status_text)

    def _clear_validation(self) -> None:
        if hasattr(self, "validation_banner"):
            conflict = self._step_conflict()
            if conflict:
                self.validation_banner.set_banner(
                    "warn", f"Genesis 回显「{conflict[0]}」，钻带加载为「{conflict[1]}」。导出前请确认所选 Step。"
                )
            else:
                self.validation_banner.set_banner("info", "")

    def hide_result_banner(self) -> None:
        super().hide_result_banner()
        if hasattr(self, "status_label") and self.status_label.text().startswith("清孔结果"):
            self.status_label.clear()
            self.status_label.setToolTip("")
        if not self._hold:
            self._clear_validation()

    def _clear_receipt(self) -> None:
        if self._review_message:
            self.btn_review.setText("钻带复核")
            self._review_message = ""

    def _open_review(self) -> None:
        if not self._busy:
            from .drl_review_dialog import show_drl_review

            show_drl_review(self, self._review_message)

    def _report_failure(self, result: OutputDrlResult) -> None:
        from xytd_cam.core.drl_review import review_id

        message = result.message or "钻带导出失败。"
        if self._board_layers and "重新选层" in message:
            self._invalidate_selection()
            self._hold = "板钻层已变化或未核实，请刷新后重新选层。"
        if result.requires_refresh:
            self._hold = _CHECK_FIRST
        elif "+++" in message and "占用" in message:
            self.validation_banner.set_banner("warn", "请在「原稿处理 → 删除+++层」预览并核实占用层来源。")
        graded = message.startswith(("【确认异常】", "【待人工复核】"))
        identifier = review_id(message)
        if identifier or graded:
            self._review_message = message
            grade = message.partition("】")[0] + "】" if graded else "导出失败，"
            if identifier:
                self.btn_review.setText("复核本批")
            summary = grade + ("请查看本批依据" if identifier else "请保留现场并核对报错")
        else:
            summary = message.partition("\n")[0]
        self._set_busy(False, summary)
        self.status_label.setToolTip(message)
        self.show_error("导出失败", message)

    def show_error(self, title: str, message: str) -> int:
        if not message or message != self._review_message:
            return super().show_error(title, message)
        from xytd_cam.core.drl_review import review_id
        from .drl_review_dialog import show_drl_review

        action = ("复核本批", lambda dialog: show_drl_review(dialog, message)) if review_id(message) else None
        level = "warn" if message.startswith("【待人工复核】") else "danger"
        return show_error_dialog(self, title, message, level=level, action=action)

    def _export_request(self) -> OutputDrlRequest:
        return OutputDrlRequest(
            job=self._context.job,
            step=self.current_step(),
            output_dir=self.dir_card.output_dir(),
            layers=self.get_selected_layers(),
            machine=self.machine_input.text().strip(),
            x_scale=self.x_scale_spin.value(),
            y_scale=self.y_scale_spin.value(),
            mirror=self.opt_mirror.is_checked(),
            angle=int(self.angle_combo.currentData() or 0),
            auto_sort=self.dir_card.auto_sort_enabled(),
            board_layers=self._board_layers,
            manual_omissions=tuple(n for n in self._board_layers
                                   if n not in self._selected and n not in self._auto_excluded),
        )

    def _on_export(self) -> None:
        if self._busy or self._refreshing or self._confirming or self._hold or self._closed:
            return
        req = self._export_request()
        if not req.layers:
            return
        if not req.output_dir:
            self.validation_banner.set_banner("warn", "请先选择料号文件夹或钻带输出目录。")
            self.dir_card.path_input.setFocus()
            shake_widget(self.dir_card.path_input)
            return
        if not req.machine:
            self.validation_banner.set_banner("warn", "请填写钻孔机台名称（如 lt_excellon）。")
            self.machine_input.setFocus()
            shake_widget(self.machine_input)
            return
        self._clear_validation()
        conflict = self._step_conflict()
        if conflict:
            self._confirming = True
            try:
                confirmed = show_confirm_dialog(
                    self, "确认钻带导出 Step",
                    f"料号 {req.job}\nGenesis 回显「{conflict[0]}」，钻带加载为「{conflict[1]}」。\n"
                    f"本次选择导出 Step「{req.step}」，共 {len(req.layers)} 个钻孔层。\n\n"
                    f"确认后将打开并核实「{req.step}」，核实通过后才会清孔并导出。清孔不可撤销。",
                    confirm_text="确认清孔并导出", tone="danger",
                )
            finally:
                self._confirming = False
            if (not confirmed or self._closed or self._busy or self._refreshing or self._hold
                    or conflict is not self._step_conflict() or req != self._export_request()):
                return
        self.dir_card.remember_current_dir()
        self.hide_result_banner()
        self._clear_receipt()
        self._set_busy(True, f"正在导出 {len(req.layers)} 个钻孔层…")

        def _run():
            if conflict:
                return self._service.run_confirmed_drill(req, conflict)
            return self._service.run(req)

        def _on_ok(result: OutputDrlResult) -> None:
            self._clear_validation()
            if not result.ok:
                self._report_failure(result)
                return
            count = len(result.exported_files)
            if not count:
                self._hold = _CHECK_FIRST
                self._set_busy(False, "未确认导出文件")
                self.show_error("导出失败", "未收到本次导出的钻带文件清单，请先核对输出目录。")
                return
            cleanup = next((line for line in (result.message or "").splitlines() if line.startswith("清孔结果")), "")
            self._set_busy(False, cleanup)
            if cleanup:
                self.status_label.setToolTip(result.message)
            self.result_text.setToolTip(result.message)
            grade = "【核验通过】" if (result.message or "").startswith("【核验通过】") else ""
            self.show_result_banner(
                f"{grade}成功导出 {count} 个钻带文件 → {result.output_dir or req.output_dir}",
                result.output_dir or req.output_dir,
            )

        def _on_err(exc: Exception) -> None:
            self._hold = _CHECK_FIRST
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(_run, on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewOutputDrlService

        OutputDrlWindow(_PreviewOutputDrlService()).show_modal()
