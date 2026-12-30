"""导出类子页面复用前端组件：输出目录选择卡片与系统资源管理器定位。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.export_sorter import load_remembered_job_dir, save_remembered_job_dir

from ..theme.tokens import SPACING


def open_in_explorer(path: str) -> None:
    """在系统文件管理器中打开目录（或选中目标文件）。"""
    if not path:
        return
    target = Path(path)
    if sys.platform == "win32":
        if target.is_file():
            subprocess.Popen(["explorer", f"/select,{target}"])
        else:
            folder = target if target.exists() else target.parent
            if folder.exists():
                os.startfile(str(folder))  # type: ignore[attr-defined]


def format_file_size(size_bytes: int) -> str:
    """将字节数格式化为紧凑易读文本。"""
    if size_bytes <= 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB")
    value = float(size_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{size_bytes} B"


class OutputDirCard(QFrame):
    """通用输出目录选择卡片（输入框 + 浏览 + 可选自动分拣开关与同料号记忆），供资料输出组复用。"""

    def __init__(
        self,
        default_dir: str,
        title: str = "输出目录",
        parent: Optional[QWidget] = None,
        *,
        job: str = "",
        enable_auto_sort: bool = False,
        auto_sort_default: bool = True,
        on_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._default_dir = default_dir
        self._job = job.strip()
        self._enable_auto_sort = bool(enable_auto_sort)
        self._auto_sort = bool(auto_sort_default) if self._enable_auto_sort else False
        self._on_changed = on_changed
        self._enabled = True
        self.setProperty("card", True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        top.setSpacing(SPACING.sm)
        lbl = QLabel(title, self)
        lbl.setProperty("role", "sectionTitle")
        top.addWidget(lbl)
        top.addStretch(1)

        self.auto_sort_switch = None
        self._auto_sort_label: Optional[QLabel] = None
        self._auto_sort_hit: Optional[QWidget] = None
        self.btn_reset: Optional[QPushButton] = None
        if self._enable_auto_sort:
            from .choice_controls import AnimatedSwitch

            hit_area = QWidget(self)
            hit_area.setMinimumHeight(28)
            hit_area.setCursor(QCursor(Qt.PointingHandCursor))
            hit_layout = QHBoxLayout(hit_area)
            hit_layout.setContentsMargins(0, 0, 0, 0)
            hit_layout.setSpacing(SPACING.sm)

            self._auto_sort_label = QLabel("自动分拣", hit_area)
            self._auto_sort_label.setProperty("role", "secondary")
            self._auto_sort_label.setMinimumHeight(28)
            self._auto_sort_label.setCursor(QCursor(Qt.PointingHandCursor))
            self._auto_sort_label.setToolTip(
                "开启后选定料号文件夹即可按版本号自动归档到对应子目录（CAM / DRL / JG / GERBER / 飞针资料 / DWG / EQ / SMT）"
            )
            self._auto_sort_label.mousePressEvent = self._on_sort_label_click  # type: ignore[method-assign]
            self.auto_sort_switch = AnimatedSwitch(checked=self._auto_sort, parent=hit_area)
            self.auto_sort_switch.setToolTip(self._auto_sort_label.toolTip())
            self.auto_sort_switch.clicked.connect(self._on_sort_switch_clicked)
            hit_area.setToolTip(self._auto_sort_label.toolTip())
            hit_area.mousePressEvent = self._on_sort_label_click  # type: ignore[method-assign]
            hit_layout.addWidget(self._auto_sort_label, 0, Qt.AlignVCenter)
            hit_layout.addWidget(self.auto_sort_switch, 0, Qt.AlignVCenter)
            self._auto_sort_hit = hit_area
            top.addWidget(hit_area, 0, Qt.AlignVCenter)
        else:
            self.btn_reset = QPushButton("恢复默认", self)
            self.btn_reset.setProperty("variant", "ghost")
            self.btn_reset.setMinimumHeight(28)
            self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
            self.btn_reset.clicked.connect(self.reset_default)
            self.btn_reset.setVisible(bool(self._default_dir))
            top.addWidget(self.btn_reset)
        layout.addLayout(top)

        initial_dir = self._resolve_initial_dir()
        row = QHBoxLayout()
        row.setSpacing(SPACING.sm)
        self.path_input = QLineEdit(initial_dir, self)
        self.path_input.setMinimumHeight(28)
        self.path_input.setCursorPosition(0)
        self.path_input.setToolTip(initial_dir)
        self.path_input.textChanged.connect(self._on_text_changed)
        self.btn_browse = QPushButton("浏览…", self)
        self.btn_browse.setMinimumHeight(28)
        self.btn_browse.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_browse.clicked.connect(self._on_browse)
        row.addWidget(self.path_input, 1)
        row.addWidget(self.btn_browse)
        layout.addLayout(row)

        self._sync_mode_ui()

    def _resolve_initial_dir(self) -> str:
        if not self._enable_auto_sort:
            return self._default_dir
        if self._job:
            remembered = load_remembered_job_dir(self._job).strip()
            if remembered:
                return remembered
        return "" if self._auto_sort else self._default_dir

    def _on_sort_label_click(self, event) -> None:
        if self._enabled and event.button() == Qt.LeftButton:
            self.set_auto_sort(not self._auto_sort)
            event.accept()

    def _on_sort_switch_clicked(self) -> None:
        if self._enabled:
            self.set_auto_sort(not self._auto_sort)

    def auto_sort_enabled(self) -> bool:
        return self._auto_sort

    def set_job(self, job: str) -> None:
        clean = (job or "").strip()
        if clean.lower() == self._job.lower():
            return
        self._job = clean
        if self._enable_auto_sort:
            self.path_input.setText(self._resolve_initial_dir())
            self.path_input.setCursorPosition(0)
            self._sync_mode_ui()

    def set_auto_sort(self, enabled: bool) -> None:
        if not self._enable_auto_sort:
            return
        nxt = bool(enabled)
        if self._auto_sort == nxt:
            return
        self._auto_sort = nxt
        if self.auto_sort_switch is not None:
            self.auto_sort_switch.set_checked(nxt, animate=True)
        cur = self.output_dir()
        if not nxt and not cur and self._default_dir:
            self.path_input.setText(self._default_dir)
            self.path_input.setCursorPosition(0)
        elif nxt and self._default_dir and cur == self._default_dir:
            remembered = load_remembered_job_dir(self._job).strip() if self._job else ""
            self.path_input.setText(remembered)
            self.path_input.setCursorPosition(0)
        self._sync_mode_ui()
        if self._on_changed is not None:
            self._on_changed()

    def _sync_mode_ui(self) -> None:
        if self._enable_auto_sort and self._auto_sort:
            self.path_input.setPlaceholderText("请选择料号文件夹（自动按版本号归档）…")
        else:
            self.path_input.setPlaceholderText("请选择或输入导出目录…")

    def output_dir(self) -> str:
        return self.path_input.text().strip()

    def remember_current_dir(self) -> None:
        """记住当前料号选定的文件夹，供同料号其他输出窗体自动复用。"""
        if not self._enable_auto_sort or not self._job:
            return
        cur = self.output_dir()
        if cur:
            save_remembered_job_dir(self._job, cur)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.path_input.setEnabled(self._enabled)
        self.btn_browse.setEnabled(self._enabled)
        if self.btn_reset is not None:
            self.btn_reset.setEnabled(self._enabled)
        if self.auto_sort_switch is not None:
            self.auto_sort_switch.setEnabled(self._enabled)
            self.auto_sort_switch.setCursor(QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor))
        if self._auto_sort_label is not None:
            self._auto_sort_label.setEnabled(self._enabled)
            self._auto_sort_label.setCursor(QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor))
        if self._auto_sort_hit is not None:
            self._auto_sort_hit.setEnabled(self._enabled)
            self._auto_sort_hit.setCursor(QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor))

    def _on_text_changed(self, text: str) -> None:
        self.path_input.setToolTip(text.strip())
        if self._on_changed is not None:
            self._on_changed()

    def reset_default(self) -> None:
        self.path_input.setText(self._default_dir)
        self.path_input.setCursorPosition(0)

    def _on_browse(self) -> None:
        start_dir = self.output_dir()
        if not start_dir or not Path(start_dir).exists():
            desktop = Path.home() / "Desktop"
            if self._enable_auto_sort and desktop.is_dir():
                start_dir = str(desktop)
            else:
                parent = Path(start_dir).parent if start_dir else Path("D:/")
                start_dir = str(parent if parent.exists() else Path("D:/"))
        title = "选择料号文件夹" if (self._enable_auto_sort and self._auto_sort) else "选择输出目录"
        selected = QFileDialog.getExistingDirectory(self, title, start_dir)
        if selected:
            normalized = Path(selected).as_posix().rstrip("/") + "/"
            self.path_input.setText(normalized)
            self.path_input.setCursorPosition(0)
            self.remember_current_dir()
