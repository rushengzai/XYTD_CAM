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
from xytd_cam.ui.contracts import OriginRequest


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
