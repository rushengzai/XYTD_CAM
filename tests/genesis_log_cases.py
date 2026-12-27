"""Genesis log cases."""

import logging
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch
from xytd_cam.core.genesis_client import GenesisClient, parse_active_step_from_log, _read_recent_genesis_log
from xytd_cam.core.logging_utils import setup_logging


class _GenesisLogCases:
    def test_live_context_ignores_launch_environment_and_previous_log(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(
            os.environ, {"GENESIS_DIR": tmp, "JOB": "Old", "STEP": "edit"}, clear=True
        ):
            path = Path(tmp) / "share/tmp" / f"disp_conf.{os.getpid()}"
            self.transport.recv_line.side_effect = ["0", ""]
            self.transport.send_line.side_effect = lambda line: path.write_text(
                "job=Current\nstep=NET\n", encoding="utf-8"
            )
            with patch.object(self.client, "_detect_active_step_from_logs") as logs:
                self.assertEqual(self.client.get_active_context(live=True), ("Current", "NET"))
                logs.assert_not_called()
            self.assertFalse(path.exists())

    def test_active_context_reads_display_config_and_preserves_existing_environment(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            path = Path(tmp) / "share/tmp" / f"disp_conf.{os.getpid()}"
            for env, expected in (
                ({}, ("JobX", "Edit")),
                ({"JOB": " EnvJob "}, ("EnvJob", "Edit")),
                ({"STEP": " EnvStep "}, ("JobX", "EnvStep")),
            ):
                with self.subTest(env=env), patch.dict(os.environ, {"GENESIS_DIR": tmp, **env}, clear=True):
                    self.transport.recv_line.side_effect = ["0", ""]
                    self.transport.send_line.side_effect = lambda line: path.write_text(
                        "job = JobX\nignored\nstep= Edit \nlayers=top=bottom\n", encoding="utf-8-sig"
                    )
                    self.assertEqual(self.client.get_active_context(), expected)
                    self.transport.send_line.assert_called_with(f"@%#%@COM display_get_conf,file={path.as_posix()}")
                    self.assertFalse(path.exists())

    def test_active_context_reports_no_editor_and_removes_temp_file(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"GENESIS_DIR": tmp}, clear=True):
            path = Path(tmp) / "share/tmp" / f"disp_conf.{os.getpid()}"
            path.parent.mkdir(parents=True)
            for status, text in (("8008", "job=J\nstep=S"), ("0", "job=J"), ("0", None)):
                with self.subTest(status=status, text=text):
                    path.write_text("job=Stale\nstep=Stale", encoding="utf-8")
                    self.transport.recv_line.side_effect = [status, ""]
                    self.transport.send_line.side_effect = (
                        None if text is None else lambda line: path.write_text(text, encoding="utf-8")
                    )
                    with self.assertRaisesRegex(RuntimeError, "未检测到当前打开的编辑器窗口"):
                        self.client.get_active_context()
                    self.assertFalse(path.exists())

    def test_info_file_lifecycle(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"GENESIS_DIR": tmp}):
            path = Path(tmp) / "share/tmp" / f"info_csh.{os.getpid()}"
            for data, status, units, error in [
                ("set gEXISTS = yes", "0", "mm", None),
                ("set gROWname = ('bad)", "0", None, ValueError),
                ("set gEXISTS = yes", "17", "mm", RuntimeError),
            ]:
                with self.subTest(data=data, status=status):
                    self.transport.send_line.side_effect = lambda line: path.write_text(data)
                    self.transport.recv_line.side_effect = [status, ""]
                    if error:
                        with self.assertRaises(error):
                            self.client.do_info("-d EXISTS", units=units)
                    else:
                        self.assertEqual(self.client.do_info("-d EXISTS"), {"gEXISTS": "yes"})
                    unit_part = ",units=mm" if units else ""
                    self.transport.send_line.assert_called_with(
                        f"@%#%@COM info,out_file={path.as_posix()},write_mode=replace"
                        f"{unit_part},args= -d EXISTS"
                    )
                    self.assertFalse(path.exists())

    def test_info_text_returns_raw_indexed_features_and_cleans_up(self):
        args = "-t layer -e job/pnl/mk -d FEATURES -o feat_index"
        raw = "#5   #L 0 0 0 350 r100 P 0\r\n#7\t#L 250 350 250 0 r100 P 0\r\n"
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"GENESIS_DIR": tmp}):
            path = Path(tmp) / "share/tmp" / f"info_csh.{os.getpid()}"
            self.transport.send_line.side_effect = lambda line: path.write_bytes(raw.encode("utf-8-sig"))
            self.transport.recv_line.side_effect = ["0", ""]
            self.assertEqual(self.client.do_info_text(args), raw)
            self.transport.send_line.assert_called_once_with(
                f"@%#%@COM info,out_file={path.as_posix()},write_mode=replace,units=mm,args= {args}"
            )
            self.assertFalse(path.exists())

    def test_daily_log(self):
        log = logging.getLogger("xytd_cam")
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"XYTD_LOG_DIR": tmp}), \
                patch.object(log, "handlers", []), patch.object(log, "level", logging.NOTSET):
            setup_logging()
            setup_logging()
            self.transport.recv_line.side_effect = ["9", "bad"]
            self.client.com("delete_layer", layer="123")
            path = Path(tmp) / datetime.now().strftime("xytd_cam_%Y%m%d.log")
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count("COM delete_layer,layer=123 status=9"), 1)
            self.assertIn("INFO xytd_cam.core.genesis_client", text)

    def test_daily_log_recovers_if_directory_removed_after_startup(self):
        log = logging.getLogger("xytd_cam")
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.object(log, "handlers", []), \
                patch.object(log, "level", logging.NOTSET):
            directory = Path(tmp) / "logs"
            with patch.dict(os.environ, {"XYTD_LOG_DIR": str(directory)}):
                setup_logging()
                directory.rmdir()
                log.error("目录清理后的首次报错")
            path = directory / datetime.now().strftime("xytd_cam_%Y%m%d.log")
            self.assertIn("目录清理后的首次报错", path.read_text(encoding="utf-8"))

    def _log_text(self, *commands):
        lines = []
        for command in commands:
            lines.append("***********COMMAND 28Nov2026 GFX 1 1 1 Windows")
            lines.append(command)
        return "\n".join(lines)

    def test_parse_active_step_log_core_reproduction(self):
        text = self._log_text(
            "open_entity,job=job,type=step,name=pnl,iconic=no (-1)",
            "set_group,group=4 (-1)",
            " script_run,name=C:/x.exe,env1=job=job,env2=step=pnl (-1)",
            "editor_page_close (4)",
            "open_entity,job=job,type=step,name=edit,iconic=no (-1)",
        )
        self.assertEqual(parse_active_step_from_log(text), ("job", "edit"))

    def test_parse_active_step_log_multi_window_switch(self):
        base = (
            "open_entity,job=job,type=step,name=pnl (-1)", "set_group,group=4 (-1)",
            "open_entity,job=job,type=step,name=edit (-1)", "set_group,group=2 (-1)",
        )
        self.assertEqual(parse_active_step_from_log(self._log_text(*base, "zoom_out (4)")), ("job", "pnl"))
        self.assertEqual(
            parse_active_step_from_log(self._log_text(*base, "zoom_out (4)", "display_layer,number=1,name=a (2)")),
            ("job", "edit"),
        )

    def test_parse_active_step_log_group_zero_lifecycle(self):
        base = (
            "open_entity,job=J1,type=step,name=pnl (-1)", "set_group,group=0 (-1)",
            "open_entity,job=J2,type=step,name=edit (-1)", "set_group,group=5 (-1)",
        )
        for command in ("set_group,group=0 (-1)", "sel_copy_other (0)"):
            with self.subTest(command=command):
                self.assertEqual(parse_active_step_from_log(self._log_text(*base, command)), ("J1", "pnl"))

        active = (*base, "sel_copy_other (0)")
        for command in ("editor_page_close (0)", "close_job,job=j1 (0)"):
            with self.subTest(command=command):
                text = self._log_text(*active, command, "zoom_area (0)")
                self.assertEqual(parse_active_step_from_log(text), ("J2", "edit"))

    def test_parse_active_step_log_interaction_on_reopened_group_clears_pending(self):
        text = self._log_text(
            "open_entity,job=job,type=step,name=pnl (-1)", "set_group,group=5 (-1)",
            "open_entity,job=job,type=step,name=edit (-1)", "set_group,group=1 (-1)",
            "open_entity,job=job,type=step,name=pnl (1)", "zoom_area (5)",
            "zoom_area (718001)", "set_group,group=1 (-1)", "zoom_area (718001)",
        )
        self.assertEqual(parse_active_step_from_log(text), ("job", "edit"))

    def test_parse_active_step_log_unregistered_group_preserves_active_windows(self):
        base = (
            "open_entity,job=job,type=step,name=pnl (-1)", "set_group,group=5 (-1)",
            "open_entity,job=job,type=step,name=edit (-1)", "set_group,group=1 (-1)",
            "set_group,group=718001 (-1)", "zoom_area (718001)",
        )
        self.assertEqual(parse_active_step_from_log(self._log_text(*base)), ("job", "edit"))
        text = self._log_text(*base, "editor_page_close (1)")
        self.assertEqual(parse_active_step_from_log(text), ("job", "pnl"))
        text = self._log_text(*base, "editor_page_close (1)", "editor_page_close (5)")
        self.assertIsNone(parse_active_step_from_log(text))

    def test_parse_active_step_log_lazy_binding(self):
        commands = ("open_entity,job=job,type=step,name=edit (-1)", "zoom_area (2)")
        self.assertEqual(parse_active_step_from_log(self._log_text(*commands)), ("job", "edit"))
        self.assertIsNone(parse_active_step_from_log(self._log_text(*commands, "editor_page_close (2)")))

    def test_close_before_rebinding_does_not_revive_closed_page(self):
        base = ("open_entity,job=j,type=step,name=orig (-1)", "set_group,group=1 (-1)",
                "open_entity,job=j,type=step,name=edit (-1)", "set_group,group=0 (-1)",
                "open_entity,job=J,type=step,name=EDIT (1)", "display_get_conf (0)")
        for group, expected in ((0, ("j", "orig")), (1, ("J", "EDIT")), (718001, ("j", "edit"))):
            with self.subTest(group=group):
                text = self._log_text(*base, f"editor_page_close ({group})")
                self.assertEqual(parse_active_step_from_log(text), expected)
        self.assertIsNone(parse_active_step_from_log(self._log_text(
            *base, "editor_page_close (718001)", "editor_page_close (0)", "editor_page_close (1)")))

    def test_unbound_close_has_no_authority_to_select_another_page(self):
        base = ("open_entity,job=j,type=step,name=orig (-1)", "set_group,group=5 (-1)",
                "open_entity,job=j,type=step,name=edit (5)", "editor_page_close (4)")
        self.assertIsNone(parse_active_step_from_log(self._log_text(*base)))
        self.assertEqual(parse_active_step_from_log(self._log_text(*base, "set_group,group=5 (-1)")),
                         ("j", "orig"))
        self.assertEqual(parse_active_step_from_log(self._log_text(*base, "open_entity,job=j,type=step,name=edit (5)",
                                                                  "set_group,group=4 (-1)")), ("j", "edit"))

    def test_parse_active_step_log_close_job_clears(self):
        text = self._log_text(
            "open_entity,job=J1,type=step,name=pnl (-1)", "set_group,group=4 (-1)", "close_job,job=J1 (4)",
        )
        self.assertIsNone(parse_active_step_from_log(text))

    def test_read_recent_genesis_log_joins_same_prefix_tail(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp)
            archive = log_dir / "log-genflex9.9.20261128.1616"
            active = log_dir / "log-genflex9.9"
            archive.write_text("A" * 300000 + "TAIL_ARCHIVE", encoding="latin1")
            active.write_text("TAIL_ACTIVE", encoding="latin1")
            now = time.time()
            os.utime(archive, (now - 100, now - 100))
            os.utime(active, (now, now))
            text = _read_recent_genesis_log(log_dir)
            self.assertTrue(text.endswith("TAIL_ACTIVE"))
            self.assertIn("TAIL_ARCHIVE", text)

    def test_read_recent_genesis_log_empty_for_missing_or_stale(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp)
            self.assertEqual(_read_recent_genesis_log(log_dir), "")
            self.assertEqual(_read_recent_genesis_log(Path(tmp) / "nope"), "")
            stale = log_dir / "log-genflex9.9"
            stale.write_text("old", encoding="latin1")
            os.utime(stale, (time.time() - 90000, time.time() - 90000))
            self.assertEqual(_read_recent_genesis_log(log_dir), "")

    def _conf_client(self, tmp, log_dir=None, *, job="job"):
        client = GenesisClient(Mock(), log_dir=log_dir)
        path = Path(tmp) / "share" / "tmp" / f"disp_conf.{os.getpid()}"
        path.parent.mkdir(parents=True, exist_ok=True)

        def fake_com(command, **params):
            if command == "display_get_conf":
                Path(params["file"]).write_text(f"job={job}\nstep=pnl\n", encoding="utf-8-sig")
            return ("0", "")
        client.com = Mock(side_effect=fake_com)
        return client

    def test_active_context_stays_on_pnl_after_dxf_outline_preprocessing(self):
        job = "2s43572a0-s"
        text = self._log_text(
            f"open_entity,name=pnl,type=step,iconic=no,job={job} (-1)",
            "set_group,group=5 (-1)",
            f"open_entity,name=set,type=step,iconic=no,job={job} (5)",
            "set_group,group=4 (-1)",
            "editor_page_close (4)",
            f"open_entity,name=edit,type=step,iconic=no,job={job} (4)",
            "set_group,group=1 (-1)",
            "editor_page_close (1)",
            f"open_entity,name=pnl,type=step,iconic=no,job={job} (1)",
            "set_group,group=5 (-1)",
            "output,step=pnl (5)",
            "delete_layer (5)",
        )
        with self.subTest(source="parse_active_step_from_log"):
            self.assertEqual(parse_active_step_from_log(text), (job, "pnl"))

        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp)
            (log_dir / "log-genflex9.9").write_text(text, encoding="latin1")
            client = self._conf_client(tmp, log_dir=log_dir, job=job)
            with patch.dict(os.environ, {"GENESIS_DIR": tmp}, clear=True):
                with patch.object(client, "exists", return_value=True) as exists:
                    self.assertEqual(client.get_active_context(), (job, "pnl"))
                    exists.assert_not_called()

    def test_active_context_corrects_stale_step_via_log(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp)
            (log_dir / "log-genflex9.9").write_text(self._log_text(
                "open_entity,job=job,type=step,name=pnl,iconic=no (-1)",
                "set_group,group=4 (-1)",
                " script_run,name=x (-1)",
                "editor_page_close (4)",
                "open_entity,job=job,type=step,name=edit,iconic=no (-1)",
            ), encoding="latin1")
            client = self._conf_client(tmp, log_dir=log_dir)
            with patch.dict(os.environ, {"GENESIS_DIR": tmp}, clear=True):
                with patch.object(client, "exists", return_value=True) as exists:
                    self.assertEqual(client.get_active_context(), ("job", "edit"))
                    exists.assert_called_once_with("step", "job/edit")

    def test_active_context_uses_display_conf_when_log_missing(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            client = self._conf_client(tmp, log_dir=Path(tmp))
            with patch.dict(os.environ, {"GENESIS_DIR": tmp}, clear=True):
                with patch.object(client, "exists", return_value=True) as exists:
                    self.assertEqual(client.get_active_context(), ("job", "pnl"))
                    exists.assert_not_called()

    def test_active_context_keeps_display_conf_when_log_step_absent(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp)
            (log_dir / "log-genflex9.9").write_text(self._log_text(
                "open_entity,job=job,type=step,name=edit,iconic=no (-1)",
            ), encoding="latin1")
            client = self._conf_client(tmp, log_dir=log_dir)
            with patch.dict(os.environ, {"GENESIS_DIR": tmp}, clear=True):
                with patch.object(client, "exists", return_value=False) as exists:
                    self.assertEqual(client.get_active_context(), ("job", "pnl"))
                    exists.assert_called_once_with("step", "job/edit")

    def test_mock_transport_does_not_read_real_log_dir(self):
        self.assertEqual(GenesisClient(Mock())._log_dirs, ())
        self.assertIsNone(GenesisClient(Mock())._log_dir)
        self.assertEqual(GenesisClient(Mock(), log_dir="C:/nowhere")._log_dirs, (Path("C:/nowhere"),))

    def test_default_log_dirs_falls_back_to_tmp_and_temp(self):
        from xytd_cam.core.genesis_client import _default_genesis_log_dirs
        with patch.dict(os.environ, {"TMP": "C:/tempdir", "TEMP": "C:/tempdir2"}, clear=True):
            self.assertEqual(_default_genesis_log_dirs(), (Path("C:/tmp"), Path("C:/tempdir"), Path("C:/tempdir2")))

    def test_default_log_dirs_env_override_excludes_tmp(self):
        from xytd_cam.core.genesis_client import _default_genesis_log_dirs
        with patch.dict(os.environ, {"XYTD_GENESIS_LOG_DIR": "C:/override", "TMP": "C:/tempdir", "TEMP": "C:/tempdir2"}, clear=True):
            self.assertEqual(_default_genesis_log_dirs(), (Path("C:/override"),))

    def test_default_log_dirs_dedupes_duplicates(self):
        from xytd_cam.core.genesis_client import _default_genesis_log_dirs
        with patch.dict(os.environ, {"TMP": "C:/tmp", "TEMP": "C:/TMP"}, clear=True):
            self.assertEqual(_default_genesis_log_dirs(), (Path("C:/tmp"),))

    def test_detect_active_step_scans_tmp_fallback(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            (Path(tmp) / "log-genflex9.9").write_text(self._log_text(
                "open_entity,job=job,type=step,name=edit,iconic=no (-1)",
            ), encoding="latin1")
            client = GenesisClient(Mock())
            client._log_dirs = (Path("C:/__no_such_dir__"), Path(tmp))
            self.assertEqual(client._detect_active_step_from_logs(), ("job", "edit"))

    def test_capture_cursor_skips_temp_when_primary_hits_and_falls_back_when_empty(self):
        from xytd_cam.core.diagnostic_snapshot import capture_genesis_log_cursor, read_genesis_log_delta

        real_scandir = os.scandir
        c_tmp_key = os.path.normcase(os.path.normpath("C:/tmp"))
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            primary = root / "genesis_tmp"
            fallback_tmp = root / "sys_tmp"
            fallback_temp = root / "sys_temp"
            for folder in (primary, fallback_tmp, fallback_temp):
                folder.mkdir()
            primary_log = primary / "log-genflex9.9"
            fallback_log = fallback_temp / "log-genflex8.8"
            primary_log.write_text("primary\n", encoding="utf-8")
            fallback_log.write_text("fallback\n", encoding="utf-8")
            now = time.time()
            os.utime(primary_log, (now + 60, now + 60))
            os.utime(fallback_log, (now + 120, now + 120))

            scanned = []

            def spy_scandir(path):
                norm = os.path.normcase(os.path.normpath(str(path)))
                scanned.append(norm)
                if norm == c_tmp_key:
                    raise FileNotFoundError(path)
                return real_scandir(path)

            env = {"GENESIS_TMP": str(primary), "TMP": str(fallback_tmp), "TEMP": str(fallback_temp)}
            with patch.dict(os.environ, env, clear=True), patch("os.scandir", side_effect=spy_scandir):
                cursor = capture_genesis_log_cursor()
                self.assertEqual(cursor.path, primary_log)
                self.assertNotIn(os.path.normcase(os.path.normpath(str(fallback_tmp))), scanned)
                self.assertNotIn(os.path.normcase(os.path.normpath(str(fallback_temp))), scanned)
                scanned.clear()
                read_genesis_log_delta(cursor)
                self.assertNotIn(os.path.normcase(os.path.normpath(str(fallback_tmp))), scanned)
                self.assertNotIn(os.path.normcase(os.path.normpath(str(fallback_temp))), scanned)

            primary_log.unlink()
            scanned.clear()
            with patch.dict(os.environ, env, clear=True), patch("os.scandir", side_effect=spy_scandir):
                cursor = capture_genesis_log_cursor()
                self.assertEqual(cursor.path, fallback_log)
                self.assertIn(os.path.normcase(os.path.normpath(str(primary))), scanned)
                self.assertIn(os.path.normcase(os.path.normpath(str(fallback_temp))), scanned)

    def test_runner_context_survives_log_rotation_without_rescanning_or_exporting_history(self):
        from xytd_cam.core.diagnostic_snapshot import capture_genesis_log_cursor, read_genesis_log_delta
        from xytd_cam.core.diagnostic_trace import runner_trace

        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(
            os.environ, {"GENESIS_DIR": tmp, "XYTD_GENESIS_LOG_DIR": tmp}, clear=True
        ):
            folder = Path(tmp)
            active = folder / "log-genflex9.9"
            client = self._conf_client(tmp, log_dir=folder)
            now = time.time()
            for name, age, body in (
                ("log-genflex9.9.20261128.1615", 90, "older archive"),
                ("log-genflex9.9.20261128.1616", 60, self._log_text(
                    "open_entity,job=job,type=step,name=edit,iconic=no (-1)", "set_group,group=4 (-1)",
                )),
                ("log-genflex9.99", 30, self._log_text("open_entity,job=other,type=step,name=set (-1)")),
                (active.name, 0, self._log_text("zoom_home (4)", "display_get_conf (4)")),
            ):
                path = folder / name
                path.write_text(body + "\n", encoding="ascii")
                os.utime(path, (now - age, now - age))
            with patch("os.scandir", wraps=os.scandir) as scan, patch.object(client, "exists", return_value=True):
                with runner_trace(folder / "req_301_abcdef12.json"):
                    with active.open("a", encoding="ascii") as handle:
                        handle.write("ordinary append\n")
                    self.assertEqual(client.get_active_context(), ("job", "edit"))
                    self.assertEqual(client.get_active_context(live=True), ("job", "pnl"))
                scan.assert_called_once_with(folder)

            cursor = capture_genesis_log_cursor()
            text = _read_recent_genesis_log(folder, cursor=cursor)
            self.assertNotIn("older archive", text)
            self.assertNotIn("job=other", text)
            self.assertLess(text.index("name=edit"), text.index("zoom_home"))
            with active.open("a", encoding="ascii") as handle:
                handle.write("ERROR current request\n")
            self.assertEqual(read_genesis_log_delta(cursor)["lines"], ["ERROR current request"])

    def test_runner_reselects_same_process_after_rotation_during_request(self):
        from xytd_cam.core.diagnostic_trace import runner_trace

        for replace, padding in ((True, 0), (True, 512), (False, 0), (False, 512)):
            with self.subTest(replace=replace, padding=padding), tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(
                os.environ, {"GENESIS_DIR": tmp, "XYTD_GENESIS_LOG_DIR": tmp}, clear=True
            ):
                folder = Path(tmp)
                old = folder / "log-genflex9.9.20261128.1615"
                rotated = folder / "log-genflex9.9.20261128.1616"
                active = folder / "log-genflex9.9"
                foreign = folder / "log-genflex9.99"
                now = time.time()
                old.write_text(self._log_text("open_entity,job=job,type=step,name=edit (-1)") + "\n", encoding="ascii")
                os.utime(old, (now - 60, now - 60))
                active.write_text(self._log_text("open_entity,job=job,type=step,name=pnl (-1)") + "\n", encoding="ascii")
                os.utime(active, (now - 30, now - 30))
                os.utime(folder, (now - 30, now - 30))
                client = self._conf_client(tmp, log_dir=folder)
                with runner_trace(folder / "req_301_abcdef12.json"):
                    if replace:
                        active.rename(rotated)
                    else:
                        rotated.write_bytes(active.read_bytes())
                    active.write_text(self._log_text("display_get_conf (4)") + "\n" + "x" * padding, encoding="ascii")
                    if not replace:
                        os.utime(rotated, (now, now))
                        os.utime(active, (now, now))
                    foreign.write_text(self._log_text("open_entity,job=other,type=step,name=set (-1)"), encoding="ascii")
                    os.utime(foreign, (now + 60, now + 60))
                    text = _read_recent_genesis_log(folder)
                    self.assertNotIn("name=edit", text)
                    self.assertNotIn("job=other", text)
                    self.assertLess(text.index("name=pnl"), text.index("display_get_conf"))
                    self.assertEqual(client._detect_active_step_from_logs(), ("job", "pnl"))

    def test_read_recent_genesis_log_reuses_hint_and_runner_cursor_without_rescan(self):
        from xytd_cam.core.diagnostic_snapshot import capture_genesis_log_cursor
        from xytd_cam.core.diagnostic_trace import runner_trace
        from xytd_cam.core.genesis_log import _LOG_CACHE

        with tempfile.TemporaryDirectory(dir=".") as tmp:
            log_dir = Path(tmp)
            log_file = log_dir / "log-genflex9.9"
            body = self._log_text("open_entity,job=job,type=step,name=edit,iconic=no (-1)")
            log_file.write_bytes(body.encode("utf-8"))
            with patch.dict(os.environ, {"XYTD_GENESIS_LOG_DIR": str(log_dir)}, clear=True):
                cursor = capture_genesis_log_cursor()
                self.assertEqual(cursor.path, log_file)
                _LOG_CACHE.clear()
                with patch("os.scandir", side_effect=AssertionError("unexpected rescan")):
                    self.assertEqual(_read_recent_genesis_log(log_dir, hint_path=cursor.path), body)
                    self.assertEqual(_read_recent_genesis_log(log_dir, cursor=cursor), body)

                _LOG_CACHE.clear()
                with runner_trace(Path("req_301_abcdef12.json")):
                    with patch("os.scandir", side_effect=AssertionError("unexpected rescan")):
                        self.assertEqual(_read_recent_genesis_log(log_dir), body)
                        client = GenesisClient(Mock(), log_dir=log_dir)
                        self.assertEqual(client._detect_active_step_from_logs(), ("job", "edit"))
