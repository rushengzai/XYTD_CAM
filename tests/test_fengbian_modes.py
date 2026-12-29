from __future__ import annotations

import os
import re
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

if __package__:
    from .fakes import FakeTransport, isolate_step_naming
else:
    from fakes import FakeTransport, isolate_step_naming

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.fengbian import FengbianService
from xytd_cam.ui.contracts import FengbianRequest
from tests.temp_paths import test_tmp_dir


def _fields(row):
    return re.sub(r"^#\d+\s+", "", row).lstrip("#").split()


def _rows(data):
    return re.findall(r"^#S\s[^\n]*\n(?:#[A-Z]+[^\n]*\n)*?#SE[^\n]*|^[^\n]+", data, re.M)


def _invert(row):
    return re.sub(r"(?<=\s)[PN](?=\s)", lambda m: "P" if m[0] == "N" else "N", row, count=1)


class PanelTransport(FakeTransport):
    def __init__(self, layers=None):
        super().__init__(layers=layers)
        self.data = {name: f"#P 1 1 r100 P 0 0 N ;.name={name}\n#P 1 1 r50 N 0 0 N" for name in self.layers}
        self.created = []
        self.issue = ""
        self.events, self.add_lines, self.selection = [], [], []
        self.limits, self.removed = {}, {}
        self.boxes = []

    def set_layers(self, layers):
        self.layers = set(layers)
        self.data = {name: f"#P 1 1 r100 P 0 0 N ;.name={name}\n#P 1 1 r50 N 0 0 N" for name in self.layers}

    def _append(self, layer, data):
        self.data[layer] = "\n".join(filter(None, (self.data[layer], data)))

    def _select_area(self):
        (x1, y1), (x2, y2) = self.points
        for layer in self.affected:
            for row in _rows(self.data[layer]):
                fields = _fields(row)
                if fields[0] != "T":
                    continue
                x, y = map(float, fields[1:3])
                if min(x1, x2) <= x <= max(x1, x2) and min(y1, y2) <= y <= max(y1, y2):
                    self.selection.append(row)
        self.boxes.append(tuple(self.selection))

    def _contourize(self, layer):
        result = []
        for row in _rows(self.data[layer]):
            if self.selection and row not in self.selection:
                result.append(row)
                continue
            fields = _fields(row)
            if fields[0] == "T":
                x, y = map(float, fields[1:3])
                self.limits[layer] = (x, y, x + 2, y + 1)
            result.append("#P 1 1 r50 P 0 0 N ;contourized")
        self.data[layer] = "\n".join(result)
        self.selection = []

    def send_line(self, line):
        command = line[len("@%#%@"):]
        name, _, payload = command.partition(",")
        params = dict(pair.split("=", 1) for pair in payload.split(",") if "=" in pair)
        self.events.append((name.removeprefix("COM "), params, tuple(self.affected)))
        if name == "COM info" and "-t layer" in payload:
            self.commands.append(command)
            _, _, _, path, _, field = params["args"].split()
            layer = path.split("/")[-1]
            if field == "EXISTS":
                value = "set gEXISTS=" + ("yes" if layer in self.layers else "no")
            elif field == "FEAT_HIST":
                value = f"set gFEAT_HISTtotal={len(_rows(self.data[layer]))}"
            elif field == "LIMITS":
                keys = ("xmin", "ymin", "xmax", "ymax")
                value = "\n".join(f"set gLIMITS{k} = {v}" for k, v in zip(keys, self.limits[layer]))
            else:
                assert field == "FEATURES" and params["units"] == "mm"
                value = f"### Layer - {layer} features data ###\n" + self.data[layer]
                if layer == "gtl" and self.issue == "header only":
                    value = value.splitlines()[0]
            Path(params["out_file"]).write_text(value, encoding="ascii")
            self.replies.extend(("0", ""))
            return

        if name == "COM delete_layer" and self.issue == "locked" and params["layer"] == self.created[0]:
            self.failures[name] = ("9", "locked")
            super().send_line(line)
            del self.failures[name]
            return
        super().send_line(line)
        if not self.replies or self.replies[0] != "0":
            return
        if name == "COM create_layer":
            layer = params["layer"]
            assert layer not in self.layers
            self.layers.add(layer)
            self.created.append(layer)
            self.data[layer] = ""
        elif name == "COM flatten_layer":
            layer = params["target_layer"]
            self.created.append(layer)
            self.data[layer] = self.data[params["source_layer"]]
        elif name == "COM delete_layer":
            self.removed[params["layer"]] = self.data.pop(params["layer"])
        elif name == "COM sel_clear_feat":
            self.selection = []
        elif name == "COM filter_area_strt":
            self.points = []
        elif name == "COM filter_area_xy":
            self.points.append((float(params["x"]), float(params["y"])))
        elif name == "COM filter_area_end":
            self._select_area()
        elif name == "COM sel_multi_feat":
            kinds = {"P": "pad", "L": "line", "A": "arc", "T": "text", "S": "surface"}
            wanted = params["feat_types"].split(";")
            self.selection = [row for layer in self.affected for row in _rows(self.data[layer])
                              if kinds[_fields(row)[0]] in wanted or "surface" in wanted and ";contourized" in row]
        elif name == "COM get_select_count":
            self.replies[-1] = str(len(self.selection))
        elif name == "COM sr_fill":
            for layer in self.affected:
                assert not self.data[layer]
                if layer.startswith("xytd_fedge_"):
                    if self.issue != "empty edge":
                        self.data[layer] = "#P 0 0 r100 P 0 0 N ;edge"
                else:
                    self.data[layer] = "#P 0 0 r300 P 0 0 N"
        elif name == "COM sel_break_isl_hole":
            source, = self.affected
            assert self.selection
            self._append(params["islands_layer"], "\n".join(self.selection))
            self._append(params["holes_layer"], "#P 1 1 r50 P 0 0 N ;hole")
            self.data[source], self.selection = "", []
        elif name == "COM sel_contourize":
            layer, = self.affected
            self._contourize(layer)
            if self.issue == "residual strokes" and layer.startswith("xytd_fl_"):
                self._append(layer, "#L 1 1 2 2 r50 P 0\n#A 1 1 2 2 1 2 r50 P 0 Y")
        elif name == "COM sel_resize":
            layer, = self.affected
            self.data[layer] = self.data[layer].replace("r50 ", "r60 ")
        elif name == "COM contourize_layer":
            layer, = self.affected
            assert all(_fields(row)[0] != "T" for row in _rows(self.data[layer]))
            if self.issue == "skip contour":
                return
            if self.issue == "empty text base" and layer.startswith("xytd_fbase_"):
                self.data[layer] = ""
                return
            attribute = re.search(r";\.name=\w+", self.data[layer])
            positive = "#P 0 0 r250 P 0 0 N" + (" " + attribute[0] if attribute else "")
            if self.issue == "negative trim":
                positive += "\n#P 0 0 r100 N 0 0 N"
            self.data[layer] = positive
        elif name == "COM merge_layers":
            source, dest = params["source_layer"], params["dest_layer"]
            if self.issue == "skip merge" or self.issue == "skip edge" and source.startswith("xytd_fedge_"):
                return
            data = self.data[source]
            if params["invert"] == "yes":
                data = "\n".join(map(_invert, _rows(data)))
            self._append(dest, data)
        elif name == "COM sel_delete":
            for layer in self.affected:
                rows = _rows(self.data[layer])
                for row in self.selection:
                    rows.remove(row)
                self.data[layer] = "\n".join(rows) if self.selection else ""
                if self.issue == "damage original" and layer.startswith("xytd_fb_"):
                    self.data[layer] = self.data[layer].replace(";.name=t", ";.name=changed")
            self.selection = []
        elif name == "COM get_dynamic_text_value":
            self.replies[-1] = (params["text"].replace("$$layer", params["layer"].upper())
                                .replace("$$job", "JobX").replace("$$yyyy -$$mm -$$dd", "2026 -12 -27"))
        elif name == "COM add_text":
            layer, = self.affected
            mirror = "Y" if params["mirror"] == "yes" else "N"
            self._append(layer, f"#T {params['x']} {params['y']} {params['fontname']} P "
                                f"{params['angle']} {mirror} {params['x_size']} {params['y_size']} "
                                f"{params['w_factor']} '{params['text']}' 1;.nomenclature")
        elif name == "COM add_line":
            layer, = self.affected
            self.add_lines.append((layer, *(float(params[k]) for k in ("xs", "ys", "xe", "ye"))))
            self._append(layer, f"#L {params['xs']} {params['ys']} {params['xe']} {params['ye']} r1 P 0")
        elif name == "COM get_affect_layer" and self.issue == "other layer" and self.affected == ["gtl"]:
            self.replies[-1] = "gtl unowned"
        elif name == "COM sel_copy_other":
            source, = self.affected
            layer = params["target_layer"]
            self.write_layers.append((name, (source, layer)))
            if layer == "gbl" and source.startswith("xytd_fs_"):
                if self.issue == "lost":
                    self.replies.clear()
                    raise EOFError("disconnected")
                if self.issue in ("manual pad", "late pad"):
                    self.data["gtl"] += "\n#P 8 9 r100 P 0 0 N ;.name=manual"
                if self.issue in ("reject", "restore fails", "manual pad"):
                    self.replies.clear()
                    self.replies.extend(("19", "write error"))
                    return
            if layer == "gbl" and self.issue == "restore fails":
                return
            data = "\n".join(self.selection) if self.selection else self.data[source]
            if layer.startswith("xytd_fbak_") and self.issue == "backup order":
                data = "\n".join(reversed(data.splitlines()))
            if layer == "gbl" and self.issue == "strip attr" and source.startswith("xytd_fs_"):
                data = data.replace(";.name=b", "")
            self._append(layer, data)


