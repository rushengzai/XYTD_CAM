import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call

from xytd_cam.modules.line_check.analysis import Inspection, _vias
from xytd_cam.modules.line_check.geometry import build_layer, Finding, profile_polygon, _symbol_layer, TOL
from xytd_cam.modules.origin.geometry import Edge
from xytd_cam.modules.line_check.service import ANNULAR_CATEGORY_KEY, SPACING_CATEGORY_KEYS
from xytd_cam.contracts import LayerMeta, LineCheckPlace
from shapely.geometry import Point


def inspection(text, spacing_limit_mm=None):
    run = Inspection("job", "edit", ("t",), spacing_limit_mm=spacing_limit_mm)
    run.raw["t"] = text
    run.boards["t"] = build_layer("t", text)
    run.calculate([])
    return run


def pairs(gap):
    return f"#P 0 0 s10 P 0\n#P {(gap+.254)/25.4:.15f} 0 s10 P 0"


def result(run):
    return run.result(dict(SPACING_CATEGORY_KEYS), "0.254")


class LineAnalysisTests(unittest.TestCase):
    def test_annular_minimum_uses_only_finite_positive_places_and_preserves_states(self):
        run = inspection(pairs(.05))
        baseline = result(run)
        run.annular = [Finding("annular", "pth_ar", "t", v, x, 2, span, index=i)
                       for i, (v, x, span) in enumerate((
                           (0, 1, 0), (-1, 2, 0), (float("nan"), 1, 0), (.0001, float("inf"), 0),
                           (.0001, 1, float("nan")), (.0005, 4, .25), (.0005, 3, .25),
                           (.000500009, 2, .25), (.000500010, 1, .25), (.000500011, 1, .25),
                       ), 1)]
        report = run.result(dict(SPACING_CATEGORY_KEYS + (ANNULAR_CATEGORY_KEY,)), "0.254")
        self.assertEqual((report.min_annular, report.min_annular_count), ("0.000500000", 3))
        self.assertEqual(report.annular_place, LineCheckPlace(
            "PTH (Comp) Annular ring", "t", "3.0000000", "2.0000000", 7, "job", "edit", "0.000500000", "0.2500000"))
        self.assertEqual((report.findings, report.states, report.warning_level, report.notes),
                         (baseline.findings, baseline.states, baseline.warning_level, baseline.notes))

    def test_pth2c_minimum_uses_only_finite_positive_places_and_preserves_states(self):
        from xytd_cam.modules.line_check.actions import PTH2C_CATEGORY_KEY

        run = inspection(pairs(.05))
        baseline = result(run)
        run.pth2c = [
            Finding("pth2c", "pth2c", "t", 0, 1, 2, index=1),
            Finding("pth2c", "pth2c", "t", -0.1, 1, 2, index=2),
            Finding("pth2c", "pth2c", "t", float("nan"), 1, 2, index=3),
            Finding("pth2c", "pth2c", "t", 0.1951, 3, 4, index=4),
            Finding("pth2c", "pth2c", "t", 0.2500, 5, 6, index=5),
        ]
        report = run.result(dict(SPACING_CATEGORY_KEYS + (ANNULAR_CATEGORY_KEY, PTH2C_CATEGORY_KEY)), "0.254")
        self.assertEqual(report.min_pth2c, "0.195")
        self.assertEqual(report.pth2c_place, LineCheckPlace(
            "PTH to Copper", "t", "3.0000000", "4.0000000", 4, "job", "edit", "0.195100000", "0.0000000"))
        self.assertIn("PTH to Copper 0.195 mm", report.message)
        self.assertEqual((report.findings, report.states, report.warning_level, report.notes),
                         (baseline.findings, baseline.states, baseline.warning_level, baseline.notes))

    def test_warning_level_matches_final_states_including_empty_and_mixed_results(self):
        cases = (
            ((), False, ("检查通过",), "success"),
            ((), True, ("检查不完整",), "danger"),
            (("width",), False, ("检查通过",), "success"),
            (("review", "width"), False, ("待复核",), "warn"),
            (("review", "width"), True, ("待复核", "检查不完整"), "danger"),
            (("short", "review"), False, ("制程异常", "网络短路", "待复核"), "danger"),
        )
        for kinds, empty, states, level in cases:
            with self.subTest(states=states):
                run = Inspection("job", "edit", ("t",))
                if empty:
                    run.empty.append("t")
                run.findings.extend(Finding(kind, "l2l", "t", .02, 1, 2) for kind in kinds)
                report = result(run)
                self.assertEqual(report.states, states)
                self.assertEqual(report.warning_level, level)
                self.assertEqual(report.warning_banner, " · ".join(states))

    def test_live_custom_pad_origin_mirror_rotation_and_polarity(self):
        # 本地轮廓偏离符号原点，顺时针旋转 90° 再将 X 取反。末尾 OE 即结束。
        for name in ("construct+31_inc_1.969", "construct+32_inc_1.969",
                     "i274x.freepoly0-d18.d26", "i274x.freepoly1-d19.d27"):
            with self.subTest(name=name):
                source = (f"### Symbol - {name} features data ###\n"
                          "#S P 0\n#OB 0 0 I\n#OS .02 0\n#OS 0 .01\n#OE")
                run = Inspection("job", "edit", ("t",))
                run._symbols[name] = source
                pad = f"#P .1 .2 {name} P 26 90 Y ;.net_name=TEST"
                run.raw["t"] = pad
                layer = run._build("t")
                f, = layer.features
                self.assertEqual((f.kind, f.symbol, f.net), ("P", name, "TEST"))
                self.assertAlmostEqual(f.geom.area, .508 * .254 / 2)
                inside, outside = Point(2.5, 4.9), Point(2.32, 4.65)
                self.assertTrue(layer.copper.contains(inside))
                self.assertFalse(layer.copper.contains(outside))
                self.assertFalse(layer.copper.contains(Point(2.58, 4.9)))
                run.raw["t"] = "#P .1 .2 s100 P 0\n" + pad.replace(" P 26", " N 26")
                cut = run._build("t").copper
                self.assertFalse(cut.contains(inside))
                self.assertTrue(cut.contains(outside))

    def test_custom_symbol_rejects_missing_stale_partial_and_nested_outlines(self):
        header = "### Symbol - part features data ###\n"
        for source in (None, "", header, "### Layer - part features data ###\n#P 0 0 r8 P 0",
                       header.replace("part", "other") + "#P 0 0 r8 P 0",
                       header + "#P 0 0 s8 P 0\n#X bad", header + "#P 0 0 part P 0",
                       header + "#S P 0\n#OB 0 0 I\n#OS 1 0\n#OS 1 1",
                       header + "#P 0 0 r8 N 0"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                _symbol_layer("part", source, TOL)

    def test_frozen_dev_src_imports_local_shapely(self):
        root = Path(__file__).resolve().parents[1]
        deps = root / ".line_deps"
        script = (
            "import sys\n"
            f"sys.path.insert(0, {str(root / 'src')!r})\n"
            "sys.frozen = True\n"
            "import shapely, xytd_cam.modules.line_check.geometry\n"
            "assert int(shapely.__version__.split('.')[0]) >= 2, shapely.__version__\n"
            f"assert {str(deps)!r} not in sys.path, sys.path\n"
        )
        done = subprocess.run(
            [sys.executable, "-I", "-B", "-c", script],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_polarity_order_and_negative_plane(self):
        text = "#P 0 0 s100 P 0\n#P 0 0 s50 N 0\n#P 0 0 s10 P 0"
        top = build_layer("t", text)
        self.assertTrue(top.copper.contains(Point(0, 0)))
        self.assertFalse(top.copper.contains(Point(.5, 0)))
        self.assertTrue(top.copper.contains(Point(1, 0)))
        with self.assertRaises(ValueError):
            build_layer("n", text, negative=True)
        plane = build_layer("n", text, top.copper.envelope, negative=True)
        self.assertTrue(plane.copper.contains(Point(.5, 0)))
        self.assertFalse(plane.copper.contains(Point(0, 0)))

    def test_real_surface_and_profile_hole(self):
        corners = [(0, 0), (2, 0), (2, 2), (0, 2)]
        hole = [(.5, .5), (1, .5), (1, 1), (.5, 1)]
        profile = profile_polygon([Edge(a, b) for c in (corners, hole)
                                   for a, b in zip(c, c[1:] + c[:1])])
        self.assertAlmostEqual(profile.area, 3.75)
        surface = "#S P 0\n#OB 0 0 I\n#OS .1 0\n#OS .1 .1\n#OS 0 .1\n#OE\n#SE"
        self.assertAlmostEqual(build_layer("t", surface, profile).copper.area, 2.54**2)
        self.assertAlmostEqual(build_layer("t", surface[:-4]).copper.area, 2.54**2)
        with self.assertRaises(ValueError):
            build_layer("t", surface[:-8])

    def test_optional_spacing_limit_preserves_all_confirmed_minima(self):
        for limit in (None, .050, .060):
            with self.subTest(limit=limit):
                run = inspection(pairs(.030), spacing_limit_mm=limit)
                run.findings.extend([Finding("spacing", "p2p", "t", .030, 4, 5),
                                     Finding("spacing", "p2p", "t", .080, 6, 7),
                                     Finding("width", "l2l", "t", .010, 8, 9)])
                report = result(run)
                self.assertEqual(report.spacing_limit_mm, limit)
                self.assertEqual(report.states, ("检查通过",) if limit is None else ("制程异常",))
                self.assertEqual([f.kind for f in report.findings],
                                 ["width", "spacing", "spacing", "spacing"] if limit is None else
                                 ["width", "limit", "limit", "spacing"])
                self.assertEqual((report.min_spacing, report.min_spacing_count), ("0.030", 2))
                self.assertEqual(report.spacing_place, report.findings[1].place)
                self.assertIn("，最小线距 0.030 mm", report.message)

    def test_custom_limit_above_legacy_boundary(self):
        for limit, kind in ((.050, "spacing"), (.060, "limit")):
            with self.subTest(limit=limit):
                report = result(inspection(pairs(.055), spacing_limit_mm=limit))
                self.assertEqual(report.findings[0].kind, kind)
                self.assertEqual(report.min_spacing, "0.055")
                self.assertEqual("制程异常" in report.states, kind == "limit")

    def test_lower_limit_uses_full_precision(self):
        for gap, state in [(.0396, "制程异常"), (.039999, "待复核"),
                           (.040, "检查通过"), (.0405, "检查通过")]:
            with self.subTest(gap=gap):
                report = result(inspection(pairs(gap), spacing_limit_mm=.040))
                self.assertIn(state, report.states)
                self.assertEqual(bool(report.min_spacing), state != "待复核")
                self.assertAlmostEqual(float(report.findings[0].place.size_mm), gap, places=8)

    def test_mesh_exits_are_independent_of_feature_segmentation(self):
        def line(x, y, u, v):
            return f"#L {x/25.4:.15f} {y/25.4:.15f} {u/25.4:.15f} {v/25.4:.15f} r2 P 0"

        for split in (True, False):
            with self.subTest(split=split):
                rows = [line(x, 0, x, .18) for x in (0., .09, .18)]
                rows += [line(0, y, .18 if split or not y else 1.4, y) for y in (0., .09, .18)]
                if split:
                    rows += [line(.18, y, 1.4, y) for y in (.09, .18)]
                report = result(inspection("\n".join(rows), spacing_limit_mm=.040))
                self.assertEqual(report.states, ("检查通过",))
                self.assertEqual(report.warning_level, "success")
                self.assertEqual((report.min_width_count, report.no_trace_layers), (2, ()))
                self.assertEqual((report.min_spacing, report.min_spacing_count), ("", 0))
                self.assertEqual([(f.kind, f.place.size_mm) for f in report.findings],
                                 [("width", "0.050800000"),
                                  ("width", "0.050800000")])
                self.assertTrue(all(.18 < float(f.place.x) < 1.4 for f in report.findings))

    def test_width_spacing_and_short(self):
        run = inspection(pairs(.1), spacing_limit_mm=.040)
        run.findings.extend([Finding("spacing", "l2l", "t", .2, 4, 5),
                             Finding("width", "r0.1", "t", .00254, 6, 7)])
        report = result(run)
        self.assertEqual(report.states, ("检查通过",))
        self.assertEqual(report.warning_level, "success")
        self.assertEqual(report.min_spacing, "0.100")
        self.assertEqual(report.min_width, "0.003")
        self.assertEqual([f.kind for f in report.findings], ["width", "spacing", "spacing"])
        report = result(inspection("#P 0 0 r10 P 0 ;.net_name=A\n#P .005 0 r10 P 0 ;.net_name=B"))
        self.assertIn("short", {f.kind for f in report.findings})
        self.assertTrue({"制程异常", "网络短路"}.issubset(report.states))

    def test_matched_native_conflict_and_missed_category(self):
        run = inspection(pairs(.038), spacing_limit_mm=.040)
        match = next(i for i in run.findings if i.kind == "spacing")
        run.dfm.append(Finding("spacing", "p2p", "t", .045, match.x, match.y, index=2))
        report = result(run)
        self.assertIn("制程异常", report.states)
        self.assertIn("复算", report.findings[0].note)
        self.assertEqual(report.findings[0].place.index, 2)
        self.assertEqual(report.min_spacing, "0.038")

    def test_pair_native_round_pad_by_exact_midpoint_and_unique_support(self):
        circles = "#P 0 0 r25.591 P 0\n#P .0161417 -.0287008 r25.591 P 0"
        corner = ("#P 0 0 rect37.402x11.811 P 0\n"
                  f"#P {.675/25.4} {-.530/25.4} r21.654 P 0")
        for text, x, y, size, expected in ((circles, .205, -.3645, .18638, .186374154),
                                           (corner, .51096, -.218325, .15442, .154410162)):
            with self.subTest(text=text):
                run = inspection(text)
                gap, = run.findings
                native = Finding("spacing", "p2p", "t", size, x, y, index=1)
                self.assertFalse(run._paired(gap, native))
                run.dfm.append(native)
                report = result(run)
                self.assertEqual(report.states, ("检查通过",))
                self.assertEqual(report.spacing_place.index, 1)
                self.assertAlmostEqual(float(report.spacing_place.size_mm), expected, places=8)
                self.assertEqual(len(report.findings), 1)

        for text, y, duplicate in ((circles, -.3641, False),
                                   (circles + "\n#P 0 0 r25.591 P 0", -.3645, False),
                                   (circles, -.3645, True)):
            run = inspection(text)
            if duplicate:
                run.findings.extend(list(run.findings))
            run.dfm.append(Finding("spacing", "p2p", "t", .18638, .205, y, index=1))
            self.assertIn("待复核", result(run).states)

    def test_unpaired_native_or_partial_report_cannot_pass(self):
        run = inspection(pairs(.1))
        run.dfm.append(Finding("spacing", "p2p", "t", .001, 9, 9, index=1))
        run.errors.append("GBL 未读到")
        report = result(run)
        self.assertEqual(report.min_spacing, "0.100")
        self.assertEqual(report.states, ("待复核", "检查不完整"))
        self.assertIn("GBL", report.message)

    def test_spacing_geometry_runs_without_host_or_drill_table(self):
        code = """
import sys
sys.path.insert(0, 'src')
blocked = ('xytd_cam.modules.drill.table', 'xytd_cam.core.genesis_client',
           'xytd_cam.core.genesis_transport', 'xytd_cam.core.gateway_client')
sys.modules.update(dict.fromkeys(blocked))
from xytd_cam.modules.line_check.spacing import analyze_spacing
from xytd_cam.modules.line_check.geometry import build_layer
from xytd_cam.modules.line_check.spacing_edges import _via_geometry
from types import SimpleNamespace
tool = SimpleNamespace(shape='hole', finish_size_um=254, drill_size_um=254)
rows = [SimpleNamespace(tool=tool, type='plated')]
holes = _via_geometry('#P 0 0 r10 P 0', rows, 'd', {}, ('t', 'b'))
if holes != [(0., 0., .254, ('t', 'b'))]:
    raise RuntimeError(holes)
layer = build_layer('t', '#P 0 0 s10 P 0\\n#P .012 0 s10 P 0')
findings, errors = analyze_spacing({'t': layer}, ('t',), {'t': []}, [])
if errors or not any(f.kind == 'spacing' and abs(f.value - .0508) < 1e-9 for f in findings):
    raise RuntimeError((findings, errors))
"""
        proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", code],
                              cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_drill_queries_preserve_order_units_and_failures(self):
        client = Mock()
        args = client, "j", "edit", "d", {}, ("t", "b")
        features = call.do_info_text("-t layer -e j/edit/d -d FEATURES", units="inch")
        tools = call.do_info("-t layer -e j/edit/d -d TOOL -o break_sr", units="mm")
        client.do_info_text.return_value = " \n\t"
        self.assertEqual(_vias(*args), [])
        self.assertEqual(client.mock_calls, [features])

        client.reset_mock()
        client.do_info_text.return_value = "#P 0 0 r10 P 0"
        client.do_info.return_value = {"gTOOLshape": ["hole"], "gTOOLtype": ["via"], "gTOOLdrill_size": ["254"]}
        self.assertEqual(_vias(*args), [(0., 0., .254, ("t", "b"))])
        self.assertEqual(client.mock_calls, [features, tools])

        client.reset_mock()
        client.do_info.side_effect = RuntimeError("TOOL failed")
        with self.assertRaisesRegex(RuntimeError, "TOOL failed"):
            _vias(*args, issues=set())
        self.assertEqual(client.mock_calls, [features, tools])
        client.reset_mock()
        client.do_info_text.side_effect = OSError("FEATURES failed")
        with self.assertRaisesRegex(OSError, "FEATURES failed"):
            _vias(*args, issues=set())
        self.assertEqual(client.mock_calls, [features])

    def test_drill_read_failure_marks_network_and_report_incomplete(self):
        layers = (LayerMeta("t", "board", "signal", "top"), LayerMeta("b", "board", "signal", "bottom"),
                  LayerMeta("d", "board", "drill", "none"))
        matrix = {"gROWname": ["t", "b", "d"], "gROWpolarity": ["positive"] * 3}
        for failure in ("FEATURES", "TOOL"):
            with self.subTest(failure=failure):
                client = Mock()
                client.do_info.side_effect = [{"gPROF_LENGTH": "0"}, matrix, RuntimeError("TOOL failed")]
                drill = OSError("FEATURES failed") if failure == "FEATURES" else "#P 0 0 r10 P 0"
                client.do_info_text.side_effect = [pairs(.05), "#P 0 0 s10 P 0", drill]
                run = Inspection("j", "edit", ("t",))
                run.calculate(run.read(client, layers))
                report = result(run)
                self.assertTrue(run.network_uncertain)
                self.assertIn("检查不完整", report.states)
                self.assertIn(f"d 跨层网络未确认（{failure} failed）", report.notes)
                self.assertEqual(client.do_info.call_count, 2 if failure == "FEATURES" else 3)

    def test_blind_drill_span_and_tool_ambiguity(self):
        matrix = {"gROWname": ["d"], "gROWdrill_start": ["t"], "gROWdrill_end": ["l2"]}
        client = Mock()
        client.do_info_text.return_value = "#P 0 0 r10 P 0"
        tools = {"gTOOLshape": ["hole"], "gTOOLtype": ["plated"], "gTOOLdrill_size": ["254"]}
        client.do_info.return_value = tools
        args = client, "j", "s", "d", matrix, ("t", "l2", "b")
        self.assertEqual(_vias(*args), [(0., 0., .254, ("t", "l2"))])
        tools["gTOOLtype"] = ["non-plated"]
        self.assertEqual(_vias(*args), [])
        tools["gTOOLtype"] = ["unknown"]
        with self.assertRaises(ValueError):
            _vias(*args)

    def test_non_plated_aliases_skip_round_and_oval_without_false_conflict(self):
        client = Mock()
        client.do_info_text.return_value = "#P 0 0 r10 P 0\n#P 1 1 oval20x10 P 0 0 N"
        args = client, "job", "edit", "f01", {}, ("t", "b")
        for alias in ("non_plated", "non-plated", "Non_Plated", "nonplated", "nplated", "nplate"):
            with self.subTest(alias=alias):
                client.do_info.return_value = {
                    "gTOOLshape": ["hole", "hole", "slot"],
                    "gTOOLtype": [alias, "non-plated", alias],
                    "gTOOLdrill_size": ["254"] * 3,
                }
                issues = set()
                self.assertEqual(_vias(*args, issues=issues), [])
                self.assertEqual(issues, set())
                client.do_info.return_value["gTOOLtype"][1] = "plated"
                self.assertEqual(_vias(*args, issues=issues), [])
                self.assertTrue(any("冲突" in reason for reason in issues))

    def test_oval_drills_match_slot_width_and_declared_span(self):
        client = Mock()
        matrix = {"gROWname": ["f01"], "gROWdrill_start": ["L2"], "gROWdrill_end": ["T"]}
        args = client, "j", "edit", "f01", matrix, ("t", "l2", "b")
        client.do_info_text.return_value = (
            "#P 0 0 oval64.961x25.591 P 0 0 N\n#P .1 .2 oval76.772x25.591 P 0 90 Y\n"
            "#P 0 0 oval25.591x64.961 P 0 45 N\n#P 0 0 oval25.591x64.961 P 0 45 Y\n"
            "#P .2 .1 r25.591 P 0")
        tools = {"gTOOLshape": ["slot", "hole"], "gTOOLtype": ["via", "non-plated"],
                 "gTOOLdrill_size": ["652", "650"], "gTOOLfinish_size": ["650", "650"]}
        client.do_info.return_value = tools
        first, second, third, mirrored = _vias(*args)
        self.assertEqual(first.layers, ("t", "l2"))
        self.assertAlmostEqual(first.diameter, .6500114)
        self.assertAlmostEqual(first.axis.length, .999998)
        self.assertAlmostEqual(first.axis.bounds[3], 0.)
        self.assertAlmostEqual(second.axis.length, (76.772 - 25.591) * .0254)
        self.assertAlmostEqual(second.axis.bounds[0], 2.54)
        self.assertAlmostEqual(second.axis.bounds[2], 2.54)
        self.assertAlmostEqual(second.axis.centroid.y, 5.08)
        self.assertAlmostEqual(third.axis.length, .999998)
        self.assertGreater(third.axis.coords[1][0], 0.)
        self.assertAlmostEqual(third.axis.coords[1][1], third.axis.coords[1][0])
        self.assertAlmostEqual(mirrored.axis.coords[1][0], -third.axis.coords[1][0])
        self.assertAlmostEqual(mirrored.axis.coords[1][1], third.axis.coords[1][1])
        tools["gTOOLtype"] = ["nplate", "plate"]
        self.assertEqual(_vias(*args), [(5.08, 2.54, .6500114, ("t", "l2"))])

    def test_f01_round_and_slot_patterns_with_mask_endpoints(self):
        client = Mock()
        matrix = {"gROWname": ["", "f01", "ct", "gtl", "", "", "gbl", "cb"],
                  "gROWdrl_start": ["", "ct"], "gROWdrl_end": ["", "cb"]}
        stack = ("gtl", "gbl")
        for step, symbol, size, finish in (("orig", "r4.724", "120", ["120", "550", "0"]),
                                           ("edit", "r3.937", "100", ["0", "0", "0"])):
            with self.subTest(step=step):
                client.do_info.return_value = {
                    "gTOOLshape": ["hole", "hole", "slot"], "gTOOLtype": ["plated"] * 3,
                    "gTOOLdrill_size": [size, "550", "650"], "gTOOLfinish_size": finish}
                rows = [f"#P {i} 0 {symbol} P 1 0 N" for i in range(10)]
                rows += [f"#P {i} 1 r21.654 P 2 0 N" for i in range(2)]
                rows += [f"#P {i} {j} oval{length}x25.591 P 3 0 N"
                         for i in range(2) for j, length in enumerate(("64.961", "76.772"), 2)]
                client.do_info_text.return_value = "\n".join(rows)
                holes = _vias(client, "j", step, "f01", matrix, stack)
                self.assertEqual(len(holes), 16)
                self.assertEqual([round(hole[2] * 1000) for hole in holes[:12]],
                                 [int(size)] * 10 + [550] * 2)
                self.assertEqual([v.layers for v in holes[12:]], [stack] * 4)
                self.assertEqual([round(v.axis.length, 3) for v in holes[12:]], [1., 1.3] * 2)

    def test_drill_matrix_range_uses_only_enclosed_copper_and_rejects_conflicts(self):
        client = Mock()
        client.do_info_text.return_value = "#P 0 0 oval30x10 P 0 0 N"
        client.do_info.return_value = {
            "gTOOLshape": ["slot"], "gTOOLtype": ["plate"], "gTOOLdrill_size": ["254"]}
        matrix = {"gROWname": ["f01", "gto", "gtl", "", "l2", "gbl", "cb"],
                  "gROWdrl_start": ["L2"], "gROWdrl_end": ["GTO"]}
        args = client, "j", "edit", "f01", matrix
        self.assertEqual(_vias(*args, ("gtl", "l2", "gbl"))[0].layers, ("gtl", "l2"))
        with self.assertRaisesRegex(ValueError, "起止层"):
            _vias(*args, ("gtl", "gbl", "l2"))
        matrix.update(gROWdrill_start=["gtl"], gROWdrill_end=["gbl"])
        with self.assertRaisesRegex(ValueError, "起止层"):
            _vias(*args, ("gtl", "l2", "gbl"))
        matrix["gROWdrl_start"] = ["other"]
        with self.assertRaisesRegex(ValueError, "起止层"):
            _vias(*args, ("gtl", "gbl"))

    def test_oval_requires_consistent_tool_evidence_and_valid_span(self):
        client = Mock()
        matrix = {"gROWname": ["f01"], "gROWdrill_start": ["t"], "gROWdrill_end": ["b"]}
        args = client, "j", "edit", "f01", matrix, ("t", "l2", "b")
        client.do_info_text.return_value = "#P 0 0 oval30x10 P 0"
        tools = {"gTOOLshape": ["slot", "slot"], "gTOOLtype": ["plate", "nplate"],
                 "gTOOLdrill_size": ["254", "254"]}
        client.do_info.return_value = tools
        for shapes in (["slot", "slot"], ["hole", "hole"], []):
            tools["gTOOLshape"] = shapes
            with self.assertRaisesRegex(ValueError, "金属化"):
                _vias(*args)
        tools["gTOOLshape"] = ["slot", "hole"]
        for end in ("", "t", "other"):
            matrix["gROWdrill_end"] = [end]
            with self.assertRaisesRegex(ValueError, "起止层"):
                _vias(*args)
        matrix["gROWdrill_end"] = ["b"]
        for data in ("rect10x20 P 0", "oval10x10 P 0", "oval30x10 N 0", "oval30x10 P 0 nan N"):
            client.do_info_text.return_value = "#P 0 0 " + data
            with self.assertRaises(ValueError):
                _vias(*args)

    def test_slot_and_round_hole_bridge_through_unselected_copper(self):
        layers = (LayerMeta("gtl", "board", "signal", "top"),
                  LayerMeta("gbl", "board", "signal", "bottom"),
                  LayerMeta("f01", "board", "drill", "none"))
        matrix = {"gROWname": ["gtl", "gbl", "f01"], "gROWpolarity": ["positive"] * 3}
        # 底层横条只有经竖向槽和圆孔两处金属化孔才能连通顶层两块铜。
        for angle, plating, kind, count in ((90, "plated", None, 2), (0, "plated", "spacing", 2),
                                            (90, "non-plated", "spacing", 1), (90, "unknown", "review", 1)):
            with self.subTest(angle=angle, plating=plating):
                client = Mock()
                client.do_info.side_effect = [{"gPROF_LENGTH": "0"}, matrix, {
                    "gTOOLshape": ["slot", "hole"], "gTOOLtype": [plating, "plated"],
                    "gTOOLdrill_size": ["254", "406"]}]
                client.do_info_text.side_effect = [
                    "#P 0 0 s20 P 0\n#P .024 0 s20 P 0", "#P .012 .028 rect50x12 P 0",
                    f"#P 0 .018 oval34x10 P 0 {angle} N\n#P .024 .015 r16 P 0"]
                run = Inspection("j", "edit", ("gtl",))
                run.calculate(run.read(client, layers))
                report = result(run)
                self.assertEqual(run.stats["via_count"], count)
                self.assertEqual([(v.kind, v.place.layer, v.place.size_mm) for v in report.findings],
                                 [(kind, "gtl", "0.101600000")] if kind else [])
                self.assertEqual(report.min_spacing, "0.102" if kind == "spacing" else "")
                if kind == "review":
                    self.assertEqual(report.states, ("待复核", "检查不完整"))
                    self.assertIn("oval34x10", report.message)
                else:
                    self.assertEqual(report.states, ("检查通过",))
