"""Genesis 需求采集器前端窗体（免安装绿色工具，护眼松绿双主题 + 实时计数 + 时间轴备注）。"""

from __future__ import annotations

import html
import os
import sys
import time
from pathlib import Path
from typing import Any, List, Optional, Tuple

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog, repolish, show_confirm_dialog
from .contracts import (
    RecorderContext,
    RecorderExportRequest,
    RecorderExportResult,
    RecorderNote,
    RecorderSnapshot,
)
from .tokens import COLORS, FONTS, RADII, RECORDER_VERSION, SPACING
from .window_utils import apply_win10_window_chrome, ensure_qt_app, load_logo_pixmap, render_vector_pixmap

__all__ = [
    "RecorderContext",
    "RecorderExportRequest",
    "RecorderExportResult",
    "RecorderNote",
    "RecorderSnapshot",
    "RecorderWindow",
]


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

        icon_lbl = QLabel(card)
        icon_lbl.setFixedSize(32, 32)
        icon_lbl.setAlignment(Qt.AlignCenter)
        icon_lbl.setStyleSheet(
            f"background-color: {COLORS.status_warn_bg}; border: none; border-radius: 16px;"
        )
        icon_lbl.setPixmap(render_vector_pixmap("error", 18, COLORS.status_warn_fg, stroke_width=1.8))
        card_row.addWidget(icon_lbl, 0, Qt.AlignTop)

        msg_col = QVBoxLayout()
        msg_col.setContentsMargins(0, 0, 0, 0)
        msg_col.setSpacing(4)
        head_lbl = QLabel("当前目录未发现 Genesis 日志", card)
        head_lbl.setProperty("role", "sectionTitle")
        head_lbl.setStyleSheet(f"color: {COLORS.status_warn_fg}; font-weight: 700; background: transparent;")
        msg_lbl = QLabel(
            f"当前目录（{log_dir}）未检测到 log-genflex* 日志文件。\n\n"
            "Genesis 实时日志通常位于 C:/tmp（不是 C:/genesis 安装目录）。\n"
            "如果目录选错，录制结束后将采集不到任何操作指令。",
            card,
        )
        msg_lbl.setWordWrap(True)
        msg_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        msg_lbl.setStyleSheet("background: transparent;")
        msg_col.addWidget(head_lbl)
        msg_col.addWidget(msg_lbl)
        card_row.addLayout(msg_col, 1)
        root.addWidget(card)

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

    def _choose(self, value: str) -> None:
        self.choice = value
        self.accept()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_win10_window_chrome(self)


