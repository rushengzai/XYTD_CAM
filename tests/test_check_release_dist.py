import ast
import io
import json
import struct
import subprocess
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

from scripts import build_installer, release_carchive
from scripts.check_release import (
    CArchiveEntry,
    check_dist_artifacts,
    read_carchive_toc,
)
from tests.temp_paths import temp_dir

if __package__:
    from .release_policy_cases import make_pe, ROOT
else:
    from release_policy_cases import make_pe, ROOT


def _make_pyinstaller_pe(subsystem: int, entries, version=312, machine=0x8664) -> bytes:
    """构造带合法 PyInstaller CArchive（TOC + MEI Cookie）的极简假 PE。"""
    pe = bytearray(make_pe(subsystem))
    struct.pack_into("<H", pe, 0x84, machine)
    struct.pack_into("<H", pe, 0x98, 0x20B)
    body = bytearray()
    toc = bytearray()
    for name, typecode, data in entries:
        compressed = isinstance(data, bytes)
        size = len(data) if compressed else data
        packed = zlib.compress(data) if compressed else bytes(size)
        raw_name = name.encode("utf-8") + b"\x00"
        header_len = struct.calcsize("!IIIIBc")
        pad = (-((header_len + len(raw_name)) % 16)) % 16
        entry_len = header_len + len(raw_name) + pad
        toc.extend(struct.pack("!IIIIBc", entry_len, len(body), len(packed), size, compressed, typecode.encode("ascii")))
        body.extend(packed)
        toc.extend(raw_name + b"\x00" * pad)
    cookie_len = struct.calcsize("!8sIIII64s")
    pkg_len = len(body) + len(toc) + cookie_len
    cookie = struct.pack(
        "!8sIIII64s",
        b"MEI\x0c\x0b\x0a\x0b\x0e",
        pkg_len,
        len(body),
        len(toc),
        version,
        f"python{version // 100}{version % 100}.dll".encode(),
    )
    return bytes(pe + body + toc + cookie)


class Candidate:
    head = "a" * 40
    runtimes = (
        "python312.dll", "python3.dll", "VCRUNTIME140.dll", "VCRUNTIME140_1.dll",
        "PyQt5/Qt5/bin/Qt5Core.dll", "PyQt5/Qt5/bin/Qt5Widgets.dll", "PyQt5/Qt5/bin/Qt5Gui.dll",
        "PyQt5/Qt5/plugins/platforms/qwindows.dll",
        "numpy.libs/libscipy_openblas64_-abcdef.dll", "numpy/_core/_multiarray_umath.cp312-win_amd64.pyd",
        "Shapely.libs/geos-123.dll", "Shapely.libs/geos_c-456.dll",
        "shapely/lib.cp312-win_amd64.pyd", "shapely/_geos.cp312-win_amd64.pyd",
    )

    def __init__(self, root):
        self.root = root
        self.record = root / "record.txt"
        self.suite = root / "dist" / "XYTD_CAM_Suite"
        self.setup = self.suite.parent / "XYTD_CAM_Setup_V9.9.exe"
        self.dock = self.suite / "XYTD_Dock.exe"
        self.runner = self.suite / "XYTD_Runner.exe"
        self.recorder = self.suite.parent / "XYTD_Recorder_V1.9.exe"
        for item in self.runtimes:
            path = self.suite / "_internal" / item
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"runtime")
        self.dock.write_bytes(_make_pyinstaller_pe(2, (("app_dock", "s", 1024), ("pyi_rth_pyqt5", "s", 512),
                                                    ("PYZ-00.pyz", "z", 3_000_000))))
        self.runner.write_bytes(_make_pyinstaller_pe(3, (("app_runner", "s", 1024), ("PYZ-00.pyz", "z", 1_200_000))))
        self.recorder.write_bytes(_make_pyinstaller_pe(2, (("app_recorder", "s", 15), ("PYZ.pyz", "z", 10))))
        self.pack()
        self.capture()
        src = self.root / "src/xytd_cam"
        (src / "contracts").mkdir(parents=True)
        (src / "modules").mkdir()
        (src / "contracts/tools.py").write_text(
            "APP_VERSION='V9.9'\nRECORDER_VERSION='V1.9'\nMODULE_VERSIONS={'active':'V1.0'}\n", "utf-8")
        (src / "modules/dock.py").write_text(
            "from types import SimpleNamespace as Item\n"
            f"TOOLS = [Item(tool_id=k, enabled=True) for k in {self.data['enabled_tools']!r}]\n"
            "TOOLS.append(Item(tool_id='disabled', enabled=False))\n", "utf-8")

    def pack(self, extra=(), entry="app_installer"):
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in self.suite.rglob("*"):
                if path.is_file():
                    archive.write(path, path.relative_to(self.suite).as_posix())
            for name in extra:
                archive.writestr(name, b"old")
        self.setup.write_bytes(_make_pyinstaller_pe(2, (
            (entry, "s", 512), ("PYZ.pyz", "z", 100), (r"payload\XYTD_CAM_Suite.zip", "b", payload.getvalue()),
        )))

    def capture(self):
        with patch.object(build_installer, "_source_revision", return_value=self.head), \
             patch.multiple(build_installer, APP_VERSION="V9.9", RECORDER_VERSION="V1.9"):
            self.data = build_installer._build_evidence(
                self.head, (self.setup, self.dock, self.runner, self.recorder))
        self.save()

    def save(self):
        self.record.write_text("构建记录 " + json.dumps(self.data, sort_keys=True) + "\n", "utf-8-sig")

    def check(self, *, head=None, status=b""):
        def git(cmd, **kwargs):
            if cmd[0] != "git" or kwargs["cwd"] != self.root:
                raise AssertionError(cmd)
            if cmd[1] == "status":
                return status
            if cmd[1:] == ["rev-parse", "HEAD"]:
                return (head or self.head).encode()
            raise AssertionError(cmd)

        with patch.object(subprocess, "check_output", side_effect=git):
            return check_dist_artifacts(self.root, "V9.9", build_record=self.record)


