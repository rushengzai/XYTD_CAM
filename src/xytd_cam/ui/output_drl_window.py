"""导出钻带前端窗体（默认 0 选中、仅显示钻孔属性图层、涨缩预设与文件名实时预览）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtWidgets import QApplication, QPushButton, QWidget

from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_PNL, load_step_naming_config, primary_step_name
from xytd_cam.modules.output_drl_format import (
    DRILL_SCALE_DECIMALS, build_drill_filename as format_drill_filename, format_drill_scale,
)

from .base_dialog import (
    BaseToolDialog, LayerSelectCard, LayerSelectRow, SegmentedControl, StatusBanner, ToggleOptionRow,
    make_layer_type_badge, make_scale_spin, repolish,
)
from .contracts import LayerMeta, OutputDrlContext, OutputDrlRequest, OutputDrlResult
from .export_widgets import OutputDirCard
from .layer_controls import LAYER_NAME_BADGES, LAYER_TYPE_BADGES, _VirtualRowProxy
from .tokens import COLORS, module_version
from .window_utils import ensure_qt_app, shake_widget
from .output_drl_layout import _DrlLayout, _DrlLayerRow, _FilenamePreview


def _drl_badge_resolver(layer: LayerMeta) -> Optional[Tuple[str, str]]:
    """钻带列表行徽章解析：钻孔层固定显示“钻孔/board”，其余回退全局徽章映射。"""
    if layer.layer_type.lower() == "drill":
        return ("钻孔", "board")
    name = (layer.name or "").strip().lower()
    ltype = (layer.layer_type or "").strip().lower()
    return LAYER_NAME_BADGES.get(name) or LAYER_TYPE_BADGES.get(ltype)


__all__ = [
    "OutputDrlContext",
    "OutputDrlRequest",
    "OutputDrlResult",
    "OutputDrlWindow",
    "format_drill_filename",
]


class OutputDrlWindow(_DrlLayout, BaseToolDialog):
    """导出钻带对话框：默认 0 选中、仅显示钻孔属性图层，支持快捷全选与涨缩预设。"""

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
            item for item in resolved_context.layers if item.layer_type.lower() == "drill"
        ]
        self._selected: Set[str] = set()
        self._rows: Dict[str, _VirtualRowProxy] = {}
        self._quick_btns: List[QPushButton] = []
        self._preset_btns: List[QPushButton] = []
        self._machine_touched = False

        self._build_layout()
        self._rebuild_layer_list()
        self._update_filename_preview()
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(840, 600, min_w=720, min_h=500)
        self._fit_dynamic_content()

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        prev_job = self._context.job

        def _on_loaded(new_ctx: OutputDrlContext) -> None:
            job_changed = (prev_job or "").strip().lower() != (new_ctx.job or "").strip().lower()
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
                item for item in new_ctx.layers if item.layer_type.lower() == "drill"
            ]
            valid_names = {layer.name for layer in self._layers}
            self._selected = set() if job_changed else (self._selected & valid_names)
            self._rebuild_layer_list()
            self._update_filename_preview()
            msg = f"已刷新：{new_ctx.job.upper()} · {len(self._layers)} 个钻孔层"
            self.status_label.setText(msg)
            self.status_label.setToolTip(msg)

        self.reload_step_context(None, "正在刷新工单与钻孔层…", _on_loaded)

    def _refresh_preview_style(self, *, has_selection: Optional[bool] = None) -> None:
        active = bool(self._selected) if has_selection is None else bool(has_selection)
        if active:
            self.preview_label.setStyleSheet(
                f"color: {COLORS.brand_fg}; font-weight: 600; background: transparent;"
            )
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
            self._layers,
            checked=self._selected,
            on_toggle=self._toggle_select,
            badge_resolver=_drl_badge_resolver,
        )
        self._update_count()

    def _toggle_select(self, name: str) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        if name in self._selected:
            self._selected.remove(name)
        else:
            self._selected.add(name)
        row = self._rows.get(name)
        if row is not None:
            row.set_checked(name in self._selected)
        self._update_count()
        self._update_filename_preview()

    def _apply_selection(self, predicate) -> None:
        if self._busy:
            return
        self.hide_result_banner()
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

    def _select_drill_layers(self) -> None:
        self._apply_selection(lambda l: l.layer_type.lower() == "drill")

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _l: False)

    def on_theme_changed(self, _theme: str) -> None:
        self.layer_list.viewport().update()
        self._refresh_preview_style()
        self.angle_combo.update()
        if self.dir_card.auto_sort_switch is not None:
            self.dir_card.auto_sort_switch.update()

    def _primary_button_text(self) -> str:
        count = len(self._selected)
        return f"导出 {count} 层钻孔" if count > 0 else "导出钻带"

    def _update_count(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._layers)}")
        repolish(self.count_label, badge="countActive" if count > 0 else "count")
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setEnabled(count > 0)
            self.btn_ok.setText(self._primary_button_text())
        if not self._busy:
            self.status_label.setText("")
            self.status_label.setToolTip("")

    def get_selected_layers(self) -> Tuple[str, ...]:
        return tuple(layer.name for layer in self._layers if layer.name in self._selected)

    def _set_busy(self, busy: bool, text: str = "") -> None:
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
            self.btn_cancel,
            self.step_combo,
        )
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._selected))
            self.btn_ok.setText("导出中…" if busy else self._primary_button_text())
        status_text = text or ("正在导出…" if busy else "")
        self.status_label.setText(status_text)
        self.status_label.setToolTip(status_text)
        QApplication.processEvents()

    def _clear_validation(self) -> None:
        if hasattr(self, "validation_banner"):
            self.validation_banner.set_banner("info", "")

    def hide_result_banner(self) -> None:
        super().hide_result_banner()
        self._clear_validation()

    def _on_export(self) -> None:
        if self._busy:
            return
        selected = self.get_selected_layers()
        if not selected:
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            self.validation_banner.set_banner("warn", "请先选择料号文件夹或钻带输出目录。")
            self.dir_card.path_input.setFocus()
            shake_widget(self.dir_card.path_input)
            return
        self.dir_card.remember_current_dir()
        machine = self.machine_input.text().strip()
        if not machine:
            self.validation_banner.set_banner("warn", "请填写钻孔机台名称（如 lt_excellon）。")
            self.machine_input.setFocus()
            shake_widget(self.machine_input)
            return
        self._clear_validation()
        step = self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step
        req = OutputDrlRequest(
            job=self._context.job,
            step=step,
            output_dir=output_dir,
            layers=selected,
            machine=machine,
            x_scale=self.x_scale_spin.value(),
            y_scale=self.y_scale_spin.value(),
            mirror=self.opt_mirror.is_checked(),
            angle=int(self.angle_combo.currentData() or 0),
            auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.hide_result_banner()
        self._set_busy(True, f"正在导出 {len(selected)} 个钻孔层…")

        def _on_ok(result: OutputDrlResult) -> None:
            self._set_busy(False, "" if result.ok else result.message or "导出失败")
            if not result.ok:
                self.show_error("导出失败", result.message or "钻带导出失败。")
                return
            count = len(result.exported_files)
            if not count:
                self._set_busy(False, "未确认导出文件")
                self.show_error("导出失败", "未收到本次导出的钻带文件清单，请先核对输出目录。")
                return
            self.result_text.setToolTip(result.message)
            self.show_result_banner(
                f"成功导出 {count} 个钻带文件 → {result.output_dir or output_dir}",
                result.output_dir or output_dir,
            )

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewOutputDrlService

        OutputDrlWindow(_PreviewOutputDrlService()).show_modal()
