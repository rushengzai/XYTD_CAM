"""DXF 输出前端窗体（默认 0 选中、全层默认正向、清理冗余文案）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.output_dxf import build_dxf_output_suffix, is_scale_active

from .base_dialog import LayerSelectCard, LayerSelectRow
from .base_dialog import (
    BaseToolDialog,
    SegmentedControl,
    ToggleOptionRow,
    is_bottom_layer,
    is_solder_mask_layer,
    make_checkbox_badge,
    make_layer_type_badge,
    make_scale_spin,
    style_checkbox_badge,
)
from .contracts import (
    DxfLayerOption,
    LayerMeta,
    OutputDxfContext,
    OutputDxfRequest,
    OutputDxfResult,
)
from .export_widgets import OutputDirCard
from .tokens import BRAND_NAME, COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app, install_smooth_scroll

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

        type_badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        if type_badge is not None:
            row.addWidget(type_badge)

        self._mirror_btn = QPushButton(self)
        self._mirror_btn.setProperty("variant", "inlineChip")
        self._mirror_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self._mirror_btn.setToolTip("点击切换正向 / 镜像输出")
        self._mirror_btn.clicked.connect(lambda: self._on_toggle_mirror(self.layer.name))
        row.addWidget(self._mirror_btn)

        self._refresh()

    def set_state(self, checked: bool, mirror: bool) -> None:
        self._checked = checked
        self._mirror = mirror
        self._refresh()

    def _refresh(self) -> None:
        super()._refresh()


        self._mirror_btn.setText("镜像" if self._mirror else "正向")
        self._mirror_btn.setProperty("chipTone", "purple" if self._mirror else "neutral")
        self._mirror_btn.style().unpolish(self._mirror_btn)
        self._mirror_btn.style().polish(self._mirror_btn)


class OutputDxfWindow(BaseToolDialog):
    """DXF 输出对话框：默认 0 选中、底层默认开启镜像，参数简洁直觉。"""

    def __init__(
        self,
        service: Any,
        context: Optional[OutputDxfContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        if context is None:
            context = service.load_context()
        super().__init__("DXF 输出", parent, version=module_version("output_dxf"))
        self._service = service
        self._context = context
        self._layers: List[LayerMeta] = list(context.layers)
        self._selected: Set[str] = set()
        self._mirrors: Dict[str, bool] = {
            layer.name: is_bottom_layer(layer) for layer in self._layers
        }
        self._rows: Dict[str, _DxfLayerRow] = {}
        self._filter_btns: List[QPushButton] = []

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_export, on_cancel=self._on_cancel)
        self.finalize_window(820, 620, min_w=680, min_h=520)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "DXF 输出",
            "AutoCAD 2002 · mm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
        )
        root.addWidget(header)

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
        card = LayerSelectCard(
            self, "导出图层", (
                ("阻焊", self._select_mask_layers),
                ("板层", self._select_board_layers),
                ("清空", self._clear_selection),
            ),
            empty="未匹配到符合条件的图层",
            search=self._rebuild_layer_list,
        )
        self.count_label, self.layer_list, self.empty_label = card.count, card.layers, card.empty
        self.search_input, self._filter_btns = card.search, card.buttons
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
        opt_layout.setSpacing(SPACING.sm)

        title = QLabel("输出参数", opt_card)
        title.setProperty("role", "sectionTitle")
        opt_layout.addWidget(title)

        p_row = QHBoxLayout()
        p_lbl = QLabel("文件前缀", opt_card)
        p_lbl.setProperty("role", "secondary")
        self.prefix_input = QLineEdit(self._context.default_prefix, opt_card)
        self.prefix_input.setPlaceholderText("如：1S43463A0-")
        self.prefix_input.textChanged.connect(lambda _t: self.hide_result_banner())
        p_row.addWidget(p_lbl)
        p_row.addWidget(self.prefix_input, 1)
        opt_layout.addLayout(p_row)

        m_row = QHBoxLayout()
        m_row.setSpacing(SPACING.sm)
        m_lbl = QLabel("文件模式", opt_card)
        m_lbl.setProperty("role", "secondary")
        self.mode_combo = SegmentedControl(
            (("每层单独", "multiple"), ("合并单文件", "single")),
            opt_card,
        )
        self.mode_combo.changed.connect(lambda _v: self.hide_result_banner())
        m_row.addWidget(m_lbl)
        m_row.addWidget(self.mode_combo, 1)
        opt_layout.addLayout(m_row)

        s_row = QHBoxLayout()
        s_row.setSpacing(SPACING.sm)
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
        opt_layout.addLayout(s_row)

        scale_meta_row = QHBoxLayout()
        scale_meta_row.setSpacing(6)
        self.scale_preview_label = QLabel("", opt_card)
        self.scale_preview_label.setWordWrap(False)
        self.scale_preview_label.setToolTip("非 1:1 涨缩时将绕 Profile 中心执行实体缩放，并自动附加万分比后缀")
        self.btn_reset_scale = QPushButton("重置 1.0", opt_card)
        self.btn_reset_scale.setProperty("variant", "ghost")
        self.btn_reset_scale.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset_scale.clicked.connect(self._reset_scale)
        scale_meta_row.addWidget(self.scale_preview_label)
        scale_meta_row.addStretch(1)
        scale_meta_row.addWidget(self.btn_reset_scale)
        opt_layout.addLayout(scale_meta_row)
        self._refresh_scale_preview()

        self.opt_preprocess = ToggleOptionRow(
            "轮廓预处理",
            checked=True,
            tooltip="自动按子 Step 转轮廓并去重后再导出",
            on_change=lambda _c: self.hide_result_banner(),
            parent=opt_card,
        )
        opt_layout.addWidget(self.opt_preprocess)

        layout.addWidget(opt_card)
        layout.addStretch(1)
        return panel

    def _rebuild_layer_list(self) -> None:
        kw = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        self.layer_list.clear()
        self._rows.clear()
        for layer in self._layers:
            if kw and kw not in layer.name.lower():
                continue
            row = _DxfLayerRow(
                layer,
                layer.name in self._selected,
                self._mirrors.get(layer.name, False),
                self._toggle_select,
                self._toggle_mirror,
                self.layer_list,
            )
            item = QListWidgetItem(self.layer_list)
            item.setSizeHint(row.sizeHint())
            self.layer_list.addItem(item)
            self.layer_list.setItemWidget(item, row)
            self._rows[layer.name] = row
        has_rows = self.layer_list.count() > 0
        self.layer_list.setVisible(has_rows)
        self.empty_label.setVisible(not has_rows)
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
            self.scale_preview_label.setText(f"后缀 {suffix}")
            self.scale_preview_label.setStyleSheet(
                f"background-color: {COLORS.bg_selected}; color: {COLORS.brand_fg};"
                f"border: 1px solid {COLORS.border_brand}; border-radius: {RADII.badge}px;"
                f"padding: 4px 9px; font-size: {FONTS.small_size}px;"
                f"font-family: '{FONTS.mono}', '{FONTS.ui}', sans-serif; font-weight: 600;"
            )
        else:
            self.scale_preview_label.setText("")

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        self._refresh_scale_preview()

    def _update_count(self) -> None:
        count = len(self._selected)
        self.count_label.setText(f"已选 {count} / {len(self._layers)}")
        self.count_label.setProperty("badge", "countActive" if count > 0 else "count")
        self.count_label.style().unpolish(self.count_label)
        self.count_label.style().polish(self.count_label)
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setEnabled(count > 0)
        if not self._busy:
            self.status_label.setText("")

    def get_selected_options(self) -> Tuple[DxfLayerOption, ...]:
        return tuple(
            DxfLayerOption(layer.name, self._mirrors.get(layer.name, False))
            for layer in self._layers
            if layer.name in self._selected
        )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        self.dir_card.set_enabled(not busy)
        self.opt_preprocess.set_enabled(not busy)
        controls = [
            self.search_input,
            self.layer_list,
            *self._filter_btns,
            self.prefix_input,
            self.mode_combo,
            self.x_scale_spin,
            self.y_scale_spin,
            self.btn_reset_scale,
            self.btn_cancel,
        ]
        if self.step_combo is not None:
            controls.append(self.step_combo)
        for w in controls:
            w.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._selected))
            self.btn_ok.setText("导出中…" if busy else "导出 DXF")
        self.status_label.setText(text or ("正在导出…" if busy else ""))
        QApplication.processEvents()

    def _on_export(self) -> None:
        if self._busy:
            return
        selected = self.get_selected_options()
        if not selected:
            return
        output_dir = self.dir_card.output_dir()
        if not output_dir:
            QMessageBox.warning(self, "提示", "请先选择料号文件夹或 DXF 输出目录。")
            return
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
            self._set_busy(False, result.message or "导出完成")
            if not result.ok:
                self.show_error("导出失败", result.message or "DXF 导出失败。")
                return
            count = len(result.exported_files) or len(selected)
            self.show_result_banner(
                f"成功导出 {count} 个 DXF 文件 → {result.output_dir or output_dir}",
                result.output_dir or output_dir,
            )

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)
