"""工具窗异步启动、延迟骨架与故障重试测试。"""

from __future__ import annotations

import gc
import os
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent
from PyQt5.QtTest import QSignalSpy, QTest
from PyQt5.QtWidgets import QApplication, QHBoxLayout

from xytd_cam.ui.dock import tool_skeleton_dialog as skeleton_ui
from xytd_cam.contracts import (
    FengbianContext,
    FengbianLayerStatus,
    FengbianResult,
    LayerMeta,
    LineCheckContext,
    OriginContext,
    OriginResult,
)
from xytd_cam.ui.dock.dock_window import DockWindow, _WINDOW_FACTORY_SPECS
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT
from xytd_cam.ui.dock.tool_skeleton_dialog import _ToolLoadingSkeletonDialog, skeleton_spec_for
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class _GatedMakeDwgService:
    """可控阻塞与可配置失败次数的预览服务替身。"""

    def __init__(self, inner, *, gate: threading.Event, fail_times: int = 0,
                 release_timeout: float | None = None) -> None:
        self._inner = inner
        self._gate = gate
        self._release_timeout = release_timeout
        self._fail_times = fail_times
        self.calls = 0
        self.entered = threading.Event()
        self.finished = threading.Event()
        self._lock = threading.Lock()

    def load_context(self, **kwargs):
        with self._lock:
            self.calls += 1
            attempt = self.calls
        self.entered.set()
        try:
            if self._release_timeout is None:
                self._gate.wait(timeout=3.0)
            elif not self._gate.wait(timeout=self._release_timeout):
                raise TimeoutError(f"等待骨架窗口定位后显式放行超时（{self._release_timeout:g} 秒）")
            if attempt <= self._fail_times:
                raise RuntimeError(f"模拟上下文读取失败 #{attempt}")
            return self._inner.load_context(**kwargs)
        finally:
            self.finished.set()

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


class _GatedDirectService:
    """直执行类工具（select_pad / fengbian_* / delete_plus_layers）受控替身。"""

    def __init__(self, tool_id: str, gate: threading.Event, *, fail: bool = False) -> None:
        self._tool_id = tool_id
        self._gate = gate
        self._fail = fail
        self.calls = 0
        self.entered = threading.Event()
        self.run_called = False

    def load_context(self, **_kwargs):
        self.calls += 1
        self.entered.set()
        self._gate.wait(timeout=3.0)
        if self._fail:
            raise RuntimeError("模拟直执行读取失败")
        if self._tool_id.startswith("fengbian_"):
            mode = self._tool_id.removeprefix("fengbian_")
            pair = FengbianLayerStatus("t", "t++", "gtl", True, True)
            return FengbianContext("JOB1", mode, mode, f"{mode.upper()}封边", (pair,))
        layer = LayerMeta("gtl", "board", "signal", "top")
        return OriginContext("JOB1", "edit", ("edit",), (layer,), work_layer="gtl")

    def run(self, request):
        self.run_called = True
        if self._tool_id.startswith("fengbian_"):
            return FengbianResult(True, request.mode, ("gtl",), "封边完成")
        return OriginResult(True, "直执行完成")


class _GatedLineCheckService:
    """带 preferred_step 单次 RPC 计数与受控门闸的线检服务替身。"""

    def __init__(self, gate: threading.Event) -> None:
        self._gate = gate
        self.calls = []
        self.entered = threading.Event()

    def load_context(self, step=None, *, preferred_step=None) -> LineCheckContext:
        self.calls.append((step, preferred_step))
        self.entered.set()
        self._gate.wait(timeout=3.0)
        steps = ("orig", "edit", "set", "pnl")
        chosen = step or (preferred_step if preferred_step in steps else "edit")
        return LineCheckContext("2P43217A0", chosen, steps, ("GTL", "GBL"))

    def close_results(self, job="", step="") -> None:
        return None


