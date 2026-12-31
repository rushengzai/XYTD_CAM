"""差分线拓扑与自动配对，使用独立毫米坐标构造。"""
from __future__ import annotations

import unittest
from itertools import pairwise

from xytd_cam.modules.impedance.model import Line
from xytd_cam.modules.impedance.pairing import pair_lines


def _chain(*points):
    return tuple(Line(a, b, .1) for a, b in pairwise(points))


def _flat(y):
    return Line((0., y), (10., y), .1)


class ImpedancePairingTests(unittest.TestCase):
    def test_collinear_overlap_and_submicron_gap_preserve_indices(self):
        lines = (
            Line((10., .3), (4., .3), .1), Line((1., 0.), (0., 0.), .1),
            Line((4., .3), (3.7, .3), .1), Line((1.00026, 0.), (10., 0.), .1),
            Line((0., .3), (4., .3), .1),
        )
        pairs, issues = pair_lines(lines)
        self.assertFalse(issues)
        self.assertEqual(len(pairs), 1)
        a, b = pairs[0]
        self.assertEqual(a.points, ((0., 0.), (10., 0.)))
        self.assertEqual(b.points, ((0., .3), (10., .3)))
        self.assertEqual(a.ids, (1, 3))
        self.assertEqual(b.ids, (0, 2, 4))

    def test_multiple_pairs_unordered_and_one_unselected(self):
        lines = tuple(_flat(y) for y in (.65, 0., 2., .8, .15))
        pairs, issues = pair_lines(lines)
        self.assertEqual([(a.ids, b.ids) for a, b in pairs], [((1,), (4,)), ((0,), (3,))])
        self.assertEqual([issue.ids for issue in issues], [(2,)])

    def test_equidistant_and_isolated(self):
        for ys in ((.2, 0., .4), (.4, .2, .6, 0.), (0., 1.2)):
            with self.subTest(ys=ys):
                pairs, issues = pair_lines(tuple(_flat(y) for y in ys))
                self.assertFalse(pairs)
                self.assertEqual(len(issues), len(ys))

    def test_short_intervening_line_blocks_spanning_pair(self):
        lines = (_flat(0.), _flat(.4), Line((1., .2), (3., .2), .1))
        pairs, issues = pair_lines(lines)
        self.assertFalse(pairs)
        self.assertEqual(len(issues), 3)

    def test_no_merge_when_centerlines_discontinuous_or_ambiguous(self):
        for broken in (
            _chain((0., 0.), (3., 0.)) + _chain((3.001, 0.), (9., 0.)),
            _chain((0., 0.), (3., 0.)) + _chain((3.0001, .0001), (9., .0001)),
            _chain((0., 0.), (3., 0.)) + _chain((1., 0.), (1., -1.)),
            _chain((0., 0.), (3., -1.), (3., 0.), (0., -1.)),
            _chain((0., 0.), (3., 0.), (3., -1.), (0., 0.)),
            _chain((0., 0.), (3., 0.), (1., -.1)),
            _chain((0., 0.), (0., 0.)),
        ):
            with self.subTest(broken=broken):
                pairs, issues = pair_lines(broken + (_flat(.3),))
                self.assertFalse(pairs)
                self.assertEqual(len(issues), 2)
                self.assertIn(tuple(range(len(broken))), [issue.ids for issue in issues])

    def test_detour_and_opposite_input_direction(self):
        lines = (_flat(0.),) + _chain((10., .2), (6., .2), (5., 1.2), (4., .2), (0., .2))
        pairs, issues = pair_lines(lines)
        self.assertFalse(issues)
        self.assertEqual(pairs[0][1].points[2], (5., 1.2))
        self.assertEqual(pairs[0][1].points[-1], (10., .2))

    def test_diagonal_pair_and_vertical_pair_with_fanout(self):
        diagonal = _chain((10., 10.), (0., 0.)) + _chain((0., .3), (10., 10.3))
        vertical = (_chain((15., 0.), (15., 9.), (16., 10.))
                    + _chain((14.8, 10.), (14.8, 1.), (13.8, 0.)))
        pairs, issues = pair_lines(diagonal + vertical)
        self.assertFalse(issues)
        self.assertEqual(len(pairs), 2)
        for a, b in pairs:
            self.assertLess(a.points[0][1], a.points[-1][1])
            self.assertLess(b.points[0][1], b.points[-1][1])

    def test_invalid_data(self):
        self.assertEqual(pair_lines(()), ((), ()))
        with self.assertRaises(ValueError):
            pair_lines((Line((0., 0.), (1., 1.), 0.),))


if __name__ == "__main__":
    unittest.main()
