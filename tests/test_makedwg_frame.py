import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core import makedwg_frame as frame
from xytd_cam.ui.contracts import MakeDwgFrameConfig


# 文字、图层及各自可用的 A0 区域。上下两排分别避开标识、公差和标题栏。
DWG_NOTES = (
    ("XYTD_FRAME_TEXT", (28, 700, 268, 775), ("细手指：", "菲林线宽：0.07MM", "蚀刻线宽：0.07±0.02MM")),
    ("XYTD_FRAME_TEXT", (268, 700, 583, 815), (
        "最小线宽：0.050±0.02", "最小线距：0.050±0.02", "补偿后：", "最小线宽：0.054", "最小线距：0.045",
    )),
    ("XYTD_FRAME_GREEN", (248, 100, 508, 162), ("钢片地阻值小于3欧姆", "钢片地阻值小于10欧姆")),
    ("XYTD_FRAME_RED", (248, 26, 508, 100), ("覆盖膜颜色：黄色、黑色、白色", "有周期")),
)


def genesis_dxf(*, seed="AA", continuous=False, model=True, existing_frame_layers=False, fillmode=1):
    """紧凑的 Genesis AC1015 夹具，含前后模型空间引用和 DIMSTYLE 的 105 句柄。"""
    pairs = [
        (0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, "AC1015"), (9, "$MEASUREMENT"), (70, 1),
        (9, "$HANDSEED"), (5, seed), (9, "$FILLMODE"), (70, fillmode),
        (0, "ENDSEC"), (0, "SECTION"), (2, "TABLES"),
    ]
    tables = (
        ("VPORT", "1", ()), ("LTYPE", "2", (
            ((0, "LTYPE"), (5, "12"), (330, "2"), (2, "continuous"), (70, 0)),
        ) if continuous else ()),
        ("STYLE", "3", (((0, "STYLE"), (5, "13"), (330, "3"), (2, "STANDARD"), (3, "txt")),)),
        ("VIEW", "4", ()), ("UCS", "5", ()),
        ("APPID", "6", (((0, "APPID"), (5, "16"), (330, "6"), (2, "ACAD"), (70, 0)),)),
        ("DIMSTYLE", "7", (((0, "DIMSTYLE"), (105, "1FF"), (330, "7"), (2, "STANDARD")),)),
        ("LAYER", "8", (((0, "LAYER"), (5, "18"), (330, "8"), (2, "0"), (62, 7), (6, "CONTINUOUS")),) +
         ((((0, "LAYER"), (5, "19"), (330, "8"), (2, "XYTD_FRAME_RED"), (62, 1), (6, "CONTINUOUS")),)
          if existing_frame_layers else ())),
        ("BLOCK_RECORD", "9", (((0, "BLOCK_RECORD"), (5, "30"), (330, "9"), (2, "*Model_Space")),) if model else ()),
    )
    for name, handle, records in tables:
        pairs.extend(((0, "TABLE"), (2, name), (5, handle), (330, "0"), (100, "AcDbSymbolTable"), (70, len(records))))
        for record in records:
            pairs.extend(record)
        pairs.append((0, "ENDTAB"))
    pairs.extend((
        (0, "ENDSEC"), (0, "SECTION"), (2, "BLOCKS"),
        (0, "BLOCK"), (5, "31"), (330, "30"), (2, "*Model_Space"), (0, "ENDBLK"), (5, "32"), (330, "30"),
        (0, "ENDSEC"), (0, "SECTION"), (2, "ENTITIES"),
        (0, "LINE"), (5, "33"), (102, "{ACAD_REACTORS"), (330, "FE"), (102, "}"), (330, "30"),
        (100, "AcDbEntity"), (8, "0"), (100, "AcDbLine"), (10, 91.25), (20, -0.5), (11, 103.25), (21, 2.1),
        (0, "ENDSEC"), (0, "SECTION"), (2, "OBJECTS"), (0, "DICTIONARY"), (5, "FE"), (100, "AcDbDictionary"),
        (0, "ENDSEC"), (0, "EOF"),
    ))
    return "".join(f"{code:>3}\r\n{value}\r\n" for code, value in pairs).encode("ascii")


