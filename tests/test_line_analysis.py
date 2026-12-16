import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

from xytd_cam.modules.line_analysis import Inspection, _vias
from xytd_cam.modules.line_geometry import build_layer, Finding, profile_polygon
from xytd_cam.modules.origin_contours import Edge
from xytd_cam.modules.line_check import SPACING_CATEGORY_KEYS
from shapely.geometry import Point


def inspection(text):
    run = Inspection("job", "edit", ("t",))
    run.raw["t"] = text
    run.boards["t"] = build_layer("t", text)
    run.calculate([])
    return run


def pairs(gap):
    return f"#P 0 0 s10 P 0\n#P {(gap+.254)/25.4:.15f} 0 s10 P 0"


def result(run):
    return run.result(dict(SPACING_CATEGORY_KEYS), "0.254")


class LineAnalysisTests(unittest.TestCase):
    def test_frozen_dev_src_imports_local_shapely(self):
        root = Path(__file__).resolve().parents[1]
        deps = root / ".line_deps"
        if not deps.is_dir():
            self.skipTest(".line_deps 未安装")
        script = (
            "import sys\n"
            f"sys.path.insert(0, {str(root / 'src')!r})\n"
            "sys.frozen = True\n"
            "import xytd_cam.modules.line_geometry\n"
            f"assert {str(deps)!r} in sys.path, sys.path\n"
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

    def test_lower_limit_uses_full_precision(self):
        for gap, state in [(.0396, "制程异常"), (.039999, "待复核"),
                           (.040, "检查通过"), (.0405, "检查通过")]:
            with self.subTest(gap=gap):
                report = result(inspection(pairs(gap)))
                self.assertIn(state, report.states)
                self.assertEqual(bool(report.min_spacing), gap >= .04)
                self.assertAlmostEqual(float(report.findings[0].place.size_mm), gap, places=8)

    def test_both_network_types_and_short(self):
        run = inspection(pairs(.1))
        run.findings.extend([Finding("same", "l2l", "t", .02, 4, 5),
                             Finding("width", "r0.1", "t", .00254, 6, 7)])
        report = result(run)
        self.assertIn("制程异常", report.states)
        self.assertEqual(report.min_spacing, "0.100")
        self.assertEqual(report.min_width, "0.003")
        self.assertIn("same_limit", {f.kind for f in report.findings})
        report = result(inspection("#P 0 0 r10 P 0 ;.net_name=A\n#P .005 0 r10 P 0 ;.net_name=B"))
        self.assertIn("short", {f.kind for f in report.findings})
        self.assertNotIn("检查通过", report.states)

    def test_matched_native_conflict_and_missed_category(self):
        run = inspection(pairs(.038))
        match = next(i for i in run.findings if i.kind == "spacing")
        run.dfm.append(Finding("spacing", "p2p", "t", .045, match.x, match.y, index=2))
        report = result(run)
        self.assertIn("制程异常", report.states)
        self.assertIn("复算", report.findings[0].note)
        self.assertEqual(report.findings[0].place.index, 2)
        self.assertEqual(report.min_spacing, "")

    def test_unpaired_native_or_partial_report_cannot_pass(self):
        run = inspection(pairs(.1))
        run.dfm.append(Finding("spacing", "p2p", "t", .001, 9, 9, index=1))
        run.errors.append("GBL 未读到")
        report = result(run)
        self.assertEqual(report.min_spacing, "0.100")
        self.assertEqual(report.states, ("待复核", "检查不完整"))
        self.assertIn("GBL", report.message)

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
