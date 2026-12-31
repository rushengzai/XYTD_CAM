"""GBR 窗口布局、图层行与网络检测控件。"""

from __future__ import annotations

from typing import Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from xytd_cam.core.step_naming import (
    ROLE_EDIT, ROLE_ORIG, ROLE_PNL, STEP_ROLES, load_step_naming_config, primary_step_name,
    resolve_step_by_role,
)

from ..widgets.base_dialog import (
    LayerSelectCard, LayerSelectRow, StatusBanner, ToggleOptionRow, make_layer_type_badge,
    make_scale_spin, repolish,
)
from xytd_cam.contracts import GerberLayerOption, LayerMeta
from ..widgets.export_widgets import OutputDirCard
from ..theme.tokens import SPACING
from ..theme.window_effects import CollapsibleReveal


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
        row.setSpacing(SPACING.sm)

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
        self._mirror_btn.clicked.connect(self._handle_toggle_mirror)
        row.addWidget(self._mirror_btn)

        self._polarity_btn = QPushButton(self)
        self._polarity_btn.setProperty("variant", "inlineChip")
        self._polarity_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self._polarity_btn.setToolTip("点击切换正片 / 负片")
        self._polarity_btn.clicked.connect(self._handle_toggle_polarity)
        row.addWidget(self._polarity_btn)

        self._last_scale_state: Optional[Tuple[bool, float, float]] = None
        self._last_mirror_state: Optional[bool] = None
        self._last_polarity_state: Optional[bool] = None
        self._refresh()

    def _handle_unpin_scale(self) -> None:
        if self._on_unpin_scale is not None:
            self._on_unpin_scale(self.layer.name)

    def _handle_toggle_mirror(self) -> None:
        self._on_toggle_mirror(self.layer.name)

    def _handle_toggle_polarity(self) -> None:
        self._on_toggle_polarity(self.layer.name)

    def set_state(self, checked: bool, option: GerberLayerOption, has_custom_scale: bool) -> None:
        self._option = option
        self._has_custom_scale = has_custom_scale
        if self.is_checked() != checked:
            self.set_checked(checked)
        else:
            self._refresh()

    def _refresh(self) -> None:
        scale_state = (
            (True, self._option.x_scale, self._option.y_scale)
            if self._has_custom_scale
            else (False, 1.0, 1.0)
        )
        if scale_state != self._last_scale_state:
            self._last_scale_state = scale_state
            if self._has_custom_scale:
                x_ppm = round((self._option.x_scale - 1.0) * 10000.0, 1)
                y_ppm = round((self._option.y_scale - 1.0) * 10000.0, 1)
                self._scale_badge.setText(f"X{x_ppm:+g}/Y{y_ppm:+g} ×")
                self._scale_badge.setToolTip(
                    f"已锁定单层涨缩：X={self._option.x_scale:.4f} / Y={self._option.y_scale:.4f}\n"
                    "点击解除锁定并恢复跟随右侧全局涨缩"
                )
                repolish(self._scale_badge, chipTone="brand")
                self._scale_badge.setVisible(True)
            else:
                repolish(self._scale_badge, chipTone="neutral")
                self._scale_badge.setVisible(False)

        mirror_state = bool(self._option.mirror)
        if mirror_state != self._last_mirror_state:
            self._last_mirror_state = mirror_state
            self._mirror_btn.setText("镜像" if mirror_state else "正向")
            repolish(self._mirror_btn, chipTone="purple" if mirror_state else "neutral")

        is_neg = self._option.polarity == "negative"
        if is_neg != self._last_polarity_state:
            self._last_polarity_state = is_neg
            self._polarity_btn.setText("负片" if is_neg else "正片")
            repolish(self._polarity_btn, chipTone="warn" if is_neg else "neutral")
        super()._refresh()


