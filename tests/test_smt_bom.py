"""贴片 BOM 合成样本，不依赖客户资料、Excel 安装或外部文件。"""

from itertools import count
import struct
import unittest
from pathlib import Path
from zipfile import ZipFile

from xytd_cam.modules.makedwg import frame_geometry as geometry
from xytd_cam.modules.makedwg.layout import CLEAR_BOX_BASE, _smt_right_notes, clear_box, compute_frame_placement
from xytd_cam.modules.makedwg.layout import build_layout_preview
from xytd_cam.core.rpc_codec import decode_value, encode_value
from xytd_cam.modules.makedwg.smt_bom import detect, plan_table, select_bom
from xytd_cam.modules.makedwg.smt_bom import Sheet, read_bom_file
from xytd_cam.modules.makedwg.smt_bom import _Strings
from xytd_cam.contracts import LayerMeta, MakeDwgRequest, SmtBom
from tests.temp_paths import temp_dir


def _xls():
    def record(kind, data=b""):
        return struct.pack("<HH", kind, len(data)) + data

    def string(text):
        return struct.pack("<HB", len(text), 1) + text.encode("utf-16-le")

    def cell(r, c, index):
        return record(0xfd, struct.pack("<HHHI", r, c, 0, index))

    values = ["零件編號\nDesignator", "用量\nCount", "包裝\nFootprint", "D1", "D0201", "D0201 替代料",
              "*Note1: 全检"]
    bof = record(0x809, b"\0\6" + bytes(14))
    eof = record(10)
    sst = record(0xfc, struct.pack("<II", len(values), len(values)) + b"".join(map(string, values)))
    offset = len(bof + sst + eof) + 13
    sheet = record(0x85, struct.pack("<I", offset) + b"\0\0\1\0A")
    wb = (bof + sheet + sst + eof + bof + cell(1, 0, 0) + cell(1, 1, 1) + cell(1, 2, 2)
          + cell(2, 0, 3) + cell(2, 2, 4) + cell(3, 2, 5) + cell(4, 0, 6)
          + record(0x27e, struct.pack("<HHHI", 2, 1, 0, 6))
          + record(0xe5, struct.pack("<5H", 1, 2, 3, 0, 0)) + eof)
    header = bytearray(512)
    header[:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    struct.pack_into("<HH", header, 30, 9, 6)
    struct.pack_into("<II", header, 44, 1, 1)
    struct.pack_into("<I", header, 56, 4096)
    directory = bytearray(512)
    directory[128:146] = "Workbook\0".encode("utf-16-le")
    struct.pack_into("<HB", directory, 192, 18, 2)
    struct.pack_into("<II", directory, 244, 2, 4096)
    fat = struct.pack("<10i", -3, -2, 3, 4, 5, 6, 7, 8, 9, -2)
    return header + fat.ljust(512, b"\xff") + directory + wb.ljust(4096, b"\0")


class BomTests(unittest.TestCase):
    def setUp(self):
        tmp = temp_dir()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_xls_alt_rows_and_notes(self):
        path = self.folder / "旧格式.xls"
        path.write_bytes(_xls())
        sheet, = read_bom_file(path)
        self.assertEqual(detect(sheet), (1, 0, 3, 2))
        bom = select_bom(sheet, detect(sheet))
        self.assertEqual(bom.rows[1], ("D1", "1", "D0201"))
        self.assertEqual(bom.rows[2], ("", "", "D0201 替代料"))
        self.assertEqual(bom.merges, ((1, 0, 2, 0), (3, 0, 3, 2)))
        self.assertIn("全检", bom.rows[-1][0])
        self.assertEqual(select_bom(sheet, detect(sheet), False).rows, bom.rows[:-1])
        with self.assertRaisesRegex(ValueError, "合并"):
            select_bom(sheet, (1, 0, 2, 2))
        self.assertEqual(path.read_bytes(), _xls())

    def test_xls_string_continuation(self):
        self.assertEqual(_Strings([b"\x03\0\0AB", b"\1" + "料".encode("utf-16-le")]).text(), "AB料")

    def test_xlsx_sheet_relationships_formula_and_blank_designator(self):
        path = self.folder / "样本.xlsx"
        with ZipFile(path, "w") as book:
            book.writestr("xl/_rels/workbook.xml.rels", """<Relationships>
                <Relationship Id="r9" Type="rel/worksheet" Target="/xl/worksheets/bom.xml"/>
                <Relationship Id="r8" Type="rel/worksheet" Target="worksheets/empty.xml"/>
                </Relationships>""")
            book.writestr("xl/workbook.xml", """<workbook xmlns:r="rel"><sheets>
                <sheet name="封面" r:id="r8"/><sheet name="明细" r:id="r9"/></sheets></workbook>""")
            book.writestr("xl/worksheets/empty.xml", "<worksheet/>")
            book.writestr("xl/sharedStrings.xml", "<sst><si><r><t>物料</t></r><r><t>名称</t></r></si></sst>")
            book.writestr("xl/worksheets/bom.xml", """<worksheet><sheetData>
                <row><c r="A1" t="inlineStr"><is><t>文件标题</t></is></c></row>
                <row><c r="A5" t="s"><v>0</v></c><c r="B5" t="str"><v>数量</v></c>
                    <c r="C5" t="str"><v>位号</v></c></row>
                <row><c r="A6" t="str"><v>00123</v></c><c r="B6"><f>1+1</f><v>2</v></c></row>
                <row><c r="A7" t="str"><v>发  行</v></c></row>
                <row><c r="C8"><f>A10</f></c></row></sheetData>
                <mergeCells><mergeCell ref="A1:C1"/></mergeCells></worksheet>""")
        sheet, = read_bom_file(path)
        self.assertEqual(detect(sheet), (4, 0, 5, 2))
        self.assertEqual(select_bom(sheet, detect(sheet)).rows, (("物料名称", "数量", "位号"), ("00123", "2", "")))
        with self.assertRaisesRegex(ValueError, "C8"):
            select_bom(sheet, (7, 0, 7, 2))

    def test_layout_wraps_preserves_values_and_separates_product(self):
        refs = ",".join(f"U{n}" for n in range(1, 50))
        sheet = Sheet("明细", {(0, 0): "Designator", (0, 1): "Footprint", (1, 0): refs, (1, 1): "QFN"})
        bom = select_bom(sheet, detect(sheet))
        req = MakeDwgRequest("job", "edit", ("gw-gtp",), frame_variant="smt", bom=bom)
        self.assertEqual(decode_value(encode_value(req)), req)
        plan = plan_table(bom, CLEAR_BOX_BASE)
        self.assertEqual("".join(s for *_, s in plan.text if s.startswith("U")), refs)
        self.assertGreater(len(plan.text), 4)
        for w, h in ((300, 10), (30, 200), (60, 60)):
            p = compute_frame_placement((0, 0, w, h), variant="smt", max_fill_ratio=1, bom=bom)
            x0, y0, x1, y1 = p.outer_bounds
            self.assertAlmostEqual((x1 - x0) / (y1 - y0), 286.5 / 199.5)
            self.assertLessEqual(p.clear_bounds[0], 1e-6)
            self.assertLessEqual(p.clear_bounds[1], 1e-6)
            self.assertGreaterEqual(p.clear_bounds[2], w-1e-6)
            self.assertGreaterEqual(p.clear_bounds[3], h-1e-6)
            self.assertGreater(p.origin_y + p.scale_y * plan.bottom, h)
            self.assertEqual(compute_frame_placement((0, 0, w, h), bom=bom),
                             compute_frame_placement((0, 0, w, h)))

    def test_top_bom_always_uses_full_width(self):
        left, _, right, _ = CLEAR_BOX_BASE
        for names in (("位号", "规格", "数量"), ("W"*44,)*3):
            plan = plan_table(SmtBom((names,)), CLEAR_BOX_BASE)
            x0, _, x1, _ = plan.lines[0]
            self.assertAlmostEqual(x0 + x1, left + right)
            self.assertAlmostEqual(x1 - x0, right - left)

    def test_smt_automatic_gap_does_not_expand_to_fill_frame(self):
        layers = [LayerMeta("gw-gtp"), LayerMeta("gw-gbp")]
        sizes = {layer.name: (180, 40) for layer in layers}
        for rows in (4, 8, 12):
            bom = SmtBom((("位号", "数量"),) * rows)
            for gap, expected in ((None, 6.4), (17, 17)):
                preview = build_layout_preview(layers, sizes, add_frame=True, variant="smt",
                                               bom=bom, row_gap_mm=gap)
                top, bottom = preview.cells
                self.assertAlmostEqual(bottom.y - top.y - top.height, expected)
                self.assertEqual((top.width, bottom.height), (180, 40))

    def test_a4_reflows_around_reserved_area_and_keeps_unframed_spacing(self):
        layers = [LayerMeta("gw-gtp"), LayerMeta("gw-gbp")]
        sizes = {layer.name: (100, 80) for layer in layers}
        wide = {layer.name: (140, 80) for layer in layers}
        for bom, expected in ((None, (1, 2)), (SmtBom(reserve_pct=70), (2, 1))):
            reflow = build_layout_preview(layers, wide, add_frame=True, variant="smt", bom=bom)
            self.assertEqual((reflow.columns, reflow.rows), expected)
            preview = build_layout_preview(layers, sizes, add_frame=True, variant="smt", bom=bom)
            self.assertEqual((preview.columns, preview.rows), (2, 1))
            self.assertFalse(preview.bom_text)
            self.assertAlmostEqual(preview.frame_outer_width / preview.frame_outer_height, 286.5 / 199.5, places=6)
            self.assertEqual([(c.width, c.height) for c in preview.cells], [(100, 80)] * 2)
        self.assertEqual(preview.cells[1].x, 106)
        manual = build_layout_preview(layers, sizes, add_frame=True, variant="smt", max_cols=2, col_gap_mm=18)
        self.assertEqual((manual.cells[1].x, manual.cells[1].y), (118, 0))
        bare = build_layout_preview(layers, sizes, add_frame=False, variant="smt", max_cols=2)
        self.assertFalse(bare.frame_applied)
        self.assertEqual(bare.cells[1].x, 125)

    def test_right_notes_share_row_height_and_clear_even_tall_bom(self):
        heights = set()
        for table in (None, plan_table(SmtBom((("物料",),) * 9), CLEAR_BOX_BASE),
                      plan_table(SmtBom(reserve_pct=70), CLEAR_BOX_BASE),
                      plan_table(SmtBom((("物料",),) * 49), CLEAR_BOX_BASE, "right")):
            _, bottom, right, top = clear_box("smt", table)
            if table and table.placement == "right":
                self.assertEqual(top, 752)
                self.assertEqual(right, table.left - 16)
                top = table.bottom - 12
                self.assertGreaterEqual(top - bottom, 115)
            else:
                self.assertEqual(right, 837)
            notes = list(_smt_right_notes(table))
            self.assertEqual({cell.height for cell in notes}, {15})
            boxes = [cell.box for cell in notes]
            self.assertEqual(len(boxes), 5)
            self.assertAlmostEqual(boxes[0][3] + boxes[-1][1], top + bottom)
            for x0, y0, x1, y1 in boxes:
                self.assertEqual(x0, right + 16)
                self.assertGreaterEqual(x1 - x0, 295)
                self.assertLessEqual(x1, 1153)
                self.assertGreaterEqual(y0, bottom - 1e-6)
                self.assertLessEqual(y1, top + 1e-6)
                heights.add(round(y1-y0, 6))
            self.assertTrue(all(a[1] > b[3] for a, b in zip(boxes, boxes[1:])))
        self.assertEqual(heights, {22.5})

    def test_compact_fonts_and_height_budgets(self):
        for n, font, budget in ((4, 11, 145), (10, 9.5, 235), (18, 9, 300), (23, 5.5, 235), (36, 5, 340)):
            plan = plan_table(SmtBom((("物料",),) * n), CLEAR_BOX_BASE)
            self.assertEqual(plan.height, font)
            self.assertAlmostEqual(752 - plan.bottom, n * (1.45 * font + (3 if font >= 7 else 2)))
            self.assertLessEqual(752 - plan.bottom, budget)
        tall = SmtBom((("物料",),) * 42)
        self.assertEqual(plan_table(tall, CLEAR_BOX_BASE, "auto").placement, "right")
        with self.assertRaisesRegex(ValueError, "右侧"):
            plan_table(tall, CLEAR_BOX_BASE, "top")

    def test_right_widens_before_shrinking_below_readable_font(self):
        refs = ",".join(f"R{i}" for i in range(100, 108))
        row = ("12", "RC0603FR-0710KL", "贴片电阻 10K 1% 1/10W", "0603", "8", refs)
        plan = plan_table(SmtBom((row,) * 18), CLEAR_BOX_BASE, "right")
        self.assertGreater(CLEAR_BOX_BASE[2] - plan.left, 300)
        self.assertGreaterEqual(plan.height, 7)

    def test_gdi_bom_text_fits_each_line_and_retains_nominal_height(self):
        bom = SmtBom((("规格", "位号"), ("物料名称", "R1,R2,R3," * 24)))
        for side in ("top", "right"):
            p = compute_frame_placement((0, 0, 160, 80), variant="smt", bom=bom, bom_placement=side)
            entities = geometry._native_entities("job", geometry.DEFAULT_FRAME_CONFIG, p, "2026",
                                                 map(str, count()), "0", variant="smt")
            labels = [dict(tags) for tags in entities if dict(tags)[8] == "XYTD_BOM_TEXT"]
            self.assertEqual(len(labels), len(p.table.text))
            with geometry._simsun_measurement() as measure:
                for label, (x0, y0, x1, y1, value) in zip(labels, p.table.text):
                    w, h = measure(value)
                    self.assertGreaterEqual(label[40], .89 * p.table.height * p.detail_scale)
                    self.assertLess(label[40] * w * label[41], (x1 - x0) * p.scale_x)
                    self.assertLess(label[40] * h, (y1 - y0) * p.scale_y)
                    self.assertAlmostEqual(label[10], p.origin_x + (x0 + x1) * p.scale_x / 2)
                    self.assertAlmostEqual(label[20], p.origin_y + (y0 + y1) * p.scale_y / 2)

    def test_oversize_rejected_before_export_and_manual_space_has_no_entities(self):
        thirty = SmtBom((("Designator", "Value"),) + tuple((f"C{i}", "1uF") for i in range(1, 31)))
        self.assertEqual(len(plan_table(thirty, CLEAR_BOX_BASE).text), 62)
        with self.assertRaisesRegex(ValueError, "分表"):
            plan_table(SmtBom((("物料",),) * 40), CLEAR_BOX_BASE)
        plan = plan_table(SmtBom(reserve_pct=60), CLEAR_BOX_BASE)
        self.assertFalse(plan.lines or plan.text)
        self.assertAlmostEqual(plan.bottom, 752-582*.6)
