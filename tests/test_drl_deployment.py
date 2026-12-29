"""用合成机台、脚本和独立清单核对专用预检，不启动任何试验程序。"""

import json
import os
import stat
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xytd_cam.modules.drl import machine_runtime as deployment
from xytd_cam.modules.drl.selection import PROTOTYPE_MACHINE, check_drl_dependencies
from tests.temp_paths import temp_dir


def _digest(data):
    return sha256(data).hexdigest()


class DrlDeploymentTests(unittest.TestCase):
    def setUp(self):
        temp = temp_dir()
        self.addCleanup(temp.cleanup)
        outer = Path(temp.name).resolve()
        self.manifest = outer / "trusted.json"
        self.root = outer / "lab/20261220_DV10/lt"
        self.share = outer / "share"
        root = self.root
        for path in (root / "tmp", root / "home", self.share):
            path.mkdir(parents=True)
        self.env = {
            "GENESIS_DIR": root.as_posix(),
            "GENESIS_EDIR": (root / "e105").as_posix(),
            "GENESIS_TMP": (root / "tmp").as_posix(),
            "HOME": (root / "home").as_posix(),
            "GENESIS_SHAREDIR": self.share.as_posix(),
            "PATH": ";".join(str(p) for p in (
                root / "e105/nt/bin", root / "e105/misc", root / "e105/nt",
                Path("C:/bin"), Path("C:/Windows/System32"), Path("C:/Windows"))),
        }
        self.ncd = "sys/hooks/ncd"
        self.machine = self.ncd + "/config/machines/" + PROTOTYPE_MACHINE
        location = root.as_posix().encode("ascii")
        self.write("edir_loc.w2k", location + b"\n")
        self.write("captures/trial.txt", location)
        self.write("tmp/lab_export.txt", b"start\n")
        self.baseline = {"sample": {"code": "original", "tag": "test", "ref": {"drl_bytes": 123}}}
        self.trusted = {
            "machine": self.write(self.machine, b"machine"),
            "baseline": self.baseline,
            "programs": {name: self.write(name, name.encode()) for name in (
                "e105/gnd/gnd.exe", "e105/misc/gateway.exe", "e105/get/gfx.exe", "e105/get/get.exe",
                "e105/misc/gbc.exe", "e105/nt/bin/csh.exe", "e105/nt/bin/uname.exe")},
            "python": {name: self.write("python/" + name, name.encode()) for name in (
                "python.exe", "python38.dll", "python38.zip", "python38._pth", "libffi-7.dll", "vcruntime140.dll",
                "vcruntime140_1.dll", "_ctypes.pyd", "_decimal.pyd", "_bz2.pyd", "_lzma.pyd")},
            "gnu": {name: [0, 1, 8, self.write("e105/nt/bin/" + name, name.encode())]
                    for name in ("head.exe", "sed.exe", "win32gnu.dll")},
            "captures": {name: self.write("captures/" + name, b"raise AssertionError('never execute')")
                         for name in ("candidate.py", "capture.py", "drl_lab_machine.py", "drl_hook_input.py")},
            "generic": {},
        }
        observer = self.write("captures/capture.py", b"raise AssertionError('deployed observer')")
        for name in ("create_slot", "create_nibble", "config/machines/basic_excellon",
                     "config/machines/default_excellon"):
            key = self.ncd + "/" + name
            self.trusted["generic"][key] = self.write(key, name.encode())
        for name, start, eol in (("set_table", b"source $source_script", b"\r\n"), ("out_file", b"source $1", b"\n")):
            key = self.ncd + "/" + name
            prefix = b"#!/bin/csh" + eol + start + eol
            suffix = b"echo generic" + eol
            self.trusted["generic"][key] = self.write("captures/" + name + ".original", prefix + suffix)
            branch = deployment._BRANCH % (location + b"/python/python.exe", location, name.encode())
            self.write(key, prefix + branch.replace(b"\n", eol) + suffix)
        raw = json.dumps(self.trusted).encode()
        self.manifest.write_bytes(raw)
        for setting in (patch.dict(os.environ, self.env),
                        patch.object(deployment, "_LAB", root.parent.parent),
                        patch.object(deployment, "_SHARE", self.share),
                        patch.object(deployment, "_MANIFEST", _digest(raw)),
                        patch.object(deployment, "_OBSERVER", observer)):
            setting.start()
            self.addCleanup(setting.stop)

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return _digest(data)

    def check(self):
        return check_drl_dependencies(PROTOTYPE_MACHINE, deployment=self.manifest)

    def test_phase4_pinned_manifest_binds_one_trial_and_full_job_before_export(self):
        self.write("archive.sha256", b"1" * 64)
        files = {"fw/jobs/sample/steps/pnl/layers/f01/features": b"features",
                 "fw/jobs/sample/steps/edit/layers/f01/tools": b"tools",
                 "fw/jobs/sample/matrix/matrix": b""}
        revision = sha256()
        for name, data in sorted(files.items()):
            self.write(name, data)
            revision.update(name.encode() + b"\0" + sha256(data).digest())
        self.baseline["sample"]["ref"].update(
            revision_sha256=revision.hexdigest(),
            selection_sha256=_digest(b'["sample","pnl","f01_","f01_"]'),
        )
        self.baseline["another"] = {"ref": {}}
        self.trusted.update(phase4={self.root.parent.name: "sample", "20261220_DV99": "another"},
                            archive={"sample": {"sha256": "1" * 64}})
        raw = json.dumps(self.trusted).encode()
        self.manifest.write_bytes(raw)
        with self.assertRaisesRegex(RuntimeError, "摘要不符"):
            self.check()
        with patch.object(deployment, "_PHASE4_MANIFESTS", {_digest(raw)}):
            self.assertEqual(self.check(), {"sample": self.baseline["sample"]})
            self.write("archive.sha256", b"2" * 64)
            with self.assertRaisesRegex(RuntimeError, "工单归档"):
                self.check()
            self.write("archive.sha256", b"1" * 64)
            self.write("fw/jobs/sample/steps/edit/layers/f01/tools", b"wrong")
            with self.assertRaisesRegex(RuntimeError, "工单内容"):
                self.check()
            self.write("fw/jobs/sample/steps/edit/layers/f01/tools", b"tools")
            self.write("fw/jobs/another/matrix/matrix", b"other")
            with self.assertRaisesRegex(RuntimeError, "仅含"):
                self.check()

    def test_phase4_rejects_wrong_run_and_layer_before_reading_archive(self):
        self.trusted["phase4"] = {"20261220_DV99": "sample"}
        with self.assertRaisesRegex(RuntimeError, "本轮未绑定"):
            deployment._trial_baseline(self.root, self.trusted)
        self.trusted["phase4"][self.root.parent.name] = "sample"
        self.baseline["sample"]["trial_layers"] = ["f01", "f02"]
        with self.assertRaisesRegex(RuntimeError, "pnl/f01"):
            deployment._trial_baseline(self.root, self.trusted)

    def test_explicit_trust_is_read_only_and_does_not_enable_ordinary_requests(self):
        self.assertEqual(_digest(deployment._BRANCH),
                         "9dc11639a0b7b64368fa46609a4032302e5795c46de8aaba6b4c1fe0c0487aeb")
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        with patch("subprocess.Popen", side_effect=AssertionError("must be offline")):
            self.assertEqual(self.check(), self.baseline)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        with self.assertRaisesRegex(RuntimeError, "离线原型"):
            check_drl_dependencies(PROTOTYPE_MACHINE)
        for machine in (PROTOTYPE_MACHINE.upper(), "lt_excellon", "default_excellon"):
            with self.assertRaisesRegex(RuntimeError, "机台"):
                check_drl_dependencies(machine, deployment=self.manifest)

    def test_wrong_manifest_and_local_or_remote_references_never_authorize(self):
        raw = self.manifest.read_bytes()
        self.trusted["machine"] = self.write(self.machine, b"untrusted replacement")
        self.manifest.write_bytes(json.dumps(self.trusted).encode())
        with self.assertRaisesRegex(RuntimeError, "trusted.json.*摘要"):
            self.check()
        self.manifest.write_bytes(raw)
        local = self.root / "trusted.json"
        local.write_bytes(raw)
        with self.assertRaisesRegex(RuntimeError, "独立于"):
            check_drl_dependencies(PROTOTYPE_MACHINE, deployment=local)
        for path in (Path("trusted.json"), Path("//invalid.example/share/trusted.json"),
                     self.root / ".." / "trusted.json", self.manifest.with_name("trusted.json:extra")):
            with self.subTest(path=path), patch.object(Path, "lstat") as inspect:
                with self.assertRaisesRegex(RuntimeError, "本地独立"):
                    check_drl_dependencies(PROTOTYPE_MACHINE, deployment=path)
                inspect.assert_not_called()

    def test_each_environment_binding_is_mandatory_and_no_discovery_is_used(self):
        for key in self.env:
            with self.subTest(key=key), patch.dict(os.environ, {key: str(self.root.parent)}), \
                    patch("xytd_cam.modules.drl.selection._genesis_root") as discovery:
                with self.assertRaisesRegex(RuntimeError, key):
                    self.check()
                discovery.assert_not_called()
        for value in (";" + self.env["PATH"], self.env["PATH"] + ";C:/other", self.env["PATH"][::-1]):
            with patch.dict(os.environ, {"PATH": value}), self.assertRaisesRegex(RuntimeError, "PATH"):
                self.check()

    def test_genflex_can_prepend_only_the_clean_local_all_directory_once(self):
        prefix = self.root / "e105/all"
        path = prefix.as_posix() + ";" + self.env["PATH"]
        self.write("e105/all/helps/example", b"documentation")
        with patch.dict(os.environ, {"PATH": path}):
            self.assertEqual(self.check(), self.baseline)
        for bad in (str(self.root.parent / "e105/all") + ";" + self.env["PATH"],
                    str(prefix) + ";" + path, path + ";", path.split(";", 1)[0] + ";" + self.env["PATH"][::-1]):
            with self.subTest(value=bad), patch.dict(os.environ, {"PATH": bad}), self.assertRaisesRegex(
                    RuntimeError, "PATH"):
                self.check()

    def test_genflex_prefix_cannot_override_program_or_load_a_linked_entry(self):
        prefix = self.root / "e105/all"
        prefix.mkdir()
        with patch.dict(os.environ, {"PATH": str(prefix) + ";" + self.env["PATH"]}):
            for name in ("Csh.EXE", "sed.cmd", "uname.com", "head", "gateway.bat", "python.exe",
                         "win32gnu.dll", "python38.dll", "set_table", "out_file.exe"):
                with self.subTest(name=name):
                    self.write("e105/all/" + name, b"override")
                    with self.assertRaisesRegex(RuntimeError, "可能覆盖依赖"):
                        self.check()
                    (prefix / name).unlink()
            entry = prefix / "other"
            entry.mkdir()
            lstat = Path.lstat
            for linked in (entry, prefix):
                def reparse(path):
                    if path == linked:
                        return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                    return lstat(path)

                with patch.object(Path, "lstat", reparse), self.assertRaisesRegex(RuntimeError, "重解析点"):
                    self.check()

    def test_dependency_mutations_rejected_including_interpreter_gnu_and_programs(self):
        for name in (self.machine, "e105/get/get.exe", "e105/misc/gateway.exe", "e105/nt/bin/csh.exe",
                     "e105/nt/bin/sed.exe", "e105/nt/bin/uname.exe", "e105/nt/bin/win32gnu.dll",
                     "python/python.exe", "python/python38._pth", "python/python38.zip", "captures/candidate.py",
                     "captures/capture.py", "captures/drl_lab_machine.py", "captures/out_file.original",
                     "captures/trial.txt", "edir_loc.w2k", "sys/hooks/ncd/create_slot",
                     "sys/hooks/ncd/config/machines/default_excellon", "tmp/lab_export.txt"):
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_bytes()
                path.write_bytes(b"" if name == "tmp/lab_export.txt" else original + b"changed")
                with self.assertRaisesRegex(RuntimeError, path.name):
                    self.check()
                path.write_bytes(original)

    def test_modified_dispatch_and_generic_branch_are_rejected(self):
        for hook in ("set_table", "out_file"):
            path = self.root / self.ncd / hook
            original = path.read_bytes()
            for old, new in ((b"-I -B -S", b"-I -B"), (b"candidate.py", b"foreign.py"),
                             (b"exit $status", b"exit 0"), (b"echo generic", b"echo changed"),
                             (b"xytd_excellon_proto", b"lt_excellon"), (b"/python/python.exe", b"/other/python.exe")):
                with self.subTest(hook=hook, old=old):
                    self.assertIn(old, original)
                    path.write_bytes(original.replace(old, new))
                    with self.assertRaisesRegex(RuntimeError, hook):
                        self.check()
                    path.write_bytes(original)

    def test_no_stale_captures_injected_python_lt_or_linked_files(self):
        for name in ("captures/001", "captures/slot_reference.txt", "python/site.py",
                     "AutoCAM.LT", "e105/nt/bin/out_file.LT.exe", "sys/hooks/ncd/config/machines/lt_excellon"):
            with self.subTest(name=name):
                self.write(name, b"unexpected")
                with self.assertRaisesRegex(RuntimeError, "部署预检失败"):
                    self.check()
                (self.root / name).unlink()
        os.link(self.root / "e105/get/gfx.exe", self.root / "alias.exe")
        with self.assertRaisesRegex(RuntimeError, "链接"):
            self.check()

    def test_missing_sync_record_and_dependency_cannot_fall_back_to_a_different_site(self):
        record = self.root / "tmp/lab_export.txt"
        record.unlink()
        with self.assertRaisesRegex(RuntimeError, "lab_export.txt"):
            self.check()
        record.write_bytes(b"start\n")
        (self.root / "e105/get/get.exe").unlink()
        with self.assertRaisesRegex(RuntimeError, "get.exe"):
            self.check()
