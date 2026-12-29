"""Genesis e105 逐行协议及 INFO 文件读取。"""

from __future__ import annotations

from functools import lru_cache
from io import TextIOWrapper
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
from typing import Any, BinaryIO, Callable, Dict, Iterable, Iterator, List, Optional, Protocol, Sequence, Tuple, Union

from xytd_cam.core.gateway_client import DEFAULT_ROOT, configured_genesis_dir
from xytd_cam.ui.contracts import LayerMeta

from .diagnostic_trace import command_start, command_end
from .genesis_transport import (
    _CommandTiming, ENCODING, GenesisCommunicationError, GenesisTransport, Info, logger,
    _NO_ACTIVE_EDITOR, PipeTransport, _info_encoding, _read_genesis_text, _read_line, SocketTransport, _temp_path,
    _windows_pipe,
)
from .genesis_log import (
    _COMMAND, _default_genesis_log_dirs, _genesis_log_prefix, _GENESIS_LOG_PREFIX_RE, _GROUP, _LOG_CACHE,
    _log_signature, _NAME, _NON_INTERACTIVE_COMMANDS, parse_active_step_from_log, _parse_command_body,
    parse_csh_info, _read_recent_genesis_log, _split_words, _WORD,
)
from .genesis_editor import _GenesisEditor, _is_readonly_command, _UNITS_CACHE_KEY


def _iter_binary_lines(stream: BinaryIO, *, pipe_features: bool = False) -> Iterator[str]:
    """在同一 INFO 临时文件上先判定整文件编码，再按 _read_genesis_text 的规则逐行输出。"""
    encoding = _info_encoding(iter(lambda: stream.read(64 * 1024), b""), ENCODING, pipe_features=pipe_features)
    stream.seek(0)
    reader = TextIOWrapper(stream, encoding=encoding)
    try:
        for line in reader:
            yield from line.splitlines()
    finally:
        if not reader.closed:
            reader.detach()  # 文件句柄仍由调用方管理。


@contextmanager
def info_lines(client: object, args: str, units: Optional[str] = "mm") -> Iterator[Iterator[str]]:
    """优先走流式行读取；若测试替身仅实现 do_info_text 则平滑回退。"""
    reader = getattr(client, "iter_info_lines", None)
    if callable(reader):
        with reader(args, units=units) as lines:
            yield lines
        return
    yield iter(client.do_info_text(args, units=units).splitlines())