def _pairs(data):
    lines = data.decode("ascii").splitlines()
    return [(int(code), value) for code, value in zip(lines[::2], lines[1::2])]


def _records(pairs):
    records = []
    for code, value in pairs:
        if code == 0:
            records.append([])
        records[-1].append((code, value))
    return records


def _section(pairs, name):
    start = pairs.index((2, name)) + 1
    return pairs[start:pairs.index((0, "ENDSEC"), start)]


def _table(pairs, name):
    data = _section(pairs, "TABLES")
    start = data.index((2, name)) - 1
    return _records(data[start:data.index((0, "ENDTAB"), start)])


class FramePrefsTests(unittest.TestCase):
    def test_round_trip_preserves_other_preferences_and_sanitizes_fields(self):
        with tempfile.TemporaryDirectory(dir=".") as scratch:
            path = Path(scratch) / "prefs" / "dock_prefs.json"
            with patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(path)}):
                self.assertEqual(frame.load_makedwg_frame_config(), frame.DEFAULT_FRAME_CONFIG)
                path.parent.mkdir()
                other = {"theme": "light", "step_naming": {"preset": "custom", "edit": ["pcs"]}}
                initial = {**other, "makedwg_frame": {"enabled": 1, "approver": [], "revision": "A2"}}
                path.write_text(json.dumps(initial), encoding="utf-8-sig")
                self.assertEqual(frame.load_makedwg_frame_config(), MakeDwgFrameConfig(revision="A2"))
                saved = frame.save_makedwg_frame_config(MakeDwgFrameConfig(
                    False, "  王 工  ", "季工", "齐工", "于工", " B2 ", "  设计\n更改 ",
                ))
                expected = MakeDwgFrameConfig(False, "王 工", "季工", "齐工", "于工", "B2", "设计 更改")
                self.assertEqual(saved, expected)
                self.assertEqual(frame.load_makedwg_frame_config(), expected)
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual({key: data[key] for key in other}, other)
                self.assertIn("设计 更改", path.read_text(encoding="utf-8"))
                self.assertEqual(list(path.parent.iterdir()), [path])
                # 图框填充率默认 0.86，可持久化自定义值；非法值回退默认
                saved_ratio = frame.save_makedwg_frame_config(MakeDwgFrameConfig(max_fill_ratio=0.72))
                self.assertEqual(saved_ratio.max_fill_ratio, 0.72)
                self.assertEqual(frame.load_makedwg_frame_config().max_fill_ratio, 0.72)
                for invalid in (0.0, -0.5, 1.5, float("nan"), "0.9", True):
                    data = json.loads(path.read_text(encoding="utf-8"))
                    data["makedwg_frame"]["max_fill_ratio"] = invalid
                    path.write_text(json.dumps(data), encoding="utf-8")
                    self.assertEqual(frame.load_makedwg_frame_config().max_fill_ratio, 0.86)
                path.write_text("{", encoding="utf-8")
                self.assertEqual(frame.load_makedwg_frame_config(), frame.DEFAULT_FRAME_CONFIG)

    def test_failed_replacement_keeps_existing_file_and_cleans_staging(self):
        with tempfile.TemporaryDirectory(dir=".") as scratch:
            path = Path(scratch) / "dock_prefs.json"
            original = '{"theme":"dark"}'
            path.write_text(original, encoding="utf-8")
            with patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(path)}), patch.object(
                Path, "replace", side_effect=PermissionError("locked"),
            ):
                with self.assertRaises(PermissionError):
                    frame.save_makedwg_frame_config(frame.DEFAULT_FRAME_CONFIG)
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            self.assertEqual(list(path.parent.iterdir()), [path])


