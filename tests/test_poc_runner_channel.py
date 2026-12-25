"""scripts/poc_runner_channel.py 的离线自动化单元测试。"""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "poc_runner_channel.py"


def _load_poc_module():
    spec = importlib.util.spec_from_file_location("poc_runner_channel", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


poc = _load_poc_module()


def _ascii_temp_dir() -> Path:
    base = tempfile.gettempdir()
    parent = Path(base) if (base.isascii() and not any(ch.isspace() for ch in base)) else Path("C:/tmp")
    parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="xytd_poc_ut_", dir=str(parent)))


class _WorkerThread:
    """在后台线程启动 run_worker 并等待通道就绪，便于离线单元测试。"""

    def __init__(self, endpoint: str, idle_timeout: float = 5.0, **kwargs) -> None:
        self.endpoint = endpoint
        self.idle_timeout = idle_timeout
        self.kwargs = kwargs
        self.ready = threading.Event()
        self.result: dict | None = None
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        try:
            self.result = poc.run_worker(
                self.endpoint,
                self.idle_timeout,
                on_ready=lambda _t, _a: self.ready.set(),
                **self.kwargs,
            )
        except BaseException as exc:  # pragma: no cover - 透传至主测试线程断言
            self.error = exc
            self.ready.set()

    def start(self) -> "_WorkerThread":
        self._thread.start()
        if not self.ready.wait(timeout=5.0):
            raise AssertionError("Worker 启动等待就绪超时。")
        if self.error is not None:
            raise self.error
        return self

    def join(self, timeout: float = 5.0) -> dict:
        self._thread.join(timeout=timeout)
        if self._thread.is_alive():
            raise AssertionError("Worker 线程未在预期时间内退出。")
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


class PocRunnerChannelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = _ascii_temp_dir()

    def tearDown(self) -> None:
        for child in self.temp_dir.iterdir():
            child.unlink(missing_ok=True)
        self.temp_dir.rmdir()

    def _endpoint(self, name: str = "worker.sock") -> str:
        return (self.temp_dir / name).as_posix()

    def test_worker_ping_roundtrip_stats_and_graceful_shutdown(self) -> None:
        endpoint = self._endpoint("ping.sock")
        worker = _WorkerThread(endpoint, idle_timeout=5.0).start()

        probe = poc.run_probe(endpoint, count=6, shutdown=True)
        summary = worker.join(timeout=5.0)

        self.assertEqual(probe["mode"], "probe")
        self.assertEqual(probe["latency"]["count"], 6)
        self.assertGreaterEqual(probe["latency"]["p50_ms"], 0.0)
        self.assertGreaterEqual(probe["latency"]["p95_ms"], probe["latency"]["p50_ms"])
        self.assertGreaterEqual(probe["latency"]["max_ms"], probe["latency"]["p95_ms"])
        self.assertTrue(probe["whoami"]["ok"])
        self.assertEqual(probe["whoami"]["cmd"], "whoami")
        self.assertTrue(probe["shutdown_sent"])
        self.assertTrue(probe["shutdown_reply"]["closing"])

        self.assertTrue(summary["shutdown_requested"])
        self.assertFalse(summary["idle_exited"])
        # 1 whoami + 6 ping + 1 shutdown = 8
        self.assertEqual(summary["handled_requests"], 8)
        self.assertEqual(summary["invalid_requests"], 0)
        self.assertTrue(summary["socket_cleaned"])
        self.assertFalse(Path(endpoint).exists())

    def test_worker_idle_timeout_exits_and_cleans_endpoint_file(self) -> None:
        endpoint = self._endpoint("idle.sock")
        worker = _WorkerThread(endpoint, idle_timeout=0.3).start()
        self.assertTrue(Path(endpoint).exists())

        summary = worker.join(timeout=3.0)

        self.assertTrue(summary["idle_exited"])
        self.assertFalse(summary["shutdown_requested"])
        self.assertEqual(summary["handled_requests"], 0)
        self.assertGreaterEqual(summary["elapsed_s"], 0.25)
        self.assertLess(summary["elapsed_s"], 2.5)
        self.assertTrue(summary["socket_cleaned"])
        self.assertFalse(Path(endpoint).exists())

    def test_invalid_commands_and_abrupt_disconnect_do_not_crash_worker(self) -> None:
        endpoint = self._endpoint("resilience.sock")
        worker = _WorkerThread(endpoint, idle_timeout=5.0).start()

        # 1. 连接后立即异常断开（无数据）
        conn_drop = poc.connect_channel(endpoint)
        conn_drop.close()

        # 2. 发送半包无换行后断开
        conn_partial = poc.connect_channel(endpoint)
        conn_partial.send_bytes(b'{"cmd": "ping"')
        conn_partial.close()

        # 3. 同一连接内发送畸形 JSON、非 dict、未知命令，再接正常 ping
        conn_bad = poc.connect_channel(endpoint)
        try:
            conn_bad.send_bytes(b"{not-json}\n")
            resp1 = json.loads(conn_bad.recv_line(2.0).decode("utf-8"))
            self.assertFalse(resp1["ok"])

            conn_bad.send_bytes(b"[1,2,3]\n")
            resp2 = json.loads(conn_bad.recv_line(2.0).decode("utf-8"))
            self.assertFalse(resp2["ok"])

            conn_bad.send_bytes(b'{"cmd":"delete_layer"}\n')
            resp3 = json.loads(conn_bad.recv_line(2.0).decode("utf-8"))
            self.assertFalse(resp3["ok"])
            self.assertIn("不支持", resp3["error"])

            conn_bad.send_bytes(b'{"cmd":"ping","seq":99}\n')
            resp4 = json.loads(conn_bad.recv_line(2.0).decode("utf-8"))
            self.assertTrue(resp4["ok"])
            self.assertTrue(resp4["pong"])
            self.assertEqual(resp4["seq"], 99)
        finally:
            conn_bad.close()

        # 4. 超长单行被拒绝但不打崩 worker
        conn_big = poc.connect_channel(endpoint)
        try:
            conn_big.send_bytes(b"a" * (poc.MAX_LINE_BYTES + 128) + b"\n")
            raw = conn_big.recv_line(2.0)
            if raw is not None:
                resp_big = json.loads(raw.decode("utf-8"))
                self.assertFalse(resp_big["ok"])
        except OSError:
            pass
        finally:
            conn_big.close()

        # 5. 最终仍可正常 probe 并优雅 shutdown
        probe = poc.run_probe(endpoint, count=2, shutdown=True)
        summary = worker.join(timeout=5.0)
        self.assertEqual(probe["latency"]["count"], 2)
        self.assertGreaterEqual(summary["invalid_requests"], 4)
        self.assertEqual(summary["handled_requests"], 5)  # 1 ping + 1 whoami + 2 ping + 1 shutdown
        self.assertTrue(summary["socket_cleaned"])

    def test_validate_endpoint_rejects_non_ascii_spaces_and_commas(self) -> None:
        for bad in ("", "C:/tmp/has space.sock", "C:/tmp/a,b.sock", "C:/tmp/中文.sock", "\\\\.\\pipe\\"):
            with self.subTest(endpoint=bad):
                with self.assertRaises(ValueError):
                    poc.validate_endpoint(bad)

        norm, marker = poc.validate_endpoint(self._endpoint("ok.sock"))
        self.assertTrue(norm.endswith("ok.sock"))
        self.assertIsNotNone(marker)

        pipe_norm, pipe_marker = poc.validate_endpoint("\\\\.\\pipe\\xytd_poc_valid")
        self.assertEqual(pipe_norm, "\\\\.\\pipe\\xytd_poc_valid")
        self.assertIsNone(pipe_marker)

    def test_duplicate_active_endpoint_is_rejected(self) -> None:
        endpoint = self._endpoint("dup.sock")
        worker = _WorkerThread(endpoint, idle_timeout=5.0).start()
        try:
            with self.assertRaises(RuntimeError):
                poc.run_worker(endpoint, idle_timeout=0.5)
        finally:
            poc.run_probe(endpoint, count=1, shutdown=True)
            worker.join(timeout=5.0)

    def test_genesis_echo_readonly_probe_and_clean_closedown(self) -> None:
        endpoint = self._endpoint("genesis_echo.sock")
        fake_in = io.BytesIO(b"0\nmm\n")
        fake_out = io.BytesIO()
        echo = poc.GenesisEchoChannel(reader=fake_in, writer=fake_out)

        worker = _WorkerThread(endpoint, idle_timeout=5.0, genesis_echo=True, echo_channel=echo).start()
        probe = poc.run_probe(endpoint, count=1, shutdown=True)
        summary = worker.join(timeout=5.0)

        sent_lines = fake_out.getvalue().decode("ascii").splitlines()
        self.assertEqual(sent_lines, ["@%#%@COM get_units", "@%#%@CLOSEDOWN "])
        self.assertTrue(summary["genesis_echo"])
        self.assertTrue(summary["genesis_probe"]["ok"])
        self.assertEqual(summary["genesis_probe"]["answer"], "mm")
        self.assertTrue(summary["clean_closedown"])
        self.assertEqual(probe["whoami"]["genesis_probe"]["answer"], "mm")

    def test_genesis_echo_handles_broken_pipe_without_crash(self) -> None:
        class _BrokenWriter:
            def write(self, _data: bytes) -> int:
                raise BrokenPipeError("pipe closed")

            def flush(self) -> None:
                pass

        echo = poc.GenesisEchoChannel(reader=io.BytesIO(b""), writer=_BrokenWriter())
        probe = echo.probe_readonly()
        self.assertFalse(probe["ok"])
        self.assertFalse(echo.closedown())

    def test_evaluate_probe_verdict_all_scenarios(self) -> None:
        # 1. 编辑器被阻塞 -> 否决常驻通道
        blocked = poc.evaluate_probe_verdict(ui_responsive=False, clean_closedown=True, p50_ms=0.4)
        self.assertEqual(blocked["decision"], "reject_resident_channel")
        self.assertFalse(blocked["allow_short_lived_reuse"])
        self.assertIn("否决", blocked["summary"])

        # 2. 编辑器不阻塞但未干净关闭 -> 阻断
        unclean = poc.evaluate_probe_verdict(ui_responsive=True, clean_closedown=False, p50_ms=0.4)
        self.assertEqual(unclean["decision"], "blocked_unclean_closedown")
        self.assertFalse(unclean["allow_short_lived_reuse"])
        self.assertIn("CLOSEDOWN", unclean["summary"])

        # 3. 编辑器不阻塞且干净关闭 -> 允许规划只读/定位类短时复用
        approved = poc.evaluate_probe_verdict(ui_responsive=True, clean_closedown=True, p50_ms=0.62)
        self.assertEqual(approved["decision"], "approve_readonly_reuse_poc")
        self.assertTrue(approved["allow_short_lived_reuse"])
        self.assertIn("只读", approved["summary"])
        self.assertIn("短命 Runner", approved["summary"])

        # 4. 非法参数校验
        with self.assertRaises(ValueError):
            poc.evaluate_probe_verdict(True, True, -0.1)
        with self.assertRaises(ValueError):
            poc.evaluate_probe_verdict(True, True, float("nan"))
        with self.assertRaises(TypeError):
            poc.evaluate_probe_verdict("yes", True, 1.0)  # type: ignore[arg-type]

    def test_cli_self_test_runs_end_to_end(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(_SCRIPT_PATH), "--mode", "self-test", "--count", "3", "--idle-timeout", "0.3"],
            capture_output=True, text=True, encoding="utf-8", timeout=15.0,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["mode"], "self-test")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["probe"]["count"], 3)
        self.assertTrue(payload["worker"]["idle_exited"])
        self.assertTrue(payload["endpoint_cleaned"])


if __name__ == "__main__":
    unittest.main()
