"""Drawing publish cases."""

from unittest.mock import patch
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.ui.contracts import MakeDwgResult

if __package__:
    from .drawing_fake import bounds
else:
    from drawing_fake import bounds


class _DrawingPublishCases:
    def test_first_publish_failure_after_create_rolls_back_empty_target(self):
        send = self.cam.com

        def fail_clear(command, **params):
            if command == "clear_layers" and "edit-dwg" in self.cam.special_layers:
                return "17", "clear failed"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail_clear):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("clear failed", result.message)
        self.assertEqual(self.cam.special_layers, {"gko"})

    def test_first_drawing_never_publishes_partial_layout(self):
        send = self.cam.com

        def fail_second(command, **params):
            if command == "sel_move_other" and self.cam.params(command):
                return "37", "second move failed"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail_second):
            result = self.generate("a", "b")
        self.assertFalse(result.ok)
        self.assertIn("second move failed", result.message)
        self.assertEqual(self.cam.special_layers, {"gko"})
        self.assertNotIn("edit-dwg", self.cam.contents)
        self.assertNotIn({"layer": "edit-dwg"}, self.cam.params("delete_layer"))

    def test_first_drawing_rolls_back_both_targets_on_display_failure(self):
        self.cam.errors["zoom_home", None] = ("17", "zoom error")
        result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("zoom error", result.message)
        self.assertEqual(self.cam.special_layers, {"gko"})
        self.assertEqual([p["layer"] for p in self.cam.params("delete_layer") if "dwg" in p["layer"]],
                         ["edit-dwg-frame", "edit-dwg"])

    def test_incomplete_surface_with_matching_histogram_stops_before_rebuild(self):
        self._manually_adjusted()
        for bad in ("#S P 0", "#S P 0\n#OB 0 0 I\n#OS 1 0\n#OE", "#S P 0\n#SE",
                    "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4",
                    "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#SE",
                    "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OE\n#OB 1 1 H\n#OC 1 1 2 1 Y",
                    "#S P 0\n#OB 0 0 I\n#OS 1 0\n#OE\n#SE",
                    "#S P 0\n#OB 0 0 I\n#OC 0 0 1 0 WRONG\n#OE\n#SE",
                    "#P 0 0 r10 P 0 0 N\n#SE", "#L nan 0 1 2 r10 P 0"):
            with self.subTest(bad=bad):
                self.cam.contents["edit-dwg"] = [bad]
                result = self.generate("a")
                self.assertFalse(result.ok)
                self.assertEqual(self.cam.contents["edit-dwg"], [bad])
                self.assertFalse(self.cam.params("create_layer"))
                self.assertFalse(self.cam.params("sel_delete"))

    def test_draft_accepts_closed_surfaces_without_se_before_next_surface_and_line(self):
        surfaces = [
            "#S P 0 ;.tag=keep\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OS 0 4\n#OE\n"
            "#OB 1 1 H\n#OC 1 1 1.5 1 Y\n#OE",
            "#S N 0\n#OB 5 5 I\n#OS 6 5\n#OS 5 6\n#OE",
        ]
        self.cam.contents["a"] = surfaces.copy()
        result = self.generate("a")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], surfaces + self.cam.contents["gko"])

    def test_closed_surface_without_se_at_end_can_be_backed_up_and_replaced(self):
        self._manually_adjusted()
        self.cam.contents["edit-dwg"] = ["#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OE"]
        result = self.generate("a")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], self.cam.contents["a"] + self.cam.contents["gko"])

    def test_open_hole_before_next_feature_stops_draft_before_replacement(self):
        previous = self._manually_adjusted()
        self.cam.contents["a"] = [
            "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OE\n#OB 1 1 H\n#OC 1 1 2 1 Y",
        ]
        result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("42new 面图元", result.message)
        self.assertIn("第 8 条 L，前一条 OC", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertEqual(self.cam.special_layers, {"gko", *previous})
        for layer, rows in previous.items():
            self.assertEqual(self.cam.contents[layer], rows)

    def test_valid_surface_with_hole_can_be_backed_up_and_replaced(self):
        self._manually_adjusted()
        self.cam.contents["edit-dwg"] = [
            "#S P 0\n#OB 0 0 I\n#OS 4 0\n#OS 4 4\n#OS 0 4\n#OE\n"
            "#OB 1 1 H\n#OC 2 1 1.5 1 Y\n#OS 1 1\n#OE\n#SE"]
        result = self.generate("a")
        self.assertTrue(result.ok, result.message)

    def test_empty_export_and_cleanup_failure_preserve_generated_layers(self):
        req = self._cleanup_request()
        with patch.dict(self.cam.export_data, {"edit-dwg.dxf": b""}):
            self.assertFalse(self.service.export_dwg(req).ok)
        self.assertFalse(self.cam.params("sel_delete"))
        previous = {layer: list(self.cam.contents[layer]) for layer in ("edit-dwg", "edit-dwg-frame")}
        send = self.cam.com

        def fail_frame(command, **params):
            if command == "delete_layer" and params["layer"] == "edit-dwg-frame":
                return "11", "locked"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail_frame):
            result = self.service.export_dwg(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.cleaned)
        self.assertIn("locked", result.message)
        for name, rows in previous.items():
            self.assertEqual(self.cam.contents[name], rows)

    def test_wrong_temporary_isolation_stops_before_copying_outline(self):
        send = self.cam.com

        def wrong_outline(command, **params):
            if command == "get_affect_layer" and self.cam.affected == {"42gko"}:
                return "0", "42gko gko"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=wrong_outline):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("影响层", result.message)
        self.assertEqual(self.cam.params("sel_copy_other")[0]["target_layer"], "42gko")
        self.assertFalse(self.cam.params("sel_all_feat"))
        self.assertFalse(self.cam.params("sel_move_other"))
        self.assertFalse(self.cam.params("clip_area_end"))

    def test_cleanup_rechecks_live_step_after_file_delivery(self):
        req = self._cleanup_request(frame=False)
        service = MakeDwgService(self.cam, pid=42)
        self.cam.get_active_context.side_effect = [("JobX", "edit"), ("JobX", "set")]
        result = service.export_dwg(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.cleaned)
        self.assertIn("已切换", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertTrue(self.cam.contents["edit-dwg"])

    def test_profile_read_failure_cannot_create_even_a_first_drawing(self):
        info = self.cam.do_info

        def read_field(args, units):
            if "PROF_LENGTH" in args:
                raise RuntimeError("PROFILE query failed")
            return info(args, units)

        with patch.object(self.cam, "do_info", side_effect=read_field):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("query failed", result.message)
        self.assertFalse(self.cam.params("create_layer"))
        self.assertFalse(self.cam.params("sel_copy_other"))

    def test_landscape_grid_and_finish(self):
        names = ("a", "b", "mask", "pi-b", "gko")
        result = self.generate(*names)
        self.assertRegex(result.canvas_digest, r"^[0-9a-f]{64}$")
        self.assertEqual(result, MakeDwgResult(True, "edit-dwg", ("b", "gko", "a", "mask", "pi-b"),
                                               "单体图生成完成", False, canvas_digest=result.canvas_digest,
                                               created_layers=("edit-dwg",)))
        self.assertEqual(self.cam.calls[:5], [
            ("info", ("-t matrix -e JobX/matrix -d ROW -p name+context+layer_type+side", "mm")),
            ("open_entity", dict(name="edit", type="step", iconic="no", job="JobX")),
            ("get_units", {}), ("affected_layer", dict(affected="no", mode="all")), ("clear_layers", {}),
        ])
        self.assertEqual([args.split()[5] for args, _ in self.cam.params("info")], [
            "ROW", "PROF_LENGTH", *(["LIMITS"] * 6), "ROW", *(["FEAT_HIST"] * 4),
        ])
        self.assertEqual([args.split()[3].split("/")[-1] for args, _ in self.cam.params("features")],
                         ["42new", "edit-dwg", "edit-dwg", "edit-dwg"])
        self.assertEqual(self.cam.params("sel_copy_other")[-1]["target_layer"], "edit-dwg")
        self.assertEqual(self.cam.params("sel_change_sym"), [dict(symbol="r10", reset_angle="no")])
        self.assertEqual(self.cam.params("sel_transform"), [
            dict(x_offset=0, mode="anchor", angle=0, x_scale=1, y_offset=0, y_scale=1,
                 x_anchor=40, oper="mirror", duplicate="no", y_anchor=25)
        ])
        self.assertEqual(self.cam.params("sel_surf2outline"), [{"width": 0}])
        self.assertEqual(self.cam.params("sel_move_other"), [
            dict(rotation=0, x_anchor=0, dy=dy, mirror="none", target_layer="42new",
                 dx=dx, invert="no", y_anchor=0, size=0)
            for dx, dy in [(0, 0), (236, 0), (0, -70), (236, -70), (0, -140)]
        ])
        self.assertEqual(self.cam.selection_writes, [
            ("sel_transform", {"42_2"}), ("sel_surf2outline", {"42_3"}),
            *[("sel_move_other", {name}) for name in ("42_2", "42_5", "42", "42_3", "42_4")],
        ])
        self.assertEqual(self.cam.work_layer, "edit-dwg")
        self.assertFalse(self.cam.affected)
        end = self.cam.calls.index(("zoom_home", {}))
        self.assertEqual(self.cam.calls[end-2:], [
            ("display_layer", dict(number=1, name="edit-dwg", display="yes")),
            ("work_layer", {"name": "edit-dwg"}), ("zoom_home", {}),
            ("VOF", {}), ("delete_layer", {"layer": "42new"}), ("VON", {}),
        ])
        publish = self.cam.calls.index(("get_units", {}), 3) + 1
        self.assertEqual(self.cam.calls[publish-11:publish], [
            ("affected_layer", dict(affected="no", mode="all")), ("clear_layers", {}),
            ("VOF", {}), *[("delete_layer", {"layer": name})
                           for name in ("42gko", "42", "42_2", "42_3", "42_4", "42_5")],
            ("VON", {}), ("get_units", {}),
        ])

    def test_portrait_mirror_before_rotation(self):
        self.cam.outline = bounds(20, 80)
        result = self.generate("b", "a")
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.rotated_90)
        transforms = self.cam.params("sel_transform")
        self.assertEqual([(p["oper"], p["angle"]) for p in transforms],
                         [("mirror", 0), ("rotate", 90), ("rotate", 90)])
        self.assertTrue(all((p["x_anchor"], p["y_anchor"]) == (0, 45) for p in transforms))
        self.assertFalse(self.cam.params("sel_surf2outline"))

    def test_square_and_individual_cell_limits(self):
        self.cam.outline = bounds(10, 10)
        self.cam.cells = [bounds(10, 10), bounds(23.1234567, 11), bounds(18, 5), bounds(12, 16)]
        result = self.generate("a", "c", "d", "e")
        self.assertTrue(result.ok, result.message)
        self.assertFalse(self.cam.params("sel_transform"))
        self.assertEqual([(p["dx"], p["dy"]) for p in self.cam.params("sel_move_other")],
                         [(0, 0), (76.677231, -1), (0, -31), (76.677231, -42)])

    def test_rebuild_existing_layers(self):
        originals = {"edit-dwg", "42", "42gko", "42frm", "42frm.frame"}
        self.cam.special_layers.update(originals)
        self.cam.contents["edit-dwg"] = ["#P 0 1 r50 P 0 0 N"]
        result = self.generate("a")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.cam.special_layers, originals | {"gko"})
        self.assertFalse(originals.intersection(p["layer"] for p in self.cam.params("delete_layer")))
        self.assertEqual(self.cam.contents["edit-dwg"], self.cam.contents["a"] + self.cam.contents["gko"])
        commands = [c for c, _ in self.cam.calls]
        self.assertLess(commands.index("sel_move_other"), commands.index("sel_delete"))
        self.assertEqual(self.cam.work_layer, "edit-dwg")

    def test_middle_failure_and_cleanup_failure(self):
        self.cam.errors["sel_move_other", None] = ("37", "failed")
        self.cam.errors["delete_layer", "42gko"] = ("9", "locked")
        with self.assertLogs("xytd_cam", "ERROR"):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertEqual(result.output_layer, "edit-dwg")
        self.assertRegex(result.message, "sel_move_other.*37")
        self.assertIn("locked", result.message)
        self.assertEqual(self.cam.calls[-8:], [
            ("VOF", {}), ("delete_layer", {"layer": "42gko"}),
            ("delete_layer", {"layer": "42"}), ("VON", {}), ("get_units", {}),
            ("VOF", {}), ("delete_layer", {"layer": "42new"}), ("VON", {}),
        ])

    def test_bad_limits_cleanup(self):
        self.cam.outline = {}
        with self.assertLogs("xytd_cam.modules.makedwg", "ERROR"):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("LIMITS", result.message)
        self.assertEqual(self.cam.calls[-5:], [("VON", {}), ("get_units", {}), ("VOF", {}),
                                               ("delete_layer", {"layer": "42new"}), ("VON", {})])
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": "42gko"}, {"layer": "42new"}])

    def test_rebuild_invalid_gko_never_touches_existing_canvas_or_frame(self):
        originals = {"edit-dwg", "edit-dwg-frame"}
        current = self.cam.special_layers | originals
        for outline in ({}, bounds(0, 10), bounds(10, 0)):
            with self.subTest(outline=outline):
                self.cam.special_layers = current.copy()
                self.cam.contents.update({"edit-dwg": ["#P 2 3 r10 P 0 0 N ;.manual=yes"],
                                          "edit-dwg-frame": ["#L 0 0 20 0 r30 P 0"]})
                self.cam.calls.clear()
                self.cam.outline = outline
                result = self.generate("a")
                self.assertFalse(result.ok)
                self.assertIn("LIMITS", result.message)
                self.assertEqual(self.cam.special_layers, current)
                self.assertEqual(self.cam.contents["edit-dwg"], ["#P 2 3 r10 P 0 0 N ;.manual=yes"])
                self.assertEqual(self.cam.contents["edit-dwg-frame"], ["#L 0 0 20 0 r30 P 0"])
                self.assertFalse([p for command, p in self.cam.calls if command in
                                  ("delete_layer", "create_layer", "sel_copy_other", "sel_move_other")
                                  and (p.get("layer") or p.get("target_layer")) in originals])
