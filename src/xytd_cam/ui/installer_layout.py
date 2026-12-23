"""Installer layout."""

from __future__ import annotations

import sys
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout,
)
from xytd_cam.core.step_naming import normalize_preset_name, PRESET_LABELS, PRESET_NET_PCS, PRESET_ORIG_EDIT
from .base_dialog import SegmentedControl, StatusBanner
from .tokens import SPACING
from .window_utils import load_logo_pixmap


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


class _InstallerLayout:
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

        # 3. 安装口令（首次安装显示/必填，检测到有效升级自动提示免口令）
        self.password_title = QLabel("安装口令", card)
        self.password_title.setProperty("role", "sectionTitle")
        layout.addWidget(self.password_title)

        self.password_input = QLineEdit(card)
        self.password_input.setEchoMode(QLineEdit.Password)
        self.password_input.setPlaceholderText("首次安装请填写团队安装口令")
        self.password_input.textChanged.connect(self._validate_inputs)
        layout.addWidget(self.password_input)

        self.password_hint = QLabel("", card)
        self.password_hint.setWordWrap(True)
        self.password_hint.setProperty("role", "secondary")
        layout.addWidget(self.password_hint)

        # 4. Step 命名习惯预设
        title3 = QLabel("Step 命名习惯", card)
        title3.setProperty("role", "sectionTitle")
        layout.addWidget(title3)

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
        layout.addWidget(self.preset_segment)

        preset_hint = QLabel(
            "内置自动兼容两套命名，所选方案作为冲突优先项；安装后可在工作台设置中随时自定义。",
            card,
        )
        preset_hint.setWordWrap(True)
        preset_hint.setProperty("role", "muted")
        layout.addWidget(preset_hint)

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

    def _build_uninstall_confirm_bar(self) -> QFrame:
        self.uninstall_confirm_card = QFrame(self)
        self.uninstall_confirm_card.setProperty("card", True)
        self.uninstall_confirm_card.setVisible(False)
        layout = QVBoxLayout(self.uninstall_confirm_card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.setSpacing(SPACING.sm)

        self.uninstall_confirm_banner = StatusBanner(self.uninstall_confirm_card)
        self.uninstall_confirm_banner.set_banner(
            "warn",
            f"将移除 {self._context.hotkey} 快捷键脚本、还原原 bindings 配置并清理安装目录，请确认是否继续。",
        )
        layout.addWidget(self.uninstall_confirm_banner)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(SPACING.sm)
        actions.addStretch(1)
        self.btn_cancel_uninstall = QPushButton("取消卸载", self.uninstall_confirm_card)
        self.btn_cancel_uninstall.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel_uninstall.clicked.connect(self._hide_uninstall_confirm)
        self.btn_confirm_uninstall = QPushButton("确认卸载并还原", self.uninstall_confirm_card)
        self.btn_confirm_uninstall.setProperty("variant", "primary")
        self.btn_confirm_uninstall.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_confirm_uninstall.clicked.connect(self._confirm_uninstall)
        actions.addWidget(self.btn_cancel_uninstall)
        actions.addWidget(self.btn_confirm_uninstall)
        layout.addLayout(actions)
        return self.uninstall_confirm_card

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
        self.progress_bar.valueChanged.connect(lambda v: self.progress_pct_label.setText(f"{int(v)}%"))
        layout.addWidget(self.progress_bar)
        return self.progress_card

    def _build_warning_banner(self) -> StatusBanner:
        self.warning_banner = StatusBanner(self)
        self.warning_banner.setVisible(False)
        return self.warning_banner

    def _fit_height_keep_width(self) -> None:
        if self.layout() is not None:
            self.layout().activate()
        content_height = getattr(self, "_content_height", None)
        if content_height is not None:
            content_height.sync(self)

    def _build_action_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)

        self.status_label = QLabel("", self)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.status_label, 1)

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
