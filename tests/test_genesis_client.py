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


class GenesisTests(unittest.TestCase):
    def test_step_spelling(self):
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

    def test_resolve_context_prefers_explicit_then_env_and_fills_missing_step(self):
        with patch.object(self.client, "get_active_context", return_value=("active", " pnl ")) as active:
            with patch.dict(os.environ, {"JOB": "env", "step": " edit "}, clear=True):
                self.assertEqual(self.client.resolve_context(" job "), ("job", "edit"))
                with self.assertRaisesRegex(RuntimeError, "空参数"):
                    self.client.resolve_context("  ", error_message="空参数")
                active.assert_not_called()
            with patch.dict(os.environ, {"JOB": "env"}, clear=True):
                self.assertEqual(self.client.resolve_context(), ("env", "pnl"))
            active.assert_called_once_with()

    def test_open_step_checks_group_before_returning(self):
        self.transport.recv_line.side_effect = ["0", "  17 ", "12", "invalid"]
        with self.assertRaisesRegex(RuntimeError, "set_group.*12.*invalid"):
            self.client.open_step("job", "pnl")
        self.assertEqual(self.transport.send_line.call_args_list, [
            call("@%#%@COM open_entity,name=pnl,type=step,iconic=no,job=job"), call("@%#%@AUX set_group,group=17"),
        ])

    def test_metric_units_avoids_switch_when_already_metric_and_restores_inches_on_failure(self):
        self.transport.recv_line.side_effect = [
            "0", " MM ", "0", "mm", "0", " INCH ", "0", "", "0", "mm", "0", "", "0", "inch",
        ]
        with self.client.metric_units():
            pass
        with self.assertRaisesRegex(ValueError, "failure"):
            with self.client.metric_units():
                raise ValueError("failure")
        self.assertEqual(self.transport.send_line.call_args_list, [
            call("@%#%@COM get_units"), call("@%#%@COM get_units"),
            call("@%#%@COM get_units"), call("@%#%@COM units,type=mm"), call("@%#%@COM get_units"),
            call("@%#%@COM units,type=inch"), call("@%#%@COM get_units"),
        ])

    def test_metric_units_blocks_unknown_initial_unit_and_reports_failed_restore(self):
        self.transport.recv_line.side_effect = ["0", "?", "0", "inch", "0", "", "0", "mm", "0", "", "0", "mm"]
        with self.assertRaisesRegex(RuntimeError, "无法读取"):
            with self.client.metric_units():
                self.fail("单位未知时不能进入写入范围")
        self.transport.send_line.assert_called_once_with("@%#%@COM get_units")
        with self.assertRaisesRegex(RuntimeError, "恢复 Genesis 单位 inch 失败"):
            with self.client.metric_units():
                pass

    def test_isolated_layer_scope_resets_then_restores_original_layers_in_order(self):
        with patch.object(self.client, "com", side_effect=[("0", " gko "), ("0", " gbl\tgtl gbl "), ("0", " gko gtl gko ")]
                          + [("0", "")] * 15) as com:
            with self.client.isolated_layer_scope((" f01 ", "", "ct", "f01", " ct "), work_layer="f01"):
                self.client.checked_com("sel_all_feat")
        self.assertEqual(com.call_args_list, [
            call("get_work_layer"), call("get_affect_layer"), call("get_disp_layers"),
            call("affected_layer", affected="no", mode="all"),
            call("display_layer", number=1, name="f01", display="yes"),
            call("work_layer", name="f01"),
            call("affected_layer", affected="yes", mode="single", name="f01"),
            call("affected_layer", affected="yes", mode="single", name="ct"),
            call("sel_clear_feat"), call("sel_all_feat"), call("sel_clear_feat"),
            call("affected_layer", affected="no", mode="all"), call("clear_layers"),
            call("display_layer", name="gko", display="yes", number=1),
            call("display_layer", name="gtl", display="yes", number=2),
            call("work_layer", name="gko"),
            call("affected_layer", affected="yes", mode="single", name="gbl"),
            call("affected_layer", affected="yes", mode="single", name="gtl"),
        ])

    def test_isolated_layer_scope_keeps_body_exception_and_continues_after_cleanup_errors(self):
        errors = []
        failure = ValueError("业务失败")
        replies = [
            ("0", "gko"), ("0", "gtl gbl"), ("0", ""),
            ("0", ""), ("0", ""), ("0", ""),
            ("9", "清选失败"), OSError("清除影响层失败"), ("0", ""), ("0", ""), ("0", ""), ("0", ""), ("0", ""),
        ]
        with patch.object(self.client, "com", side_effect=replies) as com, self.assertLogs(
            "xytd_cam.core.genesis_client", "ERROR",
        ):
            with self.assertRaises(ValueError) as raised:
                with self.client.isolated_layer_scope("f01", errors=errors):
                    raise failure
        self.assertIs(raised.exception, failure)
        self.assertEqual(len(errors), 2)
        self.assertIn("清选失败", errors[0])
        self.assertIn("清除影响层失败", errors[1])
        self.assertEqual(com.call_args_list[-7:], [
            call("sel_clear_feat"), call("affected_layer", affected="no", mode="all"),
            call("clear_layers"),
            call("display_layer", name="gko", display="yes", number=1),
            call("work_layer", name="gko"),
            call("affected_layer", affected="yes", mode="single", name="gtl"),
            call("affected_layer", affected="yes", mode="single", name="gbl"),
        ])

    def test_preserve_editor_state_stops_at_first_disconnected_cleanup_command(self):
        errors = []
        with patch.object(self.client, "com", side_effect=[
            ("0", "gko"), ("0", "gtl gbl"), ("0", ""), ("0", ""), ("0", ""), GenesisCommunicationError("管道中断"),
        ]) as com, self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            with self.client.preserve_editor_state(errors):
                pass
        self.assertEqual(com.call_args_list, [
            call("get_work_layer"), call("get_affect_layer"), call("get_disp_layers"),
            call("affected_layer", affected="no", mode="all"), call("clear_layers"),
            call("display_layer", name="gko", display="yes", number=1),
        ])
        self.assertEqual(len(errors), 1)
        self.assertIn("管道中断", errors[0])

    def test_isolated_layer_scope_disconnect_during_deselect_skips_remaining_cleanup(self):
        for restore_state in (True, False):
            with self.subTest(restore_state=restore_state):
                errors = []
                queries = [("0", "gko"), ("0", "gtl"), ("0", "gko")] if restore_state else []
                replies = queries + [("0", "")] * 3 + [GenesisCommunicationError("管道中断")]
                with patch.object(self.client, "com", side_effect=replies) as com, self.assertLogs(
                    "xytd_cam.core.genesis_client", "ERROR",
                ):
                    with self.assertRaisesRegex(ValueError, "业务失败"):
                        with self.client.isolated_layer_scope("f01", restore_state=restore_state, errors=errors):
                            raise ValueError("业务失败")
                preamble = [call("get_work_layer"), call("get_affect_layer"), call("get_disp_layers")] if restore_state else []
                self.assertEqual(com.call_args_list, preamble + [
                    call("affected_layer", affected="no", mode="all"),
                    call("affected_layer", affected="yes", mode="single", name="f01"),
                    call("sel_clear_feat"), call("sel_clear_feat"),
                ])
                self.assertEqual(len(errors), 1)
                self.assertIn("管道中断", errors[0])

    def test_isolated_layer_scope_rejects_empty_targets_before_sending_commands(self):
        for layers in (" ", (), ("", "  ")):
            with self.subTest(layers=layers), self.assertRaisesRegex(
                ValueError, "isolated_layer_scope 至少需要一个目标图层。",
            ):
                with self.client.isolated_layer_scope(layers):
                    self.fail("空图层不能进入隔离")
        self.transport.send_line.assert_not_called()

    def test_isolated_layer_scope_without_restore_skips_queries_and_clears_affected_layers(self):
        with patch.object(self.client, "com", return_value=("0", "")) as com:
            with self.client.isolated_layer_scope(" f01 ", restore_state=False):
                pass
        self.assertEqual(com.call_args_list, [
            call("affected_layer", affected="no", mode="all"),
            call("affected_layer", affected="yes", mode="single", name="f01"),
            call("sel_clear_feat"), call("sel_clear_feat"), call("affected_layer", affected="no", mode="all"),
        ])

    def test_empty_display_and_failed_display_read_have_different_restore_commands(self):
        for strict, status in ((True, "0"), (False, "0"), (False, "17")):
            def execute(command, **params):
                if command == "get_disp_layers":
                    return status, ""
                return "0", ""

            with self.subTest(strict=strict, status=status), patch.object(self.client, "com", side_effect=execute) as com:
                with self.client.preserve_editor_state(strict_snapshot=strict):
                    self.client.checked_com("display_layer", name="tmp", display="yes", number=1)
                self.assertEqual(com.call_args_list.count(call("clear_layers")), int(status == "0"))
                self.assertEqual(com.call_args_list[-1], call("clear_layers") if status == "0"
                                 else call("affected_layer", affected="no", mode="all"))

    def test_isolated_layer_scope_runs_when_snapshot_queries_return_nonzero(self):
        with patch.object(self.client, "com", side_effect=[("7", "gko"), ("9", "gtl"), ("11", "gko")]
                          + [("0", "")] * 4) as com, self.assertLogs(
            "xytd_cam.core.genesis_client", "WARNING",
        ) as logs:
            with self.client.isolated_layer_scope("f01", clear_selection=False):
                self.client.checked_com("chklist_run")
        self.assertEqual(com.call_args_list, [
            call("get_work_layer"), call("get_affect_layer"), call("get_disp_layers"),
            call("affected_layer", affected="no", mode="all"),
            call("affected_layer", affected="yes", mode="single", name="f01"),
            call("chklist_run"), call("affected_layer", affected="no", mode="all"),
        ])
        self.assertEqual(len(logs.output), 3)

    def test_strict_snapshot_failure_stops_before_affecting_layers(self):
        commands = ["get_work_layer", "get_affect_layer", "get_disp_layers"]
        for index, command in enumerate(commands):
            with self.subTest(command=command), patch.object(
                self.client, "com", side_effect=[("0", "")] * index + [("15", "no editor")],
            ) as com:
                with self.assertRaisesRegex(RuntimeError, f"{command}.*15.*no editor"):
                    with self.client.isolated_layer_scope("f01", strict_snapshot=True):
                        self.fail("快照不完整不能修改图层")
                self.assertEqual(com.call_args_list, [call(name) for name in commands[:index + 1]])
                self.transport.send_line.assert_not_called()

    def test_strict_snapshot_accepts_empty_successful_queries_and_restores_work_layer(self):
        replies = [("0", "gko"), ("0", ""), ("0", "gko gko")] + [("0", "")] * 4
        with patch.object(self.client, "com", side_effect=replies) as com:
            with self.client.preserve_editor_state(strict_snapshot=True):
                pass
        self.assertEqual(com.call_args_list, [
            call("get_work_layer"), call("get_affect_layer"), call("get_disp_layers"),
            call("affected_layer", affected="no", mode="all"), call("clear_layers"),
            call("display_layer", number=1, name="gko", display="yes"), call("work_layer", name="gko"),
        ])

    def test_get_editor_layer_state_degrades_only_the_failed_query(self):
        for exc in (GenesisCommunicationError("断管"), RuntimeError("未打开编辑器"), OSError("读失败")):
            with self.subTest(exc=exc), patch.object(self.client, "com", side_effect=[
                exc, ("0", "gtl gbl gtl"),
            ]), self.assertLogs("xytd_cam.core.genesis_client", "WARNING") as logs:
                self.assertEqual(self.client.get_editor_layer_state(), ("", ("gtl", "gbl")))
                self.assertIn("get_work_layer", logs.output[0])

    def test_isolated_layer_scope_does_not_clear_original_selection_if_initial_reset_fails(self):
        replies = [("0", "gko"), ("0", "gtl"), ("0", ""), ("9", "无法清空影响层")] + [("0", "")] * 5
        with patch.object(self.client, "com", side_effect=replies) as com:
            with self.assertRaisesRegex(RuntimeError, "无法清空影响层"):
                with self.client.isolated_layer_scope("f01"):
                    self.fail("初始隔离失败后不能进入业务")
        self.assertEqual(com.call_args_list, [
            call("get_work_layer"), call("get_affect_layer"), call("get_disp_layers"),
            call("affected_layer", affected="no", mode="all"),
            call("affected_layer", affected="no", mode="all"),
            call("clear_layers"),
            call("display_layer", name="gko", display="yes", number=1),
            call("work_layer", name="gko"),
            call("affected_layer", affected="yes", mode="single", name="gtl"),
        ])

    def test_preserve_and_isolate_never_call_work_layer_on_undisplayed_layer(self):
        """回归 131004：Genesis 要求 work_layer 必须先处于 display=yes 状态。"""
        displayed = ["gko", "gtl", "gbl", "ct", "cb"]
        work = "gko"
        affected = ["gtl", "gbl"]

        def strict_com(command, **params):
            nonlocal work
            if command == "get_work_layer":
                return "0", work
            if command == "get_affect_layer":
                return "0", " ".join(affected)
            if command == "get_disp_layers":
                return "0", " ".join(displayed)
            if command == "clear_layers":
                displayed.clear()
                work = ""
                return "0", ""
            if command == "display_layer":
                plane = int(params["number"])
                self.assertTrue(1 <= plane <= 4, f"非法显示平面 {plane}")
                name = str(params["name"])
                if params["display"] == "yes":
                    if name not in displayed:
                        displayed.append(name)
                elif name in displayed:
                    displayed.remove(name)
                return "0", ""
            if command == "work_layer":
                name = str(params["name"])
                if name not in displayed:
                    return "131004", ""
                work = name
                return "0", ""
            if command == "affected_layer":
                if params["mode"] == "all":
                    affected.clear()
                elif params["affected"] == "yes" and params["name"] not in affected:
                    affected.append(params["name"])
                return "0", ""
            return "0", ""

        errors = []
        with patch.object(self.client, "com", side_effect=strict_com):
            with self.client.preserve_editor_state(errors):
                self.client.checked_com("clear_layers")
                with self.client.isolated_layer_scope("f01", work_layer="f01", restore_state=False, errors=errors):
                    self.assertEqual(work, "f01")
                    self.assertIn("f01", displayed)
                self.client.checked_com("clear_layers")
        self.assertEqual(errors, [])
        self.assertEqual(displayed, ["gko", "gtl", "gbl", "ct", "cb"])
        self.assertEqual(work, "gko")
        self.assertEqual(affected, ["gtl", "gbl"])

    def test_delete_layers_uses_snapshot_to_skip_missing_and_duplicates(self):
        self.transport.recv_line.side_effect = ["0", ""]
        with patch.object(self.client, "do_info") as info:
            self.assertEqual(self.client.delete_layers_quietly(("stale", "", "stale", "missing"),
                                                               known_existing={"stale"}), [])
            info.assert_not_called()
        self.assertEqual(self.transport.send_line.call_args_list, [
            call("@%#%@VOF "), call("@%#%@COM delete_layer,layer=stale"), call("@%#%@VON "),
        ])

    def test_com_order_empty_value_and_nonzero(self):
        self.transport.recv_line.side_effect = ["0", "", "13", "bad"]
        self.assertEqual(self.client.com("create_layer", ins_layer="", layer="a"), ("0", ""))
        self.assertEqual(self.client.com("other,\r\n name=b"), ("13", "bad"))
        self.assertEqual(self.transport.send_line.call_args_list, [
            call("@%#%@COM create_layer,ins_layer=,layer=a"), call("@%#%@COM other, name=b")
        ])
        self.assertEqual(self.transport.recv_line.call_count, 4)

    def test_aux_sends_two_line_command_and_logs_status(self):
        self.transport.recv_line.side_effect = ["0", "selected", "12", "invalid"]
        with self.assertLogs("xytd_cam.core.genesis_client", "INFO") as logs:
            self.assertEqual(self.client.aux("set_group", group="17"), ("0", "selected"))
            self.assertEqual(self.client.aux("set_group", group="0"), ("12", "invalid"))
        self.assertEqual(self.transport.send_line.call_args_list, [
            call("@%#%@AUX set_group,group=17"), call("@%#%@AUX set_group,group=0"),
        ])
        self.assertEqual(self.transport.recv_line.call_count, 4)
        self.assertIn("AUX set_group,group=0 status=12", logs.output[-1])

    def test_switches_do_not_read(self):
        self.client.vof()
        self.client.von()
        self.client.su_on()
        self.client.su_off()
        self.transport.recv_line.assert_not_called()
        self.assertEqual(self.transport.send_line.call_args_list, [
            call(f"@%#%@{key} ") for key in ("VOF", "VON", "SU_ON", "SU_OFF")
        ])

    def test_interactive_reads_three(self):
        self.transport.recv_line.side_effect = ["0", "", "OK", "1", "info", "10 5"]
        self.assertEqual(self.client.pause("wait"), ("0", "", "OK"))
        self.assertEqual(self.client.mouse("point"), ("1", "info", "10 5"))
        self.assertEqual(self.transport.send_line.call_args_list, [
            call("@%#%@PAUSE wait"), call("@%#%@MOUSE point")
        ])

    def test_pipe_lf_and_eof(self):
        out = io.BytesIO()
        with patch.object(sys, "stdout", buffer=out), patch.object(
            sys, "stdin", buffer=io.BytesIO(b"0\r\n\n")
        ):
            pipe = PipeTransport()
            pipe.send_line("@%#%@COM clear_layers")
            self.assertEqual(out.getvalue(), b"@%#%@COM clear_layers\n")
            self.assertEqual((pipe.recv_line(), pipe.recv_line()), ("0", ""))
            with self.assertRaises(EOFError):
                pipe.recv_line()
            pipe.close()
        self.assertFalse(out.closed)

    @patch("socket.create_connection")
    def test_interactive_truncated_reply_disables_socket_writes_including_close(self, connect):
        sock = connect.return_value
        sock.makefile.return_value = io.BytesIO(b"END\n0\n\n10 5")
        with patch.dict(os.environ, {}), self.assertLogs("xytd_cam.core.genesis_client", "ERROR"):
            client = GenesisClient(host="localhost")
            with self.assertRaisesRegex(GenesisCommunicationError, "MOUSE"):
                client.mouse("point")
            client.close()
        self.assertEqual(sock.sendall.call_args_list, [
            call(b"@%#%@GETENVIRONMENT \n"), call(b"@%#%@MOUSE point\n"),
        ])
        sock.close.assert_called_once()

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
