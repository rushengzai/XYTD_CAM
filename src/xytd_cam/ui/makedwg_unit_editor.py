"""Makedwg unit editor."""

from __future__ import annotations

from dataclasses import replace
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QComboBox, QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QSizePolicy, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)
from xytd_cam.modules.makedwg.layout import LAYOUT_GAP_MAX_MM
from xytd_cam.modules.makedwg.rules import Override
from .base_dialog import ToggleOptionRow
from .makedwg_rules_dialog import table_theme
from .tokens import COLORS, MOTION, SPACING
from .window_utils import CollapsibleReveal

from .makedwg_preview_params import _layout_field_box


class _UnitEditor(QWidget):
    """按原始层名保存临时覆盖。辅料标题属于面，成员移组不丢标题。"""

    def __init__(self, parent, preview, request):
        super().__init__(parent)
        self.edits = {edit.key: edit for edit in request.overrides}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.xs)
        self.summary = QLabel(self)
        self.summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.summary)
        self.tree = QTreeWidget(self)
        self.tree.setSelectionMode(QTreeWidget.NoSelection)
        self.tree.setFocusPolicy(Qt.NoFocus)
        self.tree.setProperty("unitEditor", True)
        self.tree.setHeaderLabels(("源图层", "图形名称", "面别 / 归属"))
        self.tree.setIndentation(SPACING.md)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(QHeaderView.Stretch)
        self.tree.header().setMinimumSectionSize(SPACING.lg * 6)
        self.tree.setHorizontalScrollMode(QTreeWidget.ScrollPerPixel)
        self.tree.setMinimumWidth(SPACING.lg * 20)
        layout.addWidget(self.tree, 1)
        self.toggle = ToggleOptionRow("生成名称", checked=request.show_labels, parent=self,
                                      on_change=self._toggle)
        layout.addWidget(self.toggle)
        self.label_params_box = QWidget(self)
        row = QHBoxLayout(self.label_params_box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING.sm)
        self.height_spin = self._spin(request.label_height_mm, "字高", row, self.label_params_box)
        self.gap_spin = self._spin(request.label_gap_mm, "间距", row, self.label_params_box)
        self._label_params_reveal = CollapsibleReveal(
            self.label_params_box,
            self,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
        )
        self._label_params_reveal.setStyleSheet("")
        self._label_params_reveal.setAutoFillBackground(False)
        layout.addWidget(self._label_params_reveal)
        self._toggle(request.show_labels, notify=False)
        self.load(preview)
        table_theme(self.tree)

    def _spin(self, value, label, row, parent):
        spin = QDoubleSpinBox(parent)
        spin.setDecimals(2)
        spin.setRange(0, LAYOUT_GAP_MAX_MM)
        spin.setSpecialValueText("自动")
        spin.setSuffix(" mm")
        spin.setValue(value)
        row.addWidget(_layout_field_box(parent, label, spin, "0 表示自动，单位 mm"), 1)
        return spin

    def _toggle(self, enabled, notify=True):
        enabled = bool(enabled)
        self.height_spin.setEnabled(enabled)
        self.gap_spin.setEnabled(enabled)
        self._label_params_reveal.set_revealed(enabled, animate=notify)
        if notify:
            self.parentWidget()._on_param_changed()

    def _update(self, key, **values):
        original = self.edits.get(key, Override(key))
        item = replace(original, **values)
        if item != original:
            self.edits[key] = item
            self.parentWidget()._on_param_changed()

    def _side(self, item, name, unit):
        combo = QComboBox(self.tree)
        for title, value in (("正面", "top"), ("反面", "bottom"), ("无方向", "none"),
                             ("正面辅料", "material_top"), ("反面辅料", "material_bottom")):
            combo.addItem(title, value)
        combo.setCurrentIndex(combo.findData(("material_" if unit.material else "") + unit.side))
        self.tree.setItemWidget(item, 2, combo)

        combo.setProperty("sourceLayer", name)
        combo.currentIndexChanged.connect(self._side_changed)

    def _side_changed(self):
        combo = self.sender()
        value = combo.currentData()
        self._update(combo.property("sourceLayer"), kind="material" if value.startswith("material_") else "single",
                     side=value.split("_")[-1])

    def load(self, preview):
        unknown = [n for unit in preview.units for n in unit.unknown]
        count = sum(len(unit.members) for unit in preview.units)
        merged = sum(len(unit.members) for unit in preview.units if unit.material)
        summary = f"已选 {count} 层 · 辅料 {merged} 层"
        if unknown:
            summary += f" · 未配置 {len(unknown)} 层"
        self.summary.setText(summary)
        self.summary.setToolTip("未配置规则：" + "、".join(unknown) if unknown else summary)
        expanded = {self.tree.topLevelItem(i).data(0, Qt.UserRole)
                    for i in range(self.tree.topLevelItemCount()) if self.tree.topLevelItem(i).isExpanded()}
        scroll = self.tree.verticalScrollBar()
        position = scroll.value()
        self.tree.clear()
        for unit in preview.units:
            side = "正面" if unit.side == "top" else "反面"
            source = f"{side}辅料 ({len(unit.members)})" if unit.material else unit.members[0]
            item = QTreeWidgetItem(self.tree, [source])
            item.setData(0, Qt.UserRole, unit.key)
            item.setToolTip(0, "、".join(unit.members))
            if unit.unknown:
                item.setForeground(0, QColor(COLORS.status_warn_fg))
                item.setToolTip(0, "未配置规则：" + "、".join(unit.unknown))
            title = QLineEdit(unit.title, self.tree)
            title.setToolTip(unit.title)
            title.setProperty("unitKey", unit.key)
            title.editingFinished.connect(self._title)
            self.tree.setItemWidget(item, 1, title)
            if unit.material:
                item.setText(2, side)
                for name in unit.members:
                    child = QTreeWidgetItem(item, [name, "独立 / 换面"])
                    child.setToolTip(0, name)
                    self._side(child, name, unit)
                item.setExpanded(unit.key in expanded)
            else:
                self._side(item, unit.members[0], unit)
        self.tree.doItemsLayout()
        scroll.setValue(position)

    def _title(self):
        field = self.sender()
        value = field.text().strip()
        key = field.property("unitKey")
        if not value:
            field.setText(field.toolTip())
        elif value != field.toolTip() or (key in self.edits and self.edits[key].title):
            self._update(key, title=value)
