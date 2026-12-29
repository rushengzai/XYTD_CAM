"""合成钻带对照，区分刀号、几何、加工次序与重复次数。"""

import unittest

from xytd_cam.modules.drl.compare import compare_drl
from xytd_cam.modules.drl.basics import parse_drl


A = "X-1.001Y2.000"
B = "X0.000Y0.001"
C = "X4.002Y-3.003"
D = "X9.000Y5.000"
SLOT = A + "G85" + C
TWO_TOOLS = ("T01C1.400", "T02C1.400")


def _drl(*body, tools=("T01C1.400",)):
    header = ("M48", "METRIC,LZ", "VER,1", "FMAT,2", *tools, "DETECT,ON", "ATC,ON", "%", "G93X0Y0")
    content = "\r\n".join(header) + "\r\n" + "\n".join(body) + "\nM30\r\n"
    return parse_drl(content.encode("ascii"))


class DrlCompareTests(unittest.TestCase):
    def assert_difference(self, result, code, *, geometry_equal):
        self.assertFalse(result.identical)
        self.assertEqual(result.geometry_equal, geometry_equal)
        codes = [item.code for item in result.differences]
        self.assertIn(code, codes)
        return result.differences[codes.index(code)]

    def test_same_diameter_distinct_tools_mixed_operations_and_single_last_hole(self):
        body = ("T01", B, SLOT, "T02", "X99.999Y1.000")
        result = compare_drl(_drl(*body, tools=TWO_TOOLS), _drl(*body, tools=TWO_TOOLS))
        self.assertTrue(result.identical)
        self.assertTrue(result.geometry_equal)
        self.assertFalse(result.differences)
        self.assertFalse(result.warnings)

    def test_middle_deletion_and_insertion_do_not_reorder_the_rest(self):
        full = _drl("T01", A, B, C, SLOT)
        short = _drl("T01", A, C, SLOT)
        missing = compare_drl(full, short)
        item = self.assert_difference(missing, "missing", geometry_equal=False)
        self.assertEqual((item.expected.tool, item.expected.line), ("T01", 12))
        self.assertEqual(len(missing.differences), 1)
        extra = compare_drl(short, full)
        item = self.assert_difference(extra, "extra", geometry_equal=False)
        self.assertEqual((item.actual.tool, item.actual.line), ("T01", 12))
        self.assertEqual(len(extra.differences), 1)

    def test_new_record_does_not_change_which_repeat_was_removed(self):
        result = compare_drl(_drl("T01", A, B, A), _drl("T01", B, A, C))
        self.assertEqual([d.code for d in result.differences], ["missing", "extra"])
        self.assertEqual(result.differences[0].expected.line, 11)
        self.assertEqual(result.differences[1].actual.line, 13)

    def test_repeated_holes_warn_even_when_identical_and_preserve_multiplicity(self):
        three = _drl("T01", A, A, A, B)
        same = compare_drl(three, _drl("T01", A, A, A, B))
        self.assertTrue(same.identical)
        self.assertTrue(same.geometry_equal)
        for side in ("expected", "actual"):
            locations = [getattr(item, side) for item in same.warnings if item.code == "duplicate"]
            self.assertEqual([(loc.tool, loc.line) for loc in locations if loc], [("T01", 12), ("T01", 13)])
        item = self.assert_difference(compare_drl(three, _drl("T01", A, A, B)), "missing", geometry_equal=False)
        self.assertEqual(item.expected.tool, "T01")
        self.assertIn(item.expected.line, (11, 12, 13))

    def test_removing_first_of_two_separated_repeats_keeps_remaining_order(self):
        full = _drl("T01", A, B, A)
        short = _drl("T01", B, A)
        missing = compare_drl(full, short)
        self.assertEqual([(item.code, item.expected.line) for item in missing.differences], [("missing", 11)])
        extra = compare_drl(short, full)
        self.assertEqual([(item.code, item.actual.line) for item in extra.differences], [("extra", 11)])

    def test_missing_and_extra_on_opposite_sides_of_unchanged_hole(self):
        result = compare_drl(_drl("T01", A, B, C), _drl("T01", A, C, D))
        self.assertCountEqual([item.code for item in result.differences], ["missing", "extra"])
        missing = self.assert_difference(result, "missing", geometry_equal=False)
        extra = self.assert_difference(result, "extra", geometry_equal=False)
        self.assertEqual((missing.expected.tool, missing.expected.line), ("T01", 12))
        self.assertEqual((extra.actual.tool, extra.actual.line), ("T01", 13))

    def test_wrong_tool_detected_for_same_and_different_diameters(self):
        for second in ("T02C1.400", "T02C3.000"):
            with self.subTest(second=second):
                tools = ("T01C1.400", second)
                expected = _drl("T01", A, B, "T02", C, tools=tools)
                actual = _drl("T01", A, "T02", B, C, tools=tools)
                item = self.assert_difference(compare_drl(expected, actual), "wrong_tool",
                                              geometry_equal=tools == TWO_TOOLS)
                self.assertEqual((item.expected.tool, item.expected.line), ("T01", 13))
                self.assertEqual((item.actual.tool, item.actual.line), ("T02", 14))

    def test_diameter_conflict_with_identical_coordinates_points_to_declaration(self):
        expected = _drl("T01", A, tools=("T01C2.000",))
        actual = _drl("T01", A, tools=("T01C0.079",))
        item = self.assert_difference(compare_drl(expected, actual), "diameter", geometry_equal=False)
        self.assertEqual((item.expected.tool, item.expected.line), ("T01", 5))
        self.assertEqual((item.actual.tool, item.actual.line), ("T01", 5))

    def test_one_micrometre_is_not_a_tolerance(self):
        expected = _drl("T01", A, B, C)
        actual = _drl("T01", A, "X0.001Y0.001", C)
        item = self.assert_difference(compare_drl(expected, actual), "shift", geometry_equal=False)
        self.assertEqual((item.expected.tool, item.expected.line), ("T01", 12))
        self.assertEqual((item.actual.tool, item.actual.line), ("T01", 12))

    def test_slot_start_end_and_direction_are_checked_separately(self):
        expected = _drl("T01", B, "T02", SLOT, tools=TWO_TOOLS)
        for slot, code, same_geometry in (
            (B + "G85" + C, "slot_endpoint", False),
            (A + "G85" + B, "slot_endpoint", False),
            (C + "G85" + A, "slot_reversed", True),
        ):
            with self.subTest(slot=slot):
                actual = _drl("T01", B, "T02", slot, tools=TWO_TOOLS)
                item = self.assert_difference(compare_drl(expected, actual), code, geometry_equal=same_geometry)
                self.assertEqual((item.expected.tool, item.expected.line), ("T02", 14))
                self.assertEqual((item.actual.tool, item.actual.line), ("T02", 14))

    def test_reordering_with_repeated_coordinates_preserves_geometry(self):
        expected = _drl("T01", A, B, A, C)
        actual = _drl("T01", A, A, B, C)
        item = self.assert_difference(compare_drl(expected, actual), "order", geometry_equal=True)
        for loc in (item.expected, item.actual):
            self.assertEqual(loc.tool, "T01")
            self.assertIn(loc.line, (12, 13))

    def test_declaration_and_section_order_are_independent(self):
        body = ("T01", A, "T02", B)
        expected = _drl(*body, tools=TWO_TOOLS)
        table = _drl(*body, tools=TWO_TOOLS[::-1])
        sections = _drl("T02", B, "T01", A, tools=TWO_TOOLS)
        self.assert_difference(compare_drl(expected, table), "tool_table", geometry_equal=True)
        self.assert_difference(compare_drl(expected, sections), "section_order", geometry_equal=True)

    def test_reselecting_the_same_tool_keeps_section_boundaries(self):
        expected = _drl("T01", A, B, "T01", C)
        actual = _drl("T01", A, "T01", B, C)
        item = self.assert_difference(compare_drl(expected, actual), "section_order", geometry_equal=True)
        self.assertEqual((item.expected.tool, item.expected.line), ("T01", 12))
        self.assertEqual((item.actual.tool, item.actual.line), ("T01", 13))

    def test_reverse_traversal_of_same_slot_is_an_extra_cut(self):
        result = compare_drl(_drl("T01", SLOT), _drl("T01", SLOT, C + "G85" + A))
        item = self.assert_difference(result, "extra", geometry_equal=False)
        self.assertEqual((item.actual.tool, item.actual.line), ("T01", 12))
        self.assertEqual([(w.code, w.actual.tool, w.actual.line) for w in result.warnings],
                         [("duplicate", "T01", 12)])

    def test_round_holes_at_both_endpoints_are_not_a_slot(self):
        result = compare_drl(_drl("T01", SLOT), _drl("T01", A, C))
        self.assertFalse(result.identical)
        self.assertFalse(result.geometry_equal)
