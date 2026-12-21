"""仅使用合成的源 TOOL、NC 分行表和成品，独立于机台和现场文件。"""

from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from scripts.drl_hook_check import Report
from scripts.drl_nc_rows import read_nc_rows
from scripts.drl_nc_trace import NcCommand, NcTrace
from xytd_cam.core.drl_parser import parse_drl


_DRL = (b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.400\r\nT02C1.300\r\n"
        b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\nT01\nX1.000Y1.000\nX2.000Y2.000\n"
        b"X3.000Y3.000\nT02\nX4.000Y4.000G85X5.000Y5.000\nX6.000Y6.000\nM30\r\n")
_TOOL = """set gTOOLcount=(1 1 1 2)
set gTOOLshape=(slot hole hole hole)
set gTOOLtype=(plated plated plated non_plated)
set gTOOLdrill_size=(1299.97 400 1299.97 400)
set gTOOLfinish_size=(1299.97 0 1299.97 0)
"""
_NATIVE = """set ncrepTOOL=(1 1 2 2)
set ncrepSIZE=(400 400 1300 1300)
set ncrepHITS=(1 2 1 1)
set ncrepFINISH_SIZE=(-1 -1 1300 1300)
set ncrepSHAPE=(hole text slot hole)
set ncrepTYPE=(Plate Nplate Plate Plate)
set ncrepSTEP=(.overlay .overlay .overlay .overlay)
"""
_DATA = {"ncSIZE": ("1300", "400", "400", "1300"), "ncSHAPE": ("slot", "text", "hole", "hole"),
         "ncCOUNT": ("1", "1", "1", "1"), "ncTYPE": ("Plate", "Nplate", "Plate", "Plate"),
         "ncSLOTLEN": ("1414.21", "0.45", "0", "0"), "ncFINISH_SIZE": ("1300", "0", "-1", "1300")}
_RESULT = ("1 1300 n regular 300 85 machine 1 sep 500 1 1300 2 2 400\n"
           "2 400 n regular 300 85 machine 1 sep 500 2 400 1 1 400\n"
           "3 400 n regular 300 85 machine 1 sep 500 3 400 1 1 400\n"
           "4 1300 n regular 300 85 machine 1 sep 500 4 1300 2 2 400\n")
_MM = tuple(map(Decimal, ("1.300", "0.400", "0.400", "1.300")))

_SLOT_TOOL = """set gTOOLcount=(1 1)
set gTOOLshape=(slot hole)
set gTOOLtype=(plated plated)
set gTOOLdrill_size=(1002 1000)
set gTOOLfinish_size=(1000 1000)
"""
_SLOT_NATIVE = """set ncrepTOOL=(1 2)
set ncrepSIZE=(1000 1002)
set ncrepHITS=(1 1)
set ncrepFINISH_SIZE=(1000 1000)
set ncrepSHAPE=(hole slot)
set ncrepTYPE=(Plate Plate)
set ncrepSTEP=(.overlay .overlay)
"""
_SLOT_DRL = (_DRL[:_DRL.index(b"T01\n")].replace(b"0.400", b"1.000").replace(b"1.300", b"1.002")
             + b"T01\nX1.000Y1.000\nT02\nX4.000Y4.000G85X5.000Y5.000\nM30\r\n")
_SLOT_DATA = dict(ncSIZE=("1000", "1002"), ncSHAPE=("hole", "slot"), ncCOUNT=("1", "1"),
                  ncTYPE=("Plate", "Plate"), ncSLOTLEN=("0", "1414.21"), ncFINISH_SIZE=("1000", "1000"))
_SLOT_RESULT = ("1 1000 n regular 300 85 machine 1 sep 500 1 1000 1 1 400\n"
                "2 1002 n regular 300 85 machine 1 sep 500 2 1002 2 2 400\n")
_SLOT_MM = (Decimal("1"), Decimal("1.002"))


