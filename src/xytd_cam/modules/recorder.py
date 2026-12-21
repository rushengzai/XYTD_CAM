"""只读采集 Genesis 日志，整理需求说明与操作时间轴。"""

from __future__ import annotations

import ctypes
import os
import re
import time
import zipfile
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import count
from pathlib import Path
from typing import BinaryIO, Dict, Iterator, List, Optional, Sequence, Tuple

from xytd_cam.ui.contracts import (
    RecorderContext, RecorderExportRequest, RecorderExportResult, RecorderNote,
    RecorderSnapshot,
)

NOISE_COMMANDS = {
    "disp_on", "disp_off", "origin_on", "origin_off", "zoom_home", "zoom_area", "zoom_out", "zoom_in",
    "pan_center", "set_group", "display_get_conf", "redraw",
}
_LOG_DIRS = ("C:/tmp", "D:/tmp", "C:/genesis/tmp", "C:/genesis/share/tmp")
_MONTHS = {name: i for i, name in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_STAMP = re.compile(r"(\d{2})([A-Za-z]{3})(\d{4})\.(\d{2})(\d{2})(\d{2})\.(\d{3})")
_HEADER = re.compile(r"^\*{5,}([A-Za-z]+)\s+(\d{2}[A-Za-z]{3}\d{4}\.\d{6}\.\d{3})\s+\S+\s+(\d+)")
_ARCHIVE = re.compile(r"(?P<main>.+\.\d+)\.\d{8}\.\d{4}$", re.IGNORECASE)
_STATUS = re.compile(r"\s*\(-?\d+\)\s*$")
_PARAM = re.compile(r"(?:^|,)\s*(job|step|type|name)\s*=\s*([^,\s]+)", re.IGNORECASE)
_ANCHOR_SIZE = 256
_NO_COMMANDS = "未检测到新指令，请确认 Genesis 正在运行且日志目录正确。"


def _files(directory: Path) -> List[Path]:
    return [path for path in directory.glob("log-genflex*") if path.is_file()]


def detect_log_dir(extra_dirs: Sequence[Path] = ()) -> Tuple[str, int]:
    defaults = (os.getenv("GENESIS_TMP", ""), *extra_dirs, *_LOG_DIRS)
    first = None
    for raw in defaults:
        if not str(raw).strip():
            continue
        candidate = Path(str(raw).strip())
        try:
            if not candidate.is_dir():
                continue
            files = _files(candidate)
        except OSError:
            continue
        if files:
            return candidate.as_posix(), len(files)
        if first is None:
            first = candidate
    return (first.as_posix() if first is not None else _LOG_DIRS[0]), 0


def default_desktop_dir() -> str:
    home = Path.home()
    desktop = home / "Desktop"
    return (desktop if desktop.is_dir() else home).as_posix()


def _looks_like_genesis_install_dir(directory: Path) -> bool:
    try:
        return (
            directory.name.lower() == "genesis"
            or ((directory / "fw").is_dir() and (directory / "sys").is_dir())
            or any(child.name.lower().startswith("e") and (child / "misc" / "gateway.exe").is_file()
                   for child in directory.iterdir())
        )
    except OSError:
        return False


def inspect_log_dir(log_dir: str) -> Tuple[bool, str]:
    if log_dir.strip():
        directory = Path(log_dir.strip())
        try:
            if directory.is_dir():
                with os.scandir(directory) as paths:
                    count_logs = sum(item.name.lower().startswith("log-genflex") and item.is_file() for item in paths)
                location = directory.as_posix()
                if count_logs:
                    return True, f"已检测到 {count_logs} 份 Genesis 日志文件（{location}）"
                if _looks_like_genesis_install_dir(directory):
                    return True, f"未发现 log-genflex* 日志：此处疑似 Genesis 安装目录，日志通常在 C:/tmp（{location}）"
                return True, f"未发现 log-genflex* 日志，等待 Genesis 产生日志（通常为 C:/tmp，当前：{location}）"
        except OSError:
            return False, f"无法读取日志目录（{directory.as_posix()}）。"
    return False, "日志目录不存在，请选择有效路径（通常为 C:/tmp）。"


def parse_timestamp(text: str) -> datetime:
    match = _STAMP.fullmatch(text)
    if match is None or match[2].lower() not in _MONTHS:
        raise ValueError(f"无效的 Genesis 时间戳：{text}")
    day, month, year, hour, minute, second, millis = match.groups()
    return datetime(int(year), _MONTHS[month.lower()], int(day), int(hour), int(minute), int(second),
                    int(millis) * 1000)


def sanitize_filename(text: str) -> str:
    return "".join(char for char in text if char.isalnum() or char in "_-")[:40] or "未命名需求"


def _decode(data: bytes) -> str:
    for encoding in ("utf-8", "mbcs", "latin-1"):
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    raise AssertionError("latin-1 must decode any byte sequence")


def _open_shared(path: Path) -> BinaryIO:
    if os.name != "nt":
        return path.open("rb")
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    # 共享删除权限使 Genesis 可在读取期间重命名日志。
    handle = create(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(handle)
        raise
    return os.fdopen(fd, "rb")


def _anchor(stream: BinaryIO, offset: int) -> bytes:
    stream.seek(max(0, offset - _ANCHOR_SIZE))
    return stream.read(min(offset, _ANCHOR_SIZE))


def _identity(stat: os.stat_result) -> Optional[Tuple[int, int]]:
    return (stat.st_dev, stat.st_ino) if stat.st_ino else None


def _version(stat: os.stat_result) -> tuple:
    return _identity(stat), stat.st_size, stat.st_mtime_ns


@dataclass(frozen=True)
class _Command:
    dt: datetime
    pid: int
    line: str

    @property
    def name(self) -> str:
        return self.line.split(",", 1)[0].strip().lower()


@dataclass
class _Block:
    dt: datetime
    pid: Optional[int] = None
    lines: List[str] = field(default_factory=list)
    command_parts: List[str] = field(default_factory=list)
    seq: int = 0
    source_id: int = 0


@dataclass
class _Cursor:
    sequence: Iterator[int]
    offset: int = 0
    anchor: bytes = b""
    cutoff: Optional[datetime] = None
    pending: bytes = b""
    last_time: Optional[datetime] = None
    block: Optional[_Block] = None

    def consume(self, data: bytes, now: datetime, blocks: List[_Block], *, final: bool = False) -> None:
        lines = (self.pending + data).split(b"\n")
        self.pending = lines.pop()
        for line in lines:
            self._line(line + b"\n", now, blocks)
        if final and self.pending:
            self._line(self.pending, now, blocks)
            self.pending = b""

    def _begin_block(self, dt: datetime, pid: Optional[int], blocks: List[_Block]) -> _Block:
        block = _Block(dt, pid, seq=next(self.sequence), source_id=id(self))
        blocks.append(block)
        return block

    def _line(self, raw: bytes, now: datetime, blocks: List[_Block]) -> None:
        line = _decode(raw)
        if line.startswith("*****"):
            self.block = None
            pid = None
            header = _HEADER.match(line)
            if header:
                try:
                    self.last_time = parse_timestamp(header[2])
                except ValueError:
                    pass
                else:
                    if header[1] == "COMMAND":
                        pid = int(header[3])
            if self.cutoff is None or (self.last_time is not None and self.last_time >= self.cutoff):
                self.block = self._begin_block(self.last_time or now, pid, blocks)
                self.block.lines.append(line)
            return
        if self.block is None:
            if self.cutoff is not None:
                return
            self.block = self._begin_block(self.last_time or now, None, blocks)
        self.block.lines.append(line)
        if self.block.pid is not None:
            command = _STATUS.sub("", line.strip())
            if command:
                self.block.command_parts.append(command)


class _Capture:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.started = datetime.now()
        self.start_mono = time.monotonic()
        self._seq = count(1)
        self.blocks: List[_Block] = []
        self.notes: List[Tuple[datetime, RecorderNote]] = []
        self._paths: Dict[Path, Tuple[tuple, _Cursor]] = {}
        self._identities: Dict[Tuple[int, int], _Cursor] = {}
        self._initial_main: Dict[str, Tuple[int, bytes]] = {}
        self._cursors: List[_Cursor] = []
        for path in _files(directory):
            try:
                snapshot = path.stat()
            except FileNotFoundError:
                continue
            cursor = _Cursor(self._seq, offset=snapshot.st_size)
            if _ARCHIVE.fullmatch(path.name) is None:
                try:
                    with _open_shared(path) as stream:
                        actual = os.fstat(stream.fileno())
                        if _identity(actual) == _identity(snapshot) and actual.st_size >= cursor.offset:
                            cursor.anchor = _anchor(stream, cursor.offset)
                except OSError:
                    pass
                self._initial_main[path.name.casefold()] = (cursor.offset, cursor.anchor)
            self._remember(path, snapshot, cursor)
            self._cursors.append(cursor)

    @property
    def elapsed(self) -> int:
        return max(0, int(time.monotonic() - self.start_mono))

    def _remember(self, path: Path, stat: os.stat_result, cursor: _Cursor, *, changed: bool = False) -> None:
        key = _identity(stat)
        if key is not None:
            self._identities[key] = cursor
        # 若读取期间又写入了字节，下次必须重新打开。
        self._paths[path] = (() if changed else _version(stat), cursor)

    def _new_cursor(self, path: Path, stream: BinaryIO, size: int) -> _Cursor:
        archive = _ARCHIVE.fullmatch(path.name)
        baseline = self._initial_main.get(archive["main"].casefold()) if archive else None
        if baseline:
            offset, anchor = baseline
            if anchor and size >= offset and _anchor(stream, offset) == anchor:
                return _Cursor(self._seq, offset=offset, anchor=anchor)
        return _Cursor(self._seq, cutoff=self.started - timedelta(seconds=1))

    def collect(self, *, final: bool = False) -> List[_Command]:
        now = datetime.now()
        # 同一轮里先读归档，再读各进程的新主文件。
        for path in sorted(_files(self.directory), key=lambda item: (_ARCHIVE.fullmatch(item.name) is None, item.name)):
            try:
                previous = self._paths.get(path)
                if previous is not None and previous[0] == _version(path.stat()):
                    continue
                with _open_shared(path) as stream:
                    stat = os.fstat(stream.fileno())
                    key = _identity(stat)
                    cursor = self._identities.get(key) if key is not None else (previous[1] if previous else None)
                    if cursor is not None and (stat.st_size < cursor.offset or
                                               (cursor.anchor and _anchor(stream, cursor.offset) != cursor.anchor)):
                        cursor.consume(b"", now, self.blocks, final=True)
                        cursor = None
                    if cursor is None:
                        cursor = self._new_cursor(path, stream, stat.st_size)
                        self._cursors.append(cursor)
                    stream.seek(cursor.offset)
                    data = stream.read(stat.st_size - cursor.offset)
                    cursor.consume(data, now, self.blocks)
                    cursor.offset += len(data)
                    if data:
                        cursor.anchor = _anchor(stream, cursor.offset)
                    self._remember(path, stat, cursor, changed=cursor.offset != stat.st_size)
            except OSError:
                # 文件可能刚被滚动或仍短暂不可读，保留游标供下一轮使用。
                continue
        if final:
            for cursor in self._cursors:
                cursor.consume(b"", now, self.blocks, final=True)
        ordered = sorted(
            (block for block in self.blocks if block.pid is not None and block.command_parts),
            key=lambda block: (block.dt, block.seq),
        )
        first_source: Dict[_Command, int] = {}
        commands = []
        for block in ordered:
            command = _Command(block.dt, block.pid, " ".join(block.command_parts))
            if first_source.setdefault(command, block.source_id) == block.source_id:
                commands.append(command)
        return commands


def _metadata(entries: Sequence[_Command]) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    jobs, steps = {}, {}
    for entry in entries:
        params = {name.lower(): value for name, value in _PARAM.findall(entry.line)}
        if "job" in params:
            jobs[params["job"]] = None
        if "step" in params:
            steps[params["step"]] = None
        if entry.name == "open_entity" and params.get("type", "").lower() == "step" and "name" in params:
            steps[params["name"]] = None
    return tuple(jobs), tuple(steps)


def _duration(seconds: int) -> str:
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}"


def _markdown_cell(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def _documents(capture: _Capture, request: RecorderExportRequest, ended: datetime, elapsed: int,
               entries: Sequence[_Command], clean: Sequence[_Command], jobs: Tuple[str, ...],
               steps: Tuple[str, ...]) -> Dict[str, str]:
    name = request.feature_name.strip() or "未命名需求"
    title = " ".join(name.splitlines())
    overview = [
        f"# {title}", "", "## 录制信息", "",
        f"- 开始时间：{capture.started:%Y-%m-%d %H:%M:%S}",
        f"- 结束时间：{ended:%Y-%m-%d %H:%M:%S}",
        f"- 录制时长：{_duration(elapsed)}",
        f"- JOB：{', '.join(jobs) or '未识别'}",
        f"- STEP：{', '.join(steps) or '未识别'}",
        f"- 原始指令数：{len(entries)}", f"- 核心有效指令数：{len(clean)}",
        f"- 已折叠视图噪音数：{len(entries) - len(clean)}",
    ]
    if not entries:
        overview.extend(("", _NO_COMMANDS))
    overview.extend(("", "## 补充说明", "", request.description.strip() or "无补充说明。", "",
                     "## 时间轴备注", "", "| 录制时长 | 时间 | 备注 |", "| --- | --- | --- |"))
    timeline = [
        (entry.dt, f"[{entry.dt:%H:%M:%S}.{entry.dt.microsecond // 1000:03d}] {entry.line}") for entry in clean
    ]
    for stamp, note in capture.notes:
        overview.append(f"| {_duration(note.elapsed_seconds)} | {note.timestamp} | {_markdown_cell(note.text)} |")
        label = f">>> [备注 {_duration(note.elapsed_seconds)} | {note.timestamp}] "
        timeline.append((stamp, label + " ".join(note.text.splitlines())))
    if not capture.notes:
        overview.append("| — | — | 无备注 |")
    # 稳定排序保留同毫秒的指令顺序，并将同一时间点的备注排在指令后。
    cleaned = [line for _, line in sorted(timeline, key=lambda item: item[0])]
    if not clean:
        cleaned.insert(0, _NO_COMMANDS if not entries else "没有核心有效指令，采集到的指令均为视图噪音。")
    raw = "".join("".join(block.lines) for block in sorted(capture.blocks, key=lambda block: (block.dt, block.seq)))
    return {"需求说明.md": "\n".join(overview) + "\n",
            "commands_clean.txt": "\n".join(cleaned) + "\n", "raw_genesis.log": raw}


def _write_package(directory: Path, name: str, ended: datetime, docs: Dict[str, str]) -> Path:
    base = f"需求采集_{sanitize_filename(name)}_{ended:%Y%m%d_%H%M%S}"
    for index in count(1):
        path = directory / f"{base}{'' if index == 1 else f'_{index}'}.zip"
        try:
            stream = path.open("xb")
        except FileExistsError:
            continue
        try:
            with stream, zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for member, contents in docs.items():
                    archive.writestr(member, contents.encode("utf-8"))
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path
    raise AssertionError("unreachable")


@dataclass(frozen=True)
class _PendingExport:
    log_dir: Path
    name: str
    ended: datetime
    documents: Dict[str, str]
    command_count: int
    clean_count: int
    note_count: int
    jobs: Tuple[str, ...]
    steps: Tuple[str, ...]


class RecorderService:
    def __init__(self, extra_dirs: Sequence[Path] = ()) -> None:
        self._extra_dirs = extra_dirs
        self._capture: Optional[_Capture] = None
        self._pending: Optional[_PendingExport] = None

    def load_context(self) -> RecorderContext:
        directory, logs = detect_log_dir(self._extra_dirs)
        valid, message = self.inspect_log_dir(directory)
        return RecorderContext(directory, default_desktop_dir(), logs, valid, message)

    def inspect_log_dir(self, log_dir: str) -> Tuple[bool, str]:
        return inspect_log_dir(log_dir)

    def start_recording(self, log_dir: str) -> None:
        if self._pending is not None:
            raise RuntimeError("上一次录制尚未导出，请先重试打包或放弃。")
        if self._capture is not None:
            raise RuntimeError("已有录制正在进行。")
        valid, message = self.inspect_log_dir(log_dir)
        if not valid:
            raise ValueError(message)
        self._capture = _Capture(Path(log_dir.strip()).resolve())

    def poll_snapshot(self) -> RecorderSnapshot:
        capture = self._capture
        if capture is None:
            return RecorderSnapshot(False)
        entries = capture.collect()
        clean = [entry.line for entry in entries if entry.name not in NOISE_COMMANDS]
        jobs, _ = _metadata(entries)
        return RecorderSnapshot(True, capture.elapsed, len(entries), len(clean), len(capture.notes), jobs,
                                tuple(clean[-3:]))

    def add_note(self, text: str) -> RecorderNote:
        if self._capture is None:
            raise RuntimeError("请先开始录制。")
        text = text.strip()
        if not text:
            raise ValueError("备注不能为空。")
        now = datetime.now()
        note = RecorderNote(now.strftime("%H:%M:%S"), self._capture.elapsed, text)
        self._capture.notes.append((now, note))
        return note

    def stop_and_export(self, request: RecorderExportRequest) -> RecorderExportResult:
        capture = self._capture
        if capture is None and self._pending is None:
            return RecorderExportResult(False, message="请先开始录制。")
        try:
            if capture is not None:
                ended, elapsed = datetime.now(), capture.elapsed
                entries = capture.collect(final=True)
                clean = [entry for entry in entries if entry.name not in NOISE_COMMANDS]
                jobs, steps = _metadata(entries)
                docs = _documents(capture, request, ended, elapsed, entries, clean, jobs, steps)
                # 首次停止即固定末行、备注与时间，重试仅允许更换输出目录。
                self._pending = _PendingExport(capture.directory, request.feature_name, ended, docs,
                                               len(entries), len(clean), len(capture.notes), jobs, steps)
                self._capture = None
            pending = self._pending
            directory = Path(request.output_dir.strip() or default_desktop_dir()).resolve()
            protected = (pending.log_dir, *(Path(path).resolve() for path in ("C:/tmp", "C:/genesis")))
            if any(directory == path or path in directory.parents for path in protected):
                raise ValueError("导出目录不能位于 Genesis 日志目录或安装目录内。")
            directory.mkdir(parents=True, exist_ok=True)
            package = _write_package(directory, pending.name, pending.ended, pending.documents)
        except (OSError, RuntimeError, ValueError, zipfile.BadZipFile) as exc:
            return RecorderExportResult(False, message=f"导出需求采集包失败：{exc}")
        self._pending = None
        return RecorderExportResult(True, package.as_posix(), directory.as_posix(), pending.command_count,
                                    pending.clean_count, pending.note_count, pending.jobs, pending.steps,
                                    "采集完成。" if pending.command_count else _NO_COMMANDS)

    def cancel_recording(self) -> None:
        self._capture = None
        self._pending = None
