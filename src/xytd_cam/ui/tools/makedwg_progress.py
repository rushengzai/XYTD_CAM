"""Makedwg progress."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import FrozenSet, Optional, Tuple
from xytd_cam.core.export_sorter import load_remembered_job_dir
from xytd_cam.modules.makedwg.layout import load_makedwg_frame_config, load_makedwg_layout_defaults
from xytd_cam.modules.makedwg.rules import Override, resolve_units, Unit
from xytd_cam.modules.makedwg.layout import relabel
from ..widgets.base_dialog import progress_key, repolish
from xytd_cam.contracts import MakeDwgContext, MakeDwgFrameConfig, MakeDwgLabel, SmtBom
from .makedwg_preview import _LayoutOptions


@dataclass(frozen=True)
class _DwgProgress:
    selected: FrozenSet[str]
    output_layer: str
    generated_from: FrozenSet[str]
    output_dir: str
    auto_sort: bool
    frame_config: MakeDwgFrameConfig
    options: _LayoutOptions
    generated_options: _LayoutOptions
    canvas_digest: str
    frame_digest: str
    created_layers: Tuple[str, ...]
    bom: Optional[SmtBom] = None
    overrides: Tuple[Override, ...] = ()
    units: Tuple[Unit, ...] = ()
    labels: Tuple[MakeDwgLabel, ...] = ()
    output_layers: Tuple[str, ...] = ()
    resolved_bom_placement: str = ""


class _MakedwgProgress:
    def _export_labels(self):
        # 旧版服务的画布不带单元明细，沿用原有的裸图导出流程。
        if not self._units or not self._generated_layer:
            return ()
        if self._generated_from != self._selected:
            raise ValueError("选层已变，请重新生成")
        generated = self._generated_options
        if not self._options.show_labels:
            generated = replace(generated, show_labels=False, label_height_mm=self._options.label_height_mm,
                                label_gap_mm=self._options.label_gap_mm)
        if generated.outline_source != self._options.outline_source:
            raise ValueError("外形已变，请重新生成")
        if generated != self._options:
            raise ValueError("排版已变，请重新生成")
        current = resolve_units([l for l in self._layers if l.name in self._selected], self._rules, self._overrides)
        if [u.geometry for u in current] != [u.geometry for u in self._units]:
            raise ValueError("图层规则已变，请重新生成")
        return relabel(current, self._labels) if self._options.show_labels else ()

    def _update_export_hint(self) -> None:
        changed = self._generated_layer and self._generated_from != self._selected
        hint = "选层已变，仍导出现有图" if changed else "可先微调画布"
        if self._generated_layer and self._generated_options != self._options:
            hint = ("外形已变，仍导出现有图" if self._generated_options.outline_source != self._options.outline_source
                    else "排版已变，仍导出现有图")
        if self._units and self._generated_layer:
            try:
                hint = "导出时添加名称" if self._export_labels() else "可先微调画布"
            except (ValueError, RuntimeError) as exc:
                hint = str(exc)
        if self._created_layers:
            hint += "，导出成功后删除新建层"
        self.export_hint.setText(hint)
        tip = hint + ("，生成时的图层：" + "、".join(sorted(self._generated_from)) if changed else "")
        if self._created_layers:
            tip += "\n本次新建：" + "、".join(self._created_layers) + "。微调过的参考框会保留。"
        self.export_hint.setToolTip(tip)

    def _sync_action_buttons(self, action: str = "") -> None:
        ready = not self._busy and not self._blocked
        exporting = self._busy and action == "export"
        generating = self._busy and action == "generate"
        self.btn_export_dwg.setEnabled(ready and bool(self._generated_layer))
        self.btn_export_dwg.setText("导出中…" if exporting else "导出为 DWG")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(ready and bool(self._selected))
            label = "重新生成" if self._generated_layer else f"生成{self._drawing_label()}"
            self.btn_ok.setText("生成中…" if generating else label)

    def _sync_stage_ui(self) -> None:
        """同步两阶段唯一主操作重心：生成前主按钮为「生成单体图」，生成后切换为「导出为 DWG」。"""
        has_generated = bool(self._generated_layer)
        self._update_export_hint()
        if has_generated:
            layers = self._generated_layers or (self._generated_layer,)
            full_text = " / ".join(layers)
            if len(layers) > 1 and "-" in layers[0]:
                prefix = layers[0].rsplit("-", 1)[0] + "-"
                if all(name.casefold().startswith(prefix.casefold()) for name in layers[1:]):
                    badge_text = layers[0] + " / " + " / ".join(name[len(prefix):] for name in layers[1:])
                else:
                    badge_text = full_text
            else:
                badge_text = full_text
            self.export_layer_badge.setText(badge_text)
            self.export_layer_badge.setToolTip(full_text)
        reveal = getattr(self, "_export_reveal", None)
        if reveal is not None:
            if has_generated and reveal.is_revealed():
                reveal.sync_height()
            else:
                reveal.set_revealed(has_generated)
        else:
            self.export_panel.setVisible(has_generated)
        self.btn_export_dwg.setVisible(has_generated)
        self.btn_export_dwg.setDefault(has_generated)
        self._sync_action_buttons()
        self._sync_content_height()
        repolish(self.btn_export_dwg, variant="primary")
        if self.btn_ok is not None:
            self.btn_ok.setDefault(not has_generated)
            repolish(self.btn_ok, variant="" if has_generated else "primary")

    def _on_primary_action(self) -> None:
        if self._generated_layer:
            self._on_export_dwg()
        else:
            self._on_confirm()

    def _load_context(self) -> MakeDwgContext:
        if self._progress:
            return self._service.load_context(resume_keys=tuple(self._progress))
        return self._service.load_context()

    def _save_progress(self) -> None:
        # 切换 STEP 的信号触发时下拉框已经改变，旧进度始终使用页面原先的上下文。
        key = progress_key(self._context.job, self._context.step)
        if not all(key) or self._exported:
            return
        if not self._selected and not self._generated_layer and not self._bom:
            self._progress.pop(key, None)
            return
        layers = self._generated_layers or ((self._generated_layer,) if self._generated_layer else ())
        self._progress[key] = _DwgProgress(
            frozenset(self._selected), layers[0] if layers else "", self._generated_from,
            self.dir_card.output_dir(), self.dir_card.auto_sort_enabled(), self._frame_config,
            self._options, self._generated_options, self._canvas_digest, self._frame_digest,
            self._created_layers, self._bom, self._overrides, self._units, self._labels,
            layers, self._resolved_bom_placement,
        )

    def _restore_progress(self) -> str:
        ctx = self._context
        select_step = getattr(self._service, "_select_drawing_step", None)
        if select_step is not None:
            select_step(ctx)
        saved = self._progress.get(progress_key(ctx.job, ctx.step))
        self._exported = False
        self._generated_layer = ""
        self._generated_layers = ()
        self._generated_from = frozenset()
        self._selected.clear()
        self.hide_result_banner()
        self._header_subtitle_label.setText(f"输出 {self._output_label(ctx.step.lower())}")
        # 其它料号可能改过全局图框偏好。恢复当前任务时只更新本窗体，不覆盖全局设置。
        variant = self._frame_variant()
        self._options = saved.options if saved else _LayoutOptions(
            clip_outside=variant == "smt", **load_makedwg_layout_defaults(variant),
        )
        self._generated_options = saved.generated_options if saved else _LayoutOptions()
        self._canvas_digest = saved.canvas_digest if saved else ""
        self._frame_digest = saved.frame_digest if saved else ""
        self._resolved_bom_placement = saved.resolved_bom_placement if saved else ""
        self._created_layers = saved.created_layers if saved else ()
        self._overrides = saved.overrides if saved else ()
        self._units = saved.units if saved else ()
        self._labels = saved.labels if saved else ()
        self._bom = saved.bom if saved and variant == "smt" else None
        self._frame_config = saved.frame_config if saved else load_makedwg_frame_config(variant)
        if getattr(self, "outline_control", None) is not None:
            self.outline_control.setCurrentData(self._options.outline_source, animate=False, emit_signal=False)
        self._update_layout_summary()
        self.frame_toggle.set_checked(self._frame_config.enabled)
        self._refresh_frame_summary()
        self.dir_card.set_job(ctx.job)
        self.dir_card.set_auto_sort(saved.auto_sort if saved else True)
        self.dir_card.path_input.setText(saved.output_dir if saved else load_remembered_job_dir(ctx.job))
        self.dir_card.path_input.setCursorPosition(0)
        message = ""
        if saved:
            all_names = {layer.name.casefold(): layer.name for layer in self._layers}
            visible_names = {layer.name.casefold(): layer.name for layer in self._visible_layers()}
            self._selected = {visible_names[name.casefold()] for name in saved.selected if name.casefold() in visible_names}
            message = "已恢复选层，待生成" if self._selected else "原选层已失效，请重新选择"
            if self._selected and len(self._selected) != len(saved.selected):
                message = "部分原选层已失效，请核对"
            saved_layers = saved.output_layers or ((saved.output_layer,) if saved.output_layer else ())
            if saved_layers:
                # 仅认可本次工作台已生成且本次读取仍存在的目标层，避免误导出历史图层。
                expected_order = self._output_names(ctx.step)
                expected = {name.casefold() for name in expected_order}
                if (len(saved_layers) == len(expected)
                        and {name.casefold() for name in saved_layers} == expected
                        and all(name.casefold() in all_names for name in expected_order)):
                    self._generated_layers = tuple(all_names[name.casefold()] for name in expected_order)
                    self._generated_layer = self._generated_layers[0]
                    self._generated_from = saved.generated_from
                    message = "已恢复，待导出"
                else:
                    message = "目标层已失效，请重新生成"
            self._save_progress()
        self._rebuild_layer_list()
        self._sync_stage_ui()
        self.btn_restart.setVisible(bool(self._selected or self._generated_layer or self._bom))
        return message

    def _restart(self) -> None:
        if self._busy or self._blocked:
            return
        self._progress.pop(progress_key(self._context.job, self._context.step), None)
        if self.search_input is not None:
            self.search_input.clear()
        self._restore_progress()
        self._set_status("请重新选择输出图层")

    def _on_step_changed(self, step: str) -> None:
        if getattr(self._service, "drawing_step_locked", False) is True:
            self.sync_step_combo(self.step_combo, self._context.steps, self._context.step)
            self._set_status("工作台已锁定目标，请重新选择后重开工具。")
            return
        self._save_progress()
        step = step.strip()
        saved = self._progress.get(progress_key(self._context.job, step))
        if saved and (saved.output_layers or saved.output_layer):
            # 在本窗口生成后，初始矩阵未包含新图层。切回时重新向 Genesis 核实。
            self._refresh_context(step)
            return
        self._context = replace(self._context, step=step)
        self._set_status(self._restore_progress())
