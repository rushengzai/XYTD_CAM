"""真实导出格式的合成故障包。仅运行本地 CLI 和生成的离线复现用例。"""

import ast
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "triage_diag.py"
FIELDS = {
    "ok", "input", "fingerprint", "app_version", "tool_id", "error_title",
    "error_summary", "files_found", "candidate_sources", "candidate_specs",
    "redaction_applied", "proven", "skipped",
}


def export_files(message="计算中断，请检查输入"):
    """对齐 diagnostics.summary / export_report 和 diagnostic_trace.stack_lines。"""
    return {
        "故障摘要.txt": (
            "故障编号    DEMO-01    出现 2 次\n"
            "演示工具  ·  后台任务失败    2026-01-02 03:04:05\n"
            f"{message}\n\n工作台版本    V1.23\n"
            "操作阶段    run    执行错误\n当前 Step    edit    工作层    gtl\n"
            "异常类型    ValueError    invalid\n执行状态    执行失败"
        ),
        "运行环境.json": {"工作台版本": "V1.23", "工具版本": "V1.01", "进程位数": 64},
        "操作记录.json": {
            "context": {"step": "edit"},
            "calls": [
                {"tool": "first", "action": "load_context"},
                {"tool": "demo_tool", "action": "run", "parameters": {"step": "edit"}},
            ],
            "recent": [{"tool": "unrelated", "action": "preview"}],
        },
        "异常堆栈.txt": "worker.py:17  execute\nmissing.py:5  run\nValueError",
        "Genesis通信.log": "01 COM get_units",
        "应用日志.log": "Dock 01 demo_tool.run 12ms Gateway=0\nDock 执行错误 后台任务失败 invalid",
        "Genesis原生日志.log": "未获取到本次请求的原生日志",
        "现场快照.json": {
            "genesis_env": {"root_resolved": True, "tools_in_path": {"sh": False}},
            "drl_hooks": {"machine": "demo_machine", "files": {}},
        },
    }


def encoded(value):
    if isinstance(value, str):
        return value.encode("utf-8")
    return json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")


