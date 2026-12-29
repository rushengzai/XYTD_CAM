import math
import unittest
from unittest.mock import MagicMock, patch

import xytd_cam.modules.line_check.analysis as line_analysis
from xytd_cam.modules.line_check.analysis import Inspection
from xytd_cam.modules.line_check.service import SPACING_CATEGORY_KEYS
from xytd_cam.modules.line_check.geometry import TOL, aperture, build_layer
from xytd_cam.modules.line_check.spacing import analyze_spacing
from xytd_cam.contracts import LayerMeta
from shapely.geometry import Point, box


class CustomPadSpacingTests(unittest.TestCase):
    outline = "### Symbol - bigpad features data ###\n#P 0 0 r800 P 0"
    pair = "#P 0 0 bigpad P 0 ;.net_name=A\n#P .8015706 .0024592 bigpad P 0 ;.net_name=B"

    def _inspect(self, text, limit=.040):
        client = MagicMock()
        client.do_info.side_effect = [
            {"gPROF_LENGTH": "0"}, {"gROWname": ["gtl"], "gROWpolarity": ["positive"]},
        ]
        data = {"gtl": text, "bigpad": self.outline}
        client.do_info_text.side_effect = lambda args, units: data[args.split()[3].rsplit("/", 1)[-1]]
        run = Inspection("j", "edit", ("gtl",), spacing_limit_mm=limit)
        vias = run.read(client, [LayerMeta("gtl", "board", "signal", "top")])
        run.calculate(vias)
        run.result(dict(SPACING_CATEGORY_KEYS), "0.254")
        self.assertEqual(run.errors, [])
        self.assertEqual(len(run.findings), 1)
        self.assertEqual((run.findings[0].layer, run.findings[0].category), ("gtl", "p2p"))
        return run, client

    def test_custom_circle_does_not_pass_when_coarse_chord_overstates_clearance(self):
        b = (.8015706 * 25.4, .0024592 * 25.4)
        analytic = math.hypot(*b) - .8 * 25.4
        self.assertLess(analytic, .040)
        # 独立对照用同尺寸标准圆，直接计算高精铜边距离，不依赖分级逻辑。
        standard = self.pair.replace("bigpad", "r800")
        left, right = build_layer("gtl", standard, tol=TOL / 16).features
        fine_gap = left.geom.distance(right.geom)
        self.assertAlmostEqual(fine_gap, analytic, delta=2*TOL/16)
        self.assertLess(fine_gap, .040)
        run, client = self._inspect(self.pair)
        item = run.findings[0]
        self.assertIn(item.kind, ("limit", "review"), item)
        if item.kind == "limit":
            self.assertAlmostEqual(item.value, fine_gap, delta=2*TOL/16)
        # 只核对原始点对。等距弦的中点可移动，两端仍应分别落在两个圆周上。
        p, q = sorted((item.p1, item.p2))
        self.assertAlmostEqual(math.hypot(*p), .4 * 25.4, delta=run.boards["gtl"].arc_tol)
        self.assertAlmostEqual(math.dist(q, b), .4 * 25.4, delta=run.boards["gtl"].arc_tol)
        self.assertEqual(client.do_info_text.call_count, 2)

    def test_custom_circle_threshold_and_no_gate(self):
        for gap, kind in ((.03998, "limit"), (.039999, "review"), (.040, "spacing"),
                          (.040001, "review"), (.04002, "spacing")):
            with self.subTest(gap=gap):
                text = self.pair.replace(".8015706 .0024592", f"{.8 + gap/25.4:.15f} 0")
                run, _ = self._inspect(text)
                self.assertEqual(run.findings[0].kind, kind)
                self.assertAlmostEqual(run.findings[0].value, gap, places=9)
        for limit in (None, .035):
            with self.subTest(limit=limit), patch.object(
                    line_analysis, "symbol_outline", wraps=line_analysis.symbol_outline) as outline:
                run, _ = self._inspect(self.pair, limit=limit)
                self.assertEqual(run.findings[0].kind, "spacing")
                outline.assert_called_once_with("bigpad", self.outline, TOL)

    def test_rotated_mirrored_custom_circle_with_off_center_cut_keeps_chord_error(self):
        # 非对称孔用于区分镜像及旋转方向，位置避开外周的临界间距。
        reference = build_layer("gtl", "#P 0 0 r800 P 0").arc_tol
        self.assertGreater(reference, TOL)
        for mirror in ("Y", "N"):
            for negative in (True, False):
                with self.subTest(mirror=mirror, negative=negative):
                    run = Inspection("j", "edit", ("gtl",), profile=box(-15, -15, 15, 15))
                    run._symbols["bigpad"] = self.outline + "\n#P .2 0 r80 N 0"
                    if negative:
                        run.negative.add("gtl")
                    run.raw["gtl"] = f"#P 0 0 bigpad P 0 37 {mirror}"
                    board = run._build("gtl")
                    self.assertAlmostEqual(board.arc_tol, reference)
                    angle = math.radians(37)
                    x = 5.08 * math.cos(angle) * (-1 if mirror == "Y" else 1)
                    y = -5.08 * math.sin(angle)
                    self.assertEqual(board.copper.contains(Point(x, y)), negative)
                    self.assertEqual(board.copper.contains(Point(-x, y)), not negative)


