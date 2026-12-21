from dataclasses import replace
import re
import unittest

if __package__:
    from .fakes import EditorFake, FakeTransport, isolate_step_naming
else:
    from fakes import EditorFake, FakeTransport, isolate_step_naming

from xytd_cam.modules.origin_operations import OriginOperationsService
from xytd_cam.ui.contracts import LayerMeta, OriginRequest


class OperationsFake(EditorFake):
    def __init__(self):
        super().__init__(FakeTransport())
        self.steps = ("orig",)
        self.layers = [LayerMeta("front.art", "board", "signal", "top"),
                       LayerMeta("inner", "board", "mixed", "inner"),
                       LayerMeta("gko+++"), LayerMeta("t+++"), LayerMeta("gko++++"), LayerMeta("t+++backup")]
        self.features = {layer.name: "#L 0 0 1 1 r100 P 0" for layer in self.layers}
        for layer in ("front.art", "inner"):
            self.features[layer] = "#L 0.95 1.975 1.05 1.975 s50 P 0\n#L 0.95 2.025 1.05 2.025 s50 P 0"
        self.work = "front.art"
        self.units = "mm"
        self.affected = ["inner"]
        self.diff = "0"
        self.fail_write = set()
        self.commands = []
        self.active = ("JobX", "orig")
        self.profiles = {"orig": "#L 1 1 2 2 r1 P 0", "edit": "#L 1 1 2 2 r1 P 0"}

    def get_active_context(self, *, live=False):
        return self.active

    def open_step(self, job, step):
        super().open_step(job, step)
        self.active = (job, step)

    def do_info(self, args, units="mm"):
        if args.endswith("-d FEAT_HIST"):
            content = self.do_info_text(args.replace("FEAT_HIST", "FEATURES"), units)
            return {"gFEAT_HISTtotal": str(len(re.findall(r"(?m)^#(?:P|L|A|T|B|S)\b", content)))}
        if args == "-t matrix -e JobX/matrix -d COL -p step_name":
            return {"gCOLstep_name": list(self.steps)}
        if args.endswith("-d ROW -p name+polarity"):
            return {"gROWname": [item.name for item in self.layers], "gROWpolarity": ["positive"] * len(self.layers)}
        if "PROF_LENGTH" in args:
            return {"gPROF_LENGTH": "55"}
        if "PROF_LIMITS" in args:
            return {"gPROF_LIMITS" + k: v for k, v in zip(("xmin", "ymin", "xmax", "ymax"), "1122")}
        raise AssertionError(args)

    def do_info_text(self, args, units="mm"):
        layer = args.split()[3].split("/")[-1]
        return self.features[layer]

    def exists(self, entity_type, entity):
        return entity.split("/")[-1] in self.steps

    def add(self, name, data):
        if name not in self.features:
            self.layers.append(LayerMeta(name))
        self.features[name] = data

    def com(self, command, **params):
        self.commands.append((command, params))
        if command == "profile_to_rout":
            self.add(params["layer"], self.profiles[self.active[1]])
        if command == "get_work_layer":
            return "0", self.work
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = params["type"]
        if command in ("chklist_run", "chklist_cupd", "zoom_area"):
            assert self.units == "mm"
        if command == "get_select_count":
            return "0", "12"
        if command == "get_affect_layer":
            return "0", " ".join(self.affected)
        if command == "work_layer":
            self.work = params["name"]
        if command == "affected_layer":
            if params["mode"] == "all":
                self.affected.clear()
            else:
                self.affected.append(params["name"])
        if command == "delete_layer":
            self.layers = [l for l in self.layers if l.name != params["layer"]]
            del self.features[params["layer"]]
        if command == "copy_entity":
            self.steps += (params["dest_name"],)
        if command == "matrix_move_col":
            columns = list(self.steps)
            columns.insert(params["ins_col"] - 1, columns.pop(params["col"] - 1))
            self.steps = tuple(columns)
        if command == "sel_copy_other":
            target = params["target_layer"]
            if target in self.fail_write:
                self.fail_write.remove(target)
                return "1", "failed"
            self.add(target, self.features.get(target, "") + self.features[self.work])
        if command == "chklist_run":
            assert self.work.startswith("xytd_pd_")
            assert params["chklist"] == "valor_cleanup_auto_subst"
            self.add(self.work + "+++", self.features[self.work])
            self.features[self.work] = "#P 1 2 rect150x100 P 0"
        if command == "compare_layers":
            assert self.units == "inch"
            assert params["tol"] == 0.03 and params["map_layer_res"] == 200
            if self.diff == "1":
                self.add(params["map_layer"], "#P 3 4 r100 P 0")
            return "0", self.diff
        if command == "sel_delete":
            assert self.affected == [self.work]
            self.features[self.work] = ""
        return "0", ""


