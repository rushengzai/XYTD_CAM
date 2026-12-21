"""Genesis e105 逐行协议及 INFO 文件读取。"""

from __future__ import annotations

from functools import lru_cache
import locale
import logging
import os
import re
import shlex
import socket
import sys
import time
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from pathlib import Path
from typing import BinaryIO, Callable, Dict, Iterable, Iterator, List, Optional, Protocol, Sequence, Tuple, Union

from xytd_cam.core.gateway_client import DEFAULT_ROOT, configured_genesis_dir
from xytd_cam.ui.contracts import LayerMeta

logger = logging.getLogger(__name__)
ENCODING = getattr(locale, "getencoding", lambda: locale.getpreferredencoding(False))() or "mbcs"
Info = Dict[str, Union[str, List[str]]]
_NO_ACTIVE_EDITOR = "未检测到当前打开的编辑器窗口，请先在 Genesis 中打开工单的 Step（如 edit）后再运行。"

_GENESIS_LOG_PREFIX_RE = re.compile(r"^(log-genflex[^.]+\.\d+)(?:\.\d{8}\.\d{4})?$")
_NON_INTERACTIVE_COMMANDS = frozenset({
    "display_get_conf", "info", "get_units", "units", "script_run", "open_entity",
    "set_group", "editor_page_close", "close_job", "get_select_count", "delete_unused_sym", "vof", "von",
})


def _default_genesis_log_dirs() -> Tuple[Path, ...]:
    env_dir = (os.environ.get("XYTD_GENESIS_LOG_DIR") or "").strip()
    if env_dir:
        return (Path(env_dir),)
    seen = set()
    dirs = []
    for candidate in ("C:/tmp", (os.environ.get("TMP") or "").strip(), (os.environ.get("TEMP") or "").strip()):
        if not candidate:
            continue
        key = os.path.normcase(os.path.normpath(candidate))
        if key in seen:
            continue
        seen.add(key)
        dirs.append(Path(candidate))
    return tuple(dirs)


def _genesis_log_prefix(name: str) -> Optional[str]:
    match = _GENESIS_LOG_PREFIX_RE.match(name)
    return match.group(1) if match else None


_LOG_CACHE = {}


def _log_signature(path):
    stat = os.stat(path)
    return stat.st_mtime_ns, stat.st_size


def _read_recent_genesis_log(log_dir: Path, max_age_sec: float = 86400.0) -> str:
    """发现最新活跃 Genesis 日志，取其同进程前缀至多 2 个文件截尾拼接。"""
    if log_dir is None:
        return ""
    entries = []
    try:
        key = os.path.normcase(os.path.abspath(str(log_dir))), max_age_sec
        stamp = log_dir.stat().st_mtime_ns
        cached = _LOG_CACHE.get(key)
        # 其他会话向已有文件追加时目录时间可能不变，定期重选最新进程。
        if cached and cached[0] == stamp and time.monotonic() < cached[3]:
            _, signatures, text, _ = cached
            try:
                if (time.time() - signatures[-1][1][0] / 1e9 <= max_age_sec
                        and all(_log_signature(path) == sig for path, sig in signatures)):
                    return text
            except OSError:
                pass
        with os.scandir(log_dir) as directory:
            for entry in directory:
                if not entry.name.startswith("log-genflex"):
                    continue
                try:
                    if entry.is_file():
                        stat = entry.stat()
                        entries.append((entry, stat.st_mtime, stat.st_size))
                except OSError:
                    continue
    except OSError:
        return ""
    if not entries:
        return ""
    latest = max(entries, key=lambda item: item[1])
    if time.time() - latest[1] > max_age_sec:
        return ""
    prefix = _genesis_log_prefix(latest[0].name)
    if prefix is None:
        return ""
    selected = sorted((item for item in entries if _genesis_log_prefix(item[0].name) == prefix),
                      key=lambda item: item[1])[-2:]
    # 最新文件为空时只缓存其签名，不回读上一段日志。
    if not latest[2]:
        selected = [latest]
    chunks: List[str] = []
    for path, _, size in selected:
        if not size:
            chunks.append("")
            continue
        try:
            with open(path.path, "rb") as handle:
                handle.seek(max(0, size - 262144))
                data = handle.read(262144)
        except OSError:
            continue
        try:
            chunks.append(data.decode("utf-8"))
        except UnicodeDecodeError:
            chunks.append(data.decode("latin1"))
    text = "".join(chunks)
    if len(chunks) == len(selected):
        signatures = [(entry.path, (entry.stat().st_mtime_ns, size)) for entry, _, size in selected]
        if len(_LOG_CACHE) >= 32:
            _LOG_CACHE.clear()
        _LOG_CACHE[key] = stamp, signatures, text, time.monotonic() + 1.0
    return text


