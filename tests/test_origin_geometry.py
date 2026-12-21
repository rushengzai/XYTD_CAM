import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.origin_contours import bounds, distinct, outer_profile, read_edges
from xytd_cam.modules.origin_geometry import OriginGeometryService, _matches_frame
from xytd_cam.modules.origin_translation import LayerSnapshot, revision, verify_translation
from xytd_cam.ui.contracts import LayerMeta, OriginRequest

if __package__:
    from .origin_geometry_fake import (
        Fake, rectangle, _STEPPED_OUTLINE, SurfaceClient, _TANGENT_OUTLINE, _TANGENT_PROFILE,
    )
else:
    from origin_geometry_fake import (
        Fake, rectangle, _STEPPED_OUTLINE, SurfaceClient, _TANGENT_OUTLINE, _TANGENT_PROFILE,
    )
if __package__:
    from .origin_pipeline_cases import _OriginPipelineCases
else:
    from origin_pipeline_cases import _OriginPipelineCases
if __package__:
    from .origin_profile_cases import _OriginProfileCases
else:
    from origin_profile_cases import _OriginProfileCases


class Contours(unittest.TestCase):
    def test_centerline_not_symbol_boundary(self):
        self.assertEqual(bounds(read_edges(rectangle())), (1, 2, 5, 6))
        self.assertEqual(bounds(read_edges("#A 1 0 1 0 0 0 r20 P 0 Y")), (-1, -1, 1, 1))

    def test_reversed_duplicate_and_hole(self):
        edges = read_edges(rectangle() + "\n" + rectangle(2, 3, 1) + "\n#L 5 2 1 2 r100 P 0")
        self.assertEqual(len(distinct(edges)), 8)
        ring, issues = outer_profile(edges)
        self.assertFalse(issues)
        self.assertEqual(set(ring), set(distinct(read_edges(rectangle()))))

    def test_surface(self):
        surface = "#S P 0\n#OB 1 2 I\n#OS 5 2\n#OS 5 6\n#OS 1 6\n#OE\n#SE"
        self.assertEqual(distinct(read_edges(surface)), distinct(read_edges(rectangle())))

    def test_open_crossing_and_disjoint(self):
        for other, issue in ((rectangle(10), "多个独立"), (rectangle(2, 3), "轮廓交叉"),
                             ("#L 3 8 4 9 r50 P", "孤立")):
            target, issues = outer_profile(read_edges(rectangle() + "\n" + other))
            self.assertFalse(target)
            self.assertTrue(any(issue in text for text, _, _ in issues))

    def test_two_semicircles(self):
        edges = read_edges("#A 1 0 -1 0 0 0 r1 P 0 Y\n#A -1 0 1 0 0 0 r1 P 0 Y")
        self.assertFalse(outer_profile(edges)[1])

    def test_profile_joint_limits_and_split_reversed_edges(self):
        outline = """#L 0 0 2 0 r1 P 0
#A 2 0 3 1 2 1 r1 P 0 N
#L 3 1 3 2 r1 P 0
#L 3 2 0 2 r1 P 0
#L 0 2 0 0 r1 P 0"""
        target = read_edges(outline)
        adjusted = outline.replace(" 2 0 ", " 2.0005 0 ", 2).replace(
            "#L 0 0 2.0005 0 r1 P 0", "#L 1 0 2.0005 0 r1 P 0\n#L 0 0 1 0 r1 P 0")
        split = read_edges(adjusted)
        self.assertTrue(_matches_frame(tuple(e.reverse() for e in reversed(split)), target))
        self.assertFalse(_matches_frame(read_edges(adjusted.replace("2.0005", "2.000501")), target))
        self.assertFalse(_matches_frame(tuple(e.shift(.000101, 0) for e in split), target))
        self.assertFalse(_matches_frame(split + (split[0],), target))

    def test_profile_joint_cannot_shorten_a_cusp(self):
        outline = """#L 0 0 4 0 r1 P 0
#L 4 0 4 1 r1 P 0
#L 4 1 2 1 r1 P 0
#A 2 1 3 2 2 2 r1 P 0 N
#L 3 2 3 3 r1 P 0
#L 3 3 0 3 r1 P 0
#L 0 3 0 0 r1 P 0"""
        target = read_edges(outline)
        shorter = read_edges(outline.replace(" 2 1 ", " 2.0004 1 "))
        self.assertFalse(outer_profile(shorter)[1])
        self.assertEqual(bounds(shorter), bounds(target))
        self.assertFalse(_matches_frame(shorter, target))


