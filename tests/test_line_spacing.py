import unittest
from dataclasses import replace

from xytd_cam.modules.line_geometry import BoardLayer, Feature
from xytd_cam.modules.line_spacing import analyze_spacing
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union


def board(*items, name="gtl", profile=None):
    feats = tuple(Feature(k, g, None, 0., "", i) for i, (k, g) in enumerate(items))
    return BoardLayer(name, unary_union([f.geom for f in feats]), feats, profile)


def scan(layer, grids=()):
    findings, errors = analyze_spacing({"gtl": layer}, ("gtl",), {"gtl": set(grids)}, [])
    assert not errors, errors
    return findings


class SpacingTests(unittest.TestCase):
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
        gaps = scan(layer)
        self.assertTrue(any(v.kind == "same" and abs(v.value-.025) < 1e-8 for v in gaps), gaps)
        self.assertFalse(scan(layer, (0,1,2)))

    def test_continuous_parallel_lines(self):
        a = LineString([(0,0),(10,0)]).buffer(.05)
        b = LineString([(0,.15),(10,.15)]).buffer(.05)
        gaps = scan(board(("L", a), ("L", b)))
        self.assertEqual(len(gaps), 1, gaps)
        self.assertAlmostEqual(gaps[0].value, .05)
        self.assertAlmostEqual(gaps[0].span, 10.)
        self.assertEqual(abs(gaps[0].axis[0]), 1.)

    def test_single_point_contact_requires_review(self):
        layer = board(("L", box(0, 0, 1, 1)), ("L", box(1, 1, 2, 2)))
        results = scan(layer)
        self.assertEqual([(v.kind, v.value) for v in results], [("review", 0.)])

    def test_distant_normal_minimum_survives_closer_limit_violation(self):
        layer = board(("P", box(0, 0, 1, 1)), ("P", box(1.001, 0, 2, 1)),
                      ("P", box(3, 0, 4, 1)))
        self.assertEqual(sorted(round(v.value, 5) for v in scan(layer)), [.001, 1.])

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
        self.assertEqual({f.kind for f in scan(tagged)}, {"review", "same"})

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
        self.assertTrue(any(g.kind == "acid" for g in scan(layer)))

    def test_profile_does_not_add_trim_edges(self):
        layer = board(("L",box(-2,0,2,.1)), ("P",box(-1,.11,-.5,.5)),
                      ("P",box(.5,.4,1,.6)), profile=box(0,-1,2,1))
        values = scan(layer)
        self.assertAlmostEqual(min(v.value for v in values), .3)

    def test_networks_include_unselected_layers_only_through_declared_vias(self):
        top = board(("P",box(0,0,1,1)),("P",box(1.03,0,2,1)))
        bot = board(("L",box(0,0,2,1)),name="gbl")
        names = ("gtl","gbl")
        for end, expected in [(names,"same"), (("gtl",),"spacing")]:
            results, errors = analyze_spacing(dict(gtl=top,gbl=bot),("gtl",),{},
                                              [(.5,.5,.1,names),(1.5,.5,.1,end)])
            self.assertFalse(errors)
            self.assertEqual({v.layer for v in results}, {"gtl"})
            self.assertEqual({v.kind for v in results}, {expected})
