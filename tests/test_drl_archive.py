"""合成单工单目录和 TGZ，只读钻孔源数据。"""

import io
import os
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xytd_cam.core.drl_archive import DrillArchive


STEP = "steps/part_rot45"
LAYER = STEP + "/layers/fr4-f01"
FILES = (
    (STEP + "/stephdr", b"X_DATUM=0\r\nY_DATUM=0\n"),
    (LAYER + "/tools", b"NUM=1\n\nTYPE=DRILL\n"),
    (LAYER + "/features", b"\nP 1 2 3\r\n"),
    (STEP + "/layers/other/features", b"\xff"),
)


class DrillArchiveTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).absolute()

    def _folder(self, files=FILES):
        job = self.root / "demo"
        for name, data in files:
            path = job / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return job

    def _tgz(self, files=FILES, extra=None):
        path = self.root / "sample.tgz"
        with tarfile.open(path, "w:gz") as tar:
            for name, data in files:
                member = tarfile.TarInfo("./demo/" + name)
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))
            if extra is not None:
                tar.addfile(extra)
        return path

    def test_folder_and_archive_preserve_original_lines_and_read_only_the_requested_layer(self):
        for path in (self._folder(), self._tgz()):
            with self.subTest(path=path), DrillArchive(path) as archive:
                self.assertEqual(archive.job, "demo")
                self.assertEqual(archive.read_step("PART_ROT45", "FR4-F01"),
                                 tuple(data.decode("ascii") for _, data in FILES[:3]))
            with self.assertRaises(ValueError):
                archive.read_step("part_rot45", "fr4-f01")

    def test_reject_traversal_and_device_names_in_both_arguments(self):
        with DrillArchive(self._folder()) as archive:
            for name in ("", "..", "a/b", "x\\y", "C:job", "job:stream", "NUL.txt", "a."):
                for step, layer in ((name, "fr4-f01"), ("part_rot45", name)):
                    with self.subTest(step=step, layer=layer), self.assertRaisesRegex(ValueError, "层名"):
                        archive.read_step(step, layer)

    def test_folder_rejects_hard_link(self):
        path = self._folder(FILES[:2])
        target = self.root / "outside"
        target.write_bytes(b"not a drill layer")
        os.link(target, path / LAYER / "features")
        with DrillArchive(path) as archive, self.assertRaisesRegex(ValueError, "普通文件.*features"):
            archive.read_step("part_rot45", "fr4-f01")

    def test_folder_rejects_symbolic_link_or_directory_junction_before_reading(self):
        # Windows 非特权进程不能创建符号链接，模拟 lstat 返回的重解析点。
        root = self._folder()
        original = Path.lstat
        for name, mode, attributes in (
            ("features", stat.S_IFLNK, 0),
            ("layers", stat.S_IFDIR, stat.FILE_ATTRIBUTE_REPARSE_POINT),
        ):
            def inspect(path):
                if path.name == name:
                    return SimpleNamespace(st_mode=mode, st_file_attributes=attributes)
                return original(path)

            with self.subTest(name=name), DrillArchive(root) as archive, patch.object(Path, "lstat", inspect):
                with self.assertRaisesRegex(ValueError, "链接.*" + name):
                    archive.read_step("part_rot45", "fr4-f01")

    def test_reject_tar_links_multiple_jobs_duplicate_entries_and_path_traversal(self):
        for name, kind in (
            ("demo/steps/alias", tarfile.SYMTYPE),
            ("demo/steps/alias", tarfile.LNKTYPE),
            ("other/steps/pnl/stephdr", tarfile.REGTYPE),
            ("demo/" + STEP + "/STEPHDR", tarfile.REGTYPE),
            ("demo/steps/../features", tarfile.REGTYPE),
            ("/demo/steps/alias", tarfile.REGTYPE),
            ("demo/steps/..\\alias", tarfile.REGTYPE),
        ):
            member = tarfile.TarInfo(name)
            member.type = kind
            member.linkname = "../outside" if kind != tarfile.REGTYPE else ""
            with self.subTest(name=name, kind=kind), self.assertRaisesRegex(ValueError, "sample.tgz"):
                with DrillArchive(self._tgz(extra=member)):
                    self.fail("非法归档不应打开")

    def test_report_missing_compressed_ambiguous_or_non_ascii_input_with_member_name(self):
        compressed = ((LAYER + "/features.Z", b"\x1f\x9d"),)
        for files, reason in (
            (FILES[:1], "缺少.*tools"),
            (FILES[:2] + compressed, "不支持.*features.Z"),
            (FILES + compressed, "并存.*features.Z"),
            (FILES[:2] + ((LAYER + "/features", b"\xff"),), "features.*读取失败"),
        ):
            with self.subTest(reason=reason), DrillArchive(self._tgz(files)) as archive:
                with self.assertRaisesRegex(ValueError, reason):
                    archive.read_step("part_rot45", "fr4-f01")

    def test_broken_tgz_reports_the_input_path(self):
        path = self.root / "broken.tgz"
        path.write_bytes(b"not gzip")
        with self.assertRaisesRegex(ValueError, "broken.tgz"):
            with DrillArchive(path):
                self.fail("非法归档不应打开")
