"""Genesis 需求采集器前端窗体（免安装绿色工具，浅色工作台风 + 实时计数 + 时间轴备注）。"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog
from .contracts import (
    RecorderContext,
    RecorderExportRequest,
    RecorderExportResult,
    RecorderNote,
    RecorderServiceProtocol,
    RecorderSnapshot,
)
from .tokens import BRAND_NAME, COLORS, FONTS, RADII, RECORDER_VERSION, SPACING
from .window_utils import bring_to_front, ensure_qt_app, load_logo_pixmap, set_window_topmost

__all__ = [
    "RecorderContext",
    "RecorderExportRequest",
    "RecorderExportResult",
    "RecorderNote",
    "RecorderServiceProtocol",
    "RecorderSnapshot",
    "RecorderWindow",
    "_PreviewRecorderService",
]


def _format_duration(seconds: int) -> str:
    sec = max(0, int(seconds))
    mins, rem = divmod(sec, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours:02d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


class _RecorderDialog(BaseToolDialog):
    """Genesis 操作与需求采集向导：点开始 → 演示操作 → 点停止并打包。"""

    def __init__(
        self,
        service: RecorderServiceProtocol,
        context: RecorderContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("Genesis 需求采集器", parent, version=RECORDER_VERSION)
        self._service = service
        self._context = context
        self._recording = False
        self._log_dir_valid = context.log_dir_valid
        self._log_dir_warning = False
        self._default_log_dir = context.default_log_dir
        self._log_dir = context.default_log_dir
        self._output_dir = context.default_output_dir
        self._log_editor_expanded = (not context.log_dir_valid) or (context.detected_log_count == 0)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(800)
        self._poll_timer.timeout.connect(self._on_poll_tick)

        self._build_layout()
        self._validate_log_dir()
        self._refresh_recording_ui(RecorderSnapshot(recording=False))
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
        card.setProperty("card", True)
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
        sub = QLabel(f"{BRAND_NAME} · {RECORDER_VERSION} · 演示一遍自动生成需求包", card)
        sub.setProperty("role", "muted")
        col.addWidget(title)
        col.addWidget(sub)
        layout.addLayout(col)
        layout.addStretch(1)

        self.state_badge = QLabel("待开始", card)
        self.state_badge.setProperty("badge", "neutral")
        layout.addWidget(self.state_badge, 0, Qt.AlignVCenter)

        self.btn_pin = QPushButton("置顶", card)
        self.btn_pin.setProperty("variant", "pin")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setChecked(False)
        self.btn_pin.setToolTip("录制期间建议保持置顶，方便随时暂停或记备注")
        self.btn_pin.toggled.connect(self._on_toggle_pin)
        layout.addWidget(self.btn_pin, 0, Qt.AlignVCenter)
        return card

    def _build_info_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        title = QLabel("需求说明（选填，随时可修改）", card)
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
        self.desc_input.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {COLORS.bg_surface}; border: 1px solid {COLORS.border};"
            f"border-radius: {RADII.control}px; padding: 6px 8px; color: {COLORS.text_primary}; }}"
            f"QPlainTextEdit:focus {{ border-color: {COLORS.brand_primary}; }}"
        )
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
        self.metrics_label.setProperty("badge", "neutral")
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.metrics_label, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.recent_box = QLabel(
            "点击「开始录制」后，切到 Genesis 正常操作一遍（手工点击或运行老脚本均可），结束后点「停止并打包」。",
            card,
        )
        self.recent_box.setWordWrap(True)
        self.recent_box.setMinimumHeight(56)
        self.recent_box.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.recent_box.setStyleSheet(
            f"background-color: {COLORS.bg_canvas}; border: 1px solid {COLORS.border};"
            f"border-radius: {RADII.control}px; padding: 8px 10px;"
            f"font-family: '{FONTS.mono}', '{FONTS.ui}'; font-size: {FONTS.small_size}px;"
            f"color: {COLORS.text_secondary};"
        )
        layout.addWidget(self.recent_box)

        # 录制中打时间轴备注
        note_row = QHBoxLayout()
        note_row.setSpacing(6)
        self.note_input = QLineEdit(card)
        self.note_input.setPlaceholderText("录制中可随时输入关键说明，按回车钉到当前时间轴…")
        self.note_input.returnPressed.connect(self._on_add_note)
        self.btn_add_note = QPushButton("记一笔", card)
        self.btn_add_note.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_add_note.clicked.connect(self._on_add_note)
        note_row.addWidget(self.note_input, 1)
        note_row.addWidget(self.btn_add_note)
        layout.addLayout(note_row)
        return card

    def _build_recorder_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)

        self.status_label = QLabel("就绪", self)
        self.status_label.setProperty("role", "secondary")
        footer.addWidget(self.status_label)
        footer.addStretch(1)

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

    def _set_log_editor_expanded(self, expanded: bool) -> None:
        self._log_editor_expanded = expanded
        self.log_editor_row.setVisible(expanded)
        self.btn_toggle_log_dir.setText("收起" if expanded else "修改目录")
        self.adjustSize()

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
        if not ok:
            color = COLORS.status_danger_fg
        elif self._log_dir_warning:
            color = COLORS.status_warn_fg
        else:
            color = COLORS.status_success_fg
        self.log_hint.setStyleSheet(f"color: {color}; font-size: {FONTS.small_size}px;")
        self.btn_reset_log_dir.setVisible(
            bool(self._default_log_dir) and path_text.rstrip("/") != self._default_log_dir.rstrip("/")
        )
        if (not ok or self._log_dir_warning) and not self._log_editor_expanded:
            self._set_log_editor_expanded(True)
        if not self._recording and not self._busy and self.btn_ok is not None:
            self.btn_ok.setEnabled(ok)

    def _refresh_recording_ui(self, snap: RecorderSnapshot) -> None:
        self.metrics_label.setText(
            f"时长 {_format_duration(snap.elapsed_seconds)} · "
            f"有效指令 {snap.clean_command_count} 条 · 备注 {snap.note_count} 条"
        )
        if snap.recording:
            self.state_badge.setText(f"● 录制中 {_format_duration(snap.elapsed_seconds)}")
            self.state_badge.setStyleSheet(
                f"background-color: {COLORS.status_danger_bg}; color: {COLORS.status_danger_fg};"
                f"border: 1px solid #FECACA; border-radius: {RADII.badge}px;"
                f"padding: 3px 8px; font-size: {FONTS.small_size}px; font-weight: 700;"
            )
            if snap.recent_commands:
                lines = [f"› {cmd}" for cmd in snap.recent_commands[-3:]]
                self.recent_box.setText("\n".join(lines))
            else:
                self.recent_box.setText("正在监听 Genesis 后台指令… 请切换到 Genesis 演示您的操作。")
        else:
            self.state_badge.setText("待开始")
            self.state_badge.setStyleSheet("")
            self.state_badge.setProperty("badge", "neutral")
            self.state_badge.style().unpolish(self.state_badge)
            self.state_badge.style().polish(self.state_badge)

        self.note_input.setEnabled(snap.recording and not self._busy)
        self.btn_add_note.setEnabled(snap.recording and not self._busy)
        self.log_dir_input.setEnabled((not snap.recording) and (not self._busy))
        self.btn_browse_log.setEnabled((not snap.recording) and (not self._busy))
        self.btn_toggle_log_dir.setEnabled((not snap.recording) and (not self._busy))
        self.btn_reset_log_dir.setEnabled((not snap.recording) and (not self._busy))
        self.btn_discard.setVisible(snap.recording)
        self.btn_cancel.setVisible(not snap.recording)
        if self.btn_ok is not None:
            self.btn_ok.setText("停止并打包" if snap.recording else "开始录制")
            self.btn_ok.setEnabled((not self._busy) and (snap.recording or self._log_dir_valid))

    def _on_primary_clicked(self) -> None:
        if self._busy:
            return
        if not self._recording:
            self._start_recording()
        else:
            self._stop_and_export()

    def _start_recording(self) -> None:
        if not self._log_dir_valid:
            return
        if self._log_dir_warning:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("当前目录未发现 Genesis 日志")
            box.setText(
                f"当前目录（{self._log_dir}）未检测到 log-genflex* 日志文件。\n\n"
                "Genesis 实时日志通常位于 C:/tmp（不是 C:/genesis 安装目录）。\n"
                "如果目录选错，录制结束后将采集不到任何操作指令。"
            )
            btn_restore = None
            if self._default_log_dir and self._log_dir.rstrip("/") != self._default_log_dir.rstrip("/"):
                btn_restore = box.addButton(f"恢复默认（{self._default_log_dir}）", QMessageBox.AcceptRole)
            btn_continue = box.addButton("仍然监听此目录", QMessageBox.DestructiveRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.exec_()
            clicked = box.clickedButton()
            if btn_restore is not None and clicked == btn_restore:
                self._on_reset_log_dir()
                return
            if clicked != btn_continue:
                return
        self.result_card.setVisible(False)
        try:
            self._service.start_recording(self._log_dir)
        except Exception as exc:
            QMessageBox.critical(self, "无法开始录制", str(exc))
            return

        self._recording = True
        if not self._pinned:
            self.btn_pin.setChecked(True)
            set_window_topmost(self, True)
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
        self.note_input.clear()
        self.status_label.setText(f"已记备注 [{_format_duration(note.elapsed_seconds)}]：{note.text}")
        self._on_poll_tick()

    def _stop_and_export(self) -> None:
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
                    output_dir=self._output_dir,
                    log_dir=self._log_dir,
                )
            )
        except Exception as exc:
            result = RecorderExportResult(ok=False, message=str(exc))

        self._busy = False
        self._recording = False
        self.btn_discard.setEnabled(True)
        self._refresh_recording_ui(RecorderSnapshot(recording=False))

        if not result.ok:
            self.status_label.setText("打包失败")
            QMessageBox.critical(self, "打包失败", result.message or "导出需求采集包失败。")
            return

        self.status_label.setText(
            f"采集完成：共 {result.clean_command_count} 条核心指令，{result.note_count} 条备注"
        )
        self.show_result_banner(
            f"已生成需求包（有效指令 {result.clean_command_count} 条）：{Path(result.zip_path).name}\n"
            "点击右侧「打开目录」即可直接把压缩包发给工程开发人员。",
            result.zip_path or result.output_dir,
        )
        self.adjustSize()

    def _on_discard(self) -> None:
        if not self._recording or self._busy:
            return
        ans = QMessageBox.question(
            self,
            "放弃本次录制",
            "确定放弃当前正在录制的记录吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        self._poll_timer.stop()
        try:
            self._service.cancel_recording()
        except Exception:
            pass
        self._recording = False
        self.status_label.setText("已放弃本次录制")
        self.recent_box.setText("已放弃本次录制，可随时重新点击「开始录制」。")
        self._refresh_recording_ui(RecorderSnapshot(recording=False))

    def _on_close_clicked(self) -> None:
        if self._recording:
            ans = QMessageBox.question(
                self,
                "正在录制中",
                "当前正在录制操作，直接关闭将放弃本次记录，确定关闭吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return
            self._poll_timer.stop()
            try:
                self._service.cancel_recording()
            except Exception:
                pass
            self._recording = False
        self._on_cancel()

    def closeEvent(self, event) -> None:
        if self._recording:
            self._poll_timer.stop()
            try:
                self._service.cancel_recording()
            except Exception:
                pass
            self._recording = False
        super().closeEvent(event)


class RecorderWindow:
    """Genesis 需求采集器窗体封装。"""

    def __init__(
        self,
        service: RecorderServiceProtocol,
        context: Optional[RecorderContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _RecorderDialog(self._service, self._context, parent=parent)

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewRecorderService:
    """无 Genesis 环境下的需求采集器离线预览服务。"""

    def __init__(self) -> None:
        self._started_at: float = 0.0
        self._notes: List[RecorderNote] = []

    def load_context(self) -> RecorderContext:
        desktop = (Path.home() / "Desktop").as_posix()
        return RecorderContext(
            default_log_dir="C:/tmp",
            default_output_dir=desktop,
            detected_log_count=2,
            log_dir_valid=True,
            status_message="预览模式 · 已检测到 2 份 Genesis 日志",
        )

    def inspect_log_dir(self, log_dir: str) -> Tuple[bool, str]:
        if not log_dir:
            return False, "请指定 Genesis 日志目录（默认 C:/tmp）。"
        return True, f"已就绪：监听 {log_dir}/log-genflex*"

    def start_recording(self, log_dir: str) -> None:
        self._started_at = time.monotonic()
        self._notes = []

    def poll_snapshot(self) -> RecorderSnapshot:
        elapsed = int(time.monotonic() - self._started_at) if self._started_at else 0
        cmds = (
            "open_entity,job=2s43462a0,type=step,name=edit,iconic=no",
            "affected_layer,name=gtl,mode=single,affected=yes",
            "dfm_teardrop,min_pad=0.3,length=0.5",
        )
        return RecorderSnapshot(
            recording=bool(self._started_at),
            elapsed_seconds=elapsed,
            command_count=elapsed + 5,
            clean_command_count=min(elapsed + 3, 18),
            note_count=len(self._notes),
            active_jobs=("2s43462a0",),
            recent_commands=cmds,
        )

    def add_note(self, text: str) -> RecorderNote:
        elapsed = int(time.monotonic() - self._started_at) if self._started_at else 0
        note = RecorderNote("15:40:00", elapsed, text)
        self._notes.append(note)
        return note

    def stop_and_export(self, request: RecorderExportRequest) -> RecorderExportResult:
        self._started_at = 0.0
        name = request.feature_name or "未命名需求"
        zip_path = f"{request.output_dir.rstrip('/')}/需求采集_{name}_20261207_154000.zip"
        return RecorderExportResult(
            ok=True,
            zip_path=zip_path,
            output_dir=request.output_dir,
            command_count=12,
            clean_command_count=8,
            note_count=len(self._notes),
            jobs=("2s43462a0",),
            steps=("edit",),
            message="预览导出完成",
        )

    def cancel_recording(self) -> None:
        self._started_at = 0.0
        self._notes = []


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        RecorderWindow(_PreviewRecorderService()).show()
