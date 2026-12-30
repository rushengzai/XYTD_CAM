"""线检异步收尾必须在工作台进程退出前收完回执并清理本次 RPC。"""

import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from xytd_cam.core.job_scope import JobScope
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.tools.line_check_window import LineCheckWindow
from xytd_cam.ui.tools.line_check_window import LineCleanupThread, wait_for_line_cleanup

if __package__:
    from .rpc_transport_cases import scoped_context
    from .temp_paths import temp_dir
else:
    from rpc_transport_cases import scoped_context
    from temp_paths import temp_dir


def _exit_after_response(folder, case):
    """模拟 Gateway 已发布回执，工作台主线程先于 Gateway 返回而退出。"""
    rpc = Path(folder)
    posted = threading.Event()
    target = ("job", "edit")
    cached = case in {"located", "unlocated"}
    ruler = "" if cached else "xytd_ruler"
    action = "close_results" if cached else "clear_ruler"

    def exchange(script, params, timeout, *, session_id, can_dispatch):
        request, response = map(Path, params.split()[-2:])
        args = target if cached else (*target, ruler)
        payload = decode_request(request.read_text("utf-8"))
        flags = {"clear_markers": False} if case == "unlocated" else {}
        flags["_job_scope"] = ("1@HOST", *target, "1", "strict_existing")
        if session_id != "1@HOST" or not can_dispatch() or payload != ("line_check", action, args, flags):
            raise ValueError(payload)
        response.write_text(encode_response(True, "received"), encoding="utf-8")
        posted.set()
        threading.main_thread().join(5)
        return 0, ""

    gateway = SimpleNamespace(run_script=exchange, bind_job_instance=lambda instance, fresh: None)
    bridge = GenesisRpcBridge(gateway, lambda: rpc / "runner.exe", rpc)
    proxy = create_rpc_service("line_check", bridge)

    def receive(*args, **kwargs):
        with scoped_context(*target):
            proxy._job_scope = JobScope.discover(gateway, rpc)
            proxy._job_scope.loaded = True
            result = getattr(proxy, action)(*args, **kwargs)
        print(result, flush=True)

    window = SimpleNamespace(
        _service=SimpleNamespace(**{action: receive}), _context=SimpleNamespace(job=target[0]),
        _current_step=lambda: target[1], _cached_results_target=target if cached else None,
        _located=case == "located", _ruler_layer=ruler, _ruler_target=target if ruler else None,
        _sync_ruler_button=lambda: None,
    )
    if case == "invalidate":
        LineCheckWindow._release_ruler_async(window)
    else:
        LineCheckWindow._release_cached_results(window)
    if not posted.wait(3) or len(list(rpc.iterdir())) != 3:
        raise RuntimeError("退出前未观察到新请求和响应")


class LineCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from xytd_cam.ui.widgets.window_utils import ensure_qt_app

        scratch = cls.enterClassContext(temp_dir())
        cls.enterClassContext(patch.dict(os.environ, {
            "QT_QPA_PLATFORM": "offscreen",
            "XYTD_THEME_PREFS_PATH": str(Path(scratch).resolve() / "prefs.json"),
        }))
        cls.app = ensure_qt_app()

    def test_dock_keeps_busy_line_window_until_result_can_be_released(self):
        from xytd_cam.contracts import LineCheckContext
        from xytd_cam.ui.previews.preview import _PreviewDockService

        for tool_id, step in (("line_check", "edit"), ("analyze_width_spacing", "orig")):
            with self.subTest(tool_id=tool_id):
                service = Mock()
                dock = DockWindow(_PreviewDockService(), preview_mode=True)
                ctx = LineCheckContext("job", step, (step,), ("gtl",))
                dlg = LineCheckWindow(service, ctx, origin=step == "orig")
                dock._open_windows[tool_id] = dlg
                try:
                    dlg._busy = True
                    self.assertFalse(dock.close())
                    dlg._busy, dlg._pending_tasks = False, 1
                    self.assertFalse(dock.close())
                    self.assertFalse(dock._closed)
                    self.assertIs(dock._open_windows[tool_id], dlg)
                    service.close_results.assert_not_called()
                    dlg._pending_tasks = 0
                    with patch("xytd_cam.ui.tools.line_check_window.QApplication.processEvents") as pump:
                        dlg._set_busy(False)
                        pump.assert_not_called()
                    dlg._cached_results_target = ("job", step)
                    self.assertTrue(dock.close())
                    wait_for_line_cleanup()
                    service.close_results.assert_called_once_with("job", step, clear_markers=False)
                finally:
                    dlg._busy, dlg._pending_tasks = False, 0
                    if not dock._closed:
                        dock.close()
                    dlg.deleteLater()
                    dock.deleteLater()
                    self.app.processEvents()

    def test_dock_close_handles_deleted_window_other_busy_window_and_loading_line(self):
        from PyQt5 import sip
        from xytd_cam.contracts import LineCheckContext
        from xytd_cam.ui.previews.preview import _PreviewDockService

        dock = DockWindow(_PreviewDockService(), preview_mode=True)
        try:
            # 1) 忙碌中的非线检窗口（如 output_drl）也必须阻止工作台退出并提示。
            other = Mock()
            other.dialog = other
            other._block_if_busy.return_value = True
            other.isVisible.return_value = False
            dock._open_windows["output_drl"] = other
            self.assertFalse(dock.close())
            self.assertFalse(dock._closed)
            self.assertIn("正在执行中", dock.feedback_label.text())
            dock._open_windows.pop("output_drl", None)

            # 2) 线检正在后台加载上下文时同样阻止退出。
            dock._loading_tools.add("line_check")
            self.assertFalse(dock.close())
            self.assertFalse(dock._closed)
            self.assertIn("正在加载上下文", dock.feedback_label.text())
            dock._loading_tools.discard("line_check")

            # 3) _open_windows 中残留已销毁的 Qt 窗体不得抛出 RuntimeError 锁死关窗。
            stale = LineCheckWindow(Mock(), LineCheckContext("job", "edit", ("edit",), ("gtl",)))
            stale._busy = True
            dock._open_windows["line_check"] = stale
            sip.delete(stale)
            self.assertTrue(dock.close())
            self.assertTrue(dock._closed)
        finally:
            dock._loading_tools.clear()
            dock._open_windows.clear()
            if not dock._closed:
                dock.close()
            dock.deleteLater()
            self.app.processEvents()

    def check_cleanup(self, case):
        with temp_dir() as folder:
            rpc = Path(folder)
            old = rpc / "req_old.json"
            old.write_bytes(b"old")
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
            proc = subprocess.run(
                [sys.executable, "-B", __file__, "--exit-probe", folder, case],
                env=env, capture_output=True, timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(list(rpc.iterdir()), [old])
            self.assertEqual(old.read_bytes(), b"old")
            self.assertEqual(proc.stdout.strip(), b"received", proc.stderr)

    def test_close_after_locate(self):
        self.check_cleanup("located")

    def test_close_after_scan_without_location(self):
        self.check_cleanup("unlocated")

    def test_close_with_only_ruler(self):
        self.check_cleanup("ruler")

    def test_invalidate_ruler_before_exit(self):
        self.check_cleanup("invalidate")

    def test_reopen_loads_only_after_previous_cleanup(self):
        for name in ("line_check", "analyze_width_spacing"):
            with self.subTest(name=name):
                release, waiting, ready = threading.Event(), threading.Event(), threading.Event()
                old = LineCleanupThread(target=lambda: release.wait(5))
                dock = Mock(_closed=False, _tool_progress={}, _launch_tasks={})
                dock._launch_options.side_effect = DockWindow._launch_options
                service = dock._service.create_tool_service.return_value
                dock.tool_ready.emit.side_effect = lambda payload: ready.set()
                original_join = old.join

                def observe_join():
                    waiting.set()
                    original_join()

                old.start()
                try:
                    with patch.object(old, "join", observe_join):
                        DockWindow._start_tool_launch(dock, SimpleNamespace(tool_id=name, name=name))
                        self.assertTrue(waiting.wait(2))
                        service.load_context.assert_not_called()
                finally:
                    release.set()
                    original_join(5)
                self.assertTrue(ready.wait(3))
                dock._launch_options.assert_called_once_with(service, None)
                service.load_context.assert_called_once_with()

    def test_dock_run_waits_after_event_loop_before_returning(self):
        events = []
        dock = Mock()
        dock._app.exec_.side_effect = lambda: events.append("loop") or 0
        with patch("xytd_cam.ui.dock.dock_window.bring_to_front"), patch(
                "xytd_cam.ui.dock.dock_window.wait_for_line_cleanup", side_effect=lambda: events.append("cleanup")):
            self.assertEqual(DockWindow.run(dock), 0)
        self.assertEqual(events, ["loop", "cleanup"])

    def test_failed_cleanup_is_logged_once_and_not_retried(self):
        clear = Mock(side_effect=OSError("gateway offline"))
        with self.assertLogs("xytd_cam.ui.tools.line_check_window", level="WARNING") as logs:
            worker = LineCleanupThread(target=clear)
            worker.start()
            wait_for_line_cleanup()
        self.assertFalse(worker.is_alive())
        clear.assert_called_once_with()
        self.assertEqual(len(logs.records), 1)


if __name__ == "__main__" and sys.argv[1:2] == ["--exit-probe"]:
    _exit_after_response(*sys.argv[2:])
