"""单体图规则编辑。所有操作先作用于草稿，保存时才更换长期配置。"""
from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QFrame, QLineEdit, QPushButton, QScrollArea, QStackedWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from xytd_cam.modules.makedwg.rules import (
    RULE_FILE, SIDES, Material, Rules, Standard, compare_rules, default_rules, merge_rules,
    names_of, read_rules, rules_path, save_rules, suggest_materials, validate_rules, write_rules,
)
from ..widgets.base_dialog import (
    BaseToolDialog, LayerSelectRow, SegmentedControl, StatusBanner, ToggleOptionRow,
)
from ..theme.tokens import COLORS, RADII, SPACING, module_version


def _button(layout, title, action):
    button = QPushButton(title)
    button.setAutoDefault(False)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(action)
    layout.addWidget(button)
    return button


def table_theme(view):
    view.setStyleSheet(f"""
        QTableWidget, QTreeView {{ background: {COLORS.bg_surface}; color: {COLORS.text_primary};
            gridline-color: {COLORS.border}; border: none; }}
        QTableWidget {{ outline: none; border-radius: {RADII.control}px;
            selection-background-color: {COLORS.bg_surface};
            selection-color: {COLORS.text_primary}; }}
        QTableWidget::item {{ border: 1px solid transparent; padding: 0; }}
        QTableWidget::item:focus {{ border-color: {COLORS.brand_primary}; }}
        QTableWidget QLineEdit {{ border: 1px solid {COLORS.brand_primary};
            border-radius: {RADII.control}px; padding: 0; }}
        QHeaderView::section, QTableCornerButton::section {{
            background: {COLORS.bg_subtle}; color: {COLORS.text_secondary};
            padding: {SPACING.xs}px; border: none; }}
        QTableWidget QHeaderView {{ background: {COLORS.bg_surface}; }}
        QTableWidget QHeaderView::section:horizontal {{ font-weight: 600; }}
        QTableWidget QHeaderView::section:vertical:checked {{
            background: {COLORS.bg_selected}; color: {COLORS.brand_fg}; }}
        QTreeView {{ selection-background-color: {COLORS.bg_selected}; selection-color: {COLORS.brand_fg}; }}
        QTreeView::item {{ min-height: {SPACING.lg * 2}px; }}
        QTreeView[unitEditor="true"]::item:hover {{ background: {COLORS.bg_surface}; }}
    """)  # qss-exempt: 规则表格与树视图局部网格样式


def _describe(row):
    if isinstance(row, Standard):
        side = ("正面", "反面", "无方向")[SIDES.index(row.side)]
        desc = f"{row.title} · {row.names} · {side}"
    else:
        desc = f"{row.title} ({row.base}) · 正 {row.top or '—'} / 反 {row.bottom or '—'}"
    return desc if row.enabled else desc + "（禁用）"


class _ChooseRows(BaseToolDialog):
    """当前料号多选和逐条导入差异共用列表。"""

    def __init__(self, parent, title, items, *, importing=False):
        super().__init__(title, parent, version=module_version("makedwg"))
        root = QVBoxLayout(self)
        root.setSpacing(SPACING.md)
        self.rows = {}
        self.sides = {}
        if importing:
            self.mode = SegmentedControl((("合并导入", "merge"), ("全部替换", "replace")), self)
            root.addWidget(self.mode)
        self.tip = QLabel(self)
        self.tip.setWordWrap(True)
        self.tip.setProperty("role", "secondary")
        root.addWidget(self.tip)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QFrame()
        body.setProperty("card", True)
        layout = QVBoxLayout(body)
        layout.setSpacing(SPACING.xs)
        for key, text, checked in items:
            row = LayerSelectRow(body, text, checked, lambda _, k=key: self._toggle(k), "layerRow")
            row.setToolTip(text)
            self.rows[key] = row
            layout.addWidget(row)
        layout.addStretch()
        scroll.setWidget(body)
        body.setAutoFillBackground(False)
        root.addWidget(scroll, 1)
        if importing:
            self.titles = ToggleOptionRow("采用文件中的辅料合并名称", checked=False, parent=self,
                                          on_change=lambda _: None)
            root.addWidget(self.titles)
            self.mode.changed.connect(lambda *_: self._mode_changed())
        root.addLayout(self._build_footer("应用到草稿", cancel_text="取消", on_ok=self._apply, on_cancel=self.reject))
        self.bind_standard_shortcuts(self._apply, self.reject)
        self.finalize_window(760, 540, min_w=540, min_h=380)

    def select_sides(self):
        for layer, row in self.rows.items():
            suggestion = suggest_materials([layer.name])[0]
            side = "top" if suggestion.top else "bottom" if suggestion.bottom else layer.side
            combo = QComboBox(row)
            combo.addItems(("正面", "反面", "待指定"))
            combo.setCurrentIndex(SIDES.index(side) if side in SIDES else 2)
            row.layout().addWidget(combo)
            self.sides[layer] = combo

    def _apply(self):
        for layer in self.selected():
            if layer in self.sides and self.sides[layer].currentIndex() == 2:
                self.status_label.setText(f"请指定 {layer.name} 的面别")
                self.sides[layer].setFocus()
                return
        self.accept()

    def _mode_changed(self):
        merge = self.mode.currentData() == "merge"
        self.titles.set_enabled(merge)
        for row in self.rows.values():
            row.setEnabled(merge)
        self.status_label.setText("勾选要导入的规则" if merge else "全部替换，包括顺序和合并名称，忽略勾选")

    def _toggle(self, key):
        row = self.rows[key]
        row.set_checked(not row.is_checked())

    def selected(self):
        return [key for key, row in self.rows.items() if row.is_checked()]


