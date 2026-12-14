"""输出 GBR 前端窗体（默认 0 选中、涨缩所见即所得、逐层镜像与正/负片）。"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Set, Tuple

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

from xytd_cam.modules.output_gerber import (
    build_gerber_output_suffix,
    format_netlist_mismatch_lines,
    is_scale_active,
)

from .base_dialog import (
    BaseToolDialog,
    ToggleOptionRow,
    is_solder_mask_layer,
    make_checkbox_badge,
    make_layer_type_badge,
    make_scale_spin,
    style_checkbox_badge,
)
from .contracts import (
    GerberLayerOption,
    LayerMeta,
    NetlistCompareReport,
    NetlistMismatchGroup,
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


_MAX_DIALOG_MISMATCH_LINES = 16

# 现场常用涨缩：一键填入，免去每次手工输入（默认值仍为 1.0，需手工点按钮才应用）
COMMON_SCALE_X = 0.9998
COMMON_SCALE_Y = 0.9995
COMMON_SCALE_LABEL = f"常用 {COMMON_SCALE_X:.4f}/{COMMON_SCALE_Y:.4f}"


def _match_step_name(steps: Tuple[str, ...], preferred: str) -> str:
    """不区分大小写匹配工单中的目标 Step 原名，未命中返回空串。"""
    target = preferred.strip().lower()
    for name in steps:
        if name.strip().lower() == target:
            return name
    return ""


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
        self.finalize_window(860, 648, min_w=720, min_h=540)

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
            self._context.default_output_dir,
            title="GBR 输出目录",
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
        self.btn_common_scale = QPushButton(COMMON_SCALE_LABEL, opt_card)
        self.btn_common_scale.setToolTip(
            f"一键填入现场常用涨缩 X={COMMON_SCALE_X:.4f} / Y={COMMON_SCALE_Y:.4f}，"
            "并应用到已选层/已固定层，免去手工输入"
        )
        self.btn_common_scale.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_common_scale.clicked.connect(self._apply_common_scale)
        self.btn_reset_scale = QPushButton("重置 1.0", opt_card)
        self.btn_reset_scale.setProperty("variant", "ghost")
        self.btn_reset_scale.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset_scale.clicked.connect(self._reset_scale)
        scale_btn_row.addWidget(self.btn_pin_scale, 1)
        scale_btn_row.addWidget(self.btn_common_scale, 1)
        scale_btn_row.addWidget(self.btn_reset_scale)
        opt_layout.addLayout(scale_btn_row)

        layout.addWidget(opt_card)
        layout.addWidget(self._build_netlist_card(panel))
        layout.addStretch(1)
        return panel

    def _build_netlist_card(self, parent: QWidget) -> QFrame:
        card = QFrame(parent)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        self.netlist_toggle = ToggleOptionRow(
            "导出前网络检测",
            checked=True,
            tooltip="开启后每次导出 GBR 前先比对参考与目标 Step 的 cur 网络表，检出短路或开路时阻断导出并在 Genesis 高亮定位",
            on_change=self._on_netlist_toggle_changed,
            parent=card,
        )
        layout.addWidget(self.netlist_toggle)

        step_row = QHBoxLayout()
        step_row.setSpacing(6)
        ref_lbl = QLabel("参考", card)
        ref_lbl.setProperty("role", "secondary")
        self.netlist_ref_combo = QComboBox(card)
        self.netlist_ref_combo.setMinimumWidth(84)

        sep_lbl = QLabel("↔", card)
        sep_lbl.setProperty("role", "muted")

        cur_lbl = QLabel("目标", card)
        cur_lbl.setProperty("role", "secondary")
        self.netlist_cur_combo = QComboBox(card)
        self.netlist_cur_combo.setMinimumWidth(84)

        steps = tuple(self._context.steps) or ((self._context.step,) if self._context.step else ())
        self._populate_netlist_combo(self.netlist_ref_combo, steps, "orig")
        self._populate_netlist_combo(self.netlist_cur_combo, steps, "edit")
        self.netlist_ref_combo.currentTextChanged.connect(self._on_netlist_param_changed)
        self.netlist_cur_combo.currentTextChanged.connect(self._on_netlist_param_changed)

        step_row.addWidget(ref_lbl)
        step_row.addWidget(self.netlist_ref_combo, 1)
        step_row.addWidget(sep_lbl)
        step_row.addWidget(cur_lbl)
        step_row.addWidget(self.netlist_cur_combo, 1)
        layout.addLayout(step_row)

        self.netlist_hint_label = QLabel("", card)
        self.netlist_hint_label.setWordWrap(True)
        self.netlist_hint_label.setVisible(False)
        layout.addWidget(self.netlist_hint_label)
        self._refresh_netlist_controls()
        return card

    @staticmethod
    def _populate_netlist_combo(combo: QComboBox, steps: Tuple[str, ...], preferred: str) -> None:
        matched = _match_step_name(steps, preferred)
        combo.clear()
        if not matched:
            combo.addItem("")
        combo.addItems(list(steps))
        combo.setCurrentText(matched)

    def _on_netlist_toggle_changed(self, _checked: bool) -> None:
        self.hide_result_banner()
        self._refresh_netlist_controls()

    def _on_netlist_param_changed(self, _text: str) -> None:
        self.hide_result_banner()
        self._refresh_netlist_controls()

    def _refresh_netlist_controls(self) -> None:
        enabled = self.netlist_toggle.is_checked()
        interactive = enabled and not self._busy
        self.netlist_ref_combo.setEnabled(interactive)
        self.netlist_cur_combo.setEnabled(interactive)
        if not enabled:
            self.netlist_hint_label.setVisible(False)
            return
        ref_step = self.netlist_ref_combo.currentText().strip()
        cur_step = self.netlist_cur_combo.currentText().strip()
        hint = ""
        if not ref_step and not cur_step:
            hint = "未检测到 orig / edit，请手动选择比对 Step 或关闭检测"
        elif not ref_step:
            hint = "未检测到 orig，请手动选择参考 Step 或关闭检测"
        elif not cur_step:
            hint = "未检测到 edit，请手动选择目标 Step 或关闭检测"
        elif ref_step == cur_step:
            hint = "参考与目标 Step 不能相同"
        self.netlist_hint_label.setText(hint)
        self.netlist_hint_label.setVisible(bool(hint))
        if hint:
            self.netlist_hint_label.setStyleSheet(
                f"color: {COLORS.status_warn_fg}; font-size: {FONTS.small_size}px; background: transparent;"
            )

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
        self.netlist_toggle.set_enabled(not busy)
        self._refresh_netlist_controls()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and bool(self._selected))
            self.btn_ok.setText("执行中…" if busy else "导出 GBR")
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
            QMessageBox.warning(self, "提示", "请先选择料号文件夹或 GBR 输出目录。")
            return
        self.dir_card.remember_current_dir()
        netlist_check = self.netlist_toggle.is_checked()
        ref_step = self.netlist_ref_combo.currentText().strip()
        cur_step = self.netlist_cur_combo.currentText().strip()
        if netlist_check:
            if not ref_step or not cur_step:
                self.show_error("网络检测配置无效", "请先选择有效的参考与目标 Step，或关闭「导出前网络检测」。")
                return
            if ref_step == cur_step:
                self.show_error("网络检测配置无效", "网络检测的参考与目标 Step 不能相同。")
                return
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
        self.result_card.setVisible(False)
        busy_msg = (
            f"正在网络检测（{ref_step} ↔ {cur_step}）并导出 {len(selected)} 层…"
            if netlist_check
            else f"正在导出 {len(selected)} 个 GBR 图层…"
        )
        self._set_busy(True, busy_msg)

        def _on_ok(result: OutputGerberResult) -> None:
            self._set_busy(False, result.message or "导出完成")
            if not result.ok:
                if result.netlist_report is not None and result.netlist_report.has_defects:
                    self.show_error("网络检测未通过 · 已阻止导出", _format_netlist_block_detail(result))
                else:
                    self.show_error("导出失败", result.message or "GBR 导出失败。")
                return
            count = len(result.exported_files) or len(selected)
            out_path = result.output_dir or output_dir
            if result.netlist_report is not None:
                rep = result.netlist_report
                banner = (
                    f"网络检测通过（{rep.ref_step} ↔ {rep.target_step}：0 短路 / 0 开路）· "
                    f"成功导出 {count} 个 Gerber 文件 → {out_path}"
                )
            else:
                banner = f"成功导出 {count} 个 Gerber 文件 → {out_path}"
            self.show_result_banner(banner, out_path)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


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

    def open_modeless(self) -> _OutputGerberDialog:
        self.dialog.open_modeless()
        return self.dialog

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
            steps=("orig", "edit", "set", "pnl"),
            layers=layers,
            default_output_dir="D:/job/4S43456A0/4S43456A0/",
            default_prefix="4S43456A0-",
        )

    def run(self, request: OutputGerberRequest) -> OutputGerberResult:
        if request.netlist_check and os.environ.get("XYTD_PREVIEW_NETLIST_DEFECT") == "1":
            report = NetlistCompareReport(
                ref_step=request.netlist_ref_step,
                target_step=request.netlist_cur_step,
                short_count=3,
                broken_count=0,
                mismatches=(
                    NetlistMismatchGroup("short", ("NET00000", "NET00004"), ("NET00000",)),
                    NetlistMismatchGroup("short", ("NET00002", "NET00005"), ("NET00001",)),
                    NetlistMismatchGroup("short", ("NET00001", "NET00003"), ("NET00002",)),
                ),
                genesis_page_opened=True,
            )
            return OutputGerberResult(
                ok=False,
                output_dir=request.output_dir,
                exported_files=(),
                message="网络检测阻断 GBR 导出：短路 3 处，开路 0 处。已在 Genesis 打开比对页。",
                netlist_report=report,
            )
        files = tuple(
            f"{request.prefix}{opt.name}{build_gerber_output_suffix(opt.x_scale, opt.y_scale, request.suffix)}"
            for opt in request.layers
        )
        report = (
            NetlistCompareReport(request.netlist_ref_step, request.netlist_cur_step, 0, 0)
            if request.netlist_check
            else None
        )
        return OutputGerberResult(
            ok=True,
            output_dir=request.output_dir,
            exported_files=files,
            message="预览导出完成（网络检测通过）" if report is not None else "预览导出完成",
            netlist_report=report,
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        OutputGerberWindow(_PreviewOutputGerberService()).show()
