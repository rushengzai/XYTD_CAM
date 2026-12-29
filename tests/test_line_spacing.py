import math
import unittest
from dataclasses import replace
from unittest.mock import patch

import xytd_cam.modules.line_check.spacing as line_spacing
from xytd_cam.modules.line_check.analysis import Inspection
from xytd_cam.modules.line_check.geometry import Finding, TOL
from xytd_cam.modules.line_check.spacing import analyze_spacing
from shapely import STRtree
from shapely.affinity import rotate
from shapely.geometry import LineString, Point, Polygon, box

if __package__:
    from .spacing_fixtures import board, mesh_paths, mesh_scan, scan
else:
    from spacing_fixtures import board, mesh_paths, mesh_scan, scan


class SpacingTests(unittest.TestCase):
    def test_ring_direction_matches_closed_shapely_rings(self):
        shell = [(0., 0.), (5., 1.), (4., 3.), (1., 4.)]
        hole = [(1., 1.), (1., 2.), (2., 2.), (2., 1.)]
        for offset in (0., 50000.):
            for ring in (shell, hole, shell[::-1], hole[::-1]):
                boundary = Polygon([(x+offset, y-offset) for x, y in ring]).exterior
                self.assertEqual(line_spacing._ring_ccw(list(boundary.coords)), boundary.is_ccw)

    def test_curve_bounds_require_real_endpoint_witnesses(self):
        def curve(points):
            geom = LineString(points)
            return line_spacing._Edge(geom, 1, points[0], points[-1], None, None, geom.bounds,
                                      "L", 1, 0, straight=False, ccw=True)

        a = curve([(-2., -1.), (-1., -.25), (0., 0.)])
        for reverse in (False, True):
            for witness in (False, True):
                points = [(.03, .04 if witness else .08), (.05, .06), (.08, .09)]
                b = curve(points[::-1] if reverse else points)
                p, q = line_spacing.nearest_points(a.geom, b.geom)
                expected = (p.coords[0], q.coords[0], 0.)
                with patch.object(line_spacing, "nearest_points", wraps=line_spacing.nearest_points) as exact:
                    self.assertEqual(line_spacing._shortest(a, b, p.distance(q)), expected)
                    self.assertEqual(exact.called, not witness)

    def test_point_search_preserves_radius_boundary_and_retries_far_diagonal(self):
        nearest = line_spacing.nearest_points
        measure = line_spacing._measure

        def observe(layer, a, b, copper, radius):
            nonlocal current_radius
            current_radius = radius
            return measure(layer, a, b, copper, radius)

        def record(a, b):
            calls.add(round(current_radius, 4))
            return nearest(a, b)

        # 两角的横纵差都落在第一轮搜索框内。临界点仍取坐标，明显超出时留到下一轮。
        for gap, expected in ((.0401, {1}), (.040100001, {1, 2}), (.049, {2})):
            layer = board(("P", box(-1, -1, 0, 0)), ("P", box(.6*gap, .8*gap, 1, 1)))
            calls, rounds, current_radius = set(), [], None
            with self.subTest(gap=gap), patch.object(line_spacing, "nearest_points", record), \
                    patch.object(line_spacing, "_measure", observe):
                rows, errors = analyze_spacing({"gtl": layer}, ("gtl",), {}, [], stats=rounds)
                self.assertEqual(errors, [])
                self.assertEqual(calls, {round(rounds[i-1].radius, 4) for i in expected})
                self.assertEqual(len(rows), 1)
                self.assertAlmostEqual(rows[0].value, gap, places=12)
                self.assertAlmostEqual(rows[0].x, .3*gap, places=12)
                self.assertAlmostEqual(rows[0].y, .4*gap, places=12)

    def test_single_net_skips_nearest_points(self):
        layer = board(("S", box(-1, -1, 1, 1).difference(box(0, 0, 2, 2))))
        with patch.object(line_spacing, "nearest_points", wraps=line_spacing.nearest_points) as nearest:
            self.assertEqual(scan(layer), [])
        nearest.assert_not_called()

    def test_categories_and_unbounded_search(self):
        for kinds, category in [("PP","p2p"),("PS","p2c"),("SS","c2c"),("LL","l2l"),("AS","c2l")]:
            with self.subTest(kinds=kinds):
                values = scan(board((kinds[0], box(0,0,1,1)), (kinds[1], box(0,3,1,4))))
                self.assertEqual(len(values), 1, values)
                self.assertEqual(values[0].category, category)
                self.assertAlmostEqual(values[0].value, 2.)
                self.assertAlmostEqual(values[0].span, 1.)

    def test_touching_pads_and_actual_gap(self):
        items = [("P",box(0,0,1,1)), ("P",box(.9,0,1.3,1))]
        self.assertFalse(scan(board(*items)))
        values = scan(board(*items, ("P",box(1.301,0,2,1))))
        self.assertAlmostEqual(min(v.value for v in values), .001)

    def test_same_net_slot_and_grid(self):
        layer = board(("L", box(0,0,2,.1)), ("L",box(0,.125,2,.225)), ("L",box(0,.1,.1,.125)))
        self.assertEqual(scan(layer), [])
        self.assertFalse(scan(layer, (0,1,2)))

    def test_custom_pad_short_slot_walls_survive_collinear_splits(self):
        # 槽口由 0.045 mm 收窄至 0.030 mm，两段短直壁接半圆，未分段时和中间加点时同铜面。
        def xy(x, y):
            return f"{x/25.4:.16f} {y/25.4:.16f}"

        for length in (.014, .008):
            end = .04 + length
            mid = .04 + length/2
            original = None
            clipped = box(mid-.002, -1, mid+.002, 1)
            for split, profile, span in ((False, None, length), (True, None, length), (True, clipped, .004)):
                with self.subTest(length=length, split=split, span=span):
                    upper = [(.24, 0), (.24, .24), (0, .24), (0, .1425), (.04, .135)]
                    lower = [(.04, .105), (0, .0975)]
                    if split:
                        upper.append((mid, .135))
                        lower.insert(0, (mid, .105))
                    upper.append((end, .135))
                    rows = ["### Symbol - part features data ###", "#S P 0", "#OB 0 0 I"]
                    rows.extend("#OS " + xy(*p) for p in upper)
                    rows.append(f"#OC {xy(end, .105)} {xy(end, .12)} Y")
                    rows.extend("#OS " + xy(*p) for p in lower)
                    run = Inspection("j", "edit", ("gtl",), spacing_limit_mm=.040)
                    run.profile = profile
                    run._symbols["part"] = "\n".join(rows + ["#OE"])
                    run.raw["gtl"] = "#P 0 0 part P 0 0 N"
                    layer = run.boards["gtl"] = run._build("gtl")
                    if original is not None:
                        self.assertTrue(layer.copper.equals(original))
                    original = layer.copper
                    run.calculate([])
                    report = run.result({}, "0.254")
                    self.assertEqual(report.states, ("检查通过",))
                    self.assertEqual(report.warning_level, "success")
                    self.assertEqual(report.findings, ())
                    # 同网不出报告，仍直接核对分段与裁切后真实槽壁的测距精度。
                    index = line_spacing._Index((f.geom, f) for f in layer.features)
                    edges = line_spacing._edges(layer, [(layer.copper, 0)], index)
                    walls = [e for e in edges if e.straight and
                             any(e.geom.distance(Point(mid, y)) < 1e-9 for y in (.105, .135))]
                    self.assertEqual(len(walls), 2)
                    p, q, overlap = line_spacing._shortest(*walls, .04)
                    self.assertAlmostEqual(math.dist(p, q), .03)
                    self.assertAlmostEqual(overlap, span)
                    self.assertAlmostEqual((p[0]+q[0])/2, mid)
                    self.assertAlmostEqual((p[1]+q[1])/2, .12)

    def test_same_net_mesh_exits_are_excluded_even_after_clipping(self):
        for split in (True, False):
            rows = mesh_paths(0., 0., {1: (0., 1.4), 2: (0., 1.4)}, split)
            paths = [[(y, x) for x, y in reversed(path)] for path in rows]
            for profile in (None, box(-1, -1, 1, .18), box(-1, .3, 1, .8)):
                with self.subTest(split=split, profile=profile):
                    self.assertEqual(mesh_scan(paths, profile=profile), [])

    def test_short_leads_on_continuous_outer_grid_edges(self):
        # 两个错开的网格相向引出，长边中点都还在网格内，重合区却在引线上。
        for split in (False, True):
            for same in (False, True):
                for end in (.31, .39):
                    with self.subTest(split=split, same=same, end=end):
                        paths = mesh_paths(0., 0., {2: (0., end)}, split)
                        paths += mesh_paths(.35, .27, {0: (.25, .53)}, split)
                        gaps = mesh_scan(paths, same=same)
                        if same:
                            self.assertEqual([f.kind for f in gaps], ["review"])
                            continue
                        slots = [f for f in gaps if abs(f.value - .0392) < 1e-8]
                        self.assertEqual(len(slots), 1, slots)
                        self.assertEqual(slots[0].kind, "spacing")
                        self.assertAlmostEqual(slots[0].span, end - .25)
                        self.assertAlmostEqual(slots[0].x, (end+.25)/2)

    def test_grid_interior_keeps_full_different_net_span(self):
        for split in (False, True):
            paths = mesh_paths(0., 0., {2: (-.05, .23)}, split)
            paths += mesh_paths(0., .27, {0: (-.05, .23)}, split)
            for same in (False, True):
                with self.subTest(split=split, same=same):
                    slots = sorted((round(f.x, 7), round(f.span, 7)) for f in mesh_scan(paths, same)
                                   if abs(f.value - .0392) < 1e-8)
                    self.assertEqual(slots, [] if same else [(.09, .28)])

    def test_continuous_parallel_lines(self):
        a = LineString([(0,0),(10,0)]).buffer(.05)
        b = LineString([(0,.15),(10,.15)]).buffer(.05)
        gaps = scan(board(("L", a), ("L", b)))
        self.assertEqual(len(gaps), 1, gaps)
        self.assertAlmostEqual(gaps[0].value, .05)
        self.assertAlmostEqual(gaps[0].span, 10.)
        self.assertEqual(abs(gaps[0].axis[0]), 1.)

    def test_shared_round_joint_pairs_only_one_uninterrupted_gap(self):
        # 两条等径线共用圆头，但扫掠方向不同。离散弦交会后，两处中点仅差 0.000071 mm。
        rows = ("#L 2.519685 1.0580315 2.4719291 1.1057874 r9.843 P 29\n"
                "#L 2.4653937 1.0900394 2.5 1.0554724 r9.843 P 29\n"
                "#L 2.5 1.0554724 2.5 0.9370079 r9.843 P 29")
        native = Finding("spacing", "l2l", "gtl", .14952, 63.64125, 26.95025, index=1)
        for case in ("direct", "reverse", "profile", "obstruction", "cut"):
            with self.subTest(case=case):
                text = rows
                profile = box(60, 20, 70, 30)
                if case == "reverse":
                    text = rows.replace("2.5 1.0554724 2.5 0.9370079", "2.5 0.9370079 2.5 1.0554724")
                elif case == "profile":
                    profile = profile.difference(box(63.641221, 26.950270, 63.641229, 26.950278))
                elif case == "obstruction":
                    text += f"\n#P {63.641225/25.4:.15f} {26.950274/25.4:.15f} r0.0005 P 0"
                elif case == "cut":
                    text += f"\n#P {63.588367/25.4:.15f} {26.897416/25.4:.15f} r0.0005 N 0"
                run = Inspection("j", "edit", ("gtl",), profile=profile)
                run.raw["gtl"] = text
                layer = run.boards["gtl"] = run._build("gtl")
                run.calculate([])
                gaps = [f for f in run.findings if f.category == "l2l" and f.kind == "spacing"]
                run.dfm.append(native)
                report = run.result({}, "0.254")
                if case in ("direct", "reverse"):
                    self.assertEqual(len(gaps), 1)
                    opposite, a, b = layer.features
                    for line in (a, b):
                        exact = opposite.path.distance(line.path) - (opposite.width + line.width)/2
                        self.assertAlmostEqual(gaps[0].value, exact, places=12)
                    self.assertEqual(report.states, ("检查通过",))
                    place = report.spacing_place
                    self.assertEqual((place.index, place.x, place.y, place.size_mm),
                                     (1, "63.6412500", "26.9502500", "0.149503230"))
                else:
                    self.assertEqual(sorted(round(f.value, 9) for f in gaps), [.149503230, .149503251])
                    self.assertIn("待复核", report.states)
                    self.assertTrue(any(f.kind == "review" and f.place.index == 1 for f in report.findings))

    def test_nearby_independent_line_tips_remain_ambiguous(self):
        # 两个真实线端的中点均在原生容差内，另一端共用同一个端点。
        run = Inspection("j", "edit", ("gtl",))
        run.raw["gtl"] = ("#L -.05 -.002 .05 -.002 r4 P 0\n"
                          "#L -.0000028 .005886 0 .024 r0.001 P 0\n"
                          "#L .0000028 .005886 0 .024 r0.001 P 0")
        run.boards["gtl"] = run._build("gtl")
        run.calculate([])
        gaps = [f for f in run.findings if f.kind == "spacing"]
        self.assertEqual(len(gaps), 2)
        self.assertLess(min(f.x for f in gaps), 0)
        self.assertGreater(max(f.x for f in gaps), 0)
        native = Finding("spacing", "l2l", "gtl", .14952, 0., .07474585, index=1)
        self.assertTrue(all(run._paired(f, native) for f in gaps))
        run.dfm.append(native)
        report = run.result({}, "0.254")
        self.assertTrue(any(f.kind == "review" and f.place.index == 1 for f in report.findings))

    def test_round_joint_keeps_critical_candidates_for_recheck(self):
        rows = ("#L 2.5196854 1.0580315 2.4719295 1.1057874 r7.874 P 29\n"
                "#L 2.4653941 1.0900394 2.5000004 1.0554724 r7.874 P 29\n"
                "#L 2.5000004 1.0554724 2.5000004 0.9370079 r7.874 P 29")
        run = Inspection("j", "orig", ("gtl",))
        run.raw["gtl"] = rows
        gap, = scan(run._build("gtl"))
        self.assertAlmostEqual(gap.value, .19951583036536, places=12)
        for target in (.03998, .04002):
            dy = (target - gap.value)*math.sqrt(2)/25.4
            run.raw["gtl"] = rows.replace("1.0580315", f"{1.0580315+dy:.15f}").replace(
                "1.1057874", f"{1.1057874+dy:.15f}")
            values, errors = analyze_spacing({"gtl": run._build("gtl")}, ("gtl",), {}, [], spacing_limit_mm=.040)
            self.assertFalse(errors)
            self.assertEqual(len(values), 2)
            self.assertAlmostEqual(min(f.value for f in values), target, places=12)

    def test_round_joint_to_pad_keeps_other_position_and_requires_clear_path(self):
        rows = ("#P 2.5566539 0.7027953 r23.622 P 28 0 N\n"
                "#L 2.5330319 0.7125591 2.5330319 0.6434252 r7.874 P 29\n"
                "#L 2.5393705 0.7188976 2.5330319 0.7125591 r7.874 P 29\n"
                "#L 2.5393705 0.7480315 2.5393705 0.7188976 r7.874 P 29")
        native = Finding("spacing", "p2c", "gtl", .200, 64.6463425, 18.123665, index=1)
        for case in ("direct", "profile", "pad_cut", "offset"):
            with self.subTest(case=case):
                profile = box(60, 15, 70, 25)
                text = rows
                if case == "profile":
                    profile = profile.difference(box(64.64644, 18.12376, 64.64648, 18.1238))
                if case == "pad_cut":
                    text += f"\n#P {64.72/25.4:.15f} {18.05576/25.4:.15f} r0.001 N 0"
                run = Inspection("j", "orig", ("gtl",), profile=profile)
                run.raw["gtl"] = text
                layer = run.boards["gtl"] = run._build("gtl")
                run.calculate([])
                run.dfm.append(replace(native, x=native.x+.0003) if case == "offset" else native)
                report = run.result({}, "0.254")
                gaps = [f.place for f in report.findings if f.kind == "spacing" and f.category == "p2c"]
                self.assertEqual((gaps[0].size_mm, gaps[0].index), ("0.199999600", 0))
                if case == "direct":
                    self.assertEqual(report.states, ("检查通过",))
                    self.assertEqual(len(gaps), 2)
                    pad, _, a, b = layer.features
                    for line in (a, b):
                        exact = pad.geom.centroid.distance(line.path) - (pad.width + line.width)/2
                        self.assertAlmostEqual(float(gaps[1].size_mm), exact, places=9)
                    self.assertEqual((gaps[1].index, gaps[1].x, gaps[1].y),
                                     (1, "64.6463425", "18.1236650"))
                else:
                    self.assertEqual(len(gaps), 2 if case == "offset" else 3)
                    self.assertTrue(any(f.kind == "review" and f.place.index == 1 for f in report.findings))

    def test_single_point_contact_without_review(self):
        layer = board(("L", box(0, 0, 1, 1)), ("L", box(1, 1, 2, 2)))
        results = scan(layer)
        self.assertEqual(results, [])

    def test_distant_normal_not_required_after_closer_limit_violation(self):
        layer = board(("P", box(0, 0, 1, 1)), ("P", box(1.001, 0, 2, 1)),
                      ("P", box(3, 0, 4, 1)))
        values, errors = analyze_spacing({"gtl": layer}, ("gtl",), {}, [], spacing_limit_mm=.040)
        self.assertFalse(errors)
        self.assertEqual([round(v.value, 5) for v in values], [.001])

    def test_independent_segments_count_separately(self):
        layer = board(("L", box(0, 0, 1, .1)), ("L", box(0, .15, .4, .25)),
                      ("L", box(.6, .15, 1, .25)))
        gaps = [v for v in scan(layer) if abs(v.value-.05) < 1e-8]
        self.assertEqual(len(gaps), 2)

    def test_split_collinear_boundary_is_one_region(self):
        layer = board(("L", box(0, 0, 1, .1)), ("L", box(1, 0, 2, .1)),
                      ("L", box(0, .15, 2, .25)))
        gaps = scan(layer)
        self.assertEqual(len(gaps), 1)
        self.assertAlmostEqual(gaps[0].span, 2.)

    def test_named_network_conflicts(self):
        layer = board(("P", box(0, 0, 1, 1)), ("L", box(.9, 0, 2, 1)))
        a, b = layer.features
        tagged = replace(layer, features=(replace(a, net="D+"), replace(b, net="D-")))
        self.assertEqual([f.kind for f in scan(tagged)], ["short"])
        distant = board(("P", box(0, 0, 1, 1)), ("P", box(1.2, 0, 2, 1)))
        tagged = replace(distant, features=tuple(replace(f, net="GND") for f in distant.features))
        self.assertEqual([f.kind for f in scan(tagged)], ["review"])

    def test_named_network_conflict_through_via(self):
        top = board(("P", box(0, 0, 1, 1)))
        bot = board(("P", box(0, 0, 1, 1)), name="gbl")
        top = replace(top, features=(replace(top.features[0], net="VCC"),))
        bot = replace(bot, features=(replace(bot.features[0], net="GND"),))
        gaps, errors = analyze_spacing(dict(gtl=top, gbl=bot), ("gtl",), {},
                                       [(.5, .5, .1, ("gtl", "gbl"))])
        self.assertFalse(errors)
        self.assertEqual([v.kind for v in gaps], ["short"])

    def test_sub_precision_slot_retains_axis(self):
        layer = board(("L", box(0, 0, 1, .1)), ("L", box(0, .100002, 1, .25)))
        gaps = scan(layer)
        self.assertEqual([g.kind for g in gaps], ["review"])
        self.assertEqual(abs(gaps[0].axis[0]), 1.)

    def test_acute_angle(self):
        layer = board(("S",Polygon([(0,0),(1,0),(1,1),(.6,1),(.5,.1),(.4,1),(0,1)])))
        self.assertEqual(scan(layer), [])

    def test_profile_does_not_add_trim_edges(self):
        layer = board(("L",box(-2,0,2,.1)), ("P",box(-1,.11,-.5,.5)),
                      ("P",box(.5,.4,1,.6)), profile=box(0,-1,2,1))
        values = scan(layer)
        self.assertAlmostEqual(min(v.value for v in values), .3)

    def test_networks_include_unselected_layers_only_through_declared_vias(self):
        top = board(("P",box(0,0,1,1)),("P",box(1.03,0,2,1)))
        bot = board(("L",box(0,0,2,1)),name="gbl")
        names = ("gtl","gbl")
        for end, expected in [(names, []), (("gtl",), [("gtl", "spacing")])]:
            results, errors = analyze_spacing(dict(gtl=top,gbl=bot),("gtl",),{},
                                              [(.5,.5,.1,names),(1.5,.5,.1,end)])
            self.assertFalse(errors)
            self.assertEqual([(v.layer, v.kind) for v in results], expected)

    def test_slot_uses_round_caps_and_excludes_copper_wholly_inside_hole(self):
        names = ("gtl", "gbl")
        slot = line_spacing.SlotVia(LineString([(0, 0), (1, 0)]), .4, names)
        bot = board(("L", box(-.5, -.5, 3, .5)), name="gbl")
        for copper, expected in ((box(1.18, .02, 1.3, .10), []),             # 圆头
                                 (box(1.18, .15, 1.3, .19), ["spacing"]),    # 包围盒角落
                                 (box(.1, .02, .3, .10), ["spacing"]),       # 完全落在槽内
                                 (box(.1, .15, .3, .22), [])):               # 直边
            with self.subTest(bounds=copper.bounds):
                top = board(("P", copper), ("P", box(2, -.2, 2.5, .2)))
                results, errors = analyze_spacing(dict(gtl=top, gbl=bot), ("gtl",), {},
                                                  [slot, (2.25, 0, .1, names)])
                self.assertFalse(errors)
                self.assertEqual([item.kind for item in results], expected)


