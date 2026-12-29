from __future__ import annotations

import unittest
from decimal import Decimal as D

from xytd_cam.modules.drl.selection import parse_layer


def _tool(number=7, shape="HOLE", drill="10.00045", finish="-2e-5"):
    return f"""TOOLS {{
 NUM={number}
 SHAPE={shape}
 TYPE=NON_PLATED
 TYPE2=STANDARD
 MIN_TOL=-0.1
 MAX_TOL=0.2
 BIT=synthetic
 FREEZE=NO
 FINISH_SIZE={finish}
 DRILL_SIZE={drill}
 ORIG_SIZE=-1
 SLOT_LENGTH=0
}}
"""


_PAD = "$5 r10\nP -0.125 3.123456789 5 P 7 0\n"


class DrillLayerTests(unittest.TestCase):
    def test_associates_sparse_numbers_and_preserves_precision_and_native_units(self):
        table = "SLOTS=YES\nTHICKNESS=0\nUSER_PARAMS=REGULAR_MM\n" + _tool() + _tool(812, "SLOT")
        features = ("# symbols\n" + _PAD +
                    "L 1.001 2.102 -3.003 4.004 5 P 812 \nP -0.125 3.123456789 5 P 7 6\n")
        layer = parse_layer(table, features)
        self.assertEqual((layer.coordinate_unit, layer.size_unit), ("inch", "mil"))
        self.assertEqual(tuple(layer.tools), (7, 812))
        tool = layer.tools[7]
        self.assertEqual((tool.number, tool.line), (7, 4))
        self.assertEqual((tool.drill_size, tool.finish_size), (D("10.00045"), D("-2e-5")))
        self.assertEqual(tool.fields, {
            "NUM": "7", "SHAPE": "HOLE", "TYPE": "NON_PLATED", "TYPE2": "STANDARD",
            "MIN_TOL": "-0.1", "MAX_TOL": "0.2", "BIT": "synthetic", "FREEZE": "NO",
            "FINISH_SIZE": "-2e-5", "DRILL_SIZE": "10.00045", "ORIG_SIZE": "-1", "SLOT_LENGTH": "0",
        })
        pad, slot, repeated = layer.features
        self.assertEqual((pad.line, pad.tool_number, pad.symbol, pad.symbol_size), (3, 7, "r10", D(10)))
        self.assertEqual(pad.diameter, D("10.00045"))
        self.assertEqual(pad.start, (D("-0.125"), D("3.123456789")))
        self.assertIsNone(pad.end)
        self.assertEqual(repeated.start, pad.start)
        self.assertEqual((slot.line, slot.tool_number, slot.issue), (4, 812, ""))
        self.assertEqual(slot.start, (D("1.001"), D("2.102")))
        self.assertEqual(slot.end, (D("-3.003"), D("4.004")))

    def test_attributes_resolve_by_index_and_keep_zero_tool_tail(self):
        features = ("$2 r10\n@0 .bit\n@8 .drill_first_last\n&5 synthetic\n"
                    "P 1 2 2 P 7 0;8=1,0=5\nP 1 3 2 P 0 0;8=2\n")
        first, last = parse_layer(_tool(), features).features
        self.assertFalse(first.last)
        self.assertEqual(first.attributes, {".bit": "synthetic", ".drill_first_last": "1"})
        self.assertTrue(last.last)
        self.assertEqual((last.tool_number, last.symbol_size), (0, D(10)))
        self.assertIsNone(last.diameter)
        self.assertIn("刀号为 0", last.issue)

    def test_canned_text_kept_for_separate_expansion(self):
        text = "T 0.25 2.75 canned_57 P 0 0.1 0.2 1.5 '$$job $$layer EXAMPLE' 1;9"
        record, = parse_layer(_tool(), "@9 .canned_text\n" + text).features
        self.assertEqual((record.line, record.start, record.text), (2, (D("0.25"), D("2.75")), text))
        self.assertEqual(record.attributes, {".canned_text": None})
        self.assertIsNone(record.diameter)
        self.assertEqual(record.issue, "")

    def test_oval_pad_centerline_uses_mil_to_inch_without_rounding(self):
        layer = parse_layer(_tool(shape="SLOT"),
                            "$0 oval31.001x10\n$1 oval10x20\nP 0 1 0 P 7 0\nP 1 -1 1 P 0 0\n")
        horizontal, vertical = layer.features
        self.assertEqual(horizontal.start, (D("-0.0105005"), D(1)))
        self.assertEqual(horizontal.end, (D("0.0105005"), D(1)))
        self.assertEqual(horizontal.diameter, D("10.00045"))
        self.assertEqual(vertical.start, (D(1), D("-1.005")))
        self.assertEqual(vertical.end, (D(1), D("-0.995")))
        self.assertEqual(vertical.symbol_size, D(10))
        self.assertIsNone(vertical.diameter)
        self.assertTrue(vertical.issue)

    def test_does_not_guess_diameter_or_match_other_tools_by_size(self):
        for table, issue in (("", "不存在"), (_tool(17), "不存在"),
                             (_tool(shape="SLOT"), "形状"), (_tool(drill="0", finish="10"), "无效"),
                             (_tool(finish="10.00044"), "成品径"),
                             (_tool(drill="10.000501"), "符号")):
            with self.subTest(table=table):
                feature, = parse_layer(table, _PAD).features
                self.assertIsNone(feature.diameter)
                self.assertEqual(feature.symbol_size, D(10))
                self.assertIn(issue, feature.issue)

    def test_2mm_zero_number_lists_only_matching_candidates_and_does_not_assign(self):
        size = str(D("2.000") / D("0.0254"))
        small = str(D("0.079") / D("0.0254"))
        table = _tool(2, drill=small) + _tool(4, "SLOT", size) + _tool(6, drill=size, finish="-1")
        features = "$1 r78.740\nP 0 0 1 P 0 0\nP 1 1 1 P 44 0\n"
        for feature in parse_layer(table, features).features:
            self.assertIsNone(feature.diameter)
            self.assertIn(f"NUM=6 DRILL_SIZE={size} mil", feature.issue)
            self.assertIn("不据此配刀", feature.issue)
            self.assertNotIn("NUM=2", feature.issue)
            self.assertNotIn("NUM=4", feature.issue)
        missing, _ = parse_layer(_tool(drill=small), features).features
        self.assertIn("未找到", missing.issue)
        conflict, = parse_layer(_tool(drill=small, finish=size), _PAD.replace("r10", "r78.740")).features
        self.assertIn("成品径", conflict.issue)
        self.assertIsNone(conflict.diameter)

    def test_multiple_same_size_candidates_are_bounded(self):
        table = "".join(_tool(number) for number in range(10, 15))
        feature, = parse_layer(table, _PAD).features
        self.assertIsNone(feature.diameter)
        self.assertEqual(feature.issue.count("NUM="), 3)
        self.assertIn("…", feature.issue)

    def test_empty_layer_may_have_child_steps(self):
        self.assertEqual(parse_layer("SLOTS=YES\nTHICKNESS=0\nUSER_PARAMS=\n", "").features, ())

    def test_unsupported_or_broken_source_fails_with_location(self):
        for table in ("UNITS=MM\n" + _tool(), _tool() + _tool(), _tool()[:-2],
                      _tool(drill="NaN"), _tool(finish="inf"), _tool().replace("NUM=7", "NUM=7\nNUM=9"),
                      _tool().replace("NUM=7\n", ""), _tool().replace("TYPE2=", "UNKNOWN=")):
            with self.subTest(table=table), self.assertRaisesRegex(ValueError, r"tools:\d+"):
                parse_layer(table, _PAD)
        for features in ("UNITS=MM\n" + _PAD, "$5 r10\n" + _PAD, _PAD.replace(" P 7", " N 7"),
                         _PAD.replace("r10", "s10"), _PAD.replace("r10", "oval10x10"),
                         _PAD.replace("r10", "oval10x15").replace("7 0", "7 2"),
                         _PAD.replace("5 P", "8 P"), _PAD.replace("-0.125", "NaN"),
                         _PAD + "A 0 1 2 3", _PAD + "P 1 2", _PAD + "L 1 1 1 1 5 P 7",
                         _PAD.strip() + ";3=2", "@3 .drill_first_last\n" + _PAD.strip() + ";3=9"):
            with self.subTest(features=features), self.assertRaisesRegex(ValueError, r"features:\d+"):
                parse_layer(_tool(), features)
