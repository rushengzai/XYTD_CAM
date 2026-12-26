import io
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import bind_dev_hotkey
from xytd_cam.modules import installer


class BindDevHotkeyTests(unittest.TestCase):
    def setUp(self):
        scope = ExitStack()
        self.addCleanup(scope.close)
        root = Path(scope.enter_context(tempfile.TemporaryDirectory(dir="."))).resolve()
        self.genesis = root / "genesis"
        self.sys_dir = self.genesis / "sys"
        self.sys_dir.mkdir(parents=True)
        self.bindings = self.sys_dir / "bindings"
        self.original = b"\xef\xbb\xbf# \xd6\xd0\xce\xc4\r\nBINDING {\r\n   KEY=F10\r\n   SCRIPT=xytd_dock.csh\r\n}\r\n"
        self.bindings.write_bytes(self.original)
        self.backup = self.sys_dir / "bindings.xytd.bak"
        self.backup.write_bytes(b"production installer backup")
        self.csh = self.sys_dir / "scripts/xytd_dev_dock.csh"
        self.src = (root / "src").as_posix()
        self.runner = root / "dist/XYTD_Runner/XYTD_Runner.exe"
        self.runner.parent.mkdir(parents=True)
        self.runner.touch()
        self.pythonw = root / "pythonw.exe"
        self.pythonw.touch()
        self.stdout = scope.enter_context(redirect_stdout(io.StringIO()))
        self.stderr = scope.enter_context(redirect_stderr(io.StringIO()))
        self.run_runner = Mock()
        self.probe = Mock()

        def run(command, **kwargs):
            target = self.run_runner if command[0] == self.runner.as_posix() else self.probe
            return target(command, **kwargs)

        scope.enter_context(patch.object(bind_dev_hotkey.subprocess, "run", side_effect=run))
        self.detect = scope.enter_context(patch.object(installer, "detect_genesis_dirs", return_value=(str(self.genesis),)))
        scope.enter_context(patch.multiple(bind_dev_hotkey, ROOT=root, SRC=self.src, RUNNER=self.runner.as_posix()))
        scope.enter_context(patch.object(bind_dev_hotkey.sys, "executable", str(root / "python.exe")))

    def invoke(self, *args):
        return bind_dev_hotkey.main(["--genesis-dir", str(self.genesis), *args])

    def assert_production_backup_unchanged(self):
        self.assertEqual(self.backup.read_bytes(), b"production installer backup")

    def test_rejects_unsupported_binding_interpreter_before_imports(self):
        for version, bits in (((3, 8), 64), ((3, 13), 64), ((3, 12), 32)):
            with self.subTest(version=version, bits=bits), patch.multiple(
                bind_dev_hotkey.sys, version_info=version, maxsize=2**(bits - 1) - 1,
            ):
                with self.assertRaisesRegex(RuntimeError, "64 位 Python 3.12"):
                    bind_dev_hotkey._check_runtime()

    def test_rebind_prefers_project_venv_for_launcher_and_commands(self):
        python = bind_dev_hotkey.ROOT / ".venv312/Scripts/python.exe"
        python.parent.mkdir(parents=True)
        python.touch()
        pythonw = python.with_name("pythonw.exe")
        pythonw.touch()
        self.assertEqual(self.invoke(), 0)
        first = self.csh.read_bytes()
        self.assertIn(f"{pythonw.as_posix()} -m xytd_cam.app_dock".encode("ascii"), first)
        self.assertEqual(self.probe.call_args.args[0][0], str(pythonw))
        self.assertIn(f"解绑命令：{python} ", self.stdout.getvalue())
        self.assertEqual(self.invoke("--unbind"), 0)
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(self.csh.read_bytes(), first)
        self.runner.unlink()
        self.assertEqual(self.invoke(), 1)
        self.assertIn(f"{python} scripts/build_installer.py --target runner", self.stderr.getvalue())
        self.assertNotIn("py -3.8", self.stdout.getvalue() + self.stderr.getvalue())

    def test_failed_launcher_probe_stops_before_runner_and_writes(self):
        self.probe.side_effect = subprocess.CalledProcessError(1, str(self.pythonw))
        for args in (("--dry-run",), ()):
            with self.subTest(args=args):
                self.assertEqual(self.invoke(*args), 1)
                self.assertIn("64 位 Python 3.12", self.stderr.getvalue())
                self.run_runner.assert_not_called()
                self.assertEqual(self.bindings.read_bytes(), self.original)
                self.assertFalse(self.csh.parent.exists())

    def test_without_venv_commands_use_the_running_312_interpreter(self):
        self.runner.unlink()
        self.assertEqual(self.invoke("--dry-run"), 0)
        preview = self.stdout.getvalue()
        python = bind_dev_hotkey.sys.executable
        self.assertIn(f"{python} scripts/build_installer.py --target runner", preview)
        self.assertIn(f"解绑命令：{python} ", preview)
        self.assertIn(f"{self.pythonw.as_posix()} -m xytd_cam.app_dock", preview)
        self.assertEqual(self.bindings.read_bytes(), self.original)

    def test_powershell_hints_handle_parentheses_in_project_path(self):
        root = bind_dev_hotkey.ROOT / "CAM(Dev)"
        python = root / ".venv312/Scripts/python.exe"
        python.parent.mkdir(parents=True)
        python.touch()
        runner = (root / "dist/XYTD_Runner/XYTD_Runner.exe").as_posix()
        src = (root / "src").as_posix()
        with patch.multiple(bind_dev_hotkey, ROOT=root, SRC=src, RUNNER=runner):
            self.assertEqual(self.invoke("--dry-run"), 0)
        preview = self.stdout.getvalue()
        self.assertIn(f"& '{python}' scripts/build_installer.py --target runner", preview)
        self.assertIn(f"解绑命令：& '{python}' ", preview)
        self.assertIn(f"& '{runner}' --dev-src '{src}' --self-check", preview)
        self.assertIn(f"'{python.as_posix()}' -m xytd_cam.app_dock", preview)
        self.assertEqual(self.bindings.read_bytes(), self.original)

    def test_bad_venv_console_python_blocks_invalid_build_and_unbind_commands(self):
        python = bind_dev_hotkey.ROOT / ".venv312/Scripts/python.exe"
        python.parent.mkdir(parents=True)
        python.touch()
        python.with_name("pythonw.exe").touch()

        def check(command, **kwargs):
            if command[0] == str(python):
                raise subprocess.CalledProcessError(1, command)

        self.probe.side_effect = check
        for args in (("--dry-run",), ()):
            with self.subTest(args=args):
                self.assertEqual(self.invoke(*args), 1)
                self.assertIn(f"{python} 为 64 位 Python 3.12", self.stderr.getvalue())
                self.assertNotIn("解绑命令", self.stdout.getvalue())
                self.run_runner.assert_not_called()
                self.assertEqual(self.bindings.read_bytes(), self.original)
                self.assertFalse(self.csh.parent.exists())

    def test_bind_f11_preserves_f10_and_creates_lf_launcher(self):
        self.assertEqual(bind_dev_hotkey.main([]), 0, self.stderr.getvalue())
        self.detect.assert_called_once_with()
        updated = self.bindings.read_bytes()
        self.assertTrue(updated.startswith(self.original))
        self.assertIn(b"KEY=F11\r\n       SCRIPT=xytd_dev_dock.csh\r\n", updated)
        self.assertEqual(self.csh.read_bytes(), (
            "#!/bin/csh -f\n"
            f"setenv PYTHONPATH {self.src}\n"
            f"setenv XYTD_DEV_SRC {self.src}\n"
            f"setenv XYTD_RUNNER_EXE {self.runner.as_posix()}\n"
            f"{self.pythonw.as_posix()} -m xytd_cam.app_dock >&! /dev/null &\n"
            "exit\n"
        ).encode("ascii"))
        self.run_runner.assert_called_once_with(
            [self.runner.as_posix(), "--dev-src", self.src, "--self-check"],
            cwd=self.runner.parents[2], check=True, timeout=15,
        )
        self.assert_production_backup_unchanged()

    def test_unbind_f11_removes_launcher_and_keeps_original_bindings_bytes(self):
        self.assertEqual(self.invoke(), 0)
        self.run_runner.reset_mock()
        self.runner.unlink()
        self.assertEqual(self.invoke("--unbind"), 0)
        self.assertEqual(self.invoke("--unbind"), 0)
        self.assertEqual(self.bindings.read_bytes(), self.original)
        self.assertFalse(self.csh.exists())
        self.run_runner.assert_not_called()
        self.assert_production_backup_unchanged()

    def test_unbound_launcher_is_never_deleted(self):
        self.csh.parent.mkdir()
        for content in (b"foreign script", bind_dev_hotkey._build_csh()):
            with self.subTest(content=content):
                self.csh.write_bytes(content)
                self.assertEqual(self.invoke("--unbind"), 0)
                self.assertEqual(self.csh.read_bytes(), content)
                self.assertEqual(self.bindings.read_bytes(), self.original)

    def test_foreign_script_is_not_overwritten_or_unbound(self):
        self.csh.parent.mkdir()
        self.csh.write_bytes(b"other launcher")
        self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.bindings.read_bytes(), self.original)
        bound = self.original + b"BINDING {KEY=F11 SCRIPT=xytd_dev_dock.csh}\n"
        self.bindings.write_bytes(bound)
        self.assertEqual(self.invoke("--unbind"), 1)
        self.assertEqual(self.bindings.read_bytes(), bound)
        self.assertEqual(self.csh.read_bytes(), b"other launcher")
        self.assert_production_backup_unchanged()

    def test_unbinding_preserves_possible_relative_script_reference(self):
        self.assertEqual(self.invoke(), 0)
        other = b'BINDING {KEY=F12 SCRIPT="./xytd_dev_dock.csh"}\r\n'
        self.bindings.write_bytes(self.bindings.read_bytes() + other)
        self.assertEqual(self.invoke("--unbind"), 0)
        self.assertEqual(self.bindings.read_bytes(), self.original + other)
        self.assertTrue(self.csh.is_file())

    def test_rejects_f10_before_looking_up_genesis(self):
        for flags in ((), ("--unbind",)):
            with self.subTest(flags=flags), self.assertRaises(SystemExit) as error:
                bind_dev_hotkey.main(["--hotkey", "f10", *flags])
            self.assertEqual(error.exception.code, 2)
        self.detect.assert_not_called()
        self.run_runner.assert_not_called()
        self.assertEqual(self.bindings.read_bytes(), self.original)
        self.assertFalse(self.csh.exists())

    def test_dry_run_previews_bind_and_unbind_without_writing(self):
        self.assertEqual(self.invoke("--dry-run"), 0)
        preview = self.stdout.getvalue()
        self.assertIn(str(self.bindings), preview)
        self.assertIn(str(self.csh), preview)
        self.assertIn("KEY=F11", preview)
        self.assertIn(f"setenv XYTD_DEV_SRC {self.src}", preview)
        self.assertEqual(self.bindings.read_bytes(), self.original)
        self.assertFalse(self.csh.parent.exists())
        self.run_runner.assert_not_called()

        self.assertEqual(self.invoke(), 0)
        self.run_runner.reset_mock()
        bound = self.bindings.read_bytes(), self.csh.read_bytes()
        self.assertEqual(self.invoke("--unbind", "--dry-run"), 0)
        self.assertEqual((self.bindings.read_bytes(), self.csh.read_bytes()), bound)
        self.run_runner.assert_not_called()
        self.assert_production_backup_unchanged()

    def test_missing_or_failed_runner_requests_build_before_writing(self):
        self.run_runner.side_effect = subprocess.CalledProcessError(2, str(self.runner))
        self.assertEqual(self.invoke(), 1)
        self.run_runner.assert_called_once()
        self.run_runner.reset_mock()
        self.runner.unlink()
        self.assertEqual(self.invoke(), 1)
        self.run_runner.assert_not_called()
        self.assertIn("build_installer.py --target runner", self.stderr.getvalue())
        self.assertEqual(self.bindings.read_bytes(), self.original)
        self.assertFalse(self.csh.exists())

    def test_custom_key_retains_shared_launcher_until_last_unbind(self):
        self.pythonw.unlink()
        self.assertEqual(self.invoke("--hotkey", "f12"), 0)
        self.assertIn(b"KEY=F12", self.bindings.read_bytes())
        self.assertIn(b"python.exe -m xytd_cam.app_dock", self.csh.read_bytes())
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(self.invoke("--hotkey", "F12", "--unbind"), 0)
        self.assertIn(b"KEY=F11", self.bindings.read_bytes())
        self.assertNotIn(b"KEY=F12", self.bindings.read_bytes())
        self.assertTrue(self.csh.is_file())
        self.assertEqual(self.invoke("--unbind"), 0)
        self.assertFalse(self.csh.exists())

    def test_preserves_another_scripts_binding(self):
        original = self.original + b"BINDING {\r\n   KEY=F11\r\n   SCRIPT=other.csh\r\n}\r\n"
        self.bindings.write_bytes(original)
        self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.invoke("--unbind"), 0)
        self.assertEqual(self.bindings.read_bytes(), original)
        self.assertFalse(self.csh.exists())

    def test_bindings_failure_rolls_back_launcher_creation(self):
        replace = installer._replace

        def fail_bindings_only(target, source, workspace, rollback):
            if target == self.bindings:
                raise PermissionError("bindings is locked")
            return replace(target, source, workspace, rollback)

        with patch.object(installer, "_replace", side_effect=fail_bindings_only):
            self.assertEqual(self.invoke(), 1)
        self.assertEqual(self.bindings.read_bytes(), self.original)
        self.assertFalse(self.csh.parent.exists())
        self.assert_production_backup_unchanged()
