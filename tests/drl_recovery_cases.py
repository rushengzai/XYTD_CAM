"""Drl recovery cases."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
from xytd_cam.modules.drl import delivery as drl_delivery
from xytd_cam.modules.drl.delivery import (
    deliver_drl_batch, DrlDeliveryError, recover_drl_batch, snapshot_drl_targets,
)


class _DrlRecoveryCases:
    def interrupt_process(self, phase="first"):
        # 只在测试进程中硬退出，不经过 Python 的 finally 或异常恢复。
        worker = """
import hashlib, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from xytd_cam.modules.drl import delivery
phase, root, *names = sys.argv[2:]
targets = list(map(Path, names))
files = [(Path(root) / p.name, p) for p in targets]
replace, rename = Path.replace, Path.rename
def interrupt(op):
    def wrapped(path, target):
        result = op(path, target)
        if ((phase == "first" and target == targets[0])
                or (phase == "last" and target == targets[-1])
                or (phase == "recover" and path.suffix == ".bak")):
            os._exit(79)
        return result
    return wrapped
Path.replace, Path.rename = interrupt(replace), interrupt(rename)
if phase == "recover":
    delivery.recover_drl_batch(targets)
else:
    if phase == "committed":
        delivery._cleanup = lambda batch: os._exit(79)
    if phase == "before_peer":
        open_record = delivery._Journal._open
        def stop_before_peer(journal, path, create):
            if path == journal.paths[1]:
                os._exit(79)
            return open_record(journal, path, create)
        delivery._Journal._open = stop_before_peer
    if phase == "after_peer":
        unlink = Path.unlink
        def stop_after_peer(path, **kwargs):
            unlink(path, **kwargs)
            if path.name == ".xytd_drl.txn":
                os._exit(79)
        Path.unlink = stop_after_peer
    delivery.deliver_drl_batch(files, originals=delivery.snapshot_drl_targets(targets),
        digests={src: hashlib.sha256(src.read_bytes()).digest() for src, _ in files})
