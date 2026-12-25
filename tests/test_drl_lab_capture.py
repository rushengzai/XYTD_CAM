"""副本采集回归，仅在临时目录构造文本和子解释器，不启动 Genesis、C Shell 或 LT。"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import drl_lab_capture as capture


class DrlLabCaptureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        self.lab = Path(temp.name)
        lab = patch.object(capture, "_LAB", self.lab)
        lab.start()
        self.addCleanup(lab.stop)
        self.site = self.lab / "trial" / "lt"
        self.hooks = self.site / "sys/hooks/ncd"
        self.hooks.mkdir(parents=True)
        self.tmp = self.site / "tmp"
        self.tmp.mkdir()
        self.evidence = self.site / "evidence"
        self.evidence.mkdir()
        self.lt = self.site / "AutoCAM.LT"
        self.lt.mkdir()
        for hook in capture._HOOKS:
            (self.lt / f"ncd_{hook}.LT.exe").write_bytes(b"fixture")
            (self.hooks / hook).write_bytes((
                "source $source_script\n"
                "if ( $ncMACHINE == 'lt_excellon') then\n"
                f"\t$GENESIS_DIR/AutoCAM.LT/ncd_{hook}.LT.exe $source_script $out_file\n"
                "\texit\nendif\n"
                "echo generic\n"
            ).encode("ascii"))

    def test_only_new_site_and_matching_both_hooks(self):
        for root in (self.lab / "20261219_A/lt", self.lab / "20261220_b/lt",
                     self.site.parent / "native", self.lab / "lt"):
            with self.subTest(root=root), self.assertRaises(ValueError):
                capture.install(root)
        original = (self.hooks / "set_table").read_bytes()
        (self.hooks / "out_file").write_bytes(b"unknown\n")
        with self.assertRaises(ValueError):
            capture.install(self.site)
        self.assertEqual((self.hooks / "set_table").read_bytes(), original)
        self.assertFalse((self.site / "captures").exists())

    def test_refuses_writing_linked_hook(self):
        hook = self.hooks / "set_table"
        os.link(hook, self.lab / "baseline")
        with self.assertRaises(ValueError):
            capture.install(self.site)
        self.assertEqual(hook.read_bytes(), (self.lab / "baseline").read_bytes())

    def test_instrument_only_lt_program_preserve_expansion_exit_and_other_branch(self):
        before = (self.hooks / "out_file").read_bytes()
        archive = capture.install(self.site)
        self.assertEqual((archive / "out_file.original").read_bytes(), before)
        installed = (self.hooks / "out_file").read_bytes()
        command = b"$GENESIS_DIR/AutoCAM.LT/ncd_out_file.LT.exe"
        self.assertTrue(installed.startswith(before.split(command)[0]))
        self.assertTrue(installed.endswith(command + before.split(command)[1]))
        self.assertIn(b'$xytd_args:q "x$argv[$xytd_i]"', installed)
        with self.assertRaises(ValueError):
            capture.install(self.site)

    def test_record_consumed_input_returned_table_blocks_side_files_and_codes(self):
        archive = capture.install(self.site)
        table = self.tmp / "source"
        result = self.tmp / "result"
        table.write_bytes(b"set ncSIZE = (201)\r\n")
        out = self.tmp / "output"
        out.write_bytes(f'set ncTOOL_CHANGE = ( "{self.tmp.as_posix()}/tool1" "" )\n'.encode("ascii"))

        def simulate(command, folder):
            (folder / "program.log").write_bytes(b"example\n")
            source = Path(command[1])
            source.unlink()
            if source == table:
                result.write_bytes(b"table \r\n")
                (folder / "exit_code").write_bytes(b"0")
                return 2
            (self.tmp / "tool1").write_bytes(b"T01\n")
            (self.tmp / "side").write_bytes(b"other")
            return 0

        args = [str(table), str(result)]
        with patch.dict(os.environ, GENESIS_DIR=str(self.site), GENESIS_TMP=str(self.tmp)), \
                patch.object(capture, "_relay", simulate), patch.object(capture, "_watch_shell"):
            self.assertEqual(capture._capture(self.site, "set_table", args, [
                str(self.lt / "ncd_set_table.LT.exe"), *args]), 2)
            self.assertEqual(capture._capture(self.site, "out_file", [str(out), ""], [
                str(self.lt / "ncd_out_file.LT.exe"), str(out)]), 0)
        calls = capture.collect(self.site, self.evidence)
        self.assertEqual(calls, [
            {"hook": "set_table", "argv": args, "exit_code": 0, "program_exit_code": 2},
            {"hook": "out_file", "argv": [str(out), ""], "exit_code": None, "program_exit_code": 0},
        ])
        self.assertEqual((self.evidence / "set_table.csh").read_bytes(), b"set ncSIZE = (201)\r\n")
        self.assertEqual((self.evidence / "set_table.txt").read_bytes(), b"table \r\n")
        self.assertEqual((self.evidence / "out_file.log").read_bytes(), b"example\n")
        self.assertEqual((self.evidence / "blocks/tool1").read_bytes(), b"T01\n")
        self.assertFalse((self.evidence / "blocks/side").exists())
        self.assertEqual((archive / "002/files/side").read_bytes(), b"other")
        with self.assertRaises(FileExistsError):
            capture.collect(self.site, self.evidence)

    def test_do_not_join_repeated_calls_or_synthesize_missing_codes(self):
        archive = capture.install(self.site)
        for argv in (["input"], ["input", ""], ["input", "output"]):
            folder = capture._new_call(archive)
            (folder / "call.json").write_text(json.dumps({"hook": "out_file", "argv": argv}))
            (folder / "out_file.csh").write_bytes(b"not a baseline")
        calls = capture.collect(self.site, self.evidence)
        self.assertEqual([call["argv"] for call in calls], [["input"], ["input", ""], ["input", "output"]])
        self.assertTrue(all(c["exit_code"] is None and c["program_exit_code"] is None for c in calls))
        self.assertEqual(list(self.evidence.iterdir()), [])

    def test_repeated_tables_keep_each_call_and_single_output_in_original_layout(self):
        archive = capture.install(self.site)
        ids = ["001", "002", "003", "004", "005"]
        for number in ids:
            folder = capture._new_call(archive)
            (folder / "call.json").write_text(json.dumps({"hook": "set_table", "argv": [number, "result"]}))
            for name in ("set_table.csh", "set_table.txt", "program.log"):
                (folder / name).write_bytes((number + name + "\r\n").encode("ascii"))
        folder = capture._new_call(archive)
        (folder / "call.json").write_text(json.dumps({"hook": "out_file", "argv": ["out"]}))
        (folder / "out_file.csh").write_bytes(b"set ncTOOL_NUM = (1)\n")
        calls = capture.collect(self.site, self.evidence)
        self.assertEqual([c.get("evidence_dir") for c in calls], [*ids, None])
        self.assertEqual([c["argv"][0] for c in calls], [*ids, "out"])
        self.assertEqual((self.evidence / "out_file.csh").read_bytes(), b"set ncTOOL_NUM = (1)\n")
        self.assertFalse(list(self.evidence.glob("set_table.*")))
        for number in ids:
            for name in ("set_table.csh", "set_table.txt", "program.log"):
                copied = "set_table.log" if name == "program.log" else name
                self.assertEqual((self.evidence / number / copied).read_bytes(),
                                 (number + name + "\r\n").encode("ascii"))

    def test_observe_and_collect_without_lt_but_reject_lt_instrumentation(self):
        candidate = self.lab / "candidate" / "lt"
        (candidate / "tmp").mkdir(parents=True)
        archive = candidate / "captures"
        archive.mkdir()
        folder = capture._new_call(archive)
        (folder / "call.json").write_text(json.dumps({"hook": "set_table", "argv": ["source", "result"]}))
        (folder / "set_table.txt").write_bytes(b"candidate\r\n")
        with patch.object(capture, "__file__", str(archive / "capture.py")), \
                patch.object(capture, "_observe") as observer:
            self.assertEqual(capture._main(["observe", "001", "123"]), 0)
            observer.assert_called_once_with(folder, 123)
        evidence = candidate / "evidence"
        calls = capture.collect(candidate, evidence)
        self.assertEqual(calls[0]["hook"], "set_table")
        self.assertEqual((evidence / "set_table.txt").read_bytes(), b"candidate\r\n")
        with self.assertRaises(FileNotFoundError) as missing:
            capture.install(candidate)
        self.assertEqual(Path(missing.exception.filename), candidate / "AutoCAM.LT")
        with self.assertRaises(FileNotFoundError) as missing:
            capture._capture(candidate, "set_table", [], [])
        self.assertEqual(Path(missing.exception.filename), candidate / "AutoCAM.LT")

    def test_relay_inherited_stdin_separate_binary_pipes_and_exit(self):
        child = (
            "import sys; data = sys.stdin.buffer.read(); "
            "sys.stdout.buffer.write(data); sys.stderr.buffer.write(b'error\\r\\n'); sys.exit(7)"
        )
        driver = (
            "import sys; from pathlib import Path; from scripts.drl_lab_capture import _relay; "
            f"sys.exit(_relay([sys.executable, '-B', '-c', {child!r}], Path(sys.argv[1])))"
        )
        raw = b"status\x00\xff\r\n" * 9000
        result = subprocess.run([sys.executable, "-B", "-c", driver, str(self.tmp)],
                                input=raw, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(result.stdout, raw)
        self.assertEqual(result.stderr, b"error\r\n")
        self.assertEqual((self.tmp / "program.log").read_bytes().replace(b"error\r\n", b""), raw)

    @unittest.skipUnless(os.name == "nt", "Windows 专用进程句柄")
    def test_observer_measures_actual_parent_exit(self):
        # 模拟父解释器等待代理退出后自选退出码。观察进程不能阻塞父进程，也不能抄录代理状态。
        folder = capture._new_call(self.tmp)
        helper = self.tmp / "observe.py"
        repo = str(Path(__file__).resolve().parents[1])
        helper.write_text(
            f"import sys; sys.path.insert(0, {repo!r}); from pathlib import Path\n"
            "from scripts.drl_lab_capture import _observe\n"
            "_observe(Path(__file__).parent / sys.argv[2], int(sys.argv[3]))\n", encoding="utf-8")
        # 虚拟环境下的 sys.executable 可能是 Windows stub launcher，会多出一层中间父进程。
        real_py = getattr(sys, "_base_executable", sys.executable)
        proxy = (
            "import sys; from pathlib import Path; from scripts import drl_lab_capture as c; "
            f"c.__file__ = {str(helper)!r}; c._watch_shell(Path({str(folder)!r}), Path({real_py!r}))"
        )
        parent = (
            "import sys, subprocess; "
            f"subprocess.run([{real_py!r}, '-B', '-c', {proxy!r}], check=True); sys.exit(11)"
        )
        result = subprocess.run([real_py, "-B", "-c", parent], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 11, result.stderr)
        for _ in range(100):
            if (folder / "exit_code").exists():
                break
            time.sleep(0.05)
        self.assertEqual(capture._code(folder / "exit_code"), 11)

    def test_outside_input_does_not_reach_lt(self):
        capture.install(self.site)
        with patch.dict(os.environ, GENESIS_DIR=str(self.site), GENESIS_TMP=str(self.tmp)), \
                patch.object(capture, "_relay") as relay, self.assertRaises(ValueError):
            capture._capture(self.site, "out_file", ["other"], [
                str(self.lt / "ncd_out_file.LT.exe"), str(self.lab / "other")])
        relay.assert_not_called()

    def test_result_and_block_destinations_are_checked_before_invoking_lt(self):
        archive = capture.install(self.site)
        self.assertTrue((archive / "drl_hook_input.py").is_file())
        original = self.tmp / "existing"
        original.write_bytes(b"old")
        source = self.tmp / "input"
        with patch.dict(os.environ, GENESIS_DIR=str(self.site), GENESIS_TMP=str(self.tmp)), \
                patch.object(capture, "_relay") as relay, patch.object(capture, "_watch_shell"):
            for target in (original, self.lab / "elsewhere"):
                for hook in ("set_table", "out_file"):
                    args = [str(source)]
                    if hook == "set_table":
                        args.append(str(target))
                    source.write_text(f"set ncHEADER_PATH = ('{target.as_posix()}')\n", encoding="ascii")
                    with self.subTest(target=target, hook=hook), self.assertRaises(ValueError):
                        capture._capture(self.site, hook, args, [str(self.lt / f"ncd_{hook}.LT.exe"), *args])
        relay.assert_not_called()
        self.assertEqual(original.read_bytes(), b"old")
