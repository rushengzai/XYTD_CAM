"""输出 GBR 前端窗体（默认 0 选中、涨缩所见即所得、逐层镜像与正/负片）。"""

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
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.step_naming import (
    ROLE_EDIT,
    ROLE_ORIG,
    ROLE_PNL,
    STEP_ROLES,
    is_step_role,
    load_step_naming_config,
    primary_step_name,
    resolve_step_by_role,
)
from xytd_cam.modules.output_gerber import (
    build_gerber_output_suffix,
    format_netlist_mismatch_lines,
    is_scale_active,
)

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
    StatusBanner,
    ToggleOptionRow,
    is_solder_mask_layer,
    make_layer_type_badge,
    make_scale_spin,
    repolish,
)
from .contracts import (
    GerberLayerOption,
    LayerMeta,
    OutputGerberContext,
    OutputGerberRequest,
    OutputGerberResult,
)
from .export_widgets import OutputDirCard
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app, shake_widget

__all__ = [
    "GerberLayerOption",
    "OutputGerberContext",
    "OutputGerberRequest",
    "OutputGerberResult",
    "OutputGerberWindow",
]


_MAX_DIALOG_MISMATCH_LINES = 16

# 现场常用涨缩：一键填入，免去每次手工输入（默认值仍为 1.0，需手工点按钮才应用）
COMMON_SCALE_X = 0.9998
COMMON_SCALE_Y = 0.9995
COMMON_SCALE_LABEL = f"常用 {COMMON_SCALE_X:.4f}/{COMMON_SCALE_Y:.4f}"


def _match_step_name(steps: Tuple[str, ...], preferred: str) -> str:
    """按语义角色（orig/edit/set/pnl）或名称精确匹配工单中的目标 Step 原名，未命中返回空串。"""
    target = preferred.strip().lower()
    if target in STEP_ROLES:
        return resolve_step_by_role(steps, target) or ""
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


class _GerberLayerRow(LayerSelectRow):
    """支持勾选、悬停指示条、镜像切换、正/负片切换与可点击解绑单层涨缩的 GBR 图层行。"""

    def __init__(
        self,
        layer: LayerMeta,
        checked: bool,
        option: GerberLayerOption,
        has_custom_scale: bool,
        on_toggle_select,
        on_toggle_mirror,
        on_toggle_polarity,
        on_unpin_scale=None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent, layer.name, checked, on_toggle_select, "gbrRow")
        self.layer = layer
        self._option = option
        self._has_custom_scale = has_custom_scale
        self._on_toggle_mirror = on_toggle_mirror
        self._on_toggle_polarity = on_toggle_polarity
        self._on_unpin_scale = on_unpin_scale

        row = self.layout()
        row.setSpacing(6)

        self._scale_badge = QPushButton("", self)
        self._scale_badge.setProperty("variant", "inlineChip")
        self._scale_badge.setCursor(QCursor(Qt.PointingHandCursor))
        self._scale_badge.setToolTip("点击解除单层固定涨缩，恢复跟随右侧全局涨缩")
        self._scale_badge.clicked.connect(self._handle_unpin_scale)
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

    def _handle_unpin_scale(self) -> None:
        if self._on_unpin_scale is not None:
            self._on_unpin_scale(self.layer.name)

    def set_state(self, checked: bool, option: GerberLayerOption, has_custom_scale: bool) -> None:
        self._checked = checked
        self._option = option
        self._has_custom_scale = has_custom_scale
        self._refresh()

    def _refresh(self) -> None:
        if self._has_custom_scale:
            x_ppm = round((self._option.x_scale - 1.0) * 10000.0, 1)
            y_ppm = round((self._option.y_scale - 1.0) * 10000.0, 1)
            x_txt = f"{x_ppm:+g}"
            y_txt = f"{y_ppm:+g}"
            self._scale_badge.setText(f"X{x_txt}/Y{y_txt} ×")
            self._scale_badge.setToolTip(
                f"已锁定单层涨缩：X={self._option.x_scale:.4f} / Y={self._option.y_scale:.4f}\n"
                "点击解除锁定并恢复跟随右侧全局涨缩"
            )
            repolish(self._scale_badge, chipTone="brand")
            self._scale_badge.setVisible(True)
        else:
            repolish(self._scale_badge, chipTone="neutral")
            self._scale_badge.setVisible(False)

        self._mirror_btn.setText("镜像" if self._option.mirror else "正向")
        repolish(self._mirror_btn, chipTone="purple" if self._option.mirror else "neutral")

        is_neg = self._option.polarity == "negative"
        self._polarity_btn.setText("负片" if is_neg else "正片")
        repolish(self._polarity_btn, chipTone="warn" if is_neg else "neutral")
        super()._refresh()


