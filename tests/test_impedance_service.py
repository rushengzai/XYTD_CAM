"""从预选、两批调整到真实编辑器命令的隔离回放。"""

from collections import Counter
from unittest import TestCase

from tests.test_impedance_samples import _BEFORE, _lines, _terminal_edges
from tests.test_impedance_writeback import ImpedanceFake
from xytd_cam.contracts import ImpedancePlace, ImpedanceRequest
from xytd_cam.modules.impedance.model import Line
from xytd_cam.modules.impedance.planner import plan
from xytd_cam.modules.impedance.service import ImpedanceService
from xytd_cam.modules.impedance.writeback import read_snapshot, round_line


class TestImpedanceService(TestCase):
    def setUp(self):
        self.client = ImpedanceFake()
        self.service = ImpedanceService(self.client)

    def request(self, width=60, gap=100):
        c = self.service.load_context()
        return ImpedanceRequest(c.job, c.step, c.work_layer, c.selection, width, gap)

    def layer(self):
        return read_snapshot(self.client, "JobX", "edit", "steel").geometry

    def test_gerber_batches_through_editor_and_repeat(self):
        original = tuple(_lines(_BEFORE))
        c = self.client
        c.features["steel"] = [dict(type="line", symbol=f"r{l.width*1000:g}", xy=l.start+l.end) for l in original]
        for symbol, w, gap, n in (("r127", 55, 95, 4), ("r152.4", 60, 100, 3)):
            for obj in c.features["steel"]:
                obj["selected"] = obj["symbol"] == symbol
            before = Counter(g for g in self.layer() if not g[0][0][1].startswith(symbol + " "))
            self.assertEqual(self.service.load_context().pair_count, n)
            result = self.service.run(self.request(w, gap))
            self.assertTrue(result.ok)
            self.assertFalse(result.places)
            self.assertEqual(c.units, "inch")
            self.assertLessEqual(before, Counter(self.layer()))
            self.assertCountEqual(c.features.keys(), ["steel", "gtl"])
        final = tuple(map(round_line, self.layer()))
        self.assertEqual(len(final), 70)
        self.assertEqual(_terminal_edges(original), _terminal_edges(final))
        for obj in c.features["steel"]:
            obj["selected"] = obj["symbol"] == "r60"
        c.commands.clear()
        self.assertIn("未写入", self.service.run(self.request()).message)
        self.assertFalse({"add_line", "sel_delete", "copy_layer", "create_layer"} & {cmd for cmd, _ in c.commands})

    def test_change_selection_same_count_or_page(self):
        req = self.request()
        c = self.client
        c.features["steel"][0]["xy"] = (1., .99, 21., .99)
        with self.assertRaisesRegex(RuntimeError, "预选"):
            self.service.run(req)
        c.work_layer = "gtl"
        with self.assertRaisesRegex(RuntimeError, "工作层"):
            self.service.run(req)
        c.active_step = "orig"
        with self.assertRaisesRegex(RuntimeError, "Step"):
            self.service.run(req)
        self.assertFalse(any(cmd in ("create_layer", "sel_delete") for cmd, _ in c.commands))

    def test_imported_twelve_segment_pair_preserves_dcode_and_other_lines(self):
        lines = tuple(_lines((_BEFORE[5], _BEFORE[8])))
        self.client.features["steel"] = [
            dict(type="line", symbol="r127", xy=line.start + line.end, selected=True, dcode=12)
            for line in lines
        ]
        self.client.features["steel"].append(
            dict(type="line", symbol="r152.4", xy=(0., 2., 10., 2.), selected=False, dcode=13)
        )
        retained = self.layer()[-1]
        context = self.service.load_context()
        self.assertEqual((context.selected_count, context.pair_count, context.error_message), (12, 1, ""))
        result = self.service.run(self.request(55, 95))
        self.assertTrue(result.ok)
        self.assertFalse(result.places)
        final = self.layer()
        self.assertIn(retained, final)
        self.assertEqual(Counter(item[0][0][1] for item in final), {"r55 P 12": 10, "r152.4 P 13": 1})

    def test_different_dcodes_follow_each_trace_including_new_transitions(self):
        lower, upper = self.client.features["steel"]
        lower["dcode"], upper["dcode"] = 13, 12
        self.client.features["steel"].reverse()
        result = self.service.run(self.request())
        self.assertTrue(result.ok)
        self.assertFalse(result.places)
        lines = tuple(map(round_line, self.layer()))
        self.assertEqual(len(lines), 6)
        for line in lines:
            self.assertEqual(line.dcode, 13 if line.start[1] < 1.165 else 12)
            self.assertEqual(line.width, .06)

    def test_zero_and_imported_dcode_survive_reference_reselection(self):
        self.client.features["steel"][1]["dcode"] = 12

        def clear_selection(_):
            for feature in self.client.features["steel"]:
                feature["selected"] = False

        self.client.fail_on["add_line"] = clear_selection
        result = self.service.run(self.request())
        self.assertTrue(result.ok)
        self.assertFalse(result.places)
        self.assertIn("sel_ref_feat", [cmd for cmd, _ in self.client.commands])
        self.assertEqual(Counter(item[0][0][1] for item in self.layer()), {"r60 P 0": 3, "r60 P 12": 3})
        self.assertCountEqual(self.client.features, ["steel", "gtl"])

    def test_mixed_dcodes_on_one_trace_preserve_whole_pair(self):
        lower, upper = self.client.features["steel"]
        lower.update(xy=(1., 1., 8., 1.), dcode=12)
        upper["dcode"] = 12
        self.client.features["steel"].append(dict(lower, xy=(8., 1., 21., 1.), dcode=13))
        original = self.layer()
        result = self.service.run(self.request())
        self.assertTrue(any("D" in place.reason for place in result.places))
        self.assertEqual(self.layer(), original)
        self.assertFalse({"create_layer", "sel_delete"} & {cmd for cmd, _ in self.client.commands})

    def test_only_dcode_changed_after_refresh_stops_before_staging(self):
        feature = self.client.features["steel"][0]
        feature["dcode"] = 12
        request = self.request()
        feature["dcode"] = 13
        with self.assertRaisesRegex(RuntimeError, "预选"):
            self.service.run(request)
        self.assertFalse({"create_layer", "sel_delete"} & {cmd for cmd, _ in self.client.commands})

    def test_import_failure_does_not_retry_as_zero_dcode_or_touch_source(self):
        for feature in self.client.features["steel"]:
            feature["dcode"] = 12
        original = self.layer()
        self.client.fail_on["input_manual"] = lambda _: ("1", "导入失败")
        with self.assertRaises(RuntimeError):
            self.service.run(self.request())
        commands = [cmd for cmd, _ in self.client.commands]
        self.assertEqual(commands.count("input_manual"), 1)
        self.assertFalse({"add_line", "sel_delete", "copy_layer"} & set(commands))
        self.assertEqual(self.layer(), original)
        self.assertEqual(self.client.units, "inch")
        self.assertEqual(self.client.work_layer, "steel")

    def test_mixed_selection_and_location(self):
        self.client.features["steel"].extend([
            dict(type="pad", raw="#P 5 6 r500 P 0 0 N", selected=True),
            dict(type="surface", raw="#S P 0\n#OB 2 3 I\n#OS 2 4\n#OS 3 4\n#OS 2 3\n#OE\n#SE", selected=True),
            dict(type="line", symbol="r60", xy=(0, 8, 10, 8), selected=True),
            dict(type="line", raw="#L 0 9 10 9 r60 P 0;.foo=1", selected=True),
        ])
        retained = self.layer()[2:]
        result = self.service.run(self.request())
        self.assertEqual(self.layer()[:4], retained)
        self.assertEqual(len(result.places), 2)
        self.assertIn((0, 8), {(p.x, p.y) for p in result.places})
        self.service.locate(result.places[0])
        self.assertIn("zoom_area", [cmd for cmd, _ in self.client.commands])
        with self.assertRaises(RuntimeError):
            self.service.locate(ImpedancePlace("JobX", "edit", "gtl", 0., 1., ""))

    def test_invalid_sizes_and_empty_selection(self):
        for w, g in ((0, 50), (True, 100), (60, 1.2), (50, -1)):
            with self.assertRaises(ValueError):
                self.service.run(self.request(w, g))
        for obj in self.client.features["steel"]:
            obj["selected"] = False
        self.assertTrue(self.service.load_context().error_message)
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])

    def test_unselected_pad_uses_metric_width(self):
        self.client.features["steel"].append(dict(type="pad", raw="#P 5 0.89 r60 P 0 0 N", selected=False))
        result = self.service.run(self.request(60, 450))
        self.assertEqual(len(result.places), 1)
        self.assertIn("仅改宽", result.places[0].reason)
        self.assertEqual(len(self.layer()), 3)