class _GerberLayout:
    def _on_prefix_edited(self, _text: str) -> None:
        self._prefix_touched = True

    def _on_prefix_changed(self, _text: str) -> None:
        self.hide_result_banner()
    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "导出 GBR",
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
        opt_layout.setSpacing(14)

        naming_group = QVBoxLayout()
        naming_group.setSpacing(6)
        opt_layout.addLayout(naming_group)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        title = QLabel("命名与涨缩设置", opt_card)
        title.setProperty("role", "sectionTitle")
        # 先用空格初始化单行文本度量，避免 Qt 首次按空控件计算不同的高度。
        self.scale_preview_label = QLabel(" ", opt_card)
        self.scale_preview_label.setProperty("badge", "brand")
        self.scale_preview_label.setTextFormat(Qt.PlainText)
        # 原大时仍按徽章的字体和内边距计算标题行高度。
        policy = self.scale_preview_label.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.scale_preview_label.setSizePolicy(policy)
        self.scale_preview_label.setWordWrap(False)
        self.scale_preview_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.scale_preview_label.setToolTip("非 1:1 涨缩时将自动附加万分比后缀；单层固定涨缩按各自涨缩生成后缀")
        title_row.addWidget(title)
        title_row.addStretch(1)
        title_row.addWidget(self.scale_preview_label, 0, Qt.AlignVCenter)
        naming_group.addLayout(title_row)

        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        p_lbl = QLabel("前缀", opt_card)
        p_lbl.setProperty("role", "secondary")
        self.prefix_input = QLineEdit(self._context.default_prefix, opt_card)
        self.prefix_input.setPlaceholderText(f"拼板（{primary_step_name(ROLE_PNL)}）默认 料号-")
        self.prefix_input.setToolTip(f"文件前缀：拼板（如 {primary_step_name(ROLE_PNL)}）默认 料号-，其余默认空")
        self.prefix_input.textEdited.connect(self._on_prefix_edited)
        self.prefix_input.textChanged.connect(self._on_prefix_changed)

        suf_lbl = QLabel("后缀", opt_card)
        suf_lbl.setProperty("role", "secondary")
        self.suffix_input = QLineEdit(".gbr", opt_card)
        self.suffix_input.setToolTip("输出文件后缀，默认 .gbr")
        self.suffix_input.textChanged.connect(self._on_param_changed)

        name_row.addWidget(p_lbl)
        name_row.addWidget(self.prefix_input, 7)
        name_row.addWidget(suf_lbl)
        name_row.addWidget(self.suffix_input, 4)
        naming_group.addLayout(name_row)

        self._add_scale_group(opt_card, opt_layout)

        layout.addWidget(opt_card)
        layout.addWidget(self._build_netlist_card(panel))
        layout.addStretch(1)
        return panel

    def _add_scale_group(self, opt_card: QFrame, opt_layout: QVBoxLayout) -> None:
        scale_group = QVBoxLayout()
        scale_group.setSpacing(6)
        opt_layout.addLayout(scale_group)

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
        scale_group.addLayout(scale_row)
        self._refresh_scale_preview()

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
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
        scale_group.addLayout(preset_row)

        self.btn_pin_scale = QPushButton("锁定当前涨缩到已选层", opt_card)
        self.btn_pin_scale.setToolTip(
            "导出时默认跟随上方全局涨缩；需单层差异涨缩时可勾选后点此锁定，点击层内芯片 × 可一键解除"
        )
        self.btn_pin_scale.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_pin_scale.clicked.connect(self._pin_scale_to_selected)
        scale_group.addWidget(self.btn_pin_scale)

    def _build_netlist_card(self, parent: QWidget) -> QFrame:
        card = QFrame(parent)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.md)
        layout.setSpacing(6)

        self.netlist_toggle = ToggleOptionRow(
            "导出前网络检测",
            checked=True,
            tooltip="开启后每次导出 GBR 前先重算并同步参考与目标 Step 的参考网络表（ref）再比对，检出短路或开路时阻断导出并在 Genesis 高亮定位",
            on_change=self._on_netlist_toggle_changed,
            parent=card,
        )
        layout.addWidget(self.netlist_toggle)

        self._netlist_detail = QWidget(card)
        detail_layout = QVBoxLayout(self._netlist_detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(6)

        step_row = QHBoxLayout()
        step_row.setSpacing(6)
        ref_lbl = QLabel("参考", self._netlist_detail)
        ref_lbl.setProperty("role", "secondary")
        self.netlist_ref_combo = QComboBox(self._netlist_detail)
        self.netlist_ref_combo.setMinimumWidth(84)

        sep_lbl = QLabel("↔", self._netlist_detail)
        sep_lbl.setProperty("role", "secondary")

        cur_lbl = QLabel("目标", self._netlist_detail)
        cur_lbl.setProperty("role", "secondary")
        self.netlist_cur_combo = QComboBox(self._netlist_detail)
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
        detail_layout.addLayout(step_row)

        self.netlist_hint_label = QLabel("", self._netlist_detail)
        self.netlist_hint_label.setProperty("role", "secondary")
        self.netlist_hint_label.setWordWrap(True)
        self.netlist_hint_label.setVisible(False)
        detail_layout.addWidget(self.netlist_hint_label)

        self._netlist_reveal = CollapsibleReveal(self._netlist_detail, card)
        layout.addWidget(self._netlist_reveal)
        self._refresh_netlist_controls(animate=False)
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
        self._refresh_netlist_controls(animate=True)

    def _on_netlist_param_changed(self, _text: str) -> None:
        self.hide_result_banner()
        self._refresh_netlist_controls(animate=False)

    def _refresh_netlist_controls(self, *, animate: bool = False) -> None:
        enabled = self.netlist_toggle.is_checked()
        interactive = enabled and not self._busy
        self.netlist_ref_combo.setEnabled(interactive)
        self.netlist_cur_combo.setEnabled(interactive)
        if not enabled:
            self.netlist_hint_label.setVisible(False)
            self._netlist_reveal.set_revealed(False, animate=animate)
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
        repolish(self.netlist_hint_label, textTone="warn" if hint else None)
        self._netlist_reveal.set_revealed(True, animate=animate)
        self._netlist_reveal.sync_height()
