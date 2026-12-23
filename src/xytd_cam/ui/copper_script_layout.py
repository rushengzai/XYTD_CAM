"""Copper script layout."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor, QFont
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget
from xytd_cam.modules.copper_common import MODE_PARTIAL, MODE_WHOLE, TOOL_DEFS
from .base_dialog import (
    LayerSelectCard, LayerSelectRow, make_help_badge, make_layer_type_badge, SegmentedControl, ToggleOptionRow,
)
from .contracts import (
    DEFAULT_CHAMFER_RADIUS, DEFAULT_GAP_SIZE, DEFAULT_GRID_SPACING, DEFAULT_GRID_WIDTH,
    DEFAULT_HOLE_THRESHOLD, DEFAULT_SUFFIX, DEFAULT_TEARDROP_COPPER, DEFAULT_TEARDROP_HOLE, LayerMeta,
)
from .tokens import FONTS, SPACING


_MODE_LABELS = {MODE_WHOLE: "整板", MODE_PARTIAL: "局部（先选图元）"}
_SELECTION_ONLY_TOOLS = frozenset({"copper_to_mesh", "mesh_to_copper"})
_SMOOTH_OPTIONS = (("较小 100", "small"), ("适中 200", "medium"), ("较大 300", "large"))
_SUBTITLES = {
    "separate": "单片处理 · 铜皮分离",
    "mesh": "单片处理 · 铜皮/网格互转",
    "dfm": "单片处理 · DFM 优化",
    "smooth": "单片处理 · 铜皮优化",
}
_EMPTY_TEXT = {
    "interchange": "当前料号没有可用的非钻孔/非外形板层",
    "signal": "当前料号没有可用的信号/混合层",
}
_WINDOW_TEXT = {
    "linear_separate": {
        "list_title": "参与分离的信号层",
        "help_text": (
            "对所选信号/混合层执行 Genesis 线性铜皮分离（valor_dfm_fill_to_outline），\n"
            "按设定后缀输出分离后的铜皮层，不修改未勾选图层。"
        ),
    },
    "surface_separate": {
        "list_title": "参与分离的信号层",
        "help_text": (
            "对所选信号/混合层执行 Surface 铜皮分离并按设定后缀输出铜皮层；\n"
            "开启「铜皮外框线」时同步移出被铜皮包络的外框线与弧。"
        ),
    },
    "copper_to_mesh": {
        "list_title": "参与转换的板层",
        "help_text": (
            "在 Genesis 当前激活工作层点选或框选目标铜皮图元，确认网格线宽与步距后点「确定」执行。\n"
            "仅处理当前激活工作层已选图元；若其他板层存在未取消选区，系统将拦截提示防止误改。"
        ),
    },
    "mesh_to_copper": {
        "list_title": "参与转换的板层",
        "help_text": (
            "在 Genesis 当前激活工作层点选或框选目标网格图元，确认最大填孔阈值后点「确定」执行。\n"
            "仅处理当前激活工作层已选图元；若其他板层存在未取消选区，系统将拦截提示防止误改。"
        ),
    },
    "fill_gap": {
        "list_title": "参与填充的信号层",
        "help_text": (
            "按设定的网络间隙（µm）对所选信号/混合层执行 DFM 网络间隙快速填充，\n"
            "自动清理临时层并保持原矩阵层序。"
        ),
    },
    "teardrop": {
        "list_title": "参与加泪滴的信号层",
        "help_text": (
            "按设定的单边参数（泪滴到铜 / 泪滴到孔，单位 µm）为所选信号/混合层添加焊盘与走线连接泪滴。"
        ),
    },
    "chamfer": {
        "list_title": "参与倒角的信号层",
        "help_text": (
            "按设定的倒角半径（µm，对应原工具「倒角角度」与 smooth_joints 参数 pp_optimal_radius）\n"
            "对所选信号/混合层执行线路转角与瓶颈优化，自动预检并清理临时层。"
        ),
    },
    "smooth_copper": {
        "list_title": "参与圆滑的信号层",
        "help_text": (
            "在隔离临时层按选定档位（较小 100 / 适中 200 / 较大 300 µm）圆滑所选信号/混合层的铜皮（surface），\n"
            "保留走线与焊盘；写回未确认时自动保留原铜皮备份层防止丢铜。"
        ),
    },
}

COPPER_WINDOW_DEFS: Dict[str, Dict[str, Any]] = {
    tool_id: {
        **_WINDOW_TEXT[tool_id],
        "title": spec["title"],
        "kind": spec["kind"],
        "modes": spec["modes"],
        "subtitle": _SUBTITLES[spec["kind"]],
        "empty_text": _EMPTY_TEXT[spec["pool"]],
    }
    for tool_id, spec in TOOL_DEFS.items()
}

_SIDE_BADGES: Dict[str, Tuple[str, str]] = {
    "top": ("顶层", "board"),
    "bottom": ("底层", "mirror"),
    "inner": ("内层", "neutral"),
}


class _CopperLayerRow(LayerSelectRow):
    """铜皮/板层勾选行：层名 + 层类型徽章 + 面别徽章 + 参与状态。"""

    def __init__(
        self,
        name: str,
        meta: Optional[LayerMeta],
        checked: bool,
        on_click,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent, name, checked, on_click, "copperLayerRow")
        row = self.layout()

        layer_type = meta.layer_type if meta is not None else ""
        type_badge = make_layer_type_badge(layer_type, self, layer_name=name)
        if type_badge is not None:
            row.addWidget(type_badge)

        side_key = (meta.side if meta is not None else "").strip().lower()
        side_info = _SIDE_BADGES.get(side_key)
        if side_info is not None:
            side_badge = QLabel(side_info[0], self)
            side_badge.setProperty("badge", side_info[1])
            row.addWidget(side_badge)

        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "monoNeutral")
        row.addWidget(self.state_label)

        self._refresh()

    def _refresh(self) -> None:
        self.state_label.setText("参与" if self._checked else "不参与")
        super()._refresh()


class _CopperScriptLayout:
    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            self._spec["title"],
            self._spec["subtitle"],
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACING.md)
        selection_only = self.tool_id in _SELECTION_ONLY_TOOLS
        if not selection_only:
            body.addWidget(self._build_layer_card(), 3)
        else:
            self.help_badge = None
            self.count_label = None
            self.layer_list = None
            self.empty_label = None
        body.addWidget(self._build_param_card(), 1 if selection_only else 2)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "确定",
                cancel_text="关闭",
                on_ok=self._on_run,
                on_cancel=self._on_cancel,
            )
        )

    def _build_layer_card(self) -> LayerSelectCard:
        card = self._layer_card = LayerSelectCard(
            self,
            self._spec["list_title"],
            (("全选", self._select_all), ("清空", self._clear_selection)),
            enable_search=True,
            empty=self._spec["empty_text"],
            help_text=self._spec["help_text"],
        )
        self.help_badge = card.help_badge
        self.count_label = card.count
        self.layer_list = card.layers
        self.layer_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.empty_label = card.empty
        self._rebuild_layer_list()
        return card

    def _build_param_card(self) -> QFrame:
        card = self._param_card = QFrame(self)
        card.setProperty("card", True)
        card.setMinimumWidth(252)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        heading_row = QHBoxLayout()
        heading = QLabel("参数设置", card)
        heading.setProperty("role", "sectionTitle")
        heading_row.addWidget(heading)
        if self.tool_id in _SELECTION_ONLY_TOOLS:
            self.help_badge = make_help_badge(self._spec["help_text"], card)
            heading_row.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        heading_row.addStretch(1)
        layout.addLayout(heading_row)

        if self.tool_id in _SELECTION_ONLY_TOOLS:
            hint_box = QFrame(card)
            hint_box.setProperty("ruleBox", True)
            hint_layout = QVBoxLayout(hint_box)
            hint_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
            hint_layout.setSpacing(SPACING.sm)

            self.partial_hint_label = QLabel("", hint_box)
            self.partial_hint_label.setProperty("role", "secondary")
            self.partial_hint_label.setWordWrap(True)
            hint_layout.addWidget(self.partial_hint_label)
            btn = QPushButton("连续框选", hint_box)
            btn.setAutoDefault(False)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setObjectName("copperPartialSelect")
            hint_layout.addWidget(btn)
            self.partial_select_button = btn
            self.partial_hint_box = hint_box
            layout.addWidget(hint_box)

            if self.tool_id == "copper_to_mesh":
                self.grid_width_edit = self._add_field(layout, card, "网格线宽(µm)", DEFAULT_GRID_WIDTH)
                self.grid_spacing_edit = self._add_field(layout, card, "网格步距(µm)", DEFAULT_GRID_SPACING)
            else:
                self.hole_threshold_edit = self._add_field(
                    layout, card, "最大填孔阈值(µm)", DEFAULT_HOLE_THRESHOLD
                )

        elif self._spec["kind"] == "separate":
            self.suffix_edit = self._add_field(layout, card, "铜皮层后缀", DEFAULT_SUFFIX)
            if self.tool_id == "surface_separate":
                self.outline_toggle = ToggleOptionRow(
                    "铜皮外框线",
                    "同步移出被铜皮包络的外框线与弧",
                    checked=False,
                    parent=card,
                )
                layout.addWidget(self.outline_toggle)
                self._param_controls.append(self.outline_toggle)

        elif self._spec["kind"] == "mesh":
            mode_label = QLabel("处理范围", card)
            mode_label.setProperty("role", "secondary")
            layout.addWidget(mode_label)

            self.mode_control = SegmentedControl(
                tuple((_MODE_LABELS[mode], mode) for mode in self._spec["modes"]),
                parent=card,
            )
            self.mode_control.changed.connect(self._on_mode_changed)
            layout.addWidget(self.mode_control)
            self._param_controls.append(self.mode_control)

            hint_box = QFrame(card)
            hint_box.setProperty("ruleBox", True)
            hint_layout = QVBoxLayout(hint_box)
            hint_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
            hint_layout.setSpacing(SPACING.sm)

            self.partial_hint_label = QLabel("", hint_box)
            self.partial_hint_label.setProperty("role", "secondary")
            self.partial_hint_label.setWordWrap(True)
            hint_layout.addWidget(self.partial_hint_label)
            self.partial_select_button = None
            if self.tool_id in ("copper_to_mesh", "mesh_to_copper"):
                btn = QPushButton("连续框选", hint_box)
                btn.setAutoDefault(False)
                btn.setCursor(QCursor(Qt.PointingHandCursor))
                btn.setObjectName("copperPartialSelect")
                hint_layout.addWidget(btn)
                self.partial_select_button = btn
            self.partial_hint_box = hint_box
            layout.addWidget(hint_box)

            if self.tool_id == "copper_to_mesh":
                self.grid_width_edit = self._add_field(layout, card, "网格线宽(µm)", DEFAULT_GRID_WIDTH)
                self.grid_spacing_edit = self._add_field(layout, card, "网格步距(µm)", DEFAULT_GRID_SPACING)
            else:
                self.hole_threshold_edit = self._add_field(
                    layout, card, "最大填孔阈值(µm)", DEFAULT_HOLE_THRESHOLD
                )

        elif self.tool_id == "fill_gap":
            self.gap_size_edit = self._add_field(layout, card, "网络间隙(µm)", DEFAULT_GAP_SIZE)

        elif self.tool_id == "teardrop":
            self.tear_copper_edit = self._add_field(layout, card, "泪滴到铜-单边(µm)", DEFAULT_TEARDROP_COPPER)
            self.tear_hole_edit = self._add_field(layout, card, "泪滴到孔-单边(µm)", DEFAULT_TEARDROP_HOLE)

        elif self.tool_id == "chamfer":
            self.chamfer_radius_edit = self._add_field(
                layout,
                card,
                "倒角半径 (µm)",
                DEFAULT_CHAMFER_RADIUS,
                tooltip="对应原工具「倒角角度」与 smooth_joints 检查表参数 pp_optimal_radius（默认 300 µm）",
            )

        elif self.tool_id == "smooth_copper":
            smooth_label = QLabel("模式选择", card)
            smooth_label.setProperty("role", "secondary")
            layout.addWidget(smooth_label)

            self.smooth_mode_control = SegmentedControl(_SMOOTH_OPTIONS, parent=card)
            self.smooth_mode_control.setToolTip("选择铜皮平滑档位：较小=100 µm、适中=200 µm、较大=300 µm")
            layout.addWidget(self.smooth_mode_control)
            self._param_controls.append(self.smooth_mode_control)

        layout.addStretch(1)
        return card

    def _add_field(
        self,
        parent_layout: QVBoxLayout,
        parent: QWidget,
        label_text: str,
        default_value: str,
        *,
        tooltip: str = "",
    ) -> QLineEdit:
        block = QVBoxLayout()
        block.setContentsMargins(0, 0, 0, 0)
        block.setSpacing(SPACING.xs)

        label = QLabel(label_text, parent)
        label.setProperty("role", "secondary")
        if tooltip:
            label.setToolTip(tooltip)
        block.addWidget(label)

        edit = QLineEdit(default_value, parent)
        mono_font = QFont(FONTS.mono)
        edit.setFont(mono_font)
        if tooltip:
            edit.setToolTip(tooltip)
        block.addWidget(edit)

        parent_layout.addLayout(block)
        self._param_controls.append(edit)
        return edit

    # ---------- 图层列表与勾选 ----------
