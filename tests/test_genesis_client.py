import io
import logging
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import (
    GenesisClient, GenesisCommunicationError, PipeTransport, _read_recent_genesis_log,
    parse_active_step_from_log, parse_csh_info,
)
from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.ui.contracts import LayerMeta

if __package__:
    from .genesis_editor_cases import _GenesisEditorCases
else:
    from genesis_editor_cases import _GenesisEditorCases
if __package__:
    from .genesis_log_cases import _GenesisLogCases
else:
    from genesis_log_cases import _GenesisLogCases


class GenesisTests(_GenesisEditorCases, _GenesisLogCases, unittest.TestCase):
    def test_step_spelling(self):
        if __package__:
            from .fakes import FakeGenesisClient
        else:
            from fakes import FakeGenesisClient
        client = FakeGenesisClient(steps=("EDIT", "PNL"))
        for preferred, expected in (("pnl", "PNL"), ("EdIt", "EDIT"), ("other", "EDIT")):
            with self.subTest(preferred=preferred):
                self.assertEqual(client.resolve_step_context("j", "EDIT", preferred=preferred),
                                 (expected, client.steps))

    def test_empty_rotation_and_another_session(self):
        with tempfile.TemporaryDirectory(dir=".") as folder:
            root = Path(folder)
            active, other = root / "log-genflexA.1", root / "log-genflexB.2"
            other.write_bytes(b"old")
            active.touch()
            now = time.time()
            os.utime(other, (now - 2, now - 2))
            self.assertEqual(_read_recent_genesis_log(root), "")
            with patch("os.scandir", side_effect=AssertionError("unexpected rescan")):
                self.assertEqual(_read_recent_genesis_log(root), "")
            active.write_bytes(b"new")
            self.assertEqual(_read_recent_genesis_log(root), "new")
            other.write_bytes(b"switched")
            os.utime(other, (now + 2, now + 2))
            with patch("time.monotonic", return_value=time.monotonic() + 2):
                self.assertEqual(_read_recent_genesis_log(root), "switched")

    def test_runner_started_between_archive_and_new_active_log_reads_new_page(self):
        from xytd_cam.core.diagnostic_snapshot import capture_genesis_log_cursor

        with tempfile.TemporaryDirectory(dir=".") as tmp:
            folder = Path(tmp)
            archive = folder / "log-genflex9.9.20261128.1616"
            archive.write_text(self._log_text("open_entity,job=job,type=step,name=pnl (-1)"), encoding="ascii")
            with patch("xytd_cam.core.diagnostic_snapshot._candidate_log_dir_tiers", return_value=((folder,), ())):
                cursor = capture_genesis_log_cursor()
            self.assertEqual(cursor.path, archive)
            active = folder / "log-genflex9.9"
            active.write_text(self._log_text("open_entity,job=job,type=step,name=work (-1)"), encoding="ascii")
            self.assertEqual(parse_active_step_from_log(_read_recent_genesis_log(folder, cursor=cursor)), ("job", "work"))

    def test_archive_precedes_active_log_when_timestamps_match_in_either_scan_order(self):
        from contextlib import nullcontext
        from xytd_cam.core.diagnostic_snapshot import capture_genesis_log_cursor

        for archive_first in (False, True):
            with self.subTest(archive_first=archive_first), tempfile.TemporaryDirectory(dir=".") as tmp:
                folder = Path(tmp)
                archive = folder / "log-genflex9.9.20261128.1616"
                active = folder / "log-genflex9.9"
                archive.write_text(self._log_text(
                    "open_entity,job=job,type=step,name=edit (-1)", "set_group,group=4 (-1)",
                ), encoding="ascii")
                active.write_text(self._log_text("editor_page_close (4)"), encoding="ascii")
                stamp = time.time_ns()
                for path in (active, archive):
                    os.utime(path, ns=(stamp, stamp))
                with os.scandir(folder) as entries:
                    ordered = sorted(entries, key=lambda e: e.name, reverse=archive_first)
                with patch("xytd_cam.core.diagnostic_snapshot._candidate_log_dir_tiers", return_value=((folder,), ())), \
                     patch("os.scandir", return_value=nullcontext(ordered)):
                    cursor = capture_genesis_log_cursor()
                    self.assertEqual(cursor.path, active)
                    for text in (_read_recent_genesis_log(folder), _read_recent_genesis_log(folder, cursor=cursor)):
                        self.assertLess(text.index("name=edit"), text.index("editor_page_close"))
                        self.assertIsNone(parse_active_step_from_log(text))

    def test_runner_uses_only_current_directory_and_respects_empty_or_closed_log(self):
        from xytd_cam.core.diagnostic_snapshot import capture_genesis_log_cursor

        with tempfile.TemporaryDirectory(dir=".") as tmp:
            folder = Path(tmp)
            other = folder / "other"
            other.mkdir()
            archive = folder / "log-genflex9.9.20261128.1616"
            foreign = other / archive.name
            active = folder / "log-genflex9.9"
            archive.write_text(self._log_text(
                "open_entity,job=job,type=step,name=edit (-1)", "set_group,group=4 (-1)",
            ), encoding="ascii")
            foreign.write_text(self._log_text("open_entity,job=other,type=step,name=pnl (-1)") + "\n", encoding="ascii")
            now = time.time()
            os.utime(archive, (now - 60, now - 60))
            os.utime(foreign, (now - 30, now - 30))
            with patch("xytd_cam.core.diagnostic_snapshot._candidate_log_dir_tiers", return_value=((other, folder), ())):
                active.touch()
                self.assertEqual(_read_recent_genesis_log(folder, cursor=capture_genesis_log_cursor()), "")
                active.write_text(self._log_text("editor_page_close (4)"), encoding="ascii")
                text = _read_recent_genesis_log(folder, cursor=capture_genesis_log_cursor())
                self.assertIn("name=edit", text)
                self.assertNotIn("job=other", text)
                self.assertIsNone(parse_active_step_from_log(text))
                self.assertEqual(_read_recent_genesis_log(folder), text)

    def test_log_cache_change_and_expiry(self):
        with tempfile.TemporaryDirectory(dir=".") as folder:
            root = Path(folder)
            first = root / "log-genflexA.1"
            first.write_bytes(b"one")
            self.assertEqual(_read_recent_genesis_log(root), "one")
            with patch("os.scandir", side_effect=AssertionError("unexpected rescan")):
                self.assertEqual(_read_recent_genesis_log(root), "one")
            with first.open("ab") as stream:
                stream.write(b"2")
            self.assertEqual(_read_recent_genesis_log(root), "one2")
            second = root / "log-genflexB.2"
            second.write_bytes(b"next")
            later = time.time() + 2
            os.utime(second, (later, later))
            os.utime(root, (later, later))
            self.assertEqual(_read_recent_genesis_log(root), "next")
            with patch("time.time", return_value=later + 86401):
                self.assertEqual(_read_recent_genesis_log(root), "")

    def setUp(self):
        self.transport = Mock()
        self.client = GenesisClient(self.transport)

    def test_command_scope_keeps_pipe_open_for_cleanup_after_rejection(self):
        self.transport.recv_line.side_effect = ["8007", "Field does not exist", "0", ""]
        notes = []
        with self.assertRaisesRegex(RuntimeError, "add_arc.*8007"):
            with self.client.command_scope(notes):
                try:
                    self.client.checked_com("add_arc", clockwise="no")
                finally:
                    self.assertEqual(self.client.delete_layers_quietly(["temp"]), [])
        self.assertEqual(notes, [])
        self.assertEqual(self.transport.send_line.call_args_list, [
            call("@%#%@VOF "), call("@%#%@COM add_arc,clockwise=no"),
            call("@%#%@COM delete_layer,layer=temp"), call("@%#%@VON ")])

    def test_command_scope_preserves_first_error_when_restore_fails(self):
        self.transport.send_line.side_effect = [None, OSError("pipe")]
        notes = []
        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"), self.assertRaisesRegex(RuntimeError, "original"):
            with self.client.command_scope(notes):
                with self.client.command_scope(notes):
                    raise RuntimeError("original")
        self.assertIn("VON", notes[0])
        self.assertFalse(self.client._command_scope_active)
        self.assertTrue(self.client.communication_failed)

    def test_short_vof_write_never_starts_scope_or_retries(self):
        writer = Mock()
        writer.write.return_value = 2
        with patch.object(sys, "stdout", buffer=writer):
            client = GenesisClient(PipeTransport())
        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            with self.assertRaisesRegex(GenesisCommunicationError, "VOF.*未写入完整命令"):
                with client.command_scope([]):
                    self.fail("VOF 未写完不能执行后续命令")
        self.assertTrue(client.communication_failed)
        self.assertFalse(client._command_scope_active)
        self.assertIn("f01_", client.delete_layers_quietly(("f01_",))[0])
        writer.write.assert_called_once_with(b"@%#%@VOF \n")
        writer.flush.assert_not_called()

    def test_machine_rejection_then_flush_failure_stops_cleanup_and_keeps_first_error(self):
        writer = Mock(wraps=io.BytesIO())
        writer.flush.side_effect = [None, None, OSError(22, "Invalid argument"), None]
        with patch.object(sys, "stdout", buffer=writer), patch.object(
            sys, "stdin", buffer=io.BytesIO(b"402003\nFile does not exist\n")
        ):
            client = GenesisClient(PipeTransport())
        notes = []
        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            with self.assertRaisesRegex(RuntimeError, "ncd_set_machine.*402003.*File does not exist"):
                with client.command_scope(notes), client.command_scope(notes):
                    try:
                        client.checked_com("ncd_set_machine", machine="lt_excellon")
                    finally:
                        with self.assertRaisesRegex(GenesisCommunicationError, "display_layer.*22"):
                            client.checked_com("display_layer", name="f01")
        self.assertTrue(client.communication_failed)
        self.assertFalse(client._command_scope_active)
        self.assertIn("VON", notes[0])
        for operation in (client.vof, client.von, client.su_off, lambda: client.aux("set_group"),
                          lambda: client.com("units"), lambda: client.pause("wait")):
            with self.assertRaisesRegex(GenesisCommunicationError, "display_layer.*22"):
                operation()
        client.close()
        self.assertEqual(writer.write.call_args_list, [
            call(b"@%#%@VOF \n"), call(b"@%#%@COM ncd_set_machine,machine=lt_excellon\n"),
            call(b"@%#%@COM display_layer,name=f01\n"),
        ])
        self.assertEqual(writer.flush.call_count, 3)

    def test_eof_while_reading_answer_preserves_status_and_blocks_more_writes(self):
        self.transport.recv_line.side_effect = ["402003", EOFError("unexpected EOF")]
        self.transport.close.side_effect = OSError(22, "close failed")
        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            with self.assertRaisesRegex(GenesisCommunicationError, "ncd_set_machine.*402003.*unexpected EOF"):
                self.client.com("ncd_set_machine", machine="lt_excellon")
            with self.assertRaisesRegex(GenesisCommunicationError, "ncd_set_machine.*402003"):
                self.client.checked_com("work_layer", name="f01")
            self.client.close()
        self.transport.close.assert_called_once_with()
        self.transport.send_line.assert_called_once_with("@%#%@COM ncd_set_machine,machine=lt_excellon")
        self.assertTrue(self.client.communication_failed)

    def test_delete_layers_disconnect_reports_remaining_layers_without_retry_or_von(self):
        self.transport.recv_line.side_effect = ["0", "", EOFError("broken pipe")]
        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            errors = self.client.delete_layers_quietly(("done", "failed", "untouched"))
        self.assertIn("failed", errors[0])
        self.assertIn("broken pipe", errors[0])
        self.assertIn("untouched", " ".join(errors))
        self.assertEqual(self.transport.send_line.call_args_list, [
            call("@%#%@VOF "), call("@%#%@COM delete_layer,layer=done"),
            call("@%#%@COM delete_layer,layer=failed"),
        ])

    def test_delete_layers_rejection_keeps_pipe_for_remaining_layers_and_restore(self):
        self.transport.recv_line.side_effect = ["19", "cannot delete", "0", ""]
        with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            errors = self.client.delete_layers_quietly(("failed", "done"))
        self.assertFalse(self.client.communication_failed)
        self.assertEqual(len(errors), 1)
        self.assertRegex(errors[0], "failed.*19.*cannot delete")
        self.assertEqual(self.transport.send_line.call_args_list, [
            call("@%#%@VOF "), call("@%#%@COM delete_layer,layer=failed"),
            call("@%#%@COM delete_layer,layer=done"), call("@%#%@VON "),
        ])

    def test_communication_failure_does_not_report_missing_editor(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"GENESIS_DIR": tmp}):
            self.transport.send_line.side_effect = OSError("broken pipe")
            with self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
                with self.assertRaisesRegex(GenesisCommunicationError, "display_get_conf.*通信失败"):
                    self.client.get_active_context(live=True)

    def test_list_layers_uses_one_matrix_read_when_sides_are_blank(self):
        with patch.object(self.client, "do_info", return_value={
            "gROWname": [" gtl ", "", "f01"], "gROWcontext": [" BOARD ", "", ""],
            "gROWlayer_type": [" SIGNAL ", "", " DRILL "], "gROWside": ["", "", ""],
        }) as info:
            self.assertEqual(self.client.list_layers("job"), (
                LayerMeta("gtl", "board", "signal", "none"), LayerMeta("f01", "misc", "drill", "none"),
            ))
            info.assert_called_once_with("-t matrix -e job/matrix -d ROW -p name+context+layer_type+side", units="mm")

    def test_strict_metadata_requires_real_columns_and_does_not_invent_ownership(self):
        matrix = {
            "gROWname": ["f01", "dist_map"], "gROWcontext": ["board", ""],
            "gROWlayer_type": ["drill", "document"], "gROWside": ["", ""],
        }
        with patch.object(self.client, "do_info", return_value=matrix):
            self.assertEqual(self.client.list_layers("job", strict_metadata=True)[1],
                             LayerMeta("dist_map", "", "document", ""))
            self.assertEqual(self.client.list_layers("job", strict_types=True)[1],
                             LayerMeta("dist_map", "misc", "document", "none"))
        for key in ("gROWcontext", "gROWside", "gROWlayer_type"):
            for invalid in (None, ["misc"], ["misc", None]):
                with self.subTest(key=key, invalid=invalid), patch.object(
                        self.client, "do_info", return_value={**matrix, key: invalid}):
                    with self.assertRaisesRegex(RuntimeError, key):
                        self.client.list_layers("job", strict_metadata=True)

    def test_list_steps_handles_a_single_string_and_blank_entries(self):
        with patch.object(self.client, "do_info", side_effect=[
            {"gSTEPS_LIST": " pnl "}, {"gSTEPS_LIST": ["", "edit", " set "]}, {},
        ]) as info:
            self.assertEqual(self.client.list_steps("job"), ("pnl",))
            self.assertEqual(self.client.list_steps("job"), ("edit", "set"))
            self.assertEqual(self.client.list_steps("job"), ())
            self.assertEqual(info.call_args_list, [call("-t job -e job -d STEPS_LIST", units="mm")] * 3)

    def test_list_related_steps_preserves_first_occurrences_and_handles_sr_cycles(self):
        with patch.object(self.client, "do_info", side_effect=[
            {"gSRstep": [" set ", "SET", "", "edit_rot10"]},
            {"gSRstep": " Edit "},
            {"gSRstep": ["PNL"]},
            {},
        ]) as info:
            self.assertEqual(self.client.list_related_steps("job", "pnl"), ("pnl", "set", "Edit", "edit_rot10"))
        self.assertEqual(info.call_args_list, [
            call(f"-t step -e job/{step} -d SR", units="mm") for step in ("pnl", "set", "Edit", "edit_rot10")
        ])

    def test_step_dependent_source_reads_rotated_and_flipped_attributes(self):
        for response, expected in (
            ({"gATTRname": [".flipped_of", ".rotated_of"], "gATTRval": ["orig", " edit "]}, "edit"),
            ({"gATTRname": [".rotated_of", ".flipped_of"], "gATTRval": [" ", " edit "]}, "edit"),
            ({"gATTRname": ".flipped_of", "gATTRval": " orig "}, "orig"),
            ({"gATTRname": [".rotated_of"], "gATTRval": " edit "}, "edit"),
            ({"gATTRname": [".flipped_of", ".rotated_of"], "gATTRval": ["", ""]}, ""),
            ({"gATTRname": ["other"], "gATTRval": ["edit"]}, ""),
            ({"gATTRname": [".rotated_of"], "gATTRval": []}, ""),
            ({}, ""),
            (None, ""),
        ):
            with self.subTest(response=response), patch.object(self.client, "do_info", return_value=response) as info:
                self.assertEqual(self.client.step_dependent_source("job", "child"), expected)
                info.assert_called_once_with("-t step -e job/child -d ATTR", units="mm")

    def test_resolve_dependent_steps_returns_upstream_steps_before_their_dependents(self):
        sources = {"edit_rot10": "edit", "s2": "S1", "s1": "edit"}
        with patch.object(self.client, "list_related_steps", return_value=("pnl", "edit_rot10", "s2", "s1")), \
                patch.object(self.client, "step_dependent_source",
                             side_effect=lambda job, step: sources.get(step, "")) as source:
            self.assertEqual(self.client.resolve_dependent_steps("job", "pnl"),
                             (("edit_rot10", "edit"), ("s1", "edit"), ("s2", "S1")))
        self.assertEqual(source.call_args_list, [
            call("job", step) for step in ("pnl", "edit_rot10", "edit", "s2", "s1")
        ])

    def test_resolve_dependent_steps_stops_at_a_cycle_and_keeps_each_step_once(self):
        with patch.object(self.client, "list_related_steps", return_value=("pnl", "s2")), \
                patch.object(self.client, "step_dependent_source", side_effect=["", "s1", "S2"]) as source:
            self.assertEqual(self.client.resolve_dependent_steps("job", "pnl"), (("s1", "S2"), ("s2", "s1")))
        self.assertEqual(source.call_args_list, [call("job", "pnl"), call("job", "s2"), call("job", "s1")])

    def test_sync_dependent_steps_updates_resolved_order_and_skips_empty_orders(self):
        with patch.object(self.client, "resolve_dependent_steps", side_effect=[
            (("s1", "edit"), ("s2", "s1")), (),
        ]) as resolve, patch.object(self.client, "checked_com") as com:
            self.assertEqual(self.client.sync_dependent_steps("job", "pnl"), ("s1", "s2"))
            self.assertEqual(self.client.sync_dependent_steps("job", "pnl"), ())
            self.assertEqual(self.client.sync_dependent_steps("job", "pnl", dependent_steps=[]), ())
            self.assertEqual(self.client.sync_dependent_steps("job", "pnl", dependent_steps=["other"]), ("other",))
        self.assertEqual(resolve.call_args_list, [call("job", "pnl")] * 2)
        self.assertEqual(com.call_args_list, [
            call("update_dependent_step", job="job", step=step) for step in ("s1", "s2", "other")
        ])

    @patch("socket.create_connection")
    def test_debug_socket(self, connect):
        sock = connect.return_value
        sock.makefile.return_value = io.BytesIO(b"JOB=test=1\nSTEP=edit\nEND\n0\nok\n")
        with patch.dict(os.environ, {}):
            client = GenesisClient(host="localhost")
            connect.assert_called_once_with(("localhost", 56753))
            self.assertEqual(os.environ["JOB"], "test=1")
            self.assertEqual(client.com("zoom_home"), ("0", "ok"))
            client.close()
        self.assertEqual(sock.sendall.call_args_list, [
            call(b"@%#%@GETENVIRONMENT \n"), call(b"@%#%@COM zoom_home\n"),
            call(b"@%#%@CLOSEDOWN \n")
        ])
        sock.close.assert_called_once()

    def test_info_failure_keeps_command_status_when_file_cleanup_also_fails(self):
        self.transport.recv_line.side_effect = ["19", "matrix unavailable"]
        path = Mock(spec=Path)
        path.as_posix.return_value = "info.tmp"
        path.unlink.side_effect = PermissionError("busy")
        with patch("xytd_cam.core.genesis_client._temp_path", return_value=path), \
                self.assertLogs("xytd_cam.core.genesis_client", "WARNING"), \
                self.assertRaisesRegex(RuntimeError, "info.*19.*matrix unavailable"):
            self.client.do_info_text("-t matrix -d ROW")
        path.unlink.assert_called_once_with(missing_ok=True)

    def test_csh(self):
        self.assertEqual(parse_csh_info("""
            # ignored

            set gROWname = ('a' 'b' '' "c #d" +x-y.gbr)
            set gROWside = ()
            set gEXISTS='yes'
            set gLIMITSxmin = -2.34567
            set gPROF_LIMITSymax = "4.810"
            set gSIDE = bottom
            set gTYPE = ''
            echo skip
        """), {"gROWname": ["a", "b", "", "c #d", "+x-y.gbr"], "gROWside": [],
               "gEXISTS": "yes", "gLIMITSxmin": "-2.34567", "gPROF_LIMITSymax": "4.810",
               "gSIDE": "bottom", "gTYPE": ""})

    def test_active_context_uses_environment_without_com(self):
        for env in ({"JOB": " JobX ", "STEP": " Edit "}, {"job": " JobX ", "step": " Edit "}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                self.assertEqual(self.client.get_active_context(), ("JobX", "Edit"))
        self.transport.send_line.assert_not_called()
        self.transport.recv_line.assert_not_called()

    def test_command_logs_debug_on_zero_and_info_on_nonzero_status(self):
        self.transport.recv_line.side_effect = ["0", "ok", "17", "failed"]
        with self.assertLogs("xytd_cam.core.genesis_client", "DEBUG") as debug_logs:
            self.assertEqual(self.client.com("zoom_home"), ("0", "ok"))
            self.assertEqual(self.client.com("delete_layer", layer="tmp"), ("17", "failed"))
        self.assertEqual(len(debug_logs.records), 2)
        self.assertEqual(debug_logs.records[0].levelno, logging.DEBUG)
        self.assertEqual(debug_logs.records[0].getMessage(), "COM zoom_home status=0")
        self.assertEqual(debug_logs.records[1].levelno, logging.INFO)
        self.assertEqual(debug_logs.records[1].getMessage(), "COM delete_layer,layer=tmp status=17")

        self.transport.recv_line.side_effect = ["0", "ok"]
        with self.assertLogs("xytd_cam.core.genesis_client", "INFO") as info_logs:
            with self.client.time_commands("batch"):
                self.client.com("zoom_home")
        self.assertEqual(len(info_logs.records), 1)
        self.assertIn("batch wall_ms=", info_logs.records[0].getMessage())
        self.assertNotIn("status=0", info_logs.records[0].getMessage())

    def test_runner_trace_preserves_recent_commands_and_events_after_debug_downgrade(self):
        from xytd_cam.core.diagnostic_trace import runner_details, runner_trace

        root_logger = logging.getLogger("xytd_cam")
        app_logger = logging.getLogger("xytd_cam.core.test_trace")
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.dict(os.environ, {"XYTD_LOG_DIR": tmp}), \
                patch.object(root_logger, "handlers", []), patch.object(root_logger, "level", logging.NOTSET):
            setup_logging()
            replies = ["0", ""] * 125 + ["19", "rejected"]
            self.transport.recv_line.side_effect = replies
            with runner_trace(Path("req_42_abcdef01.json")):
                for idx in range(125):
                    self.client.com("clear_layers")
                self.client.com("delete_layer", layer="bad")
                for idx in range(44):
                    app_logger.warning("warn-%d", idx)
                app_logger.error("boom")

            details = runner_details({"request": "42_abcdef01"})
            self.assertEqual(len(details["commands"]), 120)
            self.assertIn("COM clear_layers status=0", details["commands"][0])
            self.assertIn("COM delete_layer status=19", details["commands"][-1])
            self.assertEqual(len(details["events"]), 40)
            self.assertIn("boom", details["events"][-1])
            log_path = Path(tmp) / datetime.now().strftime("xytd_cam_%Y%m%d.log")
            log_text = log_path.read_text(encoding="utf-8")
            non_trace_lines = [line for line in log_text.splitlines() if "xytd_cam.rpc_trace" not in line]
            self.assertFalse(any("COM clear_layers status=0" in line for line in non_trace_lines))
            self.assertTrue(any("COM delete_layer,layer=bad status=19" in line for line in non_trace_lines))
