"""Genesis log."""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import os
import re
import shlex
import stat
import time
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Tuple, Union, cast

if TYPE_CHECKING:
    from .diagnostic_trace import GenesisLogCursor
    from .genesis_transport import Info


_GENESIS_LOG_PREFIX_RE = re.compile(r"^(log-genflex[^.]*\.\d+)(?:\.\d{8}\.\d{4})?$")
_NON_INTERACTIVE_COMMANDS = frozenset({
    "display_get_conf", "info", "get_units", "units", "script_run", "open_entity",
    "set_group", "editor_page_close", "close_job", "get_select_count", "delete_unused_sym", "vof", "von",
    "list_open_jobs", "origin_on", "origin_off", "disp_on", "disp_off",
})


def _dedupe_log_dirs(candidates: Sequence[str], seen: Optional[set] = None) -> Tuple[Path, ...]:
    if seen is None:
        seen = set()
    dirs: List[Path] = []
    for candidate in candidates:
        text = (candidate or "").strip()
        if not text:
            continue
        key = os.path.normcase(os.path.normpath(text))
        if key in seen:
            continue
        seen.add(key)
        dirs.append(Path(text))
    return tuple(dirs)


def _genesis_log_dir_tiers() -> Tuple[Tuple[Path, ...], Tuple[Path, ...]]:
    """返回 (首选层目录, 回退层目录)，两层之间已规范化去重。"""
    env_dir = (os.environ.get("XYTD_GENESIS_LOG_DIR") or "").strip()
    if env_dir:
        return (Path(env_dir),), ()
    seen: set = set()
    primary = _dedupe_log_dirs(
        (os.environ.get("GENESIS_TMP") or "", "C:/tmp"),
        seen,
    )
    fallback = _dedupe_log_dirs(
        (os.environ.get("TMP") or "", os.environ.get("TEMP") or ""),
        seen,
    )
    return primary, fallback


def _default_genesis_log_dirs() -> Tuple[Path, ...]:
    primary, fallback = _genesis_log_dir_tiers()
    return primary + fallback


def _genesis_log_prefix(name: str) -> Optional[str]:
    match = _GENESIS_LOG_PREFIX_RE.match(name)
    return match.group(1) if match else None


_LOG_CACHE: dict[
    tuple[str, float, str | None], tuple[int, list[tuple[str, tuple[int, int]]], str, float]
] = {}
_ACTIVE_LOG_HINT: ContextVar[Optional[Union[Path, GenesisLogCursor]]] = ContextVar("genesis_log_hint", default=None)


def set_active_genesis_log_hint(path: Optional[Union[Path, GenesisLogCursor]]) -> Token:
    return _ACTIVE_LOG_HINT.set(path)


def reset_active_genesis_log_hint(token: Token) -> None:
    _ACTIVE_LOG_HINT.reset(token)


def _log_signature(path):
    stat_result = os.stat(path)
    return stat_result.st_mtime_ns, stat_result.st_size


def _read_log_tail(path: Union[str, Path], size: int) -> Optional[str]:
    if not size:
        return ""
    try:
        with open(path, "rb") as handle:
            handle.seek(max(0, size - 262144))
            data = handle.read(262144)
    except OSError:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin1")


def _join_log_tails(chunks: Sequence[str]) -> str:
    # 归档末行可能没有换行符。新文件以独立命令开头时，不能拼入上一条命令的参数。
    if (len(chunks) == 2 and chunks[0] and not chunks[0].endswith(("\r", "\n"))
            and chunks[1].startswith("***********COMMAND")):
        return "\n".join(chunks)
    return "".join(chunks)


@lru_cache(maxsize=3)
def _instance_chunk(path: Path, signature: tuple[int, int, int]) -> str:
    # 归档内容不再随当前脚本追加而反复读盘。签名含文件标识，覆盖同名轮转。
    with path.open("rb") as stream:
        data = stream.read(signature[2])
        if len(data) != signature[2] or os.fstat(stream.fileno()).st_ino != signature[1]:
            raise OSError("Genesis 日志正在轮转")
    return data.decode("latin1")


