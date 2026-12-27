import unittest
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.stretch_edge import (
    BoxEdge, ClosedBox, RefSegment, StretchEdgeService,
    _clip_range, extract_closed_boxes, parse_odb_profile, parse_reference_features, parse_selected_lines,
    plan_stretch_boxes,
)
from xytd_cam.ui.contracts import LayerMeta, StretchEdgeContext, StretchEdgeRequest, StretchEdgeResult


def rect_lines(x0=0.0, y0=0.0, x1=10.0, y1=10.0):
    text = "\n".join((
        f"#L {x0} {y0} {x1} {y0} r100 P",
        f"#L {x1} {y0} {x1} {y1} r100 P",
        f"#L {x1} {y1} {x0} {y1} r100 P",
        f"#L {x0} {y1} {x0} {y0} r100 P",
    ))
    return text


def one_box():
    return extract_closed_boxes(parse_selected_lines(rect_lines()))[0]


class ParseTests(unittest.TestCase):
    def test_snap_across_grid_cells_preserves_edge_metadata(self):
        lines = parse_selected_lines("#L 0 0 10 0 r1 P\n#L 9.999 0 10 10 r2 N\n"
                                     "#L 0 10 10 10 r3 P\n#L 0 10 0 0 r4 N")
        for order in (lines, lines[::-1], lines[2:] + lines[:2]):
            with self.subTest(first=order[0].symbol):
                box, = extract_closed_boxes(order)
                self.assertEqual({e.side: (e.symbol, e.polarity) for e in box.edges}, {
                    "bottom": ("r1", "positive"), "right": ("r2", "negative"),
                    "top": ("r3", "positive"), "left": ("r4", "negative"),
                })
        with self.assertRaises(ValueError):
            extract_closed_boxes(lines + lines[:1])

    def test_profile_and_live_surface_closure(self):
        for direction in ("Y", "N"):
            with self.subTest(direction=direction):
                records = ["OB 1 0", "OC 0 1 0 0 " + direction, "OS 0 0"]
                disk = parse_odb_profile("UNITS=MM\n" + "\n".join(records))
                live = "\n".join("#" + row for row in records)
                self.assertEqual(parse_reference_features(live), disk[:-1])
                self.assertEqual(parse_reference_features(live + "\n#OE"), disk)

    def test_parse_selected_lines_basic_and_index_prefix(self):
        lines = parse_selected_lines(
            "#L 0 0 10 0 r100 P\n#3 #L 10 0 10 10 r200 N\n### comment\n\n"
        )
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0].polarity, "positive")
        self.assertEqual(lines[1].polarity, "negative")
        self.assertEqual(lines[1].symbol, "r200")

    def test_parse_selected_lines_rejects_non_line(self):
        with self.assertRaisesRegex(ValueError, "非线段"):
            parse_selected_lines("#P 0 0 r100 P 0 0")


class BoxTests(unittest.TestCase):
    def test_extract_closed_box_ccw_and_sides(self):
        box = one_box()
        self.assertEqual((box.xmin, box.ymin, box.xmax, box.ymax), (0.0, 0.0, 10.0, 10.0))
        sides = {e.side for e in box.edges}
        self.assertEqual(sides, {"top", "bottom", "left", "right"})

    def test_extract_rejects_zero_length(self):
        with self.assertRaisesRegex(ValueError, "零长度"):
            extract_closed_boxes(parse_selected_lines("#L 0 0 0 0 r100 P"))

    def test_extract_rejects_open_or_crossing(self):
        open_text = "\n".join(("#L 0 0 10 0 r100 P", "#L 10 0 10 10 r100 P", "#L 0 10 0 0 r100 P"))
        with self.assertRaisesRegex(ValueError, "未闭合或交叉"):
            extract_closed_boxes(parse_selected_lines(open_text))


class ProfileTests(unittest.TestCase):
    def test_parse_odb_profile_mm_and_inch(self):
        mm = parse_odb_profile("UNITS=MM\nOB 0 0\nOS 10 0\nOS 10 10\nOS 0 10\nOE\n")
        self.assertEqual(len(mm), 4)
        self.assertEqual(mm[0], RefSegment(0.0, 0.0, 10.0, 0.0, 0.0))
        inch = parse_odb_profile("UNITS=INCH\nOB 0 0\nOS 1 0\nOE\n")
        self.assertEqual(inch[0], RefSegment(0.0, 0.0, 25.4, 0.0, 0.0))

    def test_parse_reference_features_line_arc_pad(self):
        segs = parse_reference_features(
            "#L 0 0 10 0 r200 P 0\n#P 5 5 rect20x40 P 0 0 0\n"
        )
        self.assertTrue(any(s.radius == 0.1 for s in segs))  # r200 -> 0.1mm 半宽
        self.assertTrue(any(s.xs != s.xe or s.ys != s.ye for s in segs))  # 焊盘包围盒


