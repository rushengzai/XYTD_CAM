"""Genesis 通信管道、套接字与文本判码。"""

from __future__ import annotations

import codecs
import locale
import logging
import os
import re
import socket
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from typing import BinaryIO, Dict, Iterable, List, Protocol, Union

ENCODING = getattr(locale, "getencoding", lambda: locale.getpreferredencoding(False))() or "mbcs"


def _info_encoding(chunks: Iterable[bytes], native: str, *, pipe_features: bool = False) -> str:
    """E105 管道的 FEATURES 采用本机代码页。其他来源及带 BOM 的文本优先 UTF-8。"""
    # 严格验证至末尾，不让增量 utf-8-sig 解码器吞掉截断的 BOM。
    decoder = codecs.getincrementaldecoder("utf-8")()
    local = None
    first = True
    try:
        for chunk in chunks:
            if first:
                first = False
                # CD BC 在 GBK 和 UTF-8 都能解码。不能用文字内容推断来源。
                if (pipe_features and re.fullmatch(rb"### Layer - \S+ features data ###\r?",
                                                   chunk.partition(b"\n")[0])
                        and codecs.lookup(native).name == "gbk"):
                    local = codecs.getincrementaldecoder(native)()
            decoder.decode(chunk)
            if local is not None:
                try:
                    local.decode(chunk)
                except UnicodeDecodeError:
                    local = None
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return native
    if local is not None:
        try:
            local.decode(b"", final=True)
        except UnicodeDecodeError:
            return "utf-8-sig"
        return native
    return "utf-8-sig"


def read_genesis_text(path: Path, native: str, *, pipe_features: bool = False) -> str:
    data = path.read_bytes()
    if data.isascii():
        return data.decode("ascii")
    return data.decode(_info_encoding((data,), native, pipe_features=pipe_features))


logger = logging.getLogger("xytd_cam.core.genesis_client")
Info = Dict[str, Union[str, List[str]]]
_NO_ACTIVE_EDITOR = "未检测到当前打开的编辑器窗口，请先在 Genesis 中打开工单的 Step（如 edit）后再运行。"


class GenesisTransport(Protocol):
    def send_line(self, line: str) -> None: ...
    def recv_line(self) -> str: ...
    def close(self) -> None: ...


def _read_line(stream: BinaryIO) -> str:
    line = stream.readline()
    if not line.endswith(b"\n"):
        raise EOFError("Genesis 通信中断，未收到完整回复。")
    return line.rstrip(b"\r\n").decode(ENCODING, errors="replace")


def _temp_path(filename: str) -> Path:
    from xytd_cam.core.gateway_client import configured_genesis_dir, DEFAULT_ROOT

    root = Path(os.environ.get("GENESIS_DIR") or configured_genesis_dir() or DEFAULT_ROOT)
    directory = root / "share" / "tmp"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / filename


def _read_genesis_text(path: Path, *, pipe_features: bool = False) -> str:
    return read_genesis_text(path, ENCODING, pipe_features=pipe_features)


def _windows_pipe(read: bool) -> BinaryIO:
    # PyInstaller --windowed 下 sys.stdin/stdout 可能为空，复制父进程传入的句柄。
    import _winapi
    import msvcrt

    handle = _winapi.GetStdHandle(
        _winapi.STD_INPUT_HANDLE if read else _winapi.STD_OUTPUT_HANDLE
    )
    if not handle:
        raise RuntimeError("未检测到 Genesis 通信管道，请从 Genesis 启动。")
    process = _winapi.GetCurrentProcess()
    copy = _winapi.DuplicateHandle(process, handle, process, 0, False,
                                   _winapi.DUPLICATE_SAME_ACCESS)
    try:
        fd = msvcrt.open_osfhandle(copy, os.O_BINARY | (os.O_RDONLY if read else os.O_WRONLY))
    except OSError:
        _winapi.CloseHandle(copy)
        raise
    # 自管写管道不保留缓冲，避免发送失败后 close() 再次提交同一条命令。
    return os.fdopen(fd, "rb" if read else "wb", buffering=-1 if read else 0)


