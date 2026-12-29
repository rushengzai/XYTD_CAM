"""便携解释器与本地机台包。全部使用合成文件，不读取站点或生产配置。"""

import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import zipfile

from scripts import build_drl_machine_kit as kit
from tests.temp_paths import temp_dir


class KitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(temp_dir())).resolve()
        self.machine = self.root / "machine.def"
        self.machine.write_bytes(b"synthetic\n")
        self.dest = self.root / "kit"

    def test_rejects_unknown_definition_no_staging(self):
        with self.assertRaises(ValueError):
            kit.build(self.dest, self.machine)
        self.assertEqual(list(self.root.iterdir()), [self.machine])

    def test_rejects_old_or_unsafe_destinations(self):
        self.dest.mkdir()
        original = self.dest / "untouched"
        original.write_bytes(b"old")
        with self.assertRaises(FileExistsError):
            kit.build(self.dest, self.machine)
        for dest in (self.root / "e105", self.root / "a b", Path("relative")):
            with self.subTest(dest=dest), self.assertRaises(ValueError):
                kit.build(dest, self.machine)
        self.assertEqual(original.read_bytes(), b"old")

    def test_probe_failure_does_not_publish(self):
        with (patch.object(kit.site, "MACHINE_SHA256", kit.sha256(self.machine.read_bytes()).hexdigest()),
              patch.object(kit, "_runtime"), patch.object(kit, "_probe", side_effect=RuntimeError("probe")),
              self.assertRaisesRegex(RuntimeError, "probe")):
            kit.build(self.dest, self.machine)
        self.assertEqual(list(self.root.iterdir()), [self.machine])

    def test_real_runtime_with_only_packaged_sources(self):
        # 用合成定义代替私人机台文件；包内执行独立 _probe 和 CLI 帮助，不调用真实 Genesis。
        with (patch.object(kit.site, "MACHINE_SHA256", kit.sha256(self.machine.read_bytes()).hexdigest()),
              patch.object(kit, "_probe")):
            entries = kit.build(self.dest, self.machine)
        self.assertEqual(json.loads((self.dest / "SHA256.json").read_bytes()), entries)
        self.assertEqual(kit._inventory(self.dest), entries)
        expected = {"python/" + Path(name).name for name in kit.BINARIES}
        self.assertEqual(set(entries), expected | set(kit.FILES) | {
            "machine.def", "python/python312.zip", "python/python312._pth"})
        self.assertNotIn(b"import site", (self.dest / "python/python312._pth").read_bytes())
        with zipfile.ZipFile(self.dest / "python/python312.zip") as z:
            self.assertTrue(all(p.endswith(".py") and "site-packages" not in p for p in z.namelist()))
        interpreter = str(self.dest / "python/python.exe")
        for args in (["scripts/drl_machine_install.py", "--help"],
                     ["-c", "import sys;sys.path[:0]=['src','scripts'];import drl_machine_install as m;"
                      "p=m.Path(sys.executable);m._probe(p,m.Path('src/xytd_cam/modules/drl/drl_machine_hook.py'));"
                      "m.site.manifest(p,m.site.sources())"]):
            run = subprocess.run([interpreter, "-I", "-B", "-S", *args], cwd=self.dest,
                                 capture_output=True, timeout=35, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertFalse(run.stderr)
        with self.assertRaises(RuntimeError):
            kit._probe(self.dest)  # 未打过补丁的包内进程会拒绝合成定义。
