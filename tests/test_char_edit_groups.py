"""字符编辑任意角度、竖排朝向、多组混选、surface 实体与整组等比缩放回归测试。"""

from __future__ import annotations

import math
import unittest

from xytd_cam.modules.char_edit import CharEditService
from xytd_cam.modules.char_geometry import _char_boxes_from_features, _parse_text_metas, rotate_coords_cw
from xytd_cam.modules.char_layout import _pca_axis_deg, plan_char_groups
from xytd_cam.modules.char_measure import measure_selection
from xytd_cam.contracts import CharEditRequest, CharSelectionInfo

if __package__:
    from .char_edit_fake import _SimFeature, _SimGenesisClient, _make_rect_char_lines, _make_surface_char
else:
    from char_edit_fake import _SimFeature, _SimGenesisClient, _make_rect_char_lines, _make_surface_char


def _rotate_features(features, cx: float, cy: float, angle_cw_deg: float):
    out = []
    for f in features:
        out.append(
            _SimFeature(
                f.kind,
                rotate_coords_cw(f.coords, cx, cy, angle_cw_deg),
                f.symbol,
                broken=f.broken,
                tag=f.tag,
                text_angle=f.text_angle,
            )
        )
    return out


class CharEditInkAndGroupTests(unittest.TestCase):
    def test_short_word_with_diagonal_strokes_refines_biased_pca(self):
        """模拟 U12 的非对称字盒，45° 笔画与正交骨架长度接近。"""
        paths = (
            [(0, .52), (0, .02), (.18, -.16), (.22, -.16), (.4, .02), (.4, .52)],
            [(.62, .32), (.82, .52), (.82, -.08)],
            [(1.04, .46), (1.10, .52), (1.38, .52), (1.44, .46),
             (1.44, .4), (1.04, 0), (1.44, 0)],
        )
        strokes = [
            _SimFeature("L", (*start, *end), "r120", broken=True)
            for path in paths for start, end in zip(path, path[1:])
        ]
        for angle, expected in ((90, "竖排 90°"), (45, "斜排 45°"), (30, "斜排 30°")):
            with self.subTest(angle=angle):
                rotated = _rotate_features(strokes, 0, 0, angle)
                raw = "\n".join(f.to_feature_line(i) for i, f in enumerate(rotated))
                if angle == 90:
                    plan, = plan_char_groups(raw)
                    raw_pca = _pca_axis_deg([(b.x, b.y) for b in plan.component_boxes])
                    self.assertTrue(85 < abs(raw_pca) < 86, raw_pca)
                info = measure_selection(raw, CharSelectionInfo(selected_count=len(strokes)))
                self.assertEqual(info.orientation_label, expected, info)
                self.assertEqual(info.char_count, 3)
                self.assertAlmostEqual(info.height, 0.8, delta=0.005)
                self.assertAlmostEqual(info.spacing, 0.1, delta=0.005)

    def test_surface_and_mixed_ink_bounds(self):
        surface = "#S P 0\n#OB 0 0 I\n#OS 1 0\n#OS 1 1\n#OS 0 1\n#OS 0 0\n#OE\n#SE"
        box, = _char_boxes_from_features(surface)
        self.assertEqual((box.ink_height, box.ink_width), (1.0, 1.0))
        self.assertEqual(box.height, box.ink_height)
        mixed, = _char_boxes_from_features(surface + "\n#P 0.98 1 r120 P 0")
        self.assertEqual((mixed.pad_left, mixed.pad_bottom), (0, 0))
        self.assertAlmostEqual(mixed.pad_right, 0.04)
        self.assertAlmostEqual(mixed.pad_top, 0.06)

    def test_inside_rect_requires_entire_round_symbol(self):
        point = _SimFeature("P", (0, 0), "r120")
        self.assertFalse(point.inside_rect(-0.06, -0.06, 0.059, 0.06))
        self.assertTrue(point.inside_rect(-0.06, -0.06, 0.06, 0.06))
        self.assertTrue(_SimFeature("T", (0, 0), "standard").inside_rect(0, 0, 0, 0))

    def test_parse_text_metas_supports_orient_codes_and_fractional_angles(self):
        text = "\n".join([
            "#1 #T 1.0 2.0 simple P 1 2 4 .4 'ROT90' 1",
            "#2 #T 3.0 4.0 simple P 45.5 N 2 4 .4 'SLANT' 1",
            "#3 #T 5.0 6.0 simple P -30.0 Y 2 4 .4 'MIRROR' 1",
        ])
        metas = _parse_text_metas(text)
        self.assertEqual(len(metas), 3)
        self.assertAlmostEqual(metas[0].angle_deg, 90.0)
        self.assertFalse(metas[0].mirror)
        self.assertAlmostEqual(metas[1].angle_deg, 45.5)
        self.assertAlmostEqual(metas[2].angle_deg, 330.0)
        self.assertTrue(metas[2].mirror)

    def test_dot_matrix_ink_height_and_gap_on_both_axes(self):
        for direction in ("X", "Y"):
            with self.subTest(direction=direction):
                dots = [
                    _SimFeature(
                        "P",
                        (col * 0.1 + (i if direction == "X" else 0),
                         row * 0.1 + (i if direction == "Y" else 0)),
                        "r50", broken=True, tag=str(i),
                    )
                    for i in range(3) for col in range(3) for row in range(4)
                ]
                client = _SimGenesisClient(broken_features=dots)
                result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto", direction=direction))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.processed_chars, 3)
                for i in range(3):
                    features = [f for f in client.layers["gto"] if f.tag == str(i)]
                    self.assertTrue(all(f.symbol == "r120" for f in features))
                    self.assertEqual(len({f.coords for f in features}), 12)
                    xs, ys = zip(*(f.coords for f in features))
                    self.assertAlmostEqual(max(ys) - min(ys), 0.68, places=5)
                    self.assertAlmostEqual(max(ys) + 0.06 - (min(ys) - 0.06), 0.8, places=5)
                    axis = xs if direction == "X" else ys
                    if i:
                        self.assertAlmostEqual(min(axis) - prev_max, 0.22, places=5)
                        self.assertAlmostEqual(min(axis) - 0.06 - (prev_max + 0.06), 0.1, places=5)
                    prev_max = max(axis)

    def test_zero_height_point_and_horizontal_line_keep_size_and_ink_gap(self):
        features = [
            _SimFeature("P", (0, 0), "r50", broken=True),
            _SimFeature("L", (1, 0, 1.4, 0), "r50", broken=True),
        ]
        client = _SimGenesisClient(broken_features=features)
        result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto", direction="X"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_chars, 2)
        self.assertFalse(any(cmd == "sel_transform" for cmd, _ in client.calls))
        point, line = client.layers["gto"]
        self.assertEqual(point.coords, (0, 0))
        self.assertAlmostEqual(line.coords[2] - line.coords[0], 0.4)
        self.assertAlmostEqual(line.coords[0] - point.coords[0] - 0.12, 0.1)

    def test_rotated_90_vertical_text_keeps_narrow_digit_one_and_dash_proportional(self):
        """复现现场故障：旋转 90° 竖排含窄数字 '1' 与减号 '-'，绝不把 '1' 按字宽拉爆。"""
        # 水平原稿：H (0.6x1.0), 1 (0.18x1.0 窄字), - (0.35x0 横杠), P (0.6x1.0)
        horiz = (
            _make_rect_char_lines(0.0, 0.0, 0.6, 1.0, "r50", tag="H")
            + [
                _SimFeature("L", (1.0, 0.0, 1.0, 1.0), "r50", broken=True, tag="1"),
                _SimFeature("L", (0.82, 0.82, 1.0, 1.0), "r50", broken=True, tag="1"),
            ]
            + [_SimFeature("L", (1.4, 0.5, 1.75, 0.5), "r50", broken=True, tag="-")]
            + _make_rect_char_lines(2.1, 0.0, 0.6, 1.0, "r50", tag="P")
        )
        rotated = _rotate_features(horiz, 1.35, 0.5, 90.0)
        for mode in ("AUTO", "Y"):
            with self.subTest(direction=mode):
                client = _SimGenesisClient(
                    selected_source_features=rotated,
                    broken_features=rotated,
                )
                result = CharEditService(client).run(
                    CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.15, direction=mode)
                )
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.processed_chars, 4)
                rot_angles = [
                    float(p["angle"])
                    for cmd, p in client.calls
                    if cmd == "sel_transform" and p.get("oper") == "rotate"
                ]
                self.assertEqual(len(rot_angles), 2)
                self.assertTrue(all(0.0 <= a < 360.0 for a in rot_angles), rot_angles)

                # 旋转 90° 竖排中，真正字高沿 X 轴：H、1、P 的油墨 X 跨度必须完全一致等于 0.8 mm！
                by_tag = {}
                for tag in ("H", "1", "-", "P"):
                    pts = [p for f in client.layers["gto"] if f.tag == tag for p in f.points()]
                    xs, ys = zip(*pts)
                    by_tag[tag] = (min(xs), max(xs), min(ys), max(ys))
                for tag in ("H", "1", "P"):
                    x0, x1, _y0, _y1 = by_tag[tag]
                    self.assertAlmostEqual((x1 - x0) + 0.12, 0.8, places=4, msg=f"{tag} 表面字高应等于 0.8 mm")
                # 减号 '-' 在 X 方向仅占线宽（0.12），沿 Y 方向等比缩放为 0.35 * 0.68 = 0.238
                dx0, dx1, dy0, dy1 = by_tag["-"]
                self.assertAlmostEqual(dx1 - dx0, 0.0, places=4)
                self.assertAlmostEqual(dy1 - dy0, 0.35 * 0.68, places=4)
                # 沿 Y 轴从上到下（H -> 1 -> - -> P）表面间距均为 0.15 mm
                order = sorted(by_tag.values(), key=lambda b: b[2])
                for a, b in zip(order, order[1:]):
                    gap = (b[2] - 0.06) - (a[3] + 0.06)
                    self.assertAlmostEqual(gap, 0.15, places=4)

    def test_arbitrary_slant_angles_auto_align_scale_and_restore(self):
        """任意非 90° 斜角（+30°、-45°）自动摆平、等比缩放排间距并精确还原。"""
        for slant_cw in (30.0, -45.0):
            with self.subTest(slant_cw=slant_cw):
                horiz = (
                    _make_rect_char_lines(0.0, 0.0, 0.5, 1.0, "r50", tag="A")
                    + _make_rect_char_lines(0.8, 0.0, 0.5, 1.0, "r50", tag="B")
                    + _make_rect_char_lines(1.6, 0.0, 0.5, 1.0, "r50", tag="C")
                )
                slanted = _rotate_features(horiz, 1.05, 0.5, slant_cw)
                client = _SimGenesisClient(selected_source_features=slanted, broken_features=slanted)
                info = CharEditService(client).inspect_selection()
                self.assertEqual((info.char_count, info.height, info.dot_diameter, info.spacing), (3, 1.05, 0.05, 0.25))
                self.assertIn("斜排", info.orientation_label)
                result = CharEditService(client).run(
                    CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.2, direction="AUTO")
                )
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.processed_chars, 3)

                # 将输出按 -slant_cw 转回水平后验算字高与表面间距完全精确
                back = _rotate_features(client.layers["gto"], 1.05, 0.5, -slant_cw)
                out_text = "\n".join(f.to_feature_line(i + 1) for i, f in enumerate(back))
                boxes = _char_boxes_from_features(out_text, direction="X", dot_diameter=0.12)
                self.assertEqual(len(boxes), 3)
                for box in boxes:
                    self.assertAlmostEqual(box.ink_height, 0.8, places=3)
                self.assertAlmostEqual(boxes[1].ink_xmin - boxes[0].ink_xmax, 0.2, places=3)
                self.assertAlmostEqual(boxes[2].ink_xmin - boxes[1].ink_xmax, 0.2, places=3)

    def test_surface_only_and_mixed_surface_stroke_preserve_surface_entities(self):
        """纯 surface 文字跳过换符号直接按轮廓缩放排版；混选时仅线/点换 D 码、surface 保持实体。"""
        surfaces = [
            _make_surface_char(0.0, 0.0, 0.5, 1.0, tag="S1"),
            _make_surface_char(0.9, 0.0, 0.5, 1.0, tag="S2"),
            _make_surface_char(1.8, 0.0, 0.5, 1.0, tag="S3"),
        ]
        slanted = _rotate_features(surfaces, 1.15, 0.5, 35.0)
        client = _SimGenesisClient(selected_source_features=slanted, broken_features=slanted)
        info = CharEditService(client).inspect_selection()
        self.assertEqual((info.source_kind, info.char_count), ("surface", 3))
        self.assertEqual((info.height, info.dot_diameter, info.spacing), (1.0, None, 0.4))
        result = CharEditService(client).run(
            CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.15, direction="AUTO")
        )
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_chars, 3)
        self.assertFalse(any(cmd == "sel_change_sym" for cmd, _ in client.calls))
        self.assertTrue(all(f.kind == "S" for f in client.layers["gto"]))

        back = _rotate_features(client.layers["gto"], 1.15, 0.5, -35.0)
        out_text = "\n".join(f.to_feature_line(i + 1) for i, f in enumerate(back))
        boxes = _char_boxes_from_features(out_text, direction="X", dot_diameter=0.12)
        for box in boxes:
            self.assertAlmostEqual(box.ink_height, 0.8, places=3)
            self.assertAlmostEqual(box.height, 0.8, places=3)
        self.assertAlmostEqual(boxes[1].ink_xmin - boxes[0].ink_xmax, 0.15, places=3)
        self.assertAlmostEqual(boxes[2].ink_xmin - boxes[1].ink_xmax, 0.15, places=3)

        # 混选：surface + 线段字，仅线段换 r120，surface 保留
        mixed = [_make_surface_char(0.0, 0.0, 0.5, 1.0, tag="S0")] + _make_rect_char_lines(0.9, 0.0, 0.5, 0.88, "r50", tag="L1")
        client2 = _SimGenesisClient(selected_source_features=mixed, broken_features=mixed)
        info = CharEditService(client2).inspect_selection()
        self.assertEqual((info.source_kind, info.height, info.dot_diameter, info.spacing), ("mixed", 1.0, 0.05, 0.375))
        res2 = CharEditService(client2).run(
            CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.1, direction="AUTO")
        )
        self.assertTrue(res2.ok, res2.message)
        self.assertTrue(any(f.kind == "S" and f.symbol == "" for f in client2.layers["gto"]))
        self.assertTrue(all(f.symbol == "r120" for f in client2.layers["gto"] if f.kind == "L"))

    def test_multiple_groups_refused_before_replacement_in_every_direction(self):
        row = (
            _make_rect_char_lines(0, 0, 0.5, 1, "r50", tag="H1")
            + _make_rect_char_lines(0.9, 0, 0.5, 1, "r50", tag="H2")
        )
        distant = (
            _make_rect_char_lines(5, 4, 0.5, 1, "r50", tag="S1")
            + _make_rect_char_lines(5.9, 4, 0.5, 1, "r50", tag="S2")
        )
        rows = row + _make_rect_char_lines(0, 4, 0.5, 1) + _make_rect_char_lines(0.9, 4, 0.5, 1)
        for name, features in (
            ("不同角度", row + _rotate_features(distant, 5.7, 4.5, 45)),
            ("两行", rows),
            ("两列", _rotate_features(rows, 0, 0, 90)),
            ("同一行相隔过远", row + _make_rect_char_lines(12, 0, 0.5, 1)),
        ):
            for direction in ("AUTO", "X", "Y"):
                with self.subTest(name=name, direction=direction):
                    self._assert_refused(features, direction)

    def test_native_text_grouping_requires_common_line_angle_and_proximity(self):
        first = _SimFeature("T", (0, 0), "standard", text="A")
        near = _SimFeature("T", (1.1, 0), "standard", text="B")
        client = _SimGenesisClient(selected_source_features=[first, near])
        info = CharEditService(client).inspect_selection()
        self.assertEqual((info.status, info.group_count, info.char_count), ("ok", 1, 2))
        for position, angle in (((0, 4), 0), ((20, 0), 0), ((1.1, 0), 45)):
            with self.subTest(position=position, angle=angle):
                self._assert_refused([first, _SimFeature("T", position, "standard", text_angle=angle)], "AUTO")

    def test_broken_geometry_rechecked_even_for_one_native_text(self):
        rows = [
            line for y in (0, 4) for x in (0, 0.9)
            for line in _make_rect_char_lines(x, y, 0.5, 1, "r50")
        ]
        for direction in ("AUTO", "X", "Y"):
            with self.subTest(direction=direction):
                native = [_SimFeature("T", (0, 0), "standard", text="ABCD")]
                client = _SimGenesisClient(selected_source_features=native, broken_features=rows)
                service = CharEditService(client)
                self.assertEqual(service.inspect_selection().status, "ok")
                result = service.run(CharEditRequest("job1", "edit", "gto", direction=direction))
                self.assertFalse(result.ok)
                self.assertIn("2 组", result.message)
                self.assertEqual(client.layers["gto"], native)
                self.assertFalse(any(cmd in ("sel_ref_feat", "sel_delete") for cmd, _ in client.calls))

    def _assert_refused(self, features, direction):
        background = _SimFeature("P", (20, 20), "r500", tag="background")
        client = _SimGenesisClient(selected_source_features=features, extra_unselected_features=[background])
        service = CharEditService(client)
        info = service.inspect_selection()
        self.assertEqual((info.status, info.group_count), ("multi_group", 2))
        self.assertEqual((info.height, info.dot_diameter, info.spacing), (None, None, None))
        self.assertIn("2 组", info.message)
        result = service.run(CharEditRequest("job1", "edit", "gto", direction=direction))
        self.assertFalse(result.ok)
        self.assertIn("2 组", result.message)
        self.assertEqual(client.layers["gto"], features + [background])
        self.assertFalse(any(cmd in ("sel_ref_feat", "sel_delete") for cmd, _ in client.calls))
        self.assertFalse(any(cmd == "sel_copy_other" and p["target_layer"] == "gto" for cmd, p in client.calls))
        self.assertFalse(any(cmd == "create_layer" and "cegrp" in p["layer"] for cmd, p in client.calls))

    def test_single_row_with_split_letters_punctuation_and_cjk(self):
        features = (
            _make_rect_char_lines(0, 0, 0.5, 0.8, "r100", tag="0")
            + [
                _SimFeature("L", (0.8, 0, 0.8, 0.5), "r100", tag="i"),
                _SimFeature("P", (0.8, 0.8), "r100", tag="i"),
                _SimFeature("P", (1.1, 0.2), "r100", tag=":"),
                _SimFeature("P", (1.1, 0.6), "r100", tag=":"),
                _SimFeature("L", (1.4, 0.4, 1.7, 0.4), "r100", tag="-"),
                _SimFeature("P", (2.0, 0), "r100", tag="."),
            ]
            + _make_rect_char_lines(2.3, 0, 0.8, 0.8, "r100", tag="日")
            + [_SimFeature("L", (2.3, 0.4, 3.1, 0.4), "r100", tag="日")]
        )
        for direction in ("AUTO", "X"):
            with self.subTest(direction=direction):
                service = CharEditService(_SimGenesisClient(selected_source_features=features))
                info = service.inspect_selection()
                self.assertEqual((info.group_count, info.char_count, info.height, info.spacing), (1, 6, 0.9, 0.2))
                result = service.run(CharEditRequest("job1", "edit", "gto", direction=direction))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.processed_chars, 6)

    def test_long_identifier_with_offset_underscore_keeps_one_row(self):
        label = "RTD-BMW01-50P-V1_0-20261229"
        features = []
        for index, char in enumerate(label):
            width = {"_": 1.2, "-": 0.5, "1": 0.58}.get(char, 0.84)
            x = index * 1.339 - width / 2
            if char in "-_":
                y = -0.54 if char == "_" else 1.02
                features.append(_SimFeature("L", (x, y, x + width, y), "r120", tag=char))
            else:
                features.extend(_make_rect_char_lines(x, 0, width, 1.666, "r120", tag=char))
        for angle in (0, 90, 180):
            with self.subTest(angle=angle):
                rotated = _rotate_features(features, 0, 0, angle)
                service = CharEditService(_SimGenesisClient(selected_source_features=rotated))
                info = service.inspect_selection()
                self.assertEqual((info.status, info.group_count, info.char_count), ("ok", 1, len(label)))
                self.assertEqual((info.height, info.spacing), (1.786, 0.379))
                result = service.run(CharEditRequest("job1", "edit", "gto"))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.processed_chars, len(label))
        self._assert_refused(features + _make_rect_char_lines(20, 5, 0.84, 1.666, "r120"), "AUTO")
        self._assert_refused(features + [_SimFeature("L", (21, -5, 22.2, -5), "r120")], "AUTO")

    def test_vertical_stroke_between_rows_cannot_join_them(self):
        rows = [
            line for y in (-1.8, 0.8) for x in (-1.7, 0, 1.7)
            for line in _make_rect_char_lines(x - 0.5, y, 1, 1, "r120")
        ]
        rows.append(_SimFeature("L", (0.59, -0.4, 0.59, 0.4), "r120"))
        self._assert_refused(rows, "AUTO")

    def test_uniform_scale_preserves_baseline_for_lowercase_and_dot(self):
        """整组统一等比缩放保持大小写比例，底部小数点随整组中线锚点缩放不飘到半腰。"""
        features = (
            _make_rect_char_lines(0.0, 0.0, 0.4, 0.5, "r50", tag="A")
            + [_SimFeature("P", (0.7, 0.0), "r50", broken=True, tag="dot")]
            + _make_rect_char_lines(1.0, 0.0, 0.3, 0.3, "r50", tag="a")
        )
        client = _SimGenesisClient(selected_source_features=features, broken_features=features)
        result = CharEditService(client).run(
            CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.1, direction="AUTO")
        )
        self.assertTrue(result.ok, result.message)
        ratio = 0.68 / 0.5
        a_pts = [p for f in client.layers["gto"] if f.tag == "A" for p in f.points()]
        lower_pts = [p for f in client.layers["gto"] if f.tag == "a" for p in f.points()]
        dot_pt = [f for f in client.layers["gto"] if f.tag == "dot"][0].coords
        a_ymin = min(p[1] for p in a_pts)
        lower_ymin = min(p[1] for p in lower_pts)
        lower_ymax = max(p[1] for p in lower_pts)
        self.assertAlmostEqual(max(p[1] for p in a_pts) - a_ymin + 0.12, 0.8, places=4)
        self.assertAlmostEqual(lower_ymax - lower_ymin, 0.3 * ratio, places=4)
        # 底部基线完全对齐：A 的底边、小写 a 的底边、小数点 y 坐标全在同一起始基线
        self.assertAlmostEqual(lower_ymin, a_ymin, places=4)
        self.assertAlmostEqual(dot_pt[1], a_ymin, places=4)

    def test_plan_char_groups_distinguishes_upright_and_rotated_vertical(self):
        upright = "\n".join(
            f.to_feature_line(i + 1)
            for i, f in enumerate(
                _make_rect_char_lines(0.0, 0.0, 0.3, 0.5, "r120")
                + _make_rect_char_lines(0.0, 0.8, 0.3, 0.5, "r120")
            )
        )
        rotated = "\n".join(
            f.to_feature_line(i + 1)
            for i, f in enumerate(
                _make_rect_char_lines(0.0, 0.0, 0.8, 0.4, "r120")
                + _make_rect_char_lines(0.0, 0.8, 0.8, 0.4, "r120")
            )
        )
        p_up = plan_char_groups(upright, direction="AUTO", dot_diameter=0.12)
        p_rot = plan_char_groups(rotated, direction="AUTO", dot_diameter=0.12)
        self.assertEqual((p_up[0].arrange_axis, p_up[0].rotate_to_align_deg), ("Y", 0.0))
        self.assertEqual((p_rot[0].arrange_axis, p_rot[0].rotate_to_align_deg), ("X", -90.0))

    def test_vertical_measurements_follow_ink_axis(self):
        for width, height, label, expected_height, expected_gap in (
            (0.3, 0.5, "正立竖排", 0.62, 0.18),
            (0.8, 0.4, "竖排", 0.92, 0.28),
        ):
            with self.subTest(label=label):
                features = [
                    feat for y in (0, 0.8) for feat in _make_rect_char_lines(0, y, width, height, "r120")
                ]
                info = CharEditService(_SimGenesisClient(selected_source_features=features)).inspect_selection()
                self.assertIn(label, info.orientation_label)
                self.assertEqual((info.char_count, info.height, info.spacing), (2, expected_height, expected_gap))


    def test_nested_stroke_and_thicker_target_dcode_do_not_split_or_collide(self):
        """复现 2S43076A0-S gbo：内嵌套笔画不把整行劈开，且 r130 密排字放大改 r210 不中间态粘连。"""
        # 3 个横排字，中心间距 0.177 mm（小于目标 r210 的 0.210 mm！），第 2 个字内部有不相连内笔画
        features = (
            _make_rect_char_lines(8.290, 17.990, 0.667, 1.0, "r130", tag="C1")
            + _make_rect_char_lines(9.134, 17.990, 1.047, 1.0, "r130", tag="C2")
            + [_SimFeature("L", (9.467, 18.228, 9.610, 18.990), "r130", broken=True, tag="C2")]
            + _make_rect_char_lines(10.425, 17.990, 0.856, 1.0, "r130", tag="C3")
        )
        client = _SimGenesisClient(selected_source_features=features, broken_features=features)
        result = CharEditService(client).run(
            CharEditRequest("job1", "edit", "gto", height=2.0, dot_diameter=0.21, spacing=0.21, direction="AUTO")
        )
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_chars, 3)
        self.assertTrue(all(f.symbol == "r210" for f in client.layers["gto"]))
        out_text = "\n".join(f.to_feature_line(i + 1) for i, f in enumerate(client.layers["gto"]))
        boxes = _char_boxes_from_features(out_text, direction="X", dot_diameter=0.21)
        self.assertEqual(len(boxes), 3)
        for box in boxes:
            self.assertAlmostEqual(box.ink_height, 2.0, places=4)
        self.assertAlmostEqual(boxes[1].ink_xmin - boxes[0].ink_xmax, 0.21, places=4)
        self.assertAlmostEqual(boxes[2].ink_xmin - boxes[1].ink_xmax, 0.21, places=4)


if __name__ == "__main__":
    unittest.main()
