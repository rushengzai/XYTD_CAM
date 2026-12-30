"""Drawing preview cases."""

import os
import sys
from dataclasses import replace
from unittest.mock import call, Mock, patch
from xytd_cam.modules.makedwg.layout import build_reference_frame_segments, compute_frame_placement
from xytd_cam.modules.makedwg import build_adaptive_layout_plan, build_layout_preview, MakeDwgService
from xytd_cam.modules.makedwg.drawing import _preview_outline
from xytd_cam.contracts import LayerMeta, MakeDwgFrameConfig, MakeDwgRequest, MakeDwgResult, TOOL_SPECS

if __package__:
    from .drawing_fake import bounds
else:
    from drawing_fake import bounds


class _DrawingPreviewCases:
    def test_context_contract_order_and_matrix_defaults(self):
        self.assertIs(TOOL_SPECS["makedwg"].service, type(self.service))
        context = self.service.load_context()
        self.assertEqual((context.job, context.step), ("JobX", "edit"))
        self.assertEqual(context.steps, ("edit", "set"))
        self.assertEqual([layer.name for layer in context.layers],
                         ["a", "b", "mask", "pi-b", "c", "d", "e", "gko"])
        self.assertEqual(self.cam.calls[0], ("delete_unused_sym", {"job": "JobX"}))
        self.assertEqual(self.cam.params("info"), [
            ("-t matrix -e JobX/matrix -d ROW -p name+context+layer_type+side", "mm"),
        ])
        del self.cam.matrix["gROWcontext"]
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("Test", "Edit")
        with patch.dict(os.environ, {"job": "Test", "step": "Edit"}, clear=True):
            context = MakeDwgService(self.cam).load_context()
            self.assertEqual((context.job, context.step), ("Test", "Edit"))
            self.assertEqual(context.layers[1].context, "misc")
        self.cam.get_active_context.assert_called_once_with(live=True)

    def test_no_environment(self):
        for env in ({}, {"JOB": "job"}, {"STEP": "edit"}, {"JOB": " ", "STEP": "edit"}):
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                with self.assertRaisesRegex(RuntimeError, "未检测到当前打开的编辑器窗口"):
                    MakeDwgService(self.cam).load_context()
        self.assertFalse(self.cam.calls)
        self.assertEqual(self.cam.get_active_context.call_count, 4)

    def test_missing_environment_loads_active_context(self):
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("1s42843a0", "edit")
        with patch.dict(os.environ, {}, clear=True):
            context = MakeDwgService(self.cam).load_context()
        self.assertEqual((context.job, context.step), ("1s42843a0", "edit"))
        self.assertEqual(self.cam.get_active_context.call_args_list, [call(), call(live=True)])
        self.assertEqual(self.cam.calls[0], ("delete_unused_sym", {"job": "1s42843a0"}))

    def test_explicit_context_takes_precedence_and_empty_values_fail(self):
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("ExplicitJob", "EnvStep")
        with patch.dict(os.environ, {"STEP": " EnvStep "}, clear=True):
            context = MakeDwgService(self.cam, job="ExplicitJob").load_context()
        self.assertEqual((context.job, context.step), ("ExplicitJob", "EnvStep"))
        with patch.dict(os.environ, {}, clear=True):
            for kwargs in ({"job": ""}, {"step": " "}):
                with self.subTest(kwargs=kwargs):
                    with self.assertRaisesRegex(RuntimeError, "未检测到 Genesis 环境变量 JOB/STEP"):
                        MakeDwgService(self.cam, **kwargs).load_context()
        self.cam.get_active_context.assert_called_once_with(live=True)

    def test_no_gko(self):
        self.cam.special_layers.clear()
        with self.assertRaisesRegex(RuntimeError, "当前 STEP 缺少外形层 gko"):
            self.service.load_context()
        self.assertEqual(len(self.cam.calls), 2)

    def test_dynamic_drawing_load_checks_live_before_symbol_cleanup(self):
        for variant in ("dwg", "smt"):
            for live in (("Other", "edit"), ("JobX", "orig"), ("JobX", ""), RuntimeError("编辑页不可用")):
                with self.subTest(variant=variant, live=live), patch.dict(os.environ, {}, clear=True):
                    active = self.cam.get_active_context
                    active.reset_mock()
                    active.side_effect = [("JobX", "edit"), live]
                    message = "编辑页不可用" if isinstance(live, RuntimeError) else "未清理符号"
                    with self.assertRaisesRegex(RuntimeError, message):
                        MakeDwgService(self.cam, frame_variant=variant).load_context()
                    self.assertEqual(active.call_args_list, [call(), call(live=True)])
                    self.assertFalse(self.cam.calls)

    def test_partial_or_environment_context_cannot_bypass_live_guard(self):
        with patch.dict(os.environ, {"JOB": "JobX", "STEP": "edit"}, clear=True):
            active = self.cam.get_active_context
            active.side_effect = None
            active.return_value = ("JobX", "orig")
            for kwargs in ({}, {"job": "JobX"}, {"step": "edit"}):
                with self.subTest(kwargs=kwargs), self.assertRaisesRegex(RuntimeError, "未清理符号"):
                    MakeDwgService(self.cam, **kwargs).load_context()
            self.assertFalse(self.cam.calls)
            self.assertEqual(active.call_args_list, [call(live=True)] * 3)
            active.return_value = ("jobx", "EDIT")
            context = MakeDwgService(self.cam, frame_variant="smt").load_context()
            self.assertEqual((context.job, context.step), ("JobX", "edit"))
            self.assertEqual(self.cam.params("delete_unused_sym"), [{"job": "JobX"}])

    def test_runner_checks_independent_page_even_when_both_script_reads_agree(self):
        with patch.dict(os.environ, {"JOB": "JobX", "STEP": "edit"}, clear=True):
            self.cam.get_active_context.side_effect = None
            self.cam.get_active_context.return_value = ("JobX", "edit")
            for variant in ("dwg", "smt"):
                service = MakeDwgService(self.cam, frame_variant=variant)
                for page in (("Other", "edit"), ("JobX", "orig"), ("JobX", ""), ()):
                    for keys in ((), (("jobx", "edit"),)):
                        with self.subTest(variant=variant, page=page, keys=keys):
                            with self.assertRaisesRegex(RuntimeError, "未清理符号"):
                                service.load_context(expected_editor=page, resume_keys=keys)
                            self.assertFalse(self.cam.calls)
            result = service.load_context(expected_editor=("jobx", "EDIT"))
            self.assertEqual(result.step, "edit")
            self.assertEqual(self.cam.params("delete_unused_sym"), [{"job": "JobX"}])

    def test_load_context_fills_steps_and_falls_back_on_list_error(self):
        context = self.service.load_context()
        self.assertEqual(context.steps, ("edit", "set"))
        self.cam.list_steps_error = RuntimeError("boom")
        context = self.service.load_context()
        self.assertEqual(context.steps, ("edit",))

    def test_no_selection(self):
        self.assertEqual(self.generate(), MakeDwgResult(False, message="未选择任何图层。"))
        self.assertFalse(self.cam.calls)

    def test_set_group_follows_open_entity(self):
        self.cam.errors["open_entity", None] = ("0", "  17  ")
        self.assertTrue(self.generate("a").ok)
        self.assertEqual([name for name, _ in self.cam.calls[:4]], [
            "info", "open_entity", "AUX set_group", "get_units",
        ])
        self.assertEqual(self.cam.params("AUX set_group"), [{"group": "17"}])

    def test_blank_group_skips_aux(self):
        self.cam.errors["open_entity", None] = ("0", "  ")
        self.assertTrue(self.generate("a").ok)
        self.assertFalse(self.cam.params("AUX set_group"))

    def test_group_selection_failure_leaves_layers_untouched(self):
        self.cam.errors["open_entity", None] = ("0", "17")
        self.cam.errors["AUX set_group", None] = ("12", "invalid group")
        with self.assertLogs("xytd_cam.modules.makedwg", "ERROR"):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "AUX set_group.*12.*invalid group")
        self.assertEqual([name for name, _ in self.cam.calls], ["info", "open_entity", "AUX set_group"])

    def test_custom_gaps_and_max_cols_keep_exact_offsets_without_auto_stretch(self):
        layers = [LayerMeta(name) for name in ("gko", "gbs", "ct", "cb", "gtl", "drl", "gbl", "gts")]
        plan = build_adaptive_layout_plan(layers, 100, 55, col_gap_mm=10, row_gap_mm=20, max_cols=4)
        self.assertEqual([(layer.name, x, y) for layer, x, y in plan], [
            ("gtl", 0, 0), ("gbl", 110, 0), ("ct", 220, 0), ("cb", 330, 0),
            ("gts", 0, -75), ("gbs", 110, -75), ("drl", 220, -75), ("gko", 330, -75),
        ])
        plan = build_adaptive_layout_plan(layers, 100, 55, col_gap_mm=5, row_gap_mm=10, max_cols=2)
        self.assertEqual([(layer.name, x, y) for layer, x, y in plan], [
            ("gtl", 0, 0), ("gbl", 105, 0), ("ct", 0, -65), ("cb", 105, -65),
            ("gts", 0, -130), ("gbs", 105, -130), ("drl", 0, -195), ("gko", 105, -195),
        ])
        # 仅锁定列数、间距留自动时仍按板尺寸自适应
        auto_cols = build_adaptive_layout_plan(layers, 100, 55, max_cols=4)
        self.assertEqual([layer.name for layer, _, _ in auto_cols][:4], ["gtl", "gbl", "ct", "cb"])
        with self.assertRaisesRegex(ValueError, "列数"):
            build_adaptive_layout_plan(layers, 100, 55, max_cols=-1)

    def test_layout_preview_cells_follow_custom_parameters_and_metadata(self):
        metas = (
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("gbs", "board", "solder_mask", "bottom"),
            LayerMeta("ct", "board", "solder_mask", "top"),
            LayerMeta("cb", "board", "solder_mask", "bottom"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("drl", "board", "drill", "none"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("gts", "board", "solder_mask", "top"),
        )
        sizes = {layer.name: (100.0, 55.0) for layer in metas}
        preview = build_layout_preview(
            metas, sizes, col_gap_mm=10.0, row_gap_mm=20.0, max_cols=4,
            rotation_deg=90, outline_size=(100.0, 55.0),
        )
        self.assertTrue(preview.ok)
        self.assertEqual(preview.rotation_deg, 90)
        self.assertEqual((preview.width, preview.height), (430.0, 130.0))
        self.assertEqual((preview.columns, preview.rows), (4, 2))
        self.assertEqual((preview.outline_width, preview.outline_height), (100.0, 55.0))
        self.assertEqual(
            [(cell.name, cell.x, cell.y) for cell in preview.cells],
            [("gtl", 0.0, 0.0), ("gbl", 110.0, 0.0), ("ct", 220.0, 0.0), ("cb", 330.0, 0.0),
             ("gts", 0.0, 75.0), ("gbs", 110.0, 75.0), ("drl", 220.0, 75.0), ("gko", 330.0, 75.0)],
        )
        by_name = {cell.name: cell for cell in preview.cells}
        self.assertTrue(all(cell.rotated for cell in preview.cells))
        self.assertTrue(by_name["gbl"].mirrored)
        self.assertFalse(by_name["gtl"].mirrored)
        self.assertEqual(by_name["gtl"].group, "线路层")
        self.assertEqual(by_name["gts"].group, "阻焊油墨")
        empty = build_layout_preview((), {}, rotation_deg=0, outline_size=(10.0, 20.0))
        self.assertTrue(empty.ok)
        self.assertEqual(empty.cells, ())
        self.assertEqual((empty.width, empty.height, empty.outline_width, empty.outline_height),
                         (0.0, 0.0, 10.0, 20.0))
        self.assertFalse(preview.frame_applied)
        self.assertEqual(preview.frame_segments, ())

    def test_layout_preview_includes_scaled_standard_frame_around_content(self):
        metas = (
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gts", "board", "solder_mask", "top"),
        )
        sizes = {layer.name: (100.0, 55.0) for layer in metas}
        framed = build_layout_preview(
            metas, sizes, col_gap_mm=10.0, row_gap_mm=20.0, max_cols=2,
            rotation_deg=0, outline_size=(100.0, 55.0), add_frame=True,
        )
        self.assertEqual((framed.width, framed.height), (210.0, 130.0))
        self.assertTrue(framed.frame_applied)
        placement = compute_frame_placement((0.0, 0.0, 210.0, 130.0), max_fill_ratio=0.99)
        self.assertEqual(framed.frame_scale, round(placement.scale, 6))
        self.assertEqual(framed.frame_outer_width, round(placement.outer_bounds[2] - placement.outer_bounds[0], 4))
        self.assertEqual(framed.frame_outer_height, round(placement.outer_bounds[3] - placement.outer_bounds[1], 4))
        self.assertEqual(len(framed.frame_segments), len(build_reference_frame_segments(placement)))
        xs = [x for seg in framed.frame_segments for x in seg[::2]]
        ys = [y for seg in framed.frame_segments for y in seg[1::2]]
        self.assertAlmostEqual(min(xs), placement.outer_bounds[0], places=3)
        self.assertAlmostEqual(max(xs), placement.outer_bounds[2], places=3)
        self.assertAlmostEqual(min(ys), 130.0 - placement.outer_bounds[3], places=3)
        self.assertAlmostEqual(max(ys), 130.0 - placement.outer_bounds[1], places=3)
        for col_gap, row_gap in ((3, 20), (10, 3)):
            with self.subTest(col_gap=col_gap, row_gap=row_gap):
                tight = build_layout_preview(
                    metas, sizes, col_gap_mm=col_gap, row_gap_mm=row_gap, max_cols=2,
                    rotation_deg=0, outline_size=(100.0, 55.0), add_frame=True,
                )
                factor = max((200 + col_gap) * 1189 / (1117 * 286.5),
                             (110 + row_gap) * 841 / (522 * 199.5)) / 0.99
                self.assertAlmostEqual(tight.frame_outer_width, 286.5 * factor, places=3)
                self.assertAlmostEqual(tight.frame_outer_height, 199.5 * factor, places=3)
        # 内容应落在图框净空区内
        clear_x0, clear_y0, clear_x1, clear_y1 = placement.clear_bounds
        self.assertGreaterEqual(0.0, clear_x0 - 1e-6)
        self.assertLessEqual(210.0, clear_x1 + 1e-6)
        self.assertGreaterEqual(0.0, 130.0 - clear_y1 - 1e-6)
        self.assertLessEqual(130.0, 130.0 - clear_y0 + 1e-6)
        disabled = build_layout_preview(
            metas, sizes, add_frame=True, frame_config=MakeDwgFrameConfig(enabled=False),
        )
        self.assertFalse(disabled.frame_applied)
        self.assertEqual(disabled.frame_segments, ())
        custom = build_layout_preview(
            metas, sizes, col_gap_mm=10.0, row_gap_mm=20.0, max_cols=2,
            rotation_deg=0, outline_size=(100.0, 55.0), add_frame=True,
            frame_config=MakeDwgFrameConfig(max_fill_ratio=0.72),
        )
        self.assertEqual(custom.frame_scale, round(
            compute_frame_placement((0.0, 0.0, 210.0, 130.0), max_fill_ratio=0.72).scale, 6))

    def test_profile_preserves_all_cells_before_combined_mirror_and_rotation(self):
        self.cam.profile_length = 280.0
        outside = "#P 150 10 r100 P 0 0 N"
        self.cam.contents["a"].append(outside)
        self.cam.cells = [bounds(40, 100)] * 3
        req = MakeDwgRequest("JobX", "edit", ("a", "b", "mask"), False, col_gap_mm=12, row_gap_mm=8,
                             max_cols=2, rotation_deg=270, mirror_mode="y_mirror", clip_outside=True)
        result = self.service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.rotated_90)
        self.assertEqual(self.cam.params("profile_to_rout"), [{"layer": "42gko", "width": 1}])
        self.assertFalse(self.cam.params("sel_change_sym"))
        for command in ("lyr_profile_create", "lyr_profile_copy", "clip_area_end"):
            self.assertFalse(self.cam.params(command))
        self.assertIn(outside, self.cam.contents["edit-dwg"])
        self.assertEqual(self.cam.contents["edit-dwg"].count("#L 0 0 100 0 r1 P 0"), 3)
        self.assertEqual([(p["oper"], p["angle"]) for p in self.cam.params("sel_transform")],
                         [("y_mirror", 0), ("rotate", 270), ("rotate", 270), ("rotate", 270)])
        self.assertEqual([(p["dx"], p["dy"]) for p in self.cam.params("sel_move_other")],
                         [(0, 0), (0, -108), (52, -108)])
        self.assertEqual(self.cam.params("sel_surf2outline"), [{"width": 0}])
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg"})

    def test_clip_disabled_retains_profile_and_uses_manual_rotation(self):
        self.cam.profile_length = 280
        result = self.service.run(MakeDwgRequest("JobX", "edit", ("a",), False,
                                                rotation_deg=180, clip_outside=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.cam.params("sel_transform")[0]["angle"], 180)
        self.assertTrue(self.cam.params("profile_to_rout"))
        for command in ("clip_area_end", "lyr_profile_copy", "lyr_profile_create"):
            self.assertFalse(self.cam.params(command))
        self.assertIn("#L 0 0 100 0 r1 P 0", self.cam.contents["edit-dwg"])

    def test_bad_parameters_rejected_before_any_write(self):
        req = MakeDwgRequest("JobX", "edit", ("a",))
        for fields in (dict(rotation_deg=45), dict(max_cols=True), dict(col_gap_mm=float("nan")),
                       dict(mirror_mode="x"), dict(clip_outside=1), dict(row_gap_mm=-1),
                       dict(frame_config=MakeDwgFrameConfig(max_fill_ratio=0.15))):
            with self.subTest(fields=fields):
                value = replace(req, **fields)
                self.assertFalse(self.service.preview_layout(value).ok)
                self.assertFalse(self.service.run(value).ok)
        self.assertFalse(self.cam.calls)

    def test_invalid_profile_or_outline_failure_preserves_previous_canvas(self):
        previous = self._manually_adjusted()
        for value in (None, -1, float("nan"), "bad", float("inf")):
            self.cam.profile_length = value
            result = self.generate("a")
            self.assertFalse(result.ok)
            self.assertIn("PROFILE", result.message)
        self.assertFalse(self.cam.params("sel_change_sym"))
        self.cam.profile_length = 280
        self.cam.errors["profile_to_rout", "42gko"] = ("13", "outline failed")
        result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("outline failed", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        for layer, content in previous.items():
            self.assertEqual(self.cam.contents[layer], content)

    def test_preview_read_only_includes_outside_offsets_even_for_legacy_requests(self):
        req = MakeDwgRequest("JobX", "edit", ("b",), True, MakeDwgFrameConfig(max_fill_ratio=0.72),
                             rotation_deg=90, mirror_mode="y_mirror")
        self.cam.cells = [bounds(140, 45)] * 2
        preview = self.service.preview_layout(req)
        self.assertTrue(preview.ok, preview.message)
        self.assertTrue(preview.outline_segments)
        self.assertEqual((preview.width, preview.height), (45, 140))
        self.assertEqual(preview.frame_scale, round(140 / (522 * 0.72) * 841 * 286.5 / (1189 * 199.5), 6))
        other = self.service.preview_layout(replace(req, clip_outside=False))
        self.assertEqual(preview, other)
        self.assertEqual((other.cells[0].outline_x, other.cells[0].outline_y), (5, 0))
        self.assertEqual({cmd for cmd, _ in self.cam.calls}, {"info", "features"})

    def test_preview_asymmetric_outside_offsets_follow_mirror_then_clockwise_rotation(self):
        # GKO 为 [-10, 90] × [5, 45]，左、上、右、下分别超出 1、2、3、4 mm。
        limits = dict(gLIMITSxmin="-11", gLIMITSxmax="93", gLIMITSymin="1", gLIMITSymax="47")
        for layer, mode, offsets in (
            ("a", "mirror", ((1, 2), (4, 1), (3, 4), (2, 3))),
            ("b", "mirror", ((3, 2), (4, 3), (1, 4), (2, 1))),
            ("b", "y_mirror", ((1, 4), (2, 1), (3, 2), (4, 3))),
        ):
            for angle, offset in zip((0, 90, 180, 270), offsets):
                with self.subTest(layer=layer, mode=mode, angle=angle):
                    self.cam.cells = [limits]
                    req = MakeDwgRequest("JobX", "edit", (layer,), False, rotation_deg=angle, mirror_mode=mode)
                    preview = self.service.preview_layout(req)
                    self.assertTrue(preview.ok, preview.message)
                    cell, = preview.cells
                    self.assertEqual((cell.outline_x, cell.outline_y), offset)
                    size = (104, 46) if angle in (0, 180) else (46, 104)
                    self.assertEqual((cell.width, cell.height), size)
                    self.assertEqual((preview.width, preview.height), size)

    def test_gko_preview_skips_profile_and_reuses_selected_gko_bounds(self):
        self.cam.profile_length = 280
        request = MakeDwgRequest("JobX", "edit", ("a", "gko"), False, outline_source="gko")
        result = self.service.preview_layout(request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("GKO 轮廓示意", result.message)
        self.assertTrue(result.outline_segments)
        self.assertEqual((result.outline_width, result.outline_height), (100, 40))
        info = self.cam.params("info")
        self.assertFalse(any("PROF_LENGTH" in args or "PROF_LIMITS" in args for args, _ in info))
        self.assertEqual(info.count(("-t layer -e JobX/edit/gko -d LIMITS", "mm")), 1)
        self.assertEqual(self.cam.params("features"), [("-t layer -e JobX/edit/gko -d FEATURES", "mm")])
        self.assertEqual({cmd for cmd, _ in self.cam.calls}, {"info", "features"})

        self.cam.contents["gko"] = []
        result = self.service.preview_layout(request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("GKO 外接矩形", result.message)
        self.assertFalse(result.outline_segments)

    def test_preview_only_uses_saved_profile_with_matching_extents_and_length(self):
        self.cam.profile_length = 280
        path = self.scratch / "profile"
        path.write_text("UNITS=MM\nOB -10 5 I\nOS 90 5\nOS 90 45\nOS -10 45\nOE\n", encoding="ascii")
        req = MakeDwgRequest("JobX", "edit", ("a",), False)
        with patch("xytd_cam.modules.origin.common.find_profile_path", return_value=path):
            result = self.service.preview_layout(req)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(len(result.outline_segments), 4)
            self.cam.profile_length = 300
            result = self.service.preview_layout(req)
            self.assertTrue(result.ok)
            self.assertFalse(result.outline_segments)
            self.assertIn("外接矩形", result.message)
        self.assertEqual({cmd for cmd, _ in self.cam.calls}, {"info"})

    def test_preview_gko_segment_limit_without_stretch_service_or_profile_writes(self):
        blocked = {"xytd_cam.modules.stretch_edge": None, "xytd_cam.modules.origin.common": None}
        self.cam.contents["gko"] = ["#L -10 5 90 45 r100 P 0"] * 5000
        with patch.dict(sys.modules, blocked):
            self.assertEqual(_preview_outline(self.cam, "JobX", "edit", 0, (-10, 90, 5, 45)),
                             ((0.0, 1.0, 1.0, 0.0),) * 5000)
            self.cam.contents["gko"].append("#L 90 45 -10 5 r100 P 0")
            self.assertEqual(_preview_outline(self.cam, "JobX", "edit", 0, (-10, 90, 5, 45)), ())
        self.assertEqual(self.cam.calls, [("features", ("-t layer -e JobX/edit/gko -d FEATURES", "mm"))] * 2)

    def test_preview_saved_profile_size_limit_and_shifted_bounds(self):
        path = Mock()
        path.read_text.return_value = "UNITS=MM\nOB -10 5 I\nOS 90 5\nOS 90 45\nOS -10 45\nOE\n"
        with patch("xytd_cam.modules.origin.common.find_profile_path", return_value=path) as find:
            path.stat.return_value.st_size = 4_000_001
            self.assertEqual(_preview_outline(self.cam, "JobX", "edit", 280, (-10, 90, 5, 45)), ())
            find.assert_called_once_with(None, "JobX", "edit")
            path.read_text.assert_not_called()
            path.stat.return_value.st_size = 4_000_000
            self.assertEqual(_preview_outline(self.cam, "JobX", "edit", 280, (-10, 90, 5, 45)),
                             ((0, 1, 1, 1), (1, 1, 1, 0), (1, 0, 0, 0), (0, 0, 0, 1)))
            path.read_text.assert_called_once_with(encoding="ascii", errors="replace")
            self.assertEqual(_preview_outline(self.cam, "JobX", "edit", 280, (-11, 89, 5, 45)), ())
        self.assertFalse(self.cam.calls)

    def test_preview_outline_falls_back_unless_communication_failed(self):
        client = Mock(communication_failed=False)
        client.do_info_text.side_effect = OSError("read failed")
        self.assertEqual(_preview_outline(client, "JobX", "edit", 0, (-10, 90, 5, 45)), ())
        client.communication_failed = True
        with self.assertRaisesRegex(OSError, "read failed"):
            _preview_outline(client, "JobX", "edit", 0, (-10, 90, 5, 45))
