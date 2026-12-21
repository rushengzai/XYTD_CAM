import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import patch

from scripts import build_installer
from xytd_cam import app_dock


ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "src").as_posix()
RUNNER = ROOT / "dist/XYTD_Runner/XYTD_Runner.exe"
OK = subprocess.CompletedProcess([], 0, "OK\n", "")
MISSING = subprocess.CompletedProcess([], 1, "", "No module named 'decimal'")


class DevRunnerStartupTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, XYTD_DEV_SRC=SRC, XYTD_RUNNER_EXE=RUNNER.as_posix()))
        stack.enter_context(patch.object(sys, "argv", ["app_dock.py"]))
        stack.enter_context(patch.object(sys, "executable", str(ROOT / "pythonw.exe")))
        stack.enter_context(patch.object(sys, "frozen", False, create=True))
        for name in ("setup_logging", "_install_excepthook", "_LOGGER", "DockService"):
            stack.enter_context(patch.object(app_dock, name))
        self.guard = stack.enter_context(patch.object(app_dock, "single_instance_guard"))
        self.guard.return_value = nullcontext(True)
        self.dialog = stack.enter_context(patch.object(app_dock, "show_error_dialog"))
        self.window = stack.enter_context(patch.object(app_dock, "DockWindow"))
        self.window.return_value.run.return_value = 0
        self.run = stack.enter_context(patch.object(subprocess, "run"))

    def test_healthy_runner_only_checks_live_source(self):
        self.run.return_value = OK
        self.assertEqual(app_dock.main(), 0)
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0], [str(RUNNER), "--dev-src", SRC, "--self-check"])
        self.assertEqual(self.run.call_args.kwargs["cwd"], ROOT)
        self.assertEqual(self.run.call_args.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
        self.window.return_value.run.assert_called_once()

    def test_rebuild_once_then_check_same_source(self):
        for failure in (MISSING, FileNotFoundError(), subprocess.TimeoutExpired("check", 15),
                        subprocess.CompletedProcess([], 0, "", "")):
            with self.subTest(failure=failure):
                self.run.reset_mock()
                self.run.side_effect = [failure, OK, OK]
                self.assertEqual(app_dock.main(), 0)
                check, build, retry = self.run.call_args_list
                self.assertEqual(check, retry)
                self.assertEqual(build.args[0], [
                    str(ROOT / "python.exe"), "scripts/build_installer.py", "--target", "runner",
                ])
                self.dialog.assert_not_called()

    def test_failed_build_or_recheck_stops_before_opening_tools(self):
        for results in ([MISSING, subprocess.TimeoutExpired("build", 180)],
                        [MISSING, subprocess.CompletedProcess([], 1, "", "build failed")],
                        [MISSING, OK, MISSING]):
            with self.subTest(results=results):
                self.dialog.reset_mock()
                self.run.reset_mock()
                self.run.side_effect = results
                self.assertEqual(app_dock.main(), 1)
                self.assertEqual(self.run.call_count, len(results))
                self.window.assert_not_called()
                self.dialog.assert_called_once()
                self.assertIn("build_installer.py --target runner", self.dialog.call_args.args[1])

    def test_frozen_preview_custom_and_wake_do_not_build(self):
        with patch.object(sys, "frozen", True):
            self.assertEqual(app_dock.main(), 0)
        with patch.object(sys, "argv", ["app_dock.py", "--preview"]):
            self.assertEqual(app_dock.main(), 0)
        with patch.dict(os.environ, XYTD_RUNNER_EXE="custom.exe"):
            self.assertEqual(app_dock.main(), 0)
        self.guard.return_value = nullcontext(False)
        self.assertEqual(app_dock.main(), 0)
        self.run.assert_not_called()


class DevRunnerBuildTests(unittest.TestCase):
    def test_update_preserves_logs_and_rolls_back_incomplete_replacement(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            dist = Path(folder)
            target = dist / "XYTD_Runner"
            (target / "_internal").mkdir(parents=True)
            (target / "_internal/old.pyd").touch()
            (target / "logs").mkdir()
            log = target / "logs/runner.log"
            log.write_bytes(b"history")
            exe = target / "XYTD_Runner.exe"
            exe.write_bytes(b"old")

            def stage(kind, path):
                self.assertEqual(kind, "runner")
                built = path / target.name
                built.mkdir()
                (built / exe.name).write_bytes(b"new")
                if complete:
                    (built / "_internal").mkdir()
                    (built / "_internal/new.pyd").touch()

            with patch.object(build_installer, "DIST", dist), patch.object(build_installer, "_standalone", stage):
                complete = False
                with self.assertRaises(FileNotFoundError):
                    build_installer._build_dev_runner()
                self.assertEqual(exe.read_bytes(), b"old")
                self.assertTrue((target / "_internal/old.pyd").is_file())
                complete = True
                build_installer._build_dev_runner()
                self.assertEqual(exe.read_bytes(), b"new")
                self.assertTrue((target / "_internal/new.pyd").is_file())
                self.assertEqual(log.read_bytes(), b"history")
