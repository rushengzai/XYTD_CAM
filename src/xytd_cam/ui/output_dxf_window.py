"""导出 DXF前端窗体（默认 0 选中、底层默认开启镜像、支持涨缩与轮廓去重预处理）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.output_dxf import build_dxf_output_suffix, is_scale_active

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
    SegmentedControl,
    StatusBanner,
    ToggleOptionRow,
    is_bottom_layer,
    is_solder_mask_layer,
    make_layer_type_badge,
    make_scale_spin,
    repolish,
)
from .contracts import (
    DxfLayerOption,
    LayerMeta,
    OutputDxfContext,
    OutputDxfRequest,
    OutputDxfResult,
)
from .export_widgets import OutputDirCard
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app, shake_widget

from .output_dxf_layout import _DxfLayerRow, _OutputDxfLayout


__all__ = [
    "DxfLayerOption",
    "OutputDxfContext",
    "OutputDxfRequest",
    "OutputDxfResult",
    "OutputDxfWindow",
]


class OutputDxfWindow(_OutputDxfLayout, BaseToolDialog):
    """导出 DXF对话框：默认 0 选中、底层默认开启镜像，参数简洁直觉。"""

    def __init__(
        self,
        service: Any,
        context: Optional[OutputDxfContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("导出 DXF", parent, version=module_version("output_dxf"))
        self._service = service
        self._context = resolved_context
        self._layers: List[LayerMeta] = list(resolved_context.layers)
        self._selected: Set[str] = set()
        self._mirrors: Dict[str, bool] = {
            layer.name: is_bottom_layer(layer) for layer in self._layers
        }
        self._rows: Dict[str, _DxfLayerRow] = {}
        self._filter_btns: List[QPushButton] = []
        self._prefix_touched = False

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(840, 620, min_w=720, min_h=520)
        self._fit_dynamic_content()

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        prev_job = self._context.job

        def _on_loaded(new_ctx: OutputDxfContext) -> None:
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
            if not self._prefix_touched:
                self.prefix_input.setText(new_ctx.default_prefix)

            self._layers = list(new_ctx.layers)
            valid_names = {layer.name for layer in self._layers}
            old_mirrors = self._mirrors
            self._mirrors = {
                layer.name: (
                    old_mirrors[layer.name]
                    if (not job_changed and layer.name in old_mirrors)
                    else is_bottom_layer(layer)
                )
                for layer in self._layers
            }
            self._selected = set() if job_changed else (self._selected & valid_names)
            self._rebuild_layer_list()
            msg = f"已刷新：{new_ctx.job.upper()} · {len(self._layers)} 个图层"
            self.status_label.setText(msg)
            self.status_label.setToolTip(msg)

        self.reload_step_context(None, "正在刷新工单与图层…", _on_loaded)

    def _rebuild_layer_list(self) -> None:
        self._rows = self._layer_card.populate(
            self._layers,
            lambda layer: _DxfLayerRow(
                layer,
                layer.name in self._selected,
                self._mirrors.get(layer.name, False),
                self._toggle_select,
                self._toggle_mirror,
                self.layer_list,
            ),
        )
        self._update_count()

    def _on_scale_changed(self, *_args) -> None:
        self.hide_result_banner()
        self._refresh_scale_preview()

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
            row.set_state(name in self._selected, self._mirrors.get(name, False))
        self._update_count()

    def _toggle_mirror(self, name: str) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        self._mirrors[name] = not self._mirrors.get(name, False)
        row = self._rows.get(name)
        if row is not None:
            row.set_state(name in self._selected, self._mirrors[name])

    def _apply_selection(self, predicate) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        self._selected = {layer.name for layer in self._layers if predicate(layer)}
        for name, row in self._rows.items():
            row.set_state(name in self._selected, self._mirrors.get(name, False))
        self._update_count()

    def _select_mask_layers(self) -> None:
        self._apply_selection(is_solder_mask_layer)

    def _select_board_layers(self) -> None:
        self._apply_selection(lambda l: l.context.lower() == "board")

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _l: False)

    def _reset_scale(self) -> None:
        if self._busy:
            return
        self.x_scale_spin.setValue(1.0)
        self.y_scale_spin.setValue(1.0)
        self.status_label.setText("涨缩已重置为 1.0000")

    def _refresh_scale_preview(self) -> None:
        x_scale = float(self.x_scale_spin.value())
        y_scale = float(self.y_scale_spin.value())
        active = is_scale_active(x_scale, y_scale)
        suffix = build_dxf_output_suffix(x_scale, y_scale)
        self.scale_preview_label.setVisible(active)
        if active:
            self.scale_preview_label.setText(f"后缀{suffix}")
            self.scale_preview_label.setStyleSheet(
                f"background-color: {COLORS.bg_selected}; color: {COLORS.brand_fg};"
                f"border: none; border-radius: {RADII.badge}px;"
                f"padding: 3px 9px; font-size: {FONTS.small_size}px;"
                f"font-family: '{FONTS.mono}', '{FONTS.ui}', sans-serif; font-weight: 600;"
            )
        else:
            self.scale_preview_label.setText("")

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        self._refresh_scale_preview()
        self.mode_combo.update()
        if self.dir_card.auto_sort_switch is not None:
            self.dir_card.auto_sort_switch.update()

    def _update_count(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._layers)}")
        repolish(self.count_label, badge="countActive" if count > 0 else "count")
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setEnabled(count > 0)
        if not self._busy:
            self.status_label.setText("")
            self.status_label.setToolTip("")

    def get_selected_options(self) -> Tuple[DxfLayerOption, ...]:
        return tuple(
            DxfLayerOption(layer.name, self._mirrors.get(layer.name, False))
            for layer in self._layers
            if layer.name in self._selected
        )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(
            busy,
            self.dir_card,
            self._layer_card,
            self.opt_preprocess,
            self.prefix_input,
            self.mode_combo,
            self.x_scale_spin,
            self.y_scale_spin,
            self.btn_reset_scale,
            self.btn_refresh,
            self.btn_cancel,
            self.step_combo,
        )
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._selected))
            self.btn_ok.setText("导出中…" if busy else "导出 DXF")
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
        selected = self.get_selected_options()
        if not selected:
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            self.validation_banner.set_banner("warn", "请先选择料号文件夹或 DXF 输出目录。")
            self.dir_card.path_input.setFocus()
            shake_widget(self.dir_card.path_input)
            return
        self._clear_validation()
        self.dir_card.remember_current_dir()
        step = self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step
        req = OutputDxfRequest(
            job=self._context.job,
            step=step,
            output_dir=output_dir,
            layers=selected,
            prefix=self.prefix_input.text().strip(),
            output_files=str(self.mode_combo.currentData() or "multiple"),
            x_scale=float(self.x_scale_spin.value()),
            y_scale=float(self.y_scale_spin.value()),
            outline_preprocess=self.opt_preprocess.is_checked(),
            auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.result_card.setVisible(False)
        self._set_busy(True, f"正在导出 {len(selected)} 个 DXF 图层…")

        def _on_ok(result: OutputDxfResult) -> None:
            self._set_busy(False, "" if result.ok else result.message or "导出失败")
            if not result.ok:
                self.show_error("导出失败", result.message or "DXF 导出失败。")
                return
            count = len(result.exported_files)
            if not count:
                self._set_busy(False, "未确认导出文件")
                self.show_error("导出失败", "未收到本次导出的 DXF 文件清单，请先核对输出目录。")
                return
            self.result_text.setToolTip(result.message)
            self.show_result_banner(
                f"成功导出 {count} 个 DXF 文件 → {result.output_dir or output_dir}",
                result.output_dir or output_dir,
            )

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewOutputDxfService

        OutputDxfWindow(_PreviewOutputDxfService()).show_modal()
