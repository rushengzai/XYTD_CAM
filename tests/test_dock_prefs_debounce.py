"""Phase 3 工作台偏好 500ms 防抖串行写盘与线检单次 RPC 接入专项单元测试。"""

from __future__ import annotations

import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPoint
from PyQt5.QtTest import QSignalSpy

from xytd_cam.core.step_naming import SerialPrefsWriter, load_dock_prefs
from xytd_cam.contracts import LineCheckContext
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.theme.liquid_theme import get_theme_manager, save_dock_prefs
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import THEME_LIGHT
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir


class _SingleRpcLineCheckService:
    def __init__(self, *, job: str = "2P43217A0", steps=("orig", "edit", "set", "pnl"), default_step="edit") -> None:
        self.job = job
        self.steps = tuple(steps)
        self.default_step = default_step
        self.calls = []

    def load_context(self, step=None, *, preferred_step=None) -> LineCheckContext:
        self.calls.append((step, preferred_step))
        chosen = self.default_step
        if step:
            chosen = step
        elif preferred_step:
            matched = next((s for s in self.steps if s.casefold() == preferred_step.casefold()), "")
            if matched:
                chosen = matched
        return LineCheckContext(self.job, chosen, self.steps, ("GTL", "GBL"))

    def close_results(self, job="", step="") -> None:
        return None


class _RpcProxyLikeLineCheckService:
    """模拟 RpcServiceProxy 的 *args/**kwargs 动态透传接口。"""

    def __init__(self, target) -> None:
        self._target = target

    def __getattr__(self, name: str):
        def invoke(*args, **kwargs):
            return getattr(self._target, name)(*args, **kwargs)

        return invoke


class _LegacyLineCheckService:
    """不接受 preferred_step 关键字参数的旧测试替身。"""

    def __init__(self, *, job: str = "2P43217A0", steps=("orig", "edit", "set", "pnl"), default_step="edit") -> None:
        self.job = job
        self.steps = tuple(steps)
        self.default_step = default_step
        self.calls = []

    def load_context(self, step=None) -> LineCheckContext:
        self.calls.append(step)
        chosen = step or self.default_step
        return LineCheckContext(self.job, chosen, self.steps, ("GTL", "GBL"))

    def close_results(self, job="", step="") -> None:
        return None


class _LineCheckDockService(_PreviewDockService):
    def __init__(self, line_service) -> None:
        super().__init__()
        self._line_service = line_service

    def create_tool_service(self, tool_id: str) -> object:
        if tool_id in ("line_check", "analyze_width_spacing"):
            return self._line_service
        return super().create_tool_service(tool_id)


class DockPrefsDebounceAndLineCheckRpcTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._tracked = []
        self._tmpdir = temp_dir()
        self._prefs_path = Path(self._tmpdir.name) / "dock_prefs.json"
        self._env_patch = mock.patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self._prefs_path)})
        self._env_patch.start()
        self._conn_patch = mock.patch.object(DockWindow, "_refresh_connection_async")
        self._conn_patch.start()
        self._theme_mgr = get_theme_manager()
        self._orig_theme = self._theme_mgr.current_theme
        if self._orig_theme != THEME_LIGHT:
            self._theme_mgr.apply_theme(THEME_LIGHT, persist=False)

    def tearDown(self) -> None:
        for widget in reversed(self._tracked):
            try:
                if hasattr(widget, "_poll_timer"):
                    widget._poll_timer.stop()
                for entry in list(getattr(widget, "_open_windows", {}).values()):
                    try:
                        entry.dialog.close()
                    except RuntimeError:
                        pass
                widget.close()
                windows = (widget.floating_ball, widget) if isinstance(widget, DockWindow) else (widget,)
                for window in windows:
                    window.deleteLater()
                    self._app.sendPostedEvents(window, QEvent.DeferredDelete)
            except RuntimeError:
                pass
        self._app.processEvents()
        if self._theme_mgr.current_theme != self._orig_theme:
            self._theme_mgr.apply_theme(self._orig_theme, persist=False)
        self._conn_patch.stop()
        self._env_patch.stop()
        self._tmpdir.cleanup()

    def _track(self, widget):
        self._tracked.append(widget)
        return widget

    def test_ten_rapid_persist_calls_coalesce_into_single_async_disk_write(self) -> None:
        self._prefs_path.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        writes = []
        writer_threads = []
        done = threading.Event()
        main_tid = threading.get_ident()

        def spy_save(payload):
            writes.append(dict(payload))
            writer_threads.append(threading.get_ident())
            save_dock_prefs(payload)
            done.set()

        with mock.patch("xytd_cam.ui.dock.dock_window._save_dock_prefs", side_effect=spy_save):
            dock = self._track(DockWindow(_PreviewDockService(), preview_mode=False))
            dock._poll_timer.stop()
            self.assertTrue(dock._prefs_timer.isSingleShot())
            self.assertEqual(dock._prefs_timer.interval(), 500)

            for idx in range(10):
                dock._dock_pos = QPoint(100 + idx, 200 + idx)
                dock._group_collapsed["单片处理"] = bool(idx % 2)
                dock._recent_tools = ["makedwg"] if idx < 9 else ["output_tgz", "makedwg"]
                dock._persist_prefs()

            # 10 次连续触发后仍处于 500ms 防抖窗口内，尚未写盘
            self.assertTrue(dock._prefs_timer.isActive())
            self.assertEqual(len(writes), 0)

            # 等待防抖窗口到期并由单线程后台串行落盘
            dock._prefs_timer.setInterval(20)
            self.assertTrue(QSignalSpy(dock._prefs_timer.timeout).wait(2000))
            self.assertTrue(done.wait(timeout=2.0))
            self.assertTrue(dock.flush_prefs())

            self.assertEqual(len(writes), 1)
            self.assertNotEqual(writer_threads[0], main_tid)
            self.assertEqual(writes[0]["dock_pos"], [109, 209])
            self.assertTrue(writes[0]["group_collapsed"]["单片处理"])
            self.assertEqual(writes[0]["recent_tools"], ["output_tgz", "makedwg"])

            persisted = load_dock_prefs()
            self.assertEqual(persisted["theme"], "dark")
            self.assertEqual(persisted["dock_pos"], [109, 209])
            self.assertEqual(persisted["recent_tools"], ["output_tgz", "makedwg"])
            self.assertIsNone(dock._prefs_writer._worker)

    def test_close_event_immediately_flushes_latest_prefs_without_waiting_debounce(self) -> None:
        writes = []
        writer_threads = []
        main_tid = threading.get_ident()

        def spy_save(payload):
            writes.append(dict(payload))
            writer_threads.append(threading.get_ident())
            save_dock_prefs(payload)

        with mock.patch("xytd_cam.ui.dock.dock_window._save_dock_prefs", side_effect=spy_save):
            dock = self._track(DockWindow(_PreviewDockService(), preview_mode=False))
            dock._poll_timer.stop()

            for idx in range(5):
                dock._dock_pos = QPoint(300 + idx, 400 + idx)
                dock._persist_prefs()

            self.assertTrue(dock._prefs_timer.isActive())
            self.assertEqual(len(writes), 0)

            # 不等待 500ms，立即关闭窗口
            dock.close()
            self._app.processEvents()

            self.assertFalse(dock._prefs_timer.isActive())
            self.assertEqual(len(writes), 1)
            self.assertEqual(writer_threads[0], main_tid)
            self.assertEqual(writes[0]["dock_pos"], [304, 404])
            self.assertEqual(load_dock_prefs()["dock_pos"], [304, 404])
            self.assertIsNone(dock._prefs_writer._worker)

    def test_close_waits_for_inflight_async_write_and_persists_latest_snapshot_serially(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        order = []
        active = 0
        overlap = False
        lock = threading.Lock()

        def controlled_save(payload):
            nonlocal active, overlap
            with lock:
                active += 1
                if active > 1:
                    overlap = True
            try:
                pos = payload["dock_pos"]
                order.append(("start", pos))
                if pos == [10, 10]:
                    entered.set()
                    release.wait(timeout=3.0)
                save_dock_prefs(payload)
                order.append(("end", pos))
            finally:
                with lock:
                    active -= 1

        with mock.patch("xytd_cam.ui.dock.dock_window._save_dock_prefs", side_effect=controlled_save):
            dock = self._track(DockWindow(_PreviewDockService(), preview_mode=False))
            dock._poll_timer.stop()

            # 先手动触发一次后台写盘并阻塞在写盘中
            dock._dock_pos = QPoint(10, 10)
            dock._persist_prefs()
            dock._prefs_timer.stop()
            dock._submit_pending_prefs()
            self.assertTrue(entered.wait(timeout=2.0))

            # 后台写盘进行中又发生 3 次状态变化，随后不等 500ms 直接 close()
            for x in (20, 30, 40):
                dock._dock_pos = QPoint(x, x)
                dock._persist_prefs()

            threading.Timer(0.05, release.set).start()
            dock.close()

            self.assertFalse(overlap)
            self.assertEqual(order, [
                ("start", [10, 10]),
                ("end", [10, 10]),
                ("start", [40, 40]),
                ("end", [40, 40]),
            ])
            self.assertEqual(load_dock_prefs()["dock_pos"], [40, 40])
            self.assertIsNone(dock._prefs_writer._worker)

    def test_serial_prefs_writer_logs_error_without_crashing_and_recovers(self) -> None:
        writer = SerialPrefsWriter()
        received = []

        def flaky(payload):
            if payload.get("boom"):
                raise OSError("disk full")
            received.append(payload)

        with self.assertLogs("xytd_cam.core.step_naming", level="WARNING") as logs:
            writer.submit(flaky, {"boom": True})
            self.assertTrue(writer.flush())
        self.assertTrue(any("写入工作台偏好文件失败" in msg for msg in logs.output))

        writer.submit(flaky, {"ok": 1})
        self.assertTrue(writer.flush())
        self.assertEqual(received, [{"ok": 1}])

    def test_line_check_reopen_with_memory_uses_single_rpc_and_handles_job_switch(self) -> None:
        # 1. 支持 preferred_step 的服务：仅 1 次 RPC 直达记忆 Step "pnl"
        svc = _SingleRpcLineCheckService(job="2P43217A0", default_step="edit")
        dock = self._track(DockWindow(_LineCheckDockService(svc), preview_mode=True))
        dock._poll_timer.stop()
        dock._tool_progress["line_check"] = {"job": "2P43217A0", "last_step": "pnl"}

        dock._on_click_tool(dock._tools_by_id["line_check"])
        self.assertTrue(dock.wait_for_launches())
        self.assertEqual(svc.calls, [(None, "pnl")])
        dlg = dock._open_windows["line_check"].dialog
        self.assertEqual(dlg._context.step, "pnl")
        dlg.close()

        # 2. 通过 *args/**kwargs 代理（RpcServiceProxy 形态）且记忆 Step 已失效：仍仅 1 次 RPC 并回退默认 Step
        svc_missing = _SingleRpcLineCheckService(job="2P43217A0", steps=("orig", "edit"), default_step="edit")
        proxy = _RpcProxyLikeLineCheckService(svc_missing)
        dock_proxy = self._track(DockWindow(_LineCheckDockService(proxy), preview_mode=True))
        dock_proxy._poll_timer.stop()
        dock_proxy._tool_progress["line_check"] = {"job": "2P43217A0", "last_step": "deleted_pnl"}

        dock_proxy._on_click_tool(dock_proxy._tools_by_id["line_check"])
        self.assertTrue(dock_proxy.wait_for_launches())
        self.assertEqual(svc_missing.calls, [(None, "deleted_pnl")])
        self.assertEqual(dock_proxy._open_windows["line_check"].dialog._context.step, "edit")

        # 3. 料号已切换（记忆 JOB_A/pnl，当前为 JOB_B 且含 pnl）：自动回到 JOB_B 默认 Step "edit"
        svc_other_job = _SingleRpcLineCheckService(job="JOB_B", steps=("orig", "edit", "pnl"), default_step="edit")
        dock_job = self._track(DockWindow(_LineCheckDockService(svc_other_job), preview_mode=True))
        dock_job._poll_timer.stop()
        dock_job._tool_progress["line_check"] = {"job": "JOB_A", "last_step": "pnl"}

        dock_job._on_click_tool(dock_job._tools_by_id["line_check"])
        self.assertTrue(dock_job.wait_for_launches())
        self.assertEqual(svc_other_job.calls, [(None, "pnl"), (None, None)])
        self.assertEqual(dock_job._open_windows["line_check"].dialog._context.step, "edit")

    def test_line_check_reopen_smoothly_falls_back_for_legacy_fake_without_preferred_step(self) -> None:
        # 1. 显式签名不含 preferred_step 的旧替身
        legacy = _LegacyLineCheckService(job="2P43217A0", default_step="edit")
        dock = self._track(DockWindow(_LineCheckDockService(legacy), preview_mode=True))
        dock._poll_timer.stop()
        dock._tool_progress["line_check"] = {"job": "2P43217A0", "last_step": "pnl"}

        dock._on_click_tool(dock._tools_by_id["line_check"])
        self.assertTrue(dock.wait_for_launches())
        self.assertEqual(legacy.calls, [None, "pnl"])
        self.assertEqual(dock._open_windows["line_check"].dialog._context.step, "pnl")

        # 2. 带 **kwargs 透传但底层拒绝 preferred_step 抛 TypeError 的旧代理
        legacy_wrapped = _LegacyLineCheckService(job="2P43217A0", default_step="edit")
        proxy = _RpcProxyLikeLineCheckService(legacy_wrapped)
        dock2 = self._track(DockWindow(_LineCheckDockService(proxy), preview_mode=True))
        dock2._poll_timer.stop()
        dock2._tool_progress["line_check"] = {"job": "2P43217A0", "last_step": "pnl"}

        dock2._on_click_tool(dock2._tools_by_id["line_check"])
        self.assertTrue(dock2.wait_for_launches())
        self.assertEqual(legacy_wrapped.calls, [None, "pnl"])
        self.assertEqual(dock2._open_windows["line_check"].dialog._context.step, "pnl")


if __name__ == "__main__":
    unittest.main()
