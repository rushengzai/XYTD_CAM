import unittest
from unittest.mock import patch

from shapely import union_all
from shapely.geometry import LineString, Point, box

from xytd_cam.modules.line_check.geometry import BoardLayer, Feature
from xytd_cam.modules.line_check.width import _raster_sections, analyze_width


def _layer(surface, *pads):
    features = (Feature("S", surface, None, 0., "surface", 0),) + tuple(
        Feature("P", pad, None, 0., "rect", i) for i, pad in enumerate(pads, 1)
    )
    return BoardLayer("t", union_all([surface, *pads]), features)


class TrimmedWidthTests(unittest.TestCase):
    def test_dense_perforations_bypass_edge_pairing(self):
        holes = [Point(x, y).buffer(.4, quad_segs=16) for x in range(1, 17) for y in range(1, 17)]
        mesh = box(0, 0, 17, 17).difference(union_all(holes))
        with patch("xytd_cam.modules.line_check.width._surface_spans") as spans:
            findings, _, errors = analyze_width(_layer(mesh))
        spans.assert_not_called()
        self.assertEqual((findings, errors), ([], []))

    def test_separate_surface_trace_survives_mesh_in_same_feature(self):
        holes = [box(x - .4, y - .4, x + .4, y + .4) for x in (1, 2) for y in (1, 2)]
        mesh = box(0, 0, 3, 3).difference(union_all(holes))
        trace = box(4, 1, 6, 1.07)
        layer = _layer(mesh.union(trace), box(3.9, .9, 4.1, 1.2))
        findings, _, errors = analyze_width(layer)
        self.assertEqual(errors, [])
        hit, = findings
        self.assertEqual(hit.kind, "width")
        self.assertAlmostEqual(hit.value, .07)
        self.assertGreater(hit.x, 4.1)

    def test_few_clearances_do_not_hide_single_ended_trace(self):
        shape = box(0, 0, 3, 3).union(box(3, 1, 5, 1.1))
        for x, y in ((.5, .5), (1, 2), (2, 1)):
            shape = shape.difference(box(x, y, x + .2, y + .2))
            findings, _, errors = analyze_width(_layer(shape))
            self.assertEqual(errors, [])
            self.assertTrue(all(f.kind == "width" for f in findings))
            hit, = [f for f in findings if f.x > 3]
            self.assertAlmostEqual(hit.value, .1)

    def test_raster_bridge_is_not_relabelled_as_trace(self):
        path = LineString([(1, .5), (2, .5)])
        bar = box(1, .45, 2, .55)
        stroke = Feature("L", bar, path, .1, "rect", 1)
        for blocks in ([box(0, 0, 1, 1)], [box(0, 0, 1, 1), box(2, 0, 3, 1)]):
            board = BoardLayer("t", union_all([bar, *blocks]), (stroke,))
            errors = []
            strips = list(_raster_sections(board, (stroke,), errors))
            self.assertEqual(errors, [])
            self.assertEqual([s.kind for s in strips], ["width"] if len(blocks) == 1 else [])
