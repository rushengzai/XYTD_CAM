"""鑫盈通达 CAM 一键安装向导窗体（护眼松绿双主题工作台 + 自动探测 Genesis + F10 绑定）。"""

from __future__ import annotations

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

from xytd_cam.contracts import (
    InstallerContext,
    InstallRequest,
    InstallResult,
)
from xytd_cam.core.access_code import is_verified_upgrade
from xytd_cam.core.step_naming import PRESET_LABELS, PRESET_NET_PCS, PRESET_ORIG_EDIT, normalize_preset_name

from ..widgets.base_dialog import (
    BaseToolDialog,
    InlineConfirmBar,
    SegmentedControl,
    StatusBanner,
    _ElidedStatusLabel,
    _HeaderCard,
)
from ..widgets.compact_tool_body import StandaloneWindowFit
from ..theme.tokens import COLORS, RADII, SPACING
from ..theme.window_effects import repolish
from ..widgets.window_utils import ensure_qt_app, load_logo_pixmap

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


class _SegmentPresetProxy:
    """兼容历史接口对 radio_preset_* 的 isChecked/setChecked/setEnabled 访问。"""

    def __init__(self, segment: SegmentedControl, preset_key: str) -> None:
        self._segment = segment
        self._preset_key = preset_key

    def isChecked(self) -> bool:
        return self._segment.currentData() == self._preset_key

    def setChecked(self, checked: bool) -> None:
        if checked:
            self._segment.setCurrentData(self._preset_key, animate=False)

    def setEnabled(self, enabled: bool) -> None:
        self._segment.setEnabled(enabled)


