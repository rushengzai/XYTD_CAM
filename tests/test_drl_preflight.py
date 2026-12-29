from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.modules.drl.selection import PROTOTYPE_MACHINE, check_drl_dependencies, check_drl_output
from tests.temp_paths import temp_dir


class DrlPreflightTests(unittest.TestCase):
    REQUIRED = (
        "sys/hooks/ncd/config/machines/lt_excellon",
        "sys/hooks/ncd/set_table",
        "sys/hooks/ncd/out_file",
        "AutoCAM.LT/ncd_set_table.LT.exe",
        "AutoCAM.LT/ncd_out_file.LT.exe",
    )

    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve() / "genesis"
        self.other = self.root.parent / "another_genesis"
        for item in self.REQUIRED:
            path = self.root / item
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture\n")
        env = patch.dict(os.environ, {"GENESIS_DIR": str(self.root), "GENESIS_EDIR": ""})
        self.addCleanup(env.stop)
        env.start()
        install = patch("xytd_cam.modules.drl.selection.configured_genesis_dir", return_value="")
        self.addCleanup(install.stop)
        self.configured = install.start()
        roots = patch("xytd_cam.modules.drl.selection.GENESIS_ROOTS", (self.root, self.other))
        self.addCleanup(roots.stop)
        roots.start()

    def test_standard_layout_checks_each_dependency_read_only(self):
        check_drl_dependencies("lt_excellon")
        for item in self.REQUIRED:
            with self.subTest(item=item):
                path = self.root / item
                self.assertEqual(path.read_bytes(), b"fixture\n")
                path.unlink()
                with self.assertRaises(RuntimeError) as raised:
                    check_drl_dependencies("lt_excellon")
                self.assertIn("lt_excellon", str(raised.exception))
                self.assertIn(item, str(raised.exception))
                self.assertFalse(path.exists())
                path.write_bytes(b"fixture\n")

    def test_empty_directory_and_unreadable_dependencies_are_reported(self):
        with patch.object(Path, "open", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(RuntimeError, "denied"):
                check_drl_dependencies("lt_excellon")
        (self.root / self.REQUIRED[1]).write_bytes(b"")
        exe = self.root / self.REQUIRED[3]
        exe.unlink()
        exe.mkdir()
        with self.assertRaises(RuntimeError) as raised:
            check_drl_dependencies("lt_excellon")
        self.assertIn(self.REQUIRED[1], str(raised.exception))
        self.assertIn(self.REQUIRED[3], str(raised.exception))

    def test_custom_machine_only_requires_its_own_definition(self):
        custom = (self.root / self.REQUIRED[0]).with_name("line-2.v3")
        with self.assertRaisesRegex(RuntimeError, "line-2.v3"):
            check_drl_dependencies("line-2.v3")
        custom.write_bytes(b"fixture")
        for item in self.REQUIRED:
            (self.root / item).unlink()
        check_drl_dependencies("line-2.v3")

    def test_offline_prototype_rejected_before_lookup_even_with_machine_file(self):
        (self.root / self.REQUIRED[0]).with_name(PROTOTYPE_MACHINE).write_bytes(b"fixture")
        with patch("xytd_cam.modules.drl.selection._genesis_root", return_value=self.root) as lookup:
            for name in (PROTOTYPE_MACHINE, PROTOTYPE_MACHINE.upper(), " Xytd_Excellon_Proto "):
                with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, "离线原型.*set_table.*out_file"):
                    check_drl_dependencies(name)
            lookup.assert_not_called()

    def test_invalid_machine_and_lt_case_variant_rejected_before_path_lookup(self):
        for name in ("", " ", ".", "..", "lt_excellon.", "LT_EXCELLON", "NUL", "bad,arg=2",
                     "x\nCOM", "a\x00b", "../set_table", r"..\set_table", "D:driver", "dev?"):
            with self.subTest(name=name), patch.object(Path, "is_file") as is_file:
                with self.assertRaisesRegex(RuntimeError, "机台"):
                    check_drl_dependencies(name)
                is_file.assert_not_called()

    def test_explicit_root_never_borrows_dependencies_from_another_installation(self):
        self.configured.return_value = str(self.root)
        with patch.dict(os.environ, {"GENESIS_DIR": str(self.other), "GENESIS_EDIR": str(self.root / "e105")}):
            with self.assertRaisesRegex(RuntimeError, "another_genesis"):
                check_drl_dependencies("lt_excellon")
        with patch.dict(os.environ, {"GENESIS_DIR": "relative"}):
            with self.assertRaisesRegex(RuntimeError, "绝对路径"):
                check_drl_dependencies("lt_excellon")

    def test_program_directory_and_install_config_take_precedence_over_discovery(self):
        self.configured.return_value = str(self.other)
        with patch.dict(os.environ, {"GENESIS_DIR": "", "GENESIS_EDIR": str(self.root / "e105")}):
            check_drl_dependencies("lt_excellon")
        with patch.dict(os.environ, {"GENESIS_DIR": "", "GENESIS_EDIR": "e105"}):
            with self.assertRaisesRegex(RuntimeError, "another_genesis"):
                check_drl_dependencies("lt_excellon")
            self.configured.return_value = str(self.root)
            check_drl_dependencies("lt_excellon")

    def test_discovery_requires_a_unique_standard_root(self):
        with patch.dict(os.environ, {"GENESIS_DIR": ""}):
            check_drl_dependencies("lt_excellon")
            (self.other / "sys").mkdir(parents=True)
            with self.assertRaisesRegex(RuntimeError, "GENESIS_DIR"):
                check_drl_dependencies("lt_excellon")
            with patch("xytd_cam.modules.drl.selection.GENESIS_ROOTS", ()):
                with self.assertRaisesRegex(RuntimeError, "GENESIS_DIR"):
                    check_drl_dependencies("lt_excellon")


