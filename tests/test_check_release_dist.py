import struct
import tempfile
import unittest
from pathlib import Path

from scripts import build_installer, release_carchive
from scripts.check_release import (
    CArchiveEntry,
    check_dist_artifacts,
    read_carchive_toc,
)

if __package__:
    from .release_policy_cases import make_pe, ROOT
else:
    from release_policy_cases import make_pe, ROOT


def _make_pyinstaller_pe(subsystem: int, entries) -> bytes:
    """构造带合法 PyInstaller CArchive（TOC + MEI Cookie）的极简假 PE。"""
    toc = bytearray()
    for name, typecode, size in entries:
        raw_name = name.encode("utf-8") + b"\x00"
        header_len = struct.calcsize("!IIIIBc")
        pad = (-((header_len + len(raw_name)) % 16)) % 16
        entry_len = header_len + len(raw_name) + pad
        toc.extend(struct.pack("!IIIIBc", entry_len, 0, size, size, 0, typecode.encode("ascii")))
        toc.extend(raw_name + b"\x00" * pad)
    cookie_len = struct.calcsize("!8sIIII64s")
    pkg_len = len(toc) + cookie_len
    cookie = struct.pack(
        "!8sIIII64s",
        b"MEI\x0c\x0b\x0a\x0b\x0e",
        pkg_len,
        0,
        len(toc),
        308,
        b"python38.dll".ljust(64, b"\x00"),
    )
    return make_pe(subsystem) + bytes(toc) + cookie


