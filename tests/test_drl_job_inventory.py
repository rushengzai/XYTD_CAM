"""在临时工单库上逐次与原盘库格式比对。"""

from hashlib import sha256
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import drl_job_inventory
from scripts.drl_job_inventory import Inventory
from tests.temp_paths import temp_dir


def _legacy(db):
    result = {}
    for job in db.iterdir():
        if not job.is_dir():
            continue
        dirs, files = [], {}
        for path in job.rglob("*"):
            name = path.relative_to(job).as_posix()
            if path.is_dir():
                dirs.append(name)
            else:
                files[name] = sha256(path.read_bytes()).hexdigest()
        st = job.stat()
        birth = getattr(st, "st_birthtime_ns", st.st_ctime_ns)
        data = [job.name, st.st_ino, birth, sorted(dirs), files]
        key = sha256(job.name.lower().encode("utf8")).hexdigest()
        result[key] = sha256(json.dumps(data, sort_keys=True).encode("ascii")).hexdigest()
    return result


class JobInventoryTests(unittest.TestCase):
    def setUp(self):
        temp = temp_dir()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "jobs"
        self.file = self.db / "AbC" / "steps" / "图层" / "data"
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b"AAAA")
        (self.db / "other").mkdir()
        (self.db / "other" / "data").write_bytes(b"keep")
        (self.db / "index").write_bytes(b"ignored")

    def test_same_size_and_mtime_write_then_replace(self):
        with Inventory(self.db) as inv:
            self.assertEqual(inv.snapshot(), _legacy(self.db))
            st = self.file.stat()
            times = st.st_atime_ns, st.st_mtime_ns
            self.file.write_bytes(b"BBBB")
            os.utime(self.file, ns=times)
            self.assertEqual(inv.snapshot(), _legacy(self.db))
            new = self.db.parent / "replacement"
            new.write_bytes(b"CCCC")
            os.utime(new, ns=times)
            new.replace(self.file)
            self.assertEqual(inv.snapshot(), _legacy(self.db))

    def test_rewrite_even_if_notification_is_missed(self):
        # 用真实文件变更序号检验第二道保护。无 USN 时仍须完整计算。
        with Inventory(self.db) as inv, patch.object(
            drl_job_inventory._Windows, "clean", side_effect=lambda guard: guard is not None
        ):
            initial = inv.snapshot()
            st = self.file.stat()
            self.file.write_bytes(b"ABCD")
            os.utime(self.file, ns=(st.st_atime_ns, st.st_mtime_ns))
            updated = inv.snapshot()
            self.assertNotEqual(updated, initial)
            self.assertEqual(updated, _legacy(self.db))
            self.assertGreaterEqual(inv.stats["hashed"], 1)

    def test_recheck_job_identity_at_publication(self):
        original = drl_job_inventory._jobs
        replacement = self.db.parent / "same_name_other_directory"
        replacement.mkdir()
        calls = 0

        def swap(db):
            nonlocal calls
            calls += 1
            result = original(db)
            if calls == 2:
                entry, _ = result["AbC"]
                result["AbC"] = entry, replacement.stat()
            return result

        with Inventory(self.db) as inv:
            with patch.object(drl_job_inventory, "_jobs", swap), self.assertRaisesRegex(ValueError, "identity"):
                inv.snapshot()
            self.assertEqual(inv.snapshot(), _legacy(self.db))
            self.assertEqual(inv.stats["reused"], 0)

    def test_add_and_remove_empty_directory_file_and_job(self):
        empty = self.file.parent / "empty"
        job = self.db / "new"
        with Inventory(self.db) as inv:
            self.assertEqual(inv.snapshot(), _legacy(self.db))
            changes = (
                empty.mkdir, empty.rmdir, self.file.unlink, self.file.touch, job.mkdir, job.rmdir
            )
            for change in changes:
                with self.subTest(change=change):
                    change()
                    self.assertEqual(inv.snapshot(), _legacy(self.db))

    def test_reject_hardlink_then_recover(self):
        with Inventory(self.db) as inv:
            self.assertEqual(inv.snapshot(), _legacy(self.db))
            link = self.db.parent / "alias"
            link.hardlink_to(self.file)
            with self.assertRaises((ValueError, OSError)):
                inv.snapshot()
            link.write_bytes(b"BBBB")
            link.unlink()
            self.assertEqual(inv.snapshot(), _legacy(self.db))
            self.assertEqual(inv.stats["reused"], 0)

    def test_full_and_restart(self):
        expected = _legacy(self.db)
        with Inventory(self.db) as inv:
            self.assertEqual(inv.snapshot(), expected)
            self.assertEqual(inv.snapshot(), expected)
            self.assertEqual(inv.stats["files"], 2)
            self.assertEqual(inv.stats["hashed"] + inv.stats["reused"], 2)
            self.assertEqual(inv.snapshot(full=True), expected)
            self.assertEqual(inv.stats["hashed"], 2)
            self.assertEqual(inv.stats["reused"], 0)
        with Inventory(self.db) as inv:
            self.assertEqual(inv.snapshot(), expected)
            self.assertEqual(inv.stats["hashed"], 2)
            self.assertEqual(inv.stats["reused"], 0)

    def test_without_notifications_or_usn_hash_every_file(self):
        for target in ("_native", "_Windows.guard", "_Windows.version"):
            with self.subTest(target=target), patch(
                "scripts.drl_job_inventory." + target, return_value=None
            ), Inventory(self.db) as inv:
                for _ in range(2):
                    self.assertEqual(inv.snapshot(), _legacy(self.db))
                    self.assertEqual(inv.stats["hashed"], 2)
                    self.assertEqual(inv.stats["reused"], 0)

    @patch("scripts.drl_job_inventory._native")
    def test_continuous_changes_reject_snapshot(self, native):
        api = native.return_value
        api.clean.return_value = False
        api.read.side_effect = lambda path, old: (None, sha256(Path(path).read_bytes()).hexdigest())
        with Inventory(self.db) as inv:
            with self.assertRaisesRegex(ValueError, "job changed during inventory"):
                inv.snapshot()
            self.assertEqual(api.guard.call_count, 2)
            self.assertEqual(api.stop.call_count, 2)
