from dataclasses import replace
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
        self.work = "front.art"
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
            return "0", "mm"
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
        if command == "sel_copy_other":
            target = params["target_layer"]
            if target in self.fail_write:
                self.fail_write.remove(target)
                return "1", "failed"
            self.add(target, self.features.get(target, "") + self.features[self.work])
        if command == "chklist_run":
            assert self.work.startswith("xytd_pd_")
            self.features[self.work] = "#P 1 2 r100 P 0"
        if command == "compare_layers":
            assert params["tol"] == 0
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

    def test_pad_conversion_unknown_compare_result_blocks_write(self):
        service, request = self.tool("construct_pads", ("front.art",))
        self.client.diff = ""
        before = self.client.features.copy()
        result = service.preview(request)
        self.assertFalse(result.ok)
        self.assertIn("差异数量", result.message)
        self.assertEqual(self.client.features, before)

    def test_diff_preview_and_release(self):
        service, request = self.tool("construct_pads", ("front.art",))
        self.client.diff = "1"
        before = self.client.features.copy()
        preview = service.preview(request)
        self.assertTrue(preview.ok, preview.message)
        self.assertEqual(preview.points, ((3, 4),))
        request = replace(request, token=preview.token)
        self.assertTrue(service.locate(request).ok)
        self.assertTrue(service.run(request).requires_confirmation)
        self.assertEqual(self.client.features, before)
        result = service.run(replace(request, confirmed=True))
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

    def test_copy_same_length_different_profile_returns_to_source(self):
        service, request = self.tool("copy_edit", target="edit")
        self.client.profiles["edit"] = "#L 1 2 2 1 r1 P 0"
        result = service.run(replace(request, token=service.preview(request).token))
        self.assertFalse(result.ok)
        self.assertIn("轮廓", result.message)
        self.assertEqual(self.client.active, ("JobX", "orig"))
        self.assertIn("edit", self.client.steps)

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
