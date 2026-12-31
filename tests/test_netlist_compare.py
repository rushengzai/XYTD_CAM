from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.contracts import (
    NetlistCompareContext, NetlistCompareReport, NetlistCompareRequest, NetlistCompareResult,
    NetlistMismatchGroup,
)
from xytd_cam.modules.netlist_compare import NetlistCompareService, parse_netlist_compare_report
from tests.temp_paths import temp_dir

from tests.fakes import isolate_step_naming
from tests.gerber_netlist_cases import BROKEN_REPORT, CLEAN_REPORT, SHORTED_REPORT


class _FakeClient:
    def __init__(self, steps=("orig", "edit"), report=CLEAN_REPORT.encode("utf-8"), fail_command=""):
        self.steps = steps
        self.report = report
        self.fail_command = fail_command
        self.calls = []
        self.resolve_calls = []

    def resolve_context(self, job=None, step=None, *, error_message=""):
        self.resolve_calls.append((job, step, error_message))
        return job or "JobX", step or "edit"

    def list_steps(self, job):
        return self.steps

    def checked_com(self, command, **params):
        self.calls.append((command, params))
        if command == self.fail_command:
            raise RuntimeError(f"{command} 失败")
        if command == "netlist_save_compare_results":
            if self.report is not None:
                Path(params["out_file"]).write_bytes(self.report)
        return ""


