"""真实工作台选单、窗口凭证和 RPC 编解码，模拟 Xmanager、日志和 Genesis 管道。"""

import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_instance import GenesisInstance
from xytd_cam.core.genesis_windows import EditorWindows
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.modules.origin_operations import OriginOperationsService
from xytd_cam.ui.contracts import AlignFrameContext, AlignFrameRequest, AlignFrameResult, OriginRequest

if __package__:
    from .origin_operation_fake import OperationsFake, isolate_step_naming
else:
    from origin_operation_fake import OperationsFake, isolate_step_naming


def windows(*handles, iconic=(), host=(1234, 5678, 10)):
    return EditorWindows(host, frozenset(handles), frozenset(iconic))


class RpcWindowChangeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="."))).resolve()
        isolate_step_naming(self, self.root)
        self.instance = GenesisInstance("7@SIM", 1, "get.exe", 301, 123456789)
        self.view = windows(1)
        self.log = ""
        self.open_page("orig", "0")
        self.client = OperationsFake()
        self.client.steps = ("orig", "set")
        self.roster = b"JobX 7@SIM\n"
        self.steps = "set gSTEPS_LIST = ('orig' 'set')\n"
        self.conf = ("job=JobX\nstep=orig\nlayers=gko;\nx1=0\ny1=0\nx2=8\ny2=5\n"
                     "width=on\nsr=no\nprofile=yes\nnegative=no\n")
        self.probes = 0
        self.sent = []
        self.after_run = None
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("禁止启动进程")))
        self.enterContext(patch("xytd_cam.core.rpc_bridge._dev_src_dir", return_value=None))
        self.enterContext(patch("xytd_cam.core.gateway_client.local_instance", lambda *_: self.instance))
        self.enterContext(patch("xytd_cam.core.editor_binding.editor_windows", self.read_windows))
        self.enterContext(patch("xytd_cam.core.genesis_context.read_instance_log", lambda _: self.log))
        gateway = GatewayClient(self.root / "gateway.exe")
        gateway._run = self.dispatch
        self.bridge = GenesisRpcBridge(gateway, lambda: self.root / "runner.exe", self.root)

    def record(self, command):
        self.log += f"***********COMMAND    28Dec2026.200113.967 GFX 301 7 03.05 Windows\n{command}\n"

    def open_page(self, step, group):
        self.record(f"open_entity,job=JobX,type=step,name={step},iconic=no (-1)")
        self.record(f"set_group,group={group} (-1)")

    def read_windows(self, instance):
        self.assertEqual(instance, self.instance)
        if isinstance(self.view, Exception):
            raise self.view
        return self.view

    def dispatch(self, session, command="", *, timeout):
        if session == "WHO":
            return subprocess.CompletedProcess([], 0, self.instance.session, "")
        self.assertEqual(session, self.instance.session)
        if command.startswith("COM script_run,"):
            req, res = map(Path, command.partition("--rpc ")[2].split())
            tool, action, args, kwargs = decode_request(req.read_text("utf-8"))
            route = kwargs.pop("_job_scope")
            self.assertEqual(route[:2], (session, "JobX"))
            self.sent.append((tool, action, route[2:]))
            if tool == "align_frame":
                result = (AlignFrameContext("JobX", route[2], ready=True)
                          if action == "load_context" else AlignFrameResult(True))
            else:
                self.client.active = "JobX", route[2]
                service = OriginOperationsService(self.client, action=tool)
                result = getattr(service, action)(*args, **kwargs)
            res.write_text(encode_response(True, result), "utf-8")
            if self.after_run and action == "run":
                self.after_run()
        else:
            path = Path(command.partition("file=")[2].partition(",")[0])
            self.assertTrue(path.is_relative_to(self.root))
            if command.startswith("COM list_open_jobs,"):
                if self.roster is not None:
                    path.write_bytes(self.roster)
            elif command.startswith("COM info,"):
                self.assertIn("-t job -e JobX -d STEPS_LIST", command)
                path.write_text(self.steps, "ascii")
            elif command.startswith("COM display_get_conf,"):
                self.probes += 1
                path.write_text(self.conf, "ascii")
            else:
                self.fail(command)
        return subprocess.CompletedProcess([], 0, "0", "")

    def load(self, tool="select_pad", step="orig"):
        window = create_rpc_service(tool, self.bridge)
        self.assertEqual(window._job_options(), ())
        context = window.load_context()
        self.assertEqual((context.job, context.step), ("JobX", step))
        if tool == "align_frame":
            return window, AlignFrameRequest("JobX", step)
        layers = ("gko+++",) if tool == "delete_plus_layers" else (context.work_layer,)
        return window, OriginRequest("JobX", step, tool, layers=layers)

    def blocked(self, call, *args):
        before = self.sent.copy()
        with self.assertRaises(RpcError) as caught:
            call(*args)
        self.assertEqual(self.sent, before)
        self.assertNotIn("可能已生效", str(caught.exception))
        return str(caught.exception)

    def confirmed(self, window, request):
        preview = window.preview(request)
        self.assertTrue(preview.ok and preview.requires_confirmation and preview.token)
        return replace(request, token=preview.token, confirmed=True)

    def test_no_editor_or_only_minimized_cannot_authorize_a_stale_default(self):
        window, request = self.load()
        for view in (windows(), windows(iconic=(1,)), windows(1, iconic=(1,)), RuntimeError("窗口核验失败")):
            with self.subTest(view=view):
                self.view = view
                self.blocked(window.run, request)
                self.assertTrue(window._job_scope.loaded)
        self.assertEqual(self.probes, 0)
        self.assertEqual(self.client.commands, [("get_work_layer", {})])
        self.view = windows(1)
        self.assertTrue(window.run(request).ok)

    def test_known_icon_excludes_only_its_page_even_in_same_job(self):
        self.open_page("set", "2")
        self.view = replace(windows(1, iconic=(2,)), editor_icons=frozenset({2}),
                            icon_pages=(("jobx", "SET"),))
        window, request = self.load()
        self.assertTrue(window.run(request).ok)
        self.assertEqual(self.sent[-1][2], ("orig", "0", "strict_existing"))
        self.view = replace(windows(2, iconic=(1,)), editor_icons=frozenset({1}),
                            icon_pages=(("JobX", "orig"),))
        self.blocked(window.run, request)
        self.assertEqual(window.load_context().step, "set")
        self.assertEqual(self.probes, 0)

    def test_reopened_same_name_uses_new_group_without_closing_job(self):
        window, request = self.load()
        self.record("editor_page_close (0)")
        self.view = windows()
        self.blocked(window.run, request)
        self.view = windows(2)
        self.open_page("orig", "9")
        self.assertEqual(window.load_context().step, "orig")
        self.assertTrue(window.run(request).ok)
        self.assertEqual(self.sent[-1][2], ("orig", "9", "strict_existing"))
        self.assertEqual(self.probes, 0)

    def test_other_window_can_open_and_close_without_revoking_delete_preview(self):
        window, request = self.load("delete_plus_layers")
        confirmed = self.confirmed(window, request)
        self.open_page("set", "2")
        self.view = windows(1, 2)
        self.load("align_frame", "set")
        self.record("editor_page_close (2)")
        self.view = windows(1)
        self.assertTrue(window.run(confirmed).ok)
        self.assertNotIn("gko+++", self.client.features)
        self.blocked(window.run, confirmed)

    def test_same_name_replacement_does_not_inherit_delete_token(self):
        window, request = self.load("delete_plus_layers")
        confirmed = self.confirmed(window, request)
        self.record("editor_page_close (0)")
        self.open_page("orig", "9")
        self.blocked(window.run, confirmed)
        self.assertIn("gko+++", self.client.features)
        self.assertEqual(window.load_context().step, "orig")
        self.blocked(window.run, confirmed)
        self.assertTrue(window.run(self.confirmed(window, request)).ok)
        self.assertEqual(self.sent[-1][2], ("orig", "9", "strict_existing"))

    def test_preview_does_not_grant_a_second_window_authority(self):
        first, request = self.load("delete_plus_layers")
        second, _ = self.load("delete_plus_layers")
        confirmed = self.confirmed(first, request)
        self.blocked(second.run, confirmed)
        self.assertTrue(first.run(confirmed).ok)
        self.assertEqual([action for _, action, _ in self.sent].count("run"), 1)

    def test_refresh_revokes_token_even_with_unchanged_job_and_group(self):
        window, request = self.load("delete_plus_layers")
        confirmed = self.confirmed(window, request)
        window.load_context()
        self.blocked(window.run, confirmed)
        self.assertIn("gko+++", self.client.features)

    def test_session_reuse_cannot_be_authorized_by_another_window(self):
        old, request = self.load()
        self.instance = replace(self.instance, created=self.instance.created + 1)
        self.load("align_frame")
        self.blocked(old.run, request)
        self.assertEqual(self.client.commands, [("get_work_layer", {})])

    def test_mixed_window_observations_never_authorize_dispatch(self):
        window, request = self.load()
        for changed in (windows(), windows(1, 2), windows(2), windows(1, host=(1234, 5679, 10)), None):
            with self.subTest(view=changed), patch(
                "xytd_cam.core.editor_binding.editor_windows", side_effect=(self.view, changed)
            ):
                self.blocked(window.run, request)
                self.assertTrue(window._job_scope.loaded)
        self.assertEqual(self.client.commands, [("get_work_layer", {})])
        self.assertTrue(window.run(request).ok)

    def test_broken_roster_or_missing_job_is_not_replaced_by_old_page(self):
        window, request = self.load()
        for reply in (None, b"", b"JobX 7@OTHER\n", b"JobX 7@SIM", b"JobX 7@SIM\njobx 7@SIM\n"):
            with self.subTest(reply=reply):
                self.roster = reply
                self.blocked(window.run, request)
                self.assertTrue(window._job_scope.loaded)
        self.assertEqual(self.probes, 0)
        self.roster = b"JobX 7@SIM\n"
        self.assertTrue(window.run(request).ok)

    def test_step_list_must_still_confirm_explicit_target(self):
        window, request = self.load("align_frame")
        for listing in ("set gSTEPS_LIST = ('set')\n", "set gSTEPS_LIST = ('orig' 'ORIG')\n", "truncated"):
            with self.subTest(listing=listing):
                self.steps = listing
                self.blocked(window.run, request)
                self.assertTrue(window._job_scope.loaded)
        self.steps = "set gSTEPS_LIST = ('orig')\n"
        self.assertTrue(window.run(request).ok)

    def test_window_loss_after_reply_does_not_replay_or_hide_a_completed_action(self):
        window, request = self.load()

        def close():
            self.record("editor_page_close (0)")
            self.view = windows()

        self.after_run = close
        self.assertTrue(window.run(request).ok)
        self.blocked(window.run, request)
        self.assertEqual([action for _, action, _ in self.sent], ["load_context", "run"])

    def test_display_fallback_alone_cannot_prove_an_existing_group(self):
        window, request = self.load()
        self.log = ""
        self.blocked(window.run, request)
        self.assertEqual(self.probes, 0)
        self.assertEqual(self.client.commands, [("get_work_layer", {})])
        self.load("align_frame")
        self.assertEqual(self.sent[-1][2], ("orig", None, "readonly_entity"))
        self.assertGreater(self.probes, 0)

    def test_single_step_fallback_is_not_current_page_authority(self):
        window, request = self.load()
        self.steps = "set gSTEPS_LIST = ('orig')\n"
        self.view = windows()
        self.blocked(window.run, request)
        self.assertEqual(self.probes, 0)
        self.assertEqual(self.client.commands, [("get_work_layer", {})])
