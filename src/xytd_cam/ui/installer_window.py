"""鑫盈通达 CAM 一键安装向导窗体（浅色工业工作台风格 + 自动探测 Genesis + F10 绑定）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional, Tuple

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog
from .contracts import (
    InstallRequest,
    InstallResult,
    InstallerContext,
    InstallerServiceProtocol,
)
from .tokens import APP_VERSION, BRAND_NAME, COLORS, FONTS, RADII, SPACING
from .window_utils import bring_to_front, ensure_qt_app, load_logo_pixmap

__all__ = [
    "InstallRequest",
    "InstallResult",
    "InstallerContext",
    "InstallerServiceProtocol",
    "InstallerWindow",
    "_PreviewInstallerService",
]


def _has_non_ascii_or_space(path_text: str) -> bool:
    return any(ord(ch) > 127 or ch.isspace() for ch in path_text)


class _InstallWorker(QThread):
    progress = pyqtSignal(int, str)
    finished_result = pyqtSignal(object)

    def __init__(
        self,
        service: InstallerServiceProtocol,
        request: InstallRequest,
        *,
        uninstall: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._request = request
        self._uninstall = uninstall

    def run(self) -> None:
        def report(percent: int, text: str) -> None:
            self.progress.emit(max(0, min(100, int(percent))), str(text))

        try:
            action = self._service.uninstall if self._uninstall else self._service.install
            result = action(self._request, on_progress=report)
        except Exception as exc:
            result = InstallResult(
                ok=False,
                install_dir=self._request.install_dir,
                genesis_dir=self._request.genesis_dir,
                message=str(exc),
            )
        self.finished_result.emit(result)


class _InstallerDialog(BaseToolDialog):
    """一键安装 / 升级 / 卸载向导对话框。"""

    def __init__(
        self,
        service: InstallerServiceProtocol,
        context: InstallerContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(f"{context.app_name} 安装程序", parent)
        self._service = service
        self._context = context
        self._worker: Optional[_InstallWorker] = None
        self._genesis_valid = False
        self._install_valid = False

        self._build_layout()
        self._validate_inputs()
        self.bind_standard_shortcuts(on_confirm=self._on_install, on_cancel=self._on_cancel)
        self.finalize_window(580, min_w=500, auto_height=True)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        root.addWidget(self._build_setup_header())
        root.addWidget(self._build_paths_card())
        root.addWidget(self._build_progress_card())
        root.addWidget(self._build_result_banner())
        root.addLayout(self._build_action_footer())

    def _build_setup_header(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("headerCard", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(SPACING.md, 10, SPACING.md, 10)
        layout.setSpacing(SPACING.sm)

        pix = load_logo_pixmap(32)
        if pix is not None:
            logo = QLabel(card)
            logo.setPixmap(pix)
            layout.addWidget(logo)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title = QLabel(f"{self._context.app_name} 一键安装", card)
        title.setProperty("role", "pageTitle")
        sub = QLabel(f"{self._context.version} · Genesis 快捷键自动配置", card)
        sub.setProperty("role", "muted")
        col.addWidget(title)
        col.addWidget(sub)
        layout.addLayout(col)
        layout.addStretch(1)

        badge = QLabel(f"快捷键: {self._context.hotkey}", card)
        badge.setProperty("badge", "brand")
        layout.addWidget(badge, 0, Qt.AlignVCenter)
        return card

    def _build_paths_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        # 1. 程序安装目录
        title1 = QLabel("程序安装目录", card)
        title1.setProperty("role", "sectionTitle")
        layout.addWidget(title1)

        row1 = QHBoxLayout()
        row1.setSpacing(SPACING.sm)
        self.install_dir_input = QLineEdit(self._context.default_install_dir, card)
        self.install_dir_input.setPlaceholderText("例如：D:/XYTD_CAM")
        self.install_dir_input.setCursorPosition(0)
        self.install_dir_input.textChanged.connect(self._validate_inputs)
        self.btn_browse_install = QPushButton("浏览…", card)
        self.btn_browse_install.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_browse_install.clicked.connect(self._on_browse_install)
        row1.addWidget(self.install_dir_input, 1)
        row1.addWidget(self.btn_browse_install)
        layout.addLayout(row1)

        self.install_hint = QLabel("", card)
        self.install_hint.setWordWrap(True)
        self.install_hint.setProperty("role", "secondary")
        layout.addWidget(self.install_hint)

        # 2. Genesis 根目录
        title2 = QLabel("Genesis 安装根目录", card)
        title2.setProperty("role", "sectionTitle")
        layout.addWidget(title2)

        row2 = QHBoxLayout()
        row2.setSpacing(SPACING.sm)
        self.genesis_dir_input = QLineEdit(self._context.detected_genesis_dir, card)
        self.genesis_dir_input.setPlaceholderText("例如：C:/genesis")
        self.genesis_dir_input.setCursorPosition(0)
        self.genesis_dir_input.textChanged.connect(self._validate_inputs)
        self.btn_browse_genesis = QPushButton("浏览…", card)
        self.btn_browse_genesis.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_browse_genesis.clicked.connect(self._on_browse_genesis)
        row2.addWidget(self.genesis_dir_input, 1)
        row2.addWidget(self.btn_browse_genesis)
        layout.addLayout(row2)

        self.genesis_hint = QLabel("", card)
        self.genesis_hint.setWordWrap(True)
        self.genesis_hint.setProperty("role", "secondary")
        layout.addWidget(self.genesis_hint)

        # 3. 快捷键绑定提示条
        self.hotkey_banner = QLabel(card)
        self.hotkey_banner.setWordWrap(True)
        self.hotkey_banner.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.hotkey_banner.setStyleSheet(
            f"background-color: {COLORS.bg_selected}; color: {COLORS.brand_primary};"
            f"border: 1px solid {COLORS.border_brand}; border-radius: {RADII.control}px;"
            f"padding: 8px 10px; font-size: {FONTS.small_size}px;"
        )
        if self._context.existing_f10_script and self._context.existing_f10_script != "xytd_dock.csh":
            self.hotkey_banner.setText(
                f"检测到当前 Genesis 已将 {self._context.hotkey} 绑定为 {self._context.existing_f10_script}。"
                "安装前将自动备份原 bindings，卸载时可一键还原。"
            )
        else:
            self.hotkey_banner.setText(
                f"安装将自动写入 sys/scripts/xytd_dock.csh 并将 Genesis 全局快捷键绑定为 {self._context.hotkey}（不破坏其它快捷键）。"
            )
        layout.addWidget(self.hotkey_banner)
        return card

    def _build_progress_card(self) -> QFrame:
        self.progress_card = QFrame(self)
        self.progress_card.setProperty("card", True)
        self.progress_card.setVisible(False)
        layout = QVBoxLayout(self.progress_card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.setSpacing(6)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACING.sm)
        self.progress_label = QLabel("准备安装…", self.progress_card)
        self.progress_label.setProperty("role", "secondary")
        self.progress_pct_label = QLabel("0%", self.progress_card)
        self.progress_pct_label.setProperty("badge", "countActive")
        head.addWidget(self.progress_label, 1)
        head.addWidget(self.progress_pct_label, 0, Qt.AlignVCenter)
        layout.addLayout(head)

        self.progress_bar = QProgressBar(self.progress_card)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(10)
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background-color: {COLORS.bg_subtle}; border: 1px solid {COLORS.border};"
            "border-radius: 5px; padding: 1px; }"
            f"QProgressBar::chunk {{ background-color: {COLORS.brand_primary}; border-radius: 3px; }}"
        )
        self.progress_bar.valueChanged.connect(lambda v: self.progress_pct_label.setText(f"{int(v)}%"))
        layout.addWidget(self.progress_bar)
        return self.progress_card

    def _fit_height_keep_width(self) -> None:
        w = max(self.width(), 580)
        if self.layout() is not None:
            self.layout().activate()
        self.resize(w, self.sizeHint().height())

    def _build_action_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)

        self.status_label = QLabel("", self)
        self.status_label.setProperty("role", "secondary")
        footer.addWidget(self.status_label)
        footer.addStretch(1)

        self.btn_uninstall = QPushButton("卸载并还原", self)
        self.btn_uninstall.setProperty("variant", "ghost")
        self.btn_uninstall.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_uninstall.clicked.connect(self._on_uninstall)
        footer.addWidget(self.btn_uninstall)

        self.btn_cancel = QPushButton("关闭", self)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(self._on_cancel)
        footer.addWidget(self.btn_cancel)

        ok_text = "覆盖升级" if self._context.already_installed else "一键安装"
        self.btn_ok = QPushButton(ok_text, self)
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_ok.clicked.connect(self._on_install)
        footer.addWidget(self.btn_ok)
        return footer

    def _on_browse_install(self) -> None:
        current = self.install_dir_input.text().strip() or "D:/"
        selected = QFileDialog.getExistingDirectory(self, "选择程序安装目录", current)
        if selected:
            normalized = Path(selected).as_posix().rstrip("/")
            if not normalized.lower().endswith("/xytd_cam"):
                normalized = f"{normalized}/XYTD_CAM"
            self.install_dir_input.setText(normalized)
            self.install_dir_input.setCursorPosition(0)

    def _on_browse_genesis(self) -> None:
        current = self.genesis_dir_input.text().strip() or "C:/"
        selected = QFileDialog.getExistingDirectory(self, "选择 Genesis 根目录（含 sys 子目录）", current)
        if selected:
            self.genesis_dir_input.setText(Path(selected).as_posix().rstrip("/"))
            self.genesis_dir_input.setCursorPosition(0)

    def _validate_inputs(self) -> None:
        install_dir = self.install_dir_input.text().strip()
        genesis_dir = self.genesis_dir_input.text().strip()

        if not install_dir:
            self._install_valid = False
            self.install_hint.setText("请指定程序安装目录。")
            self.install_hint.setStyleSheet(f"color: {COLORS.status_danger_fg}; font-size: {FONTS.small_size}px;")
        elif _has_non_ascii_or_space(install_dir):
            self._install_valid = False
            self.install_hint.setText("安装路径不能包含中文字符或空格，请使用纯英文路径（如 D:/XYTD_CAM）。")
            self.install_hint.setStyleSheet(f"color: {COLORS.status_danger_fg}; font-size: {FONTS.small_size}px;")
        else:
            self._install_valid = True
            self.install_hint.setText("路径有效，将安装贴边侧栏、统一执行器与共享运行库。")
            self.install_hint.setStyleSheet(f"color: {COLORS.status_success_fg}; font-size: {FONTS.small_size}px;")

        ok_gen, msg_gen = self._service.inspect_genesis_dir(genesis_dir)
        self._genesis_valid = ok_gen
        self.genesis_hint.setText(msg_gen)
        color = COLORS.status_success_fg if ok_gen else COLORS.status_danger_fg
        self.genesis_hint.setStyleSheet(f"color: {color}; font-size: {FONTS.small_size}px;")

        if not self._busy:
            ready = self._install_valid and self._genesis_valid
            if self.btn_ok is not None:
                self.btn_ok.setEnabled(ready)
            self.btn_uninstall.setEnabled(self._genesis_valid)
            self.status_label.setText("" if ready else "请先修正标红路径")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for w in (
            self.install_dir_input,
            self.genesis_dir_input,
            self.btn_browse_install,
            self.btn_browse_genesis,
            self.btn_uninstall,
            self.btn_cancel,
        ):
            w.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and self._install_valid and self._genesis_valid)
        self.status_label.setText(text or ("执行中…" if busy else "就绪"))

    def _start_worker(self, *, uninstall: bool) -> None:
        if self._busy:
            return
        req = InstallRequest(
            install_dir=self.install_dir_input.text().strip(),
            genesis_dir=self.genesis_dir_input.text().strip(),
            hotkey=self._context.hotkey,
        )
        self.result_card.setVisible(False)
        self.progress_card.setVisible(True)
        self.progress_bar.setValue(0)
        self.progress_label.setText("正在卸载并还原…" if uninstall else "正在准备安装…")
        self._set_busy(True, "卸载中…" if uninstall else "安装中…")
        self._fit_height_keep_width()

        self._worker = _InstallWorker(self._service, req, uninstall=uninstall, parent=self)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_result.connect(lambda res: self._on_finished(res, uninstall=uninstall))
        self._worker.start()

    def _on_progress(self, percent: int, text: str) -> None:
        self.progress_bar.setValue(percent)
        self.progress_label.setText(text)
        self.status_label.setText(text)

    def _on_finished(self, result: InstallResult, *, uninstall: bool) -> None:
        self._worker = None
        self._set_busy(False, result.message or ("卸载完成" if uninstall else "安装完成"))
        if not result.ok:
            self.show_error(
                "卸载失败" if uninstall else "安装失败",
                result.message or "操作未完成，请检查目录写入权限或以管理员身份运行。",
            )
            return

        self.progress_bar.setValue(100)
        if uninstall:
            self.progress_label.setText("已卸载并还原 Genesis 快捷键配置")
            self.show_result_banner(
                result.message or "卸载完成，重启 Genesis 后生效。",
                result.genesis_dir,
            )
        else:
            self.progress_label.setText("安装完成")
            self.show_result_banner(
                f"安装成功！请重启 Genesis 后按 {self._context.hotkey} 唤起鑫盈通达 CAM 工作台。",
                result.install_dir,
            )
            if self.btn_ok is not None:
                self.btn_ok.setText("重新安装")
        self._fit_height_keep_width()

    def _on_install(self) -> None:
        if self._install_valid and self._genesis_valid:
            self._start_worker(uninstall=False)

    def _on_uninstall(self) -> None:
        if not self._genesis_valid or self._busy:
            return
        ans = QMessageBox.question(
            self,
            "确认卸载",
            f"将移除 {self._context.hotkey} 快捷键脚本、还原原 bindings 配置并清理安装目录，是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            self._start_worker(uninstall=True)


class InstallerWindow:
    """一键安装向导窗体封装。"""

    def __init__(
        self,
        service: InstallerServiceProtocol,
        context: Optional[InstallerContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _InstallerDialog(self._service, self._context, parent=parent)

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewInstallerService:
    """无载荷环境下的安装向导离线预览服务。"""

    def load_context(self) -> InstallerContext:
        return InstallerContext(
            app_name="鑫盈通达 CAM",
            version=APP_VERSION,
            default_install_dir="D:/XYTD_CAM",
            detected_genesis_dir="C:/genesis",
            detected_genesis_dirs=("C:/genesis",),
            hotkey="F10",
            existing_f10_script="",
            already_installed=False,
        )

    def inspect_genesis_dir(self, genesis_dir: str) -> Tuple[bool, str]:
        if not genesis_dir:
            return False, "请选择包含 sys 子目录的 Genesis 根目录。"
        return True, f"已检测到 Genesis 目录：{genesis_dir}/sys"

    def install(self, request: InstallRequest, on_progress=None) -> InstallResult:
        if on_progress:
            on_progress(35, "预览：正在解压运行套件…")
            on_progress(75, "预览：正在写入 xytd_dock.csh 与 F10 绑定…")
            on_progress(100, "预览：安装完成")
        return InstallResult(
            ok=True,
            install_dir=request.install_dir,
            genesis_dir=request.genesis_dir,
            csh_path=f"{request.genesis_dir}/sys/scripts/xytd_dock.csh",
            bindings_path=f"{request.genesis_dir}/sys/bindings",
            message="预览安装完成",
        )

    def uninstall(self, request: InstallRequest, on_progress=None) -> InstallResult:
        if on_progress:
            on_progress(50, "预览：正在还原 F10 绑定…")
            on_progress(100, "预览：卸载完成")
        return InstallResult(
            ok=True,
            install_dir=request.install_dir,
            genesis_dir=request.genesis_dir,
            message="预览卸载完成",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        InstallerWindow(_PreviewInstallerService()).show()