class _CustomDockService(_PreviewDockService):
    def __init__(self, overrides) -> None:
        super().__init__()
        self._overrides = dict(overrides)
        self.create_counts = {}

    def create_tool_service(self, tool_id: str) -> object:
        self.create_counts[tool_id] = self.create_counts.get(tool_id, 0) + 1
        target = self._overrides.get(tool_id)
        if target is not None:
            return target() if callable(target) else target
        return super().create_tool_service(tool_id)


class Phase4SkeletonLaunchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._tracked = []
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
                widget.close()
                windows = (widget.floating_ball, widget) if isinstance(widget, DockWindow) else (widget,)
                for window in windows:
                    window.deleteLater()
                    self._app.sendPostedEvents(window, QEvent.DeferredDelete)
            except RuntimeError:
                pass
        self._drain_events()
        if self._theme_mgr.current_theme != self._orig_theme:
            self._theme_mgr.apply_theme(self._orig_theme, persist=False)
        self._conn_patch.stop()

    def _track(self, widget):
        self._tracked.append(widget)
        return widget

    def _drain_events(self) -> None:
        self._app.processEvents()
        gc.collect()
        self._app.processEvents()

    def _live_skeletons(self):
        return [w for w in QApplication.topLevelWidgets() if isinstance(w, _ToolLoadingSkeletonDialog)]

    def _wait_for_skeleton(self, dock, tool_id):
        timer = dock._skeleton_timers[tool_id]
        self.assertTrue(timer.isActive())
        timer.setInterval(20)
        self.assertTrue(QSignalSpy(timer.timeout).wait(2000))

    def _assert_skeleton_size(self, dlg, width, height):
        area = QApplication.primaryScreen().availableGeometry()
        self.assertEqual(dlg.width(), min(width, max(dlg.minimumWidth(), area.width() - 64)))
        self.assertEqual(dlg.height(), min(height, max(320, int(area.height() * 0.88))))
        self.assertLessEqual(dlg.minimumWidth(), min(width, 440))
        self.assertLessEqual(dlg.minimumHeight(), 280)
        self.assertLessEqual(dlg.minimumSizeHint().height(), 280)
        self.assertLessEqual(dlg.minimumSizeHint().width(), min(width, 440))

    def test_registered_windows_have_specs_and_flexible_minimum_sizes(self):
        fallback = skeleton_spec_for("unknown")
        self.assertEqual((fallback.width, fallback.height, fallback.layout_kind), (520, 340, "single"))
        direct_windows = {"fengbian_pnl", "fengbian_mesh_pnl", "fengbian_set", "delete_plus_layers"}
        for tid in _WINDOW_FACTORY_SPECS.keys() - direct_windows:
            self.assertNotEqual(skeleton_spec_for(tid), fallback, tid)
        for tid, w, h, kind in (
            ("line_check", 1040, 768, "split"), ("drill_resize", 940, 660, "split"),
            ("makedwg", 640, 700, "single"), ("gold_area", 620, 368, "single"),
            ("char_edit", 420, 320, "single"),
        ):
            with self.subTest(tool_id=tid):
                spec = skeleton_spec_for(tid)
                self.assertEqual((spec.width, spec.height, spec.layout_kind), (w, h, kind))
                dlg = self._track(_ToolLoadingSkeletonDialog(tid, tid))
                self._assert_skeleton_size(dlg, w, h)
                layout = dlg._skeleton_body.layout()
                self.assertEqual(isinstance(layout, QHBoxLayout), kind == "split")
                if kind == "split":
                    self.assertEqual([layout.stretch(i) for i in range(layout.count())], [4, 5])

    def test_fast_load_skips_skeleton_creation_for_normal_and_line_windows(self):
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock._poll_timer.stop()
        with mock.patch.object(dock, "_open_skeleton_window", wraps=dock._open_skeleton_window) as opened:
            for tid, place in (("makedwg", "place_tool_dialog"), ("line_check", "place_line_dialog")):
                with mock.patch.object(skeleton_ui, place, wraps=getattr(skeleton_ui, place)) as placed:
                    dock._on_click_tool(dock._tools_by_id[tid])
                    self.assertTrue(dock.wait_for_launches())
                dlg = dock._open_windows[tid].dialog
                self.assertTrue(dlg.isVisible())
                placed.assert_called_once_with(dlg, dock, dock._target_screen())
                self.assertNotIn(tid, dock._skeleton_timers)
            QTest.qWait(220)
            opened.assert_not_called()
            self.assertEqual(self._live_skeletons(), [])

    def test_slow_load_context_delays_skeleton_then_replaces_cleanly(self) -> None:
        preview = _PreviewDockService()
        gate = threading.Event()
        self.addCleanup(gate.set)
        # 全局换肤可能耗时数秒。只允许定位完成后显式放行，等待上限仅用于发现测试挂起。
        gated_svc = _GatedMakeDwgService(preview.create_tool_service("makedwg"), gate=gate, release_timeout=30.0)
        dock_svc = _CustomDockService({"makedwg": gated_svc})
        dock = self._track(DockWindow(dock_svc, preview_mode=True))
        dock._poll_timer.stop()
        tool = dock._tools_by_id["makedwg"]
        btn = dock._tool_buttons["makedwg"]

        t0 = time.perf_counter()
        dock._on_click_tool(tool)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertLess(elapsed_ms, 100.0, f"工具点击阻塞过长：{elapsed_ms:.1f}ms")
        self.assertEqual(dock._skeleton_timers["makedwg"].interval(), 180)
        self.assertEqual(self._live_skeletons(), [])
        self.assertTrue(gated_svc.entered.wait(timeout=2.0))
        self._wait_for_skeleton(dock, "makedwg")
        self.assertNotIn("makedwg", dock._skeleton_timers)
        self.assertIn("makedwg", dock._skeleton_windows)
        self.assertNotIn("makedwg", dock._open_windows)
        skeleton = dock._skeleton_windows["makedwg"]
        self._assert_skeleton_size(skeleton, 640, 700)
        self.assertTrue(skeleton.isVisible())
        self.assertTrue(skeleton.is_loading)
        self.assertFalse(skeleton.is_error)
        self.assertTrue(skeleton._header_card._busy)
        self.assertFalse(btn._loading_lbl.isHidden())
        self.assertTrue(btn._open_dot.isHidden())

        # 重复点击不发二次 RPC
        dock._on_click_tool(tool)
        self.assertEqual(dock_svc.create_counts.get("makedwg"), 1)
        self.assertEqual(gated_svc.calls, 1)

        # 骨架位置对齐校验 + 切换深浅主题无异常
        self._theme_mgr.apply_theme(THEME_DARK, persist=False)
        self._app.processEvents()
        self._theme_mgr.apply_theme(THEME_LIGHT, persist=False)
        self._app.processEvents()
        self.assertFalse(gated_svc.finished.is_set(), "等待骨架窗口定位超时，模拟服务在显式放行前已结束")
        area = skeleton.screen().availableGeometry()
        frame = skeleton.frameGeometry()
        frame.moveCenter(area.center())
        skeleton.move(frame.topLeft())
        expected_center = skeleton.frameGeometry().center()

        gate.set()
        self.assertTrue(dock.wait_for_launches())
        self.assertNotIn("makedwg", dock._skeleton_windows)
        self.assertIn("makedwg", dock._open_windows)
        self.assertFalse(skeleton.cancelled)
        self.assertTrue(btn._loading_lbl.isHidden())
        self.assertFalse(btn._open_dot.isHidden())

        real_dlg = dock._open_windows["makedwg"].dialog
        self.assertTrue(real_dlg.isVisible())
        actual = real_dlg.frameGeometry()
        self.assertTrue(area.contains(actual), (area, actual))
        delta = actual.center() - expected_center
        self.assertLessEqual(max(abs(delta.x()), abs(delta.y())), 1)

        # 骨架已通过 deleteLater() 回收，无多余骨架顶层残留
        del skeleton
        self._drain_events()
        self.assertEqual(self._live_skeletons(), [])

        real_dlg.close()
        del real_dlg
        self._drain_events()
        self.assertNotIn("makedwg", dock._open_windows)

    def test_direct_exec_tools_never_open_skeleton_dialog(self) -> None:
        direct_ids = ("select_pad", "fengbian_pnl", "fengbian_mesh_pnl", "fengbian_set", "delete_plus_layers")
        expected = {"select_pad": "直执行完成", "delete_plus_layers": "当前料号没有以三个加号结尾的图层。"}
        gates = {tid: threading.Event() for tid in direct_ids}
        services = {tid: _GatedDirectService(tid, gates[tid]) for tid in direct_ids}
        dock = self._track(DockWindow(_CustomDockService(services), preview_mode=True))
        dock._poll_timer.stop()

        for tid in direct_ids:
            with self.subTest(tool_id=tid):
                tool = dock._tools_by_id[tid]
                dock._on_click_tool(tool)
                self.assertTrue(services[tid].entered.wait(timeout=2.0))
                self.assertEqual(dock._skeleton_timers, {})
                self.assertEqual(dock._skeleton_windows, {})
                self.assertEqual(self._live_skeletons(), [])
                dock._on_click_tool(tool)
                self.assertEqual(dock._service.create_counts[tid], 1)
                gates[tid].set()
                self.assertTrue(dock.wait_for_launches())
                self.assertEqual(services[tid].calls, 1)
                self.assertEqual(dock._skeleton_timers, {})
                self.assertEqual(dock._skeleton_windows, {})
                self.assertEqual(self._live_skeletons(), [])
                self.assertNotIn(tid, dock._open_windows)
                self.assertIn(expected.get(tid, "封边完成"), dock.feedback_label.text())
                self.assertEqual(services[tid].run_called, tid != "delete_plus_layers")

        gate = threading.Event()
        gate.set()
        failures = {tid: _GatedDirectService(tid, gate, fail=True) for tid in direct_ids}
        dock = self._track(DockWindow(_CustomDockService(failures), preview_mode=True))
        dock._poll_timer.stop()
        for tid in direct_ids:
            with self.subTest(tool_id=tid, fail=True):
                dock._on_click_tool(dock._tools_by_id[tid])
                self.assertTrue(dock.wait_for_launches())
                self.assertEqual(failures[tid].calls, 1)
                self.assertEqual(dock._skeleton_windows, {})
                self.assertEqual(self._live_skeletons(), [])
                self.assertIn("模拟直执行读取失败", dock.feedback_label.text())
                self.assertTrue(dock._feedback_is_error)

    def test_run_if_ready_without_result_opens_window_without_a_second_run(self) -> None:
        service = mock.Mock(spec=["run_if_ready", "load_context", "run"])
        pair = FengbianLayerStatus("t", "t++", "gtl", True, True)
        context = FengbianContext("JOB1", "set", "set", "SET封边", (pair,))
        service.run_if_ready.return_value = context, None
        tool_id = "fengbian_set"
        dock = self._track(DockWindow(_CustomDockService({tool_id: lambda: service}), preview_mode=True))
        dock._poll_timer.stop()
        dock._on_click_tool(dock._tools_by_id[tool_id])
        self.assertTrue(dock.wait_for_launches())
        self.assertIn(tool_id, dock._open_windows)
        service.run_if_ready.assert_called_once_with()
        service.load_context.assert_not_called()
        service.run.assert_not_called()

    def test_load_failure_shows_error_banner_and_retry_recovers_real_window(self) -> None:
        preview = _PreviewDockService()
        gate = threading.Event()
        gate.set()
        gated_svc = _GatedMakeDwgService(preview.create_tool_service("makedwg"), gate=gate, fail_times=1)
        dock = self._track(DockWindow(_CustomDockService({"makedwg": gated_svc}), preview_mode=True))
        dock._poll_timer.stop()
        tool = dock._tools_by_id["makedwg"]
        btn = dock._tool_buttons["makedwg"]

        # 快速失败时按需创建错误窗
        dock._on_click_tool(tool)
        self.assertNotIn("makedwg", dock._skeleton_windows)
        self.assertTrue(dock.wait_for_launches())
        self.assertNotIn("makedwg", dock._skeleton_timers)
        self.assertNotIn("makedwg", dock._open_windows)
        self.assertIn("makedwg", dock._skeleton_windows)
        self.assertTrue(btn._loading_lbl.isHidden())
        self.assertTrue(btn._open_dot.isHidden())

        skeleton = dock._skeleton_windows["makedwg"]
        self._assert_skeleton_size(skeleton, 640, 700)
        self.assertTrue(skeleton.isVisible())
        self.assertTrue(skeleton.is_error)
        self.assertFalse(skeleton.is_loading)
        self.assertFalse(skeleton._header_card._busy)
        self.assertEqual(skeleton.error_banner.level, "danger")
        self.assertIn("模拟上下文读取失败 #1", skeleton.error_banner.label.text())
        self.assertTrue(skeleton.btn_retry.isVisible())
        self.assertTrue(skeleton.btn_retry.isEnabled())
        self.assertTrue(skeleton.btn_copy.isVisible())

        # 复制报错按钮工作正常
        skeleton.btn_copy.click()
        self.assertIn("模拟上下文读取失败 #1", QApplication.clipboard().text())

        # 点击「重试 / 刷新」主按钮：先恢复加载态，放行后切入真实窗体
        gate.clear()
        skeleton.btn_retry.click()
        self.assertTrue(skeleton.is_loading)
        self.assertFalse(skeleton.is_error)
        self.assertTrue(skeleton._header_card._busy)
        self.assertIn("makedwg", dock._loading_tools)

        gate.set()
        self.assertTrue(dock.wait_for_launches())
        self.assertNotIn("makedwg", dock._skeleton_windows)
        self.assertIn("makedwg", dock._open_windows)
        self.assertTrue(dock._open_windows["makedwg"].dialog.isVisible())
        self.assertEqual(gated_svc.calls, 2)

        del skeleton
        self._drain_events()
        self.assertEqual(self._live_skeletons(), [])

    def test_clicking_dock_button_in_error_state_triggers_retry(self) -> None:
        preview = _PreviewDockService()
        gate = threading.Event()
        gate.set()
        gated_svc = _GatedMakeDwgService(preview.create_tool_service("makedwg"), gate=gate, fail_times=1)
        dock = self._track(DockWindow(_CustomDockService({"makedwg": gated_svc}), preview_mode=True))
        dock._poll_timer.stop()
        tool = dock._tools_by_id["makedwg"]

        dock._on_click_tool(tool)
        self.assertTrue(dock.wait_for_launches())
        self.assertTrue(dock._skeleton_windows["makedwg"].is_error)

        # 再次点击侧栏工具按钮直接触发重试并成功打开真实窗体
        dock._on_click_tool(tool)
        self.assertTrue(dock.wait_for_launches())
        self.assertIn("makedwg", dock._open_windows)
        self.assertNotIn("makedwg", dock._skeleton_windows)
        self.assertEqual(gated_svc.calls, 2)

    def test_manual_close_skeleton_cancels_inflight_load_without_ghost_window(self) -> None:
        preview = _PreviewDockService()
        gate = threading.Event()
        gated_svc = _GatedMakeDwgService(preview.create_tool_service("makedwg"), gate=gate)
        dock = self._track(DockWindow(_CustomDockService({"makedwg": gated_svc}), preview_mode=True))
        dock._poll_timer.stop()
        tool = dock._tools_by_id["makedwg"]
        btn = dock._tool_buttons["makedwg"]

        dock._on_click_tool(tool)
        self.assertTrue(gated_svc.entered.wait(timeout=2.0))
        self._wait_for_skeleton(dock, "makedwg")
        skeleton = dock._skeleton_windows["makedwg"]

        # 用户在 load_context 返回前手动关闭骨架窗体
        self.assertTrue(skeleton.close())
        self.assertTrue(skeleton.cancelled)
        self.assertNotIn("makedwg", dock._skeleton_windows)
        self.assertNotIn("makedwg", dock._loading_tools)
        self.assertTrue(btn._loading_lbl.isHidden())
        self.assertTrue(btn._open_dot.isHidden())

        # 放行过期后台返回，等待线程完成并派发事件：绝不弹出鬼影窗体
        gate.set()
        self.assertTrue(gated_svc.finished.wait(timeout=2.0))
        del skeleton
        self._drain_events()
        time.sleep(0.03)
        self._drain_events()

        self.assertNotIn("makedwg", dock._open_windows)
        self.assertEqual(self._live_skeletons(), [])
        ghost_titles = [
            w.windowTitle() for w in QApplication.topLevelWidgets()
            if w is not dock and tool.name in w.windowTitle()
        ]
        self.assertEqual(ghost_titles, [])

    def test_line_check_via_skeleton_preserves_phase3_single_rpc_preferred_step(self) -> None:
        gate = threading.Event()
        line_svc = _GatedLineCheckService(gate)
        dock = self._track(DockWindow(_CustomDockService({"line_check": line_svc}), preview_mode=True))
        dock._poll_timer.stop()
        dock._tool_progress["line_check"] = {"job": "2P43217A0", "last_step": "pnl"}

        dock._on_click_tool(dock._tools_by_id["line_check"])
        self._wait_for_skeleton(dock, "line_check")
        self.assertIn("line_check", dock._skeleton_windows)
        self.assertTrue(dock._skeleton_windows["line_check"].is_loading)
        self.assertTrue(line_svc.entered.wait(timeout=2.0))

        gate.set()
        self.assertTrue(dock.wait_for_launches())
        self.assertEqual(line_svc.calls, [(None, "pnl")])
        self.assertNotIn("line_check", dock._skeleton_windows)
        self.assertIn("line_check", dock._open_windows)
        self.assertEqual(dock._open_windows["line_check"].dialog._context.step, "pnl")

    def test_changed_job_drops_previous_line_step_and_keeps_other_tool_memory(self) -> None:
        gate = threading.Event()
        gate.set()
        service = _GatedLineCheckService(gate)
        dock = self._track(DockWindow(_CustomDockService({"line_check": service}), preview_mode=True))
        dock._poll_timer.stop()
        dock._tool_progress["line_check"] = {"job": "OLD", "last_step": "pnl"}
        other = {"job": "OTHER", "last_step": "orig"}
        dock._tool_progress["analyze_width_spacing"] = dict(other)
        dock._on_click_tool(dock._tools_by_id["line_check"])
        self.assertTrue(dock.wait_for_launches())
        self.assertEqual(service.calls, [(None, "pnl"), (None, None)])
        context = dock._open_windows["line_check"].dialog._context
        self.assertEqual((context.job, context.step), ("2P43217A0", "edit"))
        self.assertEqual(dock._tool_progress["analyze_width_spacing"], other)

    def test_dock_close_cleans_up_all_open_skeletons(self) -> None:
        gate = threading.Event()
        gated_svc = _GatedMakeDwgService(_PreviewDockService().create_tool_service("makedwg"), gate=gate)
        services = {"makedwg": gated_svc, "char_edit": gated_svc}
        dock = self._track(DockWindow(_CustomDockService(services), preview_mode=True))
        dock._poll_timer.stop()

        dock._on_click_tool(dock._tools_by_id["makedwg"])
        self._wait_for_skeleton(dock, "makedwg")
        self.assertIn("makedwg", dock._skeleton_windows)
        dock._on_click_tool(dock._tools_by_id["char_edit"])
        timer = dock._skeleton_timers["char_edit"]
        self.assertTrue(timer.isActive())
        dock.close()
        self.assertFalse(timer.isActive())
        self.assertEqual(dock._skeleton_timers, {})
        gate.set()
        self.assertTrue(gated_svc.finished.wait(timeout=2.0))
        self._drain_events()
        self.assertEqual(dock._skeleton_windows, {})
        self.assertEqual(self._live_skeletons(), [])


if __name__ == "__main__":
    unittest.main()
