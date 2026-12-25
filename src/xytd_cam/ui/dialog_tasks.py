"""工具窗后台任务派发、服务调用与工作台进度。"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional, Tuple

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import QApplication

from xytd_cam.core.diagnostic_trace import observe_task
from .diagnostic_actions import finish_task, new_task


def tool_progress(service: Any, progress: Optional[dict]) -> dict:
    """工作台注入工具专属进度，独立打开时仅在同一个服务实例内共享。"""
    if progress is not None:
        return progress
    return getattr(service, "__dict__", {}).setdefault("_xytd_tool_progress", {})


def progress_key(job: str, step: str) -> Tuple[str, str]:
    return job.strip().casefold(), step.strip().casefold()


class _AsyncTaskBridge(QObject):
    """跨线程将后台 RPC 任务结果安全派发回 Qt 主线程。"""

    completed = pyqtSignal(object, object)


class _DialogTasks:
    def set_busy_controls(self, busy: bool, *controls: object) -> None:
        self._busy = busy
        for control in controls:
            if control is None:
                continue
            if hasattr(control, "set_enabled"):
                control.set_enabled(not busy)
            else:
                control.setEnabled(not busy)

    def exec_service(
        self,
        busy_text: str,
        fn: Callable[[], Any],
        on_ok: Callable[[Any], None],
        *,
        err_title: str = "执行失败",
        err_status: str = "执行失败",
    ) -> None:
        self._set_busy(True, busy_text)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, err_status)
            self.show_error(err_title, str(exc))

        self.run_async(fn, on_success=on_ok, on_error=_on_err)

    def exec_export(
        self,
        busy_text: str,
        fn: Callable[[], Any],
        on_success_banner: Callable[[Any], Tuple[str, str]],
        *,
        err_title: str = "导出失败",
        default_err: str = "导出失败。",
    ) -> None:
        self.hide_result_banner()

        def _on_ok(result: Any) -> None:
            self._set_busy(False, getattr(result, "message", "") or "导出完成")
            if getattr(result, "ok", False):
                text, path = on_success_banner(result)
                self.show_result_banner(text, path)
            else:
                self.show_error(err_title, getattr(result, "message", "") or default_err)

        self.exec_service(busy_text, fn, _on_ok, err_title=err_title, err_status=err_title)

    def reload_step_context(
        self,
        step: Optional[str],
        message: str,
        on_loaded: Callable[[Any], None],
        *,
        resume_keys: Tuple[Tuple[str, str], ...] = (),
    ) -> None:
        prev_job = self._context.job
        prev_step = self.current_step()
        self._set_busy(True, message)

        def _loaded(context: Any) -> None:
            self._context = context
            self.update_header_job(context.job)
            steps = getattr(context, "steps", ())
            target = getattr(context, "step", "")
            if not step and prev_job and prev_job.strip().lower() == context.job.strip().lower():
                step_map = {name.strip().lower(): name.strip() for name in steps if name.strip()}
                target = step_map.get(prev_step.lower(), target)
            self.sync_step_combo(getattr(self, "step_combo", None), steps, target)
            self._set_busy(False, "")
            on_loaded(context)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"刷新失败：{exc}")

        def _load():
            if step:
                return self._service.load_context(step)
            if resume_keys:
                return self._service.load_context(resume_keys=resume_keys)
            return self._service.load_context()

        self.run_async(_load, on_success=_loaded, on_error=_on_err)

    def run_async(
        self,
        fn: Callable[[], Any],
        *,
        on_success: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        on_finally: Optional[Callable[[], None]] = None,
    ) -> None:
        """在后台线程执行耗时/RPC 任务，并安全切回主线程更新 UI。"""
        bridge = _AsyncTaskBridge(self)
        task = new_task(self)
        self._task_bridges.add(bridge)
        self._pending_tasks += 1
        self._sync_busy_indicator()

        def _finish(result: Any, exc: Any) -> None:
            self._task_bridges.discard(bridge)
            bridge.deleteLater()
            self._pending_tasks = max(0, self._pending_tasks - 1)
            self._sync_busy_indicator()
            if self._closed:
                finish_task(task, result, exc)
                return
            previous = getattr(self, "_diagnostic_task", None)
            self._diagnostic_task = task
            task["exc"] = exc
            try:
                if exc is not None:
                    if on_error is not None:
                        on_error(exc)
                else:
                    if on_success is not None:
                        on_success(result)
            finally:
                self._diagnostic_task = previous
                finish_task(task, result, exc)
                if not self._closed and on_finally is not None:
                    on_finally()

        bridge.completed.connect(_finish, Qt.QueuedConnection)

        def _worker() -> None:
            try:
                with observe_task(task):
                    value = fn()
            except Exception as exc:  # pragma: no cover - 透传回主线程统一处理
                bridge.completed.emit(None, exc)
            else:
                bridge.completed.emit(value, None)

        threading.Thread(target=_worker, daemon=True).start()

    def wait_for_idle(self, timeout_ms: int = 5000) -> bool:
        """等待当前窗体所有后台异步任务完成并派发完信号（主要供单测使用）。"""
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while self._pending_tasks > 0 and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        QApplication.processEvents()
        return self._pending_tasks == 0
