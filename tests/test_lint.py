import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import venv

from scripts import lint


ROOT = Path(__file__).resolve().parents[1]


class LintTests(unittest.TestCase):
    def test_limit_includes_comments_blank_lines_and_missing_newline(self):
        for file in ("a.py", "b.MJS", "c.cmd", ".githooks/pre-commit"):
            self.assertTrue(lint.is_code(file))
            self.assertEqual([], list(lint.check(file, b"#\r\n\r\n" * 250)))
            errors = list(lint.check(file, b"\n" * 500 + b"#"))
            self.assertIn(":501: L500", errors[0])
            self.assertIn("W292", errors[1])
        self.assertFalse(lint.is_code("manual.md"))

    def test_syntax_and_shared_rules(self):
        for data, rule in [(b"return 0\n", "E999"), (b"x = 1 \n", "W291"),
                           (b"<<<<<<< HEAD\n", "G001"), (b"x = 1", "W292")]:
            with self.subTest(rule=rule):
                self.assertTrue(any(rule in e for e in lint.check("x.py", data)))
        self.assertFalse(list(lint.check("x.py", b"raise RuntimeError()\n")))


@unittest.skipUnless(os.name == "nt" and shutil.which("git"), "Windows Git integration")
class LintIntegrationTests(unittest.TestCase):
    def setUp(self):
        folder = ROOT / "build"
        folder.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=folder)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = os.environ.copy()
        for key in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
            self.env.pop(key, None)
        self.git("init", "-q")
        # 临时仓库也使用运行测试的 3.12，不依赖系统 py 启动器的注册状态。
        venv.EnvBuilder(with_pip=False).create(self.root / ".venv312")
        (self.root / "scripts").mkdir()
        shutil.copyfile(ROOT / "scripts" / "lint.py", self.root / "scripts" / "lint.py")
        shutil.copytree(ROOT / ".githooks", self.root / ".githooks")
        self.git("config", "--local", "core.hooksPath", ".githooks")

    def git(self, *args, check=True):
        return subprocess.run(["git", *args], cwd=self.root, env=self.env, check=check,
                              capture_output=True, timeout=15)

    def test_pre_commit_reads_index_not_worktree(self):
        file = self.root / "a b.py"
        file.write_bytes(b"#\n" * 501)
        self.git("add", "--", file.name)
        file.write_bytes(b"x = 1\n")
        result = self.git("hook", "run", "pre-commit", check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertIn(b"a b.py:501: L500", result.stderr)
        self.git("add", "--", file.name)
        file.write_bytes(b"#\n" * 501)
        self.git("hook", "run", "pre-commit")
        self.assertEqual(b"x = 1\n", self.git("show", ":" + file.name).stdout.replace(b"\r\n", b"\n"))

    def test_rename_and_delete(self):
        (self.root / "old.txt").write_bytes(b"#\n" * 501)
        self.git("add", "old.txt")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        self.git("mv", "old.txt", "new.py")
        self.assertIn(b"L500", self.git("hook", "run", "pre-commit", check=False).stderr)
        self.git("rm", "--cached", "new.py")
        self.git("hook", "run", "pre-commit")

    def test_commit_rejects_invalid_code_until_fixed(self):
        file = self.root / "probe.py"
        commit = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                  "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        file.write_bytes(b"x = 1 \n")
        self.git("add", file.name)
        result = self.git(*commit, check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertIn(b"probe.py:1: W291", result.stderr)
        file.write_bytes(b"x = 1\n")
        self.git("add", file.name)
        self.git(*commit)
