"""异网间距的搜索边界、批量查询与逐层汇总。"""

import unittest
from threading import Barrier, Event
from unittest.mock import patch

from shapely.geometry import box

import xytd_cam.modules.line_check.spacing as spacing
from xytd_cam.modules.line_check.geometry import TOL

if __package__:
    from .spacing_fixtures import board
else:
    from spacing_fixtures import board


class ScanTrimTests(unittest.TestCase):
    def test_five_categories_and_all_violations_within_gate(self):
        for gate in (None, .75):
            with self.subTest(gate=gate):
                shapes = []
                kinds = {"p2p": "PP", "p2c": "LP", "l2l": "LL", "c2c": "SS", "c2l": "LS"}
                for i, (a, b) in enumerate(kinds.values()):
                    y = i*5
                    gap = (.508 if gate is None else gate-.001) - i*.08
                    shapes.extend([(a, box(0, y, 1, y+1)), (b, box(1+gap, y, 2, y+1))])
                if gate:
                    shapes.append(("P", box(2.02, 0, 3, 1)))
                rounds = []
                rows, errors = spacing.analyze_spacing({"gtl": board(*shapes)}, ("gtl",), {}, [],
                                                       stats=rounds, spacing_limit_mm=gate)
                self.assertFalse(errors)
                found = sorted((r.category, round(r.value, 6)) for r in rows)
                expected = [(key, round((.749 if gate else .508)-i*.08, 6)) for i, key in enumerate(kinds)]
                if gate:
                    expected.append(("p2p", .02))
                self.assertEqual(found, sorted(expected))
                self.assertAlmostEqual(rounds[-1].radius, (gate or .508) + 5*TOL)

    def test_missing_distant_category_stops_at_cap_even_with_only_violations(self):
        layer = board(("L", box(0, 0, 1, 1)), ("L", box(1.02, 0, 2, 1)), ("P", box(90, 0, 91, 1)))
        for gate in (None, .04, .9):
            rounds = []
            gaps, errors = spacing.analyze_spacing({"gtl": layer}, ("gtl",), {}, [], stats=rounds,
                                                   spacing_limit_mm=gate)
            self.assertFalse(errors)
            self.assertEqual([(g.category, round(g.value, 7)) for g in gaps], [("l2l", .02)])
            self.assertAlmostEqual(rounds[-1].radius, max(.508, gate or 0) + 5*TOL)

    def test_far_search_finishes_first_successful_round(self):
        layer = board(("S", box(0, 0, 1, 1)), ("P", box(2.8, 0, 3, 1)),
                      ("P", box(4.2, 0, 5, 1)), ("L", box(80, 0, 81, 1)))
        rounds = []
        gaps, errors = spacing.analyze_spacing({"gtl": layer}, ("gtl",), {}, [], stats=rounds)
        self.assertFalse(errors)
        self.assertEqual(sorted(round(g.value, 8) for g in gaps), [1.2, 1.8])
        self.assertAlmostEqual(rounds[-1].radius, 4*(.508 + 5*TOL))

    def test_parallel_scan_joins_in_selection_order_even_on_error(self):
        layers = {name: board(("L", box(0, 0, 1, 1)), ("L", box(1.02, 0, 2, 1)), name=name)
                  for name in ("top", "bot")}
        selected = ("bot", "missing", "top")
        original = spacing._scan
        for fail in (False, True):
            barrier, done = Barrier(2, timeout=5), Event()

            def delayed(layer, islands, findings, errors, stats, limit):
                barrier.wait()
                errors.append(layer.name)
                if layer.name == "bot":
                    if fail:
                        raise ValueError("scan failed")
                    self.assertTrue(done.wait(5))
                original(layer, islands, findings, errors, stats, limit)
                done.set()

            with patch.object(spacing, "_scan", delayed):
                rounds = []
                if fail:
                    with self.assertRaisesRegex(ValueError, "scan failed"):
                        spacing.analyze_spacing(layers, selected, {}, [], stats=rounds)
                    self.assertEqual(rounds, [])
                else:
                    gaps, errors = spacing.analyze_spacing(layers, selected, {}, [], stats=rounds)
                    self.assertEqual([g.layer for g in gaps], ["bot", "top"])
                    self.assertEqual([r.layer for r in rounds], ["bot", "top"])
                    self.assertEqual(errors, ["bot", "missing 未取得线路铜面", "top"])
                self.assertTrue(done.is_set())
