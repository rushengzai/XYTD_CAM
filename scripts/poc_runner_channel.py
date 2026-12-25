"""Phase 3 Win10 短时复用通道 PoC 验证工具（仅 Python 3.12 标准库，零第三方依赖）。

验证短时驻留 Worker（默认空闲 15s 自动退出）在 Genesis script_run 中挂起等待期间，
Genesis 编辑器是否可正常缩放/框选/编辑，以及退出时 CLOSEDOWN 是否干净释放不僵死。
传输优先 socket.AF_UNIX；Windows Python 3.12 未暴露 AF_UNIX 时自动走 _winapi
Overlapped Windows Named Pipe（PIPE_REJECT_REMOTE_CLIENTS + FILE_FLAG_FIRST_PIPE_INSTANCE）。

Phase 3 实机决策判据：
  1) 15s 挂起期间若 Genesis 编辑器被阻塞无法缩放/框选/编辑 -> 否决常驻通道，坚持短命 Runner 架构。
  2) 15s 挂起期间编辑器未阻塞但 CLOSEDOWN 未干净释放 -> 阻断复用通道。
  3) 15s 挂起期间编辑器完全不阻塞且 CLOSEDOWN 干净释放 -> 仅规划只读/定位类短时复用 Worker 通道（写操作默认仍走短命 Runner）。
"""

from __future__ import annotations

import argparse, hashlib, json, math, os, select, socket, subprocess, sys, tempfile, time
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, Callable, Optional

if sys.platform == "win32":
    import _winapi

MAX_LINE_BYTES, PIPE_PREFIX, PIPE_REJECT_REMOTE_CLIENTS = 65536, "\\\\.\\pipe\\", 0x00000008
DEFAULT_IDLE_TIMEOUT, DEFAULT_PROBE_COUNT, _AF_UNIX_MAX_BYTES = 15.0, 5, 104
VERDICT_GUIDELINES = (
    "1) 15s 挂起期间若 Genesis 编辑器被阻塞无法缩放/框选/编辑 -> 否决常驻通道，坚持短命 Runner 架构；",
    "2) 15s 挂起期间编辑器不阻塞但 CLOSEDOWN 未干净释放 -> 阻断上线，修复前不引入复用通道；",
    "3) 15s 挂起期间编辑器完全不阻塞且 CLOSEDOWN 干净释放 -> 仅规划只读/定位类短时复用 Worker 通道（写操作默认仍走短命 Runner）。",
)


def validate_endpoint(endpoint: str) -> tuple[str, Optional[Path]]:
    """校验端点仅含 ASCII、无空白与逗号；返回 (规范化端点, 套接字/元数据文件路径或 None)。"""
    if not isinstance(endpoint, str) or not endpoint or not endpoint.isascii() or "," in endpoint or any(ch.isspace() for ch in endpoint):
        raise ValueError(f"endpoint 必须为非空 ASCII 字符串且不含空白或逗号：{endpoint}")
    if endpoint.lower().startswith(PIPE_PREFIX):
        name = endpoint[len(PIPE_PREFIX):]
        if not name or "\\" in name or "/" in name or len(name) > 200:
            raise ValueError(f"非法 Named Pipe 名称：{endpoint}")
        return endpoint, None
    resolved = Path(endpoint).resolve()
    posix = resolved.as_posix()
    if not posix.isascii() or "," in posix or any(ch.isspace() for ch in posix):
        raise ValueError(f"解析后的 endpoint 路径必须仅含 ASCII 且无空白或逗号：{posix}")
    if hasattr(socket, "AF_UNIX") and len(posix.encode("ascii")) > _AF_UNIX_MAX_BYTES:
        raise ValueError(f"AF_UNIX 路径长度超过 {_AF_UNIX_MAX_BYTES} 字节：{posix}")
    return posix, resolved


def resolve_transport(endpoint: str) -> tuple[str, str, Optional[Path]]:
    norm, marker = validate_endpoint(endpoint)
    if norm.lower().startswith(PIPE_PREFIX):
        if sys.platform != "win32": raise RuntimeError("Windows Named Pipe 仅支持 Windows 平台。")
        return "named_pipe", norm, None
    if hasattr(socket, "AF_UNIX"): return "af_unix", norm, marker
    if sys.platform == "win32":
        return "named_pipe", f"{PIPE_PREFIX}xytd_poc_{hashlib.sha256(norm.lower().encode('ascii')).hexdigest()[:16]}", marker
    raise RuntimeError("当前平台既不支持 socket.AF_UNIX 也不支持 Windows Named Pipe。")


