"""字符编辑（char_edit）后端纯函数与全链路几何仿真单元测试。"""

from __future__ import annotations

import copy
import hashlib
import unittest
from itertools import combinations
from typing import List
from unittest.mock import patch

from xytd_cam.modules import char_geometry
from xytd_cam.modules.char_edit import CharEditService
from xytd_cam.modules.char_geometry import (
    _parse_feature_geoms,
    _char_boxes_from_features,
    dot_symbol,
    scale_for_char,
    validate_params,
)
from xytd_cam.contracts import CharEditRequest

if __package__:
    from .char_edit_fake import _make_rect_char_lines, _SimFeature, _SimGenesisClient
else:
    from char_edit_fake import _make_rect_char_lines, _SimFeature, _SimGenesisClient


class CharSelectionTests(unittest.TestCase):
    def test_empty_and_no_work_layer_skip_features(self):
        for work in ("gto", ""):
            with self.subTest(work=work):
                client = _SimGenesisClient(work_layer=work, selected_source_features=[])
                service = CharEditService(client)
                info = service.inspect_selection()
                self.assertEqual((info.status, info.selection_token, info.selected_count), ("empty", f"{work}:0", 0))
                self.assertFalse(service.inspect_selection(last_token=info.selection_token).changed)
                self.assertFalse(any(cmd == "do_info_text" for cmd, _ in client.calls))

    def test_readonly_content_token_and_same_count_reselection(self):
        features = [_SimFeature("L", (x, 0, x, 0.68), "r120") for x in (0, 0.22, 0.50)]
        client = _SimGenesisClient(selected_source_features=features)
        service = CharEditService(client)
        info = service.inspect_selection("job1", "edit")
        raw = "\n".join(f.to_feature_line(i) for i, f in enumerate(features, 1))
        self.assertEqual(info.selection_token, "gto:3:" + hashlib.sha1(raw.encode()).hexdigest()[:8])
        self.assertEqual((info.status, info.source_kind, info.char_count, info.group_count), ("ok", "strokes", 3, 1))
        self.assertEqual((info.height, info.dot_diameter, info.spacing), (0.8, 0.12, 0.13))
        self.assertIn("横排", info.orientation_label)
        same = service.inspect_selection(last_token=info.selection_token)
        self.assertFalse(same.changed)
        self.assertEqual((same.selection_token, same.selected_count), (info.selection_token, 3))
        self.assertIsNone(same.height)
        client.layers["gto"][2].coords = (0.44, 0, 0.44, 0.68)
        other = service.inspect_selection(last_token=info.selection_token)
        self.assertTrue(other.changed)
        self.assertNotEqual(other.selection_token, info.selection_token)
        self.assertEqual(other.spacing, 0.1)
        allowed = {"get_active_context", "get_work_layer", "get_select_count", "do_info_text"}
        self.assertFalse({cmd for cmd, _ in client.calls} - allowed)
        self.assertEqual(client._selected, [("gto", i) for i in range(3)])
        for cmd, params in client.calls:
            if cmd == "do_info_text":
                self.assertEqual(params, {"args": "-t layer -e job1/edit/gto -d FEATURES -o select", "units": "mm"})

    def test_each_symbol_contributes_its_own_ink_radius(self):
        features = [
            _SimFeature("L", (0, 0, 0, 0.68), "s120"),
            _SimFeature("L", (0.24, 0, 0.24, 0.68), "r160"),
            _SimFeature("L", (0.48, 0, 0.48, 0.68), "r120"),
        ]
        info = CharEditService(_SimGenesisClient(selected_source_features=features)).inspect_selection()
        self.assertEqual((info.height, info.dot_diameter, info.spacing), (0.84, 0.12, 0.1))
        self.assertIn("多种", info.message)
        tie = CharEditService(_SimGenesisClient(selected_source_features=features[:2])).inspect_selection()
        self.assertEqual(tie.dot_diameter, 0.14)

    def test_single_pad_and_decimal_symbol(self):
        client = _SimGenesisClient(selected_source_features=[_SimFeature("P", (0, 0), "r120.8")])
        info = CharEditService(client).inspect_selection()
        self.assertEqual((info.char_count, info.height, info.dot_diameter, info.spacing), (1, 0.121, 0.121, None))
        self.assertIn("单字", info.message)

    def test_arc_includes_curve_extremum_and_symbol(self):
        arcs = [_SimFeature("A", (x - 1, 0, x + 1, 0, x, 0), "r120") for x in (0, 2.32)]
        info = CharEditService(_SimGenesisClient(selected_source_features=arcs)).inspect_selection()
        self.assertEqual((info.height, info.dot_diameter, info.spacing), (1.12, 0.12, 0.2))

    def test_native_text_inspects_size_factor_and_angle_without_breaking(self):
        feat = _SimFeature("T", (1, 2), "standard", text=" AB12 ", text_angle=45, x_size=0.4, y_size=0.8038, w_factor=0.4)
        client = _SimGenesisClient(selected_source_features=[feat])
        info = CharEditService(client).inspect_selection()
        self.assertEqual((info.status, info.source_kind, info.char_count), ("ok", "text", 4))
        self.assertEqual((info.height, info.dot_diameter, info.spacing), (0.804, 0.122, None))
        self.assertIn("45", info.orientation_label)
        self.assertIn("未打散", info.message)
        self.assertFalse(any(cmd == "sel_break" for cmd, _ in client.calls))

    def test_context_survives_inspection_failure(self):
        service = CharEditService(_SimGenesisClient())
        with patch.object(service, "inspect_selection", side_effect=EOFError("读取中断")):
            ctx = service.load_context()
        self.assertEqual((ctx.work_layer, ctx.selected_count, ctx.selection), ("gto", 1, None))


