"""导出类子页面复用前端组件：输出目录选择卡片与系统资源管理器定位。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QFileDialog, QFrame, QLineEdit, QWidget

from xytd_cam.core.export_sorter import load_remembered_job_dir, save_remembered_job_dir
from .tokens import SPACING


def open_in_explorer(path: str) -> None:
    if not path or sys.platform != "win32":
        return
    t = Path(path)
    if t.is_file():
        subprocess.Popen(["explorer", f"/select,{t}"])
    elif (t if t.exists() else t.parent).exists():
        os.startfile(str(t if t.exists() else t.parent))  # type: ignore[attr-defined]


def format_file_size(size_bytes: int) -> str:
    val = float(max(0, size_bytes))
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{int(val)} B" if unit == "B" else f"{val:.2f} {unit}"
        val /= 1024.0
    return f"{size_bytes} B"


class OutputDirCard(QFrame):
    def __init__(self, default_dir: str, title: str = "输出目录", parent: Optional[QWidget] = None, *,
                 job: str = "", enable_auto_sort: bool = False, auto_sort_default: bool = True,
                 on_changed: Optional[Callable[[], None]] = None) -> None:
        from .base_dialog import AnimatedSwitch, hbox, make_btn, make_label, vbox
        super().__init__(parent)
        self._default_dir, self._job = default_dir, job.strip()
        self._enable_auto_sort = bool(enable_auto_sort)
        self._auto_sort = bool(auto_sort_default) if self._enable_auto_sort else False
        self._on_changed, self._enabled = on_changed, True
        self.setProperty("card", True)
        self.setAttribute(Qt.WA_StyledBackground, True)

        top_items = [make_label(title, self, role="sectionTitle"), None]
        self.auto_sort_switch = self._auto_sort_label = None
        if self._enable_auto_sort:
            tip = "开启后选定料号文件夹即可按版本号自动归档到对应子目录（CAM / DRL / JG / GERBER / 飞针资料 / DWG / EQ / SMT）"
            self._auto_sort_label = make_label("自动分拣", self, role="secondary", tooltip=tip)
            self.auto_sort_switch = AnimatedSwitch(checked=self._auto_sort, parent=self)
            self.auto_sort_switch.setToolTip(tip)
            for w in (self._auto_sort_label, self.auto_sort_switch):
                w.setCursor(QCursor(Qt.PointingHandCursor))
                w.mousePressEvent = self._on_sort_click  # type: ignore[method-assign]
                top_items.append((w, 0, Qt.AlignVCenter))
        self.btn_reset = make_btn("恢复默认", self, variant="ghost", clicked=self.reset_default)
        top_items.append(self.btn_reset)

        initial = self._resolve_initial_dir()
        self.path_input = QLineEdit(initial, self)
        self.path_input.setCursorPosition(0)
        self.path_input.setToolTip(initial)
        self.path_input.textChanged.connect(self._on_text_changed)
        self.btn_browse = make_btn("浏览…", self, clicked=self._on_browse)
        vbox(hbox(*top_items, spacing=6), hbox((self.path_input, 1), self.btn_browse), margins=SPACING.md, parent=self)
        self._sync_mode_ui()

    _resolve_initial_dir = lambda self: self._default_dir if not self._enable_auto_sort else ((load_remembered_job_dir(self._job).strip() if self._job else "") or ("" if self._auto_sort else self._default_dir))
    _on_sort_click = lambda self, e: (self.set_auto_sort(not self._auto_sort), e.accept()) if (self._enabled and e.button() == Qt.LeftButton) else None
    auto_sort_enabled = lambda self: self._auto_sort
    output_dir = lambda self: self.path_input.text().strip()
    _set_path = lambda self, text: (self.path_input.setText(text), self.path_input.setCursorPosition(0))
    remember_current_dir = lambda self: (self._enable_auto_sort and self._job and self.output_dir()) and save_remembered_job_dir(self._job, self.output_dir())
    _on_text_changed = lambda self, text: (self.path_input.setToolTip(text.strip()), self._on_changed and self._on_changed())
    reset_default = lambda self: self._set_path(self._default_dir)

    def set_job(self, job: str) -> None:
        clean = (job or "").strip()
        if clean.lower() != self._job.lower():
            self._job = clean
            if self._enable_auto_sort:
                self._set_path(self._resolve_initial_dir())
                self._sync_mode_ui()

    def set_auto_sort(self, enabled: bool) -> None:
        if not self._enable_auto_sort or self._auto_sort == bool(enabled):
            return
        self._auto_sort = bool(enabled)
        self.auto_sort_switch is not None and self.auto_sort_switch.set_checked(self._auto_sort, animate=True)
        cur = self.output_dir()
        if not self._auto_sort and not cur and self._default_dir:
            self._set_path(self._default_dir)
        elif self._auto_sort and self._default_dir and cur == self._default_dir:
            self._set_path(load_remembered_job_dir(self._job).strip() if self._job else "")
        self._sync_mode_ui()
        self._on_changed and self._on_changed()

    def _sync_mode_ui(self) -> None:
        sorting = self._enable_auto_sort and self._auto_sort
        self.path_input.setPlaceholderText("请选择料号文件夹（自动按版本号归档）…" if sorting else "请选择或输入导出目录…")
        self.btn_reset.setVisible(not sorting and bool(self._default_dir))

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        cur = QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor)
        for w in (self.path_input, self.btn_browse, self.btn_reset):
            w.setEnabled(self._enabled)
        for w in (self.auto_sort_switch, self._auto_sort_label):
            if w is not None:
                w.setEnabled(self._enabled)
                w.setCursor(cur)

    def _on_browse(self) -> None:
        cur = self.output_dir()
        start = cur if cur and Path(cur).exists() else (
            str(Path.home() / "Desktop") if self._enable_auto_sort and (Path.home() / "Desktop").is_dir()
            else str(Path(cur).parent if cur and Path(cur).parent.exists() else Path("D:/"))
        )
        sel = QFileDialog.getExistingDirectory(self, "选择料号文件夹" if (self._enable_auto_sort and self._auto_sort) else "选择输出目录", start)
        if sel:
            self._set_path(Path(sel).as_posix().rstrip("/") + "/")
            self.remember_current_dir()
