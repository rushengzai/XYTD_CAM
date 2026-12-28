"""鑫盈通达 CAM 一键安装向导窗体（护眼松绿双主题工作台 + 自动探测 Genesis + F10 绑定）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Optional

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.core.access_code import is_verified_upgrade
from xytd_cam.core.step_naming import (
    PRESET_LABELS,
    PRESET_NET_PCS,
    PRESET_ORIG_EDIT,
    normalize_preset_name,
)

from .base_dialog import BaseToolDialog, SegmentedControl, StatusBanner
from .compact_tool_body import StandaloneWindowFit
from .contracts import (
    InstallRequest,
    InstallResult,
    InstallerContext,
)
from .tokens import COLORS, RADII, SPACING
from .window_utils import ensure_qt_app, load_logo_pixmap

from .installer_layout import _InstallerLayout, _SegmentPresetProxy


__all__ = [
    "InstallRequest",
    "InstallResult",
    "InstallerContext",
    "InstallerWindow",
]


def _has_non_ascii_or_space(path_text: str) -> bool:
    return any(ord(ch) > 127 or ch.isspace() for ch in path_text)


class _InstallWorker(QThread):
    progress = pyqtSignal(int, str)
    finished_result = pyqtSignal(object)

    def __init__(
        self,
        service: Any,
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


class InstallerWindow(_InstallerLayout, BaseToolDialog):
    """一键安装 / 升级 / 卸载向导对话框（全内联状态反馈，零 QMessageBox）。"""

    def __init__(
        self,
        service: Any,
        context: Optional[InstallerContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__(f"{resolved_context.app_name} 安装程序", parent)
        self._service = service
        self._context = resolved_context
        self._worker: Optional[_InstallWorker] = None
        self._genesis_valid = False
        self._install_valid = False
        self._is_upgrade = False
        self._password_valid = False
        self._uninstall_target: tuple[str, str] | None = None
        self._preset_target: tuple[Path, bool] | None = None
        self._saved_preset = PRESET_ORIG_EDIT

        self._build_layout()
        self._first_install_notice = (self.hotkey_banner.level, self.hotkey_banner.label.text())
        self.finished.connect(self._hide_uninstall_confirm)
        self._validate_inputs()
        self._refresh_theme_styles()
        self.bind_standard_shortcuts(on_confirm=self._on_install, on_cancel=self._on_cancel)
        self.finalize_window(580, min_w=500, auto_height=True)
        self._fit_dynamic_content()
        self._window_fit = StandaloneWindowFit(self, self.confirm_bar)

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

    def _target_dirs(self) -> tuple[str, str]:
        return self.install_dir_input.text().strip(), self.genesis_dir_input.text().strip()

    def _sync_actions(self) -> None:
        ready = not self._busy and self._uninstall_target is None and self._genesis_valid
        self.btn_uninstall.setEnabled(ready)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(ready and self._install_valid)

    def _validate_inputs(self) -> None:
        install_dir, genesis_dir = self._target_dirs()
        if self._uninstall_target is not None and self._uninstall_target != (install_dir, genesis_dir):
            self._hide_uninstall_confirm()

        if not install_dir:
            self._install_valid = False
            self.install_hint.setText("请指定程序安装目录。")
        elif _has_non_ascii_or_space(install_dir):
            self._install_valid = False
            self.install_hint.setText("安装路径不能包含中文字符或空格，请使用纯英文路径（如 D:/XYTD_CAM）。")
        else:
            self._install_valid = True
            self.install_hint.setText("路径有效，将安装贴边侧栏、统一执行器与共享运行库。")

        ok_gen, msg_gen = self._service.inspect_genesis_dir(genesis_dir)
        self._genesis_valid = ok_gen
        self.genesis_hint.setText(msg_gen)

        upgrade = False
        if self._install_valid:
            try:
                upgrade = is_verified_upgrade(Path(install_dir))
            except (OSError, ValueError):
                upgrade = False
        self._is_upgrade = upgrade
        target = (Path(install_dir), upgrade)
        if target != self._preset_target:
            was_upgrade = self._preset_target and self._preset_target[1]
            self._preset_target = target
            self._saved_preset = self._target_preset(*target)
            if upgrade or was_upgrade:
                self.preset_segment.setCurrentData(self._saved_preset, animate=False, emit_signal=False)
            if upgrade:
                self.hotkey_banner.set_banner("info", "升级前会核对 F10 和启动脚本，发现与原备份冲突时停止升级。")
            elif was_upgrade:
                self.hotkey_banner.set_banner(*self._first_install_notice)
        password_filled = bool(self.password_input.text().strip())
        self._password_valid = upgrade or password_filled
        self.password_input.setVisible(not upgrade)
        if upgrade:
            self.password_hint.setText("已检测到有效安装套件，本次覆盖升级免口令。")
        elif password_filled:
            self.password_hint.setText("已输入安装口令，提交后校验。")
        else:
            self.password_hint.setText("首次安装必填：请输入团队安装口令。")

        self._refresh_hint_styles()

        if not self._busy:
            ready = self._install_valid and self._genesis_valid
            if self.btn_ok is not None:
                self.btn_ok.setText("覆盖升级" if upgrade else "一键安装")
            self._sync_actions()
            if not ready:
                self.status_label.setText("请先修正标红路径")
            elif not self._password_valid:
                self.status_label.setText("首次安装需填写安装口令")
            else:
                self.status_label.setText("")

    def _refresh_hint_styles(self) -> None:
        install_color = COLORS.status_success_fg if self._install_valid else COLORS.status_danger_fg
        genesis_color = COLORS.status_success_fg if self._genesis_valid else COLORS.status_danger_fg
        password_color = (
            COLORS.status_success_fg if self._is_upgrade or self._password_valid else COLORS.text_secondary
        )
        self.install_hint.setStyleSheet(f"color: {install_color}; background: transparent;")
        self.genesis_hint.setStyleSheet(f"color: {genesis_color}; background: transparent;")
        self.password_hint.setStyleSheet(f"color: {password_color}; background: transparent;")

    def _refresh_theme_styles(self) -> None:
        radius = min(RADII.pill, self.progress_bar.height() // 2)
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background-color: {COLORS.bg_subtle}; border: none;"
            f"border-radius: {radius}px; padding: 1px; }}"
            f"QProgressBar::chunk {{ background-color: {COLORS.brand_primary}; border-radius: {radius - 1}px; }}"
        )
        self._refresh_hint_styles()
        if hasattr(self, "hotkey_banner"):
            self.hotkey_banner.refresh()
        if hasattr(self, "warning_banner"):
            self.warning_banner.refresh()
        if hasattr(self, "confirm_bar"):
            self.confirm_bar._apply_warn_style()

    def on_theme_changed(self, _theme: str) -> None:
        self._refresh_theme_styles()
        if hasattr(self, "preset_segment"):
            self.preset_segment._sync_styles()
            self.preset_segment.update()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for w in (
            self.install_dir_input,
            self.genesis_dir_input,
            self.password_input,
            self.btn_browse_install,
            self.btn_browse_genesis,
            self.preset_segment,
            self.btn_cancel,
            self.btn_confirm_uninstall,
            self.btn_cancel_uninstall,
        ):
            w.setEnabled(not busy)
        self._sync_actions()
        self.status_label.setText(text or ("执行中…" if busy else "就绪"))

    def _target_preset(self, directory: Path, upgrade: bool) -> str:
        if not upgrade:
            return PRESET_ORIG_EDIT
        reader = getattr(self._service, "saved_step_preset", None)
        return reader(directory) if reader else normalize_preset_name(self._context.step_naming_preset)

    def _selected_step_naming_preset(self) -> str:
        return PRESET_NET_PCS if self.preset_segment.currentData() == PRESET_NET_PCS else PRESET_ORIG_EDIT

    def _show_inline_notice(self, level: str, text: str) -> None:
        self.warning_banner.set_banner(level, text)
        self.warning_banner.setVisible(True)
        self._fit_height_keep_width()

    def _hide_uninstall_confirm(self) -> None:
        self._uninstall_target = None
        self._sync_actions()
        if not self.confirm_bar.isHidden():
            self.confirm_bar.clear_prompt()
            self._fit_height_keep_width()

    def _cancel_confirm(self) -> None:
        self._hide_uninstall_confirm()

    def _confirm_uninstall(self) -> None:
        if (self._busy or not self._genesis_valid or not self.confirm_bar.isVisible()
                or self._uninstall_target != self._target_dirs()):
            self._hide_uninstall_confirm()
            return
        self._uninstall_target = None
        self.confirm_bar.clear_prompt()
        self._start_worker(uninstall=True)

    def _start_worker(self, *, uninstall: bool) -> None:
        if self._busy:
            return
        req = InstallRequest(
            install_dir=self.install_dir_input.text().strip(),
            genesis_dir=self.genesis_dir_input.text().strip(),
            hotkey=self._context.hotkey,
            step_naming_preset=self._selected_step_naming_preset(),
            password=self.password_input.text().strip(),
        )
        self.confirm_bar.clear_prompt()
        self.warning_banner.setVisible(False)
        self.hide_result_banner()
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
            self.progress_card.setVisible(False)
            title = "卸载失败" if uninstall else "安装失败"
            detail = result.message or "操作未完成，请检查目录写入权限或以管理员身份运行。"
            self._show_inline_notice("danger", f"{title}：{detail}")
            if not uninstall and "口令" in detail and not self.password_input.isHidden():
                self.password_input.setFocus()
                self.password_input.selectAll()
            return

        self.progress_bar.setValue(100)
        if uninstall:
            self.progress_label.setText("已卸载并还原 Genesis 快捷键配置")
            self.show_result_banner(
                result.message or "卸载完成，重启 Genesis 后生效。",
                result.genesis_dir,
            )
            self._validate_inputs()
        else:
            self.progress_label.setText("安装完成")
            self.show_result_banner(
                f"安装成功！请重启 Genesis 后按 {self._context.hotkey} 唤起鑫盈通达 CAM 工作台。",
                result.install_dir,
            )
            if getattr(result, "warning", ""):
                self._show_inline_notice("warn", result.warning)
            self._validate_inputs()
            if self.btn_ok is not None:
                self.btn_ok.setText("重新安装")
        self._fit_height_keep_width()

    def _on_install(self) -> None:
        # Ctrl+Enter 由窗口快捷键触发，单纯禁用安装按钮无法拦截。
        if self._uninstall_target is not None or self._busy or not (self._install_valid and self._genesis_valid):
            return
        # 只在目标或磁盘预设变化时刷新，避免输入口令、切换 Genesis 时抹掉用户显式选择。
        previous = self._preset_target
        self._validate_inputs()
        if not (self._install_valid and self._genesis_valid):
            return
        saved = self._target_preset(*self._preset_target)
        if previous != self._preset_target or saved != self._saved_preset:
            self._saved_preset = saved
            self.preset_segment.setCurrentData(saved, animate=False, emit_signal=False)
            self._show_inline_notice("warn", "安装目标或 Step 命名预设已更改，已重新读取，请核对后再提交。")
            return
        if not self._is_upgrade and not self.password_input.text().strip():
            self.password_hint.setStyleSheet(f"color: {COLORS.status_danger_fg}; background: transparent;")
            self._show_inline_notice("danger", "首次安装需要口令，请在安装口令框中输入后重试。")
            self.password_input.setFocus()
            return
        self._start_worker(uninstall=False)

    def _on_uninstall(self) -> None:
        if self._uninstall_target is not None or not self._genesis_valid or self._busy:
            return
        self._uninstall_target = self._target_dirs()
        self._sync_actions()
        self.warning_banner.setVisible(False)
        self.confirm_bar.show_prompt(
            f"将移除 {self._context.hotkey} 快捷键脚本、还原原 bindings 配置并清理安装目录，请确认是否继续。"
        )
        self._fit_height_keep_width()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewInstallerService

        InstallerWindow(_PreviewInstallerService()).show_modal()