class TriageCliTests(unittest.TestCase):
    def setUp(self):
        self.work = Path("tmp" + uuid4().hex)
        (ROOT / self.work).mkdir()
        self.addCleanup(shutil.rmtree, ROOT / self.work)
        self.repo = self.work / "project"
        for path in ("src/xytd_cam/modules/demo_tool.py", "src/xytd_cam/core/worker.py",
                     "src/xytd_cam/ui/panel.py", "specs/demo_tool.md", "specs/unrelated.md"):
            target = ROOT / self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("# 演示\n", encoding="utf-8")

    def folder(self, files):
        directory = self.work / "诊断目录"
        (ROOT / directory).mkdir(exist_ok=True)
        for name, data in files.items():
            (ROOT / directory / name).write_bytes(encoded(data))
        return directory

    def archive(self, files):
        path = self.work / "诊断.zip"
        with ZipFile(ROOT / path, "w", ZIP_DEFLATED) as package:
            for name, data in files.items():
                package.writestr(name, encoded(data))
        return path

    def invoke(self, path, *options, status=0, default_root=False, as_json=True):
        command = [sys.executable, SCRIPT, "--input", path, *options]
        if not default_root:
            command.extend(("--root", self.repo))
        if as_json:
            command.append("--json")
        result = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, status, (result.stdout, result.stderr))
        self.assertNotIn(b"Traceback", result.stderr)
        output = result.stdout.decode("utf-8")
        if not as_json:
            return output
        report = json.loads(output)
        self.assertIs(report["ok"], status == 0)
        return report

    def test_eight_exported_entries_and_real_summary_format(self):
        files = export_files()
        report = self.invoke(self.folder(files))
        self.assertFalse(FIELDS - report.keys())
        self.assertEqual(report["app_version"], "V1.23")
        self.assertEqual(report["tool_id"], "demo_tool")
        self.assertEqual(report["error_title"], "后台任务失败")
        self.assertIn("计算中断，请检查输入", report["error_summary"])
        self.assertNotIn("当前 Step", report["error_summary"])
        self.assertCountEqual(report["files_found"], files.keys())
        self.assertIs(report["redaction_applied"], False)
        self.assertTrue(report["proven"])
        self.assertIn("src/xytd_cam/core/worker.py", report["candidate_sources"])
        self.assertIn("src/xytd_cam/modules/demo_tool.py", report["candidate_sources"])
        self.assertIn("specs/demo_tool.md", report["candidate_specs"])
        self.assertNotIn("specs/unrelated.md", report["candidate_specs"])
        for relative in report["candidate_sources"] + report["candidate_specs"]:
            self.assertTrue((ROOT / self.repo / relative).is_file(), relative)

    def test_fingerprint_stable_across_container_order_and_occurrence_metadata(self):
        files = export_files()
        first = self.invoke(self.folder(files))
        self.assertRegex(first["fingerprint"], r"^[0-9a-f]{64}$")
        files["故障摘要.txt"] = files["故障摘要.txt"].replace("DEMO-01", "DEMO-02").replace(
            "03:04:05", "21:22:23")
        package = self.archive(dict(reversed(list(files.items()))))
        before = (ROOT / package).read_bytes()
        second = self.invoke(package)
        self.assertEqual(first["fingerprint"], second["fingerprint"])
        self.assertEqual(before, (ROOT / package).read_bytes())
        other = self.invoke(self.folder(export_files("不同的异常")))
        self.assertNotEqual(first["fingerprint"], other["fingerprint"])

    def test_stack_accepts_both_path_separators_only_for_existing_sources(self):
        files = {
            "异常堆栈.txt": (
                'File "D:\\project\\src\\xytd_cam\\ui\\panel.py", line 20\n'
                'File "xytd_cam/core/worker.py", line 18\n'
                "xytd_cam/modules/not_in_repo.py:12\n"
            ),
            "现场快照.json": {"tool_id": "demo_tool", "app_version": "V7.8"},
        }
        report = self.invoke(self.archive(files))
        self.assertEqual(report["tool_id"], "demo_tool")
        self.assertEqual(report["app_version"], "V7.8")
        self.assertIn("src/xytd_cam/ui/panel.py", report["candidate_sources"])
        self.assertIn("src/xytd_cam/core/worker.py", report["candidate_sources"])
        self.assertNotIn("not_in_repo", str(report["candidate_sources"]))

    def test_default_root_recognizes_display_name_without_rpc(self):
        summary = export_files()["故障摘要.txt"].replace("演示工具", "生成单体图")
        report = self.invoke(self.folder({"故障摘要.txt": summary}), default_root=True)
        self.assertEqual(report["tool_id"], "makedwg")
        self.assertEqual(report["app_version"], "V1.23")
        self.assertIn("src/xytd_cam/modules/makedwg.py", report["candidate_sources"])
        self.assertIn("specs/makedwg.md", report["candidate_specs"])

    def test_keyword_locates_sources_and_specs_without_tool_id(self):
        files = {"故障摘要.txt": export_files("line_check 计算失败")["故障摘要.txt"]}
        report = self.invoke(self.folder(files), default_root=True)
        self.assertIn("src/xytd_cam/modules/line_check.py", report["candidate_sources"])
        self.assertIn("specs/line_check.md", report["candidate_specs"])

    def test_display_name_in_error_follows_shared_service_mapping(self):
        report = self.invoke(self.archive({
            "现场快照.json": {"error": {"title": "原稿线宽线距", "message": "计算异常"}},
        }), default_root=True)
        self.assertEqual(report["tool_id"], "analyze_width_spacing")
        self.assertEqual(report["error_summary"], "计算异常")
        self.assertIn("src/xytd_cam/modules/line_check.py", report["candidate_sources"])
        self.assertIn("specs/line_check.md", report["candidate_specs"])

    def test_broken_snapshot_does_not_hide_usable_evidence(self):
        files = {"现场快照.json": "{", "运行环境.json": {"工作台版本": "V3.4"},
                 "操作记录.json": {"calls": [{"tool": "demo_tool"}]}}
        report = self.invoke(self.archive(files))
        self.assertEqual(report["app_version"], "V3.4")
        self.assertEqual(report["tool_id"], "demo_tool")
        self.assertIn("现场快照.json", str(report["skipped"]))

    def test_nested_package_uses_log_if_operations_are_missing(self):
        files = {
            "导出/应用日志.log": "Dock 01 demo_tool.run 12ms Gateway=0\nDock 执行错误 模型载入失败",
            "导出/运行环境.json": {"工作台版本": "V2.1"},
            "other.txt": "tool_id=unrelated",
        }
        report = self.invoke(self.archive(files))
        self.assertEqual(report["tool_id"], "demo_tool")
        self.assertIn("模型载入失败", report["error_title"])
        self.assertCountEqual(report["files_found"], ["应用日志.log", "运行环境.json"])

    def test_last_rpc_and_trace_in_log_with_four_component_version(self):
        report = self.invoke(self.archive({
            "应用日志.log": ("Dock 01 first.load_context 1ms Gateway=0\n"
                         "Dock 02 demo_tool.run 10ms Gateway=1\n"
                         "xytd_cam/ui/panel.py:32\nDock 严重故障 执行中断"),
            "现场快照.json": {"app_version": "V1.2.3.4"},
        }))
        self.assertEqual(report["tool_id"], "demo_tool")
        self.assertEqual(report["app_version"], "V1.2.3.4")
        self.assertFalse(report["redaction_applied"])
        self.assertIn("src/xytd_cam/ui/panel.py", report["candidate_sources"])

    def test_host_and_job_are_also_masked_in_unlabelled_text(self):
        files = export_files("node-demo 无法载入 SAMPLE_DEMO")
        files["操作记录.json"]["context"]["job"] = "SAMPLE_DEMO"
        files["现场快照.json"]["remote_host"] = "NODE-DEMO"
        files["现场快照.json"]["note"] = "sample_demo / node-demo"
        target = self.work / "test_redacted.py"
        report = self.invoke(self.archive(files), "--emit-repro", target)
        body = (str(report) + (ROOT / target).read_text(encoding="utf-8")).lower()
        self.assertNotIn("node-demo", body)
        self.assertNotIn("sample_demo", body)
        self.assertIn("无法载入", report["error_summary"])
        self.assertTrue(report["redaction_applied"])

    def test_rejects_mixed_diagnostic_packages_in_one_zip(self):
        files = {"first/现场快照.json": {"tool_id": "demo_tool"},
                 "second/现场快照.json": {"tool_id": "other"}}
        self.invoke(self.archive(files), status=1)

    def test_redaction_of_input_path_even_on_error(self):
        filename = self.work / "robot@example.invalid.zip"
        report = self.invoke(filename, status=1)
        self.assertNotIn("robot@example.invalid", str(report))

    def test_private_data_removed_from_json_markdown_console_and_repro(self):
        profile = "C:" + r"\Users\synthetic_profile\case"
        files = export_files(f"读取失败 {profile} robot@example.invalid 192.0.2.15 host=unit-host")
        files["现场快照.json"].update({
            "hostname": "unit-host-json",
            "nested": [{"path": profile.replace("\\", "/"), "email": "other@example.invalid",
                        "address": "198.51.100.22", "endpoint": "2001:db8::42"}],
        })
        package = self.archive(files)
        md = self.work / "分诊.md"
        repro = self.work / "test_repro.py"
        report = self.invoke(package, "--out-md", md, "--emit-repro", repro)
        self.assertIs(report["redaction_applied"], True)
        page = (ROOT / md).read_text(encoding="utf-8")
        self.assertIn(report["fingerprint"], page)
        self.assertIn("后台任务失败", page)
        self.assertIn("demo_tool", page)
        self.assertIn("specs/demo_tool.md", page)
        self.assertIn("src/xytd_cam/core/worker.py", page)
        console = self.invoke(package, as_json=False)
        self.assertIn("后台任务失败", console)
        for output in (str(report), page, console, (ROOT / repro).read_text(encoding="utf-8")):
            for secret in ("synthetic_profile", "example.invalid", "192.0.2.15",
                           "198.51.100.22", "2001:db8::42", "unit-host"):
                self.assertNotIn(secret, output)

    def test_repro_uses_literal_snapshot_and_fails_explicitly_when_run(self):
        marker = self.work / "unexpected"
        injection = f"'''\nfrom pathlib import Path\nPath({marker.as_posix()!r}).touch()\n'''"
        files = export_files()
        files["现场快照.json"]["note"] = injection
        target = self.work / "test_demo.py"
        report = self.invoke(self.folder(files), "--emit-repro", target)
        code = (ROOT / target).read_text(encoding="utf-8")
        self.assertTrue(any(report["fingerprint"] in line for line in code.splitlines()
                            if line.lstrip().startswith("#")))
        self.assertIn("self.fail(", code)
        tree = ast.parse(code)
        assignments = [node for node in tree.body if isinstance(node, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "SNAPSHOT" for t in node.targets)]
        self.assertEqual(len(assignments), 1)
        snapshot = ast.literal_eval(assignments[0].value)
        self.assertEqual(snapshot["genesis_env"], files["现场快照.json"]["genesis_env"])
        self.assertEqual(snapshot["note"], injection)
        result = subprocess.run([sys.executable, "-X", "utf8", target], cwd=ROOT,
                                capture_output=True, timeout=30)
        self.assertFalse((ROOT / marker).exists())
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b"AssertionError", result.stderr)
        self.assertIn(b"FAILED (failures=1)", result.stderr)

    def test_repro_existing_target_is_never_overwritten(self):
        target = self.work / "test_existing.py"
        original = b"# keep this exact file\r\n"
        (ROOT / target).write_bytes(original)
        self.invoke(self.folder(export_files()), "--emit-repro", target, status=1)
        self.assertEqual((ROOT / target).read_bytes(), original)

    def test_conflicting_outputs_do_not_leave_a_partial_repro(self):
        target = self.work / "test_repro.py"
        package = self.archive(export_files())
        self.invoke(package, "--emit-repro", target, "--out-md", target, status=1)
        self.assertFalse((ROOT / target).exists())
        page = self.work / "page.md"
        (ROOT / page).write_bytes(b"kept\n")
        self.invoke(package, "--emit-repro", target, "--out-md", page, status=1)
        self.assertEqual((ROOT / page).read_bytes(), b"kept\n")
        self.assertFalse((ROOT / target).exists())

    def test_rejects_missing_bad_zip_and_unrelated_directory(self):
        bad = self.work / "broken.zip"
        (ROOT / bad).write_bytes(b"not a zip")
        empty = self.folder({"other.txt": "unrelated"})
        for path in (self.work / "missing.zip", bad, empty):
            with self.subTest(path=path):
                self.invoke(path, status=1)

    def test_rejects_zip_slip_even_in_unused_entries_before_writing_outputs(self):
        for name in ("../escape.txt", "sub/../escape.txt", r"sub\..\escape.txt",
                     "/absolute.txt", r"\absolute.txt", "Z:relative.txt", "Z:/absolute.txt"):
            with self.subTest(name=name):
                path = self.archive({**export_files(), name: "unused"})
                target = self.work / "test_bad.py"
                md = self.work / "bad.md"
                self.invoke(path, "--emit-repro", target, "--out-md", md, status=1)
                self.assertFalse((ROOT / target).exists())
                self.assertFalse((ROOT / md).exists())
                self.assertFalse((ROOT / self.work / "escape.txt").exists())


if __name__ == "__main__":
    unittest.main()
