"""应用日志按本地日期分文件。"""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime
from pathlib import Path


class _DailyLog(logging.Handler):
    def __init__(self, directory: Path):
        super().__init__()
        self.directory = directory
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        day = datetime.fromtimestamp(record.created).strftime("%Y%m%d")
        path = self.directory / f"xytd_cam_{day}.log"
        try:
            try:
                stream = path.open("a", encoding="utf-8")
            except FileNotFoundError:
                self.directory.mkdir(parents=True, exist_ok=True)
                stream = path.open("a", encoding="utf-8")
            with stream:
                stream.write(self.format(record) + "\n")
        except (OSError, UnicodeError):
            self.handleError(record)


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
