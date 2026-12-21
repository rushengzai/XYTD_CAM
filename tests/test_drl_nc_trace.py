from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from scripts.drl_nc_trace import check_nc_selection, compare_nc_conditions, format_nc_trace, read_nc_trace
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.core.logging_utils import _DailyLog


_MACHINE = "ncd_set_machine,thickness=0,machine=sample"
_MM = "ncset_units,units=mm"
_AUTO = "ncd_auto_all,create_drill=no"
_REGISTER = "ncd_register,xscale=1.00001,yscale=1.0003,mirror=no,angle=0"
_FULL_REGISTER = _REGISTER + ",xorigin=0,yorigin=0,xoff=-.05,yoff=+2.0,xscale_o=0,yscale_o=0,version=1"
_CREATE = "ncd_cre_drill"
_EXPORT = "ncd_ncf_export,stage=1,name=private name.DRL,dir=//private/share,split=1"
_SINGLE = [_MACHINE, _MM, _AUTO, _REGISTER, _CREATE, _EXPORT]
_COMPLETE = [_MACHINE, _MM, _AUTO, _FULL_REGISTER, _CREATE, _EXPORT]
_TRIPLE = [_MACHINE, _MM, _AUTO, _MM, _FULL_REGISTER, _CREATE, _MM, _EXPORT]
_CUR = "ncset_cur,ncset=selected,layer=drill_,step=pnl,job=private_job"
_EMPTY = _CUR.replace("ncset=selected", "ncset=")


def _log(*commands: str, group: str = "7") -> str:
    return "".join(f"***********COMMAND    test\r\n{cmd} ({group})\r\n" for cmd in commands)


def _com(*commands: str) -> str:
    return "".join(f"COM {command} status=0\n" for command in commands)


