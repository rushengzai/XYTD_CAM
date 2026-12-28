import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core import rpc_bridge
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, RpcServiceProxy, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.modules import dock
from xytd_cam.ui.contracts import (
    EndholeRequest, GoldAreaRequest, LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgRequest,
    OutputDrlContext, OutputDrlRequest, SlotAddOneRequest,
)

if __package__:
    from .rpc_transport_cases import rpc_paths, _RpcTransportCases
else:
    from rpc_transport_cases import rpc_paths, _RpcTransportCases


class GenesisRpcBridgeTests(_RpcTransportCases, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.rpc_dir = Path(tmp.name).resolve() / "rpc"
        self.runner = Path(tmp.name).resolve() / "XYTD_Runner.exe"
        self.gateway = Mock(spec=GatewayClient)
        self.bridge = GenesisRpcBridge(self.gateway, lambda: self.runner, self.rpc_dir)

    def assert_rpc_error(self, code, message, *, tool="makedwg", **kwargs):
        with self.assertRaisesRegex(RpcError, message) as exc:
            self.bridge.call(tool, "load_context", **kwargs)
        self.assertEqual(exc.exception.code, code)
        self.assertIsInstance(exc.exception.detail, str)
        self.assertEqual(list(self.rpc_dir.glob("*")), [])

    def test_round_trip_utf8_and_cleanup_including_pending_files(self):
        request_value = MakeDwgRequest("工单", "pnl", ("ct",))
        result_value = MakeDwgContext("工单", "pnl")

        def exchange(script, params, timeout):
            self.assertEqual(script, self.runner.as_posix())
            self.assertEqual(timeout, 300)
            request, response = rpc_paths(params)
            self.assertEqual((request.parent, response.parent), (self.rpc_dir, self.rpc_dir))
            self.assertRegex(request.name, rf"^req_{os.getpid()}_[0-9a-f]{{8}}\.json$")
            self.assertEqual(response.name, request.name.replace("req_", "res_", 1))
            self.assertFalse(response.exists())
            text = request.read_text(encoding="utf-8")
            self.assertIn("工单", text)
            self.assertEqual(decode_request(text), ("makedwg", "run", (request_value,), {"extra": True}))
            response.write_text(encode_response(True, result_value), encoding="utf-8")
            request.with_suffix(".json.tmp").touch()
            response.with_suffix(".json.tmp").touch()
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        self.assertEqual(self.bridge.call("makedwg", "run", (request_value,), {"extra": True}), result_value)
        self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_output_drl_forwards_only_selected_layer_types_across_runner_calls(self):
        proxy = create_rpc_service("output_drl", self.bridge)
        context = OutputDrlContext("JobX", "pnl", layers=(
            LayerMeta("f01", layer_type="drill"), LayerMeta("f02", layer_type="drill"), LayerMeta("gko"),
        ))
        request = OutputDrlRequest("jobx", "pnl-2", "D:/exports", ("f01", "gko", "missing"))

        def exchange(script, params, timeout):
            source, response = rpc_paths(params)
            payload = decode_request(source.read_text(encoding="utf-8"))
            if payload[1] == "load_context":
                self.assertEqual(payload, ("output_drl", "load_context", (), {}))
                response.write_text(encode_response(True, context), encoding="utf-8")
            else:
                self.assertEqual(payload, ("output_drl", "run", (request,), {
                    "expected_layer_types": {"f01": "drill", "gko": "document", "missing": ""},
                }))
                response.write_text(encode_response(True, "ok"), encoding="utf-8")
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        self.assertEqual(proxy.load_context(), context)
        self.assertEqual(proxy.run(request), "ok")

    def test_missing_response_is_protocol_error_after_one_read(self):
        self.gateway.run_script.return_value = (0, "")
        with patch.object(Path, "read_text", side_effect=FileNotFoundError) as read_response:
            self.assert_rpc_error("protocol_error", "^统一执行器未写入 RPC 响应。$", tool="char_edit", timeout=0.1)
        read_response.assert_called_once_with(encoding="utf-8")

    def test_remote_error_has_priority_over_gateway_status(self):
        for status in (0, 13):
            def exchange(script, params, timeout):
                _, response = rpc_paths(params)
                response.write_text(
                    encode_response(False, error_type="ValueError", message="目标层不存在"), encoding="utf-8",
                )
                return status, "gateway output"

            with self.subTest(status=status):
                self.gateway.run_script.side_effect = exchange
                self.assert_rpc_error("remote_error", "^目标层不存在$")

    def test_valid_success_response_is_returned_even_with_nonzero_gateway_status(self):
        def exchange(script, params, timeout):
            _, response = rpc_paths(params)
            response.write_text(encode_response(True, "完成"), encoding="utf-8")
            return 13, "gateway output"

        self.gateway.run_script.side_effect = exchange
        self.assertEqual(self.bridge.call("makedwg", "run"), "完成")
        self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_corrupt_response_is_a_protocol_error(self):
        for data in (b"{", b"\xff", b'{"version":9,"ok":true,"result":null}'):
            def exchange(script, params, timeout):
                _, response = rpc_paths(params)
                response.write_bytes(data)
                return 0, ""

            with self.subTest(data=data):
                self.gateway.run_script.side_effect = exchange
                self.assert_rpc_error("protocol_error", "无法读取.*RPC 响应")

    def test_encoding_error_prevents_gateway_call_and_cleans_files(self):
        with self.assertRaisesRegex(RpcError, "无法写入 RPC 请求") as exc:
            self.bridge.call("makedwg", "run", (object(),))
        self.assertEqual(exc.exception.code, "protocol_error")
        self.gateway.run_script.assert_not_called()
        self.assertEqual(list(self.rpc_dir.iterdir()), [])


class RpcDirectoryTests(unittest.TestCase):
    def test_uses_override_or_valid_temp_and_creates_directory(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            temp_dir = Path(tmp).resolve()
            override = temp_dir / "custom"
            with patch.dict(os.environ, {"XYTD_RPC_DIR": str(override)}):
                self.assertEqual(rpc_bridge.resolve_rpc_dir(), override)
                self.assertTrue(override.is_dir())
            with patch.dict(os.environ, {"XYTD_RPC_DIR": ""}), patch.object(
                tempfile, "gettempdir", return_value=str(temp_dir),
            ):
                self.assertEqual(rpc_bridge.resolve_rpc_dir(), temp_dir / "xytd_rpc")
                self.assertTrue((temp_dir / "xytd_rpc").is_dir())

    def test_non_ascii_or_whitespace_temp_falls_back_and_creates_directory(self):
        for temp in ("C:/tmp/临时", "C:/tmp/Work Space", "C:/tmp/Tab\tFolder"):
            with self.subTest(temp=temp), patch.dict(os.environ, {"XYTD_RPC_DIR": ""}), patch.object(
                tempfile, "gettempdir", return_value=temp,
            ), patch.object(Path, "resolve", autospec=True, side_effect=lambda path: path), patch.object(
                Path, "mkdir", autospec=True,
            ) as mkdir:
                directory = rpc_bridge.resolve_rpc_dir()
                self.assertEqual(directory, Path("C:/tmp/xytd_rpc"))
                mkdir.assert_called_once_with(directory, parents=True, exist_ok=True)

    def test_rejects_invalid_override_instead_of_silently_replacing_it(self):
        for name in ("RPC临时", "RPC Temp"):
            override = str(Path.cwd() / name)
            with self.subTest(override=override), patch.dict(os.environ, {"XYTD_RPC_DIR": override}):
                with self.assertRaisesRegex(RpcError, "ASCII.*空白") as exc:
                    rpc_bridge.resolve_rpc_dir()
                self.assertEqual(exc.exception.code, "protocol_error")

    def test_missing_system_temp_reports_protocol_error(self):
        with patch.dict(os.environ, {"XYTD_RPC_DIR": ""}), patch.object(
            tempfile, "gettempdir", side_effect=FileNotFoundError("系统临时目录不可用"),
        ):
            with self.assertRaisesRegex(RpcError, "无法定位 RPC 交换目录") as exc:
                rpc_bridge.resolve_rpc_dir()
        self.assertEqual(exc.exception.code, "protocol_error")

    def test_standalone_runner_finder_uses_repo_and_prefers_suite(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp).resolve()
            with patch.object(sys, "frozen", False, create=True), patch.object(
                rpc_bridge, "__file__", str(root / "src/xytd_cam/core/rpc_bridge.py"),
            ), patch.dict(os.environ, {"XYTD_RUNNER_EXE": ""}):
                self.assertIsNone(rpc_bridge.find_runner_executable())
                standalone = root / "dist/XYTD_Runner/XYTD_Runner.exe"
                standalone.parent.mkdir(parents=True)
                standalone.touch()
                self.assertEqual(rpc_bridge.find_runner_executable(), standalone)
                suite = root / "dist/XYTD_CAM_Suite/XYTD_Runner.exe"
                suite.parent.mkdir()
                suite.touch()
                self.assertEqual(rpc_bridge.find_runner_executable(), suite)

    def test_runner_override_prefers_existing_file_and_falls_back_to_suite(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp).resolve()
            suite = root / "dist/XYTD_CAM_Suite/XYTD_Runner.exe"
            suite.parent.mkdir(parents=True)
            suite.touch()
            override = root / "custom.exe"
            with patch.object(sys, "frozen", False, create=True), patch.object(
                rpc_bridge, "__file__", str(root / "src/xytd_cam/core/rpc_bridge.py"),
            ), patch.dict(os.environ, {"XYTD_RUNNER_EXE": str(override)}):
                self.assertEqual(rpc_bridge.find_runner_executable(), suite)
                override.touch()
                self.assertEqual(rpc_bridge.find_runner_executable(), override)

    def test_development_runner_override_applies_to_executable_lookup_and_dock_service(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp).resolve()
            suite = root / "dist/XYTD_CAM_Suite/XYTD_Runner.exe"
            standalone = root / "dist/XYTD_Runner/XYTD_Runner.exe"
            for runner in (suite, standalone):
                runner.parent.mkdir(parents=True)
                runner.touch()
            with patch.object(sys, "frozen", False, create=True), patch.object(
                dock, "__file__", str(root / "src/xytd_cam/modules/dock.py"),
            ), patch.dict(os.environ, {"XYTD_RUNNER_EXE": str(standalone)}):
                self.assertEqual(rpc_bridge.find_executable("XYTD_Runner", root), standalone)
                self.assertEqual(dock.DockService()._find_runner(), standalone)
                self.assertIsNone(rpc_bridge.find_executable("XYTD_Dock", root))

    def test_frozen_runner_lookup_ignores_existing_override(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp).resolve()
            dock_executable = root / "installed/XYTD_Dock.exe"
            installed = dock_executable.with_name("XYTD_Runner.exe")
            override = root / "override.exe"
            installed.parent.mkdir()
            installed.touch()
            override.touch()
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "executable", str(dock_executable),
            ), patch.dict(os.environ, {"XYTD_RUNNER_EXE": str(override)}):
                self.assertEqual(rpc_bridge.find_executable("XYTD_Runner", root), installed)


class RpcProxyTests(unittest.TestCase):
    def test_output_drl_uses_only_the_latest_successful_context_for_this_job_and_proxy(self):
        bridge = Mock(spec=GenesisRpcBridge)
        proxy = create_rpc_service("output_drl", bridge)
        request = OutputDrlRequest("job", "pnl", "D:/exports", ("f01",))
        proxy.run(request)
        bridge.call.assert_called_with("output_drl", "run", (request,), {})

        for kind in ("drill", "document"):
            bridge.call.return_value = OutputDrlContext("job", "pnl", layers=(LayerMeta("f01", layer_type=kind),))
            proxy.load_context()
            proxy.run(request=request)
            bridge.call.assert_called_with("output_drl", "run", (), {
                "request": request, "expected_layer_types": {"f01": kind},
            })

        bridge.call.side_effect = RpcError("timeout")
        with self.assertRaises(RpcError):
            proxy.load_context()
        bridge.call.side_effect = None
        proxy.run(request)
        bridge.call.assert_called_with("output_drl", "run", (request,), {"expected_layer_types": {"f01": "document"}})
        create_rpc_service("output_drl", bridge).run(request)
        bridge.call.assert_called_with("output_drl", "run", (request,), {})

        bridge.call.return_value = OutputDrlContext("other", "pnl", layers=(LayerMeta("f01", layer_type="signal"),))
        proxy.load_context()
        proxy.run(request)
        bridge.call.assert_called_with("output_drl", "run", (request,), {})

    def test_all_tools_expose_and_forward_only_their_protocol_methods(self):
        bridge = Mock(spec=GenesisRpcBridge)
        request = MakeDwgRequest("job", "pnl", ("ct",))
        no_step = ("makedwg", "fengbian_pnl", "fengbian_set", "output_tgz", "output_dxf", "output_gerber",
                   "fengbian_mesh_pnl", "fengbian_vent_pnl", "fengbian_complex",
                   "output_drl", "endhole")
        step_aware = ("align_frame", "add_mark_smt", "stretch_edge",
                      "delete_dup_hole", "line_check")
        for tool in no_step + step_aware:
            with self.subTest(tool=tool):
                proxy = create_rpc_service(tool, bridge)
                self.assertIsInstance(proxy, RpcServiceProxy)
                self.assertIs(proxy.load_context(), bridge.call.return_value)
                bridge.call.assert_called_with(tool, "load_context", (), {})
                if tool in step_aware:
                    self.assertIs(proxy.load_context(step="edit"), bridge.call.return_value)
                    bridge.call.assert_called_with(tool, "load_context", (), {"step": "edit"})
                else:
                    with self.assertRaises(AttributeError):
                        proxy.unknown_action()
                if tool != "endhole":
                    self.assertIs(proxy.run(request), bridge.call.return_value)
                    bridge.call.assert_called_with(tool, "run", (request,), {})
                self.assertEqual(hasattr(proxy, "run"), tool != "endhole")
                self.assertEqual(hasattr(proxy, "export_dwg"), tool == "makedwg")
                self.assertEqual(hasattr(proxy, "preview_layout"), tool == "makedwg")
                self.assertEqual(hasattr(proxy, "apply"), tool == "endhole")
                self.assertEqual(hasattr(proxy, "load_tools"), tool == "endhole")

        makedwg = create_rpc_service("makedwg", bridge)
        export = MakeDwgExportRequest("job", "pnl", "pnl-dwg", "D:/exports")
        self.assertIs(makedwg.export_dwg(export), bridge.call.return_value)
        bridge.call.assert_called_with("makedwg", "export_dwg", (export,), {})
        self.assertIs(makedwg.preview_layout(request), bridge.call.return_value)
        bridge.call.assert_called_with("makedwg", "preview_layout", (request,), {})

        endhole = create_rpc_service("endhole", bridge)
        endhole_request = EndholeRequest("job", "pnl", "drl")
        self.assertIs(endhole.load_tools("job", "pnl", "drl"), bridge.call.return_value)
        bridge.call.assert_called_with("endhole", "load_tools", ("job", "pnl", "drl"), {})
        self.assertIs(endhole.apply(endhole_request), bridge.call.return_value)
        bridge.call.assert_called_with("endhole", "apply", (endhole_request,), {})

    def test_gold_area_and_slot_proxies_forward_only_their_protocol_methods(self):
        bridge = Mock(spec=GenesisRpcBridge)
        gold = create_rpc_service("gold_area", bridge)
        slot = create_rpc_service("slot_add_one", bridge)
        for tool_id, proxy, methods in (
            ("gold_area", gold, {"load_context", "compute"}),
            ("slot_add_one", slot, {"load_context", "load_tools", "apply"}),
        ):
            with self.subTest(tool=tool_id):
                self.assertIsInstance(proxy, RpcServiceProxy)
                self.assertEqual({name for name in dir(proxy) if not name.startswith("_")}, methods)
                self.assertIs(proxy.load_context(), bridge.call.return_value)
                bridge.call.assert_called_with(tool_id, "load_context", (), {})
                self.assertIs(proxy.load_context(step="PNL"), bridge.call.return_value)
                bridge.call.assert_called_with(tool_id, "load_context", (), {"step": "PNL"})
        gold_request = GoldAreaRequest("job", "PNL")
        self.assertIs(gold.compute(gold_request), bridge.call.return_value)
        bridge.call.assert_called_with("gold_area", "compute", (gold_request,), {})
        self.assertIs(slot.load_tools("job", "PNL", "drl"), bridge.call.return_value)
        bridge.call.assert_called_with("slot_add_one", "load_tools", ("job", "PNL", "drl"), {})
        slot_request = SlotAddOneRequest("job", "PNL", ("drl",))
        self.assertIs(slot.apply(slot_request), bridge.call.return_value)
        bridge.call.assert_called_with("slot_add_one", "apply", (slot_request,), {})

    def test_factory_rejects_unknown_tool(self):
        with self.assertRaisesRegex(ValueError, "未知.*recorder"):
            create_rpc_service("recorder", Mock(spec=GenesisRpcBridge))