def read_instance_log(instance) -> str:
    """同一目录、同一 PID 前缀的最近两段归档和当前日志，保留跨文件的脚本边界。"""
    for tier in _genesis_log_dir_tiers():
        batches: dict[tuple[Path, str], list[tuple[int, str]]] = {}
        for directory in tier:
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        prefix = _genesis_log_prefix(entry.name)
                        if not prefix or not prefix.endswith(f".{instance.pid}"):
                            continue
                        try:
                            if entry.is_file(follow_symlinks=False):
                                stamp = entry.stat().st_mtime_ns
                                batches.setdefault((directory, prefix), []).append((stamp, entry.name))
                        except OSError:
                            continue
            except OSError:
                continue
        for (directory, prefix), files in sorted(batches.items(), key=lambda item: max(item[1]), reverse=True):
            archives = sorted(name for _, name in files if name != prefix)[-2:]
            active = [name for _, name in files if name == prefix]
            text = ""
            try:
                for name in archives + active:
                    path = directory / name
                    st = path.stat()
                    chunk = _instance_chunk(path, (st.st_mtime_ns, st.st_ino, st.st_size))
                    text = _join_log_tails((text, chunk))
            except OSError:
                continue
            if any(_belongs(event, instance) for event in _COMMAND.finditer(text)):
                return text
    return ""


def _read_previous_tail(previous: Optional[Path], current: Path, mtime_ns: int) -> str:
    if (previous is None or previous.parent != current.parent or previous == current
            or _genesis_log_prefix(previous.name) != _genesis_log_prefix(current.name)):
        return ""
    try:
        prior = os.stat(previous)
    except OSError:
        return ""
    if not stat.S_ISREG(prior.st_mode) or prior.st_mtime_ns > mtime_ns:
        return ""
    return _read_log_tail(previous, prior.st_size) or ""


def _read_hinted_log(path: Path, cursor: Optional[GenesisLogCursor], max_age_sec: float) -> Optional[str]:
    try:
        # 在重命名和重建之间捕获的游标可能只记录了归档。
        if cursor and cursor.prefix and path.name != cursor.prefix and path.with_name(cursor.prefix).is_file():
            return None
        st = os.stat(path)
        if cursor and cursor.directory_mtime_ns and st.st_mtime_ns != cursor.mtime_ns:
            # 原地截短后如果又写回更多内容，文件标识和大小都无法单独发现新归档。
            if path.parent.stat().st_mtime_ns != cursor.directory_mtime_ns:
                return None
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    if not st.st_size or time.time() - st.st_mtime > max_age_sec:
        return ""
    if cursor is not None:
        # 同一路径可能已经指向新日志，甚至比旧文件更长。只在轮转或截短时重选同进程两段。
        if cursor.file_id:
            replaced = cursor.file_id != st.st_ino
        else:
            replaced = st.st_mtime_ns != cursor.mtime_ns
        if replaced or st.st_size < cursor.size:
            return None
    tail = _read_log_tail(path, st.st_size)
    previous = cursor.previous_path if cursor else None
    if tail and previous is not None:
        return _join_log_tails((_read_previous_tail(previous, path, st.st_mtime_ns), tail))
    return tail