def _encode_message(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _parse_message(raw_line: bytes) -> dict:
    if len(raw_line) > MAX_LINE_BYTES: raise ValueError(f"单行请求超过 {MAX_LINE_BYTES} 字节上限。")
    try: obj = json.loads(raw_line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc: raise ValueError(f"非法 JSON 请求：{exc}") from exc
    if not isinstance(obj, dict): raise ValueError("请求必须为 JSON 对象。")
    return obj


def summarize_latencies(latencies_ms: list[float]) -> dict:
    if not latencies_ms:
        return {"count": 0, "min_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0, "mean_ms": 0.0}
    ordered = sorted(latencies_ms)
    def pct(ratio: float) -> float:
        pos = (len(ordered) - 1) * ratio
        lo, hi = math.floor(pos), math.ceil(pos)
        return ordered[lo] if lo == hi else ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)
    return {
        "count": len(ordered), "min_ms": round(ordered[0], 3), "p50_ms": round(pct(0.50), 3),
        "p95_ms": round(pct(0.95), 3), "max_ms": round(ordered[-1], 3),
        "mean_ms": round(sum(ordered) / len(ordered), 3),
    }


def evaluate_probe_verdict(ui_responsive: bool, clean_closedown: bool, p50_ms: float) -> dict:
    """根据实机观察结果输出 Phase 3 通道架构决策结论。"""
    if not isinstance(ui_responsive, bool) or not isinstance(clean_closedown, bool):
        raise TypeError("ui_responsive 与 clean_closedown 必须为布尔值。")
    if not isinstance(p50_ms, (int, float)) or isinstance(p50_ms, bool) or math.isnan(p50_ms) or p50_ms < 0:
        raise ValueError("p50_ms 必须为非负有限数值。")
    p50 = round(float(p50_ms), 3)
    if not ui_responsive:
        return {"decision": "reject_resident_channel", "allow_short_lived_reuse": False, "p50_ms": p50,
                "summary": "否决常驻通道：挂起期间 Genesis 编辑器被阻塞，坚持短命 Runner 架构。"}
    if not clean_closedown:
        return {"decision": "blocked_unclean_closedown", "allow_short_lived_reuse": False, "p50_ms": p50,
                "summary": "阻断复用通道：编辑器虽未阻塞，但 CLOSEDOWN 未干净释放，存在僵死或句柄泄漏风险。"}
    note = "延迟达标" if p50 <= 5.0 else "延迟偏高，需评估收益"
    return {"decision": "approve_readonly_reuse_poc", "allow_short_lived_reuse": True, "p50_ms": p50,
            "summary": f"允许规划只读/定位类短时复用 Worker 通道（P50={p50:.3f}ms，{note}）；写操作默认仍走短命 Runner。"}


class GenesisEchoChannel:
    """仅执行 Genesis @%#%@ 只读探测（COM get_units）与干净 CLOSEDOWN，绝不写工单或修改安装目录。"""

    def __init__(self, reader: Optional[BinaryIO] = None, writer: Optional[BinaryIO] = None) -> None:
        self._reader = reader if reader is not None else getattr(sys.stdin, "buffer", None)
        self._writer = writer if writer is not None else getattr(sys.stdout, "buffer", None)
        self._closed = False

    def _send(self, line: str) -> None:
        if self._writer is None: raise OSError("未检测到 Genesis 通信写管道。")
        data = (line + "\n").encode("ascii")
        if self._writer.write(data) != len(data): raise OSError("Genesis 管道未写入完整行。")
        self._writer.flush()

    def _recv(self) -> str:
        if self._reader is None: raise EOFError("未检测到 Genesis 通信读管道。")
        raw = self._reader.readline()
        if not raw.endswith(b"\n"): raise EOFError("Genesis 通信中断，未收到完整回复。")
        return raw.rstrip(b"\r\n").decode("utf-8", errors="replace")

    def probe_readonly(self) -> dict:
        try:
            self._send("@%#%@COM get_units")
            status, answer = self._recv(), self._recv()
            return {"ok": status == "0", "command": "get_units", "status": status, "answer": answer}
        except (OSError, EOFError, ValueError) as exc:
            return {"ok": False, "command": "get_units", "error": str(exc)}

    def closedown(self) -> bool:
        if self._closed: return True
        self._closed = True
        try: self._send("@%#%@CLOSEDOWN "); return True
        except (OSError, ValueError): return False


class _LineConn:
    """统一封装 AF_UNIX 套接字或 Windows Named Pipe 句柄的行协议收发。"""

    def __init__(self, *, sock: Optional[socket.socket] = None, pipe_handle: Optional[int] = None) -> None:
        self._sock, self._handle, self._buf = sock, pipe_handle, bytearray()

    def close(self) -> None:
        if self._sock is not None:
            with suppress(OSError): self._sock.close()
            self._sock = None
        if self._handle is not None:
            with suppress(OSError): _winapi.CloseHandle(self._handle)
            self._handle = None

    @staticmethod
    def _wait_ov(ov: object, err: int, timeout_s: float) -> None:
        if err == _winapi.ERROR_IO_PENDING and _winapi.WaitForSingleObject(ov.event, max(0, int(timeout_s * 1000))) == _winapi.WAIT_TIMEOUT:
            ov.cancel()
            with suppress(OSError): ov.GetOverlappedResult(True)
            raise TimeoutError("管道 I/O 超时。")
        ov.GetOverlappedResult(True)

    def _read_chunk(self, timeout_s: float) -> Optional[bytes]:
        if self._sock is not None:
            self._sock.settimeout(timeout_s)
            try: return self._sock.recv(4096)
            except socket.timeout as exc: raise TimeoutError("等待请求超时。") from exc
            except OSError: return None
        if self._handle is None: return None
        try:
            ov, err = _winapi.ReadFile(self._handle, 4096, overlapped=True)
            self._wait_ov(ov, err, timeout_s)
            return bytes(ov.getbuffer())
        except OSError as exc:
            if exc.winerror in (_winapi.ERROR_BROKEN_PIPE, _winapi.ERROR_NO_DATA, 233): return None
            raise

    def recv_line(self, timeout_s: float) -> Optional[bytes]:
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            idx = self._buf.find(b"\n")
            if idx != -1:
                line = bytes(self._buf[:idx]).rstrip(b"\r")
                del self._buf[:idx + 1]
                return line
            if len(self._buf) > MAX_LINE_BYTES:
                self._buf.clear()
                raise ValueError(f"单行请求超过 {MAX_LINE_BYTES} 字节上限。")
            remaining = deadline - time.monotonic()
            if remaining <= 0: raise TimeoutError("等待请求超时。")
            chunk = self._read_chunk(remaining)
            if not chunk: return None
            self._buf.extend(chunk)

    def send_bytes(self, data: bytes, timeout_s: float = 5.0) -> None:
        if self._sock is not None:
            self._sock.settimeout(timeout_s); self._sock.sendall(data); return
        if self._handle is None: raise BrokenPipeError("通道已关闭。")
        view = memoryview(data)
        while view:
            ov, err = _winapi.WriteFile(self._handle, bytes(view), overlapped=True)
            self._wait_ov(ov, err, timeout_s)
            written, _ = ov.GetOverlappedResult(False)
            view = view[written or len(view):]


def connect_channel(endpoint: str, timeout_s: float = 5.0) -> _LineConn:
    """按端点自动选择 AF_UNIX 或 Windows Named Pipe 建立客户端连接。"""
    transport, address, _ = resolve_transport(endpoint)
    deadline = time.monotonic() + max(0.05, timeout_s)
    while True:
        remaining = deadline - time.monotonic()
        try:
            if transport == "af_unix":
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(max(0.05, remaining))
                try: sock.connect(address); return _LineConn(sock=sock)
                except OSError: sock.close(); raise
            return _LineConn(pipe_handle=_winapi.CreateFile(
                address, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0,
                _winapi.NULL, _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED, _winapi.NULL,
            ))
        except OSError as exc:
            if remaining <= 0: raise
            if transport == "named_pipe" and getattr(exc, "winerror", None) == _winapi.ERROR_PIPE_BUSY:
                with suppress(OSError): _winapi.WaitNamedPipe(address, max(10, min(200, int(remaining * 1000))))
            else:
                time.sleep(0.02)


class _ChannelServer:
    """统一封装 AF_UNIX / Windows Named Pipe 服务端监听与退出清理。"""

    def __init__(self, endpoint: str) -> None:
        self.transport, self.address, self.marker_file = resolve_transport(endpoint)
        self._sock, self._listen_handle = None, None
        if self.marker_file is not None: self.marker_file.parent.mkdir(parents=True, exist_ok=True)
        if self.transport == "af_unix":
            assert self.marker_file is not None
            if self.marker_file.exists():
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try: probe.settimeout(0.2); probe.connect(self.address)
                except OSError: self.marker_file.unlink(missing_ok=True)
                else: raise RuntimeError(f"端点已被活跃 Worker 占用：{self.address}")
                finally: probe.close()
            self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._sock.bind(self.address); self._sock.listen(8)
        else:
            try: self._listen_handle = self._create_pipe(first=True)
            except OSError as exc: raise RuntimeError(f"无法创建独占 Named Pipe：{self.address} ({exc})") from exc
            if self.marker_file is not None:
                self.marker_file.write_text(json.dumps({"transport": "named_pipe", "pipe": self.address, "pid": os.getpid()}), encoding="utf-8")

    def _create_pipe(self, first: bool) -> int:
        mode = _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED | (_winapi.FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
        return _winapi.CreateNamedPipe(
            self.address, mode, _winapi.PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
            _winapi.PIPE_UNLIMITED_INSTANCES, MAX_LINE_BYTES, MAX_LINE_BYTES, 0, _winapi.NULL,
        )

    def accept(self, timeout_s: float) -> Optional[_LineConn]:
        if timeout_s <= 0: return None
        if self.transport == "af_unix":
            assert self._sock is not None
            ready, _, _ = select.select([self._sock], [], [], timeout_s)
            return _LineConn(sock=self._sock.accept()[0]) if ready else None
        assert self._listen_handle is not None
        handle = self._listen_handle
        try: ov = _winapi.ConnectNamedPipe(handle, overlapped=True)
        except OSError as exc:
            if exc.winerror != _winapi.ERROR_PIPE_CONNECTED: raise
            ov = None
        if ov is not None:
            if _winapi.WaitForSingleObject(ov.event, max(1, int(timeout_s * 1000))) == _winapi.WAIT_TIMEOUT:
                ov.cancel()
                with suppress(OSError): ov.GetOverlappedResult(True)
                return None
            ov.GetOverlappedResult(True)
        self._listen_handle = self._create_pipe(first=False)
        return _LineConn(pipe_handle=handle)

    def close(self) -> bool:
        if self._sock is not None:
            with suppress(OSError): self._sock.close()
            self._sock = None
        if self._listen_handle is not None:
            with suppress(OSError): _winapi.CloseHandle(self._listen_handle)
            self._listen_handle = None
        if self.marker_file is not None:
            with suppress(OSError): self.marker_file.unlink(missing_ok=True)
            return not self.marker_file.exists()
        return True


def _dispatch_request(
    req: dict, endpoint: str, transport: str, idle_timeout: float,
    genesis_echo: bool, genesis_probe: Optional[dict],
) -> tuple[dict, bool, bool]:
    cmd = req.get("cmd")
    if cmd == "ping":
        return ({"ok": True, "cmd": "ping", "pong": True, "seq": req.get("seq"),
                 "pid": os.getpid(), "ts": round(time.time(), 6), "transport": transport}, True, False)
    if cmd == "whoami":
        return ({"ok": True, "cmd": "whoami", "pid": os.getpid(), "endpoint": endpoint,
                 "transport": transport, "idle_timeout": idle_timeout, "genesis_echo": genesis_echo,
                 "genesis_probe": genesis_probe, "job": os.environ.get("JOB", ""), "step": os.environ.get("STEP", "")}, True, False)
    if cmd == "shutdown":
        return ({"ok": True, "cmd": "shutdown", "closing": True, "pid": os.getpid()}, True, True)
    return ({"ok": False, "error": f"不支持的只读测试命令：{cmd!r}"}, False, False)


def run_worker(
    endpoint: str, idle_timeout: float = DEFAULT_IDLE_TIMEOUT, *,
    genesis_echo: bool = False, echo_channel: Optional[GenesisEchoChannel] = None,
    on_ready: Optional[Callable[[str, str], None]] = None,
) -> dict:
    """启动短时驻留 Worker，处理只读测试命令并在空闲超时或 shutdown 后干净退出。"""
    if idle_timeout <= 0:
        raise ValueError("idle_timeout 必须大于 0。")
    started = last_activity = time.monotonic()
    handled = invalid = 0
    idle_exited = shutdown_requested = False
    channel = (echo_channel if echo_channel is not None else GenesisEchoChannel()) if genesis_echo else None
    genesis_probe = channel.probe_readonly() if channel is not None else None
    clean_closedown: Optional[bool] = None
    server, socket_cleaned = _ChannelServer(endpoint), False
    try:
        if on_ready is not None: on_ready(server.transport, server.address)
        while not shutdown_requested:
            remaining = idle_timeout - (time.monotonic() - last_activity)
            if remaining <= 0: idle_exited = True; break
            conn = server.accept(min(remaining, 0.25))
            if conn is None: continue
            try:
                while not shutdown_requested:
                    rem = idle_timeout - (time.monotonic() - last_activity)
                    if rem <= 0: idle_exited = True; break
                    try: raw = conn.recv_line(rem)
                    except TimeoutError: idle_exited = (time.monotonic() - last_activity) >= idle_timeout; break
                    except ValueError as exc:
                        invalid += 1
                        with suppress(OSError, TimeoutError): conn.send_bytes(_encode_message({"ok": False, "error": str(exc)}))
                        break
                    if raw is None: break
                    last_activity = time.monotonic()
                    try:
                        req = _parse_message(raw)
                        resp, valid, is_shutdown = _dispatch_request(req, endpoint, server.transport, idle_timeout, genesis_echo, genesis_probe)
                        handled, invalid = handled + int(valid), invalid + int(not valid)
                        shutdown_requested = shutdown_requested or is_shutdown
                    except ValueError as exc:
                        invalid += 1
                        resp = {"ok": False, "error": str(exc)}
                    with suppress(OSError, TimeoutError): conn.send_bytes(_encode_message(resp))
            finally:
                conn.close()
    finally:
        socket_cleaned = server.close()
        if channel is not None: clean_closedown = channel.closedown()
    return {
        "mode": "worker", "endpoint": endpoint, "transport": server.transport, "address": server.address,
        "pid": os.getpid(), "idle_timeout": idle_timeout, "idle_exited": idle_exited,
        "shutdown_requested": shutdown_requested, "handled_requests": handled, "invalid_requests": invalid,
        "elapsed_s": round(time.monotonic() - started, 4), "socket_cleaned": socket_cleaned,
        "genesis_echo": genesis_echo, "genesis_probe": genesis_probe, "clean_closedown": clean_closedown,
    }


def _roundtrip(conn: _LineConn, payload: dict, timeout_s: float = 5.0) -> dict:
    conn.send_bytes(_encode_message(payload), timeout_s=timeout_s)
    raw = conn.recv_line(timeout_s=timeout_s)
    if raw is None:
        raise EOFError("Worker 连接已关闭，未收到响应。")
    return _parse_message(raw)


def run_probe(endpoint: str, count: int = DEFAULT_PROBE_COUNT, *, shutdown: bool = False, connect_timeout: float = 5.0) -> dict:
    """连接 Worker，连续执行 count 次 ping 测量热往返延迟，可选发送 shutdown。"""
    if count <= 0:
        raise ValueError("count 必须为正整数。")
    conn, latencies_ms, shutdown_resp = connect_channel(endpoint, timeout_s=connect_timeout), [], None
    try:
        whoami_resp = _roundtrip(conn, {"cmd": "whoami"})
        for seq in range(1, count + 1):
            t0 = time.perf_counter()
            reply = _roundtrip(conn, {"cmd": "ping", "seq": seq})
            if not reply.get("ok") or not reply.get("pong"):
                raise RuntimeError(f"第 {seq} 次 ping 失败：{reply}")
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        if shutdown:
            shutdown_resp = _roundtrip(conn, {"cmd": "shutdown"})
    finally:
        conn.close()
    return {
        "mode": "probe", "endpoint": endpoint, "whoami": whoami_resp,
        "latency": summarize_latencies(latencies_ms), "latencies_ms": [round(v, 3) for v in latencies_ms],
        "shutdown_sent": shutdown, "shutdown_reply": shutdown_resp, "decision_guidelines": list(VERDICT_GUIDELINES),
    }


def run_self_test(count: int = DEFAULT_PROBE_COUNT, idle_timeout: float = 0.5) -> dict:
    """本机离线自测：拉起临时 worker、测热 ping 延迟、验证短空闲自动退出与端点清理。"""
    base = tempfile.gettempdir()
    parent = Path(base) if (base.isascii() and not any(c.isspace() for c in base)) else Path("C:/tmp")
    parent.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="xytd_poc_", dir=str(parent)))
    endpoint, script_path = (temp_dir / "worker.sock").as_posix(), Path(__file__).resolve()
    cmd = [sys.executable, "-X", "utf8", str(script_path), "--mode", "worker",
           "--endpoint", endpoint, "--idle-timeout", str(idle_timeout)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        probe_result = run_probe(endpoint, count=count, shutdown=False, connect_timeout=5.0)
        stdout, stderr = proc.communicate(timeout=max(5.0, idle_timeout + 4.0))
        if proc.returncode != 0:
            raise RuntimeError(f"临时 Worker 异常退出（code={proc.returncode}）：{stderr.strip()}")
        worker_result = json.loads(stdout.strip())
        endpoint_cleaned = not Path(endpoint).exists()
        if not worker_result.get("idle_exited") or not endpoint_cleaned:
            raise RuntimeError(f"空闲退出或清理校验失败：{worker_result}")
        return {
            "mode": "self-test", "ok": True, "transport": worker_result["transport"],
            "probe": probe_result["latency"], "worker": worker_result, "endpoint_cleaned": endpoint_cleaned,
            "decision_guidelines": list(VERDICT_GUIDELINES),
            "field_guide": {
                "step1_launch_worker": f"{sys.executable} {script_path.as_posix()} --mode worker --endpoint C:/tmp/xytd_poc_worker.sock --idle-timeout 15 --genesis-echo",
                "step2_probe_and_observe": f"{sys.executable} {script_path.as_posix()} --mode probe --endpoint C:/tmp/xytd_poc_worker.sock --count 5",
                "step3_verify_ui_and_closedown": "在 15s 挂起窗口内操作 Genesis 缩放/框选/编辑，等待空闲退出后核对 stderr 报告：idle_exited=true 且 clean_closedown=true、无僵死进程。",
            },
        }
    finally:
        if proc.poll() is None:
            proc.kill(); proc.wait(timeout=3.0)
        with suppress(OSError): Path(endpoint).unlink(missing_ok=True)
        with suppress(OSError): temp_dir.rmdir()


def _emit_report(result: dict, *, to_stderr: bool = False, report_file: Optional[str] = None) -> None:
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if report_file:
        path = Path(report_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    stream = sys.stderr if to_stderr else sys.stdout
    if hasattr(stream, "reconfigure"):
        with suppress(OSError, ValueError): stream.reconfigure(encoding="utf-8", errors="replace")
    stream.write(text + "\n")
    stream.flush()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="XYTD_CAM Phase 3 Win10 短时复用通道 PoC 验证工具（零第三方依赖）",
        epilog="Phase 3 实机决策判据：\n  " + "\n  ".join(VERDICT_GUIDELINES),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--mode", required=True, choices=("worker", "probe", "self-test"), help="运行模式")
    parser.add_argument("--endpoint", help="本地 IPC 端点路径（ASCII 无空格，或 \\\\.\\pipe\\<name>）")
    parser.add_argument("--idle-timeout", type=float, default=DEFAULT_IDLE_TIMEOUT, help="Worker 空闲超时秒数（默认 15）")
    parser.add_argument("--count", type=int, default=DEFAULT_PROBE_COUNT, help="probe/self-test 连续 ping 次数（默认 5）")
    parser.add_argument("--shutdown", action="store_true", help="probe 完成后发送 shutdown 立即停止 Worker")
    parser.add_argument("--genesis-echo", action="store_true", help="按 Genesis @%%#%%@ 协议执行只读探测与干净 CLOSEDOWN")
    parser.add_argument("--report-file", help="可选：将结构化 JSON 报告写入指定文件（ASCII 路径）")
    args = parser.parse_args(argv)
    if args.mode in ("worker", "probe") and not args.endpoint:
        parser.error(f"--mode {args.mode} 必须提供 --endpoint。")
    if args.mode == "worker":
        _emit_report(run_worker(args.endpoint, args.idle_timeout, genesis_echo=args.genesis_echo),
                     to_stderr=args.genesis_echo, report_file=args.report_file)
    elif args.mode == "probe":
        _emit_report(run_probe(args.endpoint, count=args.count, shutdown=args.shutdown), report_file=args.report_file)
    else:
        idle = 0.5 if args.idle_timeout == DEFAULT_IDLE_TIMEOUT else args.idle_timeout
        _emit_report(run_self_test(count=args.count, idle_timeout=idle), report_file=args.report_file)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
