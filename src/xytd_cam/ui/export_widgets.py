"""导出类子页面复用前端组件：输出目录选择卡片与系统资源管理器定位。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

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

from .tokens import SPACING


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
    """通用输出目录选择卡片（输入框 + 浏览 + 恢复默认），供 TGZ / DXF / GBR / 钻带复用。"""

    def __init__(
        self,
        default_dir: str,
        title: str = "输出目录",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._default_dir = default_dir
        self.setProperty("card", True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        lbl = QLabel(title, self)
        lbl.setProperty("role", "sectionTitle")
        self.btn_reset = QPushButton("恢复默认", self)
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self.reset_default)
        top.addWidget(lbl)
        top.addStretch(1)
        top.addWidget(self.btn_reset)
        layout.addLayout(top)

        row = QHBoxLayout()
        row.setSpacing(SPACING.sm)
        self.path_input = QLineEdit(default_dir, self)
        self.path_input.setPlaceholderText("请选择或输入导出目录…")
        self.path_input.setCursorPosition(0)
        self.path_input.setToolTip(default_dir)
        self.path_input.textChanged.connect(self._sync_tooltip)
        self.btn_browse = QPushButton("浏览…", self)
        self.btn_browse.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_browse.clicked.connect(self._on_browse)
        row.addWidget(self.path_input, 1)
        row.addWidget(self.btn_browse)
        layout.addLayout(row)

    def output_dir(self) -> str:
        return self.path_input.text().strip()

    def set_enabled(self, enabled: bool) -> None:
        self.path_input.setEnabled(enabled)
        self.btn_browse.setEnabled(enabled)
        self.btn_reset.setEnabled(enabled)

    def _sync_tooltip(self, text: str) -> None:
        self.path_input.setToolTip(text.strip())

    def reset_default(self) -> None:
        self.path_input.setText(self._default_dir)
        self.path_input.setCursorPosition(0)

    def _on_browse(self) -> None:
        start_dir = self.output_dir()
        if not start_dir or not Path(start_dir).exists():
            parent = Path(start_dir).parent if start_dir else Path("D:/")
            start_dir = str(parent if parent.exists() else Path("D:/"))
        selected = QFileDialog.getExistingDirectory(self, "选择输出目录", start_dir)
        if selected:
            normalized = Path(selected).as_posix().rstrip("/") + "/"
            self.path_input.setText(normalized)
            self.path_input.setCursorPosition(0)
