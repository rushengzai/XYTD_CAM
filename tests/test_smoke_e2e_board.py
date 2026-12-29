"""整板连跑回执与故障注入。"""

import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from scripts import check_release, smoke_e2e_board as smoke
from xytd_cam.core.job_scope import _READONLY_LOAD_TOOLS


class BoardSmokeTests(unittest.TestCase):
    def test_board_and_locked_routes(self):
        report = smoke.run_offline_smoke()
        self.assertTrue(report["ok"])
        self.assertEqual(report["mode"], "offline")
        phases = report["phases"]
        self.assertEqual([p["status"] for p in phases], ["PASS"] * 5)
        self.assertEqual([p["step"] for p in phases], ["orig", "edit", "set", "pnl", "pnl"])
        self.assertEqual(report["invariants"], dict(step_stable=True, group_restored=True,
                                                    state_clean=True, readonly_no_open=True))
        self.assertEqual(report["group_history"], ["1", "718001", "1"])
        self.assertEqual(report["exports"], ["DXF", "Gerber274x"])
        self.assertEqual(report["units"], "inch")
        self.assertEqual(report["temporary_layers"], [])
        self.assertEqual(report["readonly_open_entity"], 0)
        tools = ("zero_point build_profile copy_edit line_check copper_to_mesh char_edit "
                 "add_mark_smt fengbian_set align_frame fengbian_pnl gold_area "
                 "output_dxf output_gerber output_drl output_tgz").split()
        self.assertEqual([t for p in phases for t in p["tools"]], tools)
        self.assertEqual(report["locked_tools"], tools[-4:])
        routes = report["routes"]
        loads = [r for r in routes if r["action"] == "load_context"]
        self.assertEqual([r["tool"] for r in loads], tools + tools[-4:])
        self.assertEqual([r["step"] for r in loads], ["orig"] * 3 + ["edit"] * 3 + ["set"] * 2 + ["pnl"] * 11)
        self.assertEqual([r["tool"] for r in routes if r["action"] == "run"],
                         ["copy_edit", "output_dxf", "output_gerber"])
        for route in routes:
            self.assertEqual(route["job"], "demo_board")
            if route["action"] == "load_context" and route["tool"] in _READONLY_LOAD_TOOLS:
                self.assertEqual((route["mode"], route["open_entity"]), ("readonly_entity", 0))
            else:
                self.assertEqual(route["mode"], "editor")
        self.assertIn("test_e105_log_replay", check_release.FAST_CORE)

    def test_standalone_json_without_site_packages(self):
        run = subprocess.run([sys.executable, "-S", "scripts/smoke_e2e_board.py", "--mode", "offline", "--json"],
                             cwd=smoke.ROOT, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, (run.stdout, run.stderr))
        self.assertEqual(json.loads(run.stdout), smoke.run_offline_smoke())

    def test_lost_group_fails_before_gerber_output(self):
        original = smoke.OfflineClient.open_step

        def skip_restore(client, job, step, **kwargs):
            if client.board.group != "718001":
                return original(client, job, step, **kwargs)

        with patch.object(smoke.OfflineClient, "open_step", skip_restore):
            with self.assertRaisesRegex(RuntimeError, "导出状态异常"):
                smoke.run_offline_smoke()

    def test_residue_is_reported(self):
        original = smoke.Board.execute

        def leak(board, name, params):
            if name == "delete_layer" and params["layer"] == "xytd_export":
                return
            return original(board, name, params)

        with patch.object(smoke.Board, "execute", leak):
            report = smoke.run_offline_smoke()
        self.assertFalse(report["ok"])
        self.assertFalse(report["invariants"]["state_clean"])
        self.assertEqual(report["temporary_layers"], ["xytd_export"])

    def test_unit_restore_failure(self):
        original = smoke.Board.execute

        def keep_metric(board, name, params):
            if name == "units" and params["type"] == "inch":
                return
            return original(board, name, params)

        with patch.object(smoke.Board, "execute", keep_metric), self.assertLogs(level="ERROR"):
            with self.assertRaisesRegex(RuntimeError, "恢复 Genesis 单位"):
                smoke.run_offline_smoke()
