"""Release policy cases."""

import struct
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch
from scripts.check_release import (
    check_code_guardrails, check_hiddenimports_sync, check_rpc_contracts_sync, check_runner_no_qt,
)
from tests.temp_paths import temp_dir


ROOT = Path(__file__).resolve().parents[1]
RUNNER_UI = ("theme.tokens", "theme.theme_palette", "theme.stylesheet_inputs", "theme.stylesheet_actions")
PREVIEW_UI = ("previews.preview", "previews.preview_artwork", "previews.preview_checks",
              "previews.preview_tools", "previews.preview_exports")
PREVIEW_EXCLUDES = ("xytd_cam.ui.previews", *(f"xytd_cam.ui.{name}" for name in PREVIEW_UI))


def write_suite_spec(installer, source, excludes=PREVIEW_EXCLUDES):
    shared = f"import sys\nexcludes = {list(excludes)!r}\n"
    installer.write_text(
        f"_SHARED = {shared!r}\n_SUITE_SPEC = _SHARED + ({source[:5]!r} + {source[5:]!r})\n",
        encoding="utf-8",
    )


def make_pe(subsystem: int) -> bytes:
    data = bytearray(0x200)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", data, 0x80 + 4 + 20 + 68, subsystem)
    return bytes(data)


class _ReleasePolicyCases:
    def test_runner_hiddenimports_are_checked_independently_of_dock(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            ui = root / "src/xytd_cam/ui"
            (ui / "theme").mkdir(parents=True)
            (ui / "dock").mkdir()
            for name in (*RUNNER_UI, "dock.dock_window"):
                (ui / f"{name.replace('.', '/')}.py").touch()
            installer = root / "scripts/build_installer.py"
            installer.parent.mkdir()
            common = f"ui = {RUNNER_UI + ('dock.dock_window',)!r}\ncontracts = ()\nmodules = ()\ncore = ()\n"
            for names, reason in (
                (None, "runner_ui"),
                (RUNNER_UI[:-1], "stylesheet_actions"),
                ((*RUNNER_UI, "dock.dock_window"), "dock_window"),
                ((*RUNNER_UI, "deleted"), "deleted"),
                ((*RUNNER_UI, "theme.tokens"), "重复"),
            ):
                with self.subTest(names=names):
                    spec = common + ("" if names is None else f"runner_ui = {names!r}")
                    write_suite_spec(installer, spec)
                    result = check_hiddenimports_sync(root)
                    self.assertFalse(result.ok)
                    self.assertIn("runner_ui", result.detail)
                    self.assertIn(reason, result.detail)
            # Dock 清单与源码同时移除一项时，仍须独立核对 Runner 所需源码。
            spec = (f"ui = {RUNNER_UI[1:] + ('dock.dock_window',)!r}\ncontracts = ()\nmodules = ()\n"
                    f"core = ()\nrunner_ui = {RUNNER_UI!r}")
            write_suite_spec(installer, spec)
            (ui / "theme/tokens.py").unlink()
            result = check_hiddenimports_sync(root)
            self.assertFalse(result.ok)
            self.assertIn("runner_ui", result.detail)
            self.assertIn("tokens", result.detail)

    def test_standalone_preview_exclusions_are_checked_separately(self):
        source = (ROOT / "scripts/build_installer.py").read_bytes()
        for module in PREVIEW_EXCLUDES:
            with self.subTest(module=module):
                before, separator, standalone = source.partition(b"def _standalone(")
                altered = standalone.replace(module.encode() + b'"', b'other"')
                with patch.object(Path, "read_bytes", return_value=before + separator + altered):
                    result = check_hiddenimports_sync(ROOT)
                self.assertFalse(result.ok)
                self.assertIn(f"_standalone excludes 缺失项：{module}", result.detail)

    def test_runner_analysis_rejects_dock_list_even_when_both_tuples_are_valid(self):
        spec = (ROOT / "scripts/build_installer.py").read_bytes()
        with patch.object(Path, "read_bytes", return_value=spec.replace(b"for name in runner_ui", b"for name in ui")):
            result = check_hiddenimports_sync(ROOT)
        self.assertFalse(result.ok)
        self.assertIn("a_runner", result.detail)
        self.assertIn("runner_ui", result.detail)

    def test_runner_analysis_checks_actual_ui_imports_and_binding(self):
        source = (ROOT / "scripts/build_installer.py").read_bytes()
        ui = b"['xytd_cam.ui.' + name for name in runner_ui]"
        contracts = b"['xytd_cam.contracts.' + name for name in contracts]"
        before, group, after = source.rpartition(contracts)
        self.assertTrue(group)
        with patch.object(Path, "read_bytes", return_value=before + b"[]" + after):
            result = check_hiddenimports_sync(ROOT)
        self.assertFalse(result.ok, result.detail)
        self.assertIn("contracts", result.detail)
        for old, new, diagnostic in (
            (ui, ui + b" + ['xytd_cam.ui.dock.dock_window']", "dock_window"),
            (ui, ui + b" + ['xytd_cam.ui.theme.tokens']", "tokens"),
            (ui, ui + b" + ['PyQt5.QtWidgets']", "PyQt5"),
            (ui, ui + b" + ['PySide6.QtCore']", "PySide6"),
            (ui, ui + b" + [extra_ui]", "extra_ui"),
            (ui, ui.replace(b".ui.", b".core."), "runner_ui"),
            (ui, ui[:-1] + b" if name != 'theme.tokens']", "runner_ui"),
            (ui, ui[:-1] + b" + ('dock.dock_window',)]", "runner_ui"),
            (b"runner_excludes = [", b"runner_ui += ('dock.dock_window',)\nrunner_excludes = [", "runner_ui"),
            (b"a_runner = Analysis(", b"a_runner = a_dock\nother = Analysis(", "a_runner"),
            (b"a_runner = Analysis(", b"other = Analysis(", "a_runner"),
        ):
            with self.subTest(new=new):
                self.assertEqual(source.count(old), 1)
                with patch.object(Path, "read_bytes", return_value=source.replace(old, new)):
                    result = check_hiddenimports_sync(ROOT)
                self.assertFalse(result.ok, result.detail)
                self.assertIn(diagnostic, result.detail)
        renamed = ui.replace(b"name", b"component") + b" + ['decimal']"
        with patch.object(Path, "read_bytes", return_value=source.replace(ui, renamed)):
            result = check_hiddenimports_sync(ROOT)
        self.assertTrue(result.ok, result.detail)

    def _runner_sources(self, **sources):
        work = temp_dir()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        files = {
            "app_runner": "from xytd_cam.contracts import TOOL_SPECS\n",
            "core/rpc_codec": "from .. import contracts as dto\n",
            "core/rpc_bridge": "",
            "contracts/__init__": "from .tools import TOOL_SPECS\n",
            "contracts/tools": "TOOL_SPECS = {}\n",
        }
        for name, body in (files | sources).items():
            path = root / "src/xytd_cam" / f"{name}.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        return check_runner_no_qt(root)

    def test_runner_follows_theme_package_and_only_allows_runner_modules(self):
        sources = {
            "contracts/tools": "from ..ui.theme import tokens\n",
            "ui/__init__": "",
            "ui/theme/__init__": "",
            "ui/theme/tokens": "from .theme_palette import COLORS\n",
            "ui/theme/theme_palette": "COLORS = {}\n",
            "ui/theme/vector_icons": "",
        }
        result = self._runner_sources(**sources)
        self.assertTrue(result.ok, result.detail)
        for source in ("ui/__init__", "ui/theme/__init__", "ui/theme/tokens", "ui/theme/theme_palette"):
            with self.subTest(source=source):
                result = self._runner_sources(**{**sources, source: "from xytd_cam.ui.theme import vector_icons\n"})
                self.assertFalse(result.ok)
                self.assertIn("xytd_cam.ui.theme.vector_icons", result.detail)

    def test_runner_traces_shortest_path_to_indirect_qt_and_window(self):
        result = self._runner_sources(**{
            "contracts/tools": "from ..core import longer\nfrom . import artwork as records\n",
            "core/longer": "from ..contracts import artwork\n",
            "contracts/artwork": "def load():\n    import PyQt5.QtGui as gui\n    from ..ui.dock import dock_window\n",
        })
        self.assertFalse(result.ok)
        for part in ("tools.py:2", "artwork.py:2", "PyQt5.QtGui", "artwork.py:3", "dock_window"):
            self.assertIn(part, result.detail)
        self.assertNotIn("longer.py", result.detail)

    def test_alternate_qt_bindings_are_also_forbidden_in_runner_services(self):
        for binding in ("PySide2", "PySide6", "PyQt6"):
            with self.subTest(binding=binding):
                result = self._runner_sources(**{
                    "contracts/tools": "TOOL_SPECS = {'one': ToolSpec('xytd_cam.modules.service', 'Service', ())}\n",
                    "modules/service": f"def render():\n    from {binding} import QtCore\n",
                })
                self.assertFalse(result.ok)
                self.assertIn(f"service.py:2 导入 {binding}", result.detail)

    def test_runner_follows_registered_services_package_exports_and_unknown_conditions(self):
        result = self._runner_sources(**{
            "contracts/tools": (
                "alias = ToolSpec(module='xytd_cam.modules.second', class_name='Second', actions=())\n"
                "TOOL_SPECS = {**{name: ToolSpec('xytd_cam.modules.service', 'Service', ()) for name in ids},\n"
                "              'two': alias}\n"
            ),
            "modules/service": "from ..core.helpers import value as alias\n",
            "modules/second": "if enabled:\n    from PyQt5 import QtCore\n",
            "core/helpers/__init__": "from .factory import value\n",
            "core/helpers/factory": "def value():\n    from ...ui.tools import gold_area_window as gold\n",
        })
        self.assertFalse(result.ok)
        for part in ("service.py:1", "__init__.py:1", "factory.py:2", "gold_area_window", "second.py:2", "PyQt5"):
            self.assertIn(part, result.detail)

    def test_runner_scans_package_initializers_and_production_branches_only(self):
        sources = {
            "contracts/tools": (
                "import typing as t\nfrom typing import TYPE_CHECKING as hints\n"
                "if hints:\n    from PyQt5 import QtGui\n"
                "if t.TYPE_CHECKING:\n    from ..ui.dock import dock_window\n"
                "if t.TYPE_CHECKING and enabled:\n    import PyQt5\n"
                "if __name__ == '__main__' and ('--preview' in argv or preview):\n    from ..ui.previews import preview\n"
                "if __name__ == '__main__':\n    from ..ui.previews import preview\n"
                "else:\n    from . import artwork\n"
                "def load():\n    from ..core import helper\n"
            ),
            "contracts/artwork": "",
            "core/helper": "from ..contracts import LayerMeta\n",
            "ui/previews/preview": "import PyQt5\n",
        }
        result = self._runner_sources(**sources)
        self.assertTrue(result.ok, result.detail)
        for name, body in (
            ("contracts/__init__", "import PyQt5\n"),
            ("core/helper", "from typing import TYPE_CHECKING\nif TYPE_CHECKING or enabled:\n    import PyQt5\n"),
            ("core/helper", "if __name__ == '__main__' or enabled:\n    import PyQt5\n"),
            ("contracts/artwork", "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    pass\nelse:\n    import PyQt5\n"),
            ("app_runner", "if __name__ == '__main__':\n    import PyQt5\n"),
        ):
            with self.subTest(name=name):
                result = self._runner_sources(**(sources | {name: body}))
                self.assertFalse(result.ok)
                self.assertIn("PyQt5", result.detail)

    def test_rpc_contracts_sync_passes_on_real_repo(self):
        result = check_rpc_contracts_sync(ROOT)
        self.assertEqual(result.name, "rpc_contracts_sync")
        self.assertTrue(result.ok, result.detail)

    def test_rpc_contracts_sync_reports_registry_proxy_and_service_drift(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            package = root / "src" / "xytd_cam"
            (package / "core").mkdir(parents=True)
            (package / "contracts").mkdir()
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
            (package / "contracts" / "__init__.py").write_text(dedent("""\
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
        with temp_dir() as tmp:
            root = Path(tmp)
            path = root / "src/xytd_cam/modules/origin/geometry.py"
            path.parent.mkdir(parents=True)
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

    def test_shared_profile_and_line_reader_keep_e105_protocol_checks(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            package = root / "src/xytd_cam/modules"
            package.mkdir(parents=True)
            for name in (
                "origin/common.py", "origin/geometry.py", "origin/translation.py", "origin/operations.py",
                "origin/pads.py", "line_check/analysis.py", "line_check/service.py", "line_check/actions.py",
            ):
                with self.subTest(name=name):
                    path = package / name
                    path.parent.mkdir(exist_ok=True)
                    path.write_text(
                        'client.checked_com("profile_to_rout", layer=name, width=1, bogus=True)\n'
                        'client.com("compare_layers", tol=0)\n', encoding="utf-8")
                    result = check_code_guardrails(root)
                    self.assertFalse(result.ok)
                    self.assertIn(f"{name}:1 E105 COM profile_to_rout 未知或未展开字段 bogus", result.detail)
                    self.assertIn(f"{name}:2 原稿铜面比较必须使用 E105 最小容差 0.03 mil", result.detail)
                    path.write_text('client.checked_com("profile_to_rout", layer=name, width=1)\n', encoding="utf-8")
                    self.assertTrue(check_code_guardrails(root).ok)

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
        with temp_dir() as tmp:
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
        with temp_dir() as tmp:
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
        with temp_dir() as tmp:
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
        with temp_dir() as tmp:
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
