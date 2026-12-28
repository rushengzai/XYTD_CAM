"""Stretch edge layout."""

from __future__ import annotations

from typing import List, Optional, Tuple
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from .base_dialog import make_help_badge, SegmentedControl, StatusBanner
from .tokens import SPACING

from .stretch_edge_canvas import _StretchEdgeCanvas


_REF_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Profile", "profile"),
    ("参考图层", "layer"),
    ("固定增量", "none"),
)

_OFFSET_PRESETS: Tuple[Tuple[str, float], ...] = (
    ("0", 0.0),
    ("0.1", 0.1),
    ("0.2", 0.2),
    ("0.3", 0.3),
)

_RULE_TOOLTIP = (
    "自动贴边：仅拉动距离参考边 ≤ 贴边范围且无相邻框遮挡的边；\n"
    "手动指定边：直接在左侧画布点击上 / 下 / 左 / 右四边切换目标边；\n"
    "固定增量模式按原闭合框边向外扩或向内缩指定距离。"
)


def _make_mm_spin(
    parent: Optional[QWidget],
    *,
    low: float,
    high: float,
    default: float,
    step: float = 0.05,
) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setDecimals(3)
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setSuffix(" mm")
    spin.setValue(default)
    return spin


class _StretchEdgeLayout:
    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "批量拉边",
            "",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        # 异常/警告统一横幅（位于顶栏正下方，无告警自动隐藏）
        self.status_banner = StatusBanner(self)
        root.addWidget(self.status_banner)

        # 精简上下文状态行（零多余外层卡片）
        root.addLayout(self._build_context_strip())

        # 主体左右双栏
        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_canvas_card(), 11)
        body.addWidget(self._build_params_card(), 10)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "执行拉边",
                cancel_text="关闭",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
            )
        )

    def _build_context_strip(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(SPACING.xs, 0, SPACING.xs, 0)
        row.setSpacing(6)

        work_lbl = QLabel("工作层", self)
        work_lbl.setProperty("role", "secondary")
        self.work_layer_badge = QLabel("", self)
        self.work_layer_badge.setProperty("badge", "brand")
        self.box_count_badge = QLabel("", self)
        self.box_count_badge.setProperty("role", "metaInline")
        separator = QLabel("·", self)
        separator.setProperty("role", "metaInline")
        self.profile_badge = QLabel("", self)
        self.profile_badge.setProperty("role", "metaInline")
        # 上下文刷新仍按 Profile 来源设置 badge，保留状态文字色，去掉胶囊底和内边距。
        self.profile_badge.setStyleSheet("background: transparent; border: none; padding: 0;")

        row.addWidget(work_lbl)
        row.addWidget(self.work_layer_badge)
        row.addWidget(self.box_count_badge)
        row.addWidget(separator)
        row.addWidget(self.profile_badge)
        row.addStretch(1)
        return row

    def _build_canvas_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        head = QHBoxLayout()
        head.setSpacing(6)
        title = QLabel("方位与贴边预览", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.edge_summary_badge = QLabel("", card)
        self.edge_summary_badge.setProperty("badge", "countActive")
        head.addWidget(title)
        head.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        head.addStretch(1)
        head.addWidget(self.edge_summary_badge, 0, Qt.AlignVCenter)
        layout.addLayout(head)

        self.edge_canvas = _StretchEdgeCanvas(
            card,
            on_toggle_edge=self._toggle_edge,
            on_toggle_all=self._toggle_all_edges,
        )
        self.btn_select_all_edges = self.edge_canvas.select_all_btn
        layout.addWidget(self.edge_canvas, 1)
        return card

    def _build_params_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setMinimumWidth(300)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        # 1. 拉伸模式（从属参数「贴边范围」紧跟模式区块内折叠显隐）
        mode_box = QVBoxLayout()
        mode_box.setSpacing(6)
        mode_lbl = QLabel("1. 拉伸模式", card)
        mode_lbl.setProperty("role", "sectionTitle")
        mode_box.addWidget(mode_lbl)

        self.mode_control = SegmentedControl(
            (("自动贴边", "auto_near"), ("手动指定边", "manual_edges")),
            card,
        )
        self.mode_control.changed.connect(lambda val: self._set_mode(str(val)))
        self.btn_mode_auto = self.mode_control._buttons[0]
        self.btn_mode_manual = self.mode_control._buttons[1]
        mode_box.addWidget(self.mode_control)

        self.threshold_row_widget = QFrame(card)
        self.threshold_row_widget.setProperty("ruleBox", True)
        t_row = QHBoxLayout(self.threshold_row_widget)
        t_row.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        t_row.setSpacing(6)
        t_lbl = QLabel("贴边范围", self.threshold_row_widget)
        t_lbl.setProperty("role", "secondary")
        self.threshold_spin = _make_mm_spin(
            self.threshold_row_widget, low=0.05, high=50.0, default=1.0, step=0.1
        )
        self.threshold_spin.setToolTip("仅拉距离参考边 ≤ 此值且无相邻框遮挡的边")
        self.threshold_spin.valueChanged.connect(lambda _v: self._on_param_value_changed())
        t_row.addWidget(t_lbl)
        t_row.addWidget(self.threshold_spin, 1)
        mode_box.addWidget(self.threshold_row_widget)
        layout.addLayout(mode_box)

        # 2. 参考对象（SegmentedControl 保持属性名 ref_type_combo 兼容单测）
        ref_box = QVBoxLayout()
        ref_box.setSpacing(6)
        ref_lbl = QLabel("2. 参考对象", card)
        ref_lbl.setProperty("role", "sectionTitle")
        ref_box.addWidget(ref_lbl)

        self.ref_type_combo = SegmentedControl(_REF_OPTIONS, card)
        self.ref_type_combo.changed.connect(lambda _val: self._on_ref_type_changed())
        ref_box.addWidget(self.ref_type_combo)

        self.ref_layer_row = QFrame(card)
        self.ref_layer_row.setProperty("ruleBox", True)
        rl_row = QHBoxLayout(self.ref_layer_row)
        rl_row.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        rl_row.setSpacing(6)
        rl_lbl = QLabel("参考图层", self.ref_layer_row)
        rl_lbl.setProperty("role", "secondary")
        self.ref_layer_combo = QComboBox(self.ref_layer_row)
        self.ref_layer_combo.setMinimumWidth(120)
        self.ref_layer_combo.currentIndexChanged.connect(self._on_ref_layer_changed)
        rl_row.addWidget(rl_lbl)
        rl_row.addWidget(self.ref_layer_combo, 1)
        ref_box.addWidget(self.ref_layer_row)
        layout.addLayout(ref_box)

        # 3. 方向与距离
        dir_box = QVBoxLayout()
        dir_box.setSpacing(6)
        self.offset_title_lbl = QLabel("3. 目标位置", card)
        self.offset_title_lbl.setProperty("role", "sectionTitle")
        dir_box.addWidget(self.offset_title_lbl)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        self.dir_control = SegmentedControl(
            (("向外", "out"), ("向内", "in")),
            card,
        )
        self.dir_control.changed.connect(lambda val: self._set_direction(str(val)))
        self.btn_dir_out = self.dir_control._buttons[0]
        self.btn_dir_in = self.dir_control._buttons[1]

        self.offset_spin = _make_mm_spin(card, low=0.0, high=100.0, default=0.3, step=0.05)
        self.offset_spin.valueChanged.connect(lambda _v: self._on_param_value_changed())

        dir_row.addWidget(self.dir_control, 1)
        dir_row.addWidget(self.offset_spin, 1)
        dir_box.addLayout(dir_row)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(SPACING.xs)
        preset_lbl = QLabel("常用", card)
        preset_lbl.setProperty("role", "muted")
        preset_row.addWidget(preset_lbl, 0, Qt.AlignVCenter)
        self._offset_preset_btns: List[Tuple[float, QPushButton]] = []
        for label, val in _OFFSET_PRESETS:
            btn = QPushButton(label, card)
            btn.setProperty("variant", "inlineChip")
            btn.setAutoDefault(False)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(lambda _c=False, v=val: self._apply_offset_preset(v))
            preset_row.addWidget(btn)
            self._offset_preset_btns.append((val, btn))
        preset_row.addStretch(1)
        dir_box.addLayout(preset_row)
        layout.addLayout(dir_box)

        layout.addStretch(1)
        return card