def _parse_command_body(body: str) -> Optional[Tuple[str, int, Dict[str, str]]]:
    match = _GROUP.search(body)
    group_id = int(match.group(1)) if match else -1
    head = body[:match.start()] if match else body
    head = head.strip()
    if not head:
        return None
    name = _NAME.split(head, maxsplit=1)[0]
    if not name:
        return None
    params: Dict[str, str] = {}
    if name not in ("open_entity", "set_group", "close_job"):
        return name, group_id, params
    for part in head.split(",")[1:]:
        key, separator, value = part.partition("=")
        if separator:
            params[key.strip().lower()] = value.strip()
    return name, group_id, params


_GROUP = re.compile(r"\((-?\d+)\)\s*$")
_NAME = re.compile(r"[,\s]")
_COMMAND = re.compile(re.escape("***********COMMAND") + r"[^\n]*\n\s*([^\r\n]+)")
_WORD = re.compile(r"""'([^']*)'|"([^"]*)"|([^\s'"]+)""")


def _split_words(value: str) -> List[str]:
    if not any(c in value for c in "'\"\\"):
        return value.split()
    if "\\" in value:
        return shlex.split(value)
    words = []
    end = 0
    for match in _WORD.finditer(value):
        gap = value[end:match.start()]
        if (words and not gap) or gap.strip():
            return shlex.split(value)
        words.append(match[match.lastindex])
        end = match.end()
    return shlex.split(value) if value[end:].strip() else words


@lru_cache(maxsize=2)
def parse_active_step_from_log(text: str) -> Optional[Tuple[str, str]]:
    """从 Genesis 活跃日志重建最近未关闭的 (job, step)。"""
    open_groups: Dict[int, Tuple[str, str]] = {}
    pending_opened: Optional[Tuple[str, str]] = None
    last_active: Optional[Tuple[str, str]] = None

    for event in _COMMAND.finditer(text):
        if event.start() and text[event.start() - 1] not in "\r\n":
            continue
        parsed = _parse_command_body(event[1])
        if parsed is None:
            continue
        name, group_id, params = parsed

        if name == "open_entity":
            if params.get("type", "").lower() != "step":
                continue
            job = params.get("job", "")
            step_name = params.get("name", "")
            if not job or not step_name:
                continue
            pair = (job, step_name)
            # open_entity 行尾是发出命令的会话组，目标窗口组由后续命令确认。
            pending_opened = pair
            last_active = pair
        elif name == "set_group":
            try:
                group = int(params.get("group", ""))
            except ValueError:
                continue
            if group >= 0:
                if pending_opened is not None:
                    open_groups.pop(group, None)
                    open_groups[group] = pending_opened
                    last_active = pending_opened
                    pending_opened = None
                elif group in open_groups:
                    pair = open_groups.pop(group)
                    open_groups[group] = pair
                    last_active = pair
        elif name == "editor_page_close":
            if group_id >= 0:
                closed_pair = open_groups.pop(group_id, None)
                if pending_opened is None and closed_pair is not None and last_active == closed_pair:
                    if open_groups:
                        last_active = next(reversed(open_groups.values()))
                    else:
                        last_active = None
        elif name == "close_job":
            job = params.get("job", "")
            if job:
                target = job.lower()
                open_groups = {
                    group: pair for group, pair in open_groups.items() if pair[0].lower() != target
                }
                if pending_opened is not None and pending_opened[0].lower() == target:
                    pending_opened = None
                if last_active is not None and last_active[0].lower() == target:
                    last_active = next(reversed(open_groups.values())) if open_groups else None
        elif group_id >= 0 and name not in _NON_INTERACTIVE_COMMANDS:
            if pending_opened is not None:
                if group_id not in open_groups:
                    open_groups[group_id] = pending_opened
                    pending_opened = None
                elif open_groups[group_id] == pending_opened:
                    pending_opened = None
            if group_id in open_groups:
                pair = open_groups.pop(group_id)
                open_groups[group_id] = pair
                last_active = pair

    return last_active if last_active is not None else pending_opened


