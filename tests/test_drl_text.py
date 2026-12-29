import unittest
from decimal import Decimal

from xytd_cam.modules.drl.basics import expand_text


TEXT = "T 1 -2 canned_57 P 0 0.119 0.166 1.31234 '$$job $$layer -FK' 1;0,1,2=1"


def synthetic_font(chars="CDZ_-FK"):
    """每个字符只画一个测试点，D 的点偏离原点。"""
    rows = ["XSIZE 0.060000", "YSIZE 0.088800", "OFFSET 0.000000"]
    for char in chars:
        pos = "0.014400" if char == "D" else "0.000000"
        rows.extend((f"CHAR {char}", f"LINE {pos} {pos} {pos} {pos} P R 0.012000", "ECHAR"))
    return "\n".join(rows)


class DrlTextTests(unittest.TestCase):
    def test_coordinates_in_inches_and_diameter_in_mils_before_output_rounding(self):
        points = expand_text(TEXT, "cd", "z_", synthetic_font())
        self.assertEqual(len(points), 7)
        self.assertEqual(points[0], (Decimal("1.00787404"), Decimal("-1.99212596"), Decimal("15.74808")))
        self.assertEqual(points[1][0], Decimal("1.1218945008"))
        self.assertEqual(points[1][1].quantize(Decimal("0.00000001")), Decimal("-1.97311214"))
        # 空格占一个字位，没有孔。实际临时层名中的下划线也占一个字位并有孔。
        self.assertEqual(points[2][0], Decimal("1.29287404"))
        self.assertEqual(points[3][0], Decimal("1.38787404"))
        self.assertEqual(points[4][0], Decimal("1.57787404"))
        self.assertEqual(points[-1][0], Decimal("1.76787404"))
        without_temp_suffix = expand_text(TEXT, "cd", "z", synthetic_font())
        self.assertEqual(len(without_temp_suffix), 6)
        self.assertEqual(points[-1][0] - without_temp_suffix[-1][0], Decimal("0.095"))

    def test_unsupported_layouts_are_not_silently_approximated(self):
        for old, new in (("canned_57", "standard"), ("P 0", "P 1"), ("P 0", "N 0"),
                         ("0.119", "0.120"), ("0.166", "0.167"), ("1.31234", "1.31235"),
                         ("$$layer", "L"), (" -FK", "  -FK"), ("T 1 ", "T NaN ")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                expand_text(TEXT.replace(old, new), "cd", "z_", synthetic_font())
        with self.assertRaises(ValueError):
            expand_text(TEXT, "cd", "", synthetic_font())

    def test_bad_font_cannot_return_partial_points(self):
        font = synthetic_font()
        bad_fonts = (
            synthetic_font("CDZ-FK"), synthetic_font("CDZ_-FKK"),
            font.replace("0.060000", "0.060001"), font.replace("0.012000", "0.013000"),
            font.replace("LINE 0.000000", "LINE 0.014400"),
            font.replace("0.014400", "0.014410"), font[:-5],
        )
        for i, bad in enumerate(bad_fonts):
            with self.subTest(i=i), self.assertRaises(ValueError):
                expand_text(TEXT, "cd", "z_", bad)


if __name__ == "__main__":
    unittest.main()
