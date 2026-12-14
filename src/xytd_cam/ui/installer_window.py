"""鑫盈通达 CAM 一键安装向导窗体（浅色工业工作台风格 + 自动探测 Genesis + F10 绑定）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import QFileDialog, QFrame, QLineEdit, QMessageBox, QProgressBar, QSizePolicy, QWidget

from .base_dialog import BaseToolDialog, StatusBanner, hbox, make_btn, make_card, make_custom_header, make_label, repolish, vbox
from .contracts import InstallRequest, InstallResult, InstallerContext
from .tokens import COLORS, SPACING
from .window_utils import ensure_qt_app

_has_non_ascii_or_space = lambda s: any(ord(ch) > 127 or ch.isspace() for ch in s)


class _InstallWorker(QThread):
    progress = pyqtSignal(int, str)
    finished_result = pyqtSignal(object)

    def __init__(self, service: Any, request: InstallRequest, *, uninstall: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._service, self._request, self._uninstall = service, request, uninstall

    def run(self) -> None:
        report = lambda pct, txt: self.progress.emit(max(0, min(100, int(pct))), str(txt))
        try:
            res = (self._service.uninstall if self._uninstall else self._service.install)(self._request, on_progress=report)
        except Exception as exc:
            res = InstallResult(False, self._request.install_dir, self._request.genesis_dir, message=str(exc))
        self.finished_result.emit(res)


class InstallerWindow(BaseToolDialog):
    """一键安装 / 升级 / 卸载向导对话框。"""

    def __init__(self, service: Any, context: Optional[InstallerContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__(f"{context.app_name} 安装程序", parent)
        self._service, self._context, self._worker = service, context, None
        self._genesis_valid = self._install_valid = False

        footer = self._build_footer("覆盖升级" if context.already_installed else "一键安装", on_ok=self._on_install)
        self.btn_uninstall = make_btn("卸载并还原", self, variant="ghost", clicked=self._on_uninstall)
        footer.insertWidget(2, self.btn_uninstall)
        vbox(
            make_custom_header(self, f"{context.app_name} 一键安装", f"{context.version} · Genesis 快捷键自动配置",
                               (make_label(f"快捷键: {context.hotkey}", self, badge="brand"), 0, Qt.AlignVCenter), logo_size=32),
            self._build_paths_card(), self._build_progress_card(), self._build_result_banner(), footer,
            spacing=SPACING.md, margins=SPACING.md, parent=self,
        )
        self._validate_inputs()
        self.finish_tool(self._on_install, 580, min_w=500, auto_height=True)

    def _build_paths_card(self) -> QFrame:
        card, lay = make_card(self)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

        def _dir_block(title: str, default: str, placeholder: str, on_browse):
            inp = QLineEdit(default, card)
            inp.setPlaceholderText(placeholder)
            inp.setCursorPosition(0)
            inp.textChanged.connect(self._validate_inputs)
            btn = make_btn("浏览…", card, clicked=on_browse)
            hint = make_label("", card, role="secondary", wrap=True)
            lay.addWidget(make_label(title, card, role="sectionTitle"))
            lay.addLayout(hbox((inp, 1), btn))
            lay.addWidget(hint)
            return inp, btn, hint

        self.install_dir_input, self.btn_browse_install, self.install_hint = _dir_block(
            "程序安装目录", self._context.default_install_dir, "例如：D:/XYTD_CAM", self._on_browse_install
        )
        self.genesis_dir_input, self.btn_browse_genesis, self.genesis_hint = _dir_block(
            "Genesis 安装根目录", self._context.detected_genesis_dir, "例如：C:/genesis", self._on_browse_genesis
        )
        msg = (
            f"检测到当前 Genesis 已将 {self._context.hotkey} 绑定为 {self._context.existing_f10_script}。安装前将自动备份原 bindings，卸载时可一键还原。"
            if self._context.existing_f10_script and self._context.existing_f10_script != "xytd_dock.csh"
            else f"安装将自动写入 sys/scripts/xytd_dock.csh 并将 Genesis 全局快捷键绑定为 {self._context.hotkey}（不破坏其它快捷键）。"
        )
        self.hotkey_banner = StatusBanner(card, msg, "success")
        lay.addWidget(self.hotkey_banner)
        return card

    def _build_progress_card(self) -> QFrame:
        self.progress_card, lay = make_card(self, spacing=6)
        lay.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        self.progress_card.setVisible(False)
        self.progress_label = make_label("准备安装…", self.progress_card, role="secondary")
        self.progress_pct_label = make_label("0%", self.progress_card, badge="countActive")
        lay.addLayout(hbox((self.progress_label, 1), (self.progress_pct_label, 0, Qt.AlignVCenter)))
        self.progress_bar = QProgressBar(self.progress_card)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(10)
        self.progress_bar.setStyleSheet(
            f"QProgressBar{{background:{COLORS.bg_subtle};border:1px solid {COLORS.border};border-radius:5px;padding:1px;}}"
            f"QProgressBar::chunk{{background:{COLORS.brand_primary};border-radius:3px;}}"
        )
        self.progress_bar.valueChanged.connect(lambda v: self.progress_pct_label.setText(f"{int(v)}%"))
        lay.addWidget(self.progress_bar)
        return self.progress_card

    _fit_height_keep_width = lambda self: self.fit_height(580)

    def _browse(self, title: str, inp: QLineEdit, fallback: str, *, ensure_suffix: bool = False) -> None:
        sel = QFileDialog.getExistingDirectory(self, title, inp.text().strip() or fallback)
        if sel:
            norm = Path(sel).as_posix().rstrip("/")
            inp.setText(norm if (not ensure_suffix or norm.lower().endswith("/xytd_cam")) else f"{norm}/XYTD_CAM")
            inp.setCursorPosition(0)

    _on_browse_install = lambda self: self._browse("选择程序安装目录", self.install_dir_input, "D:/", ensure_suffix=True)
    _on_browse_genesis = lambda self: self._browse("选择 Genesis 根目录（含 sys 子目录）", self.genesis_dir_input, "C:/")

    def _validate_inputs(self) -> None:
        inst, gen = self.install_dir_input.text().strip(), self.genesis_dir_input.text().strip()
        self._install_valid, itxt = (
            (False, "请指定程序安装目录。") if not inst else
            (False, "安装路径不能包含中文字符或空格，请使用纯英文路径（如 D:/XYTD_CAM）。") if _has_non_ascii_or_space(inst) else
            (True, "路径有效，将安装贴边侧栏、统一执行器与共享运行库。")
        )
        self.install_hint.setText(itxt)
        repolish(self.install_hint, bannerTone="success" if self._install_valid else "danger")
        self._genesis_valid, gtxt = self._service.inspect_genesis_dir(gen)
        self.genesis_hint.setText(gtxt)
        repolish(self.genesis_hint, bannerTone="success" if self._genesis_valid else "danger")
        if not self._busy:
            ready = self._install_valid and self._genesis_valid
            self.btn_ok is not None and self.btn_ok.setEnabled(ready)
            self.btn_uninstall.setEnabled(self._genesis_valid)
            self.status_label.setText("" if ready else "请先修正标红路径")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(busy, self.install_dir_input, self.genesis_dir_input, self.btn_browse_install, self.btn_browse_genesis, self.btn_uninstall, self.btn_cancel)
        self.btn_ok is not None and self.btn_ok.setEnabled((not busy) and self._install_valid and self._genesis_valid)
        self.status_label.setText(text or ("执行中…" if busy else "就绪"))

    def _start_worker(self, *, uninstall: bool) -> None:
        if self._busy:
            return
        req = InstallRequest(self.install_dir_input.text().strip(), self.genesis_dir_input.text().strip(), self._context.hotkey)
        self.result_card.setVisible(False)
        self.progress_card.setVisible(True)
        self.progress_bar.setValue(0)
        self.progress_label.setText("正在卸载并还原…" if uninstall else "正在准备安装…")
        self._set_busy(True, "卸载中…" if uninstall else "安装中…")
        self._fit_height_keep_width()
        self._worker = _InstallWorker(self._service, req, uninstall=uninstall, parent=self)
        self._worker.progress.connect(lambda p, t: (self.progress_bar.setValue(p), self.progress_label.setText(t), self.status_label.setText(t)))
        self._worker.finished_result.connect(lambda res: self._on_finished(res, uninstall=uninstall))
        self._worker.start()

    def _on_finished(self, res: InstallResult, *, uninstall: bool) -> None:
        self._worker = None
        self._set_busy(False, res.message or ("卸载完成" if uninstall else "安装完成"))
        if not res.ok:
            self.show_error("卸载失败" if uninstall else "安装失败", res.message or "操作未完成，请检查目录写入权限或以管理员身份运行。")
            return
        self.progress_bar.setValue(100)
        if uninstall:
            self.progress_label.setText("已卸载并还原 Genesis 快捷键配置")
            self.show_result_banner(res.message or "卸载完成，重启 Genesis 后生效。", res.genesis_dir)
        else:
            self.progress_label.setText("安装完成")
            self.show_result_banner(f"安装成功！请重启 Genesis 后按 {self._context.hotkey} 唤起鑫盈通达 CAM 工作台。", res.install_dir)
            if self.btn_ok is not None:
                self.btn_ok.setText("重新安装")
        self._fit_height_keep_width()

    _on_install = lambda self: self._start_worker(uninstall=False) if (self._install_valid and self._genesis_valid) else None

    def _on_uninstall(self) -> None:
        if self._genesis_valid and not self._busy and QMessageBox.question(
            self, "确认卸载", f"将移除 {self._context.hotkey} 快捷键脚本、还原原 bindings 配置并清理安装目录，是否继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) == QMessageBox.Yes:
            self._start_worker(uninstall=True)