def parse_csh_info(text: str) -> Info:
    result: Info = {}
    for line in text.splitlines():
        match = re.fullmatch(r"\s*set\s+(\S+?)\s*=\s*(.*?)\s*", line)
        if not match:
            continue
        key, value = match.groups()
        if value.startswith("(") and value.endswith(")"):
            result[key] = _split_words(value[1:-1])
        elif len(value) >= 2 and value[0] in "'\"" and value[-1] == value[0]:
            result[key] = value[1:-1]
        else:
            result[key] = value
    return result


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
    root = Path(os.environ.get("GENESIS_DIR") or configured_genesis_dir() or DEFAULT_ROOT)
    directory = root / "share" / "tmp"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / filename


def _read_genesis_text(path: Path) -> str:
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode(ENCODING)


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


class GenesisClient:
    _timing: Optional[_CommandTiming] = None
    _command_scope_active = False
    _communication_error = ""
    _editor_restore_pending: Optional[bool] = None
    _restore_guard: Optional[Callable[[], None]] = None

    def __init__(self, transport: GenesisTransport | None = None, *,
                 host: str | None = None, port: int = 56753, allow_remote: bool = False,
                 log_dir: str | Path | None = None):
        if transport is not None:
            self._transport = transport
        elif host is not None or (allow_remote and sys.stdin and sys.stdin.isatty()):
            self._transport = SocketTransport(host or "localhost", port)
        else:
            self._transport = PipeTransport()
        if log_dir is not None:
            self._log_dirs = (Path(log_dir),)
        elif transport is not None:
            self._log_dirs = ()
        else:
            self._log_dirs = _default_genesis_log_dirs()
        self._log_dir = self._log_dirs[0] if self._log_dirs else None

    @property
    def communication_failed(self) -> bool:
        """一次收发不完整就不再复用该连接。普通 COM 非零状态仍允许收尾。"""
        return bool(self._communication_error)

    def close(self) -> None:
        try:
            if self.communication_failed and isinstance(self._transport, SocketTransport):
                self._transport.close(notify=False)
            else:
                self._transport.close()
        except (OSError, RuntimeError, ValueError):
            if not self.communication_failed:
                raise
            logger.warning("关闭已中断的 Genesis 连接失败", exc_info=True)

    @contextmanager
    def time_commands(self, label: str) -> Iterator[None]:
        """最外层记录一次汇总，嵌套段只标记耗时归属，不重复统计。"""
        if self._timing is not None:
            previous = self._timing.stage
            self._timing.stage = label
            try:
                yield
            finally:
                self._timing.stage = previous
            return
        if not logger.isEnabledFor(logging.INFO):
            yield
            return
        timing = self._timing = _CommandTiming()
        start = timing.start()
        try:
            yield
        finally:
            self._timing = None
            if timing.valid and timing.commands:
                # 诊断日志写入失败也不能改变已交付的结果，或覆盖原始通信异常。
                with suppress(Exception):
                    timing.report(label, time.perf_counter_ns() - start)

    def _send(self, kind: str, payload: str = "") -> None:
        payload = re.sub(r"[\r\n]+\s*", " ", payload)
        self._transport.send_line(f"@%#%@{kind} {payload}")

    def _exchange(self, kind: str, payload: str = "", *, command: str = "",
                  reply_lines: int = 0) -> Tuple[str, ...]:
        if self.communication_failed:
            raise GenesisCommunicationError(self._communication_error)
        replies = []
        timing = self._timing
        if timing is not None:
            start = timing.start()
        try:
            self._send(kind, payload)
            for _ in range(reply_lines):
                replies.append(self._transport.recv_line())
        except Exception as exc:
            status = f"（状态码 {replies[0]}）" if replies else ""
            message = f"Genesis 命令 {command or kind} 通信失败{status}：{exc}"
            if not isinstance(exc, UnicodeEncodeError):
                self._communication_error = message
            if timing is not None:
                timing.finish(start, command or kind, payload, reply_lines, True)
            logger.exception("%s 通信失败%s", f"{kind} {payload}" if command else kind, status)
            raise GenesisCommunicationError(message) from exc
        if timing is not None:
            timing.finish(start, command or kind, payload, reply_lines, bool(replies and replies[0] != "0"))
        return tuple(replies)

    def vof(self) -> None:
        if not self._command_scope_active:
            self._exchange("VOF")

    def von(self) -> None:
        if not self._command_scope_active:
            self._exchange("VON")

    @contextmanager
    def command_scope(self, notes: List[str]) -> Iterator[None]:
        """让非零状态交给 checked_com 处理，内层清理不得提前恢复 VON。"""
        if self._command_scope_active:
            yield
            return
        try:
            self.vof()
        except (OSError, RuntimeError) as exc:
            raise GenesisCommunicationError(f"Genesis 通信失败，无法开启 VOF：{exc}") from exc
        self._command_scope_active = True
        try:
            yield
        finally:
            self._command_scope_active = False
            if self.communication_failed:
                notes.append("Genesis 通信中断，未恢复 VON。")
            else:
                try:
                    self.von()
                except (OSError, RuntimeError) as exc:
                    notes.append(f"Genesis 通信失败，无法恢复 VON：{exc}")

    def su_on(self) -> None:
        self._exchange("SU_ON")

    def su_off(self) -> None:
        self._exchange("SU_OFF")

    def com(self, command: str, **params: object) -> Tuple[str, str]:
        return self._command("COM", command, **params)

    def aux(self, command: str, **params: object) -> Tuple[str, str]:
        return self._command("AUX", command, **params)

    def checked_com(self, command: str, **params: object) -> str:
        status, answer = self.com(command, **params)
        if status != "0":
            raise RuntimeError(f"Genesis 命令 {command} 失败，状态码 {status}：{answer}")
        return answer

    def get_units(self) -> str:
        status, answer = self.com("get_units")
        units = answer.strip().lower()
        return units if status == "0" and units in ("mm", "inch") else ""

    @contextmanager
    def metric_units(self, errors: Optional[List[str]] = None) -> Iterator[None]:
        with self.working_units("mm", errors):
            yield

    @contextmanager
    def working_units(self, target: str, errors: Optional[List[str]] = None, *,
                      verify: bool = True) -> Iterator[None]:
        """按当前编辑器单位嵌套切换，退出时恢复本次进入前的单位。"""
        if target not in ("mm", "inch"):
            raise ValueError("工作单位仅支持 mm 或 inch。")
        original = self.get_units()
        if verify and not original:
            raise RuntimeError("无法读取 Genesis 当前单位，已停止操作。")
        failed = True
        try:
            if original != target:
                self.checked_com("units", type=target)
                if verify and self.get_units() != target:
                    raise RuntimeError(f"Genesis 未切换到 {target}，已停止操作。")
            yield
            failed = False
        finally:
            try:
                if original and (original != target or (verify and self.get_units() != original)):
                    self.checked_com("units", type=original)
                    if verify and self.get_units() != original:
                        raise RuntimeError("回读单位不一致")
            except (RuntimeError, OSError) as exc:
                message = f"恢复 Genesis 单位 {original} 失败：{exc}"
                logger.exception(message)
                if not failed and verify:
                    raise RuntimeError(message) from exc
                if errors is not None:
                    errors.append(message)

    def _query_editor_value(self, command: str) -> str:
        try:
            status, answer = self.com(command)
            if status == "0":
                return answer
            logger.warning("读取编辑器图层状态失败，%s 状态码 %s：%s", command, status, answer)
        except (RuntimeError, OSError) as exc:
            logger.warning("读取编辑器图层状态失败，%s：%s", command, exc)
        return ""

    def get_editor_layer_state(self, *, strict: bool = False) -> Tuple[str, Tuple[str, ...]]:
        """读取当前工作层和按编辑器顺序排列的影响层。"""
        query = self.checked_com if strict else self._query_editor_value
        work_layer = query("get_work_layer").strip()
        affected_layers = tuple(dict.fromkeys(query("get_affect_layer").split()))
        return work_layer, affected_layers

    def get_displayed_layers(self, *, strict: bool = False) -> Tuple[str, ...]:
        """读取当前已显示的图层列表。"""
        query = self.checked_com if strict else self._query_editor_value
        return tuple(dict.fromkeys(query("get_disp_layers").split()))

    def _cleanup_editor_layers(self, action: str, commands: Iterable[Tuple[str, Dict[str, object]]],
                               errors: Optional[List[str]]) -> None:
        if self._editor_restore_pending is False:
            return
        pending = tuple(commands)
        if not pending:
            return
        if self._restore_guard is not None:
            try:
                self._restore_guard()
            except (OSError, RuntimeError, ValueError) as exc:
                self._editor_restore_pending = False
                if errors is not None:
                    errors.append(f"跳过{action}，无法确认原编辑页面：{exc}")
                return
        vof_active = False
        disconnected = False
        try:
            # 还原与清理期间开启 VOF，防止单个非致命错误码在默认 VON 下中止脚本管道。
            try:
                self.vof()
                vof_active = True
            except (RuntimeError, OSError) as exc:
                message = f"{action}（VOF）：{exc}"
                logger.error("%s", message)
                if errors is not None:
                    errors.append(message)
                if self._editor_restore_pending is not None:
                    self._editor_restore_pending = False
                return

            for command, params in pending:
                try:
                    self.checked_com(command, **params)
                except (RuntimeError, OSError) as exc:
                    message = f"{action}（{command}）：{exc}"
                    logger.error("%s", message)
                    if errors is not None:
                        errors.append(message)
                    if isinstance(exc, GenesisCommunicationError):
                        disconnected = True
                        if self._editor_restore_pending is not None:
                            self._editor_restore_pending = False
                        break
        finally:
            if vof_active and not disconnected:
                try:
                    self.von()
                except (RuntimeError, OSError) as exc:
                    message = f"{action}（VON）：{exc}"
                    logger.error("%s", message)
                    if errors is not None:
                        errors.append(message)
                    if self._editor_restore_pending is not None:
                        self._editor_restore_pending = False

    @contextmanager
    def preserve_editor_state(self, errors: Optional[List[str]] = None, *,
                              guard: Optional[Callable[[], None]] = None,
                              strict_snapshot: bool = False) -> Iterator[None]:
        """保存显示层、工作层和影响层，退出时尽力还原。严格模式下快照读取失败即中止。"""
        orig_work, orig_affected = self.get_editor_layer_state(strict=strict_snapshot)
        # () 是有效的空现场。只有读失败才不能在退出时清空显示层。
        try:
            orig_displayed = self.get_displayed_layers(strict=True)
        except (RuntimeError, OSError) as exc:
            if strict_snapshot or self.communication_failed:
                raise
            logger.warning("读取编辑器图层状态失败，get_disp_layers：%s", exc)
            orig_displayed = None
        # 内层隔离在收尾时遇到断管，外层还原也跳过余下命令。
        outermost = self._editor_restore_pending is None
        if outermost:
            self._editor_restore_pending = True
            self._restore_guard = guard
        try:
            yield
        finally:
            commands: List[Tuple[str, Dict[str, object]]] = [
                ("affected_layer", {"affected": "no", "mode": "all"}),
            ]
            restore_display = list(orig_displayed or ())
            if orig_work and orig_work not in restore_display:
                restore_display.insert(0, orig_work)
            if orig_displayed is not None:
                commands.append(("clear_layers", {}))
            for index, layer in enumerate(restore_display):
                commands.append(("display_layer", {"name": layer, "display": "yes", "number": (index % 4) + 1}))
            if orig_work:
                commands.append(("work_layer", {"name": orig_work}))
            commands.extend(
                ("affected_layer", {"affected": "yes", "mode": "single", "name": layer})
                for layer in orig_affected
            )
            try:
                self._cleanup_editor_layers("恢复编辑器图层状态", commands, errors)
            finally:
                if outermost:
                    self._editor_restore_pending = None
                    self._restore_guard = None

    @contextmanager
    def isolated_layer_scope(self, layers: Union[str, Sequence[str]], *, work_layer: Optional[str] = None,
                             clear_selection: bool = True, restore_state: bool = True,
                             errors: Optional[List[str]] = None, strict_snapshot: bool = False) -> Iterator[None]:
        """将影响层限制为目标图层，并在退出时清理临时状态。"""
        names = (layers,) if isinstance(layers, str) else layers
        targets = tuple(dict.fromkeys(name for name in map(str.strip, names) if name))
        if not targets:
            raise ValueError("isolated_layer_scope 至少需要一个目标图层。")

        with self.preserve_editor_state(errors, strict_snapshot=strict_snapshot) if restore_state else nullcontext():
            selection_isolated = False
            try:
                self.checked_com("affected_layer", affected="no", mode="all")
                if work_layer:
                    self.checked_com("display_layer", number=1, name=work_layer, display="yes")
                    self.checked_com("work_layer", name=work_layer)
                for target in targets:
                    self.checked_com("affected_layer", affected="yes", mode="single", name=target)
                selection_isolated = True
                if clear_selection:
                    self.checked_com("sel_clear_feat")
                yield
            finally:
                commands: List[Tuple[str, Dict[str, object]]] = []
                if clear_selection and selection_isolated:
                    commands.append(("sel_clear_feat", {}))
                if not restore_state:
                    commands.append(("affected_layer", {"affected": "no", "mode": "all"}))
                self._cleanup_editor_layers("清理临时编辑器图层状态", commands, errors)

    def resolve_context(self, job: Optional[str] = None, step: Optional[str] = None, *,
                        error_message: str = "") -> Tuple[str, str]:
        if any(value is not None and not value.strip() for value in (job, step)):
            raise RuntimeError(error_message or _NO_ACTIVE_EDITOR)
        job = (job or os.getenv("JOB") or os.getenv("job") or "").strip()
        step = (step or os.getenv("STEP") or os.getenv("step") or "").strip()
        if not job or not step:
            active_job, active_step = self.get_active_context()
            job, step = job or active_job.strip(), step or active_step.strip()
        if not job or not step:
            raise RuntimeError(error_message or _NO_ACTIVE_EDITOR)
        return job, step

    def open_step(self, job: str, step: str) -> None:
        group = self.checked_com("open_entity", name=step, type="step", iconic="no", job=job).strip()
        if group:
            status, answer = self.aux("set_group", group=group)
            if status != "0":
                raise RuntimeError(f"Genesis AUX set_group 失败，状态码 {status}：{answer}")

    def exists(self, entity_type: str, entity: str) -> bool:
        return self.do_info(f"-t {entity_type} -e {entity} -d EXISTS", units="mm").get("gEXISTS") == "yes"

    def resolve_step_context(self, job: str, step: str, *, preferred: str = "", strict=False):
        try:
            steps = self.list_steps(job) or (step,)
        except (OSError, RuntimeError, ValueError):
            if strict:
                raise
            steps = (step,)
        names = {s.casefold(): s for s in steps}
        return names.get(preferred.casefold(), names.get(step.casefold(), step)), steps

    def list_steps(self, job: str) -> Tuple[str, ...]:
        values = self.do_info(f"-t job -e {job} -d STEPS_LIST", units="mm").get("gSTEPS_LIST")
        if isinstance(values, str):
            values = [values]
        return tuple(name.strip() for name in values if name.strip()) if isinstance(values, list) else ()

    def list_related_steps(self, job: str, step: str) -> Tuple[str, ...]:
        """按首次出现的顺序遍历目标 Step 及其 S&R 子 Step。"""
        related: Dict[str, str] = {}

        def visit(current: str) -> None:
            key = current.casefold()
            if key in related:
                return
            related[key] = current
            info = self.do_info(f"-t step -e {job}/{current} -d SR", units="mm")
            children = info.get("gSRstep")
            if isinstance(children, str):
                children = [children]
            if isinstance(children, list):
                for child in children:
                    child = child.strip()
                    if child:
                        visit(child)

        visit(step)
        return tuple(related.values())

    def step_dependent_source(self, job: str, step: str) -> str:
        """返回旋转或翻转从属 Step 的直接源 Step。"""
        info = self.do_info(f"-t step -e {job}/{step} -d ATTR", units="mm") or {}
        names, values = info.get("gATTRname"), info.get("gATTRval")
        if isinstance(names, str):
            names = [names]
        if isinstance(values, str):
            values = [values]
        if not isinstance(names, list) or not isinstance(values, list):
            return ""
        attributes = dict(zip(names, values))
        return attributes.get(".rotated_of", "").strip() or attributes.get(".flipped_of", "").strip()

    def resolve_dependent_steps(self, job: str, step: str, *,
                                related_steps: Optional[Sequence[str]] = None) -> Tuple[Tuple[str, str], ...]:
        """按源 Step 在前的顺序解析目标 S&R 树及其上游从属关系。"""
        related = self.list_related_steps(job, step) if related_steps is None else related_steps
        names = {name.casefold(): name for name in related}
        visiting = set()
        visited = set()
        dependent = []

        def visit(current: str) -> None:
            key = current.casefold()
            if key in visiting or key in visited:
                return
            visiting.add(key)
            current = names.get(key, current)
            source = self.step_dependent_source(job, current)
            if source:
                visit(source)
                dependent.append((current, source))
            visiting.remove(key)
            visited.add(key)

        for current in related:
            visit(current)
        return tuple(dependent)

    def sync_dependent_steps(self, job: str, step: str, *,
                             dependent_steps: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
        """按解析顺序更新从属 Step，并返回更新的 Step 名称。"""
        if dependent_steps is None:
            dependent_steps = tuple(dep for dep, _ in self.resolve_dependent_steps(job, step))
        steps = tuple(dependent_steps)
        for dep_step in steps:
            self.checked_com("update_dependent_step", job=job, step=dep_step)
        return steps

    def list_layers(self, job: str, *, strict_types: bool = False,
                    strict_metadata: bool = False) -> Tuple[LayerMeta, ...]:
        matrix = self.do_info(f"-t matrix -e {job}/matrix -d ROW -p name+context+layer_type+side", units="mm")
        names = matrix.get("gROWname")
        if not isinstance(names, list):
            raise RuntimeError("Genesis 未返回矩阵图层列表 gROWname。")
        if strict_types or strict_metadata:
            # 检查归属时保留空值，避免将默认的 misc/document/none 误当成实读属性。
            columns = ("gROWlayer_type", "gROWcontext", "gROWside") if strict_metadata else ("gROWlayer_type",)
            for key in columns:
                values = matrix.get(key)
                if (not isinstance(values, list) or len(values) != len(names)
                        or any(not isinstance(value, str) for value in values)):
                    raise RuntimeError(f"矩阵 {key} 缺失或与图层列表不一致，无法确认所选层类型。")
            seen = set()
            for name in names:
                if not isinstance(name, str):
                    raise RuntimeError("矩阵图层名无效。")
                key = name.strip().casefold()
                if key and key in seen:
                    raise RuntimeError(f"矩阵存在同名图层 {name}，无法确认层类型。")
                seen.add(key)

        def field(key: str, index: int, default: str) -> str:
            values = matrix.get(key)
            if strict_metadata:
                return values[index].strip().lower()
            if isinstance(values, list) and index < len(values):
                return values[index].strip().lower() or default
            return default

        return tuple(
            LayerMeta(name.strip(), field("gROWcontext", i, "misc"),
                      field("gROWlayer_type", i, "" if strict_types else "document"), field("gROWside", i, "none"))
            for i, name in enumerate(names) if name.strip()
        )

    @contextmanager
    def cleanup_new_layers_scope(self, job, *, baseline=None, notes=None):
        before = baseline if baseline is not None else {layer.name.lower() for layer in self.list_layers(job)}
        try:
            yield before
        finally:
            result = GenesisClient.cleanup_new_layers(self, job, before, label="图层")
            if notes is not None:
                notes.extend(result)

    def cleanup_new_layers(self, job, before, label="临时层") -> List[str]:
        try:
            after = [layer.name.strip() for layer in self.list_layers(job)]
        except (OSError, RuntimeError, ValueError):
            logger.warning("无法复核矩阵图层，跳过临时层清理", exc_info=True)
            return []
        new_layers = [name for name in after if name and name.lower() not in before and name.lower() != "matrix"]
        if not new_layers:
            return []
        errors = self.delete_layers_quietly(new_layers, known_existing=after)
        note = f"已清理本次新增{label}：{'、'.join(new_layers)}"
        if errors:
            note += "（部分失败：" + "；".join(errors) + "）"
        logger.info("%s", note)
        return [note]

    def delete_layers_quietly(self, layers: Iterable[str], *,
                              known_existing: Optional[Iterable[str]] = None) -> List[str]:
        names = dict.fromkeys(layer for layer in layers if layer)
        if known_existing is not None:
            existing = set(known_existing)
            names = dict.fromkeys(layer for layer in names if layer in existing)
        errors: List[str] = []
        if not names:
            return errors
        if self.communication_failed:
            return ["Genesis 通信中断，未清理图层：" + "、".join(names)]
        pending = iter(names)
        try:
            with self.command_scope(errors):
                for layer in pending:
                    try:
                        self.checked_com("delete_layer", layer=layer)
                    except RuntimeError as exc:
                        errors.append(f"删除图层 {layer}：{exc}")
                        if isinstance(exc, GenesisCommunicationError):
                            break
                        logger.exception("删除图层 %s 失败", layer)
        except GenesisCommunicationError as exc:
            errors.append(str(exc))
        remaining = "、".join(pending)
        if remaining:
            errors.append(f"未清理图层：{remaining}")
        return errors

    def _command(self, kind: str, command: str, /, **params: object) -> Tuple[str, str]:
        payload = command + "".join(f",{k}={v}" for k, v in params.items())
        status, answer = self._exchange(kind, payload, command=command, reply_lines=2)
        logger.info("%s %s status=%s", kind, payload, status)
        return status, answer

    def _interactive(self, kind: str, text: str) -> tuple[str, str, str]:
        status, answer, result = self._exchange(kind, text, reply_lines=3)
        return status, answer, result

    def pause(self, text: str) -> tuple[str, str, str]:
        return self._interactive("PAUSE", text)

    def mouse(self, text: str) -> tuple[str, str, str]:
        return self._interactive("MOUSE", text)

    def get_active_context(self, *, live: bool = False) -> Tuple[str, str]:
        """读当前工单和 Step。写入前的 live 校验只信任当前编辑页面，忽略环境和历史日志。"""
        job = (os.getenv("JOB") or os.getenv("job") or "").strip()
        step = (os.getenv("STEP") or os.getenv("step") or "").strip()
        if live:
            job = step = ""
        if job and step:
            return job, step

        path = _temp_path(f"disp_conf.{os.getpid()}")
        path.unlink(missing_ok=True)
        try:
            status, _ = self.com("display_get_conf", file=path.as_posix())
            text = _read_genesis_text(path) if status == "0" else ""
        except GenesisCommunicationError:
            raise
        except (FileNotFoundError, RuntimeError) as exc:
            raise RuntimeError(_NO_ACTIVE_EDITOR) from exc
        finally:
            path.unlink(missing_ok=True)

        settings = {}
        for line in text.splitlines():
            key, separator, value = line.partition("=")
            if separator:
                settings[key.strip().lower()] = value.strip()
        conf_job = settings.get("job", "")
        conf_step = settings.get("step", "")

        if self._log_dirs and not live:
            log_pair = self._detect_active_step_from_logs()
            if log_pair is not None and log_pair != (conf_job, conf_step):
                log_job, log_step = log_pair
                try:
                    if self.exists("step", f"{log_job}/{log_step}"):
                        logger.info("通过 Genesis 活跃日志纠正活动上下文：%s/%s -> %s/%s",
                                    conf_job, conf_step, log_job, log_step)
                        return log_pair
                except (OSError, RuntimeError, ValueError):
                    logger.warning("校验日志活动 Step %s/%s 失败，回退 display_get_conf",
                                   log_job, log_step, exc_info=True)

        job = job or conf_job
        step = step or conf_step
        if not job or not step:
            raise RuntimeError(_NO_ACTIVE_EDITOR)
        return job, step

    def _detect_active_step_from_logs(self) -> Optional[Tuple[str, str]]:
        for log_dir in self._log_dirs:
            text = _read_recent_genesis_log(log_dir)
            if not text:
                continue
            pair = parse_active_step_from_log(text)
            if pair is not None:
                return pair
        return None

    def do_info(self, args: str, units: str | None = "mm") -> Info:
        return parse_csh_info(self.do_info_text(args, units=units))

    def do_info_text(self, args: str, units: str | None = "mm") -> str:
        path = _temp_path(f"info_csh.{os.getpid()}")
        params = {"out_file": path.as_posix(), "write_mode": "replace"}
        if units is not None:
            params["units"] = units
        completed = False
        try:
            status, answer = self.com("info", **params, args=" " + args)
            if status != "0":
                raise RuntimeError(f"Genesis 命令 info {args} 失败，状态码 {status}：{answer}")
            text = _read_genesis_text(path)
            completed = True
            return text
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                if completed:
                    raise
                logger.warning("清理 info 临时文件失败，保留原始错误：%s", path, exc_info=True)


class StepService:
    def __init__(self, client: GenesisClient, job: Optional[str] = None, step: Optional[str] = None):
        self._client, self._job, self._step = client, job, step


class ExportService(StepService):
    def __init__(self, client: GenesisClient, job: Optional[str] = None, step: Optional[str] = None,
                 export_root: Optional[str] = None):
        super().__init__(client, job, step)
        self._export_root = export_root

    def _work_layer(self, name: str) -> None:
        self._client.checked_com("display_layer", number=1, name=name, display="yes")
        self._client.checked_com("work_layer", name=name)

    def _cleanup(self, errors, label, action, *args, **kwargs) -> bool:
        try:
            action(*args, **kwargs)
            return True
        except Exception as exc:
            logging.getLogger(type(self).__module__).exception("%s 收尾失败：%s", self._format, label)
            errors.append(f"{label}：{exc}")
            return False

    def _export_context(self, directory):
        client = self._client
        job, step = client.resolve_context(self._job, self._step, error_message=f"未提供有效的 {self._format} 工单和 Step。")
        return job, step, client.list_steps(job), client.list_layers(job), directory(job, self._export_root)
