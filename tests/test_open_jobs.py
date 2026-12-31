"""仅模拟 Gateway 和管道回执，不启动 Genesis。"""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core.genesis_session import gateway_jobs, gateway_steps, runner_jobs, validate_name
from tests.temp_paths import temp_dir

SESSION = "1@host.host"
JOBS = b"b-2 1@host.host\r\nA.1\t1@host.host\r\n"


class OpenJobsTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(temp_dir()))
        self.enterContext(patch("xytd_cam.core.genesis_transport._temp_path",
                                side_effect=lambda name: self.folder / name))
        self.gateway = Mock()
        self.gateway._run.side_effect = self._dispatch
        self.client = Mock()
        self.client.checked_com.side_effect = self._runner
        self.reply = subprocess.CompletedProcess([], 0, "0\n", "")
        self.payload = JOBS
        self.paths = []

    def _write(self, filename):
        target = Path(filename)
        self.assertEqual(target.parent.parent, self.folder.resolve())
        self.assertFalse(target.exists())
        self.paths.append(target)
        if self.payload is not None:
            target.write_bytes(self.payload)

    def _dispatch(self, session, command, *, timeout):
        self.assertEqual(session, SESSION)
        self.assertEqual(timeout, 5)
        self.assertTrue(command.startswith(("COM list_open_jobs,file=", "COM info,out_file=")))
        self._write(command.partition("file=")[2].partition(",")[0])
        return self.reply

    def _runner(self, command, *, file):
        self.assertEqual(command, "list_open_jobs")
        self._write(file)
        return ""

    def _jobs(self):
        return gateway_jobs(self.gateway, SESSION, self.folder)

    def _runner_jobs(self):
        return runner_jobs(self.client, SESSION)

    def _steps(self):
        return gateway_steps(self.gateway, SESSION, self.folder, "a-1")

    def test_same_snapshot_in_runner_and_gateway_with_isolated_paths(self):
        for query in (self._jobs, self._runner_jobs):
            self.assertEqual(query(), ("A.1", "b-2"))
        self.payload = b""
        self.assertEqual(self._jobs(), ())
        self.assertEqual(self._runner_jobs(), ())
        self.assertEqual(len(set(self.paths)), 4)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_ambiguous_or_incomplete_job_replies_fail_closed(self):
        for data in (None, b"\n", b"missing\n", b"other 1@host.host 0\n", JOBS[:-1], JOBS + b"\n",
                     JOBS + b"A.1 1@host.host\n", JOBS + b"B-2 1@host.host\n",
                     JOBS + b"c 2@host.host\n", JOBS + b"c 1@other\n",
                     b"bad\x00 1@host.host\n", b"\xff 1@host.host\n", b"x" * 1048576 + b"\n"):
            self.payload = data
            for query in (self._jobs, self._runner_jobs):
                with self.subTest(query=query.__name__, size=len(data or b"")):
                    with self.assertRaises(RuntimeError):
                        query()
                    self.assertEqual(list(self.folder.iterdir()), [])

    def test_duplicate_jobs_show_variants_counts_and_recovery(self):
        self.payload = JOBS + b"a.1 1@host.host\nA.1 1@host.host\nb-2 1@host.host\n"
        for query in (self._jobs, self._runner_jobs):
            with self.subTest(query=query.__name__), self.assertRaises(RuntimeError) as caught:
                query()
            self.assertEqual(str(caught.exception), (
                "检测到同一工单被重复打开：A.1/a.1（3 次）、b-2（2 次）。请关闭多余的 Genesis 窗口或实例，"
                "只保留一个该工单的编辑窗口后重新加载。"
            ))

    def test_duplicate_steps_identify_only_conflicting_names(self):
        self.payload = b"set gSTEPS_LIST = ('orig' 'edit' 'EDIT' 'edit')\n"
        with self.assertRaises(RuntimeError) as caught:
            self._steps()
        self.assertEqual(str(caught.exception),
                         "Genesis 返回的 Step 清单存在同名 Step：edit/EDIT（3 次），请核对工单的 Step 清单。")

    def test_bad_gateway_status_overrides_even_complete_files(self):
        for code, stdout, stderr in ((0, "0", "err"), (1, "0", ""), (0, "123", ""), (0, "0\n0", "")):
            self.reply = subprocess.CompletedProcess([], code, stdout, stderr)
            with self.assertRaises(RuntimeError):
                self._jobs()
        self.gateway._run.side_effect = subprocess.TimeoutExpired("gateway", 5)
        with self.assertRaises(RuntimeError):
            self._jobs()
        self.client.checked_com.side_effect = RuntimeError("中断")
        with self.assertRaisesRegex(RuntimeError, "中断"):
            self._runner_jobs()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_steps_keep_matrix_order_and_use_explicit_job(self):
        self.payload = b"set gSTEPS_LIST = ('orig' 'edit' 'set' 'pnl')\n"
        self.assertEqual(self._steps(), ("orig", "edit", "set", "pnl"))
        self.gateway._run.assert_called_once_with(
            SESSION, f"COM info,out_file={self.paths[0].as_posix()},write_mode=replace,units=mm,"
            "args= -t job -e a-1 -d STEPS_LIST", timeout=5)
        self.payload = b"set gSTEPS_LIST = ()\r\n"
        self.assertEqual(self._steps(), ())

    def test_no_partial_steps_are_offered(self):
        for data in (b"", b"set gSTEP = ('pnl')\n", b"set gSTEPS_LIST = ('edit')", b"set gSTEPS_LIST = ('edit'\n",
                     b"set gSTEPS_LIST = ('edit' 'EDIT')\n", b"set gSTEPS_LIST = ('edit' '')\n",
                     b"set gSTEPS_LIST = ('edit''pnl')\n", b"set gSTEPS_LIST = ('a/b')\n",
                     b"set gSTEPS_LIST = ('edit')\nset gSTEPS_LIST = ('pnl')\n"):
            self.payload = data
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                self._steps()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_invalid_inputs_never_reach_gateway(self):
        self.assertEqual(validate_name("2s_a+b.1-s"), "2s_a+b.1-s")
        for value in (None, 1, "", ".", "..", "-o", "a\n", "a b", "a,b", "a=b", "a/b", "a\\b", "a;b", "a\x00"):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                gateway_steps(self.gateway, SESSION, self.folder, value)
        with self.assertRaises(RuntimeError):
            gateway_jobs(self.gateway, "1@host,foo", self.folder)
        self.gateway._run.assert_not_called()
