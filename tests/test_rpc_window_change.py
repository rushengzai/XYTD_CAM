"""同一 WHO、PID 和出生时间，独立与脚本回显均滞留旧页。全程模拟，禁止启动外部进程。"""

import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.genesis_windows import EditorWindows
from xytd_cam.core.rpc_bridge import RpcError, create_rpc_service

if __package__:
    from . import test_rpc_instance_change as cases
else:
    import test_rpc_instance_change as cases


def windows(*handles, iconic=(), host=(1234, 5678, 10)):
    return EditorWindows(host, frozenset(handles), frozenset(iconic))


class RpcWindowChangeTests(unittest.TestCase):
    def setUp(self):
        self.sim = cases.RpcInstanceChangeTests()
        self.addCleanup(self.sim.doCleanups)
        self.sim.setUp()
        self.addCleanup(self.sim.tearDown)
        self.enterContext(patch("xytd_cam.core.editor_binding.editor_windows", side_effect=self._read))
        self.sim.gateway._run = self._dispatch
        self.live, self.change, self.on_read = windows(1), {}, 0
        self.jobs, self.queries = b"", 0

    def _read(self, instance):
        self.on_read += 1
        self.live = self.change.get(self.on_read, self.live)
        if isinstance(self.live, Exception):
            raise self.live
        return self.live

    def _dispatch(self, session, command="", *, timeout):
        if not command.startswith("COM list_open_jobs,file="):
            return self.sim.dispatch(session, command, timeout=timeout)
        self.queries += 1
        path = Path(command.partition("file=")[2])
        self.assertTrue(path.is_relative_to(self.sim.folder))
        if isinstance(self.jobs, bytes):
            path.write_bytes(self.jobs)
        return subprocess.CompletedProcess([], 0, self.jobs if isinstance(self.jobs, str) else "0", "")

    def _reload(self):
        # 同名页恢复只允许在同一宿主两次观察均无编辑页，且 Gateway 确认无工单后。
        self.live = windows()
        probe = create_rpc_service("output_drl", self.sim.bridge)
        self.sim.assert_blocked(probe.load_context)
        self.live = windows(1)
        self.assertEqual(probe.load_context().step, "orig")

    def test_lost_page_blocks_all_old_tools_and_same_echo_on_new_windows(self):
        for tool in cases._TOOLS:
            with self.subTest(tool=tool):
                old, request = self.sim.load(tool)
                commands = self.sim.pages[self.sim.current].commands
                self.assertEqual(commands, [("get_work_layer", {})] if tool == "select_pad" else [])
                commands.clear()  # 仅统计失页后的调用。
                self.live = windows(2)
                error = self.sim.assert_blocked(old.run, request)
                self.assertIn("未派发", str(error))
                self.assertNotIn("可能已生效", str(error))
                self.assertIn("orig", str(self.sim.assert_blocked(old.load_context)))
                other = create_rpc_service("add_mark_smt", self.sim.bridge)
                self.sim.assert_blocked(other.load_context)
                self._reload()
                self.sim.assert_blocked(old.run, request)
                self.assertFalse(self.sim.pages[self.sim.current].commands)

    def test_loss_before_query_return_before_dispatch_and_before_busy_retry(self):
        for offset in (2, 3, 4):
            with self.subTest(offset=offset), patch.object(cases.rpc_bridge.time, "sleep"):
                old, _ = self.sim.load("output_drl")
                self.change[self.on_read + offset] = windows(2)
                self.sim.busy = offset == 4
                sent = len(self.sim.rpc)
                with self.assertRaises(RpcError):
                    old.load_context()
                self.assertEqual(len(self.sim.rpc) - sent, int(offset == 4))
                self.sim.assert_blocked(old.load_context)
                self._reload()

    def test_old_delete_preview_cannot_revive_after_other_tool_rebinds(self):
        window, request = self.sim.load("delete_plus_layers")
        self.live = windows(1, 2)
        self.sim.load("output_drl")
        self.live = windows(1)
        self.sim.load("add_mark_smt")
        self.sim.assert_blocked(window.run, request)
        self.assertEqual(window.load_context().step, "orig")
        self.sim.assert_blocked(window.run, request)
        preview = window.preview(replace(request, token="", confirmed=False))
        self.assertTrue(window.run(replace(request, token=preview.token)).ok)
        self.assertEqual([t for _, t, a in self.sim.rpc if a == "run"], ["delete_plus_layers"])

    def test_normal_opening_a_child_page_allows_parent_check(self):
        old, request = self.sim.load("output_drl")
        self.live = windows(1, 2)
        self.assertTrue(old.run(request).ok)
        self.live = windows(1)
        self.sim.assert_blocked(old.run, request)
        self.assertEqual(old.load_context().step, "orig")
        self.assertTrue(old.run(request).ok)

    def test_ambiguous_initial_pair_and_reused_handle_never_guessed(self):
        self.live = windows(1, 2)
        window, request = self.sim.load("delete_plus_layers")
        self.live = windows(2)
        self.sim.assert_blocked(window.run, request)
        self.live = windows(1, 2)
        self.sim.assert_blocked(window.load_context)
        self._reload()
        self.sim.assert_blocked(window.run, request)

    def test_verified_host_may_not_fall_back_after_visibility_or_title_loss(self):
        for lost in (None, RuntimeError("读窗失败"), windows(iconic=(1,)), windows(1, iconic=(1,))):
            with self.subTest(lost=lost):
                old, request = self.sim.load("select_pad")
                self.live = lost
                self.sim.assert_blocked(old.run, request)
                self.sim.assert_blocked(old.load_context)
                self.live = windows(1)
                self.sim.assert_blocked(old.run, request)
                self.assertEqual(old.load_context().step, "orig")

    def test_same_hwnd_but_host_restarted_cannot_dispatch(self):
        old, request = self.sim.load("align_frame")
        self.live = windows(1, host=(1234, 5679, 10))
        self.sim.assert_blocked(old.run, request)
        self.sim.assert_blocked(old.load_context)

    def test_existing_job_bad_reply_no_file_and_iconic_shell_do_not_clear_lost_page(self):
        for jobs, shell in ((b"JobX 7@SIM.SIM\n", ()), ("0", ()), ("8008", ()), (b"", (3,))):
            with self.subTest(jobs=jobs, shell=shell):
                old, request = self.sim.load("delete_plus_layers")
                self.live = windows(iconic=shell)
                self.jobs = jobs
                self.sim.assert_blocked(old.run, request)
                self.sim.assert_blocked(old.load_context)
                self.live = windows(2)
                self.sim.assert_blocked(old.load_context)
                self.jobs = b""
                self._reload()

    def test_editor_opens_during_idle_check(self):
        old, _ = self.sim.load("output_drl")
        self.live = windows()
        self.change[self.on_read + 2] = windows(2)
        self.sim.assert_blocked(old.load_context)
        self.assertEqual(self.queries, 1)
        self.sim.assert_blocked(old.load_context)

    def test_never_reuse_an_earlier_idle_frame_and_ignore_a_new_inspection_error_or_icon(self):
        for view in (RuntimeError("首帧不明"), windows(iconic=(3,))):
            with self.subTest(view=view):
                old, _ = self.sim.load("output_drl")
                self.live = windows()
                self.jobs = b"JobX 7@SIM.SIM\n"
                self.sim.assert_blocked(old.load_context)
                self.jobs = b""
                before = self.queries
                self.live = view
                self.change[self.on_read + 2] = windows()
                self.sim.assert_blocked(old.load_context)
                self.assertEqual(self.queries, before)
                self.change.clear()
                self.live = windows(2)
                self.sim.assert_blocked(old.load_context)
                self._reload()

    def test_switch_from_unsupported_to_visible_host_cannot_authorize_a_mixed_load(self):
        for offset in (2, 3, 4):
            with self.subTest(offset=offset):
                self.live = None
                self.change[self.on_read + offset] = windows(1, 2)
                tool = create_rpc_service("output_drl", self.sim.bridge)
                if offset < 4:
                    self.sim.assert_blocked(tool.load_context)
                else:
                    old, request = self.sim.load("output_drl")
                    self.sim.assert_blocked(old.run, request)
                self.live = windows(2)
                self.sim.assert_blocked(tool.load_context)
                self._reload()
                self.sim.gateway = cases.GatewayClient(self.sim.folder / "gateway.exe")
                self.sim.gateway._run = self._dispatch
                self.sim.bridge._gateway = self.sim.gateway

    def test_suspect_editor_icon_before_first_observation_never_grants_a_new_binding(self):
        self.live = replace(windows(1, iconic=(2,)), editor_icons=frozenset({2}))
        tool = create_rpc_service("delete_plus_layers", self.sim.bridge)
        self.sim.assert_blocked(tool.load_context)
        self.live = windows(1, iconic=(2,))
        self.assertEqual(tool.load_context().step, "orig")

    def test_returned_manual_action_is_not_replayed_if_target_disappears(self):
        for tool in ("align_frame", "add_mark_smt", "output_drl"):
            for during in (True, False):
                with self.subTest(tool=tool, post=during):
                    old, request = self.sim.load(tool)
                    if tool != "output_drl":
                        old.load_context(step="set")
                    if not during:
                        self.change[self.on_read + 4] = windows(1, 2)
                    item = replace(request, step="set")
                    count = len(self.sim.rpc)
                    self.assertTrue(old.run(item).ok)
                    self.assertEqual(len(self.sim.rpc), count + 1)
                    self.live = windows(1)
                    with patch.object(cases, "_DISPLAY", cases._DISPLAY.replace("step=orig", "step=set")):
                        self.sim.assert_blocked(old.run, item)
                        self.sim.assert_blocked(old.load_context)
                    self._reload()

    def test_mismatched_single_window_and_manual_target_cannot_authorize_a_write(self):
        old, request = self.sim.load("output_drl")
        with patch.object(cases, "_DISPLAY", cases._DISPLAY.replace("step=orig", "step=set")):
            self.sim.assert_blocked(old.run, replace(request, step="set"))

    def test_drill_conflict_does_not_replace_an_already_confirmed_page(self):
        old, request = self.sim.load("output_drl")
        with patch.object(cases, "_DISPLAY", cases._DISPLAY.replace("step=orig", "step=set")):
            self.sim.assert_blocked(old.load_context)
        self.sim.assert_blocked(old.run, request)
        self.assertEqual(old.load_context().step, "orig")

    def test_failed_drill_load_still_records_a_subsequently_closed_window(self):
        window = create_rpc_service("output_drl", self.sim.bridge)
        with patch.object(cases, "_DISPLAY", cases._DISPLAY.replace("step=orig", "step=set")):
            with self.assertRaisesRegex(RpcError, "set.*orig"):
                window.load_context()
            self.live = windows(2)
            self.assertIn("可能已关闭", str(self.sim.assert_blocked(window.load_context)))
        self._reload()

    def test_drill_recheck_rejects_new_editor_or_loss_during_both_probes(self):
        for offset, view in ((4, windows(1, 2)), (4, windows(2)), (5, windows(2))):
            with self.subTest(offset=offset, view=view.editors):
                self.live = windows(1)
                self.sim.gateway = cases.GatewayClient(self.sim.folder / "gateway.exe")
                self.sim.bridge._gateway = self.sim.gateway
                window = create_rpc_service("output_drl", self.sim.bridge)
                self.change[self.on_read + offset] = view
                before = len(self.sim.rpc)
                # Runner 返回 orig。首次独立回显仍为 set，第二次回显即使为 orig 也不能越过窗口变化。
                def dispatch(session, command="", *, timeout):
                    if command.startswith("COM display_get_conf") and len(self.sim.rpc) == before:
                        with patch.object(cases, "_DISPLAY", cases._DISPLAY.replace("step=orig", "step=set")):
                            return self._dispatch(session, command, timeout=timeout)
                    return self._dispatch(session, command, timeout=timeout)

                self.sim.gateway._run = dispatch
                with self.assertRaises(RpcError):
                    window.load_context()
                self.assertEqual(len(self.sim.rpc), before + 1)
                self.assertEqual(self.live, view)
                if 1 not in view.editors:
                    with patch.object(cases, "_DISPLAY", cases._DISPLAY.replace("step=orig", "step=set")):
                        self.sim.assert_blocked(window.load_context)

    def test_addition_between_query_and_final_dispatch_stops_script(self):
        window, request = self.sim.load("select_pad")
        self.change[self.on_read + 3] = windows(1, 2)
        self.sim.assert_blocked(window.run, request)
        self.assertEqual(window.load_context().step, "orig")
        self.assertTrue(window.run(request).ok)