class NcTraceTests(unittest.TestCase):
    def read_log(self, text):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            path = Path(tmp) / "synthetic.log"
            path.write_bytes(text.encode("utf-8-sig"))
            return read_nc_trace(path)

    def selection(self, text):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            path = Path(tmp) / "synthetic.log"
            path.write_bytes(text.encode("utf-8-sig"))
            issues = check_nc_selection(path, job="private_job", step="pnl", layer="drill_", ncset="selected")
            self.assertNotIn("private", repr(issues))
            return issues

    def test_selection_is_optional_and_does_not_enter_trace_or_diagnostics(self):
        self.assertEqual(self.selection(_com(*_COMPLETE)), ())
        self.assertEqual(self.selection(_com("ncd_get_current", *_COMPLETE)), ())
        self.assertIn("job", str(self.selection(_com("ncd_get_current,job=other", *_COMPLETE))))
        data = _com(_EMPTY, _CUR, "ncd_get_current", *_COMPLETE)
        self.assertEqual(self.selection(data), ())
        trace, = self.read_log(data)
        self.assertEqual(trace.sequence, "single")
        self.assertNotIn("private", repr(trace) + format_nc_trace(trace))
        self.assertEqual(self.selection(_com(_CUR, *_COMPLETE, _EMPTY)), ())

    def test_selection_rejects_conflicts_duplicates_empty_final_or_missing_fields(self):
        for change, expected in (
            (_CUR.replace("private_job", "private_other"), "job"),
            (_CUR.replace("step=pnl", "step=private_step"), "step"),
            (_CUR.replace("layer=drill_", "layer=private_layer"), "layer"),
            (_CUR.replace("ncset=selected", "ncset=private_set"), "ncset"),
            (_CUR + ",layer=drill_", "重复"),
            (_CUR.replace(",step=pnl", ""), "step"),
            (_EMPTY, "最终 ncset_cur"),
            ("ncset_delete,name=selected", "最终 ncset_cur"),
            ("ncd_get_current,job=private_job,step=pnl,layer=private_layer,ncset=selected", "layer"),
            ("ncset_create,name=private_other", "name"),
        ):
            with self.subTest(field=expected):
                self.assertIn(expected, str(self.selection(_com(_CUR, change, *_COMPLETE))))

    def test_selection_missing_nonzero_and_interrupted_replies_survive_a_later_success(self):
        for command in ("ncd_get_current,job=other", "ncset_create,name=other"):
            self.assertIn("499", str(self.selection(f"COM {command} status=499\n" + _com(*_COMPLETE))))
        for reply, reason in (("", "未确认"), (" status=bad", "未确认"), (" status=302", "302"),
                              (" 通信失败（状态码 0）", "通信失败")):
            with self.subTest(reply=reply):
                text = f"2026-12-19 13:01:02,100 ERROR xytd_cam.core.genesis_client COM {_EMPTY}{reply}\n"
                self.assertIn(reason, str(self.selection(text + _com(_CUR, *_COMPLETE))))
        self.assertIn("残缺", str(self.selection("***********COMMAND test\n" + _CUR + "\n" + _log(*_COMPLETE))))
        self.assertIn("残缺", str(self.selection(_com(_CUR.replace("cur,", "cur "), *_COMPLETE))))
        self.assertIn("未见", str(self.selection(_com(_CUR))))

    def test_selection_matches_create_in_auxiliary_group_but_not_across_process_or_group(self):
        def genesis(*cmds, group="3", pid="8"):
            return _log(*cmds, group=group).replace("test", f"GFX {pid} 1 99.01(1)(02) Windows")

        select = genesis(_EMPTY, "info,out_file=//private/share", _CUR)
        create = genesis("ncset_create,name=selected", group="-1")
        self.assertEqual(self.selection(select + create + genesis(*_TRIPLE)), ())
        for ending in (genesis(*_COMPLETE, group="4"), genesis(*_COMPLETE, pid="9"), _com(*_COMPLETE),
                       genesis("ncset_create,name=selected", group="-1", pid="9") + genesis(*_COMPLETE)):
            self.assertIn("GFX", str(self.selection(select + ending)))
        self.assertIn("ERROR", str(self.selection(select + "***********ERROR test\n" + create + genesis(*_COMPLETE))))

    def test_genesis_sequence_preserves_registration_and_redacts_paths(self):
        single, triple = self.read_log(
            _log(*_SINGLE) + _log(_MACHINE, _MM, _AUTO, _MM, _REGISTER, _CREATE, "disp_on",
                                  "origin_on", _MM, "disp_on", "origin_on", _EXPORT)
        )
        self.assertEqual((single.sequence, triple.sequence), ("single", "triple"))
        self.assertEqual((single.units, triple.units), (("mm",), ("mm",) * 3))
        self.assertEqual([cmd.line for cmd in single.commands], list(range(2, 13, 2)))
        self.assertEqual([cmd.line for cmd in triple.commands], [14, 16, 18, 20, 22, 24, 30, 36])
        self.assertTrue(all(cmd.status is None for cmd in triple.commands))
        self.assertTrue(triple.has_export_command)
        self.assertEqual(triple.commands[-1].params, {"stage": "1", "split": "1"})
        self.assertEqual(triple.machine, "sample")
        report = format_nc_trace(triple)
        self.assertIn("xscale=1.00001,yscale=1.0003,mirror=no,angle=0", report)
        self.assertIn("COM 状态 未知", report)
        self.assertNotIn("private", repr(triple) + report)
        self.assertNotIn("成功", report)

    def test_first_error_retained_after_export_and_unrelated_notice_excluded(self):
        trace, = self.read_log(
            _log(_MACHINE) + "Status raised : module - synthetic.c, line - 42\n"
            "***********ERROR      test\nexample\n" + _log(*_SINGLE[1:-1])
            + "***********WARNING test\nwarning\n" + _log(_EXPORT)
            + "***********ERROR      test\nlater\n" + _log("display_layer")
            + "***********ERROR test\nunrelated\n"
        )
        self.assertEqual(trace.commands[0].notices, [(3, "Status raised"), (4, "ERROR")])
        self.assertEqual(trace.commands[-2].notices, [(14, "WARNING")])
        self.assertEqual(trace.commands[-1].notices, [(18, "ERROR")])
        self.assertEqual(trace.first_error, "第 4 行 ncd_set_machine 指令后出现 ERROR")
        self.assertTrue(trace.has_export_command)
        self.assertIn(trace.first_error, format_nc_trace(trace))

    def test_trace_boundaries_do_not_fill_missing_machine(self):
        for boundary in ("ncset_cur", "editor_page_close", "ncset_create"):
            with self.subTest(boundary=boundary):
                start, end = self.read_log(_log(_MACHINE, boundary, *_SINGLE[1:]))
                self.assertFalse(start.has_export_command)
                self.assertIsNone(end.machine)
                self.assertEqual(end.sequence, "other")
        first, second, third = self.read_log(_log(_MACHINE, _MACHINE) + _log(*_SINGLE[1:], group="9"))
        self.assertEqual((first.group, second.group, third.group), ("7", "7", "9"))
        self.assertIsNone(third.machine)
        self.assertIn("机台 未知", format_nc_trace(third))

    def test_gfx_header_distinguishes_process_and_version_within_group(self):
        first, second, third = self.read_log(
            _log(_MACHINE, _MM).replace("test", "GFX 10 1 99.01(1)(02) Windows")
            + _log(_AUTO).replace("test", "GFX 11 1 99.01(1)(02) Windows")
            + _log(_EXPORT).replace("test", "GFX 11 1 99.02(2)(03) Windows")
        )
        self.assertEqual(first.gfx_version, second.gfx_version)
        self.assertEqual(first.units, ("mm",))
        self.assertIn("GFX 99.02(2)(03)", format_nc_trace(third))
        self.assertIsNone(third.machine)

    def test_counts_alone_and_stack_frames_are_not_confirmation(self):
        for middle in ([_MM, _MM, _MM, _AUTO], [_AUTO, _MM],
                       ["ncset_units,units=inch", _AUTO], [_MM + ",units=mm", _AUTO]):
            with self.subTest(middle=middle):
                trace, = self.read_log(_log(_MACHINE, *middle, _REGISTER, _CREATE)
                                       + "Status raised : module - demo.c, line - 7\n" + _log(_EXPORT))
                self.assertEqual(trace.sequence, "other")
                self.assertIsNone(trace.first_error)
                self.assertIsNone(trace.commands[-2].status)

    def test_xytd_com_status_and_interrupted_reply(self):
        prefix = "2026-12-19 10:00:00,000 {} xytd_cam.core.genesis_client COM "
        first, second, third = self.read_log(
            prefix.format("INFO") + _MACHINE + " status=402003\n"
            + prefix.format("ERROR") + _MM + " 通信失败\n"
            + prefix.format("ERROR") + _MACHINE + " 通信失败（状态码 33）\n"
            + "".join(f"COM {cmd} status=0\n" for cmd in _SINGLE)
        )
        self.assertEqual(first.first_error, "第 1 行 ncd_set_machine COM 状态 402003")
        self.assertTrue(first.commands[1].disconnected)
        self.assertIsNone(first.commands[1].status)
        self.assertIn("通信失败", second.first_error)
        self.assertEqual(second.commands[0].status, "33")
        self.assertEqual(third.sequence, "single")
        self.assertIsNone(third.first_error)
        self.assertNotIn("成功", format_nc_trace(third))

    def test_actual_client_and_daily_log_formatter_with_fake_pipe(self):
        transport = Mock()
        transport.recv_line.side_effect = ["402003", "private answer", "0", EOFError()]
        client = GenesisClient(transport)
        with self.assertLogs("xytd_cam.core.genesis_client", "INFO") as log:
            client.com("ncd_set_machine", thickness=0, machine="sample")
            with self.assertRaises(GenesisCommunicationError):
                client.com("ncset_units", units="mm")
        # 复用正式日志格式，仅在内存格式化，不调用 emit。
        formatter = _DailyLog(Path("."))
        trace, = self.read_log("\n".join(formatter.format(record) for record in log.records))
        self.assertEqual([cmd.status for cmd in trace.commands], ["402003", "0"])
        self.assertTrue(trace.commands[-1].disconnected)
        self.assertNotIn("private", format_nc_trace(trace))

    def test_intermediate_display_origin_errors_are_not_hidden_by_export(self):
        for command, error in (("origin_on status=17", "origin_on COM 状态 17"),
                               ("disp_on 通信失败", "disp_on 通信失败")):
            with self.subTest(command=command):
                trace, = self.read_log(_com(*_COMPLETE[:-1], "disp_on") + f"COM {command}\n"
                                       + "COM origin_on status=99\n" + _com(_EXPORT))
                self.assertEqual(trace.first_error, f"第 7 行 {error}")
                self.assertTrue(trace.has_export_command)
                self.assertEqual(trace.sequence, "other")
                self.assertEqual(trace.missing_parameters, ())
                self.assertIn(trace.first_error, format_nc_trace(trace))
        normal, = self.read_log(_com(*_COMPLETE[:-1], "disp_on", "origin_on", _EXPORT))
        self.assertEqual(normal.sequence, "single")
        self.assertEqual(normal.missing_parameters, ())

    def test_genesis_notices_on_intermediate_commands_have_their_own_locations(self):
        trace, = self.read_log(_log("disp_on", *_COMPLETE[:-1], "origin_on")
                               + "***********WARNING test\n" + _log("disp_on")
                               + "***********ERROR test\n" + _log(_EXPORT, "origin_on"))
        self.assertEqual(trace.commands[-3].notices, [(15, "WARNING")])
        self.assertEqual(trace.commands[-2].notices, [(18, "ERROR")])
        self.assertEqual(trace.first_error, "第 18 行 disp_on 指令后出现 ERROR")
        self.assertTrue(trace.has_export_command)
        self.assertEqual(trace.missing_parameters, ())

    def test_malformed_com_record_kept_as_unknown_and_ends_segment(self):
        for body in ("COM ncset_units,units=inch status=", "COM origin_on status=bad",
                     "2026-12-19 10:00:00,000 INFO xytd_cam.core.genesis_client COM disp_on"):
            with self.subTest(body=body):
                before, after = self.read_log(_com(*_COMPLETE[:-1]) + body + "\n" + _com(_EXPORT))
                self.assertFalse(before.has_export_command)
                self.assertIsNone(before.commands[-1].status)
                self.assertFalse(before.commands[-1].disconnected)
                self.assertIsNone(after.machine)
                self.assertTrue(after.has_export_command)
                self.assertEqual(after.sequence, "other")
                if "ncset_units" in body:
                    self.assertEqual(before.units, ("mm", "inch"))

    def test_only_well_formed_parameters_are_reported_as_known(self):
        trace, = self.read_log(_log("ncd_set_machine,machine=demo,thickness=-Inf",
                                    "ncset_units,units=bogus", "ncd_auto_all,create_drill=1",
                                    _FULL_REGISTER.replace("1.00001", "NaN").replace("mirror=no", "mirror=??")
                                    .replace("angle=0", "angle=0.0.0").replace("version=1", "version=1.2"),
                                    _CREATE, "ncd_ncf_export,stage=notanumber,split=oops"))
        self.assertEqual(trace.missing_parameters, (
            "第 2 行 thickness", "第 4 行 units", "第 6 行 create_drill", "第 8 行 xscale",
            "第 8 行 version", "第 8 行 mirror", "第 8 行 angle", "第 12 行 stage", "第 12 行 split",
        ))
        self.assertEqual(trace.commands[-1].params, {"stage": "?", "split": "?"})
        self.assertIn("xscale=?,yscale=1.0003", format_nc_trace(trace))
        self.assertIn("xoff=-.05,yoff=+2.0", format_nc_trace(trace))

    def test_unframed_payloads_and_synthetic_app_log_do_not_extend_genesis(self):
        self.assertEqual(self.read_log(_MACHINE + " (7)\nnoise COM " + _EXPORT + " status=0\n"), ())
        genesis, app = self.read_log(_log(_MACHINE) + f"COM {_EXPORT} status=0\n")
        self.assertEqual((genesis.source, app.source), ("Genesis", "XYTD"))
        self.assertIsNone(app.machine)

    def test_controlled_pairs_compare_values_and_accept_either_units_order(self):
        single, triple, other = self.read_log(
            _com(*_COMPLETE)
            + _com(*_TRIPLE).replace("xoff=-.05", "xoff=-0.0500").replace("angle=0", "angle=-0.0")
            .replace("1.00001", "1.000010").replace("version=1", "version=01")
            + _com(*_TRIPLE).replace("machine=sample", "machine=other")
        )
        self.assertEqual(compare_nc_conditions(single, triple, vary="units"), ())
        self.assertEqual(compare_nc_conditions(triple, single, vary="units"), ())
        self.assertEqual(compare_nc_conditions(triple, other, vary="machine"), ())
        for left, right, vary, reason in (
            (single, other, "units", "machine 不一致"),
            (single, other, "machine", "设 mm 次数"),
            (single, single, "units", "一次 mm 和三次 mm"),
            (triple, triple, "machine", "不同机台"),
        ):
            with self.subTest(vary=vary, reason=reason):
                issues = compare_nc_conditions(left, right, vary=vary)
                self.assertEqual(len(issues), 1)
                self.assertIn(reason, issues[0])
        with self.assertRaisesRegex(ValueError, "units 或 machine"):
            compare_nc_conditions(single, triple, vary="both")

    def test_controlled_pairs_cover_all_nc_fields_with_exact_decimal_scale(self):
        changed = _com(
            "ncd_set_machine,thickness=.1,machine=sample", _MM, "ncd_auto_all,create_drill=yes", _MM,
            "ncd_register,xscale=1.00001000000000000000000000000001,yscale=1,mirror=yes,angle=180,"
            "xorigin=1,yorigin=2,xoff=0,yoff=0,xscale_o=1,yscale_o=1,version=2",
            _CREATE, _MM, "ncd_ncf_export,stage=2,split=2",
        )
        single, triple = self.read_log(_com(*_COMPLETE) + changed)
        issues = compare_nc_conditions(single, triple, vary="units")
        fields = ("thickness", "create_drill", "xscale", "yscale", "xorigin", "yorigin", "xoff", "yoff",
                  "xscale_o", "yscale_o", "version", "mirror", "angle", "stage", "split")
        self.assertEqual(len(issues), len(fields))
        for key in fields:
            self.assertIn(f" {key} 不一致", "\n".join(issues))
        self.assertIn("基准第 4 行 1.00001，对照第 11 行 1.00001000000000000000000000000001", issues[2])
        self.assertNotIn("private", repr(issues))

    def test_controlled_pairs_reject_truncation_misordered_mm_and_unknown_parameters(self):
        single, incomplete, misplaced, missing = self.read_log(
            _com(*_COMPLETE) + _com(*_TRIPLE[:-1])
            + _com(_MACHINE, _MM, _MM, _AUTO, _FULL_REGISTER, _CREATE, _MM, _EXPORT)
            + _com(*_TRIPLE).replace(",version=1", "").replace("angle=0", "angle=0,angle=0")
        )
        for other in (incomplete, misplaced):
            self.assertIn("对照 NC 指令", compare_nc_conditions(single, other, vary="units")[0])
        issues = compare_nc_conditions(single, missing, vary="units")
        self.assertIn("对照 NC 参数未确认", issues[0])
        self.assertIn("version", issues[0])
        self.assertIn("angle", issues[0])

    def test_controlled_pairs_keep_notices_failures_and_gfx_separate_from_group(self):
        base = _log(*_COMPLETE, group="1").replace("test", "GFX 1 1 99.01(1)(02) Windows")
        other = _log(*_TRIPLE, group="99").replace("test", "GFX 9 1 99.01(1)(02) Windows")
        single, triple, changed, warning, failed = self.read_log(
            base + other + other.replace("99.01", "99.02")
            + other + "Status raised : synthetic 77\n***********WARNING test\n***********ERROR test\n"
            + _com(*_TRIPLE).replace("status=0", "status=402003", 1).replace("split=1 status=0", "split=1 通信失败")
        )
        self.assertEqual(compare_nc_conditions(single, triple, vary="units"), ())
        self.assertIn("99.02", compare_nc_conditions(single, changed, vary="units")[0])
        problems = "\n".join(compare_nc_conditions(single, warning, vary="units"))
        for kind in ("WARNING", "ERROR", "Status raised"):
            self.assertIn(kind, problems)
        self.assertNotIn("COM 状态", problems)
        problems = "\n".join(compare_nc_conditions(failed, single, vary="units"))
        self.assertIn("基准", problems)
        self.assertIn("402003", problems)
        self.assertIn("通信失败", problems)
        self.assertIn("GFX 版本", problems)