class NetlistCompareServiceTests(unittest.TestCase):
    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.enterContext(mock.patch("tempfile.tempdir", scratch.name))

    def _expected_compare(self, *, show_page):
        netlists = dict(job1="JobX", step1="orig", type1="ref", job2="JobX", step2="edit", type2="ref")
        calls = []
        if show_page:
            calls.append(("netlist_page_open", {"set": "check", **netlists}))
        calls.append(("netlist_recalc", dict(job="JobX", step="orig", type="cur", display="top", layer_list="")))
        calls.append(("netlist_ref_update", dict(job="JobX", source="cur", step="orig", radius="0", reduce="yes")))
        calls.append(("netlist_recalc", dict(job="JobX", step="edit", type="cur", display="bottom", layer_list="")))
        calls.append(("netlist_ref_update", dict(job="JobX", source="cur", step="edit", radius="0", reduce="yes")))
        calls.append(("netlist_recalc", dict(job="JobX", step="orig", type="ref", display="top", layer_list="")))
        calls.append(("netlist_recalc", dict(job="JobX", step="edit", type="ref", display="bottom", layer_list="")))
        calls.append(("netlist_compare", dict(
            **netlists, display="yes" if show_page else "no",
            filter_ignore_net_names="no", filter_cad_problem="no", filter_nfp="no", filter_attr_diff="no",
            filter_extra_on_pad="no", filter_backdrill="no",
        )))
        return calls

    def test_load_context_returns_job_active_step_and_steps(self):
        client = _FakeClient(steps=("orig", "edit", "pnl"))
        context = NetlistCompareService(client, "JobX").load_context()
        self.assertEqual(context, NetlistCompareContext("JobX", "edit", ("orig", "edit", "pnl")))
        self.assertEqual(client.resolve_calls, [("JobX", None, "未提供有效的网络对比工单和 Step。")])

    def test_clean_compare_runs_silent_recipe_without_opening_page(self):
        client = _FakeClient()
        result = NetlistCompareService(client).run(NetlistCompareRequest("JobX", "orig", "edit"))
        self.assertTrue(result.ok)
        self.assertEqual((result.ref_step, result.target_step), ("orig", "edit"))
        self.assertIsNotNone(result.report)
        self.assertEqual((result.report.short_count, result.report.broken_count), (0, 0))
        self.assertFalse(result.report.genesis_page_opened)
        self.assertIn("通过", result.message)
        expected = self._expected_compare(show_page=False)
        self.assertEqual([name for name, _ in client.calls[:len(expected)]], [name for name, _ in expected])
        self.assertEqual(client.calls[:len(expected)], expected)
        self.assertEqual(client.calls[len(expected)][0], "netlist_save_compare_results")
        out_file = client.calls[len(expected)][1]["out_file"]
        self.assertTrue(out_file.isascii())
        self.assertNotIn(",", out_file)
        self.assertEqual(client.calls[-1][1], {"out_file": out_file, "output": "file"})
        self.assertFalse(Path(out_file).parent.exists())
        self.assertEqual(len(client.calls), len(expected) + 1)

    def test_defects_reopen_page_and_report_counts(self):
        client = _FakeClient(report=SHORTED_REPORT.encode("gbk"))
        result = NetlistCompareService(client).run(NetlistCompareRequest("JobX", "orig", "edit"))
        self.assertTrue(result.ok)
        report = result.report
        self.assertEqual((report.short_count, report.broken_count), (3, 0))
        self.assertTrue(report.genesis_page_opened)
        self.assertEqual(report.mismatches, (
            NetlistMismatchGroup("short", ("NET00000", "NET00004"), ("NET00000",)),
            NetlistMismatchGroup("short", ("NET00002", "NET00005"), ("NET00001",)),
            NetlistMismatchGroup("short", ("NET00001", "NET00003"), ("NET00002",)),
        ))
        self.assertIn("短路 3 处", result.message)
        self.assertIn("已在 Genesis", result.message)
        silent = self._expected_compare(show_page=False)
        page_calls = self._expected_compare(show_page=True)
        self.assertEqual(client.calls[:len(silent)], silent)
        self.assertEqual(client.calls[len(silent)][0], "netlist_save_compare_results")
        self.assertEqual(client.calls[len(silent) + 1:], page_calls)
        self.assertEqual(client.calls[len(silent) + 1][0], "netlist_page_open")

    def test_page_open_failure_keeps_defect_report(self):
        client = _FakeClient(report=SHORTED_REPORT.encode("utf-8"), fail_command="netlist_page_open")
        with self.assertLogs("xytd_cam.modules.netlist_compare", "WARNING"):
            result = NetlistCompareService(client).run(NetlistCompareRequest("JobX", "orig", "edit"))
        self.assertTrue(result.ok)
        self.assertEqual(result.report.short_count, 3)
        self.assertFalse(result.report.genesis_page_opened)
        self.assertIn("未能自动打开", result.message)

    def test_rejects_empty_same_or_missing_steps(self):
        client = _FakeClient(steps=("orig", "edit"))
        service = NetlistCompareService(client)
        for request, expected in (
            (NetlistCompareRequest("", "orig", "edit"), "请先指定"),
            (NetlistCompareRequest("JobX", " ", "edit"), "请先指定"),
            (NetlistCompareRequest("JobX", "ORIG", "orig"), "不能相同"),
            (NetlistCompareRequest("JobX", "orig", "setup"), "不存在目标 Step"),
            (NetlistCompareRequest("JobX", "first", "edit"), "不存在参考 Step"),
        ):
            with self.subTest(request=request):
                result = service.run(request)
                self.assertFalse(result.ok)
                self.assertIn(expected, result.message)
                self.assertIsNone(result.report)
        self.assertEqual(client.calls, [])

    def test_step_names_use_canonical_case(self):
        client = _FakeClient(steps=("ORIG", "Edit"))
        result = NetlistCompareService(client).run(NetlistCompareRequest("JobX", "orig", "EDIT"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.ref_step, result.target_step), ("ORIG", "Edit"))
        self.assertEqual(client.calls[0][1]["job"], "JobX")
        self.assertEqual(client.calls[0][1]["step"], "ORIG")
        self.assertEqual(client.calls[1][1]["step"], "ORIG")
        self.assertEqual(client.calls[2][1]["step"], "Edit")
        self.assertEqual(client.calls[3][1]["step"], "Edit")

    def test_command_and_report_failures_return_error(self):
        failed = NetlistCompareService(_FakeClient(fail_command="netlist_recalc"))
        result = failed.run(NetlistCompareRequest("JobX", "orig", "edit"))
        self.assertFalse(result.ok)
        self.assertIn("网络对比失败", result.message)
        self.assertIn("netlist_recalc 失败", result.message)

        malformed = NetlistCompareService(_FakeClient(report=b"not a netlist report"))
        result = malformed.run(NetlistCompareRequest("JobX", "orig", "edit"))
        self.assertFalse(result.ok)
        self.assertIn("网络对比失败", result.message)

    def test_report_decoding_and_broken_continuation(self):
        for encoding, trailer in (("utf-8-sig", "开路"), ("gbk", "结果"), ("latin-1", "ÿ")):
            with self.subTest(encoding=encoding):
                text = BROKEN_REPORT + trailer
                client = _FakeClient(report=text.encode(encoding))
                result = NetlistCompareService(client).run(NetlistCompareRequest("JobX"))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.report.raw_summary, text)
                self.assertEqual(result.report.mismatches, (
                    NetlistMismatchGroup("broken", ("NET00010",), ("NET00010", "NET00011")),
                ))

    def test_missing_report_and_command_failures_never_pass(self):
        for command in ("netlist_ref_update", "netlist_compare", "netlist_save_compare_results", ""):
            with self.subTest(command=command):
                client = _FakeClient(report=None, fail_command=command)
                result = NetlistCompareService(client).run(NetlistCompareRequest("JobX"))
                self.assertFalse(result.ok)
                self.assertIsNone(result.report)
                self.assertEqual(client.calls[-1][0], command or "netlist_save_compare_results")

    def test_parse_report_requires_both_totals(self):
        report = parse_netlist_compare_report(CLEAN_REPORT, "orig", "edit")
        self.assertEqual(report, NetlistCompareReport("orig", "edit", raw_summary=CLEAN_REPORT))
        with self.assertRaisesRegex(ValueError, "Broken"):
            parse_netlist_compare_report("Mismatch Type: Shorted\nTotal : 0\n", "orig", "edit")


