"""工作台搜索与已开窗口快捷清单。"""

from __future__ import annotations

from PyQt5.QtCore import QEvent, QPoint, QSize, Qt
from PyQt5.QtWidgets import QFrame, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from ..theme.tokens import SPACING
from .dock_menu import _PREVIOUS_GROUP_NAMES


class _DockOverlays:
    def _show_search(self) -> None:
        self._show_overlay(open_only=False)

    def _show_open_tools(self) -> None:
        self._show_overlay(open_only=True)

    def _show_overlay(self, *, open_only: bool) -> None:
        if self._overlay is None:
            self._overlay = _ToolOverlay(self)
        self._overlay.present(open_only)


class _ToolOverlay(QFrame):
    def __init__(self, dock):
        super().__init__(dock, Qt.Popup | Qt.FramelessWindowHint)
        self.dock = dock
        self.open_only = False
        self.setProperty("card", True)
        column = QVBoxLayout(self)
        column.setContentsMargins(*([SPACING.sm] * 4))
        column.setSpacing(SPACING.xs)
        self.title = QLabel("已开窗口", self)
        self.title.setProperty("emphasis", True)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("搜索工具名、分组或关键词")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._filter)
        self.results = QListWidget(self)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.results.itemClicked.connect(self._activate)
        self.results.setCursor(Qt.PointingHandCursor)
        self.empty = QLabel(self)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setProperty("role", "muted")
        for widget in (self.title, self.search_edit, self.results, self.empty):
            column.addWidget(widget)
        self.results.installEventFilter(self)
        self.search_edit.installEventFilter(self)

    def present(self, open_only):
        self.open_only = open_only
        self.title.setVisible(open_only)
        self.search_edit.setVisible(not open_only)
        self.search_edit.clear()
        self._filter("")
        height = 64 + 34 * min(8, max(1, self.results.count()))
        self.setFixedSize(self.dock.width() - SPACING.lg, min(height, self.dock.height() - 60))
        bottom = self.dock.status_card.mapTo(self.dock, QPoint()).y() - SPACING.xs
        self.move(self.dock.mapToGlobal(QPoint(SPACING.sm, bottom - self.height())))
        self.show()
        (self.results if open_only else self.search_edit).setFocus()

    def _filter(self, text):
        self.results.clear()
        needle = text.strip().casefold()
        for tool in self.dock._tools:
            if self.open_only and tool.tool_id not in self.dock._open_windows:
                continue
            fields = (tool.name, tool.group, _PREVIOUS_GROUP_NAMES.get(tool.group, ""),
                      tool.tool_id, *tool.keywords)
            if not tool.enabled or not any(needle in field.casefold() for field in fields):
                continue
            item = QListWidgetItem(f"{tool.name}    ·    {tool.group}")
            item.setToolTip(f"{tool.name}  {tool.badge}\n{tool.description}")
            item.setData(Qt.UserRole, tool.tool_id)
            item.setSizeHint(QSize(0, 34))
            self.results.addItem(item)
            if self.open_only:
                self._add_close_button(item, tool)
        count = self.results.count()
        self.results.setVisible(bool(count))
        self.empty.setVisible(not count)
        self.empty.setText("暂无已开窗口" if self.open_only else "未匹配到相关功能")
        if count:
            self.results.setCurrentRow(0)

    def _add_close_button(self, item, tool):
        from PyQt5.QtWidgets import QHBoxLayout, QWidget

        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, SPACING.xs, 0)
        layout.addStretch()
        button = self.dock._make_icon_btn("close", f"关闭「{tool.name}」", danger=True)
        button.clicked.connect(lambda: self._close_tool(tool.tool_id))
        layout.addWidget(button)
        self.results.setItemWidget(item, row)

    def _close_tool(self, tool_id):
        self.hide()
        window = self.dock._open_windows.get(tool_id)
        if window is None:
            return
        dialog = getattr(window, "dialog", window)
        try:
            if not dialog.close():
                return
        except RuntimeError:
            pass
        if self.dock._open_windows.get(tool_id) is window:
            self.dock._open_windows.pop(tool_id)
            self.dock._sync_tool_button_state(tool_id)

    def _activate(self, item):
        if item is None:
            return
        tool_id = item.data(Qt.UserRole)
        self.hide()
        if not self.open_only or tool_id in self.dock._open_windows:
            self.dock._on_click_tool(self.dock._tools_by_id[tool_id])

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Escape:
                if self.search_edit.text():
                    self.search_edit.clear()
                else:
                    self.hide()
                return True
            if key in (Qt.Key_Up, Qt.Key_Down) and self.results.count():
                step = 1 if key == Qt.Key_Down else -1
                self.results.setCurrentRow((self.results.currentRow() + step) % self.results.count())
                return True
            if key in (Qt.Key_Enter, Qt.Key_Return):
                self._activate(self.results.currentItem())
                return True
        return super().eventFilter(obj, event)