def _read_recent_genesis_log(
    log_dir: Path,
    max_age_sec: float = 86400.0,
    *,
    hint_path: Optional[Union[str, Path]] = None,
    cursor: Optional[GenesisLogCursor] = None,
) -> str:
    """发现最新活跃 Genesis 日志，取其同进程前缀至多 2 个文件截尾拼接。"""
    if log_dir is None:
        return ""
    hint = hint_path if hint_path is not None else cursor
    if hint is None:
        hint = _ACTIVE_LOG_HINT.get()
    resolved_hint: Path | None
    if isinstance(hint, (str, os.PathLike)):
        resolved_hint, cursor = Path(hint), None
    else:
        resolved_hint, cursor = getattr(hint, "path", None), hint
    required_prefix = None
    if (resolved_hint is not None and os.path.normcase(os.path.abspath(resolved_hint.parent))
            == os.path.normcase(os.path.abspath(log_dir))):
        required_prefix = _genesis_log_prefix(resolved_hint.name)
        if required_prefix is not None:
            text = _read_hinted_log(resolved_hint, cursor, max_age_sec)
            if text is not None:
                return text
    entries = []
    try:
        key = os.path.normcase(os.path.abspath(str(log_dir))), max_age_sec, required_prefix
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
                if required_prefix is not None and _genesis_log_prefix(entry.name) != required_prefix:
                    continue
                try:
                    if entry.is_file():
                        st = entry.stat()
                        entries.append((entry, st.st_mtime_ns, st.st_size))
                except OSError:
                    continue
    except OSError:
        return ""
    if not entries:
        return ""

    latest = max(entries, key=lambda item: item[1])
    if time.time() - latest[1] / 1e9 > max_age_sec:
        return ""
    prefix = _genesis_log_prefix(latest[0].name)
    if prefix is None:
        return ""
    # 时间相同时按归档日期排列，无日期后缀的活动文件始终排在最后。
    selected = sorted(
        (item for item in entries if _genesis_log_prefix(item[0].name) == prefix),
        key=lambda item: (item[1], item[0].name == prefix, item[0].name),
    )[-2:]
    latest = selected[-1]
    # 最新文件为空时只缓存其签名，不回读上一段日志。
    if not latest[2]:
        selected = [latest]
    chunks: List[str] = []
    for path, _, size in selected:
        chunk = _read_log_tail(path.path, size)
        if chunk is not None:
            chunks.append(chunk)
    text = _join_log_tails(chunks)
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
    words: list[str] = []
    end = 0
    for match in _WORD.finditer(value):
        gap = value[end:match.start()]
        if (words and not gap) or gap.strip():
            return shlex.split(value)
        words.append(match[cast(int, match.lastindex)])
        end = match.end()
    return shlex.split(value) if value[end:].strip() else words


_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_HEADER = re.compile(r"\*+COMMAND\s+(\d\d)([A-Za-z]{3})(\d{4})\.(\d{6})\.(\d{3})\s+GFX\s+(\d+)\s+(\d+)\s")
Page = tuple[str, str]


def _belongs(event, instance) -> bool:
    header = _HEADER.match(event[0])
    if not header or header[6] != str(instance.pid) or header[7] != instance.session.partition("@")[0]:
        return False
    day, month, year, clock, ms = header.groups()[:5]
    try:
        stamp = datetime(int(year), _MONTHS.index(month) + 1, int(day), int(clock[:2]),
                         int(clock[2:4]), int(clock[4:]), int(ms) * 1000).timestamp()
    except (ValueError, OverflowError, OSError):
        return False
    return stamp >= instance.created / 10_000_000 - 11644473600


@dataclass(frozen=True)
class GroupTimeline:
    # 按最新活动优先排列。active 也可指向尚未确认组号的新页。
    groups: tuple[tuple[str, Page], ...]
    active: Page | None
    closed: frozenset[Page]


def _key(page: Page) -> Page:
    return page[0].casefold(), page[1].casefold()


