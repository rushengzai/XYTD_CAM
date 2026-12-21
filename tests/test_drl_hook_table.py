from __future__ import annotations

import unittest

from scripts.drl_hook_check import check_table
from scripts.drl_hook_input import parse_hook_input


_INPUT = parse_hook_input("""
set ncMACHINE = (sample_excellon)
set ncLAYER = (synthetic_)
set ncSHAPE = (hole slot hole)
set ncSIZE = (.25401016 .25401016 .508)
set ncCOUNT = (4 1 2)
set ncDESIGNATOR = ("" "" "last")
""")
_MM = ("0.25401016", "0.25401016", "0.508")
# 只核对前三列语义。后续为合成占位字段，含独立空列。
_TAIL = 'mode 300 40 20 1 2 900 10 ""'
_FIRST = f"1 10.0004 n {_TAIL}"
_SECOND = f"2 10.0004 n {_TAIL}"
_THIRD = f"3 20 n {_TAIL}"
_RESULT = "\r\n".join((_FIRST, _SECOND, _THIRD))


class LtTableColumnTests(unittest.TestCase):
    def check(self, sizes, pairs, *, machine="lt_excellon", mode="regular", width=None):
        data = {
            "ncMACHINE": (machine,), "ncLAYER": ("synthetic_",),
            "ncSHAPE": ("hole",) * len(sizes), "ncCOUNT": ("3",) * len(sizes), "ncSIZE": sizes,
        }
        rows = []
        for i, (size, pair) in enumerate(zip(sizes, pairs), 1):
            row = f"{i} {size} n {mode} 125 72 machine 2 sep 660 3 {size} {pair} 730"
            rows.append(" ".join(row.split()[:width]) if width else row)
        # 结果顺序与输入相反，原行号才是 ncSIZE 的索引。
        return check_table(data, " \r\n".join(reversed(rows)) + " \r\n", sizes)

    def test_all_rows_short_cannot_pass_or_treat_last_value_as_candidate(self):
        for pair, count in ((" ", 13), ("6 ", 14)):
            with self.subTest(pair=pair):
                report = self.check(("315.0", "1680.00"), (pair, pair))
                self.assertEqual(len(report.issues), 2)
                self.assertIn("结果第 1 行 → 原行 2 ncSIZE=1680.00", report.issues[0])
                for issue in report.issues:
                    self.assertIn(f"仅 {count} 列，疑似缺列", issue)
                    self.assertIn("第 13、14 列候选序号", issue)
                self.assertNotIn("候选序号 '730'", "\n".join(report.details))

    def test_equal_candidate_numbers_do_not_rename_or_collapse_rows(self):
        report = self.check(("0.3150", ".315", "1.680"), ("6 6", "6 6", "2 2"))
        self.assertEqual(report.issues, [])
        self.assertIn("结果第 3 行 → 原行 1 ncSIZE=0.3150 第 13、14 列候选序号 '6'、'6'", report.details)
        self.assertIn("结果第 2 行 → 原行 2 ncSIZE=.315 第 13、14 列候选序号 '6'、'6'", report.details)
        self.assertIn("不能据此确定最终刀号", "\n".join(report.details))

    def test_candidate_group_conflicts_keep_both_raw_sizes_and_original_indices(self):
        report = self.check(("315", "315.000", "315.00001"), ("8 8", "6 6", "6 6"))
        self.assertEqual(len(report.issues), 2)
        self.assertRegex(report.issues[0], r"同组不同原始刀径.*原行 3 ncSIZE=315\.00001.*原行 2 ncSIZE=315\.000")
        self.assertRegex(report.issues[1], r"同数值不同组.*原行 2 ncSIZE=315\.000 候选序号 6.*原行 1 ncSIZE=315 候选序号 8")

    def test_ambiguous_candidate_pair_is_not_used_as_a_group(self):
        for pair in ("7 4", "0 7", '"" 7', "7 ''", "7 3.5", "7 -1"):
            with self.subTest(pair=pair):
                report = self.check(("315", "315.0"), (pair, "5 5"))
                self.assertEqual(len(report.issues), 1)
                self.assertIn("原行 1 ncSIZE=315 第 13、14 列候选序号", report.issues[0])

    def test_generic_rows_keep_original_column_rules(self):
        for kwargs in ({"width": 11}, {"width": 12}, {"mode": "other"},
                       {"machine": "sample_excellon"}, {"machine": "LT_EXCELLON"}):
            with self.subTest(kwargs=kwargs):
                report = self.check(("0.315",), (" ",), **kwargs)
                self.assertEqual(report.issues, [])
                self.assertNotIn("候选序号", "\n".join(report.details))


