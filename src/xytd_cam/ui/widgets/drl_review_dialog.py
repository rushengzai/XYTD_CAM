"""只读浏览本机隔离的钻带。复核不使用当前工单或导出服务。"""

from __future__ import annotations

from PyQt5.QtCore import QSignalBlocker, QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout,
)

from .base_dialog import BaseToolDialog, CopyButton, StatusBanner, _HeaderCard
from .export_widgets import open_in_explorer
from ..theme.tokens import COLORS, SPACING, module_version
from .window_utils import install_refresh_spin, install_smooth_scroll, make_vector_icon

_LEVELS = {
    "error": ("danger", "确认异常"),
    "review": ("warn", "待人工复核"),
    "equivalent": ("success", "核验通过"),
}


def show_drl_review(parent, message: str = "") -> None:
    dialog = DrlReviewDialog(parent, message)
    try:
        dialog.show_modal()
    finally:
        dialog.deleteLater()


class DrlReviewDialog(BaseToolDialog):
    """仅按明确编号读取记录。列表刷新、换编号或失败后不能继续使用旧报告。"""

    def __init__(self, parent=None, message: str = ""):
        super().__init__("钻带离线复核", parent, version=module_version("output_drl"))
        self._report = None
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)
        self._header_card = _HeaderCard(self)
        header = QHBoxLayout(self._header_card)
        header.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        header.setSpacing(SPACING.md)
        title = QLabel("钻带离线复核", self._header_card)
        title.setProperty("role", "pageTitle")
        header.addWidget(title)
        self.records = QComboBox(self._header_card)
        self.records.setAccessibleName("复核编号")
        self.records.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.records.currentIndexChanged.connect(self._select)
        record_row = QHBoxLayout()
        record_row.setSpacing(6)
        record_row.addWidget(self.records, 1)
        self.btn_refresh = QPushButton("刷新", self._header_card)
        self.btn_refresh.setProperty("variant", "pin")
        self.btn_refresh.setIcon(make_vector_icon("refresh", size=13, color=COLORS.text_secondary,
                                                 active_color=COLORS.brand_fg))
        self.btn_refresh.setIconSize(QSize(13, 13))
        install_refresh_spin(self.btn_refresh, icon_name="refresh", size=13)
        self.btn_refresh.setToolTip("重新读取本机隔离记录")
        self.btn_refresh.clicked.connect(self._reload)
        record_row.addWidget(self.btn_refresh)
        header.addLayout(record_row, 1)
        root.addWidget(self._header_card)

        self.banner = StatusBanner(self)
        report = QVBoxLayout()
        report.setSpacing(6)
        report.addWidget(self.banner)
        self.detail = QPlainTextEdit(self)
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName("钻带核验报告")
        install_smooth_scroll(self.detail, step_px=self.detail.fontMetrics().height())
        report.addWidget(self.detail, 1)
        root.addLayout(report, 1)
        footer = self._build_footer("重新核验", on_ok=self._recheck)
        self.btn_open = QPushButton("打开隔离目录", self)
        self.btn_open.clicked.connect(self._open_folder)
        self.btn_copy = CopyButton("复制报告", self)
        self.btn_copy.clicked.connect(self._copy)
        for button in (self.btn_refresh, self.btn_open, self.btn_copy):
            button.setAutoDefault(False)
            button.setCursor(QCursor(Qt.PointingHandCursor))
        footer.insertWidget(1, self.btn_copy)
        footer.insertWidget(2, self.btn_open)
        root.addLayout(footer)
        self.bind_standard_shortcuts(on_confirm=self._recheck)
        self.finalize_window(740, 510, min_w=540, min_h=340)
        self._reload(message=message)

    def _enable(self, busy: bool) -> None:
        self.set_busy_controls(busy, self.records, self.btn_refresh, self.btn_cancel)
        for button in (self.btn_open, self.btn_copy, self.btn_ok):
            button.setEnabled(not busy and self._report is not None)
        self.status_label.setText("仅在本机复核")

    def _reset(self, text: str) -> None:
        self._report = None
        self.detail.clear()
        self.banner.set_banner("info", text)
        self._enable(True)

    def _reload(self, *, message: str = "") -> None:
        if self._busy:
            return
        previous = self.records.currentData()
        self._reset("正在读取本机隔离记录…")
        self.records.clear()
        self.records.setToolTip("")

        def read_index():
            from xytd_cam.modules.drl.review import list_reviews, review_id

            return list_reviews(), review_id(message) if message else previous

        def loaded(result):
            identifiers, target = result
            with QSignalBlocker(self.records):
                self.records.addItem("请选择复核编号", "")
                for key in identifiers:
                    self.records.addItem(key, key)
                index = self.records.findData(target) if target else 0
                self.records.setCurrentIndex(max(0, index))
            self._enable(False)
            if index < 0:
                self.banner.set_banner("warn", "未找到对应编号的隔离记录，请核对编号和本机存档。")
                self.detail.setPlainText(f"复核编号 {target}")
            elif not identifiers:
                self.banner.set_banner("info", "本机暂无钻带隔离记录。")
            else:
                self._select()

        self.run_async(read_index, on_success=loaded, on_error=self._read_error)

    def _select(self) -> None:
        if self._busy:
            return
        self.records.setToolTip(self.records.currentData() or "")
        if self.records.currentData():
            self._read_report(False)
        else:
            self._report = None
            self.detail.clear()
            self.banner.set_banner("info", "选择复核编号查看原始报告。离线复核不会清孔、导出或交付。")
            self._enable(False)

    def _recheck(self) -> None:
        if not self._busy and self._report is not None:
            self._read_report(True)

    def _read_report(self, recheck: bool) -> None:
        key = self.records.currentData()
        self._reset("正在重新核验隔离件…" if recheck else "正在读取原始报告…")

        def read_report():
            from xytd_cam.modules.drl.review import load_review

            return load_review(key, recheck=recheck)

        def loaded(report):
            if key != self.records.currentData() or report.directory.name != key or report.level not in _LEVELS:
                self._read_error(ValueError("复核编号或报告状态不符，请刷新后重新选择。"))
                return
            self._report = report
            level, label = _LEVELS[report.level]
            source = "重新核验" if recheck else "原始报告"
            self.banner.set_banner(level, f"{source} · {label}　仅供复核，不会清孔、导出或交付。")
            self.detail.setPlainText(report.text)
            self._enable(False)

        self.run_async(read_report, on_success=loaded, on_error=self._read_error)

    def _read_error(self, exc: Exception) -> None:
        self._report = None
        self.banner.set_banner("warn", "隔离记录读取或核验失败，请核对本机文件后刷新。")
        self.detail.setPlainText(str(exc))
        self._enable(False)

    def _copy(self) -> None:
        if self._report is not None:
            self.btn_copy.copy(self._report.text)

    def _open_folder(self) -> None:
        if self._report is None:
            return
        from xytd_cam.modules.drl.review import review_directory

        try:
            directory = review_directory(self.records.currentData())
            if directory != self._report.directory or not directory.is_dir():
                raise ValueError("隔离目录已变化，请刷新后重新选择。")
            open_in_explorer(str(directory))
        except (OSError, ValueError) as exc:
            self._read_error(exc)
