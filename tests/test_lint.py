import os
from pathlib import Path
import shutil
import subprocess
import unittest
import venv

from scripts import lint
from tests.temp_paths import temp_dir


ROOT = Path(__file__).resolve().parents[1]


class LintTests(unittest.TestCase):
    def test_limit_includes_comments_blank_lines_and_missing_newline(self):
        for file in ("a.py", "b.MJS", "c.cmd", ".githooks/pre-commit"):
            self.assertTrue(lint.is_code(file))
            self.assertEqual([], list(lint.check(file, b"#\r\n\r\n" * 500)))
            errors = list(lint.check(file, b"\n" * 1000 + b"#"))
            self.assertIn(":1001: L1000", errors[0])
            self.assertIn("W292", errors[1])
        self.assertFalse(lint.is_code("manual.md"))

    def test_file_limits(self):
        for path, soft, hard in (("a.py", 800, 1000), ("src/tests/a.js", 800, 1000),
                                 ("tests/a.py", 1000, 1500), (r"tests\sub\a.js", 1000, 1500)):
            for lines in (soft, soft + 1, hard, hard + 1):
                with self.subTest(path=path, lines=lines):
                    warnings = []
                    data = b"#\n" * lines
                    errors = list(lint.check(path, data, warnings=warnings))
                    self.assertEqual(errors, list(lint.check(path, data)))
                    self.assertEqual(len(errors), int(lines > hard))
                    self.assertEqual(len(warnings), int(soft < lines <= hard))
                    if warnings:
                        self.assertIn(f":{soft + 1}: W{soft} ", warnings[0])
                    if errors:
                        self.assertIn(f":{hard + 1}: L{hard} ", errors[0])

    def test_function_hard_limit(self):
        for prefix in (b"def", b"async def"):
            for lines in (180, 181):
                data = prefix + b" f():\n" + b"    pass\n" * (lines - 1)
                for path in ("src/a.py", "tests/a.py", r"tests\a.py"):
                    with self.subTest(prefix=prefix, lines=lines, path=path):
                        warnings = []
                        errors = list(lint.check(path, data, warnings=warnings))
                        self.assertEqual(errors, list(lint.check(path, data)))
                        if lines > 180 and path == "src/a.py":
                            self.assertEqual(1, len(errors))
                            self.assertIn(":1: L180 ", errors[0])
                        else:
                            self.assertEqual([], errors)
                            self.assertEqual(1, len(warnings))
                            self.assertIn(":1: W901 ", warnings[0])

    def test_function_exemptions_require_exact_path_and_name(self):
        for path, name in ((r"src\xytd_cam\ui\theme\stylesheet_actions.py", "action_styles"),
                           ("src/xytd_cam/ui/theme/stylesheet_inputs.py", "input_styles")):
            with self.subTest(path=path, name=name):
                data = f"def {name}():\n".encode() + b"    pass\n" * 180
                warnings = []
                self.assertEqual([], list(lint.check(path, data, warnings=warnings)))
                self.assertEqual([], warnings)
                self.assertIn("L180", list(lint.check("other/" + path, data))[0])
                self.assertIn("L180", list(lint.check(path, data.replace(b"():", b"_other():")))[0])

    def test_former_legacy_functions_hit_hard_limit(self):
        for path, name in (
            ("modules/drl/verify.py", "verify_drl"),
            (r"modules\char_edit.py", "run"),
            ("ui/tools/align_frame_diagram.py", "paintEvent"),
            ("ui/tools/align_frame_window.py", "_build_summary_card"),
            ("ui/theme/liquid_geometry.py", "compute_state"),
            ("ui/previews/preview_artwork.py", "load_context"),
        ):
            with self.subTest(path=path, name=name):
                data = f"def {name}():\n".encode() + b"    pass\n" * 180
                errors = list(lint.check("src/xytd_cam/" + path, data))
                self.assertEqual(len(errors), 1)
                self.assertIn(f":1: L180 函数 {name} ", errors[0])

    def test_long_functions_and_async_methods_only_warn(self):
        for lines in (90, 91):
            data = (b"def f():\n" + b"    pass\n" * (lines - 1) +
                    b"class A:\n    async def g(self):\n" + b"        pass\n" * (lines - 1))
            warnings = []
            self.assertEqual([], list(lint.check("a.py", data, warnings=warnings)))
            self.assertEqual(len(warnings), 2 if lines > 90 else 0)
            if warnings:
                self.assertIn(":1: W901", warnings[0])
                self.assertIn(":93: W901", warnings[1])

    def test_syntax_and_shared_rules(self):
        for data, rule in [(b"return 0\n", "E999"), (b"x = 1 \n", "W291"),
                           (b"<<<<<<< HEAD\n", "G001"), (b"x = 1", "W292")]:
            with self.subTest(rule=rule):
                self.assertTrue(any(rule in e for e in lint.check("x.py", data)))
        self.assertFalse(list(lint.check("x.py", b"raise RuntimeError()\n")))


@unittest.skipUnless(os.name == "nt" and shutil.which("git"), "Windows Git integration")
class GitHookTestCase(unittest.TestCase):
    def setUp(self):
        temp = temp_dir()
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


class LintIntegrationTests(GitHookTestCase):
    def test_pre_commit_reads_index_not_worktree(self):
        file = self.root / "a b.py"
        file.write_bytes(b"#\n" * 1001)
        self.git("add", "--", file.name)
        file.write_bytes(b"x = 1\n")
        result = self.git("hook", "run", "pre-commit", check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertIn(b"a b.py:1001: L1000", result.stderr)
        self.git("add", "--", file.name)
        file.write_bytes(b"#\n" * 1001)
        self.git("hook", "run", "pre-commit")
        self.assertEqual(b"x = 1\n", self.git("show", ":" + file.name).stdout.replace(b"\r\n", b"\n"))

    def test_pre_commit_reports_soft_warnings_without_blocking(self):
        file = self.root / "probe.py"
        file.write_bytes(b"def f():\n" + b"    pass\n" * 90 + b"#\n" * 710)
        self.git("add", file.name)
        result = self.git("hook", "run", "pre-commit")
        self.assertEqual(result.returncode, 0)
        self.assertIn(b"probe.py:801: W800", result.stderr)
        self.assertIn(b"probe.py:1: W901", result.stderr)

    def test_rename_and_delete(self):
        (self.root / "old.txt").write_bytes(b"#\n" * 1001)
        self.git("add", "old.txt")
        tree = self.git("write-tree").stdout.decode().strip()
        baseline = self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "commit-tree", tree, "-m", "fixture").stdout.decode().strip()
        self.git("update-ref", "HEAD", baseline)
        self.git("mv", "old.txt", "new.py")
        self.assertIn(b"L1000", self.git("hook", "run", "pre-commit", check=False).stderr)
        self.git("rm", "--cached", "new.py")
        self.git("hook", "run", "pre-commit")

    def test_pre_commit_rejects_invalid_code_until_fixed(self):
        file = self.root / "probe.py"
        hook = ("hook", "run", "pre-commit")
        file.write_bytes(b"x = 1 \n")
        self.git("add", file.name)
        result = self.git(*hook, check=False)
        self.assertNotEqual(0, result.returncode)
        self.assertIn(b"probe.py:1: W291", result.stderr)
        file.write_bytes(b"x = 1\n")
        self.git("add", file.name)
        self.git(*hook)
