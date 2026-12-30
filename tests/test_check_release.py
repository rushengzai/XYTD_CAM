import hashlib
import io
from contextlib import redirect_stderr, redirect_stdout
import subprocess
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import build_installer, check_release, sync_docs
from scripts.check_release import (
    check_forbidden_terms, check_hiddenimports_sync, check_readme_links, check_runner_no_qt,
    check_version_sync, discover_import_pairs, read_pe_subsystem,
)

if __package__:
    from .release_policy_cases import (
        make_pe, _ReleasePolicyCases, ROOT, RUNNER_UI, PREVIEW_UI, PREVIEW_EXCLUDES, write_suite_spec,
    )
else:
    from release_policy_cases import (
        make_pe, _ReleasePolicyCases, ROOT, RUNNER_UI, PREVIEW_UI, PREVIEW_EXCLUDES, write_suite_spec,
    )


class DocumentSyncTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(check_release.scratch_dir(ROOT))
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


class CheckReleaseTests(_ReleasePolicyCases, unittest.TestCase):
    @patch("scripts.check_release.find_spec", return_value=object())
    @patch("scripts.check_release._run")
    def test_static_analysis_commands_and_config(self, run, find):
        run.return_value = subprocess.CompletedProcess([], 0, "", "")
        with check_release.scratch_dir(ROOT) as root:
            self.assertTrue(check_release.check_static_analysis(root).ok)
            find.assert_not_called()
            run.assert_not_called()
            (root / "pyproject.toml").touch()
            prefix = [check_release.sys.executable, "-m"]
            ruff = [*prefix, "ruff", "check", "src", "scripts"]
            mypy = [*prefix, "mypy", "src/xytd_cam/contracts", "src/xytd_cam/core"]
            for fast, commands in ((True, [ruff]), (False, [ruff, mypy])):
                run.reset_mock()
                result = check_release.check_static_analysis(root, fast=fast)
                self.assertTrue(result.ok, result.detail)
                self.assertEqual(result.name, "static_analysis")
                self.assertEqual([c.args for c in run.call_args_list], [(cmd, root) for cmd in commands])

    @patch("scripts.check_release.find_spec")
    @patch("scripts.check_release._run")
    def test_static_analysis_reports_missing_tools_and_failures(self, run, find):
        find.return_value = None
        result = check_release.check_static_analysis(ROOT)
        self.assertFalse(result.ok)
        for message in ("缺少 ruff", "缺少 mypy", r"uv pip install --python .venv312\Scripts\python.exe ruff mypy"):
            self.assertIn(message, result.detail)
        run.assert_not_called()
        find.return_value = object()
        run.side_effect = [subprocess.CompletedProcess([], 1, "F821", "配置错误"), subprocess.TimeoutExpired("mypy", 120)]
        result = check_release.check_static_analysis(ROOT)
        self.assertFalse(result.ok)
        for message in ("F821", "配置错误", "mypy"):
            self.assertIn(message, result.detail)

    def test_skip_static_cli(self):
        with patch.object(check_release, "run_checks", return_value=()) as checks:
            self.assertEqual(check_release.main(["--fast", "--skip-static"]), 0)
            self.assertTrue(checks.call_args.kwargs["skip_static"])

    @patch("scripts.check_release._run")
    def test_ui_layout_requires_valid_report_and_successful_process(self, run):
        self.assertFalse(check_release.check_ui_layout(ROOT / "tests").ok)
        run.assert_not_called()
        good = '{"ok":true,"checked_windows":["dock"],"violations":[]}'
        for code, data, ok in ((0, good, True), (1, good, False), (0, "{}", False), (0, good.replace('"dock"', ''), False),
                               (0, '{"ok":false,"violations":["按钮越界"]}', False)):
            run.return_value = subprocess.CompletedProcess([], code, data, "")
            self.assertEqual(check_release.check_ui_layout(ROOT).ok, ok, data)
        command = [check_release.sys.executable, str(ROOT / "scripts/check_ui_layout.py"), "--json"]
        self.assertEqual(run.call_args.args[0], command)

    def test_ui_layout_gate_and_fast_mode(self):
        names = ("forbidden_terms version_sync import_cycles runner_no_qt hiddenimports_sync readme_links "
                 "rpc_contracts_sync code_guardrails core_allowlist core_no_tool_hardcode layer_boundaries contracts_dataclass "
                 "no_private_reexports ui_structure ui_inline_qss ui_hardcoded_colors "
                 "static_analysis unit_tests ui_layout").split()
        with patch.multiple(check_release, **{"check_" + k: lambda root, n=k, **kwargs: n for k in names}):
            for options, end in (({}, None), ({"skip_ui": True}, -1), ({"skip_tests": True}, -2), ({"fast": True}, -1)):
                self.assertEqual(check_release.run_checks(ROOT, **options), tuple(names[:end]))
            self.assertEqual(check_release.run_checks(ROOT, skip_static=True),
                             tuple(name for name in names if name != "static_analysis"))

    def test_release_cli_requires_python312_x64_before_any_checks(self):
        for version, bits in (((3, 8), 64), ((3, 13), 64), ((3, 12), 32)):
            with self.subTest(version=version, bits=bits), patch.object(
                check_release, "run_checks", return_value=(),
            ) as checks, patch.multiple(
                check_release.sys, version_info=version, maxsize=2 ** (bits - 1) - 1,
            ), redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(check_release.main(["--skip-tests"]), 1)
                self.assertIn("64 位 Python 3.12", errors.getvalue())
                checks.assert_not_called()

    def test_release_cli_passes_build_record_and_returns_dist_failure(self):
        record = Path("build") / "candidate.txt"
        args = ["--check-dist", "--build-record", str(record), "--strict-git", "--skip-tests"]
        for ok, skip_ui in ((True, False), (False, False), (True, True)):
            result = check_release.CheckResult("dist_artifacts", ok, "候选校验")
            with self.subTest(ok=ok), patch.object(
                check_release, "run_checks", return_value=(result,),
            ) as checks, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(check_release.main(args + (["--skip-ui"] if skip_ui else [])), 0 if ok else 1)
                checks.assert_called_once_with(ROOT, check_dist=True, strict_git=True,
                                               fast=False, skip_tests=True, skip_ui=skip_ui, skip_static=False,
                                               build_record=record)
                self.assertIn("[PASS]" if ok else "[FAIL]", output.getvalue())
                self.assertIn("dist_artifacts", output.getvalue())

    def test_build_record_without_dist_cannot_be_silently_ignored(self):
        with patch.object(check_release, "run_checks") as checks, redirect_stderr(io.StringIO()) as errors:
            with self.assertRaises(SystemExit) as exit_code:
                check_release.main(["--build-record", "record.txt"])
            self.assertEqual(exit_code.exception.code, 2)
            self.assertIn("--check-dist", errors.getvalue().splitlines()[-1])
            checks.assert_not_called()

    def test_strict_git_reports_unavailable_git_without_losing_check_results(self):
        for exc in (FileNotFoundError("git"), subprocess.TimeoutExpired("git", 30)):
            with self.subTest(error=exc), patch.object(subprocess, "run", side_effect=exc):
                result = check_release.check_git_clean(ROOT)
                self.assertFalse(result.ok)
                self.assertEqual(result.name, "git_clean")
                self.assertIn("git status", result.detail)

    def test_static_checks_pass_on_real_repo(self):
        for check in (check_forbidden_terms, check_version_sync, check_runner_no_qt,
                      check_hiddenimports_sync, check_readme_links, check_release.check_layer_boundaries,
                      check_release.check_core_allowlist, check_release.check_core_no_tool_hardcode,
                      check_release.check_contracts_dataclass,
                      check_release.check_no_private_reexports):
            with self.subTest(check=check.__name__):
                result = check(ROOT)
                self.assertEqual(result.name, check.__name__.removeprefix("check_"))
                self.assertTrue(result.ok, result.detail)

    def test_no_private_reexports_reports_each_symbol_at_its_import_line(self):
        with check_release.scratch_dir(ROOT) as root:
            package = root / "src/xytd_cam"
            (package / "ui/widgets").mkdir(parents=True)
            (package / "__init__.py").write_text("from .helper import _root as _root\n", encoding="utf-8")
            (package / "ui/widgets/widget.py").write_text(
                "def load():\n"
                "    from ..helper import (\n"
                "        _first as _first,\n"
                "        _second as _second,\n"
                "    )\n", encoding="utf-8",
            )
            result = check_release.check_no_private_reexports(root)
            self.assertFalse(result.ok)
            self.assertEqual(result.name, "no_private_reexports")
            details = result.detail.splitlines()
            self.assertEqual(len(details), 3)
            for detail, path, symbol in zip(details, ("__init__.py:1", "ui/widgets/widget.py:3",
                                                     "ui/widgets/widget.py:4"), ("_root", "_first", "_second")):
                self.assertIn(f"src/xytd_cam/{path} ", detail)
                self.assertIn(symbol, detail)

    def test_no_private_reexports_allows_imports_without_private_identity_aliases(self):
        with check_release.scratch_dir(ROOT) as root:
            package = root / "src/xytd_cam"
            package.mkdir(parents=True)
            (package / "helper.py").write_text(
                "from .source import _direct, _private as _local, public as public\n"
                "import _module as _module\n"
                "example = 'from source import _name as _name'\n", encoding="utf-8",
            )
            (root / "src/other.py").write_text("from source import _name as _name\n", encoding="utf-8")
            result = check_release.check_no_private_reexports(root)
            self.assertTrue(result.ok, result.detail)

    def test_forbidden_terms_detects_offenders_in_src_and_design(self):
        with check_release.scratch_dir(ROOT) as root:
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
        with check_release.scratch_dir(ROOT) as root:
            versions = root / sync_docs.TOKENS
            versions.parent.mkdir(parents=True)
            versions.write_text(
                'APP_VERSION = "V9.9"\nRECORDER_VERSION = "V1.1"\nMODULE_VERSIONS = {"makedwg": "V1.3"}\n',
                encoding="utf-8",
            )
            (root / "README.md").write_text("当前版本 V1.8，模块 V1.2。", encoding="utf-8")
            result = check_version_sync(root)
            self.assertFalse(result.ok)
            self.assertIn("V9.9", result.detail)

    def test_version_sync_checks_each_tool_even_when_versions_appear_elsewhere(self):
        with check_release.scratch_dir(ROOT) as root:
            versions = root / sync_docs.TOKENS
            versions.parent.mkdir(parents=True)
            versions.write_text(
                'APP_VERSION = "V9.9"\nRECORDER_VERSION = "V1.1"\nMODULE_VERSIONS = {"one": "V1.3", "two": "V1.4"}\n',
                encoding="utf-8")
            (root / "README.md").write_text(
                "XYTD_CAM_Setup_V9.9.exe XYTD_Recorder_V1.1.exe\n"
                "| G | X | `one` | **`V1.4`** |\n| G | Y | `two` | **`V1.3`** |\n", encoding="utf-8")
            result = check_version_sync(root)
            self.assertFalse(result.ok)
            self.assertIn("one", result.detail)
            self.assertIn("two", result.detail)

    @patch("PyInstaller.archive.readers.CArchiveReader")
    def test_installer_must_embed_current_drawing_rules(self, reader):
        source = (ROOT / "assets/XYTD_DWG_Rules.json").read_bytes()
        setup = ROOT / "test-setup.exe"
        for data in (source, None, b"{}"):
            with self.subTest(size=len(data) if data else None):
                payload = io.BytesIO()
                with zipfile.ZipFile(payload, "w") as archive:
                    if data is not None:
                        archive.writestr("_internal/assets/XYTD_DWG_Rules.json", data)
                reader.return_value.extract.return_value = payload.getvalue()
                if data == source:
                    build_installer._check_setup_rules(setup)
                    reader.return_value.extract.assert_called_once_with(str(Path("payload/XYTD_CAM_Suite.zip")))
                else:
                    with self.assertRaisesRegex(RuntimeError, "XYTD_DWG_Rules"):
                        build_installer._check_setup_rules(setup)

    def test_build_evidence_hashes_current_artifacts_and_marks_unconfirmed_source(self):
        with check_release.scratch_dir(ROOT) as tmp:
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

    def test_discover_import_pairs_covers_real_windows_and_modules(self):
        package = ROOT / "src" / "xytd_cam"
        windows = {path.stem.removesuffix("_window"): path.parent.name
                   for path in (package / "ui").rglob("*_window.py")}
        module_stems = {path.stem for path in (package / "modules").glob("*.py")}
        expected = tuple(sorted([
            (f"xytd_cam.ui.{windows[key]}.{key}_window", f"xytd_cam.modules.{stem}")
            for stem in module_stems if (key := stem.removesuffix("_service")) in windows
        ] + [
            ("xytd_cam.ui.tools.line_check_window", "xytd_cam.modules.line_check.service"),
            ("xytd_cam.ui.tools.origin_window", "xytd_cam.modules.origin.geometry"),
            ("xytd_cam.ui.tools.drill_resize_window", "xytd_cam.modules.drill.resize"),
            ("xytd_cam.ui.tools.copper_script_window", "xytd_cam.modules.copper.dfm"),
            ("xytd_cam.ui.tools.makedwg_window", "xytd_cam.modules.makedwg.service"),
            ("xytd_cam.ui.tools.output_drl_window", "xytd_cam.modules.drl.service"),
        ]))
        pairs = discover_import_pairs(ROOT)
        for window, module in (("char_edit", "char_edit"), ("makedwg", "makedwg.service"),
                               ("output_drl", "drl.service")):
            self.assertIn((f"xytd_cam.ui.tools.{window}_window", f"xytd_cam.modules.{module}"), pairs)
        self.assertEqual(pairs, expected)

    def test_discover_import_pairs_excludes_unpaired_files_and_sorts_new_pairs(self):
        with check_release.scratch_dir(ROOT) as root:
            package = root / "src" / "xytd_cam"
            for group, stems in (
                ("ui/tools", ("zeta_window", "alpha_window", "ui_only_window", "helper")),
                ("modules", ("zeta", "alpha", "module_only", "helper")),
            ):
                (package / group).mkdir(parents=True)
                for stem in stems:
                    (package / group / f"{stem}.py").touch()
            self.assertEqual(discover_import_pairs(root), (
                ("xytd_cam.ui.tools.alpha_window", "xytd_cam.modules.alpha"),
                ("xytd_cam.ui.tools.zeta_window", "xytd_cam.modules.zeta"),
            ))

    def test_hiddenimports_sync_detects_missing_and_stale_entries(self):
        with check_release.scratch_dir(ROOT) as root:
            package = root / "src" / "xytd_cam"
            for group, stems in (
                ("ui", ("new_window", "__init__", *RUNNER_UI, *PREVIEW_UI,
                        "apps.installer_window", "apps.recorder_window")),
                ("modules", ("new_module", "__init__", "installer", "recorder")),
                ("core", ("rpc_codec", "extra_helper", "__init__", "genesis_client", "gateway_client", "logging_utils")),
            ):
                (package / group).mkdir(parents=True)
                for stem in stems:
                    source_path = package / group / f"{stem.replace('.', '/')}.py"
                    source_path.parent.mkdir(parents=True, exist_ok=True)
                    source_path.touch()
            installer = root / "scripts" / "build_installer.py"
            installer.parent.mkdir()
            nested = package / "contracts" / "nested"
            nested.mkdir(parents=True)
            (nested / "__init__.py").touch()
            (nested / "dto.py").touch()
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
                    source = f"ui = {ui + RUNNER_UI!r}\nmodules = {modules!r}\ncore = {core!r}\nrunner_ui = {RUNNER_UI!r}\n"
                    source += "contracts = ('nested.dto',)\n"
                    write_suite_spec(installer, source)
                    result = check_hiddenimports_sync(root)
                    self.assertEqual(result.ok, not diagnostics, result.detail)
                    if diagnostics:
                        self.assertIn("scripts/build_installer.py 的 _SUITE_SPEC", result.detail)
                        for diagnostic in diagnostics:
                            self.assertIn(diagnostic, result.detail)

            valid = (f"ui = {('new_window', *RUNNER_UI)!r}\nrunner_ui = {RUNNER_UI!r}\n"
                     "contracts = ('nested.dto',)\nmodules = ('new_module',)\ncore = ('rpc_codec', 'extra_helper')\n")
            for name in PREVIEW_UI:
                with self.subTest(forbidden=name):
                    write_suite_spec(installer, valid.replace("ui = (", f"ui = ({name!r}, ", 1))
                    result = check_hiddenimports_sync(root)
                    self.assertFalse(result.ok)
                    self.assertIn(f"ui 禁止包含离线预览模块：{name}", result.detail)
            for module in PREVIEW_EXCLUDES:
                with self.subTest(missing=module):
                    write_suite_spec(installer, valid, [item for item in PREVIEW_EXCLUDES if item != module])
                    result = check_hiddenimports_sync(root)
                    self.assertFalse(result.ok)
                    self.assertIn(f"_SUITE_SPEC excludes 缺失项：{module}", result.detail)
            write_suite_spec(installer, valid)
            (nested / "dto.py").rename(nested / "new.py")
            detail = check_hiddenimports_sync(root).detail
            self.assertIn("contracts 缺失项：nested.new", detail)
            self.assertIn("contracts 多余项（无对应源码）：nested.dto", detail)
            for group, module in (("drl", "verify"), ("makedwg", "layout")):
                directory = package / "modules" / group
                directory.mkdir()
                (directory / "__init__.py").touch()
                (directory / f"{module}.py").touch()
            detail = check_hiddenimports_sync(root).detail
            self.assertIn("modules 缺失项：drl.verify, makedwg.layout", detail)

    def test_core_allowlist_accepts_only_infrastructure_and_bytecode(self):
        with check_release.scratch_dir(ROOT) as root:
            core = root / "src/xytd_cam/core"
            cache = core / "__pycache__"
            cache.mkdir(parents=True)
            (cache / "rpc_codec.cpython-312.pyc").touch()
            for name in ("__init__ genesis_transport genesis_log genesis_editor genesis_client genesis_session "
                         "gateway_client job_scope rpc_bridge rpc_codec diagnostics diagnostic_trace logging_utils "
                         "step_naming export_sorter access_code chklist_utils").split():
                (core / f"{name}.py").touch()
            result = check_release.check_core_allowlist(root)
            self.assertTrue(result.ok, result.detail)
            (core / "job_scope.py").unlink()
            result = check_release.check_core_allowlist(root)
            self.assertFalse(result.ok)
            self.assertIn("job_scope.py", result.detail)

    def test_core_allowlist_rejects_business_files_and_subdirectories(self):
        with check_release.scratch_dir(ROOT) as root:
            core = root / "src/xytd_cam/core"
            core.mkdir(parents=True)
            for path in (ROOT / "src/xytd_cam/core").glob("*.py"):
                (core / path.name).touch()
            (core / "__pycache__").mkdir()
            for name in ("drl_parser.py", "extra", "notes.txt", "__pycache__/hidden.py"):
                with self.subTest(name=name):
                    path = core / name
                    if path.suffix:
                        path.touch()
                    else:
                        path.mkdir()
                    result = check_release.check_core_allowlist(root)
                    self.assertFalse(result.ok)
                    self.assertIn(name, result.detail)
                    self.assertIn("禁止向 src/xytd_cam/core/ 放入业务模块，请归入 src/xytd_cam/modules/ 或对应领域子包",
                                  result.detail)

    def test_core_no_tool_hardcode_allows_generic_contracts_and_unregistered_strings(self):
        with check_release.scratch_dir(ROOT) as root:
            source = root / "src/xytd_cam/core/item.py"
            source.parent.mkdir(parents=True)
            source.write_text("from xytd_cam.contracts import TOOL_SPECS, GenesisConnectionStatus, get_rpc_policy\n"
                              "from ..contracts import RpcToolPolicy\n"
                              "# 'output_drl'\nprofile = 'line_context'\n", encoding="utf-8")
            result = check_release.check_core_no_tool_hardcode(root)
            self.assertTrue(result.ok, result.detail)

    def test_core_no_tool_hardcode_reports_nested_imports_and_registered_literals(self):
        with check_release.scratch_dir(ROOT) as root:
            source = root / "src/xytd_cam/core/item.py"
            source.parent.mkdir(parents=True)
            for statement, symbol in (
                ("from xytd_cam.contracts import MakeDwgContext as C", "MakeDwgContext"),
                ("from ..contracts import OriginRequest", "OriginRequest"),
                ("from ..contracts.origin import OriginResult", "OriginResult"),
                ("from xytd_cam.contracts import *", "contracts.*"),
                ("return tool == 'output_drl'", "output_drl"),
                ("return tool in {'select_pad', 'other'}", "select_pad"),
                ("return 'fengbian_set'", "fengbian_set"),
            ):
                with self.subTest(statement=statement):
                    source.write_text(f"def load():\n    {statement}\n", encoding="utf-8")
                    result = check_release.check_core_no_tool_hardcode(root)
                    self.assertFalse(result.ok)
                    self.assertIn("core/item.py:2", result.detail)
                    self.assertIn(symbol, result.detail)

    def test_layer_boundaries_resolve_relative_and_nested_imports(self):
        with check_release.scratch_dir(ROOT) as root:
            for layer in ("core", "modules", "contracts"):
                source = root / "src" / "xytd_cam" / layer / "sub" / "item.py"
                source.parent.mkdir(parents=True)
                source.write_text("from ...contracts import LayerMeta\n", encoding="utf-8")
            self.assertTrue(check_release.check_layer_boundaries(root).ok)
            for layer, statement, forbidden in (
                ("core", "from ... import modules as m", "xytd_cam.modules"),
                ("core", "import xytd_cam.ui.theme.tokens", "xytd_cam.ui.theme.tokens"),
                ("modules", "from ...ui.theme import tokens", "xytd_cam.ui"),
                ("contracts", "from xytd_cam import ui", "xytd_cam.ui"),
                ("contracts", "import xytd_cam.modules.dock", "xytd_cam.modules.dock"),
                *(("modules", f"import os, {qt}.QtCore as q", qt)
                  for qt in ("PyQt5", "PyQt6", "PySide2", "PySide6")),
            ):
                with self.subTest(statement=statement):
                    source = root / "src" / "xytd_cam" / layer / "sub" / "item.py"
                    source.write_text(f"def load():\n    {statement}\n", encoding="utf-8")
                    result = check_release.check_layer_boundaries(root)
                    self.assertFalse(result.ok)
                    self.assertIn(f"{layer}/sub/item.py:2", result.detail)
                    self.assertIn(forbidden, result.detail)
                    self.assertIn("src/xytd_cam/contracts/", result.detail)
                    source.write_text("", encoding="utf-8")

    def test_contracts_require_explicit_frozen_dataclasses(self):
        with check_release.scratch_dir(ROOT) as root:
            source = root / "src/xytd_cam/contracts/sub/dto.py"
            source.parent.mkdir(parents=True)
            source.write_text("from dataclasses import dataclass\n@dataclass(frozen=True)\nclass Item:\n    x: int\n",
                              encoding="utf-8")
            self.assertTrue(check_release.check_contracts_dataclass(root).ok)
            for code in ("def _record(): pass", "Item = _record('Item')", "dc.make_dataclass('Item', [])",
                         "from dataclasses import make_dataclass as make\nmake('Item', [])",
                         "@dataclass(frozen=False)\nclass Item: pass", "class Item: pass"):
                with self.subTest(code=code):
                    source.write_text(code, encoding="utf-8")
                    result = check_release.check_contracts_dataclass(root)
                    self.assertFalse(result.ok)
                    self.assertIn("contracts/sub/dto.py:", result.detail)
                    self.assertIn("@dataclass(frozen=True)", result.detail)

    def test_readme_links_report_only_missing_local_paths(self):
        with check_release.scratch_dir(ROOT) as root:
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

    def test_runner_no_qt_detects_qualified_aliased_and_relative_imports(self):
        with check_release.scratch_dir(ROOT) as root:
            src = root / "src" / "xytd_cam"
            core = src / "core"
            core.mkdir(parents=True)
            (src / "app_runner.py").write_text(
                "if False:\n"
                "    import PyQt5.QtWidgets as widgets\n"
                "from xytd_cam import ui\n"
                "from .ui.tools import align_frame_window\n",
                encoding="utf-8",
            )
            (core / "rpc_codec.py").write_text(
                "from xytd_cam.contracts import LayerMeta\n"
                "from xytd_cam import contracts\n", encoding="utf-8",
            )
            (core / "rpc_bridge.py").write_text(
                "from PyQt5 import QtCore\n"
                "from ..ui.tools.makedwg_window import MakeDwgWindow\n"
                "from .. import contracts as dto\n", encoding="utf-8",
            )
            result = check_runner_no_qt(root)
            self.assertFalse(result.ok)
            for offender in ("PyQt5.QtWidgets", "导入 PyQt5", "导入 xytd_cam.ui",
                             "xytd_cam.ui.tools.align_frame_window", "xytd_cam.ui.tools.makedwg_window"):
                self.assertIn(offender, result.detail)
            self.assertNotIn("rpc_codec.py", result.detail)
            self.assertNotIn("contracts", result.detail)

    @patch("scripts.build_installer.subprocess.run")
    def test_installer_smoke_uses_self_check_and_rejects_failed_or_dirty_output(self, run):
        runner = ROOT / "dist" / "XYTD_CAM_Suite" / "XYTD_Runner.exe"
        command = [str(runner), "--self-check"]
        run.return_value = subprocess.CompletedProcess(command, 0, b"OK\r\n", b"")
        build_installer._smoke_runner(runner)
        run.assert_called_once_with(command, cwd=runner.parent, capture_output=True, timeout=15,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        for code, output, errors in ((1, b"OK\n", b""), (0, b"", b""),
                                     (0, b"OK\n", b"Traceback"), (0, b"OK\n", b"ModuleNotFoundError")):
            with self.subTest(code=code, output=output, errors=errors):
                run.return_value = subprocess.CompletedProcess(command, code, output, errors)
                with self.assertRaisesRegex(RuntimeError, "Runner 冒烟失败"):
                    build_installer._smoke_runner(runner)

    def test_suite_and_setup_analysis_exclude_all_preview_modules(self):
        for spec, count in ((build_installer._SUITE_SPEC, 2), (build_installer._SETUP_SPEC, 1)):
            analysis = Mock()
            namespace = {"SPECPATH": str(ROOT / "build"), "Analysis": analysis, "PYZ": Mock(side_effect=StopIteration)}
            with self.assertRaises(StopIteration):
                exec(spec, namespace)
            self.assertEqual(analysis.call_count, count)
            for call in analysis.call_args_list:
                self.assertTrue(set(PREVIEW_EXCLUDES).issubset(call.kwargs["excludes"]))
                self.assertTrue(set(PREVIEW_EXCLUDES).isdisjoint(call.kwargs.get("hiddenimports", ())))

    def test_build_installer_py312_and_numpy_excludes_contract(self):
        namespace = {"SPECPATH": str(ROOT / "build")}
        exec(build_installer._SHARED, namespace)
        excludes = set(namespace["excludes"])
        self.assertNotIn("numpy", excludes)
        for item in ("tkinter", "matplotlib", "scipy", "pytest",
                     "numpy.testing", "numpy.tests", "numpy.f2py", "numpy.distutils"):
            self.assertIn(item, excludes)
        self.assertNotIn(".line_deps", build_installer._SUITE_SPEC)
        with patch.object(build_installer.sys, "argv", ["build_installer.py", "--target", "suite"]), \
             patch.object(build_installer.sys, "version_info", (3, 8, 10)):
            with self.assertRaisesRegex(RuntimeError, "Python 3.12"):
                build_installer.main()

    @patch("scripts.build_installer._smoke_runner")
    @patch("scripts.build_installer._check_pe", return_value=b"asInvoker")
    @patch("scripts.build_installer.subprocess.run")
    def test_standalone_runner_keeps_numpy_without_line_deps_while_recorder_excludes_numpy(
        self, run, _check_pe, _smoke,
    ):
        with check_release.scratch_dir(ROOT) as dist:
            build_installer._standalone("runner", dist=dist)
            runner_cmd = run.call_args.args[0]
            self.assertNotIn(str(ROOT / ".line_deps"), runner_cmd)
            excluded = {runner_cmd[i + 1] for i, arg in enumerate(runner_cmd[:-1]) if arg == "--exclude-module"}
            self.assertNotIn("numpy", excluded)
            self.assertIn("numpy.testing", excluded)
            self.assertIn("PyQt5", excluded)
            build_installer._standalone("recorder", dist=dist)
            recorder_cmd = run.call_args.args[0]
            rec_excluded = {recorder_cmd[i + 1] for i, arg in enumerate(recorder_cmd[:-1]) if arg == "--exclude-module"}
            self.assertIn("numpy", rec_excluded)
            build_installer._standalone("dock", dist=dist)
            self.assertEqual(run.call_count, 3)
            for call in run.call_args_list:
                cmd = call.args[0]
                skipped = {cmd[i + 1] for i, arg in enumerate(cmd[:-1]) if arg == "--exclude-module"}
                self.assertTrue(set(PREVIEW_EXCLUDES).issubset(skipped), cmd)

    def test_read_pe_subsystem_distinguishes_gui_console_and_bad(self):
        with check_release.scratch_dir(ROOT) as root:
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


if __name__ == "__main__":
    unittest.main()
