from __future__ import annotations

import math
import unittest

from xytd_cam.modules.line_geometry import BoardLayer, Feature
from xytd_cam.modules.line_width import _unbroken_sections, analyze_width
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union


def stroke(i, a, b, w=.05):
    path = LineString([a, b])
    return Feature("L", path.buffer(w / 2), path, w, "r", i)


def area(i, g, kind="P"):
    return Feature(kind, g, None, 0., "rect", i)


class WidthTests(unittest.TestCase):
    def analyze(self, *features, profile=None):
        board = BoardLayer("gtl", unary_union([f.geom for f in features]), features, profile)
        findings, self.mesh, incomplete = analyze_width(board)
        self.assertEqual(incomplete, [])
        self.necks = [f for f in findings if f.kind == "neck"]
        return [round(f.value, 7) for f in findings if f.kind == "width"]

    def test_isolated_and_single_ended(self):
        line = stroke(1, (0, 0), (3, 0), .003)
        self.assertEqual(self.analyze(line), [])
        self.assertEqual(self.analyze(line, area(2, box(-1, -1, .1, .1))), [.003])

    def test_short_between_pads(self):
        line = stroke(1, (0, 0), (1, 0), .004)
        self.assertEqual(self.analyze(line, area(2, box(0,-1,.5,1)),
                                     area(3, box(.50001,-1,1,1))), [.004])

    def test_fill_and_partial_cover(self):
        line = stroke(1, (0, 0), (1, 0), .025)
        self.assertEqual(self.analyze(line, area(2, box(-1,-1,2,1))), [])
        self.assertEqual(self.analyze(line, area(2, box(-1,.01,2,1))), [])
        self.assertEqual(self.analyze(line, area(2, box(-1,-1,.99,1))), [.025])
        self.assertEqual(self.analyze(line, area(2, box(-1,-1,.99,1)),
                                     profile=box(-1,-1,.9,1)), [])

    def test_fill_bundle(self):
        lines = [stroke(i, (0, i*.02), (1, i*.02), .03) for i in range(4)]
        self.assertEqual(self.analyze(*lines), [.09])

    def test_mesh_and_meander(self):
        grid = [stroke(i, (i, 0), (i, 2)) for i in range(3)]
        grid += [stroke(i+3, (0, i), (2, i)) for i in range(3)]
        self.assertEqual(self.analyze(*grid), [])
        self.assertEqual(self.mesh, set(range(6)))
        self.assertTrue(self.analyze(*grid[:3], stroke(4, (0,0),(1,0)), stroke(5,(1,2),(2,2))))
        self.assertFalse(self.mesh)

    def test_arc(self):
        path = LineString([(math.cos(i*.03), math.sin(i*.03)) for i in range(32)])
        arc = Feature("A", path.buffer(.025), path, .05, "r", 1)
        self.assertEqual(self.analyze(arc, area(2, Point(1,0).buffer(.1))), [.05])

    def test_segmented_mesh(self):
        grid = [stroke(i*2+j, (i,j), (i,j+1)) for i in range(3) for j in range(2)]
        grid += [stroke(6+i*2+j, (j,i), (j+1,i)) for i in range(3) for j in range(2)]
        self.assertEqual(self.analyze(*grid), [])
        self.assertEqual(self.mesh, set(range(12)))
        self.assertEqual(self.analyze(*grid, stroke(12,(2,1),(3,1))), [.05])
        self.assertNotIn(12, self.mesh)

    def test_dense_overlapping_raster_is_neither_mesh_nor_thin_lines(self):
        rows = [stroke(i, (0, i*.1), (.4, i*.1), .11) for i in range(5)]
        columns = [stroke(i+5, (i*.1, 0), (i*.1, .4), .11) for i in range(5)]
        self.assertEqual(self.analyze(*rows, *columns), [])
        self.assertFalse(self.mesh)

    def test_complex_surface_is_not_silently_ignored(self):
        region = area(1, Point(0, 0).buffer(1, resolution=150), "S")
        result, _, missing = analyze_width(BoardLayer("gtl", region.geom, (region,)))
        self.assertFalse(result)
        self.assertIn("复核", missing[0])

    def test_dense_fill_with_fine_round_caps_and_exposed_lead(self):
        strokes = [stroke(i, (0, i*.1), (4 if i == 3 else .6, i*.1), .11) for i in range(7)]
        strokes += [stroke(7+i, (i*.1, 0), (i*.1, .6), .11) for i in range(7)]
        features = [Feature(f.kind, f.path.buffer(.055, resolution=256), f.path, f.width,
                            f.symbol, f.index) for f in strokes]
        self.assertGreater(len(unary_union([f.geom for f in features]).exterior.coords), 512)
        self.assertEqual(self.analyze(*features), [.11])

    def test_scanline_rejects_span_across_a_thin_slot(self):
        copper = box(0,0,2,1).difference(box(.8,.3,1.2,.300001))
        rails = [(0, 2, 0), (0, 2, 1)]
        self.assertFalse(list(_unbroken_sections(copper, rails, 0)))
        self.assertEqual(list(_unbroken_sections(box(0,0,2,1), rails, 0)), [(0,2,0,1)])

    def test_surface(self):
        flat = area(1, box(0,0,1,.05), "S")
        taper = area(1, Polygon([(0,0),(2,0),(2,.05),(0,.25)]), "S")
        pad = area(2, box(-.2,-.2,.1,.3))
        self.assertEqual(self.analyze(flat), [])
        self.assertEqual(self.analyze(flat, pad), [.05])
        self.assertLess(self.analyze(taper, pad)[0], .051)

    def test_short_surface_with_covered_midpoint(self):
        pads = [area(1, box(-1,-1,1,1)), area(2, box(1.005,-1,3,1))]
        connector = area(3, box(0,.3,1.4,.35), "S")
        self.assertEqual(self.analyze(*pads, connector), [.05])

    def test_pad_teardrop_and_internal_filler(self):
        pad = area(1, Point(0,0).buffer(.3))
        drop = area(2, Polygon([(0,-.22),(.65,-.05),(.65,.05),(0,.22)]), "S")
        trace = stroke(3, (0,0), (2,0), .1)
        filler = stroke(4, (0,0), (.48,.055), .012)
        self.assertEqual(self.analyze(pad, drop, trace, filler), [.1])

    def test_negative_nick_in_a_trace(self):
        cut = box(.506,.01,.508,1)
        f = stroke(1, (0,0), (1,0), .05)
        clipped = Feature("L", f.geom.difference(cut), f.path, f.width, "r", 1)
        self.assertEqual(min(self.analyze(clipped, area(2,Point(0,0).buffer(.1)))), .035)

    def test_neck(self):
        copper = unary_union([box(0,0,1,1), box(1,.4,1.3,.44), box(1.3,0,2.3,1)])
        self.assertEqual(self.analyze(area(1, copper, "S")), [])
        self.assertEqual([round(f.value, 6) for f in self.necks], [.04])

    def test_non_overlapping_duplicates(self):
        self.assertEqual(self.analyze(stroke(1,(0,0),(1,0)), stroke(2,(1,0),(2,0))), [.05])
