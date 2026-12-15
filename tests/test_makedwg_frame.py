import json
import math
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from xytd_cam.core import makedwg_frame as frame
from xytd_cam.ui.contracts import MakeDwgFrameConfig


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
    def test_scanline_counts_lower_endpoints_and_excludes_upper_endpoints(self):
        outline = frame._rectangle((0, 0, 10, 9)) + frame._rectangle((3, 2.5, 7, 6.5))
        spans = frame._scanline_spans(outline, pitch=1)
        self.assertEqual([part for part in spans if part[2] == 2.5], [(0, 3, 2.5), (7, 10, 2.5)])
        self.assertEqual([part for part in spans if part[2] == 6.5], [(0, 10, 6.5)])
        self.assertEqual(sorted({y for _, _, y in spans}), [index + 0.5 for index in range(9)])

    def test_frame_pen_width_uses_mil_with_minimum_and_maximum(self):
        for scale, width in ((0.20, 4), (1.462479, 9), (4, 20)):
            with self.subTest(scale=scale):
                self.assertEqual(frame.frame_symbol_width_mil(scale), width)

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
                if placement.scale > 0.20:
                    self.assertAlmostEqual(fill, 0.86)
                self.assertAlmostEqual((outer_x1 - outer_x0) / placement.scale, 1189)
                self.assertAlmostEqual((outer_y1 - outer_y0) / placement.scale, 841)
        self.assertEqual(frame.compute_frame_placement((0, 0, 50, 50)).scale, 0.20)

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


