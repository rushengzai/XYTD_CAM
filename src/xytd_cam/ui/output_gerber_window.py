"""输出 GBR 前端窗体（默认 0 选中、涨缩所见即所得、逐层镜像与正/负片）。"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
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

from xytd_cam.modules.output_gerber import build_gerber_output_suffix, is_scale_active

from .base_dialog import (
    BaseToolDialog,
    is_solder_mask_layer,
    make_checkbox_badge,
    make_layer_type_badge,
    make_scale_spin,
    style_checkbox_badge,
)
from .contracts import (
    GerberLayerOption,
    LayerMeta,
    OutputGerberContext,
    OutputGerberRequest,
    OutputGerberResult,
    OutputGerberServiceProtocol,
)
from .export_widgets import OutputDirCard
from .tokens import BRAND_NAME, COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app, install_smooth_scroll

__all__ = [
    "GerberLayerOption",
    "OutputGerberContext",
    "OutputGerberRequest",
    "OutputGerberResult",
    "OutputGerberServiceProtocol",
    "OutputGerberWindow",
    "_PreviewOutputGerberService",
]


class _GerberLayerRow(QFrame):
    """支持勾选、悬停指示条、镜像切换、正/负片切换与单独涨缩标注的 GBR 图层行。"""

    def __init__(
        self,
        layer: LayerMeta,
        checked: bool,
        option: GerberLayerOption,
        has_custom_scale: bool,
        on_toggle_select,
        on_toggle_mirror,
        on_toggle_polarity,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.layer = layer
        self._checked = checked
        self._option = option
        self._has_custom_scale = has_custom_scale
        self._hovered = False
        self._on_toggle_select = on_toggle_select
        self._on_toggle_mirror = on_toggle_mirror
        self._on_toggle_polarity = on_toggle_polarity
        self.setObjectName("gbrRow")
        self.setCursor(QCursor(Qt.PointingHandCursor))

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 10, 6)
        row.setSpacing(6)

        self._indicator = QLabel(self)
        self._indicator.setFixedSize(3, 20)
        row.addWidget(self._indicator)

        self._check_box = make_checkbox_badge(self)
        row.addWidget(self._check_box)

        name_lbl = QLabel(layer.name, self)
        name_lbl.setProperty("role", "mono")
        name_lbl.setStyleSheet("background: transparent; border: none;")
        row.addWidget(name_lbl, 1)

        self._scale_badge = QLabel("", self)
        self._scale_badge.setProperty("badge", "brand")
        row.addWidget(self._scale_badge)

        type_badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        if type_badge is not None:
            row.addWidget(type_badge)

        self._mirror_btn = QPushButton(self)
        self._mirror_btn.setProperty("variant", "inlineChip")
        self._mirror_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self._mirror_btn.setToolTip("点击切换正向 / 镜像输出")
        self._mirror_btn.clicked.connect(lambda: self._on_toggle_mirror(self.layer.name))
        row.addWidget(self._mirror_btn)

        self._polarity_btn = QPushButton(self)
        self._polarity_btn.setProperty("variant", "inlineChip")
        self._polarity_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self._polarity_btn.setToolTip("点击切换正片 / 负片")
        self._polarity_btn.clicked.connect(lambda: self._on_toggle_polarity(self.layer.name))
        row.addWidget(self._polarity_btn)

        self._refresh()

    def set_state(self, checked: bool, option: GerberLayerOption, has_custom_scale: bool) -> None:
        self._checked = checked
        self._option = option
        self._has_custom_scale = has_custom_scale
        self._refresh()

    def _refresh(self) -> None:
        style_checkbox_badge(self._check_box, self._checked)
        if self._checked:
            bg, bar = COLORS.bg_selected, COLORS.brand_primary
        elif self._hovered:
            bg, bar = COLORS.bg_hover, COLORS.border_brand
        else:
            bg, bar = "transparent", "transparent"
        self.setStyleSheet(
            f"QFrame#gbrRow {{ background-color: {bg}; border-radius: {RADII.badge}px; }}"
        )
        self._indicator.setStyleSheet(
            f"background-color: {bar}; border-radius: 2px; border: none;"
        )

        if self._has_custom_scale:
            self._scale_badge.setText(f"{self._option.x_scale:.4f}/{self._option.y_scale:.4f}")
            self._scale_badge.setVisible(True)
        else:
            self._scale_badge.setVisible(False)

        self._mirror_btn.setText("镜像" if self._option.mirror else "正向")
        self._mirror_btn.setProperty("chipTone", "purple" if self._option.mirror else "neutral")
        self._mirror_btn.style().unpolish(self._mirror_btn)
        self._mirror_btn.style().polish(self._mirror_btn)

        is_neg = self._option.polarity == "negative"
        self._polarity_btn.setText("负片" if is_neg else "正片")
        self._polarity_btn.setProperty("chipTone", "warn" if is_neg else "neutral")
        self._polarity_btn.style().unpolish(self._polarity_btn)
        self._polarity_btn.style().polish(self._polarity_btn)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._refresh()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._refresh()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._on_toggle_select(self.layer.name)
            event.accept()
            return
        super().mousePressEvent(event)


class _OutputGerberDialog(BaseToolDialog):
    """输出 GBR 对话框：默认 0 选中，右侧 X/Y 涨缩直接生效，也支持单层差异覆盖。"""

    def __init__(
        self,
        service: OutputGerberServiceProtocol,
        context: OutputGerberContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("输出 GBR", parent, version=module_version("output_gerber"))
        self._service = service
        self._context = context
        self._layers: List[LayerMeta] = list(context.layers)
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
        self.finalize_window(860, 620, min_w=720, min_h=520)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "输出 GBR",
            "Gerber 274X · mm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 6)
        body.addWidget(self._build_right_panel(), 4)
        root.addLayout(body, 1)

        root.addWidget(self._build_result_banner())
        root.addLayout(
            self._build_footer(
                "导出 GBR",
                cancel_text="关闭",
                on_ok=self._on_export,
                on_cancel=self._on_cancel,
            )
        )

    def _build_left_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("导出图层", card)
        title.setProperty("role", "sectionTitle")
        self.count_label = QLabel("", card)
        self.count_label.setProperty("badge", "count")
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.count_label, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.search_input = QLineEdit(card)
        self.search_input.setPlaceholderText("筛选层名…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._rebuild_layer_list)
        filter_row.addWidget(self.search_input, 1)

        for label, handler in (
            ("线路", self._select_signal_layers),
            ("阻焊", self._select_mask_layers),
            ("板层", self._select_board_layers),
            ("清空", self._clear_selection),
        ):
            btn = QPushButton(label, card)
            btn.setProperty("variant", "pill")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(handler)
            filter_row.addWidget(btn)
            self._filter_btns.append(btn)
        layout.addLayout(filter_row)

        self.layer_list = QListWidget(card)
        self.layer_list.setSelectionMode(QListWidget.NoSelection)
        self.layer_list.setFocusPolicy(Qt.NoFocus)
        self.layer_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        install_smooth_scroll(self.layer_list, step_px=38)
        layout.addWidget(self.layer_list, 1)

        self.empty_label = QLabel("未匹配到符合条件的图层", card)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setVisible(False)
        layout.addWidget(self.empty_label, 1)
        return card

    def _build_right_panel(self) -> QWidget:
        panel = QWidget(self)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.md)

        self.dir_card = OutputDirCard(
            self._context.default_output_dir, title="GBR 输出目录", parent=panel
        )
        layout.addWidget(self.dir_card)

        opt_card = QFrame(panel)
        opt_card.setProperty("card", True)
        opt_layout = QVBoxLayout(opt_card)
        opt_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        opt_layout.setSpacing(SPACING.sm)

        title = QLabel("命名与涨缩设置", opt_card)
        title.setProperty("role", "sectionTitle")
        opt_layout.addWidget(title)

        p_row = QHBoxLayout()
        p_lbl = QLabel("文件前缀", opt_card)
        p_lbl.setProperty("role", "secondary")
        self.prefix_input = QLineEdit(self._context.default_prefix, opt_card)
        self.prefix_input.setPlaceholderText("pnl 默认 料号-，edit 默认空")
        self.prefix_input.textEdited.connect(lambda _t: setattr(self, "_prefix_touched", True))
        self.prefix_input.textChanged.connect(lambda _t: self.hide_result_banner())
        p_row.addWidget(p_lbl)
        p_row.addWidget(self.prefix_input, 1)
        opt_layout.addLayout(p_row)

        suf_row = QHBoxLayout()
        suf_lbl = QLabel("文件后缀", opt_card)
        suf_lbl.setProperty("role", "secondary")
        self.suffix_input = QLineEdit(".gbr", opt_card)
        self.suffix_input.textChanged.connect(self._on_param_changed)
        suf_row.addWidget(suf_lbl)
        suf_row.addWidget(self.suffix_input, 1)
        opt_layout.addLayout(suf_row)

        scale_row = QHBoxLayout()
        scale_row.setSpacing(6)
        sx_lbl = QLabel("X 涨缩", opt_card)
        sx_lbl.setProperty("role", "secondary")
        self.x_scale_spin = make_scale_spin(opt_card)
        sy_lbl = QLabel("Y 涨缩", opt_card)
        sy_lbl.setProperty("role", "secondary")
        self.y_scale_spin = make_scale_spin(opt_card)
        self.x_scale_spin.valueChanged.connect(self._on_param_changed)
        self.y_scale_spin.valueChanged.connect(self._on_param_changed)
        scale_row.addWidget(sx_lbl)
        scale_row.addWidget(self.x_scale_spin, 1)
        scale_row.addWidget(sy_lbl)
        scale_row.addWidget(self.y_scale_spin, 1)
        opt_layout.addLayout(scale_row)

        self.scale_preview_label = QLabel("", opt_card)
        self.scale_preview_label.setWordWrap(True)
        self.scale_preview_label.setToolTip("非 1:1 涨缩时将自动附加万分比后缀；单层固定涨缩按各自涨缩生成后缀")
        opt_layout.addWidget(self.scale_preview_label)
        self._refresh_scale_preview()

        scale_btn_row = QHBoxLayout()
        scale_btn_row.setSpacing(6)
        self.btn_pin_scale = QPushButton("固定到已选层", opt_card)
        self.btn_pin_scale.setToolTip("导出时默认应用上方涨缩；需单层差异涨缩时可勾选后点此固定")
        self.btn_pin_scale.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_pin_scale.clicked.connect(self._pin_scale_to_selected)
        self.btn_reset_scale = QPushButton("重置 1.0", opt_card)
        self.btn_reset_scale.setProperty("variant", "ghost")
        self.btn_reset_scale.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset_scale.clicked.connect(self._reset_scale)
        scale_btn_row.addWidget(self.btn_pin_scale, 1)
        scale_btn_row.addWidget(self.btn_reset_scale)
        opt_layout.addLayout(scale_btn_row)

        layout.addWidget(opt_card)
        layout.addStretch(1)
        return panel

    def _on_param_changed(self, *_args) -> None:
        self.hide_result_banner()
        self._refresh_scale_preview()

    def _on_step_changed(self, step: str) -> None:
        self.hide_result_banner()
        if not self._prefix_touched:
            default_prefix = f"{self._context.job.upper()}-" if step.strip().lower() == "pnl" else ""
            self.prefix_input.setText(default_prefix)

    def _rebuild_layer_list(self) -> None:
        kw = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        self.layer_list.clear()
        self._rows.clear()
        for layer in self._layers:
            if kw and kw not in layer.name.lower():
                continue
            row = _GerberLayerRow(
                layer,
                layer.name in self._selected,
                self._options[layer.name],
                layer.name in self._custom_scaled,
                self._toggle_select,
                self._toggle_mirror,
                self._toggle_polarity,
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

    def _pin_scale_to_selected(self) -> None:
        if self._busy or not self._selected:
            return
        sx = round(float(self.x_scale_spin.value()), 4)
        sy = round(float(self.y_scale_spin.value()), 4)
        for name in self._selected:
            cur = self._options[name]
            self._options[name] = GerberLayerOption(cur.name, cur.mirror, cur.polarity, sx, sy, cur.angle)
            if abs(sx - 1.0) > 1e-6 or abs(sy - 1.0) > 1e-6:
                self._custom_scaled.add(name)
            else:
                self._custom_scaled.discard(name)
            self._refresh_row(name)
        self.status_label.setText(f"已为 {len(self._selected)} 层固定涨缩 X={sx:.4f} / Y={sy:.4f}")

    def _refresh_scale_preview(self) -> None:
        x_scale = float(self.x_scale_spin.value())
        y_scale = float(self.y_scale_spin.value())
        active = is_scale_active(x_scale, y_scale)
        suffix = build_gerber_output_suffix(x_scale, y_scale, self.suffix_input.text())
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
        self._busy = busy
        self.dir_card.set_enabled(not busy)
        controls = [
            self.search_input,
            self.layer_list,
            *self._filter_btns,
            self.prefix_input,
            self.suffix_input,
            self.x_scale_spin,
            self.y_scale_spin,
            self.btn_pin_scale,
            self.btn_reset_scale,
            self.btn_cancel,
        ]
        if self.step_combo is not None:
            controls.append(self.step_combo)
        for w in controls:
            w.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._selected))
            self.btn_ok.setText("导出中…" if busy else "导出 GBR")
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
            QMessageBox.warning(self, "提示", "请先指定有效的 GBR 输出目录。")
            return
        step = self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step
        self.result_card.setVisible(False)
        self._set_busy(True, f"正在导出 {len(selected)} 个 GBR 图层…")
        try:
            result = self._service.run(
                OutputGerberRequest(
                    job=self._context.job,
                    step=step,
                    output_dir=output_dir,
                    layers=selected,
                    prefix=self.prefix_input.text().strip(),
                    suffix=self.suffix_input.text().strip() or ".gbr",
                )
            )
        except Exception as exc:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))
            return

        self._set_busy(False, result.message or "导出完成")
        if not result.ok:
            self.show_error("导出失败", result.message or "GBR 导出失败。")
            return

        count = len(result.exported_files) or len(selected)
        self.show_result_banner(
            f"成功导出 {count} 个 Gerber 文件 → {result.output_dir or output_dir}",
            result.output_dir or output_dir,
        )


class OutputGerberWindow:
    """输出 GBR 窗体封装。"""

    def __init__(
        self,
        service: OutputGerberServiceProtocol,
        context: Optional[OutputGerberContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _OutputGerberDialog(self._service, self._context, parent=parent)

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewOutputGerberService:
    """无 Genesis 环境下的输出 GBR 预览服务。"""

    def load_context(self) -> OutputGerberContext:
        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("l2", "board", "signal", "inner"),
            LayerMeta("l3", "board", "signal", "inner"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("gts", "board", "solder_mask", "top"),
            LayerMeta("gbs", "board", "solder_mask", "bottom"),
            LayerMeta("gto", "board", "silk_screen", "top"),
            LayerMeta("gbo", "board", "silk_screen", "bottom"),
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("f01", "board", "drill", "none"),
        )
        return OutputGerberContext(
            job="4s43456a0",
            step="pnl",
            steps=("edit", "set", "pnl"),
            layers=layers,
            default_output_dir="D:/job/4S43456A0/4S43456A0/",
            default_prefix="4S43456A0-",
        )

    def run(self, request: OutputGerberRequest) -> OutputGerberResult:
        files = tuple(
            f"{request.prefix}{opt.name}{build_gerber_output_suffix(opt.x_scale, opt.y_scale, request.suffix)}"
            for opt in request.layers
        )
        return OutputGerberResult(
            ok=True,
            output_dir=request.output_dir,
            exported_files=files,
            message="预览导出完成",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        OutputGerberWindow(_PreviewOutputGerberService()).show()
