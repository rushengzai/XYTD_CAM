"""从合成工单到成品的对照，检查几何、图元关联、尾孔和加工顺序各自的结论。"""

import unittest
from decimal import Decimal
from pathlib import Path

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.selection import compare_source
from tests.temp_paths import temp_dir


HEADER = "X_DATUM=0\nY_DATUM=0\nX_ORIGIN=0\nY_ORIGIN=0\n"
TOOL = "TOOLS {\nNUM=7\nSHAPE=HOLE\nFINISH_SIZE=-1\nDRILL_SIZE=10\n}\n"
PAD = "$0 r10\n@0 .drill_first_last\nP 1 1 0 P 7 0\n"
A = "X25.400Y25.400"
B = "X50.800Y25.400"


def _drl(*body, tools=("T01C0.254",)):
    lines = ("M48", "METRIC,LZ", "VER,1", "FMAT,2", *tools,
             "DETECT,ON", "ATC,ON", "%", "G93X0Y0", *body, "M30")
    return parse_drl("\n".join(lines).encode("ascii"), "result.DRL")


class DrlSourceTests(unittest.TestCase):
    def setUp(self):
        folder = temp_dir()
        self.addCleanup(folder.cleanup)
        self.job = Path(folder.name) / "board"
        step = self.job / "steps" / "pnl"
        self.layer = step / "layers" / "f01"
        self.layer.mkdir(parents=True)
        (step / "stephdr").write_text(HEADER, encoding="ascii")

    def check(self, drl, features, tools=TOOL, **options):
        (self.layer / "tools").write_text(tools, encoding="ascii")
        (self.layer / "features").write_text(features, encoding="ascii")
        return compare_source(drl, self.job, step="pnl", layer="f01", **options)

    def test_reversed_sequence_is_independent_from_tail_and_geometry(self):
        features = PAD.rstrip() + ";0=2\nP 2 1 0 P 7 0\n"
        reordered = self.check(_drl("T01", B, A), features)
        self.assertTrue(reordered.geometry_equal)
        self.assertFalse(reordered.source_order_equal)
        self.assertEqual((reordered.tails, reordered.matched_tails), (1, 1))
        self.assertFalse(reordered.warnings)
        unoptimized = self.check(_drl("T01", A, B), features)
        self.assertTrue(unoptimized.geometry_equal)
        self.assertTrue(unoptimized.source_order_equal)
        self.assertEqual(unoptimized.matched_tails, 0)
        warning, = unoptimized.warnings
        self.assertEqual((warning.code, warning.expected.line, warning.actual.line), ("tail", 3, 11))

    def test_one_section_end_cannot_validate_two_tails_at_the_same_position(self):
        features = PAD.rstrip() + ";0=2\nP 1 1 0 P 7 0;0=2\n"
        same = self.check(_drl("T01", A, A), features)
        self.assertEqual((same.matched, same.tails, same.matched_tails), (2, 2, 1))
        self.assertCountEqual([w.code for w in same.warnings], ["tail", "duplicate"])
        split = self.check(_drl("T01", A, "T02", A, tools=("T01C0.254", "T02C0.254")), features)
        self.assertEqual(split.matched_tails, 2)
        short = self.check(_drl("T01", A), features)
        self.assertEqual(short.matched, 1)
        self.assertEqual([d.code for d in short.differences], ["missing"])
        self.assertFalse(short.geometry_equal)

    def test_zero_number_diameter_conflict_and_repeated_placements(self):
        repeat = ("STEP-REPEAT {\nNAME=edit\nX=0\nY=0\nDX=0\nDY=1\n"
                  "NX=1\nNY=2\nANGLE=0\nMIRROR=NO\n}\n")
        (self.job / "steps/pnl/stephdr").write_text(HEADER + repeat, encoding="ascii")
        child = self.job / "steps/edit/layers/f01"
        child.mkdir(parents=True)
        (self.job / "steps/edit/stephdr").write_text(HEADER, encoding="ascii")
        (child / "tools").write_text(TOOL.replace("SIZE=10", "SIZE=78.74015748"), encoding="ascii")
        (child / "features").write_text("$0 r78.74\nP 1 1 0 P 0 0\n", encoding="ascii")
        drl = _drl("T03", A, "X25.400Y50.800", tools=("T03C0.079",))
        result = self.check(drl, "", "")
        self.assertEqual((result.source_count, result.matched), (2, 0))
        self.assertEqual([d.code for d in result.differences], ["diameter"] * 2)
        self.assertEqual([d.actual.line for d in result.differences], [11, 12])
        self.assertEqual([w.code for w in result.warnings], ["source_tool"] * 2)
        for item in result.differences:
            self.assertEqual((item.expected.source, item.expected.line, item.expected.tool),
                             ("edit/f01/features", 2, "NUM=0"))
            self.assertEqual(item.actual.tool, "T03")
            self.assertIn("2000", item.message)
            self.assertIn("79", item.message)

    def test_eight_zero_tool_holes_report_diameter_conflicts_at_both_scales(self):
        # 合成 4 列 2 行的孔阵列，源坐标用英寸，成品坐标独立给定。X 涨缩第五位影响每个孔。
        features = "$0 r78.74\n" + "".join(
            f"P {x} {y} 0 P 0 0\n" for y in (1, 2) for x in (2, 4, 6, 8))
        tools = TOOL.replace("SIZE=10", "SIZE=78.74015748")
        for sx, sy, xs, ys in (
            ("1", "1", ("50.800", "101.600", "152.400", "203.200"), ("25.400", "50.800")),
            ("1.00001", "1.0003", ("50.801", "101.601", "152.402", "203.202"), ("25.408", "50.815")),
        ):
            with self.subTest(x_scale=sx, y_scale=sy):
                points = [f"X{x}Y{y}" for y in ys for x in xs]
                drl = _drl("T03", *points, tools=("T03C0.079",))
                result = self.check(drl, features, tools, x_scale=Decimal(sx), y_scale=Decimal(sy))
                self.assertEqual((result.source_count, result.matched), (8, 0))
                self.assertFalse(result.geometry_equal)
                self.assertEqual([d.code for d in result.differences], ["diameter"] * 8)
                self.assertEqual([w.code for w in result.warnings], ["source_tool"] * 8)
                for i, (diff, warning) in enumerate(zip(result.differences, result.warnings)):
                    self.assertEqual((diff.expected.line, diff.expected.tool), (i + 2, "NUM=0"))
                    self.assertEqual((diff.actual.line, diff.actual.tool), (i + 11, "T03"))
                    self.assertEqual((warning.expected, warning.actual), (diff.expected, diff.actual))
                    self.assertIn("刀号为 0", warning.message)
                    self.assertIn("2000 μm", diff.message)
                    self.assertIn("79 μm", diff.message)
                    self.assertIn(points[i], diff.message)

    def test_slot_direction_and_mirror_before_nc_transform_both_ends(self):
        features = "$0 r10\nL 1 1 2 1 0 P 7\n"
        tool = TOOL.replace("HOLE", "SLOT")
        reversed_slot = self.check(_drl("T01", B + "G85" + A), features, tool)
        self.assertTrue(reversed_slot.geometry_equal)
        self.assertFalse(reversed_slot.source_order_equal)
        self.assertEqual([w.code for w in reversed_slot.warnings], ["slot_reversed"])
        mirrored = _drl("T01", "X-25.400Y25.400G85X-50.800Y25.400")
        result = self.check(mirrored, features, tool, mirror_x_before_nc=True)
        self.assertTrue(result.source_order_equal)
        with self.assertRaisesRegex(ValueError, "原大"):
            self.check(mirrored, features, tool, mirror_x_before_nc=True, x_scale=Decimal("1.00001"))

    def test_rounding_is_always_a_difference_and_never_consumes_an_exact_match(self):
        result = self.check(_drl("T01", A, "X25.401Y25.400", B), PAD + "P 1 1 0 P 7 0\n")
        self.assertEqual(result.matched, 1)
        self.assertFalse(result.geometry_equal)
        self.assertEqual([d.code for d in result.differences], ["rounding_delta", "extra"])
        self.assertEqual([d.actual.line for d in result.differences], [12, 13])

    def test_ambiguous_nearby_records_do_not_force_false_missing_and_extra(self):
        features = "$0 r10\nP 0.00004 0 0 P 7 0\nP -0.00004 0 0 P 7 0\n"
        drl = _drl("T01", "X0.000Y0.000", "X0.002Y0.000")
        result = self.check(drl, features)
        self.assertEqual([d.code for d in result.differences], ["rounding_delta"] * 2)
        self.assertEqual([d.actual.line for d in result.differences], [12, 11])
        self.assertEqual(result.matched, 0)

    def test_missing_font_or_unsupported_text_cannot_be_ignored(self):
        features = PAD + "T 1 1 unknown P 0 0.119 0.166 1.31234 '$$job $$layer -FK' 1\n"
        with self.assertRaisesRegex(ValueError, "pnl/f01/features:4.*--font"):
            self.check(_drl("T01", A), features)
        font = self.job / "font"
        font.write_text("", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "pnl/f01/features:4.*字体"):
            self.check(_drl("T01", A), features, font=font)
