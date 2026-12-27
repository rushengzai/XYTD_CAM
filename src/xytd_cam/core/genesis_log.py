"""Genesis log."""

from __future__ import annotations

from contextvars import ContextVar, Token
from functools import lru_cache
import os
import re
import shlex
import stat
import time
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Tuple, Union

from .genesis_transport import Info

if TYPE_CHECKING:
    from .diagnostic_snapshot import GenesisLogCursor


_GENESIS_LOG_PREFIX_RE = re.compile(r"^(log-genflex[^.]+\.\d+)(?:\.\d{8}\.\d{4})?$")
_NON_INTERACTIVE_COMMANDS = frozenset({
    "display_get_conf", "info", "get_units", "units", "script_run", "open_entity",
    "set_group", "editor_page_close", "close_job", "get_select_count", "delete_unused_sym", "vof", "von",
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


_LOG_CACHE = {}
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
                if pending_opened is not None:
                    # 重开已有页后可能尚未 set_group 就关页。发起 open_entity 的组号不能用作目标。
                    pending_key = tuple(part.casefold() for part in pending_opened)
                    if closed_pair and tuple(part.casefold() for part in closed_pair) == pending_key:
                        if last_active == pending_opened:
                            last_active = closed_pair
                        pending_opened = None
                    elif closed_pair is None:
                        # 未知组可能属于待绑定页，也可能无关。保留已知组，不猜测回到了哪一页。
                        if last_active == pending_opened:
                            last_active = next((pair for pair in open_groups.values()
                                                if tuple(p.casefold() for p in pair) == pending_key), None)
                        pending_opened = None
                if closed_pair is not None and last_active == closed_pair:
                    last_active = pending_opened or next(reversed(open_groups.values()), None)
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
