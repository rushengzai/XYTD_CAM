"""线检通过真实的单位上下文和 Profile 临时层保护取边，宿主只使用离线替身。"""

import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.origin_geometry_fake import rectangle
from tests.origin_operation_fake import OperationsFake
import xytd_cam.modules.line_check.analysis as line_analysis


class _ProfileClient(OperationsFake):
    def __init__(self, change=""):
        super().__init__()
        self.units = "inch"
        self.steps = ("orig", "pnl")
        self.profiles["orig"] = rectangle()
        self.change = change
        self.checks = 0
        self.route = ""
        self.events = []

    def do_info(self, args, units="mm"):
        if args.endswith(" -d ROW"):
            self.events.append(("matrix", self.units))
            return super().do_info(args + " -p name+polarity", units)
        if args.endswith(" -d PROF_LENGTH") and self.change == "zero":
            return {"gPROF_LENGTH": "0"}
        return super().do_info(args, units)

    def com(self, command, **params):
        if command == "profile_to_rout":
            self.route = params["layer"]
            self.events.append(("create", self.units))
        if command == "delete_layer":
            self.events.append(("delete", self.units))
            if self.change == "delete":
                self.commands.append((command, params))
                return "1", "delete failed"
        if command == "units" and self.change == "restore" and params["type"] == "inch":
            return "1", "restore failed"
        reply = super().com(command, **params)
        if command == "profile_to_rout" and self.change == "receipt":
            raise EOFError("missing receipt")
        return reply

    def get_active_context(self, *, live=False):
        if self.route:
            self.checks += 1
            # 进入临时层后第一次复核通过，在清理前模拟现场被改动。
            if self.checks == 2:
                if self.change == "page":
                    self.active = ("JobX", "pnl")
                elif self.change == "replacement":
                    self.layers[-1] = replace(self.layers[-1], layer_type="signal")
                elif self.change == "snapshot":
                    self.features[self.route] = rectangle(7, 9)
                elif self.change == "steps":
                    self.steps += ("edit",)
                elif self.change == "matrix":
                    self.layers.reverse()
        return super().get_active_context(live=live)


class LineProfileTests(unittest.TestCase):
    def inspect(self, change=""):
        client = _ProfileClient(change)
        run = line_analysis.Inspection("JobX", "orig", ())
        build = line_analysis.profile_polygon

        def polygon(edges):
            client.events.append(("polygon", client.units))
            self.assertNotIn(client.route, client.features)
            if change == "polygon":
                raise ValueError("bad polygon")
            return build(edges)

        with patch.object(line_analysis, "profile_polygon", polygon):
            self.assertEqual(run.read(client, ()), [])
        return client, run

    def test_profile_cleanup_and_unit_restore_precede_polygon(self):
        for change in ("", "polygon", "restore"):
            with self.subTest(change=change):
                client, run = self.inspect(change)
                expected = [("create", "mm"), ("delete", "mm")]
                if change != "restore":
                    expected.append(("polygon", "inch"))
                self.assertEqual(client.events, expected + [("matrix", "mm" if change == "restore" else "inch")])
                self.assertFalse(run.no_profile)
                self.assertNotIn(client.route, client.features)
                if change:
                    self.assertIsNone(run.profile)
                    self.assertIn("整层结果仅供参考", run.errors[0])
                    self.assertIn("bad polygon" if change == "polygon" else "restore failed", run.errors[0])
                else:
                    self.assertEqual(run.errors, [])
                    self.assertEqual(run.profile.bounds, (1., 2., 5., 6.))

    def test_zero_length_checks_whole_layer_without_creating_route(self):
        client, run = self.inspect("zero")
        self.assertEqual(client.commands, [])
        self.assertTrue(run.no_profile)
        self.assertIsNone(run.profile)
        self.assertIn("未建立 Profile，按整层图形检查", run.notes)
        self.assertEqual(run.errors, [])

    def test_uncertain_route_is_preserved_without_retry(self):
        for change in ("page", "replacement", "snapshot", "steps", "matrix", "receipt", "delete"):
            with self.subTest(change=change):
                client, run = self.inspect(change)
                expected = [("create", "mm")]
                if change == "delete":
                    expected.append(("delete", "mm"))
                self.assertEqual(client.events, expected + [("matrix", "inch")])
                self.assertIn(client.route, client.features)
                self.assertFalse(run.no_profile)
                self.assertIsNone(run.profile)
                self.assertEqual(len(run.errors), 1)
                self.assertIn(client.route, run.errors[0])
                self.assertIn("创建或归属未确认" if change == "receipt" else "清理未确认", run.errors[0])
                self.assertIn("整层结果仅供参考", run.errors[0])

    def test_line_analysis_does_not_load_origin_service(self):
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c",
             "import sys; sys.path.insert(0, 'src'); sys.modules['xytd_cam.modules.origin.operations'] = None; "
             "from xytd_cam.modules.line_check.analysis import Inspection"],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
