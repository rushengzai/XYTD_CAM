"""直接计数实际 GatewayClient 的脚本派发，进程边界使用内存替身。"""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core import rpc_bridge
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.ui.contracts import MakeDwgContext
from tests.temp_paths import temp_dir
from tests.rpc_transport_cases import rpc_paths, scoped_context, simulated_instance


class RpcSessionRetryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(simulated_instance())
        self.enterContext(scoped_context())
        self.enterContext(patch.object(rpc_bridge, "_dev_src_dir", return_value=None))
        self.folder = Path(self.enterContext(temp_dir())).resolve()
        self.gateway = GatewayClient(self.folder / "gateway.exe")
        self.runner = self.folder / "XYTD_Runner.exe"
        self.bridge = GenesisRpcBridge(self.gateway, lambda: self.runner, self.folder)

    def exchange(self, tool, failure, reply):
        # 即使缓存中有其他会话，也只能派发给本次清单核实的实例。
        self.gateway._session = "2@HOST"
        result = MakeDwgContext("job", "edit")
        sent = []

        def dispatch(session, command="", *, timeout):
            self.assertEqual(session, "1@HOST")
            self.assertTrue(command.startswith(f"COM script_run,name={self.runner.as_posix()},params=--rpc "))
            sent.append((session, timeout))
            request, response = rpc_paths(command.partition("params=")[2])
            self.assertEqual(response.parent, self.folder)
            name, action, args, kwargs = decode_request(request.read_text("utf-8"))
            self.assertEqual((name, action, args), (tool, "load_context", ()))
            mode = "readonly_entity" if tool == "line_check" else "editor"
            self.assertEqual(kwargs["_job_scope"], (session, "job", "edit", "1", mode))
            if reply:
                pending = response.with_suffix(".json.tmp")
                pending.write_text(encode_response(reply != "error", result, "ValueError", "first denied"), "utf-8")
                if reply != "pending":
                    pending.replace(response)
            if failure == "timeout":
                raise subprocess.TimeoutExpired("gateway", timeout)
            return subprocess.CompletedProcess([], 1 if failure == "stale" else 10004, "", "")

        self.gateway._run = dispatch
        if reply == "final":
            self.assertEqual(self.bridge.call(tool, "load_context"), result)
        else:
            with self.assertRaises(RpcError) as caught:
                self.bridge.call(tool, "load_context")
            if reply == "error":
                self.assertEqual((caught.exception.code, str(caught.exception)), ("remote_error", "first denied"))
            else:
                self.assertEqual(caught.exception.code, "timeout" if failure == "timeout" else "gateway_busy")
                self.assertIn("不要重复执行", str(caught.exception))
        self.assertEqual(sent, [("1@HOST", 300 if tool == "drill_resize" else 60)])
        self.assertEqual(self.gateway.current_session, "1@HOST")
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_scoped_load_never_replays_and_accepts_only_published_receipts(self):
        for tool in ("line_check", "drill_resize", "makedwg", "makedwg_smt", "stretch_edge"):
            for failure in ("busy", "stale", "timeout"):
                for reply in (None, "pending", "final", "error"):
                    with self.subTest(tool=tool, failure=failure, reply=reply):
                        self.exchange(tool, failure, reply)
