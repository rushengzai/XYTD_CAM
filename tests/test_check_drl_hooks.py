"""从静态输入到诊断与退出码。所有文件均在仓库内临时生成。"""

import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from scripts.check_drl_hooks import main
from scripts.drl_prototype import sample_drl
from test_drl_run_check import _make_run


ROOT = Path(__file__).resolve().parents[1]
_COMMON = "set ncMACHINE = (fixture)\nset ncLAYER = (drill_)\n"
_OUT = _COMMON + """
set ncNUM_STAGES = (1)
set ncNUM_SPLITS = (1)
set ncSTAGE = (1)
set ncSPLIT = (1)
set ncFORMAT = (Excellon2)
set ncUNITS = (mm)
set ncTOOL_UNITS = (mm)
set ncNF = (3.3)
set ncTOOL_NUM = (1 2)
set ncTOOL_SIZE = (254 254)
set ncTOOL_SIZE2 = (.254 .254)
set ncTOOL_HITS = (3 1)
set ncHEADER_PATH = ('/unavailable/head')
set ncEOF_PATH = ('/unavailable/end')
set ncTOOL_CHANGE = (/unavailable/t1 /unavailable/t2)
set ncTOOL_FINISH = ("" "")
"""


class HookCliTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.script = self.root / "hook.csh"

    def invoke(self, code, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            actual = main(list(map(str, args)))
        self.assertEqual(actual, code, out.getvalue() + err.getvalue())
        if code == 2:
            self.assertFalse(out.getvalue())
            return err.getvalue()
        self.assertFalse(err.getvalue())
        return out.getvalue()

    def test_table_cli_runs_in_isolated_interpreter_and_only_reads_named_files(self):
        self.script.write_bytes((_COMMON + "set ncSHAPE=(hole)\nset ncSIZE=(254)\nset ncCOUNT=(2)").encode())
        table = self.root / "table.txt"
        table.write_bytes(b'1 10 n regular 0 0 machine 1 sep 0 "" 0\r\n')
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        cmd = [sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts/check_drl_hooks.py"),
               "set_table", self.script.name, "--result", table.name, "--diameters-mm", "0.254"]
        proc = subprocess.run(cmd, cwd=self.root, capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ncSIZE 全表候选单位 μm", proc.stdout)
        self.assertIn("tool_size 全表候选单位 mil", proc.stdout)
        self.assertIn("未提供逐行独立刀径", self.invoke(1, "set_table", self.script))
        self.assertEqual({p: p.read_bytes() for p in self.root.iterdir()}, before)

    def test_scaled_prototype_cross_checks_blocks_and_refuses_missing_evidence(self):
        self.script.write_text(_OUT, encoding="ascii")
        drl = self.root / "sample.DRL"
        raw = sample_drl(scaled=True)
        drl.write_bytes(raw)
        folder = self.root / "copies"
        folder.mkdir()
        header = raw[:raw.index(b"T01\n")]
        for name, data in (("head", header), ("t1", b"T01\n"), ("t2", b"T02\n"), ("end", b"M30\r\n")):
            (folder / name).write_bytes(data)
        args = ("out_file", self.script, "--drl", drl, "--blocks", folder, "--arg2", "/unavailable/end")
        self.assertIn("逐字等于 ncEOF_PATH", self.invoke(0, *args))
        self.script.write_text(_OUT.replace('set ncTOOL_FINISH = ("" "")', ""), encoding="ascii")
        self.assertIn("ncTOOL_FINISH 缺少路径记录", self.invoke(1, *args))
        self.script.write_text(_OUT, encoding="ascii")
        drl.write_bytes(raw.replace(b"Y0.000\n", b"Y0.000\r\n"))
        self.assertIn("换行与已观察", self.invoke(1, *args))
        drl.write_bytes(raw[:-5])
        self.assertIn("M30", self.invoke(2, *args))

    def test_output_cli_distinguishes_argument_count_and_second_argument(self):
        folder = self.root / "reference"
        _make_run(folder)
        args = ("out_file", folder / "out_file.csh", "--drl", folder / "output.DRL", "--blocks", folder / "blocks")
        self.assertIn("$2 未记录", self.invoke(1, *args))
        self.assertIn("实录未传第二参数", self.invoke(0, *args, "--argc", "1"))
        self.assertIn("矛盾", self.invoke(1, *args, "--argc", "1", "--arg2="))
        self.assertIn("$2 原值未记录", self.invoke(1, *args, "--argc", "2"))
        self.assertIn("$2 记录为空字符串", self.invoke(0, *args, "--argc", "2", "--arg2="))
        self.assertIn("非负整数", self.invoke(2, *args, "--argc", "-1"))

    def test_hook_console_failure_survives_zero_exit_and_matching_blocks(self):
        folder = self.root / "trial"
        _make_run(folder)
        args = ("out_file", folder / "out_file.csh", "--drl", folder / "output.DRL",
                "--blocks", folder / "blocks", "--arg2=")
        log = folder / "out_file.log"
        log.write_bytes(b"note\nfile/dir causing error : /private/source\r\r\n"
                        b"WINDOWS fopen call error : \xff\r\nAssertion failed: example\n"
                        b"Status raised : module example, line 99\ncsl_com - 280001 - Internal Error\n")
        output = self.invoke(1, *args, "--exit-code", 0, "--hook-log", log)
        self.assertIn("实录退出码 0", output)
        self.assertIn("控制台第 2 行 file/dir causing error", output)
        self.assertIn("280001", output)
        self.assertIn("5 条异常提示", output)
        self.assertNotIn("/private/source", output)
        self.assertIn("实录退出码 2", self.invoke(1, *args, "--exit-code", 2))
        self.assertIn("不能用外层退出码", self.invoke(1, "run", folder))
        log.write_bytes(b"normal\n")
        self.assertIn("未见已知错误标记", self.invoke(0, "run", folder))

    def test_replay_uses_bytes_and_refuses_unverified_inputs(self):
        self.script.write_bytes(b"set ncMACHINE=(lt_excellon)\nset ncSET=(d_)\nset ncLAYER=(d_)\n"
                                b"set ncTHICKNESS=(0)\nset ncSHAPE=(slot)\nset ncTYPE=(PLATE)\n"
                                b"set ncTOUCH_COPPER=(no)\nset ncSIZE=(508)\nset ncFLAG=(0)\n"
                                b"set ncCOUNT=(3)\nset ncPLUS_TOL=(0)\nset ncMINUS_TOL=(0)\n"
                                b'set ncDESIGNATOR=("")\n')
        path = self.root / "table.txt"
        row = b"1 508 n regular 300 85 machine 1 sep 500 1 508 1 1 400 \r\n"
        path.write_bytes(row)
        args = ("set_table", self.script, "--result", path, "--replay")
        self.assertIn("--diameters-mm", self.invoke(2, *args))
        self.assertIn("无法按受控配刀样例复算", self.invoke(1, *args, "--diameters-mm", ".5"))
        self.assertIn("逐字节一致", self.invoke(0, *args, "--diameters-mm", ".508"))
        path.write_bytes(row.replace(b" \r\n", b"\r\n"))
        self.assertIn("结果字节不同", self.invoke(1, *args, "--diameters-mm", ".508"))

    def test_reports_requires_additional_evidence_and_keeps_default_diagnostics(self):
        folder = self.root / "reference"
        _make_run(folder)
        before = self.invoke(0, "run", folder)
        self.assertIn("待核对", self.invoke(1, "run", folder, "--reports"))
        self.assertFalse((folder / "reports").exists())
        self.assertEqual(self.invoke(0, "run", folder), before)

    def test_slot_reference_requires_complete_reports(self):
        before = self.root / "before"
        after = self.root / "after"
        _make_run(before)
        _make_run(after)
        args = ("run", after, "--slot-reference", before)
        self.assertIn("须配合完整报告", self.invoke(2, *args))
        self.assertIn("补偿前实录未通过", self.invoke(1, *args, "--reports"))

    def test_run_cli_compares_unit_trials_in_isolated_interpreter_without_writes(self):
        _make_run(self.root / "reference")
        _make_run(self.root / "candidate", triple=True)

        def snapshot():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

        before = snapshot()
        cmd = [sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts/check_drl_hooks.py"),
               "run", "reference", "candidate", "--vary", "units"]
        proc = subprocess.run(cmd, cwd=self.root, capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        for expected in ("一次 mm", "三次 mm", "两份成品原始字节一致", "仅供离线诊断"):
            self.assertIn(expected, proc.stdout)
        self.assertNotIn("/unavailable", proc.stdout)
        self.assertEqual(snapshot(), before)

    def test_run_cli_single_and_machine_comparison_preserve_exit_codes(self):
        a, b = self.root / "first", self.root / "second"
        _make_run(a)
        _make_run(b, machine="second")
        self.assertIn("set_table 退出码 0", self.invoke(0, "run", a))
        self.assertIn("两份成品原始字节一致", self.invoke(0, "run", a, b, "--vary", "machine"))
        self.assertIn("vary", self.invoke(2, "run", a, b))
        self.assertIn("vary", self.invoke(2, "run", a, "--vary", "units"))
        self.assertIn("run.json", self.invoke(2, "run", self.root))
        log = b / "trace.log"
        log.write_bytes(log.read_bytes().replace(b"status=0", b"status=402003", 1))
        self.assertIn("首个可见错误", self.invoke(1, "run", a, b, "--vary", "machine"))
        self.assertIn("COM 状态 402003", self.invoke(1, "run", b))

    def test_trace_summary_keeps_separate_logs_and_does_not_infer_status(self):
        first, second = self.root / "one", self.root / "two"
        first.write_bytes(b"***********COMMAND test\nncd_set_machine,machine=fixture,thickness=0 (1)\n")
        second.write_bytes(b"***********COMMAND test\nncd_ncf_export,stage=1,split=1 (1)\n")
        summary = self.invoke(1, "trace", first, second, "--summary")
        self.assertIn("1 段未见导出", summary)
        self.assertIn("2 段的 COM 状态未全部确认", summary)
        self.assertNotIn("ncd_set_machine", summary)
        self.assertIn("机台 未知", self.invoke(1, "trace", first, second))
        first.write_bytes(b"irrelevant\n")
        self.assertIn("未识别", self.invoke(2, "trace", first))

    def test_trace_requires_parameters_even_when_every_command_has_status_zero(self):
        log = self.root / "synthetic.log"
        lines = ["ncd_set_machine,machine=fixture,thickness=0", "ncset_units,units=mm",
                 "ncd_auto_all,create_drill=no", "ncd_register,xscale=1.00001,yscale=1.0003,xorigin=0,yorigin=0,"
                 "xoff=0,yoff=0,xscale_o=0,yscale_o=0,version=1,angle=0,mirror=no",
                 "ncd_cre_drill", "ncd_ncf_export,stage=1,split=1"]
        data = "".join(f"COM {line} status=0\n" for line in lines)
        log.write_bytes(data.encode("ascii"))
        self.assertIn("一次 mm 1 段", self.invoke(0, "trace", log))
        log.write_bytes(data.replace("machine=fixture", "machine=").encode("ascii"))
        self.assertIn("未确认参数", self.invoke(1, "trace", log))

    def test_empty_second_log_is_reported_even_if_first_log_has_commands(self):
        first, empty = self.root / "a", self.root / "b"
        first.write_bytes(b"COM ncd_set_machine,machine=fixture,thickness=0 status=0\n")
        empty.write_bytes(b"no NC commands\n")
        self.assertIn("1 份日志未识别到 NC 指令", self.invoke(1, "trace", first, empty, "--summary"))

    def test_machine_diff_and_untrusted_input_do_not_start_hook(self):
        a, b = self.root / "a", self.root / "b"
        a.write_bytes(b"hook_units = mm\n")
        b.write_bytes(b"hook_units = inch\n")
        self.assertIn("hook_units  基准=mm  对照=inch", self.invoke(1, "machine", a, b))
        self.script.write_bytes(b"source unavailable.csh\n")
        self.assertIn("第 1 行", self.invoke(2, "out_file", self.script))
        self.assertIn("无法核对", self.invoke(2, "set_table", self.root / "missing"))
