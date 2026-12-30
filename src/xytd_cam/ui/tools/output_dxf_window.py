"""导出 DXF前端窗体（默认 0 选中、底层默认开启镜像、支持涨缩与轮廓去重预处理）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from xytd_cam.contracts import (
    DxfLayerOption,
    LayerMeta,
    OutputDxfContext,
    OutputDxfRequest,
    OutputDxfResult,
)
from xytd_cam.modules.export_format import build_dxf_output_suffix, is_scale_active

from ..widgets.base_dialog import (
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
from ..widgets.export_widgets import OutputDirCard
from ..theme.tokens import SPACING, module_version
from ..widgets.window_utils import ensure_qt_app, shake_widget

__all__ = [
    "DxfLayerOption",
    "OutputDxfContext",
    "OutputDxfRequest",
    "OutputDxfResult",
    "OutputDxfWindow",
]


class _DxfLayerRow(LayerSelectRow):
    """支持勾选、悬停反馈、左侧松绿激活条与单独镜像切换的 DXF 图层行。"""

    def __init__(
        self,
        layer: LayerMeta,
        checked: bool,
        mirror: bool,
        on_toggle_select,
        on_toggle_mirror,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent, layer.name, checked, on_toggle_select, "dxfRow")
        self.layer = layer
        self._mirror = mirror
        self._on_toggle_mirror = on_toggle_mirror
        row = self.layout()
        assert row is not None

        type_badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        if type_badge is not None:
            row.addWidget(type_badge)

        self._mirror_btn = QPushButton(self)
        self._mirror_btn.setProperty("variant", "inlineChip")
        self._mirror_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._mirror_btn.setToolTip("点击切换正向 / 镜像输出")
        self._mirror_btn.clicked.connect(lambda: self._on_toggle_mirror(self.layer.name))
        row.addWidget(self._mirror_btn)

        self._refresh()

    def set_state(self, checked: bool, mirror: bool) -> None:
        self._mirror = mirror
        if self.is_checked() != checked:
            self.set_checked(checked)
        else:
            self._refresh()

    def _refresh(self) -> None:
        self._mirror_btn.setText("镜像" if self._mirror else "正向")
        repolish(self._mirror_btn, chipTone="purple" if self._mirror else "neutral")
        super()._refresh()


class OutputDxfWindow(BaseToolDialog):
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
        self.finalize_window(840, 620, min_w=720, min_h=460)
        self._fit_dynamic_content()

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "导出 DXF",
            "AutoCAD 2002 · mm",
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
        body.addWidget(self._build_right_panel(), 4)
        root.addLayout(body, 1)

        root.addWidget(self._build_result_banner())
        root.addLayout(
            self._build_footer(
                "导出 DXF",
                cancel_text="关闭",
                on_ok=self._on_export,
                on_cancel=self._on_cancel,
            )
        )

    def _build_left_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(
            self,
            "导出图层",
            (
                ("阻焊", self._select_mask_layers),
                ("板层", self._select_board_layers),
                ("清空", self._clear_selection),
            ),
            enable_search=True,
            empty="未匹配到符合条件的图层",
        )
        self.count_label = card.count
        self.search_input = card.search
        self._filter_btns = card.buttons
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
            title="DXF 输出目录",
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
        opt_layout.setSpacing(SPACING.md)

        naming_group = QVBoxLayout()
        naming_group.setSpacing(6)
        opt_layout.addLayout(naming_group)

        title = QLabel("输出参数", opt_card)
        title.setProperty("role", "sectionTitle")
        naming_group.addWidget(title)

        p_row = QHBoxLayout()
        p_row.setSpacing(6)
        p_lbl = QLabel("文件前缀", opt_card)
        p_lbl.setProperty("role", "secondary")
        self.prefix_input = QLineEdit(self._context.default_prefix, opt_card)
        self.prefix_input.setPlaceholderText("如：1S43463A0-")
        self.prefix_input.textEdited.connect(lambda _t: setattr(self, "_prefix_touched", True))
        self.prefix_input.textChanged.connect(lambda _t: self.hide_result_banner())
        p_row.addWidget(p_lbl)
        p_row.addWidget(self.prefix_input, 1)
        naming_group.addLayout(p_row)

        m_row = QHBoxLayout()
        m_row.setSpacing(6)
        m_lbl = QLabel("文件模式", opt_card)
        m_lbl.setProperty("role", "secondary")
        self.mode_combo = SegmentedControl(
            (("每层单独", "multiple"), ("合并单文件", "single")),
            opt_card,
        )
        self.mode_combo.changed.connect(lambda _v: self.hide_result_banner())
        m_row.addWidget(m_lbl)
        m_row.addWidget(self.mode_combo, 1)
        naming_group.addLayout(m_row)

        scale_group = QVBoxLayout()
        scale_group.setSpacing(6)
        opt_layout.addLayout(scale_group)

        s_row = QHBoxLayout()
        s_row.setSpacing(6)
        sx_lbl = QLabel("X 涨缩", opt_card)
        sx_lbl.setProperty("role", "secondary")
        self.x_scale_spin = make_scale_spin(opt_card, low=0.5, high=2.0, step=0.0001, decimals=4)
        sy_lbl = QLabel("Y 涨缩", opt_card)
        sy_lbl.setProperty("role", "secondary")
        self.y_scale_spin = make_scale_spin(opt_card, low=0.5, high=2.0, step=0.0001, decimals=4)
        self.x_scale_spin.valueChanged.connect(self._on_scale_changed)
        self.y_scale_spin.valueChanged.connect(self._on_scale_changed)
        s_row.addWidget(sx_lbl)
        s_row.addWidget(self.x_scale_spin, 1)
        s_row.addWidget(sy_lbl)
        s_row.addWidget(self.y_scale_spin, 1)
        scale_group.addLayout(s_row)

        scale_meta_row = QHBoxLayout()
        scale_meta_row.setSpacing(6)
        self.scale_preview_label = QLabel(" ", opt_card)
        self.scale_preview_label.setProperty("badge", "brand")
        self.scale_preview_label.setTextFormat(Qt.TextFormat.PlainText)
        policy = self.scale_preview_label.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.scale_preview_label.setSizePolicy(policy)
        self.scale_preview_label.setWordWrap(False)
        self.scale_preview_label.setToolTip("非 1:1 涨缩时将绕 Profile 中心执行实体缩放，并自动附加万分比后缀")
        self.btn_reset_scale = QPushButton("重置 1.0", opt_card)
        self.btn_reset_scale.setProperty("variant", "pill")
        self.btn_reset_scale.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_reset_scale.clicked.connect(self._reset_scale)
        scale_meta_row.addWidget(self.scale_preview_label)
        scale_meta_row.addStretch(1)
        scale_meta_row.addWidget(self.btn_reset_scale)
        scale_group.addLayout(scale_meta_row)
        self._refresh_scale_preview()

        self.opt_preprocess = ToggleOptionRow(
            "轮廓与去重预处理",
            checked=True,
            tooltip="在临时层执行严格去重；开窗/阻焊/电磁膜/线路等面层追加转轮廓熔合，外形/补强/Mark等纯线层保持原线条拓扑，不修改原层",
            on_change=lambda _c: self.hide_result_banner(),
            parent=opt_card,
        )
        opt_layout.addWidget(self.opt_preprocess)

        layout.addWidget(opt_card)
        layout.addStretch(1)
        return panel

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
        self.scale_preview_label.setText(f"后缀{suffix}" if active else "")
        self.scale_preview_label.setVisible(active)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        self._refresh_scale_preview()
        self.mode_combo.update()
        if self.dir_card.auto_sort_switch is not None:
            self.dir_card.auto_sort_switch.update()

    def _primary_button_text(self) -> str:
        count = len(self._selected)
        return f"导出 {count} 层 DXF" if count > 0 else "导出 DXF"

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
        self.hide_result_banner()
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