class InstallerWindow(BaseToolDialog):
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

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        root.addWidget(self._build_setup_header())
        root.addWidget(self._build_paths_card())
        root.addWidget(self._build_uninstall_confirm_bar())
        root.addWidget(self._build_progress_card())
        root.addWidget(self._build_warning_banner())
        root.addWidget(self._build_result_banner())
        root.addLayout(self._build_action_footer())

    def _build_setup_header(self) -> _HeaderCard:
        card = _HeaderCard(self)
        self._header_card = card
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
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        return card

    def _build_paths_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        def new_group() -> QVBoxLayout:
            group = QVBoxLayout()
            group.setSpacing(SPACING.xs)
            layout.addLayout(group)
            return group

        # 1. 程序安装目录
        install_group = new_group()
        title1 = QLabel("程序安装目录", card)
        title1.setProperty("role", "sectionTitle")
        install_group.addWidget(title1)

        row1 = QHBoxLayout()
        row1.setSpacing(SPACING.sm)
        self.install_dir_input = QLineEdit(self._context.default_install_dir, card)
        self.install_dir_input.setPlaceholderText("例如：D:/XYTD_CAM")
        self.install_dir_input.setCursorPosition(0)
        self.install_dir_input.textChanged.connect(self._validate_inputs)
        self.btn_browse_install = QPushButton("浏览…", card)
        self.btn_browse_install.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_browse_install.clicked.connect(self._on_browse_install)
        row1.addWidget(self.install_dir_input, 1)
        row1.addWidget(self.btn_browse_install)
        install_group.addLayout(row1)

        self.install_hint = QLabel("", card)
        self.install_hint.setWordWrap(True)
        self.install_hint.setProperty("role", "secondary")
        install_group.addWidget(self.install_hint)

        # 2. Genesis 根目录
        genesis_group = new_group()
        title2 = QLabel("Genesis 安装根目录", card)
        title2.setProperty("role", "sectionTitle")
        genesis_group.addWidget(title2)

        row2 = QHBoxLayout()
        row2.setSpacing(SPACING.sm)
        self.genesis_dir_input = QLineEdit(self._context.detected_genesis_dir, card)
        self.genesis_dir_input.setPlaceholderText("例如：C:/genesis")
        self.genesis_dir_input.setCursorPosition(0)
        self.genesis_dir_input.textChanged.connect(self._validate_inputs)
        self.btn_browse_genesis = QPushButton("浏览…", card)
        self.btn_browse_genesis.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_browse_genesis.clicked.connect(self._on_browse_genesis)
        row2.addWidget(self.genesis_dir_input, 1)
        row2.addWidget(self.btn_browse_genesis)
        genesis_group.addLayout(row2)

        self.genesis_hint = QLabel("", card)
        self.genesis_hint.setWordWrap(True)
        self.genesis_hint.setProperty("role", "secondary")
        genesis_group.addWidget(self.genesis_hint)

        # 3. 安装口令（首次安装显示/必填，检测到有效升级自动提示免口令）
        password_group = new_group()
        self.password_title = QLabel("安装口令", card)
        self.password_title.setProperty("role", "sectionTitle")
        password_group.addWidget(self.password_title)

        self.password_input = QLineEdit(card)
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.setPlaceholderText("首次安装请填写团队安装口令")
        self.password_input.textChanged.connect(self._validate_inputs)
        password_group.addWidget(self.password_input)

        self.password_hint = QLabel("", card)
        self.password_hint.setWordWrap(True)
        self.password_hint.setProperty("role", "secondary")
        password_group.addWidget(self.password_hint)

        # 4. Step 命名习惯预设
        preset_group = new_group()
        title3 = QLabel("Step 命名习惯", card)
        title3.setProperty("role", "sectionTitle")
        preset_group.addWidget(title3)

        self.preset_segment = SegmentedControl(
            [
                (f"{PRESET_LABELS[PRESET_ORIG_EDIT]}（默认）", PRESET_ORIG_EDIT),
                (PRESET_LABELS[PRESET_NET_PCS], PRESET_NET_PCS),
            ],
            card,
        )
        if normalize_preset_name(self._context.step_naming_preset) == PRESET_NET_PCS:
            self.preset_segment.setCurrentData(PRESET_NET_PCS, animate=False, emit_signal=False)
        else:
            self.preset_segment.setCurrentData(PRESET_ORIG_EDIT, animate=False, emit_signal=False)
        self.radio_preset_orig = _SegmentPresetProxy(self.preset_segment, PRESET_ORIG_EDIT)
        self.radio_preset_net = _SegmentPresetProxy(self.preset_segment, PRESET_NET_PCS)
        preset_group.addWidget(self.preset_segment)

        preset_hint = QLabel(
            "内置自动兼容两套命名，所选方案作为冲突优先项；安装后可在工作台设置中随时自定义。",
            card,
        )
        preset_hint.setWordWrap(True)
        preset_hint.setProperty("role", "muted")
        preset_group.addWidget(preset_hint)

        # 5. 快捷键绑定提示条（复用双主题 StatusBanner）
        self.hotkey_banner = StatusBanner(card)
        if self._context.existing_f10_script and self._context.existing_f10_script != "xytd_dock.csh":
            self.hotkey_banner.set_banner(
                "warn",
                f"检测到当前 Genesis 已将 {self._context.hotkey} 绑定为 {self._context.existing_f10_script}。"
                "安装前将自动备份原 bindings，卸载时可一键还原。",
            )
        else:
            self.hotkey_banner.set_banner(
                "success",
                f"安装将自动写入 sys/scripts/xytd_dock.csh 并将 Genesis 全局快捷键绑定为 {self._context.hotkey}（不破坏其它快捷键）。",
            )
        layout.addWidget(self.hotkey_banner)
        return card

    def _build_uninstall_confirm_bar(self) -> InlineConfirmBar:
        bar = InlineConfirmBar(
            self,
            badge_text="卸载确认",
            cancel_text="取消",
        )
        bar.cancelled.connect(self._hide_uninstall_confirm)
        bar._reveal_anim.finished.connect(self._fit_height_keep_width)

        self.btn_confirm_uninstall = QPushButton("确认卸载并还原", bar)
        self.btn_confirm_uninstall.setProperty("variant", "primary")
        self.btn_confirm_uninstall.setAutoDefault(False)
        self.btn_confirm_uninstall.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_confirm_uninstall.clicked.connect(self._confirm_uninstall)
        row = bar.layout()
        assert isinstance(row, QHBoxLayout)
        row.addWidget(self.btn_confirm_uninstall, 0, Qt.AlignmentFlag.AlignVCenter)

        self.confirm_bar = bar
        self.uninstall_confirm_card = bar
        self.btn_cancel_uninstall = bar.btn_cancel
        return bar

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
        head.addWidget(self.progress_pct_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(head)

        self.progress_bar = QProgressBar(self.progress_card)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(10)
        self.progress_bar.valueChanged.connect(lambda v: self.progress_pct_label.setText(f"{int(v)}%"))
        layout.addWidget(self.progress_bar)
        return self.progress_card

    def _build_warning_banner(self) -> StatusBanner:
        self.warning_banner = StatusBanner(self)
        self.warning_banner.setVisible(False)
        return self.warning_banner

    def _fit_height_keep_width(self) -> None:
        layout = self.layout()
        if layout is not None:
            layout.activate()
        self._sync_content_height()

    def _build_action_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)

        self.status_label = _ElidedStatusLabel("", self)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.status_label, 1)

        self.btn_uninstall = QPushButton("卸载并还原", self)
        self.btn_uninstall.setProperty("variant", "ghost")
        self.btn_uninstall.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_uninstall.clicked.connect(self._on_uninstall)
        footer.addWidget(self.btn_uninstall)

        self.btn_cancel = QPushButton("关闭", self)
        self.btn_cancel.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_cancel.clicked.connect(self._on_cancel)
        footer.addWidget(self.btn_cancel)

        ok_text = "覆盖升级" if self._context.already_installed else "一键安装"
        self.btn_ok = QPushButton(ok_text, self)
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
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
        repolish(self.install_hint, textTone="success" if self._install_valid else "danger")
        repolish(self.genesis_hint, textTone="success" if self._genesis_valid else "danger")
        repolish(self.password_hint, textTone="success" if self._is_upgrade or self._password_valid else "secondary")

    def _refresh_theme_styles(self) -> None:
        radius = min(RADII.pill, self.progress_bar.height() // 2)
        self.progress_bar.setStyleSheet(  # qss-exempt: 安装进度条局部配色与圆角
            f"QProgressBar {{ background-color: {COLORS.bg_subtle}; border: none;"
            f"border-radius: {radius}px; padding: 1px; }}"
            f"QProgressBar::chunk {{ background-color: {COLORS.brand_primary}; border-radius: {radius - 1}px; }}"
        )
        self._refresh_hint_styles()
        if hasattr(self, "hotkey_banner"):
            self.hotkey_banner.refresh()
        if hasattr(self, "warning_banner"):
            self.warning_banner.refresh()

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
        assert self._preset_target is not None
        saved = self._target_preset(*self._preset_target)
        if previous != self._preset_target or saved != self._saved_preset:
            self._saved_preset = saved
            self.preset_segment.setCurrentData(saved, animate=False, emit_signal=False)
            self._show_inline_notice("warn", "安装目标或 Step 命名预设已更改，已重新读取，请核对后再提交。")
            return
        if not self._is_upgrade and not self.password_input.text().strip():
            repolish(self.password_hint, textTone="danger")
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
