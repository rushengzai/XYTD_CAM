import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.origin_contours import bounds, distinct, outer_profile, read_edges
from xytd_cam.modules.origin_geometry import OriginGeometryService, _matches_frame
from xytd_cam.modules.origin_translation import LayerSnapshot, revision, verify_translation
from xytd_cam.ui.contracts import LayerMeta, OriginRequest


def rectangle(x=1, y=2, size=4):
    return "\n".join(f"#L {a} {b} {c} {d} r100 P 0" for a, b, c, d in (
        (x, y, x+size, y), (x+size, y, x+size, y+size),
        (x+size, y+size, x, y+size), (x, y+size, x, y)))


# 左侧凸台只延伸至 Y=5。实际底边始于 (6, 2)，包围框左下角 (1, 2) 落在板外。
_STEPPED_OUTLINE = """#L 6 2 10 2 r100 P 0
#L 10 2 10 8 r100 P 0
#L 10 8 1 8 r100 P 0
#L 1 8 1 5 r100 P 0
#L 1 5 6 5 r100 P 0
#L 6 5 6 2 r100 P 0"""


# 两条近乎相切的反向 R0.3 圆弧，其余板边简化为直线。底边留 1 mm 供一键归零。
_TANGENT_OUTLINE = """#L 0 1 16.7860975 1 r100 P 0
#L 16.7860975 1 16.7860975 4.1132775 r100 P 0
#A 16.7860975 4.1132775 17.085565 4.41325 17.0860725 4.1132775 r100 P 0 Y
#A 17.085565 4.41325 17.378425 4.713225 17.0782775 4.7133075 r100 P 0 N
#L 17.378425 4.713225 17.378425 6 r100 P 0
#L 17.378425 6 0 6 r100 P 0
#L 0 6 0 1 r100 P 0"""
_TANGENT_PROFILE = (_TANGENT_OUTLINE.replace("17.085565", "17.0854225")
                    .replace("17.0860725 4.1132775", "17.08607 4.1132775")
                    .replace("17.0782775 4.7133075", "17.07828 4.71331"))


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


class Fake(GenesisClient):
    def __init__(self):
        super().__init__(transport=self)
        self.data = {"gko": rectangle(), "top": rectangle(5)}
        self.selected = self.profile = ""
        self.fail_move = self.fail_copy = ""
        self.log = []
        self.moves = []
        self.arcs = []
        self.units = "mm"
        self.zoom = []
        self.targets = ()

    def send_line(self, line):
        self.log.append({"@%#%@VOF ": "VOF", "@%#%@VON ": "VON"}[line])

    def get_active_context(self, live=False):
        return "job", "orig"

    def list_steps(self, job):
        return ("orig",)

    def list_layers(self, job):
        return [LayerMeta(k, "board", "document", "none") for k in self.data]

    def open_step(self, job, step):
        pass

    def get_units(self):
        return self.units

    def preserve_editor_state(self, notes, *, guard=None):
        return nullcontext()

    @contextmanager
    def isolated_layer_scope(self, layer, **kwargs):
        self.targets = (layer,) if isinstance(layer, str) else tuple(layer)
        self.layer = kwargs.get("work_layer") or self.targets[0]
        self.selected = ""
        try:
            yield
        finally:
            self.targets = ()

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
        if cmd == "units":
            self.units = p["type"]
        elif cmd == "zoom_area":
            self.zoom.append((self.units, p))
        elif cmd == "create_layer":
            self.data[p["layer"]] = ""
        elif cmd == "profile_to_rout":
            self.data[p["layer"]] = self.profile
        elif cmd == "sel_create_profile":
            self.profile = self.data[self.layer]
        elif cmd == "get_select_count":
            return str(sum(len(read_edges(self.data[name])) for name in self.targets))
        elif cmd == "sel_move":
            self.moves.append((self.targets, self.layer, p))
            for name in self.targets:
                if name == self.fail_move:
                    raise RuntimeError("移动出错")
                out = []
                for row in self.data[name].splitlines():
                    if not row.strip():
                        continue
                    original, = read_edges(row)
                    edge = original.shift(float(p["dx"]), float(p["dy"]))
                    points = (*edge.a, *edge.b, *(edge.center or ()))
                    fields = row.split()
                    fields[1:1 + len(points)] = map(str, points)
                    out.append(" ".join(fields))
                self.data[name] = "\n".join(out)
        elif cmd == "sel_copy_other":
            if self.fail_copy == p["target_layer"]:
                self.fail_copy = ""
                raise RuntimeError("复制出错")
            self.data[p["target_layer"]] = self.data[self.layer]
        elif cmd == "sel_delete":
            self.data[self.layer] = ""
        elif cmd == "sel_change_sym":
            assert self.layer.startswith("xytd_ol_") and self.targets == (self.layer,)
            assert p == {"symbol": "r1", "reset_angle": "no"}
            self.data[self.layer] = self.data[self.layer].replace(" r100 ", " r1 ")
        elif cmd == "sel_surf2outline":
            out = []
            for e in read_edges(self.data[self.layer]):
                out.append("#L " + " ".join(map(str, (*e.a, *e.b))) + " r100 P 0")
            self.data[self.layer] = "\n".join(out)
        elif cmd == "add_line":
            self.data[self.layer] += "\n#L {xs} {ys} {xe} {ye} r1 P 0".format(**p)
        elif cmd == "add_arc":
            assert set(p) == set("xs ys xe ye xc yc direction polarity symbol attributes".split())
            self.arcs.append(p)
            direction = {"cw": "Y", "ccw": "N"}[p["direction"]]
            self.data[self.layer] += "\n#A {xs} {ys} {xe} {ye} {xc} {yc} r1 P 0 ".format(**p) + direction