class FrameGeometryTests(unittest.TestCase):
    def test_reference_only_has_44_line_segments_outside_clear_zone(self):
        placement = frame.compute_frame_placement((-100, -75, 1176.425, 657))
        segments = frame.build_reference_frame_segments(placement)
        self.assertEqual(len(segments), 44)
        left, bottom, right, top = placement.clear_bounds
        self.assertTrue(all(max(a, c) < left or min(a, c) > right or max(b, d) < bottom or min(b, d) > top
                            for a, b, c, d in segments))
        x0, y0, x1, y1 = placement.outer_bounds
        self.assertIn((x0, y0, x1, y0), segments)

    def test_dxf_unicode_escapes_non_ascii_and_keeps_one_group_per_line(self):
        text = frame.encode_dxf_unicode("公差±≤— A")
        self.assertEqual(text, r"\U+516C\U+5DEE\U+00B1\U+2264\U+2014 A")
        self.assertTrue(text.isascii())
        self.assertEqual(frame.encode_dxf_unicode("A\nB"), r"A\U+000AB")
        self.assertEqual(frame.encode_dxf_unicode("\U00020000"), r"\U+D840\U+DC00")

    def test_net_area_centers_content_within_fill_limit_and_min_scale(self):
        for bounds in ((-100, 10, 20, 20), (-870, 100, 260, 125), (0, -1000, 20, 400), (23, 20, 23, 20)):
            with self.subTest(bounds=bounds):
                placement = frame.compute_frame_placement(bounds)
                x0, y0, x1, y1 = bounds
                left, bottom, right, top = placement.clear_bounds
                outer_x0, outer_y0, outer_x1, outer_y1 = placement.outer_bounds
                self.assertAlmostEqual((left + right) / 2, (x0 + x1) / 2, delta=1e-4)
                self.assertAlmostEqual((bottom + top) / 2, (y0 + y1) / 2, delta=1e-4)
                self.assertTrue(left < x0 <= x1 < right and bottom < y0 <= y1 < top)
                fill = max((x1 - x0) / (right - left), (y1 - y0) / (top - bottom))
                self.assertLessEqual(fill, 0.86 + 1e-10)
                if placement.scale > 0.01:
                    self.assertAlmostEqual(fill, 0.86)
                self.assertAlmostEqual((outer_x1 - outer_x0) / placement.scale_x, 1189)
                self.assertAlmostEqual((outer_y1 - outer_y0) / placement.scale_y, 841)
                self.assertAlmostEqual(right - left, max(11.17, (x1 - x0) / 0.86))
                self.assertAlmostEqual(top - bottom, max(5.22, (y1 - y0) / 0.86))
        self.assertAlmostEqual(
            frame.compute_frame_placement((0, 0, 50, 50)).scale, 50 / (522 * 0.86), places=9)

    def test_small_layout_shrinks_frame_below_old_floor_to_follow_content(self):
        placement = frame.compute_frame_placement((0, 0, 82.2, 75.6))
        self.assertAlmostEqual(placement.scale, 75.6 / (522 * 0.86), places=9)
        x0, y0, x1, y1 = placement.outer_bounds
        self.assertAlmostEqual(x1 - x0, 1189 * 82.2 / (1117 * 0.86), places=6)
        self.assertAlmostEqual(y1 - y0, 841 * 75.6 / (522 * 0.86), places=6)
        self.assertLess(x1 - x0, 1189 * 0.20)  # 不再被旧的 0.20 最小缩放锁死

    def test_dxf_r12_entities_are_ascii_lines_on_target_layer(self):
        segments = ((-0.25, 5.0, 0.25, 5.0), (0.25, 5.0, 0.25, 7.0))
        with tempfile.TemporaryDirectory(dir=".") as scratch:
            path = Path(scratch) / "frame.dxf"
            self.assertEqual(frame.write_r12_dxf(path, segments, "42frm"), path)
            data = path.read_bytes().decode("ascii").splitlines()
        pairs = list(zip(data[::2], data[1::2]))
        self.assertIn(("1", "AC1009"), pairs)
        self.assertEqual(pairs[-1], ("0", "EOF"))
        entities = pairs[pairs.index(("2", "ENTITIES")) + 1:-2]
        self.assertEqual([value for code, value in entities if code == "0"], ["LINE", "LINE"])
        self.assertEqual([value for code, value in entities if code == "8"], ["42frm", "42frm"])
        for start, segment in zip((0, 8), segments):
            coordinates = dict(entities[start:start + 8])
            self.assertEqual(tuple(float(coordinates[key]) for key in ("10", "20", "11", "21")), segment)

    def test_smt_clear_box_uses_left_half_and_rejects_invalid_variant(self):
        dwg_box = frame.clear_box("dwg")
        smt_box = frame.clear_box("smt")
        self.assertEqual(dwg_box, (36, 170, 1153, 692))
        self.assertAlmostEqual(frame.clear_box_aspect("dwg"), 1117 / 522)
        self.assertAlmostEqual(frame.CLEAR_BOX_ASPECT, 1117 / 582)
        self.assertAlmostEqual(smt_box[0], dwg_box[0])
        self.assertAlmostEqual(smt_box[1], dwg_box[1])
        self.assertAlmostEqual(smt_box[2], (dwg_box[0] + dwg_box[2]) / 2.0)
        self.assertEqual(smt_box[3], 752)
        self.assertAlmostEqual(frame.clear_box_aspect("smt"), frame.CLEAR_BOX_ASPECT / 2.0)
        smt_place = frame.compute_frame_placement((0, 0, 500, 100), variant="smt")
        dwg_place = frame.compute_frame_placement((0, 0, 500, 100), variant="dwg")
        self.assertAlmostEqual(smt_place.scale, dwg_place.scale * 2.0, places=9)
        with self.assertRaisesRegex(ValueError, "图框类型"):
            frame.clear_box("unknown")


