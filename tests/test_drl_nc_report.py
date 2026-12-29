"""原生汇总对照的合成记录。日志中的路径只作字符串比较。"""

import unittest

from scripts.drl_nc_report import check_nc_report
from xytd_cam.modules.drl.basics import parse_drl


_META = dict(machine="xytd_excellon_proto", run_id="sample", genesis_version="V3.5(187654) (30Aug17)",
             machine_source="66227b9b6a63c4d756f0ff698d5533c811551a46f4f4116798b6bf84704bcfd4")
_OUTPUT = dict(ncMACHINE=(_META["machine"],), ncUNITS=("mm",), ncTOOL_UNITS=("mm",), ncFORMAT=("Excellon2",),
               ncNF=("3.3",), ncTOOL_NUM=("1", "2"), ncTOOL_SIZE=("201", "1000"), ncTOOL_SPEED=("300", "300"),
               ncTOOL_FEED=("84", "84"), ncTOOL_MAX_HITS=("500", "500"), ncTOOL_HITS=("1", "2"))
_DRL = parse_drl(b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.201\r\nT02C1.000\r\n"
                 b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\nT01\nX1.000Y0.000\n"
                 b"T02\nX1.000Y1.000\nX2.000Y2.000G85X2.000Y3.000\nM30\r\n")
_TABLE = (b"1 1000 n regular 300 85 machine 1 sep 500 1 1000 2 2 400 \r\n"
          b"2 1000 n regular 300 85 machine 1 sep 500 2 1000 2 2 400 \r\n"
          b"3 201 n regular 300 85 machine 1 sep 500 3 201 1 1 400 \r\n")
_SUMMARY = (b"Tool  Tool Spindle Feed Hits Max Bits UnOpt Opt Path UnOpt Opt Time\n"
            b"      Size Speed   Rate      Hits Path Path Red(%) Time Time Red(%)\n" + b"=" * 90 + b"\n"
            b"T01 201 300.0 85.0 1 500 0.0 1.0 1.0 0.0 0.1 0.1 0.0\n"
            b"T02 1000 300.0 85.0 2 500 0.0 2.0 2.0 0.0 0.2 0.2 0.0\n" + b"-" * 90 + b"\n"
            b"Total 3 0.0 3.0 3.0 0.0 0.3 0.3 0.0\n")
_PATH = b"D:/lab/sample/lt/evidence"
_COMMANDS = (b"ncd_ncf_export,stage=1,name=output.DRL,dir=" + _PATH + b",split=1",
             b"ncd_tool_sum_report,stage=1,split=1,path=" + _PATH + b"/reports/summary.txt",
             b"ncd_tools_table,stage=1,split=1,path=" + _PATH + b"/reports/table.txt")
_TRANSCRIPT = b"".join(b"send " + tag + b" COM " + cmd + b"\n" + tag + b" 0 \n"
                       for tag, cmd in zip((b"export", b"summary", b"table"), _COMMANDS))
_EDITOR = (b"send open COM open_job,job=demo\nopen 0 \n"
           b"send editor COM open_entity,name=pnl,type=step,iconic=no,job=demo\neditor 0 1\n"
           b"send group AUX set_group,group=1\ngroup 0 \n"
           b"send select COM ncset_cur,ncset=,layer=f01_,step=pnl,job=demo\nselect 0 \n")
_EDITOR_META = dict(_META, job="demo", step="pnl", layer="f01_")
_CMD = b"***********COMMAND    20Dec2026.102148.994 GFX 113 1 03.05(187654)(05) Windows\n"
_WARNING = _CMD.replace(b"COMMAND", b"WARNING")
_WARNINGS = (_WARNING + b"Warning ! Some unrecognized lines were detected - see log file\n"
             + _WARNING + b'Line #0 not recognized : "DETECT,ON"\n'
             + _WARNING + b"Error in line: ATC,ON\nFurther error messages suppressed\n")
_STATION = (b"Script message: sample" + _CMD + _COMMANDS[0] + b" (0)\n" + _CMD + _COMMANDS[1] + b" (0)\n"
            b"\n Translating - D:/lab/sample/lt/tmp/NCD-genflex186c2.113 ...\n"
            b"The following Configuration params may affect the Input  :\n" + b"=" * 58 + b"\n"
            b"iol_drl_def_drill - 0 (Excellon)\niol_exc_use_header - no\niol_exc_g00_canc_comp - yes\n"
            b"iol_read_rout_chain - yes\niol_reset_after_tool_change - no\niol_exc_g32_g33_comp - no\n"
            b"iol_inp_sym_from_wheel - yes\n" + b"=" * 58 + b"\n"
            + _WARNINGS + _CMD + _COMMANDS[2] + b" (0)\n")


