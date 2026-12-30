"""发布几何自检只在显式请求或正式套件构建时运行。"""

import ast
import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import build_installer
from scripts.release_imports import RUNNER_UI, registered_services
from xytd_cam import app_runner
from tests.temp_paths import temp_dir


class RunnerGeometryTests(unittest.TestCase):
    def run_fresh(self, option, prelude="", forbidden=("PyQt5",), verify=""):
        script = (
            "import sys\n"
            f"{prelude}\n"
            "from xytd_cam import app_runner\n"
            "code = app_runner.main()\n"
            f"{verify}\n"
            f"loaded = set({forbidden!r}).intersection(sys.modules)\n"
            "if loaded: raise RuntimeError(f'unexpected imports: {loaded}')\n"
            "sys.exit(code)"
        )
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", script, option],
            env={**os.environ, "PYTHONPATH": str(Path(app_runner.__file__).resolve().parents[1])},
            capture_output=True, encoding="utf-8", timeout=15,
        )

    def test_self_check_stays_lazy_and_geometry_check_runs_headless(self):
        contracts = Path(app_runner.__file__).parent / "contracts/tools.py"
        services = set(registered_services(ast.parse(contracts.read_bytes())))
        lazy = self.run_fresh(
            "--self-check", forbidden=("PyQt5", "numpy", "shapely", "xytd_cam.modules.line_check.analysis"),
            verify=(
                "registered = {spec.module for spec in app_runner.TOOL_SPECS.values()}\n"
                f"diff = registered ^ {services!r}\n"
                "if diff: raise RuntimeError(f'static roots differ from registry: {diff}')\n"
                "missing = registered.difference(sys.modules)\n"
                "if missing: raise RuntimeError(f'unloaded services: {missing}')\n"
                "ui = {name.removeprefix('xytd_cam.ui.') for name in sys.modules if name.startswith('xytd_cam.ui.')}\n"
                f"extra = ui.difference({RUNNER_UI!r}, ['theme'])\n"
                "if extra: raise RuntimeError(f'unexpected UI modules: {extra}')"
            ),
        )
        self.assertEqual((lazy.returncode, lazy.stdout, lazy.stderr), (0, "OK\n", ""))
        geometry = self.run_fresh("--check-geometry")
        self.assertEqual((geometry.returncode, geometry.stdout, geometry.stderr), (0, "OK\n", ""))

    def test_missing_geometry_dependencies_fail_only_the_release_probe(self):
        blocked = "sys.modules['numpy'] = sys.modules['shapely'] = None"
        lazy = self.run_fresh("--self-check", blocked)
        self.assertEqual((lazy.returncode, lazy.stdout, lazy.stderr), (0, "OK\n", ""))
        for name in ("numpy", "shapely", "shapely.lib"):
            with self.subTest(name=name):
                proc = self.run_fresh("--check-geometry", f"sys.modules[{name!r}] = None")
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertEqual(proc.stdout, "")
                self.assertIn("几何", proc.stderr)
                self.assertIn(name, proc.stderr.partition("：")[2].lower())

    def test_failed_geos_call_or_wrong_results_cannot_pass(self):
        from shapely import box
        for target, kwargs, reason in (
            ("xytd_cam.modules.line_check.geometry.union_all", {"side_effect": OSError("GEOS unavailable")}, "GEOS unavailable"),
            ("xytd_cam.modules.line_check.geometry.union_all", {"return_value": box(0, 0, 1, 1)}, "并集"),
            ("shapely.STRtree.query", {"return_value": []}, "索引"),
        ):
            with (
                self.subTest(reason=reason), patch(target, **kwargs) as operation,
                redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr,
            ):
                self.assertEqual(app_runner.main(["--check-geometry"]), 1)
                operation.assert_called()
                self.assertEqual(stdout.getvalue(), "")
                self.assertIn(reason, stderr.getvalue())

    def test_geometry_probe_rejects_extra_arguments_and_source_redirection(self):
        for args in (["--check-geometry", "extra"], ["--dev-src", "src", "--check-geometry"]):
            with self.subTest(args=args), redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()):
                self.assertEqual(app_runner.main(args), 2)
                self.assertEqual(stdout.getvalue(), "")


class InstallerGeometryTests(unittest.TestCase):
    def test_frozen_failure_message_keeps_the_runner_diagnostic(self):
        message = "几何自检失败：无法载入 GEOS"
        for encoding in ("utf-8", "cp936"):
            with self.subTest(encoding=encoding), patch("locale.getencoding", return_value="cp936"), patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 1, b"", message.encode(encoding)),
            ):
                with self.assertRaisesRegex(RuntimeError, message):
                    build_installer._smoke_runner(Path("XYTD_Runner.exe"), "--check-geometry")

    def test_suite_probes_frozen_runner_before_packaging_and_rejects_invalid_output(self):
        with temp_dir() as temp:
            root = Path(temp).resolve()
            suite = root / "dist/XYTD_CAM_Suite"
            runner = suite / "XYTD_Runner.exe"
            bundled = suite / "_internal/xytd_cam/modules/drl"
            bundled.mkdir(parents=True)
            for name in build_installer.DRL_SCRIPTS:
                (bundled / name).write_bytes((build_installer.ROOT / "src/xytd_cam/modules/drl" / name).read_bytes())
            with (
                patch.multiple(
                    build_installer, BUILD=root / "build", DIST=root / "dist", SUITE=suite,
                    PAYLOAD=root / "build/payload/XYTD_CAM_Suite.zip",
                ),
                patch.object(build_installer, "_build"), patch.object(build_installer, "_check_pe"),
                patch.object(build_installer, "_source_revision"), patch.object(build_installer, "_zip_suite") as pack,
                patch.object(subprocess, "run") as run,
            ):
                ok = subprocess.CompletedProcess([], 0, b"OK\r\n", b"")
                run.side_effect = [ok, ok]
                with patch.object(sys, "argv", ["build_installer.py", "--target", "suite"]):
                    build_installer.main()
                self.assertEqual([call.args[0] for call in run.call_args_list], [
                    [str(runner), "--self-check"], [str(runner), "--check-geometry"],
                ])
                for code, out, err in (
                    (1, b"OK\n", b"GEOS error"), (0, b"extra\nOK\n", b""), (0, b"OK\n", b"Traceback"),
                ):
                    with self.subTest(code=code, out=out, err=err), patch.object(
                        sys, "argv", ["build_installer.py", "--target", "all"],
                    ):
                        run.side_effect = [ok, subprocess.CompletedProcess([], code, out, err)]
                        with self.assertRaisesRegex(RuntimeError, "--check-geometry"):
                            build_installer.main()
                        pack.assert_not_called()
