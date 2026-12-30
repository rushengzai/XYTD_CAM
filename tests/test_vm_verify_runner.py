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

from scripts.vm.iso_builder import verify_iso
from scripts.vm import vm_verify_runner as runner


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / f"xytd-verify-{uuid4().hex}"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.source = self.root / "source"
        self.source.mkdir()
        self.out = self.root / "out"
        self.iso = self.out / "test.iso"
        self.manifest = self.out / "test.manifest.json"
        self.build = ("--build-iso", "--source", self.source, "--out-iso", self.iso)
        self.plan = ("--plan-vm-run", "--vm-id", str(uuid4()), "--vm-name", "Lab 'B'",
                     "--iso", self.iso, "--evidence-dir", self.root / "evidence")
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
        self.write(".venv312/Scripts/python.exe")
        (self.source / "src/xytd_cam").mkdir(parents=True)
        (self.source / "scripts").mkdir()
        with patch.object(runner, "ROOT", self.source), patch.object(
            runner, "GUEST_SCRIPTS", self.source / "scripts"
        ), patch.object(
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

    def read_tree(self, data, descriptor=16):
        """独立按卷描述符递归读目录，核对双字节序、边界和文件区。"""
        files = {}

        def number(record, start):
            value = int.from_bytes(record[start:start + 4], "little")
            self.assertEqual(value, int.from_bytes(record[start + 4:start + 8], "big"))
            return value

        def visit(record, prefix):
            start = number(record, 2) * 2048
            end = start + number(record, 10)
            self.assertLessEqual(end, len(data))
            if not record[25] & 2:
                self.assertNotIn(prefix, files)
                files[prefix] = data[start:end]
                return
            pos = start
            while pos < end:
                length = data[pos]
                if not length:
                    pos += 2048 - pos % 2048
                    continue
                self.assertLessEqual(pos % 2048 + length, 2048)
                child = data[pos:pos + length]
                name = child[33:33 + child[32]]
                pos += length
                if name not in (b"\0", b"\1"):
                    text = name.decode("ascii" if descriptor == 16 else "utf-16-be")
                    visit(child, f"{prefix}/{text}" if prefix else text)

        pvd = data[descriptor * 2048:(descriptor + 1) * 2048]
        self.assertEqual(number(pvd, 80) * 2048, len(data))
        visit(pvd[156:190], "")
        return files

    def test_build_iso_descriptors_tables_hashes_and_exclusions(self):
        samples = {"sub/one.gtl": b"a" * 2049, "sub/dir/two.gbl": bytes(range(256)), "zero.gtl": b""}
        for name, data in samples.items():
            self.write(name, data)
        hidden = [".GiT/HEAD", "sub/a.LOG", "x.KEY", "token_dir/x.gtl", "mySecret.gbl", "ignored.txt"]
        for name in hidden:
            self.write(name, b"excluded-sentinel")
        report = self.invoke(*self.build, "--whitelist", "**/*.gtl", "*.GBL", "*.key", "*.log", "HEAD")
        iso = self.iso.read_bytes()
        manifest = json.loads(self.manifest.read_text("utf-8"))
        self.assertEqual({k: report[k] for k in manifest}, manifest)
        self.assertEqual(report["manifest"], str(self.manifest.resolve()))
        self.assertEqual(manifest["iso_path"], str(self.iso.resolve()))
        self.assertEqual(manifest["iso_bytes"], len(iso))
        self.assertEqual(manifest["iso_sha256"], hashlib.sha256(iso).hexdigest())
        self.assertEqual(manifest["file_count"], len(samples))
        self.assertEqual(manifest["volume_label"], "XYTD_VERIFY")
        self.assertEqual(iso[:32768], bytes(32768))
        pvd = iso[32768:34816]
        self.assertEqual(pvd[:7], b"\1CD001\1")
        self.assertEqual(pvd[40:72].rstrip(), b"XYTD_VERIFY")
        self.assertEqual(iso[18 * 2048:18 * 2048 + 7], b"\xffCD001\1")
        self.assertNotIn(b"excluded-sentinel", iso)
        self.assertEqual(self.read_tree(iso), {k.upper() + ";1": v for k, v in samples.items()})
        self.assertEqual(self.read_tree(iso, 17), samples)
        for offset, order in ((140, "little"), (148, "big")):
            pos = 2048 * int.from_bytes(pvd[offset:offset + 4], order)
            start = pos
            for name, parent in [(b"\0", 1), (b"SUB", 1), (b"DIR", 2)]:
                length = iso[pos]
                self.assertEqual(iso[pos + 8:pos + 8 + length], name)
                sector = int.from_bytes(iso[pos + 2:pos + 6], order)
                self.assertEqual(iso[sector * 2048], 34)
                self.assertEqual(int.from_bytes(iso[pos + 6:pos + 8], order), parent)
                pos += 8 + length + length % 2
            self.assertEqual(pos - start, int.from_bytes(pvd[132:136], "little"))
        self.assertEqual({item["path"] for item in manifest["files"]}, samples.keys())
        for entry in manifest["files"]:
            original = samples[entry["path"]]
            self.assertEqual((self.source / entry["path"]).read_bytes(), original)
            self.assertEqual(entry["bytes"], len(original))
            self.assertEqual(entry["sha256"], hashlib.sha256(original).hexdigest())

    def test_multi_sector_directory_and_joliet_original_names(self):
        names = ["中文/工单-A.txt", "中文/工单_A.txt", "manifest.json", "A/B/C.DXF", "README"]
        names += [f"中文/data{i:03}.bin" for i in range(100)]
        expected = {name: str(i).encode() for i, name in enumerate(names)}
        for name, data in expected.items():
            self.write(name, data)
        report = self.invoke(*self.build, "--volume-label", "CAM_123")
        iso = self.iso.read_bytes()
        self.assertEqual(report["volume_label"], "CAM_123")
        self.assertEqual(iso[32808:32840].rstrip(), b"CAM_123")
        primary = self.read_tree(iso)
        self.assertCountEqual(primary.values(), expected.values())
        self.assertEqual(primary["README.;1"], expected["README"])
        self.assertEqual(self.read_tree(iso, 17), expected)
        verify_iso(io.BytesIO(iso))
        for damaged in (iso[:-1], iso.replace(b"CD001", b"WRONG", 1)):
            with self.assertRaises(ValueError):
                verify_iso(io.BytesIO(damaged))

    def test_build_iso_never_overwrites_or_writes_to_source(self):
        self.write("job.gtl")
        for target in [self.source / "out/test.iso", self.out / "../source/test.iso"]:
            self.invoke(*self.build[:-1], target, ok=False)
        self.assertEqual(list(self.source.iterdir()), [self.source / "job.gtl"])
        self.out.mkdir()
        self.manifest.write_bytes(b"existing")
        self.invoke(*self.build, ok=False)
        self.assertEqual(self.manifest.read_bytes(), b"existing")
        self.assertFalse(self.iso.exists())
        self.manifest.unlink()
        self.iso.write_bytes(b"old")
        self.invoke(*self.build, ok=False)
        self.assertEqual(self.iso.read_bytes(), b"old")
        self.assertFalse(self.manifest.exists())

    def test_build_iso_rejects_missing_filtered_and_invalid_input(self):
        self.invoke("--build-iso", ok=False)
        self.invoke(*self.build, ok=False)
        self.write("token.txt")
        self.invoke(*self.build, ok=False)
        nested = self.write("secrets/sub/allowed.txt").parent
        self.invoke("--build-iso", "--source", nested, "--out-iso", self.iso, ok=False)
        self.write("a.gtl")
        for options in [("--volume-label", "A" * 33), ("--volume-label", "bad/label"),
                        ("--whitelist", "../*.gtl"), ("--out", self.out), ("--tools", "makedwg")]:
            self.invoke(*self.build, *options, ok=False)
        self.assertFalse(self.iso.exists())
        self.assertFalse(self.manifest.exists())

    def test_iso_cleanup_on_io_failure(self):
        self.write("input.txt")
        for target in ("scripts.vm.vm_verify_runner.write_iso", "scripts.vm.vm_verify_runner.json.dump"):
            with patch(target, side_effect=OSError("failed")):
                self.invoke(*self.build, ok=False)
            self.assertFalse(self.manifest.exists())
            self.assertFalse(self.iso.exists())

    def test_plan_is_read_only_maps_tools_and_quotes_commands(self):
        self.write("board.gtl")
        built = self.invoke(*self.build)
        with patch.object(subprocess, "run", side_effect=AssertionError("禁止执行")):
            report = self.invoke(*self.plan)
        self.assertEqual(report["iso_sha256"], built["iso_sha256"])
        self.assertEqual(report["iso_bytes"], built["iso_bytes"])
        self.assertEqual(report["vm_id"], self.plan[2])
        self.assertFalse(self.plan[-1].exists())
        self.assertEqual([item["tool_id"] for item in report["tools"]], ["line_check", "makedwg"])
        for item in report["tools"]:
            self.assertTrue((runner.ROOT / item["feature"]).is_file())
            self.assertIn(item["verify"], str(report["steps"]["acceptance"]))
        steps = report["steps"]
        self.assertIn("check_guest.ps1", str(steps["preflight"]))
        self.assertIn("Lab ''B''", str(steps["preflight"]))
        self.assertIn(built["iso_sha256"], str(steps["media"]))
        self.assertIn("capture_guest.ps1", str(steps["acceptance"]))
        self.assertIn("Set-VMDvdDrive", str(steps["cleanup"]))
        self.assertIn("check_guest.ps1", str(steps["cleanup"]))
        self.assertTrue(report["proven"])
        self.assertIn("未执行真实 VM", str(report["skipped"]))

    def test_plan_markdown_preserves_existing_evidence(self):
        self.write("board.gtl")
        self.invoke(*self.build)
        target = self.out / "plan.md"
        args = (*self.plan, "--tools", "output_drl", "--out-md", target)
        report = self.invoke(*args)
        md = target.read_text(encoding="utf-8")
        for term in ("output-drl.md", "capture_guest.ps1", report["run_id"], report["iso_sha256"],
                     "proven", "skipped", "未执行真实 VM"):
            self.assertIn(term, md)
        self.assertNotIn("line-check.md", md)
        self.invoke(*args, ok=False)
        self.assertEqual(target.read_text(encoding="utf-8"), md)

    def test_plan_rejects_invalid_guid_tool_and_missing_inputs(self):
        self.invoke(*self.plan, ok=False)
        self.write("sample")
        self.invoke(*self.build)
        self.invoke("--plan-vm-run", ok=False)
        for guid in ("invalid", uuid4().hex, "00000000-0000-0000-0000-000000000000"):
            self.invoke(*self.plan[:2], guid, *self.plan[3:], ok=False)
        for tool in ("../SKILL", r"..\SKILL", "makedwg,,line_check", "unknown", "readme", "C:/x",
                     "line_check,line-check"):
            self.invoke(*self.plan, "--tools", tool, ok=False)
        self.invoke(*self.plan, "--source", self.source, ok=False)
        self.invoke(*self.plan[:4], "abc\nxyz", *self.plan[5:], ok=False)
        self.invoke(*self.plan[:-1], self.iso, ok=False)
        self.invoke(*self.plan, "--out-md", str(self.iso) + ":plan.md", ok=False)
        self.assertFalse(self.plan[-1].exists())
