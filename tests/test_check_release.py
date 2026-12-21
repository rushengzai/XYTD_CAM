import struct
import hashlib
import io
from contextlib import redirect_stdout
import subprocess
import tempfile
import unittest
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch

from scripts import build_installer, sync_docs
from scripts.build_installer import _smoke_runner
from scripts.check_release import (
    check_code_guardrails, check_dist_artifacts, check_forbidden_terms, check_hiddenimports_sync,
    check_readme_links, check_rpc_contracts_sync, check_runner_no_qt, check_version_sync,
    discover_import_pairs, read_pe_subsystem,
)

ROOT = Path(__file__).resolve().parents[1]


def make_pe(subsystem: int) -> bytes:
    data = bytearray(0x200)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", data, 0x80 + 4 + 20 + 68, subsystem)
    return bytes(data)


class DocumentSyncTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.readme = self.root / "README.md"
        self.tokens = self.root / sync_docs.TOKENS
        self.dock = self.root / sync_docs.DOCK
        self.tokens.parent.mkdir(parents=True)
        self.dock.parent.mkdir(parents=True)
        self.tokens.write_text('APP_VERSION="V9.9"\nRECORDER_VERSION="V1.1"\n'
                               'MODULE_VERSIONS={"one":"V1.3", "two":"V1.4"}', encoding="utf-8")
        self.dock.write_text('raise RuntimeError("不可执行")\n'
                             'TOOLS=(DockToolItem("one", "甲", "G"), '
                             'DockToolItem(name="乙", group="H", tool_id="two"))', encoding="utf-8")
        self.good = (
            "\ufeff| 组件 | 构建产物 | 版本 |\r\n| --- | --- | --- |\r\n"
            "| CAM 套件 | `dist/XYTD_CAM_Setup_V9.9.exe` | **V9.9** |\r\n"
            "| 需求采集器 | `dist/XYTD_Recorder_V1.1.exe` | **V1.1** |\n\n"
            "| 分组 | 模块 | `tool_id` | 模块版本 | 核心能力与交互约定 | 行为规格 |\r\n"
            "| :--- | :--- | :--- | :---: | :--- | :--- |\r\n"
            "| G | **甲** | `one` | **`V1.3`** | 手写 V1.3 \\| V1.4 | [说明](#说明) |\r\n"
            "| H |  乙  | `two` | **`V1.4`** | 30/30 | 历史记录 |\r\n\n"
            "## 说明\n- [ ] 设备待验\n历史 1,410 项，V9.9、V1.1"
        )
        self.save(self.good)

    def save(self, text):
        self.readme.write_bytes(text.encode("utf-8"))

    def run_sync(self, *args):
        output = io.StringIO()
        with redirect_stdout(output), patch("scripts.doc_impact._git", side_effect=FileNotFoundError):
            result = sync_docs.main(list(args), self.root)
        return result, output.getvalue()

    def test_swapped_versions_report_both_ids_and_values_without_writing(self):
        wrong = self.good.replace("`V1.3`", "`V1.4`").replace("two` | **`V1.4", "two` | **`V1.3")
        self.save(wrong)
        result = check_version_sync(self.root)
        self.assertFalse(result.ok)
        self.assertRegex(result.detail, r"README.md:8 one .*V1\.4.*V1\.3")
        self.assertRegex(result.detail, r"README.md:9 two .*V1\.3.*V1\.4")
        self.assertEqual(self.readme.read_bytes(), wrong.encode("utf-8"))

    def test_preview_write_and_second_pass_preserve_bytes_without_git(self):
        wrong = (self.good.replace("**甲**", "**旧名**").replace("| H |", "| 旧组 |")
                 .replace("**V9.9**", "**V8.8**").replace("**V1.1**", "**V1.0**")
                 .replace("V1.1.exe", "V1.0.exe").replace("V9.9.exe", "V8.8.exe")
                 .replace("`V1.3`", "`V1.0`"))
        self.save(wrong)
        code, message = self.run_sync()
        self.assertEqual(code, 1)
        for part in ("不可用", "旧名", "旧组", "V8.8.exe", "V1.0.exe", "7 项"):
            self.assertIn(part, message)
        self.assertEqual(self.readme.read_bytes(), wrong.encode("utf-8"))
        self.assertEqual(self.run_sync("--write")[0], 0)
        self.assertEqual(self.readme.read_bytes(), self.good.encode("utf-8"))
        self.assertTrue(check_version_sync(self.root).ok)
        with patch("scripts.sync_docs.os.replace") as replace:
            code, message = self.run_sync("--write")
            self.assertEqual(code, 0)
            replace.assert_not_called()
        self.assertIn("差异 0", message)

    def test_ambiguity_or_broken_link_blocks_entire_batch(self):
        wrong = self.good.replace("**甲**", "**旧名**")
        for sample, reason in (
            (wrong.replace("`two`", "`one`"), "重复 one"),
            (wrong + "\n\n" + wrong.splitlines()[7], "表外重复 one"),
            (wrong.replace("`two`", "`extra`"), "缺少 ['two']"),
            (wrong.replace("| H |", "H |"), "缺少 ['two']"),
            (wrong + "\n" + self.good, "表头"),
            (wrong.replace(" 乙 ", " [乙](#说明) "), "格式不明确"),
            (wrong.replace("(#说明)", "(#原名)"), "#原名"),
            (wrong.replace("**V9.9**", "**V8.8（审批中）**"), "审批中"),
            (wrong.replace("行为规格 |", "行为规格 | end"), "边界异常"),
            ("<!--\n" + wrong + "\n-->", "表头"),
            (self.good.replace("`one`", "`temp`").replace("`two`", "`one`")
             .replace("`temp`", "`two`"), "名称属于其他工具"),
        ):
            with self.subTest(reason=reason):
                self.save(sample)
                code, message = self.run_sync("--write")
                self.assertEqual(code, 1)
                self.assertIn(reason, message)
                self.assertEqual(self.readme.read_bytes(), sample.encode("utf-8"))

    def test_source_duplicates_are_not_overwritten_by_dict_evaluation(self):
        for path in (self.tokens, self.dock):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original.replace(b'"two"', b'"one"'))
                result = check_version_sync(self.root)
                self.assertFalse(result.ok)
                self.assertIn("重复 ID one", result.detail)
                path.write_bytes(original)

    def test_dynamic_token_overrides_block_sync(self):
        original = self.tokens.read_bytes()
        for line in ('APP_VERSION: str = "V2.95"', 'MODULE_VERSIONS["one"] = "V1.1"'):
            self.tokens.write_bytes(original + b"\n" + line.encode())
            self.assertIn("其他引用或赋值", check_version_sync(self.root).detail)

    def test_concurrent_updates_and_replace_failure_preserve_previous_file(self):
        self.save(self.good.replace("**甲**", "**旧名**"))
        for path in (self.readme, self.dock, self.tokens):
            with self.subTest(path=path):
                plan = sync_docs.preview(self.root)
                path.write_bytes(path.read_bytes() + b"\n")
                before = self.readme.read_bytes()
                with self.assertRaisesRegex(ValueError, "已变更"):
                    sync_docs.apply_plan(self.root, plan)
                self.assertEqual(self.readme.read_bytes(), before)
        with patch("scripts.sync_docs.os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                sync_docs.apply_plan(self.root, sync_docs.preview(self.root))
        self.assertEqual(self.readme.read_bytes(), before)
        self.assertFalse(list(self.root.glob(".README.*")))

    def test_chinese_local_duplicate_and_history_anchors(self):
        history = self.root / "docs/context/history"
        history.mkdir(parents=True)
        spec = self.root / "specs/中文.md"
        spec.parent.mkdir()
        spec.write_text("# 1. 标题 ABC\n## 1. 标题 ABC\n[本页](#1-标题-abc-1)\n"
                        "## 目标 `<STEP>`\n[目标](#目标-step)\n"
                        "> ```\n> [示例](#示例)\n> ```\n", "utf-8")
        link = "../../../specs/中文.md#1-标题-abc"
        (history / "README.md").write_text(
            f"[中文]({link})\n[复用]: {link}-1\n`[忽略](#示例)`\n"
            "[外部](https://example.invalid/a#b)\n~~~\n[示例](不存在.md)\n~~~\n", "utf-8")
        self.assertTrue(check_readme_links(self.root).ok)
        spec.write_text("# 新标题\n[旧](#旧标题)", "utf-8")
        result = check_readme_links(self.root)
        self.assertFalse(result.ok)
        for part in ("docs/context/history/README.md:1", "#1-标题-abc-1", "specs/中文.md:2", "#旧标题"):
            self.assertIn(part, result.detail)
        self.assertNotIn("示例", result.detail)
        (self.root / "PROJECT_INDEX.md").write_text(
            "[规格](specs/旧名.md)\n1. 示例\n   - 层次\n     - [测试](tests/旧名.py)", "utf-8")
        detail = check_readme_links(self.root).detail
        self.assertIn("PROJECT_INDEX.md:1", detail)
        self.assertIn("PROJECT_INDEX.md:4", detail)


class CheckReleaseTests(unittest.TestCase):
    def test_forbidden_terms_and_version_sync_pass_on_real_repo(self):
        self.assertTrue(check_forbidden_terms(ROOT).ok, check_forbidden_terms(ROOT).detail)
        self.assertTrue(check_version_sync(ROOT).ok, check_version_sync(ROOT).detail)

    def test_forbidden_terms_detects_offenders_in_src_and_design(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "x.py").write_text("# \u9632\u710a\n", encoding="utf-8")
            result = check_forbidden_terms(root)
            self.assertFalse(result.ok)
            self.assertIn("x.py", result.detail)
            (root / "src" / "x.py").unlink()
            (root / "design.md").write_text("# \u9632\u710a\n", encoding="utf-8")
            result = check_forbidden_terms(root)
            self.assertFalse(result.ok)
            self.assertIn("design.md", result.detail)

    def test_version_sync_detects_stale_readme(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            tokens_dir = root / "src" / "xytd_cam" / "ui"
            tokens_dir.mkdir(parents=True)
            (tokens_dir / "tokens.py").write_text(
                'APP_VERSION = "V9.9"\nRECORDER_VERSION = "V1.1"\nMODULE_VERSIONS = {"makedwg": "V1.3"}\n',
                encoding="utf-8",
            )
            (root / "README.md").write_text("当前版本 V1.8，模块 V1.2。", encoding="utf-8")
            result = check_version_sync(root)
            self.assertFalse(result.ok)
            self.assertIn("V9.9", result.detail)

    def test_version_sync_checks_each_tool_even_when_versions_appear_elsewhere(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            ui = root / "src" / "xytd_cam" / "ui"
            ui.mkdir(parents=True)
            (ui / "tokens.py").write_text(
                'APP_VERSION = "V9.9"\nRECORDER_VERSION = "V1.1"\nMODULE_VERSIONS = {"one": "V1.3", "two": "V1.4"}\n',
                encoding="utf-8")
            (root / "README.md").write_text(
                "XYTD_CAM_Setup_V9.9.exe XYTD_Recorder_V1.1.exe\n"
                "| G | X | `one` | **`V1.4`** |\n| G | Y | `two` | **`V1.3`** |\n", encoding="utf-8")
            result = check_version_sync(root)
            self.assertFalse(result.ok)
            self.assertIn("one", result.detail)
            self.assertIn("two", result.detail)

    def test_build_evidence_hashes_current_artifacts_and_marks_unconfirmed_source(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            runner = Path(tmp) / "XYTD_Runner.exe"
            runner.write_bytes(b"first")
            with patch.object(build_installer, "_source_revision", return_value="a" * 40):
                info = build_installer._build_evidence("a" * 40, (runner,))
                self.assertEqual(info["source_commit"], "a" * 40)
                self.assertEqual(info["sha256"][runner.name], hashlib.sha256(b"first").hexdigest())
                self.assertIn("output_drl", info["enabled_tools"])
                runner.write_bytes(b"changed")
                changed = build_installer._build_evidence("b" * 40, (runner,))
                self.assertIsNone(changed["source_commit"])
                self.assertNotEqual(info["sha256"], changed["sha256"])
            with patch.object(build_installer.subprocess, "check_output", side_effect=OSError):
                self.assertIsNone(build_installer._source_revision())
            with patch.object(build_installer.subprocess, "check_output", return_value=b" M src/tool.py"):
                self.assertIsNone(build_installer._source_revision())

    def test_runner_no_qt_passes_on_real_sources(self):
        result = check_runner_no_qt(ROOT)
        self.assertEqual(result.name, "runner_no_qt")
        self.assertTrue(result.ok, result.detail)

    def test_discover_import_pairs_covers_real_windows_and_modules(self):
        package = ROOT / "src" / "xytd_cam"
        window_stems = {path.stem.rsplit("_window", 1)[0] for path in (package / "ui").glob("*_window.py")}
        module_stems = {path.stem for path in (package / "modules").glob("*.py")}
        expected = tuple(sorted(
            (f"xytd_cam.ui.{stem}_window", f"xytd_cam.modules.{stem}")
            for stem in window_stems & module_stems
        ))
        self.assertIn(("xytd_cam.ui.makedwg_window", "xytd_cam.modules.makedwg"), expected)
        self.assertEqual(discover_import_pairs(ROOT), expected)

    def test_discover_import_pairs_excludes_unpaired_files_and_sorts_new_pairs(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            package = root / "src" / "xytd_cam"
            for group, stems in (
                ("ui", ("zeta_window", "alpha_window", "ui_only_window", "helper")),
                ("modules", ("zeta", "alpha", "module_only", "helper")),
            ):
                (package / group).mkdir(parents=True)
                for stem in stems:
                    (package / group / f"{stem}.py").touch()
            self.assertEqual(discover_import_pairs(root), (
                ("xytd_cam.ui.alpha_window", "xytd_cam.modules.alpha"),
                ("xytd_cam.ui.zeta_window", "xytd_cam.modules.zeta"),
            ))

    def test_hiddenimports_sync_passes_on_real_repo(self):
        result = check_hiddenimports_sync(ROOT)
        self.assertEqual(result.name, "hiddenimports_sync")
        self.assertTrue(result.ok, result.detail)

    def test_hiddenimports_sync_detects_missing_and_stale_entries(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            package = root / "src" / "xytd_cam"
            for group, stems in (
                ("ui", ("new_window", "__init__", "contracts", "installer_window", "recorder_window")),
                ("modules", ("new_module", "__init__", "installer", "recorder")),
                ("core", ("rpc_codec", "extra_helper", "__init__", "genesis_client", "gateway_client", "logging_utils")),
            ):
                (package / group).mkdir(parents=True)
                for stem in stems:
                    (package / group / f"{stem}.py").touch()
            installer = root / "scripts" / "build_installer.py"
            installer.parent.mkdir()
            for ui, modules, core, diagnostics in (
                (("new_window",), ("new_module",), ("rpc_codec", "extra_helper"), ()),
                ((), ("new_module",), ("rpc_codec", "extra_helper"), ("ui 缺失项：new_window",)),
                (("new_window",), (), ("rpc_codec", "extra_helper"), ("modules 缺失项：new_module",)),
                (("new_window",), ("new_module",), ("rpc_codec",), ("core 缺失项：extra_helper",)),
                (("new_window", "deleted_window"), ("new_module", "deleted_module"),
                 ("rpc_codec", "extra_helper", "deleted_core"),
                 ("ui 多余项（无对应源码）：deleted_window", "modules 多余项（无对应源码）：deleted_module",
                  "core 多余项（无对应源码）：deleted_core")),
            ):
                with self.subTest(ui=ui, modules=modules, core=core):
                    source = f"ui = {ui!r}\nmodules = {modules!r}\ncore = {core!r}\n"
                    installer.write_text(
                        f"_SHARED = 'import sys\\n'\n_SUITE_SPEC = _SHARED + ({source[:5]!r} + {source[5:]!r})\n",
                        encoding="utf-8",
                    )
                    result = check_hiddenimports_sync(root)
                    self.assertEqual(result.ok, not diagnostics, result.detail)
                    if diagnostics:
                        self.assertIn("scripts/build_installer.py 的 _SUITE_SPEC", result.detail)
                        for diagnostic in diagnostics:
                            self.assertIn(diagnostic, result.detail)

    def test_readme_links_pass_on_real_repo(self):
        result = check_readme_links(ROOT)
        self.assertEqual(result.name, "readme_links")
        self.assertTrue(result.ok, result.detail)

    def test_readme_links_report_only_missing_local_paths(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            specs = root / "specs"
            specs.mkdir()
            (specs / "valid guide.md").touch()
            (root / "README.md").write_text(
                '[valid](specs/valid%20guide.md#section "title") [dir](specs/)\n'
                "[http](http://example.invalid) [https](https://example.invalid)\n"
                "[mail](mailto:test@example.invalid) [anchor](#local)\n"
                "[template](specs/<tool>/guide.md)\n"
                "````md\n[ignored](example.md)\n```\n[still ignored](example.md)\n````\n"
                "~~~md\n[ignored too](example.md)\n~~~\n"
                "[foo](specs/missing.md) [bar](./missing.md#section)\n",
                encoding="utf-8",
            )
            result = check_readme_links(root)
            self.assertFalse(result.ok)
            self.assertIn("修正或移除", result.detail)
            self.assertEqual(result.detail.splitlines()[1:], ["./missing.md", "specs/missing.md"])

    def test_rpc_contracts_sync_passes_on_real_repo(self):
        result = check_rpc_contracts_sync(ROOT)
        self.assertEqual(result.name, "rpc_contracts_sync")
        self.assertTrue(result.ok, result.detail)

    def test_rpc_contracts_sync_reports_registry_proxy_and_service_drift(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            package = root / "src" / "xytd_cam"
            (package / "core").mkdir(parents=True)
            (package / "ui").mkdir()
            (package / "__init__.py").touch()
            (package / "modules").mkdir()
            (package / "modules" / "dock.py").write_text(dedent("""\
                from types import SimpleNamespace
                TOOLS = [SimpleNamespace(tool_id=n) for n in ("line_check", "dock_only")]
                """), encoding="utf-8")
            (package / "core" / "rpc_bridge.py").write_text(dedent("""\
                def create_rpc_service(name, bridge):
                    return object()
                """), encoding="utf-8")
            (package / "ui" / "contracts.py").write_text(dedent("""\
                from types import SimpleNamespace
                class Service:
                    def run(self): ...
                    def extra(self): ...
                spec = SimpleNamespace(service=Service, actions=("run", "locate"))
                TOOL_SPECS = {"line_check": spec, "runner_only": spec}
                """), encoding="utf-8")

            result = check_rpc_contracts_sync(root)
            self.assertFalse(result.ok)
            for violation in (
                "runner_only 侧栏与执行器登记不一致",
                "dock_only 侧栏与执行器登记不一致",
                "line_check 代理缺少方法 run",
                "line_check 服务与白名单不一致 locate",
                "line_check 服务与白名单不一致 extra",
            ):
                self.assertIn(violation, result.detail)

    def test_code_guardrails_pass_on_real_repo(self):
        result = check_code_guardrails(ROOT)
        self.assertEqual(result.name, "code_guardrails")
        self.assertTrue(result.ok, result.detail)

    def test_origin_commands_reject_invalid_e105_fields_values_and_unpacking(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            path = root / "src" / "origin_geometry.py"
            path.parent.mkdir()
            path.write_text(
                'client.checked_com("add_arc", clockwise="no")\n'
                'com("add_arc", direction="yes", xs=0,ys=0,xe=1,ye=1,xc=1,yc=0,'
                'attributes="no",polarity="positive",symbol="r1")\n'
                'com("compare_layers", tol=0)\n'
                'com("sel_change_sym", **params)\n'
                'com("sel_surf2outline", size=1)\n'
                'com("unknown_command")\n', encoding="utf-8")
            report = check_code_guardrails(root)
            self.assertFalse(report.ok)
            for expected in ("clockwise", "direction=cw/ccw", "0.03 mil", "**", "size", "unknown_command"):
                self.assertIn(expected, report.detail)

    def test_code_guardrails_report_each_violation_with_location_and_fix(self):
        cases = (
            ("window.setAttribute(Qt.WA_TranslucentBackground)", "不透明窗体或 QPainterPath 裁剪"),
            ("window.setAttribute(WA_TranslucentBackground)", "不透明窗体或 QPainterPath 裁剪"),
            ('com("add_line", dcode=0)', "移除 dcode 参数，否则 Genesis 报 8007"),
            ('com("ADD_LINE", dcode=0)', "移除 dcode 参数，否则 Genesis 报 8007"),
            ('client.do_info(f"-t job -e {job}")', "显式指定 -d <FIELD>"),
            ('do_info_text(args="-T JOB -e sample -dx EXISTS")', "显式指定 -d <FIELD>"),
            ('com("add_pad", symbol="mjk")', "内置标准符号 donut_r3200x2900"),
            ('com("add_pad", symbol="mk-1")', "内置标准符号 donut_r2000x1000"),
            ('com("add_pad", symbol="MK-1")', "内置标准符号 donut_r2000x1000"),
        )
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            source = root / "src" / "pkg" / "violations.py"
            source.parent.mkdir(parents=True)
            source.write_text("\n".join(code for code, _ in cases), encoding="utf-8")
            result = check_code_guardrails(root)
            self.assertFalse(result.ok)
            reports = result.detail.splitlines()
            self.assertEqual(len(reports), len(cases), result.detail)
            for line, ((_, fix), report) in enumerate(zip(cases, reports), 1):
                self.assertTrue(report.startswith(f"src/pkg/violations.py:{line} "), report)
                self.assertIn(fix, report)

    def test_code_guardrails_allow_documentation_and_supported_calls(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            source = root / "src" / "valid.py"
            source.parent.mkdir()
            source.write_text(
                '"""避免 WA_TranslucentBackground 和 com("add_line", dcode=0)。"""\n'
                "# Qt.WA_TranslucentBackground\n"
                'com("add_line", symbol="r2000")\n'
                'client.do_info(f"-t job -e {job} -d STEPS_LIST")\n'
                'do_info_text(args=f"-T JOB -e {job} -D {field}")\n'
                'client.do_info_text("-t job -e sample -d EXISTS")\n'
                'client.do_info("-t matrix -e sample/matrix")\n'
                'com("add_pad", symbol="donut_r3200x2900")\n',
                encoding="utf-8",
            )
            result = check_code_guardrails(root)
            self.assertTrue(result.ok, result.detail)

    def test_high_risk_selection_writes_require_isolation_in_the_same_procedure(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            source = root / "src" / "writes.py"
            source.parent.mkdir()
            source.write_text(dedent('''\
                com("sel_cut_data")
                checked_com("sel_delete")
                com("sel_line2pad")
                com("SEL_TRANSFORM")
                with client.isolated_layer_scope("tmp", errors=log("sel_delete")):
                    def helper():
                        com("sel_delete")
                    async def async_helper():
                        com("sel_transform")
                    callback = lambda: com("sel_line2pad")
                    class Helper:
                        com("sel_cut_data")
                with client.metric_units():
                    com("sel_transform")
                '''), encoding="utf-8")
            result = check_code_guardrails(root)
            self.assertFalse(result.ok)
            self.assertEqual(result.detail.splitlines(), [
                f"src/writes.py:{line} 高危选区命令 {command} 必须置于 with client.isolated_layer_scope(...) 作用域内，"
                "防止影响层状态泄露"
                for line, command in (
                    (1, "sel_cut_data"), (2, "sel_delete"), (3, "sel_line2pad"), (4, "sel_transform"),
                    (5, "sel_delete"), (7, "sel_delete"), (9, "sel_transform"), (10, "sel_line2pad"),
                    (12, "sel_cut_data"), (14, "sel_transform"),
                )
            ])

    def test_high_risk_selection_writes_allow_direct_and_multiple_context_items(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            source = root / "src" / "writes.py"
            source.parent.mkdir()
            source.write_text(dedent('''\
                with client.isolated_layer_scope("tmp"):
                    com("sel_cut_data")
                    def helper():
                        with isolated_layer_scope("tmp"):
                            com("sel_delete")
                with client.metric_units(), self._client.isolated_layer_scope("tmp"):
                    with client.metric_units():
                        com("sel_line2pad")
                    if ready:
                        checked_com("sel_transform")
                '''), encoding="utf-8")
            result = check_code_guardrails(root)
            self.assertTrue(result.ok, result.detail)

    def test_runner_no_qt_detects_qualified_aliased_and_relative_imports(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            src = root / "src" / "xytd_cam"
            core = src / "core"
            core.mkdir(parents=True)
            (src / "app_runner.py").write_text(
                "if False:\n"
                "    import PyQt5.QtWidgets as widgets\n"
                "from xytd_cam import ui\n"
                "from .ui import align_frame_window\n",
                encoding="utf-8",
            )
            (core / "rpc_codec.py").write_text(
                "from xytd_cam.ui.contracts import LayerMeta\n"
                "from xytd_cam.ui import contracts\n", encoding="utf-8",
            )
            (core / "rpc_bridge.py").write_text(
                "from PyQt5 import QtCore\n"
                "from ..ui.makedwg_window import MakeDwgWindow\n"
                "from ..ui import contracts as dto\n", encoding="utf-8",
            )
            result = check_runner_no_qt(root)
            self.assertFalse(result.ok)
            for offender in ("PyQt5.QtWidgets", "导入 PyQt5", "导入 xytd_cam.ui",
                             "xytd_cam.ui.align_frame_window", "xytd_cam.ui.makedwg_window"):
                self.assertIn(offender, result.detail)
            self.assertNotIn("rpc_codec.py", result.detail)
            self.assertNotIn("contracts", result.detail)

    @patch("scripts.build_installer.subprocess.run")
    def test_installer_smoke_uses_self_check_and_rejects_failed_or_dirty_output(self, run):
        runner = ROOT / "dist" / "XYTD_CAM_Suite" / "XYTD_Runner.exe"
        command = [str(runner), "--self-check"]
        run.return_value = subprocess.CompletedProcess(command, 0, b"OK\r\n", b"")
        _smoke_runner(runner)
        run.assert_called_once_with(command, cwd=runner.parent, capture_output=True, timeout=15,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        for code, output, errors in (
            (1, b"OK\n", b""),
            (0, b"", b""),
            (0, b"OK\n", b"Traceback"),
            (0, b"OK\n", b"ModuleNotFoundError"),
        ):
            with self.subTest(code=code, output=output, errors=errors):
                run.return_value = subprocess.CompletedProcess(command, code, output, errors)
                with self.assertRaisesRegex(RuntimeError, "Runner 冒烟失败"):
                    _smoke_runner(runner)

    def test_read_pe_subsystem_distinguishes_gui_console_and_bad(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            gui = root / "gui.exe"
            gui.write_bytes(make_pe(2))
            console = root / "console.exe"
            console.write_bytes(make_pe(3))
            self.assertEqual(read_pe_subsystem(gui), 2)
            self.assertEqual(read_pe_subsystem(console), 3)
            bad = root / "bad.exe"
            bad.write_bytes(b"not a pe file at all")
            with self.assertRaises(ValueError):
                read_pe_subsystem(bad)

    def test_dist_artifacts_fails_on_wrong_runner_or_missing_setup(self):
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            root = Path(tmp)
            suite = root / "dist" / "XYTD_CAM_Suite"
            suite.mkdir(parents=True)
            setup = root / "dist" / "XYTD_CAM_Setup_V9.9.exe"
            setup.write_bytes(make_pe(2))
            (suite / "XYTD_Dock.exe").write_bytes(make_pe(2))
            (suite / "XYTD_Runner.exe").write_bytes(make_pe(2))  # 误用 GUI
            result = check_dist_artifacts(root, "V9.9")
            self.assertFalse(result.ok)
            self.assertIn("XYTD_Runner.exe", result.detail)
            # 缺失安装包
            setup.unlink()
            result = check_dist_artifacts(root, "V9.9")
            self.assertFalse(result.ok)
            self.assertIn("缺失", result.detail)


if __name__ == "__main__":
    unittest.main()