class SpacingSearchTests(unittest.TestCase):
    def test_one_bulk_query_per_round_stops_at_cap_with_missing_category(self):
        rows = []
        for i in range(5):
            y = .3*i/25.4
            rows.extend((f"#L 0 {y} {10/25.4} {y} r4 P 0", f"#P 0 {y} r8 P 0",
                         f"#P {10/25.4} {y} r8 P 0"))
        run = Inspection("j", "edit", ("gtl",))
        run.raw["gtl"] = "\n".join(rows)
        layer = run._build("gtl")
        original = STRtree.query
        hits, rounds = [], []

        def count(tree, window, *args, **kwargs):
            found = original(tree, window, *args, **kwargs)
            if found.ndim == 2:
                self.assertEqual(len(window), len(tree))
                hits.append(found.shape[1])
            return found

        with patch.object(STRtree, "query", count):
            values, errors = analyze_spacing({"gtl": layer}, ("gtl",), {}, [], stats=rounds)
        self.assertEqual(errors, [])
        self.assertEqual(hits, [r.hits for r in rounds])
        self.assertLess(rounds[-2].radius, .508 + 5*TOL)
        self.assertGreaterEqual(rounds[-1].radius, .508 + 5*TOL)
        self.assertEqual(rounds[-1].missing, ("p2c",))
        self.assertEqual(sorted((f.category, round(f.value, 7)) for f in values),
                         [("l2l", .1984)]*4 + [("p2p", .0968)]*8)

    @staticmethod
    def _recess(left=.88, angle=0, thickness=.1, profile=None, hole=False):
        # 真正的凹入直边为 x=.2~.8、y=0，两端邻边均斜向外伸。
        rim = [(0, .05), (.15, .05), (.2, 0), (.8, 0), (.85, .05)]
        if hole:
            inside = Polygon(rim + [(1.2, .05), (1.2, .35), (0, .35)])
            line = box(-.05, -.1, 1.3, .4).difference(inside)
        else:
            line = Polygon(rim + [(.9, .05), (.9, -thickness), (0, -thickness)])
        pad = Point(left + .04, .2).buffer(.04, resolution=8)
        return board(("L", rotate(line, angle, origin=(0, 0))),
                     ("P", rotate(pad, angle, origin=(0, 0))), profile=profile)

    def _compare_recess(self, layer, pruned):
        args = ({"gtl": layer}, ("gtl",), {}, [])
        full, fast = [], []
        with patch.object(line_spacing, "_recess_axis", return_value=None):
            reference = analyze_spacing(*args, stats=full)
        results, errors = analyze_spacing(*args, stats=fast)
        self.assertEqual((results, errors), reference)
        self.assertFalse(errors)
        self.assertTrue(any(f.category == "p2c" for f in results))
        self.assertEqual([(r.radius, r.missing, r.added) for r in fast],
                         [(r.radius, r.missing, r.added) for r in full])
        reduction = sum(r.measurements for r in full) - sum(r.measurements for r in fast)
        if pruned:
            self.assertGreater(reduction, 0)
        else:
            self.assertEqual(reduction, 0)
        return results

    def test_recess_projection_matches_full_search(self):
        for angle in (0, 90, 180, 270):
            for left in (.88, .8, .79, .7):
                with self.subTest(angle=angle, left=left):
                    results = self._compare_recess(self._recess(left, angle), left >= .8)
                    if left == .7:
                        self.assertTrue(any(abs(f.value - .16) < 1e-9 for f in results))

    def test_recess_ambiguous_edges_keep_exact_search(self):
        for options in (dict(profile=box(.3, -1, 2, 2)), dict(hole=True),
                        dict(angle=30), dict(thickness=1e-7)):
            with self.subTest(options=options):
                self._compare_recess(self._recess(**options), False)
        layer = self._recess()
        tagged = replace(layer, features=tuple(replace(f, net="GND") for f in layer.features))
        self.assertEqual([f.kind for f in scan(tagged)], ["review"])

    def test_optional_scan_rounds_and_candidate_limit(self):
        layer = board(("P", box(0, 0, 1, 1)), ("P", box(1.01, 0, 2, 1)), ("P", box(2.2, 0, 3, 1)))
        args = ({"gtl": layer}, ("gtl",), {}, [])
        with patch.object(line_spacing, "_ScanRound", side_effect=AssertionError("默认无需计数")):
            reference = analyze_spacing(*args, spacing_limit_mm=.040)
        rounds = []
        self.assertEqual(analyze_spacing(*args, spacing_limit_mm=.040, stats=rounds), reference)
        self.assertEqual(sorted(round(f.value, 6) for f in reference[0]), [.01, .2])
        self.assertEqual([round(r.radius, 4) for r in rounds], [.0401, .0802, .1604, .3208])
        for r in rounds:
            self.assertEqual((r.layer, r.missing, r.capped), ("gtl", ("p2p",), False))
            self.assertGreater(r.hits, 0)
            self.assertGreaterEqual(r.measurements, r.added)
        self.assertEqual(rounds[0].distances, 0)
        self.assertGreater(rounds[1].distances, 0)
        self.assertEqual([r.added > 0 for r in rounds], [True, False, False, True])

        # 只容许第一轮的精算量，后续触发上限仍应保留近处的超限明细。
        capped = []
        with patch.object(line_spacing, "_MAX_CANDIDATES", rounds[0].measurements):
            results, errors = analyze_spacing(*args, spacing_limit_mm=.040, stats=capped)
        self.assertTrue(capped[-1].capped)
        self.assertEqual(sum(r.measurements for r in capped), rounds[0].measurements)
        self.assertEqual(errors, ["gtl 铜边候选过多，远距搜索未完成"])
        self.assertEqual(results, [f for f in reference[0] if f.value < .04])

    def test_pure_mesh_skips_all_scan_rounds(self):
        paths = mesh_paths(0., 0., {}, False)
        layer = board(*[("L", LineString(path).buffer(.0254)) for path in paths])
        stats = []
        grids = {"gtl": set(range(len(paths)))}
        self.assertEqual(analyze_spacing({"gtl": layer}, ("gtl",), grids, [], stats=stats), ([], []))
        self.assertEqual(stats, [])
