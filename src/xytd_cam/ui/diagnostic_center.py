"""工作台故障诊断中心，不依赖 Genesis 在线状态。"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)

from xytd_cam.core.diagnostics import history, load_report, summary
from .base_dialog import BaseToolDialog, StatusBanner, resolve_log_dir
from .diagnostic_actions import export_feedback
from .export_widgets import open_in_explorer
from .tokens import COLORS, SPACING
from .window_utils import install_refresh_spin, install_smooth_scroll, make_vector_icon


class DiagnosticCenter(BaseToolDialog):
    def __init__(self, parent=None):
        super().__init__("故障诊断中心", parent)
        self.rows = []
        self.selected = None
        root = QVBoxLayout(self)
        root.setSpacing(SPACING.md)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        header = QFrame(self)
        header.setProperty("headerCard", True)
        top = QHBoxLayout(header)
        title = QLabel("故障诊断中心")
        title.setProperty("role", "pageTitle")
        top.addWidget(title)
        self.counts = QLabel()
        self.counts.setProperty("role", "secondary")
        top.addWidget(self.counts, 1, Qt.AlignCenter)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setProperty("variant", "pin")
        self.btn_refresh.setIcon(make_vector_icon("refresh", size=13, color=COLORS.text_secondary))
        self.btn_refresh.setIconSize(QSize(13, 13))
        self.btn_refresh.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_refresh.clicked.connect(self.reload)
        install_refresh_spin(self.btn_refresh, icon_name="refresh", size=13)
        top.addWidget(self.btn_refresh)
        root.addWidget(header)
        self.banner = StatusBanner(self)
        root.addWidget(self.banner)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索故障编号或标题")
        self.search.setClearButtonEnabled(True)
        self.tool_filter = QComboBox()
        self.category = QComboBox()
        self.category.addItems(["全部类型", "严重故障", "执行错误"])
        filters = QHBoxLayout()
        filters.setSpacing(SPACING.sm)
        filters.addWidget(self.tool_filter)
        filters.addWidget(self.category)
        filters.addWidget(self.search, 1)
        root.addLayout(filters)

        card = QFrame(self)
        card.setProperty("card", True)
        column = QVBoxLayout(card)
        column.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        self.list_title = QLabel()
        self.list_title.setProperty("role", "sectionTitle")
        column.addWidget(self.list_title)
        self.records = QListWidget()
        self.records.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.records.setUniformItemSizes(True)
        self.records.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        install_smooth_scroll(self.records)
        column.addWidget(self.records)
        root.addWidget(card, 3)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("选择故障后可查看详情。")
        root.addWidget(self.detail, 2)
        root.addWidget(self._build_result_banner())
        footer = self._build_footer("导出诊断包", on_ok=self._export)
        logs = QPushButton("打开日志目录")
        logs.setCursor(QCursor(Qt.PointingHandCursor))
        logs.clicked.connect(self._open_logs)
        footer.insertWidget(1, logs)
        root.addLayout(footer)
        self.status_label.setText("仅保存在本机，分享前请核对内容。")
        self.records.currentItemChanged.connect(self._select)
        self.search.textChanged.connect(self._filter)
        self.tool_filter.currentIndexChanged.connect(self._filter)
        self.category.currentIndexChanged.connect(self._filter)
        self.on_theme_changed("")
        self.reload()
        self.finalize_window(680, 620, min_w=540, min_h=460)

    def on_theme_changed(self, _theme):
        self.records.setStyleSheet(f"QListWidget::item:selected {{ color: {COLORS.brand_fg}; }}")

    def reload(self):
        self.banner.set_banner("info", "")
        try:
            self.rows = history()
        except Exception:
            self.rows = []
            self.banner.set_banner("warn", "无法读取本地故障记录，请检查日志目录和权限。")
        today = date.today()
        days = [datetime.fromtimestamp(row["occurred"]).date() for row in self.rows]
        week = sum(today - timedelta(days=6) <= day <= today for day in days)
        self.counts.setText(f"今日 {days.count(today)} 条     近 7 天 {week} 条")
        previous = self.tool_filter.currentText()
        self.tool_filter.blockSignals(True)
        self.tool_filter.clear()
        self.tool_filter.addItem("全部功能")
        self.tool_filter.addItems(sorted({row["tool"] for row in self.rows}))
        self.tool_filter.setCurrentIndex(max(0, self.tool_filter.findText(previous)))
        self.tool_filter.blockSignals(False)
        self._filter()

    def _filter(self):
        keyword = self.search.text().strip().casefold()
        self.records.blockSignals(True)
        self.records.clear()
        for row in self.rows:
            if self.tool_filter.currentIndex() > 0 and self.tool_filter.currentText() != row["tool"]:
                continue
            if self.category.currentIndex() > 0 and self.category.currentText() != row["category"]:
                continue
            if keyword and keyword not in (row["id"] + " " + row["title"]).casefold():
                continue
            stamp = datetime.fromtimestamp(row["occurred"]).strftime("%m-%d  %H:%M:%S")
            times = f"  ×{row['repeats']}" if row["repeats"] > 1 else ""
            item = QListWidgetItem(f"  {stamp}     {row['category']}{times}     {row['tool']}    ·    {row['title']}")
            item.setData(Qt.UserRole, row["id"])
            item.setToolTip(row["id"] + "\n" + item.text().strip())
            item.setSizeHint(QSize(0, max(32, self.fontMetrics().height() + SPACING.lg)))
            self.records.addItem(item)
        self.records.blockSignals(False)
        count = self.records.count()
        empty = "没有匹配的故障" if self.rows else "暂无故障记录"
        self.list_title.setText(f"故障记录   {count}" if count else empty)
        if count:
            self.records.setCurrentRow(0)
        else:
            self._select(None)

    def _select(self, item):
        self.hide_result_banner()
        self.selected = None
        self.detail.clear()
        if item:
            try:
                report = load_report(item.data(Qt.UserRole))
                self.detail.setPlainText(summary(report))
                self.selected = report
            except Exception:
                self.detail.setPlainText("当前记录无法读取，请刷新或查看应用日志。")
        self.btn_ok.setEnabled(self.selected is not None)

    def _open_logs(self):
        try:
            directory = resolve_log_dir()
            os.makedirs(directory, exist_ok=True)
            open_in_explorer(directory)
        except OSError:
            self.banner.set_banner("warn", "无法打开日志目录，请检查权限。")

    def _export(self):
        if self.selected:
            self.hide_result_banner()
            message, path = export_feedback(self, self.selected)
            self.banner.set_banner("warn", "" if path else message)
            if path:
                self.show_result_banner(message, str(path.parent))
