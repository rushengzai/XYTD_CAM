"""阻抗线在散开、绕行和长短折线处的调距回归。"""

from itertools import pairwise
from math import sqrt
from unittest import TestCase

from shapely import LineString

from xytd_cam.modules.impedance.model import Line
from xytd_cam.modules.impedance.planner import plan
from xytd_cam.modules.impedance.routing import prepare_paths, route, runs


_DETOUR = ((0., .3), (8., .3), (9., 1.3), (11., 1.3), (12., .3), (20., .3))


def _chain(lines, start):
    points = [start]
    while True:
        next_points = [line.end for line in lines if line.start == points[-1]]
        if not next_points:
            return tuple(points)
        if len(next_points) > 1 or next_points[0] in points:
            raise AssertionError("输出有分叉或回环")
        points.append(next_points[0])


class ImpedanceRoutingTests(TestCase):
    def _check(self, left, right):
        inputs = tuple(Line(a, b, .1) for path in (left, right) for a, b in pairwise(path))
        result = plan(inputs, 60, 100)
        self.assertFalse(result.issues)
        self.assertEqual(len(result.pairs), 1)
        self.assertTrue(all(line.width == .06 for line in result.added))
        a, b = (_chain(result.added, path[0]) for path in (left, right))
        self.assertEqual((a[-1], b[-1]), (left[-1], right[-1]))
        self.assertEqual(len(a) + len(b) - 2, len(result.added))
        repeated = plan(result.added, 60, 100)
        self.assertFalse(repeated.issues)
        self.assertFalse(repeated.removed)
        self.assertFalse(repeated.added)
        return a, b

    def test_one_straight_versus_detour_preserves_middle_of_straight(self):
        a, b = self._check(((0., 0.), (20., 0.)), _DETOUR)
        self.assertEqual(a[3:5], ((8., 0.), (12., 0.)))
        self.assertEqual(a[1:3], ((.07, .07), (7.93, .07)))
        self.assertEqual(a[-3:-1], ((12.07, .07), (19.93, .07)))
        self.assertEqual(b[1:3], ((.07, .23), (7.93, .23)))
        self.assertEqual(b[-3:-1], ((12.07, .23), (19.93, .23)))
        self.assertTrue(LineString(b).buffer(1e-8).covers(LineString(_DETOUR[1:-1])))

    def test_both_detour_paths_fixed_even_when_they_are_parallel(self):
        lower = tuple((x, y-.3) for x, y in _DETOUR)
        a, b = self._check(lower, _DETOUR)
        for path, before, y in ((a, lower, .07), (b, _DETOUR, .23)):
            self.assertTrue(LineString(path).buffer(1e-8).covers(LineString(before[1:-1])))
            self.assertEqual(path[2][1], y)
            self.assertEqual(path[-3][1], y)

    def test_small_fanout_preserves_terminal_anchors_even_with_similar_spacing(self):
        lower = ((0., 0.), (1., 0.), (1.02, .02), (10., .02), (10.02, 0.), (11., 0.))
        upper = tuple((x, round(.34-y, 6)) for x, y in lower)
        a, b = self._check(lower, upper)
        self.assertEqual((a[:2], a[-2:]), (lower[:2], lower[-2:]))
        self.assertEqual((b[:2], b[-2:]), (upper[:2], upper[-2:]))
        self.assertEqual(a[2:-2], ((1.09, .09), (9.93, .09)))
        self.assertEqual(b[2:-2], ((1.09, .25), (9.93, .25)))

    def test_horizontal_diagonal_vertical_preserve_three_distances(self):
        left = ((0., 0.), (8., 0.), (12., 4.), (12., 10.))
        right = ((0., .3), (7.875736, .3), (11.7, 4.124264), (11.7, 10.))
        a, b = self._check(left, right)
        self.assertEqual(len(a), 6)
        self.assertEqual(len(b), 6)
        self.assertAlmostEqual(b[1][1] - a[1][1], .16)
        self.assertAlmostEqual(a[-2][0] - b[-2][0], .16)
        diagonal_gap = (a[2][0] - a[2][1] - b[2][0] + b[2][1]) / sqrt(2)
        self.assertAlmostEqual(diagonal_gap, .16, delta=1e-6)

    def test_short_diagonal_rejoins_long_runs(self):
        left = ((0., 0.), (8., 0.), (8.2, .2), (8.2, 10.))
        right = ((0., .3), (7.875736, .3), (7.9, .324264), (7.9, 10.))
        a, b = self._check(left, right)
        self.assertAlmostEqual(b[1][1] - a[1][1], .16)
        self.assertAlmostEqual(a[-2][0] - b[-2][0], .16)
        for path in (a, b):
            self.assertAlmostEqual(path[3][1] - path[2][1], path[3][0] - path[2][0])
            self.assertGreater(path[3][0], path[2][0])

    def test_reversed_path_with_multiple_detours(self):
        extra = ((16., .3), (17., 1.3), (19., 1.3), (20., .3), (30., .3))
        first, straight = prepare_paths((_DETOUR[:-1] + extra)[::-1], ((30., 0.), (0., 0.)))
        self.assertEqual(straight, ((30., 0.), (20., 0.), (16., 0.), (12., 0.), (8., 0.), (0., 0.)))
        active = runs(first, straight, .16)
        self.assertCountEqual([run.b for run in active], [0, 2, 4])
        result = route(straight, {run.b: -run.offset for run in active})
        self.assertEqual([point[1] for point in result].count(.07), 6)