def _verify_move(layer, before, after, dx, dy):
    verify_translation(layer, LayerSnapshot.parse(before), LayerSnapshot.parse(after), dx, dy)


class MoveVerification(unittest.TestCase):
    def test_match_digest_revision_and_translation_preserve_polarity_runs(self):
        pad, cut, spot = "P 0 0 r200 P 0", "P 0 0 r100 N 0", "P 0 0 r50 P 0"
        before = (pad, cut, spot)
        original = LayerSnapshot.complete(before)
        for other in ((cut, pad, spot), (spot, cut, pad)):
            with self.subTest(other=other):
                changed = LayerSnapshot.complete(other)
                self.assertNotEqual(revision(before), revision(other))
                self.assertNotEqual(original.digest(), changed.digest())
                self.assertFalse(original.matches(changed))
                with self.assertRaises(RuntimeError):
                    _verify_move("gtl", before, tuple(p.replace("0 0", "1 2") for p in other), 1, 2)
        left, right = (pad, spot, cut), (spot, pad, cut)
        self.assertEqual(revision(left), revision(right))
        self.assertEqual(LayerSnapshot.complete(left).digest(), LayerSnapshot.complete(right).digest())
        self.assertTrue(LayerSnapshot.complete(left).matches(LayerSnapshot.complete(right)))

    def test_arc_and_surface_sweep_survive_coordinate_tolerance(self):
        for end1, end2 in (("0", ".00009"), (".00004", "-.00004")):
            for template in (("A 10 0 10 {} 0 0 r1 P 0 N",),
                             ("S P 0", "OB 10 0 I", "OC 10 {} 0 0 N", "OE")):
                with self.subTest(template=template, end1=end1):
                    source = tuple(row.format(end1) for row in template)
                    changed = tuple(row.format(end2) for row in template)
                    self.assertFalse(LayerSnapshot.complete(source).matches(LayerSnapshot.complete(changed)))
                    moved = tuple(row.replace("10 ", "11 ").replace(" 0 0 ", " 1 0 ") for row in changed)
                    with self.assertRaises(RuntimeError):
                        _verify_move("arc", source, moved, 1, 0)

    def test_adjacent_boundary_arcs_use_previous_end_not_previous_center(self):
        first = ("S P 0", "OB 10 0 I", "OC 0 10 0 0 N")
        original = first + ("OC -10 0 0 0 N", "OE")
        snapshot = LayerSnapshot.complete(original)
        self.assertTrue(snapshot.matches(snapshot))
        _verify_move("mask", original, ("S P 0", "OB 11 0 I", "OC 1 10 1 0 N", "OC -9 0 1 0 N", "OE"), 1, 0)

    def test_surface_without_boundary_is_not_a_verified_match(self):
        summary = LayerSnapshot.parse(("S P 0", "P 1 1 r1 P 0"))
        self.assertFalse(summary.matches(summary))
        with self.assertRaises(RuntimeError):
            _verify_move("mask", ("S P 0", "P 1 1 r1 P 0"), ("S P 0", "P 2 1 r1 P 0"), 1, 0)

    def test_expanded_surface_rejects_false_closures(self):
        summary = LayerSnapshot.parse(("S P 0",))
        for outline in (("L 1 1 1 1 r1 P 0",), ("L 0 0 1 1 r1 P 0", "L 1 1 0 0 r1 P 0"),
                        ("A 1 1 1 1 1 1 r1 P 0 N",)):
            with self.subTest(outline=outline), self.assertRaises(ValueError):
                summary.expanded(LayerSnapshot.complete(outline))

    def test_layer_copy_preserves_multiplicity_attributes_and_arc_path(self):
        line = "L 1 2 3 4 r1 P 0"
        arc = "A 1 0 -1 0 0 0 r1 P 0 Y ;net=2"
        reverse = "A -1 0 1 0 0 0 r1 P 0 N ;net=2"
        expected = LayerSnapshot.complete((line, line, arc))
        self.assertTrue(expected.matches(LayerSnapshot.complete(
            (reverse, "L 3 4 1 2 r1 P 0", line))))
        for records in ((line, reverse), (line, line, reverse.replace(" N ", " Y ")),
                        (line, line, reverse.replace("net=2", "net=3")),
                        (line, line.replace(" P ", " N "), reverse)):
            self.assertFalse(expected.matches(LayerSnapshot.complete(records)))

    def test_multiple_rings_and_implicit_surface_end(self):
        surface = ("S P 0", "OB 0 0 I", "OS 4 0", "OS 4 4", "OE",
                   "OB 1 1 H", "OS 2 1", "OS 2 2", "OE")
        pad = ("P 1 1 r100 P 0",)
        explicit = LayerSnapshot.parse(surface + ("SE",) + pad + surface + ("SE",))
        implicit = LayerSnapshot.parse(surface + pad + surface)
        self.assertEqual(explicit, implicit)
        self.assertEqual(implicit.count, 3)
        self.assertEqual(LayerSnapshot.parse(surface + surface).count, 2)

    def test_truncated_or_orphan_boundaries_are_rejected(self):
        for rows in (("S P", "OB 1 2 I", "OS 3 4"), ("S P", "OE"),
                     ("S P", "OB 1 2 I", "SE"), ("OS 3 4",), ("S P", "OB 1 2 I", "OE")):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                LayerSnapshot.parse(rows)

    def test_tolerance_and_duplicate_pads_across_cells(self):
        pads = ("P 0 0 r100 P 0",) * 2 + ("P 2 2 r100 P 0",)
        moved = ("P 3 -1 r100 P 0", "P 0.9999 -3.0001 r100 P 0", "P 1.00005 -3 r100 P 0")
        with self.assertLogs("xytd_cam.modules.origin_translation", "INFO") as logs:
            _verify_move("1.gpt", pads, moved, 1, -3)
        self.assertIn("最大偏差=0.000100000", logs.output[0])
        with self.assertRaisesRegex(RuntimeError, "一一匹配"):
            _verify_move("1.gpt", pads, (moved[0], moved[0], moved[1]), 1, -3)
        with self.assertRaisesRegex(RuntimeError, "数量变化"):
            _verify_move("1.gpt", pads, moved[1:], 1, -3)

    def test_overlap_requires_reassignment(self):
        _verify_move("pads", ("P 0 0 r1", "P 0.00015 0 r1"),
                     ("P 1.00008 0 r1", "P 0.99992 0 r1"), 1, 0)

    def test_arc_center_and_attributes(self):
        arc = ("A 0 0 2 0 1 0 r1 P 0 Y",)
        for row in ("A 1 0 3 0 2.000101 0 r1 P 0 Y", "A 1 0 3 0 2 0 r2 P 0 Y",
                    "A 1 0 3 0 2 0 r1 N 0 Y", "A 1 0 3 0 2 0 r1 P 0 N"):
            with self.subTest(row=row), self.assertRaises(RuntimeError):
                _verify_move("arc", arc, (row,), 1, 0)

    def test_surface_moves_as_unit(self):
        before = ("S P 0", "OB 0 0 I", "OS 1 0", "OC 0 1 0 0 Y", "OE", "SE", "P 0 0 r1")
        after = ("P 1 1 r1", "S P 0", "OB 1 1 I", "OS 2 1", "OC 1 2 1 1 Y", "OE", "SE")
        _verify_move("surface", before, after, 1, 1)
        with self.assertRaises(RuntimeError):
            _verify_move("surface", before, after[:3] + (after[4], after[3]) + after[5:], 1, 1)

    def test_small_move_must_not_be_ignored(self):
        pads = ("P 0 0 r1", "P 1 1 r1")
        with self.assertRaisesRegex(RuntimeError, "未移动"):
            _verify_move("pads", pads, ("P 0 0 r1", "P 1.00005 1 r1"), .00005, 0)

    def test_small_move_reassigns_reordered_neighbours(self):
        _verify_move("pads", ("P 0 0 r1", "P 0.00005 0 r1"),
                     ("P 0.0001 0 r1", "P 0.00005 0 r1"), .00005, 0)