class OriginOperationTests(unittest.TestCase):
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

    def test_changed_original_rejects_approval(self):
        service, request = self.tool("construct_pads", ("front.art",))
        preview = service.preview(request)
        self.client.features["front.art"] = "#L 1 2 3 4 r200"
        result = service.run(replace(request, token=preview.token, confirmed=True))
        self.assertTrue(result.stale)
        self.assertEqual(self.client.features["front.art"], "#L 1 2 3 4 r200")

    def test_failed_recovery_retains_only_required_backup(self):
        service, request = self.tool("construct_pads", ("front.art",))
        preview = service.preview(request)
        native = self.client.com

        def fail_target(command, **params):
            if command == "sel_copy_other" and params["target_layer"] == "front.art":
                return "1", "simulate broken copy"
            return native(command, **params)

        self.client.com = fail_target
        result = service.run(replace(request, token=preview.token))
        retained = [name for name in self.client.features if name.startswith("xytd_")]
        self.assertFalse(result.ok)
        self.assertEqual(len(retained), 1)
        self.assertTrue(retained[0].startswith("xytd_bk_"))
        self.assertIn(retained[0], result.message)
        self.assertTrue(self.client.features[retained[0]].startswith("#L"))

    def test_action_mismatch_does_not_execute(self):
        service, request = self.tool("copy_edit")
        self.assertFalse(service.run(replace(request, action="select_pad")).ok)
        self.assertFalse(self.client.commands)

    def test_copy_accepts_new_ids_order_and_coordinate_rounding(self):
        self.client.features["front.art"] = "#L 0 0 1 1 r100 P 0\n#P 5 2 r10 P 0"
        self.client.profiles["edit"] = "#L 1.00005 1 2 2 r1 P 0"
        native = self.client.do_info_text

        def reordered(args, units="mm"):
            if "/edit/front.art " in args:
                return "#10 #P 5 2 r10 P 0\n#9 #L 0.00005 0 1 1 r100 P 0"
            return native(args, units)

        self.client.do_info_text = reordered
        service, req = self.tool("copy_edit", target="edit")
        result = service.run(replace(req, token=service.preview(req).token))
        self.assertTrue(result.ok, result.message)

    def test_copy_rejects_copper_ring_reversal_and_full_circle_replaced_by_short_arc(self):
        for source, changed in (
            ("#P 0 0 r200 P 0\n#P 0 0 r100 N 0", "#P 0 0 r100 N 0\n#P 0 0 r200 P 0"),
            ("#A 1 0 1 0 0 0 r1 P 0 N", "#A 1 0 1 .00005 0 0 r1 P 0 N"),
        ):
            with self.subTest(changed=changed):
                self.client = OperationsFake()
                self.client.features["inner"] = source
                native = self.client.do_info_text
                self.client.do_info_text = lambda args, units: changed if "/edit/inner " in args else native(args, units)
                service, req = self.tool("copy_edit", target="edit")
                result = service.run(replace(req, token=service.preview(req).token))
                self.assertFalse(result.ok)
                self.assertIn("edit/inner", result.message)
                self.assertEqual(self.client.active, ("JobX", "orig"))
                self.assertIn("edit", self.client.steps)

    def test_copy_net_to_pcs_rejects_double_click(self):
        from xytd_cam.core.step_naming import save_step_naming_config, StepNamingConfig, PRESET_NET_PCS
        save_step_naming_config(StepNamingConfig.from_preset(PRESET_NET_PCS))
        self.client.steps = ("net",)
        self.client.active = ("JobX", "net")
        self.client.profiles = {"net": "#L 1 1 2 2 r1 P 0", "pcs": "#L 1 1 2 2 r1 P 0"}
        service, req = self.tool("copy_edit", target="pcs")
        req = replace(req, step="net")
        req = replace(req, token=service.preview(req).token)
        self.assertTrue(service.run(req).ok)
        self.assertFalse(service.run(req).ok)
        self.assertEqual(sum(c == "copy_entity" for c, _ in self.client.commands), 1)

    def test_pad_ring_order_checked_in_backup_writeback_and_recovery(self):
        for fault in ("backup", "write", "restore", "manual"):
            with self.subTest(fault=fault):
                self.client = OperationsFake()
                ring = "#P 0 0 r200 P 0\n#P 0 0 r100 N 0"
                self.client.features["front.art"] += "\n" + ring
                original = self.client.features["front.art"]
                native = self.client.com
                def inject(command, **params):
                    if command == "compare_layers" and params["layer2"].startswith("xytd_bk_"):
                        self.client.diff = "1"
                    result = native(command, **params)
                    if command == "chklist_run":
                        self.client.features[self.client.work] += "\n" + ring
                    if command == "sel_copy_other":
                        target = params["target_layer"]
                        if target.startswith("xytd_bk_"):
                            phase = "backup"
                        elif target == "front.art":
                            phase = "restore" if self.client.work.startswith("xytd_bk_") else "write"
                        else:
                            return result
                        if phase == fault:
                            self.client.features[target] = self.client.features[target].replace(
                                ring, "\n".join(reversed(ring.splitlines())))
                        if fault == "manual" and phase == "write":
                            self.client.features[target] += "\n#P 10 20 r300 P 0"
                    return result
                self.client.com = inject
                service, req = self.tool("construct_pads", ("front.art",))
                preview = service.preview(req)
                self.assertTrue(preview.ok, preview.message)
                result = service.run(replace(req, token=preview.token))
                self.assertFalse(result.ok)
                self.assertNotIn("已恢复", result.message)
                if fault == "backup":
                    self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])
                    self.assertEqual(self.client.features["front.art"], original)
                else:
                    backups = [name for name in self.client.features if name.startswith("xytd_bk_")]
                    self.assertEqual(len(backups), 1)
                    self.assertEqual(self.client.features[backups[0]], original)
                    self.assertIn(backups[0], result.message)
                    if fault == "manual":
                        self.assertIn("#P 10 20", self.client.features["front.art"])

    def test_pad_write_refuses_wrong_affected_layer_before_delete(self):
        service, req = self.tool("construct_pads", ("front.art",))
        preview = service.preview(req)
        before = self.client.features.copy()
        native = self.client.com
        def wrong_layer(command, **params):
            if command == "get_affect_layer" and self.client.work == "front.art" and any(
                    name.startswith("xytd_bk_") for name in self.client.features):
                return "0", "inner"
            return native(command, **params)
        self.client.com = wrong_layer
        result = service.run(replace(req, token=preview.token))
        self.assertFalse(result.ok)
        self.assertIn("影响层", result.message)
        self.assertNotIn("sel_delete", [cmd for cmd, _ in self.client.commands])
        self.assertEqual(self.client.features, before)

    def test_copy_and_conversion_reject_incomplete_surface(self):
        self.client.features["front.art"] += "\n#S P 0"
        for service, req in (self.tool("copy_edit", target="edit"),
                             self.tool("construct_pads", ("front.art",))):
            result = service.preview(req)
            self.assertFalse(result.ok)
            self.assertIn("完整边界", result.message)
        self.assertFalse(any(cmd in ("copy_entity", "sel_delete") for cmd, _ in self.client.commands))

    def test_pad_copy_ignores_renumbering_through_writeback(self):
        native = self.client.com

        def renumber(command, **params):
            result = native(command, **params)
            if command == "sel_copy_other":
                name = params["target_layer"]
                self.client.features[name] = "\n".join(f"#{i} {row}" for i, row in enumerate(
                    self.client.features[name].splitlines(), 10))
            return result

        self.client.com = renumber
        service, req = self.tool("construct_pads", ("front.art",))
        result = service.run(replace(req, token=service.preview(req).token))
        self.assertTrue(result.ok, result.message)
        self.assertIn("#P 1 2", self.client.features["front.art"])

    def test_copy_accepts_equivalent_profile_records(self):
        service, request = self.tool("copy_edit", target="edit")
        self.client.profiles["orig"] = (
            "#L -1 0 1 0 r1 P 0\n#A 1 0 -1 0 0 0 r1 P 0 Y\n#A 3 0 3 0 2 0 r1 P 0 N")
        self.client.profiles["edit"] = (
            "#17 #A 2 1 2 1 2 0 r25.4 P 0 Y\n#4 #A -1 0 1 0 0 0 r25.4 P 0 N\n"
            "#9 #L 1.000 0 -1 -0.0 r25.4 P 0 ;attr=1")
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.active, ("JobX", "edit"))

    def test_copy_rejects_changed_arc_polarity_or_count(self):
        source = "#A 1 0 -1 0 0 0 r1 P 0 Y"
        for changed in (source[:-1] + "N", source.replace(" P ", " N "), source + "\n" + source):
            with self.subTest(changed=changed):
                self.client = OperationsFake()
                self.client.profiles.update(orig=source, edit=changed)
                service, request = self.tool("copy_edit", target="edit")
                with self.assertLogs("xytd_cam.modules.origin_operations", level="ERROR") as logs:
                    result = service.run(replace(request, token=service.preview(request).token))
                self.assertFalse(result.ok)
                self.assertIn("首个新增", logs.output[0])
                self.assertEqual(self.client.active, ("JobX", "orig"))

    def test_copy_same_length_different_profile_returns_to_source(self):
        self.client.steps = ("orig", "pnl")
        service, request = self.tool("copy_edit", target="edit")
        self.client.profiles["edit"] = "#L 1 2 2 1 r1 P 0"
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertFalse(result.ok)
        self.assertIn("轮廓", result.message)
        self.assertEqual(self.client.active, ("JobX", "orig"))
        self.assertEqual(self.client.steps, ("orig", "edit", "pnl"))

    def test_copy_rejects_target_feature_mismatch_before_open(self):
        service, request = self.tool("copy_edit", target="edit")
        native = self.client.do_info_text

        def changed(args, units="mm"):
            if "JobX/edit/" in args:
                return "#P 1 1 r300 P 0"
            return native(args, units)
        self.client.do_info_text = changed
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertFalse(result.ok)
        self.assertFalse(any(k == "open_step" and p["step"] == "edit" for k, p in self.client.commands))
        self.assertIn("edit", self.client.steps)

    def test_delete_detects_second_layer_edit_between_commands(self):
        service, request = self.tool("delete_plus_layers", ("t+++", "gko+++"))
        native = self.client.com

        def change(command, **params):
            answer = native(command, **params)
            if command == "delete_layer":
                self.client.features["gko+++"] = "#P 3 4 r700 P 0"
            return answer
        self.client.com = change
        result = service.run(replace(request, token=service.preview(request).token, confirmed=True))
        self.assertFalse(result.ok)
        self.assertEqual(result.count, 1)
        self.assertIn("gko+++", self.client.features)

    def test_step_switch_during_pad_write_stops_and_keeps_backup(self):
        service, request = self.tool("construct_pads", ("front.art",))
        preview = service.preview(request)
        native = self.client.com
        writes = []

        def switch(command, **params):
            if self.client.active[0] != "JobX" and command in ("sel_delete", "sel_copy_other", "delete_layer"):
                writes.append(command)
            answer = native(command, **params)
            if command == "sel_delete":
                self.client.active = ("OTHER", "orig")
            return answer
        self.client.com = switch
        result = service.run(replace(request, token=preview.token))
        self.assertFalse(result.ok)
        self.assertEqual(writes, [])
        self.assertIn("保留", result.message)
        self.assertTrue(any(k.startswith("xytd_bk_") for k in self.client.features))
