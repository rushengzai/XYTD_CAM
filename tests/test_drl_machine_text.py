"""独立机台钻字只认成对的 FEATURES 尺寸，不改归档和 LT 字体规则。"""

from decimal import Decimal
import unittest
from unittest.mock import Mock

from xytd_cam.modules.drl.basics import VERIFIED_TEXT_SIZES, _expand, expand_text, verified_text_size
from xytd_cam.modules.drl.verify import _text_origin, _text_points


def _line(width: str, height: str) -> str:
    return (f"#T 1 2 canned_57 P 0 N {width} {height} 1.31234 '$$job $$layer -FK' "
            "1;.canned_text,.nomenclature,.drill=non_plated")


class IndependentTextSizeTests(unittest.TestCase):
    def test_size_pairs_keep_units_and_original_precision(self):
        old = (("3.0226", "4.2164"), ("0.119", "0.166"))
        new = (("2.5", "3.5"), ("0.0984252", "0.1377953"))
        self.assertEqual(VERIFIED_TEXT_SIZES, (old, new))
        self.assertNotIn((old[0], new[1]), VERIFIED_TEXT_SIZES)
        self.assertNotIn((new[0], old[1]), VERIFIED_TEXT_SIZES)
        for metric, imperial in VERIFIED_TEXT_SIZES:
            for pair, inch in ((metric, False), (imperial, True)):
                self.assertEqual(verified_text_size(_line(*pair), inch=inch), pair)
                with self.assertRaises(ValueError):
                    verified_text_size(_line(*pair), inch=not inch)

    def test_rejects_truncated_mixed_or_rounded_input(self):
        for value in ("", "#T 1 2 canned_57 P 0 N 2.5", _line("2.5", "4.2164"), _line("3.0226", "3.5"),
                      _line("0.119", "0.1377953"), _line("0.0984252", "0.166"), _line("2.5000", "3.5"),
                      _line("2.5", "3.5001"), _line("0.0984253", "0.1377953"), _line("0.0984252", "0.1377952"),
                      _line("0.0984252", "0.13779528")):
            for inch in (False, True):
                with self.subTest(value=value, inch=inch), self.assertRaisesRegex(ValueError, "字号"):
                    verified_text_size(value, inch=inch)

    def test_legacy_archive_parser_must_not_treat_other_sizes_as_verified(self):
        archive = "T 1 2 canned_57 P 0 0.0984252 0.13779528 1.31234 '$$job $$layer -FK' 1;0,1,2=1"
        with self.assertRaisesRegex(ValueError, "字号"):
            expand_text(archive, "2p1234", "f01_", "")

    def test_only_independent_channel_accepts_new_size_with_unmodified_template(self):
        original, added = VERIFIED_TEXT_SIZES
        for inch in (False, True):
            self.assertEqual(_text_origin(_line(*original[inch]), inch=inch), ["1", "2"])
            line = _line(*added[inch])
            with self.assertRaisesRegex(ValueError, "字号"):
                _text_origin(line, inch=inch)
            self.assertEqual(_text_origin(line, inch=inch, xytd=True), ["1", "2"])
            for before, after in (("canned_57", "standard"), ("P 0 N", "P 1 N"), ("1.31234", "1.31235"),
                                  ("-FK", "-FF"), ("non_plated", "plated")):
                with self.subTest(before=before), self.assertRaisesRegex(ValueError, "模板"):
                    _text_origin(line.replace(before, after), inch=inch, xytd=True)

    def test_mismatched_pairs_stop_before_expansion_and_matched_still_require_verified_font(self):
        for metric, expected in VERIFIED_TEXT_SIZES:
            mm = _line(*metric).replace("#T 1 2 ", "#T 25.4 50.8 ")
            for _, imperial in VERIFIED_TEXT_SIZES:
                error = "字体" if expected == imperial else "不配套"
                with self.subTest(metric=metric, imperial=imperial), self.assertRaisesRegex(ValueError, error):
                    tuple(_text_points(mm, _line(*imperial), "2p1", "f01_", b"", Mock(), xytd=True))

    def test_dot_origin_pitch_and_layer_suffix_remain_fixed(self):
        font = "XSIZE 0.060000\nYSIZE 0.088800\nOFFSET 0.000000\n" + "".join(
            f"CHAR {char}\nLINE 0.000000 0.000000 0.000000 0.000000 P R 0.012000\n"
            "LINE 0.014400 0.014400 0.014400 0.014400 P R 0.012000\nECHAR\n"
            for char in "2P1F0_-K"
        )
        dots = _expand((Decimal(0), Decimal(0)), "2p1", "f01_", font)
        text = "2P1 F01_ -FK"
        self.assertEqual(dots[::2], tuple(
            (Decimal("0.00787404") + index * Decimal("0.095"), Decimal("0.00787404"), Decimal("15.74808"))
            for index, char in enumerate(text) if char != " "
        ))
        self.assertEqual(len(dots), 2 * len(text.replace(" ", "")))
        for index, (x, y, diameter) in enumerate(dots[1::2]):
            self.assertEqual(x - dots[2 * index][0], Decimal("0.0190204608"))
            self.assertEqual(y.quantize(Decimal("1e-12")), Decimal("0.026887864865"))
            self.assertEqual(diameter, Decimal("15.74808"))