def _check(**kwargs):
    inputs = dict(meta=_META, output=_OUTPUT, drl=_DRL, tables=[_TABLE] * 5, summary=_SUMMARY,
                  station=_STATION, transcript=_TRANSCRIPT)
    return check_nc_report(**dict(inputs, **kwargs))


class NcReportTests(unittest.TestCase):
    def test_strict_readback_and_report_keep_both_feed_values_and_warning(self):
        for machine in ("lt_excellon", "xytd_excellon_proto"):
            result = _check(meta=dict(_META, machine=machine), output=dict(_OUTPUT, ncMACHINE=(machine,)))
            self.assertEqual(result.issues, [])
            detail = "\n".join(result.details)
            for token in ("2 刀 3 条", "第 6 列 85", "85.0", "ncTOOL_FEED 84", "DETECT,ON", "ATC,ON", "抑制"):
                self.assertIn(token, detail)
            self.assertNotIn("D:/lab", detail)

    def test_unknown_configuration_version_or_units_require_review(self):
        for field in ("machine", "machine_source", "genesis_version", "run_id"):
            self.assertTrue(_check(meta=dict(_META, **{field: "other"})).issues, field)
        for field in ("ncMACHINE", "ncUNITS", "ncTOOL_UNITS", "ncFORMAT", "ncNF"):
            self.assertTrue(_check(output=dict(_OUTPUT, **{field: ("other",)})).issues, field)

    def test_missing_evidence_is_never_a_pass(self):
        for field in ("summary", "station", "transcript", "output", "drl"):
            self.assertTrue(_check(**{field: None}).issues, field)
        self.assertTrue(_check(tables=[_TABLE] * 4).issues)
        self.assertTrue(_check(tables=[None] + [_TABLE] * 4).issues)

    def test_same_tool_all_rows_and_every_call_are_checked(self):
        for before, after in ((b"300 85", b"300 84"), (b"2 2 400", b"2 1 400"),
                              (b"2 2 400", b"1 1 400"), (b" 1000 ", b" 1001 ")):
            table = _TABLE.replace(before, after, 1)
            self.assertTrue(_check(tables=[table] * 5).issues)
            self.assertTrue(_check(tables=[_TABLE] * 4 + [table]).issues)

    def test_neither_numeric_tolerance_nor_rewriting_84_as_85(self):
        for field, value in (("ncTOOL_FEED", "85"), ("ncTOOL_FEED", "83"), ("ncTOOL_FEED", "84.0"),
                             ("ncTOOL_SPEED", "301"), ("ncTOOL_NUM", "2"), ("ncTOOL_HITS", "2"),
                             ("ncTOOL_SIZE", "201.01"), ("ncTOOL_MAX_HITS", "501")):
            output = dict(_OUTPUT, **{field: (value, _OUTPUT[field][1])})
            self.assertTrue(_check(output=output).issues, (field, value))
        self.assertTrue(_check(output=dict(_OUTPUT, ncTOOL_FEED=("84",))).issues)

    def test_summary_checks_column_identity_numbers_rows_and_total(self):
        for original, corrupted in ((b"Feed", b"Other"), (b"T02", b"T01"), (b"85.0", b"84.9"),
                                    (b" 201 ", b" 200 "), (b" 2 500", b" 1 500"), (b"500", b"501"),
                                    (b"Total 3", b"Total 4"), (b"1.0", b"NaN"), (b" 0.3", b"")):
            self.assertTrue(_check(summary=_SUMMARY.replace(original, corrupted, 1)).issues, original)
        self.assertTrue(_check(summary=_SUMMARY + b"Error\n").issues)

    def test_explicit_com_status_and_gfx_records_must_match(self):
        for transcript in (_TRANSCRIPT * 2, _TRANSCRIPT.replace(b"summary 0", b"summary 77"),
                           _TRANSCRIPT.replace(_PATH, b"D:/foreign"), _TRANSCRIPT + b"export -1\n"):
            self.assertTrue(_check(transcript=transcript).issues)
        for station in (_STATION * 2, _STATION.replace(_PATH, b"D:/foreign"),
                        _STATION.replace(b"GFX 113", b"GFX 122", 1), _STATION.replace(b".113 ", b".122 "),
                        _STATION.replace(b"header - no", b"header - yes")):
            self.assertTrue(_check(station=station).issues)

    def test_editor_group_is_independent_of_successful_com_status(self):
        for group in (b"0", b"1"):
            editor = _EDITOR.replace(b"editor 0 1", b"editor 0 " + group).replace(b"group=1", b"group=" + group)
            station = _STATION.replace(b" (0)", b" (" + group + b")")
            result = _check(meta=_EDITOR_META, transcript=editor + _TRANSCRIPT, station=station)
            self.assertEqual(result.issues, [])
            self.assertIn("COM 状态均为 0", str(result.details))
            self.assertIn("ATC,ON", str(result.details))

    def test_nonzero_group_requires_complete_unique_binding_before_nc_selection(self):
        station = _STATION.replace(b" (0)", b" (1)")
        for editor in (b"", _EDITOR * 2, _EDITOR + b"send other AUX set_group,group=0\nother 0\n",
                       _EDITOR + b"editor 0 1\n", _EDITOR + b"group 0\n", _EDITOR + b"select 1\n",
                       _EDITOR.replace(b"editor 0 1\n", b""), _EDITOR.replace(b"group 0 \n", b""),
                       _EDITOR.replace(b"job=demo", b"job=other"), _EDITOR.replace(b"name=pnl", b"name=edit"),
                       _EDITOR.replace(b"layer=f01_", b"layer=f02_"), _EDITOR.replace(b"editor 0 1", b"editor 0 0"),
                       _EDITOR.replace(b"editor 0 1", b"editor 1 1"), _EDITOR.replace(b"group=1", b"group=0"),
                       _EDITOR.replace(b"group AUX", b"group COM"), _EDITOR.replace(b"group 0", b"group 1"),
                       _EDITOR.replace(b"select 0", b"select 1"), _EDITOR.replace(b"open 0", b"open 1")):
            with self.subTest(editor=editor):
                self.assertTrue(_check(meta=_EDITOR_META, transcript=editor + _TRANSCRIPT, station=station).issues)
        for transcript in (_TRANSCRIPT + _EDITOR, _EDITOR + _TRANSCRIPT.replace(b"export 0", b"export 1")):
            self.assertTrue(_check(meta=_EDITOR_META, transcript=transcript, station=station).issues)
        self.assertTrue(_check(transcript=_EDITOR + _TRANSCRIPT, station=station).issues)

    def test_station_requires_one_known_group_for_all_three_commands(self):
        station = _STATION.replace(b" (0)", b" (1)")
        for command in _COMMANDS:
            wrong = station.replace(command + b" (1)", command + b" (0)")
            self.assertTrue(_check(meta=_EDITOR_META, transcript=_EDITOR + _TRANSCRIPT, station=wrong).issues)
        self.assertTrue(_check(meta=_EDITOR_META, transcript=_EDITOR + _TRANSCRIPT).issues)
        for group in (b"2", b"-1", b"01"):
            editor = _EDITOR.replace(b"editor 0 1", b"editor 0 " + group).replace(b"group=1", b"group=" + group)
            wrong = station.replace(b" (1)", b" (" + group + b")")
            self.assertTrue(_check(meta=_EDITOR_META, transcript=editor + _TRANSCRIPT, station=wrong).issues)

    def test_exact_report_interval_does_not_whitelist_other_warnings(self):
        for unexpected in (_WARNINGS + _WARNING, _WARNINGS + b"Unknown failure\n",
                           _WARNINGS.replace(b"ATC,ON", b"ATC,OFF"), _WARNINGS.replace(_WARNING, b"", 1),
                           _WARNINGS.replace(_WARNING, b"WARNING\n"), _WARNINGS.replace(b"GFX 113", b"GFX 255"),
                           _WARNING + b"Error in line: ATC,ON\n", _WARNINGS.replace(b" suppressed", b"")):
            self.assertTrue(_check(station=_STATION.replace(_WARNINGS, unexpected)).issues)
        self.assertTrue(_check(station=_STATION.replace(_COMMANDS[1], _WARNINGS + _COMMANDS[1])).issues)
        no_warnings = _check(station=_STATION.replace(_WARNINGS, b""))
        self.assertEqual(no_warnings.issues, [])
        self.assertIn("未见警告", str(no_warnings.details))

    def test_feed_error_and_unknown_warning_are_both_visible(self):
        result = _check(summary=_SUMMARY.replace(b"85.0", b"86.0"),
                        station=_STATION.replace(b"ATC,ON", b"ATC,OFF"))
        self.assertEqual(len(result.issues), 2)
        self.assertIn("进给", result.issues[0])
        self.assertIn("未知告警", result.issues[1])