class HookTableTests(unittest.TestCase):
    def test_reordered_main_and_pilot_rows_use_original_indices_and_distinct_units(self):
        result = "\n".join((_THIRD, f"2 3.5 y {_TAIL}", "", _SECOND, _FIRST))
        report = check_table(_INPUT, result, _MM)
        self.assertEqual(report.issues, ["结果行 [2] 为引孔，未用主刀基准推定引孔刀径或单位"])
        self.assertIn("ncSIZE 全表候选单位 mm", report.details)
        self.assertIn("主刀 tool_size 全表候选单位 mil", report.details)
        rows = [d.split("，")[0] for d in report.details if d.startswith("结果第")]
        self.assertEqual(rows, [
            "结果第 1 行 → 原行 3 主刀 tool_size=20",
            "结果第 2 行 → 原行 2 引孔 tool_size=3.5",
            "结果第 4 行 → 原行 2 主刀 tool_size=10.0004",
            "结果第 5 行 → 原行 1 主刀 tool_size=10.0004",
        ])
        self.assertIn("原行 2 slot ncSIZE=.25401016 ncCOUNT=1", "\n".join(report.details))

    def test_equal_diameters_are_not_deduplicated_or_replaced_by_pilot(self):
        with self.assertRaisesRegex(ValueError, "独立刀径"):
            check_table(_INPUT, _RESULT, (_MM[0], _MM[2]))
        for row in ("", f"2 10.0004 y {_TAIL}"):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, r"缺少.*\[2\].*主刀"):
                check_table(_INPUT, "\n".join((_FIRST, row, _THIRD)), _MM)
        with self.assertRaisesRegex(ValueError, "原行号 1 重复"):
            check_table(_INPUT, _RESULT + "\n" + _FIRST, _MM)

    def test_empty_quoted_columns_and_extensions_survive_without_inventing_meaning(self):
        extra = " '' 'two words' 0.0000"
        result = "\n".join(row + extra for row in (_FIRST, _SECOND, _THIRD))
        report = check_table(_INPUT, result, _MM)
        self.assertEqual(report.issues, [])
        rows = [d for d in report.details if d.startswith("结果第")]
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertIn("15 列", row)
            self.assertIn("'10', '', '', 'two words', '0.0000'", row)
        mixed = check_table(_INPUT, _RESULT + extra, _MM)
        self.assertTrue(any("列数不一致" in issue for issue in mixed.issues))

    def test_exact_intermediate_diameter_detects_submicron_compensation(self):
        report = check_table(_INPUT, _RESULT.replace("2 10.0004 n", "2 10.0005 n"), _MM)
        self.assertIn("ncSIZE 全表候选单位 mm", report.details)
        self.assertIn("tool_size 全表候选单位 无", report.details)
        self.assertTrue(any("结果第 2 行 → 原行 2" in issue and "补偿" in issue for issue in report.issues))
        data = dict(_INPUT, ncSIZE=(".254", ".25401016", ".508"))
        report = check_table(data, _RESULT, _MM)
        self.assertTrue(any("原行 1 ncSIZE" in issue for issue in report.issues))
        self.assertIn("tool_size 全表候选单位 mil", report.details)

    def test_mixed_units_cannot_be_explained_by_one_column_unit(self):
        data = dict(_INPUT, ncSIZE=("254.01016", ".25401016", ".508"))
        result = _RESULT.replace("3 20 n", "3 .020 n")
        report = check_table(data, result, _MM)
        for name in ("ncSIZE", "tool_size"):
            self.assertIn(f"{name} 全表候选单位 无", report.details)
            self.assertTrue(any(issue.startswith(name) and "唯一候选单位" in issue for issue in report.issues))
        self.assertIn("原行 1 ncSIZE 候选单位 μm", report.details)
        self.assertIn("结果第 3 行 → 原行 3 tool_size 候选单位 inch", report.details)
        self.assertFalse(any("补偿" in issue for issue in report.issues))

    def test_missing_evidence_is_not_treated_as_agreement(self):
        report = check_table(_INPUT)
        self.assertTrue(any("未提供逐行独立刀径" in issue for issue in report.issues))
        self.assertTrue(any("未提供 set_table 结果" in issue for issue in report.issues))
        self.assertFalse(any("全表候选单位" in d for d in check_table(_INPUT, _RESULT).details))

    def test_invalid_input_indices_and_result_rows_have_locations(self):
        for prefix in ("0 10 n", "4 10 n", "-1 10 n", "1.0 10 n", "1 0 n", "1 NaN n", "1 10 x"):
            with self.subTest(prefix=prefix), self.assertRaisesRegex(ValueError, "结果第 2 行"):
                check_table(_INPUT, "\n" + prefix + " " + _TAIL, _MM)
        for result in ('1 10 n mode 300 40 20 1 2 900', '1 10 n "open'):
            with self.subTest(result=result), self.assertRaisesRegex(ValueError, "结果第 1 行"):
                check_table(_INPUT, result, _MM)
        with self.assertRaisesRegex(ValueError, "缺少.*主刀"):
            check_table(_INPUT, "", _MM)

    def test_no_quoted_fragments_or_hidden_control_characters_in_result(self):
        for prefix in ('2"" 10.0004 n', '2 10.0"004" n', "2 10.0004 n''"):
            invalid = _RESULT.replace(_SECOND, prefix + " " + _TAIL)
            with self.subTest(prefix=prefix), self.assertRaisesRegex(ValueError, "结果第 2 行.*引号"):
                check_table(_INPUT, invalid, _MM)
        for char in ("\0", "\r", "\x1b", "\x7f", "\x85", "\u2028", "\u2029"):
            invalid = _RESULT.replace(_SECOND, _SECOND + f' "extra{char}text"')
            with self.subTest(char=char), self.assertRaisesRegex(ValueError, "结果第 2 行.*控制符"):
                check_table(_INPUT, invalid, _MM)

    def test_missing_misaligned_and_invalid_input_arrays_stop_before_comparison(self):
        for name, values in (("ncSIZE", ()), ("ncCOUNT", ("1", "2")), ("ncDESIGNATOR", ("",)),
                             ("ncSHAPE", ("hole", "", "hole")), ("ncCOUNT", ("1", "-1", "2")),
                             ("ncMACHINE", ("a", "b")), ("ncSIZE", (".254", "1e-2", ".508"))):
            with self.subTest(field=name, values=values), self.assertRaisesRegex(ValueError, name):
                check_table({**_INPUT, name: values}, _RESULT, _MM)
