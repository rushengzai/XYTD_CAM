"""在 Git 实际使用的 sh 中隔离测试解释器选择和暂存区检查，不运行真实提交。"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from tests import test_lint
from tests.temp_paths import temp_dir


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".githooks/pre-commit"
SHIM = """#!/bin/sh
echo "$0 $*"
if [ "$1" = "-3.12" ]; then shift; fi
if [ "$*" = "-B scripts/lint.py --staged" ]; then exit 19; fi
while [ "$#" -gt 0 ]; do
    if [ "$1" = "-c" ]; then exec "$REAL_PY" -I -S -c "import sys; $RUNTIME; $2"; fi
    shift
done
exit 2
"""


@unittest.skipUnless(os.name == "nt" and shutil.which("git"), "Windows Git integration")
class PreCommitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Windows 上其他用例还原 os.environ 时，原生环境会丢失值为空的 Git 配置项。
        cls.shell = subprocess.check_output(
            ["git", "var", "GIT_SHELL_PATH"], cwd=ROOT, env=os.environ.copy(), text=True, timeout=10,
        ).strip()

    def setUp(self):
        folder = temp_dir()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def add_launcher(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(SHIM, encoding="ascii", newline="\n")

    def invoke(self, runtime="pass"):
        return subprocess.run(
            [self.shell, "-c", 'PATH="$PWD"; . "$1"', "sh", HOOK.as_posix()],
            cwd=self.root, capture_output=True, timeout=15,
            env={**os.environ, "REAL_PY": Path(sys.executable).as_posix(), "RUNTIME": runtime},
        )

    def test_venv_first_and_lint_exit_propagated(self):
        self.add_launcher("py")
        self.add_launcher(".venv312/Scripts/python.exe")
        result = self.invoke()
        self.assertEqual(19, result.returncode, result)
        self.assertIn(b".venv312/Scripts/python.exe -B scripts/lint.py --staged", result.stdout)
        self.assertNotIn(b"py -3.", result.stdout)

    def test_launcher_fallback_pins_312(self):
        self.add_launcher("py")
        result = self.invoke()
        self.assertEqual(19, result.returncode, result)
        self.assertIn(b"py -3.12 -B scripts/lint.py --staged", result.stdout)

    def test_missing_launcher_stops_with_diagnostic(self):
        result = self.invoke()
        self.assertNotEqual(0, result.returncode)
        self.assertIn(b"Python 3.12", result.stderr)
        self.assertIn(b"64", result.stderr)

    def test_wrong_version_or_bitness_never_runs_lint_or_switches_interpreter(self):
        self.add_launcher("py")
        for use_venv in (False, True):
            if use_venv:
                self.add_launcher(".venv312/Scripts/python.exe")
            for runtime in ("sys.version_info=(3, 8)", "sys.version_info=(3, 13)", "sys.maxsize=2**31-1"):
                with self.subTest(venv=use_venv, runtime=runtime):
                    result = self.invoke(runtime)
                    self.assertNotEqual(0, result.returncode)
                    self.assertIn(b"Python 3.12", result.stderr)
                    self.assertNotIn(b"lint.py", result.stdout)
                    if use_venv:
                        self.assertNotIn(b"py -3.", result.stdout)


class PreCommitFunctionLimitTests(test_lint.GitHookTestCase):
    def test_long_function_blocks_only_outside_tests(self):
        data = b"def probe():\n" + b"    pass\n" * 180
        (self.root / "tests").mkdir()
        (self.root / "tests/probe.py").write_bytes(data)
        self.git("add", "tests/probe.py")
        result = self.git("hook", "run", "pre-commit")
        self.assertIn(b"tests/probe.py:1: W901", result.stderr)
        self.assertNotIn(b"L180", result.stderr)

        self.git("mv", "tests/probe.py", "probe.py")
        result = self.git("hook", "run", "pre-commit", check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertIn(b"probe.py:1: L180", result.stderr)