class RoundedRectangleTests(unittest.TestCase):
    symbol = "rect44.291x39.37xr9.35"
    w, h, r = 44.291 * .0254, 39.37 * .0254, 9.35 * .0254

    def test_inch_features_and_clockwise_rotation(self):
        for symbol, w, h in ((self.symbol, self.w, self.h),
                             ("rect42.323x37.402xr9.35", 42.323 * .0254, 37.402 * .0254),
                             ("rect39.37x44.291xr9.35", self.h, self.w)):
            for angle, mirror in ((0, "N"), (90, "N"), (37, "N"), (37, "Y")):
                with self.subTest(symbol=symbol, angle=angle, mirror=mirror):
                    layer = build_layer("gtl", f"#P .1 -.2 {symbol} P 0 {angle} {mirror}")
                    copper = layer.copper
                    self.assertEqual(aperture(symbol), ("roundrect", w, h))
                    self.assertEqual(layer.features[0].symbol, symbol)
                    self.assertAlmostEqual(copper.area, w*h - (4-math.pi)*self.r**2,
                                           delta=math.tau*self.r*TOL)
                    # 以解析的直边、圆角中点及外接矩形角点核对轮廓和旋转方向。
                    t = math.radians(angle)
                    def at(x, y):
                        dx = x*math.cos(t)+y*math.sin(t)
                        return Point(2.54 + (-dx if mirror == "Y" else dx),
                                     -5.08+y*math.cos(t)-x*math.sin(t))
                    inset = self.r * (1 - 1/math.sqrt(2))
                    for x, y in ((w/2, 0), (0, h/2), (w/2-inset, h/2-inset)):
                        self.assertLessEqual(copper.boundary.distance(at(x, y)), TOL)
                    self.assertFalse(copper.covers(at(w/2, h/2)))

    def test_radius_limits_and_unknown_variants(self):
        for symbol, expected in (("rect20x10xr5", "oval20x10"), ("rect10x10xr5", "r10")):
            a, b = (build_layer("t", f"#P 0 0 {s} P 0").copper for s in (symbol, expected))
            self.assertTrue(a.equals(b))
        for symbol in ("rect20x10xr0", "rect20x10xr5.01", "rect20x10xr2x13",
                       "oval20x10xr2", "s20xr2", "rect20xr2"):
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                build_layer("t", f"#P 0 0 {symbol} P 0")

    def test_negative_pad_and_negative_layer_leave_real_corners(self):
        plane = box(-1.27, -1.27, 1.27, 1.27)
        pad = f"#P 0 0 {self.symbol}"
        cut = build_layer("gtl", f"#P 0 0 s100 P 0\n{pad} N 0").copper
        negative = build_layer("gtl", pad+" P 0", plane, negative=True).copper
        self.assertTrue(negative.equals(cut))
        self.assertFalse(cut.contains(Point(0, 0)))
        self.assertTrue(cut.contains(Point(self.w/2-.01, self.h/2-.01)))

    def test_fixed_aperture_sweep(self):
        w, h, r = self.w, self.h, self.r
        for x, y in ((.1, 0), (0, -.1), (.1, .05)):
            with self.subTest(x=x, y=y):
                line = build_layer("t", f"#L 0 0 {x} {y} {self.symbol} P 0").copper
                dx, dy = abs(x)*25.4, abs(y)*25.4
                length = math.hypot(dx, dy)
                expected = w*h - (4-math.pi)*r*r + dx*(h-2*r) + dy*(w-2*r) + length*2*r
                self.assertAlmostEqual(line.area, expected, delta=(math.tau*r + 2*length)*TOL)
        arc = build_layer("t", f"#A .1 0 0 .1 0 0 {self.symbol} P 0 N").copper
        self.assertTrue(arc.contains(Point(2.54/math.sqrt(2), 2.54/math.sqrt(2))))
        self.assertFalse(arc.contains(Point(1, 1)))
        self.assertFalse(arc.contains(Point(2.54+w/2-.01, -h/2+.01)))

    def _pair(self, dx, dy, angle=0):
        text = (f"#P 0 0 {self.symbol} P 0 {angle} N\n"
                f"#P {dx/25.4:.15f} {dy/25.4:.15f} {self.symbol} P 0 {angle} N")
        check = Inspection("j", "edit", ("gtl",), spacing_limit_mm=0.040)
        check.raw["gtl"] = text
        check.boards["gtl"] = build_layer("gtl", text)
        check.calculate([])
        report = check.result(dict(SPACING_CATEGORY_KEYS), "0.254")
        self.assertEqual(len(report.findings), 1)
        self.assertEqual(report.findings[0].category, "p2p")
        return report.findings[0]

    def test_parallel_spacing_uses_only_straight_span(self):
        for angle, w, h in ((0, self.w, self.h), (90, self.h, self.w)):
            for gap, kind in ((.0396, "limit"), (.039999, "review"),
                              (.04, "spacing"), (.0405, "spacing")):
                with self.subTest(angle=angle, gap=gap):
                    finding = self._pair(w + gap, 0, angle)
                    self.assertEqual(finding.kind, kind)
                    self.assertAlmostEqual(float(finding.place.size_mm), gap, places=8)
                    self.assertAlmostEqual(float(finding.place.span_mm), h-2*self.r)

    def test_diagonal_corner_gap_even_when_bounding_boxes_overlap(self):
        for gap, kind in ((.0396, "limit"), (.03998, "limit"), (.039999, "review"), (.0405, "spacing")):
            with self.subTest(gap=gap):
                offset = (2*self.r + gap)/math.sqrt(2) - 2*self.r
                finding = self._pair(self.w+offset, self.h+offset)
                self.assertEqual(finding.kind, kind)
                self.assertAlmostEqual(float(finding.place.size_mm), gap, delta=2*TOL)

    def test_local_recheck_respects_profile_hole_and_keeps_distant_limit(self):
        offset = (2*self.r+.03998)/math.sqrt(2)-2*self.r
        x, y = (self.w+offset)/2, (self.h+offset)/2
        text = (f"#P 0 0 {self.symbol} P 0\n#P {2*x/25.4:.15f} {2*y/25.4:.15f} {self.symbol} P 0\n"
                f"#P .5 0 s10 P 0\n#P {.5+.264/25.4:.15f} 0 s10 P 0")
        for clipped in (False, True):
            with self.subTest(clipped=clipped):
                profile = box(-3, -3, 15, 4)
                if clipped:
                    profile = profile.difference(box(x-.001, y-.001, x+.001, y+.001))
                check = Inspection("j", "edit", ("t",), profile=profile, spacing_limit_mm=0.040)
                check.raw["t"] = text
                check.boards["t"] = build_layer("t", text, profile)
                check.calculate([])
                report = check.result(dict(SPACING_CATEGORY_KEYS), "0.254")
                near = [f for f in report.findings if float(f.place.x) < 1]
                self.assertEqual([f.kind for f in near], ["review" if clipped else "limit"])
                if not clipped:
                    p = near[0].place
                    self.assertLess(math.dist((float(p.x), float(p.y)), (x, y)), .001)
                far = [f for f in report.findings if float(f.place.x) > 12]
                self.assertEqual([(f.kind, f.place.size_mm) for f in far], [("limit", "0.010000000")])

    def test_tangent_chord_counts_once_unless_clearance_is_interrupted(self):
        angle = math.radians(89)
        dx = .6096 + (.254+.03998)*math.cos(angle)
        dy = 1.0668 + (.254+.03998)*math.sin(angle)
        x, y = dx/2, dy/2
        text = ("#P 0 0 rect34x52xr5 P 0\n"
                f"#P {dx/25.4:.15f} {dy/25.4:.15f} rect34x52xr5 P 0")
        bottom = build_layer("b", f"#L 0 0 {dx/25.4:.15f} {dy/25.4:.15f} r8 P 0")
        vias = [(0, 0, .1, ("t", "b")), (dx, dy, .1, ("t", "b"))]
        for case in ("direct", "connected", "profile", "copper"):
            with self.subTest(case=case):
                profile = box(-5, -5, 5, 5)
                if case == "profile":
                    profile = profile.difference(box(x-.0005, y-.002, x+.0005, y+.002))
                obstacle = f"\n#P {x/25.4:.15f} {y/25.4:.15f} r0.05 P 0" if case == "copper" else ""
                boards = {"t": build_layer("t", text+obstacle, profile), "b": bottom}
                rows, errors = analyze_spacing(boards, ("t",), {}, vias if case == "connected" else [])
                self.assertEqual(errors, [])
                pair = [r for r in rows if abs(r.value-.03998) < 2*TOL]
                if case in ("profile", "copper"):
                    self.assertEqual(len(pair), 2)
                    self.assertLess(min(r.x for r in pair), x-.0005)
                    self.assertGreater(max(r.x for r in pair), x+.0005)
                elif case == "connected":
                    self.assertEqual(rows, [])
                else:
                    self.assertEqual(len(pair), 1)
                    self.assertEqual(pair[0].kind, "spacing")
                    self.assertEqual(pair[0].span, 0)
                    self.assertAlmostEqual(pair[0].x, x)
                    self.assertAlmostEqual(pair[0].y, y)