class CheckReleaseDistTests(unittest.TestCase):
    def test_dist_artifacts_fails_on_wrong_runner_or_missing_setup(self):
        dock_entries = (("app_dock", "s", 1024), ("pyi_rth_pyqt5", "s", 512), ("PYZ-00.pyz", "z", 3_000_000))
        runner_entries = (("app_runner", "s", 1024), ("PYZ-00.pyz", "z", 1_200_000))
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            suite = root / "dist" / "XYTD_CAM_Suite"
            (suite / "_internal").mkdir(parents=True)
            setup = root / "dist" / "XYTD_CAM_Setup_V9.9.exe"
            setup.write_bytes(make_pe(2))
            (suite / "XYTD_Dock.exe").write_bytes(_make_pyinstaller_pe(2, dock_entries))
            (suite / "XYTD_Runner.exe").write_bytes(_make_pyinstaller_pe(3, runner_entries))
            passed = check_dist_artifacts(root, "V9.9")
            self.assertTrue(passed.ok, passed.detail)
            self.assertIn("1200000 B", passed.detail)
            self.assertIn("3000000 B", passed.detail)

            # 误用 GUI 子系统
            (suite / "XYTD_Runner.exe").write_bytes(_make_pyinstaller_pe(2, runner_entries))
            result = check_dist_artifacts(root, "V9.9")
            self.assertFalse(result.ok)
            self.assertIn("XYTD_Runner.exe", result.detail)
            # 缺失安装包
            setup.unlink()
            result = check_dist_artifacts(root, "V9.9")
            self.assertFalse(result.ok)
            self.assertIn("缺失", result.detail)

    def test_dist_artifacts_rejects_forbidden_runner_scripts_and_pyz_bloat(self):
        dock_entries = (("app_dock", "s", 1024), ("pyi_rth_pyqt5", "s", 512), ("PYZ.pyz", "z", 2_500_000))
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            suite = root / "dist" / "XYTD_CAM_Suite"
            (suite / "_internal").mkdir(parents=True)
            (root / "dist" / "XYTD_CAM_Setup_V9.9.exe").write_bytes(make_pe(2))
            (suite / "XYTD_Dock.exe").write_bytes(_make_pyinstaller_pe(2, dock_entries))

            for bad_script in ("pyi_rth_pyqt5", "pyi_rth_multiprocessing"):
                with self.subTest(bad_script=bad_script):
                    runner_entries = (("app_runner", "s", 1024), (bad_script, "s", 512), ("PYZ.pyz", "z", 900_000))
                    (suite / "XYTD_Runner.exe").write_bytes(_make_pyinstaller_pe(3, runner_entries))
                    result = check_dist_artifacts(root, "V9.9")
                    self.assertFalse(result.ok)
                    self.assertIn(bad_script, result.detail)

            for pyz_size in (2_500_000, 2_800_000):
                with self.subTest(pyz_size=pyz_size):
                    runner_entries = (("app_runner", "s", 1024), ("PYZ-00.pyz", "z", pyz_size))
                    (suite / "XYTD_Runner.exe").write_bytes(_make_pyinstaller_pe(3, runner_entries))
                    result = check_dist_artifacts(root, "V9.9")
                    self.assertFalse(result.ok)
                    self.assertIn(f"{pyz_size} B", result.detail)

            # 缺少内嵌 PYZ
            (suite / "XYTD_Runner.exe").write_bytes(_make_pyinstaller_pe(3, (("app_runner", "s", 1024),)))
            result = check_dist_artifacts(root, "V9.9")
            self.assertFalse(result.ok)
            self.assertIn("缺少内嵌 PYZ", result.detail)

    def test_dist_artifacts_rejects_excluded_qt_dlls_case_insensitively(self):
        dock_entries = (("app_dock", "s", 1024), ("PYZ-00.pyz", "z", 2_000_000))
        runner_entries = (("app_runner", "s", 1024), ("PYZ-00.pyz", "z", 800_000))
        for rel_path in (
            "PyQt5/Qt5/bin/opengl32sw.dll",
            "PyQt5/Qt5/bin/D3DCOMPILER_47.DLL",
            "nested/sub/LibGLESv2.dll",
        ):
            with self.subTest(rel_path=rel_path), tempfile.TemporaryDirectory(dir=".") as tmp:
                root = Path(tmp)
                suite = root / "dist" / "XYTD_CAM_Suite"
                (suite / "_internal").mkdir(parents=True)
                (root / "dist" / "XYTD_CAM_Setup_V9.9.exe").write_bytes(make_pe(2))
                (suite / "XYTD_Dock.exe").write_bytes(_make_pyinstaller_pe(2, dock_entries))
                (suite / "XYTD_Runner.exe").write_bytes(_make_pyinstaller_pe(3, runner_entries))
                dll = suite / "_internal" / rel_path
                dll.parent.mkdir(parents=True, exist_ok=True)
                dll.write_bytes(b"MZ")
                result = check_dist_artifacts(root, "V9.9")
                self.assertFalse(result.ok)
                self.assertIn(rel_path, result.detail)

    def test_shared_spec_needed_excludes_opengl_angle_dlls_regardless_of_case(self):
        namespace = {"SPECPATH": str(ROOT / "build")}
        exec(build_installer._SHARED, namespace)
        needed = namespace["needed"]
        for bad in (
            r"PyQt5\Qt5\bin\opengl32sw.dll",
            "PyQt5/Qt5/bin/D3DCOMPILER_47.DLL",
            "PyQt5/Qt5/bin/libGLESv2.dll",
            "libglesv2.dll",
            "PyQt5/Qt5/translations/qtbase_zh_CN.qm",
        ):
            self.assertFalse(needed((bad, "dummy", "BINARY")), bad)
        for good in (
            r"PyQt5\Qt5\bin\Qt5Widgets.dll",
            "PyQt5/Qt5/plugins/platforms/qwindows.dll",
            "python38.dll",
        ):
            self.assertTrue(needed((good, "dummy", "BINARY")), good)

    def test_read_carchive_toc_parses_entries_and_rejects_non_carchive(self):
        self.assertIs(CArchiveEntry, release_carchive.CArchiveEntry)
        self.assertIs(read_carchive_toc, release_carchive.read_carchive_toc)
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            exe = Path(tmp) / "sample.exe"
            exe.write_bytes(_make_pyinstaller_pe(3, (("app_runner", "s", 2048), ("PYZ-00.pyz", "z", 654321))))
            entries = read_carchive_toc(exe)
            self.assertIsInstance(entries[0], CArchiveEntry)
            self.assertEqual([(e.name, e.typecode, e.length) for e in entries], [
                ("app_runner", "s", 2048),
                ("PYZ-00.pyz", "z", 654321),
            ])
            plain = Path(tmp) / "plain.exe"
            plain.write_bytes(make_pe(3))
            with self.assertRaisesRegex(ValueError, "CArchive"):
                read_carchive_toc(plain)


if __name__ == "__main__":
    unittest.main()