class PanelCase(unittest.TestCase):
    def setUp(self):
        scratch = test_tmp_dir() / f"tmp_fengbian_{uuid4().hex}"
        scratch.mkdir()
        self.addCleanup(shutil.rmtree, scratch)
        environment = patch.dict(os.environ, {"GENESIS_DIR": str(scratch)}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        isolate_step_naming(self, scratch)
        self.transport = PanelTransport({"t", "b", "gtl", "gbl"})
        self.client = GenesisClient(self.transport)
        active = patch.object(self.client, "get_active_context", return_value=("JobX", "pnl"))
        active.start()
        self.addCleanup(active.stop)

    def run_mode(self, mode="pnl", step="pnl", **kwargs):
        service = FengbianService(self.client, mode)
        return service.run(FengbianRequest("JobX", step, mode, **kwargs))

class FengbianModesTests(PanelCase):
    def calls(self, command):
        return [(p, layers) for name, p, layers in self.transport.events if name == command]

    def created(self, kind):
        return [layer for layer in self.transport.created if layer.startswith(f"xytd_{kind}_")]

    def assert_mesh(self, count):
        from xytd_cam.modules.fengbian_params import _MESH_SOLID_SR_FILL, _MESH_SR_FILL

        locked = dict(
            polarity="positive", step_margin_x=1.5, step_margin_y=1.5, step_max_dist_x=2540, step_max_dist_y=2540,
            sr_margin_x=0, sr_margin_y=0, sr_max_dist_x=0, sr_max_dist_y=0, nest_sr="no", stop_at_steps="",
            consider_feat="no", consider_drill="no", consider_rout="no", dest="affected_layers", attributes="no",
            use_profile="use_profile", fill_overlap_areas="no",
        )
        with patch.dict(_MESH_SR_FILL, {"step_margin_y": 99, "sr_margin_x": 99}):
            self.assertEqual(_MESH_SOLID_SR_FILL, locked)
        fill, solid, *_ = [p for p, _ in self.calls("fill_params")]
        self.assertEqual(solid["type"], "solid")
        for key, expected in dict(type="standard", std_type="cross", std_angle="45", std_line_width="200",
                                  std_step_dist="500", outline_draw="yes", outline_width="200",
                                  outline_invert="no").items():
            self.assertEqual(fill[key], expected)
        (grid, stages), *others = self.calls("sr_fill")
        self.assertEqual(len(stages), count)
        self.assertEqual([grid[k] for k in ("step_margin_x", "step_margin_y", "sr_margin_x", "sr_margin_y",
                                            "nest_sr", "use_profile")],
                         ["1.5", "1.5", "0.3", "0.3", "yes", "use_profile"])
        edges = self.created("fedge")
        self.assertEqual(len(edges), 1)
        self.assertEqual([(p, a) for p, a in others if p["nest_sr"] == "no"],
                         [({k: str(v) for k, v in locked.items()}, (edge,)) for edge in edges])
        merges = [(p["source_layer"], p["dest_layer"], p["invert"]) for p, _ in self.calls("merge_layers")
                  if p["source_layer"] in edges]
        self.assertEqual(merges, [(edges[0], s, "no") for s in stages])
        for stage in stages:
            self.assertIn(";edge", self.transport.removed[stage])

    def assert_profile(self, expansions, mesh_count=0):
        fill, = self.created("ff")
        trim, = self.created("ft")
        islands, = self.created("fi")
        profile, = [p for p, layers in self.calls("sr_fill") if layers == (fill,)]
        for key in ("step_margin_x", "step_margin_y", "sr_margin_x", "sr_margin_y"):
            self.assertEqual(profile[key], "0")
        self.assertEqual(self.calls("sel_break_isl_hole"), [({"islands_layer": islands, "holes_layer": trim}, (fill,))])
        self.assertEqual([a for p, a in self.calls("sel_resize") if p["size"] == "600"], [(trim,)])
        for kind in ("fp", "fg", "fk", "fn", "fclean"):
            self.assertFalse(self.created(kind))
        self.assertEqual(len(self.created("fe")), expansions.count("fe"))
        merges = [p for p, _ in self.calls("merge_layers")]
        trimmed = []
        for stage, flat, kind in zip(self.created("fs"), self.created("fb"), expansions, strict=True):
            actual = [(p["source_layer"], p["invert"]) for p in merges if p["dest_layer"] == stage]
            expected = []
            if kind:
                if stage in self.created("fs")[:mesh_count]:
                    expected.append((self.created("fedge")[0], "no"))
                expanded = actual[-2][0]
                self.assertIn(expanded, self.created(kind))
                expected.append((expanded, "no"))
                trimmed.extend([expanded, flat])
            self.assertEqual(actual, expected + [(flat, "yes")])
        self.assertCountEqual([(p["dest_layer"], p["invert"]) for p in merges if p["source_layer"] == trim],
                              [(dest, "yes") for dest in trimmed])
        self.assertCountEqual([a for _, a in self.calls("contourize_layer")], [(dest,) for dest in trimmed])

    def add_non_pads(self):
        self.transport.data["t"] += (
            "\n#L 1 1 2 2 r100 P 0\n#A 1 1 2 2 1 2 r100 P 0 Y\n"
            "#S P 0\n#OB 1 1 I\n#OS 3 1\n#OS 3 3\n#OS 1 1\n#OE\n#SE"
        )

    def test_resize_includes_residual_lines_and_arcs_after_contourizing(self):
        self.add_non_pads()
        self.transport.issue = "residual strokes"
        result = self.run_mode("mesh_pnl")
        self.assertTrue(result.ok, result.message)
        layer, = self.created("fl")
        self.assertIn("#L 1 1 2 2 r60", self.transport.removed[layer])
        self.assertIn("#A 1 1 2 2 1 2 r60", self.transport.removed[layer])

    def test_mesh_direct_shares_edge_and_expands_non_text(self):
        self.add_non_pads()
        _, result = FengbianService(self.client, "mesh_pnl").run_if_ready()
        self.assertTrue(result.ok, result.message)
        self.assert_mesh(2)
        self.assert_profile(["fe", "fc"], mesh_count=2)
        self.assertIn("line;arc;surface", [p["feat_types"] for p, _ in self.calls("sel_multi_feat")])
        self.assertEqual(len(self.created("fl")), 1)
        self.assertEqual([p["size"] for p, _ in self.calls("sel_resize")].count("500"), 3)

    def test_complex_skips_none_and_isolates_solid_mesh_and_vent(self):
        self.transport.set_layers(("t", "gtl", "2", "l2", "3", "l3", "4", "l4", "b", "gbl"))
        styles = (("gtl", "mesh"), ("l2", "solid"), ("l3", "vent:135"), ("l4", "vent:45"), ("gbl", "none"))
        original = self.transport.data["gbl"]
        result = self.run_mode("complex", layer_styles=styles)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_targets, ("gtl", "l2", "l3", "l4"))
        self.assertEqual(self.transport.data["gbl"], original)
        self.assertNotIn("b", [p["source_layer"] for p, _ in self.calls("flatten_layer")])
        self.assert_mesh(1)
        self.assert_profile(["fc", None, "fc", "fc"], mesh_count=1)
        self.assert_vent(["45", "135"])
        self.assertEqual([p["step_margin_x"] for p, _ in self.calls("sr_fill")].count("1"), 1)

    def test_complex_solid_only_inverts_flattened_text_and_pads_in_reverse_order(self):
        self.transport.data["b"] += "\n#T 1 2 standard P 0 1 1 1 '$$layer' 1;.nomenclature"
        result = self.run_mode("complex", layer_styles=(("gtl", "solid"), ("gbl", "solid")))
        self.assertTrue(result.ok, result.message)
        self.assertEqual([p["type"] for p, _ in self.calls("fill_params")], ["solid"])
        (params, stages), = self.calls("sr_fill")
        self.assertEqual((params["sr_margin_x"], params["sr_margin_y"]), ("0.3", "0.3"))
        self.assertEqual(stages, tuple(self.created("fs")))
        self.assertEqual([(p["source_layer"], p["dest_layer"], p["invert"]) for p, _ in self.calls("merge_layers")],
                         [(a, b, "yes") for a, b in zip(reversed(self.created("fb")), reversed(stages), strict=True)])
        self.assertEqual(set(self.transport.created), set(self.created("fb") + self.created("fs") + self.created("fbak")))
        self.assertFalse(self.calls("contourize_layer"))
        self.assertIn("#T 1 2 standard N 0 1 1 1 '$$layer' 1;.nomenclature", self.transport.data["gbl"])

    def test_mesh_lines_only_clip_in_place(self):
        self.transport.set_layers(("t", "gtl"))
        self.transport.data["t"] = "#L 1 1 2 2 r100 P 0"
        result = self.run_mode("mesh_pnl")
        self.assertTrue(result.ok, result.message)
        self.assert_profile(["fl"], mesh_count=1)
        self.assertFalse(self.created("fc"))

    def test_complex_mixed_text_and_pad_stack_order_and_polarity(self):
        self.transport.set_layers(("t", "gtl", "2", "l2", "b", "gbl"))
        for source in ("t", "2", "b"):
            self.transport.data[source] += ("\n#T 1 2 standard P 0 1 1 1 'ID' 1;.nomenclature"
                                            "\n#T 10 2 standard P 0 1 1 1 '$$layer' 1;.nomenclature")
        styles = (("gtl", "mesh"), ("l2", "solid"), ("gbl", "vent:45"))
        result = self.run_mode("complex", layer_styles=styles)
        self.assertTrue(result.ok, result.message)
        grid, solid, vent = self.created("fs")
        merges = [p for p, _ in self.calls("merge_layers")]

        def stack(dest):
            return [(p["source_layer"].split("_")[1], p["invert"]) for p in merges if p["dest_layer"] == dest]

        self.assertEqual(stack(solid), [("fb", "yes")])
        base = [("fc", "no"), ("fb", "yes"), ("fbase", "no")]
        self.assertEqual(stack(grid), [("fedge", "no"), *base, ("ftxt", "yes")])
        self.assertEqual(stack(vent), [*base, ("fz", "yes"), ("ftxt", "yes")])
        self.assertEqual((stack("gtl"), stack("l2"), stack("gbl")), ([("fx", "yes")], [], [("fx", "no")]))
        for kind in ("fp", "fe", "fg", "fk", "fn", "fclean"):
            self.assertFalse(self.created(kind))

    def test_text_removal_detects_original_damage_before_trim(self):
        self.transport.data["t"] += "\n#T 1 2 standard P 0 1 1 1 'ID' 1;.nomenclature"
        self.transport.issue = "damage original"
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode("mesh_pnl")
        self.assertFalse(result.ok)
        self.assertIn("未能独立移除", result.message)
        self.assertFalse(any(p["dest_layer"] == self.created("fb")[0] for p, _ in self.calls("merge_layers")))
        self.assertFalse(self.created("fbak"))

    def assert_vent(self, angles):
        params = [p for p, _ in self.calls("fill_params") if p["type"] == "standard" and p["std_type"] == "line"]
        self.assertEqual([p["std_angle"] for p in params], angles)
        for p in params:
            for key, expected in dict(std_line_width="8000", std_step_dist="10000", std_indent="odd",
                                      cut_prims="yes", outline_draw="no", outline_width="0").items():
                self.assertEqual(p[key], expected)
        self.assertEqual(self.calls("fill_params")[-1][0]["type"], "solid")

    def test_vent_groups_defaults_and_only_expands_pads_and_surfaces(self):
        self.transport.set_layers(("t", "gtl", "2", "l2", "b", "gbl"))
        self.add_non_pads()
        result = self.run_mode("vent_pnl")
        self.assertTrue(result.ok, result.message)
        self.assert_vent(["45", "135"])
        self.assert_profile(["fe", "fc", "fc"])
        self.assertFalse(self.created("fedge"))
        stages = self.created("fs")
        self.assertEqual([a for p, a in self.calls("sr_fill") if p["step_margin_x"] == "1.5"],
                         [tuple(stages[:2]), (stages[2],)])
        self.assertEqual([p["feat_types"] for p, (layer,) in self.calls("sel_multi_feat")
                          if layer in self.created("fb")], ["pad", "pad", "pad", "surface"])
        self.assertEqual([p["size"] for p, _ in self.calls("sel_resize")].count("500"), 4)
        cleaned = [p for p, (layer,) in self.calls("sel_contourize") if layer in self.created("fc")]
        self.assertEqual([(p["clean_hole_size"], p["clean_hole_mode"]) for p in cleaned], [("8000", "x_and_y")] * 3)

    def test_only_selected_never_flattens_reads_features_or_writes_unselected_pairs(self):
        before = self.transport.data.copy()
        result = self.run_mode("vent_pnl", only_selected=True, fill_angles=(("gbl", "45"),))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_targets, ("gbl",))
        self.assert_vent(["45"])
        self.assertEqual([p["source_layer"] for p, _ in self.calls("flatten_layer")], ["b"])
        for layer in ("t", "gtl"):
            self.assertEqual(before[layer], self.transport.data[layer])
            self.assertFalse(any(layer in layers for _, layers in self.transport.write_layers))
            self.assertFalse(any(f"/{layer} -d FEATURES" in p["args"] for p, _ in self.calls("info")))

    def test_missing_pair_blocks_all_modes_even_when_unselected(self):
        self.transport.set_layers(("t", "gtl", "2"))
        for mode in ("set", "pnl", "mesh_pnl", "vent_pnl", "complex"):
            with self.subTest(mode=mode):
                step = "set" if mode == "set" else "pnl"
                context = FengbianService(self.client, mode, job="JobX", step=step).load_context()
                self.assertEqual(context.missing_layers, ("l2",))
                self.assertEqual(len(context.skipped_pairs), 8)
                result = self.run_mode(mode, step, only_selected=True, fill_angles=(("gtl", "45"),),
                                       layer_styles=(("gtl", "mesh"),))
                self.assertFalse(result.ok)
                self.assertIn("l2", result.message)
                self.assertFalse(self.transport.operations())

    def test_configured_modes_require_dialog_and_reject_invalid_selections(self):
        for mode in ("vent_pnl", "complex"):
            self.assertIsNone(FengbianService(self.client, mode).run_if_ready()[1])
        for mode, kwargs in (
            ("vent_pnl", dict(only_selected=True)),
            ("vent_pnl", dict(fill_angles=(("gtl", "45"),))),
            ("vent_pnl", dict(only_selected=True, fill_angles=(("gtl", "90"),))),
            ("vent_pnl", dict(only_selected=True, fill_angles=(("gtl", "45"), ("gtl", "135")))),
            ("complex", dict(layer_styles=(("gtl", "none"),))),
            ("complex", dict(layer_styles=(("gtl", "vent:90"),))),
            ("complex", dict(layer_styles=(("l2", "mesh"),))),
            ("complex", dict(layer_styles=(("gtl", "none"), ("gtl", "solid")))),
        ):
            with self.subTest(kwargs=kwargs), self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
                self.assertFalse(self.run_mode(mode, **kwargs).ok)
                self.assertFalse(self.transport.operations())

    def test_empty_edge_silent_edge_merge_and_negative_trim_abort_before_commit(self):
        before = self.transport.data.copy()
        for issue in ("empty edge", "skip edge", "negative trim", "skip contour"):
            with self.subTest(issue=issue), self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
                self.transport.issue = issue
                result = self.run_mode("mesh_pnl")
                self.assertFalse(result.ok)
                self.assertIn("负极性" if issue in ("negative trim", "skip contour") else "fedge", result.message)
                self.assertFalse(self.created("fbak"))
                self.assertEqual(self.transport.data, before)