class CharEditPureFunctionTests(unittest.TestCase):
    def test_sparse_groups_keep_input_members_and_touching_tolerance_on_both_axes(self):
        for axis in ("X", "Y"):
            with self.subTest(axis=axis):
                # 第一对刚好接触，第二对超出容差。输入故意打乱，归属仍按原图元序号。
                coords = [0.13, 0.0, -1.0, -0.869999] + list(range(2, 102))
                text = "\n".join(f"#P {v} 0 r120 P 0 0 N" if axis == "X" else f"#P 0 {v} r120 P 0 0 N"
                                 for v in coords)
                with patch.object(char_geometry, "_geoms_connected", wraps=char_geometry._geoms_connected) as compare:
                    boxes = _char_boxes_from_features(text, direction=axis)
                self.assertEqual([box.members for box in boxes], [(2,), (3,), (0, 1)] +
                                 [(i,) for i in range(4, len(coords))])
                self.assertLess(compare.call_count, len(coords))

    def test_long_stroke_stays_active_across_intervening_features(self):
        text = "\n".join(["#L 10 0 -10 0 r100 P 0", "#P 9 0.02 r120 P 0 0 N"] +
                         [f"#P {x} 3 r120 P 0 0 N" for x in range(-8, 9)])
        boxes = _char_boxes_from_features(text)
        self.assertEqual(boxes[0].members, (0, 1))
        self.assertEqual(len(boxes), 18)

    def test_scan_axis_is_independent_of_layout_and_matches_exhaustive_grouping(self):
        column = "\n".join(f"#P 0 {k / 10} r100 P 0 0 N" for k in range(100))
        with patch.object(char_geometry, "_geoms_connected", wraps=char_geometry._geoms_connected) as compare:
            boxes = _char_boxes_from_features(column, "X")
        self.assertEqual(boxes[0].members, tuple(range(100)))
        self.assertLess(compare.call_count, 200)

        def exhaustive(intervals, gap):
            return combinations(range(len(intervals)), 2)

        text = "\n".join((
            "#P 0 0 r100 P 0 0 N", "#P 0.01 0.5 r100 P 0 0 N",
            "#P -1 0 r100 P 0 0 N", "#P -0.98999 0.5 r100 P 0 0 N",
            "#L 8 1 2 1 r100 P 0", "#P 5 1.04 r100 P 0 0 N",
            "#A 9 0 10 1 9 1 r100 P 0 N", "#L 10 1 10 2 r100 P 0",
            "#S P 0", "#OB 14 1 I", "#OS 15 1", "#OS 14 2", "#OS 14 1", "#OE", "#SE",
            "#P 14 1 r100 P 0 0 N", "#P 14 1 r100 P 0 0 N",
        ))
        for axis in ("X", "Y"):
            for diameter in (0.01, 0.12, 0.6):
                with self.subTest(axis=axis, diameter=diameter):
                    with patch.object(char_geometry, "_nearby_pairs", exhaustive):
                        expected = _char_boxes_from_features(text, axis, dot_diameter=diameter)
                    self.assertEqual(_char_boxes_from_features(text, axis, dot_diameter=diameter), expected)

    def test_dot_symbol_and_validation(self):
        self.assertEqual([dot_symbol(v) for v in (0.12, 0.1, 0.15)], ["r120", "r100", "r150"])
        for bad in (0, -0.1):
            with self.assertRaises(ValueError):
                dot_symbol(bad)
        for args in ((0.8, 0.12, 0.1, "AUTO"), (0.8, 0.12, 0.1, "X"), (0.8, 0.12, 0.0, "y"), (0.121, 0.12, 0.1, "X")):
            self.assertIsNone(validate_params(*args))
        self.assertIn("高度", validate_params(0, 0.12, 0.1, "X"))
        self.assertIn("D 码", validate_params(0.8, 0, 0.1, "X"))
        for height in (0.1, 0.12):
            self.assertEqual(validate_params(height, 0.12, 0.1, "X"), "字符 D 码必须小于字符高度。")
        self.assertIn("间距", validate_params(0.8, 0.12, -0.01, "X"))
        self.assertIn("方向", validate_params(0.8, 0.12, 0.1, "Z"))
        self.assertAlmostEqual(scale_for_char(0.8, 0.4), 2.0)
        self.assertIsNone(scale_for_char(0.8, 0.0))
        self.assertIsNone(scale_for_char(0.8, -1.0))
        self.assertAlmostEqual(scale_for_char(0.8, 0.4, ink_pad=0.12), 1.7)
        for pad in (0.8, 0.9, -0.1, float("nan"), float("inf")):
            self.assertIsNone(scale_for_char(0.8, 0.4, pad))

    def test_parse_features_strips_line_numbers_and_keeps_endpoints_and_arcs(self):
        """回归缺陷 2：剥离行首图元序号，完整抽取线段起终点、弧段极值与轮廓顶点。"""
        text = "\n".join([
            "### Layer features",
            "#12 #L 1.0 2.0 3.0 4.0 r120 P 0",
            "#25 L 5.0 6.0 7.0 8.0 r120 P 0",
            "#33 #P 9.0 10.0 r120 N 0",
            "#44 #A -1.0 0.0 1.0 0.0 0.0 0.0 r120 P 0 Y",  # 顺时针上半圆，顶极值 (0, 1)
            "#55 #S P 0",
            "#OB 10.0 20.0 I",
            "#OS 12.0 20.0",
            "#OS 12.0 22.0",
            "#OE",
            "#SE",
            "garbage line 99.0 88.0",
        ])
        pts = tuple(point for geom in _parse_feature_geoms(text) for point in geom.points)
        # 绝不能把 #12/#25/#33/#44 中的行号或 r120 中的 120 当坐标
        self.assertNotIn((12.0, 1.0), pts)
        self.assertNotIn((25.0, 5.0), pts)
        self.assertNotIn((33.0, 9.0), pts)
        # 必须包含线段的起点和终点
        self.assertIn((1.0, 2.0), pts)
        self.assertIn((3.0, 4.0), pts)
        self.assertIn((5.0, 6.0), pts)
        self.assertIn((7.0, 8.0), pts)
        # 必须包含弧段极值 (0, 1) 与轮廓顶点
        self.assertTrue(any(abs(x - 0.0) < 1e-6 and abs(y - 1.0) < 1e-6 for x, y in pts))
        self.assertIn((10.0, 20.0), pts)
        self.assertIn((12.0, 22.0), pts)
        # 验证上半圆弧包围盒高度为 1.0 而非 0.0
        arc_boxes = _char_boxes_from_features("#44 #A -1.0 0.0 1.0 0.0 0.0 0.0 r120 P 0 Y", direction="X")
        self.assertEqual(len(arc_boxes), 1)
        self.assertAlmostEqual(arc_boxes[0].height, 1.0, places=5)
        self.assertEqual(_parse_feature_geoms(""), ())

    def test_cluster_dense_pcb_silkscreen_x_and_y(self):
        """回归缺陷 3：0.8mm 高、0.2mm 字距的密排字符在 X/Y 方向均精确分离并有序。"""
        # X 方向：3 个 0.5x0.8 mm 字符，字距仅 0.2 mm（远小于旧版 1.0 mm 阈值）
        x_lines = (
            _make_rect_char_lines(0.0, 0.0, 0.5, 0.8)
            + _make_rect_char_lines(0.7, 0.0, 0.5, 0.8)
            + _make_rect_char_lines(1.4, 0.0, 0.5, 0.8)
        )
        x_text = "\n".join(f.to_feature_line(i + 1) for i, f in enumerate(x_lines))
        x_boxes = _char_boxes_from_features(x_text, direction="X", dot_diameter=0.12)
        self.assertEqual(len(x_boxes), 3)
        self.assertAlmostEqual(x_boxes[0].xmin, 0.0)
        self.assertAlmostEqual(x_boxes[1].xmin, 0.7)
        self.assertAlmostEqual(x_boxes[2].xmin, 1.4)
        for box in x_boxes:
            self.assertAlmostEqual(box.height, 0.8)
            self.assertAlmostEqual(box.width, 0.5)

        # Y 方向竖排：3 个 0.5x0.8 mm 字符，字距 0.2 mm
        y_lines = (
            _make_rect_char_lines(0.0, 2.0, 0.5, 0.8)
            + _make_rect_char_lines(0.0, 0.0, 0.5, 0.8)
            + _make_rect_char_lines(0.0, 1.0, 0.5, 0.8)
        )
        y_text = "\n".join(f.to_feature_line(i + 1) for i, f in enumerate(y_lines))
        y_boxes = _char_boxes_from_features(y_text, direction="Y", dot_diameter=0.12)
        self.assertEqual(len(y_boxes), 3)
        self.assertEqual([round(b.ymin, 3) for b in y_boxes], [0.0, 1.0, 2.0])

        # 分体字符 '=' 与右侧 0.2mm 间距的 '0'：'=' 两横投影重叠应合并为 1 字，右侧 '0' 保持独立
        split_text = "\n".join([
            "#1 #L 0.0 0.2 0.4 0.2 r120 P 0",
            "#2 #L 0.0 0.6 0.4 0.6 r120 P 0",
            "#3 #L 0.6 0.0 1.0 0.0 r120 P 0",
            "#4 #L 1.0 0.0 1.0 0.8 r120 P 0",
            "#5 #L 1.0 0.8 0.6 0.8 r120 P 0",
            "#6 #L 0.6 0.8 0.6 0.0 r120 P 0",
        ])
        split_boxes = _char_boxes_from_features(split_text, direction="X", dot_diameter=0.12)
        self.assertEqual(len(split_boxes), 2)
        self.assertAlmostEqual(split_boxes[0].xmax, 0.4)
        self.assertAlmostEqual(split_boxes[1].xmin, 0.6)


