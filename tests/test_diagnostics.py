"""故障诊断中心离线回归，所有记录和压缩包只写临时目录。"""

import json
import logging
import os
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

from xytd_cam import app_dock, app_runner
from xytd_cam.core import diagnostics as diag
from xytd_cam.core.diagnostic_trace import observe_task
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.genesis_session import ResolvedContext
from xytd_cam.core.genesis_session import GenesisInstance
from xytd_cam.core.logging_utils import setup_logging
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, create_rpc_service
from xytd_cam.core.rpc_codec import encode_response
from xytd_cam.ui.widgets.base_dialog import BaseToolDialog, build_error_dialog
from xytd_cam.contracts import MakeDwgContext, MakeDwgRequest, MakeDwgResult, SmtBom
from xytd_cam.ui.widgets.diagnostic_center import new_task
from xytd_cam.ui.widgets.diagnostic_center import DiagnosticCenter
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir


class DiagnosticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(temp_dir())).resolve()
        stack.enter_context(patch.dict(os.environ, {"XYTD_LOG_DIR": str(self.root), "USERNAME": "private_user",
                                                   "XYTD_DEV_SRC": "", "XYTD_THEME_PREFS_PATH": str(self.root / "prefs")}))
        logger = logging.getLogger("xytd_cam")
        stack.enter_context(patch.object(logger, "handlers", []))
        stack.enter_context(patch.object(logger, "level", logging.NOTSET))
        setup_logging()
        self.gateway = Mock()
        self.gateway.exe = Path("D:/private_install/misc/gateway.exe")
        self.bridge = GenesisRpcBridge(self.gateway, lambda: self.root / "runner.exe", self.root / "rpc")

    def _drawing_service(self, request):
        job, step = request.job, request.step
        instance = GenesisInstance("1@HOST", 1, "get.exe", 42, 1)
        live = ResolvedContext(instance, (job,), ((job, (step,)),), job, step, None, "single_step")
        self.enterContext(patch("xytd_cam.core.job_scope.resolve_context", return_value=live))
        service = create_rpc_service("makedwg", self.bridge)

        def load(script, params, timeout, *, session_id, can_dispatch):
            self.assertEqual(session_id, instance.session)
            self.assertTrue(can_dispatch())
            Path(params.split()[-1]).write_text(encode_response(True, MakeDwgContext(job, step)), encoding="utf-8")
            return 0, ""

        with patch.object(self.gateway, "run_script", side_effect=load):
            service.load_context()
        return service

    def test_runner_failure_links_only_matching_request_and_excludes_raw_data(self):
        transport = Mock()
        transport.recv_line.side_effect = ["17", "secret_reply"]
        client = GenesisClient(transport)
        request = MakeDwgRequest("private_job", "pcs", ("gko",), col_gap_mm=3.2,
                                 bom=SmtBom((("secret_bom",),)))

        def broken(_request):
            self.assertEqual(client._runner_job.context(), (request.job, request.step))
            client.com("get_units", layer="secret_command_arg")
            raise ValueError("private_job/pcs private_user 读取异常 C:/客户/secret_design.gbr")

        service = self._drawing_service(request)

        def exchange(script, params, timeout, *, session_id, can_dispatch):
            self.assertEqual(session_id, "1@HOST")
            self.assertTrue(can_dispatch())
            req, res = map(Path, params.split()[-2:])
            spec = app_runner.TOOL_SPECS["makedwg"]
            with patch.object(app_runner, "GenesisClient", return_value=client), \
                    patch("xytd_cam.core.job_scope.runner_jobs", return_value=(request.job,)), \
                    patch.object(client, "list_steps", return_value=(request.step,)), \
                    patch.object(client, "open_step"), \
                    patch(f"{spec.module}.{spec.class_name}") as factory:
                factory.return_value.run.side_effect = broken
                self.assertEqual(app_runner._run_rpc(req, res), 0)
            logging.getLogger("xytd_cam.rpc_trace").info('request=99_12345678 {"stack":["unrelated"]}')
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        task = new_task()
        with observe_task(task):
            try:
                service.run(request)
            except RpcError as exc:
                report = diag.record(task, "生成失败", str(exc), exc)
            else:
                self.fail("应返回执行器异常")
        self.assertTrue(report["saved"])
        self.assertEqual(len(diag.history()), 1)
        self.assertEqual(list((self.root / "rpc").iterdir()), [])
        path = self.root / "模拟诊断.zip"
        diag.export_report(diag.load_report(report["id"]), path)
        with ZipFile(path) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(set(archive.namelist()), {
                "故障摘要.txt", "运行环境.json", "操作记录.json", "异常堆栈.txt",
                "Genesis通信.log", "应用日志.log", "Genesis原生日志.log", "现场快照.json",
            })
            contents = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
        for secret in ("secret_", "private_", "unrelated", "客户", str(self.root)):
            self.assertNotIn(secret, "".join(contents.values()))
        call = json.loads(contents["操作记录.json"])["calls"][0]
        self.assertEqual(call["parameters"]["col_gap_mm"], 3.2)
        self.assertEqual(call["parameters"]["selected_layers"], ["gko"])
        self.assertEqual(call["gateway"], 0)
        self.assertIn(call["request"], contents["应用日志.log"])
        self.assertIn("get_units status=17", contents["Genesis通信.log"])
        self.assertIn("broken", contents["异常堆栈.txt"])
        self.assertIn("ValueError", contents["异常堆栈.txt"])
        self.assertIn("RpcError", contents["异常堆栈.txt"])
        self.assertIn("读取异常", contents["故障摘要.txt"])
        before = path.read_bytes()
        with self.assertRaises(FileExistsError):
            diag.export_report(report, path)
        self.assertEqual(path.read_bytes(), before)

    def test_drl_failure_exports_only_matching_raw_pair_with_redaction(self):
        from xytd_cam.core.diagnostic_trace import runner_trace, runner_details
        from xytd_cam.modules.drl.verify import _log_feature

        mm = "  #49 #L 1 2 3 4 r501.88 P 2 ;.comment=" + "原" * 230 + " private_job  "
        inch = "#49 #L .1 .2 .3 .4 r19.759 P 2 ;.comment=private_user"
        call = dict(tool="output_drl", action="run", request="123_abc0def0")
        with runner_trace(Path("req_123_abc0def0.json")):
            _log_feature("f01_", 49, mm, inch, "字段错误")
            _log_feature("f01_", 50, "unrelated", None, "其他")
        with runner_trace(Path("req_124_abc0def0.json")):
            _log_feature("f02_", 2, "unrelated", None, "其他")
        self.assertNotIn("drl_feature", runner_details(dict(call, tool="makedwg")))
        task = dict(tool="导出钻带", calls=[call], context=dict(job="private_job"))
        report = diag.record(task, "导出失败", "FEATURES 第 49 行")
        saved = diag.load_report(report["id"])
        self.assertEqual(saved["drl_feature"], ["f01_ FEATURES 第 49 行", "mm=" + mm, "inch=" + inch])
        path = self.root / "drl.zip"
        diag.export_report(saved, path)
        with ZipFile(path) as archive:
            self.assertEqual(len(archive.namelist()), 8)
            text = archive.read("应用日志.log").decode("utf-8")
        self.assertIn("f01_ FEATURES 第 49 行", text)
        self.assertIn("mm=" + mm.replace("private_job", "[隐藏]"), text)
        self.assertIn("inch=" + inch.replace("private_user", "[隐藏]"), text)
        self.assertNotIn("unrelated", text)
        self.assertNotIn("private_", text)

    def test_drl_failure_exports_full_nc_table_with_fixed_8_entries(self):
        import logging
        from xytd_cam.core.diagnostic_trace import runner_trace, runner_details

        table = (
            "set ncrepTOOL        = ('1' '2' '3')\n"
            "set ncrepSIZE        = ('201' '399.85' '400.63')\n"
            "set ncrepSHAPE       = ('hole' 'hole' 'hole')\n"
            "set ncrepTYPE        = ('Plate' 'Nplate' 'Nplate')\n"
            "set ncrepHITS        = ('16' '137' '40')\n"
        )
        call = dict(tool="output_drl", action="run", request="126_abc0def0")
        with runner_trace(Path("req_126_abc0def0.json")):
            logging.getLogger("xytd_cam.modules.drl.service").error(
                "钻带核验失败 private_job F01_.DRL NC刀表=%s",
                table,
                extra={"drl_nc_table": ("private_job F01_.DRL", table)},
            )
        self.assertNotIn("drl_nc_table", runner_details(dict(call, tool="makedwg")))
        details = runner_details(call)
        self.assertIn("drl_nc_table", details)
        task = dict(tool="导出钻带", calls=[call], context=dict(job="private_job"))
        report = diag.record(task, "导出失败", "400.64 µm 无对应的 NC 刀径与孔型")
        saved = diag.load_report(report["id"])
        self.assertIn("drl_nc_table", saved)
        path = self.root / "drl_nc.zip"
        diag.export_report(saved, path)
        with ZipFile(path) as archive:
            self.assertEqual(len(archive.namelist()), 8)
            text = archive.read("应用日志.log").decode("utf-8")
        self.assertIn("钻带 NC 刀表见日志末尾", text)
        self.assertIn("[隐藏] F01_.DRL NC 刀表", text)
        self.assertIn("set ncrepSIZE        = ('201' '399.85' '400.63')", text)
        self.assertIn("set ncrepHITS        = ('16' '137' '40')", text)
        self.assertNotIn("private_job", text)

    def test_drl_nc_table_sanitizes_newlines_in_name_and_logs_on_runtime_error(self):
        import logging
        from unittest.mock import patch
        from xytd_cam.core.diagnostic_trace import runner_trace, runner_details
        from xytd_cam.modules.drl.registration import DrillRegistration
        from xytd_cam.modules.drl.checks import _DrillEvidence, _validate_drl

        table = "set ncrepTOOL=('1')\nset ncrepSIZE=('201')\n"
        call = dict(tool="output_drl", action="run", request="127_abc0def0")
        with runner_trace(Path("req_127_abc0def0.json")):
            logging.getLogger("xytd_cam.modules.output_drl").error(
                "钻带核验失败", extra={"drl_nc_table": ("job\r\nF01_.DRL", table)},
            )
        details = runner_details(call)
        self.assertIn("drl_nc_table", details)
        self.assertEqual(details["drl_nc_table"][0], "job F01_.DRL NC 刀表")

        drl_path = self.root / "JOBX F01_.DRL"
        drl_path.write_bytes(
            b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.200\r\n"
            b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\nT01\nX10.000Y20.000\nM30\r\n"
        )
        reg = DrillRegistration.from_profile(
            {"gPROF_LIMITSxmin": "0", "gPROF_LIMITSymin": "0",
             "gPROF_LIMITSxmax": "250", "gPROF_LIMITSymax": "300"},
            "1.0000", "1.0000", 0, False,
        )
        ev = _DrillEvidence("JobX", "### Layer - f01_ features data ###\n#P 10 20 r200 P 1 0 N\n",
                            table, None, "", b"")
        call_rt = dict(tool="output_drl", action="run", request="128_abc0def0")
        with runner_trace(Path("req_128_abc0def0.json")):
            with patch("xytd_cam.modules.drl.checks.verify_drl", side_effect=RuntimeError("S&R 子 Step 为空")):
                with self.assertRaisesRegex(RuntimeError, "S&R 子 Step 为空"):
                    _validate_drl(drl_path, reg, "f01_", ev)
        self.assertIn("drl_nc_table", runner_details(call_rt))

    def test_drl_raw_pair_marks_missing_and_truncated_lines(self):
        from xytd_cam.core.diagnostic_trace import runner_trace, runner_details
        from xytd_cam.modules.drl.verify import _log_feature

        with runner_trace(Path("req_125_abc0def0.json")):
            _log_feature("f01_", 22, "x" * 5000, None, "字段错误")
        pair = runner_details(dict(tool="output_drl", action="run", request="125_abc0def0"))["drl_feature"]
        self.assertIn("已截断（原长 5000）", pair[1])
        self.assertEqual(pair[2], "inch=<无对应行>")

    def test_negative_receipt_and_unconfirmed_write_have_distinct_reports(self):
        request = MakeDwgRequest("board_498", "pcs", ("gko",))
        service = self._drawing_service(request)

        def exchange(script, params, timeout, *, session_id, can_dispatch):
            self.assertEqual(session_id, "1@HOST")
            self.assertTrue(can_dispatch())
            _, res = map(Path, params.split()[-2:])
            result = MakeDwgResult(False, message="生成中断", created_layers=("dwg",))
            res.write_text(encode_response(True, result), encoding="utf-8")
            return 0, ""

        self.gateway.run_script.side_effect = exchange
        for _ in range(2):
            task = new_task()
            with observe_task(task):
                result = service.run(request)
            report = diag.record(task, "生成失败", result.message)
        self.assertEqual(report["repeats"], 2)
        self.assertEqual(report["calls"][0]["outcome"]["created_layers_count"], 1)
        self.gateway.run_script.side_effect = None
        self.gateway.run_script.return_value = 17, "unrelated"
        task = new_task()
        with observe_task(task), self.assertRaises(RpcError) as error:
            service.run(request)
        report = diag.record(task, "生成失败", str(error.exception), error.exception)
        self.assertEqual(report["category"], "严重故障")
        self.assertEqual(report["calls"][0]["gateway"], 17)
        self.assertEqual(report["commands"], [])
        self.assertEqual(self.gateway.run_script.call_count, 3)
        self.assertEqual(len(diag.history()), 2)

    def test_unhandled_exception_and_redaction_of_embedded_values(self):
        import sys
        import threading

        with patch.object(sys, "excepthook"), patch.object(threading, "excepthook"), \
                patch.object(app_dock, "show_error_dialog") as popup:
            app_dock._install_excepthook()
            try:
                raise RuntimeError('job=secret_board，"token":"secret_token"，路径 \\\\server\\share\\secret_dir')
            except RuntimeError:
                sys.excepthook(*sys.exc_info())
            report = popup.call_args.kwargs["report"]
        self.assertEqual(report["category"], "严重故障")
        self.assertIn("RuntimeError", report["stack"])
        target = self.root / "error.zip"
        diag.export_report(report, target)
        with ZipFile(target) as archive:
            for filename in archive.namelist():
                self.assertNotIn(b"secret_", archive.read(filename))

    def test_dedup_expiry_capacity_and_other_files_preserved(self):
        unrelated = self.root / "user.zip"
        unrelated.write_bytes(b"mine")
        first = diag.record(new_task(), "执行失败", "错误")
        second = diag.record(new_task(), "执行失败", "错误")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(diag.history()[0]["repeats"], 2)
        with patch.object(diag, "_MAX_BYTES", 128 * 1024):
            for n in range(18):
                item = diag.record(new_task(), "执行失败", "错" * 4000 + str(n))
                self.assertTrue(item["saved"])
            self.assertLessEqual((self.root / "xytd_faults.sqlite3").stat().st_size, 128 * 1024)
            self.assertLess(len(diag.history()), 18)
            self.assertEqual(diag.history()[0]["id"], item["id"])
        with patch.object(time, "time", return_value=time.time() + 31 * 86400):
            diag.prune_history()
        self.assertFalse(diag.history())
        self.assertEqual(unrelated.read_bytes(), b"mine")
        self.assertTrue(list(self.root.glob("xytd_cam_*.log")))

    def test_background_banner_popup_and_silent_success(self):
        tool = BaseToolDialog("测试", version="V1.2")
        self.addCleanup(tool.close)
        tool.run_async(lambda: MakeDwgResult(True))
        self.assertTrue(tool.wait_for_idle())
        self.assertIsNone(diag.record(new_task(), "未选择图层", "请选择"))
        self.assertEqual(diag.history(), [])
        tool.run_async(lambda: (MakeDwgResult(False, message="可能已写入"), None))
        self.assertTrue(tool.wait_for_idle())
        self.assertEqual(diag.history()[0]["category"], "严重故障")
        tool.run_async(lambda: 1 / 0, on_error=lambda e: tool.setWindowTitle("测试 V1.2"))
        self.assertTrue(tool.wait_for_idle())
        self.assertIn("ZeroDivisionError", diag.load_report(diag.history()[0]["id"])["stack"])

        seen = []
        with patch("xytd_cam.ui.widgets.base_dialog._ErrorDialog.exec_", lambda box: seen.append(box.report)):
            tool.run_async(lambda: 1 / 0, on_error=lambda exc: tool.show_error("计算失败", str(exc)))
            self.assertTrue(tool.wait_for_idle())
        self.assertEqual(len(diag.history()), 3)
        self.assertEqual(seen[0]["repeats"], 1)
        self.assertIn("ZeroDivisionError", seen[0]["stack"])
        self.assertEqual(seen[0]["environment"]["工具版本"], "V1.2")

    def test_unwritable_directory_can_still_export_and_copy(self):
        with patch.object(diag, "_save", side_effect=PermissionError):
            report = diag.record(new_task(), "失败", "内容")
        self.assertFalse(report["saved"])
        box = build_error_dialog(None, "失败", "内容", report)
        self.addCleanup(box.close)
        box.show()
        self.app.processEvents()
        self.assertIn("未保存", box.note.text())
        self.assertTrue(box.btn_export.isVisible())
        box.btn_copy.click()
        self.assertEqual(self.app.clipboard().text(), "失败\n内容")
        with patch("xytd_cam.ui.widgets.diagnostic_center.QFileDialog.getSaveFileName",
                   side_effect=[("", ""), (str(self.root / "导出"), "")]):
            box.btn_export.click()
            self.assertIn("未保存", box.note.text())
            box.btn_export.click()
        self.assertTrue(box.isVisible())
        self.assertTrue((self.root / "导出.zip").is_file())

    def test_dock_failure_history_search_and_export_at_min_width(self):
        dock = DockWindow(_PreviewDockService(), preview_mode=True)
        self.addCleanup(dock.close)
        tool = dock._tools_by_id["makedwg"]
        with patch.object(dock._service, "create_tool_service", side_effect=RuntimeError("加载模拟失败")):
            dock._on_click_tool(tool)
            self.assertTrue(dock.wait_for_launches())
        row = diag.history()[0]
        self.assertEqual(row["tool"], tool.name)
        self.assertIn(row["id"], dock.feedback_label.text())
        self.assertIn("RuntimeError", diag.load_report(row["id"])["stack"])
        diag.record(new_task(), "启动异常", "模拟", critical=True)
        center = DiagnosticCenter()
        self.addCleanup(center.close)
        center.show()
        center.resize(center.minimumWidth(), center.minimumHeight())
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, manager.current_theme, persist=False)
        for theme in (THEME_DARK, THEME_LIGHT):
            manager.apply_theme(theme, persist=False)
            self.app.processEvents()
            self.assertEqual(center.records.count(), 2)
            self.assertLessEqual(center.minimumSizeHint().width(), center.minimumWidth())
            self.assertGreaterEqual(center.records.visualItemRect(center.records.item(0)).height(), 32)
            self.assertGreaterEqual(center.btn_ok.width(), center.btn_ok.sizeHint().width())
        center.tool_filter.setCurrentText(tool.name)
        self.assertEqual(center.records.count(), 1)
        center.category.setCurrentText("严重故障")
        self.assertFalse(center.btn_ok.isEnabled())
        center.category.setCurrentIndex(0)
        center.search.setText(row["id"].lower())
        self.assertIn(row["id"], center.detail.toPlainText())
        with patch("xytd_cam.ui.widgets.diagnostic_center.QFileDialog.getSaveFileName",
                   return_value=(str(self.root / "包.zip"), "")):
            center.btn_ok.click()
        self.assertTrue((self.root / "包.zip").is_file())
        self.assertTrue(center.isVisible())

    def test_diagnostic_center_header_shortcuts_and_aligned_columns(self):
        from PyQt5.QtGui import QKeySequence
        from PyQt5.QtWidgets import QShortcut
        from xytd_cam.ui.widgets.dialog_layout import _HeaderCard
        from xytd_cam.ui.widgets.diagnostic_center import _ROW_DATA_ROLE, _RecordRowDelegate

        diag.record(new_task(), "对齐检验", "列对齐测试", critical=True)
        center = DiagnosticCenter()
        self.addCleanup(center.close)
        self.assertIsInstance(center._header_card, _HeaderCard)
        self.assertIsInstance(center.records.itemDelegate(), _RecordRowDelegate)
        keys = {sc.key().toString() for sc in center.findChildren(QShortcut)}
        self.assertIn(QKeySequence("Esc").toString(), keys)
        self.assertIn(QKeySequence("Ctrl+Return").toString(), keys)
        self.assertIn(QKeySequence("Ctrl+Enter").toString(), keys)
        payload = center.records.item(0).data(_ROW_DATA_ROLE)
        self.assertEqual(len(payload), 5)
        self.assertEqual(payload[2], "严重故障")
        self.assertEqual(payload[4], "对齐检验")
        center.show()
        self.app.processEvents()
        self.assertFalse(center.records.grab().isNull())
        center.search.setFocus()
        center.search.setText("对齐")
        center._handle_escape(center._on_cancel)
        self.assertEqual(center.search.text(), "")
        self.assertTrue(center.isVisible())

    def test_genesis_log_delta_hook_fingerprint_com_brief_and_legacy_compat(self):
        from xytd_cam.core.diagnostic_trace import note_exception, note_machine, note_stage, runner_trace

        groot = self.root / "genesis"
        for rel, body in (
            ("sys/hooks/ncd/config/machines/lt_excellon", b"machine_cfg=1\n"),
            ("sys/hooks/ncd/set_table", b"#!/bin/csh\necho ok\n"),
            ("sys/hooks/ncd/out_file", b"#!/bin/csh\necho out\n"),
            ("AutoCAM.LT/ncd_set_table.LT.exe", b"MZ_SET"),
        ):
            target = groot / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        glog_dir = self.root / "gtmp"
        glog_dir.mkdir()
        glog_file = glog_dir / "log-genflex186a1.9999.20261225.1430"
        glog_file.write_text(
            "GFX Version 03.05(187654)(05)\nOLD_LINE unrelated_old_job\n", encoding="utf-8",
        )
        transport = Mock()
        transport.recv_line.side_effect = ["0", "", "0", "", "0", "", "10004", ""]
        registration = ("xscale=1.01001,yorigin=0,yoff=0,yscale_o=0,xorigin=0,xoff=0,"
                        "yscale=1.02003,version=1,mirror=yes,angle=90,xscale_o=0")
        client = GenesisClient(transport)
        with patch.dict(os.environ, {"GENESIS_DIR": str(groot), "XYTD_GENESIS_LOG_DIR": str(glog_dir)}):
            with runner_trace(Path("req_201_deadbeef.json")) as trace:
                note_machine("lt_excellon")
                note_stage("ncd_cre_drill", current_layer="f02", feature_counts={"pads": 12, "lines": 2, "texts": 1})
                client.com("info", units="mm", args=" -t layer -e private_job/pnl/f02_ -d FEATURES -o break_sr")
                client.com("ncd_set_machine", thickness=0, machine="lt_excellon", secret_note="secret_val")
                values = dict(field.split("=") for field in registration.split(","))
                self.assertEqual(client.com("ncd_register", **values), ("0", ""))
                transport.send_line.assert_called_with("@%#%@COM ncd_register," + registration)
                client.com("ncd_cre_drill")
                with glog_file.open("a", encoding="utf-8") as handle:
                    handle.write("sed: Command not found\nERROR Status raised 10004 in C:/secret_dir/private_job\n")
                try:
                    raise RuntimeError("Genesis 命令 ncd_cre_drill 失败，状态码 10004：")
                except RuntimeError as exc:
                    note_exception(exc)
                    logging.getLogger("xytd_cam.modules.output_drl").error("钻带导出失败：ncd_cre_drill 10004")
                trace.failed = True
        call = dict(tool="output_drl", action="run", request="201_deadbeef", gateway=0, ms=2486.0)
        task = dict(tool="导出钻带", version="V3.29", module_version="V1.21", calls=[call],
                    context=dict(job="private_job", step="pnl"))
        report = diag.record(task, "导出失败", "Genesis 命令 ncd_cre_drill 失败，状态码 10004：")
        saved = diag.load_report(report["id"])
        preview = diag.detail_summary(saved)
        self.assertIn("【诊断关键摘录】", preview)
        self.assertIn("ncd_cre_drill", preview)
        self.assertIn("sed: Command not found", preview)
        self.assertIn("4/5 项就绪", preview)
        self.assertNotIn("private_job", preview)
        self.assertNotIn("secret_", preview)
        out = self.root / "enhanced.zip"
        diag.export_report(saved, out)
        with ZipFile(out) as archive:
            files = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
        self.assertEqual(len(files), 8)
        self.assertIn("info[-t layer -d FEATURES -o break_sr units=mm]", files["Genesis通信.log"])
        self.assertIn("ncd_set_machine[thickness=0,machine=lt_excellon]", files["Genesis通信.log"])
        self.assertIn(f"ncd_register[{registration}] status=0 ", files["Genesis通信.log"])
        self.assertNotIn("secret_", "".join(files.values()))
        self.assertNotIn("private_job", "".join(files.values()))
        self.assertNotIn("unrelated_old_job", files["Genesis原生日志.log"])
        self.assertIn("sed: Command not found", files["Genesis原生日志.log"])
        self.assertIn("RuntimeError", files["异常堆栈.txt"])
        self.assertIn("钻带导出失败", files["应用日志.log"])
        snap = json.loads(files["现场快照.json"])
        self.assertEqual(snap["stage_snapshot"]["stage"], "ncd_cre_drill")
        self.assertEqual(snap["stage_snapshot"]["feature_counts"]["pads"], 12)
        self.assertTrue(snap["drl_hooks"]["files"]["sys/hooks/ncd/set_table"]["exists"])
        self.assertEqual(len(snap["drl_hooks"]["files"]["sys/hooks/ncd/set_table"]["sha256_12"]), 12)
        self.assertFalse(snap["drl_hooks"]["files"]["AutoCAM.LT/ncd_out_file.LT.exe"]["exists"])
        env = json.loads(files["运行环境.json"])
        self.assertIn("03.05(187654)", env["Genesis 版本"])
        # 旧记录兼容：缺少 genesis_log 与 snapshot 字段时预览仍自动高亮异常 COM，纯旧记录平滑回退
        legacy = {k: v for k, v in saved.items() if k not in ("genesis_log", "snapshot")}
        self.assertIn("ncd_cre_drill status=10004", diag.detail_summary(legacy))
        plain_legacy = dict(legacy, commands=[])
        self.assertEqual(diag.detail_summary(plain_legacy), diag.summary(plain_legacy))
        legacy_zip = self.root / "legacy.zip"
        diag.export_report(legacy, legacy_zip)
        with ZipFile(legacy_zip) as archive:
            self.assertEqual(len(archive.namelist()), 8)
            self.assertIn("未采集到", archive.read("Genesis原生日志.log").decode("utf-8"))
            self.assertEqual(json.loads(archive.read("现场快照.json").decode("utf-8")), {})
        center = DiagnosticCenter()
        self.addCleanup(center.close)
        self.assertIn("【诊断关键摘录】", center.detail.toPlainText())
        self.assertIn("sed: Command not found", center.detail.toPlainText())
