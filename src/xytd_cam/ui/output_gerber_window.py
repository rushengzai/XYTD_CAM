"""导出 GBR 前端窗体（默认 0 选中、涨缩所见即所得、逐层镜像与正/负片）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtWidgets import QApplication, QPushButton, QWidget

from xytd_cam.core.step_naming import (
    ROLE_EDIT, ROLE_ORIG, ROLE_PNL, STEP_ROLES, is_step_role, load_step_naming_config,
    primary_step_name, resolve_step_by_role,
)
from xytd_cam.modules.output_gerber import (
    build_gerber_output_suffix, format_netlist_mismatch_lines, is_scale_active,
)

from .base_dialog import (
    BaseToolDialog, LayerSelectCard, LayerSelectRow, StatusBanner, ToggleOptionRow,
    is_solder_mask_layer, make_layer_type_badge, make_scale_spin, repolish,
)
from .contracts import (
    GerberLayerOption, LayerMeta, OutputGerberContext, OutputGerberRequest, OutputGerberResult,
)
from .export_widgets import OutputDirCard
from .tokens import COLORS, FONTS, SPACING, module_version
from .window_utils import ensure_qt_app, shake_widget
from .output_gerber_layout import (
    _GerberLayout, _GerberLayerRow, _match_step_name, COMMON_SCALE_LABEL, COMMON_SCALE_X,
    COMMON_SCALE_Y,
)


__all__ = [
    "GerberLayerOption",
    "OutputGerberContext",
    "OutputGerberRequest",
    "OutputGerberResult",
    "OutputGerberWindow",
]


_MAX_DIALOG_MISMATCH_LINES = 16


def _format_netlist_block_detail(result: OutputGerberResult) -> str:
    """将后端网络检测阻断结果格式化为可直接展示与复制的排查明细。"""
    report = result.netlist_report
    if report is None:
        return result.message or "网络检测未通过，已阻止 GBR 导出。"
    lines = [
        f"比对范围：{report.ref_step} (cur) ↔ {report.target_step} (cur)  ｜  "
        f"短路 {report.short_count} 处 · 开路 {report.broken_count} 处",
        (
            "已在 Genesis 打开 Netlist Compare 高亮视图，请直接在 Genesis 查看具体位置；本次未输出任何 GBR 文件。"
            if report.genesis_page_opened
            else "本次未输出任何 GBR 文件，请在 Genesis 打开 Netlist Compare 定位具体位置。"
        ),
    ]
    mismatch_lines = format_netlist_mismatch_lines(report)
    if mismatch_lines:
        lines.append("")
        shown = mismatch_lines[:_MAX_DIALOG_MISMATCH_LINES]
        lines.extend(shown)
        if len(mismatch_lines) > _MAX_DIALOG_MISMATCH_LINES:
            lines.append(
                f"… 其余 {len(mismatch_lines) - _MAX_DIALOG_MISMATCH_LINES} 处请在 Genesis 比对视图中查看。"
            )
    return "\n".join(lines)


class OutputGerberWindow(_GerberLayout, BaseToolDialog):
    """导出 GBR 对话框：默认 0 选中，右侧 X/Y 涨缩直接生效，也支持单层差异覆盖。"""

    def __init__(
        self,
        service: Any,
        context: Optional[OutputGerberContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("导出 GBR", parent, version=module_version("output_gerber"))
        self._service = service
        self._context = resolved_context
        self._layers: List[LayerMeta] = list(resolved_context.layers)
        self._selected: Set[str] = set()
        self._options: Dict[str, GerberLayerOption] = {
            layer.name: GerberLayerOption(layer.name) for layer in self._layers
        }
        self._custom_scaled: Set[str] = set()
        self._rows: Dict[str, _GerberLayerRow] = {}
        self._filter_btns: List[QPushButton] = []
        self._prefix_touched = False

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(880, 648, min_w=780, min_h=540)
        self._fit_dynamic_content()

    def _on_param_changed(self, *_args) -> None:
        self.hide_result_banner()
        self._refresh_scale_preview()

    def _on_step_changed(self, step: str) -> None:
        self.hide_result_banner()
        if not self._prefix_touched:
            default_prefix = f"{self._context.job.upper()}-" if is_step_role(step, ROLE_PNL) else ""
            self.prefix_input.setText(default_prefix)

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        prev_job = self._context.job

        def _on_loaded(new_ctx: OutputGerberContext) -> None:
            job_changed = (prev_job or "").strip().lower() != (new_ctx.job or "").strip().lower()
            prev_default_dir = self.dir_card._default_dir
            if new_ctx.default_output_dir:
                self.dir_card._default_dir = new_ctx.default_output_dir
            if job_changed:
                self.dir_card.set_job(new_ctx.job)
                self._selected.clear()
                self._custom_scaled.clear()
                self._options.clear()
                self._prefix_touched = False
                self.suffix_input.setText(".gbr")
                self.x_scale_spin.setValue(1.0)
                self.y_scale_spin.setValue(1.0)
                self.netlist_toggle.set_checked(True)
            if (
                not self.dir_card.auto_sort_enabled()
                and new_ctx.default_output_dir
                and (not self.dir_card.output_dir() or self.dir_card.output_dir() == prev_default_dir)
            ):
                self.dir_card.reset_default()
            if not self._prefix_touched:
                cur_step = self.current_step()
                default_prefix = f"{new_ctx.job.upper()}-" if is_step_role(cur_step, ROLE_PNL) else ""
                self.prefix_input.setText(default_prefix)

            self._layers = list(new_ctx.layers)
            valid_names = {layer.name for layer in self._layers}
            old_options = self._options
            self._options = {
                layer.name: old_options.get(layer.name, GerberLayerOption(layer.name))
                for layer in self._layers
            }
            self._selected &= valid_names
            self._custom_scaled &= valid_names

            steps = tuple(new_ctx.steps) or ((new_ctx.step,) if new_ctx.step else ())
            prev_ref = self.netlist_ref_combo.currentText().strip()
            prev_cur = self.netlist_cur_combo.currentText().strip()
            ref_pref = prev_ref if (not job_changed and prev_ref in steps) else ROLE_ORIG
            cur_pref = prev_cur if (not job_changed and prev_cur in steps) else ROLE_EDIT
            for combo, preferred in (
                (self.netlist_ref_combo, ref_pref),
                (self.netlist_cur_combo, cur_pref),
            ):
                combo.blockSignals(True)
                try:
                    self._populate_netlist_combo(combo, steps, preferred)
                finally:
                    combo.blockSignals(False)
            self._refresh_netlist_controls()

            self._rebuild_layer_list()
            self.status_label.setText(f"已刷新：{new_ctx.job.upper()} · {len(self._layers)} 个图层")

        self.reload_step_context(None, "正在刷新工单与图层…", _on_loaded)

    def _rebuild_layer_list(self) -> None:
        self._rows = self._layer_card.populate(
            self._layers,
            lambda layer: _GerberLayerRow(
                layer,
                layer.name in self._selected,
                self._options[layer.name],
                layer.name in self._custom_scaled,
                self._toggle_select,
                self._toggle_mirror,
                self._toggle_polarity,
                self._unpin_layer_scale,
                self.layer_list,
            ),
        )
        self._update_count()

    def _refresh_row(self, name: str) -> None:
        row = self._rows.get(name)
        if row is not None:
            row.set_state(name in self._selected, self._options[name], name in self._custom_scaled)

    def _toggle_select(self, name: str) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        if name in self._selected:
            self._selected.remove(name)
        else:
            self._selected.add(name)
        self._refresh_row(name)
        self._update_count()

    def _toggle_mirror(self, name: str) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        cur = self._options[name]
        self._options[name] = GerberLayerOption(
            cur.name, not cur.mirror, cur.polarity, cur.x_scale, cur.y_scale, cur.angle
        )
        self._refresh_row(name)

    def _toggle_polarity(self, name: str) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        cur = self._options[name]
        nxt = "negative" if cur.polarity == "positive" else "positive"
        self._options[name] = GerberLayerOption(
            cur.name, cur.mirror, nxt, cur.x_scale, cur.y_scale, cur.angle
        )
        self._refresh_row(name)

    def _unpin_layer_scale(self, name: str) -> None:
        if self._busy or name not in self._options:
            return
        self.hide_result_banner()
        cur = self._options[name]
        self._options[name] = GerberLayerOption(cur.name, cur.mirror, cur.polarity, 1.0, 1.0, cur.angle)
        self._custom_scaled.discard(name)
        self._refresh_row(name)
        self.status_label.setText(f"已解除 {name} 单层固定涨缩，恢复跟随全局涨缩")

    def _pin_scale_to_selected(self) -> None:
        if self._busy or not self._selected:
            return
        sx = round(float(self.x_scale_spin.value()), 4)
        sy = round(float(self.y_scale_spin.value()), 4)
        for name in self._selected:
            cur = self._options[name]
            self._options[name] = GerberLayerOption(cur.name, cur.mirror, cur.polarity, sx, sy, cur.angle)
            self._custom_scaled.add(name)
            self._refresh_row(name)
        self.status_label.setText(f"已为 {len(self._selected)} 层固定涨缩 X={sx:.4f} / Y={sy:.4f}")

    def _refresh_scale_preview(self) -> None:
        x_scale = float(self.x_scale_spin.value())
        y_scale = float(self.y_scale_spin.value())
        active = is_scale_active(x_scale, y_scale)
        suffix = build_gerber_output_suffix(x_scale, y_scale, self.suffix_input.text())
        self.scale_preview_label.setText(suffix if active else "")
        self.scale_preview_label.setVisible(active)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        self._refresh_scale_preview()
        self._refresh_netlist_controls()

    def _reset_scale(self) -> None:
        if self._busy:
            return
        self.x_scale_spin.setValue(1.0)
        self.y_scale_spin.setValue(1.0)
        targets = self._selected if self._selected else set(self._custom_scaled)
        for name in list(targets):
            cur = self._options[name]
            self._options[name] = GerberLayerOption(cur.name, cur.mirror, cur.polarity, 1.0, 1.0, cur.angle)
            self._custom_scaled.discard(name)
            self._refresh_row(name)
        self.status_label.setText("涨缩已重置为 1.0000")

    def _apply_common_scale(self) -> None:
        """一键填入现场常用涨缩 X/Y，并同步应用到已选层/已固定层。"""
        if self._busy:
            return
        sx = round(COMMON_SCALE_X, 4)
        sy = round(COMMON_SCALE_Y, 4)
        # 连续设两个 spin 时屏蔽信号，避免中间态触发多次预览刷新
        self.x_scale_spin.blockSignals(True)
        self.y_scale_spin.blockSignals(True)
        try:
            self.x_scale_spin.setValue(sx)
            self.y_scale_spin.setValue(sy)
        finally:
            self.x_scale_spin.blockSignals(False)
            self.y_scale_spin.blockSignals(False)
        self.hide_result_banner()
        self._refresh_scale_preview()
        targets = self._selected if self._selected else set(self._custom_scaled)
        for name in list(targets):
            cur = self._options[name]
            self._options[name] = GerberLayerOption(cur.name, cur.mirror, cur.polarity, sx, sy, cur.angle)
            self._custom_scaled.add(name)
            self._refresh_row(name)
        self.status_label.setText(f"已填入常用涨缩 X={sx:.4f} / Y={sy:.4f}")

    def _apply_selection(self, predicate) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        self._selected = {layer.name for layer in self._layers if predicate(layer)}
        for name in self._rows:
            self._refresh_row(name)
        self._update_count()

    def _select_signal_layers(self) -> None:
        self._apply_selection(
            lambda l: l.context.lower() == "board"
            and l.layer_type.lower() in {"signal", "power_ground", "mixed"}
        )

    def _select_mask_layers(self) -> None:
        self._apply_selection(is_solder_mask_layer)

    def _select_board_layers(self) -> None:
        self._apply_selection(lambda l: l.context.lower() == "board")

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _l: False)

    def _primary_button_text(self) -> str:
        count = len(self._selected)
        return f"导出 {count} 层 GBR" if count > 0 else "导出 GBR"

    def _update_count(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._layers)}")
        self.count_label.setProperty("badge", "countActive" if count > 0 else "count")
        self.count_label.style().unpolish(self.count_label)
        self.count_label.style().polish(self.count_label)
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setEnabled(count > 0)
            self.btn_ok.setText(self._primary_button_text())
        if not self._busy:
            self.status_label.setText("")

    def get_selected_options(self) -> Tuple[GerberLayerOption, ...]:
        global_sx = round(float(self.x_scale_spin.value()), 4)
        global_sy = round(float(self.y_scale_spin.value()), 4)
        result: List[GerberLayerOption] = []
        for layer in self._layers:
            if layer.name not in self._selected:
                continue
            cur = self._options[layer.name]
            if layer.name in self._custom_scaled:
                result.append(cur)
            else:
                result.append(
                    GerberLayerOption(cur.name, cur.mirror, cur.polarity, global_sx, global_sy, cur.angle)
                )
        return tuple(result)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(
            busy,
            self.dir_card,
            self._layer_card,
            self.prefix_input,
            self.suffix_input,
            self.x_scale_spin,
            self.y_scale_spin,
            self.btn_pin_scale,
            self.btn_common_scale,
            self.btn_reset_scale,
            self.btn_refresh,
            self.btn_cancel,
            self.step_combo,
            self.netlist_toggle,
        )
        self._refresh_netlist_controls()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._selected))
            self.btn_ok.setText("执行中…" if busy else self._primary_button_text())
        self.status_label.setText(text or ("正在导出…" if busy else ""))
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
            self.validation_banner.set_banner("warn", "请先选择料号文件夹或 GBR 输出目录。")
            self.dir_card.path_input.setFocus()
            shake_widget(self.dir_card.path_input)
            return
        netlist_check = self.netlist_toggle.is_checked()
        ref_step = self.netlist_ref_combo.currentText().strip()
        cur_step = self.netlist_cur_combo.currentText().strip()
        if netlist_check:
            if not ref_step or not cur_step:
                target = self.netlist_ref_combo if not ref_step else self.netlist_cur_combo
                self.validation_banner.set_banner(
                    "warn", "请先选择有效的参考与目标 Step，或关闭「导出前网络检测」。"
                )
                target.setFocus()
                shake_widget(target)
                return
            if ref_step == cur_step:
                self.validation_banner.set_banner("warn", "网络检测的参考与目标 Step 不能相同。")
                self.netlist_cur_combo.setFocus()
                shake_widget(self.netlist_cur_combo)
                return
        self._clear_validation()
        self.dir_card.remember_current_dir()
        step = self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step
        req = OutputGerberRequest(
            job=self._context.job,
            step=step,
            output_dir=output_dir,
            layers=selected,
            prefix=self.prefix_input.text().strip(),
            suffix=self.suffix_input.text().strip() or ".gbr",
            netlist_check=netlist_check,
            netlist_ref_step=ref_step,
            netlist_cur_step=cur_step,
            auto_sort=self.dir_card.auto_sort_enabled(),
        )
        self.hide_result_banner()
        busy_msg = (
            f"正在网络检测（{ref_step} ↔ {cur_step}）并导出 {len(selected)} 层…"
            if netlist_check
            else f"正在导出 {len(selected)} 个 GBR 图层…"
        )
        self._set_busy(True, busy_msg)

        def _on_ok(result: OutputGerberResult) -> None:
            self._set_busy(False, "" if result.ok else result.message or "导出失败")
            if not result.ok:
                if result.netlist_report is not None and result.netlist_report.has_defects:
                    self.show_error("网络检测未通过 · 已阻止导出", _format_netlist_block_detail(result))
                else:
                    self.show_error("导出失败", result.message or "GBR 导出失败。")
                return
            count = len(result.exported_files)
            if not count:
                self._set_busy(False, "未确认导出文件")
                self.show_error("导出失败", "未收到本次导出的 GBR 文件清单，请先核对输出目录。")
                return
            out_path = result.output_dir or output_dir
            if result.netlist_report is not None:
                rep = result.netlist_report
                banner = (
                    f"网络检测通过（{rep.ref_step} ↔ {rep.target_step}：0 短路 / 0 开路）· "
                    f"成功导出 {count} 个 Gerber 文件 → {out_path}"
                )
            else:
                banner = f"成功导出 {count} 个 Gerber 文件 → {out_path}"
            self.result_text.setToolTip(result.message)
            self.show_result_banner(banner, out_path)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewOutputGerberService

        OutputGerberWindow(_PreviewOutputGerberService()).show_modal()
