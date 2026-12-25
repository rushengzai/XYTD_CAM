"""应用日志按本地日期分文件。"""

from __future__ import annotations

import atexit
import logging
import os
import sys
import threading
import time
import weakref
from datetime import datetime
from pathlib import Path
from typing import Optional, TextIO

_STAT_CHECK_INTERVAL = 2.0
_ACTIVE_HANDLERS: weakref.WeakSet[_DailyLog] = weakref.WeakSet()


def _close_all_handlers() -> None:
    for handler in list(_ACTIVE_HANDLERS):
        try:
            handler.close()
        except Exception:
            pass


atexit.register(_close_all_handlers)


class _DailyLog(logging.Handler):
    def __init__(self, directory: Path):
        super().__init__()
        self.directory = directory
        self._io_lock = threading.RLock()
        self._current_day: Optional[str] = None
        self._stream: Optional[TextIO] = None
        self._current_path: Optional[Path] = None
        self._last_stat_check: float = 0.0
        self._cached_sec: Optional[int] = None
        self._cached_day: Optional[str] = None
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        _ACTIVE_HANDLERS.add(self)

    def _day_for_record(self, created: float) -> str:
        sec = int(created)
        if sec == self._cached_sec and self._cached_day is not None:
            return self._cached_day
        day = datetime.fromtimestamp(created).strftime("%Y%m%d")
        self._cached_sec = sec
        self._cached_day = day
        return day

    def _close_stream(self) -> None:
        stream = self._stream
        self._stream = None
        self._current_day = None
        self._current_path = None
        self._last_stat_check = 0.0
        if stream is not None:
            if not getattr(stream, "closed", False):
                try:
                    stream.flush()
                except (OSError, ValueError):
                    pass
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def _open_stream(self, day: str) -> TextIO:
        self._close_stream()
        path = self.directory / f"xytd_cam_{day}.log"
        try:
            stream = path.open("a", encoding="utf-8", buffering=1)
        except FileNotFoundError:
            self.directory.mkdir(parents=True, exist_ok=True)
            stream = path.open("a", encoding="utf-8", buffering=1)
        self._stream = stream
        self._current_day = day
        self._current_path = path
        self._last_stat_check = time.monotonic()
        return stream

    def _stream_stale(self) -> bool:
        stream = self._stream
        path = self._current_path
        if stream is None or path is None or getattr(stream, "closed", False):
            return True
        try:
            path_stat = os.stat(path)
        except OSError:
            return True
        try:
            fd = stream.fileno()
        except (AttributeError, OSError, ValueError):
            return False
        try:
            fd_stat = os.fstat(fd)
        except OSError:
            return True
        return path_stat.st_ino != fd_stat.st_ino or path_stat.st_dev != fd_stat.st_dev

    def emit(self, record: logging.LogRecord) -> None:
        day = self._day_for_record(record.created)
        need_flush = record.levelno >= logging.WARNING or record.name == "xytd_cam.rpc_trace"
        try:
            line = self.format(record) + "\n"
            with self._io_lock:
                stream = self._stream
                if stream is None or self._current_day != day:
                    stream = self._open_stream(day)
                else:
                    now = time.monotonic()
                    if now - self._last_stat_check >= _STAT_CHECK_INTERVAL:
                        self._last_stat_check = now
                        if self._stream_stale():
                            stream = self._open_stream(day)
                try:
                    stream.write(line)
                    if need_flush:
                        stream.flush()
                except OSError:
                    self._close_stream()
                    self.directory.mkdir(parents=True, exist_ok=True)
                    stream = self._open_stream(day)
                    stream.write(line)
                    if need_flush:
                        stream.flush()
        except (OSError, UnicodeError):
            self.handleError(record)

    def flush(self) -> None:
        with self._io_lock:
            stream = self._stream
            if stream is not None and not getattr(stream, "closed", False):
                try:
                    stream.flush()
                except OSError:
                    pass

    def close(self) -> None:
        with self._io_lock:
            self._close_stream()
        super().close()

    def __del__(self) -> None:
        try:
            self._close_stream()
        except Exception:
            pass


def log_directory() -> Path:
    root = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[3])
    return Path(os.environ.get("XYTD_LOG_DIR") or root / "logs")


def active_log_directory():
    return next((h.directory for h in logging.getLogger("xytd_cam").handlers if isinstance(h, _DailyLog)), None)


def resolve_log_dir() -> str:
    return str(active_log_directory() or log_directory())


def setup_logging() -> None:
    directory = log_directory()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        # 只读安装目录不能阻止启动或改变 RPC 的执行结果，写日志时仍会尝试重建。
        pass
    logger = logging.getLogger("xytd_cam")
    logger.setLevel(logging.INFO)
    for handler in logger.handlers[:]:
        if isinstance(handler, _DailyLog):
            logger.removeHandler(handler)
            handler.close()
    logger.addHandler(_DailyLog(directory))