class _RuleTable(QTableWidget):
    def __init__(self, parent, material):
        headers = ("启用", "辅料种类", "基础名称", "正面层名", "反面层名") if material else (
            "启用", "图层名称 / 别名", "CAD 显示名称", "面别")
        super().__init__(0, len(headers), parent)
        self.material = material
        self.setHorizontalHeaderLabels(headers)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                             | QAbstractItemView.AnyKeyPressed)
        self.setCornerButtonEnabled(False)
        self.verticalHeader().setSectionsMovable(True)
        self.verticalHeader().setDefaultAlignment(Qt.AlignCenter)
        self.verticalHeader().setDefaultSectionSize(SPACING.lg * 2 + SPACING.xs)
        self.verticalHeader().setToolTip("拖动行号调整顺序")
        header = self.horizontalHeader()
        header.setSectionsClickable(False)
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setMinimumSectionSize(SPACING.lg * 3)
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        if not material:
            # 别名列占用剩余空间，长自定义 CAD 名称不能挤掉别名。
            header.setMaximumSectionSize(SPACING.lg * 12)
            header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
            header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.itemChanged.connect(self._changed)
        self.verticalHeader().sectionMoved.connect(self._renumber)

    def _renumber(self):
        header = self.verticalHeader()
        self.setVerticalHeaderLabels([str(header.visualIndex(i) + 1) for i in range(self.rowCount())])

    def _changed(self, item):
        self.blockSignals(True)
        try:
            item.setToolTip(item.text())
            if self.material and item.column() == 2:
                for col, suffix in ((3, "-t"), (4, "-b")):
                    target = self.item(item.row(), col)
                    if not target.data(Qt.UserRole):
                        base = item.text().strip()
                        target.setText(base + suffix if base else "")
                        target.setToolTip(target.text())
            elif self.material and item.column() in (3, 4):
                item.setData(Qt.UserRole, True)
        finally:
            self.blockSignals(False)

    def append_rule(self, rule):
        self.blockSignals(True)
        row = self.rowCount()
        self.insertRow(row)
        enabled = QTableWidgetItem()
        enabled.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
        enabled.setCheckState(Qt.Checked if rule.enabled else Qt.Unchecked)
        self.setItem(row, 0, enabled)
        if self.material:
            values = rule.title, rule.base, rule.top, rule.bottom
        else:
            values = rule.names, rule.title
            combo = QComboBox(self)
            combo.addItems(("正面", "反面", "无方向"))
            combo.setCurrentIndex(SIDES.index(rule.side))
            combo.activated.connect(self._select_side_row)
            self.setCellWidget(row, 3, combo)
        for col, value in enumerate(values, 1):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            if self.material and col > 2:
                item.setData(Qt.UserRole, bool(rule.base) and value != rule.base + ("-t" if col == 3 else "-b"))
            self.setItem(row, col, item)
        self.blockSignals(False)
        return row

    def _select_side_row(self):
        self.selectRow(self.indexAt(self.sender().pos()).row())

    def rules(self):
        for index in range(self.rowCount()):
            row = self.verticalHeader().logicalIndex(index)
            enabled = self.item(row, 0).checkState() == Qt.Checked
            texts = [self.item(row, col).text().strip() for col in range(1, 5 if self.material else 3)]
            if self.material:
                yield Material(*texts, enabled)
            else:
                yield Standard(*texts, SIDES[self.cellWidget(row, 3).currentIndex()], enabled)

    def move_current(self, delta):
        row = self.currentRow()
        if row < 0:
            return
        header = self.verticalHeader()
        index = header.visualIndex(row)
        if 0 <= index + delta < self.rowCount():
            header.moveSection(index, index + delta)
            self.scrollToItem(self.item(row, 1))