def _slot_groups(adjusted=False, *, paired=False, extra=False):
    # 合成原行各只有一次加工。400 的两行同刀，1000 圆槽仅在未加量时同刀。
    slot = "1002" if adjusted else "1000"
    second = ("1272" if adjusted else "1270") if paired else "1300"
    sizes = ("201", "2010", "250", "400", "400", "1000", slot, second, "2000")
    numbers = (1, 2, 3, 4, 4, 5, 6, 7, 8) if adjusted else (1, 2, 3, 4, 4, 5, 5, 6, 7)
    kinds = "Plate Plate Plate Plate Nplate Plate Plate Plate Plate"
    shapes = "hole hole hole hole hole hole slot slot hole"
    finish = "201 2010 250 0 0 1000 1000 1270 2000" if paired else "201 2010 250 0 0 1000 1000 1300 2000"
    if extra:
        sizes = (*sizes[:3], "381", *sizes[3:])
        numbers = (*numbers[:3], 4, *(n + 1 for n in numbers[3:]))
        kinds = "Plate " + kinds
        shapes = "hole " + shapes
        finish = finish.replace("250 0", "250 381 0")
    counts = ("1",) * len(sizes)
    plating = tuple("plated" if kind == "Plate" else "non_plated" for kind in kinds.split())
    tool = f"""set gTOOLcount=({' '.join(counts)})
set gTOOLshape=({shapes})
set gTOOLtype=({' '.join(plating)})
set gTOOLdrill_size=({' '.join(sizes)})
set gTOOLfinish_size=({finish})
"""
    if paired:
        finish = finish.replace(" 0 0 ", " -1 -1 ")
    native = f"""set ncrepTOOL=({' '.join(map(str, numbers))})
set ncrepSIZE=({' '.join(sizes)})
set ncrepHITS=({' '.join(counts)})
set ncrepFINISH_SIZE=({finish})
set ncrepSHAPE=({shapes})
set ncrepTYPE=({kinds})
set ncrepSTEP=({'.overlay ' * len(sizes)})
"""
    data = dict(ncSIZE=sizes, ncSHAPE=tuple(shapes.split()), ncCOUNT=counts, ncTYPE=tuple(kinds.split()),
                ncSLOTLEN=("0",) * (len(sizes) - 3) + ("1000", "1000", "0"), ncFINISH_SIZE=tuple(finish.split()))
    mm = tuple(Decimal(s) / 1000 for s in sizes)
    header, body, result = [], [], []
    for i, (number, size) in enumerate(zip(numbers, sizes), 1):
        if i == 1 or numbers[i - 2] != number:
            header.append(f"T{number:02d}C{mm[i - 1]:.3f}\r\n")
            body.append(f"T{number:02d}\n")
        end = f"G85X{i}.000Y2.000" if data["ncSHAPE"][i - 1] == "slot" else ""
        body.append(f"X{i}.000Y1.000{end}\n")
        result.append(f"{i} {size} n regular 300 85 machine 1 sep 500 {i} {size} {number} {number} 400\n")
    raw = ("M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\n" + "".join(header)
           + "DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n" + "".join(body) + "M30\r\n")
    return tool, native, raw.encode(), data, "".join(result), mm


class NcRowsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.report = Report()

    def rows(self, tool=_TOOL, table=_NATIVE, raw=_DRL, features=None, scale="1", layer="sample_", baseline=None):
        files = {"tools-mm.txt": tool, "table.txt": table}
        if features is not None:
            files["features.txt"] = features
        for name, text in files.items():
            (self.root / name).write_bytes(text.encode())
        params = dict(xscale=scale, yscale="1", xorigin="0", yorigin="0", xoff="0", yoff="0",
                      xscale_o="0", yscale_o="0", angle="0", mirror="no")
        trace = NcTrace("COM", None, (NcCommand(1, "ncd_register", params),))
        return read_nc_rows({name: self.root / name for name in files}, parse_drl(raw), trace, layer, self.report,
                            slot_reference=baseline)

    def test_shared_round_finish_needs_independent_source_counts_and_same_plated_tool(self):
        # TOOL、配刀和 NC 分行顺序不同。同一把刀共钻 3 个圆孔，只有非镀行的原成品径是 0。
        tool = """set gTOOLcount=(2 1)
set gTOOLshape=(hole hole)
set gTOOLtype=(non_plated plated)
set gTOOLdrill_size=(400 400)
set gTOOLfinish_size=(0 400)
"""
        native = """set ncrepTOOL=(1 1)
set ncrepSIZE=(400 400)
set ncrepHITS=(1 2)
set ncrepFINISH_SIZE=(400 400)
set ncrepSHAPE=(hole hole)
set ncrepTYPE=(Plate Nplate)
set ncrepSTEP=(.overlay .overlay)
"""
        raw = _DRL[:_DRL.index(b"T02\n")].replace(b"T02C1.300\r\n", b"") + b"M30\r\n"
        data = dict(ncSIZE=("400", "400"), ncSHAPE=("hole", "hole"), ncCOUNT=("2", "1"),
                    ncTYPE=("Nplate", "Plate"), ncSLOTLEN=("0", "0"), ncFINISH_SIZE=("-1", "400"))
        result = ("1 400 n regular 300 85 machine 1 sep 500 1 400 1 1 400\n"
                  "2 400 n regular 300 85 machine 1 sep 500 2 400 1 1 400\n")
        mm = (Decimal("0.4"),) * 2
        valid = self.rows(tool, native, raw, layer="f01_")
        self.assertEqual(valid.match(data, result, mm, self.report), ("0.4", "0.4"))
        self.assertIn("T01 400 μm 圆孔共刀，Nplate 2 孔成品径在 TOOL 为 0", str(self.report.details))
        self.assertEqual(self.report.issues, [])
        for revised in (tool.replace("finish_size=(0 400)", "finish_size=(400 400)"),
                        tool.replace("finish_size=(0 400)", "finish_size=(0 0)"),
                        tool.replace("count=(2 1)", "count=(1 2)")):
            with self.subTest(tool=revised), self.assertRaisesRegex(ValueError, "匹配 TOOL"):
                self.rows(revised, native, raw, layer="f01_").match(data, result, mm, Report())
        for change in (dict(ncCOUNT=("1", "2")), dict(ncFINISH_SIZE=("0", "400")),
                       dict(ncFINISH_SIZE=("-1", "-1")), dict(ncFINISH_SIZE=("399", "400"))):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "ncCOUNT|ncFINISH_SIZE"):
                valid.match(dict(data, **change), result, mm, Report())
        for change in (dict(layer="other_"), dict(layer="f01_", scale="1.00001")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "ncFINISH_SIZE|xscale"):
                self.rows(tool, native, raw, **change).match(data, result, mm, Report())
        with self.assertRaisesRegex(ValueError, "ncFINISH_SIZE"):
            self.rows(tool, native, raw.replace(b"T01C0.400", b"T01C0.401"), layer="f01_").match(
                data, result, mm, Report())
        # 两把不同的刀即使同径也不能以共刀解释。
        separate = raw.replace(b"T01C0.400", b"T01C0.400\r\nT02C0.400").replace(b"X2.", b"T02\nX2.")
        with self.assertRaisesRegex(ValueError, "ncFINISH_SIZE"):
            self.rows(tool, native.replace("TOOL=(1 1)", "TOOL=(1 2)"), separate, layer="f01_").match(
                data, result.replace("1 400 1 1", "1 400 2 2"), mm, Report())

    def test_one_text_object_and_other_holes_share_a_tool_and_g85_stays_separate(self):
        rows = self.rows(_TOOL.replace("1299.97", "1300"))
        self.assertEqual(rows.match(_DATA, _RESULT, _MM, self.report), ("1.3", "0.4", "0.4", "1.3"))
        self.assertEqual(self.report.issues, [])
        text = "\n".join(self.report.details)
        for marker in ("T01 1 个文字对象展开为 2 个圆孔", "T01 NC 刀表与成品一致，圆孔 3",
                       "T02 NC 刀表与成品一致，圆孔 1，G85 1"):
            self.assertIn(marker, text)
        for data, reason in ((dict(_DATA, ncCOUNT=("1", "2", "1", "1")), "文字对象数"),
                             (dict(_DATA, ncSLOTLEN=("0", "0.45", "0", "0")), "ncSLOTLEN"),
                             (dict(_DATA, ncCOUNT=("2", "1", "1", "1")), "ncCOUNT")):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                rows.match(data, _RESULT, _MM, Report())
        for result in (_RESULT.replace("1 1 400", "2 2 400"), _RESULT.replace("1300 2 2", "1300 2 1")):
            with self.assertRaisesRegex(ValueError, "分组"):
                rows.match(_DATA, result, _MM, Report())

    def test_same_total_does_not_hide_wrong_tool_slot_class_or_wrong_text_allocation(self):
        for table in (_NATIVE.replace("1 2 1 1", "2 1 1 1"), _NATIVE.replace("slot hole", "hole slot")
                      .replace("1 1 2 2", "1 2 2 1"), _NATIVE.replace("1 1 2 2", "1 2 1 2")):
            with self.subTest(table=table), self.assertRaisesRegex(ValueError, "TOOL|加工数|冲突"):
                self.rows(_TOOL.replace("1299.97", "1300"), table).match(_DATA, _RESULT, _MM, Report())

    def test_standalone_zero_finish_text_requires_original_and_the_full_distinct_group(self):
        # 原始行和 NC 序号错位。合成字形仅钻两个孔，配刀仍为一个文字对象。
        tool = """set gTOOLcount=(1 1 1 2 1 1 1)
set gTOOLshape=(hole hole hole hole hole hole hole)
set gTOOLtype=(plated plated plated non_plated plated plated plated)
set gTOOLdrill_size=(2010 900 200 400 201 2000 1000)
set gTOOLfinish_size=(2010 900 200 0 201 2000 1000)
"""
        native = """set ncrepTOOL=(1 2 3 4 5 6 7)
set ncrepSIZE=(201 2010 200 400 900 1000 2000)
set ncrepHITS=(1 1 1 2 1 1 1)
set ncrepFINISH_SIZE=(201 2010 200 0 900 1000 2000)
set ncrepSHAPE=(hole hole hole text hole hole hole)
set ncrepTYPE=(Plate Plate Plate Nplate Plate Plate Plate)
set ncrepSTEP=(.overlay .overlay .overlay .overlay .overlay .overlay .overlay)
"""
        sizes = (201, 2010, 200, 400, 900, 1000, 2000)
        header = "".join(f"T{i:02d}C{size/1000:.3f}\r\n" for i, size in enumerate(sizes, 1))
        body = "".join(f"T{i:02d}\nX{i}.000Y1.000\n" + ("X4.000Y2.000\n" if i == 4 else "") for i in range(1, 8))
        raw = ("M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\n" + header +
               "DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n" + body + "M30\r\n").encode()
        data = dict(ncSIZE=tuple(map(str, sorted(sizes))), ncCOUNT=("1",) * 7,
                    ncSHAPE=("hole", "hole", "text") + ("hole",) * 4,
                    ncTYPE=("Plate", "Plate", "Nplate") + ("Plate",) * 4,
                    ncFINISH_SIZE=("200", "201", "0", "900", "1000", "2000", "2010"),
                    ncSLOTLEN=("0", "0", "0.47") + ("0",) * 4)
        mm = tuple(Decimal(n)/1000 for n in sorted(sizes))
        result = "".join(f"{i} {s} n regular 300 85 machine 1 sep 500 {i} {s} {t} {t} 400\n"
                         for i, (s, t) in enumerate(zip(sorted(sizes), (3, 1, 4, 5, 6, 7, 2)), 1))
        rows = self.rows(tool, native, raw, layer="f01_")
        self.assertEqual(rows.match(data, result, mm, self.report), tuple(map(str, mm)))
        self.assertIn("T04 独立文字刀", str(self.report.details))
        self.assertNotIn("Plate、Nplate 两行成品径", str(self.report.details))
        for column, value in (("ncSLOTLEN", "0.45"), ("ncCOUNT", "2"), ("ncFINISH_SIZE", "-1")):
            changed = list(data[column])
            changed[2] = value
            with self.subTest(column=column), self.assertRaisesRegex(ValueError, "独立文字刀"):
                rows.match(dict(data, **{column: tuple(changed)}), result, mm, Report())
        for source, table, drl, layer, scale in (
                (tool, native, raw, "other_", "1"), (tool, native, raw, "f01_", "1.0001"),
                (tool, native.replace("200 0 900", "200 -1 900"), raw, "f01_", "1"),
                (tool, native.replace("900", "901"), raw, "f01_", "1"),
                (tool, native.replace("1 2 3 4 5", "1 2 4 3 5"), raw, "f01_", "1"),
                (tool, native, raw.replace(b"T04C0.400", b"T04C0.401"), "f01_", "1"),
                (tool.replace("200 0 201", "200 400 201"), native, raw, "f01_", "1"),
                (tool.replace("1 1 1 2", "1 1 1 3"), native, raw, "f01_", "1")):
            with self.subTest(layer=layer, scale=scale, table=table), self.assertRaises(ValueError):
                self.rows(source, table, drl, layer=layer, scale=scale).match(data, result, mm, Report())

    def test_malformed_report_and_input_decimals_are_rejected_before_conversion(self):
        valid = self.rows(_TOOL.replace("1299.97", "1300"))
        for bad in ("1..0", "NaN", "1E9999999999999999999", "9" * 90):
            with self.subTest(bad=bad, column="TOOL"), self.assertRaisesRegex(ValueError, "TOOL"):
                self.rows(_TOOL.replace("1299.97", bad))
            with self.subTest(bad=bad, column="ncrepSIZE"), self.assertRaisesRegex(ValueError, "ncrepSIZE"):
                self.rows(table=_NATIVE.replace("1300", bad))
            with self.subTest(bad=bad, column="ncSIZE"), self.assertRaisesRegex(ValueError, "ncSIZE"):
                valid.match(dict(_DATA, ncSIZE=(bad, *_DATA["ncSIZE"][1:])), _RESULT, _MM, Report())
        with self.assertRaisesRegex(ValueError, "独立刀径"):
            valid.match(_DATA, _RESULT, (Decimal("sNaN"), *_MM[1:]), Report())

    def test_slot_conversion_needs_an_exact_source_and_does_not_cover_round_holes(self):
        tool = _TOOL.replace("400 1299.97", "400 1300").replace("0 1299.97", "0 1300")
        # 两行 1300 中仅槽孔的 TOOL 可由五位英寸往返复现，两者另用不同刀号。
        rows = self.rows(tool,
                         _NATIVE.replace("1 1 2 2", "1 1 2 3"),
                         _DRL.replace(b"T02C1.300", b"T02C1.300\r\nT03C1.300")
                         .replace(b"X6.000", b"T03\nX6.000"))
        result = _RESULT.replace("4 1300 2 2", "4 1300 3 3")
        mm = (Decimal("1.29997"), *_MM[1:])
        self.assertEqual(rows.match(_DATA, result, mm, self.report)[0], "1.3")
        self.assertIn("未证实换算过程", str(self.report.details))
        with self.assertRaisesRegex(ValueError, "未唯一匹配 TOOL"):
            rows.match(_DATA, result, _MM, Report())
        with self.assertRaisesRegex(ValueError, "刀径差未验证"):
            self.rows().match(_DATA, _RESULT, (*mm[:3], mm[0]), Report())
        with self.assertRaisesRegex(ValueError, "刀径差未验证"):
            wrong = Decimal("1.29996")
            self.rows(_TOOL.replace("1299.97", "1299.96")).match(_DATA, _RESULT, (wrong, *mm[1:3], wrong), Report())

    def test_slot_drill_size_is_not_replaced_by_finish_or_incremented_again(self):
        for finish in ("1000", "1002"):
            tool = _SLOT_TOOL.replace("finish_size=(1000", f"finish_size=({finish}")
            table = _SLOT_NATIVE.replace("FINISH_SIZE=(1000 1000", f"FINISH_SIZE=(1000 {finish}")
            data = dict(_SLOT_DATA, ncFINISH_SIZE=("1000", finish))
            report = Report()
            rows = self.rows(tool, table, _SLOT_DRL, layer="f01_")
            self.assertEqual(rows.match(data, _SLOT_RESULT, _SLOT_MM, report), ("1", "1.002"))
            self.assertEqual(report.issues, [])
            self.assertEqual("钻径 1002 μm，成品径 1000 μm" in str(report.details), finish == "1000")

    def test_slot_increment_requires_exact_tool_sizes_and_agreement_across_reports(self):
        rows = self.rows(_SLOT_TOOL, _SLOT_NATIVE, _SLOT_DRL, layer="f01_")
        with self.assertRaisesRegex(ValueError, "ncFINISH_SIZE"):
            rows.match(dict(_SLOT_DATA, ncFINISH_SIZE=("1000", "1002")), _SLOT_RESULT, _SLOT_MM, Report())
        for result in (_SLOT_RESULT.replace("1002", "1000"), _SLOT_RESULT.replace("2 2 400", "1 1 400")):
            with self.assertRaisesRegex(ValueError, "分组"):
                rows.match(_SLOT_DATA, result, _SLOT_MM, Report())
        for tool, mm in ((_SLOT_TOOL.replace("finish_size=(1000", "finish_size=(1002"), _SLOT_MM),
                         (_SLOT_TOOL, (Decimal("1"), Decimal("1"))),
                         # 1002 μm 经五位英寸往返可得到 1002.03，但实测差值不能套用该精度候选。
                         (_SLOT_TOOL.replace("1002", "1002.03"), (Decimal("1"), Decimal("1.00203")))):
            with self.subTest(tool=tool, mm=mm), self.assertRaisesRegex(ValueError, "TOOL"):
                self.rows(tool, _SLOT_NATIVE, _SLOT_DRL, layer="f01_").match(_SLOT_DATA, _SLOT_RESULT, mm, Report())

    def test_slot_increment_is_limited_to_the_observed_f01_plated_pair(self):
        for before, after in (("1002", "1003"), ("1000 1000", "1000 1001"), ("Plate Plate", "Plate Nplate"),
                              ("hole slot", "hole hole"), ("1000 1002", "1000 1302")):
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, "NC 刀表数据冲突"):
                self.rows(_SLOT_TOOL, _SLOT_NATIVE.replace(before, after), _SLOT_DRL, layer="f01_")
        with self.assertRaisesRegex(ValueError, "NC 刀表数据冲突"):
            self.rows(_SLOT_TOOL, _SLOT_NATIVE.replace("1000 1002", "1000 1302")
                      .replace("1000 1000", "1000 1300"), _SLOT_DRL, layer="f01_")
        with self.assertRaisesRegex(ValueError, "NC 刀表数据冲突"):
            self.rows(_SLOT_TOOL, _SLOT_NATIVE, _SLOT_DRL, layer="fr4-3-f01_")

    def test_f01_zero_finish_pair_is_checked_against_both_hook_and_tool(self):
        for adjusted in (False, True):
            with self.subTest(adjusted=adjusted):
                tool, table, raw, data, result, mm = _slot_groups(adjusted)
                rows = self.rows(tool, table, raw, layer="f01_")
                report = Report()
                self.assertEqual(tuple(map(Decimal, rows.match(data, result, mm, report))), mm)
                self.assertEqual(report.issues, [])
                self.assertIn("原始工单刀号与图元归属仍须另核对", str(report.details))
                for pair in ("0 -1", "-1 0", "-1 -1"):
                    finish = tuple(" ".join(data["ncFINISH_SIZE"]).replace("0 0 1000", pair + " 1000").split())
                    with self.assertRaisesRegex(ValueError, "ncFINISH_SIZE"):
                        rows.match(dict(data, ncFINISH_SIZE=finish), result, mm, Report())
                for pair in ("400 0", "0 400"):
                    changed = tool.replace("250 0 0", "250 " + pair)
                    with self.assertRaisesRegex(ValueError, "匹配 TOOL"):
                        self.rows(changed, table, raw, layer="f01_").match(data, result, mm, Report())

    def test_zero_finish_pair_requires_the_complete_observed_f01_groups(self):
        tool, table, raw, _, _, _ = _slot_groups()
        error = r"^T04 NC 刀表数据冲突、原组重复或超出已核实范围$"
        with self.assertRaisesRegex(ValueError, error):
            self.rows(tool, table, raw, layer="fr4-3-f01_")
        for before, after in (("250 0 0", "250 0 -1"), ("250 0 0", "250 -1 0"), ("250 0 0", "250 400 0"),
                              ("250 0 0", "0 0 0"), ("400 400", "401 401"), ("2010", "2020"),
                              ("4 4 5", "4 8 5"), ("slot slot", "text text")):
            expected = error.replace("T04", "T03") if after == "0 0 0" else error
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, expected):
                self.rows(tool, table.replace(before, after), raw, layer="f01_")
        # 模拟回写时错配刀号，槽孔按 201 归入 T01，刀径与该刀一致但超出已验证组合。
        misplaced = table.replace("5 5 6", "5 1 6").replace("1000 1000", "1000 201")
        with self.assertRaisesRegex(ValueError, error):
            self.rows(tool, misplaced, raw, layer="f01_")

    def test_both_adjusted_slots_require_exact_hook_tool_and_nc_sizes(self):
        tool, table, raw, data, result, mm = _slot_groups(adjusted=True, paired=True)
        rows = self.rows(tool, table, raw, layer="f01_")
        self.assertEqual(tuple(map(Decimal, rows.match(data, result, mm, self.report))), mm)
        self.assertEqual(self.report.issues, [])
        for i, size, finish in ((6, "1002", "1000"), (7, "1272", "1270")):
            with self.subTest(size=size):
                self.assertIn(f"钻径 {size} μm，成品径 {finish} μm，按钻径回传", str(self.report.details))
                changed = list(data["ncFINISH_SIZE"])
                changed[i] = size
                with self.assertRaisesRegex(ValueError, "ncFINISH_SIZE"):
                    rows.match(dict(data, ncFINISH_SIZE=tuple(changed)), result, mm, Report())
                with self.assertRaisesRegex(ValueError, "分组"):
                    rows.match(data, result.replace(size, finish), mm, Report())
        with self.assertRaisesRegex(ValueError, "匹配 TOOL"):
            self.rows(tool.replace("1270", "1272"), table, raw, layer="f01_").match(data, result, mm, Report())
        with self.assertRaisesRegex(ValueError, "TOOL 独立刀径"):
            revised = (*mm[:7], Decimal("1.27203"), mm[-1])
            self.rows(tool.replace("1272", "1272.03"), table, raw, layer="f01_").match(data, result, revised, Report())

    def test_second_adjusted_slot_requires_the_first_and_the_complete_f01_groups(self):
        tool, table, raw, _, _, _ = _slot_groups(adjusted=True, paired=True)
        error = r"^T07 NC 刀表数据冲突、原组重复或超出已核实范围$"
        with self.assertRaisesRegex(ValueError, error.replace("T07", "T06")):
            self.rows(tool, table, raw, layer="fr4-3-f01_")
        for before, after in (("1002", "1000"), ("1000 1000", "1000 1002"), ("2010", "2050"),
                              ("250", "251"), ("-1 -1", "400 -1"), ("4 4 5", "4 9 5"),
                              ("slot slot", "slot hole"), ("1270", "1271")):
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, error):
                self.rows(tool, table.replace(before, after), raw, layer="f01_")
        with self.assertRaisesRegex(ValueError, error.replace("T07", "T04")):
            self.rows(tool, table.replace("-1 -1", "0 0"), raw, layer="f01_")
        # 错配后 1002 变为圆孔，1270 槽与 1272 槽并存。即使行内尺寸自洽也不能通过。
        wrong = (table.replace("1000 1000", "1000 1002").replace("slot slot", "hole slot")
                 .replace("2000", "1270").replace("hole slot hole", "hole slot slot"))
        with self.assertRaisesRegex(ValueError, error):
            self.rows(tool, wrong, raw, layer="f01_")

    def test_reference_checks_drill_identity_centers_and_directed_slots_even_when_counts_match(self):
        prior = _slot_groups(paired=True, extra=True)
        baseline = self.rows(*prior[:3], layer="f01_")
        tool, native, raw, data, result, mm = _slot_groups(adjusted=True, paired=True, extra=True)
        with self.assertRaisesRegex(ValueError, "T08 NC"):
            self.rows(tool, native, raw, layer="f01_")
        rows = self.rows(tool, native, raw, layer="f01_", baseline=baseline)
        self.assertEqual(tuple(map(Decimal, rows.match(data, result, mm, self.report))), mm)
        self.assertEqual(self.report.issues, [])
        self.assertIn("10 条按直径及有向端点一致", str(self.report.details))
        for before, after, reason in ((b"T03C0.250", b"T03C0.381", "逐刀精确"),
                                      (b"X3.000Y1.000", b"X4.000Y1.000", "目标未配对 1"),
                                      (b"X8.000Y1.000G85X8.000Y2.000",
                                       b"X8.000Y2.000G85X8.000Y1.000", "成品未配对 1")):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.rows(tool, native, raw.replace(before, after), layer="f01_", baseline=baseline)
        # 同样两点、分配互换，逐刀数量及总数均未变。
        swapped = raw.replace(b"X3.000", b"X0.000").replace(b"X4.000", b"X3.000").replace(b"X0.000", b"X4.000")
        with self.assertRaisesRegex(ValueError, "目标未配对 2"):
            self.rows(tool, native, swapped, layer="f01_", baseline=baseline)
        with self.assertRaisesRegex(ValueError, "补偿后.*xscale"):
            self.rows(tool, native, raw, layer="f01_", baseline=baseline, scale="1.00001")
        with self.assertRaisesRegex(ValueError, "补偿前.*xscale"):
            self.rows(tool, native, raw, layer="f01_", baseline=self.rows(*prior[:3], layer="f01_", scale="1.00001"))
        with self.assertRaisesRegex(ValueError, "补偿前后逐组"):
            self.rows(tool, native, raw, layer="f01_", baseline=rows)

    def test_split_sizes_must_keep_exact_source_centers_even_when_both_headers_match(self):
        tool = """set gTOOLcount=(1 1)
set gTOOLshape=(hole hole)
set gTOOLtype=(plated plated)
set gTOOLdrill_size=(1400.23 1400.28)
set gTOOLfinish_size=(0 0)
"""
        native = """set ncrepTOOL=(1 2)
set ncrepSIZE=(1400.22 1400.28)
set ncrepHITS=(1 1)
set ncrepFINISH_SIZE=(-1 -1)
set ncrepSHAPE=(hole hole)
set ncrepTYPE=(Plate Plate)
set ncrepSTEP=(.overlay .overlay)
"""
        features = ("### Layer - sample features data ###\n#P 1.0002 1 r1400.23 P 0 0 N\n"
                    "#P 2 2.0004 r1400.28 P 0 0 N\n")
        raw = (_DRL[:_DRL.index(b"T01\n")].replace(b"0.400", b"1.400").replace(b"1.300", b"1.400")
               + b"T01\nX1.000Y1.000\nT02\nX2.000Y2.000\nM30\r\n")
        data = dict(ncSIZE=("1400.22", "1400.28"), ncSHAPE=("hole", "hole"), ncTYPE=("Plate", "Plate"),
                    ncCOUNT=("1", "1"), ncFINISH_SIZE=("-1", "-1"), ncSLOTLEN=("0", "0"))
        result = ("1 1400.22 n regular 300 85 machine 1 sep 500 1 1400.22 1 1 400\n"
                  "2 1400.28 n regular 300 85 machine 1 sep 500 2 1400.28 2 2 400\n")
        mm = (Decimal("1.40023"), Decimal("1.40028"))
        self.rows(tool, native, raw, features).match(data, result, mm, self.report)
        self.assertEqual(self.report.issues, [])
        self.assertIn("按原组径和圆心逐点一致", str(self.report.details))
        with self.assertRaisesRegex(ValueError, "刀径差未验证"):
            self.rows(tool, native, raw).match(data, result, mm, Report())
        self.assertIn("同径分刀缺少 reports/features.txt", str(self.report.issues))
        for changed in (features.replace("1.0002", "1.0005"), features.replace("r1400.23", "r1400.28")):
            report = Report()
            self.rows(tool, native, raw, changed).match(data, result, mm, report)
            self.assertIn("源未配对 1", str(report.issues))
        for scale in ("1.00001", "1..0", "NaN", "1E9999999999999999999", "9" * 90):
            with self.subTest(scale=scale), self.assertRaisesRegex(ValueError, "xscale"):
                self.rows(tool, native, raw, features, scale=scale)
        with self.assertRaisesRegex(ValueError, "层名"):
            self.rows(tool, native, raw, features.replace("sample", "other"))

        # 两个原组的加工数不同。若原组径完全相同，FEATURES 不足以证明哪一个孔属于哪把刀。
        duplicate = tool.replace("count=(1 1)", "count=(1 2)").replace("1400.28", "1400.23")
        split = native.replace("HITS=(1 1)", "HITS=(1 2)").replace("1400.28", "1400.23")
        points = features.replace("1400.28", "1400.23") + "#P 3 3 r1400.23 P 0 0 N\n"
        body = raw.replace(b"M30", b"X3.000Y3.000\nM30")
        changed = dict(data, ncSIZE=("1400.22", "1400.23"), ncCOUNT=("1", "2"))
        with self.assertRaisesRegex(ValueError, "无法按相同 TOOL 组径"):
            self.rows(duplicate, split, body, points).match(
                changed, result.replace("1400.28", "1400.23"), (mm[0], mm[0]), Report())
        # 半微米的实测值不能套用百分位相邻解释，即使向上舍入的结果相同。
        with self.assertRaisesRegex(ValueError, "刀径差未验证"):
            self.rows(tool.replace("1400.23", "1500.51"), native.replace("1400.22", "1500.5"),
                      raw.replace(b"T01C1.400", b"T01C1.500"), features.replace("1400.23", "1500.51")).match(
                dict(data, ncSIZE=("1500.5", "1400.28")), result.replace("1400.22", "1500.5"),
                (Decimal("1.50051"), mm[1]), Report())
