"""通过真实 RPC 编解码和 GatewayClient 验证当前编辑页保护，仅替代进程边界。"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core import rpc_bridge
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.ui.contracts import (
    AddMarkSmtContext, AddMarkSmtRequest, AlignFrameContext, AlignFrameRequest,
    MakeDwgContext, MakeDwgExportRequest, MakeDwgRequest, MakeDwgResult, OriginRequest,
)
if __package__:
    from .rpc_transport_cases import simulated_instance
else:
    from rpc_transport_cases import simulated_instance


_SESSION = "7@SIM"
_WHO = "gateway12@SIM\r\n7@SIM\r\n"
_DISPLAY = (
    "job=lab_board\nstep=orig\nlayers=gko;\n"
    "x1=-0.1489429133858268\ny1=-0.01161427165354331\n"
    "x2=0.1489430118110236\ny2=0.2482715551181103\n"
    "width=on\nsr=no\nprofile=yes\nnegative=no\n"
)
_GUARDED = (("select_pad", "run"), ("delete_plus_layers", "preview"), ("delete_plus_layers", "run"))


class RpcActiveEditorTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(simulated_instance())
        self.enterContext(patch.object(rpc_bridge, "_dev_src_dir", return_value=None))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("禁止启动外部进程")))

    def exchange(self, tool="select_pad", action="run", *, keyword=False, cached=None,
                 sessions=_WHO, conf=_DISPLAY, fault=None, receipt=None, expected="sent"):
        with tempfile.TemporaryDirectory(dir=".") as directory:
            folder = Path(directory).resolve()
            runner = folder / "XYTD_Runner.exe"
            gateway = GatewayClient(folder / "gateway.exe")
            gateway._session = cached
            bridge = GenesisRpcBridge(gateway, lambda: runner, folder)
            args, kwargs = (), {}
            if action != "load_context":
                request = OriginRequest("lab_board", "orig", tool, confirmed=action == "run")
                if keyword:
                    kwargs["request"] = request
                else:
                    args = (request,)
            events = []

            def response_file():
                req, = folder.glob("req_*.json")
                self.assertEqual(decode_request(req.read_text("utf-8")), (tool, action, args, kwargs))
                return req.with_name(req.name.replace("req_", "res_", 1))

            def dispatch(session, command="", *, timeout):
                if session == "WHO":
                    self.assertFalse(command)
                    phase, stdout = "who", sessions
                elif command.startswith("COM display_get_conf,file="):
                    self.assertEqual(session, _SESSION)
                    phase, stdout = "display", "0\r\n"
                    path = Path(command.partition("file=")[2]).resolve()
                    self.assertTrue(path.is_relative_to(folder))
                    if conf is not None:
                        path.write_bytes(conf if isinstance(conf, bytes) else conf.encode("ascii"))
                else:
                    self.assertEqual(session, _SESSION)
                    self.assertTrue(command.startswith(f"COM script_run,name={runner.as_posix()},params=--rpc "))
                    phase, stdout = "script", "0\r\n"
                events.append(phase)
                if receipt and receipt[0] == phase:
                    target = response_file()
                    if receipt[1] == "pending":
                        target = target.with_suffix(".json.tmp")
                    payload = encode_response(receipt[1] != "error", "earlier", "ValueError", "earlier failure")
                    target.write_text(payload, encoding="utf-8")
                if phase == "script":
                    target = response_file()
                    self.assertEqual(Path(command.rsplit(" ", 1)[1]), target)
                    if not target.exists():
                        target.write_text(encode_response(True, "sent"), encoding="utf-8")
                code, stderr = 0, ""
                if fault and fault[0] == phase:
                    if fault[1] == "timeout":
                        raise subprocess.TimeoutExpired(phase, timeout)
                    if fault[1] == "exit":
                        code = 1
                    elif fault[1] == "stderr":
                        stderr = "simulated failure"
                    else:
                        stdout = fault[1]
                return subprocess.CompletedProcess([], code, stdout, stderr)

            gateway._run = dispatch
            try:
                result = bridge.call(tool, action, args, kwargs)
            except RpcError as exc:
                if expected == "remote_error":
                    self.assertEqual(exc.code, "remote_error")
                    self.assertEqual(str(exc), "earlier failure")
                elif expected != "blocked":
                    raise
            else:
                self.assertNotIn(expected, ("blocked", "remote_error"), events)
                self.assertEqual(result, expected)
            self.assertEqual(list(folder.iterdir()), [], "现场快照或 RPC 交换文件未清理")
            return events

    def test_guard_probes_same_session_before_each_action_even_with_cached_session(self):
        for tool, action in _GUARDED:
            for keyword, cached in ((False, None), (True, _SESSION)):
                with self.subTest(tool=tool, action=action, keyword=keyword):
                    events = self.exchange(tool, action, keyword=keyword, cached=cached,
                                           conf=_DISPLAY.replace("\n", "\r\n") if keyword else _DISPLAY)
                    self.assertEqual(events, ["who", "display", "script"])

    def test_gateway_reads_page_without_transport_or_install_lookup(self):
        with (
            patch.dict(sys.modules, {"xytd_cam.core.genesis_transport": None}),
            patch("xytd_cam.core.genesis_text.ENCODING", "cp936"),
            patch("xytd_cam.core.gateway_client.read_install_config", side_effect=AssertionError("配置重复读取")),
        ):
            for encoding in ("cp936", "utf-8-sig"):
                with self.subTest(encoding=encoding):
                    current = _DISPLAY.replace("layers=gko;", "layers=图层;").encode(encoding)
                    self.assertEqual(self.exchange(conf=current), ["who", "display", "script"])
                    stale = current.replace(b"step=orig", b"step=edit")
                    self.assertEqual(self.exchange(conf=stale, expected="blocked"), ["who", "display"])

    def test_old_page_is_rejected_for_each_protected_action(self):
        for tool, action in _GUARDED:
            for key, old in (("step=orig", "step=edit"), ("job=lab_board", "job=other")):
                with self.subTest(tool=tool, action=action, mismatch=old):
                    events = self.exchange(tool, action, keyword=key.startswith("job"),
                                           conf=_DISPLAY.replace(key, old), expected="blocked")
                    self.assertEqual(events, ["who", "display"])

    def test_session_must_be_unique_and_consistent_with_cache(self):
        for sessions, cached in (("gateway12@SIM", None), (_WHO+"8@SIM", None),
                                 (_WHO+"8@SIM", _SESSION), (_WHO, "8@SIM")):
            with self.subTest(sessions=sessions, cached=cached):
                self.assertEqual(self.exchange(sessions=sessions, cached=cached, expected="blocked"), ["who"])

    def test_failed_preflight_cannot_dispatch_even_when_the_display_file_is_valid(self):
        for phase in ("who", "display"):
            for error in ("exit", "stderr", "timeout") + (("8008", "10004", "", "n/a") if phase == "display" else ()):
                with self.subTest(phase=phase, error=error):
                    events = self.exchange(fault=(phase, error), expected="blocked")
                    self.assertEqual(events, ["who"] if phase == "who" else ["who", "display"])

    def test_missing_duplicated_or_truncated_display_is_not_proof_of_page_ownership(self):
        for text in (None, "", "job=lab_board\nstep=orig\n", _DISPLAY.rstrip("\n"),
                     _DISPLAY.replace("negative=no\n", ""), _DISPLAY.replace("step=orig\n", ""),
                     _DISPLAY.replace("job=lab_board\n", ""), _DISPLAY+"job=lab_board\n",
                     "step=edit\n"+_DISPLAY, _DISPLAY+"negative=no\n"):
            with self.subTest(text=text):
                self.assertEqual(self.exchange(conf=text, expected="blocked"), ["who", "display"])

    def test_receipt_during_either_probe_prevents_dispatch_and_final_reply_still_wins(self):
        for phase in ("who", "display"):
            for kind, expected in (("final", "earlier"), ("pending", "blocked"), ("error", "remote_error")):
                for timeout in (False, True):
                    with self.subTest(phase=phase, kind=kind, timeout=timeout):
                        events = self.exchange("delete_plus_layers", "run", receipt=(phase, kind),
                                               fault=(phase, "timeout") if timeout else None, expected=expected)
                        self.assertNotIn("script", events)
                        self.assertEqual(events.count(phase), 1)

    def test_explicit_step_switch_and_unrelated_queries_keep_single_cached_dispatch(self):
        for tool, action in (("copy_edit", "run"), ("select_pad", "load_context"),
                             ("delete_plus_layers", "load_context"), ("line_check", "load_context"),
                             ("analyze_width_spacing", "load_context")):
            with self.subTest(tool=tool, action=action):
                self.assertEqual(self.exchange(tool, action, cached=_SESSION), ["script"])

    def test_bad_coordinates_and_damaged_switches_do_not_authorize_dispatch(self):
        for key, value in (
            ("x1", "nan"), ("y1", "broken"), ("x2", "1e309"), ("y2", "-inf"),
            ("x2", "-10"), ("y1", "10"),
            ("width", "?"), ("sr", "y"), ("profile", "ye"), ("negative", "n"),
        ):
            with self.subTest(key=key, value=value):
                conf = "".join(f"{key}={value}\n" if row.startswith(key + "=") else row
                               for row in _DISPLAY.splitlines(keepends=True))
                self.assertEqual(self.exchange(conf=conf, expected="blocked"), ["who", "display"])
        # E105 快照的 sr 可为 yes，未显示任何图层时 layers 允许为空。
        conf = _DISPLAY.replace("sr=no", "sr=yes").replace("layers=gko;", "layers=")
        self.assertEqual(self.exchange(conf=conf), ["who", "display", "script"])

    def test_malformed_who_never_sends_display_or_script(self):
        for session in ("not-a-session", "7@", "@SIM", "7@@SIM", "gateway@SIM", "1;@SIM", "7@SIM,invalid"):
            with self.subTest(session=session):
                self.assertEqual(self.exchange(sessions=session, expected="blocked"), ["who"])

    def test_old_window_cannot_follow_another_tools_session_retry(self):
        for tool in ("delete_plus_layers", "select_pad"):
            with self.subTest(tool=tool), tempfile.TemporaryDirectory(dir=".") as directory:
                self._exercise_session_change(tool, Path(directory).resolve())

    def test_failed_refresh_invalidates_the_previous_window_before_resolving_runner(self):
        for tool in ("delete_plus_layers", "select_pad"):
            with self.subTest(tool=tool), tempfile.TemporaryDirectory(dir=".") as directory:
                self._exercise_session_change(tool, Path(directory).resolve(), fail_before="load_context")

    def test_failed_preview_cannot_reuse_the_previous_confirmation(self):
        with tempfile.TemporaryDirectory(dir=".") as directory:
            self._exercise_session_change("delete_plus_layers", Path(directory).resolve(), fail_before="preview")

    def _exercise_session_change(self, tool, folder, *, fail_before=None):
        from dataclasses import replace

        from xytd_cam.modules.origin_operations import OriginOperationsService

        if __package__:
            from .origin_operation_fake import OperationsFake
        else:
            from origin_operation_fake import OperationsFake

        # 两个独立编辑器的工单名、Step、层名和全部图形都相同，只有会话不同。
        old, new = _SESSION, "8@SIM"
        pages = {old: OperationsFake(), new: OperationsFake()}
        current = old
        gateway = GatewayClient(folder / "gateway.exe")
        runner = folder / "XYTD_Runner.exe"
        bridge = GenesisRpcBridge(gateway, lambda: runner, folder)
        window = rpc_bridge.create_rpc_service(tool, bridge)
        other = rpc_bridge.create_rpc_service("line_check", bridge)
        scripts = []

        def dispatch(session, command="", *, timeout):
            if session == "WHO":
                return subprocess.CompletedProcess([], 0, f"gateway12@SIM\r\n{current}\r\n", "")
            if command.startswith("COM display_get_conf,file="):
                self.assertEqual(session, current)
                path = Path(command.partition("file=")[2]).resolve()
                self.assertTrue(path.is_relative_to(folder))
                path.write_text(_DISPLAY.replace("lab_board", "JobX"), encoding="ascii")
            else:
                self.assertTrue(command.startswith(f"COM script_run,name={runner.as_posix()},params=--rpc "))
                req, = folder.glob("req_*.json")
                target = req.with_name(req.name.replace("req_", "res_", 1))
                self.assertEqual(Path(command.rsplit(" ", 1)[1]), target)
                key, action, args, kwargs = decode_request(req.read_text("utf-8"))
                scripts.append((session, key, action))
                if session != current:
                    return subprocess.CompletedProcess([], 1, "", "")
                if key == "line_check":
                    self.assertEqual(action, "load_context")
                    result = "reloaded"
                else:
                    self.assertEqual(key, tool)
                    service = OriginOperationsService(pages[session], action=tool)
                    result = getattr(service, action)(*args, **kwargs)
                target.write_text(encode_response(True, result), encoding="utf-8")
            return subprocess.CompletedProcess([], 0, "0\r\n", "")

        gateway._run = dispatch
        context = window.load_context()
        self.assertTrue(context.ready)
        deleting = tool == "delete_plus_layers"
        request = OriginRequest(context.job, context.step, tool,
                                layers=("gko+++",) if deleting else (context.work_layer,))
        if deleting:
            preview = window.preview(request)
            self.assertTrue(preview.ok and preview.requires_confirmation and preview.token)
            stale = replace(request, token=preview.token, confirmed=True)
        else:
            stale = request

        if fail_before:
            # 执行器定位失败发生在请求创建之前。窗口已有的会话和确认也必须失效。
            before = list(scripts)
            with patch.object(bridge, "_runner_finder", return_value=None):
                with self.assertRaises(RpcError) as unavailable:
                    if fail_before == "load_context":
                        window.load_context()
                    else:
                        window.preview(request)
                self.assertEqual(unavailable.exception.code, "runner_missing")
            with self.assertRaises(RpcError):
                window.run(stale)
            self.assertEqual(scripts, before)
            self.assertEqual(pages[old].commands, [] if deleting else [("get_work_layer", {})])
            self.assertIn("gko+++", pages[old].features)
            self.assertFalse(list(folder.iterdir()))
            return

        current = new
        self.assertEqual(other.load_context(), "reloaded")
        self.assertEqual(scripts[-2:], [(old, "line_check", "load_context"), (new, "line_check", "load_context")])
        self.assertEqual(gateway._session, new)
        before = list(scripts)
        with self.assertRaises(RpcError):
            window.run(stale)
        self.assertEqual(scripts, before)
        self.assertEqual(pages[new].commands, [])
        self.assertIn("gko+++", pages[new].features)

        if deleting:
            with self.assertRaises(RpcError):
                window.preview(request)
            self.assertEqual(scripts, before)

        refreshed = window.load_context()
        self.assertTrue(refreshed.ready)
        self.assertEqual(scripts[-1], (new, tool, "load_context"))
        if deleting:
            before = list(scripts)
            with self.assertRaises(RpcError):
                window.run(stale)
            self.assertEqual(scripts, before)
            self.assertIn("gko+++", pages[new].features)
            preview = window.preview(request)
            self.assertTrue(preview.ok and preview.requires_confirmation and preview.token)
            self.assertEqual(scripts[-1], (new, tool, "preview"))
            request = replace(request, token=preview.token, confirmed=True)
        else:
            request = replace(request, layers=(refreshed.work_layer,))

        result = window.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(scripts[-1], (new, tool, "run"))
        self.assertEqual(scripts.count((new, tool, "run")), 1)
        self.assertIn("gko+++", pages[old].features)
        self.assertEqual("gko+++" not in pages[new].features, deleting)
        write = "delete_layer" if deleting else "filter_area_end"
        self.assertNotIn(write, [name for name, _ in pages[old].commands])
        self.assertEqual([name for name, _ in pages[new].commands].count(write), 1)
        self.assertEqual(list(folder.iterdir()), [])


class StepWindowTests(unittest.TestCase):
    tools = ("makedwg", "makedwg_smt", "align_frame", "add_mark_smt")

    def setUp(self):
        self.enterContext(simulated_instance())
        self.enterContext(patch.object(rpc_bridge, "_dev_src_dir", return_value=None))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("禁止启动进程")))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir="."))).resolve()
        self.gateway = GatewayClient(self.folder / "gateway.exe")
        self.gateway._run = self.dispatch
        self.bridge = GenesisRpcBridge(self.gateway, lambda: self.folder / "Runner.exe", self.folder)

    def window(self, tool):
        self.session, self.conf = _SESSION, _DISPLAY
        self.context_step, self.job, self.ready = "orig", "lab_board", True
        self.scripts, self.busy = [], False
        self.drawing = tool.startswith("makedwg")
        self.request = (MakeDwgRequest(self.job, "orig", ("gko",)) if self.drawing else
                        (AlignFrameRequest if tool == "align_frame" else AddMarkSmtRequest)(self.job, "orig"))
        return rpc_bridge.create_rpc_service(tool, self.bridge)

    def dispatch(self, session, command="", *, timeout):
        if session == "WHO":
            return subprocess.CompletedProcess([], 0, self.session, "")
        self.assertEqual(session, self.session)
        if command.startswith("COM display_get_conf,file="):
            path = Path(command.partition("file=")[2])
            self.assertTrue(path.is_relative_to(self.folder))
            if self.conf:
                path.write_text(self.conf, encoding="ascii")
        else:
            self.assertTrue(command.startswith("COM script_run,name="))
            req, = self.folder.glob("req_*.json")
            res = req.with_name(req.name.replace("req_", "res_", 1))
            self.assertEqual(Path(command.rsplit(" ", 1)[1]), res)
            tool, action, args, kwargs = decode_request(req.read_text("utf-8"))
            self.scripts.append((session, action))
            if self.busy:
                self.busy = False
                self.conf = _DISPLAY.replace("orig", "edit")
                return subprocess.CompletedProcess([], 0, "10004", "")
            if action != "load_context":
                result = MakeDwgResult(True) if self.drawing else "sent"
            elif self.drawing:
                self.assertEqual(kwargs["expected_editor"], ("lab_board", "edit" if "step=edit" in self.conf else "orig"))
                result = MakeDwgContext(self.job, self.context_step, steps=("orig", "edit", "set"))
            else:
                self.assertNotIn("expected_editor", kwargs)
                context = AlignFrameContext if tool == "align_frame" else AddMarkSmtContext
                result = context(self.job, self.context_step, ready=self.ready)
            res.write_text(encode_response(True, result), encoding="utf-8")
        return subprocess.CompletedProcess([], 0, "0", "")

    def tearDown(self):
        self.assertFalse(list(self.folder.iterdir()))

    def test_no_page_or_ambiguous_sessions_cannot_start_load(self):
        for tool in self.tools:
            for session, conf in ((_SESSION, None), (_SESSION, "job=lab_board\nstep=orig\n"),
                                  ("", _DISPLAY), ("1@SIM 7@SIM", _DISPLAY)):
                with self.subTest(tool=tool, session=session):
                    window = self.window(tool)
                    self.session, self.conf = session, conf
                    with self.assertRaises(RpcError):
                        window.load_context()
                    self.assertFalse(self.scripts)

    def test_stale_context_and_failed_reload_invalidate_window_including_drawing_recovery(self):
        for tool in self.tools:
            with self.subTest(tool=tool):
                window = self.window(tool)
                window.load_context()
                self.context_step = "edit"
                with self.assertRaises(RpcError):
                    window.load_context(**({"resume_keys": (("lab_board", "edit"),)} if self.drawing else {}))
                with self.assertRaises(RpcError):
                    window.run(self.request)
                self.assertEqual(self.scripts, [(_SESSION, "load_context")] * 2)
                self.conf = _DISPLAY.replace("orig", "edit")
                self.assertEqual(window.load_context().step, "edit")
                with self.assertRaises(RpcError):
                    window.run(self.request)
                self.assertEqual(len(self.scripts), 3)

    def test_default_page_change_and_same_name_in_new_session_block_old_window(self):
        for tool in self.tools:
            for change in ("step", "job", "session", "shared_cache"):
                with self.subTest(tool=tool, change=change):
                    window = self.window(tool)
                    window.load_context()
                    if change == "step":
                        self.conf = _DISPLAY.replace("orig", "edit")
                    elif change == "job":
                        self.conf = _DISPLAY.replace("lab_board", "other")
                    else:
                        self.session = "8@SIM"
                        if change == "shared_cache":
                            self.gateway._session = self.session
                    with self.assertRaises(RpcError):
                        window.run(request=self.request)
                    self.assertEqual(self.scripts, [(_SESSION, "load_context")])
                    self.conf = _DISPLAY
                    window.load_context()
                    window.run(self.request)
                    self.assertEqual(self.scripts[-1], (self.session, "run"))

    def test_manual_step_remains_possible_but_unselected_target_and_old_export_do_not(self):
        from dataclasses import replace

        for tool in self.tools:
            with self.subTest(tool=tool):
                window = self.window(tool)
                ctx = window.load_context()
                if self.drawing:
                    window._select_drawing_step(replace(ctx, step="set"))
                else:
                    self.context_step = "set"
                    window.load_context(step="set")
                window.run(replace(self.request, step="set"))
                self.assertEqual(self.scripts[-1], (_SESSION, "run"))
                sent = list(self.scripts)
                with self.assertRaises(RpcError):
                    if self.drawing:
                        window.export_dwg(MakeDwgExportRequest(self.job, "orig", "orig-dwg", "D:/out"))
                    else:
                        window.run(self.request)
                self.assertEqual(self.scripts, sent)

    def test_read_retry_cannot_follow_a_changed_page(self):
        for tool in ("align_frame", "add_mark_smt"):
            with self.subTest(tool=tool), patch.object(rpc_bridge.time, "sleep") as wait:
                window = self.window(tool)
                self.busy = True
                with self.assertRaises(RpcError):
                    window.load_context()
                wait.assert_called_once()
                self.assertEqual(self.scripts, [(_SESSION, "load_context")])

    def test_manual_load_cannot_switch_jobs_or_sessions_and_failed_inspection_revokes_request(self):
        for tool in ("align_frame", "add_mark_smt"):
            for change in ("job", "session", "inspection"):
                with self.subTest(tool=tool, change=change):
                    window = self.window(tool)
                    window.load_context()
                    if change == "inspection":
                        self.ready = False
                        self.assertFalse(window.load_context().ready)
                    else:
                        if change == "job":
                            self.conf = _DISPLAY.replace(self.job, "other")
                        else:
                            self.session = "8@SIM"
                        with self.assertRaises(RpcError):
                            window.load_context("set")
                        self.assertEqual(self.scripts, [(_SESSION, "load_context")])
                    with self.assertRaises(RpcError):
                        window.run(self.request)
                    self.assertNotIn("run", [action for _, action in self.scripts])
