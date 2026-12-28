"""Endhole layout."""

from __future__ import annotations

from typing import Optional
from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QListWidget, QPushButton, QVBoxLayout, QWidget
from .base_dialog import (
    LayerSelectCard, LayerSelectRow, make_scale_spin, repolish, SegmentedControl, StatusBanner,
)
from .tokens import COLORS, RADII, SPACING
from .window_utils import install_smooth_scroll

from .endhole_diagram import _EndholeDiagramCanvas


class _DrillLayerRow(LayerSelectRow):
    """DRILL 钻孔层单选行（制程指示条 + 单选圆点指示器 + 层名 + 目标层徽标）。"""

    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, name, checked, on_click, "endholeDrillRow")
        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "brand" if checked else "monoNeutral")
        self.layout().addWidget(self.state_label)
        self._refresh()

    def _refresh(self) -> None:
        self.state_label.setText("目标层" if self._checked else "")
        self.state_label.setVisible(self._checked)
        repolish(self.state_label, badge="brand" if self._checked else "monoNeutral")
        super()._refresh()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if self._checked or self._hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_selected if self._checked else COLORS.bg_hover))
            painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), float(RADII.badge), float(RADII.badge))
            painter.setBrush(QColor(COLORS.brand_fg if self._checked else COLORS.border_brand))
            bar_h = min(20.0, max(12.0, h - 10.0))
            painter.drawRoundedRect(QRectF(8.0, (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)

        # 单选圆点语义（Radio 环 + 选中实心圆点，区别于多选方形复选框）
        outer_d = 16.0
        cx = 28.0
        cy = h / 2.0
        outer_rect = QRectF(cx - outer_d / 2.0, cy - outer_d / 2.0, outer_d, outer_d)
        ring_color = COLORS.brand_fg if self._checked else (
            COLORS.border_brand if self._hovered else COLORS.border_strong
        )
        painter.setPen(QPen(QColor(ring_color), 1.8 if self._checked else 1.4))
        painter.setBrush(QColor(COLORS.bg_surface))
        painter.drawEllipse(outer_rect)
        if self._checked:
            inner_d = 8.0
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.brand_fg))
            painter.drawEllipse(QRectF(cx - inner_d / 2.0, cy - inner_d / 2.0, inner_d, inner_d))
        painter.end()


class _EndholeLayout:
    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "加尾孔",
            "",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)
        self.feedback_banner = StatusBanner(self)
        root.addWidget(self.feedback_banner)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 5)
        body.addWidget(self._build_right_card(), 4)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "添加尾孔",
                cancel_text="关闭",
                on_ok=self._on_apply,
                on_cancel=self._on_cancel,
            )
        )

    def _build_left_card(self) -> QWidget:
        panel = QWidget(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(SPACING.md)

        card = self._layer_card = LayerSelectCard(panel, "目标钻孔层")
        self.layer_count_badge = card.count
        self.layer_list = card.layers

        self.layer_hint = QLabel("点选一个 DRILL 钻孔层（单选，仅显示钻孔属性层）", card)
        self.layer_hint.setProperty("role", "muted")
        card.insert_hint(self.layer_hint)

        self.layer_list.setMinimumHeight(74)
        self.layer_list.setMaximumHeight(140)
        self._rebuild_layer_list()
        panel_layout.addWidget(card, 0)

        preview_card = self._preview_card = QFrame(panel)
        preview_card.setProperty("card", True)
        preview_layout = QVBoxLayout(preview_card)
        preview_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        preview_layout.setSpacing(SPACING.sm)

        tool_top = QHBoxLayout()
        sub = QLabel("尾孔刀径与坐标列表", preview_card)
        sub.setProperty("role", "sectionTitle")
        self.tool_count_badge = QLabel("未选层", preview_card)
        self.tool_count_badge.setProperty("badge", "count")
        tool_top.addWidget(sub)
        tool_top.addStretch(1)
        tool_top.addWidget(self.tool_count_badge, 0, Qt.AlignVCenter)
        preview_layout.addLayout(tool_top)

        self.preview_list = QListWidget(preview_card)
        self.preview_list.setSelectionMode(QListWidget.NoSelection)
        self.preview_list.setFocusPolicy(Qt.NoFocus)
        self.preview_list.setMinimumHeight(104)
        self.preview_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.preview_list.viewport().installEventFilter(self)
        install_smooth_scroll(self.preview_list, step_px=38)
        preview_layout.addWidget(self.preview_list, 1)

        self.empty_label = QLabel("请在上方选择目标钻孔层", preview_card)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        preview_layout.addWidget(self.empty_label, 1)
        panel_layout.addWidget(preview_card, 1)
        return panel

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("排布参数", card)
        title.setProperty("role", "sectionTitle")
        self.param_lock_badge = QLabel("", card)
        self.param_lock_badge.setProperty("badge", "warn")
        self.param_lock_badge.hide()
        self.btn_reset = QPushButton("恢复默认", card)
        self.btn_reset.setToolTip("重置为起始 (20, -10) mm、净距 1.0 mm、水平向右")
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self._reset_defaults)
        top.addWidget(title)
        top.addWidget(self.param_lock_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_reset)
        layout.addLayout(top)

        self.x_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=20.0)
        self.y_spin = make_scale_spin(card, low=-2000.0, high=2000.0, step=1.0, decimals=3, default=-10.0)
        self.gap_spin = make_scale_spin(card, low=0.1, high=50.0, step=0.5, decimals=3, default=1.0)
        for spin in (self.x_spin, self.y_spin, self.gap_spin):
            spin.valueChanged.connect(lambda _v: self._refresh_preview_list())

        origin = QVBoxLayout()
        placement = QVBoxLayout()
        origin.setSpacing(6)
        placement.setSpacing(6)
        for group, label, spin in (
            (origin, "起始 X (mm)", self.x_spin),
            (origin, "起始 Y (mm)", self.y_spin),
            (placement, "孔边净距 (mm)", self.gap_spin),
        ):
            row = QHBoxLayout()
            row.setSpacing(6)
            l = QLabel(label, card)
            l.setProperty("role", "secondary")
            row.addWidget(l)
            row.addWidget(spin, 1)
            group.addLayout(row)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        dl = QLabel("排布方向", card)
        dl.setProperty("role", "secondary")
        self.dir_combo = SegmentedControl(
            (("水平向右", "horizontal"), ("垂直向上", "vertical")),
            card,
        )
        self.dir_combo.changed.connect(lambda _v: self._refresh_preview_list())
        dir_row.addWidget(dl)
        dir_row.addWidget(self.dir_combo, 1)
        placement.addLayout(dir_row)
        layout.addLayout(origin)
        layout.addLayout(placement)

        summary_box = QFrame(card)
        summary_box.setProperty("ruleBox", True)
        s_layout = QVBoxLayout(summary_box)
        s_layout.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        self.span_label = QLabel("", summary_box)
        self.span_label.setWordWrap(True)
        self.span_label.setProperty("role", "secondary")
        s_layout.addWidget(self.span_label)
        preview = QVBoxLayout()
        preview.setSpacing(6)
        preview.addWidget(summary_box)
        self.diagram_canvas = _EndholeDiagramCanvas(card)
        preview.addWidget(self.diagram_canvas, 1)
        layout.addLayout(preview, 1)
        return card
