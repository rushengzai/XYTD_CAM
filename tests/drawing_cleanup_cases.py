"""Drawing cleanup cases."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from test_makedwg_frame import genesis_dxf
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.ui.contracts import MakeDwgExportRequest, MakeDwgRequest

if __package__:
    from .drawing_fake import bounds
else:
    from drawing_fake import bounds


class _DrawingCleanupCases:
    def _cleanup_request(self, frame=True):
        result = self.generate("a", add_frame=frame)
        self.assertTrue(result.ok, result.message)
        self.cam.calls.clear()
        self.cam.export_names = ("edit-dwg.dxf",)
        self.cam.export_data["edit-dwg.dxf"] = genesis_dxf()
        return MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False,
                                    canvas_digest=result.canvas_digest,
                                    frame_digest=result.frame_digest, created_layers=result.created_layers)

    def test_export_deletes_only_new_matrix_layers_after_delivery(self):
        req = self._cleanup_request()
        self.assertTrue(self.service.export_dwg(replace(req, cleanup_after_export=False)).ok)
        self.assertFalse(self.cam.params("sel_delete"))
        second = genesis_dxf(seed="BB")
        self.cam.export_data["edit-dwg.dxf"] = second
        result = self.service.export_dwg(req)
        self.assertTrue(result.ok and result.cleaned, result.message)
        delivered = Path(result.exported_file).read_bytes()
        self.assertIn(b"XYTD_DIM", delivered)
        self.assertIn(b"91.25", delivered)
        self.assertEqual(result.deleted_layers, ("edit-dwg-frame", "edit-dwg"))
        for name in result.deleted_layers:
            self.assertNotIn(name, self.cam.special_layers)
            self.assertNotIn(name, self.cam.contents)
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": n} for n in result.deleted_layers])
        self.assertFalse(self.cam.params("sel_delete"))

    def test_cleanup_deletes_both_owned_layers_despite_manual_edits(self):
        req = self._cleanup_request()
        self.cam.contents["edit-dwg-frame"].append("#P 0 0 r10 P 0 0 N")
        self.cam.contents["edit-dwg"].append("#P 5 5 r10 P 0 0 N")
        result = self.service.export_dwg(req)
        self.assertTrue(result.ok and result.cleaned, result.message)
        self.assertEqual(result.deleted_layers, ("edit-dwg-frame", "edit-dwg"))
        for name in result.deleted_layers:
            self.assertNotIn(name, self.cam.contents)
            self.assertNotIn(name, self.cam.special_layers)
        self.assertNotIn("已保留微调", result.message)
        self.assertFalse(self.cam.params("sel_delete"))

    def test_smt_cleanup_still_preserves_modified_reference(self):
        silk, paste, frame = "edit-smt-silk", "edit-smt-paste", "edit-smt-frame"
        self.cam.special_layers.update((silk, paste, frame))
        self.cam.contents[silk] = ["#L 0 0 10 0 r10 P 0"]
        self.cam.contents[paste] = ["#L 1 1 11 1 r10 P 0"]
        self.cam.contents[frame] = ["#L 0 0 11 0 r10 P 0"]
        self.cam.export_names = (f"{silk}.dxf",)
        self.cam.export_data[f"{silk}.dxf"] = genesis_dxf(layers=(silk, paste))
        req = MakeDwgExportRequest("JobX", "edit", silk, str(self.scratch), False, frame_variant="smt",
                                   output_layers=(silk, paste),
                                   canvas_digest="generated", frame_digest="previous",
                                   created_layers=(silk, paste, frame))
        result = self.service.export_dwg(req)
        self.assertTrue(result.ok and result.cleaned, result.message)
        self.assertEqual(Path(result.exported_file).name, "JOBX-贴片图.dxf")
        self.assertEqual(result.deleted_layers, (silk, paste))
        self.assertIn("已保留微调", result.message)
        self.assertIn(frame, self.cam.special_layers)
        self.assertNotIn(silk, self.cam.special_layers)
        self.assertNotIn(paste, self.cam.special_layers)

    def test_cleanup_skips_unverified_or_shared_matrix_layers(self):
        req = self._cleanup_request(frame=False)
        for i, request in enumerate((replace(req, canvas_digest=""), replace(req, created_layers=("a",)), req)):
            self.cam.export_data["edit-dwg.dxf"] = genesis_dxf(seed=f"C{i}")
            if request == req:
                self.cam.other_step_counts["edit-dwg"] = "1"
            result = self.service.export_dwg(request)
            self.assertTrue(result.ok, result.message)
            self.assertFalse(result.cleaned)
            self.assertIn("清理未完成", result.message)
        self.assertFalse(self.cam.params("delete_layer"))
        self.assertTrue(self.cam.contents["edit-dwg"])

    def test_cleanup_preserves_preexisting_matrix_rows(self):
        self.cam.special_layers.add("edit-dwg")
        self.cam.contents["edit-dwg"] = ["#L 10 10 50 50 r10 P 0"]
        req = self._cleanup_request()
        self.assertEqual(req.created_layers, ("edit-dwg-frame",))
        result = self.service.export_dwg(req)
        self.assertTrue(result.cleaned, result.message)
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": "edit-dwg-frame"}])
        self.assertTrue(self.cam.contents["edit-dwg"])

    def test_edits_during_unlabelled_export_do_not_prevent_owned_layer_deletion(self):
        req = self._cleanup_request()
        send = self.cam.com

        def edit(command, **params):
            reply = send(command, **params)
            if command == "output":
                self.cam.contents["edit-dwg"].append("#P 5 5 r10 P 0 0 N")
            return reply

        with patch.object(self.cam, "com", side_effect=edit):
            result = self.service.export_dwg(req)
        self.assertTrue(result.ok)
        self.assertTrue(result.cleaned, result.message)
        self.assertEqual(result.deleted_layers, ("edit-dwg-frame", "edit-dwg"))
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": n} for n in result.deleted_layers])

    def test_layer_delete_requires_readback_and_stops_before_next_layer(self):
        req = self._cleanup_request()
        send = self.cam.com

        def no_effect(command, **params):
            if command == "delete_layer":
                self.cam.calls.append((command, params))
                return "0", ""
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=no_effect):
            result = self.service.export_dwg(req)
        self.assertTrue(result.ok)
        self.assertFalse(result.cleaned)
        self.assertIn("删除未确认", result.message)
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": "edit-dwg-frame"}])
        self.assertEqual(result.deleted_layers, ())
        self.assertTrue(self.cam.contents["edit-dwg"])

    def test_export_switch_after_frame_deletion_does_not_delete_canvas(self):
        req = self._cleanup_request()
        service = MakeDwgService(self.cam, pid=42)
        self.cam.get_active_context.side_effect = lambda **kw: (
            "JobX", "set" if self.cam.params("delete_layer") else "edit")
        result = service.export_dwg(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.cleaned)
        self.assertEqual(result.deleted_layers, ("edit-dwg-frame",))
        self.assertIn("已切换", result.message)
        self.assertTrue(self.cam.contents["edit-dwg"])
        self.assertTrue(Path(result.exported_file).is_file())

    def test_invalid_dxf_preserves_previous_file_and_skips_requested_cleanup(self):
        req = self._cleanup_request()
        old = self.scratch / "JOBX-单体图.dxf"
        original = genesis_dxf(seed="AF")
        old.write_bytes(original)
        layers = {name: list(self.cam.contents[name]) for name in ("edit-dwg", "edit-dwg-frame")}
        self.cam.export_data["edit-dwg.dxf"] = genesis_dxf()[:-10]
        result = self.service.export_dwg(req)
        self.assertFalse(result.ok)
        self.assertIn("EOF", result.message)
        self.assertFalse(result.cleaned)
        self.assertEqual(old.read_bytes(), original)
        self.assertFalse(self.cam.params("sel_delete"))
        for name, rows in layers.items():
            self.assertEqual(self.cam.contents[name], rows)

    def test_invalid_entities_cannot_replace_old_file_or_trigger_cleanup(self):
        request = self._cleanup_request()
        original = genesis_dxf()
        start = original.index(b"  0\r\nLINE\r\n")
        end = original.index(b"  0\r\nENDSEC\r\n", start)
        saved = {name: list(self.cam.contents[name]) for name in ("edit-dwg", "edit-dwg-frame")}
        for sorted_output in (False, True):
            folder = self.scratch / "A0" / "DWG" if sorted_output else self.scratch
            folder.mkdir(parents=True, exist_ok=True)
            old = folder / "JOBX-单体图.dxf"
            old.write_bytes(original)
            for frame in (False, True):
                for record in (b"  0\r\nLINE\r\n", b"  0\r\nENDTAB\r\n",
                               original[start:end].replace(b"91.25", b"nan"),
                               original[start:end] + b"  0\r\nLINE\r\n"):
                    with self.subTest(auto_sort=sorted_output, frame=frame, record=record):
                        self.cam.export_data["edit-dwg.dxf"] = original[:start] + record + original[end:]
                        result = self.service.export_dwg(replace(request, auto_sort=sorted_output, add_frame=frame))
                        self.assertFalse(result.ok)
                        self.assertFalse(result.cleaned)
                        self.assertEqual(old.read_bytes(), original)
                        for name, data in saved.items():
                            self.assertEqual(self.cam.contents[name], data)
                        self.assertFalse(self.cam.params("sel_delete"))

    def test_incomplete_matrix_blocks_preview_and_generation_before_writes(self):
        req = MakeDwgRequest("JobX", "edit", ("a", "b", "mask"), False)
        for column in ("gROWlayer_type", "gROWside"):
            with self.subTest(column=column), patch.dict(self.cam.matrix, {column: ["top"]}):
                for operation in (self.service.preview_layout, self.service.run):
                    result = operation(req)
                    self.assertFalse(result.ok)
                    self.assertIn(column, result.message)
        self.assertEqual({key for key, _ in self.cam.calls}, {"info"})

    def test_switch_after_temporary_creation_stops_before_copy(self):
        self.service = MakeDwgService(self.cam, pid=42)
        active = self.cam.get_active_context
        active.side_effect = None
        active.return_value = ("JobX", "edit")
        send = self.cam.com
        after_switch = []

        def switch(command, **params):
            if active.return_value[1] == "set":
                after_switch.append(command)
            reply = send(command, **params)
            if command == "create_layer" and params["layer"] == "42":
                active.return_value = ("JobX", "set")
            return reply

        with patch.object(self.cam, "com", side_effect=switch):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("已切换", result.message)
        self.assertFalse(set(after_switch) & {"sel_copy_other", "affected_layer", "delete_layer", "clear_layers"})

    def test_copy_refuses_extra_affected_layer_before_first_write(self):
        self.cam.errors["get_affect_layer", None] = ("0", "gko other")
        result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("复制来源", result.message)
        self.assertFalse(self.cam.params("sel_copy_other"))
        self.assertEqual(self.cam.special_layers, {"gko"})

    def test_export_cleanup_cannot_delete_other_affected_layers(self):
        request = self._cleanup_request()
        original = list(self.cam.contents["a"])
        self.cam.affected.add("a")
        result = self.service.export_dwg(request)
        self.assertTrue(result.cleaned, result.message)
        self.assertEqual(self.cam.contents["a"], original)

    def test_switch_after_creating_draft_stops_before_outline(self):
        self.service = MakeDwgService(self.cam, pid=42)
        active = self.cam.get_active_context
        active.side_effect = None
        active.return_value = ("JobX", "edit")
        send = self.cam.com

        def switch(command, **params):
            reply = send(command, **params)
            if command == "create_layer" and params["layer"] == "42new":
                active.return_value = ("JobY", "edit")
            return reply

        with patch.object(self.cam, "com", side_effect=switch):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("42new", result.message)
        self.assertEqual([p["layer"] for p in self.cam.params("create_layer")], ["42new"])
        self.assertFalse(self.cam.params("delete_layer"))

    def test_live_generation_avoids_adjacent_queries_but_checks_each_write_boundary(self):
        self.service = MakeDwgService(self.cam, pid=42)

        def current(**kwargs):
            self.assertTrue(kwargs["live"])
            self.cam.calls.append(("live", {}))
            return "JobX", "edit"

        self.cam.get_active_context.side_effect = current
        for stage in ("first", "rebuild"):
            with self.subTest(stage=stage):
                self.cam.calls.clear()
                result = self.generate("a", "b")
                self.assertTrue(result.ok, result.message)
                commands = [name for name, _ in self.cam.calls]
                self.assertNotIn(("live", "live"), list(zip(commands, commands[1:])))
                for i, name in enumerate(commands):
                    if name in ("create_layer", "sel_copy_other", "sel_delete"):
                        self.assertEqual(commands[i - 1], "live")
                    if name == "sel_copy_other":
                        self.assertEqual(commands[i - 2], "get_affect_layer")
                        self.assertEqual(commands[i + 1], "live")
                self.assertEqual(commands.count("features"), 2 if stage == "first" else 5)

    def test_preview_reuses_only_its_own_gko_bounds_without_profile(self):
        req = MakeDwgRequest("JobX", "edit", ("gko", "a"), False, clip_outside=False)
        for width, length in ((100, 0), (120, 0), (140, 200)):
            self.cam.calls.clear()
            self.cam.outline = bounds(width, 50)
            self.cam.profile_length = length
            with patch("xytd_cam.modules.stretch_edge._find_profile_path", return_value=None):
                result = self.service.preview_layout(req)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(result.outline_width, width)
            limits = [args for args, _ in self.cam.params("info") if args.endswith(" -d LIMITS")]
            self.assertEqual(sum("/gko " in args for args in limits), 1)
            self.assertEqual(sum("/a " in args for args in limits), 1)
            self.assertEqual({cmd for cmd, _ in self.cam.calls}, {"info"} if length else {"info", "features"})

    def test_switch_mid_cleanup_leaves_remaining_layers_on_original_page(self):
        self.service = MakeDwgService(self.cam, pid=42)
        active = self.cam.get_active_context
        active.side_effect = None
        active.return_value = ("JobX", "edit")
        send = self.cam.com

        def switch(command, **params):
            reply = send(command, **params)
            if command == "delete_layer":
                active.return_value = ("JobY", "edit")
            return reply

        with patch.object(self.cam, "com", side_effect=switch):
            result = self.generate("a", "b")
        self.assertFalse(result.ok)
        self.assertIn("42_2", result.message)
        self.assertIn("42new", result.message)
        self.assertEqual(self.cam.params("delete_layer"), [{"layer": "42gko"}])