class LayerRulesDialog(BaseToolDialog):
    def __init__(self, parent, rules, layers):
        super().__init__("图层规则设置", parent, version=module_version("makedwg"))
        self.layers = layers
        self.rules = rules
        root = QVBoxLayout(self)
        root.setSpacing(SPACING.md)
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        top_bar.setSpacing(6)
        self.tabs = SegmentedControl((("标准图层", 0), ("辅料设置", 1)), self)
        self.tabs.setMinimumWidth(200)
        top_bar.addWidget(self.tabs)
        top_bar.addStretch(1)
        for title, callback in (
            ("导入规则", self._import),
            ("导出规则", self._export),
            ("恢复默认", lambda: self._load(default_rules())),
            ("上次备份", self._restore),
        ):
            button = QPushButton(title, self)
            button.setProperty("variant", "ghost")
            button.setAutoDefault(False)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(callback)
            top_bar.addWidget(button)
        root.addLayout(top_bar)
        self.banner = StatusBanner(self)
        root.addWidget(self.banner)
        self.hint = QLabel(self)
        self.hint.setProperty("role", "secondary")
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)
        self.tables = QStackedWidget(self)
        self.standard = _RuleTable(self, False)
        self.materials = _RuleTable(self, True)
        self.tables.addWidget(self.standard)
        self.tables.addWidget(self.materials)
        root.addWidget(self.tables, 1)
        self.title_box = QWidget(self)
        titles = QHBoxLayout(self.title_box)
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(6)
        self.top_title = QLineEdit(self)
        self.bottom_title = QLineEdit(self)
        for label, field in (("正面合并名称", self.top_title), ("反面合并名称", self.bottom_title)):
            if field is self.bottom_title:
                titles.addSpacing(SPACING.md - titles.spacing())
            caption = QLabel(label)
            caption.setProperty("role", "secondary")
            titles.addWidget(caption)
            titles.addWidget(field)
        root.addWidget(self.title_box)
        self.tabs.changed.connect(self._tab)
        self._tab()
        actions = QHBoxLayout()
        actions.setSpacing(6)
        _button(actions, "添加", self._add)
        _button(actions, "从当前料号添加", self._from_job)
        actions.addStretch()
        _button(actions, "上移", lambda: self.tables.currentWidget().move_current(-1))
        _button(actions, "下移", lambda: self.tables.currentWidget().move_current(1))
        _button(actions, "删除", self._remove)
        root.addLayout(actions)
        footer = self._build_footer("保存", cancel_text="取消", on_ok=self._save, on_cancel=self.reject)
        root.addLayout(footer)
        self.bind_standard_shortcuts(self._save, self.reject)
        self._load(rules)
        self.on_theme_changed("")
        self.finalize_window(930, 640, min_w=700, min_h=450)

    def _tab(self, *_):
        self.tables.setCurrentIndex(self.tabs.currentData())
        material = self.tables.currentWidget().material
        self.title_box.setVisible(material)
        detail = "辅料按正面、反面排在最后。" if material else "多个层名用逗号分隔。"
        self.hint.setText("双击单元格或按 F2 编辑，拖动行号排序。" + detail)

    def on_theme_changed(self, theme):
        self.banner.refresh()
        for table in (self.standard, self.materials):
            table_theme(table)

    def _load(self, rules):
        for table, entries in ((self.standard, rules.standard), (self.materials, rules.materials)):
            table.setRowCount(0)
            for entry in entries:
                table.append_rule(entry)
            table._renumber()
        self.top_title.setText(rules.top_title)
        self.bottom_title.setText(rules.bottom_title)
        self.banner.set_banner("info", "")
        self.status_label.setText("保存后生效")

    def _draft(self):
        self.btn_ok.setFocus()
        return validate_rules(Rules(tuple(self.standard.rules()), tuple(self.materials.rules()),
                                    self.top_title.text().strip(), self.bottom_title.text().strip()))

    def _add(self):
        table = self.tables.currentWidget()
        rule = Material("", "", "", "") if table.material else Standard("", "", "none")
        row = table.append_rule(rule)
        table.setCurrentCell(row, 1)
        table.editItem(table.item(row, 1))

    def _remove(self):
        table = self.tables.currentWidget()
        if table.currentRow() >= 0:
            table.removeRow(table.currentRow())
            table._renumber()

    def _from_job(self):
        try:
            current = self._draft()
        except ValueError as exc:
            self.banner.set_banner("warn", str(exc))
            return
        used = {n for row in current.standard + current.materials for n in names_of(row)}
        table = self.tables.currentWidget()
        items = []
        for layer in self.layers:
            if layer.name.casefold() in used:
                continue
            text = layer.name
            if table.material:
                suggestion = suggest_materials([layer.name])[0]
                text += f"    基础名称 {suggestion.base}"
            items.append((layer, text, False))
        if not items:
            self.banner.set_banner("info", "当前料号的图层均已配置。")
            return
        dialog = _ChooseRows(self, "从当前料号添加", items)
        dialog.tip.setText("只列出未配置的图层。选择后请核对层名、面别和显示名称。")
        if table.material:
            dialog.select_sides()
        if dialog.show_modal():
            selected = dialog.selected()
            if table.material:
                sides = {l.name: SIDES[dialog.sides[l].currentIndex()] for l in selected}
                for item in suggest_materials([layer.name for layer in selected], sides):
                    table.append_rule(item)
            else:
                for layer in selected:
                    side = layer.side if layer.side in SIDES else "none"
                    table.append_rule(Standard(layer.name, layer.name, side))
            table.scrollToBottom()
        dialog.deleteLater()

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入规则", "", "JSON (*.json)")
        if not path:
            return
        try:
            current, incoming = self._draft(), read_rules(path)
            diffs = list(compare_rules(current, incoming))
            items = []
            for status, rule, hits in diffs:
                text = f"{status}    {_describe(rule)}"
                if hits and status != "相同":
                    text += "    将替换 " + "、".join(map(_describe, hits))
                items.append((rule, text, status == "新增"))
            dialog = _ChooseRows(self, "规则导入预览", items, importing=True)
            counts = "  ·  ".join(f"{k} {sum(s == k for s, _, _ in diffs)}" for k in ("新增", "修改", "相同", "冲突"))
            dialog.tip.setText(counts + "\n合并时勾选的冲突项会替换整条旧规则。全部替换将采用文件顺序并移除文件外规则。")
            dialog.titles.setToolTip(f"{incoming.top_title} / {incoming.bottom_title}")
            if dialog.show_modal():
                if dialog.mode.currentData() == "merge":
                    incoming = merge_rules(current, incoming, dialog.selected(), use_titles=dialog.titles.is_checked())
                self._load(incoming)
            dialog.deleteLater()
        except (ValueError, OSError) as exc:
            self.banner.set_banner("warn", str(exc))

    def _export(self):
        try:
            rules = self._draft()
            path, _ = QFileDialog.getSaveFileName(self, "导出规则", RULE_FILE, "JSON (*.json)")
            if path:
                if Path(path).resolve() in (rules_path().resolve(), rules_path().with_suffix(".bak.json").resolve()):
                    raise ValueError("请选择独立文件，避免覆盖当前配置或备份。")
                write_rules(path, rules)
                self.status_label.setText("规则已导出")
        except (ValueError, OSError) as exc:
            self.banner.set_banner("warn", str(exc))

    def _restore(self):
        try:
            self._load(read_rules(rules_path().with_suffix(".bak.json")))
        except (ValueError, OSError) as exc:
            self.banner.set_banner("warn", "无法读取上次备份 " + str(exc))

    def _save(self):
        try:
            self.rules = self._draft()
            save_rules(self.rules)
        except (ValueError, OSError) as exc:
            self.banner.set_banner("warn", str(exc))
            return
        self.accept()
