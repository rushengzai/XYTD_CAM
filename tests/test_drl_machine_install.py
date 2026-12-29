"""在合成 Genesis 根目录内检查专用机台部署与恢复，不操作系统安装。"""

import hashlib
import os
import subprocess
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from scripts import drl_machine_install as installer
from xytd_cam.modules.drl import drl_machine_site as site
from tests.temp_paths import temp_dir


def digest(data):
    return hashlib.sha256(data).hexdigest()


class MachineInstallTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(temp_dir()))
        self.root = base / "genesis"
        self.ncd = self.root / site.NCD
        self.folder = self.root / site.SITE
        self.target = self.root / site.DEFINITION
        self.target.parent.mkdir(parents=True)
        self.machine = base / "machine.def"
        self.machine.write_bytes(b"synthetic Excellon")
        self.enterContext(patch.object(site, "MACHINE_SHA256", digest(self.machine.read_bytes())))
        self.python = base / "python.exe"
        self.python.write_bytes(b"synthetic Python")
        (base / "python312.dll").write_bytes(b"synthetic DLL")
        (base / "python312.zip").write_bytes(b"synthetic stdlib")
        self.real_exe = Path(sys.executable)
        self.real_probe = installer._probe
        self.probe = self.enterContext(patch.object(installer, "_probe", autospec=True))
        self.enterContext(patch.object(sys, "executable", str(self.python)))
        self.sources = {k: f"# synthetic {k}\n".encode() for k in site.SCRIPTS}
        for name, content in self.sources.items():
            (base / name).write_bytes(content)
        self.hook = base / site.SCRIPTS[0]
        self.enterContext(patch.object(site, "sources", return_value=self.sources))
        programs = {}
        for name in site.FILES:
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(name.encode())
            programs[name] = digest(p.read_bytes())
        self.enterContext(patch.object(site, "FILES", programs))
        self.originals = {
            "set_table": b"#!/bin/csh\r\nsource $source_script\r\n# lt_excellon\r\n",
            "out_file": b"#!/bin/csh\nsource $1\n# original out\n",
        }
        for key, content in self.originals.items():
            target = self.ncd / key
            target.write_bytes(content)
            os.utime(target, (1600000000, 1600000000))
        self.enterContext(patch.object(site, "PAIRS", {tuple(map(digest, self.originals.values()))}))
        self.enterContext(patch.dict(os.environ, GENESIS_DIR=str(self.root), GENESIS_EDIR="e105"))
        self.idle = self.enterContext(patch.object(installer, "_require_idle", autospec=True))
        (self.target.parent / "lt_excellon").write_bytes(b"do not modify")
        (self.target.parent / "default_excellon").write_bytes(b"do not modify")

    def manage(self, action, **options):
        return installer.manage(self.root, action, python=self.python, hook=self.hook, machine=self.machine, **options)

    def snapshot(self):
        return {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in self.root.rglob("*") if f.is_file()}

    def refused(self, *actions):
        old = self.snapshot()
        for action in actions:
            with self.assertRaises((ValueError, OSError, RuntimeError)):
                self.manage(action)
            self.assertEqual(self.snapshot(), old)

    def test_apply_twice_check_restore_reapply(self):
        before = self.snapshot()
        self.assertEqual(self.manage("check"), "original")
        self.idle.assert_not_called()
        with self.assertRaises(RuntimeError):
            site.check_site(self.root)
        self.assertEqual(self.manage("apply"), "installed")
        self.idle.assert_called_once()
        self.assertIsNone(site.check_site(self.root))
        self.assertEqual(self.target.read_bytes(), self.machine.read_bytes())
        for key, raw in self.originals.items():
            self.assertEqual((self.folder / (key + ".original")).read_bytes(), raw)
            patched = (self.ncd / key).read_bytes()
            eol = b"\r\n" if key == "set_table" else b"\n"
            start = patched.index(b"if ( $ncMACHINE == 'xytd_excellon') then" + eol)
            end = patched.index(b"endif" + eol) + len(b"endif" + eol)
            self.assertEqual(patched[:start] + patched[end:], raw)
            command = f"{self.python.as_posix()} -I -B -S {(self.folder / self.hook.name).as_posix()} {key}"
            self.assertIn(command.encode() + b" $xytd_args:q" + eol + b"\texit $status" + eol, patched)
        installed = self.snapshot()
        self.assertEqual(self.manage("check"), "installed")
        self.assertEqual(self.manage("apply"), "installed")
        self.assertEqual(self.snapshot(), installed)
        self.assertEqual(self.manage("restore"), "original")
        self.assertEqual(self.manage("restore"), "original")
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.manage("apply"), "installed")

    def test_unknown_hook_or_machine_never_overwritten(self):
        tool = self.ncd / "set_table"
        tool.write_bytes(tool.read_bytes() + b"# local\n")
        self.refused("check", "apply", "restore")
        tool.write_bytes(self.originals["set_table"])
        self.target.write_bytes(b"existing user data")
        self.refused("check", "apply", "restore")

    def test_real_hook_cli_isolated_process_and_negative_probes(self):
        self.real_probe(self.real_exe, Path(site.__file__).parent / site.SCRIPTS[0])
        ok = subprocess.CompletedProcess([], 0, b"1", b"")
        bad = subprocess.CompletedProcess([], 0, b"0", b"")
        for results in ([bad], [ok, bad], [subprocess.TimeoutExpired("probe", 15)]):
            with patch.object(subprocess, "run", side_effect=results):
                with self.assertRaises((ValueError, RuntimeError)):
                    self.real_probe(self.real_exe, self.hook)
        self.probe.side_effect = ValueError("._pth import site")
        self.refused("apply")
        self.assertFalse(self.folder.exists())

    def test_portable_runtime_and_legacy_restore(self):
        runtime = self.python.parent
        pth = runtime / "python312._pth"
        pth.write_bytes(b"python312.zip\n.\n")
        self.manage("apply")
        self.probe.assert_called_once_with(self.python, self.hook)
        for file in (pth, runtime / "python312.dll", runtime / "python312.zip"):
            original = file.read_bytes()
            file.write_bytes(original + b"import site\n")
            with self.assertRaises(RuntimeError):
                site.check_site(self.root)
            self.refused("check", "apply")
            file.write_bytes(original)
        (self.folder / "site.json").write_bytes(site.manifest(self.python, self.sources, version=1))
        pth.write_bytes(b"import site\n")
        with self.assertRaisesRegex(RuntimeError, "restore"):
            site.check_site(self.root)
        self.refused("check", "apply")
        self.assertEqual(self.manage("restore"), "original")

    def test_standard_layout_tracks_library_without_zip(self):
        runtime = self.python.parent
        (runtime / "python312.zip").unlink()
        self.refused("apply")
        (runtime / "Lib").mkdir()
        (runtime / "Lib/os.py").write_bytes(b"standard")
        self.manage("apply")
        site.check_site(self.root)
        (runtime / "Lib/os.py").write_bytes(b"changed")
        self.refused("check")

    def test_unknown_input_and_version(self):
        self.machine.write_bytes(b"unknown machine")
        self.refused("apply")
        self.machine.write_bytes(b"synthetic Excellon")
        self.hook.write_bytes(b"unknown code")
        self.refused("apply")
        self.hook.write_bytes(self.sources[self.hook.name])
        (self.root / "e102").mkdir()
        self.refused("apply", "restore")

    def test_unknown_file_or_backup_prevents_mutation(self):
        self.manage("apply")
        extra = self.folder / "user.file"
        extra.write_bytes(b"user")
        self.refused("apply", "restore")
        extra.unlink()
        (self.folder / "out_file.original").write_bytes(b"changed")
        self.refused("check", "apply", "restore")

    def test_failed_second_hook_reverts_first(self):
        before = self.snapshot()
        real = installer._replace

        def fail(path, old, new, timestamp=None):
            if path.name == "out_file":
                raise OSError("模拟第二个 Hook 失败")
            return real(path, old, new, timestamp)

        with patch.object(installer, "_replace", side_effect=fail):
            self.refused("apply")
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.folder.exists())
        self.manage("apply")
        with patch.object(installer, "_replace", side_effect=fail):
            self.refused("restore")
        site.check_site(self.root)

    def test_idle_lock_and_incomplete_install(self):
        self.idle.side_effect = RuntimeError("busy")
        self.refused("apply")
        self.idle.side_effect = None
        lock = self.root / "sys/.xytd-install.lock"
        lock.mkdir()
        self.refused("apply", "restore", "check")
        self.assertTrue(lock.is_dir())
        lock.rmdir()
        self.manage("apply")
        self.target.unlink()
        self.refused("restore", "apply", "check")

    def test_block_preflight_when_code_machine_or_runtime_changed(self):
        self.manage("apply")
        for p in [self.target, self.folder / "site.json", self.folder / self.hook.name,
                  self.root / "e105/get/gfx.exe", self.ncd / "out_file"]:
            with self.subTest(file=p):
                original = p.read_bytes()
                p.write_bytes(original + b"x")
                with self.assertRaises(RuntimeError):
                    site.check_site(self.root)
                self.refused("check", "restore", "apply")
                p.write_bytes(original)
        with patch.dict(os.environ, GENESIS_EDIR="e103"):
            with self.assertRaises(RuntimeError):
                site.check_site(self.root)
        self.sources["drl_machine.py"] += b"# newer\n"
        with self.assertRaises(RuntimeError):
            site.check_site(self.root)
        self.assertEqual(self.manage("restore"), "original")

    def test_restore_after_runtime_upgrade_and_after_removal(self):
        for removed in (False, True):
            self.manage("apply")
            old = self.python.read_bytes()
            if removed:
                self.python.unlink()
            else:
                self.python.write_bytes(b"new interpreter")
            with self.assertRaises(RuntimeError):
                site.check_site(self.root)
            self.refused("check", "apply")
            self.assertEqual(self.manage("restore"), "original")
            self.python.write_bytes(old)

    def interrupted(self, action, after=1):
        real = installer._replace
        count = 0

        def stop(*args):
            nonlocal count
            real(*args)
            count += 1
            if count == after:
                raise SystemExit("simulated power loss")

        with patch.object(installer, "_replace", side_effect=stop):
            with self.assertRaises(SystemExit):
                self.manage(action)
        self.refused("apply", "restore", "check")
        with self.assertRaises(RuntimeError):
            site.check_site(self.root)

    def test_recover_interrupted_switches_and_repeated_recovery(self):
        initial = self.snapshot()
        for after in (1, 2):
            self.interrupted("apply", after)
            self.assertEqual(self.manage("recover"), "original")
            self.assertEqual(self.snapshot(), initial)
        self.manage("apply")
        installed = self.snapshot()
        self.interrupted("restore", 2)
        self.interrupted("recover", 1)
        self.assertEqual(self.manage("recover"), "installed")
        self.assertEqual(self.snapshot(), installed)
        site.check_site(self.root)

    def test_recovery_refuses_foreign_lock_and_same_bytes_replacement(self):
        lock = self.root / installer.LOCK
        lock.mkdir()
        foreign = lock / "other"
        foreign.write_bytes(b"foreign")
        self.refused("recover", "apply")
        foreign.unlink()
        lock.rmdir()
        self.interrupted("apply")
        hook = self.ncd / "set_table"
        other = hook.with_name("local")
        stamp = hook.stat().st_mtime_ns
        other.write_bytes(hook.read_bytes())
        os.utime(other, ns=(stamp, stamp))
        other.replace(hook)
        self.refused("recover")
        self.assertTrue(lock.is_dir())

    def test_recovery_refuses_corrupt_transaction_missing_stage_and_modified_files(self):
        self.interrupted("apply")
        lock = self.root / installer.LOCK
        extra = lock / "unexpected"
        extra.write_bytes(b"unknown")
        self.refused("recover")
        extra.unlink()
        for path in [self.folder / "site.json", self.ncd / "out_file", next(lock.glob("*.json"))]:
            raw, timestamp = path.read_bytes(), path.stat().st_mtime_ns
            path.write_bytes(raw + b"modified")
            self.refused("recover")
            path.write_bytes(raw)
            os.utime(path, ns=(timestamp, timestamp))
        (lock / "set_table.undo").unlink()
        self.refused("recover")

    def test_interrupted_detach_uses_original_package_and_definition(self):
        self.manage("apply")
        installed = self.snapshot()
        move = installer._move_payload

        def detach(root, running):
            move(root, running)
            raise SystemExit("status pending")

        with patch.object(installer, "_move_payload", side_effect=detach):
            with self.assertRaises(SystemExit):
                self.manage("restore")
        self.assertEqual(self.manage("recover"), "installed")
        self.assertEqual(self.snapshot(), installed)

    def test_reject_hard_link_and_invalid_root(self):
        for root in (Path("relative"), self.root / "..", self.root / "e105", self.root / "bad path"):
            with self.assertRaises(ValueError):
                installer.manage(root, "check")
        (self.ncd / "alias").hardlink_to(self.ncd / "set_table")
        self.refused("check", "apply", "restore")

    def test_no_ambiguous_hook_marker(self):
        for raw in [b"\nsource $abc\n", b"\nsource $1\nsource $1\n", b"\nsource $1\n# xytd_excellon\n"]:
            with self.assertRaises(ValueError):
                site.patched(raw, "out_file", self.root, self.python)

    def test_g01_requires_consent_and_verified_same_package_save(self):
        original = self.ncd / "out_file"
        save = self.ncd / "1/out_file.save"
        save.parent.mkdir()
        save.write_bytes(self.originals["out_file"])
        broken = b"broken original G01"
        self.enterContext(patch.object(site, "ORIGINAL_G01", (digest(self.originals["set_table"]), digest(broken))))
        self.enterContext(patch.object(site, "VERIFIED_SAVE", digest(save.read_bytes())))
        with self.assertRaises(ValueError):
            self.manage("apply", use_verified_save=True)
        original.write_bytes(broken)
        self.refused("apply", "check")
        self.assertEqual(self.manage("restore"), "original")
        save.write_bytes(b"unknown")
        with self.assertRaises(ValueError):
            self.manage("apply", use_verified_save=True)
        save.write_bytes(self.originals["out_file"])
        before = self.snapshot()
        for _ in range(2):
            self.assertEqual(self.manage("apply", use_verified_save=True), "installed")
        site.check_site(self.root)
        self.assertEqual(self.manage("check"), "installed")
        self.assertEqual((self.folder / "out_file.original").read_bytes(), broken)
        self.assertIn(b"# original out", original.read_bytes())
        self.assertEqual(self.manage("restore"), "original")
        self.assertEqual(self.manage("restore"), "original")
        self.assertEqual(self.snapshot(), before)
        self.refused("check", "apply")
