"""RPC 诊断跟踪、Genesis 增量日志截取与环境指纹采集。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import time
import traceback
from collections import deque
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, cast

from xytd_cam.contracts import get_rpc_policy

from .gateway_client import GENESIS_ROOTS, configured_genesis_dir
from .genesis_log import (
    _default_genesis_log_dirs, _genesis_log_dir_tiers, _genesis_log_prefix,
    reset_active_genesis_log_hint, set_active_genesis_log_hint,
)
from .logging_utils import active_log_directory

_SAFE_COM_KEYS = frozenset({
    "machine", "units", "type", "thickness", "create_drill", "xscale", "yscale",
    "angle", "mirror", "stage", "split", "version", "context", "polarity",
    "display", "number", "mode", "operation", "chklist", "action", "format",
})
_SAFE_VALUE_RE = re.compile(r"^[A-Za-z0-9_.+-]{1,40}$")
# 注册摘要连同 COM 状态和耗时须容纳在单行 240 字符内。仅记录普通十进制，
# 不转换浮点，保留实际发送的四位、五位倍率和零偏移。
_REGISTER_SCALE = re.compile(r"(?=[0-9.]{0,9}[1-9])[0-9]{1,4}(?:\.[0-9]{1,5})?")
_REGISTER_POSITION = re.compile(r"[+-]?[0-9]{1,4}(?:\.[0-9]{1,5})?")
_REGISTER_FIELDS = {
    "xscale": _REGISTER_SCALE, "yscale": _REGISTER_SCALE,
    "xorigin": _REGISTER_POSITION, "yorigin": _REGISTER_POSITION,
    "xoff": _REGISTER_POSITION, "yoff": _REGISTER_POSITION,
    "xscale_o": _REGISTER_POSITION, "yscale_o": _REGISTER_POSITION,
    "angle": re.compile("0|90|180|270"), "mirror": re.compile("yes|no"), "version": re.compile("1"),
}
_INFO_FLAG_RE = re.compile(r"-(t|d|o)\s+([A-Za-z0-9_+-]{1,32})")
_INFO_UNITS_RE = re.compile(r"(?:^|,)units=(mm|inch)(?:,|$)", re.IGNORECASE)
_GENESIS_LOG_PREFIXES = ("log-genflex", "log-genesis")
_VERSION_RE = re.compile(r"(?:GFX|Genesis|GenFlex)[^\r\n]{0,40}\d+\.\d+[^\r\n]{0,40}", re.IGNORECASE)
_ERROR_LINE_RE = re.compile(
    r"(?:^|\b)(?:error|fail(?:ed|ure)?|status\s+raised|command\s+not\s+found|"
    r"expression\s+syntax|syntax\s+error|license|drlopti|cannot|denied|"
    r"invalid|missing|abort(?:ed)?|exception|10004|402003)(?:\b|$)",
    re.IGNORECASE,
)
_LT_MACHINE = "lt_excellon"
_LT_HOOK_FILES = (
    "sys/hooks/ncd/set_table",
    "sys/hooks/ncd/out_file",
    "AutoCAM.LT/ncd_set_table.LT.exe",
    "AutoCAM.LT/ncd_out_file.LT.exe",
)


@dataclass(frozen=True)
class GenesisLogCursor:
    started_at: float
    dirs: Tuple[Path, ...]
    path: Optional[Path]
    size: int
    mtime_ns: int
    prefix: Optional[str]
    fallback_dirs: Tuple[Path, ...] = ()
    previous_path: Optional[Path] = None
    file_id: int = 0
    directory_mtime_ns: int = 0


def _registration_brief(payload: str) -> str:
    """仅处理注册命令的 11 个参数。重复键整项舍弃，单位由 ncset_units 单独记录。"""
    if not payload.startswith("ncd_register,") or any(ch in payload for ch in "\"'\r\n"):
        return ""
    fields = {}
    for part in payload.split(",")[1:]:
        key, _, value = part.partition("=")
        key = key.strip().lower()
        rule = _REGISTER_FIELDS.get(key)
        if rule is not None:
            fields[key] = value if key not in fields and rule.fullmatch(value) else ""
    items = [f"{k}={v}" for k, v in fields.items() if v]
    return f"[{','.join(items)}]" if items else ""


def format_command_brief(command: str, payload: str) -> str:
    """只提取白名单协议字段，不记录工单、路径或任意自由文本。"""
    if not command or not payload:
        return ""
    if command == "ncd_register":
        return _registration_brief(payload)
    if command == "info":
        parts = [f"-{flag} {val}" for flag, val in _INFO_FLAG_RE.findall(payload)]
        units_match = _INFO_UNITS_RE.search(payload)
        if units_match:
            parts.append(f"units={units_match.group(1).lower()}")
        return f"[{' '.join(parts[:6])}]" if parts else ""
    if "," not in payload:
        return ""
    items: List[str] = []
    for seg in payload.split(",")[1:]:
        key, sep, val = seg.partition("=")
        if not sep:
            continue
        k = key.strip().lower()
        v = val.strip()
        if k in _SAFE_COM_KEYS and _SAFE_VALUE_RE.fullmatch(v):
            items.append(f"{k}={v}")
            if len(items) >= 8:
                break
    return f"[{','.join(items)}]" if items else ""


def _candidate_log_dir_tiers() -> Tuple[Tuple[Path, ...], Tuple[Path, ...]]:
    return _genesis_log_dir_tiers()


def _candidate_log_dirs() -> Tuple[Path, ...]:
    return _default_genesis_log_dirs()


def _scan_latest_log(
    dirs: Sequence[Path], *, prefix: Optional[str] = None,
    candidates: Optional[List[Tuple[Path, str, int]]] = None,
) -> Optional[Tuple[Path, int, int, float]]:
    best = None
    for directory in dirs:
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    name = entry.name
                    if not name.startswith(_GENESIS_LOG_PREFIXES):
                        continue
                    if prefix is not None and _genesis_log_prefix(name) != prefix:
                        continue
                    with suppress(OSError):
                        if not entry.is_file():
                            continue
                        st = entry.stat()
                        if candidates is not None and name.startswith("log-genflex"):
                            candidates.append((directory, name, st.st_mtime_ns))
                        # 同目录、同进程的归档与活动日志时间相同时，游标必须指向活动文件。
                        if best is None or st.st_mtime_ns > best[2].st_mtime_ns or (
                            st.st_mtime_ns == best[2].st_mtime_ns and best[1].startswith(name + ".")
                            and directory == best[0] and name == _genesis_log_prefix(best[1])
                        ):
                            best = directory, name, st
        except OSError:
            continue
    if best is None:
        return None
    directory, name, st = best
    return directory / name, st.st_size, st.st_mtime_ns, st.st_mtime


def _scan_latest_log_tiered(
    primary: Sequence[Path],
    fallback: Sequence[Path] = (),
    *,
    prefix: Optional[str] = None,
    candidates: Optional[List[Tuple[Path, str, int]]] = None,
) -> Optional[Tuple[Path, int, int, float]]:
    """仅当首选层未命中任何有效日志时，才回退扫描系统临时目录。"""
    latest = _scan_latest_log(primary, prefix=prefix, candidates=candidates)
    if latest is not None or not fallback:
        return latest
    return _scan_latest_log(fallback, prefix=prefix, candidates=candidates)


def capture_genesis_log_cursor() -> GenesisLogCursor:
    """一次扫描记录增量起点和同进程上一段路径，不读取日志正文。"""
    started_at = time.time()
    primary, fallback = _candidate_log_dir_tiers()
    candidates: list[tuple[Path, str, int]] = []
    latest = _scan_latest_log_tiered(primary, fallback, candidates=candidates)
    if latest is None:
        return GenesisLogCursor(started_at, primary, None, 0, 0, None, fallback)
    path, size, mtime_ns, _ = latest
    prefix = _genesis_log_prefix(path.name)
    previous = None
    file_id = 0
    directory_mtime_ns = 0
    if prefix:
        folder = path.parent
        # Windows 下 DirEntry.stat().st_ino 常为 0，只对选中的活跃文件查询真实文件标识。
        with suppress(OSError):
            file_id = os.stat(path).st_ino
            directory_mtime_ns = folder.stat().st_mtime_ns
        previous = max(
            ((stamp, name) for directory, name, stamp in candidates
             if name.startswith(prefix) and name != path.name and directory == folder
             and _genesis_log_prefix(name) == prefix),
            default=None,
        )
    return GenesisLogCursor(
        started_at, primary, path, size, mtime_ns, prefix, fallback,
        previous_path=path.with_name(previous[1]) if previous else None,
        file_id=file_id, directory_mtime_ns=directory_mtime_ns,
    )


def _decode_bytes(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("gb18030", errors="replace")


def _extract_genesis_version(path: Optional[Path]) -> str:
    if path is None:
        return ""
    with suppress(OSError):
        with path.open("rb") as handle:
            head = _decode_bytes(handle.read(512))
        for line in head.splitlines()[:8]:
            match = _VERSION_RE.search(line.strip())
            if match:
                return match.group(0).strip()[:80]
    return ""


def _read_slice(path: Path, offset: int, limit: int) -> Tuple[str, bool]:
    size = path.stat().st_size
    if size <= offset:
        return "", False
    delta = size - offset
    truncated = delta > limit
    start = size - limit if truncated else offset
    with path.open("rb") as handle:
        handle.seek(max(0, start))
        raw = handle.read(limit)
    return _decode_bytes(raw), truncated


def _select_lines(text: str, max_lines: int) -> Tuple[List[str], List[str]]:
    raw_lines = [line.rstrip("\r")[:320] for line in text.splitlines() if line.strip()]
    highlights: List[str] = []
    for line in raw_lines:
        if _ERROR_LINE_RE.search(line):
            highlights.append(line)
    if len(raw_lines) <= max_lines:
        selected = raw_lines
    else:
        tail = raw_lines[-max_lines:]
        tail_set = set(tail)
        extra = [line for line in highlights if line not in tail_set][:16]
        selected = extra + tail[-(max_lines - len(extra)):] if extra else tail
    return selected, highlights[-8:]


def read_genesis_log_delta(
    cursor: Optional[GenesisLogCursor], *, max_bytes: int = 16384, max_lines: int = 200,
) -> Dict[str, Any]:
    """仅在失败时调用：增量截取本次请求期间的 Genesis 日志。"""
    if cursor is None:
        return {"mode": "unavailable", "version": "", "note": "未记录日志游标", "lines": [], "error_highlights": []}
    target = cursor.path
    mode = "no_delta"
    text = ""
    truncated = False
    version = ""
    with suppress(OSError):
        if target is not None and target.is_file():
            st = target.stat()
            if st.st_size > cursor.size:
                text, truncated = _read_slice(target, cursor.size, max_bytes)
                mode = "delta"
                version = _extract_genesis_version(target)
        if not text:
            latest = _scan_latest_log_tiered(cursor.dirs, cursor.fallback_dirs, prefix=cursor.prefix)
            if latest is None and cursor.prefix is not None:
                latest = _scan_latest_log_tiered(cursor.dirs, cursor.fallback_dirs)
            if latest is None:
                return {"mode": "unavailable", "version": "", "note": "未定位到活跃 Genesis 日志文件",
                        "lines": [], "error_highlights": []}
            lpath, lsize, _, lmtime = latest
            version = version or _extract_genesis_version(lpath)
            if lmtime >= cursor.started_at - 1.0 and lsize > 0:
                if target is not None and lpath == target and lsize > cursor.size:
                    text, truncated = _read_slice(lpath, cursor.size, max_bytes)
                    mode = "delta"
                elif target is None or lpath != target or lsize < cursor.size:
                    text, truncated = _read_slice(lpath, max(0, lsize - min(8192, max_bytes)), min(8192, max_bytes))
                    mode = "tail_fallback"
    if not text:
        note = "本次请求期间活跃 Genesis 日志无新增内容" if version or target else "未定位到活跃 Genesis 日志文件"
        return {"mode": mode if (version or target) else "unavailable", "version": version,
                "note": note, "lines": [], "error_highlights": []}
    lines, highlights = _select_lines(text, max_lines)
    note = ("本次请求增量截取（已截尾）" if truncated else "本次请求增量截取") if mode == "delta" else "日志切换回退尾部截取"
    return {"mode": mode, "version": version, "note": note, "lines": lines, "error_highlights": highlights}


def _resolve_genesis_root_safe() -> Tuple[Optional[Path], str]:
    directory = os.getenv("GENESIS_DIR", "").strip()
    if not directory:
        edir = os.getenv("GENESIS_EDIR", "").strip()
        if edir:
            prog = Path(edir)
            if prog.is_absolute():
                return prog.parent, "GENESIS_EDIR"
        directory = configured_genesis_dir()
        if directory:
            root = Path(directory)
            return (root, "install_config") if root.is_absolute() else (None, "invalid_config")
    else:
        root = Path(directory)
        return (root, "GENESIS_DIR") if root.is_absolute() else (None, "invalid_env")
    roots = [root for root in GENESIS_ROOTS if (root / "sys").is_dir()]
    if len(roots) == 1:
        return roots[0], "standard_root"
    return None, "unresolved"


def _file_fingerprint(path: Path) -> Dict[str, Any]:
    try:
        if not path.is_file():
            return {"exists": False, "issue": "未找到文件"}
        st = path.stat()
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
        mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        return {"exists": True, "size": st.st_size, "sha256_12": digest.hexdigest()[:12], "mtime": mtime}
    except OSError as exc:
        return {"exists": False, "issue": type(exc).__name__}


def collect_environment_fingerprint(machine: Optional[str] = None) -> Dict[str, Any]:
    """仅失败时调用：采集脱敏的 Genesis 环境状态与机台 Hook 文件哈希指纹。"""
    root, source = _resolve_genesis_root_safe()
    log_dirs = _candidate_log_dirs()
    readable_log_dirs = sum(1 for item in log_dirs if item.is_dir() and os.access(item, os.R_OK))
    genesis_env: Dict[str, Any] = {
        "genesis_dir_set": bool((os.getenv("GENESIS_DIR") or "").strip()),
        "genesis_edir_set": bool((os.getenv("GENESIS_EDIR") or "").strip()),
        "genesis_tmp_set": bool((os.getenv("GENESIS_TMP") or "").strip()),
        "log_dir_override": bool((os.getenv("XYTD_GENESIS_LOG_DIR") or "").strip()),
        "root_resolved": root is not None,
        "root_source": source,
        "root_label": root.name if root is not None else "",
        "readable_log_dirs": readable_log_dirs,
        "tools_in_path": {tool: bool(shutil.which(tool)) for tool in ("sed", "csh", "sh")},
    }
    result: Dict[str, Any] = {"genesis_env": genesis_env}
    clean_machine = (machine or "").strip()
    if clean_machine and root is not None and _SAFE_VALUE_RE.fullmatch(clean_machine):
        targets = [f"sys/hooks/ncd/config/machines/{clean_machine}"]
        if clean_machine == _LT_MACHINE:
            targets.extend(_LT_HOOK_FILES)
        result["drl_hooks"] = {
            "machine": clean_machine,
            "files": {rel: _file_fingerprint(root / rel) for rel in targets},
        }
    return result


_TASK: ContextVar[dict[str, Any] | None] = ContextVar("diagnostic_task", default=None)
_RECENT: deque[dict[str, Any]] = deque(maxlen=20)
_REQUEST = re.compile(r"req_(\d+_[0-9a-f]{8})\.json")
_MARK = "xytd_cam.rpc_trace request="
_RUNNER: ContextVar[RunnerTrace | None] = ContextVar("runner_trace", default=None)
_FEATURE_LIMIT = 4096
_NC_TABLE_MAX_LINES = 32
_NC_TABLE_LINE_LIMIT = 2048
_NC_TABLE_TOTAL_LIMIT = 8192
_MAX_COMMANDS = 120
_MAX_EVENTS = 40
_EVENT_MSG_LIMIT = 160


def _feature_line(unit, line):
    if line is None:
        return f"{unit}=<无对应行>"
    suffix = f"…已截断（原长 {len(line)}）" if len(line) > _FEATURE_LIMIT else ""
    return f"{unit}={line[:_FEATURE_LIMIT]}{suffix}"


def _nc_table_lines(name, table):
    safe_name = re.sub(r"[\r\n]+", " ", str(name)).strip()[:128]
    header = f"{safe_name} NC 刀表"
    if not isinstance(table, str) or not table.strip():
        return [header, "<空刀表>"]
    raw_lines = [line.rstrip() for line in table.splitlines() if line.strip()]
    result = [header]
    total = len(header)
    for line in raw_lines[:_NC_TABLE_MAX_LINES]:
        if len(line) > _NC_TABLE_LINE_LIMIT:
            line = f"{line[:_NC_TABLE_LINE_LIMIT]}…已截断（原长 {len(line)}）"
        if total + len(line) > _NC_TABLE_TOTAL_LIMIT:
            result.append("…NC 刀表超出长度上限，已截断")
            break
        result.append(line)
        total += len(line)
    else:
        if len(raw_lines) > _NC_TABLE_MAX_LINES:
            result.append(f"…NC 刀表共 {len(raw_lines)} 行，已截断")
    return result


def stack_lines(exc, tb=None):
    """只取文件名、函数、行号。不要源代码、绝对路径或局部变量。"""
    lines = []
    with suppress(Exception):
        for frame, line in traceback.walk_tb(tb or exc.__traceback__):
            code = frame.f_code
            lines.append(f"{Path(code.co_filename).name}:{line}  {code.co_name}")
        lines.append(type(exc).__name__)
    return lines[-32:]


class RunnerTrace(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.events: deque[str] = deque(maxlen=_MAX_EVENTS)
        self.commands: deque[str] = deque(maxlen=_MAX_COMMANDS)
        self.stack = []
        self.failed = False
        self.drl_feature = []
        self.drl_nc_table = []
        self.stage_snapshot = {}
        self.machine = ""

    def emit(self, record):
        with suppress(Exception):
            if record.exc_info and record.exc_info[1] is not None:
                self.stack = stack_lines(record.exc_info[1], record.exc_info[2])
            if record.levelno < logging.WARNING:
                return
            brief = ""
            if not hasattr(record, "drl_feature"):
                with suppress(Exception):
                    first = (record.getMessage() or "").splitlines()[0].strip()
                    if first:
                        brief = f" | {first[:_EVENT_MSG_LIMIT]}"
            self.events.append(f"{record.levelname} {record.name}:{record.lineno} {record.funcName}{brief}")
            if record.levelno >= logging.ERROR:
                self.failed = True
                if (not self.drl_feature
                        and record.name in ("xytd_cam.core.drl_verify", "xytd_cam.modules.drl.verify")
                        and hasattr(record, "drl_feature")):
                    layer, number, mm, inch = record.drl_feature
                    self.drl_feature = [f"{layer[:128]} FEATURES 第 {number} 行",
                                        _feature_line("mm", mm), _feature_line("inch", inch)]
                if (not self.drl_nc_table and record.name in (
                        "xytd_cam.modules.output_drl", "xytd_cam.modules.drl.service")
                        and hasattr(record, "drl_nc_table")):
                    name, table = record.drl_nc_table
                    self.drl_nc_table = _nc_table_lines(name, table)


def note_stage(stage: str, **data) -> None:
    """在 Runner 侧记录轻量工艺子阶段与统计快照（仅内存，失败时落盘）。"""
    trace = _RUNNER.get()
    if trace is None:
        return
    with suppress(Exception):
        trace.stage_snapshot["stage"] = str(stage)[:64]
        for key, value in data.items():
            if not re.fullmatch(r"[a-z_][a-z_0-9]{0,40}", str(key)):
                continue
            if value is None or isinstance(value, (bool, int, float)):
                trace.stage_snapshot[key] = value
            elif isinstance(value, str):
                trace.stage_snapshot[key] = value[:128]
            elif isinstance(value, (list, tuple)):
                trace.stage_snapshot[key] = [str(item)[:64] for item in value[:20]]
            elif isinstance(value, dict):
                trace.stage_snapshot[key] = {
                    str(k)[:48]: (v if isinstance(v, (bool, int, float)) else str(v)[:64])
                    for k, v in list(value.items())[:24]
                }


def note_machine(machine: str) -> None:
    trace = _RUNNER.get()
    if trace is not None and isinstance(machine, str):
        trace.machine = machine.strip()[:64]


def note_exception(exc: BaseException) -> None:
    trace = _RUNNER.get()
    if trace is not None and exc is not None:
        with suppress(Exception):
            trace.stack = stack_lines(exc, exc.__traceback__)


@contextmanager
def runner_trace(request):
    """临时执行器一次只处理一条请求。只在异常或失败时追加有界摘要。"""
    trace = RunnerTrace()
    match = _REQUEST.fullmatch(request.name)
    logger = logging.getLogger("xytd_cam")
    cursor = None
    with suppress(Exception):
        cursor = capture_genesis_log_cursor()
    hint_token = set_active_genesis_log_hint(cursor)
    token = _RUNNER.set(trace)
    logger.addHandler(trace)
    try:
        yield trace
    finally:
        _RUNNER.reset(token)
        reset_active_genesis_log_hint(hint_token)
        logger.removeHandler(trace)
        trace.close()
        if match and trace.failed:
            with suppress(Exception):
                payload: dict[str, object] = dict(stack=trace.stack, events=list(trace.events), commands=list(trace.commands))
                if trace.drl_feature:
                    payload["drl_feature"] = trace.drl_feature
                if trace.drl_nc_table:
                    payload["drl_nc_table"] = trace.drl_nc_table
                with suppress(Exception):
                    payload["genesis_log"] = read_genesis_log_delta(cursor)
                with suppress(Exception):
                    snapshot = collect_environment_fingerprint(machine=trace.machine or None)
                    if trace.stage_snapshot:
                        snapshot["stage_snapshot"] = trace.stage_snapshot
                    payload["snapshot"] = snapshot
                logging.getLogger("xytd_cam.rpc_trace").info(
                    "request=%s %s", match[1], json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
                )


def command_start():
    return time.perf_counter() if _RUNNER.get() is not None else None


def command_end(start, kind, command, status, payload=""):
    if start is None:
        return
    with suppress(Exception):
        name = command if re.fullmatch(r"[a-zA-Z0-9_]{1,64}", command) else "-"
        code = status if re.fullmatch(r"-?\d{1,10}", status) else "?"
        elapsed = (time.perf_counter() - start) * 1000
        brief = format_command_brief(name, payload) if isinstance(payload, str) else ""
        cast(RunnerTrace, _RUNNER.get()).commands.append(f"{kind} {name}{brief} status={code} {elapsed:.2f}ms")


def _clean_genesis_log(raw):
    if not isinstance(raw, dict):
        return None
    lines = [s[:320] for s in raw.get("lines", [])[:200] if isinstance(s, str)]
    highlights = [s[:320] for s in raw.get("error_highlights", [])[:8] if isinstance(s, str)]
    return {
        "mode": str(raw.get("mode", ""))[:32],
        "version": str(raw.get("version", ""))[:80],
        "note": str(raw.get("note", ""))[:120],
        "lines": lines,
        "error_highlights": highlights,
    }


def runner_details(call):
    """仅认当前请求对应的结构化行，兼容独立开发 Runner 和午夜换日。"""
    key = call.get("request")
    if not key:
        return {}
    marker = f" INFO {_MARK}{key} ".encode("ascii")
    now = datetime.now()
    for directory in dict.fromkeys((active_log_directory(), call.get("runner_logs"))):
        if not directory:
            continue
        for day in (now, now - timedelta(days=1)):
            with suppress(OSError, ValueError, RecursionError):
                with (directory / day.strftime("xytd_cam_%Y%m%d.log")).open("rb") as stream:
                    stream.seek(max(0, stream.seek(0, 2) - 262144))
                    for line in reversed(stream.read().splitlines()):
                        prefix, _, body = line.partition(marker)
                        if len(prefix) == 23 and body:
                            data = json.loads(body)
                            if isinstance(data, dict):
                                limits = {"stack": (32, 180), "commands": (_MAX_COMMANDS, 240),
                                          "events": (_MAX_EVENTS, 260)}
                                details = {
                                    k: [s[:max_len] for s in data.get(k, [])[:max_n] if isinstance(s, str)]
                                    for k, (max_n, max_len) in limits.items() if isinstance(data.get(k), list)
                                }
                                policy = get_rpc_policy(str(call.get("tool") or ""))
                                feature = data.get("drl_feature")
                                if (policy.diagnostic_profile == "drl" and call.get("action") == "run"
                                        and isinstance(feature, list) and len(feature) == 3
                                        and all(isinstance(s, str) and len(s) <= _FEATURE_LIMIT + 64
                                                and "\r" not in s and "\n" not in s for s in feature)):
                                    details["drl_feature"] = feature
                                nc_table = data.get("drl_nc_table")
                                if (policy.diagnostic_profile == "drl" and call.get("action") == "run"
                                        and isinstance(nc_table, list)
                                        and 1 <= len(nc_table) <= _NC_TABLE_MAX_LINES + 2
                                        and all(isinstance(s, str) and len(s) <= _NC_TABLE_LINE_LIMIT + 64
                                                and "\r" not in s and "\n" not in s for s in nc_table)):
                                    details["drl_nc_table"] = nc_table
                                glog = _clean_genesis_log(data.get("genesis_log"))
                                if glog is not None:
                                    details["genesis_log"] = glog
                                if isinstance(data.get("snapshot"), dict):
                                    details["snapshot"] = data["snapshot"]
                                return details
    return {}


def failed_result(result):
    """有的任务在写回后还返回复读上下文。"""
    for item in result if isinstance(result, tuple) else (result,):
        if getattr(item, "ok", None) is False:
            return getattr(item, "message", "") or "执行失败"
        if getattr(item, "error_message", ""):
            return item.error_message
    return ""


def _parameters(args, kwargs, action):
    values = dict(kwargs)
    if args and is_dataclass(args[0]):
        values.update((f.name, getattr(args[0], f.name)) for f in fields(args[0]))
    elif action == "load_tools":
        values.update(zip(("job", "step", "layer"), args))
    elif action == "load_context" and args:
        values["step"] = args[0]
    # 不序列化 BOM、图框签名、预览、图元、输出路径或自由文本。
    result = {}
    for key, value in values.items():
        if not re.fullmatch(r"[a-z_][a-z_0-9]{0,48}", key):
            continue
        if re.search("password|token|secret|credential|api_key", key):
            continue
        if type(value) in (bool, float, int):
            result[key] = value
        elif key in ("step", "job", "layer", "work_layer", "drill_layer", "mode", "mirror_mode",
                     "frame_variant", "netlist_ref_step", "netlist_cur_step", "side", "direction",
                     "machine", "output_files", "smooth_mode") and isinstance(value, str):
            result[key] = value[:128]
        elif key in ("grid_width", "grid_spacing", "hole_threshold", "teardrop_copper", "teardrop_hole",
                     "gap_size", "chamfer_radius") and re.fullmatch(r"[0-9.+-]{1,24}", str(value)):
            result[key] = value
        elif key in ("layers", "selected_layers", "drill_layers") and isinstance(value, (tuple, list)):
            selected = result[key] = []
            result[key + "_count"] = len(value)
            for layer in value[:20]:
                if isinstance(layer, str):
                    selected.append(layer[:64])
                elif is_dataclass(layer) and hasattr(layer, "name"):
                    selected.append({f.name: getattr(layer, f.name) for f in fields(layer)
                                     if f.name in ("name", "mirror", "polarity", "angle", "x_scale", "y_scale")})
        elif key == "frame_config" and is_dataclass(value):
            result[key] = {f.name: getattr(value, f.name) for f in fields(value)
                           if type(getattr(value, f.name)) in (bool, float, int)}
    return result


@contextmanager
def observe_task(task):
    token = _TASK.set(task)
    try:
        yield
    finally:
        _TASK.reset(token)


@contextmanager
def observe_call(tool, action, args, kwargs):
    task = _TASK.get()
    if task is None:
        yield
        return
    start = time.monotonic()
    call = {"tool": tool, "action": action}
    with suppress(Exception):
        task.setdefault("calls", []).append(call)
        call["parameters"] = _parameters(args, kwargs or {}, action)
    try:
        yield
    finally:
        with suppress(Exception):
            call["ms"] = round((time.monotonic() - start) * 1000, 1)
            _RECENT.append({"time": datetime.now().isoformat(timespec="seconds"), "tool": tool,
                            "action": action, "ms": call["ms"]})


def note_request(request, runner, gateway):
    with suppress(Exception):
        if _TASK.get() is not None:
            call = cast(dict, _TASK.get())["calls"][-1]
            call["request"] = cast(re.Match[str], _REQUEST.fullmatch(request.name))[1]
            call["runner_logs"] = runner.parent / "logs"
            exe = getattr(gateway, "exe", None)
            if isinstance(exe, Path):
                call["gateway_path"] = str(exe)


def note_gateway(status):
    with suppress(Exception):
        if _TASK.get() is not None:
            cast(dict, _TASK.get())["calls"][-1]["gateway"] = status


def note_result(result):
    with suppress(Exception):
        task = _TASK.get()
        if task is not None:
            outcome = task["calls"][-1]["outcome"] = {}
            for item in result if isinstance(result, tuple) else (result,):
                for field in ("ok", "changed", "cleaned", "moved_edges"):
                    value = getattr(item, field, None)
                    if type(value) in (bool, int):
                        outcome[field] = value
                for field in ("written_layers", "deleted_layers", "created_layers", "completed",
                              "exported_files", "cleanup_notes"):
                    value = getattr(item, field, None)
                    if isinstance(value, tuple):
                        outcome[field + "_count"] = len(value)
                for field in ("job", "step", "work_layer"):
                    value = getattr(item, field, "")
                    if value and isinstance(value, str):
                        task.setdefault("context", {})[field] = value[:128]


def recent_actions():
    return list(_RECENT)
