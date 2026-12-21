from __future__ import annotations

import os
import stat
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.drl_hook_check import check_output
from xytd_cam.core.drl_parser import parse_drl


_HEADER = (b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.254\r\nT02C0.254\r\n"
           b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n")
_BODY = (b"T01\nX1.000Y1.000\nT02\nX2.000Y2.000\n"
         b"T01\nX-1.000Y2.000G85X3.000Y4.000\n")
_DRL = parse_drl(_HEADER + _BODY + b"M30\r\n")


class HookOutputTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.blocks = self.root / "copies"
        self.blocks.mkdir()
        self.parts = {"a_head": _HEADER, "b_one": b"T01\n", "c_two": b"T02\n", "d_end": b"M30\r\n"}
        for name, contents in self.parts.items():
            (self.blocks / name).write_bytes(contents)
        self.data = {
            "ncMACHINE": ("synthetic",), "ncLAYER": ("drill_",), "ncSTAGE": ("1",), "ncSPLIT": ("1",),
            "ncNUM_STAGES": ("1",), "ncNUM_SPLITS": ("1",), "ncUNITS": ("mm",), "ncTOOL_UNITS": ("mm",),
            "ncFORMAT": ("Excellon2",), "ncNF": ("3.3",), "ncTOOL_NUM": ("01", "2"),
            "ncTOOL_SIZE": ("10", "10.0"), "ncTOOL_SIZE2": (".010", ".0100"), "ncTOOL_HITS": ("2", "1"),
            "ncHEADER_PATH": (str(self.root / "a_head"),), "ncEOF_PATH": ("../source/D_END",),
            "ncTOOL_CHANGE": ("source/b_one", r"source\c_two"), "ncTOOL_FINISH": ("", ""),
            "ncFULL_STEP": ("child",), "ncFULL_SR_START": ("",), "ncFULL_SR_END": ("",),
        }

    def check(self, **changes):
        return check_output(dict(self.data, **changes), _DRL, self.blocks, arg2="")

    def test_equal_sizes_separate_tool_numbers_and_reselected_slot_counted_once(self):
        report = self.check()
        self.assertEqual(report.issues, [])
        self.assertIn("ncTOOL_SIZE 全表候选单位 mil", report.details)
        self.assertIn("ncTOOL_SIZE2 全表候选单位 inch", report.details)
        self.assertIn("ncTOOL_FINISH 非空 0/2", report.details)
        self.assertIn("$2 记录为空字符串", report.details)
        self.assertRegex("\n".join(report.details), r"ncHEADER_PATH .*CRLF 10，LF 0")
        self.assertRegex("\n".join(report.details), r"ncTOOL_CHANGE\[T01\] .*CRLF 0，LF 1")

    def test_each_size_column_requires_one_common_unit_across_all_rows(self):
        report = self.check(ncTOOL_SIZE=("10", ".254"), ncTOOL_SIZE2=(".010", ".012"))
        self.assertRegex("\n".join(report.issues), "ncTOOL_SIZE .*全表")
        self.assertRegex("\n".join(report.issues), "T02 ncTOOL_SIZE2 .*不符")
        report = self.check(ncTOOL_SIZE=("254", "254"), ncTOOL_SIZE2=(".2535", ".2544"))
        self.assertEqual(report.issues, [])
        self.assertIn("ncTOOL_SIZE 全表候选单位 μm", report.details)
        self.assertIn("ncTOOL_SIZE2 全表候选单位 mm", report.details)

    def test_counts_and_declaration_order_are_checked_per_tool(self):
        issues = "\n".join(self.check(ncTOOL_HITS=("1", "2")).issues)
        for label in ("T01", "T02"):
            self.assertIn(f"{label} ncTOOL_HITS", issues)
        report = self.check(ncTOOL_NUM=("2", "1"), ncTOOL_HITS=("1", "2"),
                            ncTOOL_CHANGE=self.data["ncTOOL_CHANGE"][::-1])
        self.assertRegex("\n".join(report.issues), "顺序.*ncTOOL_NUM")
        duplicate = parse_drl(_HEADER + _BODY + b"X1.000Y1.000\nM30\r\n")
        report = check_output(dict(self.data, ncTOOL_HITS=("3", "1")), duplicate, self.blocks, "")
        self.assertRegex("\n".join(report.issues), "重复加工")

    def test_rejects_ambiguous_tool_numbers_and_misaligned_arrays(self):
        for name, values in (
            ("ncTOOL_NUM", ("1", "01")), ("ncTOOL_HITS", ("1", "-1")), ("ncTOOL_SIZE2", (".010",)),
            ("ncTOOL_CHANGE", ("",)), ("ncTOOL_SPEED", ("0",)), ("ncFULL_SR_END", ("", "")),
            ("ncHEADER_PATH", ()),
        ):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                self.check(**{name: values})

    def test_order_difference_does_not_hide_an_incompatible_diameter(self):
        report = self.check(ncTOOL_NUM=("2", "1"), ncTOOL_SIZE=("1.999", "10"),
                            ncTOOL_HITS=("1", "2"), ncTOOL_CHANGE=self.data["ncTOOL_CHANGE"][::-1])
        self.assertRegex("\n".join(report.issues), "顺序.*ncTOOL_NUM")
        self.assertRegex("\n".join(report.issues), "T02 ncTOOL_SIZE .*不符")

    def test_unverifiable_empty_finish_alone_is_not_evidence_of_matching_blocks(self):
        self.blocks = self.root / "only_finish"
        self.blocks.mkdir()
        (self.blocks / "finish").write_bytes(b"")
        report = self.check(ncHEADER_PATH=("",), ncEOF_PATH=("",), ncTOOL_CHANGE=("", ""),
                            ncTOOL_FINISH=("finish", ""))
        self.assertIn("没有可与成品逐字节对照的分块", report.issues)

    def test_format_units_and_multistage_limitations_remain_visible(self):
        for key, value in (("ncFORMAT", "other"), ("ncNF", "2.4"), ("ncUNITS", "inch"),
                           ("ncTOOL_UNITS", "inch"), ("ncNUM_STAGES", "2"), ("ncNUM_SPLITS", "2")):
            with self.subTest(key=key):
                self.assertTrue(self.check(**{key: (value,)}).issues)
        for key in ("ncSTAGE", "ncSPLIT", "ncNUM_STAGES", "ncNUM_SPLITS"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.check(**{key: ("0" if key.startswith("ncNUM") else "2",)})

    def test_reads_only_named_copies_never_recorded_paths_second_argument_or_side_files(self):
        side = self.blocks / "side.log"
        side.write_bytes(b"unrelated")
        original = Path.open
        allowed = {self.blocks / name for name in self.parts}

        def guarded_open(path, *args, **kwargs):
            self.assertIn(path, allowed)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", guarded_open):
            for arg2, detail in ((str(self.root / "a_head"), "逐字等于 ncHEADER_PATH"),
                                 (str(side), "与各块路径均不同")):
                with self.subTest(arg2=arg2):
                    report = check_output(self.data, _DRL, self.blocks, arg2)
                    self.assertIn(detail, "\n".join(report.details))
                    self.assertRegex("\n".join(report.issues), "旁文件.*side.log")

    def test_missing_evidence_and_all_empty_paths_cannot_pass(self):
        missing = "\n".join(check_output(self.data).issues)
        for reason in ("未提供成品", "$2 未记录", "未提供隔离"):
            self.assertIn(reason, missing)
        self.blocks = self.root / "empty"
        self.blocks.mkdir()
        report = self.check(ncHEADER_PATH=("",), ncEOF_PATH=("",), ncTOOL_CHANGE=("", ""))
        self.assertIn("未记录非空分块路径", report.issues)
        self.assertRegex("\n".join(self.check().issues), "ncEOF_PATH .*缺少对应分块")

    def test_only_the_absence_of_exactly_attested_tool_blocks_is_optional(self):
        optional = frozenset({"ncHEADER_PATH", "ncTOOL_CHANGE[T01]", "ncTOOL_FINISH[T02]"})
        data = dict(self.data, ncTOOL_FINISH=("", "finish"))
        (self.blocks / "b_one").unlink()
        self.assertTrue(check_output(data, _DRL, self.blocks, "", argc=2).issues)
        report = check_output(data, _DRL, self.blocks, "", optional_blocks=optional)
        self.assertEqual(report.issues, [])
        self.assertEqual(sum("未生成分块" in s for s in report.details), 2)
        (self.blocks / "b_one").write_bytes(self.parts["b_one"])
        (self.blocks / "finish").write_bytes(b"")
        report = check_output(data, _DRL, self.blocks, "", optional_blocks=optional)
        self.assertEqual(len(report.issues), 2)
        for marker in ("ncTOOL_CHANGE[T01]", "ncTOOL_FINISH[T02]"):
            self.assertIn(f"{marker} 目录中存在分块，与本轮未生成该块的实录矛盾", report.issues)
        (self.blocks / "a_head").unlink()
        (self.blocks / "c_two").unlink()
        (self.blocks / "b_one").write_bytes(b"T02\n")
        (self.blocks / "finish").write_bytes(b"extra")
        report = check_output(data, _DRL, self.blocks, "", optional_blocks=optional)
        for marker in ("ncHEADER_PATH", "ncTOOL_CHANGE[T01]", "ncTOOL_CHANGE[T02]", "ncTOOL_FINISH[T02]"):
            self.assertIn(marker, str(report.issues))

    def test_native_sizes_keep_both_quantizations_independent_and_half_micron_visible(self):
        data = dict(self.data, ncTOOL_SIZE=("254.48", "254.45"), ncTOOL_SIZE2=(".2545", ".2544"),
                    ncTOOL_SLOT=("yes", "no"), ncTOOL_NIBBLE=("no", "no"))
        sizes = dict(T01=Decimal("254.48"), T02=Decimal("254.45"))
        self.assertEqual(check_output(data, _DRL, self.blocks, "", nc_sizes=sizes).issues, [])
        data.update(ncTOOL_SIZE=("254.5", "254.45"), ncTOOL_SIZE2=(".2545", ".2545"))
        sizes["T01"] = Decimal("254.5")
        issues = check_output(data, _DRL, self.blocks, "", nc_sizes=sizes).issues
        self.assertEqual(len(issues), 1)
        self.assertRegex(issues[0], "T01 .*半微米.*2 条")
        data.update(ncTOOL_SIZE=("255.5", "254.45"), ncTOOL_SIZE2=(".2546", ".2545"),
                    ncTOOL_SLOT=("no", "no"))
        sizes["T02"] = Decimal("255")
        issues = str(check_output(data, _DRL, self.blocks, "", nc_sizes=sizes).issues)
        for marker in ("T01 ncTOOL_SIZE ", "T01 ncTOOL_SIZE2 ", "T01 ncTOOL_SLOT", "T02 成品刀径"):
            self.assertIn(marker, issues)

    def test_argument_count_distinguishes_absent_unknown_empty_and_literal(self):
        absent = check_output(self.data, _DRL, self.blocks, argc=1)
        self.assertEqual(absent.issues, [])
        self.assertIn("实录未传第二参数", "\n".join(absent.details))
        unknown = check_output(self.data, _DRL, self.blocks, argc=2)
        self.assertIn("$2 原值未记录", "\n".join(unknown.issues))
        for value, expected in (("", "$2 记录为空字符串"), ("../source/D_END", "逐字等于 ncEOF_PATH")):
            with self.subTest(value=value):
                report = check_output(self.data, _DRL, self.blocks, value, argc=2)
                self.assertEqual(report.issues, [])
                self.assertIn(expected, "\n".join(report.details))

    def test_unexpected_argument_count_or_conflicting_record_cannot_pass(self):
        for count, value, reason in ((0, None, "第一参数"), (1, "", "矛盾"), (1, "literal", "矛盾"),
                                     (3, "literal", "额外参数")):
            with self.subTest(count=count, value=value):
                report = check_output(self.data, _DRL, self.blocks, value, argc=count)
                self.assertIn(reason, "\n".join(report.issues))
                self.assertIn("已检查 4/4 项", "\n".join(report.details))
        for count in (-1, True, "2", 2.0):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "argc"):
                check_output(self.data, _DRL, self.blocks, "", argc=count)
        with self.assertRaisesRegex(ValueError, "字符串"):
            check_output(self.data, _DRL, self.blocks, False, argc=2)

    def test_partial_coverage_lists_empty_candidate_paths_even_without_side_files(self):
        self.blocks = self.root / "partial"
        self.blocks.mkdir()
        (self.blocks / "a_head").write_bytes(_HEADER)
        report = self.check(ncEOF_PATH=("",), ncTOOL_CHANGE=("", ""))
        self.assertIn("已检查 1/4 项", "\n".join(report.details))
        for key in ("ncEOF_PATH", "ncTOOL_CHANGE[T01]", "ncTOOL_CHANGE[T02]"):
            self.assertIn(f"{key} 路径为空", "\n".join(report.issues))
        self.assertNotIn("ncTOOL_FINISH", "\n".join(report.issues))

    def test_unexpected_block_positions_use_raw_bytes_without_inferring_ownership(self):
        (self.blocks / "a_head").write_bytes(b"M48\r\n")
        (self.blocks / "finish").write_bytes(b"T01\n")
        (self.blocks / "start").write_bytes(b"Y4.000\nM30\r\n")
        (self.blocks / "end").write_bytes(b"not-in-file")
        report = self.check(ncTOOL_FINISH=("finish", ""), ncFULL_SR_START=("start",), ncFULL_SR_END=("end",))
        details = "\n".join(report.details)
        self.assertIn("ncHEADER_PATH 成品第 1 至 5 字节", details)
        self.assertIn(f"ncTOOL_FINISH[T01] 成品多处匹配，首处第 {len(_HEADER) + 1} 至 {len(_HEADER) + 4} 字节", details)
        size = len(_HEADER + _BODY + b"M30\r\n")
        self.assertIn(f"ncFULL_SR_START[1] 成品第 {size - 11} 至 {size} 字节", details)
        self.assertIn("ncFULL_SR_END[1] 成品未见完整字节序列", details)
        self.assertNotIn("not-in-file", details)
        for key in ("ncHEADER_PATH", "ncTOOL_FINISH[T01]", "ncFULL_SR_START[1]", "ncFULL_SR_END[1]"):
            self.assertIn(key, "\n".join(report.issues))

    def test_nonempty_finish_and_sr_blocks_cannot_be_assumed_part_of_body(self):
        for name in ("finish", "start", "end"):
            (self.blocks / name).write_bytes(b"T00\n")
        report = self.check(ncTOOL_FINISH=("", "finish"), ncFULL_SR_START=("start",), ncFULL_SR_END=("end",))
        for key in ("ncTOOL_FINISH[T02]", "ncFULL_SR_START[1]", "ncFULL_SR_END[1]"):
            self.assertIn(f"{key} 有内容", "\n".join(report.issues))

    def test_newline_mismatch_in_any_reselection_or_header_triggers_issue(self):
        (self.blocks / "a_head").write_bytes(_HEADER.replace(b"\r\n", b"\n"))
        (self.blocks / "d_end").write_bytes(b"M30\r")
        drl = parse_drl(_HEADER + _BODY.replace(b"\nT01\n", b"\nT01\r\n") + b"M30\r\n")
        report = check_output(self.data, drl, self.blocks, "")
        for key in ("ncHEADER_PATH", "ncEOF_PATH", "ncTOOL_CHANGE[T01]"):
            self.assertIn(f"{key} 与成品候选分块字节不同", "\n".join(report.issues))
        self.assertRegex("\n".join(report.details), "ncEOF_PATH .*孤立 CR 1")

    def test_rejects_case_insensitive_basename_collision_and_invalid_basename(self):
        for path in (r"other\A_HEAD", "second/..", "directory/"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "ncEOF_PATH"):
                self.check(ncEOF_PATH=(path,))

    def test_rejects_hardlinked_copy_before_reading(self):
        os.link(self.blocks / "a_head", self.root / "extra_link")
        with patch.object(Path, "open", side_effect=AssertionError("不应读取硬链接")):
            with self.assertRaisesRegex(ValueError, "ncHEADER_PATH"):
                self.check()

    def test_rejects_reparse_directory_before_listing(self):
        linked = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path, "lstat", return_value=linked), patch.object(
            Path, "iterdir", side_effect=AssertionError("不应遍历重解析目录")
        ):
            with self.assertRaises(ValueError):
                self.check()
