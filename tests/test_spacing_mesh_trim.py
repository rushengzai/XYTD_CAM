"""网孔建边及原生快照同网冲突的局部核对。"""

import unittest

from shapely.geometry import Point, Polygon, box

from xytd_cam.modules.line_check.spacing_edges import _Index, _edges, _networks, _same_at

if __package__:
    from .spacing_fixtures import board, scan
else:
    from spacing_fixtures import board, scan


def mesh():
    holes = [box(x+.1, y+.1, x+.9, y+.9).exterior for x in range(3) for y in range(3)]
    return Polygon(box(0, 0, 3, 3).exterior, holes)


def mesh_edges(layer, same=False):
    islands = _networks({"gtl": layer}, [])["gtl"]
    if same:
        islands = [(p, 1) for p, _ in islands]
    index = _Index((f.geom, f) for f in layer.features)
    return [e for e in _edges(layer, islands, index) if e.kind == "S"]


class MeshSpacingTests(unittest.TestCase):
    def test_only_occupied_different_net_holes_are_split_into_edges(self):
        layer = board(("S", mesh()))
        self.assertEqual(len(mesh_edges(layer)), 4)
        self.assertEqual(scan(layer), [])
        layer = board(("S", mesh()), ("P", box(1.15, 1.4, 1.35, 1.6)))
        edges = mesh_edges(layer)
        self.assertEqual(len(edges), 8)
        self.assertEqual(sum(bool(e.ring) for e in edges), 4)
        self.assertEqual(len(mesh_edges(layer, same=True)), 4)

    def test_external_and_enclosed_features_keep_exact_copper_clearance(self):
        for kind, category in (("P", "p2c"), ("L", "c2l"), ("S", "c2c")):
            for left, gap in ((1.15, .05), (3.073, .073)):
                with self.subTest(kind=kind, left=left):
                    layer = board(("S", mesh()), (kind, box(left, 1.4, left+.2, 1.6)))
                    result = min(scan(layer), key=lambda item: item.value)
                    self.assertEqual((result.kind, result.category), ("spacing", category))
                    self.assertAlmostEqual(result.value, gap, places=12)
                    self.assertAlmostEqual(result.x, left-gap/2, places=12)
                    self.assertAlmostEqual(result.y, 1.5, places=12)

    def test_snapshot_requires_opposite_sides_of_one_unambiguous_network(self):
        left = box(-1, -1, -.05, 1)
        right = box(.05, -1, 1, 1)
        slot = left.union(right).union(box(-1, .5, 1, 1))
        for records, expected in (
            ([(slot, 1)], True),
            ([(left, 1), (right, 1)], True),
            ([(left, 1)], False),
            ([(left, 1), (right, 2)], False),
            ([(slot, 1), (box(-.01, .05, .01, .2), 2)], False),
            ([(slot, 1), (box(-.01, .03, .01, .2), 1)], False),
        ):
            with self.subTest(records=records):
                index = _Index((poly, (poly, key)) for poly, key in records)
                self.assertEqual(_same_at(index, Point(0, 0), .1, .0001), expected)
                self.assertFalse(_same_at(index, Point(0, 0), .15, .0001))
