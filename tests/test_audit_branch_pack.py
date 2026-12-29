"""只用临时构造的同事包验证离线分支审计。"""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from scripts import audit_branch_pack as audit
from tests.temp_paths import temp_dir


ROOT = Path(__file__).resolve().parents[1]
UI = "src/xytd_cam/ui/"
TOKENS = UI + "tokens.py"
CORE = "src/xytd_cam/core/example.py"
MODULE = "src/xytd_cam/modules/service.py"
TEST = "tests/test_service.py"
FORBIDDEN = "\u9632\u710a"


def write(root, files):
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


class BranchAuditTests(unittest.TestCase):
    def setUp(self):
        folder = temp_dir()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.base = self.work / "base"
        self.source = self.work / "source"
        self.temp = self.work / "temp"
        for folder in (self.base, self.source, self.temp):
            folder.mkdir()
        self.archive = self.work / "同事包.zip"

    def run_audit(self, *extra, source=None, expected=0, baseline=None):
        args = ["--source", str(source or self.source),
                "--baseline", str(baseline or self.base), "--json", *extra]
        output = io.StringIO()
        with patch.object(tempfile, "tempdir", str(self.temp)), redirect_stdout(output):
            code = audit.main(args)
        self.assertEqual(code, expected, output.getvalue())
        self.assertEqual(list(self.temp.iterdir()), [], "审计后应清理临时解包目录")
        result = json.loads(output.getvalue())
        self.assertIsInstance(result["ok"], bool)
        return result

    def pack(self, files, prefix=""):
        with ZipFile(self.archive, "w") as archive:
            for name, data in files.items():
                archive.writestr(prefix + name if prefix else name, data)
        return self.archive

    def test_version_lookup_across_contract_migration(self):
        write(self.base, {TOKENS: "APP_VERSION = 'V1.0'\n"})
        write(self.source, {TOKENS: "from xytd_cam.contracts import APP_VERSION\n",
                            "src/xytd_cam/contracts/tools.py": "APP_VERSION = 'V1.1'\n"})
        result = audit.audit(self.base, self.source)
        self.assertEqual((result["baseline_version"], result["source_version"]), ("V1.0", "V1.1"))

    def test_real_cli_utf8_json_markdown_and_report_only(self):
        write(self.base, {TOKENS: "APP_VERSION = 'V1.0'\n"})
        write(self.source, {TOKENS: 'APP_VERSION = "V1.1"\n', "scripts/error.py": "def x(:\n",
                            "specs/规则.md": "说明 \n", "tests/test_ok.py": "pass\n"})
        md = self.work / "体检.md"
        args = [sys.executable, str(ROOT / "scripts/audit_branch_pack.py"),
                "--source", str(self.source), "--baseline", str(self.base), "--json"]
        results = []
        for extra, expected in [([], 1), (["--report-only", "--out-md", str(md)], 0)]:
            process = subprocess.run(args + extra, cwd=self.work, timeout=20, capture_output=True)
            self.assertEqual(process.returncode, expected, process.stderr)
            results.append(json.loads(process.stdout.decode("utf-8")))
        self.assertEqual(results[0], results[1])
        result = results[0]
        self.assertFalse(result["ok"])
        self.assertEqual((result["baseline_version"], result["source_version"]), ("V1.0", "V1.1"))
        self.assertTrue(result["proven"])
        self.assertTrue(result["skipped"])
        report = md.read_text(encoding="utf-8")
        for term in ("🔴", "阻断", "🟡", "风险", "🟢", "可采纳", "V1.0", "V1.1",
                     "scripts/error.py", "specs/规则.md", "tests/test_ok.py"):
            self.assertIn(term, report)

    def test_group_totals_line_deltas_and_file_status(self):
        write(self.base, {CORE: "x = 1\ny = 2\n", "scripts/old.py": "# old\npass\n",
                          "specs/demo.md": "旧\n", TEST: "pass\n"})
        write(self.source, {CORE: "x = 1\ny = 3\nz = 4\n", MODULE: "pass\n", UI + "w.py": "pass\n",
                            "specs/demo.md": "新\n", TEST: "pass\n# test\n", "README.md": "文档\n"})
        result = self.run_audit()
        self.assertTrue(result["ok"])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["baseline_version"], "")
        self.assertEqual(result["source_version"], "")
        groups = result["changes_by_group"]
        expected = {
            "core": (CORE, "modified", 2, 1),
            "modules": (MODULE, "added", 1, 0),
            "ui": (UI + "w.py", "added", 1, 0),
            "scripts": ("scripts/old.py", "deleted", 0, 2),
            "specs": ("specs/demo.md", "modified", 1, 1),
            "tests": (TEST, "modified", 1, 0),
            "other": ("README.md", "added", 1, 0),
        }
        self.assertEqual(set(groups), set(expected))
        for group, (path, status, added, deleted) in expected.items():
            with self.subTest(group=group):
                info = groups[group]
                self.assertEqual((info["lines_added"], info["lines_deleted"]), (added, deleted))
                for key in ("added", "modified", "deleted"):
                    self.assertEqual(info[key], int(key == status))
                self.assertEqual(len(info["files"]), 1)
                change = info["files"][0]
                self.assertEqual((change["path"], change["status"]), (path, status))
                self.assertEqual((change["lines_added"], change["lines_deleted"]), (added, deleted))
        summary = result["summary"]
        for key, count in dict(added=3, modified=3, deleted=1, lines_added=7, lines_deleted=4).items():
            self.assertEqual(summary[key], count, key)
        self.assertCountEqual(result["safe_items"], [p for p, s, *_ in expected.values() if s != "deleted"])

    def test_zip_with_and_without_wrapper_matches_directory_and_never_imports_code(self):
        files = {TOKENS: "raise RuntimeError('不应加载')\nAPP_VERSION = 'V2.5'\n",
                 "scripts/tool.py": "raise SystemExit('不应执行')\n", "specs/示例.md": "包说明\n"}
        wrapper = "XYTD_CAM_Source_V3.24/"
        write(self.source / wrapper, files)
        directory = self.run_audit()
        self.assertEqual(directory["source_version"], "V2.5")
        self.assertCountEqual(directory["safe_items"], files)
        for prefix in ("", wrapper):
            with self.subTest(prefix=prefix):
                result = self.run_audit(source=self.pack(files, prefix))
                for key in ("summary", "changes_by_group", "blockers", "warnings", "safe_items", "source_version"):
                    self.assertEqual(result[key], directory[key])

    def test_blockers_and_precise_locations(self):
        cases = {
            "scripts/bad.py": ("# 编译期错误\nreturn 0\n", "syntax_error", 2),
            "specs/conflict.md": ("标题\n<<<<<<< HEAD\n", "conflict_marker", 2),
            "specs/word.md": (FORBIDDEN + "\n", "forbidden_word", 1),
            "scripts/silent.py": ("try:\n    f()\nexcept:\n    pass\n", "bare_except_pass", 3),
            "scripts/write.py": ("open(r'C:\\" + "genesis\\e105\\demo', 'wb')\n", "genesis_write", 1),
            "scripts/path.py": ("Path('C:/Genesis/e105/demo').write_text('x')\n", "genesis_write", 1),
        }
        write(self.source, {p: data for p, (data, *_) in cases.items()})
        result = self.run_audit(expected=1)
        self.assertFalse(result["ok"])
        self.assertCountEqual([(i["path"], i["code"], i["line"]) for i in result["blockers"]],
                              [(p, code, line) for p, (_, code, line) in cases.items()])
        self.assertTrue(all(i["message"] for i in result["blockers"]))
        self.assertEqual(result["safe_items"], [])

    def test_read_only_calls_named_exceptions_and_reraise_are_clean(self):
        write(self.source, {"scripts/read.py": (
            "source = Path('C:/genesis/e105/sample').read_text()\n"
            "open('C:/genesis/e105/sample', 'rb')\n"
            "Path('C:/genesis/e105_other/sample').write_text(source)\n"
            "try:\n    read()\nexcept OSError:\n    pass\n"
            "try:\n    save()\nexcept:\n    raise\n"
            "note = 'except: pass'\n")})
        result = self.run_audit()
        self.assertEqual(result["safe_items"], ["scripts/read.py"])
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["warnings"], [])

    def test_write_targets_follow_bindings_and_copy_direction(self):
        write(self.source, {"scripts/io_demo.py": (
            "root = Path('C:/genesis/e105')\n"
            "target = root / 'demo'\n"
            "target.write_bytes(b'x')\n"
            "shutil.copy2(target, 'local')\n"
            "shutil.copyfile('local', target)\n"
            "target = Path('local')\n"
            "target.write_bytes(b'x')\n"
            "(Path('C:/genesis') / 'e105' / 'demo').touch()\n"
            "os.remove(os.path.join('C:/genesis', 'e105', 'demo'))\n"
            "Path('C:/genesis', 'e105', 'demo').read_text()\n"
        )})
        result = self.run_audit(expected=1)
        self.assertCountEqual([(issue["line"], issue["code"]) for issue in result["blockers"]],
                              [(n, "genesis_write") for n in (3, 5, 8, 9)])

    def test_output_must_not_overwrite_source_or_archive(self):
        archive = self.pack({TEST: "pass\n"})
        before = archive.read_bytes()
        result = self.run_audit("--out-md", str(archive), source=archive, expected=1)
        self.assertFalse(result["ok"])
        self.assertEqual(archive.read_bytes(), before)

    def test_line_limits_for_scripts_and_tests(self):
        write(self.source, {"scripts/soft.py": "#\n" * 1000, "scripts/hard.py": "#\n" * 1001,
                            "tests/limit.py": "#\n" * 1000, "tests/soft.py": "#\n" * 1001,
                            "tests/upper.py": "#\n" * 1500, "tests/hard.py": "#\n" * 1501})
        result = self.run_audit(expected=1)
        self.assertFalse(result["ok"])
        self.assertEqual(result["safe_items"], ["tests/limit.py"])
        self.assertEqual([(i["path"], i["line"], i["message"]) for i in result["blockers"]], [
            ("scripts/hard.py", 1001, "L1000 文件共 1001 行，最多 1000 行"),
            ("tests/hard.py", 1501, "L1500 文件共 1501 行，最多 1500 行"),
        ])
        self.assertEqual([(i["path"], i["line"], i["message"]) for i in result["warnings"]], [
            ("scripts/soft.py", 801, "W800 文件共 1000 行，建议不超过 800 行"),
            ("tests/soft.py", 1001, "W1000 文件共 1001 行，建议不超过 1000 行"),
            ("tests/upper.py", 1001, "W1000 文件共 1500 行，建议不超过 1000 行"),
        ])

    def test_warnings_only_and_boundary_of_800_lines(self):
        files = {CORE: "pass\n", MODULE: "pass\n", "scripts/limit.py": "#\n" * 800,
                 "scripts/large.py": "#\n" * 801, "scripts/tabs.py": "pass\t\n",
                 "scripts/local.py": "p = r'C:\\" + "Users\\mock_account\\example'\n",
                 "specs/space.md": "尾空格 \n"}
        write(self.source, files)
        write(self.base, {MODULE: "x = 1\n", TEST: "pass\n"})
        write(self.source, {TEST: "pass\n"})
        result = self.run_audit()
        self.assertTrue(result["ok"])
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["safe_items"], ["scripts/limit.py"])
        self.assertCountEqual([(i["path"], i["code"]) for i in result["warnings"]], [
            (CORE, "missing_tests"), (MODULE, "missing_tests"), ("scripts/large.py", "too_many_lines"),
            ("scripts/tabs.py", "trailing_whitespace"), ("scripts/local.py", "local_path"),
            ("specs/space.md", "trailing_whitespace"),
        ])

    def test_ui_only_new_colors_with_project_exemptions(self):
        old = "old = '#ABC'\n"
        write(self.base, {UI + "window.py": old})
        safe = {UI + name: "color = '#ABCDEF'\n" for name in
                ("tokens.py", "theme_palette.py", "liquid_theme.py", "vector_icons.py", "icon_paint.py")}
        safe.update({"scripts/theme.py": "color = '#F00'\n",
                     UI + "allowed.py": "color = '#F00'  # token-exempt: 图标\n# 说明 #ABCDEF\n"})
        write(self.source, {**safe, UI + "window.py": old + "new = '#12AaEf'\n",
                            UI + "short.py": "new = '#aBc'\n"})
        result = self.run_audit()
        self.assertCountEqual(result["safe_items"], safe)
        self.assertCountEqual([(i["path"], i["line"], i["code"]) for i in result["warnings"]], [
            (UI + "window.py", 2, "hardcoded_color"), (UI + "short.py", 1, "hardcoded_color"),
        ])

    def test_ignored_folders_and_unchanged_or_deleted_defects_are_not_scanned(self):
        ignored = (".git", ".venv", ".venv312", "src/__pycache__", "dist", "build", ".gemini",
                   "tests/build", "src/xytd_cam/modules/.venv-local")
        bad = "if :\n"
        write(self.base, {CORE: bad, TEST: bad, "scripts/remove.py": bad,
                          **{folder + "/old.py": bad for folder in ignored}})
        write(self.source, {CORE: bad, TEST: bad, "scripts/new.py": "pass\n",
                            **{folder + "/new.py": bad for folder in ignored}})
        result = self.run_audit()
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["safe_items"], ["scripts/new.py"])
        summary = result["summary"]
        self.assertEqual((summary["added"], summary["modified"], summary["deleted"]), (1, 0, 1))

    def test_zip_slip_rejected_before_writing_even_with_report_only(self):
        for name in ("../escape.py", r"nested\..\escape.py", "/root.py", r"\root.py",
                     r"C:\absolute.py", "D:relative.py", r"\\server\folder\a.py", "nested/C:/bad.py"):
            with self.subTest(name=name):
                self.pack({TEST: "pass\n", name: "# 不可释放\n"})
                result = self.run_audit("--report-only", source=self.archive, expected=1)
                self.assertFalse(result["ok"])
                self.assertFalse((self.work / "escape.py").exists())

    def test_duplicate_windows_paths_symlink_and_corrupt_payload_are_cleaned_up(self):
        link = ZipInfo("scripts/link.py")
        link.create_system = 3
        link.external_attr = 0o120777 << 16
        for name in (link, "Tests/TEST_service.py", "scripts/corrupt.py"):
            with self.subTest(name=name):
                self.pack({TEST: "pass\n", name: b"unique-payload"})
                if name == "scripts/corrupt.py":
                    # ZIP_STORED 保持文件体原样，改一个字节使第二个成员的 CRC 校验失败。
                    data = self.archive.read_bytes()
                    self.assertIn(b"unique-payload", data)
                    self.archive.write_bytes(data.replace(b"unique-payload", b"Unique-payload"))
                result = self.run_audit(source=self.archive, expected=1)
                self.assertFalse(result["ok"])

    def test_default_baseline_and_no_changes(self):
        files = {TOKENS: "APP_VERSION = 'V2.0'\n", CORE: "if :\n"}
        write(self.base, files)
        write(self.source, files)
        output = io.StringIO()
        with patch.object(audit, "ROOT", self.base), redirect_stdout(output):
            code = audit.main(["--source", str(self.source), "--json"])
        self.assertEqual(code, 0)
        result = json.loads(output.getvalue())
        self.assertTrue(result["ok"])
        self.assertEqual(result["baseline_version"], "V2.0")
        for key in ("added", "modified", "deleted", "lines_added", "lines_deleted"):
            self.assertEqual(result["summary"][key], 0)
        for key in ("safe_items", "blockers", "warnings"):
            self.assertEqual(result[key], [])

    def test_unwritable_report_is_an_error_even_with_report_only(self):
        self.pack({TEST: "pass\n"})
        result = self.run_audit("--report-only", "--out-md", str(self.work),
                                source=self.archive, expected=1)
        self.assertFalse(result["ok"])

    def test_invalid_input_is_not_report_only_success(self):
        write(self.source, {TEST: "pass\n"})
        self.archive.write_bytes(b"not a zip file")
        missing = self.work / "missing"
        for kwargs in ({"source": missing}, {"source": self.archive}, {"baseline": missing}):
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.run_audit("--report-only", expected=1, **kwargs)["ok"])


if __name__ == "__main__":
    unittest.main()
