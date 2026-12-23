"""字符编辑任意角度、竖排朝向、多组混选、surface 实体与整组等比缩放回归测试。"""

from __future__ import annotations

import math
import unittest

from xytd_cam.modules.char_boxes import _char_boxes_from_features
from xytd_cam.modules.char_edit import CharEditService
from xytd_cam.modules.char_features import _parse_text_metas, rotate_coords_cw
from xytd_cam.modules.char_groups import plan_char_groups
from xytd_cam.ui.contracts import CharEditRequest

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
        res2 = CharEditService(client2).run(
            CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.1, direction="AUTO")
        )
        self.assertTrue(res2.ok, res2.message)
        self.assertTrue(any(f.kind == "S" and f.symbol == "" for f in client2.layers["gto"]))
        self.assertTrue(all(f.symbol == "r120" for f in client2.layers["gto"] if f.kind == "L"))

    def test_single_selection_splits_two_different_angle_groups(self):
        """单次框选同时含两组不同角度文字（0° 横排 + 45° 斜排），自动拆组各自处理。"""
        group_horiz = (
            _make_rect_char_lines(0.0, 0.0, 0.5, 1.0, "r50", tag="H1")
            + _make_rect_char_lines(0.9, 0.0, 0.5, 1.0, "r50", tag="H2")
        )
        raw_slant = (
            _make_rect_char_lines(5.0, 4.0, 0.5, 1.0, "r50", tag="S1")
            + _make_rect_char_lines(5.9, 4.0, 0.5, 1.0, "r50", tag="S2")
        )
        group_slant = _rotate_features(raw_slant, 5.7, 4.5, 45.0)
        combined = group_horiz + group_slant

        client = _SimGenesisClient(selected_source_features=combined, broken_features=combined)
        result = CharEditService(client).run(
            CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.15, direction="AUTO")
        )
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_chars, 4)

        h_feats = [f for f in client.layers["gto"] if f.tag in ("H1", "H2")]
        s_feats = [f for f in client.layers["gto"] if f.tag in ("S1", "S2")]
        h_boxes = _char_boxes_from_features(
            "\n".join(f.to_feature_line(i + 1) for i, f in enumerate(h_feats)),
            direction="X", dot_diameter=0.12,
        )
        self.assertAlmostEqual(h_boxes[0].ink_height, 0.8, places=4)
        self.assertAlmostEqual(h_boxes[1].ink_xmin - h_boxes[0].ink_xmax, 0.15, places=4)

        s_back = _rotate_features(s_feats, 5.7, 4.5, -45.0)
        s_boxes = _char_boxes_from_features(
            "\n".join(f.to_feature_line(i + 1) for i, f in enumerate(s_back)),
            direction="X", dot_diameter=0.12,
        )
        self.assertAlmostEqual(s_boxes[0].ink_height, 0.8, places=3)
        self.assertAlmostEqual(s_boxes[1].ink_xmin - s_boxes[0].ink_xmax, 0.15, places=3)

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