class Workflow(_OriginPipelineCases, _OriginProfileCases, unittest.TestCase):
    def test_locate_in_verified_mm_only_and_restore_inch(self):
        for units in ("mm", "inch"):
            with self.subTest(units=units):
                self.client = Fake()
                self.client.units = units
                self.client.data["gko"] = "#L 10 20 11 21 r1 P 0"
                service, req = self.prepare("tidy_outline")
                result = service.locate(req)
                self.assertTrue(result.ok, result)
                self.assertEqual(self.client.zoom, [("mm", dict(x1=8, y1=18, x2=12, y2=22))])
                self.assertEqual(self.client.units, units)
                self.assertNotIn("sel_delete", self.client.log)
        native = self.client.checked_com
        self.client.checked_com = lambda c, **p: None if c == "units" else native(c, **p)
        self.assertFalse(service.locate(req).ok)
        self.assertEqual(len(self.client.zoom), 1)

    def test_single_profile_rechecks_after_prior_success(self):
        service, req = self.prepare("build_profile")
        result = service.run(req)
        self.assertTrue(result.ok)
        self.client.profile = rectangle(50)
        repeat = replace(req, completed=result.completed)
        preview = service.preview(repeat)
        self.assertTrue(preview.requires_confirmation)
        self.assertFalse(service.run(replace(repeat, token=preview.token)).ok)
        self.assertEqual(self.client.profile, rectangle(50))
        self.assertTrue(service.run(replace(repeat, token=preview.token, confirmed=True)).ok)

    def test_summary_boundary_change_invalidates_old_preview_before_tidy(self):
        for action in ("zero_point", "prepare_origin"):
            with self.subTest(action=action):
                self.client = SurfaceClient("summary")
                service, req = self.prepare(action)
                self.client.data["1.gbs"] = rectangle(999, 8)
                before = self.client.data.copy()
                result = service.run(req)
                self.assertTrue(result.stale, result)
                self.assertNotEqual(result.token, req.token)
                self.assertEqual(before, self.client.data)
                self.assertNotIn("sel_move", self.client.log)
                self.assertNotIn("sel_delete", self.client.log)

    def test_summary_preview_requires_unambiguous_closed_outline_and_keeps_selection(self):
        for case in ("selection", "mixed", "open"):
            with self.subTest(case=case):
                client = SurfaceClient("summary")
                if case == "selection":
                    client.selected = rectangle()
                elif case == "mixed":
                    read = client.do_info_text
                    client.do_info_text = lambda args, units: read(args, units) + (
                        "\n#S N 0" if "1.gbs" in args else "")
                else:
                    client.data["1.gbs"] = rectangle().splitlines()[0]
                before, selected = client.data.copy(), client.selected
                result = OriginGeometryService(client, action="zero_point").preview(
                    OriginRequest("job", "orig", "zero_point", outline="gko"))
                self.assertFalse(result.ok, result)
                self.assertIn("1.gbs", result.message)
                self.assertEqual(client.data, before)
                self.assertEqual(client.selected, selected)
                self.assertNotIn("sel_move", client.log)

    def setUp(self):
        self.client = Fake()

    def prepare(self, action):
        service = OriginGeometryService(self.client, action=action)
        request = OriginRequest("job", "orig", action, outline="gko")
        result = service.preview(request)
        self.assertTrue(result.ok, result)
        return service, replace(request, token=result.token)

    def test_existing_profile_with_subtolerance_gap_is_rebuilt(self):
        self.client.data["gko"] = rectangle(0, 0)
        self.client.profile = rectangle(0, 0).replace("#L 0 0 4 0", "#L .00005 0 4 0")
        service, req = self.prepare("prepare_origin")
        self.assertTrue(service.preview(req).requires_confirmation)
        result = service.run(replace(req, confirmed=True))
        self.assertTrue(result.ok, result)
        self.assertNotIn("sel_move", self.client.log)
        self.assertEqual(self.client.log.count("sel_create_profile"), 1)
        self.assertEqual(self.client.profile, self.client.data["gko"])

    def test_profile_readback_with_subtolerance_gap_restores_layers_and_old_profile(self):
        self.client.profile = rectangle()
        service, req = self.prepare("prepare_origin")
        writes = self._simulate_profile_readback(rectangle(0, 0).replace("#L 0 0 4 0", "#L .00005 0 4 0"))
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("Profile 写后复核不一致", result.message)
        self.assertEqual(result.completed, ("tidy_outline",))
        self.assertEqual(len(writes), 2)
        self.assertTrue(writes[1].startswith("xytd_bk_"))
        self.assertEqual(self.client.profile, rectangle())
        self.assertEqual(self.client.data, {"gko": rectangle().replace("r100", "r1"), "top": rectangle(5)})

    def test_failed_restore_keeps_original_backup(self):
        self.client.profile = rectangle(20)
        service, req = self.prepare("build_profile")
        writes = self._simulate_profile_readback(rectangle(3), fail_restore=True)
        result = service.run(replace(req, confirmed=True))
        self.assertFalse(result.ok)
        self.assertIn(writes[1], result.message)
        self.assertEqual(self.client.data[writes[1]], rectangle(20))

    def test_paused_flow(self):
        self.client.data["gko"] += "\n#L -3 -4 -2 -3 r100 P 0"
        original = self.client.data["gko"]
        service, req = self.prepare("prepare_origin")
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, ("tidy_outline",))
        self.assertTrue(result.points)
        paused = replace(req, completed=result.completed, token=result.token)
        self.assertTrue(service.locate(paused).ok)
        self.assertEqual(result.points[0], (-3, -4))
        self.assertEqual(self.client.data["gko"], original.replace("r100", "r1"))
        self.assertEqual(self.client.data["top"], rectangle(5))
        self.assertFalse(service.preview(replace(req, completed=result.completed)).ok)
        self.assertNotIn("sel_move", self.client.log)
        self.assertNotIn("sel_create_profile", self.client.log)
        self.assertFalse(self.client.profile)

    def test_pipeline_does_not_move_from_residual_single_edge_selection(self):
        self.client.selected = rectangle().splitlines()[1]
        self.client.profile = rectangle()
        service, req = self.prepare("prepare_origin")
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, ("tidy_outline",))
        self.assertNotIn("sel_move", self.client.log)
        self.assertNotIn("sel_create_profile", self.client.log)
        self.assertEqual(self.client.profile, rectangle())

    def test_inner_cutout_is_not_outer_profile(self):
        self.client.selected = rectangle(2, 3, 1)
        self.client.data["gko"] += "\n" + self.client.selected
        service = OriginGeometryService(self.client, action="build_profile")
        result = service.preview(OriginRequest("job", "orig", "build_profile", outline="gko"))
        self.assertFalse(result.ok)
        self.assertFalse(self.client.profile)

    def test_recheck_other_layer(self):
        service, req = self.prepare("zero_point")
        self.client.data["top"] = rectangle(7)
        self.assertTrue(service.run(req).stale)
        self.assertNotIn("sel_move", self.client.log)

    def test_other_layer_changed_during_tidy_stops_before_move(self):
        service, req = self.prepare("prepare_origin")
        native = self.client.checked_com

        def change_other_layer(cmd, **params):
            answer = native(cmd, **params)
            if cmd == "sel_change_sym":
                self.client.data["top"] = rectangle(7)
            return answer

        self.client.checked_com = change_other_layer
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, ("tidy_outline",))
        self.assertNotIn("sel_move", self.client.log)
        self.assertNotIn("sel_create_profile", self.client.log)
        self.assertEqual(self.client.data["top"], rectangle(7))

    def test_profile_created_or_changed_during_tidy_is_never_overwritten(self):
        for x in (0, 10):
            for existing in (False, True):
                with self.subTest(x=x, existing=existing):
                    self.client = Fake()
                    self.client.data["gko"] = rectangle(x, 0)
                    if existing:
                        self.client.profile = self.client.data["gko"]
                    service, req = self.prepare("prepare_origin")
                    native = self.client.checked_com

                    def change_profile(cmd, **params):
                        answer = native(cmd, **params)
                        if cmd == "sel_change_sym":
                            self.client.profile = rectangle(20)
                        return answer

                    self.client.checked_com = change_profile
                    result = service.run(req)
                    self.assertFalse(result.ok)
                    self.assertEqual(result.completed, ("tidy_outline",))
                    self.assertIn("Profile", result.message)
                    self.assertNotIn("sel_move", self.client.log)
                    self.assertNotIn("sel_create_profile", self.client.log)
                    self.assertEqual(self.client.profile, rectangle(20))

    def test_recheck_after_manual_repair(self):
        self.client.data["gko"] += "\n#L 3 8 4 9 r100 P 0"
        service, req = self.prepare("prepare_origin")
        failed = service.run(req)
        self.client.data["gko"] = rectangle(0, 0).replace("r100", "r1")
        req = replace(req, completed=failed.completed)
        preview = service.preview(req)
        self.assertTrue(preview.ok)
        self.client.log.clear()
        self.assertTrue(service.run(replace(req, token=preview.token)).ok)
        self.assertNotIn("sel_move", self.client.log)
        self.assertNotIn("sel_delete", self.client.log)

    def test_repair_stray_to_left_of_board_rechecks_tidy_then_moves_once(self):
        for symbol in ("r1", "r100"):
            with self.subTest(symbol=symbol):
                self.client = Fake()
                self.client.data["gko"] += "\n#L -3 -4 -2 -3 r100 P 0"
                service, req = self.prepare("prepare_origin")
                failed = service.run(req)
                self.assertFalse(failed.ok)
                self.assertEqual(failed.completed, ("tidy_outline",))
                self.assertFalse(self.client.moves)
                self.client.data["gko"] = rectangle().replace("r100", symbol)
                req = replace(req, completed=failed.completed)
                preview = service.preview(req)
                self.assertTrue(preview.ok, preview)
                self.assertEqual((preview.dx, preview.dy), (-1, -2))
                self.client.log.clear()
                result = service.run(replace(req, token=preview.token))
                self.assertTrue(result.ok, result)
                self.assertEqual(self.client.log.count("sel_change_sym"), int(symbol != "r1"))
                self.assertEqual(self.client.moves, [(("gko", "top"), "gko", {"dx": "-1", "dy": "-2"})])
                self.assertEqual(bounds(read_edges(self.client.profile)), (0, 0, 4, 4))
                self.assertEqual(self.client.log.count("sel_create_profile"), 1)

    def test_preview_does_not_reopen_same_step(self):
        self.client.selected = rectangle()
        self.client.open_step = lambda *_: self.fail("同一 Step 被重新打开")
        self.client.preserve_editor_state = lambda *_: self.fail("预览修改显示状态")
        self.prepare("zero_point")
        self.assertEqual(self.client.selected, rectangle())

    def test_interior_feature_missed_despite_valid_limits_rolls_back(self):
        self.client.data["top"] += "\n#L 6 3 7 4 r100 P 0"
        original = self.client.data.copy()
        service, req = self.prepare("zero_point")
        native = self.client.checked_com

        def partial(cmd, **params):
            answer = native(cmd, **params)
            if cmd == "sel_move" and "top" in self.client.targets:
                self.client.data["top"] = self.client.data["top"].rsplit("\n", 1)[0] + "\n#L 6 3 7 4 r100 P 0"
            return answer

        self.client.checked_com = partial
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("已复核恢复", result.message)
        self.assertEqual(self.client.data, original)

    def test_step_switch_retains_recovery_data(self):
        service, req = self.prepare("zero_point")
        native = self.client.checked_com

        def swap(cmd, **params):
            answer = native(cmd, **params)
            if cmd == "sel_move":
                self.client.get_active_context = lambda **_: ("job", "edit")
            return answer

        self.client.checked_com = swap
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertTrue(any(k.startswith("xytd_bk_") for k in self.client.data))
        self.assertNotIn("sel_delete", self.client.log)

    def test_reselect_on_resume_when_origin_lost(self):
        self.client.data["gko"] = (rectangle(-9) + "\n" + rectangle(0, 0)).replace("r100", "r1")
        service = OriginGeometryService(self.client, action="prepare_origin")
        result = service.preview(OriginRequest("job", "orig", "prepare_origin", outline="gko",
                                               completed=("tidy_outline", "zero_point")))
        self.assertFalse(result.ok)
        self.assertIn("重新选择", result.message)
        self.assertNotIn("sel_move", self.client.log)

    def test_inner_cutout_in_multiple_boards(self):
        self.client.selected = rectangle(2, 3, 1)
        self.client.data["gko"] += "\n" + self.client.selected + "\n" + rectangle(10)
        service = OriginGeometryService(self.client, action="build_profile")
        req = OriginRequest("job", "orig", "build_profile", outline="gko")
        self.assertFalse(service.preview(req).ok)
        self.client.selected = rectangle(10)
        self.assertTrue(service.preview(req).ok)
