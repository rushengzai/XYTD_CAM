"""在现有应用日志内关联单次 RPC。两端不交换新文件或改动回执。"""

from __future__ import annotations

import json
import logging
import re
import time
import traceback
from collections import deque
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import fields, is_dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .diagnostic_snapshot import (
    capture_genesis_log_cursor, collect_environment_fingerprint, format_command_brief,
    read_genesis_log_delta,
)
from .genesis_log import reset_active_genesis_log_hint, set_active_genesis_log_hint
from .logging_utils import active_log_directory

_TASK = ContextVar("diagnostic_task", default=None)
_RECENT = deque(maxlen=20)
_REQUEST = re.compile(r"req_(\d+_[0-9a-f]{8})\.json")
_MARK = "xytd_cam.rpc_trace request="
_RUNNER = ContextVar("runner_trace", default=None)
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
        self.events = deque(maxlen=_MAX_EVENTS)
        self.commands = deque(maxlen=_MAX_COMMANDS)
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
                if (not self.drl_feature and record.name == "xytd_cam.core.drl_verify"
                        and hasattr(record, "drl_feature")):
                    layer, number, mm, inch = record.drl_feature
                    self.drl_feature = [f"{layer[:128]} FEATURES 第 {number} 行",
                                        _feature_line("mm", mm), _feature_line("inch", inch)]
                if (not self.drl_nc_table and record.name == "xytd_cam.modules.output_drl"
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
                payload = dict(stack=trace.stack, events=list(trace.events), commands=list(trace.commands))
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
        _RUNNER.get().commands.append(f"{kind} {name}{brief} status={code} {elapsed:.2f}ms")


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
                                feature = data.get("drl_feature")
                                if (call.get("tool") == "output_drl" and call.get("action") == "run"
                                        and isinstance(feature, list) and len(feature) == 3
                                        and all(isinstance(s, str) and len(s) <= _FEATURE_LIMIT + 64
                                                and "\r" not in s and "\n" not in s for s in feature)):
                                    details["drl_feature"] = feature
                                nc_table = data.get("drl_nc_table")
                                if (call.get("tool") == "output_drl" and call.get("action") == "run"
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
            call = _TASK.get()["calls"][-1]
            call["request"] = _REQUEST.fullmatch(request.name)[1]
            call["runner_logs"] = runner.parent / "logs"
            exe = getattr(gateway, "exe", None)
            if isinstance(exe, Path):
                call["gateway_path"] = str(exe)


def note_gateway(status):
    with suppress(Exception):
        if _TASK.get() is not None:
            _TASK.get()["calls"][-1]["gateway"] = status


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