class CheckReleaseDistTests(unittest.TestCase):
    def test_both_suite_executables_include_shared_contracts(self):
        suite = ast.parse(build_installer._SUITE_SPEC)
        analyses = {
            stmt.targets[0].id: stmt.value for stmt in suite.body
            if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name)
        }
        for target in ("a_dock", "a_runner"):
            with self.subTest(target=target):
                hidden = next(kw.value for kw in analyses[target].keywords if kw.arg == "hiddenimports")
                self.assertIn("['xytd_cam.contracts.' + name for name in contracts]", ast.unparse(hidden))

    def sample(self):
        folder = temp_dir()
        self.addCleanup(folder.cleanup)
        return Candidate(Path(folder.name))

    def assert_rejected(self, result, *words):
        self.assertFalse(result.ok, result.detail)
        for word in words:
            self.assertIn(word, result.detail)

    def test_candidate_requires_original_record_and_same_clean_head(self):
        sample = self.sample()
        sample.record.write_text(json.dumps(sample.data), "utf-8")
        result = sample.check()
        self.assertTrue(result.ok, result.detail)
        self.assert_rejected(sample.check(head="b" * 40), "source_commit")
        self.assert_rejected(sample.check(status=b" M src/app.py"), "工作区")
        for key, value in (
            ("source_commit", None), ("source_commit", ""), ("app_version", "V9.8"),
            ("recorder_version", "V1.0"), ("enabled_tools", []), ("sha256", {}),
        ):
            with self.subTest(key=key, value=value), patch.dict(sample.data, {key: value}):
                sample.save()
                self.assert_rejected(sample.check(), key)
        del sample.data["source_commit"]
        sample.save()
        self.assert_rejected(sample.check(), "source_commit")
        for raw in ('[{}]', '构建记录 {', '{}\n{}', '{"source_commit":"a","source_commit":"b"}'):
            with self.subTest(raw=raw):
                sample.record.write_text(raw, "utf-8")
                self.assert_rejected(sample.check(), "构建记录")
        sample.record.unlink()
        self.assert_rejected(sample.check(), "构建记录")

    def test_each_digest_and_recorder_are_required(self):
        sample = self.sample()
        for name in sample.data["sha256"].copy():
            with self.subTest(file=name), patch.dict(sample.data["sha256"], {name: "0" * 64}):
                sample.save()
                self.assert_rejected(sample.check(), name, "SHA256")
        sample.save()
        sample.recorder.write_bytes(_make_pyinstaller_pe(3, (("PYZ.pyz", "z", 21),)))
        self.assert_rejected(sample.check(), sample.recorder.name, "SHA256", "Subsystem")
        sample.recorder.unlink()
        self.assert_rejected(sample.check(), sample.recorder.name, "缺失")

    def test_wrong_application_cannot_pass_with_matching_hashes(self):
        sample = self.sample()
        for entries, message in (
            ((), "app_recorder"),
            ((("app_dock", "s", 15), ("PYZ.pyz", "z", 10)), "app_recorder"),
            ((("app_recorder", "s", 15), ("PYZ.pyz", "z", 0)), "PYZ"),
        ):
            with self.subTest(entries=entries):
                sample.recorder.write_bytes(_make_pyinstaller_pe(2, entries))
                sample.capture()
                self.assert_rejected(sample.check(), sample.recorder.name, message)
        sample = self.sample()
        sample.dock.write_bytes(_make_pyinstaller_pe(2, (("app_recorder", "s", 12), ("PYZ.pyz", "z", 200))))
        sample.runner.write_bytes(_make_pyinstaller_pe(3, (("app_dock", "s", 10), ("PYZ.pyz", "z", 100))))
        sample.pack(entry="app_runner")
        sample.capture()
        self.assert_rejected(sample.check(), "app_dock", "app_runner", "app_installer")

    def test_pe_header_must_match_the_builders_x64_requirements(self):
        sample = self.sample()
        original = sample.recorder.read_bytes()
        for offset, bad in ((0, b"XX"), (0x98, b"\x0b\x01")):
            with self.subTest(offset=offset):
                sample.recorder.write_bytes(original[:offset] + bad + original[offset + len(bad):])
                sample.capture()
                self.assert_rejected(sample.check(), sample.recorder.name, "PE")

    def test_payload_cannot_mix_runner_or_add_or_omit_files_even_with_new_hashes(self):
        sample = self.sample()
        same_size = bytearray(sample.runner.read_bytes())
        same_size[0x220] ^= 1
        sample.runner.write_bytes(same_size)
        sample.capture()
        self.assert_rejected(sample.check(), "载荷内容不一致", "XYTD_Runner.exe")
        sample.runner.write_bytes(_make_pyinstaller_pe(3, (("app_runner", "s", 10), ("PYZ.pyz", "z", 21))))
        sample.capture()
        self.assert_rejected(sample.check(), "载荷", "XYTD_Runner.exe")
        sample.pack(extra=("_internal/old.dll",))
        sample.capture()
        (sample.suite / "_internal/new.dll").write_bytes(b"extra")
        self.assert_rejected(sample.check(), "载荷", "old.dll", "new.dll")
        sample.pack(extra=("xytd_runner.exe",))
        sample.capture()
        self.assert_rejected(sample.check(), "载荷", "重复")
        sample.setup.write_bytes(_make_pyinstaller_pe(2, (
            ("app_installer", "s", 10), ("PYZ.pyz", "z", 100), ("payload/XYTD_CAM_Suite.zip", "b", b"not zip"),
        )))
        sample.capture()
        self.assert_rejected(sample.check(), "载荷")

    def test_runtime_must_match_even_if_missing_from_both_suite_and_zip(self):
        sample = self.sample()
        for name in ("python312.dll", "Shapely.libs/geos_c-456.dll", "numpy.libs/libscipy_openblas64_-abcdef.dll"):
            (sample.suite / "_internal" / name).unlink()
        sample.pack()
        sample.capture()
        self.assert_rejected(sample.check(), "python312.dll", "geos_c", "openblas")

    def test_nested_backup_is_not_an_installed_runtime(self):
        sample = self.sample()
        folder = sample.suite / "_internal/Shapely.libs"
        (folder / "geos_c-456.dll").unlink()
        (folder / "geos_c-backup").mkdir()
        (folder / "geos_c-backup/geos_c-456.dll").write_bytes(b"old")
        sample.pack()
        sample.capture()
        self.assert_rejected(sample.check(), "geos_c")

    def test_wrong_python_runtime_and_32bit_executable(self):
        sample = self.sample()
        sample.runner.write_bytes(_make_pyinstaller_pe(3, (("PYZ.pyz", "z", 20),), version=308))
        sample.recorder.write_bytes(_make_pyinstaller_pe(2, (("PYZ.pyz", "z", 20),), machine=0x14c))
        sample.pack()
        sample.capture()
        self.assert_rejected(sample.check(), "python38.dll", sample.recorder.name, "x64")

    def test_old_structurally_valid_setup_without_record_is_not_a_candidate(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            suite = root / "dist" / "XYTD_CAM_Suite"
            (suite / "_internal").mkdir(parents=True)
            (root / "dist" / "XYTD_CAM_Setup_V9.9.exe").write_bytes(make_pe(2))
            (suite / "XYTD_Dock.exe").write_bytes(_make_pyinstaller_pe(2, (("PYZ.pyz", "z", 100),)))
            (suite / "XYTD_Runner.exe").write_bytes(_make_pyinstaller_pe(3, (("PYZ.pyz", "z", 20),)))
            result = check_dist_artifacts(root, "V9.9")
            self.assertFalse(result.ok, result.detail)
            for diagnostic in ("构建记录", "XYTD_Recorder", "python312.dll", "载荷"):
                self.assertIn(diagnostic, result.detail)

    def test_dist_artifacts_fails_on_wrong_runner_or_missing_setup(self):
        runner_entries = (("app_runner", "s", 1024), ("PYZ-00.pyz", "z", 1_200_000))
        with temp_dir() as tmp:
            root = Path(tmp)
            sample = Candidate(root)
            passed = sample.check()
            self.assertTrue(passed.ok, passed.detail)
            self.assertIn("1200000 B", passed.detail)
            self.assertIn("3000000 B", passed.detail)

            # 误用 GUI 子系统
            sample.runner.write_bytes(_make_pyinstaller_pe(2, runner_entries))
            result = sample.check()
            self.assertFalse(result.ok)
            self.assertIn("XYTD_Runner.exe", result.detail)
            self.assertIn("Subsystem", result.detail)
            # 缺失安装包
            sample.setup.unlink()
            result = sample.check()
            self.assertFalse(result.ok)
            self.assertIn("缺失", result.detail)

    def test_dist_artifacts_rejects_forbidden_runner_scripts_and_pyz_bloat(self):
        dock_entries = (("app_dock", "s", 1024), ("pyi_rth_pyqt5", "s", 512), ("PYZ.pyz", "z", 2_500_000))
        with temp_dir() as tmp:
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
            with self.subTest(rel_path=rel_path), temp_dir() as tmp:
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
        with temp_dir() as tmp:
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
