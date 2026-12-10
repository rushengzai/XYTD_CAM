import struct
import tempfile
import unittest
from pathlib import Path

from scripts.check_release import (
    CheckResult, check_dist_artifacts, check_forbidden_terms, check_version_sync, read_pe_subsystem,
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
