import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core import rpc_bridge
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, RpcServiceProxy, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.modules import dock
from xytd_cam.contracts import (
    EndholeRequest, GoldAreaRequest, LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgRequest,
    ImpedanceContext, ImpedancePlace, ImpedanceRequest, ImpedanceResult,
    OutputDrlContext, OutputDrlRequest, SlotAddOneRequest,
)
from tests.temp_paths import temp_dir as make_temp_dir

if __package__:
    from .rpc_transport_cases import rpc_paths, scoped_context, _RpcTransportCases
else:
    from rpc_transport_cases import rpc_paths, scoped_context, _RpcTransportCases


class GenesisRpcBridgeTests(_RpcTransportCases, unittest.TestCase):
    def setUp(self):
        tmp = make_temp_dir()
        self.addCleanup(tmp.cleanup)
        self.rpc_dir = Path(tmp.name).resolve() / "rpc"
        self.runner = Path(tmp.name).resolve() / "XYTD_Runner.exe"
        self.resolve = self.enterContext(scoped_context())
        self.gateway = Mock(spec=GatewayClient)
        self.bridge = GenesisRpcBridge(self.gateway, lambda: self.runner, self.rpc_dir)

    def assert_rpc_error(self, code, message, *, tool="makedwg", **kwargs):
        with self.assertRaisesRegex(RpcError, message) as exc:
            self.bridge.call(tool, "load_context", **kwargs)
        self.assertEqual(exc.exception.code, code)
        self.assertIsInstance(exc.exception.detail, str)
        self.assertEqual(list(self.rpc_dir.glob("*")), [])

    def test_call_cannot_write_without_a_loaded_window_or_inject_a_route(self):
        request = MakeDwgRequest("job", "edit", ("ct",))
        with self.assertRaisesRegex(RpcError, "请先加载本窗口"):
            self.bridge.call("makedwg", "run", (request,))
        with self.assertRaisesRegex(RpcError, "工单只能从工作台清单选择"):
            self.bridge.call("makedwg", "run", (request,), {
                "_job_scope": ("1@HOST", "job", "edit", "1", "editor"),
            })
        self.gateway.run_script.assert_not_called()
        self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_round_trip_utf8_and_cleanup_including_pending_files(self):
        request_value = MakeDwgRequest("job", "edit", ("工单",))
        result_value = MakeDwgContext("job", "edit")

        def exchange(script, params, timeout, **options):
            self.assertEqual(script, self.runner.as_posix())
            self.assertEqual(timeout, 300)
            request, response = rpc_paths(params)
            self.assertEqual((request.parent, response.parent), (self.rpc_dir, self.rpc_dir))
            self.assertRegex(request.name, rf"^req_{os.getpid()}_[0-9a-f]{{8}}\.json$")
            self.assertEqual(response.name, request.name.replace("req_", "res_", 1))
            self.assertFalse(response.exists())
            text = request.read_text(encoding="utf-8")
            self.assertIn("工单", text)
            self.assertEqual(decode_request(text), ("makedwg", "run", (request_value,), {
                "extra": True, "_job_scope": ("1@HOST", "job", "edit", "1", "editor"),
            }))
            response.write_text(encode_response(True, result_value), encoding="utf-8")
            request.with_suffix(".json.tmp").touch()
            response.with_suffix(".json.tmp").touch()
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        self.assertEqual(self.loaded_proxy("makedwg").run(request_value, extra=True), result_value)
        self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_impedance_requires_existing_active_page_for_selection_write_and_locate(self):
        proxy = create_rpc_service("impedance_adjust", self.bridge)
        context = ImpedanceContext("job", "edit", "diff", "selection", 46, 4)
        request = ImpedanceRequest("job", "edit", "diff", context.selection, 55, 95)
        place = ImpedancePlace("job", "edit", "diff", 12., 15., "此段仅改宽")
        result = ImpedanceResult(True, "部分调整", (place,))
        replies = {"load_context": ((), context), "run": ((request,), result), "locate": ((place,), "已定位")}

        def exchange(script, params, timeout, **options):
            source, response = rpc_paths(params)
            tool, action, args, kwargs = decode_request(source.read_text(encoding="utf-8"))
            self.assertEqual(tool, "impedance_adjust")
            self.assertEqual(kwargs["_job_scope"], ("1@HOST", "job", "edit", "1", "strict_existing"))
            expected_args, reply = replies[action]
            self.assertEqual(args, expected_args)
            response.write_text(encode_response(True, reply), encoding="utf-8")
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        self.assertEqual(proxy.load_context(), context)
        self.assertEqual(proxy.run(request), result)
        self.assertEqual(proxy.locate(place), "已定位")
        with scoped_context("job", "pnl", ("edit", "pnl")):
            with self.assertRaisesRegex(RpcError, "活动页已切换"):
                proxy.run(request)
        self.assertEqual(self.gateway.run_script.call_count, 3)

    def test_output_drl_forwards_only_selected_layer_types_across_runner_calls(self):
        self.enterContext(scoped_context("JobX", "pnl", ("pnl", "pnl-2")))
        proxy = create_rpc_service("output_drl", self.bridge)
        context = OutputDrlContext("JobX", "pnl", ("pnl", "pnl-2"), layers=(
            LayerMeta("f01", layer_type="drill"), LayerMeta("f02", layer_type="drill"), LayerMeta("gko"),
        ))
        request = OutputDrlRequest("jobx", "pnl-2", "D:/exports", ("f01", "gko", "missing"))

        def exchange(script, params, timeout, **options):
            source, response = rpc_paths(params)
            payload = decode_request(source.read_text(encoding="utf-8"))
            if payload[1] == "load_context":
                self.assertEqual(payload, ("output_drl", "load_context", (), {
                    "_job_scope": ("1@HOST", "JobX", "pnl", "1", "readonly_entity"),
                }))
                response.write_text(encode_response(True, context), encoding="utf-8")
            else:
                self.assertEqual(payload, ("output_drl", "run", (request,), {
                    "_job_scope": ("1@HOST", "JobX", "pnl-2", None, "editor"),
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
            self.assert_rpc_error("protocol_error", "^统一执行器未写入 RPC 响应。\n.*不要重复执行。$", tool="char_edit", timeout=0.1)
        read_response.assert_called_once_with(encoding="utf-8")

    def test_remote_error_has_priority_over_gateway_status(self):
        for status in (0, 13):
            def exchange(script, params, timeout, **options):
                _, response = rpc_paths(params)
                response.write_text(
                    encode_response(False, error_type="ValueError", message="目标层不存在"), encoding="utf-8",
                )
                return status, "gateway output"

            with self.subTest(status=status):
                self.gateway.run_script.side_effect = exchange
                self.assert_rpc_error("remote_error", "^目标层不存在$")

    def test_valid_success_response_is_returned_even_with_nonzero_gateway_status(self):
        def exchange(script, params, timeout, **options):
            _, response = rpc_paths(params)
            response.write_text(encode_response(True, "完成"), encoding="utf-8")
            return 13, "gateway output"

        self.gateway.run_script.side_effect = exchange
        self.assertEqual(self.invoke_action("makedwg", "run"), "完成")
        self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_corrupt_response_is_a_protocol_error(self):
        for data in (b"{", b"\xff", b'{"version":9,"ok":true,"result":null}'):
            def exchange(script, params, timeout, **options):
                _, response = rpc_paths(params)
                response.write_bytes(data)
                return 0, ""

            with self.subTest(data=data):
                self.gateway.run_script.side_effect = exchange
                self.assert_rpc_error("protocol_error", "无法读取.*RPC 响应")

    def test_encoding_error_prevents_gateway_call_and_cleans_files(self):
        with self.assertRaisesRegex(RpcError, "无法写入 RPC 请求") as exc:
            self.loaded_proxy("makedwg").run(MakeDwgRequest("job", "edit", ()), extra=object())
        self.assertEqual(exc.exception.code, "protocol_error")
        self.gateway.run_script.assert_not_called()
        self.assertEqual(list(self.rpc_dir.iterdir()), [])


class RpcDirectoryTests(unittest.TestCase):
    def test_uses_override_or_valid_temp_and_creates_directory(self):
        with make_temp_dir() as tmp:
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
        with make_temp_dir() as tmp:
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
        with make_temp_dir() as tmp:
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
        with make_temp_dir() as tmp:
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
        with make_temp_dir() as tmp:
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
    def test_output_drl_only_uses_this_windows_valid_context(self):
        from tests.fakes import local_rpc_bridge

        dispatch = Mock()
        bridge = local_rpc_bridge(self, dispatch, job="job")
        proxy = create_rpc_service("output_drl", bridge)
        request = OutputDrlRequest("job", "pnl", "D:/exports", ("f01",))
        for kind in ("drill", "document"):
            dispatch.return_value = OutputDrlContext("job", "pnl", ("pnl",), (LayerMeta("f01", layer_type=kind),))
            proxy.load_context()
            with self.assertRaisesRegex(RpcError, "本窗口"):
                create_rpc_service("output_drl", bridge).run(request)
            with self.assertRaisesRegex(RpcError, "请求料号"):
                proxy.run(OutputDrlRequest("other", "pnl", "D:/exports", ("f01",)))
            dispatch.return_value = "ok"
            self.assertEqual(proxy.run(request=request), "ok")
            dispatch.assert_called_with("output_drl", "run", (), {
                "request": request, "expected_layer_types": {"f01": kind},
            })

        dispatch.return_value = OutputDrlContext("job", "pnl", ("pnl",))
        proxy.load_context()
        dispatch.side_effect = RpcError("timeout")
        with self.assertRaisesRegex(RpcError, "超时"):
            proxy.load_context()
        dispatch.reset_mock()
        with self.assertRaisesRegex(RpcError, "未在本窗口加载"):
            proxy.run(request)
        dispatch.assert_not_called()

    def test_all_tools_expose_and_forward_only_their_protocol_methods(self):
        bridge = Mock(spec=GenesisRpcBridge)
        request = MakeDwgRequest("job", "pnl", ("ct",))
        no_step = ("makedwg", "fengbian_pnl", "fengbian_set", "output_tgz", "output_dxf", "output_gerber",
                   "fengbian_mesh_pnl", "fengbian_vent_pnl", "fengbian_complex",
                   "output_drl", "endhole")
        step_aware = ("align_frame", "add_mark_smt", "stretch_edge",
                      "delete_dup_hole", "line_check", "netlist_compare")
        for tool in no_step + step_aware:
            with self.subTest(tool=tool):
                proxy = create_rpc_service(tool, bridge)
                self.assertIsInstance(proxy, RpcServiceProxy)
                self.assertIs(proxy.load_context(), bridge._call.return_value)
                bridge._call.assert_called_with(tool, "load_context", (), {}, owner=proxy)
                if tool in step_aware:
                    self.assertIs(proxy.load_context(step="edit"), bridge._call.return_value)
                    bridge._call.assert_called_with(tool, "load_context", (), {"step": "edit"}, owner=proxy)
                else:
                    with self.assertRaises(AttributeError):
                        proxy.unknown_action()
                if tool != "endhole":
                    self.assertIs(proxy.run(request), bridge._call.return_value)
                    bridge._call.assert_called_with(tool, "run", (request,), {}, owner=proxy)
                self.assertEqual(hasattr(proxy, "run"), tool != "endhole")
                self.assertEqual(hasattr(proxy, "export_dwg"), tool == "makedwg")
                self.assertEqual(hasattr(proxy, "preview_layout"), tool == "makedwg")
                self.assertEqual(hasattr(proxy, "apply"), tool == "endhole")
                self.assertEqual(hasattr(proxy, "load_tools"), tool == "endhole")

        makedwg = create_rpc_service("makedwg", bridge)
        export = MakeDwgExportRequest("job", "pnl", "pnl-dwg", "D:/exports")
        self.assertIs(makedwg.export_dwg(export), bridge._call.return_value)
        bridge._call.assert_called_with("makedwg", "export_dwg", (export,), {}, owner=makedwg)
        self.assertIs(makedwg.preview_layout(request), bridge._call.return_value)
        bridge._call.assert_called_with("makedwg", "preview_layout", (request,), {}, owner=makedwg)

        endhole = create_rpc_service("endhole", bridge)
        endhole_request = EndholeRequest("job", "pnl", "drl")
        self.assertIs(endhole.load_tools("job", "pnl", "drl"), bridge._call.return_value)
        bridge._call.assert_called_with("endhole", "load_tools", ("job", "pnl", "drl"), {}, owner=endhole)
        self.assertIs(endhole.apply(endhole_request), bridge._call.return_value)
        bridge._call.assert_called_with("endhole", "apply", (endhole_request,), {}, owner=endhole)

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
                self.assertIs(proxy.load_context(), bridge._call.return_value)
                bridge._call.assert_called_with(tool_id, "load_context", (), {}, owner=proxy)
                self.assertIs(proxy.load_context(step="PNL"), bridge._call.return_value)
                bridge._call.assert_called_with(tool_id, "load_context", (), {"step": "PNL"}, owner=proxy)
        gold_request = GoldAreaRequest("job", "PNL")
        self.assertIs(gold.compute(gold_request), bridge._call.return_value)
        bridge._call.assert_called_with("gold_area", "compute", (gold_request,), {}, owner=gold)
        self.assertIs(slot.load_tools("job", "PNL", "drl"), bridge._call.return_value)
        bridge._call.assert_called_with("slot_add_one", "load_tools", ("job", "PNL", "drl"), {}, owner=slot)
        slot_request = SlotAddOneRequest("job", "PNL", ("drl",))
        self.assertIs(slot.apply(slot_request), bridge._call.return_value)
        bridge._call.assert_called_with("slot_add_one", "apply", (slot_request,), {}, owner=slot)

    def test_factory_rejects_unknown_tool(self):
        with self.assertRaisesRegex(ValueError, "未知.*recorder"):
            create_rpc_service("recorder", Mock(spec=GenesisRpcBridge))