class DxfEntityTests(unittest.TestCase):
    @staticmethod
    def drawing(*entities):
        data = genesis_dxf()
        start = data.index(b"  0\r\nLINE\r\n")
        end = data.index(b"  0\r\nENDSEC\r\n", start)
        return data[:start] + frame._dxf_bytes(entities, b"\r\n") + data[end:]

    def test_accepts_common_drawing_entities_and_sequences(self):
        point = ((10, -3.5), (20, 1))
        other = ((10, 4), (20, 2))
        records = (
            ((0, "ARC"), *point, (40, 1), (50, 0), (51, 90)),
            ((0, "CIRCLE"), *point, (40, 2)),
            ((0, "TEXT"), *point, (40, 2), (1, "A")),
            ((0, "SOLID"), *point, (11, 0), (21, 2), (12, 3), (22, 4), (13, 3), (23, 4)),
            ((0, "LWPOLYLINE"), (90, 2), (70, 1), *point, (42, -1), *other, (42, -1)),
            ((0, "POLYLINE"), (66, 1), (0, "VERTEX"), *point, (0, "VERTEX"), *other, (0, "SEQEND")),
            ((0, "INSERT"), (2, "A"), *point, (66, 1), (0, "ATTRIB"), *other,
             (40, 1), (2, "TAG"), (1, "A"), (0, "SEQEND")),
            ((0, "SPLINE"), (71, 1), (72, 4), (73, 2), (74, 0),
             (40, 0), (40, 0), (40, 1), (40, 1), *point, *other),
            ((0, "HATCH"), (91, 1), (92, 2), (72, 0), (73, 1), (93, 3),
             *point, *other, (10, 0), (20, 0), (97, 0), (75, 0), (98, 1), (10, -1), (20, 1)),
            ((0, "HATCH"), (91, 1), (92, 1), (93, 1), (72, 2),
             *point, (40, 3), (50, 0), (51, 360), (73, 1), (97, 0)),
        )
        for record in records:
            with self.subTest(entity=record):
                self.assertTrue(frame.inspect_makedwg_dxf(self.drawing(*record)).eof)

    def test_rejects_incomplete_entities_even_after_valid_geometry(self):
        point = ((10, 1), (20, 2))
        circle = ((0, "CIRCLE"), *point, (40, 2))
        records = (
            ((0, "LINE"), *point),
            ((0, "ARC"), *point, (40, 1), (50, 0)),
            ((0, "CIRCLE"), *point, (40, 0)),
            ((0, "LWPOLYLINE"), (90, 3), *point, *point),
            ((0, "LWPOLYLINE"), (90, 2), (10, "nan"), (20, 3), *point),
            ((0, "POLYLINE"), (0, "VERTEX"), *point, (0, "SEQEND")),
            ((0, "POLYLINE"), (0, "VERTEX"), *point, (0, "VERTEX"), *point),
            ((0, "POLYLINE"), (0, "VERTEX"), *point, *circle, (0, "SEQEND")),
            ((0, "SEQEND"),),
            ((0, "VERTEX"), *point),
            ((0, "INSERT"), (2, "A"), *point, (66, 1), (0, "SEQEND")),
            ((0, "INSERT"), (2, "A"), *point, (66, 2)),
            ((0, "SPLINE"), (71, 2), (72, 6), (73, 3), (74, 0), *point),
            ((0, "HATCH"), (91, 1), (92, 2), (72, 0), (73, 1), (93, 0)),
            ((0, "HATCH"), (91, 1), (92, 2), (72, 0), (73, 1), (93, 3), *point),
            ((0, "HATCH"), (91, 1), (92, 1), (93, 1), (72, 1), *point),
        )
        for record in records:
            with self.subTest(entity=record), self.assertRaises(ValueError):
                frame.inspect_makedwg_dxf(self.drawing(*circle, *record))

    def test_cannot_inject_frame_to_hide_missing_original_geometry(self):
        with tempfile.TemporaryDirectory(dir=".") as folder:
            path = Path(folder) / "invalid.dxf"
            source = self.drawing((0, "LINE"))
            path.write_bytes(source)
            with self.assertRaisesRegex(ValueError, "LINE"):
                frame.inject_native_dxf_frame(path, job="test", config=frame.DEFAULT_FRAME_CONFIG,
                                              placement=frame.compute_frame_placement((0, 0, 20, 10)))
            self.assertEqual(path.read_bytes(), source)
            self.assertEqual(list(path.parent.iterdir()), [path])


