"""核对冻结版机台核验文件的范围、位置与原字节，不运行打包器。"""

from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import build_installer as build
from xytd_cam.modules.drl import drl_machine_site
from tests.temp_paths import temp_dir


class DrlMachinePackTests(unittest.TestCase):
    def test_suite_spec_and_standalone_ship_exact_site_references(self):
        names = {"drl_machine_hook.py", "drl_machine.py", "drl_machine_input.py"}
        self.assertEqual(set(drl_machine_site.SCRIPTS), names)
        namespace = {"SPECPATH": str(build.BUILD)}
        exec(build._SUITE_SPEC.split("a_dock = Analysis(", 1)[0], namespace)
        expected = {(str(build.ROOT / "src/xytd_cam/modules/drl" / name), "xytd_cam/modules/drl") for name in names}
        self.assertEqual({entry for entry in namespace["assets"] if entry[1] != "assets"}, expected)
        self.assertTrue({"drl.drl_machine", "drl.drl_machine_hook", "drl.drl_machine_input",
                         "drl.drl_machine_site", "drl.machine_runtime"} <= set(namespace["modules"]))
        with patch.object(build.subprocess, "run") as run, patch.object(build, "_smoke_runner"), \
                patch.object(build, "_check_pe", return_value=b"asInvoker"):
            for target in ("runner", "dock", "recorder"):
                build._standalone(target)
                cmd = run.call_args.args[0]
                data = {cmd[i + 1] for i, arg in enumerate(cmd) if arg == "--add-data"}
                self.assertEqual({value for value in data if not value.endswith(";assets")},
                                 set() if target == "recorder" else {f"{src};{dst}" for src, dst in expected})

    def test_frozen_site_reads_only_matching_files(self):
        with temp_dir() as name:
            suite = Path(name).resolve()
            core = suite / "_internal/xytd_cam/modules/drl"
            core.mkdir(parents=True)
            with patch.object(build, "ROOT", suite):
                src = suite / "src/xytd_cam/modules/drl"
                src.mkdir(parents=True)
                expected = {file: file.encode("ascii") + b"\r\n" for file in build.DRL_SCRIPTS}
                for file, raw in expected.items():
                    (src / file).write_bytes(raw)
                    with self.assertRaises(RuntimeError):
                        build._check_drl_sources(suite)
                    (core / file).write_bytes(raw)
                build._check_drl_sources(suite)
                with patch.object(drl_machine_site, "__file__", str(core / "drl_machine_site.py")):
                    self.assertEqual(drl_machine_site.sources(), expected)
                (core / "drl_machine.py").write_bytes(b"drl_machine.py\n")
                with self.assertRaises(RuntimeError):
                    build._check_drl_sources(suite)