class PipeTransport:
    def __init__(self) -> None:
        self._owned = ExitStack()
        self._reader = getattr(sys.stdin, "buffer", None)
        self._writer = getattr(sys.stdout, "buffer", None)

    def send_line(self, line: str) -> None:
        if self._writer is None:
            self._writer = self._owned.enter_context(_windows_pipe(False))
        data = (line + "\n").encode(ENCODING)
        if self._writer.write(data) != len(data):
            raise OSError("Genesis 管道未写入完整命令。")
        self._writer.flush()

    def recv_line(self) -> str:
        if self._reader is None:
            self._reader = self._owned.enter_context(_windows_pipe(True))
        return _read_line(self._reader)

    def close(self) -> None:
        self._owned.close()


class SocketTransport:
    def __init__(self, host: str = "localhost", port: int = 56753) -> None:
        self._socket = socket.create_connection((host, port))
        self._reader = self._socket.makefile("rb")
        try:
            self.send_line("@%#%@GETENVIRONMENT ")
            while (line := self.recv_line()) != "END":
                key, sep, value = line.partition("=")
                if sep and key:
                    os.environ[key] = value
            for key in ("LC_MESSAGES", "LC__FASTMSG"):
                os.environ.pop(key, None)
        except Exception:
            self._reader.close()
            self._socket.close()
            raise

    def send_line(self, line: str) -> None:
        self._socket.sendall((line + "\n").encode(ENCODING))

    def recv_line(self) -> str:
        return _read_line(self._reader)

    def close(self, *, notify: bool = True) -> None:
        if not self._reader.closed:
            try:
                if notify:
                    self.send_line("@%#%@CLOSEDOWN ")
            finally:
                self._reader.close()
                self._socket.close()


class GenesisCommunicationError(RuntimeError):
    """Genesis 管道未能完成一次命令通信。"""


class _CommandTiming:
    """一次服务调用的收发统计。仅保存命令名和计数，不保存参数、路径或回复。"""

    def __init__(self):
        self.stage = "main"
        self.commands = {}
        self.stages = {}
        self.requests = self.sends = self.errors = self.elapsed = 0
        self.valid = True

    def start(self):
        try:
            return time.perf_counter_ns()
        except Exception:
            self.valid = False

    def finish(self, start, command, payload, reply_lines, failed):
        # 诊断失败时丢弃整份统计，不能覆盖原始通信异常或改变命令结果。
        if self.valid:
            try:
                self.record(command, payload, reply_lines, time.perf_counter_ns() - start, failed)
            except Exception:
                self.valid = False

    def record(self, command, payload, reply_lines, elapsed, failed):
        if command == "info":
            field = re.search(r"(?:^|\s)-d ([A-Z_]+)\b", payload)
            if field:
                command += "." + field[1]
        if reply_lines:
            self.requests += 1
        else:
            self.sends += 1
        self.errors += int(failed)
        self.elapsed += elapsed
        self.stages[self.stage] = self.stages.get(self.stage, 0) + elapsed
        count, total, peak = self.commands.get(command, (0, 0, 0))
        self.commands[command] = count + 1, total + elapsed, max(peak, elapsed)

    def report(self, label, wall):
        stages = " ".join(f"{key}={ns/1e6:.3f}" for key, ns in self.stages.items())
        by_cost = sorted(self.commands.items(), key=lambda pair: -pair[1][1])
        commands = " ".join(f"{key}={n}/{total/1e6:.3f}/{peak/1e6:.3f}"
                            for key, (n, total, peak) in by_cost)
        logger.info("%s wall_ms=%.3f io_ms=%.3f requests=%d one_way=%d errors=%d "
                    "stage_io_ms=[%s] commands(count/total_ms/max_ms)=[%s]",
                    label, wall/1e6, self.elapsed/1e6, self.requests, self.sends, self.errors, stages, commands)
