import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace

from xytd_cam.modules.origin_contours import bounds, distinct, outer_profile, read_edges
from xytd_cam.modules.origin_geometry import OriginGeometryService
from xytd_cam.ui.contracts import LayerMeta, OriginRequest


def rectangle(x=1, y=2, size=4):
    return "\n".join(f"#L {a} {b} {c} {d} r100 P 0" for a, b, c, d in (
        (x, y, x+size, y), (x+size, y, x+size, y+size),
        (x+size, y+size, x, y+size), (x, y+size, x, y)))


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


class Fake:
    def __init__(self):
        self.data = {"gko": rectangle(), "top": rectangle(5)}
        self.selected = self.profile = ""
        self.fail_move = self.fail_copy = ""
        self.log = []

    def get_active_context(self, live=False):
        return "job", "orig"

    def list_steps(self, job):
        return ("orig",)

    def list_layers(self, job):
        return [LayerMeta(k, "board", "document", "none") for k in self.data]

    def open_step(self, job, step):
        pass

    def metric_units(self, notes):
        return nullcontext()

    def preserve_editor_state(self, notes, *, guard=None):
        return nullcontext()

    @contextmanager
    def isolated_layer_scope(self, layer, **kwargs):
        self.layer = layer
        self.selected = ""
        yield

    def do_info_text(self, args, units):
        return self.selected if args.endswith("select") else self.data[args.split()[3].split("/")[-1]]

    def do_info(self, args, units):
        if args.endswith("PROF_LENGTH"):
            return {"gPROF_LENGTH": int(bool(self.profile))}
        if args.endswith("FEAT_HIST"):
            return {"gFEAT_HISTtotal": len(read_edges(self.do_info_text(args, units)))}
        return dict(zip(("gLIMITSxmin", "gLIMITSymin", "gLIMITSxmax", "gLIMITSymax"),
                        bounds(read_edges(self.do_info_text(args, units)))))

    def delete_layers_quietly(self, names):
        for layer in names:
            del self.data[layer]
        return []

    def checked_com(self, cmd, **p):
        self.log.append(cmd)
        if cmd == "create_layer":
            self.data[p["layer"]] = ""
        elif cmd == "profile_to_rout":
            self.data[p["layer"]] = self.profile
        elif cmd == "sel_create_profile":
            self.profile = self.data[self.layer]
        elif cmd == "get_select_count":
            return str(len(read_edges(self.data[self.layer])))
        elif cmd == "sel_move":
            if self.layer == self.fail_move:
                raise RuntimeError("移动出错")
            out = []
            for e in read_edges(self.data[self.layer]):
                edge = e.shift(float(p["dx"]), float(p["dy"]))
                out.append("#L " + " ".join(map(str, (*edge.a, *edge.b))) + " r100 P 0")
            self.data[self.layer] = "\n".join(out)
        elif cmd == "sel_copy_other":
            if self.fail_copy == p["target_layer"]:
                self.fail_copy = ""
                raise RuntimeError("复制出错")
            self.data[p["target_layer"]] = self.data[self.layer]
        elif cmd == "sel_delete":
            self.data[self.layer] = ""
        elif cmd == "add_line":
            self.data[self.layer] += "\n#L {xs} {ys} {xe} {ye} r1 P 0".format(**p)


class Workflow(unittest.TestCase):
    def setUp(self):
        self.client = Fake()

    def prepare(self, action):
        service = OriginGeometryService(self.client, action=action)
        request = OriginRequest("job", "orig", action, outline="gko")
        result = service.preview(request)
        self.assertTrue(result.ok, result)
        return service, replace(request, token=result.token)

    def test_pipeline(self):
        service, req = self.prepare("prepare_origin")
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(bounds(read_edges(self.client.profile)), (0, 0, 4, 4))
        self.assertEqual(bounds(read_edges(self.client.data["top"])), (4, 0, 8, 4))
        self.assertEqual(set(self.client.data), {"gko", "top"})
        self.assertNotIn("script_run", self.client.log)

    def test_existing_profile_moves(self):
        self.client.profile = rectangle()
        service, req = self.prepare("zero_point")
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(bounds(read_edges(self.client.profile)), (0, 0, 4, 4))

    def test_rollback_move(self):
        self.client.fail_move = "top"
        service, req = self.prepare("zero_point")
        self.assertFalse(service.run(req).ok)
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (1, 2, 5, 6))

    def test_rollback_tidy(self):
        self.client.fail_copy = "gko"
        service, req = self.prepare("tidy_outline")
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertEqual(self.client.data["gko"], rectangle())

    def test_selected_only_and_stale(self):
        self.client.data["gko"] += "\n" + rectangle(12)
        self.client.selected = rectangle(12)
        service, req = self.prepare("zero_point")
        self.assertEqual(service.preview(req).dx, -12)
        self.client.selected = rectangle()
        self.assertTrue(service.run(req).stale)
        self.assertNotIn("sel_move", self.client.log)

    def test_update_requires_confirmation(self):
        self.client.profile = rectangle(20)
        service, req = self.prepare("build_profile")
        self.assertTrue(service.run(req).requires_confirmation)
        self.assertEqual(self.client.profile, rectangle(20))
        self.assertTrue(service.run(replace(req, confirmed=True)).ok)

    def test_paused_flow(self):
        self.client.data["gko"] += "\n#L 3 8 4 9 r100 P 0"
        service, req = self.prepare("prepare_origin")
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, ("zero_point", "tidy_outline"))
        self.assertTrue(result.points)
        self.assertFalse(self.client.profile)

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
            if cmd == "sel_move" and self.client.layer == "top":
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
        self.client.data["gko"] = rectangle(-9) + "\n" + rectangle(0, 0)
        service = OriginGeometryService(self.client, action="prepare_origin")
        result = service.preview(OriginRequest("job", "orig", "prepare_origin", outline="gko",
                                               completed=("zero_point",)))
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
