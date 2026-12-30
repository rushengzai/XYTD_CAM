from __future__ import annotations

import os
import shutil
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from xytd_cam.modules import recorder
from xytd_cam.modules.recorder import RecorderService, parse_timestamp, sanitize_filename
from xytd_cam.contracts import RecorderExportRequest, RecorderSnapshot
from tests.temp_paths import temp_dir


def log_entry(line, second=0, millis=600, *, pid=7344, kind="COMMAND", stamp=None):
    stamp = stamp or f"07Dec2026.1540{second:02d}.{millis:03d}"
    return (f"***********{kind}    {stamp} GFX {pid} 1 e105 Windows\r\n"
            f"{line} (-1)\r\n").encode("utf-8")


class _Clock(datetime):
    current = datetime(2026, 12, 7, 15, 40, 0, 500000)

    @classmethod
    def now(cls):
        return cls.current


class RecorderTests(unittest.TestCase):
    def test_frozen_preview_reports_missing_service_without_traceback(self):
        from xytd_cam import app_recorder

        with (
            patch.object(app_recorder.sys, "frozen", True, create=True),
            patch.object(app_recorder, "single_instance_guard") as guard,
            patch.object(app_recorder, "show_error_dialog") as report,
            patch.object(app_recorder.logging, "getLogger") as logger,
            patch.dict(app_recorder.sys.modules, {"xytd_cam.ui.previews.preview": None}),
        ):
            guard.return_value.__enter__.return_value = True
            self.assertEqual(app_recorder.main(["--preview"]), 1)
        report.assert_called_once_with("离线预览不可用", "当前生产版本不包含离线预览模块，请在源码环境运行预览。")
        logger.return_value.exception.assert_not_called()

    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.output = self.root / "exports"
        self.main = self.logs / "log-genflex186a1.7344"
        _Clock.current = datetime(2026, 12, 7, 15, 40, 0, 500000)
        self.addCleanup(patch.stopall)
        patch.object(recorder, "datetime", _Clock).start()
        patch.object(recorder, "_LOG_DIRS", (str(self.logs),)).start()
        patch.dict(os.environ, {"GENESIS_TMP": str(self.logs)}).start()
        self.service = RecorderService()

    def append(self, data, path=None):
        with (path or self.main).open("ab") as stream:
            stream.write(data)

    def start(self):
        self.service.start_recording(str(self.logs))

    def export(self, name="封边需求", description="", output=None):
        request = RecorderExportRequest(name, description, str(output or self.output), str(self.logs))
        result = self.service.stop_and_export(request)
        self.assertTrue(result.ok, result.message)
        with zipfile.ZipFile(result.zip_path) as package:
            self.assertEqual(set(package.namelist()), {"需求说明.md", "commands_clean.txt", "raw_genesis.log"})
            members = {item: package.read(item).decode("utf-8") for item in package.namelist()}
        return result, members

    def test_timestamp_parses_all_english_months_without_locale(self):
        for index, month in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1):
            with self.subTest(month=month):
                parsed = parse_timestamp(f"07{month}2026.235959.207")
                self.assertEqual(parsed, datetime(2026, index, 7, 23, 59, 59, 207000))
        for invalid in ("07Jax2026.235959.207", "31Feb2026.235959.207", "20261207"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_timestamp(invalid)

    def test_directory_detection_prefers_logs_and_desktop_falls_back_to_home(self):
        other = self.root / "other"
        other.mkdir()
        (other / self.main.name).touch()
        self.assertEqual(recorder.detect_log_dir((other,)), (other.as_posix(), 1))
        valid, message = self.service.inspect_log_dir(str(self.logs))
        self.assertTrue(valid)
        self.assertEqual(message, "未发现 log-genflex* 日志，等待 Genesis 产生日志"
                                  f"（通常为 C:/tmp，当前：{self.logs.as_posix()}）")
        self.main.touch()
        context = RecorderService((other,)).load_context()
        self.assertEqual((context.default_log_dir, context.detected_log_count), (self.logs.as_posix(), 1))
        with patch.object(Path, "home", return_value=self.root):
            self.assertEqual(recorder.default_desktop_dir(), self.root.as_posix())
            (self.root / "Desktop").mkdir()
            self.assertEqual(recorder.default_desktop_dir(), (self.root / "Desktop").as_posix())

    def test_inspect_log_dir_warns_on_genesis_install_dir(self):
        (self.root / "GeNeSiS").mkdir()
        (self.root / "framework" / "fw").mkdir(parents=True)
        (self.root / "framework" / "sys").mkdir()
        misc = self.root / "versioned" / "e105" / "misc"
        misc.mkdir(parents=True)
        (misc / "gateway.exe").touch()
        for name in ("GeNeSiS", "framework", "versioned"):
            with self.subTest(name=name):
                directory = self.root / name
                self.assertEqual(self.service.inspect_log_dir(str(directory)), (
                    True, "未发现 log-genflex* 日志：此处疑似 Genesis 安装目录，日志通常在 C:/tmp"
                          f"（{directory.as_posix()}）",
                ))
                (directory / self.main.name).touch()
                self.assertEqual(self.service.inspect_log_dir(str(directory)), (
                    True, f"已检测到 1 份 Genesis 日志文件（{directory.as_posix()}）",
                ))

    def test_same_millisecond_commands_preserve_order_and_dedupe_across_archive(self):
        stamp = "08Dec2026.101358.622"
        _Clock.current = datetime(2026, 12, 8, 10, 13, 58, 622000)
        self.start()
        lines = (
            "filter_area_strt", "filter_area_xy,x=-130,y=414", "filter_area_xy,x=515,y=91",
            "filter_area_end,layer=,operation=select", "sel_clear_feat", "sel_clear_feat",
        )
        raw = b"".join(log_entry(line, stamp=stamp) for line in lines)
        self.append(raw)
        self.assertEqual(self.service.poll_snapshot().recent_commands, lines[-3:])
        duplicate = log_entry(lines[0], stamp=stamp)
        self.append(duplicate, self.logs / f"{self.main.name}.20261208.1013")
        self.service.add_note("同毫秒第一条备注")
        self.service.add_note("同毫秒第二条备注")

        result, docs = self.export()
        self.assertEqual((result.command_count, result.clean_command_count, result.note_count), (6, 6, 2))
        timeline = docs["commands_clean.txt"].splitlines()
        self.assertEqual(timeline[:len(lines)], [f"[10:13:58.622] {line}" for line in lines])
        self.assertEqual([line.partition("] ")[2] for line in timeline[len(lines):]],
                         ["同毫秒第一条备注", "同毫秒第二条备注"])
        self.assertEqual(docs["raw_genesis.log"].encode("utf-8"), raw + duplicate)

    def test_incremental_capture_does_not_repeat_or_include_history(self):
        self.main.write_bytes(log_entry("historical,job=history", millis=200))
        self.start()
        self.assertEqual(self.service.poll_snapshot().command_count, 0)
        data = log_entry("open_entity,job=part,type=step,name=pnl", millis=601)
        self.append(data)
        for _ in range(2):
            snapshot = self.service.poll_snapshot()
            self.assertEqual((snapshot.command_count, snapshot.clean_command_count, snapshot.active_jobs), (1, 1, ("part",)))
        final = log_entry("save_job,job=part", millis=602)
        self.append(final)
        result, docs = self.export()
        self.assertEqual((result.command_count, result.jobs, result.steps), (2, ("part",), ("pnl",)))
        self.assertEqual(docs["raw_genesis.log"].encode("utf-8"), data + final)
        self.assertNotIn("historical", docs["commands_clean.txt"])
        self.assertEqual(self.service.poll_snapshot(), RecorderSnapshot(False))

    def test_rotation_from_100kb_history_to_200kb_archive_keeps_exact_eight_commands(self):
        historical = log_entry("ignored_history,job=existing", millis=201)
        self.main.write_bytes(historical + b"#" * (100 * 1024 - len(historical) - 1) + b"\n")
        self.start()
        old = b"".join(log_entry(f"do_work,name=before{i}", second=i) for i in range(1, 6))
        metadata = log_entry("payload=" + "x" * (101 * 1024), second=5, millis=700, kind="INTERNAL")
        self.append(old + metadata)
        self.assertGreater(self.main.stat().st_size, 200 * 1024)
        self.assertEqual(self.service.poll_snapshot().command_count, 5)
        self.main.rename(self.logs / f"{self.main.name}.20261207.1540")
        new = b"".join(log_entry(f"do_work,name=after{i}", second=5 + i) for i in range(1, 4))
        self.main.write_bytes(new)
        self.assertEqual(self.service.poll_snapshot().command_count, 8)
        result, docs = self.export()
        self.assertEqual((result.command_count, result.clean_command_count), (8, 8))
        self.assertEqual(docs["raw_genesis.log"].encode("utf-8"), old + metadata + new)
        for index in range(1, 6):
            self.assertEqual(docs["commands_clean.txt"].count(f"name=before{index}"), 1)
        self.assertNotIn("ignored_history", docs["raw_genesis.log"])

    def test_unread_rotation_and_copied_archive_use_the_recording_boundary(self):
        for copied in (False, True):
            with self.subTest(copied=copied):
                history = log_entry("hidden_history", millis=202)
                self.main.write_bytes(history)
                self.start()
                self.append(log_entry("captured_before_rotation", second=1))
                archive = self.logs / f"{self.main.name}.20261207.1540"
                if copied:
                    shutil.copyfile(self.main, archive)
                    self.main.unlink()
                else:
                    self.main.rename(archive)
                self.main.write_bytes(log_entry("captured_after_rotation", second=2))
                result, docs = self.export()
                self.assertEqual(result.command_count, 2)
                self.assertNotIn("hidden_history", docs["raw_genesis.log"])
                self.assertEqual(docs["raw_genesis.log"].count("captured_before_rotation"), 1)
                archive.unlink()

    def test_copytruncate_with_larger_replacement_and_new_pid(self):
        self.main.write_bytes(log_entry("old_history", millis=200))
        self.start()
        self.append(log_entry("first_record", second=1))
        self.assertEqual(self.service.poll_snapshot().command_count, 1)
        replacement = log_entry("new_generation,value=" + "X" * 1000, second=2)
        self.main.write_bytes(replacement)
        process = self.logs / "log-genflex186a1.7345"
        self.append(log_entry("foreign_history", pid=7345, millis=100).replace(b"07Dec", b"06Dec")
                    + log_entry("new_process,job=other", second=3, pid=7345), path=process)
        result, docs = self.export()
        self.assertEqual(result.command_count, 3)
        self.assertEqual(result.jobs, ("other",))
        self.assertNotIn("foreign_history", docs["raw_genesis.log"])
        self.assertIn("new_generation", docs["commands_clean.txt"])

    def test_partial_lines_and_utf8_character_are_buffered_until_complete(self):
        self.start()
        raw = log_entry("include,name=钢网", second=1)
        split = raw.index("钢".encode("utf-8")) + 1
        self.append(raw[:split])
        self.assertEqual(self.service.poll_snapshot().command_count, 0)
        self.append(raw[split:])
        self.assertEqual(self.service.poll_snapshot().recent_commands, ("include,name=钢网",))
        ending = log_entry("tail", second=2).rstrip(b"\r\n")
        self.append(ending)
        result, docs = self.export()
        self.assertEqual(result.command_count, 2)
        self.assertEqual(docs["raw_genesis.log"].encode("utf-8"), raw + ending)

    def test_noise_and_duplicate_entries_remain_in_raw_and_notes_are_ordered(self):
        self.start()
        first = log_entry("open_entity,job=one,name=pnl,type=step,iconic=no", second=1).replace(b" (-1)", b" (123)")
        self.append(first + log_entry("disp_on", second=2) + log_entry("origin_on", second=3))
        self.append(first, self.logs / "log-genflex186a1.7344.20261207.1541")
        _Clock.current = datetime(2026, 12, 7, 15, 40, 4, 100000)
        note = self.service.add_note("  板厚 | 先确认  ")
        self.assertEqual((note.text, note.timestamp), ("板厚 | 先确认", "15:40:04"))
        self.append(log_entry("zoom_home", second=5) + log_entry("set_group,group=6", second=6)
                    + log_entry("output,job=two,step=edit", second=7))
        result, docs = self.export('开孔/钢网:*?"<>|\x01', "规格：中文内容")
        self.assertEqual((result.command_count, result.clean_command_count, result.note_count), (6, 2, 1))
        self.assertEqual((result.jobs, result.steps), (("one", "two"), ("pnl", "edit")))
        self.assertTrue(Path(result.zip_path).name.startswith("需求采集_开孔钢网_"))
        self.assertIn(r"板厚 \| 先确认", docs["需求说明.md"])
        self.assertIn("规格：中文内容", docs["需求说明.md"])
        self.assertIn("已折叠视图噪音数：4", docs["需求说明.md"])
        cleaned = docs["commands_clean.txt"].splitlines()
        self.assertEqual(len(cleaned), 3)
        self.assertIn("[15:40:01.600] open_entity", cleaned[0])
        self.assertNotIn("(123)", cleaned[0])
        self.assertIn(">>> [备注 ", cleaned[1])
        self.assertIn("output,job=two,step=edit", cleaned[2])
        for noise in ("disp_on", "origin_on", "zoom_home", "set_group"):
            self.assertIn(noise, docs["raw_genesis.log"])
            self.assertNotIn(noise, docs["commands_clean.txt"])

    def test_invalid_directory_discard_and_empty_recording(self):
        self.assertFalse(self.service.inspect_log_dir(str(self.root / "missing"))[0])
        with self.assertRaises(ValueError):
            self.service.start_recording(str(self.root / "missing"))
        self.start()
        with self.assertRaises(RuntimeError):
            self.start()
        self.service.add_note("discard this")
        self.append(log_entry("discard_event"))
        self.service.cancel_recording()
        self.assertEqual(self.service.poll_snapshot(), RecorderSnapshot(False))
        self.assertFalse(self.output.exists())
        with self.assertRaises(RuntimeError):
            self.service.add_note("no session")
        first = None
        for _ in range(2):
            self.start()
            result, docs = self.export(' ? / ')
            self.assertEqual((result.command_count, result.note_count), (0, 0))
            self.assertIn("未检测到新指令", result.message)
            self.assertIn("未检测到新指令", docs["需求说明.md"])
            self.assertEqual(docs["raw_genesis.log"], "")
            self.assertNotEqual(result.zip_path, first)
            first = result.zip_path
        self.assertEqual(sanitize_filename("板" * 41), "板" * 40)

    def test_retry_after_write_failure_preserves_final_line_notes_time_and_metadata(self):
        self.start()
        self.append(log_entry("open_entity,job=test,type=step,name=edit").rstrip())
        self.service.add_note("第一条备注")
        request = RecorderExportRequest("首次需求", "初始说明", str(self.output), str(self.logs))
        with patch.object(zipfile.ZipFile, "writestr", side_effect=PermissionError("locked")):
            failed = self.service.stop_and_export(request)
        self.assertFalse(failed.ok)
        self.assertIn("locked", failed.message)
        self.assertFalse(list(self.output.iterdir()))
        self.assertFalse(self.service.poll_snapshot().recording)
        with self.assertRaises(RuntimeError):
            self.start()
        with self.assertRaises(RuntimeError):
            self.service.add_note("停止后不应追加")
        _Clock.current = datetime(2026, 12, 7, 15, 42, 30)
        self.append(b"\r\n" + log_entry("after_stop", second=2))
        other = self.root / "other"
        result, docs = self.export(name="不要覆盖", output=other)
        self.assertEqual(Path(result.zip_path).parent, other)
        self.assertEqual(Path(result.zip_path).name, "需求采集_首次需求_20261207_154000.zip")
        self.assertEqual((result.command_count, result.note_count), (1, 1))
        self.assertIn("初始说明", docs["需求说明.md"])
        self.assertIn("第一条备注", docs["commands_clean.txt"])
        self.assertIn("open_entity", docs["raw_genesis.log"])
        self.assertNotIn("after_stop", docs["raw_genesis.log"])
        self.assertFalse(self.service.stop_and_export(request).ok)

    def test_cancel_releases_pending_package(self):
        self.start()
        self.append(log_entry("old_session"))
        self.assertFalse(self.service.stop_and_export(
            RecorderExportRequest("test", "", str(self.logs), str(self.logs))).ok)
        self.service.cancel_recording()
        self.start()
        self.append(log_entry("new_session", second=1))
        _, docs = self.export()
        self.assertNotIn("old_session", docs["raw_genesis.log"])
        self.assertIn("new_session", docs["raw_genesis.log"])

    def test_package_cannot_be_written_under_log_directory(self):
        self.start()
        request = RecorderExportRequest("test", "", str(self.logs / "output"), str(self.logs))
        result = self.service.stop_and_export(request)
        self.assertFalse(result.ok)
        self.assertFalse((self.logs / "output").exists())
        self.assertEqual(self.service.poll_snapshot(), RecorderSnapshot(False))

    @unittest.skipUnless(os.name == "nt", "only Windows needs shared delete access")
    def test_open_log_does_not_block_log_rotation_on_windows(self):
        self.main.write_bytes(b"log")
        archive = self.logs / f"{self.main.name}.20261207.1540"
        with recorder._open_shared(self.main) as stream:
            self.main.rename(archive)
            self.assertEqual(stream.read(), b"log")


class RecorderWindowUiTests(unittest.TestCase):
    def test_header_status_dot_and_log_dir_warning_live_theme(self):
        from xytd_cam.ui.widgets.dialog_layout import _ElidedStatusLabel, _HeaderCard
        from xytd_cam.ui.dock.dock_controls import _StatusDot
        from xytd_cam.ui.theme.liquid_theme import get_theme_manager
        from xytd_cam.ui.previews.preview import _PreviewRecorderService
        from xytd_cam.ui.apps.recorder_layout import _LogDirWarningDialog
        from xytd_cam.ui.apps.recorder_window import RecorderWindow
        from xytd_cam.ui.theme.tokens import COLORS, THEME_DARK, THEME_LIGHT

        win = RecorderWindow(_PreviewRecorderService())
        self.addCleanup(win.close)
        self.assertIsInstance(win._header_card, _HeaderCard)
        self.assertIsInstance(win.status_label, _ElidedStatusLabel)
        self.assertIsInstance(win.state_dot, _StatusDot)
        win._refresh_recording_ui(RecorderSnapshot(recording=True, elapsed_seconds=12, clean_command_count=3))
        self.assertNotIn("●", win.state_badge.text())
        self.assertIn("录制中 00:12", win.state_badge.text())

        mgr = get_theme_manager()
        self.addCleanup(mgr.apply_theme, mgr.current_theme, persist=False)
        dlg = _LogDirWarningDialog(win, "C:/genesis", "C:/tmp")
        self.addCleanup(dlg.close)
        mgr.apply_theme(THEME_DARK, persist=False)
        self.assertEqual(dlg._head_lbl.palette().windowText().color().name(), COLORS.status_warn_fg.lower())
        mgr.apply_theme(THEME_LIGHT, persist=False)
        self.assertEqual(dlg._head_lbl.palette().windowText().color().name(), COLORS.status_warn_fg.lower())
        self.assertFalse(dlg.grab().isNull())
        dlg.reject()
        # 关闭后切主题不应触发悬挂信号异常
        mgr.apply_theme(THEME_DARK, persist=False)
