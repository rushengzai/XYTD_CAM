"""同名 WHO 重启与派发期间的进程变化。仅使用离线进程、编辑器和磁盘交换文件。"""

import os
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core import rpc_bridge
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.modules.origin_operations import OriginOperationsService
from xytd_cam.ui.contracts import (
    AddMarkSmtContext, AddMarkSmtRequest, AddMarkSmtResult,
    AlignFrameContext, AlignFrameRequest, AlignFrameResult, LayerMeta,
    MakeDwgContext, MakeDwgExportRequest, MakeDwgRequest, MakeDwgResult, OriginRequest,
    OutputDrlContext, OutputDrlRequest, OutputDrlResult,
)
from tests.temp_paths import temp_dir

if __package__:
    from .origin_operation_fake import OperationsFake, isolate_step_naming
    from .rpc_transport_cases import fake_instance
else:
    from origin_operation_fake import OperationsFake, isolate_step_naming
    from rpc_transport_cases import fake_instance


_SESSION = "7@SIM.SIM"
_DRAWINGS = ("makedwg", "makedwg_smt")
_SELECTABLE = ("align_frame", "add_mark_smt")
_ORIGIN = ("select_pad", "delete_plus_layers")
_TOOLS = (*_DRAWINGS, *_SELECTABLE, *_ORIGIN, "output_drl")


class RpcInstanceChangeTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(temp_dir())).resolve()
        isolate_step_naming(self, self.folder)
        self.enterContext(patch("xytd_cam.core.editor_binding.editor_windows", return_value=None))
        self.logs = self.folder / "logs"
        self.logs.mkdir()
        self.enterContext(patch.dict(os.environ, {"XYTD_GENESIS_LOG_DIR": str(self.logs)}))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("禁止启动进程")))
        self.enterContext(patch.object(rpc_bridge, "_dev_src_dir", return_value=None))
        self.enterContext(patch("xytd_cam.core.gateway_client.local_instance", new=self.identity))
        self.gateway = GatewayClient(self.folder / "gateway.exe")
        self.gateway._run = self.dispatch
        self.runner = self.folder / "Runner.exe"
        self.bridge = GenesisRpcBridge(self.gateway, lambda: self.runner, self.folder)
        self.initial = fake_instance(self.gateway.exe, _SESSION)
        self.reused = replace(self.initial, created=self.initial.created + 1)
        self.restarted = replace(self.reused, pid=self.initial.pid + 1)
        for instance in (self.initial, self.restarted):
            header = f"***********COMMAND    28Dec2026.200113.967 GFX {instance.pid} 7 03.05 Windows\n"
            (self.logs / f"log-genflexSIM.{instance.pid}").write_text(
                header + "open_entity,job=JobX,type=step,name=orig,iconic=no (-1)\n"
                + header + "set_group,group=1 (-1)\n", encoding="ascii")
        self.rpc = []
        self.reset()

    def reset(self):
        self.current = self.initial
        self.pages = {p: OperationsFake() for p in (self.initial, self.restarted, self.reused)}
        self.busy = False
        self.disconnect = False
        self.restart_after_response = False
        self.probes = 0
        self.inject = {}
        self.rpc.clear()

    def tearDown(self):
        self.assertEqual(list(self.folder.iterdir()), [self.logs])

    def identity(self, gateway, session):
        self.assertEqual((gateway, session), (self.gateway.exe, _SESSION))
        self.probes += 1
        fault = self.inject.get(self.probes)
        if fault == "restart":
            self.current = self.restarted
        elif fault == "unknown":
            raise RuntimeError("进程身份无法确认")
        elif fault in ("pending", "final", "error"):
            req, = self.folder.glob("req_*.json")
            target = req.with_name(req.name.replace("req_", "res_", 1))
            if fault == "pending":
                target = target.with_suffix(".json.tmp")
            target.write_text(encode_response(fault != "error", "earlier", "ValueError", "earlier failure"), "utf-8")
        return self.current

    def dispatch(self, session, command="", *, timeout):
        if session == "WHO":
            self.assertEqual(command, "")
            return subprocess.CompletedProcess([], 0, f"gateway12@SIM\r\n{_SESSION}\r\n", "")
        self.assertEqual(session, _SESSION, "命令中必须使用原始 WHO")
        if command.startswith("COM list_open_jobs,"):
            Path(command.partition("file=")[2]).write_text(f"JobX {session}\n", "ascii")
        elif command.startswith("COM info,"):
            self.assertIn("-t job -e JobX -d STEPS_LIST", command)
            Path(command.partition("file=")[2].partition(",")[0]).write_text("set gSTEPS_LIST = ('orig' 'set')\n", "ascii")
        else:
            req, = self.folder.glob("req_*.json")
            res = req.with_name(req.name.replace("req_", "res_", 1))
            self.assertEqual(command, f"COM script_run,name={self.runner.as_posix()},"
                                      f"params=--rpc {req.as_posix()} {res.as_posix()}")
            tool, action, args, kwargs = decode_request(req.read_text("utf-8"))
            route = kwargs.pop("_job_scope")
            self.assertEqual(route[:2], (_SESSION, "JobX"))
            self.assertEqual(route[3], "1" if route[2] == "orig" else None)
            if tool in _ORIGIN:
                self.assertEqual(route[2:], ("orig", "1", "strict_existing"))
            self.rpc.append((self.current, tool, action))
            if self.disconnect:
                self.current = self.restarted
                return subprocess.CompletedProcess([], 1, "", "")
            if self.busy:
                self.busy = False
                return subprocess.CompletedProcess([], 0, "10004", "")
            if tool in _ORIGIN:
                service = OriginOperationsService(self.pages[self.current], action=tool)
                result = getattr(service, action)(*args, **kwargs)
            elif action == "load_context":
                if tool in _DRAWINGS:
                    self.assertEqual(kwargs, {"expected_editor": ("JobX", "orig")})
                    result = MakeDwgContext("JobX", "orig", steps=("orig", "set"))
                elif tool == "output_drl":
                    self.assertEqual((args, kwargs), ((), {}))
                    result = OutputDrlContext("JobX", "orig", ("orig", "set"), (LayerMeta("f01", layer_type="drill"),))
                else:
                    context = AlignFrameContext if tool == "align_frame" else AddMarkSmtContext
                    step = args[0] if args else kwargs.get("step", "orig")
                    result = context("JobX", step, ready=True)
            else:
                self.assertEqual(action, "run")
                if tool == "output_drl":
                    self.assertEqual(kwargs, {"expected_layer_types": {"f01": "drill"}})
                else:
                    self.assertEqual(kwargs, {})
                result = {"align_frame": AlignFrameResult, "add_mark_smt": AddMarkSmtResult,
                          "output_drl": OutputDrlResult}.get(tool, MakeDwgResult)(True)
            res.write_text(encode_response(True, result), encoding="utf-8")
            if self.restart_after_response:
                self.current = self.reused
        return subprocess.CompletedProcess([], 0, "0\r\n", "")

    def load(self, tool):
        window = create_rpc_service(tool, self.bridge)
        ctx = window.load_context()
        self.assertEqual((ctx.job, ctx.step), ("JobX", "orig"))
        if tool in _ORIGIN:
            deleting = tool == "delete_plus_layers"
            req = OriginRequest(ctx.job, ctx.step, tool, layers=("gko+++",) if deleting else (ctx.work_layer,))
            if deleting:
                preview = window.preview(req)
                self.assertTrue(preview.ok and preview.requires_confirmation and preview.token)
                req = replace(req, confirmed=True, token=preview.token)
        elif tool in _DRAWINGS:
            req = MakeDwgRequest(ctx.job, ctx.step, ("gko",), frame_variant="smt" if tool == "makedwg_smt" else "dwg")
        elif tool == "output_drl":
            req = OutputDrlRequest(ctx.job, ctx.step, self.folder.as_posix(), ("f01",))
        else:
            req = (AlignFrameRequest if tool == "align_frame" else AddMarkSmtRequest)(ctx.job, ctx.step)
        return window, req

    def assert_blocked(self, action, *args):
        before = list(self.rpc)
        with self.assertRaises(RpcError) as error:
            action(*args)
        self.assertEqual(self.rpc, before, "旧窗口不应再派发任何脚本")
        self.assertEqual(list(self.folder.iterdir()), [self.logs])
        return error.exception

    def test_same_who_after_restart_and_pid_reuse_even_when_another_window_refreshed(self):
        for tool in _TOOLS:
            for replacement in (self.restarted, self.reused):
                for other_window in (False, True):
                    with self.subTest(tool=tool, pid=replacement.pid, shared=other_window):
                        self.reset()
                        old, req = self.load(tool)
                        self.current = replacement
                        if other_window:
                            other = "align_frame" if tool == "add_mark_smt" else "add_mark_smt"
                            self.load(other)
                            self.assertEqual(self.gateway.current_instance, replacement)
                        self.assert_blocked(old.run, req)
                        self.assertFalse(self.pages[replacement].commands)
                        self.assertIn("gko+++", self.pages[replacement].features)
                        old.load_context()
                        if tool == "delete_plus_layers":
                            self.assert_blocked(old.run, req)
                            preview = old.preview(replace(req, token="", confirmed=False))
                            req = replace(req, token=preview.token)
                        self.assertTrue(old.run(req).ok)
                        self.assertEqual(self.rpc[-1], (replacement, tool, "run"))
                        self.assertEqual(sum(action == "run" for _, _, action in self.rpc), 1)

    def test_failed_refresh_revokes_preview_and_drill_credentials(self):
        for tool in ("delete_plus_layers", "output_drl"):
            with self.subTest(tool=tool):
                self.reset()
                old, req = self.load(tool)
                self.inject[self.probes + 1] = "unknown"
                self.assert_blocked(old.load_context)
                self.assert_blocked(old.run, req)
                self.assertTrue(old._job_scope.loaded)

    def test_explicit_step_cannot_rebind_an_old_window(self):
        for tool in (*_SELECTABLE, *_DRAWINGS, "output_drl"):
            with self.subTest(tool=tool):
                self.reset()
                old, req = self.load(tool)
                ctx = old.load_context()
                self.current = self.reused
                if tool in _SELECTABLE:
                    self.assert_blocked(old.load_context, "set")
                elif tool in _DRAWINGS:
                    old._select_drawing_step(replace(ctx, step="set"))
                self.assert_blocked(old.run, replace(req, step="set"))
                ctx = old.load_context()
                if tool in _SELECTABLE:
                    self.assertEqual(old.load_context(step="set").step, "set")
                elif tool in _DRAWINGS:
                    old._select_drawing_step(replace(ctx, step="set"))
                self.assertTrue(old.run(replace(req, step="set")).ok)

    def test_previous_preview_cannot_authorize_export_or_deletion(self):
        for tool in (*_DRAWINGS, "delete_plus_layers"):
            with self.subTest(tool=tool):
                self.reset()
                window, req = self.load(tool)
                self.current = self.restarted
                if tool in _DRAWINGS:
                    self.assert_blocked(window.preview_layout, req)
                    self.assert_blocked(window.export_dwg, MakeDwgExportRequest("JobX", "orig", "orig-dwg", "D:/sim"))
                else:
                    self.assert_blocked(window.preview, replace(req, confirmed=False, token=""))
                    self.assert_blocked(window.run, req)

    def test_generated_drawing_cannot_export_on_same_name_restarted_process(self):
        for tool in _DRAWINGS:
            with self.subTest(tool=tool):
                self.reset()
                window, req = self.load(tool)
                self.assertTrue(window.run(req).ok)
                self.current = self.reused
                export = MakeDwgExportRequest("JobX", "orig", "orig-dwg", self.folder.as_posix())
                self.assert_blocked(window.export_dwg, export)

    def test_first_load_never_starts_runner_with_a_mixed_identity(self):
        # 图纸打开时即可能清理符号，首次核页也须在派发前拦截。
        for tool in _TOOLS:
            for offset in (2, 3, 4, 5, 6):
                with self.subTest(tool=tool, offset=offset):
                    self.reset()
                    self.inject[offset] = "restart"
                    window = create_rpc_service(tool, self.bridge)
                    self.assert_blocked(window.load_context)
                    self.assertEqual(self.probes, 4 if offset == 3 else offset)
                    self.assertEqual(window.load_context().job, "JobX")
                    self.assertEqual(self.rpc, [(self.restarted, tool, "load_context")])

    def test_disconnect_after_dispatch_does_not_replay_or_reuse_the_original_window(self):
        for tool in _TOOLS:
            with self.subTest(tool=tool):
                self.reset()
                window, req = self.load(tool)
                self.disconnect = True
                before = len(self.rpc)
                with self.assertRaisesRegex(RpcError, "不要重复执行"):
                    window.run(req)
                self.assertEqual(self.rpc[before:], [(self.initial, tool, "run")])
                self.disconnect = False
                self.assert_blocked(window.run, req)

    def test_query_receipt_cannot_authorize_the_process_started_before_gateway_returns(self):
        for tool in _TOOLS:
            with self.subTest(tool=tool):
                self.reset()
                window, req = self.load(tool)
                self.restart_after_response = True
                if tool == "delete_plus_layers":
                    preview = window.preview(replace(req, token="", confirmed=False))
                    self.assertTrue(preview.ok and preview.token)
                    req = replace(req, token=preview.token)
                else:
                    self.assertEqual(window.load_context().job, "JobX")
                self.assertEqual(self.current, self.reused)
                self.assert_blocked(window.run, req)

    def test_process_change_or_lookup_failure_during_probe_or_immediately_before_dispatch(self):
        for tool in _TOOLS:
            for offset in (1, 2, 3, 4):
                for fault in ("restart", "unknown"):
                    with self.subTest(tool=tool, offset=offset, fault=fault):
                        self.reset()
                        window, req = self.load(tool)
                        trigger = self.probes + offset
                        self.inject[trigger] = fault
                        error = self.assert_blocked(window.run, req)
                        self.assertEqual(self.probes, trigger + int(offset == 1 and fault == "restart"))
                        self.assertNotIn("可能已生效", str(error))

    def test_receipt_during_identity_check_prevents_dispatch(self):
        for tool in _TOOLS:
            for kind in ("pending", "final", "error"):
                with self.subTest(tool=tool, kind=kind):
                    self.reset()
                    window, req = self.load(tool)
                    # 工单清单前后、绑定实例后，第四次核验紧邻 script_run，此时才已有请求文件。
                    self.inject[self.probes + 4] = kind
                    before = list(self.rpc)
                    if kind == "pending":
                        self.assert_blocked(window.run, req)
                    elif kind == "error":
                        error = self.assert_blocked(window.run, req)
                        self.assertEqual((error.code, str(error)), ("remote_error", "earlier failure"))
                    else:
                        self.assertEqual(window.run(req), "earlier")
                    self.assertEqual(self.rpc, before)

    def test_explicit_job_load_is_never_replayed_on_busy(self):
        for tool in _TOOLS:
            with self.subTest(tool=tool):
                self.reset()
                self.busy = True
                window = create_rpc_service(tool, self.bridge)
                with self.assertRaisesRegex(RpcError, "10004"):
                    window.load_context()
                self.assertEqual(self.rpc, [(self.initial, tool, "load_context")])

    def test_log_rotation_does_not_invalidate_same_process(self):
        for index, tool in enumerate(_TOOLS):
            with self.subTest(tool=tool):
                self.reset()
                log = self.logs / f"log-genflexSIM.{self.initial.pid}"
                original = log.read_text("ascii")
                window, req = self.load(tool)
                log.rename(log.with_suffix(f".{self.initial.pid}.20261228.{index:04}"))
                log.write_text("new", encoding="ascii")
                self.assertTrue(window.run(req).ok)
                self.assertEqual(self.rpc[-1], (self.initial, tool, "run"))
                log.write_text(original, "ascii")