"""
        result = subprocess.run([sys.executable, "-I", "-B", "-c", worker,
                                 str(Path(__file__).resolve().parents[1] / "src"),
                                 phase, str(self.root), str(self.first), str(self.second)],
                                capture_output=True, cwd=self.root, timeout=20)
        self.assertEqual(result.returncode, 79, result.stderr)

    def test_process_exit_stops_preflight_then_restores_batch_without_staging_sources(self):
        self.interrupt_process()
        self.assertEqual(self.first.read_bytes(), b"new\x00\x01")
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        for src, _ in self.files:
            src.unlink()
        with self.assertRaisesRegex(DrlDeliveryError, "交付中断"):
            snapshot_drl_targets([self.second])
        with self.assertRaisesRegex(DrlDeliveryError, "全部原目标"):
            recover_drl_batch([self.first])
        self.assertFalse(recover_drl_batch([self.second, self.first]))
        self.assert_originals()

    def test_recovery_removes_only_new_product_from_interrupted_batch_across_directories(self):
        self.first.unlink()
        unrelated = self.out / "other.DRL"
        unrelated.write_bytes(b"unrelated")
        sub = self.out / "other"
        sub.mkdir()
        self.second = self.second.rename(sub / "F02.DRL")
        self.interrupt_process()
        self.assertTrue(self.first.is_file())
        with self.assertRaisesRegex(DrlDeliveryError, "交付中断"):
            snapshot_drl_targets([self.second])
        self.assertFalse(recover_drl_batch([self.first, self.second]))
        self.assertFalse(self.first.exists())
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        self.assertEqual(unrelated.read_bytes(), b"unrelated")
        self.assertCountEqual(self.out.iterdir(), (unrelated, sub))
        self.assertEqual(list(sub.iterdir()), [self.second])

    def test_recovery_can_resume_after_second_process_exit_after_restoring_a_backup(self):
        self.interrupt_process("last")
        self.assertEqual(self.second.read_bytes(), b"new\x00\x02")
        self.interrupt_process("recover")
        self.assertEqual(self.first.read_bytes(), b"new\x00\x01")
        self.assertEqual(self.second.read_bytes(), b"old\xff\x02")
        self.assertFalse(recover_drl_batch([self.first, self.second]))
        self.assert_originals()

    def check_incomplete_directory_records(self, phase, expected):
        sub = self.out / "other"
        sub.mkdir()
        self.second = self.second.rename(sub / self.second.name)
        self.interrupt_process(phase)
        self.assertEqual(self.first.read_bytes(), expected + b"\x01")
        self.assertEqual(self.second.read_bytes(), expected + b"\x02")
        self.assertTrue((self.out / ".xytd_drl.txn").is_file())
        self.assertFalse((sub / ".xytd_drl.txn").exists())
        before = {p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        targets = [self.first, self.second]
        with self.assertRaisesRegex(DrlDeliveryError, "交付中断"):
            snapshot_drl_targets(targets)
        with self.assertRaisesRegex(DrlDeliveryError, "恢复失败"):
            recover_drl_batch(targets)
        self.assertEqual({p: p.read_bytes() for p in self.out.rglob("*") if p.is_file()}, before)

    def test_missing_peer_record_during_creation_does_not_change_old_files(self):
        self.check_incomplete_directory_records("before_peer", b"old\xff")
        self.assertEqual(len(list(self.out.rglob("*.bak"))), 2)
        self.assertEqual(len(list(self.out.rglob("*.tmp"))), 2)

    def test_missing_peer_record_during_cleanup_does_not_roll_back_committed_batch(self):
        self.check_incomplete_directory_records("after_peer", b"new\x00")
        self.assertFalse(list(self.out.rglob("*.bak")))
        self.assertFalse(list(self.out.rglob("*.tmp")))

    def test_completed_journal_never_rolls_back_verified_batch_after_forced_exit(self):
        self.interrupt_process("committed")
        self.assertTrue(recover_drl_batch([self.first, self.second]))
        for src, dst in self.files:
            self.assertEqual(src.read_bytes(), dst.read_bytes())
        self.assertCountEqual(self.out.iterdir(), (self.first, self.second))

    def test_recovery_checks_target_after_reading_the_backup(self):
        self.interrupt_process()
        check = drl_delivery._Delivery._check_backup

        def edit_during_check(entry):
            check(entry)
            entry.target.write_bytes(b"edited")

        with patch.object(drl_delivery._Delivery, "_check_backup", edit_during_check):
            with self.assertRaisesRegex(DrlDeliveryError, "未覆盖"):
                recover_drl_batch([self.first, self.second])
        self.assertEqual(self.first.read_bytes(), b"edited")
        self.assertEqual(next(self.out.glob("*F01.DRL.bak")).read_bytes(), b"old\xff\x01")
        self.assertTrue((self.out / ".xytd_drl.txn").is_file())

    def test_backup_replaced_during_final_target_read_is_not_published(self):
        self.interrupt_process()
        backup = next(self.out.glob("*F01.DRL.bak"))
        replacement = self.root / "other"
        replacement.write_bytes(b"other")
        snapshot = drl_delivery._snapshot
        reads = []

        def switch_backup(path):
            result = snapshot(path)
            if path == self.first:
                reads.append(path)
                if len(reads) == 2:
                    replacement.replace(backup)
            return result

        with patch.object(drl_delivery, "_snapshot", switch_backup):
            with self.assertRaisesRegex(DrlDeliveryError, "已变化"):
                recover_drl_batch([self.first, self.second])
        self.assertEqual(self.first.read_bytes(), b"new\x00\x01")
        self.assertEqual(backup.read_bytes(), b"other")
        self.assertTrue((self.out / ".xytd_drl.txn").is_file())

    def test_cleanup_does_not_unlink_a_replacement_journal(self):
        self.interrupt_process("committed")
        journal = self.out / ".xytd_drl.txn"
        replacement = self.root / "other"
        replacement.write_bytes(b"other")
        lstat = Path.lstat
        opened = drl_delivery._Journal._open
        streams = []

        def record_open(*args):
            streams.append(opened(*args))
            return streams[-1]

        def replace_on_close(path):
            if path == journal and streams and streams[0].closed:
                replacement.replace(path)
            return lstat(path)

        with patch.object(drl_delivery._Journal, "_open", record_open), patch.object(Path, "lstat", replace_on_close):
            with self.assertRaisesRegex(DrlDeliveryError, "记录已替换") as error:
                recover_drl_batch([self.first, self.second])
        self.assertTrue(error.exception.delivered)
        self.assertEqual(journal.read_bytes(), b"other")

    def test_committed_recovery_reports_cleanup_failure_and_can_be_retried(self):
        self.interrupt_process("committed")
        with patch.object(Path, "unlink", side_effect=PermissionError("cleanup blocked")):
            with self.assertRaisesRegex(DrlDeliveryError, "cleanup blocked") as error:
                recover_drl_batch([self.first, self.second])
        self.assertTrue(error.exception.delivered)
        self.assertTrue(recover_drl_batch([self.first, self.second]))
        self.assertCountEqual(self.out.iterdir(), (self.first, self.second))
        for src, dst in self.files:
            self.assertEqual(src.read_bytes(), dst.read_bytes())

    def test_crash_recovery_checks_every_path_before_changing_any_file(self):
        self.interrupt_process("last")
        self.first.write_bytes(b"edited")
        for damage in ("target", "backup", "record"):
            if damage == "backup":
                self.first.write_bytes(b"new\x00\x01")
                next(self.out.glob("*.bak")).write_bytes(b"unexpected")
            if damage == "record":
                (self.out / ".xytd_drl.txn").write_bytes(b"partial")
            before = {p: p.read_bytes() for p in self.out.iterdir()}
            with self.subTest(damage=damage), self.assertRaisesRegex(DrlDeliveryError, "恢复失败"):
                recover_drl_batch([self.first, self.second])
            self.assertEqual({p: p.read_bytes() for p in self.out.iterdir()}, before)

    def test_recovery_does_not_touch_a_batch_with_active_publisher(self):
        replace = Path.replace

        def publishing(path, target):
            if target == self.second:
                with self.assertRaises(DrlDeliveryError):
                    recover_drl_batch([self.first, self.second])
                self.assertEqual(self.first.read_bytes(), b"new\x00\x01")
            return replace(path, target)

        with patch.object(Path, "replace", publishing):
            self.deliver()
        self.assertCountEqual(self.out.iterdir(), (self.first, self.second))