@unittest.skipUnless(os.name == "nt", "文字矢量化需要 Windows GDI")
class FrameGlyphTests(unittest.TestCase):
    @staticmethod
    def _bounds(segments):
        start_x, start_y, end_x, end_y = zip(*segments)
        return (min(min(start_x), min(end_x)), min(min(start_y), min(end_y)),
                max(max(start_x), max(end_x)), max(max(start_y), max(end_y)))

    def test_large_text_has_contours_and_dense_internal_horizontal_spans(self):
        box = (20, 30, 170, 75)
        base_stroke = 0.16
        for label in ("单体图", "RoHS2.0", "受控文件"):
            with self.subTest(label=label):
                contours = frame._fit_text(label, box, 28)
                segments = frame._fit_text(label, box, 28, base_stroke=base_stroke)
                self.assertEqual(segments[:len(contours)], contours)
                fill = segments[len(contours):]
                self.assertGreater(len(fill), 500)
                glyph_boxes = []
                offset = 0
                for character in label:
                    length = len(frame._glyph(character)[0])
                    glyph_boxes.append(self._bounds(contours[offset:offset + length]))
                    offset += length
                left, bottom, right, top = box
                for x0, y0, x1, y1 in fill:
                    self.assertEqual(y0, y1)
                    self.assertTrue(left < x0 < x1 < right and bottom < y0 < top)
                    self.assertTrue(any(a < x0 < x1 < b and c < y0 < d for a, c, b, d in glyph_boxes))

    def test_latin_counters_stay_open_and_bullet_center_is_filled(self):
        box = (10, 10, 60, 60)
        base_stroke = 0.16
        for character in ("O", "0", "●"):
            with self.subTest(character=character):
                outline = frame._fit_text(character, box, 30)
                fill = frame._fit_text(character, box, 30, base_stroke=base_stroke)[len(outline):]
                left, bottom, right, top = self._bounds(outline)
                cx, cy = (left + right) / 2, (bottom + top) / 2
                if character == "●":
                    self.assertTrue(any(x0 < cx < x1 and abs(y - cy) < base_stroke / 2 for x0, y, x1, _ in fill))
                else:
                    dx, dy = (right - left) * 0.08, (top - bottom) * 0.08
                    center_rows = [(x0, x1) for x0, y, x1, _ in fill if abs(y - cy) <= dy]
                    self.assertTrue(center_rows)
                    self.assertTrue(all(x1 < cx - dx or x0 > cx + dx for x0, x1 in center_rows))

    def test_cold_full_frame_fills_text_without_entering_clear_zone_in_under_one_second(self):
        placement = frame.compute_frame_placement((0, 0, 1276.425, 732))
        frame._glyph.cache_clear()
        frame._glyph_scanlines.cache_clear()
        start = perf_counter()
        segments = frame.build_frame_segments("2s43600a0", frame.DEFAULT_FRAME_CONFIG, placement,
                                              date_text="2026.12.16")
        elapsed = perf_counter() - start
        self.assertLess(elapsed, 1.0)
        self.assertGreater(len(segments), 25000)
        left, bottom, right, top = placement.clear_bounds
        self.assertTrue(all(
            max(a, c) < left or min(a, c) > right or max(b, d) < bottom or min(b, d) > top
            for a, b, c, d in segments
        ))

    def test_frame_draws_all_labels_with_finite_vectors_outside_clear_zone(self):
        rendered = {}
        fit_text = frame._fit_text

        def capture(value, *args, **kwargs):
            segments = fit_text(value, *args, **kwargs)
            if value:
                self.assertGreater(kwargs["base_stroke"], 0)
                self.assertTrue(segments, value)
                self.assertTrue(all(math.isfinite(coord) for line in segments for coord in line), value)
                rendered[value] = segments
            return segments

        placement = frame.compute_frame_placement((-25, -35, 600, 400))
        with patch.object(frame, "_fit_text", side_effect=capture):
            segments = frame.build_frame_segments("2s43600a0", frame.DEFAULT_FRAME_CONFIG, placement)
        self.assertEqual(set(rendered), set((
            "1", "2", "3", "4", "A", "B", "C", "D", "RoHS2.0", "HF无卤", "受控文件",
            "更改标记", "更改说明", "日期", "审批", "A0", "首次打样", date.today().strftime("%Y.%m.%d"), "刘红军",
            "● 一般公差:", "0--80:+/-0.10mm", "80--120:+/-0.15mm", "120以上:+/-0.2mm",
            "● 覆盖膜贴合偏位公差: ±0.2mm", "● 丝印位置公差: +/-0.2mm",
            "● 补强板、胶纸位置公差: +/-0.2mm", "● 钢片补强毛刺<=0.2mm",
            "姓  名", "绘图", "冯威", "审核", "QAE", "易娟娟", "批准", "郭辰升",
            "版本", "版次", "单位", "mm", "未注公差", "±0.1", "页次", "第1页 共1页",
            "鑫盈通达电子科技有限公司", "产品号", "2S43600A0-单体图", "零件名称", "单体图",
        )))
        missing = frame._glyph("?")[0]
        for label in rendered:
            for character in set(label) - {" "}:
                with self.subTest(character=character):
                    outline = frame._glyph(character)[0]
                    self.assertTrue(outline)
                    self.assertNotEqual(outline, missing)
        left, bottom, right, top = placement.clear_bounds
        self.assertTrue(all(
            max(a, c) < left or min(a, c) > right or max(b, d) < bottom or min(b, d) > top
            for a, b, c, d in segments
        ))
        x0, y0, x1, y1 = placement.outer_bounds
        self.assertEqual(segments[:4], ((x0, y0, x1, y0), (x1, y0, x1, y1),
                                        (x1, y1, x0, y1), (x0, y1, x0, y0)))

    def test_long_product_and_name_fit_their_actual_cells(self):
        product = "2s43600a0-a-very-long-part-number-0123456789"
        drawer = "欧阳诸葛司马慕容尉迟东方令狐皇甫上官"
        config = MakeDwgFrameConfig(drawer=drawer)
        fit_text = frame._fit_text
        rendered = {}

        def capture(value, box, *args, **kwargs):
            segments = fit_text(value, box, *args, **kwargs)
            rendered[value] = (box, segments)
            return segments

        placement = frame.compute_frame_placement((0, 0, 150, 60))
        with patch.object(frame, "_fit_text", side_effect=capture):
            frame.build_frame_segments(product, config, placement, date_text="2026.12.15")
        self.assertIn("2026.12.15", rendered)
        for value in (f"{product.upper()}-单体图", drawer):
            with self.subTest(value=value):
                (left, bottom, right, top), lines = rendered[value]
                self.assertTrue(lines)
                self.assertTrue(all(left < a < right and left < c < right and bottom < b < top and bottom < d < top
                                    for a, b, c, d in lines))
                self.assertAlmostEqual(max(max(a, c) for a, _, c, _ in lines), right - 3)
