"""贴片图 Excel 选区确认，所有操作在只读工作表上进行。"""

from dataclasses import replace
from html import escape

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
    QTableWidget, QTableWidgetItem, QTableWidgetSelectionRange, QVBoxLayout,
)

from xytd_cam.core.makedwg_frame import CLEAR_BOX_BASE
from xytd_cam.core.smt_bom import detect, notes_after, plan_table, select_bom
from xytd_cam.core.smt_excel import address, column

from .base_dialog import BaseToolDialog, StatusBanner, ToggleOptionRow, _ElidedStatusLabel
from .tokens import COLORS, SPACING, module_version


class SmtBomDialog(BaseToolDialog):
    def __init__(self, sheets, filename, parent=None):
        super().__init__("导入 Excel BOM", parent, version=module_version("makedwg_smt"))
        self.sheets = sheets
        self.filename = filename
        self.bom = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*([SPACING.md] * 4))
        layout.setSpacing(SPACING.sm)
        bar = QHBoxLayout()
        bar.setSpacing(SPACING.sm)
        bar.addWidget(QLabel("工作表", self))
        self.combo = QComboBox(self)
        self.combo.addItems([sheet.name for sheet in sheets])
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(10)
        bar.addWidget(self.combo, 1)
        self.range_label = QLabel(self)
        bar.addWidget(self.range_label)
        self.auto = QPushButton("自动识别", self)
        self.auto.setAutoDefault(False)
        self.auto.setCursor(Qt.PointingHandCursor)
        self.auto.clicked.connect(self.recognize)
        bar.addWidget(self.auto)
        layout.addLayout(bar)
        self.banner = StatusBanner(self)
        layout.addWidget(self.banner)
        tip = _ElidedStatusLabel(parent=self)
        tip.setTextFormat(Qt.PlainText)
        tip.setText(f"拖动框选要导入的区域，包含表头  ·  {filename}")
        tip.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tip.setToolTip(filename)
        tip.setProperty("role", "secondary")
        layout.addWidget(tip)
        self.grid = QTableWidget(self)
        self.grid.setSelectionMode(QAbstractItemView.ContiguousSelection)
        self.grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.grid.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.grid.verticalHeader().setMinimumSectionSize(SPACING.lg * 2)
        self.grid.horizontalHeader().setMaximumSectionSize(SPACING.lg * 22)
        self.grid.horizontalHeader().setMinimumSectionSize(SPACING.lg * 4)
        self.grid.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.grid, 1)
        self.notes = ToggleOptionRow("附加表尾工艺备注", checked=True, parent=self,
                                     on_change=lambda _: self._selection())
        layout.addWidget(self.notes)
        layout.addLayout(self._build_footer("确认导入", cancel_text="取消",
                                            on_ok=self._confirm, on_cancel=self.reject))
        self.bind_standard_shortcuts(on_confirm=self._confirm, on_cancel=self.reject)
        self.combo.setCurrentIndex(next((i for i, sheet in enumerate(sheets) if detect(sheet)), 0))
        self.combo.currentIndexChanged.connect(self._load)
        self.grid.itemSelectionChanged.connect(self._selection)
        self._load()
        self.on_theme_changed("")
        self.finalize_window(960, 620, min_w=600, min_h=420)

    def on_theme_changed(self, theme):
        self.banner.refresh()
        self.grid.setStyleSheet(f"""
            QTableView {{ background: {COLORS.bg_surface}; color: {COLORS.text_primary};
                selection-background-color: {COLORS.bg_selected}; selection-color: {COLORS.brand_fg};
                gridline-color: {COLORS.border_strong}; border: none; }}
            QHeaderView::section, QTableCornerButton::section {{
                background: {COLORS.bg_subtle}; color: {COLORS.text_secondary};
                padding: {SPACING.xs}px; border: none; }}
        """)

    def _load(self):
        self.sheet = self.sheets[self.combo.currentIndex()]
        grid = self.grid
        grid.blockSignals(True)
        grid.clearSpans()
        grid.clear()
        nr, nc = self.sheet.size
        grid.setRowCount(nr)
        grid.setColumnCount(nc)
        grid.setHorizontalHeaderLabels([column(i) for i in range(nc)])
        for (r, c), value in self.sheet.cells.items():
            item = QTableWidgetItem(value)
            item.setToolTip("<pre>" + escape(value) + "</pre>")
            grid.setItem(r, c, item)
        for a, b, c, d in self.sheet.merges:
            if c < nr and d < nc and (c > a or d > b):
                grid.setSpan(a, b, c-a+1, d-b+1)
        grid.resizeColumnsToContents()
        grid.resizeRowsToContents()
        grid.blockSignals(False)
        self.notes.set_checked(True)
        self.recognize()

    def recognize(self):
        rect = detect(self.sheet)
        self.grid.clearSelection()
        if rect:
            self.grid.setRangeSelected(QTableWidgetSelectionRange(*rect), True)
            self.grid.scrollTo(self.grid.model().index(*rect[:2]), QAbstractItemView.PositionAtTop)
        self._selection()

    def _selection(self):
        self.bom = None
        self.btn_ok.setEnabled(False)
        self.notes.hide()
        self.range_label.setText("未选择")
        self.status_label.setText("")
        ranges = self.grid.selectedRanges()
        if not ranges:
            self.banner.set_banner("warn", "请用鼠标框选一个连续的矩形区域。")
            return
        # Qt 在含 span 的表内拖选时可能逐格报告同一个矩形。拒绝带缺口的选区。
        top = min(item.topRow() for item in ranges)
        left = min(item.leftColumn() for item in ranges)
        bottom = max(item.bottomRow() for item in ranges)
        right = max(item.rightColumn() for item in ranges)
        if sum(item.rowCount() * item.columnCount() for item in ranges) != (bottom-top+1) * (right-left+1):
            self.banner.set_banner("warn", "选区不完整，请框选连续的行和列。")
            return
        rect = top, left, bottom, right
        self.range_label.setText(address(rect))
        notes = notes_after(self.sheet, rect)
        self.notes.setVisible(bool(notes))
        self.notes.setToolTip("\n".join(text for _, text in notes))
        try:
            result = select_bom(self.sheet, rect, self.notes.is_checked())
            plan_table(result, CLEAR_BOX_BASE)
        except ValueError as exc:
            self.banner.set_banner("warn", str(exc))
            return
        self.bom = replace(result, source=f"{self.filename} · {result.source}")
        hints = []
        if notes:
            rows = "、".join(str(n + 1) for n, _ in notes)
            hints.append(f"第 {rows} 行备注" + ("将附在表下，请核对工艺要求" if self.notes.is_checked() else "未导入"))
        if self.sheet.formulas:
            hints.append("公式使用上次保存的结果")
        if self.sheet.hidden:
            hints.append("含隐藏行列，已展开")
        if any("替代" in value for row in result.rows for value in row):
            hints.append("已保留替代料原行")
        self.banner.set_banner("warn" if hints else "info", "。".join(hints))
        self.status_label.setText(f"导入 {len(result.rows)} 行 × {len(result.rows[0])} 列，含合并区 {len(result.merges)} 个")
        self.btn_ok.setEnabled(True)

    def _confirm(self):
        if self.bom is not None:
            self.accept()
