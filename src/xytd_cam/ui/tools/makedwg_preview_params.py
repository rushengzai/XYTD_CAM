"""Makedwg preview params."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)
from xytd_cam.modules.makedwg.layout import (
    DEFAULT_FILL_RATIO, FILL_RATIO_MAX, FILL_RATIO_MIN, LAYOUT_COLS_MAX, LAYOUT_GAP_MAX_MM,
    load_makedwg_frame_config,
)
from ..widgets.base_dialog import SegmentedControl, ToggleOptionRow, _ElidedStatusLabel
from xytd_cam.contracts import MakeDwgLayoutPreview, MakeDwgRequest
from ..theme.tokens import SPACING


@dataclass(frozen=True)
class _LayoutOptions:
    col_gap_mm: float = 0.0
    row_gap_mm: float = 0.0
    max_cols: int = 0
    rotation_deg: int = -1
    clip_outside: bool = False
    mirror_mode: str = "mirror"
    show_labels: bool = True
    label_height_mm: float = 0.0
    label_gap_mm: float = 0.0
    outline_source: str = "profile"
    bom_placement: str = "auto"


def _layout_field_box(parent: QWidget, label_text: str, field: QWidget, tooltip: str) -> QWidget:
    box = QWidget(parent)
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACING.xs)
    label = QLabel(label_text, box)
    label.setProperty("role", "secondary")
    label.setToolTip(tooltip)
    field.setToolTip(tooltip)
    layout.addWidget(label)
    layout.addWidget(field)
    return box


_ROTATION_CHOICES = (
    ("自动", -1),
    ("0°", 0),
    ("90°", 90),
    ("180°", 180),
    ("270°", 270),
)


def _layout_summary_title(preview: MakeDwgLayoutPreview, job: str, step: str, *, variant: str = "dwg") -> str:
    unit = "组" if variant == "smt" else ("个图形" if preview.units else "层")
    return (
        f"共 {len(preview.cells)} {unit} · {preview.columns} 列 × {preview.rows} 行"
        f" · 旋转 {preview.rotation_deg}° · {job.upper()} / {step}"
    )


_BOM_POSITIONS = {"auto": "自动", "top": "上方", "right": "右侧"}


def _layout_summary_details(preview, request=None):
    text = f"预计排版 {preview.width:g} × {preview.height:g} mm"
    if preview.frame_applied:
        text += f"  ·  图框 {preview.frame_outer_width:.1f} × {preview.frame_outer_height:.1f} mm"
    if request and request.frame_variant == "smt" and preview.resolved_bom_placement:
        text += f"  ·  BOM {_BOM_POSITIONS[preview.resolved_bom_placement]}"
        if request.bom and not request.bom.reserve_pct and request.bom_placement == "auto":
            text += "（自动）"
    return text + "\n" + preview.message


class _MakedwgPreviewParams:
    def _add_bom_position(self, card, tools, request):
        label = QLabel("BOM 位置", card)
        label.setProperty("role", "secondary")
        tools.addWidget(label)
        choices = tuple((label, key) for key, label in _BOM_POSITIONS.items())
        self.bom_placement = SegmentedControl(choices, card)
        self.bom_placement.setCurrentData(request.bom_placement, animate=False)
        self.bom_placement.changed.connect(self._on_param_changed)
        tools.addWidget(self.bom_placement)
        tools.addSpacing(SPACING.md - tools.spacing())

    def _build_params_card(self, request: MakeDwgRequest) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        outer.setSpacing(SPACING.md)

        self.mirror = SegmentedControl((("左右翻转", "mirror"), ("上下翻转", "y_mirror")), card)
        self.mirror.setToolTip("底层先镜像再旋转。左右翻转使用 mirror（默认），上下翻转使用 y_mirror。")
        self.mirror.setCurrentIndex(int(request.mirror_mode == "y_mirror"), animate=False)
        self.mirror.changed.connect(self._on_param_changed)
        mirror_label = QLabel("底层镜像", card)
        mirror_label.setProperty("role", "secondary")
        self.clip_toggle = None
        if self._variant == "smt":
            head = QHBoxLayout()
            head.setSpacing(6)
            self.clip_toggle = ToggleOptionRow(
                "裁剪外形以外图元", checked=request.clip_outside, parent=card,
                tooltip="仅裁剪临时副本。如需保留板外补强或定位标记，请关闭。",
                on_change=self._on_param_changed,
            )
            head.addWidget(self.clip_toggle, 1)
            head.addWidget(mirror_label)
            head.addWidget(self.mirror)
            outer.addLayout(head)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING.md)

        self.col_gap_spin = QDoubleSpinBox(card)
        self.col_gap_spin.setDecimals(1)
        self.col_gap_spin.setRange(0.0, LAYOUT_GAP_MAX_MM)
        self.col_gap_spin.setSingleStep(1.0)
        self.col_gap_spin.setSuffix(" mm")
        self.col_gap_spin.setSpecialValueText("自动")
        self.col_gap_spin.setValue(max(0.0, float(request.col_gap_mm)))

        self.row_gap_spin = QDoubleSpinBox(card)
        self.row_gap_spin.setDecimals(1)
        self.row_gap_spin.setRange(0.0, LAYOUT_GAP_MAX_MM)
        self.row_gap_spin.setSingleStep(1.0)
        self.row_gap_spin.setSuffix(" mm")
        self.row_gap_spin.setSpecialValueText("自动")
        self.row_gap_spin.setValue(max(0.0, float(request.row_gap_mm)))

        self.max_cols_spin = QSpinBox(card)
        self.max_cols_spin.setRange(0, LAYOUT_COLS_MAX)
        self.max_cols_spin.setSpecialValueText("自动")
        self.max_cols_spin.setValue(max(0, int(request.max_cols)))

        self.rotation_combo = QComboBox(card)
        for label, angle in _ROTATION_CHOICES:
            self.rotation_combo.addItem(label, angle)
        rotation_index = self.rotation_combo.findData(int(request.rotation_deg))
        self.rotation_combo.setCurrentIndex(rotation_index if rotation_index >= 0 else 0)

        row.addWidget(_layout_field_box(
            card, "列间距", self.col_gap_spin, "相邻两列之间的水平间距（mm）；自动 = 按板宽与列数自适应",
        ), 1)
        row.addWidget(_layout_field_box(
            card, "行间距", self.row_gap_spin, "相邻两行之间的垂直间距（mm）；自动 = 按板高与行数自适应",
        ), 1)
        row.addWidget(_layout_field_box(
            card, "列数", self.max_cols_spin, "每行最多排列的列数；自动 = 从 1 到总层数中择优",
        ), 1)
        row.addWidget(_layout_field_box(
            card, "旋转角度", self.rotation_combo, "单体图整体旋转角度；自动 = 外形高大于宽时旋转 90°，否则不旋转",
        ), 1)
        self.fill_ratio_spin = QDoubleSpinBox(card)
        self.fill_ratio_spin.setDecimals(2)
        self.fill_ratio_spin.setRange(FILL_RATIO_MIN, FILL_RATIO_MAX)
        self.fill_ratio_spin.setSingleStep(0.01)
        base_config = request.frame_config or load_makedwg_frame_config(self._variant)
        self.fill_ratio_spin.setValue(float(base_config.max_fill_ratio))
        ratio_tip = f"标准图框填充率，默认 {DEFAULT_FILL_RATIO:.2f}。数值越大留白越少，可调范围 0.30~1.00"
        if not self._frame_ratio_enabled:
            ratio_tip += "；未勾选「添加标准图框」或图框已关闭，暂不生效"
        self.fill_ratio_spin.setEnabled(self._frame_ratio_enabled)
        row.addWidget(_layout_field_box(card, "图框填充率", self.fill_ratio_spin, ratio_tip), 1)
        outer.addLayout(row)
        outer.addLayout(self._build_layout_tools(card, request, mirror_label))
        return card

    def _build_layout_tools(self, card, request, mirror_label):
        tools = QHBoxLayout()
        tools.setSpacing(6)
        legend = _ElidedStatusLabel("加深底色表示底层，虚线表示外形参考 · 滚轮缩放画布、双击复位", card)
        legend.setProperty("role", "muted")
        legend.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tools.addWidget(legend, 1)
        self.bom_placement = None
        if self._variant == "smt" and request.bom is not None and not request.bom.reserve_pct:
            self._add_bom_position(card, tools, request)
        if self._variant == "dwg":
            tools.addWidget(mirror_label)
            tools.addWidget(self.mirror)
            tools.addSpacing(SPACING.md - tools.spacing())
        self.reset_btn = QPushButton("恢复自动排版", card)
        self.reset_btn.setToolTip("重置行列间距、列数、旋转角度和 BOM 位置" if self.bom_placement
                                  else "仅重置行列间距、列数和旋转角度")
        self.reset_btn.clicked.connect(self._reset_layout)
        self.reset_btn.setProperty("variant", "ghost")
        self.reset_btn.setAutoDefault(False)
        self.reset_btn.setCursor(QCursor(Qt.PointingHandCursor))
        tools.addWidget(self.reset_btn)
        return tools

    def _reset_layout(self):
        for spin in (self.col_gap_spin, self.row_gap_spin, self.max_cols_spin):
            spin.setValue(0)
        self.rotation_combo.setCurrentIndex(0)
        if self.bom_placement:
            self.bom_placement.setCurrentData("auto")

    def layout_options(self):
        clip = self.clip_toggle is not None and self.clip_toggle.is_checked()
        return _LayoutOptions(self.col_gap_spin.value(), self.row_gap_spin.value(), self.max_cols_spin.value(),
                              self.rotation_combo.currentData(), clip, self.mirror.currentData(),
                              self.editor.toggle.is_checked() if self.editor else True,
                              self.editor.height_spin.value() if self.editor else 0.0,
                              self.editor.gap_spin.value() if self.editor else 0.0,
                              getattr(self._base_request, "outline_source", "profile"),
                              self.bom_placement.currentData() if self.bom_placement else self._base_request.bom_placement)

    def _build_request(self):
        request = replace(self._base_request, **asdict(self.layout_options()))
        if self.editor:
            request = replace(request, overrides=tuple(self.editor.edits.values()))
        if self._frame_ratio_enabled:
            config = request.frame_config or load_makedwg_frame_config(self._variant)
            request = replace(request, frame_config=replace(config, max_fill_ratio=self.fill_ratio_spin.value()))
        return request