class PlanTests(unittest.TestCase):
    def test_segmented_sides_move_shared_vertices_once_including_ring_seam(self):
        text = ("#L 5 10 0 10 r10 P\n#L 0 10 0 0 r20 P\n#L 0 0 10 0 r30 P\n"
                "#L 10 0 10 5 r40 P\n#L 10 5 10 10 r50 N\n#L 10 10 5 10 r60 P")
        lines = parse_selected_lines(text)
        for sequence in (lines, lines[::-1]):
            box, = extract_closed_boxes(sequence)
            for direction, target in (("out", 10.5), ("in", 9.5)):
                req = StretchEdgeRequest("job", "edit", "wl", mode="manual_edges", ref_type="none",
                                         edges=("top", "right"), direction=direction, offset_mm=0.5)
                plan = plan_stretch_boxes((box,), (), req)
                self.assertEqual((plan.modified_boxes, plan.moved_edges), (1, 4))
                expected = {(0, 0), (target, 0), (target, 5), (target, target), (5, target), (0, target)}
                self.assertEqual({(e.xs, e.ys) for e in plan.output_boxes[0]}, expected)
                for old, new in zip(box.edges, plan.output_boxes[0]):
                    self.assertEqual((old.symbol, old.polarity), (new.symbol, new.polarity))

    def test_auto_near_all_directions(self):
        box = one_box()
        req = StretchEdgeRequest("j", "s", "wl", mode="auto_near", ref_type="profile",
                                 direction="out", offset_mm=0.3, near_threshold_mm=1.0)
        for side, coord, pos, expected in (("left", "xs", -0.35, -0.65), ("right", "xs", 10.35, 10.65),
                                           ("bottom", "ys", -0.35, -0.65), ("top", "ys", 10.35, 10.65)):
            with self.subTest(side=side):
                ref = RefSegment(pos, -5, pos, 15, 0) if coord == "xs" else RefSegment(-5, pos, 15, pos, 0)
                plan = plan_stretch_boxes((box,), (ref,), req)
                self.assertEqual((plan.modified_boxes, plan.moved_edges), (1, 1))
                edge = next(e for e in plan.output_boxes[0] if e.side == side)
                for attr in (coord, coord[0] + "e"):
                    self.assertAlmostEqual(getattr(edge, attr), expected, places=4)

    def test_manual_edges_reaches_far_profile(self):
        box = one_box()
        refs = (RefSegment(-3.0, -5.0, -3.0, 15.0, 0.0),)
        req = StretchEdgeRequest("j", "s", "wl", mode="manual_edges", ref_type="profile",
                                 direction="out", offset_mm=0.3, edges=("left",))
        plan = plan_stretch_boxes((box,), refs, req)
        left = [e for e in plan.output_boxes[0] if e.side == "left"][0]
        self.assertAlmostEqual(min(left.xs, left.xe), -3.3, places=4)

    def test_ref_none_fixed_increment_and_guard(self):
        box = one_box()
        req = StretchEdgeRequest("j", "s", "wl", mode="manual_edges", ref_type="none",
                                 direction="out", offset_mm=0.5, edges=("left",))
        plan = plan_stretch_boxes((box,), (), req)
        left = [e for e in plan.output_boxes[0] if e.side == "left"][0]
        self.assertAlmostEqual(min(left.xs, left.xe), -0.5, places=4)
        # 内缩超宽防反转
        small = extract_closed_boxes(parse_selected_lines(rect_lines(0, 0, 1, 1)))[0]
        req_bad = StretchEdgeRequest("j", "s", "wl", mode="manual_edges", ref_type="none",
                                     direction="in", offset_mm=10.0, edges=("left", "right"))
        with self.assertRaisesRegex(ValueError, "反转或塌缩"):
            plan_stretch_boxes((small,), (), req_bad)

    def test_validate_request_errors(self):
        bad = [
            StretchEdgeRequest("j", "s", "wl", mode="bad"),
            StretchEdgeRequest("j", "s", "wl", mode="auto_near", ref_type="none"),
            StretchEdgeRequest("j", "s", "wl", mode="manual_edges", edges=()),
            StretchEdgeRequest("j", "s", "wl", ref_type="none", offset_mm=0.0),
        ]
        for req in bad:
            with self.subTest(req=req), self.assertRaises(ValueError):
                plan_stretch_boxes((), (), req)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.client = GenesisClient(Mock())
        self.client.get_active_context = Mock(return_value=("job", "edit"))
        self.service = StretchEdgeService(self.client)

    def test_profile_probe_requires_valid_selection(self):
        with (
            patch.object(self.client, "resolve_context", return_value=("job", "edit")),
            patch.object(self.client, "list_steps", return_value=("edit",)),
            patch.object(self.client, "list_layers", return_value=()),
            patch.object(self.client, "open_step"),
            patch.object(self.client, "com", return_value=("0", "gtl")),
            patch.object(self.service, "_selection_text") as selection,
            patch.object(self.service, "_load_profile", return_value=((), "", "")) as probe,
        ):
            for text in ("", "#L 0 0 10 0 r100 P"):
                selection.return_value = text
                context = self.service.load_context()
                self.assertFalse(context.ready)
                self.assertTrue(context.error_message)
                probe.assert_not_called()
            selection.return_value = rect_lines()
            context = self.service.load_context()
            self.assertTrue(context.ready)
            self.assertFalse(context.profile_available)
            probe.assert_called_once_with("job", "edit")

    def test_load_context_no_work_layer(self):
        with patch.object(self.client, "resolve_context", return_value=("job", "edit")), \
             patch.object(self.client, "list_steps", return_value=("edit",)), \
             patch.object(self.client, "list_layers", return_value=()), \
             patch.object(self.client, "open_step"), \
             patch.object(self.client, "com", return_value=("0", "  ")), \
             patch.object(self.service, "_load_profile") as probe:
            context = self.service.load_context()
            probe.assert_not_called()
            self.assertFalse(context.ready)
            self.assertIn("工作层", context.error_message)

    def test_run_no_boxes_returns_without_write(self):
        req = StretchEdgeRequest("job", "edit", "wl")
        with patch.object(self.client, "open_step"), \
             patch.object(self.client, "do_info_text", return_value=""), \
             patch.object(self.client, "com") as com:
            result = self.service.run(req)
            self.assertFalse(result.ok)
            com.assert_not_called()


    def test_parse_odb_profile_defaults_inch(self):
        segs = parse_odb_profile("OB 0 0\nOS 0.98425 0.3937\nOE\n")
        self.assertAlmostEqual(segs[0].xe, 24.99995, places=4)
        self.assertAlmostEqual(segs[0].ye, 9.99998, places=4)
        segs_mm = parse_odb_profile("UNITS=MM\nOB 0 0\nOS 10 0\nOE\n")
        self.assertAlmostEqual(segs_mm[0].xe, 10.0, places=6)

    def test_parse_reference_features_metric_micron_pad(self):
        segs = parse_reference_features("#P 0 0 rect316.59x1141.58xr50.8 P 0 0 0\n")
        xs = [s.xs for s in segs] + [s.xe for s in segs]
        ys = [s.ys for s in segs] + [s.ye for s in segs]
        self.assertAlmostEqual(max(xs) - min(xs), 0.31659, places=5)
        self.assertAlmostEqual(max(ys) - min(ys), 1.14158, places=5)

    def test_clip_range_strict_and_skips_crossing(self):
        seg = RefSegment(0.0, -10.0, 10.0, 20.0, 0.0)
        rng = _clip_range(seg, "x", 0.0, 10.0)
        self.assertIsNotNone(rng)
        self.assertAlmostEqual(rng[0], 10.0 / 3, places=3)
        self.assertAlmostEqual(rng[1], 20.0 / 3, places=3)
        self.assertIsNone(_clip_range(RefSegment(-5.0, 5.0, 15.0, 5.0, 0.0), "x", 0.0, 10.0))
        self.assertIsNone(_clip_range(RefSegment(5.0, -5.0, 5.0, 15.0, 0.0), "y", 0.0, 10.0))

    def test_auto_near_idempotent_skips_horizontal_crossing(self):
        box_text = "\n".join((
            "#L -0.65 0 9.35 0 r100 P",
            "#L 9.35 0 9.35 10 r100 P",
            "#L 9.35 10 -0.65 10 r100 P",
            "#L -0.65 10 -0.65 0 r100 P",
        ))
        box = extract_closed_boxes(parse_selected_lines(box_text))[0]
        refs = (
            RefSegment(-0.35, -5.0, -0.35, 15.0, 0.0),
            RefSegment(-5.0, 9.7, 15.0, 9.7, 0.0),
        )
        req = StretchEdgeRequest("j", "s", "wl", mode="auto_near", ref_type="profile",
                                 direction="out", offset_mm=0.3, near_threshold_mm=1.0)
        plan = plan_stretch_boxes((box,), refs, req)
        self.assertEqual((plan.modified_boxes, plan.moved_edges), (0, 0))

    def test_load_context_open_line_preserves_context(self):
        with patch.object(self.client, "resolve_context", return_value=("job", "edit")), \
             patch.object(self.client, "list_steps", return_value=("edit",)), \
             patch.object(self.client, "list_layers", return_value=()), \
             patch.object(self.client, "open_step"), \
             patch.object(self.client, "com", return_value=("0", "wl")), \
             patch.object(self.client, "do_info_text", return_value="#L 0 0 10 0 r100 P\n"):
            context = self.service.load_context()
            self.assertFalse(context.ready)
            self.assertEqual((context.job, context.step, context.work_layer), ("job", "edit", "wl"))
            self.assertEqual(context.steps, ("edit",))
            self.assertIn("未闭合或交叉", context.error_message)

    def _run_mock(self, checked_side_effect=None):
        self.client.open_step = Mock()
        self.client.do_info_text = Mock(return_value=rect_lines())
        self.client.get_units = Mock(return_value="mm")
        self.work_layer = "wl"
        self.affected = ["reference", "wl"]
        self.selected_count = 4
        self.delete_state = None

        def reply(command, **params):
            if checked_side_effect is not None:
                checked_side_effect(command, **params)
            if command == "get_work_layer":
                return "0", self.work_layer
            if command == "get_affect_layer":
                return "0", " ".join(self.affected)
            if command == "get_select_count":
                return "0", str(self.selected_count)
            if command == "work_layer":
                self.work_layer = params["name"]
            if command == "affected_layer":
                if params["mode"] == "all":
                    self.affected.clear()
                else:
                    self.affected.append(params["name"])
            if command == "sel_delete":
                self.delete_state = (self.work_layer, tuple(self.affected), self.selected_count)
            if command in ("sel_clear_feat", "sel_delete"):
                self.selected_count = 0
            return "0", ""

        self.client.com = Mock(side_effect=reply)
        checked = Mock(wraps=self.client.checked_com)
        self.client.checked_com = checked
        return checked

    def test_unit_switch_ack_without_change_blocks_delete_and_redraw(self):
        checked = self._run_mock()
        self.client.get_units.return_value = "inch"
        result = self.service.run(StretchEdgeRequest(
            "job", "edit", "wl", mode="manual_edges", ref_type="none", edges=("left",), offset_mm=0.5,
        ))
        self.assertFalse(result.ok)
        self.assertIn("未切换到 mm", result.message)
        self.assertEqual(checked.call_args_list, [call("units", type="mm"), call("units", type="inch")])
        self.assertIsNone(self.delete_state)
        self.assertEqual(self.selected_count, 4)

    def test_run_preserves_preselection_and_restores_affected_layers_after_write(self):
        checked = self._run_mock()
        req = StretchEdgeRequest("job", "edit", "wl", mode="manual_edges", ref_type="none", edges=("left",), offset_mm=0.5)
        result = self.service.run(req)
        self.assertTrue(result.ok)
        self.assertEqual(self.delete_state, ("wl", ("wl",), 4))
        self.assertEqual((self.work_layer, self.affected), ("wl", ["reference", "wl"]))
        self.assertNotIn(call("sel_clear_feat"), checked.call_args_list)
        self.assertIn(call("cur_atr_reset"), checked.call_args_list)
        self.assertIn(call("affected_layer", affected="no", mode="all"), checked.call_args_list)

    def test_segmented_top_writes_a_flat_edge_at_ten_point_five(self):
        checked = self._run_mock()
        self.selected_count = 5
        self.client.do_info_text.return_value = rect_lines().replace(
            "#L 10.0 10.0 0.0 10.0 r100 P", "#L 10 10 5 10 r100 P\n#L 5 10 0 10 r90 N")
        req = StretchEdgeRequest("job", "edit", "wl", mode="manual_edges", ref_type="none",
                                 edges=("top",), direction="out", offset_mm=0.5)
        result = self.service.run(req)
        self.assertTrue(result.ok, result.message)
        writes = [c.kwargs for c in checked.call_args_list if c.args[0] == "add_line"]
        self.assertEqual(len(writes), 5)
        self.assertCountEqual([(w["xs"], w["xe"], w["ys"], w["ye"]) for w in writes if w["ys"] and w["ye"]],
                              [(10, 5, 10.5, 10.5), (5, 0, 10.5, 10.5)])

    def test_run_restores_editor_state_on_add_line_error(self):
        def side_effect(command, **params):
            if command == "add_line":
                raise RuntimeError("写入失败")
            return ""
        checked = self._run_mock(side_effect)
        req = StretchEdgeRequest("job", "edit", "wl", mode="manual_edges", ref_type="none", edges=("left",), offset_mm=0.5)
        result = self.service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("写入失败", result.message)
        self.assertEqual(self.delete_state, ("wl", ("wl",), 4))
        self.assertEqual((self.work_layer, self.affected), ("wl", ["reference", "wl"]))
        self.assertIn(call("cur_atr_reset"), checked.call_args_list)
        self.assertIn(call("affected_layer", affected="no", mode="all"), checked.call_args_list)


    def test_add_line_has_no_dcode_param(self):
        checked = self._run_mock()
        req = StretchEdgeRequest("job", "edit", "wl", mode="manual_edges", ref_type="none", edges=("left",), offset_mm=0.5)
        self.service.run(req)
        add_line_calls = [item for item in checked.call_args_list if item.args and item.args[0] == "add_line"]
        self.assertTrue(add_line_calls)
        for item in add_line_calls:
            self.assertNotIn("dcode", item.kwargs)
            self.assertEqual(set(item.kwargs.keys()), {"attributes", "xs", "ys", "xe", "ye", "symbol", "polarity"})

    def test_load_profile_live_profile_to_rout(self):
        feats = "\n".join(("#L 0 0 10 0 r200 P", "#A 10 0 20 0 15 0 r100 P 0 0 N"))
        rows = []

        def create(command, **params):
            self.assertEqual(command, "profile_to_rout")
            rows.append(LayerMeta(params["layer"], "board", "rout", "none"))
            return "0", ""

        def remove(layers):
            self.assertEqual(layers, (rows[0].name,))
            rows.clear()
            return []

        self.client.list_steps = Mock(return_value=("edit",))
        self.client.list_layers = Mock(side_effect=lambda *a, **kw: tuple(rows))
        self.client.do_info = Mock(side_effect=lambda *a, **kw: {
            "gROWname": [row.name for row in rows], "gROWpolarity": ["positive"], "gFEAT_HISTtotal": "2",
        })
        self.client.delete_layers_quietly = Mock(side_effect=remove)
        self.client.com = Mock(side_effect=create)
        self.client.do_info_text = Mock(return_value=feats)
        segments, source, warning = self.service._load_profile("job", "edit")
        self.assertEqual(source, "live_profile")
        self.assertEqual(warning, "")
        self.assertTrue(len(segments) > 0)
        self.assertTrue(all(s.radius == 0.0 for s in segments))
        self.client.delete_layers_quietly.assert_called()

    def test_load_profile_fallback_chain(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory(dir=".") as tmp:
            profile_root = Path(tmp)
            p = profile_root / "job" / "steps" / "edit" / "profile"
            p.parent.mkdir(parents=True)
            p.write_text("\n".join(("UNITS=MM", "OB 0 0", "OS 10 0", "OS 10 10", "OS 0 10", "OE")), encoding="utf-8")
            service = StretchEdgeService(self.client, profile_root=profile_root)
            self.client.list_steps = Mock(return_value=("edit",))
            self.client.list_layers = Mock(return_value=())
            self.client.com = Mock(return_value=("1", ""))
            self.client.delete_layers_quietly = Mock()
            segments, source, warning = service._load_profile("job", "edit")
            self.assertEqual(source, "disk_profile")
            p.write_bytes(b"")
            self.client.do_info = Mock(return_value={"gPROF_LIMITSxmin": "0", "gPROF_LIMITSymin": "0", "gPROF_LIMITSxmax": "10", "gPROF_LIMITSymax": "10"})
            segments, source, warning = service._load_profile("job", "edit")
            self.assertEqual(source, "prof_limits")
            self.assertIn("回退", warning)


if __name__ == "__main__":
    unittest.main()
