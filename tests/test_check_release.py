import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.build_installer import _smoke_runner
from scripts.check_release import (
    check_dist_artifacts, check_forbidden_terms, check_runner_no_qt, check_version_sync, read_pe_subsystem,
)

ROOT = Path(__file__).resolve().parents[1]


def make_pe(subsystem: int) -> bytes:
    data = bytearray(0x200)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", data, 0x80 + 4 + 20 + 68, subsystem)
    return bytes(data)


class CheckReleaseTests(unittest.TestCase):
    def test_forbidden_terms_and_version_sync_pass_on_real_repo(self):
        self.assertTrue(check_forbidden_terms(ROOT).ok, check_forbidden_terms(ROOT).detail)
        self.assertTrue(check_version_sync(ROOT).ok, check_version_sync(ROOT).detail)

    def test_forbidden_terms_detects_offenders_in_src_and_design(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "x.py").write_text("# \u9632\u710a\n", encoding="utf-8")
            result = check_forbidden_terms(root)
            self.assertFalse(result.ok)
            self.assertIn("x.py", result.detail)
            (root / "src" / "x.py").unlink()
            (root / "design.md").write_text("# \u9632\u710a\n", encoding="utf-8")
            result = check_forbidden_terms(root)
            self.assertFalse(result.ok)
            self.assertIn("design.md", result.detail)

    def test_version_sync_detects_stale_readme(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            tokens_dir = root / "src" / "xytd_cam" / "ui"
            tokens_dir.mkdir(parents=True)
            (tokens_dir / "tokens.py").write_text(
                'APP_VERSION = "V9.9"\nRECORDER_VERSION = "V1.1"\nMODULE_VERSIONS = {"makedwg": "V1.3"}\n',
                encoding="utf-8",
            )
            (root / "README.md").write_text("当前版本 V1.8，模块 V1.2。", encoding="utf-8")
            result = check_version_sync(root)
            self.assertFalse(result.ok)
            self.assertIn("V9.9", result.detail)

    def test_runner_no_qt_passes_on_real_sources(self):
        result = check_runner_no_qt(ROOT)
        self.assertEqual(result.name, "runner_no_qt")
        self.assertTrue(result.ok, result.detail)

    def test_runner_no_qt_detects_qualified_aliased_and_relative_imports(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            src = root / "src" / "xytd_cam"
            core = src / "core"
            core.mkdir(parents=True)
            (src / "app_runner.py").write_text(
                "if False:\n"
                "    import PyQt5.QtWidgets as widgets\n"
                "from xytd_cam import ui\n"
                "from .ui import align_frame_window\n",
                encoding="utf-8",
            )
            (core / "rpc_codec.py").write_text(
                "from xytd_cam.ui.contracts import LayerMeta\n"
                "from xytd_cam.ui import contracts\n", encoding="utf-8",
            )
            (core / "rpc_bridge.py").write_text(
                "from PyQt5 import QtCore\n"
                "from ..ui.makedwg_window import MakeDwgWindow\n"
                "from ..ui import contracts as dto\n", encoding="utf-8",
            )
            result = check_runner_no_qt(root)
            self.assertFalse(result.ok)
            for offender in ("PyQt5.QtWidgets", "导入 PyQt5", "导入 xytd_cam.ui",
                             "xytd_cam.ui.align_frame_window", "xytd_cam.ui.makedwg_window"):
                self.assertIn(offender, result.detail)
            self.assertNotIn("rpc_codec.py", result.detail)
            self.assertNotIn("contracts", result.detail)

    @patch("scripts.build_installer.subprocess.run")
    def test_installer_smoke_uses_self_check_and_rejects_failed_or_dirty_output(self, run):
        runner = ROOT / "dist" / "XYTD_CAM_Suite" / "XYTD_Runner.exe"
        command = [str(runner), "--self-check"]
        run.return_value = subprocess.CompletedProcess(command, 0, b"OK\r\n", b"")
        _smoke_runner(runner)
        run.assert_called_once_with(command, cwd=runner.parent, capture_output=True, timeout=15,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        for code, output, errors in (
            (1, b"OK\n", b""),
            (0, b"", b""),
            (0, b"OK\n", b"Traceback"),
            (0, b"OK\n", b"ModuleNotFoundError"),
        ):
            with self.subTest(code=code, output=output, errors=errors):
                run.return_value = subprocess.CompletedProcess(command, code, output, errors)
                with self.assertRaisesRegex(RuntimeError, "Runner 冒烟失败"):
                    _smoke_runner(runner)

    def test_read_pe_subsystem_distinguishes_gui_console_and_bad(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            gui = root / "gui.exe"
            gui.write_bytes(make_pe(2))
            console = root / "console.exe"
            console.write_bytes(make_pe(3))
            self.assertEqual(read_pe_subsystem(gui), 2)
            self.assertEqual(read_pe_subsystem(console), 3)
            bad = root / "bad.exe"
            bad.write_bytes(b"not a pe file at all")
            with self.assertRaises(ValueError):
                read_pe_subsystem(bad)

    def test_dist_artifacts_fails_on_wrong_runner_or_missing_setup(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            suite = root / "dist" / "XYTD_CAM_Suite"
            suite.mkdir(parents=True)
            setup = root / "dist" / "XYTD_CAM_Setup_V9.9.exe"
            setup.write_bytes(make_pe(2))
            (suite / "XYTD_Dock.exe").write_bytes(make_pe(2))
            (suite / "XYTD_Runner.exe").write_bytes(make_pe(2))  # 误用 GUI
            result = check_dist_artifacts(root, "V9.9")
            self.assertFalse(result.ok)
            self.assertIn("XYTD_Runner.exe", result.detail)
            # 缺失安装包
            setup.unlink()
            result = check_dist_artifacts(root, "V9.9")
            self.assertFalse(result.ok)
            self.assertIn("缺失", result.detail)


if __name__ == "__main__":
    unittest.main()
