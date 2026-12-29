"""单体图图框设置、选层行和单元编辑器。"""

from __future__ import annotations

from dataclasses import replace
from typing import Dict, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QCursor
from PyQt5.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from xytd_cam.contracts import LayerMeta, MakeDwgFrameConfig
from xytd_cam.modules.makedwg.layout import (
    DEFAULT_FRAME_CONFIG, LAYOUT_GAP_MAX_MM, load_makedwg_frame_config, save_makedwg_frame_config,
)
from xytd_cam.modules.makedwg.rules import Override
from .base_dialog import BaseToolDialog, LayerSelectRow, ToggleOptionRow, make_layer_type_badge
from .makedwg_preview_params import _layout_field_box
from .makedwg_rules_dialog import table_theme
from .tokens import COLORS, MOTION, SPACING
from .window_utils import CollapsibleReveal, ensure_qt_app


class MakeDwgFrameDialog(BaseToolDialog):
    """单体图标准图框字段设置弹窗：修改签核姓名与版本并持久保存。"""

    _FIELDS = (
        ("drawer", "绘图", "默认：冯威"),
        ("reviewer", "审核", "默认：刘红军（联动右上角审批）"),
        ("qae", "QAE", "默认：易娟娟"),
        ("approver", "批准", "默认：郭辰升"),
        ("revision", "版本", "默认：A0（联动更改标记）"),
        ("change_note", "更改说明", "默认：首次打样"),
    )

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        job: str = "",
        config: Optional[MakeDwgFrameConfig] = None,
        title_suffix: str = "单体图",
    ) -> None:
        self._app = ensure_qt_app()
        super().__init__("图框信息设置", parent)
        self._initial = config if config is not None else load_makedwg_frame_config()
        self.saved_config: Optional[MakeDwgFrameConfig] = None
        self._inputs: Dict[str, QLineEdit] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header = QFrame(self)
        header.setProperty("headerCard", True)
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(SPACING.md, 10, SPACING.md, 10)
        h_layout.setSpacing(SPACING.sm)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title = QLabel("图框信息设置", header)
        title.setProperty("role", "pageTitle")
        sub = QLabel("保存后永久沿用 · 产品号与日期自动生成", header)
        sub.setProperty("role", "muted")
        col.addWidget(title)
        col.addWidget(sub)
        h_layout.addLayout(col, 1)
        root.addWidget(header)

        card = QFrame(self)
        card.setProperty("card", True)
        c_layout = QVBoxLayout(card)
        c_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        c_layout.setSpacing(SPACING.md)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(6)
        form.setVerticalSpacing(6)
        for key, label_text, placeholder in self._FIELDS:
            lbl = QLabel(label_text, card)
            lbl.setProperty("role", "secondary")
            edit = QLineEdit(card)
            edit.setPlaceholderText(placeholder)
            self._inputs[key] = edit
            form.addRow(lbl, edit)
        c_layout.addLayout(form)

        product_preview = f"{job.strip().upper()}-{title_suffix}" if job.strip() else f"<当前料号>-{title_suffix}"
        hint = QLabel(f"产品号自动填入「{product_preview}」，日期自动填入生成当天。", card)
        hint.setProperty("role", "secondary")
        hint.setWordWrap(True)
        c_layout.addWidget(hint)
        root.addWidget(card)

        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)
        self.btn_reset = QPushButton("恢复默认", self)
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self._on_reset)
        footer.addWidget(self.btn_reset)
        footer.addStretch(1)

        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton("保存", self)
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_ok.clicked.connect(self._on_save)
        footer.addWidget(self.btn_ok)
        root.addLayout(footer)

        self._load_values(self._initial)
        self.bind_standard_shortcuts(on_confirm=self._on_save, on_cancel=self.reject)
        self.finalize_window(460, min_w=420, auto_height=True)

    def _load_values(self, config: MakeDwgFrameConfig) -> None:
        for key, _label, _placeholder in self._FIELDS:
            self._inputs[key].setText(str(getattr(config, key, "")))

    def _on_reset(self) -> None:
        self._load_values(DEFAULT_FRAME_CONFIG)

    def _on_save(self) -> None:
        draft = replace(
            self._initial,
            drawer=self._inputs["drawer"].text(),
            reviewer=self._inputs["reviewer"].text(),
            qae=self._inputs["qae"].text(),
            approver=self._inputs["approver"].text(),
            revision=self._inputs["revision"].text(),
            change_note=self._inputs["change_note"].text(),
        )
        try:
            self.saved_config = save_makedwg_frame_config(draft, preserve_ratio=True)
        except OSError as exc:
            self.show_error("保存失败", f"无法保存图框配置：{exc}")
            return
        self.accept()


class _LayerRowWidget(LayerSelectRow):
    """单行图层勾选控件（含左侧松绿选中/悬停激活竖条）。"""

    def __init__(
        self,
        layer: LayerMeta,
        checked: bool,
        on_toggle,
        parent: Optional[QWidget] = None,
        *,
        force_mirror: bool = False,
    ) -> None:
        super().__init__(parent, layer.name, checked, on_toggle, "layerRow")
        row = self.layout()

        if layer.context.lower() == "board":
            b = QLabel("板层", self)
            b.setProperty("badge", "board")
            row.addWidget(b)
        type_badge = make_layer_type_badge(layer.layer_type, self, layer_name=layer.name)
        if type_badge is not None:
            row.addWidget(type_badge)
        if force_mirror or layer.side.lower() == "bottom":
            m = QLabel("镜像", self)
            m.setProperty("badge", "mirror")
            row.addWidget(m)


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