@lru_cache(maxsize=2)
def parse_group_timeline(text: str, instance=None) -> GroupTimeline:
    """只从开页后回执绑定组，绝不使用 open_entity 自身的来源组号。"""
    # 字典按活动顺序插入，末项是最近操作的用户页。脚本页等用户交互后再加入。
    groups: dict[str, Page] = {}
    script_groups: dict[str, Page] = {}
    closed: set[Page] = set()
    pending = active = script_pending = legacy_open = None
    in_script = resetting = False

    def find(mapping, page):
        return next((g for g, p in mapping.items() if _key(p) == _key(page)), None)

    def touch(group):
        nonlocal active
        if group in groups:
            active = groups[group] = groups.pop(group)

    for event in _COMMAND.finditer(text):
        if event.start() and text[event.start() - 1] not in "\r\n":
            continue
        if instance is not None and not _belongs(event, instance):
            continue
        parsed = _parse_command_body(event[1])
        if not parsed:
            continue
        name, source, params = parsed
        group = params.get("group", "") if name == "set_group" else str(source)
        if name == "set_group" and not re.fullmatch(r"0|[1-9][0-9]*", group):
            continue
        if name == "script_run":
            in_script, script_pending, legacy_open = True, None, None
            continue
        if name == "open_entity":
            if params.get("type", "").casefold() != "step" or not params.get("job") or not params.get("name"):
                continue
            page = params["job"], params["name"]
            if in_script:
                script_pending = page
                if instance is None and not groups:
                    legacy_open = page
            else:
                resetting = False
                closed.discard(_key(page))
                script_groups.pop(find(script_groups, page), None)
                touch(find(groups, page))
                pending = active = page
            continue
        if in_script and name != "editor_page_close":
            if name == "origin_on" and event[1].rstrip().endswith("(-1)"):
                in_script, resetting, script_pending, legacy_open = False, True, None, None
            elif name == "set_group" and script_pending:
                script_groups.pop(find(script_groups, script_pending), None)
                script_groups[group] = script_pending
                script_pending = None
            continue
        if name == "editor_page_close":
            gone = groups.pop(group, None), script_groups.pop(group, None)
            closed.update(_key(page) for page in gone if page)
            if pending and _key(pending) in closed:
                pending = None
            if in_script:
                if script_pending and (not any(gone) or _key(script_pending) in closed):
                    script_pending = legacy_open = None
                if legacy_open and _key(legacy_open) in closed:
                    legacy_open = None
            if not in_script and pending and not any(gone):
                active = groups.get(find(groups, pending))
                pending = None
            elif active and _key(active) in closed:
                active = next(reversed(groups.values()), None)
            continue
        if name == "close_job":
            job = params.get("job", "").casefold()
            for mapping in (groups, script_groups):
                for gid, page in list(mapping.items()):
                    if page[0].casefold() == job:
                        closed.add(_key(mapping.pop(gid)))
            if pending and pending[0].casefold() == job:
                pending = None
            if active and active[0].casefold() == job:
                active = next(reversed(groups.values()), None)
            continue
        if name in ("display_get_conf", "get_units") and source < 0:
            resetting = True
            continue
        if name == "set_group":
            if resetting:
                resetting = False
                continue
        elif source < 0 or (name != "units" and (name in _NON_INTERACTIVE_COMMANDS or name.startswith("get_"))):
            continue
        resetting = False
        if pending:
            if name not in ("set_group", "units") and group in groups and _key(groups[group]) != _key(pending):
                touch(group)
                continue
            page, pending = pending, None
            script_groups.pop(group, None)
            script_groups.pop(find(script_groups, page), None)
        elif name == "units":
            continue
        elif group not in groups and group in script_groups:
            page = script_groups.pop(group)
        else:
            touch(group)
            continue
        groups.pop(find(groups, page), None)
        closed.discard(_key(page))
        groups[group] = page
        touch(group)

    # 旧页名接口可能只读到脚本残段，所有旧组已关时沿用最后的开页证据。
    if legacy_open and not pending:
        active = legacy_open
    return GroupTimeline(tuple(reversed(groups.items())), active or pending, frozenset(closed))


def parse_active_step_from_log(text: str) -> Optional[Tuple[str, str]]:
    return parse_group_timeline(text).active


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