class OutputGerberWindow(BaseToolDialog):
    """输出 GBR 对话框：默认 0 选中，右侧 X/Y 涨缩直接生效，也支持单层差异覆盖。"""

    def __init__(
        self,
        service: Any,
        context: Optional[OutputGerberContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("输出 GBR", parent, version=module_version("output_gerber"))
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
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self.validation_banner = StatusBanner(self)
        root.addWidget(self.validation_banner)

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
        card = self._layer_card = LayerSelectCard(
            self,
            "导出图层",
            (
                ("线路", self._select_signal_layers),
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

        title_row = QHBoxLayout()
        title_row.setSpacing(SPACING.sm)
        title = QLabel("命名与涨缩设置", opt_card)
        title.setProperty("role", "sectionTitle")
        self.scale_preview_label = QLabel("", opt_card)
        self.scale_preview_label.setWordWrap(False)
        self.scale_preview_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.scale_preview_label.setToolTip("非 1:1 涨缩时将自动附加万分比后缀；单层固定涨缩按各自涨缩生成后缀")
        title_row.addWidget(title)
        title_row.addStretch(1)
        title_row.addWidget(self.scale_preview_label, 0, Qt.AlignVCenter)
        opt_layout.addLayout(title_row)

        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        p_lbl = QLabel("前缀", opt_card)
        p_lbl.setProperty("role", "secondary")
        self.prefix_input = QLineEdit(self._context.default_prefix, opt_card)
        self.prefix_input.setPlaceholderText(f"拼板（{primary_step_name(ROLE_PNL)}）默认 料号-")
        self.prefix_input.setToolTip(f"文件前缀：拼板（如 {primary_step_name(ROLE_PNL)}）默认 料号-，其余默认空")
        self.prefix_input.textEdited.connect(lambda _t: setattr(self, "_prefix_touched", True))
        self.prefix_input.textChanged.connect(lambda _t: self.hide_result_banner())

        suf_lbl = QLabel("后缀", opt_card)
        suf_lbl.setProperty("role", "secondary")
        self.suffix_input = QLineEdit(".gbr", opt_card)
        self.suffix_input.setToolTip("输出文件后缀，默认 .gbr")
        self.suffix_input.textChanged.connect(self._on_param_changed)

        name_row.addWidget(p_lbl)
        name_row.addWidget(self.prefix_input, 7)
        name_row.addWidget(suf_lbl)
        name_row.addWidget(self.suffix_input, 4)
        opt_layout.addLayout(name_row)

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
        self._refresh_scale_preview()

        preset_row = QHBoxLayout()
        preset_row.setSpacing(SPACING.sm)
        self.btn_common_scale = QPushButton(COMMON_SCALE_LABEL, opt_card)
        self.btn_common_scale.setProperty("variant", "pill")
        self.btn_common_scale.setToolTip(
            f"一键填入现场常用涨缩 X={COMMON_SCALE_X:.4f} / Y={COMMON_SCALE_Y:.4f}，"
            "并应用到已选层/已固定层，免去手工输入"
        )
        self.btn_common_scale.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_common_scale.clicked.connect(self._apply_common_scale)
        self.btn_reset_scale = QPushButton("重置 1.0", opt_card)
        self.btn_reset_scale.setProperty("variant", "pill")
        self.btn_reset_scale.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset_scale.clicked.connect(self._reset_scale)
        preset_row.addWidget(self.btn_common_scale)
        preset_row.addWidget(self.btn_reset_scale)
        preset_row.addStretch(1)
        opt_layout.addLayout(preset_row)

        self.btn_pin_scale = QPushButton("锁定当前涨缩到已选层", opt_card)
        self.btn_pin_scale.setToolTip(
            "导出时默认跟随上方全局涨缩；需单层差异涨缩时可勾选后点此锁定，点击层内芯片 × 可一键解除"
        )
        self.btn_pin_scale.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_pin_scale.clicked.connect(self._pin_scale_to_selected)
        opt_layout.addWidget(self.btn_pin_scale)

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
        self._populate_netlist_combo(self.netlist_ref_combo, steps, ROLE_ORIG)
        self._populate_netlist_combo(self.netlist_cur_combo, steps, ROLE_EDIT)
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
        naming = load_step_naming_config()
        orig_expected = primary_step_name(ROLE_ORIG, naming)
        edit_expected = primary_step_name(ROLE_EDIT, naming)
        hint = ""
        if not ref_step and not cur_step:
            hint = f"未检测到原稿（{orig_expected}）/ 单片（{edit_expected}），请手动选择比对 Step 或关闭检测"
        elif not ref_step:
            hint = f"未检测到原稿（{orig_expected}），请手动选择参考 Step 或关闭检测"
        elif not cur_step:
            hint = f"未检测到单片（{edit_expected}），请手动选择目标 Step 或关闭检测"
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
            default_prefix = f"{self._context.job.upper()}-" if is_step_role(step, ROLE_PNL) else ""
            self.prefix_input.setText(default_prefix)

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self.hide_result_banner()
        prev_job = self._context.job

        def _on_loaded(new_ctx: OutputGerberContext) -> None:
            job_changed = (prev_job or "").strip().lower() != (new_ctx.job or "").strip().lower()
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
        self.scale_preview_label.setVisible(active)
        if active:
            self.scale_preview_label.setText(suffix)
            self.scale_preview_label.setStyleSheet(
                f"background-color: {COLORS.bg_selected}; color: {COLORS.brand_fg};"
                f"border: none; border-radius: {RADII.badge}px;"
                f"padding: 3px 8px; font-size: {FONTS.small_size}px;"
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
            self.btn_ok.setText("执行中…" if busy else "导出 GBR")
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
        self._clear_validation()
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
            self.show_result_banner(banner, out_path)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "导出失败")
            self.show_error("导出失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewOutputGerberService

        OutputGerberWindow(_PreviewOutputGerberService()).show_modal()
