"""故障诊断中心 Phase 1 性能回归：SQLite 轻量化与 Dock 异步清理。"""

import logging
import os
import sqlite3
import threading
import time
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import patch

from xytd_cam import app_dock
from xytd_cam.core import diagnostics as diag
from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.ui.widgets.diagnostic_center import new_task
from tests.temp_paths import temp_dir


class DiagnosticPerfTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_dir())).resolve()
        stack.enter_context(patch.dict(os.environ, {
            "XYTD_LOG_DIR": str(self.root),
            "USERNAME": "private_user",
            "XYTD_DEV_SRC": "",
            "XYTD_THEME_PREFS_PATH": str(self.root / "prefs"),
        }))
        logger = logging.getLogger("xytd_cam")
        stack.enter_context(patch.object(logger, "handlers", []))
        stack.enter_context(patch.object(logger, "level", logging.NOTSET))
        setup_logging()

    def test_sqlite_wal_pragmas_ddl_cache_recreate_and_conditional_vacuum(self):
        db_path = self.root / "xytd_faults.sqlite3"
        sql_log = []
        real_connect = sqlite3.connect

        def tracing_connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            conn.set_trace_callback(sql_log.append)
            return conn

        with patch.object(sqlite3, "connect", side_effect=tracing_connect):
            first = diag.record(new_task(), "首次建库", "WAL 验证")
            self.assertTrue(first["saved"])
            self.assertTrue(any("CREATE TABLE" in s.upper() for s in sql_log))
            self.assertFalse(any("SECURE_DELETE" in s.upper() for s in sql_log))

            with diag._database() as db:
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
                self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 1)
                self.assertEqual(db.execute("PRAGMA secure_delete").fetchone()[0], 0)
                self.assertEqual(db.execute("PRAGMA auto_vacuum").fetchone()[0], 2)

            # 同路径连续连接不应重复执行 CREATE TABLE / CREATE INDEX
            sql_log.clear()
            self.assertEqual(len(diag.history()), 1)
            self.assertTrue(diag.record(new_task(), "二次写入", "跳过重复 DDL")["saved"])
            self.assertFalse(any("CREATE TABLE" in s.upper() for s in sql_log))
            self.assertFalse(any("CREATE INDEX" in s.upper() for s in sql_log))

            # 无过期记录时 prune_history 不应触发 incremental_vacuum
            sql_log.clear()
            diag.prune_history()
            self.assertTrue(any("DELETE FROM FAULTS" in s.upper() for s in sql_log))
            self.assertFalse(any("INCREMENTAL_VACUUM" in s.upper() for s in sql_log))

            # 有过期记录时 prune_history 应删除并触发 incremental_vacuum(64)
            sql_log.clear()
            with patch.object(time, "time", return_value=time.time() + 31 * 86400):
                diag.prune_history()
            self.assertEqual(diag.history(), [])
            self.assertTrue(any("INCREMENTAL_VACUUM(64)" in s.upper() for s in sql_log))

            # 删除数据库文件后重建必须自动建表
            for suffix in ("", "-wal", "-shm"):
                target = Path(str(db_path) + suffix)
                if target.exists():
                    target.unlink()
            sql_log.clear()
            rebuilt = diag.record(new_task(), "删库重建", "自动建表")
            self.assertTrue(rebuilt["saved"])
            self.assertTrue(any("CREATE TABLE" in s.upper() for s in sql_log))
            self.assertEqual(len(diag.history()), 1)

    def test_app_dock_schedules_async_prune_after_dock_window_init(self):
        order = []
        scheduled = []

        class FakeDockWindow:
            def __init__(self, service):
                order.append("dock_init")

            def setWindowTitle(self, title):
                pass

            def run(self):
                order.append("dock_run")
                return 0

        def fake_single_shot(delay_ms, callback):
            order.append(f"single_shot:{delay_ms}")
            scheduled.append((delay_ms, callback))

        done = threading.Event()
        called_threads = []

        def fake_prune():
            called_threads.append(threading.current_thread())
            done.set()
            raise RuntimeError("模拟后台清理异常")

        with patch.object(app_dock, "single_instance_guard", return_value=nullcontext(True)), \
                patch.object(app_dock, "setup_logging"), \
                patch.object(app_dock, "_install_excepthook"), \
                patch.object(app_dock, "DockService"), \
                patch.object(app_dock, "DockWindow", FakeDockWindow), \
                patch.object(app_dock.QTimer, "singleShot", side_effect=fake_single_shot), \
                patch.object(app_dock, "prune_history", side_effect=fake_prune):
            self.assertEqual(app_dock.main(), 0)
            self.assertEqual(order, ["dock_init", "single_shot:3000", "dock_run"])
            self.assertEqual(len(scheduled), 1)
            self.assertEqual(scheduled[0][0], 3000)
            self.assertFalse(done.is_set())
            # 触发延迟回调，验证在守护线程中执行且吞掉异常不外泄
            scheduled[0][1]()
            self.assertTrue(done.wait(timeout=3.0))
        self.assertEqual(len(called_threads), 1)
        self.assertTrue(called_threads[0].daemon)
        self.assertIsNot(called_threads[0], threading.current_thread())


if __name__ == "__main__":
    unittest.main()
