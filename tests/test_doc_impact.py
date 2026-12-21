"""在隔离目录模拟 Git 原始输出，不修改项目索引或创建提交。"""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import doc_impact


TOOLS = {key: (key.upper(), "测试", "V1.0") for key in (
    "fengbian_2l", "fengbian_4l", "prepare_origin", "zero_point", "select_pad",
    "line_check", "analyze_width_spacing", "makedwg", "output_drl", "output_dxf",
    "delete_dup_hole", "endhole",
)}
LINKS = {
    "fengbian_2l": "specs/fengbian.md", "fengbian_4l": "specs/fengbian.md",
    "prepare_origin": "src/xytd_cam/modules/origin_geometry.py",
    "zero_point": "src/xytd_cam/modules/origin_geometry.py",
    "select_pad": "src/xytd_cam/modules/origin_operations.py",
    "analyze_width_spacing": "specs/line_check.md",
}
README = "\n".join(
    f"| 测试 | **{name}** | `{key}` | V1.0 | 说明 | [查看]({LINKS.get(key, f'specs/{key}.md')}) |"
    for key, (name, _, _) in TOOLS.items()
)


class DocImpactTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.readme = self.root / "README.md"
        self.readme.write_text(README, encoding="utf-8")
        (self.root / "specs").mkdir()

    def report(self, staged="", unstaged="", others="", base=None, blobs=None):
        def git(args, **kwargs):
            self.assertEqual(kwargs["cwd"], self.root)
            self.assertEqual(args[:2], ["git", "--no-optional-locks"])
            command = args[2]
            if command == "rev-parse":
                if "--verify" in args:
                    self.assertEqual(args[-2:], ["--end-of-options", base + "^{commit}"])
                    data = "abc123\n"
                else:
                    data = "\n"
            elif command == "diff":
                self.assertIn("-z", args)
                if base:
                    self.assertEqual(args[-3:], ["abc123", "HEAD", "--"])
                    data = staged
                else:
                    data = staged if "--cached" in args else unstaged
            elif command == "ls-files":
                self.assertIsNone(base)
                self.assertIn("--others", args)
                self.assertIn("--exclude-standard", args)
                data = others
            elif command == "cat-file":
                if args[-1] not in (blobs or {}):
                    raise subprocess.CalledProcessError(128, args)
                data = blobs[args[-1]]
            else:
                self.fail(f"意外命令 {args}")
            return subprocess.CompletedProcess(args, 0, stdout=data.encode("utf-8"))

        with patch.object(subprocess, "run", side_effect=git):
            return "\n".join(doc_impact.impact_report(self.root, TOOLS, base))

    def test_staged_service_reports_missing_doc_change(self):
        result = self.report(staged="M\0src/xytd_cam/modules/endhole.py\0")
        self.assertIn("endhole.py（已暂存修改）", result)
        self.assertIn("specs/endhole.md（未改）", result)
        self.assertIn("工具行未改", result)
        self.assertIn("待核实", result)
        self.assertNotIn("output_drl", result)

    def test_untracked_window_and_test_preserve_unicode_and_spaces(self):
        result = self.report(others="src/xytd_cam/ui/fengbian_window.py\0tests/test_line_width.py\0"
                             "specs/新 规格.md\0")
        for value in ("未跟踪", "fengbian_2l", "fengbian_4l", "specs/fengbian.md", "design.md",
                      "analyze_width_spacing", "line_check", "specs/新 规格.md"):
            self.assertIn(value, result)

    def test_source_rename_and_deletion_report_both_sides(self):
        result = self.report(staged="R100\0src/xytd_cam/modules/endhole.py\0src/new.py\0",
                             unstaged="D\0src/xytd_cam/modules/line_spacing.py\0")
        for value in ("移至 src/new.py", "来自 src/xytd_cam/modules/endhole.py",
                      "specs/endhole.md", "未暂存删除", "specs/line_check.md"):
            self.assertIn(value, result)

    def test_shared_services(self):
        for filename, ids in (
            ("origin_geometry", ["prepare_origin", "zero_point"]),
            ("origin_window", ["prepare_origin", "zero_point", "select_pad"]),
            ("drl_verify", ["output_drl"]),
            ("delete_dup_hole", ["delete_dup_hole", "output_drl"]),
            ("export_sorter", ["makedwg", "output_drl", "output_dxf", "specs/export_sorter.md"]),
            ("step_naming", list(TOOLS)), ("genesis_client", list(TOOLS)),
        ):
            with self.subTest(filename=filename):
                result = self.report(unstaged=f"M\0src/xytd_cam/core/{filename}.py\0")
                for key in ids:
                    self.assertIn(key, result)

    def test_timestamp_whitespace_and_unrelated_readme_edit(self):
        spec = self.root / "specs/endhole.md"
        spec.write_text("2026-12-21 12:05\n示 例\n", encoding="utf-8")
        self.readme.write_text(README + "\n手写说明", encoding="utf-8")
        original = self.readme.read_bytes()
        result = self.report(
            unstaged="M\0src/xytd_cam/modules/endhole.py\0M\0specs/endhole.md\0M\0README.md\0",
            blobs={"HEAD:specs/endhole.md": "2026-12-19 13:09\n示例", "HEAD:README.md": README},
        )
        self.assertIn("仅日期时间或空白", result)
        self.assertIn("工具行未改", result)
        self.assertEqual(self.readme.read_bytes(), original)
        self.assertNotIn("已发布", result)
        self.assertNotIn("设备验收通过", result)

    def test_base_reads_committed_readme_and_docs_only(self):
        self.readme.write_text("无关工作树", encoding="utf-8")
        result = self.report(
            staged="M\0src/xytd_cam/ui/endhole_window.py\0M\0README.md\0M\0specs/endhole.md\0",
            base="HEAD~2", blobs={"abc123:README.md": README, "HEAD:README.md": README.replace("说明", "改动"),
                                  "abc123:specs/endhole.md": "旧", "HEAD:specs/endhole.md": "新"},
        )
        self.assertIn("工具行有内容变化", result)
        self.assertIn("specs/endhole.md（已提交修改，有内容变化）", result)

    def test_no_git_and_bad_base(self):
        with patch.object(doc_impact, "_git", side_effect=FileNotFoundError()):
            self.assertIn("不可用", doc_impact.impact_report(self.root, TOOLS)[0])
        with patch.object(doc_impact, "_git", side_effect=["", subprocess.CalledProcessError(128, [])]):
            with self.assertRaisesRegex(ValueError, "基线"):
                doc_impact.impact_report(self.root, TOOLS, "--bad")
