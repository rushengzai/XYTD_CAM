from __future__ import annotations

import math
import random
import unittest
from unittest.mock import patch

from xytd_cam.modules.line_geometry import BoardLayer, Feature, build_layer
from xytd_cam.modules.line_width import _cuts, _surface_pairs, _unbroken_sections, analyze_width
from shapely.affinity import rotate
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

    def test_straight_end_stations_match_full_projection(self):
        # 两端与走线重合，紧邻中间的两个交点仍分别投影，侧边各用自己的精确里程。
        for a, b in [((.3, .4), (3.3, 4.4)), ((3.3, 4.4), (.3, .4))]:
            path = LineString([a, b])
            near = [box(-1, -1, 1.8, 6), box(1.80000001, -1, 6, 6)]
            expected = {0., path.length}
            dx, dy = (b[0] - a[0]) / 5, (b[1] - a[1]) / 5
            for offset in (0., .031, -.031):
                edge = LineString([(x - dy*offset, y + dx*offset) for x, y in (a, b)])
                for geom in near:
                    for point in edge.intersection(geom).coords:
                        expected.add(edge.project(Point(point)))
            self.assertEqual(_cuts(path, near, .031), sorted(expected))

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

    def test_mesh_exits_keep_both_ends_of_reversed_strokes(self):
        columns = [stroke(i, (i, 0), (i, 2)) for i in range(3)]
        for split in (True, False):
            with self.subTest(split=split):
                ends = [(-1, 0), (0, 2), (2, 3)] if split else [(-1, 3)]
                grid = columns + [stroke(3 + i*3 + j, (b, i), (a, i))
                                  for i in range(3) for j, (a, b) in enumerate(ends)]
                self.assertEqual(self.analyze(*grid), [.05] * 6)
                self.assertEqual(self.analyze(*grid, profile=box(0, -1, 2, 3)), [])
                self.assertEqual(self.analyze(*grid, profile=box(2.1, -1, 2.5, 3)), [.05] * 3)

    def test_rotated_mesh_exits_with_roundoff_at_crossings(self):
        dx, dy = math.cos(.1), math.sin(.1)

        def point(x, y):
            return x*dx-y*dy, y*dx+x*dy

        grid = [stroke(i, point(i*.09, 0), point(i*.09, .18)) for i in range(3)]
        grid += [stroke(i+3, point(0, i*.09), point(1 if i else .18, i*.09)) for i in range(3)]
        self.assertEqual(self.analyze(*grid), [.05, .05])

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

    def test_surface_projection_sweep_keeps_exhaustive_pairs(self):
        # 包含接近分组边界、跨越 ±π 和方向相近但并非平行的短边。
        rng = random.Random(53887)
        edges = []
        for i in range(240):
            angle = (i % 64 - 32) * math.pi / 32 + rng.uniform(-.05, .05)
            dx, dy = math.cos(angle), math.sin(angle)
            t = rng.uniform(-.4, .4)
            a = dy + dx * t, -dx + dy * t
            length = rng.uniform(.01, .3)
            b = a[0] + length * dx, a[1] + length * dy
            edges.append((a, b, (dx, dy)))
        candidates = list(_surface_pairs(edges, 4., {}))
        self.assertEqual(len(set(candidates)), len(candidates))
        self.assertLess(len(candidates), len(edges) * (len(edges) - 1) // 2)
        required = set()
        for i, (a, b, (dx, dy)) in enumerate(edges):
            for j, (c, e, (rx, ry)) in enumerate(edges[i + 1:], i + 1):
                if dx * rx + dy * ry > -.9:
                    continue
                def project(p):
                    return p[0] * (dx - rx) + p[1] * (dy - ry)
                if min(project(b), project(c)) > max(project(a), project(e)) + 1e-8:
                    required.add((i, j))
        self.assertTrue(required)
        self.assertFalse(required.difference(candidates))

    def test_complex_surface_neck_and_taper_match_small_contour(self):
        profile = box(1.1, 0, 1.2, 1)
        for taper in (False, True):
            bridge = Polygon([(1,.4), (1.3,.4), (1.3,.44), (1,.48 if taper else .44)])
            shape = unary_union([box(0,0,1,1), bridge, box(1.3,0,2.3,1)])
            cut = Point(.5,.5).buffer(.22, resolution=180)
            self.assertGreater(len(cut.exterior.coords) - 1, 512)
            for angle in (0, 37):
                results = []
                for geom in (shape, shape.difference(cut)):
                    copper = rotate(geom, angle, origin=(0,0))
                    clip = rotate(profile, angle, origin=(0,0))
                    board = BoardLayer("gtl", copper, (area(0, copper, "S"),), clip)
                    rows, _, missing = analyze_width(board)
                    self.assertEqual(missing, [])
                    self.assertEqual(len(rows), 1)
                    hit = rows[0]
                    self.assertEqual(hit.kind, "width" if taper else "neck")
                    self.assertTrue(clip.buffer(1e-9).covers(Point(hit.x, hit.y)))
                    pt = rotate(Point(hit.x, hit.y), -angle, origin=(0,0))
                    self.assertAlmostEqual(pt.x, 1.2 if taper else 1.15)
                    self.assertAlmostEqual(hit.value, .053215211 if taper else .04)
                    self.assertAlmostEqual(hit.span, 0. if taper else .1)
                    results.append((hit.x, hit.y, hit.value, hit.span))
                for small, complex_value in zip(*results):
                    self.assertAlmostEqual(complex_value, small, places=9)

    def test_surface_hole_splits_continuous_width_at_its_projection(self):
        for x in (2., 5.):
            copper = box(0,0,10,.1).difference(Point(x,.05).buffer(.03, resolution=130))
            board = BoardLayer("gtl", copper, (area(0, copper, "S"),))
            rows, _, missing = analyze_width(board)
            self.assertEqual(missing, [])
            self.assertEqual(len(rows), 2)
            for hit, (lo, hi) in zip(sorted(rows, key=lambda f: f.x), [(0, x-.03), (x+.03, 10)]):
                self.assertEqual(hit.kind, "width")
                self.assertAlmostEqual(hit.value, .1)
                self.assertAlmostEqual(hit.x, (lo + hi) / 2)
                self.assertAlmostEqual(hit.y, .05)
                self.assertAlmostEqual(hit.span, hi - lo)

    def test_surface_hole_winding_does_not_hide_remaining_copper(self):
        outer = box(0,0,10,.1).exterior
        hole = list(box(2,.02,2.3,.07).exterior.coords)
        for ring in (hole, hole[::-1]):
            copper = Polygon(outer, holes=[ring])
            self.assertEqual(sorted(self.analyze(area(0, copper, "S"))), [.02, .03, .1, .1])

    def test_short_neck_keeps_probes_exactly_on_surface_bounds(self):
        for delta in (-1e-7, 0., 1e-7):
            h = .25 * .7 + delta
            copper = unary_union([box(0, -h, .4, h), box(.4, -.125, .55, .125), box(.55, -h, 1, h)])
            self.assertEqual(self.analyze(area(0, copper, "S"), profile=box(.41, -.3, .54, .3)), [])
            self.assertEqual([f.value for f in self.necks], [] if delta < 0 else [.25])
            if self.necks:
                self.assertAlmostEqual(self.necks[0].span, .13)

    def test_multipart_surface_reuses_copper_and_measures_each_part(self):
        parts = unary_union([box(0, i, 1, i+.1) for i in range(12)])
        pads = [area(i+1, Point(0, i+.05).buffer(.2)) for i in range(12)]
        with patch("xytd_cam.modules.line_width.unary_union", wraps=unary_union) as merge:
            self.assertEqual(self.analyze(area(0, parts, "S"), *pads), [.1] * 12)
        merge.assert_called_once()

    def test_surface_collinear_subdivision_preserves_short_trace(self):
        n = 320
        points = [(i/n,0) for i in range(n+1)] + [(1-i/n,.05) for i in range(n+1)]
        # 闭合点也在直边中间。
        strip = Polygon(points[100:] + points[:100])
        pad = box(-.2,-.2,.1,.3)
        for angle in (0, 37):
            trace, contact = (rotate(g, angle, origin=(0,0)) for g in (strip, pad))
            features = area(0, trace, "S"), area(1, contact)
            rows, _, missing = analyze_width(BoardLayer("gtl", trace.union(contact), features))
            self.assertEqual(missing, [])
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].kind, "width")
            self.assertAlmostEqual(rows[0].value, .05)
            self.assertAlmostEqual(rows[0].span, .9)
            pt = rotate(Point(rows[0].x, rows[0].y), -angle, origin=(0,0))
            self.assertAlmostEqual(pt.x, .55)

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

    def test_surface_index_keeps_side_contacts_and_short_exposed_intervals(self):
        # 两侧交替覆盖但不碰轴线，留下两段 0.00001 mm 的桥。另一个焊盘仅覆盖轴线。
        for kind in ("L", "P"):
            for angle in (0, 31):
                with self.subTest(kind=kind, angle=angle):
                    shapes = [("S", box(0, 0, 10, .1))]
                    shapes += [("P", box(i+.2, .08, i+.7, .2)) for i in range(10)]
                    shapes += [(kind, box(4.70001, -.08, 5.19999, .01)), ("P", box(8.8, .02, 9, .08))]
                    features = tuple(area(i, rotate(g, angle, origin=(0, 0)), k)
                                     for i, (k, g) in enumerate(shapes))
                    profile = rotate(box(4.5, -.1, 9.3, .3), angle, origin=(0, 0))
                    copper = unary_union([f.geom for f in features])
                    rows, _, errors = analyze_width(BoardLayer("gtl", copper, features, profile))
                    self.assertEqual(errors, [])
                    self.assertEqual([(r.kind, round(r.value, 7)) for r in rows], [("width", .1)] * 7)
                    spans = sorted((round(rotate(Point(r.x, r.y), -angle, origin=(0, 0)).x, 7),
                                    round(r.span, 7)) for r in rows)
                    self.assertEqual(spans, [(4.700005, .00001), (5.199995, .00001), (5.95, .5),
                                             (6.95, .5), (7.95, .5), (8.75, .1), (9.1, .2)])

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

        trace = "#P 0 0 r8 P 0\n#P .1 0 r8 P 0\n#L 0 0 .1 0 r4 P 0\n"
        for outer, inner, expected in [(.004, .001, .0762), (.004, -.001, .0254),
                                       (-.004, .001, .0254)]:
            with self.subTest(outer=outer, inner=inner):
                nick = (f"#S N 0\n#OB .040 {outer} I\n#OS .040 {inner}\n"
                        f"#OS .044 {inner}\n#OS .044 {outer}\n#OE\n#SE")
                board = build_layer("gtl", trace + nick)
                findings, _, missing = analyze_width(board)
                self.assertEqual(missing, [])
                measure = min((f for f in findings if f.kind == "width"), key=lambda f: f.value)
                self.assertAlmostEqual(measure.value, expected)
                self.assertAlmostEqual(measure.x, .042 * 25.4)
                self.assertTrue(board.copper.contains(Point(measure.x, measure.y)))

    def _notched_trace(self, cut, *others, profile=None):
        f = stroke(1, (0, 0), (1, 0), .1)
        trace = Feature("L", f.geom.difference(cut), f.path, f.width, "r", 1)
        features = (trace, area(2, Point(0, 0).buffer(.1)), area(3, Point(1, 0).buffer(.1))) + others
        board = BoardLayer("gtl", unary_union([g.geom for g in features]), features, profile)
        findings, _, missing = analyze_width(board)
        self.assertEqual(missing, [])
        for finding in findings:
            if finding.kind == "width":
                self.assertTrue(board.copper.covers(Point(finding.x, finding.y)))
        return findings

    def test_negative_nick_ignores_disconnected_copper(self):
        cut = box(.4, -.0292, .6, 1)
        island = box(.44, .019, .56, .021)
        for nick, extra in [(cut.difference(island), []), (cut, [area(4, island)])]:
            findings = self._notched_trace(nick, *extra)
            minimum = min(item.value for item in findings if item.kind == "width")
            self.assertAlmostEqual(minimum, .0208)
        # 贯穿断口的两侧仍各自连到焊盘，不能跨断口合并，断口内孤立残片也不能计入。
        full = box(.4, -1, .6, 1).difference(box(.48, -.002, .52, .002))
        pieces = [f for f in self._notched_trace(full) if f.kind == "width"]
        self.assertEqual(len(pieces), 2)
        for f in pieces:
            self.assertAlmostEqual(f.value, .1)
            self.assertLessEqual(f.span, .4)

    def test_negative_nick_taper_and_profile(self):
        for depth in (-.03, .01):
            with self.subTest(depth=depth):
                taper = Polygon([(.35, .08), (.521, depth), (.65, .08)])
                item = min(self._notched_trace(taper), key=lambda f: f.value)
                self.assertAlmostEqual(item.value, .05 + depth)
                self.assertAlmostEqual(item.x, .521)
                self.assertAlmostEqual(item.y, (depth - .05) / 2)

        nick = box(.4, -.02, .6, 1)
        self.assertEqual(self._notched_trace(nick, profile=box(.45, -.01, .55, .1)), [])
        visible = self._notched_trace(nick, profile=box(.45, -.1, .55, -.01))
        self.assertEqual(len(visible), 1)
        self.assertAlmostEqual(visible[0].value, .03)
        self.assertAlmostEqual(visible[0].span, .1)

    def test_negative_slot_with_two_possible_paths_needs_review(self):
        items = self._notched_trace(box(.4, -.02, .6, .01))
        self.assertTrue(any(f.kind == "review" for f in items))
        self.assertFalse(any(f.kind == "width" and f.value < .099 for f in items))

    def test_negative_taper_on_diagonal_and_pad_refill(self):
        f = stroke(1, (0, 0), (1, 0), .1)
        taper = Polygon([(.35, .08), (.521, .01), (.65, .08)])
        trace = Feature("L", rotate(f.geom.difference(taper), 45, origin=(0, 0)),
                        rotate(f.path, 45, origin=(0, 0)), .1, "r", 1)
        self.assertAlmostEqual(min(self.analyze(trace, area(2, Point(0, 0).buffer(.1)))), .06)
        covered = self._notched_trace(box(.45, -.02, .55, 1), area(4, Point(.5, 0).buffer(.09)))
        self.assertEqual(len(covered), 2)
        self.assertTrue(all(abs(f.value - .1) < 1e-7 for f in covered))

    def test_neck(self):
        copper = unary_union([box(0,0,1,1), box(1,.4,1.3,.44), box(1.3,0,2.3,1)])
        self.assertEqual(self.analyze(area(1, copper, "S")), [])
        self.assertEqual([round(f.value, 6) for f in self.necks], [.04])

    def test_non_overlapping_duplicates(self):
        self.assertEqual(self.analyze(stroke(1,(0,0),(1,0)), stroke(2,(1,0),(2,0))), [.05])
