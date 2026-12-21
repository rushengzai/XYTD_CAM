"""Release policy cases."""

import struct
import tempfile
from pathlib import Path
from textwrap import dedent
from scripts.check_release import check_code_guardrails, check_rpc_contracts_sync


ROOT = Path(__file__).resolve().parents[1]


def make_pe(subsystem: int) -> bytes:
    data = bytearray(0x200)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", data, 0x80 + 4 + 20 + 68, subsystem)
    return bytes(data)


class _ReleasePolicyCases:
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
