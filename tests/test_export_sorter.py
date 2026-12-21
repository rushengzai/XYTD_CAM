import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.export_sorter import (
    ExportSortResult, SortedFileDelivery, compute_dxf_name_map, extract_version_dir,
    genesis_staging_dir, has_part_prefix, is_stencil_name, load_remembered_job_dir,
    needs_genesis_staging, resolve_eq_dir, resolve_version_root, save_remembered_job_dir,
    sort_exported_files,
)


class ExportSorterTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).absolute()
        self.source = self.root / "incoming"
        self.source.mkdir()
        self.job = "2S43556A0"
        self.selected = self.root / "中文料号" / self.job
        self.version = self.selected / "A0"

    def submit(self, kind, *names, **options):
        files = tuple(self.source / name for name in names)
        for path in files:
            path.write_text(path.name, encoding="utf-8")
        result = sort_exported_files(files, job=self.job, selected_dir=self.selected,
                                     kind=kind, auto_sort=True, **options)
        self.assertTrue(all(not path.exists() for path in files))
        return result

    def assert_delivery(self, delivery, source_name, path, action="move"):
        self.assertEqual(delivery, SortedFileDelivery(source_name, path.as_posix(), action))
        self.assertEqual(path.read_text(encoding="utf-8"), source_name)

    def test_version_prefix_and_stencil_predicates(self):
        for job, version in (("1S43111A0", "A0"), ("2S37329b0-S", "B0"), ("other", "A0")):
            self.assertEqual(extract_version_dir(job), version)
        self.assertEqual(resolve_version_root(self.selected, self.job), self.version)
        self.assertEqual(resolve_version_root(self.selected / "a0", self.job), self.selected / "a0")
        self.assertTrue(has_part_prefix("mb.gbr", "MB"))
        self.assertFalse(has_part_prefix("mboard", "MB"))
        self.assertTrue(has_part_prefix("abcd-gbl", "AbCd-B0"))
        self.assertTrue(has_part_prefix("1a1234-gtl", self.job))
        self.assertTrue(is_stencil_name("GW-GTO"))
        self.assertFalse(is_stencil_name("gwj-b"))

    def test_stencil_priority_and_prefixed_exception(self):
        result = self.submit("gbr", "gw-gto.gbr", f"{self.job}-gw.gbr")
        stencil = self.version / "SMT" / "钢网"
        prod = self.version / "飞针资料" / "生产稿"
        self.assertEqual(result.base_dir, self.version.as_posix())
        self.assertEqual(len(result.deliveries), 2)
        self.assert_delivery(result.deliveries[0], "gw-gto.gbr", stencil / "gw-gto.gbr")
        self.assert_delivery(result.deliveries[1], f"{self.job}-gw.gbr", prod / f"{self.job}-gw.gbr")
        result = self.submit("dxf", "gw.dxf", "gwj-b.dxf")
        self.assert_delivery(result.deliveries[0], "gw.dxf", stencil / "gw.dxf")
        self.assert_delivery(result.deliveries[1], "gwj-b.dxf", self.version / "JG" / "gwj-b.dxf")

    def test_eq_zero_one_and_multiple_subdirectories(self):
        eq = self.version / "EQ"
        for index, expected in enumerate((eq, eq / "供应商一", eq)):
            with self.subTest(index=index):
                if index:
                    (eq / ("供应商一" if index == 1 else "供应商二")).mkdir()
                name = f"gto{index}.gbr"
                result = self.submit("gbr", name)
                self.assertEqual(resolve_eq_dir(self.version), expected)
                self.assertEqual(result.base_dir, expected.as_posix())
                self.assertEqual(len(result.deliveries), 1)
                self.assert_delivery(result.deliveries[0], name, expected / name)

    def test_prefixed_gerber_copy_groups_are_exclusive(self):
        self.job = "2S43022-23A0"
        prefixes = (
            (f"{self.job}-gto-gtl.gbr", ("激光晒网", f"{self.job}-gto-gtl.gbr")),
            (f"{self.job}-gbo.gbr", ("激光晒网", f"{self.job}-gbo.gbr")),
            (f"{self.job}-gko-gbl.gbr", ("激光晒网", "gko-gbl.gbr")),
            ("2s43022a0-gko-gtl.gbr", ("激光晒网", "gko-gtl.gbr")),
            (f"{self.job}.ly1-x.gbr", (f"{self.job}.ly1-x.gbr",)),
            (f"{self.job}_ly2.gbr", (f"{self.job}_ly2.gbr",)),
            (f"{self.job}-assembly.gbr", ()),
        ) + tuple((f"{self.job}-{word}.gbr", (f"{self.job}-{word}.gbr",))
                  for word in ("gbl", "gtl", "f01", "fo1", "gbs", "gts"))
        result = self.submit("gbr", *(name for name, _ in prefixes))
        self.assertEqual(result.base_dir, self.version.as_posix())
        deliveries = iter(result.deliveries)
        for name, extra in prefixes:
            self.assert_delivery(next(deliveries), name, self.version / "飞针资料" / "生产稿" / name)
            if extra:
                self.assert_delivery(next(deliveries), name, self.version.joinpath("GERBER", *extra), "copy")
        self.assertEqual(tuple(deliveries), ())

    def test_cam_dwg_and_direct_chinese_delivery(self):
        for kind, name, folder in (("tgz", f"{self.job}.tgz", "CAM"), ("dwg", "edit-dwg.dxf", "DWG")):
            result = self.submit(kind, name)
            self.assertEqual(result.base_dir, (self.version / folder).as_posix())
            self.assert_delivery(result.deliveries[0], name, self.version / folder / name)
        self.assertFalse((self.version / "JG").exists())
        source = self.source / "set-dwg.dxf"
        source.write_text(source.name, encoding="utf-8")
        result = sort_exported_files((source,), job=self.job, selected_dir=self.version, kind="dwg", auto_sort=True)
        self.assert_delivery(result.deliveries[0], source.name, self.version / "DWG" / source.name)
        self.assertFalse((self.version / "A0").exists())

        source = self.source / "gko1.dxf"
        source.write_text(source.name, encoding="utf-8")
        result = sort_exported_files((source,), job=self.job, selected_dir=self.selected,
                                     kind="dxf", auto_sort=False)
        self.assertEqual(result.base_dir, self.selected.as_posix())
        self.assert_delivery(result.deliveries[0], source.name, self.selected / source.name)
        self.assertFalse(source.exists())

    def test_drl_scale_markers_and_request_scale(self):
        names = ("f01_1to1.DRL", "f01_X+2.0Y+2.0.DRL", "f01 x-2.0.DRL", "Y-1.DRL", "plain.DRL")
        result = self.submit("drl", *names)
        self.assertEqual(result.base_dir, self.version.as_posix())
        for index, delivery in enumerate(result.deliveries):
            folder = self.version / "DRL"
            if index in (0, 4):
                folder /= "一比一"
            self.assert_delivery(delivery, names[index], folder / names[index])
        result = self.submit("drl", "plain.DRL", drl_is_scaled=True)
        self.assertEqual(result.base_dir, (self.version / "DRL").as_posix())
        self.assert_delivery(result.deliveries[0], "plain.DRL", self.version / "DRL" / "plain.DRL")

    def test_conflict_is_detected_before_any_copy_move_or_old_name_repair(self):
        jg = self.version / "JG"
        jg.mkdir(parents=True)
        old = jg / "part-gko.dxf"
        old.write_bytes(b"old")
        for kind, names in (
            ("dxf", ("part-gko2.dxf", "gko.dxf", "GKO1.dxf")),
            ("dxf", ("other.dxf", "other-jg-1.dxf")),
            ("gbr", (self.job + "-gko-gtl.gbr", self.job + "_gko-gtl.gbr")),
        ):
            with self.subTest(names=names):
                with self.assertRaisesRegex(OSError, "冲突"):
                    self.submit(kind, *names)
                self.assertEqual(old.read_bytes(), b"old")
                self.assertEqual(list(jg.iterdir()), [old])
                for name in names:
                    self.assertEqual((self.source / name).read_text(encoding="utf-8"), name)
                self.assertFalse((self.version / "飞针资料").exists())

    def test_occupied_second_target_does_not_leave_partial_batch(self):
        jg = self.version / "JG"
        (jg / "second.dxf").mkdir(parents=True)
        old = jg / "first.dxf"
        old.write_bytes(b"old")
        with self.assertRaises(OSError):
            self.submit("dxf", "first.dxf", "second.dxf")
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual((self.source / "first.dxf").read_bytes(), b"first.dxf")

    def test_failure_during_second_publication_restores_old_files_and_number_repair(self):
        jg = self.version / "JG"
        jg.mkdir(parents=True)
        old = {"gko.dxf": b"old outline", "first.dxf": b"old first", "second.dxf": b"old second"}
        for name, data in old.items():
            (jg / name).write_bytes(data)
        rename = Path.rename

        def blocked(path, target):
            if path.suffix == ".tmp" and target.name == "second.dxf":
                raise PermissionError("occupied")
            return rename(path, target)

        with patch.object(Path, "rename", blocked), self.assertRaisesRegex(PermissionError, "occupied"):
            self.submit("dxf", "first.dxf", "second.dxf", "gko2.dxf")
        self.assertEqual({file.name: file.read_bytes() for file in jg.iterdir()}, old)
        self.assertEqual(len(list(self.source.iterdir())), 3)

    def test_reexport_numbered_set_when_previous_single_was_unnumbered(self):
        self.submit("dxf", "gko1.dxf")
        self.submit("dxf", "gko1.dxf", "gko2.dxf")
        jg = self.version / "JG"
        self.assertEqual({path.name for path in jg.iterdir()}, {"gko1.dxf", "gko2.dxf"})

    def test_changed_first_target_is_preserved_on_later_failure(self):
        jg = self.version / "JG"
        jg.mkdir(parents=True)
        old = jg / "first.dxf"
        old.write_bytes(b"old first")
        rename = Path.rename

        def concurrent(path, target):
            if path.suffix == ".tmp" and target.name == "second.dxf":
                old.write_bytes(b"new operator edits")
                raise PermissionError("occupied")
            return rename(path, target)

        with patch.object(Path, "rename", concurrent), self.assertRaisesRegex(OSError, "恢复未确认"):
            self.submit("dxf", "first.dxf", "second.dxf")
        self.assertEqual(old.read_bytes(), b"new operator edits")
        self.assertEqual([p.read_bytes() for p in jg.glob("*.bak")], [b"old first"])

    def test_missing_ack_after_backup_or_publish_restores_previous_file(self):
        jg = self.version / "JG"
        jg.mkdir(parents=True)
        old = jg / "first.dxf"
        old.write_bytes(b"old first")
        for operation in ("replace", "rename"):
            move = getattr(Path, operation)

            def lost_ack(path, target):
                result = move(path, target)
                if path == old or path.suffix == ".tmp":
                    raise OSError("lost ack")
                return result

            with self.subTest(operation=operation), patch.object(Path, operation, lost_ack):
                with self.assertRaisesRegex(OSError, "lost ack"):
                    self.submit("dxf", "first.dxf")
                self.assertEqual(old.read_bytes(), b"old first")
                self.assertEqual(list(jg.iterdir()), [old])

    def test_final_batch_check_detects_prior_file_changed_during_last_publication(self):
        jg = self.version / "JG"
        jg.mkdir(parents=True)
        first = jg / "first.dxf"
        first.write_bytes(b"old")
        rename = Path.rename

        def concurrent(path, target):
            if target.name == "second.dxf":
                first.write_bytes(b"")
            return rename(path, target)

        with patch.object(Path, "rename", concurrent), self.assertRaisesRegex(OSError, "恢复未确认"):
            self.submit("dxf", "first.dxf", "second.dxf")
        self.assertEqual(first.read_bytes(), b"")
        self.assertFalse((jg / "second.dxf").exists())
        self.assertEqual([p.read_bytes() for p in jg.glob("*.bak")], [b"old"])

    def test_single_gko_overwrite_then_restore_number_for_second_block(self):
        jg = self.version / "JG"
        plain = jg / "panel-gko-.dxf"
        result = self.submit("dxf", "panel-gko1-.dxf")
        self.assert_delivery(result.deliveries[0], "panel-gko1-.dxf", plain)
        plain.write_bytes(b"older payload")
        self.submit("dxf", "panel-gko1-.dxf")
        self.assertEqual(plain.read_text(encoding="utf-8"), "panel-gko1-.dxf")
        name_map, repairs = compute_dxf_name_map(("PANEL-GKO2-.dxf",), jg)
        self.assertEqual(name_map, {"PANEL-GKO2-.dxf": "PANEL-GKO2-.dxf"})
        self.assertEqual(repairs, ((plain, jg / "PANEL-GKO1-.dxf"),))
        self.assertTrue(plain.is_file())
        result = self.submit("dxf", "PANEL-GKO2-.dxf")
        self.assert_delivery(result.deliveries[0], "PANEL-GKO2-.dxf", jg / "PANEL-GKO2-.dxf")
        self.assertEqual((jg / "PANEL-GKO1-.dxf").read_text(encoding="utf-8"), "panel-gko1-.dxf")
        self.assertFalse(plain.exists())
        self.submit("dxf", "panel-gko3-.dxf")
        self.assertTrue((jg / "panel-gko3-.dxf").is_file())

    def test_multiple_gko_and_legacy_jg_number_cleanup(self):
        jg = self.version / "JG"
        names = ("part-gko1-.dxf", "part-gko2-.dxf", "one-jg-1.dxf",
                 "multi-jg-1.dxf", "multi-JG-2.dxf", "no-jg-suffix.dxf",
                 "mixed-jg-1-gko1-.dxf", "mixed-jg-2-cb.dxf")
        expected = ("part-gko1-.dxf", "part-gko2-.dxf", "one.dxf",
                    "multi1.dxf", "multi2.dxf", "no-suffix.dxf", "mixed-jg-1-gko-.dxf", "mixed2-cb.dxf")
        result = self.submit("dxf", *names)
        self.assertEqual(result.base_dir, jg.as_posix())
        self.assertEqual(result.target_paths, tuple((jg / name).as_posix() for name in expected))
        self.submit("dxf", "one-jg-1.dxf")
        self.assertTrue((jg / "one1.dxf").is_file())

    def test_delivery_paths_are_unique_in_first_seen_order(self):
        first = SortedFileDelivery("a", "D:/a", "move")
        second = SortedFileDelivery("b", "D:/b", "copy")
        self.assertEqual(ExportSortResult("D:/", (first, second, first)).target_paths, ("D:/a", "D:/b"))

    def test_incomplete_copy_keeps_source_and_previous_target(self):
        source = self.source / "job.tgz"
        source.write_bytes(b"new archive")
        target = self.selected / source.name
        target.parent.mkdir(parents=True)
        target.write_bytes(b"previous archive")
        with patch("xytd_cam.core.export_sorter.shutil.copyfile", side_effect=lambda src, dst: dst.write_bytes(b"x")):
            with self.assertRaisesRegex(OSError, "搬运字节数不一致"):
                sort_exported_files((source,), job=self.job, selected_dir=self.selected, kind="tgz", auto_sort=False)
        self.assertEqual(source.read_bytes(), b"new archive")
        self.assertEqual(target.read_bytes(), b"previous archive")
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_staging_cleans_success_and_exception_and_preserves_direct_dir(self):
        direct = self.root / "direct"
        with genesis_staging_dir(direct, auto_sort=False) as (path, staged):
            self.assertEqual(path, direct)
            self.assertFalse(staged)
        self.assertTrue(direct.is_dir())
        for name in ("中文", "with space", "with,comma"):
            self.assertTrue(needs_genesis_staging(self.root / name, auto_sort=False))
        with patch.dict(os.environ, {"TEMP": str(self.root)}):
            with genesis_staging_dir(direct, auto_sort=True) as (path, staged):
                self.assertTrue(staged)
                self.assertEqual(path.parent, self.root)
                (path / "file").touch()
            self.assertFalse(path.exists())
            with self.assertRaisesRegex(RuntimeError, "export failed"):
                with genesis_staging_dir(self.selected, auto_sort=False) as (path, staged):
                    self.assertTrue(staged)
                    raise RuntimeError("export failed")
            self.assertFalse(path.exists())

    def test_unsafe_temp_falls_back_to_genesis_safe_root(self):
        with patch.dict(os.environ, {"TEMP": str(self.root / "不可用,temp")}), patch.object(Path, "mkdir") as mkdir, \
                patch("xytd_cam.core.export_sorter.tempfile.TemporaryDirectory") as tempdir:
            tempdir.return_value.__enter__.return_value = "C:/tmp/xytd_export_test"
            with genesis_staging_dir(self.selected, auto_sort=True) as (path, staged):
                self.assertTrue(staged)
                self.assertEqual(path.parent, Path("C:/tmp"))
        mkdir.assert_called_once_with(parents=True, exist_ok=True)
        tempdir.assert_called_once_with(prefix="xytd_export_", dir=Path("C:/tmp"))

    def test_remembered_directory_uses_last_job_case_insensitively(self):
        state_file = self.root / "export_dir_state.json"
        with patch.dict(os.environ, {"XYTD_EXPORT_STATE_PATH": str(state_file)}):
            self.assertEqual(load_remembered_job_dir(self.job), "")
            save_remembered_job_dir(self.job.lower(), str(self.selected))
            self.assertEqual(json.loads(state_file.read_text(encoding="utf-8")),
                             {"job": self.job, "dir": str(self.selected)})
            self.assertEqual(load_remembered_job_dir(self.job.lower()), str(self.selected))
            self.assertEqual(load_remembered_job_dir("2S00000A0"), "")
            save_remembered_job_dir("2S00000A0", self.root.as_posix())
            self.assertEqual(load_remembered_job_dir(self.job), "")
            self.assertEqual(load_remembered_job_dir("2s00000a0"), self.root.as_posix())
            state_file.write_text("{", encoding="utf-8")
            self.assertEqual(load_remembered_job_dir(self.job), "")

    def test_smt_sorting_and_direct_delivery(self):
        filename = f"{self.job}-贴片图.dxf"
        res = self.submit("smt", filename)
        expected = self.version / "SMT" / filename
        self.assertEqual(res.base_dir, expected.parent.as_posix())
        self.assert_delivery(res.deliveries[0], filename, expected)

        direct_src = self.source / filename
        direct_src.write_text("smt-direct", encoding="utf-8")
        direct = self.root / "direct_smt"
        res_direct = sort_exported_files(
            (direct_src,), job=self.job, selected_dir=direct, kind="smt", auto_sort=False,
        )
        expected_direct = direct / filename
        self.assertEqual(res_direct.base_dir, direct.as_posix())
        self.assertEqual(res_direct.target_paths, (expected_direct.as_posix(),))
        self.assertEqual(expected_direct.read_text(encoding="utf-8"), "smt-direct")
        self.assertFalse(direct_src.exists())
