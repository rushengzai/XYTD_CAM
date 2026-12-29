"""同批钻带从现场取证、隔离、只读复核到最终交付的边界。"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

if __package__:
    from . import test_output_drl as drl
    from . import test_drl_registration_field as field
else:
    import test_output_drl as drl
    import test_drl_registration_field as field

from xytd_cam.core import drl_review_store as store
from xytd_cam.core.drl_review import (
    check_fractional_origin, list_reviews, load_review, registration_risk, review_directory, review_id,
)
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_instance import GenesisInstance
from xytd_cam.core.genesis_windows import EditorWindows
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.ui.contracts import LayerMeta, OutputDrlContext, OutputDrlRequest, OutputDrlResult
from tests.temp_paths import temp_dir


def _snapshot(folder):
    return {path.name: (path.stat().st_mtime_ns, path.read_bytes()) for path in folder.iterdir()}


class OutputDrlReviewTests(drl.OutputDrlCase):
    def fail_export(self, level, request=None):
        result = self.service.run(request or self.request)
        self.assertFalse(result.ok, result.message)
        self.assertEqual((result.exported_files, result.sorted_paths), ((), ()))
        key = review_id(result.message)
        self.assertIn(key, list_reviews(), result.message)
        report = load_review(key)
        self.assertEqual(report.level, level, report.text)
        self.assertFalse(self.target.exists())
        return key, result.message, report

    def test_collect_all_preflight_rows_and_layers_without_writes(self):
        self.genesis.source_features = "#P 1 2 oval200x300 P 1 45 N\n#L 3 4 5 6 r300 N 2\n"
        self.genesis.source_tools = self.genesis.source_tools.replace("plated plated", "new unknown")
        key, message, report = self.fail_export("review", replace(self.request, layers=("f01", "f02")))
        self.assertIn("未执行删除重孔", message)
        self.assertFalse(self.genesis.drill_events())
        self.assertFalse(list(report.directory.glob("*.bin")))
        for text in (report.text, load_review(key, recheck=True).text):
            for name in ("f01", "f02"):
                self.assertIn(f"图层 {name}", text)
            for issue in ("FEATURES 第 2 行", "FEATURES 第 3 行", "TOOL 第 1 行", "TOOL 第 2 行",
                          "X=1 mm", "Y=2 mm", "终点 X=5 mm", "源刀号 2", "钻径 300 µm", "请核对"):
                self.assertGreaterEqual(text.count(issue), 2, text)
        self.assertEqual(load_review(key, recheck=True).level, "review")

    def test_preflight_disconnect_does_not_query_next_layer_or_clear_job(self):
        with patch.object(self.genesis, "do_info_text", side_effect=EOFError("读回中断")) as query:
            key, message, _ = self.fail_export("review", replace(self.request, layers=("f01", "f02")))
        self.assertIn("读回中断", message)
        self.assertEqual(query.call_count, 1)
        self.assertFalse(self.genesis.drill_events())
        self.assertEqual(load_review(key, recheck=True).level, "review")

    def test_pnl_preflight_dialog_locates_both_unrecognized_pads_without_duplicate_reason(self):
        self.genesis.source_features = "#P 25 4 s500 P 1 0 N\n#P 26 4 s500 P 2 0 N\n"
        _, message, _ = self.fail_export("review")
        self.assertFalse(self.genesis.drill_events())
        for token in ("FEATURES 第 2 行", "X=25 mm", "FEATURES 第 3 行", "X=26 mm", "共发现 2 项"):
            self.assertEqual(message.count(token), 1, message)
        self.assertIn("未执行删除重孔", message)

    def test_summary_preserves_actual_count_above_display_limit(self):
        self.genesis.source_features = "#P 25 4 s500 P 1 0 N\n" * 777
        _, message, report = self.fail_export("review")
        self.assertIn("共发现 777 项", message)
        self.assertIn("同级另有 277 项未展开", report.text)
        self.assertFalse(self.genesis.drill_events())

    def test_lt_registration_conflict_stops_before_dedup_and_is_not_a_proven_defect(self):
        self.genesis.profile.update(gPROF_LIMITSxmax="8", gPROF_LIMITSymax="5")
        request = replace(self.request, x_scale=1.01001, y_scale=1.02003, angle=90, mirror=True)
        key, message, report = self.fail_export("review", request)
        self.assertIn("X=-100.15 Y=-80.08 µm", message)
        self.assertFalse(list(report.directory.glob("*.bin")))
        self.assertIn("不要平移补偿", load_review(key, recheck=True).text)
        self.assertFalse(self.genesis.drill_events())
        self.assertFalse(self.genesis.calls.com.called)
        # 从属的旧展开不能作为本次清孔或核验的依据。
        self.genesis.rotated_steps["pnl"] = "new-source"
        self.genesis.steps.add("new-source")
        self.genesis.calls.reset_mock()
        key2, _, _ = self.fail_export("review", request)
        self.assertNotEqual(key2, key)
        self.assertFalse(self.genesis.calls.do_info_text.called)
        self.assertFalse(self.genesis.drill_events())

    def test_lt_transform_matrix_and_one_micron_boundary(self):
        def risk(a, m, x="1.01001", y="1.02003", width=8, machine="lt_excellon"):
            return registration_risk(field._registration(width, 5, x, y, a, m), machine)

        for angle in (0, 90, 180, 270):
            for mirror in (False, True):
                self.assertEqual(bool(risk(angle, mirror)), (angle, mirror) not in ((0, False), (270, True)))
                self.assertFalse(risk(angle, mirror, "1", "1"))
                self.assertFalse(risk(angle, mirror, machine="other"))
        self.assertIn("Y=80.08", risk(90, True, "0.98999"))
        self.assertFalse(risk(90, False, "1.00001", width=99))
        self.assertTrue(risk(90, False, "1.00001", width=100))
        self.assertFalse(risk(90, False, "1"))
        self.assertFalse(risk(180, True, y="1"))

    def test_pnl_profile_minimum_risk_uses_the_original_origin_and_never_clears_a_hole(self):
        for x, y, delta in (("-0.75", "0.375", "X=750 Y=-375"), ("0.5", "0", "X=-500 Y=0"),
                            ("0", "-0.001", "X=0 Y=1")):
            with self.subTest(x=x, y=y):
                self.genesis.profile.update(gPROF_LIMITSxmin=x, gPROF_LIMITSymin=y)
                self.genesis.sr_steps["pnl"] = ("edit",)
                key, msg, _ = self.fail_export("review", replace(self.request, x_scale=1.01001, y_scale=1.02003))
                self.assertIn("未执行删除重孔", msg)
                self.assertIn(delta + " µm", msg)
                with patch("xytd_cam.core.step_naming.load_step_naming_config", side_effect=AssertionError):
                    self.assertIn(delta + " µm", load_review(key, recheck=True).text)
                self.assertFalse(self.genesis.drill_events())
                self.assertFalse(self.genesis.calls.com.called)

    def test_small_pnl_origin_depends_on_the_rounded_hole_and_both_slot_endpoints(self):
        for x0, changed in (("-0.0002", False), ("-0.00049", True)):
            with self.subTest(minimum=x0):
                reg = field._registration(30, 18, "1", "1", 0, False)
                reg = replace(reg, profile_bounds=(Decimal(x0), *reg.profile_bounds[1:]))
                row = store.ReviewLayer(
                    "f01", "preflight", field._SOURCE + "#L 1 1 2.00002 1 r300 P 1\n",
                    field._SOURCE + "#L 0.0393701 0.0393701 0.0787409 0.0393701 r11.811 P 1\n",
                )
                self.assertFalse(registration_risk(reg, "lt_excellon", panel=True))
                self.assertFalse(registration_risk(reg, "other", panel=True, fractional=True))
                risk = registration_risk(reg, "lt_excellon", fractional=True, panel=True)
                self.assertTrue(risk)
                check_fractional_origin(row, "jobx", reg, risk)
                self.assertEqual(bool(row.findings), changed, row.findings)
                if changed:
                    self.assertIn("按外框左下角试算 X=2001", row.findings[0].message)
                    self.assertIn("终点 X=2.00002", row.findings[0].message)

    def test_lt_mirror_scale_combines_before_truncating_on_the_machine(self):
        # 两次独立 LT 的首孔均为 6999 µm。按涨缩后框正算只有第一组相符。
        for sx, x, inch, differs in (("0.99999", "1.00051", "0.0393902", False),
                                     ("1.00001", "1.0004875", "0.0393893", True)):
            with self.subTest(sx=sx):
                reg = field._registration(8, 5, sx, "1", 0, True)
                row = store.ReviewLayer(
                    "f01", "preflight", field._SOURCE + f"#P {x} 1 r300 P 1 0 N\n",
                    field._SOURCE + f"#P {inch} 0.0393701 r11.811 P 1 0 N\n",
                )
                risk = registration_risk(reg, "lt_excellon", fractional=True)
                self.assertTrue(risk)
                check_fractional_origin(row, "jobx", reg, risk)
                self.assertEqual(bool(row.findings), differs, row.findings)
                if differs:
                    self.assertIn("涨缩后框试算 X=7000", row.findings[0].message)
                    self.assertIn("原框试算 X=6999", row.findings[0].message)

    def test_offline_multiple_discrepancies_preserve_exact_bytes_and_no_live_access(self):
        self.genesis.output = drl._DRL.replace(b"X0.000", b"X0.001").replace(b"X3.000", b"X2.999")
        key, message, report = self.fail_export("error")
        self.assertIn("删除重孔可能已修改工单", message)
        self.assertIn("确认异常", message)
        self.assertIn("钻径 201 µm", message)
        self.assertEqual((report.directory / "0001.drl.bin").read_bytes(), self.genesis.output)
        self.assertFalse(list(report.directory.glob("*.DRL")))
        original = _snapshot(report.directory)
        self.genesis.calls.reset_mock()
        with patch.object(self.service, "run", side_effect=AssertionError("禁止重新导出")):
            repeat = load_review(key, recheck=True)
            self.assertEqual(repeat.level, "error")
            for text in (report.text, repeat.text):
                for detail in ("图层 f01", "T01", "钻径 201 µm", "缺圆孔", "多圆孔", "缺槽孔",
                               "多槽孔", "X=0 Y=1000", "X=1 Y=1000", "X=2999 Y=2000", "请核对",
                               hashlib.sha256(self.genesis.output).hexdigest()):
                    self.assertIn(detail, text)
            self.assertEqual(_snapshot(report.directory), original)
            self.assertFalse(self.genesis.calls.mock_calls)
            self.assertFalse(self.target.exists())

    def test_submicron_translation_can_change_one_micron_before_dedup(self):
        self.genesis.profile.update(gPROF_LIMITSxmax="8", gPROF_LIMITSymax="5")
        self.genesis.source_features = "#P 1 1 r300 P 1 0 N;.drill_first_last=last\n#L 4 1 5 1 r400 P 2\n"
        self.genesis.features = self.genesis.source_features
        request = replace(self.request, x_scale=1.00008, mirror=True)
        read = self.genesis.do_info_text

        def paired(query, units):
            if units == "inch" and query.endswith(" -o break_sr"):
                query = query.removesuffix(" -o break_sr")
            return read(query, units)

        with patch.object(self.genesis, "do_info_text", paired):
            key, message, _ = self.fail_export("review", request)
        self.assertIn("X=7001 Y=1000", message)
        self.assertIn("X=7000 Y=1000", message)
        self.assertIn("X=-0.64 Y=0 µm", load_review(key, recheck=True).text)
        self.assertFalse(self.genesis.drill_events())
        self.genesis.output = drl._DRL.replace(b"0.201", b"0.300").replace(
            b"X0.000Y1.000\nX1.000Y2.000G85X3.000Y2.000", b"X4.000Y1.000G85X3.000Y1.000\nX7.000Y1.000")
        self.genesis.table = drl._TABLE.replace("201 201", "300 300")
        self.genesis.source_features = self.genesis.features = self.genesis.features.replace("r400", "r300")
        self.genesis.source_tools = self.genesis.source_tools.replace("201 201", "300 300")
        with patch.object(self.genesis, "do_info_text", paired):
            result = self.service.run(replace(request, x_scale=1.00001))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(list_reviews(), (key,))

    def test_recheck_uses_saved_dual_unit_sr_and_never_promotes_one_micron_counterexample(self):
        sr = {"gSR" + k: [v] for k, v in dict(step="set", nx="1", ny="1", xa="1.4", ya="0",
                                               dx="0", dy="0", angle="0", mirror="no").items()}
        proof = field.DrillRepeat(
            sr, dict(sr, gSRxa=["0.0551181"]), field._SOURCE + "#P 0.256 0.75 r200 P 1 0 N",
            field._SOURCE + "#P 0.0100787 0.0295276 r7.874 P 1 0 N", field._SOURCE, field._SOURCE,
        )
        self.genesis.features = self.genesis.source_features = "#P 1.656 0.75 r200 P 1 0 N\n"
        self.genesis.table = (drl._TABLE.replace("1 1", "1").replace("201 201", "200").replace("hole slot", "hole")
                              .replace("Plate Plate", "Plate").replace("-1 -1", "-1").replace(".overlay .overlay", ".overlay"))
        self.genesis.output = (field._START + "T01C0.200\n" + field._BODY + "X1.659Y0.750\nM30\n").encode("ascii")
        with patch.object(self.service, "_read_repeat", return_value=proof) as read:
            key, _, _ = self.fail_export("error", replace(self.request, x_scale=1.00151))
        read.assert_called_once()
        self.assertEqual(store.read_review(key)[2][0].repeat, proof)
        report = load_review(key, recheck=True)
        self.assertEqual(report.level, "error")
        self.assertIn("X=1658 Y=750", report.text)
        self.assertIn("X=1659 Y=750", report.text)

    def test_later_verifier_can_prove_equivalence_without_redelivery(self):
        with patch("xytd_cam.modules.output_drl_checks.verify_drl", side_effect=ValueError("旧版无法证明等效")):
            key, _, report = self.fail_export("review")
        original = _snapshot(report.directory)
        self.assertEqual(load_review(key, recheck=True).level, "equivalent")
        self.assertEqual(load_review(key).level, "review")
        self.assertEqual(_snapshot(report.directory), original)
        self.assertFalse(self.target.exists())

    def test_unknown_machine_spelling_or_untyped_metadata_cannot_skip_lt_proof(self):
        with patch("xytd_cam.modules.output_drl_checks.verify_drl", side_effect=ValueError("旧版拒交")):
            key, _, report = self.fail_export("review")
        _, batch, rows, text = store.read_review(key)
        rows[0].inch_features = None
        for name, value in (("machine", ""), ("machine", "LT_EXCELLON"), ("machine", "lt_excellon "),
                            ("complete", "False"), ("mirror", 0), ("dedup", "False"), ("angle", False),
                            ("bounds", "0055"), ("layers", ["f01", "F01"])):
            with self.subTest(key=name, value=value), self.assertRaisesRegex(ValueError, "清单、机台或注册"):
                store.store_review(dict(batch, **{name: value}), rows, text, self.target)
        self.assertEqual(list_reviews(), (key,))
        self.assertFalse(self.target.exists())
        self.assertEqual(load_review(key).text, report.text)

    def test_batch_retains_earlier_verified_files_and_rejects_last(self):
        original = self.genesis.com

        def export(command, **params):
            if command == "ncd_ncf_export" and "F02" in params["name"]:
                self.genesis.output = drl._DRL.replace(b"0.201", b"0.202")
            return original(command, **params)

        with patch.object(self.genesis, "com", export):
            key, _, report = self.fail_export("error", replace(self.request, layers=("f01", "f02")))
        self.assertEqual((report.directory / "0001.drl.bin").read_bytes(), drl._DRL)
        self.assertEqual((report.directory / "0002.drl.bin").read_bytes(), self.genesis.output)
        self.assertEqual(load_review(key, recheck=True).level, "error")
        for sample in ("图层 f01", "图层 f02", "核验通过", "声明 202 µm"):
            self.assertIn(sample, report.text)

    def test_unknown_nc_type_and_lost_receipt_cannot_be_promoted(self):
        self.genesis.table = drl._TABLE.replace("Plate Plate", "Unknown Unknown")
        key, _, report = self.fail_export("review")
        self.assertIn("NC 第 2 行", report.text)
        self.assertEqual(load_review(key, recheck=True).level, "review")
        self.genesis.failure = "ncd_tools_table"
        other, _, incomplete = self.fail_export("review")
        self.assertNotEqual(key, other)
        self.assertEqual((incomplete.directory / "0001.drl.bin").read_bytes(), drl._DRL)
        self.assertIn("缺少完整", load_review(other, recheck=True).text)

    def test_corrupt_or_aliased_evidence_never_rechecks(self):
        self.genesis.output = drl._OLD_DRL
        key, _, report = self.fail_export("error")
        folder = report.directory
        path = folder / "0001.drl.bin"
        extra = folder / "extra.txt"
        extra.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            load_review(key, recheck=True)
        extra.unlink()
        alias = self.target.parent / "alias.bin"
        alias.hardlink_to(path)
        with self.assertRaises(ValueError):
            load_review(key)
        alias.unlink()
        for name in ("0001.drl.bin", "0001.json", "report.txt", "manifest.json"):
            with self.subTest(name=name):
                file = folder / name
                original = file.read_bytes()
                file.write_bytes(original + b" ")
                with self.assertRaises(ValueError):
                    load_review(key, recheck=True)
                file.write_bytes(original)
        with self.assertRaises(ValueError):
            review_directory("../" + key)
        self.assertFalse(review_id(f"复核编号 {key}\n复核编号 {key}"))
        self.assertEqual(load_review(key, recheck=True).level, "error")

    def test_archive_write_failure_never_delivers_or_issues_stale_id(self):
        self.genesis.output = drl._OLD_DRL
        with patch.object(store.os, "fsync", side_effect=OSError("disk full")):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("隔离记录保存失败", result.message)
        self.assertFalse(review_id(result.message))
        self.assertFalse(list_reviews())
        self.assertFalse(self.target.exists())

    def test_review_tree_and_its_ancestors_are_never_output_destinations(self):
        self.genesis.output = drl._OLD_DRL
        _, _, report = self.fail_export("error")
        snapshot = _snapshot(report.directory)
        self.genesis.output = drl._DRL
        self.genesis.calls.reset_mock()
        for target in (report.directory.parent, report.directory, report.directory / "out", self.target.parent):
            result = self.service.run(replace(self.request, output_dir=str(target)))
            self.assertFalse(result.ok)
            self.assertIn("隔离目录", result.message)
        self.assertFalse(self.genesis.drill_events())
        self.assertEqual(_snapshot(report.directory), snapshot)

    def test_packaged_runner_and_dock_resolve_same_user_or_same_portable_copy(self):
        suite = self.target.parent / "portable"
        suite.mkdir()
        local = self.target.parent / "userdata"
        with patch.object(sys, "frozen", True, create=True), patch.dict(os.environ, {"LOCALAPPDATA": str(local)}):
            for installed in (False, True):
                if installed:
                    (suite / "install_config.json").write_text("{}", encoding="utf-8")
                for exe in ("XYTD_Runner.exe", "XYTD_Dock.exe"):
                    with patch.object(sys, "executable", str(suite / exe)), patch.dict(os.environ, {
                        "XYTD_LOG_DIR": str(local / exe), "XYTD_THEME_PREFS_PATH": str(local / exe / "prefs") }):
                        self.assertEqual(store._root(), (local / "XYTD_CAM" if installed else suite) / "drl_reviews")

    def test_valid_rounding_is_logged_and_delivered_without_quarantine(self):
        self.genesis.source_features = self.genesis.features = drl._FEATURES.replace("r201 P 0 0", "r200.99 P 0 0")
        self.genesis.source_tools = self.genesis.source_tools.replace("201 201", "200.99 201")
        with self.assertLogs("xytd_cam.modules.output_drl", "INFO") as logs:
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("200.99 µm 唯一匹配 201 µm", "\n".join(logs.output))
        self.assertTrue(result.message.startswith("【核验通过】"))
        self.assertEqual((self.target / "JOBX F01_.DRL").read_bytes(), drl._DRL)
        self.assertFalse(list_reviews())


class DrillWindowIdentityTests(unittest.TestCase):
    """保留同料号的手选 Step，拒绝不同会话、换页或刷新失败后仍用原矩阵清孔。"""

    def setUp(self):
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("禁止连接现场")))
        self.enterContext(patch("xytd_cam.core.gateway_client.local_instance",
                                side_effect=lambda path, route: GenesisInstance(route, 1, "get.exe", 101, 1001)))
        self.enterContext(patch("xytd_cam.core.rpc_bridge._dev_src_dir", return_value=None))
        self.dir = Path(self.enterContext(temp_dir())).resolve()
        gateway = GatewayClient(self.dir / "Gateway.exe")
        gateway._run = self.receive
        self.enterContext(patch("xytd_cam.core.genesis_context.read_instance_log", return_value=""))
        self.enterContext(patch("xytd_cam.core.editor_binding.editor_windows", return_value=EditorWindows(
            (100, 101, 102), frozenset({1}), frozenset())))
        self.session, self.active = "1@SIM", ("test", "edit")
        self.context = OutputDrlContext("test", "edit", ("edit", "set", "pnl"),
                                        (LayerMeta("f01", "board", "drill"),))
        self.request = OutputDrlRequest("test", "pnl", "out", ("f01",))
        self.outcome = OutputDrlResult(True)
        self.actions = []
        self.after_load = None
        self.probes = []
        self.window = create_rpc_service(
            "output_drl", GenesisRpcBridge(gateway, lambda: self.dir / "Runner.exe", self.dir))
        self.assertEqual(self.window._job_options(), ())
        self.probes.clear()

    def receive(self, session, command="", *, timeout):
        if session == "WHO":
            return subprocess.CompletedProcess([], 0, self.session, "")
        self.assertEqual(session, self.session)
        if command.startswith("COM list_open_jobs,file="):
            job = self.active[0] if self.active else "test"
            Path(command.partition("file=")[2]).write_text(f"{job} {session}\n", "ascii")
        elif command.startswith("COM info,"):
            path = Path(command.partition("out_file=")[2].partition(",")[0])
            path.write_text("set gSTEPS_LIST = ('edit' 'set' 'pnl')\n", "ascii")
        elif command.startswith("COM display_get_conf,file="):
            self.probes.append(self.active)
            live = Path(command.partition("file=")[2])
            self.assertTrue(live.is_relative_to(self.dir))
            if self.active:
                job, step = self.active
                live.write_text(f"job={job}\nstep={step}\nlayers=f01;\nx1=0\ny1=0\nx2=8\ny2=5\n"
                                "width=on\nsr=no\nprofile=yes\nnegative=no\n", encoding="ascii")
        else:
            self.assertTrue(command.startswith("COM script_run,name="))
            req, = self.dir.glob("req_*.json")
            _, action, args, kwargs = decode_request(req.read_text("utf-8"))
            self.actions.append(action)
            target = self.request.step if action == "run" else self.active[1]
            mode = "readonly_entity" if action == "load_context" else "editor"
            self.assertEqual(kwargs.pop("_job_scope"), (session, self.active[0], target, None, mode))
            if action == "run":
                self.assertEqual(args, (self.request,))
                self.assertEqual(kwargs, {"expected_layer_types": {"f01": "drill"}})
            result = self.context if action == "load_context" else self.outcome
            if action == "load_context" and self.after_load:
                self.active = self.after_load
            req.with_name(req.name.replace("req_", "res_")).write_text(encode_response(True, result), "utf-8")
        return subprocess.CompletedProcess([], 0, "0", "")

    def test_genuine_manual_selection_preserves_original_layer_types(self):
        self.window.load_context()
        self.assertTrue(self.window.run(self.request).ok)
        self.assertEqual(self.actions, ["load_context", "run"])

    def test_unconfirmed_edit_does_not_pin_the_only_window_against_pnl(self):
        self.context = replace(self.context, step="pnl")
        with self.assertRaisesRegex(RpcError, "edit.*pnl"):
            self.window.load_context()
        with self.assertRaises(RpcError):
            self.window.run(self.request)
        self.assertEqual(self.probes, [("test", "edit")] * 2)
        self.active = ("test", "pnl")
        self.assertEqual(self.window.load_context().step, "pnl")
        self.assertEqual(self.actions, ["load_context", "load_context"])
        self.assertTrue(self.window.run(self.request).ok)

    def test_late_pnl_requires_independent_confirmation_without_replaying_runner(self):
        self.context = replace(self.context, step="pnl")
        self.after_load = ("test", "pnl")
        self.assertEqual(self.window.load_context().step, "pnl")
        self.assertEqual(self.probes, [("test", "edit"), ("test", "pnl")])
        self.assertEqual(self.actions, ["load_context"])
        self.assertTrue(self.window.run(self.request).ok)
        self.assertEqual(self.actions, ["load_context", "run"])

    def test_uncertain_writes_revoke_authority_until_a_fresh_read(self):
        for message in ("删除重孔可能已修改工单，未回滚", "未确认当前编辑页", "清孔收尾未完成，已尝试清孔。"):
            with self.subTest(message=message):
                self.window.load_context()
                self.outcome = OutputDrlResult(False, message=message)
                self.assertFalse(self.window.run(self.request).ok)
                sent = list(self.actions)
                with self.assertRaises(RpcError):
                    self.window.run(self.request)
                self.assertEqual(self.actions, sent)
                self.window.load_context()
                self.outcome = OutputDrlResult(True)
                self.assertTrue(self.window.run(self.request).ok)

    def test_failed_read_only_preflight_allows_corrected_request(self):
        self.window.load_context()
        self.outcome = OutputDrlResult(False, message="导出前预检未通过（未执行删除重孔，工单未修改）")
        self.assertFalse(self.window.run(self.request).ok)
        self.outcome = OutputDrlResult(True)
        self.assertTrue(self.window.run(self.request).ok)
        self.assertEqual(self.actions, ["load_context", "run", "run"])

    def test_manual_target_stays_bound_when_another_step_becomes_active(self):
        self.window.load_context()
        self.active = ("test", "set")
        self.assertTrue(self.window.run(self.request).ok)
        self.assertEqual(self.actions, ["load_context", "run"])

    def test_closed_job_wrong_session_or_unknown_step_never_reaches_run(self):
        for session, job, step, target in (("2@SIM", "test", "edit", "pnl"),
                                            ("1@SIM", "other", "edit", "pnl"),
                                            ("1@SIM", "test", "edit", "absent")):
            with self.subTest(session=session, job=job, step=step, target=target):
                self.active, self.session = ("test", "edit"), "1@SIM"
                self.window.load_context()
                self.active, self.session = (job, step), session
                with self.assertRaises(RpcError):
                    self.window.run(replace(self.request, step=target))
                self.assertNotIn("run", self.actions)
                self.assertFalse(list(self.dir.iterdir()))

    def test_failed_reload_or_wrong_default_revokes_previous_authority(self):
        for bad in (None, ("test", "set"), ("other", "edit")):
            with self.subTest(bad=bad):
                self.window.load_context()
                self.active = bad
                with self.assertRaises(RpcError):
                    self.window.load_context()
                self.active = ("test", "edit")
                with self.assertRaises(RpcError):
                    self.window.run(self.request)
                self.assertNotIn("run", self.actions)
                self.assertFalse(list(self.dir.iterdir()))
