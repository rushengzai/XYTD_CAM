"""Output dxf layout."""

from __future__ import annotations

from typing import Optional
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget
from .base_dialog import (
    LayerSelectCard, LayerSelectRow, make_layer_type_badge, make_scale_spin, repolish, SegmentedControl,
    StatusBanner, ToggleOptionRow,
)
from xytd_cam.contracts import LayerMeta
from .export_widgets import OutputDirCard
from .tokens import SPACING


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
        self._mirror = mirror
        if self.is_checked() != checked:
            self.set_checked(checked)
        else:
            self._refresh()

    def _refresh(self) -> None:
        self._mirror_btn.setText("镜像" if self._mirror else "正向")
        repolish(self._mirror_btn, chipTone="purple" if self._mirror else "neutral")
        super()._refresh()


class _OutputDxfLayout:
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
        self.scale_preview_label.setTextFormat(Qt.PlainText)
        policy = self.scale_preview_label.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.scale_preview_label.setSizePolicy(policy)
        self.scale_preview_label.setWordWrap(False)
        self.scale_preview_label.setToolTip("非 1:1 涨缩时将绕 Profile 中心执行实体缩放，并自动附加万分比后缀")
        self.btn_reset_scale = QPushButton("重置 1.0", opt_card)
        self.btn_reset_scale.setProperty("variant", "pill")
        self.btn_reset_scale.setCursor(QCursor(Qt.PointingHandCursor))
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