class DrlOutputPathTests(unittest.TestCase):
    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.job = "2S12345B0"
        self.name = f"{self.job} F01_.DRL"

    def test_directory_probe_uses_existing_parent_without_creating_destination(self):
        selected = self.root / "中文 目录,归档" / self.job
        with patch("tempfile.TemporaryFile", wraps=tempfile.TemporaryFile) as probe:
            check_drl_output(selected, self.job, (self.name, "other.DRL"), auto_sort=True, scaled=False)
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(probe.call_args.kwargs["dir"], self.root)
        self.assertEqual(list(self.root.iterdir()), [])
        with patch("tempfile.TemporaryFile", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(RuntimeError, "归档.*denied"):
                check_drl_output(selected, self.job, (self.name,), auto_sort=False, scaled=False)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_file_as_ancestor_and_directory_as_output_are_rejected(self):
        occupied = self.root / "occupied"
        occupied.write_bytes(b"keep")
        for target in (occupied, occupied / "subfolder"):
            with self.subTest(target=target), self.assertRaisesRegex(RuntimeError, "occupied"):
                check_drl_output(target, self.job, (self.name,), auto_sort=True, scaled=False)
        self.assertEqual(occupied.read_bytes(), b"keep")
        (self.root / self.name).mkdir()
        with self.assertRaisesRegex(RuntimeError, "F01_"):
            check_drl_output(self.root, self.job, (self.name,), auto_sort=False, scaled=True)
        self.assertTrue((self.root / self.name).is_dir())

    def test_read_only_second_file_is_detected_in_actual_delivery_folder(self):
        version = self.root / "中文" / "B0"
        drl = version / "DRL"
        for index, (selected, folder, auto, scaled, suffix) in enumerate((
            (self.root, self.root, False, False, "_"),
            (version.parent, version.parent, False, True, "_"),
            (version.parent, drl / "一比一", True, False, "_"),
            (version, drl, True, True, "_"),
            (version, drl, True, False, " X-1.0Y-1.0"),
            (version, drl, True, False, " X+0.1Y+3.0"),
        )):
            with self.subTest(index=index):
                name = f"{self.job} F{index + 2:02d}{suffix}.DRL"
                folder.mkdir(parents=True, exist_ok=True)
                existing = folder / name
                existing.write_bytes(b"old DRL")
                existing.chmod(stat.S_IREAD)
                try:
                    with self.assertRaisesRegex(RuntimeError, "只读") as raised:
                        check_drl_output(selected, self.job, (self.name, name), auto_sort=auto, scaled=scaled)
                    self.assertIn(str(existing), str(raised.exception))
                finally:
                    existing.chmod(stat.S_IREAD | stat.S_IWRITE)
                check_drl_output(selected, self.job, (self.name, name), auto_sort=auto, scaled=scaled)
                self.assertEqual(existing.read_bytes(), b"old DRL")
                self.assertFalse((folder / self.name).exists())

    def test_invalid_and_duplicate_names_never_trigger_a_write_probe(self):
        with patch("tempfile.TemporaryFile") as probe:
            for invalid in ("CON", "bad?", "x ", "a.", "bad\x00", "x" * 256):
                with self.subTest(folder=invalid), self.assertRaises(RuntimeError):
                    check_drl_output(self.root / invalid, self.job, (self.name,), auto_sort=False, scaled=False)
            for names in ((), ("",), ("../x.DRL",), ("x,y.DRL",), ("NUL.DRL",), ("x.exe",),
                          (self.name, self.name.lower())):
                with self.subTest(names=names), self.assertRaises(RuntimeError):
                    check_drl_output(self.root, self.job, names, auto_sort=True, scaled=True)
            probe.assert_not_called()
