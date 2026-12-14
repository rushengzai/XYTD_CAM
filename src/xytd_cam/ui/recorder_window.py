"""Genesis 需求采集器前端窗体（免安装绿色工具，浅色工作台风 + 实时计数 + 时间轴备注）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QFileDialog, QFrame, QLineEdit, QMessageBox, QPlainTextEdit, QSizePolicy, QWidget

from .base_dialog import BaseToolDialog, form_row, hbox, make_btn, make_card, make_custom_header, make_label, repolish, vbox
from .contracts import RecorderContext, RecorderExportRequest, RecorderExportResult, RecorderSnapshot
from .tokens import RECORDER_VERSION, SPACING
from .window_utils import ensure_qt_app, set_window_topmost


def _format_duration(seconds: int) -> str:
    mins, rem = divmod(max(0, int(seconds)), 60)
    hours, mins = divmod(mins, 60)
    return f"{hours:02d}:{mins:02d}:{rem:02d}" if hours > 0 else f"{mins:02d}:{rem:02d}"


class RecorderWindow(BaseToolDialog):
    def __init__(self, service: Any, context: Optional[RecorderContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("Genesis 需求采集器", parent, version=RECORDER_VERSION)
        self._service, self._context = service, context
        self._recording, self._log_dir_valid, self._log_dir_warning = False, context.log_dir_valid, False
        self._default_log_dir = self._log_dir = context.default_log_dir
        self._output_dir = context.default_output_dir
        self._log_editor_expanded = (not context.log_dir_valid) or (context.detected_log_count == 0)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(800)
        self._poll_timer.timeout.connect(self._on_poll_tick)

        footer = self._build_footer("开始录制", on_ok=self._on_primary_clicked, on_cancel=self._on_close_clicked)
        self.btn_discard = make_btn("放弃本次", self, variant="ghost", clicked=self._on_discard)
        self.btn_discard.setVisible(False)
        footer.insertWidget(2, self.btn_discard)
        self.state_badge = make_label("待开始", self, badge="neutral")
        self.btn_pin = make_btn("置顶", self, variant="pin", checkable=True, tooltip="录制期间建议保持置顶，方便随时暂停或记备注")
        self.btn_pin.toggled.connect(self._on_toggle_pin)
        vbox(
            make_custom_header(self, "Genesis 需求采集器", f"{RECORDER_VERSION} · 录制并生成需求包", (self.state_badge, 0, Qt.AlignVCenter), (self.btn_pin, 0, Qt.AlignVCenter)),
            self._build_info_card(), self._build_monitor_card(), self._build_result_banner(), footer, spacing=SPACING.md, margins=SPACING.md, parent=self,
        )
        self._validate_log_dir()
        self._refresh_recording_ui(RecorderSnapshot(recording=False))
        self.bind_standard_shortcuts(on_cancel=self._on_close_clicked)
        self.finalize_window(560, min_w=480, auto_height=True)

    def _build_info_card(self) -> QFrame:
        card, lay = make_card(self)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.name_input = QLineEdit(card)
        self.name_input.setPlaceholderText("例如：加泪滴、铜皮转网格、阻焊开窗检查…")
        self.desc_input = QPlainTextEdit(card)
        self.desc_input.setPlaceholderText("可补充几句说明：适用什么板/什么 Step、哪些参数需要可调、期望最终效果…")
        self.desc_input.setFixedHeight(64)
        self.log_hint = make_label("", card, role="secondary", wrap=True)
        self.btn_toggle_log_dir = make_btn("收起" if self._log_editor_expanded else "修改目录", card, variant="ghost",
                                           tooltip="默认会自动识别 C:/tmp 下的 Genesis 日志，通常无需修改",
                                           clicked=lambda: self._set_log_editor_expanded(not self._log_editor_expanded))
        self.log_editor_row = QWidget(card)
        self.log_dir_input = QLineEdit(self._log_dir, self.log_editor_row)
        self.log_dir_input.setCursorPosition(0)
        self.log_dir_input.setToolTip("请选择存放 log-genflex* 的临时日志目录（通常为 C:/tmp，不是 C:/genesis）")
        self.log_dir_input.textChanged.connect(self._validate_log_dir)
        self.btn_browse_log = make_btn("浏览…", self.log_editor_row, variant="ghost", clicked=self._on_browse_log_dir)
        self.btn_reset_log_dir = make_btn("恢复默认", self.log_editor_row, variant="ghost", clicked=self._on_reset_log_dir)
        prow = form_row(self.log_editor_row, "日志目录", self.log_dir_input, self.btn_browse_log, self.btn_reset_log_dir, spacing=6, stretches=(1, 0, 0))
        prow.setContentsMargins(0, 0, 0, 0)
        self.log_editor_row.setLayout(prow)
        self.log_editor_row.setVisible(self._log_editor_expanded)
        for it in (make_label("需求说明", card, role="sectionTitle"), form_row(card, "功能名称", self.name_input), self.desc_input,
                   hbox((self.log_hint, 1), (self.btn_toggle_log_dir, 0, Qt.AlignTop), spacing=6), self.log_editor_row):
            (lay.addLayout if hasattr(it, "addWidget") else lay.addWidget)(it)
        return card

    def _build_monitor_card(self) -> QFrame:
        card, lay = make_card(self)
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.metrics_label = make_label("时长 00:00 · 有效指令 0 条 · 备注 0 条", card, badge="monoNeutral")
        rbox, rlay = make_card(card, margin=SPACING.sm, spacing=0, prop="ruleBox")
        self.recent_box = make_label("点击「开始录制」后，切到 Genesis 正常操作一遍（手工点击或运行老脚本均可），结束后点「停止并打包」。", rbox, role="monoSmall", wrap=True)
        self.recent_box.setMinimumHeight(44)
        self.recent_box.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        rlay.addWidget(self.recent_box)
        self.note_input = QLineEdit(card)
        self.note_input.setPlaceholderText("录制中可随时输入关键说明，按回车钉到当前时间轴…")
        self.note_input.returnPressed.connect(self._on_add_note)
        self.btn_add_note = make_btn("记一笔", card, clicked=self._on_add_note)
        lay.addLayout(hbox(make_label("实时采集监控", card, role="sectionTitle"), None, (self.metrics_label, 0, Qt.AlignVCenter)))
        lay.addWidget(rbox)
        lay.addLayout(hbox((self.note_input, 1), self.btn_add_note, spacing=6))
        return card

    _fit_height_keep_width = lambda self: self.fit_height(560)
    _set_log_editor_expanded = lambda self, expanded: (setattr(self, "_log_editor_expanded", expanded), self.log_editor_row.setVisible(expanded), self.btn_toggle_log_dir.setText("收起" if expanded else "修改目录"), self._fit_height_keep_width())
    _on_reset_log_dir = lambda self: self._default_log_dir and (self.log_dir_input.setText(self._default_log_dir), self.log_dir_input.setCursorPosition(0))

    def _on_browse_log_dir(self) -> None:
        sel = QFileDialog.getExistingDirectory(self, "选择 Genesis 日志目录（含 log-genflex*，通常为 C:/tmp）", self.log_dir_input.text().strip() or "C:/tmp")
        sel and (self.log_dir_input.setText(Path(sel).as_posix().rstrip("/")), self.log_dir_input.setCursorPosition(0))

    def _validate_log_dir(self) -> None:
        path = self.log_dir_input.text().strip()
        ok, msg = self._service.inspect_log_dir(path)
        self._log_dir_valid, self._log_dir = ok, path
        self._log_dir_warning = ok and any(k in msg for k in ("未发现", "等待 Genesis", "疑似 Genesis"))
        self.log_hint.setText(msg)
        repolish(self.log_hint, bannerTone="danger" if not ok else ("warn" if self._log_dir_warning else "success"))
        self.btn_reset_log_dir.setVisible(bool(self._default_log_dir) and path.rstrip("/") != self._default_log_dir.rstrip("/"))
        if (not ok or self._log_dir_warning) and not self._log_editor_expanded:
            self._set_log_editor_expanded(True)
        if not self._recording and not self._busy and self.btn_ok is not None:
            self.btn_ok.setEnabled(ok)

    def _refresh_recording_ui(self, snap: RecorderSnapshot) -> None:
        self.metrics_label.setText(f"时长 {_format_duration(snap.elapsed_seconds)} · 有效指令 {snap.clean_command_count} 条 · 备注 {snap.note_count} 条")
        self.state_badge.setText(f"● 录制中 {_format_duration(snap.elapsed_seconds)}" if snap.recording else "待开始")
        repolish(self.state_badge, badge="danger" if snap.recording else "neutral")
        if snap.recording:
            self.recent_box.setText("\n".join(f"› {c}" for c in snap.recent_commands[-3:]) if snap.recent_commands else "正在监听 Genesis 后台指令… 请切换到 Genesis 演示您的操作。")
        for w in (self.note_input, self.btn_add_note):
            w.setEnabled(snap.recording and not self._busy)
        for w in (self.log_dir_input, self.btn_browse_log, self.btn_toggle_log_dir, self.btn_reset_log_dir):
            w.setEnabled((not snap.recording) and (not self._busy))
        self.btn_discard.setVisible(snap.recording)
        self.btn_cancel.setVisible(not snap.recording)
        if self.btn_ok is not None:
            self.btn_ok.setText("停止并打包" if snap.recording else "开始录制")
            self.btn_ok.setEnabled((not self._busy) and (snap.recording or self._log_dir_valid))

    _on_primary_clicked = lambda self: (not self._busy) and (self._stop_and_export if self._recording else self._start_recording)()

    def _start_recording(self) -> None:
        if not self._log_dir_valid:
            return
        if self._log_dir_warning:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("当前目录未发现 Genesis 日志")
            box.setText(f"当前目录（{self._log_dir}）未检测到 log-genflex* 日志文件。\n\nGenesis 实时日志通常位于 C:/tmp（不是 C:/genesis 安装目录）。\n如果目录选错，录制结束后将采集不到任何操作指令。")
            btn_restore = box.addButton(f"恢复默认（{self._default_log_dir}）", QMessageBox.AcceptRole) if (self._default_log_dir and self._log_dir.rstrip("/") != self._default_log_dir.rstrip("/")) else None
            btn_cont = box.addButton("仍然监听此目录", QMessageBox.DestructiveRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.exec_()
            if btn_restore is not None and box.clickedButton() == btn_restore:
                self._on_reset_log_dir()
                return
            if box.clickedButton() != btn_cont:
                return
        self.result_card.setVisible(False)
        try:
            self._service.start_recording(self._log_dir)
        except Exception as exc:
            self.show_error("无法开始录制", str(exc))
            return
        self._recording = True
        if not self._pinned:
            self.btn_pin.setChecked(True)
            set_window_topmost(self, True)
        self._poll_timer.start()
        self.status_label.setText("录制中，请在 Genesis 演示操作")
        self._refresh_recording_ui(RecorderSnapshot(recording=True))

    def _on_poll_tick(self) -> None:
        if self._recording and not self._busy:
            try:
                self._refresh_recording_ui(self._service.poll_snapshot())
            except Exception:
                pass

    def _on_add_note(self) -> None:
        text = self.note_input.text().strip()
        if not (self._recording and not self._busy and text):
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
        self.set_busy_footer(True, "开始录制", "打包中…", False, "正在整理指令流并生成压缩包…", self.btn_discard)
        try:
            res = self._service.stop_and_export(RecorderExportRequest(
                feature_name=self.name_input.text().strip(), description=self.desc_input.toPlainText().strip(),
                output_dir=self._output_dir, log_dir=self._log_dir,
            ))
        except Exception as exc:
            res = RecorderExportResult(ok=False, message=str(exc))
        self._busy = self._recording = False
        self.btn_discard.setEnabled(True)
        self._refresh_recording_ui(RecorderSnapshot(recording=False))
        if not res.ok:
            self.status_label.setText("打包失败")
            self.show_error("打包失败", res.message or "导出需求采集包失败。")
            return
        self.status_label.setText(f"采集完成：共 {res.clean_command_count} 条核心指令，{res.note_count} 条备注")
        self.show_result_banner(f"已生成需求包（有效指令 {res.clean_command_count} 条）：{Path(res.zip_path).name}\n点击右侧「打开目录」即可直接把压缩包发给工程开发人员。", res.zip_path or res.output_dir)
        self._fit_height_keep_width()

    def _abort_recording(self) -> None:
        self._poll_timer.stop()
        try:
            self._service.cancel_recording()
        except Exception:
            pass
        self._recording = False

    def _on_discard(self) -> None:
        if self._recording and not self._busy and QMessageBox.question(self, "放弃本次录制", "确定放弃当前正在录制的记录吗？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self._abort_recording()
            self.status_label.setText("已放弃本次录制")
            self.recent_box.setText("已放弃本次录制，可随时重新点击「开始录制」。")
            self._refresh_recording_ui(RecorderSnapshot(recording=False))

    def _on_close_clicked(self) -> None:
        if self._recording:
            if QMessageBox.question(self, "正在录制中", "当前正在录制操作，直接关闭将放弃本次记录，确定关闭吗？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            self._abort_recording()
        self._on_cancel()

    closeEvent = lambda self, event: (self._recording and self._abort_recording(), super(RecorderWindow, self).closeEvent(event))[1]
