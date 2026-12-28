"""工作台选单到 Runner 的回归。默认组始终滞留在另一工单。"""

import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from xytd_cam import app_runner
from xytd_cam.core.active_editor import ActiveEditor
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_instance import GenesisInstance
from xytd_cam.core.genesis_windows import EditorWindows
from xytd_cam.core.job_scope import JobChoiceRequired
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request
from xytd_cam.ui.contracts import (
    AlignFrameContext, LayerMeta, OutputDrlRequest, OutputDrlResult, OutputTgzRequest,
)


class MultiJobTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd())))
        self.instance = GenesisInstance("1@LOCAL", 1, "get.exe", 42, 123)
        self.view = EditorWindows((100, 11, 17), frozenset({20, 21}), frozenset())
        self.jobs = ("alpha", "beta")
        self.steps = ("orig", "edit", "pnl")
        self.request = OutputDrlRequest("beta", "pnl", "unused", ("f01",))
        self.calls, self.writes, self.opened = [], [], []
        self.bad_group = self.busy = False
        gateway = GatewayClient(self.root / "gateway.exe")
        gateway._run = self.dispatch
        self.bridge = GenesisRpcBridge(gateway, lambda: self.root / "runner.exe", self.root)
        self.enterContext(patch("xytd_cam.core.gateway_client.local_instance", lambda *a: self.instance))
        self.enterContext(patch("xytd_cam.core.editor_binding.editor_windows", lambda _: self.view))
        self.enterContext(patch("xytd_cam.core.job_scope.editor_windows", lambda _: self.view))
        self.enterContext(patch("xytd_cam.core.rpc_bridge._dev_src_dir", return_value=None))
        self.enterContext(patch.object(app_runner, "setup_logging"))
        self.enterContext(patch("logging.Logger.exception"))
        self.enterContext(patch("xytd_cam.core.runner_job.runner_jobs", lambda *_: self.jobs))
        self.enterContext(patch("xytd_cam.modules.output_drl.OutputDrlService.run", side_effect=self.write))

    def write(self, request, **kwargs):
        self.writes.append((self.page, request.job, request.step))
        return OutputDrlResult(True)

    def dispatch(self, session, command="", *, timeout):
        if session == "WHO":
            return subprocess.CompletedProcess([], 0, self.instance.session, "")
        self.assertEqual(session, self.instance.session)
        if command.startswith("COM list_open_jobs,"):
            Path(command.partition("file=")[2]).write_text(
                "".join(f"{name} {session}\n" for name in self.jobs), "ascii")
        elif command.startswith("COM info,"):
            names = " ".join(f"'{name}'" for name in self.steps)
            Path(command.partition("out_file=")[2].partition(",")[0]).write_text(
                f"set gSTEPS_LIST = ({names})\n", "ascii")
        elif command.startswith("COM script_run,"):
            req, res = map(Path, command.partition("--rpc ")[2].split())
            tool, action, _, kwargs = decode_request(req.read_text("utf-8"))
            self.calls.append((tool, action, kwargs["_job_scope"]))
            if self.busy:
                return subprocess.CompletedProcess([], 0, "10004", "")
            self.page = ("alpha", "orig")
            client = Mock()
            client.aux.side_effect = self.bind
            client.communication_failed = False
            client.open_step.side_effect = self.open_step
            client.get_active_context.side_effect = lambda *, live: self.page
            client.resolve_context.side_effect = lambda *a, **kw: self.page
            client.list_steps.return_value = self.steps
            client.list_layers.return_value = (LayerMeta("f01", "board", "drill"),)
            with patch.object(app_runner, "GenesisClient", return_value=client):
                self.assertEqual(app_runner._dispatch_rpc(req, res, Mock()), 0)
        else:
            self.fail(f"不能用旧默认组覆盖明确选择：{command}")
        return subprocess.CompletedProcess([], 0, "0", "")

    def bind(self, command, *, group):
        self.assertEqual((command, group), ("set_group", "3"))
        if not self.bad_group:
            self.page = ("beta", "pnl")
        return "0", ""

    def automatic(self):
        self.view = replace(self.view, editors=frozenset({20}))
        self.identify = self.enterContext(patch("xytd_cam.core.job_scope.identify_editor",
                                                return_value=ActiveEditor("beta", "pnl", "3", self.view.host, 20)))
        service = create_rpc_service("output_drl", self.bridge, interactive=True)
        self.assertEqual(service._job_options(), ())
        return service

    def test_automatic_uses_existing_group_and_verifies_again_before_export(self):
        service = self.automatic()
        self.assertEqual(service.load_context().job, "beta")
        self.assertEqual(self.calls[-1][2], ("1@LOCAL", self.jobs, "beta", "pnl", "3"))
        binding, jobs, page, req = self.bridge._gateway._verified_editor
        self.assertEqual((binding, jobs, page), (self.bridge._gateway.editor_binding, self.jobs,
                                                self.identify.return_value))
        self.assertTrue(req.startswith("req_"))
        self.assertTrue(service.run(self.request).ok)
        self.bad_group = True
        with self.assertRaises(RpcError):
            service.run(self.request)
        self.assertEqual(self.writes, [(("beta", "pnl"), "beta", "pnl")])
        self.assertFalse(self.opened)

    def test_auto_mismatch_before_service_prompts_once_and_waits_for_choice(self):
        service = self.automatic()
        self.bad_group = True
        with self.assertRaises(JobChoiceRequired) as caught:
            service.load_context()
        self.assertEqual(caught.exception.args[0], tuple((name, self.steps) for name in self.jobs))
        self.assertFalse(self.opened or self.writes)
        self.assertIsNone(self.bridge._gateway._verified_editor)
        self.assertEqual(len(self.calls), 1)
        self.bad_group = False
        service._choose_job("alpha", "pnl")
        self.assertEqual(service.load_context().job, "alpha")
        self.assertEqual(self.opened, [("alpha", "pnl")])

    def test_auto_candidate_changes_before_dispatch_or_window_replaced_after_loading(self):
        service = self.automatic()
        self.identify.return_value = None
        with self.assertRaises(JobChoiceRequired):
            service.load_context()
        self.assertFalse(self.calls)
        service = self.automatic()
        service.load_context()
        self.view = replace(self.view, editors=frozenset({21}))
        with self.assertRaises(RpcError):
            service.load_context()
        self.assertEqual(len(self.calls), 1)

    def test_auto_busy_does_not_prompt_or_replay(self):
        service = self.automatic()
        self.busy = True
        with self.assertRaises(RpcError):
            service.load_context()
        self.assertEqual(len(self.calls), 1)

    def test_next_launch_after_default_reset_proves_prior_request_and_binds_again(self):
        self.view = replace(self.view, editors=frozenset({20}))
        first = self.automatic()
        first.load_context()
        req = self.bridge._gateway._verified_editor[-1]
        prefix = "log-genflex186a1.42"
        cursor = SimpleNamespace(prefix=prefix, path=self.root / prefix)
        commands = (f"script_run,name=runner.exe,params=--rpc rpc/{req} rpc/res.json (3)",
                    "set_group,group=3 (-1)", "display_get_conf,file=live (3)", "origin_on (-1)",
                    "display_get_conf,file=default (-1)", "set_group,group=0 (-1)")
        log = "".join("***********COMMAND    28Dec2026.200602.649 GFX 42 1 03.05 Windows\n"
                      + line + "\n" for line in commands)
        from xytd_cam.core import active_editor
        self.identify.side_effect = active_editor.identify_editor
        self.enterContext(patch.object(active_editor, "editor_windows", return_value=self.view))
        self.enterContext(patch.object(active_editor, "capture_genesis_log_cursor", return_value=cursor))
        self.enterContext(patch.object(active_editor, "_read_recent_genesis_log", return_value=log))
        second = create_rpc_service("output_drl", self.bridge, interactive=True)
        self.assertEqual(second._job_options(), ())
        self.assertEqual(second.load_context().job, "beta")
        self.assertEqual([route[-1] for _, _, route in self.calls], ["3", "3"])
        self.assertNotEqual(self.bridge._gateway._verified_editor[-1], req)
        self.assertFalse(self.opened or self.writes)
        third = create_rpc_service("output_drl", self.bridge, interactive=True)
        self.assertTrue(third._job_options(), "旧日志中没有第二次成功请求，不能证明页面连续性")

    def open_step(self, job, step, *, require_group):
        self.assertTrue(require_group)
        self.opened.append((job, step))
        if not self.bad_group:
            self.page = (job, step)

    def window(self, tool="output_drl", job="beta", step="pnl"):
        service = create_rpc_service(tool, self.bridge, interactive=True)
        self.assertEqual(service._job_options(), tuple((name, self.steps) for name in self.jobs))
        service._choose_job(job, step)
        return service

    def test_same_step_in_two_jobs_is_bound_per_window_even_when_default_group_stays_old(self):
        first = self.window()
        self.assertEqual(first.load_context().job, "beta")
        second = self.window("output_tgz", "alpha")
        self.assertEqual(second.load_context().job, "alpha")
        self.assertTrue(first.run(self.request).ok)
        self.assertEqual(self.opened, [("beta", "pnl"), ("alpha", "pnl"), ("beta", "pnl")])
        self.assertEqual(self.writes, [(("beta", "pnl"), "beta", "pnl")])
        with self.assertRaises(RpcError):
            second.run(OutputTgzRequest("beta", "unused"))
        self.assertEqual(len(self.calls), 3)

    def test_explicit_job_includes_template_and_allows_existing_step_control(self):
        service = self.window("align_frame")
        with patch("xytd_cam.modules.align_frame.AlignFrameService.load_context",
                   side_effect=lambda step=None: AlignFrameContext(self.page[0], step or self.page[1])):
            self.assertEqual(service.load_context().step, "pnl")
            self.assertEqual(service.load_context(step="edit").step, "edit")
        self.assertEqual(self.calls[-1][2], ("1@LOCAL", self.jobs, "beta", "pnl"))

    def test_no_implicit_choice_no_rebinding_no_custom_scope(self):
        service = create_rpc_service("output_drl", self.bridge, interactive=True)
        service._job_options()
        with self.assertRaises(RpcError):
            service.load_context()
        with self.assertRaises(RuntimeError):
            service._choose_job("beta", "other")
        service._choose_job("beta", "edit")
        with self.assertRaises(RuntimeError):
            service._choose_job("alpha", "pnl")
        with self.assertRaises(RpcError):
            service.load_context(_job_scope=("1@LOCAL", self.jobs, "alpha", "orig"))
        self.assertFalse(self.calls)

    def test_roster_changes_during_choice_or_after_single_load_require_reopening(self):
        service = self.window()
        self.jobs = ("beta",)
        with self.assertRaises(RpcError):
            service.load_context()
        other = create_rpc_service("output_tgz", self.bridge, interactive=True)
        self.assertEqual(other._job_options(), ())
        self.jobs = ("alpha", "beta")
        with self.assertRaises(RpcError):
            other.load_context()
        self.assertFalse(self.calls)

    def test_new_instance_lost_window_missing_step_or_changed_request_stops_before_dispatch(self):
        for change in ("instance", "window", "step", "request", "jobs"):
            with self.subTest(change=change):
                service = self.window()
                service.load_context()
                old = self.instance, self.view, self.steps, self.jobs
                request = self.request
                if change == "instance":
                    self.instance = replace(self.instance, created=124)
                elif change == "window":
                    self.view = replace(self.view, editors=frozenset({21}))
                elif change == "step":
                    self.steps = ("orig",)
                elif change == "jobs":
                    self.jobs = ("alpha",)
                else:
                    request = replace(request, job="alpha")
                count = len(self.calls)
                with self.assertRaises(RpcError):
                    service.run(request)
                self.instance, self.view, self.steps, self.jobs = old
                with self.assertRaises(RpcError):
                    service.run(self.request)
                self.assertEqual(len(self.calls), count)
                self.assertFalse(self.writes)

    def test_wrong_group_at_execution_and_failed_refresh_never_authorize_write(self):
        service = self.window()
        service.load_context()
        self.bad_group = True
        with self.assertRaises(RpcError):
            service.run(self.request)
        with self.assertRaises(RpcError):
            service.load_context()
        self.bad_group = False
        with self.assertRaises(RpcError):
            service.run(self.request)
        self.assertFalse(self.writes)

    def test_group_switching_is_not_replayed_on_busy(self):
        service = self.window()
        self.busy = True
        with self.assertRaises(RpcError):
            service.load_context()
        self.assertEqual(len(self.calls), 1)

    def test_other_tool_observing_window_loss_revokes_old_export(self):
        export = self.window("output_tgz")
        export.load_context()
        self.view = replace(self.view, editors=frozenset({21}))
        self.window().load_context()
        with self.assertRaisesRegex(RpcError, "编辑窗口"):
            export.run(OutputTgzRequest("beta", "unused"))
        self.assertEqual(len(self.calls), 2)

    def test_only_identified_icons_of_other_open_jobs_may_stay_minimized(self):
        self.view = replace(self.view, editors=frozenset({20}), iconic=frozenset({21}),
                            editor_icons=frozenset({21}), icon_jobs=((21, "alpha"),))
        self.assertEqual(self.window().load_context().job, "beta")
        for name in ("beta", "unknown", ""):
            self.view = replace(self.view, icon_jobs=((21, name),))
            with self.subTest(name=name), self.assertRaisesRegex(RpcError, "最小化"):
                self.window().load_context()
        self.assertEqual(len(self.calls), 1)

    def test_failed_reload_before_runner_resolution_revokes_non_page_tools(self):
        export = self.window("output_tgz")
        export.load_context()
        with patch.object(self.bridge, "_runner_finder", return_value=None), self.assertRaises(RpcError):
            export.load_context()
        with self.assertRaises(RpcError):
            export.run(OutputTgzRequest("beta", "unused"))
        self.assertEqual(len(self.calls), 1)

    def test_no_jobs_still_confirms_idle_after_last_window_closed(self):
        service = self.window()
        service.load_context()
        binding = self.bridge._gateway._windows
        binding.bind("beta", "pnl")
        self.view = replace(self.view, editors=frozenset())
        self.jobs = ()
        with self.assertRaisesRegex(RpcError, "请先打开"):
            service.load_context()
        binding.require_not_lost("beta", "pnl")
        self.assertFalse(binding.needs_idle_check)
