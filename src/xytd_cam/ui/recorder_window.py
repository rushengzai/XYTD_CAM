"""Genesis 需求采集器前端窗体（免安装绿色工具，护眼松绿双主题 + 实时计数 + 时间轴备注）。"""

from __future__ import annotations

import html
import os
import re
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
from .compact_tool_body import StandaloneWindowFit
from .contracts import (
    RecorderContext,
    RecorderExportRequest,
    RecorderExportResult,
    RecorderNote,
    RecorderSnapshot,
)
from .tokens import COLORS, RADII, RECORDER_VERSION, SPACING
from .window_utils import apply_win10_window_chrome, ensure_qt_app, load_logo_pixmap, render_vector_pixmap

from .recorder_layout import _format_duration, _LogDirWarningDialog, _RecorderLayout


__all__ = [
    "RecorderContext",
    "RecorderExportRequest",
    "RecorderExportResult",
    "RecorderNote",
    "RecorderSnapshot",
    "RecorderWindow",
]


def _wrappable_text(text: str) -> str:
    """仅给显示文本添加可选断点，目录、指令和备注保留原文。"""
    fields = re.sub(r"(?<=[,=/\\])(?=[!-~])", "\u200b", text)
    return re.sub(r"([!-~]{24})(?=[!-~])", r"\1" + "\u200b", fields)


def _monitor_html(text: str) -> str:
    return html.escape(_wrappable_text(text))


class RecorderWindow(_RecorderLayout, BaseToolDialog):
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
        self._fit_dynamic_content()
        self._window_fit = StandaloneWindowFit(self, self._result_reveal)

    def _on_toggle_log_editor(self) -> None:
        self._set_log_editor_expanded(not self._log_editor_expanded)

    def _fit_height_keep_width(self) -> None:
        if self.layout() is not None:
            self.layout().activate()
        content_height = getattr(self, "_content_height", None)
        if content_height is not None:
            content_height.sync(self)

    def _set_log_editor_expanded(self, expanded: bool) -> None:
        self._log_editor_expanded = expanded
        self.log_editor_row.setVisible(expanded)
        self.btn_toggle_log_dir.setText("收起" if expanded else "修改目录")
        self._fit_height_keep_width()
        if expanded and self.isVisible():
            self._window_fit.reveal(self.log_editor_row)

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
        self.log_hint.setText(_wrappable_text(message))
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
        self.log_hint.setStyleSheet(f"color: {color}; background: transparent;")

    def _refresh_state_badge_style(self) -> None:
        if self._last_snapshot.recording:
            bg, fg, dot, weight = COLORS.status_danger_bg, COLORS.status_danger_fg, COLORS.status_danger_fg, 700
        elif self._pending_export:
            bg, fg, dot, weight = COLORS.status_warn_bg, COLORS.status_warn_fg, COLORS.status_warn_fg, 600
        else:
            bg, fg, dot, weight = COLORS.bg_subtle, COLORS.text_secondary, COLORS.text_muted, 600
        self.state_pill.setStyleSheet(
            f"QFrame#recorderStatePill {{ background-color: {bg}; border: none; border-radius: {RADII.badge}px; }}"
        )
        self.state_badge.setStyleSheet(f"color: {fg}; font-weight: {weight}; background: transparent; border: none;")
        self.state_dot.set_color(dot)

    def _refresh_recent_box_style(self) -> None:
        self.recent_box.setStyleSheet(
            f"background-color: {COLORS.bg_canvas}; border: none;"
            f"border-radius: {RADII.control}px; padding: 8px 10px;"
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
            safe_text = _monitor_html(note.text)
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
                        f'<span style="color: {COLORS.text_secondary};">&gt; {_monitor_html(cmd)}</span>'
                    )
            else:
                lines.append(
                    f'<span style="color: {COLORS.text_secondary};">'
                    "正在监听 Genesis 后台指令… 请切换到 Genesis 演示您的操作。</span>"
                )
        else:
            lines.append(
                f'<span style="color: {COLORS.text_secondary};">'
                f"{html.escape(self._idle_monitor_message)}</span>"
            )
        lines.extend(self._format_note_lines())
        markup = "<br>".join(lines)
        if markup != self.recent_box.text():
            # 用户在看较早的记录时保留当前位置。只跟随原本完整可见的备注输入行。
            row = self.note_row_widget
            follow = row.isVisible() and row.visibleRegion().boundingRect().contains(row.rect())
            self.recent_box.setText(markup)
            if follow:
                self._window_fit.reveal(row)

    def _refresh_theme_styles(self) -> None:
        self._refresh_log_hint_style()
        self._refresh_state_badge_style()
        self._refresh_recent_box_style()
        self._refresh_monitor_box()

    def on_theme_changed(self, _theme: str) -> None:
        self._refresh_theme_styles()

    def _refresh_recording_ui(self, snap: RecorderSnapshot) -> None:
        was_recording = self._last_snapshot.recording
        self._last_snapshot = snap
        note_count = max(int(snap.note_count), len(self._recorded_notes))
        self.metrics_label.setText(
            f"时长 {_format_duration(snap.elapsed_seconds)} · "
            f"有效指令 {snap.clean_command_count} 条 · 备注 {note_count} 条"
        )
        if self._pending_export:
            self.state_badge.setText("待打包")
        elif snap.recording:
            self.state_badge.setText(f"录制中 {_format_duration(snap.elapsed_seconds)}")
        else:
            self.state_badge.setText("待开始")
        self._refresh_state_badge_style()
        if snap.recording and not was_recording:
            self.state_dot.trigger_pulse()
        elif not snap.recording:
            self.state_dot.stop_pulse()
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
        self.hide_result_banner()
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
        self._window_fit.reveal(self.note_row_widget)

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
            self._window_fit.reveal(self.note_row_widget)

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
