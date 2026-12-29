"""LT 分刀未确认时，仅独立报告所有实际圆孔都无法覆盖的必需位置。"""

import unittest
from unittest.mock import Mock

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.verify import DrillRegistration, verify_drl

if __package__:
    from . import test_drl_findings as base
    from . import test_drl_lt_equivalence as lt
else:
    import test_drl_findings as base
    import test_drl_lt_equivalence as lt


_NC = base._NC.replace("Plate Plate", "Unknown Plate")
_INCH = base._HEADER + (
    "#P 0.0393701 0.0393701 r11.811 P 1 0 N\n"
    "#P 0.0787402 0.0393701 r11.811 P 1 0 N\n"
    "#L 0.1574803 0.0393701 0.1968504 0.0393701 r15.748 P 2\n"
)


class PartialLocationTests(unittest.TestCase):
    def check(self, raw=base._DRL, mm=base._MM, inch=_INCH, nc=_NC, reg=base._REG,
              source="", first="镀别", repeat=None):
        args = parse_drl(raw.encode("ascii")), "f01_", mm, nc, reg
        kwargs = dict(inch_features=inch, source_tools=source, read_repeat=repeat)
        # 请求明细不能改变旧调用的首错语义。
        with self.assertRaisesRegex(ValueError, first) as simple:
            verify_drl(*args, **kwargs)
        findings = []
        with self.assertRaises(ValueError) as detailed:
            verify_drl(*args, findings=findings, **kwargs)
        self.assertEqual(str(detailed.exception), str(simple.exception))
        self.assertIn("review", {f.level for f in findings})
        self.assertNotIn("equivalent", {f.level for f in findings})
        errors = "\n".join(f.message for f in findings if f.level == "error")
        self.assertNotRegex(errors, r"T[0-9]+|多圆孔|多孔|多项|多出|多 [0-9]+ 条")
        return errors

    def assert_missing(self, errors, row, tool, diameter, x, y):
        for token in ("缺", "圆孔", f"FEATURES 第 {row} 行", f"源刀号 {tool}",
                      f"钻径 {diameter} µm", f"X={x} mm", f"Y={y} mm"):
            self.assertIn(token, errors)

    def test_unknown_nc_and_one_micron_shift_despite_matching_counts(self):
        errors = self.check(raw=base._DRL.replace("X2.000", "X2.001"))
        self.assert_missing(errors, 3, 1, 300, 2, 1)
        self.assertNotIn("FEATURES 第 2 行", errors)
        self.assertNotIn("2001", errors)

    def test_unknown_flat_tool_type_does_not_hide_missing_location(self):
        errors = self.check(
            raw=lt._DRL.decode("ascii").replace("Y10.000", "Y10.001"),
            mm=lt._HEADER + lt._MM, inch=lt._HEADER + lt._INCH, nc=lt._NC, reg=lt._REG,
            source=lt._SOURCE.replace("non_plated", "unknown"), first="gTOOLtype",
        )
        self.assert_missing(errors, 3, 5, "400.64", "7.4", 10)

    def test_duplicate_center_needs_two_hits_even_if_total_count_matches(self):
        # 原层 X=1 处两次，成品只命中一次。X=2 的另一孔不能抵扣，也不能据此判多。
        mm = base._MM.replace("#P 2 1", "#P 1 1")
        inch = _INCH.replace("0.0787402", "0.0393701")
        for raw in (base._DRL, base._DRL.replace("X2.000Y1.000\n", "")):
            with self.subTest(total=raw.count("\nX")):
                errors = self.check(raw=raw, mm=mm, inch=inch)
                self.assertRegex(errors, r"FEATURES 第 [23] 行")
                for token in ("缺", "圆孔", "1 次", "源刀号 1", "钻径 300 µm", "X=1 mm", "Y=1 mm"):
                    self.assertIn(token, errors)

    def test_other_tool_at_same_center_is_not_a_proven_missing_hole(self):
        raw = base._DRL.replace("DETECT,ON", "T03C0.350\nDETECT,ON").replace("X2.000", "T03\nX2.000")
        self.assertEqual(self.check(raw=raw), "")

    def test_conflicting_diameters_on_one_source_number_cannot_identify_a_missing_size(self):
        mm = base._MM.replace("#P 2 1 r300", "#P 1 1 r400")
        inch = _INCH.replace("0.0787402 0.0393701 r11.811", "0.0393701 0.0393701 r15.748")
        errors = self.check(mm=mm, inch=inch)
        self.assertIn("缺圆孔 1 次", errors)
        self.assertIn("X=1000 Y=1000", errors)
        self.assertNotRegex(errors, r"钻径 [34]00")

    def test_slot_start_cannot_count_as_a_drilled_round_hole(self):
        mm = base._MM.replace("#P 2 1", "#P 4 1")
        inch = _INCH.replace("0.0787402", "0.1574803")
        self.assert_missing(self.check(mm=mm, inch=inch), 3, 1, 300, 4, 1)

    def test_mixed_sources_at_same_center_do_not_identify_one_tool(self):
        mm = base._MM.replace("#P 2 1 r300 P 1", "#P 1 1 r300 P 7")
        inch = _INCH.replace("0.0787402 0.0393701 r11.811 P 1", "0.0393701 0.0393701 r11.811 P 7")
        errors = self.check(mm=mm, inch=inch)
        self.assertIn("至少缺圆孔 1 次", errors)
        self.assertIn("同中心有多个来源", errors)
        self.assertNotIn("源刀号 1", errors)
        self.assertNotIn("源刀号 7", errors)

    def test_numbered_feature_retains_location(self):
        errors = self.check(raw=base._DRL.replace("X2.000", "X2.001"),
                            mm=base._MM.replace("#P 2", "#42 P 2"),
                            inch=_INCH.replace("#P 0.078", "#42 P 0.078"))
        self.assert_missing(errors, 3, 1, 300, 2, 1)

    def test_registered_centers_not_unscaled_source_coordinates_are_compared(self):
        reg = DrillRegistration.from_profile(base._LIMITS, "1.001", "1", 0, False)
        raw = (base._DRL.replace("X1.000", "X1.001").replace("X2.000", "X2.002")
               .replace("X4.000", "X4.004").replace("X5.000", "X5.005"))
        self.assertEqual(self.check(raw=raw, reg=reg), "")
        errors = self.check(raw=raw.replace("X2.002", "X2.001"), reg=reg)
        self.assert_missing(errors, 3, 1, 300, 2, 1)
        self.assertIn("X=2002 Y=1000", errors)
        self.assertNotIn("FEATURES 第 2 行", errors)

    def test_mismatched_units_or_unrecognized_row_cannot_prove_a_location(self):
        raw = base._DRL.replace("X2.000", "X2.001")
        for mm, inch in (
            (base._MM, _INCH.replace("0.0787402", "0.1181102")),
            (base._MM, _INCH.replace("r11.811", "r10.000")),
            (base._MM.replace("#P 2", "#S 2"), _INCH.replace("#P 0.078", "#S 0.078")),
        ):
            with self.subTest(mm=mm, inch=inch):
                self.assertEqual(self.check(raw=raw, mm=mm, inch=inch), "")

    def test_ambiguous_registration_never_guesses_or_fetches_a_repeat(self):
        reg = DrillRegistration.from_profile(base._LIMITS, "1.00001", "1.0003", 0, False)
        mm = base._MM.replace("#P 2 1", "#P 50.15 79.68708")
        inch = _INCH.replace("0.0787402 0.0393701", "1.9744094 3.1372866")
        repeat = Mock(side_effect=AssertionError("部分诊断不得另取现场数据"))
        self.assertEqual(self.check(mm=mm, inch=inch, reg=reg, repeat=repeat), "")
        repeat.assert_not_called()

    def test_reversed_oval_slot_is_not_a_missing_circle_at_the_pad_center(self):
        mm = base._HEADER + base._PAD + "#P 4.5 1 oval1400x400 P 2 0 N\n"
        inch = _INCH.partition("#L")[0] + "#P 0.1771654 0.0393701 oval55.118x15.748 P 2 0 N\n"
        raw = base._DRL.replace("X4.000Y1.000G85X5.000", "X5.000Y1.000G85X4.000")
        self.assertEqual(self.check(raw=raw, mm=mm, inch=inch), "")
