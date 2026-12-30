"""多个工单同时打开时，启动前明确本次工具的目标页。"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QFormLayout, QFrame, QLabel, QSizePolicy, QVBoxLayout

from xytd_cam.core.rpc_bridge import RpcServiceProxy
from ..widgets.base_dialog import BaseToolDialog
from xytd_cam.contracts import DockLaunchResult
from .tool_skeleton_dialog import FENGBIAN_TOOLS
from ..theme.tokens import SPACING

JobOptions = tuple[tuple[str, tuple[str, ...]], ...]


class JobPickerDialog(BaseToolDialog):
    def __init__(self, parent, tool, options: JobOptions):
        locking = tool is None
        caption = "切换 / 锁定工作目标" if locking else f"选择工单 · {tool.name}"
        super().__init__(caption, parent)
        self._options = options
        self.target = None
        self.setWindowModality(Qt.ApplicationModal)
        root = QVBoxLayout(self)
        root.setContentsMargins(*(SPACING.md,) * 4)
        root.setSpacing(SPACING.md)
        title = QLabel(caption if locking else f"选择「{tool.name}」的目标页", self)
        title.setProperty("role", "pageTitle")
        root.addWidget(title)

        card = QFrame(self)
        card.setProperty("card", True)
        form = QFormLayout(card)
        form.setContentsMargins(*(SPACING.md,) * 4)
        form.setSpacing(SPACING.sm)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.job_combo = QComboBox(card)
        self.step_combo = QComboBox(card)
        for combo, label in ((self.job_combo, "料号"), (self.step_combo, "Step")):
            combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            combo.setAccessibleName(label)
            combo.setPlaceholderText(f"请选择{label}")
            form.addRow(label, combo)
        self.job_combo.addItems([name for name, _ in options])
        self.job_combo.setCurrentIndex(-1)
        self.step_combo.setEnabled(False)
        root.addWidget(card)

        if locking:
            lock_note = "锁定只对本次工作台会话中新打开的工具生效。"
            hint = "已打开的工具保留原目标。选区操作仍须切回目标编辑页。"
            ok, cancel, on_cancel = "锁定目标", "恢复自动跟随", self.accept
        else:
            direct = tool.tool_id in (*FENGBIAN_TOOLS, "select_pad")
            lock_note = "本窗口使用所选料号。点击「刷新」可同步 Genesis 当前活动页。"
            hint = ("请先切到所选 Step 的编辑页，确认后将核对当前页。"
                    if tool.tool_id in ("select_pad", "delete_plus_layers")
                    else "请核对目标 Step。需要编辑时，工具会切换到对应编辑页。")
            if direct:
                hint += f"\n条件满足时将立即执行「{tool.name}」。"
            ok, cancel, on_cancel = "确认并执行" if direct else "确认并打开", "取消", self.reject
        info = QLabel(f"{lock_note}\n{hint}", self)
        info.setWordWrap(True)
        info.setProperty("role", "secondary")
        root.addWidget(info)
        root.addLayout(self._build_footer(ok, cancel_text=cancel, on_ok=self._confirm, on_cancel=on_cancel))
        self.btn_ok.setEnabled(False)
        self.job_combo.currentIndexChanged.connect(self._change_job)
        self.step_combo.currentIndexChanged.connect(self._sync_choice)
        self.bind_standard_shortcuts(self._confirm, self.reject)
        self.finalize_window(info.fontMetrics().horizontalAdvance(lock_note) + SPACING.md * 2, auto_height=True)

    def _change_job(self, index):
        self.step_combo.clear()
        steps = self._options[index][1] if index >= 0 else ()
        self.step_combo.addItems(steps)
        self.step_combo.setCurrentIndex(-1)
        self.step_combo.setEnabled(bool(steps))
        self._sync_choice()

    def _sync_choice(self):
        job, step = self.job_combo.currentText(), self.step_combo.currentText()
        self.job_combo.setToolTip(job)
        self.step_combo.setToolTip(step)
        self.btn_ok.setEnabled(bool(job and step))
        self.status_label.setText(f"{job} / {step}" if job and step else "")

    def _confirm(self):
        if self.btn_ok.isEnabled() and not self._closed:
            self.target = self.job_combo.currentText(), self.step_combo.currentText()
            self.accept()


class TargetPickerMixin:
    def _init_target_picker(self):
        self._locked_target: tuple[str, str] | None = None
        self._auto_target = None
        self._target_query = None
        self.targets_ready.connect(self._present_targets)

    @staticmethod
    def _launch_options(service, locked):
        if not isinstance(service, RpcServiceProxy):
            return ()
        if locked:
            service._lock_target(*locked)
            return ()
        return service._job_options()

    def _unlock_target(self):
        self._target_query = None
        self._locked_target = None
        self._refresh_target_strip(sync_stage=True)

    def _pick_target(self):
        if self._target_query is not None or self._closed:
            return
        query = self._target_query = object()

        def read():
            try:
                choices, active = self._service.list_open_targets()
                error = ""
            except Exception as exc:
                choices, active, error = (), None, str(exc)
            if not self._closed:
                try:
                    self.targets_ready.emit((query, choices, active, error))
                except RuntimeError:
                    pass

        threading.Thread(target=read, daemon=True).start()

    def _present_targets(self, payload):
        query, choices, active, error = payload
        if self._closed or query is not self._target_query:
            return
        self._target_query = None
        self._auto_target = active
        self._refresh_target_strip()
        if not choices:
            self._show_feedback(error or "请先在 Genesis 中打开工单和 Step。", is_error=True)
            return
        dialog = JobPickerDialog(self, None, choices)
        target = self._locked_target or active
        if target and target[1] in dict(choices).get(target[0], ()):
            dialog.job_combo.setCurrentText(target[0])
            dialog.step_combo.setCurrentText(target[1])

        def finish(result):
            if not self._closed and result == dialog.Accepted:
                self._locked_target = dialog.target
                self._refresh_target_strip(sync_stage=True)
            dialog.deleteLater()

        dialog.finished.connect(finish)
        dialog.show()


@dataclass
class JobChoice:
    """只在 GUI 线程展示候选，确认后交还给原启动任务。"""

    options: JobOptions
    worker: Callable

    def present(self, dock, tool_id, service, generation):
        def current():
            return (not dock._closed and tool_id in dock._loading_tools
                    and dock._launch_generations.get(tool_id) == generation)

        if not current():
            return
        tool = dock._tools_by_id[tool_id]
        skeleton = dock._get_live_skeleton(tool_id)

        def failed(exc):
            dock._launch_tasks[tool_id]["exc"] = exc
            result = DockLaunchResult(False, tool_id, f"启动{tool.name}失败：{exc}")
            dock._on_tool_ready((tool_id, None, None, result, generation))

        def finish(result):
            dialog.finished.disconnect(finish)
            dialog.deleteLater()
            if not current():
                return
            if result != dialog.Accepted or dialog.target is None:
                if skeleton is not None:
                    skeleton.finish_and_replace()
                dock._on_skeleton_cancelled(tool_id)
                return
            try:
                service._choose_job(*dialog.target)
                if skeleton is None:
                    dock._schedule_skeleton_window(tool, generation)
                threading.Thread(target=self.worker, args=(service,), daemon=True).start()
            except Exception as exc:
                failed(exc)

        try:
            dialog = JobPickerDialog(dock, tool, self.options)
            dialog.finished.connect(finish)
            if skeleton is not None:
                skeleton.skeleton_cancelled.connect(dialog.reject)
            dialog.show()
        except Exception as exc:
            failed(exc)
