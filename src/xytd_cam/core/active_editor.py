"""从当前进程的开关页记录与窗口清单提取候选组。实际页仍须由 Runner 在业务前复核。"""

from __future__ import annotations

import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .diagnostic_snapshot import capture_genesis_log_cursor
from .genesis_log import _COMMAND, _parse_command_body, _read_recent_genesis_log
from .genesis_text import ENCODING, read_genesis_text
from .genesis_windows import editor_windows


@dataclass(frozen=True)
class ActiveEditor:
    job: str
    step: str
    group: str
    host: tuple[int, int, int]
    window: int


_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_HEADER = re.compile(r"\*+COMMAND\s+(\d\d)([A-Za-z]{3})(\d{4})\.(\d{6})\.(\d{3})\s+GFX (\d+) (\d+)\s")
_INTERACTIVE = {"zoom_area", "zoom_in", "zoom_out", "zoom_home", "sel_single_feat", "sel_multi_feat",
                "display_layer", "work_layer", "affected_layer"}
_ACTIVITY_SECONDS = 300


def _stamp(match, instance):
    header = _HEADER.match(match[0])
    if not header or int(header[6]) != instance.pid or header[7] != instance.session.partition("@")[0]:
        raise ValueError("日志不属于当前会话")
    day, month, year, clock, ms = header.groups()[:5]
    return datetime(int(year), _MONTHS.index(month) + 1, int(day), int(clock[:2]),
                    int(clock[2:4]), int(clock[4:]), int(ms) * 1000).timestamp()


def _groups(text, instance):
    """只认 open_entity 的后续切组回执。默认组、单独的 set_group 和上次操作都不能分配页面。"""
    groups = {}
    pending = observed_group = None
    born = instance.created / 10_000_000 - 11644473600
    if not text.endswith("\n"):
        return None
    for match in _COMMAND.finditer(text):
        if match.start() and text[match.start() - 1] != "\n":
            continue
        parsed = _parse_command_body(match[1])
        if not parsed:
            return None
        action, source, params = parsed
        if action not in ("open_entity", "set_group", "editor_page_close", "close_job") and pending is None:
            continue
        if _stamp(match, instance) < born:
            continue
        if pending is not None:
            if (action in ("units", "zoom_home", "zoom_area", "display_layer", "work_layer")
                    and source >= 0 and observed_group in (None, str(source))):
                observed_group = str(source)
                continue
            group = params.get("group", "")
            if (action != "set_group" or not re.fullmatch(r"0|[1-9][0-9]*", group)
                    or observed_group not in (None, group)):
                return None
            if group in groups and groups[group] != pending:
                return None
            groups[group] = pending
            pending = observed_group = None
        elif action == "open_entity" and params.get("type") == "step":
            pending = params["job"], params["name"]
        elif action == "editor_page_close":
            if source < 0:
                return None
            groups.pop(str(source), None)
        elif action == "close_job":
            groups = {key: page for key, page in groups.items() if page[0] != params["job"]}
    if pending or len(set(groups.values())) != len(groups):
        return None
    return groups


def _recent_group(text, instance):
    """轮转丢失开页命令时，组号必须来自近期编辑动作，查询和单独切组不能充当活动。"""
    group = None
    in_script = False
    for event in _COMMAND.finditer(text):
        parsed = _parse_command_body(event[1])
        if not parsed:
            return None
        name, source, params = parsed
        if name in ("open_entity", "editor_page_close", "close_job"):
            group = None
        elif name == "script_run":
            # 先前已核实的同组查询不应强制再选一次，也不能把脚本内操作当成用户输入。
            if source < 0 or str(source) != group:
                group = None
            in_script = True
        elif name == "origin_on" and source == -1:
            in_script = False
        elif name == "set_group" and params["group"] != group:
            group = None
        elif not in_script and name in _INTERACTIVE:
            when = _stamp(event, instance)
            group = None
            if (source >= 0 and 0 <= time.time() - when <= _ACTIVITY_SECONDS
                    and when >= instance.created / 10_000_000 - 11644473600):
                group = str(source)
    return None if in_script else group


