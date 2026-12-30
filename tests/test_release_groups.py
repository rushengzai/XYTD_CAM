"""验证发布检查中的普通组、串行性能组以及子进程失败传递。"""

import os
import subprocess
import threading
import unittest
from pathlib import Path
from unittest.mock import ANY, patch

from scripts import check_release
from tests.temp_paths import temp_dir


class ReleaseGroupTests(unittest.TestCase):
    @staticmethod
    def shards():
        available = {p.stem for p in Path("tests").glob("test_*.py")}
        return check_release._shards(available.difference(check_release.SERIAL))

    def test_shards_cover_every_ordinary_module_exactly_once(self):
        expected = [p.stem for p in Path("tests").glob("test_*.py") if p.stem not in check_release.SERIAL]
        for cpu in (None, 2, 8, 32):
            with self.subTest(cpu=cpu), patch.object(os, "cpu_count", return_value=cpu):
                groups = self.shards()
                self.assertEqual(len(groups), min(12, max(4, cpu or 4)))
                self.assertCountEqual([name for group in groups for name in group], expected)

    def test_scratch_cleaned_on_exception_and_never_created_at_root(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(RuntimeError, "probe"):
                with check_release.scratch_dir(root) as scratch:
                    self.assertEqual(scratch.parent, root / "build/test_tmp")
                    self.assertFalse(list(root.glob("xytd-check-*")))
                    (scratch / "probe").touch()
                    raise RuntimeError("probe")
            self.assertFalse(scratch.exists())

    def test_fast_includes_core_changed_and_untracked_modules(self):
        available = check_release.FAST_CORE | {"test_extra", "test_added", "test_extra_ui", "test_unrelated"}
        changes = ["src/extra.py\0", "tests/test_added.py\0"]
        with patch.object(subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 0, paths) for paths in changes
        ]):
            selected = check_release._fast_modules(Path.cwd(), available)
        self.assertEqual(selected, available - {"test_unrelated"})

    def test_discovery_assigns_each_module_to_one_process_and_requires_all_benchmarks(self):
        modules = ("test_other", "test_ui_smoke", "test_liquid_theme", "test_check_release",
                   "test_drl_verify_perf", "test_line_perf_phase2", "test_logging_utils")
        with temp_dir() as tmp:
            root = Path(tmp).resolve()
            tests = root / "tests"
            tests.mkdir()
            for name in modules:
                (tests / f"{name}.py").write_text(
                    "import os, sys, unittest\n"
                    "from pathlib import Path\n"
                    "prefs = Path(os.environ['XYTD_THEME_PREFS_PATH'])\n"
                    "class Probe(unittest.TestCase):\n"
                    "    def test_once(self):\n"
                    "        self.assertTrue(prefs.is_absolute() and prefs.parent.is_dir())\n"
                    "        icons = Path(os.environ['XYTD_ICON_CACHE_DIR'])\n"
                    "        self.assertEqual(icons, prefs.parent / 'icons')\n"
                    "        icons.mkdir()\n"
                    "        with Path(__name__).open('x', encoding='utf-8') as output:\n"
                    "            output.write(str(prefs))\n"
                    "        self.assertEqual(sys.argv[1:], [__name__])\n",
                    encoding="utf-8",
                )
            caller = str(root / "caller.json")
            with patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": caller}):
                result = check_release.check_unit_tests(root)
                self.assertEqual(os.environ["XYTD_THEME_PREFS_PATH"], caller)
            self.assertTrue(result.ok, result.detail)
            self.assertEqual(result.detail, "7 项单元测试通过")
            self.assertEqual({p.name for p in root.iterdir() if p.is_file()}, set(modules))
            paths = {Path((root / name).read_text(encoding="utf-8")) for name in modules}
            self.assertEqual(len(paths), len(modules))
            self.assertNotIn(Path(caller), paths)
            self.assertTrue(all(not path.parent.exists() for path in paths))
            missing = tests / "test_line_perf_phase2.py"
            missing.unlink()
            for name in modules:
                (root / name).unlink()
            result = check_release.check_unit_tests(root)
            self.assertFalse(result.ok)
            self.assertIn(missing.stem, result.detail)

    def test_code_checks_finish_before_tests_and_skip_tests_preserves_static_checks(self):
        calls = []
        checks = ("check_forbidden_terms", "check_version_sync", "check_import_cycles",
                  "check_runner_no_qt", "check_hiddenimports_sync", "check_readme_links",
                  "check_rpc_contracts_sync", "check_code_guardrails",
                  "check_core_allowlist", "check_core_no_tool_hardcode", "check_layer_boundaries", "check_contracts_dataclass",
                  "check_no_private_reexports")
        stubs = {name: lambda root, name=name: calls.append(name) for name in (*checks, "check_unit_tests")}
        with patch.multiple(check_release, **stubs):
            with patch.object(check_release, "check_ui_layout") as ui:
                check_release.run_checks(Path.cwd())
                ui.assert_called_once()
            self.assertEqual(calls, [*checks, "check_unit_tests"])
            calls.clear()
            check_release.run_checks(Path.cwd(), skip_tests=True)
            self.assertEqual(calls, list(checks))
            calls.clear()
            with patch.object(check_release, "check_unit_tests") as unit, patch.object(check_release, "check_ui_layout") as ui:
                check_release.run_checks(Path.cwd(), fast=True)
                self.assertEqual(calls, list(checks))
                unit.assert_called_once_with(Path.cwd(), fast=True, static_checks=ANY)
                self.assertTrue(unit.call_args.kwargs["static_checks"].done())
                ui.assert_not_called()

    def test_only_last_unittest_summary_counts_and_empty_performance_group_fails(self):
        def run(cmd, root, timeout):
            count = count_perf if cmd[-1] == "test_drl_verify_perf" else 1
            return subprocess.CompletedProcess(cmd, 0, "", f"Ran 1 test in 0.1s\nOK\nRan {count} tests in 1.0s\nOK")

        with patch.object(check_release, "_run", side_effect=run):
            count_perf = 3
            result = check_release.check_unit_tests(Path.cwd())
            self.assertTrue(result.ok, result.detail)
            self.assertEqual(result.detail, f"{len(self.shards()) + 5} 项单元测试通过")
            count_perf = 0
            result = check_release.check_unit_tests(Path.cwd())
            self.assertFalse(result.ok)
            self.assertIn("test_drl_verify_perf", result.detail)

    def test_timing_groups_wait_for_other_groups_and_propagate_failures(self):
        ordinary = {group[-1] for group in self.shards()}
        owner = threading.current_thread()
        done, serial = set(), []

        def run(cmd, root, timeout):
            group = cmd[-1]
            if group in ordinary:
                done.add(group)
                return subprocess.CompletedProcess(cmd, 0, "", "Ran 2 tests in 0.1s\nOK")
            self.assertIs(threading.current_thread(), owner)
            self.assertEqual(done, ordinary)
            serial.append(group)
            return subprocess.CompletedProcess(cmd, 1, "", f"Ran 1 test in 0.1s\n{group} 未达标")

        with patch.object(check_release, "_run", side_effect=run):
            result = check_release.check_unit_tests(Path.cwd())
        self.assertEqual(serial, ["test_drl_verify_perf", "test_line_perf_phase2", "test_logging_utils"])
        self.assertFalse(result.ok)
        for name in serial:
            self.assertIn(f"{name} 未达标", result.detail)

    def test_performance_process_timeout_fails_the_gate(self):
        def run(cmd, root, timeout):
            if cmd[-1] == "test_line_perf_phase2":
                raise subprocess.TimeoutExpired(cmd, timeout)
            return subprocess.CompletedProcess(cmd, 0, "", "Ran 1 test in 0.1s\nOK")

        with patch.object(check_release, "_run", side_effect=run):
            result = check_release.check_unit_tests(Path.cwd())
        self.assertFalse(result.ok)
        self.assertIn("超时", result.detail)