class SurfaceClient(Fake):
    """同一块面，底层保存矩形，FEATURES 可返回摘要或完整边界。"""
    def __init__(self, mode):
        super().__init__()
        self.mode = mode
        self.data["1.gbs"] = rectangle(10, 8)
        self.surfaces = {"1.gbs"}
        self.conversions = []

    def do_info_text(self, args, units):
        raw = super().do_info_text(args, units)
        name = args.split()[3].split("/")[-1]
        if name not in self.surfaces or not raw:
            return raw
        if self.mode == "summary":
            return "#S P 0"
        x, y, u, v = bounds(read_edges(raw))
        rows = f"#S P 0\n#OB {x} {y} I\n#OS {u} {y}\n#OS {u} {v}\n#OS {x} {v}"
        return rows if self.mode == "truncated" else rows + "\n#OE"

    def do_info(self, args, units):
        if args.endswith("1.gbs -d FEAT_HIST"):
            return {"gFEAT_HISTtotal": 1}
        return super().do_info(args, units)

    def checked_com(self, cmd, **params):
        if cmd == "sel_surf2outline":
            self.conversions.append((self.layer, self.targets))
            self.surfaces.remove(self.layer)
        if cmd == "sel_copy_other" and self.layer in self.surfaces:
            self.surfaces.add(params["target_layer"])
        if cmd == "get_select_count" and "1.gbs" in self.targets:
            return str(int(super().checked_com(cmd, **params)) - 3)
        return super().checked_com(cmd, **params)