def _current_group(gateway, directory, cursor, text, instance):
    group = _recent_group(text, instance)
    if group is None:
        return None
    with tempfile.TemporaryDirectory(dir=directory, prefix="active_") as folder:
        path = Path(folder) / "live.conf"
        command = f"display_get_conf,file={path.as_posix()}"
        reply = gateway._run(instance.session, "COM " + command, timeout=5)
        if (reply.returncode or reply.stdout.strip() != "0" or reply.stderr.strip()
                or path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024):
            return None
        page = gateway._parse_editor(read_genesis_text(path, ENCODING))
        updated = _read_recent_genesis_log(cursor.path.parent, cursor=cursor)
        events = list(_COMMAND.finditer(updated))
        if (not events or events[-1][1].strip() != f"{command} ({group})"
                or _recent_group(updated, instance) != group or _groups(updated, instance) != {}):
            return None
        _stamp(events[-1], instance)
        return {group: page}


def _verified_group(gateway, instance, view, jobs, text):
    """默认组会在脚本退出时复位。只在原窗口且可追溯到本工作台的成功请求时沿用组号。"""
    if not gateway._verified_editor:
        return None
    binding, roster, page, request = gateway._verified_editor
    if (not binding or binding != gateway.editor_binding or binding[0] != instance or jobs != roster
            or view.host != page.host or view.editors != {page.window}):
        return None
    start = bound = verified = finished = False
    for event in _COMMAND.finditer(text):
        if not start:
            if not event[1].startswith("script_run,") or f"/{request} " not in event[1]:
                continue
            start = True
        else:
            parsed = _parse_command_body(event[1])
            if not parsed:
                return None
            name, source, params = parsed
            if name in ("script_run", "open_entity", "editor_page_close", "close_job"):
                return None
            if name == "set_group" and not finished:
                if params.get("group") != page.group:
                    return None
                bound = True
            elif name == "display_get_conf" and bound and not finished:
                if str(source) != page.group:
                    return None
                verified = True
            elif name == "origin_on" and source == -1:
                if not verified:
                    return None
                finished = True
            elif name in _INTERACTIVE and str(source) != page.group:
                return None
        if _stamp(event, instance) < instance.created / 10_000_000 - 11644473600:
            return None
    return {page.group: (page.job, page.step)} if finished else None


def identify_editor(instance, choices, gateway, directory, jobs):
    """展开窗口只有一个时才可用排除法。无法证明所有页面与窗口对应时返回手选。"""
    try:
        view = editor_windows(instance)
        if view is None or len(view.editors - view.iconic) != 1 or view.iconic != view.editor_icons:
            return None
        cursor = capture_genesis_log_cursor()
        if (not cursor.prefix or not cursor.prefix.endswith(f".{instance.pid}")
                or cursor.path is None or cursor.path.name != cursor.prefix):
            return None
        text = _read_recent_genesis_log(cursor.path.parent, cursor=cursor)
        groups = _groups(text, instance)
        if groups == {} and not view.iconic:
            groups = (_verified_group(gateway, instance, view, jobs, text)
                      or _current_group(gateway, directory, cursor, text, instance))
        if not groups or len(groups) != len(view.iconic) + 1:
            return None
        inventory = dict(choices)
        if any(step not in inventory.get(job, ()) for job, step in groups.values()):
            return None
        hidden = set(view.icon_pages)
        if len(hidden) != len(view.iconic) or not hidden.issubset(groups.values()):
            return None
        (group, (job, step)), = ((key, pair) for key, pair in groups.items() if pair not in hidden)
        if any(other == job for other, _ in hidden) or editor_windows(instance) != view:
            return None
        window, = view.editors - view.iconic
        return ActiveEditor(job, step, group, view.host, window)
    except (OSError, RuntimeError, ValueError, KeyError, OverflowError, subprocess.SubprocessError):
        return None