@unittest.skipUnless(os.name == "nt", "原生 DXF 文字测量需要 Windows GDI")
class NativeDxfTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "edit-dwg.dxf"
        self.placement = frame.compute_frame_placement((-10, 5, 1266.425, 737))

    def inject(self, original=None, job="2s43600a0", config=frame.DEFAULT_FRAME_CONFIG, date_text="2026.12.16"):
        self.path.write_bytes(genesis_dxf() if original is None else original)
        result = frame.inject_native_dxf_frame(self.path, job=job, config=config, placement=self.placement,
                                               date_text=date_text)
        self.assertEqual(result, self.path)
        return _pairs(self.path.read_bytes())

    def test_injects_ascii_native_print_entities_and_preserves_original_drawing(self):
        original = genesis_dxf(fillmode=0)
        pairs = self.inject(original)
        self.assertTrue(frame.inspect_makedwg_dxf(self.path.read_bytes()).eof)
        self.assertTrue(self.path.read_bytes().isascii())
        self.assertNotIn(b"\n", self.path.read_bytes().replace(b"\r\n", b""))
        header = _section(pairs, "HEADER")
        seed_index = header.index((9, "$HANDSEED")) + 1
        seed = int(header.pop(seed_index)[1], 16)
        all_handles = [int(value, 16) for code, value in header + pairs[pairs.index((0, "ENDSEC")):]
                       if code in (5, 105)]
        self.assertEqual(len(set(all_handles)), len(all_handles))
        self.assertEqual(seed, max(all_handles) + 1)
        self.assertEqual(header[header.index((9, "$FILLMODE")) + 1], (70, "1"))
        self.assertEqual(_section(pairs, "BLOCKS"), _section(_pairs(original), "BLOCKS"))
        self.assertEqual(_section(pairs, "OBJECTS"), _section(_pairs(original), "OBJECTS"))
        ltype, style, layers = (_table(pairs, name) for name in ("LTYPE", "STYLE", "LAYER"))
        for table in (ltype, style, layers):
            self.assertEqual(int(dict(table[0])[70]), len(table) - 1)
        self.assertEqual((dict(ltype[-1])[2], dict(ltype[-1])[330], dict(ltype[-1])[5]), ("CONTINUOUS", "2", "200"))
        self.assertEqual((dict(style[-1])[2], dict(style[-1])[330], dict(style[-1])[3]), ("XYTD_CN", "3", "simsun.ttc"))
        self.assertTrue(all(item in style[-1] for item in ((1001, "ACAD"), (1000, "SimSun"), (1071, "34"))))
        self.assertEqual({dict(record)[2]: (dict(record)[62], dict(record)[370]) for record in layers[2:]}, {
            "XYTD_FRAME_BORDER": ("7", "50"), "XYTD_FRAME_TABLE": ("7", "35"), "XYTD_FRAME_TEXT": ("7", "25"),
            "XYTD_FRAME_RED": ("1", "35"), "XYTD_FRAME_GREEN": ("3", "25"), "XYTD_FRAME_TOL": ("6", "25"),
        })
        self.assertTrue(all(dict(record)[330] == "8" for record in layers[2:]))

        records = _records(_section(pairs, "ENTITIES"))
        self.assertEqual(records[0], _section(_pairs(original), "ENTITIES"))
        added = records[1:]
        self.assertLess(len(added), 250)
        self.assertTrue(all(dict(record)[330] == "30" for record in added))
        polygons = [record for record in added if record[0] == (0, "LWPOLYLINE")]
        self.assertTrue(all(float(dict(record)[43]) > 0 and int(dict(record)[370]) >= 25 for record in polygons))
        self.assertEqual((dict(polygons[0])[90], dict(polygons[0])[70], dict(polygons[0])[370]), ("4", "1", "50"))
        self.assertAlmostEqual(float(dict(polygons[0])[43]), round(self.placement.detail_scale * 1.8, 4))
        dots = [record for record in polygons if dict(record)[8] == "XYTD_FRAME_TOL"]
        self.assertEqual(len(dots), 5)
        for dot in dots:
            self.assertEqual((dict(dot)[90], dict(dot)[70]), ("2", "1"))
            self.assertEqual([value for code, value in dot if code == 42], ["1.0", "1.0"])
            a, b = (float(value) for code, value in dot if code == 10)
            pen_width = float(dict(dot)[43])
            self.assertAlmostEqual(a - b, pen_width, places=4)
            self.assertAlmostEqual(a - b + pen_width, self.placement.detail_scale * 6.5, places=4)

        letters = [record for record in added if record[0] == (0, "TEXT")]
        self.assertTrue(all(record.count((100, "AcDbText")) == 2 for record in letters))
        self.assertTrue(all(dict(record)[73] == "2" and dict(record)[7] == "XYTD_CN" for record in letters))
        text_layers = {dict(record)[1]: dict(record)[8] for record in letters}
        for label, layer in (("RoHS2.0", "XYTD_FRAME_GREEN"), ("HF无卤", "XYTD_FRAME_GREEN"),
                             ("受控文件", "XYTD_FRAME_RED"), ("鑫盈通达电子科技有限公司", "XYTD_FRAME_TEXT"),
                             ("2S43600A0-单体图", "XYTD_FRAME_TEXT"), ("单体图", "XYTD_FRAME_TEXT"),
                             ("2026.12.16", "XYTD_FRAME_TEXT"), ("审批", "XYTD_FRAME_TEXT")):
            self.assertEqual(text_layers[frame.encode_dxf_unicode(label)], layer)
        tolerance = [dict(record) for record in letters if dict(record)[8] == "XYTD_FRAME_TOL"]
        self.assertEqual([record[1] for record in tolerance], [frame.encode_dxf_unicode(label) for label in (
            "一般公差:", "0--30:+/-0.10mm", "30—120:+/-0.15mm", "120以上:+/-0.3mm",
            "覆盖膜贴合偏位公差: ±0.2mm", "丝印位置公差: +/-0.3mm",
            "补强板、胶纸位置公差: +/-0.3mm", "钢片补强毛刺≤0.03mm",
        )])
        self.assertTrue(all(record[72] == "0" for record in tolerance))

    def test_respects_existing_table_entries_and_high_seed_with_entity_owner_fallback(self):
        pairs = self.inject(genesis_dxf(seed="ABC", continuous=True, model=False, existing_frame_layers=True),
                            date_text=None)
        ltype, layers = (_table(pairs, name) for name in ("LTYPE", "LAYER"))
        self.assertEqual(len(ltype), 2)
        self.assertEqual(dict(ltype[-1])[5], "12")
        self.assertEqual(sum(dict(record)[2] == "XYTD_FRAME_RED" for record in layers[1:]), 1)
        self.assertEqual(dict(layers[0])[70], "7")
        self.assertEqual(dict(_table(pairs, "STYLE")[-1])[5], "ABC")
        new_entities = _records(_section(pairs, "ENTITIES"))[1:]
        self.assertTrue(all(dict(record)[330] == "30" for record in new_entities))
        self.assertIn((1, date.today().strftime("%Y.%m.%d")), _section(pairs, "ENTITIES"))

    def test_independent_frame_axes_keep_text_proportional_and_match_reference(self):
        # 原模板按宋体字宽限制长文字。框的宽高变化不能再给文字施加横向拉伸。
        with frame._simsun_measurement() as measure:
            w_ratio, _ = measure("RoHS2.0")
        template_factor = min(1.0, (114 - 6) / (w_ratio * 23 * 1.03))
        for w, h in ((184.727, 141.823), (225, 141.823), (225, 75)):
            self.placement = frame.compute_frame_placement((0, 0, w, h))
            records = _records(_section(self.inject(), "ENTITIES"))[1:]
            border = records[0]
            xs = [float(v) for k, v in border if k == 10]
            ys = [float(v) for k, v in border if k == 20]
            self.assertAlmostEqual(max(xs) - min(xs), 1189 * w / (1117 * 0.86))
            self.assertAlmostEqual(max(ys) - min(ys), 841 * h / (522 * 0.86))
            reference = frame.build_reference_frame_segments(self.placement)
            for value, expected in zip((min(xs), min(ys), max(xs), min(ys)), reference[12]):
                self.assertAlmostEqual(value, expected)
            text = next(dict(row) for row in records if row[0] == (0, "TEXT") and dict(row)[1] == "RoHS2.0")
            self.assertAlmostEqual(float(text[41]), template_factor)
            self.assertAlmostEqual(float(text[40]), 23 * self.placement.detail_scale)

    def test_dwg_notes_scale_with_frame_and_stay_clear_of_content_and_existing_labels(self):
        template_heights = {}
        with frame._simsun_measurement() as measure:
            for ratio in (1.0, 0.86, 0.30):
                for width, height in ((1117, 522), (450, 40), (30, 250), (6, 4)):
                    with self.subTest(ratio=ratio, width=width, height=height):
                        self.placement = p = frame.compute_frame_placement(
                            (-10, 5, width - 10, height + 5), max_fill_ratio=ratio,
                        )
                        rows = [dict(r) for r in _records(_section(self.inject(), "ENTITIES"))
                                if r[0] == (0, "TEXT")]
                        for layer, (left, bottom, right, top), labels in DWG_NOTES:
                            previous = top
                            for label in labels:
                                matches = [r for r in rows if r[1] == frame.encode_dxf_unicode(label)]
                                self.assertEqual(len(matches), 1, label)
                                row = matches[0]
                                self.assertEqual((row[8], row[72], row[73]), (layer, "0", "2"))
                                size = float(row[40])
                                self.assertGreater(size, 0)
                                base = template_heights.setdefault(label, size)
                                self.assertAlmostEqual(size, base * p.detail_scale)
                                w, h = measure(label)
                                x = (float(row[11]) - p.origin_x) / p.scale_x
                                y = (float(row[21]) - p.origin_y) / p.scale_y
                                half_h = h * size / (2 * p.scale_y)
                                self.assertTrue(left < x < x + w * size * float(row[41]) / p.scale_x < right, label)
                                self.assertTrue(bottom < y - half_h < y + half_h < previous, label)
                                previous = y - half_h
                        for _, label in frame._TOLERANCE_TEXT:
                            row = next(r for r in rows if r[1] == frame.encode_dxf_unicode(label))
                            end = float(row[11]) + measure(label)[0] * float(row[40]) * float(row[41])
                            self.assertLess(end, p.origin_x + 248 * p.scale_x)

    def test_long_name_and_product_number_are_measured_and_fit_their_cells(self):
        job = "2s43600a0-" * 12
        drawer = "欧阳诸葛司马慕容尉迟东方令狐皇甫上官" * 4
        pairs = self.inject(job=job, config=MakeDwgFrameConfig(drawer=drawer))
        records = [dict(record) for record in _records(_section(pairs, "ENTITIES")) if record[0] == (0, "TEXT")]
        with frame._simsun_measurement() as measure:
            for value, left, right in ((job.upper() + "-单体图", 777.0, 1007.0), (drawer, 550.0, 701.0)):
                with self.subTest(value=value):
                    record = next(record for record in records if record[1] == frame.encode_dxf_unicode(value))
                    factor = float(record[41])
                    width = measure(value)[0] * float(record[40]) * factor
                    a, b = (self.placement.origin_x + x * self.placement.scale_x for x in (left, right))
                    center = float(record[11])
                    self.assertGreater(factor, 0)
                    self.assertLess(factor, 0.5)
                    self.assertEqual(record[72], "1")
                    self.assertAlmostEqual(center, (a + b) / 2)
                    self.assertTrue(a < center - width / 2 < center + width / 2 < b)

    def test_failed_replace_keeps_source_and_leaves_no_staged_file(self):
        original = genesis_dxf()
        self.path.write_bytes(original)
        with patch.object(Path, "replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                frame.inject_native_dxf_frame(self.path, job="2s43600a0", config=frame.DEFAULT_FRAME_CONFIG,
                                              placement=self.placement)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_rejects_other_dxf_versions_without_writing_to_source(self):
        original = genesis_dxf().replace(b"AC1015", b"AC1009")
        self.path.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "AC1015"):
            frame.inject_native_dxf_frame(self.path, job="2s43600a0", config=frame.DEFAULT_FRAME_CONFIG,
                                          placement=self.placement)
        self.assertEqual(self.path.read_bytes(), original)

    def test_smt_variant_injects_title_notes_layer_and_valid_handseed(self):
        self.path.write_bytes(genesis_dxf(fillmode=0))
        smt_placement = frame.compute_frame_placement((0, 0, 400, 300), variant="smt")
        frame.inject_native_dxf_frame(
            self.path, job="2s43600a0", config=MakeDwgFrameConfig(drawer="李工", revision="B0"),
            placement=smt_placement, date_text="2026.12.21", variant="smt",
        )
        raw = self.path.read_bytes()
        self.assertTrue(raw.isascii())
        self.assertTrue(frame.inspect_makedwg_dxf(raw).eof)
        pairs = _pairs(raw)
        header = _section(pairs, "HEADER")
        seed = int(header.pop(header.index((9, "$HANDSEED")) + 1)[1], 16)
        all_handles = [int(value, 16) for code, value in header + pairs[pairs.index((0, "ENDSEC")):]
                       if code in (5, 105)]
        self.assertEqual(len(set(all_handles)), len(all_handles))
        self.assertEqual(seed, max(all_handles) + 1)

        layers = _table(pairs, "LAYER")
        self.assertEqual(int(dict(layers[0])[70]), len(layers) - 1)
        layer_map = {dict(rec)[2]: (dict(rec)[62], dict(rec)[370]) for rec in layers[2:]}
        self.assertIn("XYTD_FRAME_NOTE", layer_map)
        self.assertEqual(layer_map["XYTD_FRAME_NOTE"], ("7", "25"))

        added = _records(_section(pairs, "ENTITIES"))[1:]
        # 贴片图不含公差表圆点
        self.assertFalse([r for r in added if r[0] == (0, "LWPOLYLINE") and dict(r)[8] == "XYTD_FRAME_TOL"])
        letters = [dict(r) for r in added if r[0] == (0, "TEXT")]
        text_layers = {rec[1]: rec[8] for rec in letters}
        for label, expected_layer in (
            ("2S43600A0-贴片图", "XYTD_FRAME_TEXT"),
            ("贴片图", "XYTD_FRAME_TEXT"),
            ("209 华佳彩项目锡膏用千住", "XYTD_FRAME_NOTE"),
            ("连接器、IC客供", "XYTD_FRAME_NOTE"),
            ("注意事项：测试点不上锡", "XYTD_FRAME_NOTE"),
        ):
            self.assertEqual(text_layers[frame.encode_dxf_unicode(label)], expected_layer)
        self.assertNotIn(frame.encode_dxf_unicode("一般公差:"), text_layers)
        self.assertNotIn(frame.encode_dxf_unicode("单体图"), text_layers)
        for _, _, labels in DWG_NOTES:
            for label in labels:
                self.assertNotIn(frame.encode_dxf_unicode(label), text_layers)
