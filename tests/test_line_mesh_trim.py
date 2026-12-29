"""裁切网格只省略本体，网格边缘、引线和孔内异网仍可测。"""

import unittest
from dataclasses import replace

from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from xytd_cam.modules.line_check.geometry import BoardLayer, Feature
from xytd_cam.modules.line_check.spacing import analyze_spacing
from xytd_cam.modules.line_check.width import analyze_width
from xytd_cam.modules.line_check.width_mesh import _mesh_holes


def _line(index, a, b):
    path = LineString([a, b])
    return Feature("L", path.buffer(.025), path, .05, "r", index)


def _layer(*features):
    return BoardLayer("gtl", unary_union([f.geom for f in features]), features)


def _clipped(end=3):
    rows = [_line(i, (0, i), (end if i == 0 else 3 if i == 1 else 2, i)) for i in range(3)]
    return rows + [_line(i + 3, (i, 0), (i, 2 if i < 3 else 1)) for i in range(4)]


def _holes(shape, n):
    holes = [translate(shape, i, j).exterior for i in range(n) for j in range(n)]
    return Polygon(box(-.5, -.5, n - .5, n - .5).exterior, holes)


class TrimMeshTests(unittest.TestCase):
    def test_clipped_mesh_two_intersection_edge_and_lead(self):
        for angle in (0, 37):
            for end in (3, 4):
                with self.subTest(angle=angle, end=end):
                    lines = [replace(f, geom=rotate(f.geom, angle, origin=(0, 0)),
                                     path=rotate(f.path, angle, origin=(0, 0))) for f in _clipped(end)]
                    findings, mesh, errors = analyze_width(_layer(*lines))
                    self.assertFalse(errors)
                    self.assertEqual(mesh, set(range(0 if end == 3 else 1, 7)))
                    self.assertEqual([(r.kind, round(r.value, 6)) for r in findings],
                                     [] if end == 3 else [("width", .05)])

    def test_negative_clip_counts_only_remaining_intersections(self):
        lines = _clipped()
        full = _line(6, (3, 0), (3, 2))
        lines[-1] = replace(full, geom=full.geom.intersection(box(2, -1, 4, 1)))
        findings, mesh, errors = analyze_width(_layer(*lines))
        self.assertEqual((findings, errors), ([], []))
        self.assertEqual(mesh.partial[6], (0., 1.))

    def test_parallel_bus_and_open_or_irregular_cells_are_not_mesh(self):
        rows = [_line(i, (0, i), (4, i)) for i in range(4)]
        for xs in ((), (0, 1), (0, 1, 3)):
            features = rows + [_line(i + 4, (x, 0), (x, 3)) for i, x in enumerate(xs)]
            findings, mesh, errors = analyze_width(_layer(*features))
            self.assertFalse(mesh)
            self.assertFalse(errors)
            self.assertFalse(any("疑似网格" in r.note for r in findings))
            if xs:
                self.assertTrue(any(r.kind == "width" for r in findings))

    def test_clipped_mesh_preserves_distances_to_external_line_and_pad(self):
        for f, category in [
            (_line(8, (3.15, .2), (3.15, .8)), "l2l"),
            (Feature("P", box(3.125, .2, 3.3, .8), None, 0., "rect", 8), "p2c"),
        ]:
            layer = _layer(*_clipped(), f)
            findings, errors = analyze_spacing({"gtl": layer}, ("gtl",), {}, [])
            self.assertFalse(errors)
            self.assertEqual({r.category for r in findings}, {category})
            self.assertAlmostEqual(min(r.value for r in findings), .1)

    def test_periodic_holes_shapes_rotations_and_edge_budget(self):
        square = box(-.3, -.3, .3, .3)
        for shape in (square, box(-.35, -.2, .35, .2), rotate(square, 45), Point(0, 0).buffer(.35)):
            for n in (2, 12):
                poly = rotate(_holes(shape, n), 23)
                self.assertEqual(_mesh_holes(poly), set(range(n * n)))
                surface = Feature("S", poly, None, 0., "Surface", 1)
                findings, _, errors = analyze_width(_layer(surface))
                self.assertEqual((findings, errors), ([], []))

    def test_sparse_clearances_and_single_row_are_not_mesh(self):
        points = [(0, 0), (1, 0), (0, 1), (1.3, 1.5)]
        irregular = [(x, y) for x in (0, 1, 3) for y in (0, 1)]
        for centers in [points[:2], points[:3], points, irregular, [(i, 0) for i in range(6)]]:
            holes = [Point(x, y).buffer(.2).exterior for x, y in centers]
            self.assertFalse(_mesh_holes(Polygon(box(-1, -1, 7, 3).exterior, holes)))
