import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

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
        (self.root / "scripts").mkdir()
        for name in ("lint.py", "lint_watch.py"):
            shutil.copyfile(ROOT / "scripts" / name, self.root / "scripts" / name)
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

    def test_watcher_reports_new_atomic_save_and_fix(self):
        probe = """
import sys
sys.path.insert(0, 'scripts')
from lint_watch import ROOT, watch
from PyQt5 import QtWidgets
from PyQt5.QtCore import Qt, QTimer
seen = []
class ProbeBox(QtWidgets.QMessageBox):
    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_DontShowOnScreen)
        QTimer.singleShot(7000, lambda: QtWidgets.QApplication.instance().exit(2))
    def show(self):
        super().show()
        if self.isVisible() and 'probe.py:501: L500' in self.text():
            seen.append('shown')
            (ROOT / 'new' / 'probe.py').write_bytes(bytes([10]) * 500)
    def hide(self):
        super().hide()
        if seen == ['shown'] and not self.isVisible():
            QtWidgets.QApplication.instance().quit()
QtWidgets.QMessageBox = ProbeBox
sys.exit(watch(ROOT))
"""
        with subprocess.Popen([sys.executable, "-B", "-c", probe], cwd=self.root,
                              env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                for _ in range(40):
                    state = subprocess.run(
                        [sys.executable, "-B", "scripts/lint_watch.py", "status"],
                        cwd=self.root, capture_output=True, env=self.env, timeout=5,
                    )
                    if state.returncode == 0 or proc.poll() is not None:
                        break
                    time.sleep(0.1)
                folder = self.root / "new"
                folder.mkdir()
                temp = folder / "probe.tmp"
                temp.write_bytes(b"\n" * 501)
                temp.replace(folder / "probe.py")
                _, err = proc.communicate(timeout=10)
                self.assertEqual(0, proc.returncode, err)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