class Workflow(unittest.TestCase):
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

    def test_zero_rejects_stray_line_ambiguous_outer_and_invalid_selection(self):
        hole = rectangle(2, 3, 1)
        for extra, selection in (("#L -3 -4 -2 -3 r100 P 0", ""),
                                 (rectangle(12), ""),
                                 ("", rectangle().splitlines()[1]),
                                 (hole, hole)):
            with self.subTest(extra=extra, selection=selection):
                self.client = Fake()
                self.client.data["gko"] += "\n" + extra
                self.client.selected = selection
                original = self.client.data.copy()
                service = OriginGeometryService(self.client, action="zero_point")
                req = OriginRequest("job", "orig", "zero_point", outline="gko")
                preview = service.preview(req)
                self.assertFalse(preview.ok, preview)
                self.assertFalse(service.run(replace(req, token=preview.token)).ok)
                self.assertNotIn("sel_move", self.client.log)
                self.assertEqual(self.client.data, original)

    def test_partial_selection_stops_before_move(self):
        original = self.client.data.copy()
        service, req = self.prepare("zero_point")
        native = self.client.checked_com
        self.client.checked_com = lambda cmd, **p: "4" if cmd == "get_select_count" else native(cmd, **p)
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("实际选中 4", result.message)
        self.assertNotIn("sel_move", self.client.log)
        self.assertEqual(self.client.data, original)

    def test_rollback_move(self):
        self.client.fail_move = "top"
        service, req = self.prepare("zero_point")
        self.assertFalse(service.run(req).ok)
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (1, 2, 5, 6))

    def test_summary_with_duplicate_lines_blocks_outline_writes(self):
        self.client.data["gko"] += "\n#L 1 2 5 2 r100 P 0\n#S P 0"
        original = self.client.data.copy()
        for action in ("tidy_outline", "build_profile", "prepare_origin"):
            service = OriginGeometryService(self.client, action=action)
            result = service.preview(OriginRequest("job", "orig", action, outline="gko"))
            self.assertFalse(result.ok)
            self.assertIn("完整边界", result.message)
        self.assertEqual(self.client.data, original)
        self.assertNotIn("sel_delete", self.client.log)

    def test_tidy_accepts_reordered_copy_and_rounded_candidate(self):
        native = self.client.checked_com

        def reordered(cmd, **params):
            result = native(cmd, **params)
            if cmd == "sel_copy_other":
                name = params["target_layer"]
                self.client.data[name] = "\n".join(reversed(self.client.data[name].splitlines()))
            if cmd == "sel_change_sym":
                self.client.data[self.client.layer] = rectangle(1.00005).replace("r100", "r1")
            return result

        self.client.checked_com = reordered
        service, req = self.prepare("tidy_outline")
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.log.count("sel_delete"), 1)
        self.assertEqual(set(self.client.data), {"gko", "top"})

    def test_rollback_tidy(self):
        for action in ("tidy_outline", "prepare_origin"):
            with self.subTest(action=action):
                self.client = Fake()
                self.client.fail_copy = "gko"
                service, req = self.prepare(action)
                result = service.run(req)
                self.assertFalse(result.ok)
                self.assertEqual(result.completed, ())
                self.assertEqual(self.client.data, {"gko": rectangle(), "top": rectangle(5)})
                self.assertNotIn("sel_move", self.client.log)
                self.assertNotIn("sel_create_profile", self.client.log)

    def test_tidy_restore_accepts_reordered_original(self):
        self.client.fail_copy = "gko"
        native = self.client.checked_com

        def reordered(cmd, **params):
            result = native(cmd, **params)
            if cmd == "sel_copy_other" and params["target_layer"] == "gko":
                self.client.data["gko"] = "\n".join(reversed(self.client.data["gko"].splitlines()))
            return result

        self.client.checked_com = reordered
        service, req = self.prepare("tidy_outline")
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("已复核原始数据", result.message)
        self.assertCountEqual(self.client.data["gko"].splitlines(), rectangle().splitlines())
        self.assertEqual(set(self.client.data), {"gko", "top"})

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
        self.assertEqual(self.client.profile, self.client.data["gko"])

    def test_pipeline_replaces_different_profile_once_after_confirmation(self):
        self.client.profile = rectangle(20)
        original = self.client.data.copy()
        service, req = self.prepare("prepare_origin")
        self.assertTrue(service.run(req).requires_confirmation)
        self.assertEqual(self.client.data, original)
        self.assertEqual(self.client.profile, rectangle(20))
        result = service.run(replace(req, confirmed=True))
        self.assertTrue(result.ok, result)
        self.assertEqual(self.client.log.count("sel_create_profile"), 1)
        self.assertLess(self.client.log.index("sel_move"), self.client.log.index("sel_create_profile"))
        self.assertEqual(bounds(read_edges(self.client.profile)), (0, 0, 4, 4))

    def test_pipeline_skips_profile_already_at_final_position(self):
        self.client.profile = rectangle(0, 0)
        service, req = self.prepare("prepare_origin")
        self.assertFalse(service.preview(req).requires_confirmation)
        result = service.run(req)
        self.assertTrue(result.ok, result)
        self.assertEqual(bounds(read_edges(self.client.data["gko"])), (0, 0, 4, 4))
        self.assertEqual(self.client.profile, rectangle(0, 0))
        self.assertNotIn("sel_create_profile", self.client.log)

    def _simulate_profile_readback(self, first, fail_restore=False):
        native = self.client.checked_com
        writes = []

        def simulate(cmd, **params):
            if cmd == "sel_create_profile":
                writes.append(self.client.layer)
                if len(writes) == 2 and fail_restore:
                    raise RuntimeError("恢复写入失败")
            result = native(cmd, **params)
            if cmd == "sel_create_profile" and len(writes) == 1:
                self.client.profile = first(self.client.profile) if callable(first) else first
            return result

        self.client.checked_com = simulate
        return writes

    def test_confirmed_profile_accepts_rounded_new_outline(self):
        self.client.profile = rectangle(20)
        service, req = self.prepare("build_profile")
        rounded = rectangle(1.00005)
        writes = self._simulate_profile_readback(rounded)
        result = service.run(replace(req, confirmed=True))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.client.profile, rounded)
        self.assertEqual(len(writes), 1)
        self.assertEqual(set(self.client.data), {"gko", "top"})

    def test_profile_accepts_reversed_rounded_arcs(self):
        self.client.data["gko"] = "#A 3 2 1 2 2 2 r1 P 0 Y\n#A 1 2 3 2 2 2 r1 P 0 Y"
        service, req = self.prepare("build_profile")
        writes = self._simulate_profile_readback(
            "#A 1 2.00005 3 2 2 2 r1 P 0 N\n#A 3 2 1 2.00005 2 2 r1 P 0 N")
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(writes), 1)

    def test_tangent_arc_joint_rounding_passes_readback_and_skips_second_write(self):
        for action in ("prepare_origin", "build_profile"):
            with self.subTest(action=action):
                self.client = Fake()
                self.client.data["gko"] = _TANGENT_OUTLINE
                # 单独建框使用原始精度的实测圆心。一键平移后 Fake 将图元舍入至六位。
                readback = (_TANGENT_PROFILE if action == "build_profile" else
                            lambda written: written.replace("17.085565", "17.0854225"))
                writes = self._simulate_profile_readback(readback)
                for _ in range(2):
                    service, req = self.prepare(action)
                    self.assertFalse(service.preview(req).requires_confirmation)
                    result = service.run(req)
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual(len(writes), 1)
                    self.assertEqual(len(self.client.moves), int(action == "prepare_origin"))
                    gko = self.client.data["gko"]
                    self.assertEqual(gko.count("17.085565"), 2)
                    expected = (_TANGENT_PROFILE if action == "build_profile" else
                                gko.replace("17.085565", "17.0854225"))
                    self.assertEqual(self.client.profile, expected)

    def test_zero_accepts_rounded_arc_joint_in_auto_moved_or_rewritten_profile(self):
        for automatic in (True, False):
            with self.subTest(automatic=automatic):
                self.client = Fake()
                self.client.profile = self.client.data["gko"] = _TANGENT_OUTLINE
                service, req = self.prepare("zero_point")
                native = self.client.checked_com

                def round_joint(cmd, **params):
                    answer = native(cmd, **params)
                    if automatic and cmd == "sel_move":
                        self.client.profile = self.client.data["gko"].replace("17.085565", "17.0854225")
                    elif not automatic and cmd == "sel_create_profile":
                        self.client.profile = self.client.profile.replace("17.085565", "17.0854225")
                    return answer

                self.client.checked_com = round_joint
                result = service.run(req)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.client.data["gko"].count("17.085565"), 2)
                self.assertEqual(self.client.profile.count("17.0854225"), 2)
                self.assertEqual(bounds(read_edges(self.client.profile)), bounds(read_edges(self.client.data["gko"])))
                self.assertEqual(self.client.log.count("sel_create_profile"), int(not automatic))
                self.assertEqual(len(self.client.moves), 1)

    def test_profile_temporary_layer_cannot_adjust_arc_joint(self):
        self.client.data["gko"] = _TANGENT_OUTLINE
        service, req = self.prepare("build_profile")
        native = self.client.checked_com

        def alter_copy(cmd, **params):
            result = native(cmd, **params)
            if cmd == "sel_copy_other" and params["target_layer"].startswith("xytd_pf_"):
                self.client.data[params["target_layer"]] = _TANGENT_PROFILE
            return result

        self.client.checked_com = alter_copy
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("临时轮廓校验失败", result.message)
        self.assertNotIn("sel_create_profile", self.client.log)

    def test_tangent_arc_profile_rejects_gap_or_changed_geometry(self):
        gap = _TANGENT_OUTLINE.replace("17.085565", "17.0854225", 1)
        shifted = (_TANGENT_OUTLINE.replace("17.085565", "17.0854225")
                   .replace("17.378425", "17.379425").replace("17.0782775", "17.0792775"))
        # 保留端点和整板尺寸，沿弦的中垂线移动弧心。
        distorted = _TANGENT_PROFILE.replace("17.08607 4.1132775", "17.08627 4.1130775")
        self.assertTrue(outer_profile(read_edges(gap))[1])
        self.assertFalse(outer_profile(read_edges(shifted))[1])
        self.assertFalse(outer_profile(read_edges(distorted))[1])
        self.assertEqual(bounds(read_edges(distorted)), bounds(read_edges(_TANGENT_OUTLINE)))
        for name, invalid in (("缺口", gap), ("弧心和右边偏移", shifted), ("板内圆弧变形", distorted)):
            with self.subTest(name=name):
                self.client = Fake()
                self.client.data["gko"] = _TANGENT_OUTLINE
                self.client.profile = rectangle()
                service, req = self.prepare("build_profile")
                writes = self._simulate_profile_readback(invalid)
                result = service.run(replace(req, confirmed=True))
                self.assertFalse(result.ok)
                self.assertIn("Profile 写后复核不一致", result.message)
                self.assertEqual(len(writes), 2)
                self.assertEqual(self.client.profile, rectangle())

    def test_tangent_arc_joint_shift_still_fails_gko_translation_check(self):
        self.client.data["gko"] = _TANGENT_OUTLINE
        service, req = self.prepare("zero_point")
        native = self.client.checked_com

        def shift_joint(cmd, **params):
            result = native(cmd, **params)
            if cmd == "sel_move":
                self.client.data["gko"] = self.client.data["gko"].replace("17.085565", "17.0854225")
            return result

        self.client.checked_com = shift_joint
        with self.assertLogs("xytd_cam.modules.origin_translation", "ERROR") as logs:
            result = service.run(req)
        self.assertFalse(result.ok)
        self.assertIn("0.000142500", " ".join(logs.output))
        self.assertEqual(self.client.data, {"gko": _TANGENT_OUTLINE, "top": rectangle(5)})
        self.assertNotIn("sel_create_profile", self.client.log)

    def test_equivalent_profile_does_not_prompt_or_rewrite(self):
        self.client.profile = rectangle(1.00005)
        service, req = self.prepare("build_profile")
        self.assertFalse(service.preview(req).requires_confirmation)
        self.assertTrue(service.run(req).ok)
        self.assertNotIn("sel_create_profile", self.client.log)

    def test_split_collinear_readback_is_accepted_but_bend_is_not(self):
        split = rectangle().replace("#L 1 2 5 2 r100 P 0",
                                    "#L 3 2 5 2 r100 P 0\n#L 3 2 1 2 r100 P 0")
        service, req = self.prepare("build_profile")
        self._simulate_profile_readback(split)
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(service.preview(req).requires_confirmation)
        self.client.profile = split.replace("#L 3 2 ", "#L 3 2.01 ")
        self.assertTrue(service.preview(req).requires_confirmation)

    def test_wrong_profile_is_restored_directly_from_backup(self):
        self.client.profile = rectangle(20)
        service, req = self.prepare("build_profile")
        writes = self._simulate_profile_readback(rectangle(1.001))
        with self.assertLogs("xytd_cam.modules.origin_geometry", level="ERROR") as logs:
            result = service.run(replace(req, confirmed=True))
        self.assertFalse(result.ok)
        self.assertIn("最大偏差", " ".join(logs.output))
        self.assertEqual(len(writes), 2)
        self.assertTrue(writes[1].startswith("xytd_bk_"))
        self.assertNotIn("add_line", self.client.log)
        self.assertEqual(self.client.profile, rectangle(20))
        self.assertEqual(set(self.client.data), {"gko", "top"})

    def test_pipeline_failed_profile_restores_pre_move_layers_and_original_profile(self):
        self.client.profile = rectangle(20)
        service, req = self.prepare("prepare_origin")
        writes = self._simulate_profile_readback(rectangle(.001, 0))
        result = service.run(replace(req, confirmed=True))
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, ("tidy_outline",))
        self.assertEqual(len(self.client.moves), 1)
        self.assertEqual(len(writes), 2)
        self.assertTrue(writes[1].startswith("xytd_bk_"))
        self.assertEqual(self.client.profile, rectangle(20))
        self.assertEqual(self.client.data, {"gko": rectangle().replace("r100", "r1"), "top": rectangle(5)})

    def test_pipeline_failed_first_profile_requires_manual_check_after_layer_restore(self):
        service, req = self.prepare("prepare_origin")
        writes = self._simulate_profile_readback(rectangle(.001, 0))
        result = service.run(req)
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, ("tidy_outline",))
        self.assertIn("人工", result.message)
        self.assertIn("Profile", result.message)
        self.assertNotIn("已复核恢复", result.message)
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.client.data, {"gko": rectangle().replace("r100", "r1"), "top": rectangle(5)})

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
