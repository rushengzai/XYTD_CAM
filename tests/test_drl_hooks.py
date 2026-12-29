from __future__ import annotations

import unittest
from dataclasses import replace
from decimal import Decimal as D

from scripts.drl_hooks import PROTOTYPE, NcTool, TableRow, out_file, set_table
from xytd_cam.modules.drl.selection import parse_layer
from xytd_cam.modules.drl.selection import PROTOTYPE_MACHINE


_TOOLS = ("TOOLS {\nNUM=17\nSHAPE=HOLE\nDRILL_SIZE=10.0004\nFINISH_SIZE=-1\nBIT=synthetic\n}\n"
          "TOOLS {\nNUM=5\nSHAPE=SLOT\nDRILL_SIZE=10.0004\nFINISH_SIZE=10.0004\nSLOT_LENGTH=20\n}\n")
_FEATURES = "$0 r10\nP 0 0 0 P 17 0\nL 1 2 3 4 0 P 5\nP 0 0 0 P 17 0\n"
_LAYER = parse_layer(_TOOLS, _FEATURES)
_SLOT = TableRow(5, "slot", D("0.25401016"), 1)
_HOLE = TableRow(17, "hole", D("0.25401016"), 2)
_ROWS = (_SLOT, _HOLE)


class SetTableTests(unittest.TestCase):
    def test_keeps_input_order_original_tools_and_duplicate_hits(self):
        result = set_table(PROTOTYPE, _LAYER, _ROWS)
        self.assertEqual([(a.index, a.tool.number, a.count) for a in result], [(1, 5, 1), (2, 17, 2)])
        self.assertIs(result[0].tool, _LAYER.tools[5])
        self.assertIs(result[1].tool, _LAYER.tools[17])
        self.assertEqual(result[1].size_mm, D("0.25401016"))

    def test_machine_match_is_exact_and_no_unit_is_inferred(self):
        for machine in ("lt_excellon", "default_excellon", PROTOTYPE_MACHINE.upper(), PROTOTYPE_MACHINE + " "):
            with self.subTest(machine=machine), self.assertRaisesRegex(ValueError, "机台"):
                set_table(replace(PROTOTYPE, name=machine), _LAYER, _ROWS)
        for layer, unit in ((_LAYER, "mil"), (_LAYER, ""), (replace(_LAYER, size_unit="mm"), "mm"),
                            (replace(_LAYER, coordinate_unit="mm"), "mm")):
            with self.subTest(unit=unit), self.assertRaisesRegex(ValueError, "单位"):
                set_table(replace(PROTOTYPE, hook_units=unit), layer, _ROWS)

    def test_unsupported_machine_settings_are_not_silently_normalized(self):
        for changes in (dict(format="excellon1"), dict(nf=(2, 4)), dict(decimal=False), dict(modal_coords=True),
                        dict(incremental=True), dict(break_sr=False), dict(units="inch"), dict(tool_units="mil"),
                        dict(decimal="no"), dict(break_sr="no"), dict(modal_coords=None)):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "机台"):
                set_table(replace(PROTOTYPE, **changes), _LAYER, _ROWS)

    def test_requires_one_exact_assignment_per_used_num(self):
        for rows, reason in (
            ((), "缺少"), ((_SLOT,), "缺少.*NUM=17"), ((_SLOT, _SLOT), "重复"),
            ((replace(_SLOT, num=0), _HOLE), "NUM=0"), ((replace(_SLOT, shape="hole"), _HOLE), "ncSHAPE"),
            ((replace(_SLOT, count=True), _HOLE), "ncCOUNT"), ((_SLOT, replace(_HOLE, count=1)), "ncCOUNT"),
            ((_SLOT, replace(_HOLE, size_mm=D("0.254"))), "ncSIZE"),
            ((_SLOT, replace(_HOLE, size_mm=D("NaN"))), "ncSIZE"),
        ):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, reason):
                set_table(PROTOTYPE, _LAYER, rows)

    def test_source_issues_are_fatal_even_when_diameters_print_the_same(self):
        for table, features, reason in (
            ("", _FEATURES, "缺少实际刀表"), (_TOOLS, "", "没有加工图元"),
            (_TOOLS, _FEATURES.replace("P 17", "P 0"), "刀号为 0"),
            (_TOOLS, _FEATURES.replace("P 17", "P 19"), "不存在"),
            (_TOOLS, _FEATURES.replace("P 17", "P 5"), "形状冲突"),
            (_TOOLS.replace("FINISH_SIZE=-1", "FINISH_SIZE=10"), _FEATURES, "成品径"),
            (_TOOLS, _FEATURES.replace("r10", "r20"), "符号"),
            (_TOOLS, "T 0 0 canned_57 P 0 0.1 0.2 1 '$$job $$layer -FK' 1", "文字"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                set_table(PROTOTYPE, parse_layer(table, features), _ROWS)


class OutFileTests(unittest.TestCase):
    def setUp(self):
        self.table = set_table(PROTOTYPE, _LAYER, _ROWS)
        self.slot = NcTool(12, _SLOT.size_mm, 1, (1,))
        self.hole = NcTool(3, _HOLE.size_mm, 2, (2,))

    def render(self, tools, table=None):
        return out_file(PROTOTYPE, self.table if table is None else table, tools,
                        stage=1, split=1, units="mm", tool_units="mm")

    def test_explicit_nonconsecutive_numbers_are_not_sorted_or_merged_by_size(self):
        blocks = self.render((self.slot, self.hole))
        self.assertEqual(blocks.header, b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT12C0.254\r\n"
                         b"T03C0.254\r\nDETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n")
        self.assertEqual(blocks.changes, {12: b"T12\n", 3: b"T03\n"})
        self.assertEqual(blocks.eof, b"M30\r\n")

    def test_output_machine_and_both_unit_declarations_are_checked_independently(self):
        for machine, units, tool_units in (("lt_excellon", "mm", "mm"), ("default_excellon", "mm", "mm"),
                                           (PROTOTYPE_MACHINE, "inch", "mm"), (PROTOTYPE_MACHINE, "mm", "mil")):
            with self.subTest(machine=machine, units=units, tool_units=tool_units), self.assertRaises(ValueError):
                out_file(replace(PROTOTYPE, name=machine), self.table, (self.slot, self.hole),
                         stage=1, split=1, units=units, tool_units=tool_units)
        for stage, split in ((1, 2), (2, 1)):
            with self.subTest(stage=stage, split=split), self.assertRaisesRegex(ValueError, "stage"):
                out_file(PROTOTYPE, self.table, (self.slot, self.hole),
                         stage=stage, split=split, units="mm", tool_units="mm")

    def test_incomplete_or_ambiguous_nc_table_fails_before_producing_blocks(self):
        s, h = self.slot, self.hole
        for tools, reason in (
            ((), "缺少"), ((s,), "遗漏"), ((s, s), "重复"), ((s, replace(h, number=0)), "刀号"),
            ((s, replace(h, hits=1)), "ncTOOL_HITS"), ((s, replace(h, indices=())), "缺少配刀行"),
            ((s, replace(h, indices=(1,))), "重复引用"), ((s, replace(h, indices=(3,))), "未定义"),
            ((s, replace(h, size_mm=D("0.254"))), "刀径冲突"), ((s, replace(h, size_mm=D("NaN"))), "范围"),
        ):
            with self.subTest(tools=tools), self.assertRaisesRegex(ValueError, reason):
                self.render(tools)
        for table in ((), self.table * 2, self.table[::-1], (replace(self.table[0], count=0), self.table[1])):
            with self.subTest(table=table), self.assertRaises(ValueError):
                self.render((s, h), table)

    def test_special_pair_requires_both_assigned_numbers_in_order(self):
        # 合成 mil 刀径换算为 mm 后分别为 0.20100036 和 2.0100036。
        raw = "".join(f"TOOLS {{\nNUM={num}\nSHAPE=HOLE\nDRILL_SIZE={size}\nFINISH_SIZE={size}\n}}\n"
                      for num, size in ((7, "7.9134"), (4, "79.134")))
        layer = parse_layer(raw, "$0 r7.9134\n$1 r79.134\nP 0 1 0 P 7 0\nP 1 1 1 P 4 0\n")
        rows = (TableRow(7, "hole", D("0.20100036"), 1), TableRow(4, "hole", D("2.0100036"), 1))
        table = set_table(PROTOTYPE, layer, rows)
        a, b = (NcTool(i, row.size_mm, 1, (i,)) for i, row in enumerate(rows, 1))
        self.assertIn(b"T01C0.201\r\nT02C2.010\r\n", self.render((a, b), table).header)
        for tools, assigned in (((a,), table[:1]), ((replace(b, indices=(1,)),), (replace(table[1], index=1),)),
                                ((b, a), table), ((a, replace(b, number=3)), table)):
            with self.subTest(tools=tools), self.assertRaisesRegex(ValueError, "特殊刀"):
                self.render(tools, assigned)
