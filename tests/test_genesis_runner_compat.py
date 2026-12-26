"""只在仓库内的合成目录验证 Runner 入口的识别、冲突保护与还原。"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import genesis_runner_compat as compat
from scripts.genesis_runner_compat import _check_install, _require_idle


class GenesisRunnerCompatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="test_compat_", dir=Path(__file__).resolve().parents[1])
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "genesis"
        self.install = self.base / "XYTD_CAM"
        self.start = self.root / "e105/all/scr_start.csh"
        self.hook = self.root / "sys/hooks/script_start.csh"
        self.backup = self.hook.with_name("script_start.csh.xytd-original")
        self.runner = self.install / "XYTD_Runner.exe"
        self.original = b"#!/bin/csh -f\n# \xd4\xad\xbc\xfe\n# exit\nexit\n"
        for path, data, constant in (
            (self.start, b"#!/bin/csh -f\nsource $PROG\n", "START_SHA256"),
            (self.hook, self.original, "ORIGINAL_SHA256"),
            (self.runner, b"synthetic Runner", "RUNNER_SHA256"),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            self.enterContext(patch.object(compat, constant, hashlib.sha256(data).hexdigest()))
        os.utime(self.hook, (1600000000, 1600000000))
        self.original_time = self.hook.stat().st_mtime_ns
        self.idle = self.enterContext(patch.object(compat, "_require_idle", autospec=True))
        self.check_install = self.enterContext(patch.object(compat, "_check_install", autospec=True))

    def snapshot(self):
        return {
            path.relative_to(self.base): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in self.base.rglob("*") if path.is_file()
        }

    def manage(self, action):
        return compat.manage(self.root, self.install, action)

    def assert_refused(self, action, install=None):
        before = self.snapshot()
        with self.assertRaises((ValueError, RuntimeError, OSError)):
            compat.manage(self.root, install or self.install, action)
        self.assertEqual(self.snapshot(), before)

    def test_check_is_read_only_and_apply_is_idempotent(self):
        before = self.snapshot()
        self.assertEqual(self.manage("check"), "original")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.manage("apply"), "installed")
        self.idle.assert_called_with(self.root, self.install)
        self.check_install.assert_called_with(self.root, self.install)
        self.assertEqual(self.backup.read_bytes(), self.original)
        self.assertEqual(self.backup.stat().st_mtime_ns, self.original_time)
        hook = self.hook.read_bytes()
        self.assertTrue(hook.startswith(self.original.removesuffix(b"exit\n")))
        self.assertTrue(hook.endswith(b"\nexit\n"))
        self.assertNotIn(b"\r", hook)
        self.assertIn(self.runner.as_posix().encode("ascii"), hook)
        self.assertEqual(hook.count(b"alias source "), 1)
        self.assertEqual(hook.count(b"alias sed "), 1)
        self.assertNotIn(b"exec ", hook)
        installed = self.snapshot()
        for path in (self.runner, self.start):
            key = path.relative_to(self.base)
            self.assertEqual(installed[key], before[key])
        self.assertEqual(self.manage("check"), "installed")
        self.assertEqual(self.manage("apply"), "installed")
        self.assertEqual(self.snapshot(), installed)

    def test_restore_preserves_original_bytes_time_and_reusable_backup(self):
        self.assertEqual(self.manage("apply"), "installed")
        self.assertEqual(self.manage("restore"), "original")
        for path in (self.hook, self.backup):
            self.assertEqual(path.read_bytes(), self.original)
            self.assertEqual(path.stat().st_mtime_ns, self.original_time)
        restored = self.snapshot()
        self.assertEqual(self.manage("restore"), "original")
        self.assertEqual(self.snapshot(), restored)
        self.assertEqual(self.manage("apply"), "installed")
        self.assertEqual(self.manage("restore"), "original")
        self.assertEqual(self.snapshot(), restored)

    def test_restore_works_after_suite_removal(self):
        self.manage("apply")
        self.runner.unlink()
        self.install.rmdir()
        self.check_install.reset_mock()
        self.check_install.side_effect = RuntimeError("套件已卸载")
        self.assertEqual(self.manage("restore"), "original")
        self.check_install.assert_not_called()
        self.assertEqual(self.hook.read_bytes(), self.original)
        self.assertEqual(self.hook.stat().st_mtime_ns, self.original_time)

    def test_interrupted_backup_can_be_retried_without_partial_original(self):
        with patch.object(compat.os, "fsync", side_effect=OSError("disk full")):
            self.assert_refused("apply")
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.manage("apply"), "installed")

    def test_installer_lock_is_respected(self):
        other_lock = self.root / "sys/.xytd-install.lock"
        other_lock.mkdir()
        self.assert_refused("apply")
        self.assertTrue(other_lock.is_dir())
        self.assertFalse((self.base / ".XYTD_CAM.xytd-install.lock").exists())

    def test_partial_tail_write_rolls_back_and_keeps_file_identity(self):
        prior = self.hook.stat()
        real = compat._tail

        def fail_once(stream, offset, data):
            if data != self.original:
                stream.seek(offset)
                stream.write(b"partial")
                raise OSError("injected failure")
            real(stream, offset, data)

        with patch.object(compat, "_tail", side_effect=fail_once):
            with self.assertRaisesRegex(OSError, "injected failure"):
                self.manage("apply")
        self.assertEqual(self.hook.read_bytes(), self.original)
        self.assertEqual(self.hook.stat().st_mtime_ns, prior.st_mtime_ns)
        self.assertTrue(os.path.samestat(self.hook.stat(), prior))
        self.assertEqual(self.manage("apply"), "installed")
        self.assertTrue(os.path.samestat(self.hook.stat(), prior))

    def test_exclusive_write_refuses_open_hook(self):
        with self.hook.open("rb"):
            with self.assertRaises(OSError):
                self.manage("apply")
        self.assertEqual(self.hook.read_bytes(), self.original)
        self.assertEqual(self.manage("apply"), "installed")

    def test_linked_hook_rejected_before_write(self):
        (self.root / "linked").hardlink_to(self.hook)
        self.assert_refused("apply")

    def test_frozen_install_checks_dispatcher_selection_and_binding(self):
        self.enterContext(patch.dict(os.environ, GENESIS_DIR=self.root.as_posix(), GENESIS_EDIR="e105"))
        gateway = self.root / "e105/misc/gateway.exe"
        gateway.parent.mkdir()
        gateway.write_bytes(b"gateway")
        dock = self.install / "XYTD_Dock.exe"
        dock.write_bytes(b"dock")
        self.enterContext(patch.object(compat, "DOCK_SHA256", hashlib.sha256(b"dock").hexdigest()))
        config = self.install / "install_config.json"
        config.write_text(json.dumps({"version": "V3.36", "genesis_dir": self.root.as_posix()}))
        launcher = self.root / "sys/scripts/xytd_dock.csh"
        launcher.parent.mkdir()
        launcher.write_bytes(f"#!/bin/csh -f\n{dock.as_posix()} >&! /dev/null &\nexit\n".encode("ascii"))
        _check_install(self.root, self.install)
        with patch.dict(os.environ, GENESIS_EDIR=(self.root / "e105").as_posix()):
            _check_install(self.root, self.install)
        with patch.dict(os.environ, GENESIS_EDIR=str(self.base / "other" / "e105")), self.assertRaises(ValueError):
            _check_install(self.root, self.install)
        with patch.dict(os.environ, GENESIS_EDIR="e999"), self.assertRaises(ValueError):
            _check_install(self.root, self.install)
        for path in (launcher, config, dock):
            saved = path.read_bytes()
            path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                _check_install(self.root, self.install)
            path.write_bytes(saved)
        (self.root / "e106").mkdir()
        with self.assertRaises(ValueError):
            _check_install(self.root, self.install)

    def test_unknown_hash_blocks_apply_before_writing(self):
        for path in (self.start, self.hook, self.runner):
            with self.subTest(target=path.name):
                saved = path.read_bytes()
                path.write_bytes(b"# changed\n" + saved)
                self.assert_refused("apply")
                self.assertFalse(self.backup.exists())
                path.write_bytes(saved)

    def test_invalid_installation_blocks_apply(self):
        self.check_install.side_effect = ValueError("安装信息不匹配")
        self.assert_refused("apply")
        self.assertFalse(self.backup.exists())

    def test_foreign_backup_and_stale_timestamp_are_never_overwritten(self):
        self.backup.write_bytes(b"unrelated")
        self.assert_refused("apply")
        self.backup.write_bytes(self.original)
        os.utime(self.backup, (1500000000, 1500000000))
        self.assert_refused("apply")

    def test_missing_or_changed_backup_blocks_restore(self):
        self.manage("apply")
        self.backup.unlink()
        self.assert_refused("restore")
        self.backup.write_bytes(b"unrelated")
        self.assert_refused("restore")

    def test_local_hook_edit_blocks_apply_and_restore(self):
        self.manage("apply")
        self.hook.write_bytes(b"# local change\n" + self.hook.read_bytes())
        self.assert_refused("apply")
        self.assert_refused("restore")

    def test_another_runner_directory_cannot_take_over_managed_hook(self):
        self.manage("apply")
        other = self.base / "other"
        other.mkdir()
        (other / self.runner.name).write_bytes(self.runner.read_bytes())
        self.assert_refused("apply", other)
        self.assert_refused("restore", other)

    def test_busy_session_blocks_both_changes(self):
        self.idle.side_effect = RuntimeError("会话仍在运行")
        self.assert_refused("apply")
        self.idle.side_effect = None
        self.assertEqual(self.manage("apply"), "installed")
        self.idle.side_effect = RuntimeError("会话仍在运行")
        self.assert_refused("restore")

    def test_idle_gate_recognizes_genesis_get_without_dock(self):
        with patch.object(compat.subprocess, "check_output", return_value=b'"GET.EXE","41","Console","1","180 K"'):
            with self.assertRaisesRegex(RuntimeError, "Genesis"):
                _require_idle(self.root, self.install)

    def test_unsafe_runner_paths_are_rejected_even_when_bytes_match(self):
        for name in ("has space", "中文", "a!b", "a$b", "a;b", "a,b"):
            with self.subTest(directory=name):
                folder = self.base / name
                folder.mkdir()
                (folder / self.runner.name).write_bytes(self.runner.read_bytes())
                self.assert_refused("apply", folder)
