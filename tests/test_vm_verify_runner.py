"""隔离验收驱动器只使用自建样本和模拟的体检结果。"""

import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from scripts import vm_verify_runner as runner


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / f"xytd-verify-{uuid4().hex}"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.source = self.root / "source"
        self.source.mkdir()
        self.out = self.root / "out"
        self.pack = ("--pack-media", "--source", self.source, "--out", self.out)
        self.collect = ("--collect-evidence", "--evidence-dir", self.source)
        self.receipt = {
            "run_id": "20261228", "target_version": "V3.53", "tool_id": "output_drl",
            "status": "passed", "proven": ["预览|确认"], "skipped": ["真实导出"],
            "screenshots": ["shots/结果.png"],
        }

    def invoke(self, *args, ok=True):
        output = io.StringIO()
        with redirect_stdout(output):
            code = runner.main([str(a) for a in args])
        report = json.loads(output.getvalue())
        self.assertEqual(0 if ok else 1, code, report)
        self.assertIs(report["ok"], ok)
        if not ok:
            self.assertTrue(report["error"])
        return report

    def write(self, name, data=b"test"):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def save_receipt(self):
        self.write("receipt.json", json.dumps(self.receipt).encode("utf-8-sig"))

    def photo(self):
        path = self.write("shots/结果.png")
        Image.new("RGB", (10, 10), "blue").save(path)
        return path

    def test_doctor_reads_only_git_status_and_checks_dependencies(self):
        self.write("scripts/check_guest.ps1")
        self.write("scripts/capture_guest.ps1")
        self.write(".venv312/Scripts/python.exe")
        self.write("dist/setup.exe")
        (self.source / "src/xytd_cam").mkdir(parents=True)
        result = subprocess.CompletedProcess([], 0, b"# branch.head demo\0? new.py\0", b"")
        with patch.object(runner, "ROOT", self.source), patch.object(
            runner, "GUEST_SCRIPTS", self.source / "scripts"
        ), patch.object(subprocess, "run", return_value=result) as run:
            report = self.invoke("--doctor")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][:3], ["git", "--no-optional-locks", "status"])
        self.assertEqual(report["git"], {"branch": "demo", "dirty": True})
        self.assertEqual(report["dist"]["artifacts"], [{"path": "setup.exe", "bytes": 4}])
        self.assertTrue(all(report["guest_scripts"].values()))
        self.assertTrue(report["proven"])
        self.assertTrue(report["skipped"])

    def test_doctor_marks_optional_checks_unavailable(self):
        with patch.object(runner, "GUEST_SCRIPTS", self.source), patch.object(
            subprocess, "run", side_effect=FileNotFoundError
        ):
            report = self.invoke("--doctor")
        self.assertIsNone(report["git"]["dirty"])
        self.assertFalse(any(report["guest_scripts"].values()))
        self.assertIn("capture_guest.ps1", str(report["skipped"]))

    def test_media_hashes_and_mandatory_exclusions(self):
        names = ["job/board.GTL", "job/side.GBL", "a.txt", ".GiT/HEAD", "job/a.LOG",
                 "x.Key", "abcTOKen123.gtl", "SecretFolder/b.gtl", "job/a.secret"]
        originals = {self.write(name, name.encode()): name.encode() for name in names}
        result = self.invoke(*self.pack, "--whitelist", "*.gtl", "*.gbl", "*.log", "*.Key", "HEAD")
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(result["files"], manifest["files"])
        self.assertEqual([f["path"] for f in result["files"]], names[:2])
        for entry in result["files"]:
            data = (self.out / entry["path"]).read_bytes()
            self.assertEqual(data, originals[self.source / entry["path"]])
            self.assertEqual(entry["bytes"], len(data))
            self.assertEqual(entry["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual({p: p.read_bytes() for p in self.source.rglob("*") if p.is_file()}, originals)

    def test_default_media_copy_and_empty_existing_output(self):
        self.out.mkdir()
        self.write("sub/data.bin")
        self.write("sub/secret.ini")
        self.write("sub/test.log")
        report = self.invoke(*self.pack)
        self.assertEqual([f["path"] for f in report["files"]], ["sub/data.bin"])

    def test_excluded_directory_cannot_be_selected_as_source(self):
        for directory in (".git/objects", "MySecrets", "token-cache"):
            source = self.write(directory + "/data.txt").parent
            self.invoke("--pack-media", "--source", source, "--out", self.out, ok=False)
        self.assertFalse(self.out.exists())

    def test_directory_patterns_are_rooted_and_recursive_glob_allows_zero_levels(self):
        expected = {"a.gtl", "sub/b.gtl", "sub/c/d.gtl", "dir/e.txt", "dir/sub/f.drl", "dir/g.drl"}
        for name in expected | {"other/dir/h.txt", "dir/sub/i.txt", "other/dir/j.drl"}:
            self.write(name)
        result = self.invoke(*self.pack, "--whitelist", "**/*.GTL", r"dir\*.txt", "dir/**/*.drl")
        self.assertEqual({f["path"] for f in result["files"]}, expected)

    def test_refuses_overlapping_output_and_overwriting_files(self):
        self.write("data.txt")
        for target in (self.root, self.source, self.source / "nested"):
            self.invoke(*self.pack[:-1], target, ok=False)
        self.assertFalse((self.source / "nested").exists())
        self.out.mkdir()
        old = self.out / "data.txt"
        old.write_bytes(b"original")
        self.invoke(*self.pack, ok=False)
        self.assertEqual(old.read_bytes(), b"original")

    def test_no_samples_or_reserved_name_leaves_output_absent(self):
        self.write("manifest.json")
        self.invoke(*self.pack, "--whitelist", "*.gbr", ok=False)
        self.invoke(*self.pack, ok=False)
        self.assertFalse(self.out.exists())

    def test_valid_evidence_json_and_markdown(self):
        self.photo()
        self.save_receipt()
        target = self.out / "验收.md"
        report = self.invoke(*self.collect, "--out-md", target)
        self.assertEqual(report["screenshots"], self.receipt["screenshots"])
        self.assertEqual(report["markdown"], target.read_text(encoding="utf-8"))
        self.assertIn(r"预览\|确认", report["markdown"])
        self.assertIn("真实导出", report["markdown"])
        self.invoke(*self.collect, "--out-md", target, ok=False)
        self.assertEqual(report["markdown"], target.read_text(encoding="utf-8"))

    def test_implicit_screenshots_are_required_and_discovered(self):
        del self.receipt["screenshots"]
        self.save_receipt()
        self.invoke(*self.collect, ok=False)
        self.photo()
        self.assertEqual(self.invoke(*self.collect)["screenshots"], ["shots/结果.png"])

    def test_missing_or_malformed_receipt_and_fields(self):
        self.photo()
        self.invoke(*self.collect, ok=False)
        for data in (b"[]", b"{", b"\xff"):
            self.write("receipt.json", data)
            self.invoke(*self.collect, ok=False)
        for key in runner.REQUIRED:
            with self.subTest(key=key):
                value = self.receipt.pop(key)
                self.save_receipt()
                self.assertIn(key, self.invoke(*self.collect, ok=False)["error"])
                self.receipt[key] = value
        for key, value in (("run_id", " "), ("proven", [1]), ("status", None), ("skipped", {})):
            with patch.dict(self.receipt, {key: value}):
                self.save_receipt()
                self.assertIn(key, self.invoke(*self.collect, ok=False)["error"])

    def test_rejects_missing_empty_forged_and_truncated_screenshots(self):
        self.save_receipt()
        self.write("other.png")
        self.invoke(*self.collect, ok=False)
        image = self.photo()
        for content in (b"", b"not an image", image.read_bytes()[:40]):
            image.write_bytes(content)
            self.invoke(*self.collect, "--out-md", self.out, ok=False)
            self.assertFalse(self.out.exists())

    def test_rejects_escape_and_invalid_screenshot_list(self):
        outside = self.root / "outside.png"
        self.photo().rename(outside)
        for value in ([], None, [None], "a.png", ["../outside.png"], [str(outside)], [r"C:outside.png"]):
            self.receipt["screenshots"] = value
            self.save_receipt()
            self.invoke(*self.collect, ok=False)

    def test_missing_and_inapplicable_arguments(self):
        self.invoke("--pack-media", ok=False)
        self.invoke("--collect-evidence", ok=False)
        self.invoke("--doctor", "--out", self.out, ok=False)
        self.invoke(*self.pack, "--out-md", self.out, ok=False)
        self.assertFalse(self.out.exists())
