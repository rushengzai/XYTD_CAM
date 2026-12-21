"""隔离试验资料均在仓库内用合成输入创建，无现场依赖。"""

import json
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.drl_hook_check import Report
from scripts.drl_prototype import sample_drl
from scripts.drl_run_check import check_runs


_COMMON = "set ncMACHINE=(fixture)\nset ncLAYER=(drill_)\nset ncSET=(nc1)\n"
_TABLE = _COMMON + """set ncSHAPE=(hole slot hole)
set ncSIZE=(254 254 254)
set ncCOUNT=(2 1 1)
set ncDESIGNATOR=(a b c)
"""
_OUTPUT = _COMMON + """set ncNUM_STAGES=(1)
set ncNUM_SPLITS=(1)
set ncSTAGE=(1)
set ncSPLIT=(1)
set ncFORMAT=(Excellon2)
set ncUNITS=(mm)
set ncTOOL_UNITS=(mm)
set ncNF=(3.3)
set ncTOOL_NUM=(1 2)
set ncTOOL_SIZE=(254 254)
set ncTOOL_SIZE2=(.254 .254)
set ncTOOL_HITS=(3 1)
set ncHEADER_PATH=('/unavailable/head')
set ncEOF_PATH=('/unavailable/end')
set ncTOOL_CHANGE=(/unavailable/t1 /unavailable/t2)
set ncTOOL_FINISH=("" "")
"""
_MM = "ncset_units,units=mm"
_COMMANDS = ["ncd_set_machine,machine=fixture,thickness=0", _MM, "ncd_auto_all,create_drill=no",
             "ncd_register,xscale=1.00001,yscale=1.0003,xorigin=0,yorigin=0,xoff=0,yoff=0,"
             "xscale_o=0,yscale_o=0,version=1,angle=0,mirror=no",
             "ncd_cre_drill", "ncd_ncf_export,stage=1,split=1"]


def _make_run(folder, *, machine="fixture", triple=False):
    folder.mkdir()
    meta = dict(run_id=folder.name, genesis_version="03.05(187654)(05)", machine=machine,
                machine_source=machine + "-v1", drlopti=True, job="demo", revision="sample-1",
                step="pnl", layer="drill_", ncset="nc1", diameters_mm=["0.254"] * 3,
                calls=[dict(hook="set_table", argv=["/unavailable/input", "result"], exit_code=0),
                       dict(hook="out_file", argv=["source", ""], exit_code=0)])
    (folder / "run.json").write_text(json.dumps(meta), encoding="utf-8")
    commands = list(_COMMANDS)
    if triple:
        commands.insert(3, _MM)
        commands.insert(-1, _MM)
    trace = "".join(f"COM {line} status=0\n" for line in commands)
    for name, text in (("trace.log", trace), ("set_table.csh", _TABLE), ("out_file.csh", _OUTPUT)):
        (folder / name).write_bytes(text.replace("fixture", machine).encode())
    table = "".join(f'{i} 10 n regular 0 0 machine 1 sep 0 "" 0\n' for i in (3, 1, 2))
    (folder / "set_table.txt").write_bytes(table.encode())
    raw = sample_drl(scaled=True)
    (folder / "output.DRL").write_bytes(raw)
    blocks = folder / "blocks"
    blocks.mkdir()
    for name, data in (("head", raw[:raw.index(b"T01\n")]), ("t1", b"T01\n"), ("t2", b"T02\n"), ("end", b"M30\r\n")):
        (blocks / name).write_bytes(data)
    return meta


def _numbered(folder, meta, count=3):
    table, output = meta["calls"]
    diameters = meta.pop("diameters_mm")
    calls = []
    for pos in range(1, count + 1):
        name = f"{pos:03d}"
        (folder / name).mkdir()
        for filename in ("set_table.csh", "set_table.txt"):
            (folder / name / filename).write_bytes((folder / filename).read_bytes())
        (folder / name / "set_table.log").write_bytes(b"ok\n")
        calls.append(dict(table, evidence_dir=name, diameters_mm=diameters.copy()))
    (folder / "set_table.csh").unlink()
    (folder / "set_table.txt").unlink()
    meta["calls"] = calls + [output]
    (folder / "run.json").write_text(json.dumps(meta), encoding="utf-8")


class RunCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        self.a, self.b = Path(temp.name) / "a", Path(temp.name) / "b"
        self.meta = _make_run(self.a)

    def rewrite(self):
        (self.a / "run.json").write_text(json.dumps(self.meta), encoding="utf-8")

    def test_one_run_preserves_input_and_output_identities_and_all_bytes(self):
        before = {p: p.read_bytes() for p in self.a.rglob("*") if p.is_file()}
        report = check_runs(self.a)
        self.assertEqual(report.issues, [])
        text = "\n".join(report.details)
        for expected in ("原行 3", "tool_size 全表候选单位 mil", "ncTOOL_SIZE 全表候选单位 μm",
                         "ncTOOL_SIZE2 全表候选单位 mm", "4/4", "不能证明", "$2 记录为空字符串"):
            self.assertIn(expected, text)
        self.assertNotIn("/unavailable", text)
        self.assertEqual({p: p.read_bytes() for p in self.a.rglob("*") if p.is_file()}, before)

    def test_slot_reference_requires_complete_independent_reports(self):
        _make_run(self.b)
        with self.assertRaisesRegex(ValueError, "完整报告"):
            check_runs(self.a, slot_reference=self.b)
        issues = check_runs(self.a, slot_reference=self.b, reports=True).issues
        self.assertIn("补偿前实录未通过核对", str(issues))
        self.assertIn("补偿前 ", str(issues))

    def test_numbered_tables_are_checked_individually_never_summed_or_selected(self):
        _numbered(self.a, self.meta, 5)
        report = check_runs(self.a)
        self.assertEqual(report.issues, [])
        text = "\n".join(report.details)
        self.assertEqual(text.count("ncCOUNT 合计 4，成品 4，一致"), 5)
        self.assertEqual(text.count("同轮 set_table 输入行数据"), 4)
        for pos in ("001", "002", "003", "004", "005"):
            self.assertIn(f"配刀 {pos} 原行 3", text)
        (self.a / "002/set_table.csh").write_bytes(_TABLE.replace("nc1", "nc1+1").encode())
        (self.a / "003/set_table.csh").write_bytes(_TABLE.replace("2 1 1", "8 1 1").encode())
        (self.a / "003/set_table.txt").write_bytes(b"1 10\n")
        (self.a / "004/set_table.log").write_bytes(b"csl_com - 280001 - Internal Error\n")
        self.meta["calls"][4]["program_exit_code"] = 7
        self.rewrite()
        report = check_runs(self.a)
        self.assertIn("配刀 002 set_table.csh ncSET=nc1+1", report.details)
        issues = "\n".join(report.issues)
        for marker in ("配刀 002 set_table.csh ncSET", "配刀 003 254 μm 圆孔 配刀 ncCOUNT 合计 9",
                       "配刀 003 set_table 无法核对", "配刀 004 set_table 控制台", "内部程序退出码 7"):
            self.assertIn(marker, issues)

    def test_report_mode_requires_the_native_rows_and_checks_each_call_independently(self):
        _numbered(self.a, self.meta, 5)
        sets = ("nc1", "nc1+1", "nc1", "nc1+1", "nc1")
        for i, name in enumerate(sets, 1):
            table = self.a / f"{i:03d}"
            inputs = (_TABLE.replace("nc1", name).replace("hole slot hole", "text slot hole")
                      .replace("2 1 1", "1 1 1") + "set ncTYPE=(Nplate Plate Plate)\n"
                      "set ncFINISH_SIZE=(0 254 -1)\nset ncSLOTLEN=(.45 1 0)\n")
            (table / "set_table.csh").write_bytes(inputs.encode())
            result = "".join(f"{idx} 254 n regular 300 85 machine 1 sep 500 {idx} 254 {t} {t} 400\n"
                             for idx, t in enumerate((1, 1, 2), 1))
            (table / "set_table.txt").write_bytes(result.encode())
        info = (_OUTPUT.replace(".254 .254", ".2540 .2540") + "set ncTOOL_SLOT=(yes no)\n"
                "set ncTOOL_NIBBLE=(no no)\n")
        (self.a / "out_file.csh").write_bytes(info.encode())
        reports = self.a / "reports"
        reports.mkdir()
        tool = reports / "tools-mm.txt"
        tool.write_bytes(b"set gTOOLcount=(1 1 2)\nset gTOOLshape=(hole slot hole)\n"
                         b"set gTOOLtype=(plated plated non_plated)\nset gTOOLfinish_size=(0 254 0)\n"
                         b"set gTOOLdrill_size=(254 254 254)\n")
        (reports / "table.txt").write_bytes(b"set ncrepSIZE=(254 254 254)\nset ncrepHITS=(2 1 1)\n"
                b"set ncrepSHAPE=(text slot hole)\nset ncrepTYPE=(Nplate Plate Plate)\n"
                b"set ncrepFINISH_SIZE=(-1 254 -1)\nset ncrepTOOL=(1 1 2)\n"
                b"set ncrepSTEP=(.overlay .overlay .overlay)\n")
        self.assertIn("存在未核实的 ncSHAPE", str(check_runs(self.a).issues))
        with patch("scripts.drl_nc_cycle.read_cycle", return_value=SimpleNamespace(sets=sets)), \
                patch("scripts.drl_nc_cycle.check_nc_cycle", return_value=(Report(), frozenset())):
            report = check_runs(self.a, reports=True)
            self.assertEqual(report.issues, [])
            self.assertEqual(sum("1 个文字对象展开为 2 个圆孔" in s for s in report.details), 5)
            with tempfile.TemporaryDirectory(dir=self.a.parent) as tmp:
                prior = shutil.copytree(self.a, Path(tmp) / "prior")
                for change, reason in (({}, "另一轮"), (dict(run_id="before", revision="other"), "同版"),
                                       (dict(run_id="before"), "仅用于 381")):
                    (prior / "run.json").write_text(json.dumps(dict(self.meta, **change)), encoding="utf-8")
                    with self.subTest(change=change):
                        self.assertIn(reason, str(check_runs(self.a, reports=True, slot_reference=prior).issues))
            self.meta["calls"][2]["diameters_mm"][0] = "0.25401"
            self.rewrite()
            report = check_runs(self.a, reports=True)
            self.assertIn("配刀 003 TOOL 与 NC 逐行关联", str(report.issues))
            self.assertIn("配刀 005 原行 1 T01", str(report.details))
            os.link(tool, self.b)
            report = check_runs(self.a, reports=True)
            self.assertIn("拒绝链接", str(report.issues))
            self.assertIn("存在未核实的 ncSHAPE", str(report.issues))
            tool.unlink()
            self.assertIn("缺少 reports/tools-mm.txt", str(check_runs(self.a, reports=True).issues))

    def test_multicall_requires_one_evidence_dir_per_call_and_independent_diameters(self):
        self.meta["calls"].insert(0, dict(self.meta["calls"][0]))
        self.rewrite()
        self.assertIn("重复或顺序不符", str(check_runs(self.a).issues))
        self.meta["calls"].pop(0)
        _numbered(self.a, self.meta)
        self.meta["diameters_mm"] = ["0.254"] * 3
        del self.meta["calls"][0]["diameters_mm"]
        del self.meta["calls"][1]["evidence_dir"]
        (self.a / "003/set_table.log").unlink()
        (self.a / "004").mkdir()
        self.rewrite()
        issues = "\n".join(check_runs(self.a).issues)
        for marker in ("混用", "配刀 001 缺少逐行独立刀径", "缺少 evidence_dir", "未登记的配刀序号 002",
                       "配刀 003 缺少 set_table.log", "未登记的配刀序号 004"):
            self.assertIn(marker, issues)

    def test_numbered_directories_reject_arbitrary_paths_duplicates_links_and_bad_types(self):
        _numbered(self.a, self.meta)
        for name in ("001", "003", "02", 2, None, "002/", "../002", "C:/other"):
            self.meta["calls"][1]["evidence_dir"] = name
            self.rewrite()
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "evidence_dir"):
                check_runs(self.a)
        self.meta["calls"][1]["evidence_dir"] = "002"
        self.meta["calls"][-1]["evidence_dir"] = "004"
        self.rewrite()
        with self.assertRaisesRegex(ValueError, "out_file"):
            check_runs(self.a)
        del self.meta["calls"][-1]["evidence_dir"]
        self.meta["calls"][1]["diameters_mm"][0] = 0.254
        self.rewrite()
        with self.assertRaisesRegex(ValueError, "diameters_mm"):
            check_runs(self.a)
        self.meta["calls"][1]["diameters_mm"][0] = "0.254"
        self.rewrite()
        os.link(self.a / "003/set_table.txt", self.b)
        with self.assertRaisesRegex(ValueError, "链接"):
            check_runs(self.a)

    def test_incomplete_table_directory_does_not_hide_other_calls_or_fall_back(self):
        _numbered(self.a, self.meta)
        (self.a / "002").rename(self.a / "old")
        (self.a / "set_table.csh").write_bytes(_TABLE.encode())
        (self.a / "003/set_table.csh").write_bytes(_TABLE.replace("a b c", "a c b").encode())
        report = check_runs(self.a)
        for name in ("set_table.csh", "set_table.txt", "set_table.log"):
            self.assertIn(f"配刀 002 缺少 {name}", report.issues)
        self.assertIn("配刀 003 原行 3", str(report.details))
        self.assertIn("混用", str(report.issues))

    def test_numbered_pair_compares_every_input_and_result_despite_matching_drl(self):
        _numbered(self.a, self.meta)
        _numbered(self.b, _make_run(self.b, triple=True))
        for root in (self.a, self.b):
            (root / "002/set_table.csh").write_bytes(_TABLE.replace("nc1", "nc1+1").encode())
        report = check_runs(self.a, self.b, vary="units")
        self.assertEqual(len(report.issues), 2)
        self.assertIn("两轮按指定变量核对的项目未见差异", str(report.details))
        self.assertEqual(sum("两轮 set_table 输入" in line for line in report.details), 3)
        table = self.b / "002/set_table.csh"
        table.write_bytes(table.read_bytes().replace(b"a b c", b"a c b"))
        result = self.b / "003/set_table.txt"
        result.write_bytes(result.read_bytes().replace(b"regular 0 0", b"regular 0 1"))
        self.meta["calls"][0]["diameters_mm"][1] = "0.255"
        self.rewrite()
        report = check_runs(self.a, self.b, vary="units")
        self.assertIn("两份成品原始字节一致", report.details)
        self.assertNotIn("两轮按指定变量核对的项目未见差异", str(report.details))
        issues = "\n".join(report.issues)
        for marker in ("配刀 001 两轮独立刀径", "配刀 002 两轮 set_table 输入 ncDESIGNATOR",
                       "配刀 003 两轮 set_table 结果字节不同", "同轮 set_table 输入 ncDESIGNATOR"):
            self.assertIn(marker, issues)

    def test_machine_pair_accepts_numbered_records_but_requires_same_call_counts(self):
        _numbered(self.a, self.meta)
        _numbered(self.b, _make_run(self.b, machine="second"))
        for path in self.b.glob("0*/set_table.csh"):
            path.write_bytes(path.read_bytes().replace(b"254", b"10"))
        report = check_runs(self.a, self.b, vary="machine")
        self.assertEqual(report.issues, [])
        self.assertIn("除 ncMACHINE 和 ncSIZE", str(report.details))
        self.meta["calls"].pop(2)
        self.rewrite()
        self.assertIn("调用次数", str(check_runs(self.a, self.b, vary="machine").issues))

    def test_pair_distinguishes_call_evidence_from_matching_table_and_drl_bytes(self):
        _numbered(self.a, self.meta)
        _numbered(self.b, _make_run(self.b, triple=True))
        self.meta["calls"][1].update(exit_code=8, argv=["only-input"])
        self.rewrite()
        report = check_runs(self.a, self.b, vary="units")
        self.assertIn("两份成品原始字节一致", report.details)
        self.assertNotIn("两轮按指定变量核对的项目未见差异", str(report.details))
        self.assertIn("两轮第 2 次调用 set_table exit_code 未确认或不同", report.issues)
        self.assertIn("两轮第 2 次调用 set_table 实参个数不同", report.issues)

    def test_different_machines_may_use_different_intermediate_units(self):
        _make_run(self.b, machine="second")
        self.meta["diameters_mm"][0] = "0.25400"
        self.rewrite()
        path = self.b / "set_table.csh"
        path.write_bytes(path.read_bytes().replace(b"254", b"10"))
        report = check_runs(self.a, self.b, vary="machine")
        self.assertEqual(report.issues, [])
        self.assertIn("两份成品原始字节一致", report.details)
        self.assertIn("机台对照须使用不同机台", str(check_runs(self.a, self.a, vary="machine").issues))

    def test_unrelated_valid_table_cannot_pass_on_machine_and_layer_alone(self):
        table = self.a / "set_table.csh"
        table.write_bytes((_TABLE.replace("254 254 254", "2000 2000 2000")
                           .replace("2 1 1", "98 1 1") + "set ncTHICKNESS=(5)\n").encode())
        self.meta["diameters_mm"] = ["2.000"] * 3
        self.rewrite()
        text = "".join(f"{i} 2000 n regular 0 0 machine 1 sep 0 bit 0\n" for i in range(1, 4))
        (self.a / "set_table.txt").write_bytes(text.encode())
        issues = str(check_runs(self.a).issues)
        for marker in ("ncTHICKNESS", "2000 μm 圆孔 配刀 ncCOUNT 合计 99", "254 μm 槽孔"):
            self.assertIn(marker, issues)

    def test_pair_checks_arg2_presence_and_empty_block_patterns_without_path_identity(self):
        _make_run(self.b, triple=True)
        output = self.b / "out_file.csh"
        output.write_bytes(_OUTPUT.replace("/unavailable/", "/different/").encode())
        self.assertEqual(check_runs(self.a, self.b, vary="units").issues, [])
        output.write_bytes(_OUTPUT.replace('ncTOOL_FINISH=("" "")', 'ncTOOL_FINISH=("fin" "")').encode())
        (self.b / "blocks" / "fin").write_bytes(b"")
        for argv, expected in ((["src"], "实参个数"), (["src", "p"], "$2 空值状态")):
            self.meta["calls"][1]["argv"] = argv
            self.rewrite()
            issues = str(check_runs(self.a, self.b, vary="units").issues)
            self.assertIn(expected, issues)
            self.assertIn("ncTOOL_FINISH", issues)

    def test_console_first_line_keeps_errors_after_bom(self):
        (self.a / "out_file.log").write_text("csl_com - 280001 - Internal Error\n", encoding="utf-8-sig")
        self.assertIn("280001", str(check_runs(self.a).issues))

    def test_unit_pair_requires_matching_source_order_revision_and_registration(self):
        _make_run(self.b, triple=True)
        self.assertEqual(check_runs(self.a, self.b, vary="units").issues, [])
        self.meta.update(run_id="b", revision="sample-2", machine_source="another", genesis_version="different")
        self.meta["diameters_mm"][0] = "0.255"
        self.rewrite()
        table = self.a / "set_table.csh"
        table.write_text(_TABLE.replace("a b c", "a c b"), encoding="ascii")
        trace = self.a / "trace.log"
        trace.write_bytes(trace.read_bytes().replace(b"1.00001", b"1.0000"))
        issues = "\n".join(check_runs(self.a, self.b, vary="units").issues)
        for expected in ("run_id", "revision", "machine_source", "genesis_version", "ncDESIGNATOR",
                         "diameters_mm", "原行 1", "xscale 不一致"):
            self.assertIn(expected, issues)

    def test_first_hook_and_com_errors_survive_missing_artifacts(self):
        self.meta["calls"] = [dict(hook="set_table", argv=None, exit_code=9)]
        self.rewrite()
        log = self.a / "trace.log"
        log.write_bytes(log.read_bytes().replace(b"status=0", b"status=402003", 1))
        for name in ("set_table.txt", "out_file.csh", "output.DRL"):
            (self.a / name).unlink()
        issues = "\n".join(check_runs(self.a).issues)
        for expected in ("set_table 退出码 9", "argv 未记录", "调用记录缺失", "ncd_set_machine COM 状态 402003",
                         "缺少 set_table.txt", "缺少 output.DRL"):
            self.assertIn(expected, issues)
        self.assertLess(issues.index("402003"), issues.index("缺少 output.DRL"))

    def test_output_arg2_absent_empty_nonempty_and_unknown_are_distinct(self):
        call = self.meta["calls"][1]
        for argv, marker in ((["s"], "未传第二参数"), (["s", ""], "记录为空字符串"),
                             (["s", "/unavailable/end"], "逐字等于 ncEOF_PATH")):
            call["argv"] = argv
            self.rewrite()
            report = check_runs(self.a)
            self.assertEqual(report.issues, [])
            self.assertIn(marker, "\n".join(report.details))
        call.update(argv=["s", None], exit_code=None)
        self.rewrite()
        issues = "\n".join(check_runs(self.a).issues)
        self.assertIn("out_file 退出码 未知", issues)
        self.assertIn("$2 未记录", issues)

    def test_mixed_calls_and_meta_conflicts_cannot_pass(self):
        self.meta.update(drlopti=False, layer="bad", ncset="wrong", machine="untested")
        self.meta["calls"].reverse()
        self.meta["calls"].append(self.meta["calls"][0])
        self.rewrite()
        issues = "\n".join(check_runs(self.a).issues)
        for expected in ("drlopti", "重复或顺序不符", "NC 机台", "ncLAYER", "ncSET", "ncMACHINE"):
            self.assertIn(expected, issues)

    def test_job_step_and_nc_set_are_checked_where_recorded(self):
        out = self.a / "out_file.csh"
        without_set = _OUTPUT.replace("set ncSET=(nc1)\n", "")
        out.write_bytes(without_set.encode())
        self.assertEqual(check_runs(self.a).issues, [])
        out.write_bytes((without_set + "set ncJOB=(wrong)\nset ncSTEP=(child)\nset ncSET=(wrong)\n").encode())
        issues = str(check_runs(self.a).issues)
        for field in ("ncJOB", "ncSTEP", "ncSET"):
            self.assertIn("out_file.csh " + field, issues)
        out.write_bytes(without_set.encode())
        trace = self.a / "trace.log"
        trace.write_bytes(b"COM ncset_cur,ncset=nc1,layer=drill_,step=pnl,job=unexpected status=0\n"
                          + trace.read_bytes())
        issues = str(check_runs(self.a).issues)
        self.assertIn("ncset_cur", issues)
        self.assertNotIn("unexpected", issues)

    def test_genesis_trace_group_and_gfx_do_not_confirm_com_status(self):
        log = self.a / "trace.log"
        log.write_bytes("".join(f"***********COMMAND GFX 1 1 99.01(1)(02) Windows\n{cmd} (0)\n"
                                for cmd in _COMMANDS).encode())
        issues = "\n".join(check_runs(self.a).issues)
        self.assertIn("COM 状态未全部确认", issues)
        self.assertIn("GFX 版本", issues)
        log.write_bytes(log.read_bytes() * 2)
        self.assertIn("2 段 NC 记录", str(check_runs(self.a).issues))

    def test_identical_drl_does_not_hide_program_failure_or_changed_process_fields(self):
        _make_run(self.b, triple=True)
        self.meta["calls"][1]["program_exit_code"] = 2
        self.rewrite()
        table = self.b / "set_table.txt"
        table.write_bytes(table.read_bytes().replace(b"regular 0 0", b"regular 1 2"))
        output = self.b / "out_file.csh"
        output.write_bytes(output.read_bytes() + b"set ncTOOL_SPEED=(5 5)\n")
        report = check_runs(self.a, self.b, vary="units")
        self.assertIn("两份成品原始字节一致", report.details)
        for marker in ("内部程序退出码 2", "set_table 结果字节不同", "ncTOOL_SPEED"):
            self.assertIn(marker, str(report.issues))
        self.meta["calls"][1]["program_exit_code"] = False
        self.rewrite()
        with self.assertRaisesRegex(ValueError, "program_exit_code"):
            check_runs(self.a)

    def test_multiple_stages_partial_parameters_and_unknown_status_are_reported(self):
        log = self.a / "trace.log"
        log.write_bytes(log.read_bytes().replace(b"stage=1", b"stage=2").replace(b",angle=0", b"")[:-2])
        issues = "\n".join(check_runs(self.a).issues)
        self.assertIn("stage=1 split=1", issues)
        self.assertIn("参数不完整", issues)
        self.assertIn("COM 状态未全部确认", issues)

    def test_compares_geometry_and_bytes_separately_and_refuses_a_truncated_file(self):
        _make_run(self.b, triple=True)
        path = self.b / "output.DRL"
        raw = path.read_bytes()
        path.write_bytes(raw.replace(b"Y0.000\n", b"Y0.000\r\n"))
        report = check_runs(self.a, self.b, vary="units")
        self.assertIn("成品几何一致", str(report.details))
        self.assertIn("原始字节不同", str(report.issues))
        path.write_bytes(raw.replace(b"Y0.000", b"Y0.001"))
        report = check_runs(self.a, self.b, vary="units")
        self.assertIn("成品几何有差异", str(report.details))
        self.assertIn("首项差异", str(report.issues))
        path.write_bytes(raw[:-5])
        report = check_runs(self.a, self.b, vary="units")
        self.assertIn("M30", str(report.issues))
        self.assertIn("无法对照两轮 DRL", str(report.issues))
        self.assertNotIn("原始字节一致", str(report.details))

    def test_invalid_comparison_and_manifest_types_are_refused(self):
        for second, vary in ((self.b, None), (self.b, "both"), (None, "units")):
            with self.assertRaisesRegex(ValueError, "vary"):
                check_runs(self.a, second, vary=vary)
        self.meta["calls"][0]["exit_code"] = False
        self.rewrite()
        with self.assertRaisesRegex(ValueError, "exit_code"):
            check_runs(self.a)
        (self.a / "run.json").write_text('{"job":"a","job":"b"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重复"):
            check_runs(self.a)

    def test_hard_linked_fixed_file_is_refused_before_any_file_read(self):
        os.link(self.a / "output.DRL", self.b)
        with patch.object(Path, "read_bytes", side_effect=AssertionError), self.assertRaisesRegex(ValueError, "链接"):
            check_runs(self.a)

    def test_reparse_points_on_ancestors_root_and_blocks_are_rejected_before_read(self):
        original = Path.lstat
        for target in (self.a.parent, self.a, self.a / "blocks"):
            def fake_stat(path):
                if path == target:
                    return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                return original(path)

            with self.subTest(name=target.name), patch.object(Path, "lstat", fake_stat):
                with patch.object(Path, "read_text", side_effect=AssertionError), self.assertRaisesRegex(ValueError, "重解析点"):
                    check_runs(self.a)

    def test_bad_table_diameter_is_a_reported_gap_and_keeps_the_first_exit_code(self):
        _make_run(self.b, triple=True)
        self.meta["diameters_mm"][1] = "NaN"
        self.meta["calls"][0]["exit_code"] = 4
        self.rewrite()
        issues = "\n".join(check_runs(self.a, self.b, vary="units").issues)
        self.assertIn("退出码 4", issues)
        self.assertIn("正十进制数", issues)
        self.assertIn("无法核对两轮独立刀径", issues)

    def test_manifest_paths_never_opened_and_invalid_script_does_not_hide_hook_error(self):
        self.meta["calls"][0].update(argv=[str(self.b), "out"], exit_code=-1)
        self.rewrite()
        (self.a / "set_table.csh").write_text("source " + str(self.b), encoding="utf-8")
        issues = "\n".join(check_runs(self.a).issues)
        self.assertIn("退出码 -1", issues)
        self.assertIn("仅支持 set", issues)
        self.assertNotIn(str(self.b), issues)
