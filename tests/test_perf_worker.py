"""性能测试必须真正进入独立进程，且不能把跳过、崩溃或超时当成通过。"""

import os
import subprocess
import unittest
from unittest.mock import patch

if __package__:
    from .perf_worker import isolated_benchmark
else:
    from perf_worker import isolated_benchmark


class PerfWorkerTests(unittest.TestCase):
    # 仅按方法名在子进程调用，避免被常规 discover 发现。
    @isolated_benchmark
    def probe_pid(self):
        self.assertNotEqual(os.getpid(), int(os.environ["PERF_TEST_PARENT_PID"]))

    @isolated_benchmark
    def probe_failure(self):
        self.fail("基准断言失败")

    @isolated_benchmark
    def probe_skip(self):
        self.skipTest("未执行测量")

    def test_uses_different_process(self):
        with patch.dict(os.environ, PERF_TEST_PARENT_PID=str(os.getpid())):
            self.probe_pid()

    def test_forwards_failure_and_rejects_skipped_case(self):
        with self.assertRaisesRegex(AssertionError, "基准断言失败"):
            self.probe_failure()
        with self.assertRaises(AssertionError):
            self.probe_skip()

    def test_timeout_or_missing_result_is_not_success(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 1)):
            with self.assertRaisesRegex(AssertionError, "超时"):
                self.probe_pid()
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            with self.assertRaises(AssertionError):
                self.probe_pid()
