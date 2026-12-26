from dataclasses import replace
import re
import unittest

if __package__:
    from .fakes import EditorFake, FakeTransport, isolate_step_naming
else:
    from fakes import EditorFake, FakeTransport, isolate_step_naming

from xytd_cam.modules.origin_operations import OriginOperationsService
from xytd_cam.ui.contracts import LayerMeta, OriginRequest

if __package__:
    from .origin_operation_fake import OperationsFake
else:
    from origin_operation_fake import OperationsFake
if __package__:
    from .origin_copy_cases import _OriginCopyCases
else:
    from origin_copy_cases import _OriginCopyCases


class OriginOperationTests(_OriginCopyCases, unittest.TestCase):
    def setUp(self):
        isolate_step_naming(self)
        self.client = OperationsFake()

    def tool(self, name, layers=(), target=""):
        return (OriginOperationsService(self.client, action=name),
                OriginRequest("JobX", "orig", name, layers=layers, target=target))

    def test_restore_does_not_modify_the_newly_active_page(self):
        from xytd_cam.modules.origin_common import require_active

        notes = []
        with self.client.preserve_editor_state(notes, guard=lambda: require_active(self.client, "JobX", "orig")):
            with self.client.isolated_layer_scope("inner", errors=notes):
                self.client.active = ("another", "orig")
                self.client.commands.clear()
        self.assertEqual(self.client.commands, [])
        self.assertIn("无法确认原编辑页面", notes[0])
        with self.client.preserve_editor_state(notes):
            pass
        self.assertIn("work_layer", [cmd for cmd, _ in self.client.commands])

    def test_copy_refuses_any_existing_unit(self):
        service, request = self.tool("copy_edit", target="edit")
        preview = service.preview(request)
        self.assertTrue(preview.ok, preview.message)
        self.client.steps += ("PCS",)
        self.assertFalse(service.run(replace(request, token=preview.token)).ok)
        self.assertFalse(any(c == "copy_entity" for c, _ in self.client.commands))

    def test_copy_creates_target_then_opens(self):
        service, request = self.tool("copy_edit", target="edit")
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.active, ("JobX", "edit"))
        self.assertFalse(any(c == "matrix_move_col" for c, _ in self.client.commands))

    def test_copy_inserts_after_source_preserving_other_columns(self):
        self.client.steps = ("ref", "orig", "set", "pnl")
        service, request = self.tool("copy_edit", target="edit")
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.steps, ("ref", "orig", "edit", "set", "pnl"))
        self.assertIn(("matrix_move_col", dict(job="JobX", matrix="matrix", col=5, ins_col=3)),
                      self.client.commands)

    def test_copy_checks_matrix_after_move(self):
        self.client.steps = ("orig", "pnl")
        native = self.client.com

        def ignore_move(command, **params):
            if command == "matrix_move_col":
                return "0", ""
            return native(command, **params)

        self.client.com = ignore_move
        service, request = self.tool("copy_edit", target="edit")
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertFalse(result.ok)
        self.assertIn("矩阵列顺序", result.message)
        self.assertEqual(self.client.active, ("JobX", "orig"))

    def test_delete_only_confirmed_subset(self):
        service, request = self.tool("delete_plus_layers", ("gko+++",))
        for name in ("gko++++", "t+++backup", "inner"):
            self.assertFalse(service.preview(replace(request, layers=(name,))).ok)
        preview = service.preview(request)
        self.assertTrue(preview.requires_confirmation)
        result = service.run(replace(request, token=preview.token, confirmed=True))
        self.assertTrue(result.ok, result.message)
        self.assertIn("t+++", self.client.features)
        self.assertNotIn("gko+++", self.client.features)

    def test_delete_stale_graphics(self):
        service, request = self.tool("delete_plus_layers", ("t+++",))
        preview = service.preview(request)
        self.client.features["t+++"] = "#P 0 0 r300"
        self.assertTrue(service.run(replace(request, token=preview.token, confirmed=True)).stale)
        self.assertIn("t+++", self.client.features)

    def test_delete_rechecks_same_count_graphics_on_another_step_during_run(self):
        self.client.steps += ("pnl",)
        service, req = self.tool("delete_plus_layers", ("t+++",))
        preview = service.preview(req)
        self.assertTrue(preview.ok, preview.message)
        original = self.client.do_info
        read = self.client.do_info_text
        changed = False

        def info(args, units):
            nonlocal changed
            result = original(args, units=units)
            if "/pnl/t+++ -d FEAT_HIST" in args:
                changed = True
            return result

        def features(args, units):
            if changed and "/pnl/t+++ -d FEATURES" in args:
                return "#L 0 0 1 2 r100 P 0"
            return read(args, units=units)

        self.client.do_info = info
        self.client.do_info_text = features
        result = service.run(replace(req, token=preview.token, confirmed=True))
        self.assertTrue(changed)
        self.assertFalse(result.ok)
        self.assertIn("图形已变化", result.message)
        self.assertNotIn("delete_layer", [cmd for cmd, _ in self.client.commands])

    def test_delete_requires_complete_boundary_in_each_step_and_detects_shape_change(self):
        self.client.steps += ("pnl",)
        service, req = self.tool("delete_plus_layers", ("gko+++",))
        native = self.client.do_info_text
        surface = "#S P 0"
        self.client.do_info_text = lambda args, units: surface if "/pnl/" in args else native(args, units)
        self.assertFalse(service.preview(req).ok)
        surface += "\n#OB 0 0 I\n#OS 1 0\n#OS 0 1\n#OS 0 0\n#OE\n#SE"
        preview = service.preview(req)
        self.assertTrue(preview.ok, preview.message)
        self.assertTrue(service.run(replace(req, token=preview.token)).requires_confirmation)
        self.assertIn("gko+++", self.client.features)
        surface = surface.replace("OS 0 1", "OS 0 2")
        self.assertTrue(service.run(replace(req, token=preview.token, confirmed=True)).stale)
        surface = "#S P 0"
        self.assertFalse(service.run(replace(req, token=preview.token, confirmed=True)).ok)
        self.assertNotIn("delete_layer", [c for c, _ in self.client.commands])

    def test_delete_rejects_truncated_features(self):
        service, req = self.tool("delete_plus_layers", ("gko+++",))
        self.client.do_info = lambda args, units: {"gFEAT_HISTtotal": "2"}
        self.assertFalse(service.preview(req).ok)

    def test_delete_rejects_wrong_layer_or_unknown_record_even_with_unchanged_counts(self):
        service, req = self.tool("delete_plus_layers", ("gko+++",))
        line = "#P 0 0 r200 P 0"
        for row in ("### Layer - other+++ features data ###", "unrecognized 1 2"):
            with self.subTest(row=row):
                self.client.features["gko+++"] = row + "\n" + line
                self.assertFalse(service.preview(req).ok)
        self.client.features["gko+++"] = "### Layer - gko+++ features data ###\n" + line
        self.assertTrue(service.preview(req).ok)

    def test_select_keeps_display_and_affected(self):
        service, request = self.tool("select_pad", ("front.art",))
        self.client.affected = ["inner", "front.art", "inner"]
        result = service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.count, 12)
        self.assertEqual(self.client.affected, ["inner", "front.art"])
        self.assertFalse(any(c in ("clear_layers", "display_layer", "open_step") for c, _ in self.client.commands))
        self.client.work = ""
        self.assertFalse(service.run(request).ok)

    def test_select_reports_primary_and_all_cleanup_errors_and_restores_remaining_layers(self):
        service, req = self.tool("select_pad", ("front.art",))
        self.client.affected = ["inner", "front.art"]
        native = self.client.com
        def fail(command, **params):
            if command == "filter_area_end":
                return "1", "selection-error"
            if command == "filter_reset" and ("filter_area_strt", {}) in self.client.commands:
                return "2", "filter-error"
            if command == "affected_layer" and params.get("name") == "inner":
                return "3", "inner-error"
            return native(command, **params)
        self.client.com = fail
        result = service.run(req)
        self.assertFalse(result.ok)
        for error in ("selection-error", "filter-error", "inner-error"):
            self.assertIn(error, result.message)
        self.assertEqual(self.client.affected, ["front.art"])

    def test_select_detects_ignored_restoration_and_keeps_selection(self):
        service, req = self.tool("select_pad", ("front.art",))
        native = self.client.com
        def ignore(command, **params):
            if command == "affected_layer" and params.get("name") == "inner":
                return "0", ""
            return native(command, **params)
        self.client.com = ignore
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertEqual(result.count, 12)
        self.assertIn("inner", result.message)
        self.assertEqual(sum(c == "sel_clear_feat" for c, _ in self.client.commands), 1)

    def test_select_stops_cleanup_on_disconnect(self):
        service, req = self.tool("select_pad", ("front.art",))
        native = self.client.com
        def disconnect(command, **params):
            self.assertFalse(self.client.communication_failed)
            if command == "filter_area_end":
                self.client._communication_error = "断管"
                raise RuntimeError("断管")
            return native(command, **params)
        self.client.com = disconnect
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("断管", result.message)
        self.assertIn("未恢复", result.message)

    def test_select_does_not_restore_into_new_page(self):
        service, req = self.tool("select_pad", ("front.art",))
        native = self.client.com
        def switch(command, **params):
            self.assertEqual(self.client.active, ("JobX", "orig"))
            if command == "filter_area_end":
                self.client.active = ("JobX", "pnl")
                return "1", "selection-error"
            return native(command, **params)
        self.client.com = switch
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("selection-error", result.message)
        self.assertIn("已切换", result.message)

    def test_select_empty_and_changed_work_layer(self):
        service, req = self.tool("select_pad", ("front.art",))
        native = self.client.com
        self.client.com = lambda cmd, **kw: ("0", "0") if cmd == "get_select_count" else native(cmd, **kw)
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.count, 0)
        self.client.commands.clear()
        def switch(cmd, **kwargs):
            if cmd == "affected_layer":
                self.client.work = "inner"
            return native(cmd, **kwargs)
        self.client.com = switch
        self.assertFalse(service.run(req).ok)
        self.assertNotIn("sel_clear_feat", [c for c, _ in self.client.commands])
        self.assertEqual(self.client.affected, ["inner"])

    def test_auto_uses_same_side_mask_and_cleans_only_own_layers(self):
        self.client.layers.extend([LayerMeta("gbs", "board", "solder_mask", "bottom"),
                                   LayerMeta("gts", "board", "solder_mask", "top")])
        self.client.add("xytd_pd_old+++", "#P 0 0 r1 P 0")
        before = self.client.features.copy()
        service, request = self.tool("construct_pads", ("front.art",))
        preview = service.preview(request)
        self.assertTrue(preview.ok, preview.message)
        params = next(p["params"] for cmd, p in self.client.commands if cmd == "chklist_cupd")
        self.assertIn("(pp_ref_sm=gts)", params)
        self.assertNotIn("pp_connected", params)
        self.assertEqual(self.client.features, before)

    def test_pad_no_change_cannot_be_written(self):
        service, request = self.tool("construct_pads", ("front.art",))
        native = self.client.com

        def noop(cmd, **params):
            if cmd == "chklist_run":
                self.client.add(self.client.work + "+++", "#P 1 2 r100 P 0")
                return "0", ""
            return native(cmd, **params)

        self.client.com = noop
        original = self.client.features.copy()
        result = service.preview(request)
        self.assertTrue(result.ok)
        self.assertEqual(result.added_pads, 0)
        self.assertFalse(service.run(replace(request, token=result.token)).ok)
        self.assertEqual(self.client.features, original)
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])

    def test_pad_analysis_blocks_suspicious_changes(self):
        from xytd_cam.modules.origin_pad_analysis import analyze_pads
        from xytd_cam.modules.origin_translation import LayerSnapshot, _records
        original = self.client.features["front.art"]
        pad = "#P 1 2 rect150x100 P 0"
        def check(before, after):
            return analyze_pads(LayerSnapshot.complete(_records(before)),
                                LayerSnapshot.complete(_records(after)), False)
        self.assertEqual(check(original + "\n#P 5 5 r100 P 0", pad + "\n#P 5 5 r100 P 0"), 1)
        for before, after in ((original.splitlines()[0], pad), (original, pad.replace("150", "2000")),
                              (original, pad.replace("1 2", "7 9")), (original, pad.replace(" P ", " N ")),
                              (original + " ;net=1", pad), (original + "\n#P 5 5 r100 P 0", pad),
                              (original, original.replace("s50", "s60"))):
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                check(before, after)

    def test_pad_units_preview_locate_write_and_final_comparison(self):
        for original in ("inch", "mm"):
            with self.subTest(original=original):
                self.client = OperationsFake()
                self.client.units = original
                service, req = self.tool("construct_pads", ("front.art",))
                self.client.diff = "1"
                preview = service.preview(req)
                self.assertTrue(preview.ok, preview.message)
                self.assertEqual(self.client.units, original)
                self.assertTrue(service.locate(replace(req, token=preview.token)).ok)
                self.assertEqual(self.client.units, original)
                self.assertIn(("zoom_area", dict(x1=2.5, y1=3.5, x2=3.5, y2=4.5)), self.client.commands)
                self.client.diff = "0"
                preview = service.preview(req)
                self.assertEqual(self.client.units, original)
                self.client.commands.clear()
                result = service.run(replace(req, token=preview.token))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.client.units, original)
                self.assertEqual(sum(c == "compare_layers" for c, _ in self.client.commands), 2)

    def test_pad_8003_restores_units_without_writing(self):
        for original in ("inch", "mm"):
            with self.subTest(original=original):
                self.client = OperationsFake()
                self.client.units = original
                service, req = self.tool("construct_pads", ("front.art",))
                before = self.client.features.copy()
                native = self.client.com

                def reject(cmd, **params):
                    if cmd == "compare_layers":
                        self.assertEqual(self.client.units, "inch")
                        return "8003", ""
                    return native(cmd, **params)

                self.client.com = reject
                result = service.preview(req)
                self.assertFalse(result.ok)
                self.assertIn("8003", result.message)
                self.assertEqual(self.client.units, original)
                self.assertEqual(self.client.features, before)

    def test_pad_unknown_original_units_do_not_switch_or_write(self):
        service, req = self.tool("construct_pads", ("front.art",))
        self.client.units = ""
        result = service.preview(req)
        self.assertFalse(result.ok)
        self.assertIn("无法读取", result.message)
        self.assertFalse(any(c in ("units", "create_layer", "sel_delete") for c, _ in self.client.commands))

    def test_outer_scope_recovers_failed_return_to_mm_and_stops(self):
        service, req = self.tool("construct_pads", ("front.art",))
        native = self.client.com
        failures = [True]

        def fail_once(cmd, **params):
            if cmd == "units" and params["type"] == "mm" and failures:
                failures.pop()
                return "1", "failed"
            return native(cmd, **params)

        self.client.com = fail_once
        result = service.preview(req)
        self.assertFalse(result.ok)
        self.assertIn("恢复 Genesis 单位 mm 失败", result.message)
        self.assertEqual(self.client.units, "mm")
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])

    def test_pad_refuses_unconfirmed_unit_switch(self):
        service, req = self.tool("construct_pads", ("front.art",))
        native = self.client.com

        def ignored(cmd, **params):
            return ("0", "") if cmd == "units" else native(cmd, **params)

        self.client.com = ignored
        result = service.preview(req)
        self.assertFalse(result.ok)
        self.assertIn("未切换到 inch", result.message)
        self.assertNotIn("compare_layers", [cmd for cmd, _ in self.client.commands])

    def test_pad_conversion_unknown_compare_result_blocks_write(self):
        service, request = self.tool("construct_pads", ("front.art",))
        self.client.diff = ""
        before = self.client.features.copy()
        result = service.preview(request)
        self.assertFalse(result.ok)
        self.assertIn("差异数量", result.message)
        self.assertEqual(self.client.features, before)

    def test_diff_can_be_located_but_never_overridden(self):
        service, request = self.tool("construct_pads", ("front.art",))
        self.client.diff = "1"
        before = self.client.features.copy()
        preview = service.preview(request)
        self.assertTrue(preview.ok, preview.message)
        self.assertEqual(preview.points, ((3, 4),))
        request = replace(request, token=preview.token)
        self.assertTrue(service.locate(request).ok)
        self.assertFalse(service.run(request).ok)
        self.assertEqual(self.client.features, before)
        result = service.run(replace(request, confirmed=True))
        self.assertFalse(result.ok)
        self.assertEqual(self.client.features, before)
        self.client.diff = "0"
        clean = service.preview(request)
        result = service.run(replace(request, token=clean.token))
        self.assertTrue(result.ok, result.message)
        self.assertTrue(self.client.features["front.art"].startswith("#P"))
        self.assertEqual(set(self.client.features), set(before))

    def test_write_failure_rolls_back_both_layers(self):
        service, request = self.tool("construct_pads", ("front.art", "inner"))
        before = self.client.features.copy()
        preview = service.preview(request)
        self.client.fail_write.add("inner")
        result = service.run(replace(request, token=preview.token))
        self.assertFalse(result.ok)
        self.assertIn("已恢复", result.message)
        self.assertEqual(self.client.features, before)

    def test_second_layer_edited_mid_commit_is_never_overwritten(self):
        service, req = self.tool("construct_pads", ("front.art", "inner"))
        preview = service.preview(req)
        self.assertEqual(preview.added_pads, 2)
        original = self.client.features["front.art"]
        native = self.client.com

        def change(cmd, **params):
            result = native(cmd, **params)
            if cmd == "sel_copy_other" and params["target_layer"] == "front.art":
                self.client.features["inner"] = "#P 99 99 r300 P 0"
            return result

        self.client.com = change
        result = service.run(replace(req, token=preview.token))
        self.assertFalse(result.ok)
        self.assertIn("inner 在写回前已变化", result.message)
        self.assertEqual(self.client.features["front.art"], original)
        self.assertEqual(self.client.features["inner"], "#P 99 99 r300 P 0")

    def test_post_write_copper_mismatch_restores_backup(self):
        service, req = self.tool("construct_pads", ("front.art",))
        original = self.client.features.copy()
        preview = service.preview(req)
        native = self.client.com

        def mismatch(cmd, **params):
            if cmd == "compare_layers" and params["layer2"].startswith("xytd_bk_"):
                self.client.diff = "1"
            return native(cmd, **params)

        self.client.com = mismatch
        result = service.run(replace(req, token=preview.token))
        self.assertFalse(result.ok)
        self.assertIn("铜面与备份不一致", result.message)
        self.assertEqual(self.client.features, original)

    def test_negative_layer_is_not_processed(self):
        service, req = self.tool("construct_pads", ("front.art",))
        self.client.do_info = lambda *args, **kw: {"gROWname": ["front.art"], "gROWpolarity": ["negative"]}
        result = service.preview(req)
        self.assertFalse(result.ok)
        self.assertIn("非正片", result.message)
        self.assertNotIn("chklist_run", [cmd for cmd, _ in self.client.commands])
