from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from xytd_cam.core.drl_parser import DrlOperation, DrlParseError, DrlTool, parse_drl, read_drl


_HEADER = (b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\n"
           b"T01C0.079\r\nT02C0.079\r\nT03C2.000\r\n"
           b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n")
_HOLE = b"X-0.001Y45.678\n"
_SLOT = b"X12.345Y-8.002G85X-4.300Y0.001\n"
_BODY = b"T01\n" + _HOLE + _SLOT + b"T02\n" + _HOLE + b"T01\n" + _SLOT
_DRL = _HEADER + _BODY + b"M30\r\n"


class DrlParserTests(unittest.TestCase):
    def assert_error(self, data, line, tool, reason):
        with self.assertRaises(DrlParseError) as caught:
            parse_drl(data, "sample.DRL")
        error = caught.exception
        self.assertEqual((error.source, error.line, error.tool), ("sample.DRL", line, tool))
        self.assertIn(reason, error.message)
        self.assertIn(f"sample.DRL:{line}", str(error))
        if tool:
            self.assertIn(tool, str(error))

    def test_preserves_tool_table_section_order_and_mixed_operations(self):
        drl = parse_drl(_DRL)
        self.assertEqual((drl.source, drl.unit), ("<memory>", "mm"))
        # 同径异号、未使用刀具、同一刀号多段均须保留。
        self.assertEqual(drl.tools, (DrlTool("T01", 79, 5), DrlTool("T02", 79, 6), DrlTool("T03", 2000, 7)))
        self.assertEqual([(s.line, s.tool.number) for s in drl.sections], [(12, "T01"), (15, "T02"), (17, "T01")])
        first, single, last = drl.sections
        self.assertIs(first.tool, drl.tools[0])
        self.assertIs(single.tool, drl.tools[1])
        self.assertIs(last.tool, first.tool)
        self.assertEqual(first.operations, (DrlOperation(13, (-1, 45678)),
                                            DrlOperation(14, (12345, -8002), (-4300, 1))))
        self.assertEqual(single.operations, (DrlOperation(16, (-1, 45678)),))
        self.assertEqual(last.operations, (DrlOperation(18, (12345, -8002), (-4300, 1)),))

    def test_duplicate_holes_and_slots_keep_multiplicity_and_line_numbers(self):
        drl = parse_drl(_HEADER + b"T01\n" + _HOLE * 3 + _SLOT * 2 + b"M30")
        self.assertEqual([op.line for op in drl.sections[0].operations], [13, 14, 15, 16, 17])
        self.assertEqual([op.end for op in drl.sections[0].operations], [None] * 3 + [(-4300, 1)] * 2)

    def test_horizontal_vertical_slots_and_three_digit_tool_number(self):
        drl = parse_drl(_HEADER.replace(b"T03", b"T100") + b"T100\n"
                        b"X0.000Y1.000G85X-999.999Y1.000\nX0.000Y1.000G85X0.000Y-1.000\nM30")
        self.assertEqual(drl.sections[0].tool, DrlTool("T100", 2000, 7))
        self.assertEqual(drl.sections[0].operations, (DrlOperation(13, (0, 1000), (-999999, 1000)),
                                                     DrlOperation(14, (0, 1000), (0, -1000))))

    def test_read_preserves_original_lines_and_line_endings(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            path = Path(tmp) / "sample.DRL"
            lf = _DRL.replace(b"\r\n", b"\n")
            for data in (_DRL, lf, lf.replace(b"\n", b"\r\n"), lf.rstrip(b"\n")):
                with self.subTest(data=data):
                    path.write_bytes(data)
                    drl = read_drl(path)
                    self.assertEqual(drl.source, str(path))
                    self.assertEqual([line.number for line in drl.lines], list(range(1, 20)))
                    self.assertEqual([line.text for line in drl.lines], lf.decode().splitlines())
                    self.assertEqual("".join(line.text + line.ending for line in drl.lines).encode(), data)

    def test_incomplete_header_and_trailer(self):
        self.assert_error(b"", 1, None, "M48")
        for number, raw in enumerate(_HEADER.splitlines(keepends=True), 1):
            if raw.startswith(b"T"):
                continue
            with self.subTest(line=number):
                self.assert_error(_DRL.replace(raw, b""), number, None, raw.decode().strip())
        self.assert_error(_DRL.replace(b"METRIC,LZ", b"INCH,LZ"), 2, None, "METRIC,LZ")
        self.assert_error(_HEADER + _BODY, 19, "T01", "M30")
        self.assert_error(_DRL + b"M30\n", 20, "T01", "M30")
        self.assert_error(_DRL + b"\n", 20, "T01", "M30")

    def test_rejects_missing_bad_or_ambiguous_declarations(self):
        self.assert_error(_DRL.replace(b"T01C0.079\r\nT02C0.079\r\nT03C2.000\r\n", b""), 5, None, "刀具声明")
        for declaration, tool, reason in (
                (b"T02C0.079", "T02", "重复"),
                (b"T002C0.079", "T002", "重复"),
                (b"T00C0.079", "T00", "正数"),
                (b"T03C0.000", "T03", "正数"),
                (b"T03C-1.000", "T03", "不支持"),
                (b"T03C2.00", "T03", "不支持"),
                (b"T03C2.0001", "T03", "不支持"),
                (b"T03C2.000F01", "T03", "不支持")):
            with self.subTest(declaration=declaration):
                self.assert_error(_DRL.replace(b"T03C2.000", declaration), 7, tool, reason)

    def test_requires_defined_tools_and_nonempty_sections(self):
        self.assert_error(_HEADER + b"M30", 12, None, "缺少加工刀段")
        self.assert_error(_HEADER + _HOLE + b"M30", 12, None, "选刀")
        self.assert_error(_DRL.replace(b"T02\n", b"T04\n"), 15, "T04", "未定义")
        self.assert_error(_HEADER + b"T02\nM30", 12, "T02", "空刀段")
        self.assert_error(_HEADER + b"T02\n" + _BODY + b"M30", 12, "T02", "空刀段")

    def test_rejects_unknown_commands_implicit_axes_and_invalid_precision(self):
        for operation in (b"G90", b"M00", b"", b"X1.000", b"Y1.000", b"X1000Y1.000",
                          b"X1.00Y2.000", b"X1.0000Y2.000", b"X1.000Y2.000G85X0.000",
                          b"X1.000Y2.000G85X0.000Y1.000M30", b"X1.000Y2.000 ", b"\xff", b"\rG85"):
            with self.subTest(operation=operation):
                self.assert_error(_DRL.replace(_HOLE, operation + b"\n"), 13, "T01", "不支持")
        self.assert_error(_DRL.replace(_HOLE, b"X0.000Y1.000G85X-0.000Y1.000\n"), 13, "T01", "重合")
