"""Copper script layout."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor, QFont
from PyQt5.QtWidgets import (
    QAbstractSpinBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from xytd_cam.modules.copper.common import (
    CHAMFER_RADIUS_MAX, FILL_GAP_SIZE_MAX, GRID_SPACING_MAX, GRID_WIDTH_MAX, HOLE_THRESHOLD_MAX,
    TEARDROP_HOLE_SPACING_MAX, TEARDROP_SPACING_MAX, TOOL_DEFS,
)
from .base_dialog import (
    LayerSelectCard, LayerSelectRow, SegmentedControl, ToggleOptionRow,
    make_help_badge, make_layer_type_badge,
)
from xytd_cam.contracts import (
    DEFAULT_CHAMFER_RADIUS, DEFAULT_GAP_SIZE, DEFAULT_GRID_SPACING, DEFAULT_GRID_WIDTH,
    DEFAULT_HOLE_THRESHOLD, DEFAULT_SUFFIX, DEFAULT_TEARDROP_COPPER, DEFAULT_TEARDROP_HOLE,
    LayerMeta,
)
from .tokens import FONTS, SPACING

_DECIMAL_RE = re.compile(r"^\d+(?:\.\d+)?$")
_SELECTION_ONLY_TOOLS = frozenset({"copper_to_mesh", "mesh_to_copper"})
_SMOOTH_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("100 µm", "small"),
    ("200 µm", "medium"),
    ("300 µm", "large"),
)
_SMOOTH_DESCS: Dict[str, str] = {
    "small": "较小档位（100 µm）：轻度圆滑锐角，尽量保留细微铜皮轮廓。",
    "medium": "适中档位（200 µm）：通用均衡圆滑，兼顾轮廓精度与平整度。",
    "large": "较大档位（300 µm）：强力平滑大块铜皮毛刺与锯齿边缘。",
}
_SUFFIX_PRESETS: Tuple[str, ...] = ("_cu", "_tp", "_surf")
_NUMBER_SPECS: Dict[str, Tuple[float, float, float, Tuple[float, ...]]] = {
    "grid_width": (1.0, GRID_WIDTH_MAX, 10.0, (100.0, 150.0, 200.0, 250.0)),
    "grid_spacing": (1.0, GRID_SPACING_MAX, 50.0, (300.0, 400.0, 500.0, 600.0)),
    "hole_threshold": (1.0, HOLE_THRESHOLD_MAX, 50.0, (300.0, 500.0, 800.0, 1000.0)),
    "gap_size": (1.0, FILL_GAP_SIZE_MAX, 10.0, (50.0, 100.0, 150.0, 200.0)),
    "tear_copper": (1.0, TEARDROP_SPACING_MAX, 10.0, (75.0, 100.0, 125.0, 150.0)),
    "tear_hole": (1.0, TEARDROP_HOLE_SPACING_MAX, 10.0, (75.0, 100.0, 125.0, 150.0)),
    "chamfer_radius": (1.0, CHAMFER_RADIUS_MAX, 50.0, (150.0, 200.0, 300.0, 500.0)),
}
_SUBTITLES = {
    "separate": "单片处理 · 铜皮分离",
    "mesh": "单片处理 · 铜皮/网格互转",
    "dfm": "单片处理 · DFM 优化",
    "smooth": "单片处理 · 铜皮优化",
}
_EMPTY_TEXT = {
    "interchange": "当前料号没有可用的图层",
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
        "list_title": "参与转换的图层",
        "help_text": (
            "在 Genesis 当前激活工作层点选或框选目标铜皮图元，确认网格线宽与步距后点「确定」执行。\n"
            "仅处理当前激活工作层已选图元，不限图层属性与板层/杂项类型，自动忽略其他图层选区。"
        ),
    },
    "mesh_to_copper": {
        "list_title": "参与转换的图层",
        "help_text": (
            "在 Genesis 当前激活工作层点选或框选目标网格图元，确认最大填孔阈值后点「确定」执行。\n"
            "仅处理当前激活工作层已选图元，不限图层属性与板层/杂项类型，自动忽略其他图层选区。"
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
        "help_text": "按设定的单边参数（泪滴到铜 / 泪滴到孔，单位 µm）为所选信号/混合层添加焊盘与走线连接泪滴。",
    },
    "chamfer": {
        "list_title": "参与倒角的信号层",
        "help_text": (
            "按设定的倒角半径（µm，对应原工具「倒角角度」与 smooth_joints 参数 pp_optimal_radius）\n"
            "对所选信号/混合层执行线路转角与瓶颈优化，自动预检并清理临时层。"
        ),
    },
    "smooth_copper": {
        "list_title": "参与平滑的信号层",
        "help_text": (
            "在隔离临时层按选定档位（较小 100 / 适中 200 / 较大 300 µm）平滑所选信号/混合层的铜皮（surface），\n"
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


def _fmt_num(val: float, decimals: int = 2) -> str:
    return f"{val:.{decimals}f}".rstrip("0").rstrip(".") or "0"


class _CopperNumberSpin(QDoubleSpinBox):
    """精密 µm 数值微调框：带范围约束、去尾零展示，并禁止空值静默回退。"""

    def __init__(
        self, parent: Optional[QWidget], *, label: str, low: float, high: float,
        default: float, step: float = 10.0, decimals: int = 2, suffix: str = " µm",
        tooltip: str = "",
    ) -> None:
        super().__init__(parent)
        self.field_label = label
        self.setDecimals(decimals)
        self.setRange(low, high)
        self.setSingleStep(step)
        self.setSuffix(suffix)
        self.setCorrectionMode(QAbstractSpinBox.CorrectToPreviousValue)
        self.setFont(QFont(FONTS.mono))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setValue(max(low, min(high, float(default))))
        range_tip = f"有效范围：{_fmt_num(low, decimals)}–{_fmt_num(high, decimals)} µm（不能为空）"
        self.setToolTip(f"{tooltip}\n{range_tip}" if tooltip else range_tip)

    def textFromValue(self, val: float) -> str:
        return _fmt_num(val, self.decimals())

    def raw_number_text(self) -> str:
        raw = self.lineEdit().text().strip()
        unit = self.suffix().strip()
        return raw[:-len(unit)].strip() if (unit and raw.endswith(unit)) else raw

    def _range_text(self) -> str:
        return f"{_fmt_num(self.minimum(), self.decimals())}–{_fmt_num(self.maximum(), self.decimals())} µm"

    def validate_value(self) -> Tuple[Optional[str], str]:
        raw = self.raw_number_text()
        if not raw:
            return None, f"请输入{self.field_label}（{self._range_text()}），不能为空。"
        if not _DECIMAL_RE.match(raw):
            return None, f"{self.field_label}必须是有效正数（{self._range_text()}）：{raw}"
        num = float(raw)
        if not math.isfinite(num) or num < self.minimum() or num > self.maximum():
            return None, f"{self.field_label}须在 {self._range_text()} 之间（当前：{raw}）。"
        return _fmt_num(round(num, self.decimals()), self.decimals()), ""

    def setText(self, text: str) -> None:
        cleaned = (text or "").strip()
        unit = self.suffix().strip()
        if unit and cleaned.endswith(unit):
            cleaned = cleaned[:-len(unit)].strip()
        if _DECIMAL_RE.match(cleaned):
            num = float(cleaned)
            if math.isfinite(num) and self.minimum() <= num <= self.maximum():
                self.setValue(num)
                return
        self.lineEdit().setText(text)

    def focusOutEvent(self, event) -> None:
        raw = self.raw_number_text()
        super().focusOutEvent(event)
        if not raw:
            edit = self.lineEdit()
            edit.blockSignals(True)
            edit.setText("")
            edit.blockSignals(False)


class _CopperLayerRow(LayerSelectRow):
    """铜皮/板层勾选行：层名 + 层类型徽章 + 面别徽章 + 参与状态。"""

    def __init__(
        self, name: str, meta: Optional[LayerMeta], checked: bool, on_click,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent, name, checked, on_click, "copperLayerRow")
        row = self.layout()
        type_badge = make_layer_type_badge(meta.layer_type if meta is not None else "", self, layer_name=name)
        if type_badge is not None:
            row.addWidget(type_badge)
        side_info = _SIDE_BADGES.get((meta.side if meta is not None else "").strip().lower())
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
            self._spec["title"], self._spec["subtitle"], self._context.job,
            step=self._context.step, steps=self._context.steps,
            on_step_changed=self._on_step_changed, on_refresh=self._on_refresh,
            stacked_context=self._selection_only,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(SPACING.md)
        selection_only = self.tool_id in _SELECTION_ONLY_TOOLS
        if not selection_only:
            body.addWidget(self._build_layer_card(), 3)
        else:
            self.help_badge = self.count_label = self.layer_list = self.empty_label = None
        body.addWidget(self._build_param_card(), 1 if selection_only else 2)
        root.addLayout(body, 1)

        result_banner = self._build_result_banner()
        self.btn_open_result.setVisible(False)
        root.addWidget(result_banner)
        root.addLayout(self._build_footer("确定", cancel_text="关闭", on_ok=self._on_run, on_cancel=self._on_cancel))

    def _build_layer_card(self) -> LayerSelectCard:
        card = self._layer_card = LayerSelectCard(
            self, self._spec["list_title"],
            (("全选", self._select_all), ("清空", self._clear_selection)),
            enable_search=True, empty=self._spec["empty_text"], help_text=self._spec["help_text"],
        )
        self.help_badge, self.count_label, self.layer_list, self.empty_label = (
            card.help_badge, card.count, card.layers, card.empty,
        )
        self.layer_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._rebuild_layer_list()
        return card

    def _build_param_card(self) -> QFrame:
        card = self._param_card = QFrame(self)
        card.setProperty("card", True)
        card.setMinimumWidth(268)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        heading_row = QHBoxLayout()
        heading_row.setSpacing(SPACING.xs)
        heading = QLabel("参数设置", card)
        heading.setProperty("role", "sectionTitle")
        heading_row.addWidget(heading)
        if self.tool_id in _SELECTION_ONLY_TOOLS:
            self.help_badge = make_help_badge(self._spec["help_text"], card)
            heading_row.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        heading_row.addStretch(1)
        layout.addLayout(heading_row)

        if self.tool_id in _SELECTION_ONLY_TOOLS:
            hint_box = self.partial_hint_box = QFrame(card)
            hint_box.setProperty("ruleBox", True)
            hint_layout = QVBoxLayout(hint_box)
            hint_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
            hint_layout.setSpacing(SPACING.xs)
            self.partial_hint_label = QLabel("", hint_box)
            self.partial_hint_label.setProperty("role", "secondary")
            self.partial_hint_label.setWordWrap(True)
            hint_layout.addWidget(self.partial_hint_label)
            btn = self.partial_select_button = QPushButton("连续框选", hint_box)
            btn.setAutoDefault(False)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setObjectName("copperPartialSelect")
            hint_layout.addWidget(btn)
            layout.addWidget(hint_box)
            if self.tool_id == "copper_to_mesh":
                self.grid_width_edit = self._add_number_field(layout, card, "网格线宽", "grid_width", DEFAULT_GRID_WIDTH)
                self.grid_spacing_edit = self._add_number_field(layout, card, "网格步距", "grid_spacing", DEFAULT_GRID_SPACING)
            else:
                self.hole_threshold_edit = self._add_number_field(layout, card, "最大填孔阈值", "hole_threshold", DEFAULT_HOLE_THRESHOLD)

        elif self._spec["kind"] == "separate":
            self.suffix_edit = self._add_suffix_field(layout, card, "铜皮层后缀", DEFAULT_SUFFIX)
            if self.tool_id == "surface_separate":
                self.outline_toggle = ToggleOptionRow(
                    "铜皮外框线", "同步移出被铜皮包络的外框线与弧", checked=False,
                    on_change=lambda _c: self._on_param_edited(), parent=card,
                )
                layout.addWidget(self.outline_toggle)
                self._param_controls.append(self.outline_toggle)
            layout.addWidget(self._build_separate_preview_box(card))

        elif self.tool_id == "fill_gap":
            self.gap_size_edit = self._add_number_field(layout, card, "网络间隙", "gap_size", DEFAULT_GAP_SIZE)

        elif self.tool_id == "teardrop":
            self.tear_copper_edit = self._add_number_field(layout, card, "泪滴到铜-单边", "tear_copper", DEFAULT_TEARDROP_COPPER)
            self.tear_hole_edit = self._add_number_field(layout, card, "泪滴到孔-单边", "tear_hole", DEFAULT_TEARDROP_HOLE)

        elif self.tool_id == "chamfer":
            self.chamfer_radius_edit = self._add_number_field(
                layout, card, "倒角半径", "chamfer_radius", DEFAULT_CHAMFER_RADIUS,
                tooltip="对应原工具「倒角角度」与 smooth_joints 检查表参数 pp_optimal_radius（默认 300 µm）",
            )

        elif self.tool_id == "smooth_copper":
            smooth_group = QVBoxLayout()
            smooth_group.setSpacing(SPACING.xs)
            smooth_label = QLabel("平滑档位 (µm)", card)
            smooth_label.setProperty("role", "secondary")
            smooth_group.addWidget(smooth_label)
            self.smooth_mode_control = SegmentedControl(_SMOOTH_OPTIONS, parent=card)
            self.smooth_mode_control.setToolTip("选择铜皮平滑档位：较小=100 µm、适中=200 µm、较大=300 µm")
            self.smooth_mode_control.changed.connect(lambda _v: self._on_smooth_mode_changed())
            smooth_group.addWidget(self.smooth_mode_control)
            self._param_controls.append(self.smooth_mode_control)
            desc_box = QFrame(card)
            desc_box.setProperty("ruleBox", True)
            desc_layout = QVBoxLayout(desc_box)
            desc_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
            self.smooth_desc_label = QLabel(_SMOOTH_DESCS["small"], desc_box)
            self.smooth_desc_label.setProperty("role", "secondary")
            self.smooth_desc_label.setWordWrap(True)
            desc_layout.addWidget(self.smooth_desc_label)
            smooth_group.addWidget(desc_box)
            layout.addLayout(smooth_group)

        layout.addStretch(1)
        return card

    def _build_separate_preview_box(self, parent: QWidget) -> QFrame:
        box = self.separate_preview_box = QFrame(parent)
        box.setProperty("ruleBox", True)
        box.setObjectName("copperSeparatePreviewBox")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        layout.setSpacing(SPACING.xs)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(SPACING.xs)
        title = QLabel("目标层映射预览", box)
        title.setProperty("role", "secondary")
        top.addWidget(title)
        top.addStretch(1)
        badge = self.separate_preview_badge = QLabel("待选层", box)
        badge.setProperty("badge", "monoNeutral")
        top.addWidget(badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)
        preview = self.separate_preview_label = QLabel("", box)
        preview.setProperty("role", "secondary")
        preview.setFont(QFont(FONTS.mono))
        preview.setWordWrap(True)
        preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(preview)
        return box

    def _build_preset_row(
        self, parent: QWidget, presets: Sequence[Tuple[str, Any]], on_pick,
    ) -> Tuple[QHBoxLayout, List[Tuple[Any, QPushButton]]]:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING.xs)
        tag = QLabel("常用", parent)
        tag.setProperty("role", "muted")
        row.addWidget(tag, 0, Qt.AlignVCenter)
        buttons: List[Tuple[Any, QPushButton]] = []
        for text, value in presets:
            btn = QPushButton(text, parent)
            btn.setProperty("variant", "inlineChip")
            btn.setAutoDefault(False)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(lambda _checked=False, v=value: on_pick(v))
            row.addWidget(btn)
            self._param_controls.append(btn)
            buttons.append((value, btn))
        row.addStretch(1)
        return row, buttons

    def _add_suffix_field(self, parent_layout: QVBoxLayout, parent: QWidget, label_text: str, default_value: str) -> QLineEdit:
        block = QVBoxLayout()
        block.setContentsMargins(0, 0, 0, 0)
        block.setSpacing(SPACING.xs)
        label = QLabel(label_text, parent)
        label.setProperty("role", "secondary")
        block.addWidget(label)
        edit = QLineEdit(default_value, parent)
        edit.setFont(QFont(FONTS.mono))
        edit.setPlaceholderText("如 _cu、_tp（不能为空，≤10 字符）")
        edit.setMaxLength(10)
        edit.textChanged.connect(lambda _t: self._on_param_edited())
        block.addWidget(edit)
        preset_row, buttons = self._build_preset_row(
            parent, tuple((val, val) for val in _SUFFIX_PRESETS),
            lambda val, target=edit: self._apply_suffix_preset(target, str(val)),
        )
        block.addLayout(preset_row)
        self._preset_groups.append((edit, buttons))
        parent_layout.addLayout(block)
        self._param_controls.append(edit)
        return edit

    def _add_number_field(
        self, parent_layout: QVBoxLayout, parent: QWidget, label_text: str, spec_key: str,
        default_value: str, *, tooltip: str = "",
    ) -> _CopperNumberSpin:
        low, high, step, presets = _NUMBER_SPECS[spec_key]
        block = QVBoxLayout()
        block.setContentsMargins(0, 0, 0, 0)
        block.setSpacing(SPACING.xs)
        label = QLabel(f"{label_text} (µm)", parent)
        label.setProperty("role", "secondary")
        if tooltip:
            label.setToolTip(tooltip)
        block.addWidget(label)
        spin = _CopperNumberSpin(
            parent, label=label_text, low=low, high=high, default=float(default_value),
            step=step, tooltip=tooltip,
        )
        spin.valueChanged.connect(lambda _v: self._on_param_edited())
        spin.lineEdit().textChanged.connect(lambda _t: self._on_param_edited())
        block.addWidget(spin)
        preset_row, buttons = self._build_preset_row(
            parent, tuple((_fmt_num(val), val) for val in presets),
            lambda val, target=spin: self._apply_number_preset(target, float(val)),
        )
        block.addLayout(preset_row)
        self._preset_groups.append((spin, buttons))
        parent_layout.addLayout(block)
        self._param_controls.append(spin)
        self._number_fields.append(spin)
        return spin
