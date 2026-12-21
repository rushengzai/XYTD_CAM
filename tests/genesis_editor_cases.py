"""Genesis editor cases."""

import io
import os
import sys
from unittest.mock import call, patch
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError, PipeTransport


class _GenesisEditorCases:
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