class CharEditServiceSafetyTests(unittest.TestCase):
    def test_allocate_three_names_from_one_fresh_matrix_per_batch(self):
        client = _SimGenesisClient()
        service = CharEditService(client)
        occupied = "xytd_cestg_01010101"
        client.layers[occupied.upper()] = []
        with patch.object(client, "list_layers", wraps=client.list_layers) as matrix, \
                patch("xytd_cam.modules.origin.common.os.urandom",
                      side_effect=[bytes([v]) * 4 for v in (1, 1, 2, 1, 1, 3, 2, 1)]):
            first = service._allocate_temp_layers("job1")
            self.assertEqual(first, ("xytd_cesrc_01010101", "xytd_cestg_02020202", "xytd_ceorg_01010101"))
            client.layers[first[0]] = []
            second = service._allocate_temp_layers("job1")
            self.assertEqual(second[0], "xytd_cesrc_03030303")
            self.assertEqual(matrix.call_count, 2)

    def test_allocation_query_failure_stops_before_creating_layers(self):
        client = _SimGenesisClient()
        before = copy.deepcopy(client.layers)
        with patch.object(client, "list_layers", side_effect=[client.list_layers("job1"), RuntimeError("矩阵断读")]):
            result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto"))
        self.assertFalse(result.ok)
        self.assertIn("矩阵断读", result.message)
        self.assertFalse(self._cmds(client, "create_layer"))
        self.assertEqual(client.layers, before)

    def test_exhausted_temp_name_retries_leave_existing_layer_untouched(self):
        name = "xytd_ceorg_01010101"
        client = _SimGenesisClient(layers=("gto", name))
        before = copy.deepcopy(client.layers)
        with patch("xytd_cam.modules.origin.common.os.urandom", return_value=b"\x01" * 4):
            result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto"))
        self.assertFalse(result.ok)
        self.assertIn("临时层名称", result.message)
        self.assertFalse(self._cmds(client, "create_layer"))
        self.assertEqual(client.layers, before)

    def test_mixed_shrink_and_enlarge_with_zero_spacing_preserves_background(self):
        # 整组统一等比缩放（以最高字符 1.2 缩放到表面高 0.8，中心高 0.68，ratio = 0.68 / 1.2）并保持 0 表面间距。
        background = _SimFeature("L", (0, 2, 5, 2), "r100", tag="frame")
        strokes = []
        for i, height in enumerate((0.4, 1.2, 0.8)):
            strokes.extend(_make_rect_char_lines(1 + 0.5 * i, 1, 0.3, height, tag=str(i)))
        client = _SimGenesisClient(broken_features=strokes, extra_unselected_features=[background])
        result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto", spacing=0.0, direction="X"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(client.layers["gto"][0], background)
        ratio = 0.68 / 1.2
        expected_heights = (0.4 * ratio, 1.2 * ratio, 0.8 * ratio)
        prev_right = 0.0
        for i, exp_h in enumerate(expected_heights):
            points = [p for f in client.layers["gto"] if f.tag == str(i) for p in f.points()]
            self.assertEqual(len(set(points)), 4)
            xs, ys = zip(*points)
            self.assertAlmostEqual(max(ys) - min(ys), exp_h, places=5)
            self.assertAlmostEqual(max(xs) - min(xs), 0.3 * ratio, places=5)
            if i:
                self.assertAlmostEqual(min(xs) - prev_right, 0.12, places=5)
                self.assertAlmostEqual((min(xs) - 0.06) - (prev_right + 0.06), 0.0, places=5)
            prev_right = max(xs)

    def test_dense_enlargement_preserves_every_stroke_and_gap(self):
        for direction in ("X", "Y"):
            for gap in (0.1, 0.2, 0.3):
                with self.subTest(direction=direction, gap=gap):
                    strokes = []
                    for i in range(3):
                        x = 1 + (0.3 + gap) * i if direction == "X" else 1
                        y = 1 + (0.4 + gap) * i if direction == "Y" else 1
                        strokes.extend(_make_rect_char_lines(x, y, 0.3, 0.4, tag=str(i)))
                    client = _SimGenesisClient(broken_features=strokes)
                    result = CharEditService(client).run(
                        CharEditRequest("job1", "edit", "gto", height=0.8, spacing=0.1, direction=direction)
                    )
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual(result.processed_chars, 3)
                    for i in range(3):
                        left = 0.895 + (0.73 * i if direction == "X" else 0)
                        bottom = 0.86 + (0.9 * i if direction == "Y" else 0)
                        expected = _make_rect_char_lines(left, bottom, 0.51, 0.68)
                        actual = [f for f in client.layers["gto"] if f.tag == str(i)]
                        self.assertEqual(len(actual), 4)
                        for old, new in zip(expected, actual):
                            for a, b in zip(old.coords, new.coords):
                                self.assertAlmostEqual(a, b, places=5)

    def test_unconfirmed_replacement_keeps_original_and_identifies_backup(self):
        for fault in ("delete_reply", "copy_error", "empty_copy", "wrong_geometry"):
            class Broken(_SimGenesisClient):
                def com(self, command, **params):
                    if command == "sel_delete" and fault == "delete_reply":
                        super().com(command, **params)
                        raise RuntimeError("删除回执丢失")
                    if command == "sel_copy_other" and params["target_layer"] == "gto":
                        if fault == "copy_error":
                            return "1", "写回失败"
                        if fault == "empty_copy":
                            return "0", ""
                        super().com(command, **params)
                        self.layers["gto"][-1].coords = (5, 5, 6, 6)
                        return "0", ""
                    return super().com(command, **params)

            with self.subTest(fault=fault):
                client = Broken()
                result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto"))
                self.assertFalse(result.ok)
                backups = [name for name in client.layers if name.startswith("xytd_ce")]
                self.assertEqual(len(backups), 1)
                self.assertTrue(backups[0].startswith("xytd_ceorg_"))
                self.assertEqual([f.tag for f in client.layers[backups[0]]], ["orig_text"])
                self.assertIn(backups[0], result.message)
                self.assertIn("不要重复执行", result.message)

    def test_wrong_cover_selection_or_silent_processing_failure_stops_before_delete(self):
        for fault in ("extra", "wrong", "move", "scale", "backup", "affected", "editor"):
            class Broken(_SimGenesisClient):
                def com(self, command, **params):
                    if (fault, command) in (("move", "sel_move"), ("scale", "sel_transform")):
                        return "0", ""
                    answer = super().com(command, **params)
                    if command == "sel_ref_feat":
                        if fault == "extra":
                            self._selected.append(("gto", 1))
                        elif fault == "wrong":
                            self._selected = [("gto", 1)]
                        elif fault == "affected":
                            self.affected.append("gbo")
                        elif fault == "editor":
                            self.active_step = "pnl"
                    if fault == "backup" and command == "sel_copy_other" and params["target_layer"].startswith("xytd_ceorg"):
                        self.layers[params["target_layer"]][0].coords = (8, 8)
                    return answer

            with self.subTest(fault=fault):
                client = Broken(extra_unselected_features=[_SimFeature("T", (5, 5), "standard", tag="other")])
                original = copy.deepcopy(client.layers["gto"])
                result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto"))
                self.assertFalse(result.ok)
                self.assertEqual(self._cmds(client, "sel_delete"), [])
                self.assertEqual(client.layers["gto"], original)
                if fault == "editor":
                    self.assertEqual(self._cmds(client, "delete_layers_quietly"), [])

    def _cmds(self, client: _SimGenesisClient, name: str) -> List[dict]:
        return [params for cmd, params in client.calls if cmd == name]

    def test_load_context_reads_step_work_layer_and_selection(self):
        client = _SimGenesisClient(work_layer="gto")
        ctx = CharEditService(client).load_context()
        self.assertEqual((ctx.job, ctx.step, ctx.work_layer, ctx.selected_count), ("job1", "edit", "gto", 1))
        self.assertIn("edit", ctx.steps)
        self.assertEqual((ctx.selection.status, ctx.selection.source_kind), ("ok", "text"))

    def test_dynamic_work_layer_prevents_cross_layer_corruption(self):
        """回归缺陷 1：连续框选期间用户切换到 gbo，必须按实时工作层 gbo 处理并回传，绝不串改旧 gto。"""
        unselected_silk = [_SimFeature("L", (10.0, 10.0, 12.0, 10.0), "r100", tag="frame")]
        client = _SimGenesisClient(work_layer="gbo", extra_unselected_features=unselected_silk)
        # gto 放一份图元，验证绝不被误动
        client.layers["gto"] = [_SimFeature("T", (5.0, 5.0), "standard", tag="gto_keep")]

        # 请求里携带的是打开窗体时的旧 work_layer="gto"
        req = CharEditRequest("job1", "edit", work_layer="gto", height=0.8, dot_diameter=0.12, spacing=0.15, direction="X")
        result = CharEditService(client).run(req)

        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.work_layer, "gbo")
        # 旧层 gto 毫发无损
        self.assertEqual(len(client.layers["gto"]), 1)
        self.assertEqual(client.layers["gto"][0].tag, "gto_keep")
        # gbo 保留未选中的 silk 框线，且写入了重建后的圆点字
        self.assertTrue(any(f.tag == "frame" for f in client.layers["gbo"]))
        self.assertFalse(any(f.tag == "orig_text" for f in client.layers["gbo"]))

    def test_rejects_switched_job_or_step_and_empty_live_work_layer(self):
        """活动工单/Step 切换或实时工作层为空时必须拒绝执行。"""
        client = _SimGenesisClient(job="job_other", step="edit", work_layer="gto")
        res_switched = CharEditService(client).run(CharEditRequest("job1", "edit", "gto"))
        self.assertFalse(res_switched.ok)
        self.assertIn("已切换", res_switched.message)

        client_empty = _SimGenesisClient(work_layer="")
        res_empty = CharEditService(client_empty).run(CharEditRequest("job1", "edit", "gto"))
        self.assertFalse(res_empty.ok)
        self.assertIn("活动工作层", res_empty.message)

    def test_no_double_overlay_no_dead_unit_layer_and_preserves_selection(self):
        """回归缺陷 4 & 6：首次复制前不清空选区、不将未打散原字拷入 stage、无死 unit 临时层、使用唯一临时名。"""
        client = _SimGenesisClient(work_layer="gto")
        result = CharEditService(client).run(
            CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.1, direction="X")
        )
        self.assertTrue(result.ok, result.message)

        created = [p["layer"] for p in self._cmds(client, "create_layer")]
        self.assertEqual(len(created), 3, "仅应创建 src / stage / orig 三个临时层，无 unit 死层")
        self.assertTrue(all(name.startswith("xytd_ce") for name in created))
        src, stage, orig = created

        # 首次 sel_copy_other 之前严禁 clear_layers / sel_clear_feat / affected_layer
        first_copy_idx = next(i for i, (c, _) in enumerate(client.calls) if c == "sel_copy_other")
        before_cmds = [c for c, _ in client.calls[:first_copy_idx]]
        self.assertNotIn("clear_layers", before_cmds)
        self.assertNotIn("sel_clear_feat", before_cmds)
        self.assertNotIn("affected_layer", before_cmds)
        self.assertEqual(client.calls[first_copy_idx][1]["target_layer"], src)

        # stage 仅收到唯一一次来自打散换圆点后的复制（绝不先拷未打散原字）
        copies_to_stage = [p for p in self._cmds(client, "sel_copy_other") if p["target_layer"] == stage]
        self.assertEqual(len(copies_to_stage), 1)
        stage_copy_idx = next(
            i for i, (c, p) in enumerate(client.calls)
            if c == "sel_copy_other" and p.get("target_layer") == stage
        )
        change_sym_idx = next(i for i, (c, _) in enumerate(client.calls) if c == "sel_change_sym")
        self.assertGreater(stage_copy_idx, change_sym_idx, "stage 只能在打散并换圆点后接收图元")

        # 最终写回工作层的图元全为 r120 线段，没有任何未打散原字残留
        self.assertEqual(len(client.layers["gto"]), 12)
        self.assertTrue(all(f.kind == "L" and f.symbol == "r120" for f in client.layers["gto"]))
        for temp in created:
            self.assertNotIn(temp, client.layers)

    def test_per_char_scale_and_rearrange_x_exact_geometry(self):
        """回归缺陷 5（X 方向）：逐字符清选缩放不累加、逐字符精准单次位移重排，验证最终几何尺寸与间距。"""
        # 3 个字符，原高度不同（0.4, 0.5, 0.4），宽度 0.3，原间距 0.25/0.35
        broken = (
            _make_rect_char_lines(1.0, 1.0, 0.3, 0.4, "r50", tag="C1")
            + _make_rect_char_lines(1.55, 1.0, 0.3, 0.5, "r50", tag="C2")
            + _make_rect_char_lines(2.2, 1.0, 0.3, 0.4, "r50", tag="C3")
        )
        client = _SimGenesisClient(work_layer="gto", broken_features=broken)
        target_h = 0.8
        target_spacing = 0.2
        result = CharEditService(client).run(
            CharEditRequest("job1", "edit", "gto", height=target_h, dot_diameter=0.12, spacing=target_spacing, direction="X")
        )
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_chars, 3)

        scale_indices = [i for i, (c, p) in enumerate(client.calls) if c == "sel_transform" and p.get("oper") == "scale"]
        self.assertEqual(len(scale_indices), 3)
        for idx in scale_indices:
            window_cmds = [c for c, _ in client.calls[max(0, idx - 8):idx]]
            self.assertIn("sel_clear_feat", window_cmds)
            self.assertIn("get_select_count", window_cmds)

        out_text = "\n".join(f.to_feature_line(i + 1) for i, f in enumerate(client.layers["gto"]))
        out_boxes = _char_boxes_from_features(out_text, direction="X", dot_diameter=0.12)
        self.assertEqual(len(out_boxes), 3)
        # 整组按最高字符（原高 0.5）统一缩放到表面高 0.8（中心高 0.68），保持相对比例
        ratio = (target_h - 0.12) / 0.5
        self.assertAlmostEqual(out_boxes[0].height, 0.4 * ratio, places=4)
        self.assertAlmostEqual(out_boxes[1].ink_height, target_h, places=4, msg="基准字符表面高度应严格等于目标字高")
        self.assertAlmostEqual(out_boxes[2].height, 0.4 * ratio, places=4)
        self.assertAlmostEqual(out_boxes[1].ink_xmin - out_boxes[0].ink_xmax, target_spacing, places=4)
        self.assertAlmostEqual(out_boxes[2].ink_xmin - out_boxes[1].ink_xmax, target_spacing, places=4)

        # 重排 sel_move 仅对单字符操作，绝不整组全选（area_type="none"）
        area_ends = self._cmds(client, "filter_area_end")
        self.assertTrue(all(p.get("area_type") == "rectangle" for p in area_ends))

    def test_per_char_scale_and_rearrange_y_exact_geometry(self):
        """回归缺陷 5（Y 方向）：竖排 3 字符逐字缩放与沿 Y 精确重排，支持缩小/放大间距。"""
        broken = (
            _make_rect_char_lines(2.0, 0.0, 0.3, 0.4, "r50", tag="Y1")
            + _make_rect_char_lines(2.0, 1.5, 0.3, 0.4, "r50", tag="Y2")
            + _make_rect_char_lines(2.0, 3.2, 0.3, 0.4, "r50", tag="Y3")
        )
        client = _SimGenesisClient(work_layer="gto", broken_features=broken)
        result = CharEditService(client).run(
            CharEditRequest("job1", "edit", "gto", height=0.8, dot_diameter=0.12, spacing=0.25, direction="Y")
        )
        self.assertTrue(result.ok, result.message)
        moves = self._cmds(client, "sel_move")
        self.assertEqual(len(moves), 2)
        self.assertTrue(all(p.get("dx") == 0 for p in moves))

        out_text = "\n".join(f.to_feature_line(i + 1) for i, f in enumerate(client.layers["gto"]))
        out_boxes = _char_boxes_from_features(out_text, direction="Y", dot_diameter=0.12)
        self.assertEqual(len(out_boxes), 3)
        for box in out_boxes:
            self.assertAlmostEqual(box.height, 0.68, places=4)
            self.assertAlmostEqual(box.ink_height, 0.8, places=4)
        self.assertAlmostEqual(out_boxes[1].ink_ymin - out_boxes[0].ink_ymax, 0.25, places=4)
        self.assertAlmostEqual(out_boxes[2].ink_ymin - out_boxes[1].ink_ymax, 0.25, places=4)

    def test_delete_uses_cover_mode_and_aborts_on_zero_match(self):
        """回归缺陷 6：删除原文字必须使用 mode='cover' 并在 sel_delete 前校验命中数 > 0。"""
        client = _SimGenesisClient(work_layer="gto")
        result = CharEditService(client).run(CharEditRequest("job1", "edit", "gto"))
        self.assertTrue(result.ok, result.message)
        ref_cmds = self._cmds(client, "sel_ref_feat")
        self.assertEqual(len(ref_cmds), 1)
        self.assertEqual(ref_cmds[0].get("mode"), "cover")

        # 若 cover 未匹配到任何原文字，必须中止删除与写回，保护原图元不丢失
        client_zero = _SimGenesisClient(work_layer="gto")
        client_zero.fail_ref_match = True
        res_zero = CharEditService(client_zero).run(CharEditRequest("job1", "edit", "gto"))
        self.assertFalse(res_zero.ok)
        self.assertIn("未精准匹配到原文字", res_zero.message)
        self.assertEqual(len(self._cmds(client_zero, "sel_delete")), 0)
        self.assertEqual(len(client_zero.layers["gto"]), 1)
        self.assertEqual(client_zero.layers["gto"][0].tag, "orig_text")

    def test_cleanup_failure_never_returns_ok_true(self):
        """回归缺陷 6：临时层或单位收尾清理失败时绝不能返回 ok=True。"""
        client_temp_fail = _SimGenesisClient(work_layer="gto")
        client_temp_fail.fail_delete_layers = True
        res1 = CharEditService(client_temp_fail).run(CharEditRequest("job1", "edit", "gto"))
        self.assertFalse(res1.ok)
        self.assertTrue(res1.cleanup_notes)
        self.assertIn("收尾清理未完成", res1.message)

        client_unit_fail = _SimGenesisClient(work_layer="gto")
        client_unit_fail.fail_metric_restore = True
        res2 = CharEditService(client_unit_fail).run(CharEditRequest("job1", "edit", "gto"))
        self.assertFalse(res2.ok)
        self.assertTrue(res2.cleanup_notes)
        self.assertIn("收尾清理未完成", res2.message)


if __name__ == "__main__":
    unittest.main()
