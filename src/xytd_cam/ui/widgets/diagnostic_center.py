"""工作台故障诊断中心，不依赖 Genesis 在线状态。"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import suppress
from datetime import date, datetime, timedelta
from pathlib import Path

from PyQt5.QtCore import QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter
from PyQt5.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from xytd_cam.core.diagnostic_trace import failed_result
from xytd_cam.core.diagnostics import detail_summary, export_report, history, load_report, record
from .base_dialog import BaseToolDialog, StatusBanner, _HeaderCard, resolve_log_dir
from .export_widgets import open_in_explorer
from ..theme.tokens import APP_VERSION, COLORS, FONTS, RADII, SPACING, module_version
from ..theme.vector_icons import make_vector_icon
from ..theme.window_effects import install_refresh_spin, install_smooth_scroll


def new_task(window=None, tool=None):
    task = {"tool": "工作台", "version": APP_VERSION, "context": {}}
    if window is None:
        return task
    with suppress(Exception):
        if tool is not None:
            task.update(tool=tool.name, module_version=module_version(tool.tool_id))
        else:
            task.update(tool=getattr(window, "_tool_name", "工作台"),
                        module_version=getattr(window, "_tool_version", APP_VERSION))
        task["scale"] = f"{window.devicePixelRatioF() * 100:.0f}%"
        if hasattr(window, "_last_connected") and getattr(window, "_raw_status_text", "") != "检测连接中…":
            task["connection"] = "在线" if window._last_connected else "离线"
        ctx = getattr(window, "_context", None)
        if ctx is not None:
            task["context"] = {k: str(getattr(ctx, k, ""))[:128] for k in ("job", "step", "work_layer")}
            task["context"]["step"] = window.current_step()
    return task


def dialog_report(parent, title, message):
    task = getattr(parent, "_diagnostic_task", None) or new_task(parent)
    report = record(task, title, message, task.get("exc") or sys.exc_info()[1])
    if not report:
        with suppress(Exception):
            logging.getLogger(__name__).error("[%s] %s：%s", parent.windowTitle(), title, message)
    return report


def finish_task(task, result, exc):
    # 横幅、状态栏和已经关窗的任务没有统一弹窗，仍保留失败记录。
    with suppress(Exception):
        if "report" not in task:
            detail = (str(exc) or type(exc).__name__) if exc else failed_result(result)
            if detail:
                record(task, "后台任务失败", detail, exc)
    task.pop("exc", None)


def save_package(parent, report):
    stamp = report["time"].replace("-", "").replace(":", "").replace("T", "_")
    name = f"XYTD_故障诊断_{stamp}_{report['id'][-12:] or '未保存'}.zip"
    path, _ = QFileDialog.getSaveFileName(parent, "导出诊断包 · 分享前请核对内容", name,
                                          "ZIP 压缩包 (*.zip)", options=QFileDialog.DontConfirmOverwrite)
    if not path:
        return None
    if not path.lower().endswith(".zip"):
        path += ".zip"
    export_report(report, Path(path))
    return Path(path)


def export_feedback(parent, report):
    try:
        path = save_package(parent, report)
    except FileExistsError:
        return "文件已存在，请换一个文件名。", None
    except Exception:
        return "导出失败，请换到可写目录重试。", None
    return ("已导出诊断包，请核对内容后再分享。" if path else ""), path


def setup_notice(label, report):
    label.setProperty("role", "secondary")
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    if report:
        label.setText(f"已记录  {report['id']}" if report["saved"] else "记录未保存，请直接导出诊断包。")
    label.setVisible(bool(report))


_ROW_DATA_ROLE = Qt.UserRole + 1
_COL_TIME = 114
_COL_TOOL = 96
_COL_STATUS = 92
_COL_GAP = 10
_ROW_PAD_X = 10


class _RecordRowDelegate(QStyledItemDelegate):
    """等宽多列对齐绘制诊断记录：时间 / 模块 / 状态 / 摘要。"""

    def sizeHint(self, option, index) -> QSize:
        return QSize(0, max(34, option.fontMetrics.height() + SPACING.lg))

    def paint(self, painter: QPainter, option, index) -> None:
        payload = index.data(_ROW_DATA_ROLE)
        if not payload:
            super().paint(painter, option, index)
            return
        stamp, tool, category, repeats, title = payload
        rect = option.rect
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        bg_rect = QRectF(rect).adjusted(2.0, 1.0, -2.0, -1.0)
        if selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_selected))
            painter.drawRoundedRect(bg_rect, float(RADII.badge), float(RADII.badge))
            bar = QRectF(bg_rect.left() + 1.0, bg_rect.top() + 5.0, 3.0, max(8.0, bg_rect.height() - 10.0))
            painter.setBrush(QColor(COLORS.brand_primary))
            painter.drawRoundedRect(bar, 1.5, 1.5)
        elif hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_hover))
            painter.drawRoundedRect(bg_rect, float(RADII.badge), float(RADII.badge))

        x = rect.left() + _ROW_PAD_X
        y = rect.top()
        h = rect.height()

        # 1. 时间列（等宽）
        mono_font = QFont(FONTS.mono)
        mono_font.setPixelSize(FONTS.small_size)
        painter.setFont(mono_font)
        painter.setPen(QColor(COLORS.brand_fg if selected else COLORS.text_muted))
        painter.drawText(QRectF(x, y, _COL_TIME, h), Qt.AlignLeft | Qt.AlignVCenter, stamp)
        x += _COL_TIME + _COL_GAP

        # 2. 模块列
        small_font = QFont(FONTS.ui)
        small_font.setPixelSize(FONTS.small_size)
        painter.setFont(small_font)
        painter.setPen(QColor(COLORS.brand_fg if selected else COLORS.text_secondary))
        tool_text = QFontMetrics(small_font).elidedText(tool, Qt.ElideRight, _COL_TOOL)
        painter.drawText(QRectF(x, y, _COL_TOOL, h), Qt.AlignLeft | Qt.AlignVCenter, tool_text)
        x += _COL_TOOL + _COL_GAP

        # 3. 状态列（语义胶囊）
        is_critical = category == "严重故障"
        badge_bg = COLORS.status_danger_bg if is_critical else COLORS.status_warn_bg
        badge_fg = COLORS.status_danger_fg if is_critical else COLORS.status_warn_fg
        badge_text = f"{category} ×{repeats}" if repeats > 1 else category
        badge_font = QFont(FONTS.ui)
        badge_font.setPixelSize(FONTS.small_size)
        badge_font.setWeight(QFont.DemiBold)
        badge_fm = QFontMetrics(badge_font)
        badge_elided = badge_fm.elidedText(badge_text, Qt.ElideRight, _COL_STATUS - 12)
        pill_w = min(_COL_STATUS, badge_fm.horizontalAdvance(badge_elided) + 12)
        pill_h = min(h - 8, 22)
        pill_rect = QRectF(x, y + (h - pill_h) / 2.0, pill_w, pill_h)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(badge_bg))
        painter.drawRoundedRect(pill_rect, float(RADII.badge), float(RADII.badge))
        painter.setFont(badge_font)
        painter.setPen(QColor(badge_fg))
        painter.drawText(pill_rect, Qt.AlignCenter, badge_elided)
        x += _COL_STATUS + _COL_GAP

        # 4. 摘要列（弹性省略）
        body_font = QFont(FONTS.ui)
        body_font.setPixelSize(FONTS.body_size)
        if selected:
            body_font.setWeight(QFont.DemiBold)
        avail = max(24, rect.right() - _ROW_PAD_X - x)
        title_elided = QFontMetrics(body_font).elidedText(title, Qt.ElideRight, avail)
        painter.setFont(body_font)
        painter.setPen(QColor(COLORS.brand_fg if selected else COLORS.text_primary))
        painter.drawText(QRectF(x, y, avail, h), Qt.AlignLeft | Qt.AlignVCenter, title_elided)
        painter.restore()


class DiagnosticCenter(BaseToolDialog):
    def __init__(self, parent=None):
        super().__init__("故障诊断中心", parent)
        self.rows = []
        self.selected = None
        root = QVBoxLayout(self)
        root.setSpacing(SPACING.md)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        header = _HeaderCard(self)
        self._header_card = header
        top = QHBoxLayout(header)
        top.setContentsMargins(SPACING.md, 8, SPACING.md, 8)
        top.setSpacing(SPACING.sm)
        title = QLabel("故障诊断中心", header)
        title.setProperty("role", "pageTitle")
        top.addWidget(title)
        self.counts = QLabel(header)
        self.counts.setProperty("role", "secondary")
        top.addWidget(self.counts, 1, Qt.AlignCenter)
        self.btn_refresh = QPushButton("刷新", header)
        self.btn_refresh.setProperty("variant", "pin")
        self.btn_refresh.setIcon(
            make_vector_icon("refresh", size=13, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
        )
        self.btn_refresh.setIconSize(QSize(13, 13))
        self.btn_refresh.setAutoDefault(False)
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

        col_head = QWidget(card)
        head_row = QHBoxLayout(col_head)
        head_row.setContentsMargins(_ROW_PAD_X + 2, 0, _ROW_PAD_X, 2)
        head_row.setSpacing(_COL_GAP)
        for text, width in (("时间", _COL_TIME), ("模块", _COL_TOOL), ("状态", _COL_STATUS)):
            lbl = QLabel(text, col_head)
            lbl.setProperty("role", "secondary")
            lbl.setFixedWidth(width)
            head_row.addWidget(lbl)
        summary_head = QLabel("摘要", col_head)
        summary_head.setProperty("role", "secondary")
        head_row.addWidget(summary_head, 1)
        column.addWidget(col_head)

        self.records = QListWidget()
        self.records.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.records.setUniformItemSizes(True)
        self.records.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.records.setMouseTracking(True)
        self.records.setItemDelegate(_RecordRowDelegate(self.records))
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
        self.btn_review = QPushButton("钻带复核", self)
        self.btn_review.setAutoDefault(False)
        self.btn_review.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_review.setToolTip("离线查看隔离件和核验依据，无需连接 Genesis")
        self.btn_review.clicked.connect(self._open_review)
        footer.insertWidget(1, self.btn_review)
        root.addLayout(footer)
        self.status_label.setText("仅存本机，分享前请核对")
        self.records.currentItemChanged.connect(self._select)
        self.search.textChanged.connect(self._filter)
        self.tool_filter.currentIndexChanged.connect(self._filter)
        self.category.currentIndexChanged.connect(self._filter)
        self.on_theme_changed("")
        self.reload()
        self.bind_standard_shortcuts(on_confirm=self._export, on_cancel=self._on_cancel)
        self.finalize_window(680, 620, min_w=540, min_h=460)

    def on_theme_changed(self, _theme):
        self.records.setStyleSheet("QListWidget::item { background: transparent; border: none; padding: 0px; }")  # qss-exempt: 记录列表项清除默认边距与边框
        self.records.viewport().update()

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
            stamp = datetime.fromtimestamp(row["occurred"]).strftime("%m-%d %H:%M:%S")
            times = f" ×{row['repeats']}" if row["repeats"] > 1 else ""
            item = QListWidgetItem(f"{stamp}  {row['tool']}  {row['category']}{times}  {row['title']}")
            item.setData(Qt.UserRole, row["id"])
            item.setData(_ROW_DATA_ROLE, (stamp, row["tool"], row["category"], int(row["repeats"]), row["title"]))
            item.setToolTip(f"{row['id']}\n{stamp} | {row['tool']} | {row['category']}{times}\n{row['title']}")
            item.setSizeHint(QSize(0, max(34, self.fontMetrics().height() + SPACING.lg)))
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
                self.detail.setPlainText(detail_summary(report))
                self.selected = report
            except Exception:
                self.detail.setPlainText("当前记录无法读取，请刷新或查看应用日志。")
        self.btn_ok.setEnabled(self.selected is not None)

    def _open_review(self):
        from .drl_review_dialog import show_drl_review

        row = self.selected or {}
        show_drl_review(self, row.get("message", "") if row.get("tool") == "导出钻带" else "")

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
