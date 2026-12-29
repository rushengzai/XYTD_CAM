"""本地几何计算与 Genesis DFM 的并发边界。"""

from pathlib import Path
from threading import Barrier, Event, get_ident
import unittest
from unittest.mock import patch

from tests.line_check_fake import FakeGenesis
from tests.temp_paths import temp_dir
import xytd_cam.modules.line_check.service as lc
from xytd_cam.modules.line_check.analysis import Inspection
from xytd_cam.modules.line_check.geometry import Finding, build_layer
from xytd_cam.contracts import LineCheckRequest


class LinePipelineTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(temp_dir())).resolve()
        self.enterContext(patch.object(lc, "PROBE_DIR", directory))
        self.client = FakeGenesis(directory)
        self.client.layers = self.client.layers[:1]
        self.client.do_info = lambda query, **kw: (
            {"gPROF_LENGTH": "0"} if query.endswith("PROF_LENGTH") else
            {"gROWname": ["GTL"], "gROWpolarity": ["positive"]})
        self.client.layer_features["GTL"] = "#P 0 0 r10 P 0\n#L 0 0 1 0 r4 P 0"
        self.client.categories = {key: (label, 0, "") for key, label in lc.SPACING_CATEGORY_KEYS}
        self.service = lc.LineCheckService(self.client)
        self.request = LineCheckRequest("JobX", "edit", ("GTL",))
        self.stats = {}

    def test_calculation_overlaps_dfm_and_joins_after_cleanup(self):
        owner = get_ident()
        started, cleaned = Event(), Event()
        calculate, cleanup, send = Inspection.calculate, self.service._cleanup, self.client.com
        threads, commands = [], []

        def local(check, vias):
            threads.append(get_ident())
            started.set()
            if not cleaned.wait(5):
                raise RuntimeError("清理未与本地计算并行")
            calculate(check, vias)

        def com(command, **params):
            commands.append(get_ident())
            if command == "chklist_run":
                self.assertTrue(started.wait(5))
            return send(command, **params)

        def finish(*args, **kwargs):
            self.assertEqual(owner, get_ident())
            result = cleanup(*args, **kwargs)
            cleaned.set()
            return result

        with (patch.object(Inspection, "calculate", local), patch.object(self.client, "com", com),
              patch.object(self.service, "_cleanup", finish)):
            result = self.service._run(self.request, self.stats)
        self.assertEqual(result.states, ("检查通过",), result.message)
        self.assertEqual(result.min_width, "0.102")
        self.assertEqual(set(commands), {owner})
        self.assertEqual(len(threads), 1)
        self.assertNotIn(owner, threads)
        self.assertIn("width_ms", self.stats["layers"]["GTL"])
        for key in ("spacing_ms", "cleanup_ms", "snapshots_ms", "reconcile_ms"):
            self.assertGreaterEqual(self.stats[key], 0)
        for key in ("dfm_254um", "dfm_508um"):
            self.assertIn("chklist_run_ms", self.stats[key])

    def test_failures_preserve_cleanup_and_report_in_fixed_order(self):
        self.client.run_status = "58001"
        with (patch.object(Inspection, "calculate", side_effect=RuntimeError("计算中断")),
              self.assertLogs(lc.logger, "ERROR")):
            result = self.service._run(self.request, self.stats)
        self.assertIn("检查不完整", result.states)
        self.assertLess(result.message.index("58001"), result.message.index("计算中断"))
        self.assertIn("chklist_close", [name for name, _ in self.client.commands])
        self.assertIn("cleanup_ms", self.stats)
        self.assertEqual(self.stats["dfm_254um"]["status"], "58001")
        self.assertEqual(self.stats["valid_snapshots"], 0)

    def test_unexpected_dfm_exception_joins_worker_before_propagating(self):
        cleaned, completed = Event(), Event()

        def local(check, vias):
            if cleaned.wait(5):
                completed.set()

        def cleanup(*args, **kwargs):
            cleaned.set()
            return []

        with (patch.object(Inspection, "calculate", local),
              patch.object(self.service, "_run_checklist", side_effect=KeyError("DFM")),
              patch.object(self.service, "_cleanup", cleanup),
              patch.object(Inspection, "result") as result, self.assertRaisesRegex(KeyError, "DFM")):
            self.service._run(self.request, self.stats)
        self.assertTrue(completed.is_set())
        self.assertIn("cleanup_ms", self.stats)
        result.assert_not_called()


class LayerCalculationTests(unittest.TestCase):
    def test_cross_layer_same_net_snapshot_is_reviewed_only_at_actual_gap(self):
        run = Inspection("j", "edit", ("t",), spacing_limit_mm=.06)
        run.boards["t"] = build_layer("t", "#P 0 0 s10 P 0\n#P .012 0 s10 P 0")
        run.boards["b"] = build_layer("b", "#L 0 0 .012 0 r10 P 0")
        run.calculate([(x, 0, .1, ("t", "b")) for x in (0., .3048)])
        self.assertEqual(run.findings, [])
        run.dfm = [Finding("spacing", "p2p", "t", .0508, x, 0, index=i)
                   for i, x in enumerate((.1524, 2.), 1)]
        report = run.result({}, "0.254")
        self.assertEqual(report.min_spacing, "")
        self.assertEqual(report.states, ("待复核",))
        self.assertEqual([item.kind for item in report.findings], ["review", "review"])
        self.assertIn("原生异网与实铜同网判定冲突", report.findings[0].note)
        self.assertNotIn("冲突", report.findings[1].note)

    def test_parallel_width_merges_by_selection_and_isolates_failure(self):
        run = Inspection("j", "edit", ("b", "bad", "t"))
        run.boards = {n: build_layer(n, "#P 0 0 s10 P 0") for n in reversed(run.selected)}
        barrier, last = Barrier(3, timeout=5), Event()

        def measure(board):
            barrier.wait()
            if board.name == "bad":
                raise ValueError("断面无效")
            if board.name == "b":
                self.assertTrue(last.wait(5))
            last.set()
            return [Finding("width", "L", board.name, .1, 0, 0)], set(), ["提示"]

        with patch("xytd_cam.modules.line_check.analysis.analyze_width", measure), self.assertLogs(level="ERROR"):
            run.calculate([])
        self.assertEqual([f.layer for f in run.findings], ["b", "t"])
        self.assertEqual(run.errors, ["b 提示", "bad 线宽计算失败（断面无效）", "t 提示"])
        for name in run.selected:
            self.assertIn("width_ms", run.stats["layers"][name])
