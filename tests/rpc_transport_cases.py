"""Rpc transport cases."""

import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch
from xytd_cam.core import rpc_bridge
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_context import EditorGroup, ResolvedContext
from xytd_cam.core.job_scope import JobScope
from xytd_cam.core.genesis_instance import GenesisInstance
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.ui.contracts import (
    EndholeRequest, MakeDwgContext, MakeDwgRequest, OriginRequest, OutputDrlContext, OutputDrlRequest,
)


def fake_instance(gateway, session):
    return GenesisInstance(session, 1, "sim/get/get.exe", 301, 123456789)


def simulated_instance():
    return patch("xytd_cam.core.gateway_client.local_instance", new=fake_instance)


def scoped_context(job="job", step="edit", steps=(), session="1@HOST"):
    page = EditorGroup(job, step, "1")
    context = ResolvedContext(fake_instance(None, session), (job,), ((job, steps or (step,)),),
                              job, step, page.group, "log_group", (page,))
    return patch("xytd_cam.core.job_scope.resolve_context", return_value=context)


def rpc_paths(params):
    flag, request, response = params.split(" ")
    if flag != "--rpc":
        raise ValueError(params)
    return Path(request), Path(response)


_SIDE_EFFECT_CONTEXTS = ("makedwg", "makedwg_smt", "stretch_edge")


