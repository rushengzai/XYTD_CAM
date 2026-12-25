import gc
import logging
import shutil
import tempfile
import time
import unittest
import weakref
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.logging_utils import _DailyLog, _close_all_handlers


def _make_record(
    message: str,
    *,
    level: int = logging.INFO,
    name: str = "xytd_cam.core.test",
    created: float = None,
) -> logging.LogRecord:
    record = logging.LogRecord(name, level, "test_logging_utils.py", 1, message, (), None)
    if created is not None:
        record.created = created
    return record


class _FlushSpyStream:
    def __init__(self, inner):
        self._inner = inner
        self.flush_calls = 0

    @property
    def closed(self) -> bool:
        return self._inner.closed

    def write(self, data: str) -> int:
        return self._inner.write(data)

    def flush(self) -> None:
        self.flush_calls += 1
        self._inner.flush()

    def close(self) -> None:
        self._inner.close()

    def fileno(self) -> int:
        return self._inner.fileno()


class _FailOnceStream:
    def __init__(self, inner, on_fail):
        self._inner = inner
        self._on_fail = on_fail
        self.closed_called = False

    @property
    def closed(self) -> bool:
        return self._inner.closed

    def write(self, data: str) -> int:
        self._on_fail()
        raise OSError("simulated broken handle")

    def flush(self) -> None:
        self._inner.flush()

    def close(self) -> None:
        self.closed_called = True
        self._inner.close()


