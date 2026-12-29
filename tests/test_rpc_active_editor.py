"""工作台当前页保护、图纸选步及窗口凭证，通过实际 RPC 文件与内存工单验证。"""

import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.modules.origin_operations import OriginOperationsService
from xytd_cam.ui.contracts import (
    AddMarkSmtContext, AddMarkSmtRequest, AlignFrameContext, AlignFrameRequest,
    MakeDwgContext, MakeDwgExportRequest, MakeDwgRequest, MakeDwgResult, OriginRequest,
)
from tests.origin_operation_fake import OperationsFake, isolate_step_naming
from tests.rpc_transport_cases import rpc_paths, scoped_context, simulated_instance
from tests.temp_paths import temp_dir


class RpcActiveEditorTests(unittest.TestCase):
    tools = ("makedwg", "makedwg_smt", "align_frame", "add_mark_smt")

    def setUp(self):
        self.folder = Path(self.enterContext(temp_dir())).resolve()
        isolate_step_naming(self, self.folder)
        self.enterContext(simulated_instance())
        self.enterContext(patch("xytd_cam.core.rpc_bridge._dev_src_dir", return_value=None))
        self.resolve = self.enterContext(scoped_context("JobX", "orig", ("orig", "edit", "set"), "7@SIM"))
        self.initial = self.resolve.return_value
        self.gateway = GatewayClient(self.folder / "gateway.exe")
        self.gateway._run = self.dispatch
        self.bridge = GenesisRpcBridge(self.gateway, lambda: self.folder / "Runner.exe", self.folder)
        self.clients = {"7@SIM": OperationsFake(), "8@SIM": OperationsFake()}
        self.scripts = []
        self.bad_step = None

    def dispatch(self, session, command, *, timeout):
        self.assertEqual(session, self.resolve.return_value.instance.session)
        self.assertTrue(command.startswith("COM script_run,name="))
        req, res = rpc_paths(command.partition("params=")[2])
        self.assertEqual(req.parent, self.folder)
        tool, action, args, kwargs = decode_request(req.read_text("utf-8"))
        route = kwargs.pop("_job_scope")
        self.assertEqual(route[:2], (session, "JobX"))
        self.scripts.append((session, tool, action, route[2]))
        if tool in ("delete_plus_layers", "select_pad"):
            self.assertEqual(route[2:], ("orig", "1", "strict_existing"))
            service = OriginOperationsService(self.clients[session], action=tool)
            result = getattr(service, action)(*args, **kwargs)
        elif action != "load_context":
            result = MakeDwgResult(True) if tool.startswith("makedwg") else "sent"
        elif tool.startswith("makedwg"):
            self.assertEqual(kwargs["expected_editor"], route[1:3])
            result = MakeDwgContext("JobX", self.bad_step or route[2], steps=("orig", "edit", "set"))
        else:
            self.assertNotIn("expected_editor", kwargs)
            context = AlignFrameContext if tool == "align_frame" else AddMarkSmtContext
            result = context("JobX", self.bad_step or route[2], ready=True)
        res.write_text(encode_response(True, result), "utf-8")
        return subprocess.CompletedProcess([], 0, "0", "")

    def tearDown(self):
        self.assertFalse(list(self.folder.iterdir()))

    def load_origin(self, tool):
        window = create_rpc_service(tool, self.bridge)
        ctx = window.load_context()
        self.assertTrue(ctx.ready)
        layers = ("gko+++",) if tool == "delete_plus_layers" else (ctx.work_layer,)
        request = OriginRequest(ctx.job, ctx.step, tool, layers=layers)
        if tool == "delete_plus_layers":
            preview = window.preview(request=request)
            self.assertTrue(preview.ok and preview.requires_confirmation and preview.token)
            request = replace(request, token=preview.token, confirmed=True)
        return window, request

    def test_old_page_is_rejected_for_each_protected_action(self):
        for tool, action in (("select_pad", "run"), ("delete_plus_layers", "preview"), ("delete_plus_layers", "run")):
            for change in ({"step": "edit"}, {"job": "other"}):
                with self.subTest(tool=tool, action=action, change=change):
                    self.resolve.return_value = self.initial
                    window, req = self.load_origin(tool)
                    self.resolve.return_value = replace(self.initial, **change)
                    before = list(self.scripts)
                    with self.assertRaisesRegex(RpcError, "活动页"):
                        getattr(window, action)(request=req)
                    self.assertEqual(self.scripts, before)

    def test_old_window_cannot_follow_another_tools_session_change(self):
        for tool in ("delete_plus_layers", "select_pad"):
            with self.subTest(tool=tool):
                self.resolve.return_value = self.initial
                window, req = self.load_origin(tool)
                self.resolve.return_value = replace(self.initial, instance=replace(self.initial.instance, session="8@SIM"))
                create_rpc_service("align_frame", self.bridge).load_context()
                self.assertEqual(self.gateway.current_session, "8@SIM")
                before = list(self.scripts)
                with self.assertRaises(RpcError):
                    window.run(req)
                self.assertEqual(self.scripts, before)
                self.assertTrue(window.load_context().ready)
                if tool == "delete_plus_layers":
                    with self.assertRaises(RpcError):
                        window.run(req)
                    preview = window.preview(replace(req, token="", confirmed=False))
                    req = replace(req, token=preview.token)
                self.assertTrue(window.run(request=req).ok)
                write = "delete_layer" if tool == "delete_plus_layers" else "filter_area_end"
                self.assertNotIn(write, [name for name, _ in self.clients["7@SIM"].commands])
                self.assertEqual([name for name, _ in self.clients["8@SIM"].commands].count(write), 1)

    def test_failed_refresh_or_preview_revokes_token_before_resolving_runner(self):
        for action in ("load_context", "preview"):
            with self.subTest(action=action):
                window, req = self.load_origin("delete_plus_layers")
                before = list(self.scripts)
                with patch.object(self.bridge, "_runner_finder", return_value=None), self.assertRaises(RpcError) as exc:
                    if action == "load_context":
                        window.load_context()
                    else:
                        window.preview(replace(req, token="", confirmed=False))
                self.assertEqual(exc.exception.code, "runner_missing")
                with self.assertRaisesRegex(RpcError, "预览已失效"):
                    window.run(req)
                self.assertEqual(self.scripts, before)
                self.assertIn("gko+++", self.clients["7@SIM"].features)

    def test_failed_manual_load_does_not_commit_a_stale_step(self):
        for tool in self.tools:
            with self.subTest(tool=tool):
                window = create_rpc_service(tool, self.bridge)
                window.load_context()
                with patch.object(self, "bad_step", "edit"), self.assertRaises(RpcError):
                    window.load_context(step="set")
                self.assertEqual(window._job_scope.step, "orig")
                self.assertEqual(window.load_context(step="set").step, "set")

    def test_wrong_context_type_cannot_authorize_a_request_for_the_same_page(self):
        for tool in (*self.tools, "select_pad", "delete_plus_layers", "output_drl"):
            with self.subTest(tool=tool):
                window = create_rpc_service(tool, self.bridge)
                wrong = (MakeDwgContext("JobX", "orig") if tool == "align_frame"
                         else AlignFrameContext("JobX", "orig", ready=True))
                with patch.object(self.bridge, "_exchange", return_value=wrong), self.assertRaises(RpcError) as caught:
                    window.load_context()
                self.assertEqual(caught.exception.code, "protocol_error")
                with self.assertRaisesRegex(RpcError, "加载本窗口"):
                    window.run(OriginRequest("JobX", "orig", tool))
                self.assertFalse(self.scripts)

    def test_manual_step_remains_possible_but_unselected_target_and_old_export_do_not(self):
        for tool in self.tools:
            with self.subTest(tool=tool):
                window = create_rpc_service(tool, self.bridge)
                ctx = window.load_context()
                if tool.startswith("makedwg"):
                    window._select_drawing_step(replace(ctx, step="set"))
                    request = MakeDwgRequest("JobX", "set", ("gko",))
                else:
                    window.load_context(step="set")
                    request = (AlignFrameRequest if tool == "align_frame" else AddMarkSmtRequest)("JobX", "set")
                window.run(request)
                self.assertEqual(self.scripts[-1], ("7@SIM", tool, "run", "set"))
                sent = list(self.scripts)
                with self.assertRaises(RpcError):
                    if tool.startswith("makedwg"):
                        window.export_dwg(MakeDwgExportRequest("JobX", "orig", "orig-dwg", "D:/out"))
                    else:
                        window.run(replace(request, step="orig"))
                self.assertEqual(self.scripts, sent)
