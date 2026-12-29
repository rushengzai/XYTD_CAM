import hashlib
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.modules.drl import delivery as drl_delivery
from xytd_cam.modules.drl.delivery import DrlDeliveryError, deliver_drl_batch, recover_drl_batch, snapshot_drl_targets
from tests.temp_paths import temp_dir

if __package__:
    from .drl_recovery_cases import _DrlRecoveryCases
else:
    from drl_recovery_cases import _DrlRecoveryCases


class DrlDeliveryTests(_DrlRecoveryCases, unittest.TestCase):
    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.out = self.root / "钻带 成品"
        self.out.mkdir()
        self.files = []
        self.digests = {}
        for index in (1, 2):
            source = self.root / f"F0{index}.DRL"
            source.write_bytes(b"new\x00" + bytes([index]))
            target = self.out / source.name
            target.write_bytes(b"old\xff" + bytes([index]))
            self.files.append((source, target))
            self.digests[source] = hashlib.sha256(source.read_bytes()).digest()
        self.first, self.second = (target for _, target in self.files)

    def deliver(self):
        originals = snapshot_drl_targets((self.first, self.second))
        deliver_drl_batch(self.files, digests=self.digests, originals=originals)

    def assert_originals(self):
        self.assertEqual(self.first.read_bytes(), b"old\xff\x01")
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        self.assertCountEqual(self.out.iterdir(), (self.first, self.second))

    def assert_incomplete_batch(self, first_existed=True):
        # 首层恢复失败时，第二层的待发件及旧件也要保留，供完整清单复核。
        journal = self.out / ".xytd_drl.txn"
        self.assertTrue(journal.is_file())
        second_backup, = self.out.glob("*F02.DRL.bak")
        pending, = self.out.glob("*.tmp")
        self.assertEqual(second_backup.read_bytes(), b"old\xff\x02")
        self.assertEqual(pending.read_bytes(), b"new\x00\x02")
        paths = [self.first, self.second, journal, second_backup, pending]
        first_backup = None
        if first_existed:
            first_backup, = self.out.glob("*F01.DRL.bak")
            self.assertEqual(first_backup.read_bytes(), b"old\xff\x01")
            paths.append(first_backup)
        self.assertCountEqual(self.out.iterdir(), paths)
        with self.assertRaisesRegex(DrlDeliveryError, "交付中断"):
            snapshot_drl_targets([self.second])
        return first_backup

    def test_success_preserves_sources_and_unrelated_files(self):
        self.first.unlink()
        other = self.out / "other.DRL"
        other.write_bytes(b"unrelated")
        self.deliver()
        for source, target in self.files:
            self.assertEqual(source.read_bytes(), target.read_bytes())
        self.assertEqual(other.read_bytes(), b"unrelated")
        self.assertCountEqual(self.out.iterdir(), (self.first, self.second, other))

    def test_batch_must_match_both_preflight_and_validated_files(self):
        originals = snapshot_drl_targets((self.first, self.second))
        for files in ([], self.files[:1], [self.files[0]] * 2,
                      [self.files[0], (self.files[0][0], self.second)]):
            with self.subTest(files=files), self.assertRaisesRegex(DrlDeliveryError, "清单"):
                deliver_drl_batch(files, digests=self.digests, originals=originals)
            self.assert_originals()

    def test_changed_source_after_validation_aborts_before_replacing_anything(self):
        self.files[1][0].write_bytes(b"bad\x00\x02")
        with patch.object(Path, "replace") as replace:
            with self.assertRaisesRegex(DrlDeliveryError, "F02.DRL.*校验") as error:
                self.deliver()
            replace.assert_not_called()
        self.assertFalse(error.exception.delivered)
        self.assert_originals()

    def test_second_copy_failure_and_equal_length_corruption_leave_all_originals(self):
        copy = shutil.copyfile

        def broken_copy(src, dst, **kwargs):
            if src == self.files[1][0]:
                if corrupt:
                    return Path(dst).write_bytes(b"bad\x00\x02")
                raise OSError("disk full")
            return copy(src, dst, **kwargs)

        for corrupt in (False, True):
            with self.subTest(corrupt=corrupt), patch.object(shutil, "copyfile", broken_copy):
                with patch.object(Path, "replace") as replace:
                    with self.assertRaisesRegex(DrlDeliveryError, "校验" if corrupt else "disk full"):
                        self.deliver()
                    replace.assert_not_called()
                self.assert_originals()

    def test_backup_copy_must_also_match_before_publication(self):
        copy = shutil.copy2

        def corrupt_old(src, dst, **kwargs):
            if src == self.second:
                return Path(dst).write_bytes(b"bad\xff\x02")
            return copy(src, dst, **kwargs)

        with patch.object(shutil, "copy2", corrupt_old), patch.object(Path, "replace") as replace:
            with self.assertRaisesRegex(DrlDeliveryError, "备份"):
                self.deliver()
            replace.assert_not_called()
        self.assert_originals()

    def test_second_target_locked_restores_existing_or_removes_new_first_target(self):
        replace = Path.replace

        def locked(path, target):
            if target == self.second:
                self.assertEqual(self.first.read_bytes(), b"new\x00\x01")
                raise PermissionError("locked")
            return replace(path, target)

        for new in (False, True):
            if new:
                self.first.unlink()
            with self.subTest(new=new), patch.object(Path, "replace", locked):
                with self.assertRaisesRegex(DrlDeliveryError, "F02.DRL.*locked") as error:
                    self.deliver()
                self.assertFalse(error.exception.delivered)
                self.assertIn("已恢复", str(error.exception))
                if new:
                    self.assertEqual(list(self.out.iterdir()), [self.second])
                    self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
                else:
                    self.assert_originals()

    @unittest.skipUnless(os.name == "nt", "Windows 文件共享模式")
    def test_open_second_destination_prevents_windows_replace(self):
        with self.second.open("rb"):
            with self.assertRaisesRegex(DrlDeliveryError, "F02.DRL.*WinError") as error:
                self.deliver()
        self.assertIsInstance(error.exception.__cause__, PermissionError)
        self.assertIn("已恢复", str(error.exception))
        self.assert_originals()

    def test_exception_immediately_after_second_rename_rolls_back_in_reverse_order(self):
        replace = Path.replace
        calls = []

        def interrupt(path, target):
            calls.append(target)
            result = replace(path, target)
            if len(calls) == 2:
                raise KeyboardInterrupt()
            return result

        with patch.object(Path, "replace", interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.deliver()
        self.assertEqual(calls, [self.first, self.second, self.second, self.first])
        self.assert_originals()

    def test_rollback_failure_retains_original_backup_and_first_error(self):
        replace = Path.replace

        def blocked(path, target):
            if target == self.second:
                raise OSError("publish failure")
            if path.suffix == ".bak":
                raise OSError("restore failure")
            return replace(path, target)

        with patch.object(Path, "replace", blocked):
            with self.assertRaises(DrlDeliveryError) as error:
                self.deliver()
        message = str(error.exception)
        self.assertLess(message.index("publish failure"), message.index("restore failure"))
        self.assertIn(str(self.first), message)
        self.assertFalse(error.exception.delivered)
        backup = self.assert_incomplete_batch()
        self.assertIn(str(backup), message)
        self.assertIn(str(self.out / ".xytd_drl.txn"), message)
        self.assertEqual(self.first.read_bytes(), b"new\x00\x01")
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        self.assertFalse(recover_drl_batch([self.first, self.second]))
        self.assert_originals()

    def test_recreated_pending_name_after_replace_cannot_hide_publication(self):
        replace = Path.replace
        replacements = []

        def recreate(path, target):
            result = replace(path, target)
            if path.suffix == ".tmp":
                path.write_bytes(b"unrelated")
                replacements.append(path)
            return result

        with patch.object(Path, "replace", recreate):
            with self.assertRaisesRegex(DrlDeliveryError, "已恢复"):
                self.deliver()
        other, = replacements
        self.assertEqual(other.read_bytes(), b"unrelated")
        self.assertEqual(self.first.read_bytes(), b"old\xff\x01")
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        self.assertCountEqual(self.out.iterdir(), (self.first, self.second, other))

    def test_unconfirmed_backup_restore_is_reported_and_preserved(self):
        replace = Path.replace

        def ignore_restore(path, target):
            if target == self.second:
                raise PermissionError("second busy")
            if path.suffix != ".bak":
                return replace(path, target)
            return target

        with patch.object(Path, "replace", ignore_restore):
            with self.assertRaisesRegex(DrlDeliveryError, "恢复失败") as caught:
                self.deliver()
        backup = self.assert_incomplete_batch()
        self.assertIn(self.first.name, backup.name)
        self.assertIn(str(backup), str(caught.exception))
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        self.assertFalse(recover_drl_batch([self.first, self.second]))
        self.assert_originals()

    def test_concurrent_edit_before_second_replace_is_not_overwritten(self):
        replace = Path.replace

        def edit(path, target):
            result = replace(path, target)
            if target == self.first and path.suffix != ".bak":
                self.second.write_bytes(b"edited")
            return result

        with patch.object(Path, "replace", edit):
            with self.assertRaisesRegex(DrlDeliveryError, "F02.DRL.*变"):
                self.deliver()
        self.assertEqual(self.first.read_bytes(), b"old\xff\x01")
        self.assertEqual(self.second.read_bytes(), b"edited")
        self.assertCountEqual(self.out.iterdir(), (self.first, self.second))

    def test_concurrent_backup_change_stops_publication_of_its_target(self):
        replace = Path.replace
        calls = []

        def change_after_first(path, target):
            calls.append(target)
            result = replace(path, target)
            if target == self.first and path.suffix == ".tmp":
                next(self.out.glob("*F02.DRL.bak")).write_bytes(b"other")
            return result

        with patch.object(Path, "replace", change_after_first):
            with self.assertRaisesRegex(DrlDeliveryError, "备份校验失败") as error:
                self.deliver()
        self.assertFalse(error.exception.delivered)
        self.assertEqual(calls, [self.first, self.first])
        self.assertEqual(self.first.read_bytes(), b"old\xff\x01")
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        self.assertEqual(next(self.out.glob("*F02.DRL.bak")).read_bytes(), b"other")

    def test_concurrent_edit_skips_rollback_of_changed_target_and_keeps_backup(self):
        replace = Path.replace

        def edit(path, target):
            if target == self.second:
                self.first.write_bytes(b"edited")
                raise OSError("blocked")
            return replace(path, target)

        with patch.object(Path, "replace", edit):
            with self.assertRaisesRegex(DrlDeliveryError, "恢复失败.*F01.DRL"):
                self.deliver()
        self.assertEqual(self.first.read_bytes(), b"edited")
        self.assert_incomplete_batch()
        with self.assertRaisesRegex(DrlDeliveryError, "恢复失败"):
            recover_drl_batch([self.first, self.second])
        self.assertEqual(self.first.read_bytes(), b"edited")
        self.assert_incomplete_batch()

    def test_final_check_detects_concurrent_change_after_successful_replacements(self):
        replace = Path.replace

        def edit(path, target):
            result = replace(path, target)
            if target == self.second and path.suffix != ".bak":
                self.first.write_bytes(b"edited")
            return result

        with patch.object(Path, "replace", edit):
            with self.assertRaisesRegex(DrlDeliveryError, "F01.DRL.*校验"):
                self.deliver()
        self.assertEqual(self.first.read_bytes(), b"edited")
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        backup, = self.out.glob("*.bak")
        self.assertEqual(backup.read_bytes(), b"old\xff\x01")

    def test_failed_removal_of_new_target_reports_exact_remaining_path(self):
        self.first.unlink()
        unlink = Path.unlink

        def deny_first(path, **kwargs):
            if path == self.first:
                raise PermissionError("remove blocked")
            return unlink(path, **kwargs)

        with patch.object(Path, "replace", side_effect=OSError("busy")), patch.object(Path, "unlink", deny_first):
            with self.assertRaises(DrlDeliveryError) as error:
                self.deliver()
        message = str(error.exception)
        self.assertLess(message.index("busy"), message.index("remove blocked"))
        self.assertIn(str(self.first), message)
        self.assertIn("部分交付", message)
        self.assertEqual(self.first.read_bytes(), b"new\x00\x01")
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        self.assert_incomplete_batch(first_existed=False)
        self.assertFalse(recover_drl_batch([self.first, self.second]))
        self.assertEqual(list(self.out.iterdir()), [self.second])
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")

    def test_cleanup_failure_after_publication_reports_actual_delivery(self):
        unlink = Path.unlink

        def deny_backup_removal(path, **kwargs):
            if path.suffix == ".bak":
                raise PermissionError("cleanup blocked")
            return unlink(path, **kwargs)

        with patch.object(Path, "unlink", deny_backup_removal):
            with self.assertRaisesRegex(DrlDeliveryError, "已交付") as error:
                self.deliver()
        self.assertTrue(error.exception.delivered)
        self.assertIn("cleanup blocked", str(error.exception))
        for source, target in self.files:
            self.assertEqual(source.read_bytes(), target.read_bytes())
        backups = list(self.out.glob("*.bak"))
        self.assertEqual(len(backups), 2)
        for backup in backups:
            self.assertIn(str(backup), str(error.exception))