class DailyLogTests(unittest.TestCase):
    def test_reuses_persistent_handle_for_500_writes_under_10ms(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp) / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            handler = _DailyLog(log_dir)
            base_ts = datetime(2026, 5, 10, 12, 0, 0).timestamp()
            records = [_make_record(f"line-{i}", created=base_ts) for i in range(500)]
            open_calls = 0
            real_open = Path.open

            def counting_open(path_self, *args, **kwargs):
                nonlocal open_calls
                open_calls += 1
                return real_open(path_self, *args, **kwargs)

            try:
                with patch.object(Path, "open", counting_open):
                    start = time.perf_counter()
                    for record in records:
                        handler.emit(record)
                    elapsed_ms = (time.perf_counter() - start) * 1000.0
            finally:
                handler.close()

            self.assertEqual(open_calls, 1)
            self.assertLess(elapsed_ms, 10.0, f"500 条日志耗时 {elapsed_ms:.2f}ms 超过 10ms")
            lines = (log_dir / "xytd_cam_20260510.log").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 500)
            self.assertIn("line-0", lines[0])
            self.assertIn("line-499", lines[-1])

    def test_recreates_deleted_directory_on_stat_interval_and_skips_frequent_stat(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            log_dir = root / "logs"
            detached_file = root / "detached.log"
            handler = _DailyLog(log_dir)
            ts = datetime(2026, 5, 10, 12, 0, 0).timestamp()
            clock = [100.0]

            try:
                with patch("xytd_cam.core.logging_utils.time.monotonic", side_effect=lambda: clock[0]):
                    handler.emit(_make_record("first", created=ts))
                    with patch("xytd_cam.core.logging_utils.os.stat", side_effect=AssertionError("2s 内不应 stat")):
                        clock[0] = 101.5
                        handler.emit(_make_record("within-window", created=ts))

                    # 释放原路径句柄以便在 Windows 上真实删除整个日志目录，同时保持 _stream 处于已打开态。
                    real_stream = handler._stream
                    self.assertIsNotNone(real_stream)
                    real_stream.close()
                    detached_stream = detached_file.open("a", encoding="utf-8", buffering=1)
                    handler._stream = detached_stream
                    shutil.rmtree(log_dir)
                    self.assertFalse(log_dir.exists())

                    clock[0] = 102.5
                    handler.emit(_make_record("after-delete", created=ts))
                    self.assertTrue(detached_stream.closed)
            finally:
                handler.close()

            rebuilt = log_dir / "xytd_cam_20260510.log"
            self.assertTrue(rebuilt.is_file())
            self.assertIn("after-delete", rebuilt.read_text(encoding="utf-8"))

    def test_recovers_from_write_oserror_by_rebuilding_directory_and_replaying(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp) / "logs"
            handler = _DailyLog(log_dir)
            ts = datetime(2026, 5, 10, 12, 0, 0).timestamp()

            try:
                handler.emit(_make_record("before-error", created=ts))
                original_stream = handler._stream
                self.assertIsNotNone(original_stream)

                def remove_log_dir():
                    original_stream.close()
                    shutil.rmtree(log_dir)

                failing_stream = _FailOnceStream(original_stream, remove_log_dir)
                handler._stream = failing_stream

                handler.emit(_make_record("replayed-after-oserror", created=ts))
                self.assertTrue(failing_stream.closed_called)
            finally:
                handler.close()

            rebuilt = log_dir / "xytd_cam_20260510.log"
            self.assertTrue(rebuilt.is_file())
            self.assertIn("replayed-after-oserror", rebuilt.read_text(encoding="utf-8"))

    def test_switches_file_and_closes_old_stream_across_days(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp) / "logs"
            handler = _DailyLog(log_dir)
            day1_ts = datetime(2026, 5, 10, 23, 59, 59).timestamp()
            day2_ts = datetime(2026, 5, 11, 0, 0, 1).timestamp()

            try:
                handler.emit(_make_record("day1-msg", created=day1_ts))
                day1_stream = handler._stream
                self.assertIsNotNone(day1_stream)
                self.assertFalse(day1_stream.closed)

                handler.emit(_make_record("day2-msg", created=day2_ts))
                self.assertTrue(day1_stream.closed)
                self.assertIsNot(handler._stream, day1_stream)
                self.assertEqual(handler._current_day, "20260511")
            finally:
                handler.close()

            day1_text = (log_dir / "xytd_cam_20260510.log").read_text(encoding="utf-8")
            day2_text = (log_dir / "xytd_cam_20260511.log").read_text(encoding="utf-8")
            self.assertIn("day1-msg", day1_text)
            self.assertNotIn("day2-msg", day1_text)
            self.assertIn("day2-msg", day2_text)
            self.assertNotIn("day1-msg", day2_text)

    def test_flushes_only_warning_and_rpc_trace_while_info_flushes_on_close(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp) / "logs"
            handler = _DailyLog(log_dir)
            ts = datetime(2026, 5, 10, 12, 0, 0).timestamp()
            spy_streams = []
            real_open = Path.open

            def wrapped_open(path_self, *args, **kwargs):
                spy = _FlushSpyStream(real_open(path_self, *args, **kwargs))
                spy_streams.append(spy)
                return spy

            try:
                with patch.object(Path, "open", wrapped_open):
                    handler.emit(_make_record("info-1", level=logging.INFO, created=ts))
                    self.assertEqual(len(spy_streams), 1)
                    spy = spy_streams[0]
                    self.assertEqual(spy.flush_calls, 0)

                    handler.emit(_make_record("warn-1", level=logging.WARNING, created=ts))
                    self.assertEqual(spy.flush_calls, 1)

                    handler.emit(_make_record("trace-1", level=logging.INFO, name="xytd_cam.rpc_trace", created=ts))
                    self.assertEqual(spy.flush_calls, 2)

                    handler.emit(_make_record("info-2", level=logging.INFO, created=ts))
                    self.assertEqual(spy.flush_calls, 2)
            finally:
                handler.close()

            self.assertTrue(spy.closed)
            self.assertEqual(spy.flush_calls, 3)
            text = (log_dir / "xytd_cam_20260510.log").read_text(encoding="utf-8")
            for item in ("info-1", "warn-1", "trace-1", "info-2"):
                self.assertIn(item, text)

    def test_atexit_weakref_closes_active_handler_without_blocking_gc(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp) / "logs"
            ts = datetime(2026, 5, 10, 12, 0, 0).timestamp()

            handler = _DailyLog(log_dir)
            ref = weakref.ref(handler)
            handler.emit(_make_record("atexit-msg", created=ts))
            stream = handler._stream
            self.assertIsNotNone(stream)
            self.assertFalse(stream.closed)

            _close_all_handlers()
            self.assertTrue(stream.closed)

            del handler
            gc.collect()
            self.assertIsNone(ref())


if __name__ == "__main__":
    unittest.main()