class _RpcTransportCases:
    def loaded_proxy(self, tool, bridge=None):
        proxy = create_rpc_service(tool, bridge or self.bridge)
        scope = JobScope.from_context(self.resolve.return_value)
        scope.loaded = True
        proxy._job_scope = scope
        if tool == "output_drl":
            proxy._context = OutputDrlContext(scope.job, scope.step, (scope.step,))
        return proxy

    def invoke_action(self, tool, action):
        proxy = self.loaded_proxy(tool)
        if action in ("load_context", "run_if_ready"):
            return getattr(proxy, action)()
        if action in ("close_results", "clear_ruler", "load_tools"):
            return getattr(proxy, action)("job", "edit", "drl")
        if tool == "output_drl":
            request = OutputDrlRequest("job", "edit", "D:/out", ("f01",))
        else:
            request = OriginRequest("job", "edit", tool)
        return getattr(proxy, action)(request)

    def test_dev_source_prefix_uses_posix_path(self):
        source = self.rpc_dir.parent / "src"
        source.mkdir()

        def exchange(script, params, timeout, **options):
            self.assertEqual(script, self.runner.as_posix())
            flag, path, rpc_params = params.split(" ", 2)
            self.assertEqual((flag, path), ("--dev-src", source.as_posix()))
            request, response = rpc_paths(rpc_params)
            self.assertEqual(request.parent, self.rpc_dir)
            response.write_text(encode_response(True, "live source"), encoding="utf-8")
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        with patch.object(sys, "frozen", False, create=True), patch.dict(os.environ, {"XYTD_DEV_SRC": f" {source} "}):
            self.assertEqual(self.loaded_proxy("makedwg").run(MakeDwgRequest("job", "edit", ())), "live source")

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

        def exchange(script, params, timeout, **options):
            self.assertEqual(script, self.runner.as_posix())
            _, response = rpc_paths(params)
            response.write_text(encode_response(True, "frozen"), encoding="utf-8")
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        with patch.object(sys, "frozen", True, create=True), patch.object(
            sys, "executable", str(folder / "XYTD_Dock.exe"),
        ), patch.dict(os.environ, {"XYTD_RUNNER_EXE": str(override), "XYTD_DEV_SRC": str(folder / "missing")}):
            self.assertEqual(self.loaded_proxy("makedwg", bridge).run(MakeDwgRequest("job", "edit", ())), "frozen")

    def test_query_action_and_explicit_timeouts(self):
        def exchange(script, params, timeout, **options):
            request, response = rpc_paths(params)
            tool, action, _, kwargs = decode_request(request.read_text("utf-8"))
            self.assertEqual(options["session_id"], "1@HOST")
            self.assertEqual(kwargs["_job_scope"][:4], ("1@HOST", "job", "edit", "1"))
            self.assertTrue(options["can_dispatch"]())
            result = MakeDwgContext("job", "edit") if action == "load_context" else timeout
            response.write_text(encode_response(True, result), encoding="utf-8")
            self.assertFalse(options["can_dispatch"]())
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        self.bridge.call("makedwg", "load_context")
        self.assertEqual(self.gateway.run_script.call_args.kwargs["timeout"], 60)
        bridge = GenesisRpcBridge(self.gateway, lambda: self.runner, self.rpc_dir, 7, 19)
        endhole = self.loaded_proxy("endhole", bridge)
        self.assertEqual(endhole.load_tools("job", "edit", "drl"), 7)
        self.assertEqual(endhole.apply(EndholeRequest("job", "edit", "drl")), 19)
        bridge.call("drill_resize", "load_context")
        self.assertEqual(self.gateway.run_script.call_args.kwargs["timeout"], 19)
        self.assertEqual(self.loaded_proxy("drill_resize", bridge).load_tools("job", "edit", "drl"), 7)
        for tool in _SIDE_EFFECT_CONTEXTS:
            with self.subTest(tool=tool):
                bridge.call(tool, "load_context")
                self.assertEqual(self.gateway.run_script.call_args.kwargs["timeout"], 7)
                bridge.call(tool, "load_context", timeout=2.5)
                self.assertEqual(self.gateway.run_script.call_args.kwargs["timeout"], 2.5)
        owner = self.loaded_proxy("makedwg", bridge)
        request = MakeDwgRequest("job", "edit", ())
        self.assertEqual(bridge._call("makedwg", "export_dwg", (request,), {}, owner=owner, timeout=2.5), 2.5)

    def test_concurrent_calls_serialize_across_bridges(self):
        second_bridge = GenesisRpcBridge(self.gateway, lambda: self.runner, self.rpc_dir)
        bridges = (self.bridge, self.bridge, second_bridge, second_bridge)
        start = threading.Barrier(len(bridges))
        guard = threading.Lock()
        overlap = []
        names = []
        active = 0

        def exchange(script, params, timeout, **options):
            nonlocal active
            request, response = rpc_paths(params)
            with guard:
                active += 1
                overlap.append(active)
                names.append(request.name)
            try:
                time.sleep(0.025)
                _, _, args, _ = decode_request(request.read_text(encoding="utf-8"))
                response.write_text(encode_response(True, args[0].index), encoding="utf-8")
                return 0, ""
            finally:
                with guard:
                    active -= 1

        def invoke(index, bridge):
            start.wait(timeout=5)
            return self.loaded_proxy("zero_point", bridge).run(OriginRequest("job", "edit", "zero_point", index=index))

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
            def exchange(script, params, timeout, **options):
                _, response = rpc_paths(params)
                response.with_suffix(".json.tmp").touch()
                raise error

            with self.subTest(code=code, exception=error):
                self.gateway.run_script.side_effect = exchange
                self.assert_rpc_error(code, message)

    def test_completed_action_reply_survives_gateway_timeout_without_replay(self):
        for ok in (True, False):
            def exchange(script, params, timeout, **options):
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
                    self.assertEqual(self.invoke_action("endhole", "apply"), "已执行")
                else:
                    with self.assertRaisesRegex(RpcError, "^未选层$") as exc:
                        self.invoke_action("endhole", "apply")
                    self.assertEqual(exc.exception.code, "remote_error")
                self.gateway.run_script.assert_called_once()
                self.assertFalse(list(self.rpc_dir.iterdir()))

    def test_unconfirmed_write_never_suggests_retry_or_reads_other_responses(self):
        self.rpc_dir.mkdir()
        previous = self.rpc_dir / "res_previous.json"
        previous.write_text(encode_response(True, "旧请求"), encoding="utf-8")
        for case in ("pending", "partial", "duplicate", "busy", "missing", "failure"):
            def exchange(script, params, timeout, **options):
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
                    self.invoke_action("output_drl", "run")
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
                self.invoke_action("output_drl", "run")
        self.gateway.run_script.assert_not_called()
        self.assertEqual(old.read_text("utf-8"), encode_response(True, "上次的结果"))

    def test_gateway_status_without_response(self):
        self.gateway.run_script.return_value = (13, "invalid")
        self.assert_rpc_error("gateway_busy", "状态码 13.*\n.*不要重复执行", tool="char_edit")
        self.gateway.run_script.assert_called_once()

    def _gateway_failure_case(self, failure, reply=None):
        # 保留真实 GatewayClient 的缓存与切会话逻辑，只替换进程调用。
        gateway = GatewayClient(self.runner.parent / "gateway.exe")
        gateway._session = "1@HOST"
        gateway._instance = fake_instance(gateway.exe, gateway._session)
        sent = []

        def dispatch(session, command="", *, timeout):
            if session == "WHO":
                return subprocess.CompletedProcess([], 0, "2@HOST", "")
            sent.append((session, timeout))
            if reply is not None or session == "2@HOST":
                _, response = rpc_paths(command.split(",params=")[1])
                pending = response.with_suffix(".json.tmp")
                payload = reply if session == "1@HOST" else encode_response(True, "新会话")
                pending.write_text(payload, encoding="utf-8")
                pending.replace(response)
            if session == "2@HOST":
                return subprocess.CompletedProcess([], 0, "0", "")
            if failure == "timeout":
                raise subprocess.TimeoutExpired("gateway.exe", timeout)
            if failure == "stale":
                return subprocess.CompletedProcess([], 1, "", "")
            return subprocess.CompletedProcess([], 0, "10004", "")

        gateway._run = dispatch
        return GenesisRpcBridge(gateway, lambda: self.runner, self.rpc_dir), sent

    @simulated_instance()
    def test_context_with_side_effects_dispatches_once_on_busy_stale_or_timeout(self):
        for tool in _SIDE_EFFECT_CONTEXTS:
            for failure in ("busy", "stale", "timeout"):
                bridge, sent = self._gateway_failure_case(failure)
                with self.subTest(tool=tool, failure=failure):
                    with self.assertRaises(RpcError) as exc:
                        bridge.call(tool, "load_context")
                    self.assertEqual(sent, [("1@HOST", 60)])
                    self.assertEqual(exc.exception.code, "timeout" if failure == "timeout" else "gateway_busy")
                    self.assertIn("不要重复执行", str(exc.exception))
                    self.assertEqual(list(self.rpc_dir.iterdir()), [])

    @simulated_instance()
    def test_context_with_side_effects_keeps_final_reply_on_gateway_failure(self):
        for tool in _SIDE_EFFECT_CONTEXTS:
            for ok in (True, False):
                for failure in ("busy", "stale", "timeout"):
                    result = MakeDwgContext("job", "edit")
                    reply = encode_response(ok, result, "ValueError", "目标层不存在")
                    bridge, sent = self._gateway_failure_case(failure, reply)
                    with self.subTest(tool=tool, ok=ok, failure=failure):
                        if ok:
                            self.assertEqual(bridge.call(tool, "load_context"), result)
                        else:
                            with self.assertRaisesRegex(RpcError, "^目标层不存在$") as exc:
                                bridge.call(tool, "load_context")
                            self.assertEqual(exc.exception.code, "remote_error")
                        self.assertEqual(sent, [("1@HOST", 60)])
                        self.assertEqual(list(self.rpc_dir.iterdir()), [])

    @simulated_instance()
    def test_stale_session_never_redirects_scoped_query(self):
        bridge, sent = self._gateway_failure_case("stale")
        with self.assertRaisesRegex(RpcError, "不要重复执行"):
            bridge.call("char_edit", "load_context")
        self.assertEqual(sent, [("1@HOST", 60)])
        self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_line_context_missing_reply_hints_and_no_replay(self):
        for tool in ("line_check", "analyze_width_spacing"):
            for status, hint in ((8008, "目标 Step 编辑页"), (10004, "直接运行 Runner EXE")):
                with self.subTest(tool=tool, status=status):
                    self.gateway.run_script.reset_mock()
                    self.gateway.run_script.return_value = (status, f"{status}\r\nGateway details")
                    with self.assertRaises(RpcError) as caught:
                        self.bridge.call(tool, "load_context")
                    self.assertEqual(caught.exception.code, "gateway_busy")
                    message = str(caught.exception)
                    self.assertEqual(message.count(str(status)), 1)
                    self.assertIn(hint, message)
                    self.assertNotIn("Gateway details", message)
                    if status == 8008:
                        self.assertIn("重试 / 刷新", message)
                        self.assertNotIn("忙", message)
                    self.gateway.run_script.assert_called_once()
                    self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_line_context_final_response_takes_priority_over_gateway_hint(self):
        result = MakeDwgContext("job", "edit")

        def exchange(script, params, timeout, **options):
            _, response = rpc_paths(params)
            response.write_text(encode_response(True, result), encoding="utf-8")
            return 8008, "8008"

        self.gateway.run_script.side_effect = exchange
        self.assertEqual(self.bridge.call("line_check", "load_context"), result)
        self.gateway.run_script.assert_called_once()

    def test_missing_editor_hint_excludes_writes_and_other_tools(self):
        self.gateway.run_script.return_value = (8008, "8008")
        for tool, action in (("line_check", "run"), ("drill_resize", "load_context"), ("makedwg", "load_context")):
            with self.subTest(tool=tool, action=action):
                with self.assertRaises(RpcError) as caught:
                    self.invoke_action(tool, action)
                self.assertNotIn("重试 / 刷新", str(caught.exception))
                self.assertIn("不要重复执行", str(caught.exception))

    def test_10004_never_replays_scoped_queries_or_writes(self):
        self.gateway.run_script.return_value = (10004, "busy")
        for tool, spec in rpc_bridge.TOOL_SPECS.items():
            for action in spec.actions:
                with self.subTest(tool=tool, action=action):
                    self.gateway.run_script.reset_mock()
                    with self.assertRaises(RpcError) as exc:
                        self.invoke_action(tool, action)
                    self.assertEqual(exc.exception.code, "gateway_busy")
                    self.assertIn("10004", str(exc.exception))
                    self.assertIn("不要重复执行", str(exc.exception))
                    self.gateway.run_script.assert_called_once()
                    self.assertEqual(list(self.rpc_dir.iterdir()), [])

    def test_10004_only_accepts_final_response_and_never_replays(self):
        for pending in (False, True):
            def exchange(script, params, timeout, **options):
                _, response = rpc_paths(params)
                path = response.with_suffix(".json.tmp") if pending else response
                path.write_text(encode_response(True, "done"), encoding="utf-8")
                self.assertFalse(options["can_dispatch"]())
                return 10004, "late status"

            with self.subTest(pending=pending):
                self.gateway.run_script.reset_mock()
                self.gateway.run_script.side_effect = exchange
                if pending:
                    with self.assertRaisesRegex(RpcError, "不要重复执行") as exc:
                        self.invoke_action("output_drl", "run")
                    self.assertEqual(exc.exception.code, "gateway_busy")
                else:
                    self.assertEqual(self.invoke_action("output_drl", "run"), "done")
                self.gateway.run_script.assert_called_once()
                self.assertEqual(list(self.rpc_dir.iterdir()), [])
