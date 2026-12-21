"""钻带输出前端窗体（默认 0 选中、仅显示钻孔属性图层、涨缩预设与文件名实时预览）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_PNL, load_step_naming_config, primary_step_name

from xytd_cam.modules.output_drl import (
    DRILL_SCALE_DECIMALS, build_drill_filename as format_drill_filename, format_drill_scale,
)

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
    SegmentedControl,
    StatusBanner,
    ToggleOptionRow,
    make_layer_type_badge,
    make_scale_spin,
    repolish,
)
from .contracts import (
    LayerMeta,
    OutputDrlContext,
    OutputDrlRequest,
    OutputDrlResult,
)
from .export_widgets import OutputDirCard
from .tokens import COLORS, FONTS, SPACING, module_version
from .window_utils import ensure_qt_app, shake_widget

__all__ = [
    "OutputDrlContext",
    "OutputDrlRequest",
    "OutputDrlResult",
    "OutputDrlWindow",
    "format_drill_filename",
]


class _DrlLayerRow(LayerSelectRow):
    """钻带输出图层勾选行（含左侧松绿选中/悬停指示条）。"""

    def __init__(
        self,
        layer: LayerMeta,
        checked: bool,
        on_toggle,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent, layer.name, checked, on_toggle, "drlRow")
        self.layer = layer
        row = self.layout()

        if layer.layer_type.lower() == "drill":
            badge = QLabel("钻孔", self)
            badge.setProperty("badge", "board")
            row.addWidget(badge)
        else:
            badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
            if badge is not None:
                row.addWidget(badge)


class OutputDrlWindow(BaseToolDialog):
    """钻带输出对话框：默认 0 选中、仅显示钻孔属性图层，支持快捷全选与涨缩预设。"""

    def __init__(
        self,
        service: Any,
        context: Optional[OutputDrlContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("钻带输出", parent, version=module_version("output_drl"))
        self._service = service
        self._context = resolved_context
        self._layers: List[LayerMeta] = [
            item for item in resolved_context.layers if item.layer_type.lower() == "drill"
        ]
        self._selected: Set[str] = set()
        self._rows: Dict[str, _DrlLayerRow] = {}
        self._quick_btns: List[QPushButton] = []
        self._preset_btns: List[QPushButton] = []
        self._machine_touched = False

        self._build_layout()
        self._rebuild_layer_list()
        self._update_filename_preview()
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(840, 600, min_w=720, min_h=500)
        self.layout().setSizeConstraint(QLayout.SetMinimumSize)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "钻带输出",
            "Excellon NC · mm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=lambda _s: self.hide_result_banner(),
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self.validation_banner = StatusBanner(self)
        root.addWidget(self.validation_banner)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 5)
        body.addWidget(self._build_right_panel(), 5)
        root.addLayout(body, 1)

        root.addWidget(self._build_result_banner())
        root.addLayout(
            self._build_footer(
                "导出钻带",
                cancel_text="关闭",
                on_ok=self._on_export,
                on_cancel=self._on_cancel,
            )
        )

    def _build_left_card(self) -> QFrame:
        naming = load_step_naming_config()
        edit_name = primary_step_name(ROLE_EDIT, naming)
        pnl_name = primary_step_name(ROLE_PNL, naming)
        dedup_tooltip = (
            f"导出前只对已勾选的钻孔层，在单片（{edit_name}）、拼板（{pnl_name}）及当前导出 Step "
            "自动执行删除重孔预处理。\n"
            "该预处理会直接移除重叠钻孔且不可撤销，导出前请确认已保存工单。"
        )
        card = self._layer_card = LayerSelectCard(
            self,
            "钻孔图层",
            (
                ("全选", self._select_drill_layers),
                ("清空", self._clear_selection),
            ),
            enable_search=True,
            empty="未匹配到符合条件的钻孔图层",
            help_text=dedup_tooltip,
            warning=dedup_tooltip,
        )
        self.help_badge = card.help_badge
        self.warn_label = card.warning
        self.count_label = card.count
        self.search_input = card.search
        self._quick_btns = list(card.buttons)
        self.layer_list = card.layers
        self.empty_label = card.empty
        return card

    def _build_right_panel(self) -> QWidget:
        panel = QWidget(self)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.md)

        self.dir_card = OutputDirCard(
            self._context.default_output_dir,
            title="钻带输出目录",
            parent=panel,
            job=self._context.job,
            enable_auto_sort=True,
            on_changed=self.hide_result_banner,
        )
        layout.addWidget(self.dir_card)

        opt_card = QFrame(panel)
        opt_card.setProperty("card", True)
        opt_layout = QVBoxLayout(opt_card)
        opt_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        opt_layout.setSpacing(SPACING.sm)

        title = QLabel("机台与涨缩参数", opt_card)
        title.setProperty("role", "sectionTitle")
        opt_layout.addWidget(title)

        m_row = QHBoxLayout()
        m_row.setSpacing(SPACING.sm)
        m_lbl = QLabel("钻孔机台", opt_card)
        m_lbl.setProperty("role", "secondary")
        self.machine_input = QLineEdit(self._context.default_machine or "lt_excellon", opt_card)
        self.machine_input.textEdited.connect(lambda _t: setattr(self, "_machine_touched", True))
        self.machine_input.textChanged.connect(lambda _t: self.hide_result_banner())
        m_row.addWidget(m_lbl)
        m_row.addWidget(self.machine_input, 1)
        opt_layout.addLayout(m_row)

        s_row = QHBoxLayout()
        s_row.setSpacing(SPACING.sm)
        scale_step = 10 ** -DRILL_SCALE_DECIMALS
        sx_lbl = QLabel("X 涨缩", opt_card)
        sx_lbl.setProperty("role", "secondary")
        self.x_scale_spin = make_scale_spin(opt_card, decimals=DRILL_SCALE_DECIMALS, step=scale_step)
        self.x_scale_spin.valueChanged.connect(self._on_param_changed)
        sy_lbl = QLabel("Y 涨缩", opt_card)
        sy_lbl.setProperty("role", "secondary")
        self.y_scale_spin = make_scale_spin(opt_card, decimals=DRILL_SCALE_DECIMALS, step=scale_step)
        self.y_scale_spin.valueChanged.connect(self._on_param_changed)
        s_row.addWidget(sx_lbl)
        s_row.addWidget(self.x_scale_spin, 1)
        s_row.addWidget(sy_lbl)
        s_row.addWidget(self.y_scale_spin, 1)
        opt_layout.addLayout(s_row)

        preset_grid = QGridLayout()
        preset_grid.setSpacing(SPACING.sm)
        presets = (
            ("原大 1.0000", 1.0, 1.0, "原大"),
            ("常用 X+1 / Y+3", 1.0001, 1.0003, "400 mm 以内"),
            ("X+1 / Y+4", 1.0001, 1.0004, "400–500 mm"),
            ("X+2 / Y+5", 1.0002, 1.0005, "500 mm 以上"),
        )
        for index, (label, sx, sy, hint) in enumerate(presets):
            btn = QPushButton(label, opt_card)
            btn.setProperty("variant", "pill")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setToolTip(f"{hint} · X {format_drill_scale(sx)} / Y {format_drill_scale(sy)}")
            btn.clicked.connect(lambda _checked, x=sx, y=sy: self._apply_preset(x, y))
            self._preset_btns.append(btn)
            preset_grid.addWidget(btn, index // 2, index % 2)
        self._quick_btns.extend(self._preset_btns)
        opt_layout.addLayout(preset_grid)

        ang_row = QHBoxLayout()
        ang_row.setSpacing(SPACING.sm)
        ang_lbl = QLabel("旋转角度", opt_card)
        ang_lbl.setProperty("role", "secondary")
        self.angle_combo = SegmentedControl(
            (("0°", 0), ("90°", 90), ("180°", 180), ("270°", 270)),
            opt_card,
        )
        self.angle_combo.changed.connect(lambda _v: self.hide_result_banner())
        ang_row.addWidget(ang_lbl)
        ang_row.addWidget(self.angle_combo, 1)
        opt_layout.addLayout(ang_row)

        self.opt_mirror = ToggleOptionRow(
            "镜像输出钻带",
            checked=False,
            on_change=lambda _c: self.hide_result_banner(),
            parent=opt_card,
        )
        opt_layout.addWidget(self.opt_mirror)

        prev_box = QFrame(opt_card)
        prev_box.setProperty("ruleBox", True)
        p_layout = QVBoxLayout(prev_box)
        p_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        p_layout.setSpacing(SPACING.xs)
        p_head = QLabel("输出文件名预览", prev_box)
        p_head.setProperty("role", "secondary")
        self.preview_label = QLabel("", prev_box)
        self.preview_label.setWordWrap(True)
        self._refresh_preview_style(has_selection=False)
        p_layout.addWidget(p_head)
        p_layout.addWidget(self.preview_label)
        opt_layout.addWidget(prev_box)

        layout.addWidget(opt_card)
        layout.addStretch(1)
        return panel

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
        color = COLORS.brand_fg if active else COLORS.text_muted
        weight = "600" if active else "400"
        self.preview_label.setStyleSheet(
            f"font-family: '{FONTS.mono}', '{FONTS.ui}', sans-serif;"
            f"font-size: {FONTS.small_size}px; color: {color};"
            f"font-weight: {weight}; background: transparent;"
        )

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
            return
        self._refresh_preview_style(has_selection=True)
        names = [format_drill_filename(self._context.job, layer, sx, sy) for layer in selected[:3]]
        if len(selected) > 3:
            names.append(f"… 共 {len(selected)} 个文件")
        self.preview_label.setText("\n".join(names))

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
        self._rows = self._layer_card.populate(
            self._layers,
            lambda layer: _DrlLayerRow(layer, layer.name in self._selected, self._toggle_select, self.layer_list),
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
        for name, row in self._rows.items():
            row.set_checked(name in self._selected)
        self._update_count()
        self._update_filename_preview()

    def _select_drill_layers(self) -> None:
        self._apply_selection(lambda l: l.layer_type.lower() == "drill")

    def _clear_selection(self) -> None:
        self._apply_selection(lambda _l: False)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        self._refresh_preview_style()
        self.angle_combo.update()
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
            self.btn_ok.setText("导出中…" if busy else "导出钻带")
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
        self.result_card.setVisible(False)
        self._set_busy(True, f"正在导出 {len(selected)} 个钻孔层…")

        def _on_ok(result: OutputDrlResult) -> None:
            self._set_busy(False, result.message or "导出完成")
            if not result.ok:
                self.show_error("导出失败", result.message or "钻带导出失败。")
                return
            count = len(result.exported_files) or len(selected)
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