class GenesisClient(_GenesisEditor):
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
        self._tx_cache: Dict[Any, Any] = {}

    @property
    def communication_failed(self) -> bool:
        """一次收发不完整就不再复用该连接。普通 COM 非零状态仍允许收尾。"""
        return bool(self._communication_error)

    def close(self) -> None:
        self.invalidate_cache()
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
        if self._runner_job is not None and self._runner_job.lost and kind not in ("VON", "SU_OFF"):
            raise RuntimeError("已失去目标编辑页，禁止继续操作或在其他工单上清理。")
        if not _is_readonly_command(kind, payload, command):
            self.invalidate_cache()
        replies = []
        diagnostic_start = command_start()
        timing = self._timing
        if timing is not None:
            start = timing.start()
        try:
            self._send(kind, payload)
            for _ in range(reply_lines):
                replies.append(self._transport.recv_line())
        except Exception as exc:
            self.invalidate_cache()
            command_end(diagnostic_start, kind, command, replies[0] if replies else "", payload)
            status = f"（状态码 {replies[0]}）" if replies else ""
            message = f"Genesis 命令 {command or kind} 通信失败{status}：{exc}"
            if not isinstance(exc, UnicodeEncodeError):
                self._communication_error = message
            if timing is not None:
                timing.finish(start, command or kind, payload, reply_lines, True)
            logger.exception("%s 通信失败%s", f"{kind} {payload}" if command else kind, status)
            raise GenesisCommunicationError(message) from exc
        command_end(diagnostic_start, kind, command, replies[0] if replies else "", payload)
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

    def get_units(self, *, fresh: bool = False) -> str:
        def _load() -> str:
            status, answer = self.com("get_units")
            units = answer.strip().lower()
            return units if status == "0" and units in ("mm", "inch") else ""
        return self._cached_tx_call(_UNITS_CACHE_KEY, _load, should_cache=bool, fresh=fresh)

    @contextmanager
    def metric_units(self, errors: Optional[List[str]] = None, *,
                     guard: Optional[Callable[[], None]] = None) -> Iterator[None]:
        with self.working_units("mm", errors, guard=guard):
            yield

    @contextmanager
    def working_units(self, target: str, errors: Optional[List[str]] = None, *,
                      verify: bool = True, guard: Optional[Callable[[], None]] = None) -> Iterator[None]:
        """按当前编辑器单位嵌套切换，退出时恢复本次进入前的单位。"""
        if target not in ("mm", "inch"):
            raise ValueError("工作单位仅支持 mm 或 inch。")
        if guard is not None:
            guard()
        original = self._read_units(fresh=verify)
        if verify and not original:
            raise RuntimeError("无法读取 Genesis 当前单位，已停止操作。")
        if guard is not None and original != target:
            guard()
        failed = True
        try:
            if original != target:
                self.checked_com("units", type=target)
                if verify and self._read_units(fresh=True) != target:
                    raise RuntimeError(f"Genesis 未切换到 {target}，已停止操作。")
            yield
            failed = False
        finally:
            try:
                if original and (original != target or (verify and self._read_units(fresh=True) != original)):
                    if guard is not None:
                        guard()
                    self.checked_com("units", type=original)
                    if verify and self._read_units(fresh=True) != original:
                        raise RuntimeError("回读单位不一致")
            except (RuntimeError, OSError, ValueError, EOFError) as exc:
                message = f"恢复 Genesis 单位 {original} 失败：{str(exc) or type(exc).__name__}"
                logger.exception(message)
                if not failed and verify:
                    raise RuntimeError(message) from exc
                if errors is not None:
                    errors.append(message)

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
        self.invalidate_cache()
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
        self.invalidate_cache()
        remaining = "、".join(pending)
        if remaining:
            errors.append(f"未清理图层：{remaining}")
        return errors

    def _command(self, kind: str, command: str, /, **params: object) -> Tuple[str, str]:
        if self._runner_job is not None:
            self._runner_job.before_command(self, kind, command, params)
        payload = command + "".join(f",{k}={v}" for k, v in params.items())
        status, answer = self._exchange(kind, payload, command=command, reply_lines=2)
        if status == "0":
            logger.debug("%s %s status=%s", kind, payload, status)
        else:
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
        """Runner 实体查询使用显式目标，已切组时核实回显。独立运行才允许环境和日志兜底。"""
        binding = self._runner_job
        if binding is not None and not binding.grouped:
            return binding.context()
        job = step = ""
        if binding is None and not live:
            job = (os.getenv("JOB") or os.getenv("job") or "").strip()
            step = (os.getenv("STEP") or os.getenv("step") or "").strip()
        if job and step:
            return job, step

        path = _temp_path(f"disp_conf.{os.getpid()}")
        path.unlink(missing_ok=True)
        try:
            status, _ = self.com("display_get_conf", file=path.as_posix())
            if binding and (not isinstance(status, str) or not status.isascii() or not status.isdigit()):
                binding.lost = True
                raise GenesisCommunicationError("读取编辑页时未取得有效状态。")
            text = _read_genesis_text(path) if status == "0" else ""
        except GenesisCommunicationError:
            raise
        except (FileNotFoundError, RuntimeError) as exc:
            if binding is not None:
                binding.lost = True
            raise RuntimeError(_NO_ACTIVE_EDITOR) from exc
        finally:
            path.unlink(missing_ok=True)

        if binding is not None:
            return binding.read_page(text)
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

    def _pipe_features(self, args: str) -> bool:
        return (isinstance(self._transport, PipeTransport)
                and re.search(r"(?:^|\s)-d\s+FEATURES(?:\s|$)", args, re.I) is not None)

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
            text = _read_genesis_text(path, pipe_features=self._pipe_features(args))
            completed = True
            return text
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                if completed:
                    raise
                logger.warning("清理 info 临时文件失败，保留原始错误：%s", path, exc_info=True)

    @contextmanager
    def iter_info_lines(self, args: str, units: Optional[str] = "mm") -> Iterator[Iterator[str]]:
        """复用 COM info 临时文件逐行流式读取，退出（含异常）关闭句柄并清理临时文件。"""
        if "do_info_text" in self.__dict__ or type(self).do_info_text is not _BASE_DO_INFO_TEXT:
            yield iter(self.do_info_text(args, units=units).splitlines())
            return
        path = _temp_path(f"info_csh.{os.getpid()}")
        params: Dict[str, object] = {"out_file": path.as_posix(), "write_mode": "replace"}
        if units is not None:
            params["units"] = units
        completed = False
        try:
            status, answer = self.com("info", **params, args=" " + args)
            if status != "0":
                raise RuntimeError(f"Genesis 命令 info {args} 失败，状态码 {status}：{answer}")
            with path.open("rb") as fh:
                yield _iter_binary_lines(fh, pipe_features=self._pipe_features(args))
            completed = True
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                if completed:
                    raise
                logger.warning("清理 info 临时文件失败，保留原始错误：%s", path, exc_info=True)


_BASE_DO_INFO_TEXT = GenesisClient.do_info_text
GenesisClient._base_tx_methods = (
    GenesisClient.com, GenesisClient._command, GenesisClient._exchange,
    GenesisClient.do_info, _BASE_DO_INFO_TEXT,
)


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

    def _export_context(self, directory, *, strict_metadata=False):
        client = self._client
        job, step = client.resolve_context(self._job, self._step, error_message=f"未提供有效的 {self._format} 工单和 Step。")
        steps = client.list_steps(job)
        layers = client.list_layers(job, strict_metadata=True) if strict_metadata else client.list_layers(job)
        return job, step, steps, layers, directory(job, self._export_root)