class TestLocalPlan(TestCase):
    def test_fallback_on_second_run(self):
        lines = (Line((0, 0), (20, 0), .08), Line((20, 0), (20, 5), .08),
                 Line((0, .2), (19.8, .2), .08), Line((19.8, .2), (19.8, 5), .08))
        result = plan(lines, 60, 200, (Line((20.065, 2), (20.065, 3), .02),))
        self.assertEqual(len(result.issues), 1)
        self.assertIn("仅改宽", result.issues[0].reason)
        self.assertGreater(result.issues[0].point[0], 19.)
        self.assertIn(Line((20., 0.), (20., 5.), .06), result.added)
        self.assertIn(Line((.03, -.03), (19.97, -.03), .06), result.added)

    def test_skip_unsafe_widen_continue_others(self):
        lines = tuple(Line((0, y), (20, y), .08) for y in (0., .2, 2., 2.2))
        result = plan(lines, 140, 200, (Line((12, -.075), (13, -.075), .02),))
        self.assertEqual(result.removed, (2, 3))
        self.assertIn("整对未改", result.issues[0].reason)
        self.assertAlmostEqual(result.issues[0].point[0], 12)

    def test_collision_between_simultaneously_moved_pairs(self):
        lines = tuple(Line((0, y), (20, y), .08) for y in (0., .2, .6, .8))
        result = plan(lines, 60, 520)
        self.assertEqual(len(result.pairs), 2)
        self.assertTrue(result.issues)
        self.assertTrue(all("仅改宽" in i.reason for i in result.issues))
        self.assertEqual(len(result.added), 8)
