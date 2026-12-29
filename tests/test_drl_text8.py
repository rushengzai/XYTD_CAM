"""独立机台钻字的方向、原点、空格和双单位模板。"""

from decimal import Decimal as D
import unittest

from xytd_cam.modules.drl.basics import _expand, paired_text_origins
from xytd_cam.modules.drl.verify import _text_points


def _line(size: str, angle="90", suffix="-FK", *, inch=False):
    position = "1 2" if inch else "25.4 50.8"
    return (f"#T {position} canned_57 P {angle} N {size} 1.31234 '$$job $$layer {suffix}' "
            "1;.canned_text,.nomenclature,.drill=non_plated")


class IndependentTextTemplateTests(unittest.TestCase):
    rotated = _line("2.5 3.5"), _line("0.0984252 0.1377953", inch=True)
    spaced = _line("3.048 4.2672", "0", "- FK"), _line("0.12 0.168", "0", "- FK", inch=True)

    def test_explicit_independent_station_and_font_still_required(self):
        for pair in (self.rotated, self.spaced):
            with self.subTest(pair=pair):
                self.assertEqual(tuple(paired_text_origins(*pair, xytd=True)), (("25.4", "1"), ("50.8", "2")))
                with self.assertRaises(ValueError):
                    paired_text_origins(*pair, xytd=False)
                with self.assertRaisesRegex(ValueError, "字体"):
                    tuple(_text_points(*pair, "a", "b_", b"unknown", None, xytd=True))

    def test_neither_unit_can_use_the_other_layout_or_precision(self):
        mm, inch = self.rotated
        wide_mm, wide_inch = self.spaced
        for pair in ((mm, wide_inch), (wide_mm, inch), (inch, mm), (wide_inch, wide_mm),
                     (mm, inch.replace("90 N", "0 N")), (mm.replace("90 N", "0 N"), inch),
                     (mm, inch.replace("0.1377953", "0.13779528")),
                     (wide_mm.replace("4.2672", "4.267"), wide_inch),
                     (wide_mm, wide_inch.replace("0.12", "0.120"))):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                paired_text_origins(*pair, xytd=True)

    def test_reject_changed_templates_even_when_both_units_agree(self):
        for pair in (self.rotated, self.spaced):
            for before, after in (("#T", "T"), ("canned_57", "standard"), ("P ", "N "), (" N ", " Y "),
                                  ("1.31234", "1.31235"), ("non_plated", "plated"), ("$$job ", "$$job  "),
                                  ("90 N", "1 N"), ("90 N", "270 N"), ("P 0 N", "P 90 N"),
                                  ("-FK", "- FK"), ("- FK", "-FK"), ("- FK", "-  FK")):
                if before in pair[0]:
                    with self.subTest(pair=pair, change=after), self.assertRaises(ValueError):
                        paired_text_origins(*(s.replace(before, after) for s in pair), xytd=True)


class IndependentTextGeometryTests(unittest.TestCase):
    font = "XSIZE 0.060000\nYSIZE 0.088800\nOFFSET 0.000000\n" + "".join(
        f"CHAR {char}\nLINE 0.000000 0.000000 0.000000 0.000000 P R 0.012000\n"
        "LINE 0.014400 0.014400 0.014400 0.014400 P R 0.012000\nECHAR\n"
        for char in "AB_-FK"
    )
    origin = D("-1"), D("2")

    def test_clockwise_rotates_radius_pitch_and_each_dot_in_font_order(self):
        dots = _expand(self.origin, "a", "b_", self.font, clockwise=True)
        self.assertEqual(len(dots), 12)
        for i, column in enumerate((0, 2, 3, 5, 6, 7)):
            y = D("1.99212596") - column * D("0.095")
            self.assertEqual(dots[2 * i], (D("-0.99212596"), y, D("15.74808")))
            x2, y2, diameter = dots[2 * i + 1]
            self.assertEqual(x2.quantize(D("1e-12")), D("-0.973112135135"))
            self.assertEqual(y2, y - D("0.0190204608"))
            self.assertEqual(diameter, D("15.74808"))

    def test_space_after_dash_advances_both_remaining_glyphs_only(self):
        compact = _expand(self.origin, "a", "b_", self.font)
        spaced = _expand(self.origin, "a", "b_", self.font, spaced=True)
        self.assertEqual(len(spaced), 12)
        self.assertEqual(spaced[:8], compact[:8])
        self.assertEqual(spaced[8:], tuple((x + D("0.095"), y, d) for x, y, d in compact[8:]))
