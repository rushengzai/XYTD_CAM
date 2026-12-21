"""Origin pipeline cases."""

from dataclasses import replace
from xytd_cam.modules.origin_contours import bounds, read_edges
from xytd_cam.modules.origin_geometry import OriginGeometryService
from xytd_cam.ui.contracts import OriginRequest

if __package__:
    from .origin_geometry_fake import Fake, rectangle, _STEPPED_OUTLINE, SurfaceClient
else:
    from origin_geometry_fake import Fake, rectangle, _STEPPED_OUTLINE, SurfaceClient


class _OriginPipelineCases:
    def test_pending_origin_uses_active_step_and_never_switches_to_old_progress(self):
        service = OriginGeometryService(self.client, action="prepare_origin")
        self.client.list_steps = lambda job: ("orig", "Custom")
        self.client.get_active_context = lambda *, live: ("Job", "CUSTOM") if live else ("other", "orig")
        self.assertEqual(service.load_context().step, "orig")
        self.assertEqual(service.load_context(resume_keys=(("job", "custom"),)).step, "Custom")
        self.assertEqual(service.load_context(resume_keys=(("other", "orig"),)).step, "orig")
        pending = (("job", "orig"),)
        context = service.load_context(resume_keys=pending)
        self.assertFalse(context.ready)
        self.assertEqual(context.step, "")
        self.assertEqual(service.load_context("orig", resume_keys=pending).step, "orig")

    def test_failed_context_recheck_keeps_progress_without_authorizing_write(self):
        service = OriginGeometryService(self.client, action="prepare_origin")
        request = OriginRequest("job", "orig", "prepare_origin", outline="gko", completed=("tidy_outline",))
        self.client.get_active_context = lambda **_: ("other", "orig")
        result = service.preview(request)
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, request.completed)
        self.assertFalse(result.token)
        self.assertFalse(self.client.moves)

    def test_pipeline(self):
        service, req = self.prepare("prepare_origin")
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.completed, ("tidy_outline", "zero_point", "build_profile"))
        self.assertLess(self.client.log.index("sel_change_sym"), self.client.log.index("sel_move"))
        self.assertLess(self.client.log.index("sel_move"), self.client.log.index("sel_create_profile"))
        self.assertEqual(self.client.log.count("sel_create_profile"), 1)
        self.assertEqual(bounds(read_edges(self.client.profile)), (0, 0, 4, 4))
        self.assertEqual(result.dx, -1)
        self.assertEqual(result.dy, -2)
        self.assertEqual(result.old_segments, ())
        self.assertEqual(min(x for x, y, u, v in result.segments), 0)
        self.assertEqual(min(y for x, y, u, v in result.segments), 0)
        self.assertEqual(bounds(read_edges(self.client.data["top"])), (4, 0, 8, 4))
        self.assertEqual(self.client.data["gko"].count(" r1 "), 4)
        self.assertEqual(self.client.data["top"].count(" r100 "), 4)
        self.assertEqual(set(self.client.data), {"gko", "top"})
        self.assertNotIn("script_run", self.client.log)

    def test_larger_layer_extending_below_gko_never_sets_origin(self):
        for action in ("zero_point", "prepare_origin"):
            with self.subTest(action=action):
                self.client = Fake()
                self.client.data["top"] = rectangle(-9, -10, 50)
                service, req = self.prepare(action)
                result = service.run(req)
                self.assertTrue(result.ok, result)
                self.assertEqual(self.client.moves, [(("gko", "top"), "gko", {"dx": "-1", "dy": "-2"})])
                self.assertEqual(bounds(read_edges(self.client.data["gko"])), (0, 0, 4, 4))
                self.assertEqual(bounds(read_edges(self.client.data["top"])), (-10, -12, 40, 38))

    def test_pipeline_moves_all_layers_once_to_actual_bottom_left_then_stays_put(self):
        self.client.data.update(gko=_STEPPED_OUTLINE, bot=rectangle(-6, -4, 40),
                                drl=rectangle(7, 4, 1), empty="")
        for offset in ((-6, -2), (0, 0)):
            service, req = self.prepare("prepare_origin")
            preview = service.preview(req)
            self.assertEqual((preview.dx, preview.dy), offset)
            self.assertFalse(preview.requires_confirmation)
            result = service.run(req)
            self.assertTrue(result.ok, result.message)
            self.assertEqual((result.dx, result.dy), offset)
            self.assertEqual(self.client.moves, [(("gko", "top", "bot", "drl"), "gko",
                                                  {"dx": "-6", "dy": "-2"})])
            self.assertEqual(self.client.log.count("sel_create_profile"), 1)
            self.assertEqual(self.client.profile, self.client.data["gko"])
            self.assertIn((0, 0, 4, 0), result.segments)
            self.assertEqual(bounds(read_edges(self.client.profile)), (-5, 0, 4, 6))
            self.assertEqual(bounds(read_edges(self.client.data["top"])), (-1, 0, 3, 4))
            self.assertEqual(bounds(read_edges(self.client.data["bot"])), (-12, -6, 28, 34))
            self.assertEqual(bounds(read_edges(self.client.data["drl"])), (1, 2, 2, 3))
            self.assertEqual(self.client.data["empty"], "")
        resumed = service.preview(replace(req, completed=("tidy_outline", "zero_point")))
        self.assertTrue(resumed.ok, resumed.message)
        self.assertEqual(resumed.completed, ("tidy_outline", "zero_point"))

    def test_zero_shifts_existing_profile_by_bottom_edge_offset_preserving_its_shape(self):
        self.client.data["gko"] = _STEPPED_OUTLINE
        self.client.profile = rectangle(3, 3, 2)
        service, req = self.prepare("zero_point")
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.dx, result.dy), (-6, -2))
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (-5, 0, 4, 6))
        self.assertEqual(bounds(read_edges(self.client.profile)), (-3, 1, -1, 3))
        self.assertEqual(bounds(read_edges(self.client.data["top"])), (-1, 0, 3, 4))

    def test_lowest_edge_wins_before_leftmost_regardless_of_order_and_direction(self):
        for left_y, dx in ((2, -5), (2.00005, -9)):
            points = ((5, left_y), (7, left_y), (7, 4), (9, 4), (9, 2),
                      (13, 2), (13, 8), (1, 8), (1, 5), (5, 5))
            pairs = list(zip(points, points[1:] + points[:1]))
            shuffled = [pairs[i] for i in (4, 1, 8, 3, 2, 7, 6, 9, 0, 5)]
            for edges in (shuffled, [(b, a) for a, b in reversed(pairs)]):
                with self.subTest(left_y=left_y, first=edges[0]):
                    self.client.data["gko"] = "\n".join(
                        f"#L {a} {b} {c} {d} r100 P 0" for (a, b), (c, d) in edges)
                    service, req = self.prepare("zero_point")
                    preview = service.preview(req)
                    self.assertEqual((preview.dx, preview.dy), (dx, -2))

    def test_slanted_sides_meeting_at_lowest_vertex_use_that_vertex(self):
        # 原包围框已在 (0, 0)，实际最低顶点仍须向左移动 5 mm。
        self.client.data["gko"] = "#L 5 0 9 6 r100 P 0\n#L 9 6 0 6 r100 P 0\n#L 0 6 5 0 r100 P 0"
        service, req = self.prepare("zero_point")
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.dx, result.dy), (-5, 0))
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (-5, 0, 4, 6))

    def test_bottom_inside_arc_or_full_circle_uses_exact_lowest_point(self):
        for outline in ("#A 4 6 10 6 7 6 r100 P 0 N\n#L 10 6 4 6 r100 P 0",
                        "#A 10 6 10 6 7 6 r100 P 0 Y", "#A 7 9 7 9 7 6 r100 P 0 N"):
            with self.subTest(outline=outline):
                self.client = Fake()
                self.client.data["gko"] = outline
                service, req = self.prepare("prepare_origin")
                result = service.run(req)
                self.assertTrue(result.ok, result.message)
                self.assertEqual((result.dx, result.dy), (-7, -3))
                arc = read_edges(self.client.profile)[0]
                self.assertEqual(arc.center, (0, 3))
                self.assertEqual(bounds((arc,))[:2], (-3, 0))

    def test_full_circle_rounding_does_not_trigger_another_move(self):
        self.client.data["gko"] = "#A 1.6186925 1.34 1.6186925 1.34 1.2345675 0.9876525 r1 P 0 Y"
        service, req = self.prepare("prepare_origin")
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.dx, result.dy), (-1.234568, -.466403))
        moved = self.client.data.copy()
        for action in ("zero_point", "prepare_origin"):
            service, req = self.prepare(action)
            result = service.run(req)
            self.assertTrue(result.ok, result.message)
            self.assertEqual((result.dx, result.dy), (0, 0))
            self.assertEqual(self.client.data, moved)
        self.assertEqual(len(self.client.moves), 1)
        self.assertEqual(self.client.log.count("sel_create_profile"), 1)

    def test_pipeline_uses_outline_read_back_after_tidy(self):
        service, req = self.prepare("prepare_origin")
        native = self.client.checked_com

        def rounded(cmd, **params):
            answer = native(cmd, **params)
            if cmd == "sel_change_sym":
                self.client.data[self.client.layer] = rectangle(1.00005).replace("r100", "r1")
            return answer

        self.client.checked_com = rounded
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(self.client.moves, [(("gko", "top"), "gko", {"dx": "-1.00005", "dy": "-2"})])
        self.assertEqual(bounds(read_edges(self.client.profile)), (0, 0, 4, 4))

    def test_arcs_use_native_copy_in_tidy_and_profile(self):
        self.client.data["gko"] = "#A 3 2 1 2 2 2 r100 P 0 Y\n#A 1 2 3 2 2 2 r100 P 0 Y"
        service, req = self.prepare("prepare_origin")
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertIn("sel_change_sym", self.client.log)
        self.assertNotIn("add_arc", self.client.log)
        self.assertEqual((result.dx, result.dy), (-2, -1))
        self.assertEqual(bounds(read_edges(self.client.profile)), (-1, 0, 1, 2))
        self.assertEqual(self.client.data["gko"], self.client.profile)

    def test_duplicate_arc_redraw_uses_e105_direction_and_center(self):
        arc = "#A 22.6013 18.85375 23.6013 19.85375 22.6013 19.85375 r100 P 0 N"
        self.client.data["gko"] = "\n".join([arc, arc, arc[:-1] + "Y"])
        service, req = self.prepare("tidy_outline")
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual([p["direction"] for p in self.client.arcs], ["ccw", "cw"])
        self.assertEqual(self.client.arcs[0]["xc"], "22.6013")
        self.assertEqual(self.client.arcs[0]["yc"], "19.85375")

    def test_tidy_surface_uses_native_outline_on_copy(self):
        self.client.data["gko"] = "#S P 0\n#OB 1 2 I\n#OS 5 2\n#OS 5 6\n#OS 1 6\n#OE"
        service, req = self.prepare("tidy_outline")
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertIn("sel_surf2outline", self.client.log)
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (1, 2, 5, 6))

    def test_native_failure_does_not_overwrite_and_cleans_temp_layers(self):
        original = self.client.data.copy()
        service, req = self.prepare("tidy_outline")
        native = self.client.checked_com

        def reject(cmd, **params):
            if cmd == "sel_change_sym":
                self.assertTrue(self.client._command_scope_active)
                raise RuntimeError("sel_change_sym 8007")
            return native(cmd, **params)

        self.client.checked_com = reject
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("8007", result.message)
        self.assertEqual(self.client.log[-1], "VON")
        self.assertEqual(self.client.data, original)

    def test_surface_layer_in_both_workflows(self):
        for action in ("zero_point", "prepare_origin"):
            for mode in ("summary", "implicit"):
                with self.subTest(action=action, mode=mode):
                    self.client = SurfaceClient(mode)
                    service, req = self.prepare(action)
                    result = service.run(req)
                    self.assertTrue(result.ok, result)
                    self.assertEqual(len(self.client.moves), 1)
                    self.assertEqual(bounds(read_edges(self.client.data["1.gbs"])), (9, 6, 13, 10))
                    self.assertEqual(set(self.client.data), {"gko", "top", "1.gbs"})
                    self.assertEqual(bool(self.client.conversions), mode == "summary")
                    for name, targets in self.client.conversions:
                        self.assertTrue(name.startswith("xytd_chk_"))
                        self.assertEqual(targets, (name,))

    def test_bad_surface_stops_before_backups_and_identifies_layer(self):
        self.client = SurfaceClient("truncated")
        service, req = self.prepare("zero_point")
        with self.assertLogs("xytd_cam.modules.origin_geometry", "ERROR") as logs:
            result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("1.gbs", result.message)
        self.assertIn("缺少 OE", result.message)
        self.assertIn("OB=1 OE=0", logs.output[0])
        self.assertNotIn("create_layer", self.client.log)
        self.assertNotIn("sel_move", self.client.log)

    def test_unmoved_summary_surface_rolls_back_other_layers(self):
        self.client = SurfaceClient("summary")
        original = self.client.data.copy()
        service, req = self.prepare("zero_point")
        native = self.client.checked_com

        def missed(cmd, **params):
            answer = native(cmd, **params)
            if cmd == "sel_move":
                self.client.data["1.gbs"] = original["1.gbs"]
            return answer

        self.client.checked_com = missed
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("1.gbs", result.message)
        self.assertIn("已复核恢复", result.message)
        self.assertEqual(self.client.data, original)

    def test_pipeline_uses_verified_outline_after_rounding(self):
        service, req = self.prepare("prepare_origin")
        native = self.client.checked_com

        def rounded(cmd, **params):
            answer = native(cmd, **params)
            if cmd == "sel_move":
                moved = rectangle(.00005, 0).replace("r100", "r1")
                self.client.data["gko"] = "\n".join(reversed(moved.splitlines()))
            return answer

        self.client.checked_com = rounded
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(bounds(read_edges(self.client.profile)), (.00005, 0, 4.00005, 4))

    def test_pipeline_gap_in_readback_stops_profile_even_within_move_tolerance(self):
        service, req = self.prepare("prepare_origin")
        native = self.client.checked_com

        def introduce_gap(cmd, **params):
            answer = native(cmd, **params)
            if cmd == "sel_move":
                moved = rectangle(0, 0).replace("r100", "r1")
                self.client.data["gko"] = moved.replace("#L 0 0 4 0", "#L .00005 0 4 0")
            return answer

        self.client.checked_com = introduce_gap
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, ("tidy_outline",))
        self.assertEqual(len(self.client.moves), 1)
        self.assertNotIn("sel_create_profile", self.client.log)
        self.assertEqual(self.client.data, {"gko": rectangle().replace("r100", "r1"), "top": rectangle(5)})

    def test_outside_tolerance_logs_and_restores_all(self):
        original = self.client.data.copy()
        service, req = self.prepare("zero_point")
        native = self.client.checked_com

        def shifted(cmd, **params):
            answer = native(cmd, **params)
            if cmd == "sel_move":
                self.client.data["top"] = rectangle(4.000101, 0)
            return answer

        self.client.checked_com = shifted
        with self.assertLogs("xytd_cam.modules.origin_translation", "ERROR") as logs:
            result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("已复核恢复", result.message)
        self.assertIn("图层=top", logs.output[0])
        self.assertIn("0.000101000", logs.output[0])
        self.assertEqual(self.client.data, original)

    def test_existing_profile_moves(self):
        self.client.profile = rectangle()
        service, req = self.prepare("zero_point")
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(bounds(read_edges(self.client.profile)), (0, 0, 4, 4))

    def test_pipeline_without_build_moves_existing_profile_without_replacing_its_outline(self):
        self.client.profile = rectangle(20, 4, 2)
        service = OriginGeometryService(self.client, action="prepare_origin")
        req = OriginRequest("job", "orig", "prepare_origin", outline="gko",
                            stages=("tidy_outline", "zero_point"))
        preview = service.preview(req)
        self.assertTrue(preview.ok, preview)
        self.assertFalse(preview.requires_confirmation)
        result = service.run(replace(req, token=preview.token))
        self.assertTrue(result.ok, result)
        self.assertEqual(result.completed, req.stages)
        self.assertEqual(bounds(read_edges(self.client.profile)), (19, 2, 21, 4))
        self.assertEqual(self.client.log.count("sel_create_profile"), 1)

    def test_already_moved_profile_with_rounding_is_not_moved_twice(self):
        for action in ("zero_point", "prepare_origin"):
            with self.subTest(action=action):
                self.client = Fake()
                self.client.profile = rectangle()
                service, req = self.prepare(action)
                native = self.client.checked_com

                def auto_profile(cmd, **params):
                    answer = native(cmd, **params)
                    if cmd == "sel_move":
                        self.client.profile = rectangle(.00005, 0)
                    return answer

                self.client.checked_com = auto_profile
                result = service.run(req)
                self.assertTrue(result.ok, result)
                self.assertNotIn("sel_create_profile", self.client.log)
                self.assertEqual(self.client.profile, rectangle(.00005, 0))

    def test_selected_outline_sets_offset_for_one_move_of_all_originals(self):
        self.client.selected = rectangle(12)
        self.client.data["gko"] += "\n" + self.client.selected
        self.client.data["1.gpt"] = rectangle(20)
        self.client.data["empty"] = ""
        service, req = self.prepare("zero_point")
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(self.client.moves, [(("gko", "top", "1.gpt"), "gko", {"dx": "-12", "dy": "-2"})])
        self.assertEqual(bounds(read_edges(self.client.data["1.gpt"])), (8, 0, 12, 4))
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (-11, 0, 4, 4))

    def test_pipeline_retains_selected_independent_outline_through_tidy(self):
        self.client.selected = rectangle(12, 8, 2)
        self.client.data["gko"] += "\n" + self.client.selected
        service, req = self.prepare("prepare_origin")
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(self.client.moves, [(("gko", "top"), "gko", {"dx": "-12", "dy": "-8"})])
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (-11, -6, 2, 2))
        self.assertEqual(bounds(read_edges(self.client.profile)), (0, 0, 2, 2))
        self.assertEqual(self.client.log.count("sel_create_profile"), 1)