class RecorderWindow(BaseToolDialog):
    """Genesis 操作与需求采集向导：点开始 → 演示操作 → 点停止并打包。"""

    def __init__(
        self,
        service: Any,
        context: Optional[RecorderContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("Genesis 需求采集器", parent, version=RECORDER_VERSION)
        self._service = service
        self._context = resolved_context
        self._recording = False
        self._pending_export = False
        self._log_dir_valid = resolved_context.log_dir_valid
        self._log_dir_warning = False
        self._default_log_dir = resolved_context.default_log_dir
        self._log_dir = resolved_context.default_log_dir
        self._output_dir = resolved_context.default_output_dir
        self._log_editor_expanded = (not resolved_context.log_dir_valid) or (resolved_context.detected_log_count == 0)
        self._last_snapshot = RecorderSnapshot(recording=False)
        self._recorded_notes: List[RecorderNote] = []
        self._idle_monitor_message = (
            "点击「开始录制」后，切到 Genesis 正常操作一遍（手工点击或运行老脚本均可），结束后点「停止并打包」。"
        )

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(800)
        self._poll_timer.timeout.connect(self._on_poll_tick)

        self._build_layout()
        self._validate_log_dir()
        self._refresh_recording_ui(RecorderSnapshot(recording=False))
        self._refresh_theme_styles()
        self.bind_standard_shortcuts(on_cancel=self._on_close_clicked)
        self.finalize_window(560, min_w=480, auto_height=True)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        root.addWidget(self._build_recorder_header())
        root.addWidget(self._build_info_card())
        root.addWidget(self._build_monitor_card())
        root.addWidget(self._build_result_banner())
        root.addLayout(self._build_recorder_footer())

    def _build_recorder_header(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("headerCard", True)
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

        self.state_badge = QLabel("待开始", card)
        self.state_badge.setProperty("badge", "neutral")
        layout.addWidget(self.state_badge, 0, Qt.AlignVCenter)
        return card

    def _build_info_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        title = QLabel("需求说明", card)
        title.setProperty("role", "sectionTitle")
        layout.addWidget(title)

        name_row = QHBoxLayout()
        name_lbl = QLabel("功能名称", card)
        name_lbl.setProperty("role", "secondary")
        self.name_input = QLineEdit(card)
        self.name_input.setPlaceholderText("例如：加泪滴、铜皮转网格、阻焊开窗检查…")
        name_row.addWidget(name_lbl)
        name_row.addWidget(self.name_input, 1)
        layout.addLayout(name_row)

        self.desc_input = QPlainTextEdit(card)
        self.desc_input.setPlaceholderText(
            "可补充几句说明：适用什么板/什么 Step、哪些参数需要可调、期望最终效果…"
        )
        self.desc_input.setFixedHeight(64)
        layout.addWidget(self.desc_input)

        # 默认只展示自动检测状态与低调切换按钮，防止误把日志目录改成 Genesis 安装目录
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
        layout.addLayout(status_row)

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
        layout.addWidget(self.log_editor_row)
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
        self.recent_box.setTextFormat(Qt.RichText)
        self.recent_box.setWordWrap(True)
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

        self.status_label = QLabel("", self)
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

    def _on_toggle_log_editor(self) -> None:
        self._set_log_editor_expanded(not self._log_editor_expanded)

    def _fit_height_keep_width(self) -> None:
        w = max(self.width(), 560)
        if self.layout() is not None:
            self.layout().activate()
        self.resize(w, self.sizeHint().height())

    def _set_log_editor_expanded(self, expanded: bool) -> None:
        self._log_editor_expanded = expanded
        self.log_editor_row.setVisible(expanded)
        self.btn_toggle_log_dir.setText("收起" if expanded else "修改目录")
        self._fit_height_keep_width()

    def _on_reset_log_dir(self) -> None:
        if not self._default_log_dir:
            return
        self.log_dir_input.setText(self._default_log_dir)
        self.log_dir_input.setCursorPosition(0)

    def _on_browse_log_dir(self) -> None:
        start = self.log_dir_input.text().strip() or "C:/tmp"
        selected = QFileDialog.getExistingDirectory(self, "选择 Genesis 日志目录（含 log-genflex*，通常为 C:/tmp）", start)
        if selected:
            self.log_dir_input.setText(Path(selected).as_posix().rstrip("/"))
            self.log_dir_input.setCursorPosition(0)

    def _validate_log_dir(self) -> None:
        path_text = self.log_dir_input.text().strip()
        ok, message = self._service.inspect_log_dir(path_text)
        self._log_dir_valid = ok
        self._log_dir = path_text
        self._log_dir_warning = ok and any(token in message for token in ("未发现", "等待 Genesis", "疑似 Genesis"))
        self.log_hint.setText(message)
        self._refresh_log_hint_style()
        self.btn_reset_log_dir.setVisible(
            bool(self._default_log_dir) and path_text.rstrip("/") != self._default_log_dir.rstrip("/")
        )
        if (not ok or self._log_dir_warning) and not self._log_editor_expanded:
            self._set_log_editor_expanded(True)
        if not self._recording and not self._pending_export and not self._busy and self.btn_ok is not None:
            self.btn_ok.setEnabled(ok)

    def _refresh_log_hint_style(self) -> None:
        if not self._log_dir_valid:
            color = COLORS.status_danger_fg
        elif self._log_dir_warning:
            color = COLORS.status_warn_fg
        else:
            color = COLORS.status_success_fg
        self.log_hint.setStyleSheet(
            f"color: {color}; font-size: {FONTS.small_size}px; background: transparent;"
        )

    def _refresh_state_badge_style(self) -> None:
        if self._last_snapshot.recording:
            self.state_badge.setStyleSheet(
                f"background-color: {COLORS.status_danger_bg}; color: {COLORS.status_danger_fg};"
                f"border: none; border-radius: {RADII.badge}px;"
                f"padding: 3px 9px; font-family: '{FONTS.mono}', '{FONTS.ui}', monospace;"
                f"font-size: {FONTS.small_size}px; font-weight: 700;"
            )
        else:
            self.state_badge.setStyleSheet("")
            repolish(self.state_badge, badge="neutral")

    def _refresh_recent_box_style(self) -> None:
        self.recent_box.setStyleSheet(
            f"background-color: {COLORS.bg_canvas}; border: none;"
            f"border-radius: {RADII.control}px; padding: 8px 10px;"
            f"font-family: '{FONTS.mono}', '{FONTS.ui}'; font-size: {FONTS.small_size}px;"
            f"color: {COLORS.text_secondary};"
        )

    def _format_note_lines(self) -> List[str]:
        if not self._recorded_notes:
            return []
        lines: List[str] = []
        max_show = 4
        hidden = len(self._recorded_notes) - max_show
        if hidden > 0:
            lines.append(
                f'<span style="color: {COLORS.text_muted};">… 另有 {hidden} 条较早备注（打包时全部保留）</span>'
            )
        for note in self._recorded_notes[-max_show:]:
            elapsed = _format_duration(note.elapsed_seconds)
            stamp = f"{elapsed} · {note.timestamp}" if note.timestamp else elapsed
            safe_stamp = html.escape(stamp)
            safe_text = html.escape(note.text)
            lines.append(
                f'<span style="color: {COLORS.status_warn_fg}; font-weight: 700;">[备注]</span> '
                f'<span style="color: {COLORS.brand_fg};">[{safe_stamp}]</span> '
                f'<span style="color: {COLORS.text_primary};">{safe_text}</span>'
            )
        return lines

    def _refresh_monitor_box(self) -> None:
        lines: List[str] = []
        if self._last_snapshot.recording:
            if self._last_snapshot.recent_commands:
                for cmd in self._last_snapshot.recent_commands[-3:]:
                    lines.append(
                        f'<span style="color: {COLORS.text_secondary};">› {html.escape(cmd)}</span>'
                    )
            else:
                lines.append(
                    f'<span style="color: {COLORS.text_muted};">'
                    "正在监听 Genesis 后台指令… 请切换到 Genesis 演示您的操作。</span>"
                )
        else:
            lines.append(
                f'<span style="color: {COLORS.text_secondary};">'
                f"{html.escape(self._idle_monitor_message)}</span>"
            )
        lines.extend(self._format_note_lines())
        self.recent_box.setText("<br>".join(lines))

    def _refresh_theme_styles(self) -> None:
        self._refresh_log_hint_style()
        self._refresh_state_badge_style()
        self._refresh_recent_box_style()
        self._refresh_monitor_box()

    def on_theme_changed(self, _theme: str) -> None:
        self._refresh_theme_styles()

    def _refresh_recording_ui(self, snap: RecorderSnapshot) -> None:
        self._last_snapshot = snap
        note_count = max(int(snap.note_count), len(self._recorded_notes))
        self.metrics_label.setText(
            f"时长 {_format_duration(snap.elapsed_seconds)} · "
            f"有效指令 {snap.clean_command_count} 条 · 备注 {note_count} 条"
        )
        if self._pending_export:
            self.state_badge.setText("待打包")
        elif snap.recording:
            self.state_badge.setText(f"● 录制中 {_format_duration(snap.elapsed_seconds)}")
        else:
            self.state_badge.setText("待开始")
        self._refresh_state_badge_style()
        self._refresh_monitor_box()

        note_was_visible = self.note_row_widget.isVisible()
        self.note_row_widget.setVisible(bool(snap.recording))
        self.note_input.setEnabled(snap.recording and not self._busy)
        self.btn_add_note.setEnabled(snap.recording and not self._busy)
        active = snap.recording or self._pending_export
        for widget in (self.log_dir_input, self.btn_browse_log, self.btn_toggle_log_dir, self.btn_reset_log_dir):
            widget.setEnabled(not active and not self._busy)
        self.name_input.setEnabled(not self._pending_export)
        self.desc_input.setEnabled(not self._pending_export)
        self.btn_discard.setVisible(active)
        self.btn_cancel.setVisible(not active)
        if self.btn_ok is not None:
            label = "停止并打包" if snap.recording else "开始录制"
            self.btn_ok.setText("选目录重试" if self._pending_export else label)
            self.btn_ok.setEnabled((not self._busy) and (active or self._log_dir_valid))
        if note_was_visible != bool(snap.recording) and self.isVisible():
            self._fit_height_keep_width()

    def _on_primary_clicked(self) -> None:
        if self._busy:
            return
        if self._pending_export:
            selected = QFileDialog.getExistingDirectory(self, "选择需求包保存目录", self._output_dir)
            if selected:
                self._stop_and_export(selected)
        elif self._recording:
            self._stop_and_export()
        else:
            self._start_recording()

    def _start_recording(self) -> None:
        if not self._log_dir_valid:
            return
        if self._log_dir_warning:
            dlg = _LogDirWarningDialog(self, self._log_dir, self._default_log_dir)
            dlg.exec_()
            if dlg.choice == "restore":
                self._on_reset_log_dir()
                return
            if dlg.choice != "continue":
                return
        self.result_card.setVisible(False)
        try:
            self._service.start_recording(self._log_dir)
        except Exception as exc:
            self.show_error("无法开始录制", str(exc))
            return

        self._recording = True
        self._recorded_notes.clear()
        self._idle_monitor_message = (
            "点击「开始录制」后，切到 Genesis 正常操作一遍（手工点击或运行老脚本均可），结束后点「停止并打包」。"
        )
        self._poll_timer.start()
        self.status_label.setText("录制中，请在 Genesis 演示操作")
        self._refresh_recording_ui(RecorderSnapshot(recording=True))

    def _on_poll_tick(self) -> None:
        if not self._recording or self._busy:
            return
        try:
            snap = self._service.poll_snapshot()
        except Exception:
            return
        self._refresh_recording_ui(snap)

    def _on_add_note(self) -> None:
        if not self._recording or self._busy:
            return
        text = self.note_input.text().strip()
        if not text:
            return
        try:
            note = self._service.add_note(text)
        except Exception as exc:
            self.status_label.setText(f"记录备注失败：{exc}")
            return
        self._recorded_notes.append(note)
        self.note_input.clear()
        self.status_label.setText(f"已记备注 [{_format_duration(note.elapsed_seconds)}]：{note.text}")
        self._refresh_monitor_box()
        self._on_poll_tick()
        if self.isVisible():
            self._fit_height_keep_width()

    def _stop_and_export(self, output_dir: str = "") -> None:
        self._poll_timer.stop()
        self._busy = True
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(False)
            self.btn_ok.setText("打包中…")
        self.btn_discard.setEnabled(False)
        self.status_label.setText("正在整理指令流并生成压缩包…")
        QApplication.processEvents()

        try:
            result = self._service.stop_and_export(
                RecorderExportRequest(
                    feature_name=self.name_input.text().strip(),
                    description=self.desc_input.toPlainText().strip(),
                    output_dir=output_dir or self._output_dir,
                    log_dir=self._log_dir,
                )
            )
        except Exception as exc:
            result = RecorderExportResult(ok=False, message=str(exc))

        self._busy = False
        self._recording = False
        self._pending_export = not result.ok
        self.btn_discard.setEnabled(True)
        if result.ok:
            self._idle_monitor_message = (
                f"已完成打包：共采集 {result.clean_command_count} 条核心指令、{result.note_count} 条时间轴备注。"
            )
        else:
            self._idle_monitor_message = "录制已停止，选择保存目录重试打包，或放弃本次记录。"
        self._refresh_recording_ui(RecorderSnapshot(recording=False))

        if not result.ok:
            self.status_label.setText("打包失败")
            self.show_error("打包失败", result.message or "导出需求采集包失败。")
            return

        self.status_label.setText(
            f"采集完成：共 {result.clean_command_count} 条核心指令，{result.note_count} 条备注"
        )
        self.show_result_banner(
            f"已生成需求包（有效指令 {result.clean_command_count} 条）：{Path(result.zip_path).name}\n"
            "点击右侧「打开目录」即可直接把压缩包发给工程开发人员。",
            result.zip_path or result.output_dir,
        )
        self._fit_height_keep_width()

    def _on_discard(self) -> None:
        if self._busy or not (self._recording or self._pending_export):
            return
        if not show_confirm_dialog(
            self,
            "放弃本次录制",
            "确定放弃本次尚未导出的记录吗？",
            confirm_text="确认放弃",
            cancel_text="继续保留",
            tone="warn",
        ):
            return
        self._poll_timer.stop()
        try:
            self._service.cancel_recording()
        except Exception as exc:
            self.show_error("无法放弃录制", str(exc))
            return
        self._recording = False
        self._pending_export = False
        self._recorded_notes.clear()
        self.status_label.setText("已放弃本次录制")
        self._idle_monitor_message = "已放弃本次录制，可随时重新点击「开始录制」。"
        self._refresh_recording_ui(RecorderSnapshot(recording=False))

    def _on_close_clicked(self) -> None:
        self._on_cancel()

    def closeEvent(self, event) -> None:
        if self._busy or self._pending_tasks > 0:
            super().closeEvent(event)
            return
        if self._recording or self._pending_export:
            if not show_confirm_dialog(
                self,
                "放弃本次录制",
                "直接关闭将放弃尚未导出的记录，确定关闭吗？",
                confirm_text="放弃并关闭",
                cancel_text="继续保留",
                tone="warn",
            ):
                event.ignore()
                return
            self._poll_timer.stop()
            try:
                self._service.cancel_recording()
            except Exception as exc:
                self.show_error("无法放弃录制", str(exc))
                event.ignore()
                return
            self._recording = False
            self._pending_export = False
        super().closeEvent(event)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewRecorderService

        RecorderWindow(_PreviewRecorderService()).show_modal()
