"""直接计数实际 GatewayClient 的脚本派发，进程边界使用内存替身。"""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core import rpc_bridge
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError
from xytd_cam.core.rpc_codec import encode_response
from xytd_cam.ui.contracts import MakeDwgContext
if __package__:
    from .rpc_transport_cases import simulated_instance
else:
    from rpc_transport_cases import simulated_instance


class RpcSessionRetryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(simulated_instance())
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.enterContext(patch.object(rpc_bridge, "_dev_src_dir", return_value=None))

    def exchange(self, reply, *, tool="line_check", action="load_context", sessions="2@HOST",
                 busy=False, who_timeout=False, expected_error=None, timeout=60):
        gateway = GatewayClient(self.folder / "gateway.exe")
        gateway._session = "1@HOST"
        runner = self.folder / "XYTD_Runner.exe"
        bridge = GenesisRpcBridge(gateway, lambda: runner, self.folder)
        self.sent = []
        self.who = 0
        response = None
        drawing = tool in ("makedwg", "makedwg_smt")
        first = MakeDwgContext("job", "edit") if drawing else "first"

        def publish():
            if reply:
                pending = response.with_suffix(".json.tmp")
                payload = encode_response(reply != "error", first, "ValueError", "first denied")
                pending.write_text(payload, encoding="utf-8")
                if reply != "pending":
                    pending.replace(response)

        def dispatch(session, command="", *, timeout):
            nonlocal response
            if session == "WHO":
                self.who += 1
                self.assertEqual(timeout, 5)
                if drawing:
                    self.assertIsNone(response)
                    return subprocess.CompletedProcess([], 0, "1@HOST", "")
                self.assertIsNotNone(response)
                publish()
                if who_timeout:
                    raise subprocess.TimeoutExpired("WHO", timeout)
                return subprocess.CompletedProcess([], 0, sessions, "")
            if drawing and command.startswith("COM display_get_conf,file="):
                self.assertEqual(session, "1@HOST")
                path = Path(command.partition("file=")[2])
                self.assertTrue(path.is_relative_to(self.folder))
                path.write_text("job=job\nstep=edit\nlayers=\nx1=0\ny1=0\nx2=1\ny2=1\n"
                                "width=on\nsr=no\nprofile=yes\nnegative=no\n", encoding="ascii")
                return subprocess.CompletedProcess([], 0, "0", "")
            self.sent.append((session, timeout))
            self.assertTrue(command.startswith(f"COM script_run,name={runner.as_posix()},params=--rpc "))
            target = Path(command.rsplit(" ", 1)[1])
            self.assertEqual(target.parent, self.folder)
            if not response:
                response = target
                if drawing:
                    # 图纸先独立核页再固定会话，只在首次派发返回前模拟 Runner 发布回执。
                    publish()
                # 非空错误输出让 10004 走桥接层延时重试，此时 Gateway 的缓存已清空。
                if busy:
                    return subprocess.CompletedProcess([], 10004, "10004", "")
                return subprocess.CompletedProcess([], 1, "", "")
            self.assertEqual(response, target)
            self.assertIsNone(reply, "已有回执时不应派发第二次")
            response.write_text(encode_response(True, "second"), encoding="utf-8")
            return subprocess.CompletedProcess([], 0, "0", "")

        gateway._run = dispatch
        with patch.object(rpc_bridge.time, "sleep") as wait:
            if expected_error:
                with self.assertRaises(RpcError) as error:
                    bridge.call(tool, action)
                self.assertEqual(error.exception.code, expected_error)
                if expected_error == "remote_error":
                    self.assertEqual(str(error.exception), "first denied")
            else:
                self.assertEqual(bridge.call(tool, action), first if reply else "second")
        if busy:
            wait.assert_called_once_with(0.2)
        else:
            wait.assert_not_called()
        expected = [("1@HOST", timeout)]
        if not reply and not expected_error:
            expected.append(("2@HOST", timeout))
        self.assertEqual(self.sent, expected)
        self.assertEqual(self.who, 1)
        self.assertEqual(gateway._session, "1@HOST" if drawing else ("2@HOST" if len(expected) == 2 else None))
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_receipt_during_session_lookup_blocks_both_retry_paths(self):
        for tool, action in (("line_check", "load_context"), ("drill_resize", "load_tools")):
            for busy in (False, True):
                for reply, error in (("final", None), ("error", "remote_error"), ("pending", "gateway_busy")):
                    with self.subTest(tool=tool, busy=busy, reply=reply):
                        self.exchange(reply, tool=tool, action=action, busy=busy, expected_error=error)

    def test_session_lookup_timeout_preserves_published_result_only(self):
        for reply, error in (("final", None), ("error", "remote_error"), ("pending", "timeout"), (None, "timeout")):
            with self.subTest(reply=reply):
                self.exchange(reply, who_timeout=True, expected_error=error)

    def test_stale_session_recovery_still_requires_one_new_session(self):
        self.exchange(None)
        self.exchange(None, busy=True)
        for sessions in ("", "1@HOST", "2@HOST 3@HOST"):
            with self.subTest(sessions=sessions):
                self.exchange(None, sessions=sessions, expected_error="gateway_busy")

    def test_no_replay_for_operations_or_side_effect_contexts(self):
        for tool, action, timeout in (
            ("makedwg", "load_context", 60), ("makedwg_smt", "load_context", 60),
            ("stretch_edge", "load_context", 60), ("drill_resize", "load_context", 300),
            ("endhole", "apply", 300), ("stretch_edge", "run", 300),
        ):
            for reply in (None, "pending", "final"):
                with self.subTest(tool=tool, action=action, reply=reply):
                    self.exchange(reply, tool=tool, action=action, timeout=timeout,
                                  expected_error=None if reply == "final" else "gateway_busy")
