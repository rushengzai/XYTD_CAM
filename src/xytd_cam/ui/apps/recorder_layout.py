"""Recorder layout."""

from __future__ import annotations

from typing import Optional
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)
from ..widgets.base_dialog import _ElidedStatusLabel, _HeaderCard
from ..widgets.dialog_prompts import _style_prompt_header
from ..dock.dock_controls import _StatusDot
from ..theme.liquid_theme import get_theme_manager
from ..theme.tokens import RECORDER_VERSION, SPACING
from ..widgets.window_utils import apply_win10_window_chrome, load_logo_pixmap


def _format_duration(seconds: int) -> str:
    sec = max(0, int(seconds))
    mins, rem = divmod(sec, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours:02d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


class _LogDirWarningDialog(QDialog):
    """日志目录异常提示框：复用护眼卡片样式，支持恢复默认、仍然监听与取消。"""

    def __init__(self, parent: Optional[QWidget], log_dir: str, default_log_dir: str) -> None:
        super().__init__(parent)
        self.choice = "cancel"
        self.setWindowTitle("当前目录未发现 Genesis 日志")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setProperty("canvas", True)
        self.setMinimumWidth(420)
        self.setMaximumWidth(580)

        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        card = QFrame(self)
        card.setProperty("card", True)
        card_row = QHBoxLayout(card)
        card_row.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        card_row.setSpacing(SPACING.md)

        self._icon_lbl = QLabel(card)
        self._icon_lbl.setFixedSize(32, 32)
        self._icon_lbl.setAlignment(Qt.AlignCenter)
        card_row.addWidget(self._icon_lbl, 0, Qt.AlignTop)

        msg_col = QVBoxLayout()
        msg_col.setContentsMargins(0, 0, 0, 0)
        msg_col.setSpacing(4)
        self._head_lbl = QLabel("当前目录未发现 Genesis 日志", card)
        self._head_lbl.setProperty("role", "sectionTitle")
        msg_lbl = QLabel(
            f"当前目录（{log_dir}）未检测到 log-genflex* 日志文件。\n\n"
            "Genesis 实时日志通常位于 C:/tmp（不是 C:/genesis 安装目录）。\n"
            "如果目录选错，录制结束后将采集不到任何操作指令。",
            card,
        )
        msg_lbl.setWordWrap(True)
        msg_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        msg_lbl.setStyleSheet("background: transparent;")
        msg_col.addWidget(self._head_lbl)
        msg_col.addWidget(msg_lbl)
        card_row.addLayout(msg_col, 1)
        root.addWidget(card)
        self._refresh_theme_styles()
        get_theme_manager().theme_changed.connect(self._on_theme_changed)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(SPACING.sm)
        btn_row.addStretch(1)

        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.setDefault(True)
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_continue = QPushButton("仍然监听此目录", self)
        self.btn_continue.setAutoDefault(False)
        self.btn_continue.setDefault(False)
        self.btn_continue.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_continue.clicked.connect(lambda: self._choose("continue"))
        btn_row.addWidget(self.btn_continue)

        self.btn_restore: Optional[QPushButton] = None
        if default_log_dir and log_dir.rstrip("/") != default_log_dir.rstrip("/"):
            self.btn_restore = QPushButton(f"恢复默认（{default_log_dir}）", self)
            self.btn_restore.setProperty("variant", "primary")
            self.btn_restore.setAutoDefault(False)
            self.btn_restore.setDefault(False)
            self.btn_restore.setCursor(QCursor(Qt.PointingHandCursor))
            self.btn_restore.clicked.connect(lambda: self._choose("restore"))
            btn_row.addWidget(self.btn_restore)

        root.addLayout(btn_row)
        self.btn_cancel.setFocus()
        self.adjustSize()

    def _refresh_theme_styles(self) -> None:
        _style_prompt_header(self._icon_lbl, self._head_lbl, danger=False)

    def _on_theme_changed(self, _theme: str) -> None:
        apply_win10_window_chrome(self)
        self._refresh_theme_styles()
        self.update()

    def _disconnect_theme(self) -> None:
        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except (TypeError, RuntimeError):
            pass

    def _choose(self, value: str) -> None:
        self.choice = value
        self.accept()

    def done(self, result: int) -> None:
        self._disconnect_theme()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._disconnect_theme()
        super().closeEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_win10_window_chrome(self)


class _RecorderLayout:
    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        root.addWidget(self._build_recorder_header())
        root.addWidget(self._build_info_card())
        root.addWidget(self._build_monitor_card())
        root.addWidget(self._build_result_banner())
        root.addLayout(self._build_recorder_footer())

    def _build_recorder_header(self) -> _HeaderCard:
        card = _HeaderCard(self)
        self._header_card = card
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(SPACING.md, 10, SPACING.md, 10)
        layout.setSpacing(SPACING.sm)

        pix = load_logo_pixmap(30)
        if pix is not None:
            logo = QLabel(card)
            logo.setPixmap(pix)
            layout.addWidget(logo)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title = QLabel("Genesis 需求采集器", card)
        title.setProperty("role", "pageTitle")
        sub = QLabel(f"{RECORDER_VERSION} · 录制并生成需求包", card)
        sub.setProperty("role", "muted")
        col.addWidget(title)
        col.addWidget(sub)
        layout.addLayout(col)
        layout.addStretch(1)

        self.state_pill = QFrame(card)
        self.state_pill.setObjectName("recorderStatePill")
        pill_row = QHBoxLayout(self.state_pill)
        pill_row.setContentsMargins(8, 3, 9, 3)
        pill_row.setSpacing(4)
        self.state_dot = _StatusDot(self.state_pill)
        self.state_badge = QLabel("待开始", self.state_pill)
        self.state_badge.setProperty("role", "monoSmall")
        pill_row.addWidget(self.state_dot, 0, Qt.AlignVCenter)
        pill_row.addWidget(self.state_badge, 0, Qt.AlignVCenter)
        layout.addWidget(self.state_pill, 0, Qt.AlignVCenter)
        return card

    def _build_info_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        description = QVBoxLayout()
        description.setSpacing(6)
        layout.addLayout(description)
        title = QLabel("需求说明", card)
        title.setProperty("role", "sectionTitle")
        description.addWidget(title)

        name_row = QHBoxLayout()
        name_lbl = QLabel("功能名称", card)
        name_lbl.setProperty("role", "secondary")
        self.name_input = QLineEdit(card)
        self.name_input.setPlaceholderText("例如：加泪滴、铜皮转网格、阻焊开窗检查…")
        name_row.addWidget(name_lbl)
        name_row.addWidget(self.name_input, 1)
        description.addLayout(name_row)

        self.desc_input = QPlainTextEdit(card)
        self.desc_input.setPlaceholderText(
            "可补充几句说明：适用什么板/什么 Step、哪些参数需要可调、期望最终效果…"
        )
        self.desc_input.setFixedHeight(64)
        description.addWidget(self.desc_input)

        # 默认只展示自动检测状态与低调切换按钮，防止误把日志目录改成 Genesis 安装目录
        log_group = QVBoxLayout()
        log_group.setSpacing(6)
        layout.addLayout(log_group)
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(6)
        self.log_hint = QLabel("", card)
        self.log_hint.setWordWrap(True)
        self.log_hint.setProperty("role", "secondary")
        self.btn_toggle_log_dir = QPushButton("收起" if self._log_editor_expanded else "修改目录", card)
        self.btn_toggle_log_dir.setProperty("variant", "ghost")
        self.btn_toggle_log_dir.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_toggle_log_dir.setToolTip("默认会自动识别 C:/tmp 下的 Genesis 日志，通常无需修改")
        self.btn_toggle_log_dir.clicked.connect(self._on_toggle_log_editor)
        status_row.addWidget(self.log_hint, 1)
        status_row.addWidget(self.btn_toggle_log_dir, 0, Qt.AlignTop)
        log_group.addLayout(status_row)

        self.log_editor_row = QWidget(card)
        path_row = QHBoxLayout(self.log_editor_row)
        path_row.setContentsMargins(0, 0, 0, 0)
        path_row.setSpacing(6)
        log_lbl = QLabel("日志目录", self.log_editor_row)
        log_lbl.setProperty("role", "secondary")
        self.log_dir_input = QLineEdit(self._log_dir, self.log_editor_row)
        self.log_dir_input.setCursorPosition(0)
        self.log_dir_input.setToolTip("请选择存放 log-genflex* 的临时日志目录（通常为 C:/tmp，不是 C:/genesis）")
        self.log_dir_input.textChanged.connect(self._validate_log_dir)
        self.btn_browse_log = QPushButton("浏览…", self.log_editor_row)
        self.btn_browse_log.setProperty("variant", "ghost")
        self.btn_browse_log.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_browse_log.clicked.connect(self._on_browse_log_dir)
        self.btn_reset_log_dir = QPushButton("恢复默认", self.log_editor_row)
        self.btn_reset_log_dir.setProperty("variant", "ghost")
        self.btn_reset_log_dir.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset_log_dir.clicked.connect(self._on_reset_log_dir)
        path_row.addWidget(log_lbl)
        path_row.addWidget(self.log_dir_input, 1)
        path_row.addWidget(self.btn_browse_log)
        path_row.addWidget(self.btn_reset_log_dir)
        self.log_editor_row.setVisible(self._log_editor_expanded)
        log_group.addWidget(self.log_editor_row)
        return card

    def _build_monitor_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("实时采集监控", card)
        title.setProperty("role", "sectionTitle")
        self.metrics_label = QLabel("时长 00:00 · 有效指令 0 条 · 备注 0 条", card)
        self.metrics_label.setProperty("badge", "monoNeutral")
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.metrics_label, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.recent_box = QLabel(card)
        self.recent_box.setProperty("role", "monoSmall")
        self.recent_box.setTextFormat(Qt.RichText)
        self.recent_box.setWordWrap(True)
        # 无空格的 Genesis 命令按当前宽度折行，不把备注输入行横向推到视口外。
        policy = self.recent_box.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Ignored)
        self.recent_box.setSizePolicy(policy)
        self.recent_box.setMinimumHeight(56)
        self.recent_box.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        layout.addWidget(self.recent_box)

        # 录制中展开时间轴备注输入行，空闲态收起减少视觉噪音
        self.note_row_widget = QWidget(card)
        note_row = QHBoxLayout(self.note_row_widget)
        note_row.setContentsMargins(0, 0, 0, 0)
        note_row.setSpacing(6)
        self.note_input = QLineEdit(self.note_row_widget)
        self.note_input.setPlaceholderText("录制中可随时输入关键说明，按回车钉到当前时间轴…")
        self.note_input.returnPressed.connect(self._on_add_note)
        self.btn_add_note = QPushButton("记一笔", self.note_row_widget)
        self.btn_add_note.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_add_note.clicked.connect(self._on_add_note)
        note_row.addWidget(self.note_input, 1)
        note_row.addWidget(self.btn_add_note)
        self.note_row_widget.setVisible(False)
        layout.addWidget(self.note_row_widget)
        return card

    def _build_recorder_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)

        self.status_label = _ElidedStatusLabel("", self)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.status_label, 1)

        self.btn_discard = QPushButton("放弃本次", self)
        self.btn_discard.setProperty("variant", "ghost")
        self.btn_discard.setVisible(False)
        self.btn_discard.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_discard.clicked.connect(self._on_discard)
        footer.addWidget(self.btn_discard)

        self.btn_cancel = QPushButton("关闭", self)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(self._on_close_clicked)
        footer.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton("开始录制", self)
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setDefault(True)
        self.btn_ok.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_ok.clicked.connect(self._on_primary_clicked)
        footer.addWidget(self.btn_ok)
        return footer