class NetlistCompareWindowTests(unittest.TestCase):
    def setUp(self):
        from xytd_cam.ui.widgets.window_utils import ensure_qt_app

        isolate_step_naming(self)
        self.app = ensure_qt_app()

    def _window(self, result):
        from xytd_cam.ui.tools.netlist_compare_window import NetlistCompareWindow

        calls = []

        class _Service:
            def load_context(self):
                return NetlistCompareContext("JobX", "edit", ("orig", "edit", "pnl"))

            def run(self, request):
                calls.append(request)
                return result

        window = NetlistCompareWindow(
            _Service(), NetlistCompareContext("JobX", "edit", ("orig", "edit", "pnl")),
        )
        self.addCleanup(window.deleteLater)
        return window, calls

    def test_default_steps_and_pass_result(self):
        report = NetlistCompareReport("orig", "edit")
        window, calls = self._window(NetlistCompareResult(True, "orig", "edit", "网络对比通过：orig ↔ edit，0 短路 / 0 开路。", report))
        self.assertEqual(window.ref_combo.currentText(), "orig")
        self.assertEqual(window.target_combo.currentText(), "edit")
        window._on_compare()
        self.assertTrue(window.wait_for_idle(3000))
        self.assertEqual(calls, [NetlistCompareRequest("JobX", "orig", "edit")])
        self.assertEqual(window.summary_label.text(), "0 短路 · 0 开路")
        self.assertIn("未检出短路与开路", window.detail.toPlainText())
        self.assertEqual(window.feedback_banner.level, "success")
        self.assertTrue(window.btn_copy.isEnabled())

    def test_defect_result_lists_mismatch_groups_and_blocks_same_step(self):
        report = NetlistCompareReport("orig", "edit", 1, 0, (
            NetlistMismatchGroup("short", ("NET1", "NET2"), ("NET3",)),
        ), genesis_page_opened=True)
        result = NetlistCompareResult(True, "orig", "edit", "网络对比完成：短路 1 处，开路 0 处。已在 Genesis 打开 Netlist Compare 高亮视图。", report)
        window, calls = self._window(result)
        window.target_combo.setCurrentText("orig")
        window._on_compare()
        self.assertEqual(calls, [])
        self.assertEqual(window.validation_banner.level, "warn")
        self.assertIn("不能相同", window.validation_banner.label.text())

        window.target_combo.setCurrentText("edit")
        window._on_compare()
        self.assertTrue(window.wait_for_idle(3000))
        self.assertEqual(window.summary_label.text(), "短路 1 处 · 开路 0 处")
        detail = window.detail.toPlainText()
        self.assertIn("短路 #1：orig [NET1, NET2] → edit NET3", detail)
        self.assertIn("已在 Genesis 打开 Netlist Compare 高亮视图", detail)
        self.assertEqual(window.feedback_banner.level, "danger")


    def test_refresh_and_manual_selection_clear_old_result(self):
        report = NetlistCompareReport("orig", "edit")
        window, calls = self._window(NetlistCompareResult(True, "orig", "edit", "通过", report))
        self.assertTrue(window.detail.isReadOnly())
        self.assertFalse(window.btn_copy.isEnabled())
        for refresh in (False, True):
            with self.subTest(refresh=refresh):
                window._on_compare()
                self.assertFalse(window.ref_combo.isEnabled())
                self.assertFalse(window.target_combo.isEnabled())
                self.assertTrue(window.wait_for_idle(3000))
                self.assertTrue(window.btn_copy.isEnabled())
                if refresh:
                    window._on_refresh()
                    self.assertTrue(window.wait_for_idle(3000))
                else:
                    window.target_combo.setCurrentText("pnl")
                self.assertEqual(window.summary_label.text(), "尚未对比")
                self.assertEqual(window.detail.toPlainText(), "")
                self.assertFalse(window.btn_copy.isEnabled())
                self.assertTrue(window.feedback_banner.isHidden())
                self.assertTrue(window.target_combo.isEnabled())
        self.assertEqual(calls, [NetlistCompareRequest("JobX"), NetlistCompareRequest("JobX", "orig", "pnl")])
        self.assertEqual(window.target_combo.currentText(), "edit")

    def test_empty_selection_is_blocked(self):
        window, calls = self._window(None)
        window.ref_combo.setCurrentIndex(-1)
        window._on_compare()
        self.assertEqual(calls, [])
        self.assertEqual(window.validation_banner.level, "warn")
