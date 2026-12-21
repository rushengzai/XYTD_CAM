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


def rpc_paths(params):
    flag, request, response = params.split(" ")
    if flag != "--rpc":
        raise ValueError(params)
    return Path(request), Path(response)


class GenesisRpcBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.rpc_dir = Path(tmp.name).resolve() / "rpc"
        self.runner = Path(tmp.name).resolve() / "XYTD_Runner.exe"
        self.gateway = Mock(spec=GatewayClient)
        self.bridge = GenesisRpcBridge(self.gateway, lambda: self.runner, self.rpc_dir)

    def assert_rpc_error(self, code, message, **kwargs):
        with self.assertRaisesRegex(RpcError, message) as exc:
            self.bridge.call("makedwg", "load_context", **kwargs)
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

    def test_dev_source_prefix_uses_posix_path(self):
        source = self.rpc_dir.parent / "src"
        source.mkdir()

        def exchange(script, params, timeout):
            self.assertEqual(script, self.runner.as_posix())
            flag, path, rpc_params = params.split(" ", 2)
            self.assertEqual((flag, path), ("--dev-src", source.as_posix()))
            request, response = rpc_paths(rpc_params)
            self.assertEqual(request.parent, self.rpc_dir)
            response.write_text(encode_response(True, "live source"), encoding="utf-8")
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        with patch.object(sys, "frozen", False, create=True), patch.dict(os.environ, {"XYTD_DEV_SRC": f" {source} "}):
            self.assertEqual(self.bridge.call("makedwg", "load_context"), "live source")

    def test_invalid_dev_source_directory_prevents_gateway_call(self):
        with patch.object(sys, "frozen", False, create=True):
            for name in ("中文", "with space", "with,comma", "missing"):
                source = self.rpc_dir.parent / name
                if name != "missing":
                    source.mkdir()
                with self.subTest(name=name), patch.dict(os.environ, {"XYTD_DEV_SRC": str(source)}):
                    self.assert_rpc_error("protocol_error", "XYTD_DEV_SRC")
        self.gateway.run_script.assert_not_called()

    def test_frozen_bridge_ignores_both_dev_overrides(self):
        folder = self.rpc_dir.parent
        self.runner.touch()
        override = folder / "custom.exe"
        override.touch()
        bridge = GenesisRpcBridge(self.gateway, rpc_dir=self.rpc_dir)

        def exchange(script, params, timeout):
            self.assertEqual(script, self.runner.as_posix())
            _, response = rpc_paths(params)
            response.write_text(encode_response(True, "frozen"), encoding="utf-8")
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        with patch.object(sys, "frozen", True, create=True), patch.object(
            sys, "executable", str(folder / "XYTD_Dock.exe"),
        ), patch.dict(os.environ, {"XYTD_RUNNER_EXE": str(override), "XYTD_DEV_SRC": str(folder / "missing")}):
            self.assertEqual(bridge.call("makedwg", "load_context"), "frozen")

    def test_query_action_and_explicit_timeouts(self):
        def exchange(script, params, timeout):
            _, response = rpc_paths(params)
            response.write_text(encode_response(True, timeout), encoding="utf-8")
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        self.assertEqual(self.bridge.call("makedwg", "load_context"), 60)
        bridge = GenesisRpcBridge(self.gateway, lambda: self.runner, self.rpc_dir, 7, 19)
        self.assertEqual(bridge.call("endhole", "load_tools"), 7)
        self.assertEqual(bridge.call("endhole", "apply"), 19)
        self.assertEqual(bridge.call("drill_resize", "load_context"), 19)
        self.assertEqual(bridge.call("drill_resize", "load_tools"), 7)
        self.assertEqual(bridge.call("makedwg", "export_dwg", timeout=2.5), 2.5)

    def test_concurrent_calls_serialize_across_bridges(self):
        second_bridge = GenesisRpcBridge(self.gateway, lambda: self.runner, self.rpc_dir)
        bridges = (self.bridge, self.bridge, second_bridge, second_bridge)
        start = threading.Barrier(len(bridges))
        guard = threading.Lock()
        overlap = []
        names = []
        active = 0

        def exchange(script, params, timeout):
            nonlocal active
            request, response = rpc_paths(params)
            with guard:
                active += 1
                overlap.append(active)
                names.append(request.name)
            try:
                time.sleep(0.025)
                _, _, args, _ = decode_request(request.read_text(encoding="utf-8"))
                response.write_text(encode_response(True, args[0]), encoding="utf-8")
                return 0, ""
            finally:
                with guard:
                    active -= 1

        def invoke(index, bridge):
            start.wait(timeout=5)
            return bridge.call("makedwg", "run", (index,))

        self.gateway.run_script.side_effect = exchange
        with ThreadPoolExecutor(max_workers=len(bridges)) as pool:
            pending = [pool.submit(invoke, index, bridge) for index, bridge in enumerate(bridges)]
            self.assertEqual([task.result(timeout=5) for task in pending], list(range(len(bridges))))
        self.assertEqual(overlap, [1] * len(bridges))
        self.assertEqual(len(set(names)), len(bridges))
        self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_runner_missing_leaves_gateway_untouched(self):
        self.bridge = GenesisRpcBridge(self.gateway, lambda: None, self.rpc_dir)
        self.assert_rpc_error("runner_missing", "未找到统一执行器")
        self.gateway.run_script.assert_not_called()
        self.assertFalse(self.rpc_dir.exists())

    def test_gateway_exception_categories_and_cleanup(self):
        for error, code, message in (
            (subprocess.TimeoutExpired("gateway.exe", 60), "timeout", "响应超时"),
            (RuntimeError("未检测到运行中的 Genesis 会话，请先启动 Genesis。"), "no_session", "未检测到"),
            (FileNotFoundError("gateway.exe"), "gateway_busy", "gateway.exe"),
            (OSError("进程无法启动"), "gateway_busy", "调用 Genesis 失败.*进程无法启动"),
            (subprocess.SubprocessError("管道异常"), "gateway_busy", "管道异常"),
            (RuntimeError("WHO 失败"), "gateway_busy", "WHO 失败"),
        ):
            def exchange(script, params, timeout):
                _, response = rpc_paths(params)
                response.with_suffix(".json.tmp").touch()
                raise error

            with self.subTest(code=code, exception=error):
                self.gateway.run_script.side_effect = exchange
                self.assert_rpc_error(code, message)

    def test_completed_action_reply_survives_gateway_timeout_without_replay(self):
        for ok in (True, False):
            def exchange(script, params, timeout):
                request, response = rpc_paths(params)
                self.assertEqual(decode_request(request.read_text("utf-8"))[1], "apply")
                pending = response.with_suffix(".json.tmp")
                pending.write_text(encode_response(ok, "已执行", "ValueError", "未选层"), encoding="utf-8")
                pending.replace(response)
                raise subprocess.TimeoutExpired("gateway.exe", timeout)

            with self.subTest(ok=ok):
                self.gateway.run_script.reset_mock()
                self.gateway.run_script.side_effect = exchange
                if ok:
                    self.assertEqual(self.bridge.call("endhole", "apply"), "已执行")
                else:
                    with self.assertRaisesRegex(RpcError, "^未选层$") as exc:
                        self.bridge.call("endhole", "apply")
                    self.assertEqual(exc.exception.code, "remote_error")
                self.gateway.run_script.assert_called_once()
                self.assertFalse(list(self.rpc_dir.iterdir()))

    def test_unconfirmed_write_never_suggests_retry_or_reads_other_responses(self):
        self.rpc_dir.mkdir()
        previous = self.rpc_dir / "res_previous.json"
        previous.write_text(encode_response(True, "旧请求"), encoding="utf-8")
        for case in ("pending", "partial", "duplicate", "busy", "missing", "failure"):
            def exchange(script, params, timeout):
                _, response = rpc_paths(params)
                response.with_suffix(".json.tmp").write_text(encode_response(True, "尚未提交"), encoding="utf-8")
                if case == "partial":
                    response.write_text('{"version":1,"ok":true', encoding="utf-8")
                if case == "duplicate":
                    response.write_text('{"version":1,"ok":false,"ok":true,"result":1}', encoding="utf-8")
                if case in ("missing", "busy"):
                    return (7 if case == "busy" else 0), ""
                if case == "failure":
                    raise OSError("gateway.exe")
                raise subprocess.TimeoutExpired("gateway.exe", timeout)

            with self.subTest(case=case):
                self.gateway.run_script.reset_mock()
                self.gateway.run_script.side_effect = exchange
                with self.assertRaises(RpcError) as exc:
                    self.bridge.call("output_drl", "run")
                self.assertIn("核对", str(exc.exception))
                self.assertNotIn("重试", str(exc.exception))
                self.assertIn("不要重复", str(exc.exception))
                self.gateway.run_script.assert_called_once()
                self.assertEqual(list(self.rpc_dir.iterdir()), [previous])

    def test_preexisting_same_name_rpc_files_are_not_consumed_or_removed(self):
        self.rpc_dir.mkdir()
        suffix = f"{os.getpid()}_abcdef12.json"
        old = self.rpc_dir / ("res_" + suffix)
        old.write_text(encode_response(True, "上次的结果"), encoding="utf-8")
        self.gateway.run_script.return_value = (0, "")
        with patch.object(rpc_bridge.uuid, "uuid4", return_value=Mock(hex="abcdef12")):
            with self.assertRaises(RpcError):
                self.bridge.call("output_drl", "run")
        self.gateway.run_script.assert_not_called()
        self.assertEqual(old.read_text("utf-8"), encode_response(True, "上次的结果"))

    def test_gateway_status_without_response(self):
        self.gateway.run_script.return_value = (13, "invalid")
        self.assert_rpc_error("gateway_busy", "状态码 13.*invalid")
        self.gateway.run_script.assert_called_once()

    def test_transient_10004_retries_and_recovers_when_no_files_exist(self):
        calls = 0

        def exchange(script, params, timeout):
            nonlocal calls
            calls += 1
            _, response = rpc_paths(params)
            if calls <= 2:
                return 10004, "transient"
            response.write_text(encode_response(True, "recovered"), encoding="utf-8")
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        with patch.object(rpc_bridge.time, "sleep") as sleep, \
                self.assertLogs("xytd_cam.core.rpc_bridge", "WARNING") as logs:
            self.assertEqual(self.bridge.call("makedwg", "load_context"), "recovered")
        self.assertEqual(calls, 3)
        self.assertEqual(sleep.call_count, 2)
        sleep.assert_called_with(0.2)
        self.assertEqual(len(logs.output), 2)
        self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_10004_exhausts_query_retries(self):
        self.gateway.run_script.return_value = (10004, "busy")
        with patch.object(rpc_bridge.time, "sleep") as sleep, \
                self.assertLogs("xytd_cam.core.rpc_bridge", "WARNING") as logs:
            self.assert_rpc_error("gateway_busy", "状态码 10004.*busy")
        self.assertEqual(self.gateway.run_script.call_count, 4)
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(len(logs.output), 3)

    def test_10004_never_replays_unconfirmed_actions(self):
        self.gateway.run_script.return_value = (10004, "busy")
        actions = [(tool, action) for tool, spec in rpc_bridge.TOOL_SPECS.items()
                   for action in spec.actions if action not in ("load_context", "load_tools")]
        for tool, action in actions:
            with self.subTest(tool=tool, action=action), patch.object(rpc_bridge.time, "sleep") as sleep:
                self.gateway.run_script.reset_mock()
                with self.assertRaises(RpcError) as exc:
                    self.bridge.call(tool, action)
                self.assertEqual(exc.exception.code, "gateway_busy")
                self.assertIn("不要重复执行", str(exc.exception))
                self.gateway.run_script.assert_called_once()
                sleep.assert_not_called()

    def test_10004_stops_query_retry_when_reply_arrives_during_sleep(self):
        self.gateway.run_script.return_value = (10004, "busy")
        for pending in (False, True):
            def publish(_delay):
                _, response = rpc_paths(self.gateway.run_script.call_args.kwargs["params"])
                path = response.with_suffix(".json.tmp") if pending else response
                path.write_text(encode_response(True, "first"), encoding="utf-8")

            with self.subTest(pending=pending), patch.object(rpc_bridge.time, "sleep", side_effect=publish):
                self.gateway.run_script.reset_mock()
                if pending:
                    self.assert_rpc_error("gateway_busy", "10004")
                else:
                    self.assertEqual(self.bridge.call("makedwg", "load_context"), "first")
                self.gateway.run_script.assert_called_once()

    def test_10004_never_retries_when_response_or_tmp_exists(self):
        def with_response(script, params, timeout):
            _, response = rpc_paths(params)
            response.write_text(encode_response(True, "done"), encoding="utf-8")
            return 10004, "late status"

        self.gateway.run_script.side_effect = with_response
        with patch.object(rpc_bridge.time, "sleep") as sleep:
            self.assertEqual(self.bridge.call("output_drl", "run"), "done")
        self.gateway.run_script.assert_called_once()
        sleep.assert_not_called()

        def with_tmp(script, params, timeout):
            _, response = rpc_paths(params)
            response.with_suffix(".json.tmp").write_text("partial", encoding="utf-8")
            return 10004, "in progress"

        self.gateway.run_script.reset_mock()
        self.gateway.run_script.side_effect = with_tmp
        with patch.object(rpc_bridge.time, "sleep") as sleep:
            with self.assertRaises(RpcError) as exc:
                self.bridge.call("output_drl", "run")
        self.assertEqual(exc.exception.code, "gateway_busy")
        self.assertIn("不要重复执行", str(exc.exception))
        self.gateway.run_script.assert_called_once()
        sleep.assert_not_called()

    def test_missing_response_is_protocol_error_after_one_read(self):
        self.gateway.run_script.return_value = (0, "")
        with patch.object(Path, "read_text", side_effect=FileNotFoundError) as read_response:
            self.assert_rpc_error("protocol_error", "^统一执行器未写入 RPC 响应。$", timeout=0.1)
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
                   "output_drl", "endhole")
        step_aware = ("align_frame", "add_mark_smt", "stretch_edge",
                      "netlist_compare", "delete_dup_hole", "line_check")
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
