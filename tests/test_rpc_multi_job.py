"""工作台选单到 Runner 的回归。默认组始终滞留在另一工单。"""

import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam import app_runner
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.genesis_instance import GenesisInstance
from xytd_cam.core.genesis_windows import EditorWindows
from xytd_cam.core.job_scope import JobChoiceRequired
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request
from xytd_cam.ui.contracts import (
    AlignFrameContext, LayerMeta, OutputDrlRequest, OutputDrlResult, OutputTgzRequest, OutputTgzResult,
)
from tests.temp_paths import temp_dir


def records(*commands):
    return "".join("***********COMMAND    28Dec2026.200602.649 GFX 42 1 03.05 Windows\n"
                   + command + "\n" for command in commands)


OPEN = records("open_entity,job=beta,type=step,name=pnl,iconic=no (-1)", "set_group,group=3 (-1)")
OTHER = records("open_entity,job=alpha,type=step,name=orig,iconic=no (-1)", "units,type=mm (0)")


class MultiJobTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(temp_dir()))
        self.instance = GenesisInstance("1@LOCAL", 1, "get.exe", 42, 123)
        self.view = EditorWindows((100, 11, 17), frozenset({20, 21}), frozenset())
        self.jobs = ("alpha", "beta")
        self.steps = ("orig", "edit", "pnl")
        self.request = OutputDrlRequest("beta", "pnl", "unused", ("f01",))
        self.calls, self.writes, self.opened = [], [], []
        self.groups = {"3": ("beta", "pnl"), "0": ("alpha", "orig")}
        self.bad_open = self.busy = False
        self.log = ""
        self.probes = 0
        self.bound = []
        gateway = GatewayClient(self.root / "gateway.exe")
        gateway._run = self.dispatch
        self.bridge = GenesisRpcBridge(gateway, lambda: self.root / "runner.exe", self.root)
        self.enterContext(patch("xytd_cam.core.gateway_client.local_instance", lambda *a: self.instance))
        self.enterContext(patch("xytd_cam.core.editor_binding.editor_windows", lambda _: self.view))
        self.enterContext(patch("xytd_cam.core.genesis_context.read_instance_log", lambda _: self.log))
        self.enterContext(patch("xytd_cam.core.genesis_client._temp_path", lambda name: self.root / name))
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
        elif command.startswith("COM display_get_conf,"):
            self.probes += 1
            return subprocess.CompletedProcess([], 0, "8008", "")
        elif command.startswith("COM script_run,"):
            req, res = map(Path, command.partition("--rpc ")[2].split())
            tool, action, _, kwargs = decode_request(req.read_text("utf-8"))
            self.calls.append((tool, action, kwargs["_job_scope"]))
            if self.busy:
                return subprocess.CompletedProcess([], 0, "10004", "")
            self.page = ("alpha", "orig")
            self.transport = Mock()
            self.transport.send_line.side_effect = self.send
            client = GenesisClient(self.transport)
            client.list_steps = Mock(return_value=self.steps)
            client.list_layers = Mock(return_value=(LayerMeta("f01", "board", "drill"),))
            with patch.object(app_runner, "GenesisClient", return_value=client):
                self.assertEqual(app_runner._dispatch_rpc(req, res, Mock()), 0)
        else:
            self.fail(f"不能用旧默认组覆盖明确选择：{command}")
        return subprocess.CompletedProcess([], 0, "0", "")

    def send(self, line):
        if line.strip() in ("@%#%@VOF", "@%#%@VON"):
            return
        command, *pairs = line.split(" ", 1)[1].split(",")
        params = dict(pair.split("=", 1) for pair in pairs)
        answer = ""
        if command == "open_entity":
            self.opened.append((params["job"], params["name"]))
            answer = "5"
            self.groups[answer] = ("alpha", "orig") if self.bad_open else self.opened[-1]
        elif command == "set_group":
            self.bound.append(params["group"])
            self.page = self.groups[params["group"]]
        elif command == "display_get_conf":
            Path(params["file"]).write_text(
                f"job={self.page[0]}\nstep={self.page[1]}\nlayers=\nx1=0\ny1=0\nx2=1\ny2=1\n"
                "width=on\nsr=no\nprofile=yes\nnegative=no\n", "ascii")
        else:
            self.fail(f"意外的管道命令 {command}")
        self.transport.recv_line.side_effect = ["0", answer]

    def automatic(self):
        self.log = OTHER + OPEN
        service = create_rpc_service("output_drl", self.bridge, interactive=True)
        self.assertEqual(service._job_options(), ())
        return service

    def test_automatic_uses_existing_group_and_verifies_again_before_export(self):
        service = self.automatic()
        self.assertEqual(service.load_context().job, "beta")
        self.assertEqual(self.calls[-1][2], ("1@LOCAL", "beta", "pnl", "3", "readonly_entity"))
        self.assertTrue(service.run(self.request).ok)
        self.assertEqual(self.bound, ["3", "3"])
        self.assertFalse(self.opened)
        self.assertEqual(self.probes, 0)
        self.groups["3"] = ("alpha", "orig")
        self.bad_open = True
        with self.assertRaises(RpcError):
            service.run(self.request)
        self.assertEqual(self.bound, ["3", "3", "3", "5"])
        self.assertEqual(self.opened, [("beta", "pnl")])
        self.assertEqual(self.writes, [(("beta", "pnl"), "beta", "pnl")])

    def test_stale_group_hint_only_reopens_and_verifies_on_execution(self):
        service = self.automatic()
        self.groups["3"] = ("alpha", "orig")
        self.assertEqual(service.load_context().job, "beta")
        self.assertEqual(self.bound, ["3"])
        self.assertFalse(self.opened)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.writes)
        self.assertTrue(service.run(self.request).ok)
        self.assertEqual(self.bound, ["3", "3", "5"])
        self.assertEqual(self.opened, [("beta", "pnl")])
        self.assertEqual(self.writes, [(("beta", "pnl"), "beta", "pnl")])

    def test_ambiguous_launch_waits_for_explicit_choice(self):
        service = create_rpc_service("output_drl", self.bridge, interactive=True)
        choices = tuple((name, self.steps) for name in self.jobs)
        self.assertEqual(service._job_options(), choices)
        self.assertEqual(self.probes, 1)
        with self.assertRaises(JobChoiceRequired) as caught:
            service.load_context()
        self.assertEqual(caught.exception.args[0], choices)
        self.assertFalse(self.calls or self.writes)
        service._choose_job("alpha", "pnl")
        self.assertEqual(service.load_context().job, "alpha")
        self.assertEqual(self.calls[-1][2][1:], ("alpha", "pnl", None, "readonly_entity"))
        self.assertFalse(self.opened)

    def test_refresh_resolves_current_job_on_replaced_window(self):
        service = self.automatic()
        service.load_context()
        self.view = replace(self.view, editors=frozenset({22}))
        self.log += records("editor_page_close (3)", "zoom_home (0)")
        self.assertEqual(service.load_context().job, "alpha")
        self.assertEqual(self.calls[-1][2], ("1@LOCAL", "alpha", "orig", "0", "readonly_entity"))
        with self.assertRaises(RpcError):
            service.run(self.request)
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(self.writes)

    def test_lost_candidate_before_first_dispatch_waits_for_choice(self):
        service = self.automatic()
        self.log += records("editor_page_close (3)", "editor_page_close (0)")
        with self.assertRaises(JobChoiceRequired) as caught:
            service.load_context()
        self.assertEqual(caught.exception.args[0], tuple((name, self.steps) for name in self.jobs))
        self.assertFalse(service._job_scope.loaded)
        self.assertFalse(self.calls or self.opened or self.writes)
        service._choose_job("beta", "edit")
        self.assertEqual(service.load_context().step, "edit")
        self.assertEqual(self.calls[-1][2][1:], ("beta", "edit", None, "readonly_entity"))
        self.assertFalse(self.opened)

    def test_closed_manual_choice_never_silently_switches_to_other_open_job(self):
        service = self.window()
        self.jobs = ("alpha",)
        self.log = OTHER
        with self.assertRaisesRegex(RpcError, "beta.*关闭"):
            service.load_context()
        self.assertFalse(service._job_scope.loaded)
        self.assertFalse(self.calls or self.bound or self.opened)

    def test_locked_target_survives_refresh_and_rechecks_entities_before_dispatch(self):
        from xytd_cam.modules.dock import DockService

        self.log = OTHER
        choices, active = DockService(bridge=self.bridge).list_open_targets()
        self.assertEqual(choices, tuple((name, self.steps) for name in self.jobs))
        self.assertEqual(active, ("alpha", "orig"))
        self.assertFalse(self.calls)
        service = create_rpc_service("output_drl", self.bridge, interactive=True)
        service._lock_target("BETA", "PNL")
        for self.log in ("", OTHER):
            context = service.load_context()
            self.assertEqual((context.job, context.step), ("beta", "pnl"))
            self.assertTrue(service._job_scope.locked)
        with self.assertRaisesRegex(RpcError, "已锁定"):
            service.run(replace(self.request, step="edit"))
        self.steps = ("orig", "edit")
        with self.assertRaisesRegex(RpcError, "已锁定的目标「beta/pnl」已关闭或不存在"):
            service.load_context()
        self.jobs = ("alpha",)
        with self.assertRaisesRegex(RpcError, "解除工作台锁定"):
            service.run(self.request)
        self.jobs = ()
        with self.assertRaisesRegex(RpcError, "已锁定的目标「beta/pnl」已关闭或不存在"):
            service.load_context()
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(self.opened or self.writes)

    def test_lock_cannot_redirect_current_page_tools_or_automatic_set_write(self):
        self.log = OPEN + OTHER
        for tool in ("select_pad", "delete_plus_layers", "fengbian_set"):
            with self.subTest(tool=tool):
                service = create_rpc_service(tool, self.bridge, interactive=True)
                service._lock_target("beta", "pnl")
                if tool == "fengbian_set":
                    with self.assertRaisesRegex(RpcError, "连片"):
                        service.run_if_ready()
                else:
                    with self.assertRaisesRegex(RpcError, "活动页"):
                        service.load_context()
        self.assertFalse(self.calls or self.opened or self.writes)

    def test_locked_role_tools_ignore_preferred_step_and_reject_step_drift(self):
        for tool in ("line_check", "prepare_origin", "gold_area"):
            with self.subTest(tool=tool):
                service = create_rpc_service(tool, self.bridge, interactive=True)
                service._lock_target("beta", "edit")
                kwargs = {"preferred_step": "orig"} if tool == "line_check" else {}
                context = service.load_context(**kwargs)
                self.assertEqual((context.job, context.step), ("beta", "edit"))
                with self.assertRaisesRegex(RpcError, "已锁定"):
                    service.load_context(step="orig")
        self.assertFalse(self.opened)

    def test_auto_busy_does_not_prompt_or_replay(self):
        service = self.automatic()
        self.busy = True
        with self.assertRaises(RpcError):
            service.load_context()
        self.assertEqual(len(self.calls), 1)

    def test_next_launch_after_default_reset_tracks_user_activity_only(self):
        first = self.automatic()
        first.load_context()
        self.log += records("script_run,name=runner.exe,params=--rpc req.json res.json (3)",
                            "set_group,group=0 (-1)", "zoom_home (0)", "origin_on (-1)",
                            "display_get_conf,file=default (-1)", "set_group,group=0 (-1)")
        second = create_rpc_service("output_drl", self.bridge, interactive=True)
        self.assertEqual(second._job_options(), ())
        self.assertEqual(second.load_context().job, "beta")
        self.log += records("zoom_home (0)")
        third = create_rpc_service("output_drl", self.bridge, interactive=True)
        self.assertEqual(third._job_options(), ())
        self.assertEqual(third.load_context().job, "alpha")
        self.assertEqual(self.bound, ["3", "3", "0"])
        self.assertFalse(self.opened or self.writes or self.probes)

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
        self.assertFalse(self.opened)
        self.assertEqual([route[1:] for _, _, route in self.calls], [
            ("beta", "pnl", None, "readonly_entity"), ("alpha", "pnl", None, "readonly_entity"),
        ])
        self.assertTrue(first.run(self.request).ok)
        self.assertEqual(self.opened, [("beta", "pnl")])
        self.assertEqual(self.writes, [(("beta", "pnl"), "beta", "pnl")])
        with self.assertRaises(RpcError):
            second.run(OutputTgzRequest("beta", "unused"))
        self.assertEqual(len(self.calls), 3)

    def test_explicit_job_includes_template_and_allows_existing_step_control(self):
        service = self.window("align_frame")
        with patch("xytd_cam.modules.align_frame.AlignFrameService._inspect",
                   side_effect=lambda job, step, layer: (AlignFrameContext(job, step, ready=True),)):
            self.assertEqual(service.load_context().step, "pnl")
            self.assertEqual(service.load_context(step="edit").step, "edit")
        self.assertEqual([route for _, _, route in self.calls], [
            ("1@LOCAL", "beta", "pnl", None, "readonly_entity"),
            ("1@LOCAL", "beta", "edit", None, "readonly_entity"),
        ])
        self.assertFalse(self.opened or self.bound)

    def test_no_implicit_choice_no_rebinding_no_custom_scope(self):
        service = create_rpc_service("output_drl", self.bridge, interactive=True)
        service._job_options()
        with self.assertRaises(RuntimeError):
            service._choose_job("beta", "other")
        service._choose_job("beta", "edit")
        with self.assertRaises(RuntimeError):
            service._choose_job("alpha", "pnl")
        with self.assertRaises(RpcError):
            service.load_context(_job_scope=("1@LOCAL", self.jobs, "alpha", "orig"))
        self.assertFalse(self.calls)

    def test_roster_changes_do_not_revoke_an_open_job(self):
        service = self.window()
        self.jobs = ("beta",)
        self.assertEqual(service.load_context().job, "beta")
        self.jobs = ("alpha", "beta", "gamma")
        self.assertTrue(service.run(self.request).ok)
        self.assertEqual(self.writes, [(("beta", "pnl"), "beta", "pnl")])
        self.assertEqual([route[1:3] for _, _, route in self.calls], [("beta", "pnl")] * 2)

    def test_new_instance_missing_step_or_changed_request_stops_before_dispatch(self):
        for change in ("instance", "step", "request", "jobs"):
            with self.subTest(change=change):
                service = self.window()
                service.load_context()
                old = self.instance, self.steps, self.jobs
                request = self.request
                if change == "instance":
                    self.instance = replace(self.instance, created=124)
                elif change == "step":
                    self.steps = ("orig",)
                elif change == "jobs":
                    self.jobs = ("alpha",)
                else:
                    request = replace(request, job="alpha")
                count = len(self.calls)
                with self.assertRaises(RpcError):
                    service.run(request)
                self.instance, self.steps, self.jobs = old
                self.assertEqual(len(self.calls), count)
                self.assertFalse(self.writes)
                self.assertTrue(service._job_scope.loaded)
                self.assertEqual((service._job_scope.job, service._job_scope.step), ("beta", "pnl"))

    def test_wrong_group_at_execution_and_failed_refresh_never_authorize_write(self):
        service = self.automatic()
        service.load_context()
        self.groups["3"] = ("alpha", "orig")
        self.bad_open = True
        with self.assertRaises(RpcError):
            service.run(self.request)
        # 只读刷新不再打开编辑页，因此用网关忙验证刷新失败后仍不能写入。
        self.busy = True
        with self.assertRaises(RpcError):
            service.load_context()
        self.bad_open = self.busy = False
        with self.assertRaises(RpcError):
            service.run(self.request)
        self.assertFalse(self.writes)
        self.assertTrue(service._job_scope.loaded)
        self.assertEqual(service.load_context().job, "beta")
        self.assertTrue(service.run(self.request).ok)
        self.assertEqual(self.writes, [(("beta", "pnl"), "beta", "pnl")])

    def test_group_switching_is_not_replayed_on_busy(self):
        service = self.window()
        self.busy = True
        with self.assertRaises(RpcError):
            service.load_context()
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(service._job_scope.loaded)

    def test_other_tools_window_change_does_not_revoke_old_export(self):
        export = self.window("output_tgz")
        export.load_context()
        self.view = replace(self.view, editors=frozenset({21}))
        self.window(job="alpha").load_context()
        request = OutputTgzRequest("beta", "unused")
        with patch("xytd_cam.modules.output_tgz.OutputTgzService.run", return_value=OutputTgzResult(True)) as run:
            self.assertTrue(export.run(request).ok)
            run.assert_called_once_with(request)
        self.assertEqual(self.page, ("beta", "pnl"))
        self.assertEqual(len(self.calls), 3)

    def test_minimized_recent_group_yields_to_expanded_group(self):
        self.view = replace(self.view, editors=frozenset({20}), iconic=frozenset({21}),
                            editor_icons=frozenset({21}), icon_pages=(("BETA", "PNL"),))
        service = self.automatic()
        self.assertEqual(service.load_context().job, "alpha")
        self.assertEqual(self.bound, ["0"])
        self.assertFalse(self.opened or self.probes)

    def test_failed_reload_before_runner_resolution_retains_non_page_tool_target(self):
        export = self.window("output_tgz")
        export.load_context()
        with patch.object(self.bridge, "_runner_finder", return_value=None), self.assertRaises(RpcError):
            export.load_context()
        self.assertTrue(export._job_scope.loaded)
        with patch("xytd_cam.modules.output_tgz.OutputTgzService.run", return_value=OutputTgzResult(True)):
            self.assertTrue(export.run(OutputTgzRequest("beta", "unused")).ok)
        self.assertEqual(self.page, ("beta", "pnl"))
        self.assertEqual(len(self.calls), 2)

    def test_no_jobs_blocks_dispatch_until_reopening_same_name(self):
        service = self.automatic()
        service.load_context()
        self.view = replace(self.view, editors=frozenset())
        self.jobs = ()
        with self.assertRaisesRegex(RpcError, "请先打开"):
            service.load_context()
        self.assertEqual(len(self.calls), 1)
        self.jobs = ("beta",)
        self.view = replace(self.view, editors=frozenset({25}))
        self.log += records("close_job,job=beta (-1)") + OPEN
        self.assertEqual(service.load_context().job, "beta")
        self.assertEqual(self.bound, ["3", "3"])
