from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.drl_hook_input import parse_hook_input, parse_tool_report, read_hook_input, read_hook_text


class HookInputTests(unittest.TestCase):
    def test_native_reports_share_only_the_static_literal_parser_with_hooks(self):
        native = "set ncrepHITS = ('3' '42')\nset ncrepTOOL = (1 1)"
        self.assertEqual(parse_tool_report(native), {"ncrepHITS": ("3", "42"), "ncrepTOOL": ("1", "1")})
        self.assertEqual(parse_tool_report("set gTOOLtype2=(standard)"), {"gTOOLtype2": ("standard",)})
        with self.assertRaises(ValueError):
            parse_hook_input(native)
        for line in ("set ncSHAPE=(hole)", "set ncrepHITS=(0)", "set gTOOLshape=($a)", "cd /"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                parse_tool_report(native + "\n" + line)

    def test_retains_field_order_empty_arrays_empty_strings_and_exact_numbers(self):
        fields = parse_hook_input(
            "  # set ncSIZE = (ignored)\r\n\r\n"
            "set ncSIZE=(.004  +01.2000 \\\r\n  -0.0 01)\r\n"
            "set ncDESIGNATOR = (''  \"\" 'A B' \"  C # D  \")\r\n"
            "set ncFULL_STEP = ()\r\n"
        )
        self.assertEqual(list(fields.items()), [
            ("ncSIZE", (".004", "+01.2000", "-0.0", "01")),
            ("ncDESIGNATOR", ("", "", "A B", "  C # D  ")),
            ("ncFULL_STEP", ()),
        ])

    def test_reads_only_explicit_file_in_utf8_bom_or_gbk(self):
        path = Path("synthetic.csh")
        data = "set ncTOOL_SIZE2 = \\\n\t(.020 .040)\nset ncTOOL_CHANGE = (\"\" 'C:/试验 文件')"
        for encoding in ("utf-8", "utf-8-sig", "gbk"):
            with self.subTest(encoding=encoding), patch.object(
                Path, "read_bytes", autospec=True, return_value=data.encode(encoding)
            ) as read_bytes:
                self.assertEqual(read_hook_input(path), {
                    "ncTOOL_SIZE2": (".020", ".040"),
                    "ncTOOL_CHANGE": ("", "C:/试验 文件"),
                })
                read_bytes.assert_called_once_with(path)

    def test_text_reader_preserves_raw_line_endings_without_parsing(self):
        data = "1 0.1200 刀一\r\n2 0.1200 刀二\n"
        with patch.object(Path, "read_bytes", return_value=data.encode("gbk")):
            self.assertEqual(read_hook_text(Path("synthetic.table")), data)

    def test_does_not_ignore_invalid_bytes_or_override_utf8_bom(self):
        for data in (b"\xff", b"\xef\xbb\xbf" + "set ncLAYER = (测试)".encode("gbk")):
            with self.subTest(data=data), patch.object(Path, "read_bytes", return_value=data):
                with self.assertRaises(UnicodeDecodeError):
                    read_hook_input(Path("synthetic.csh"))

    def test_rejects_commands_expansion_and_malformed_assignments(self):
        for line in (
            "source something", "set x = (1)", "set ncSIZE = 1", "set ncSIZE = (1) # comment",
            "set ncA = (1); set ncB = (2)", "set ncA = (1 && echo)", "set ncA = (1 > x)",
            "set ncA = ($1)", 'set ncA = ("$variable")', "set ncA = ('`command`')",
            "set ncA = (!1)", "set ncA = (*)", "set ncA = (a\x00b)", "set ncA = (a\\ b)",
            "set ncA = ('a'b)", "set ncA = ('missing)", "set ncA = ((1))", "set ncA = (1",
        ):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "第 3 行"):
                parse_hook_input("# heading\nset ncB = ()\n" + line)

    def test_identifies_physical_lines_for_duplicates_continuations_and_errors(self):
        for script, reason in (
            ("set ncA = ()\n\nset ncA = (1)", "第 3 行.*重复.*ncA"),
            ("set ncA = (1 \\\n 2 \\\n $var)", "第 3 行.*ncA"),
            ("# example\nset ncA = (1 \\", "第 2 行.*续行"),
            ("set ncA = (1 \\\n# comment\n2)", "第 1 行.*续行"),
        ):
            with self.subTest(script=script), self.assertRaisesRegex(ValueError, reason):
                parse_hook_input(script)
