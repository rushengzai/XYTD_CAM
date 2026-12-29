"""封边文字的 FEATURES 兼容性、分流、铜底与提交边界。"""

import unittest
from unittest.mock import patch

from xytd_cam.modules.fengbian import _PanelWork
from xytd_cam.modules.fengbian_text import _dynamic_text_rows, _text_rows, _text_spec

if __package__:
    from .test_fengbian_modes import PanelCase
else:
    from test_fengbian_modes import PanelCase


def label(x, value, y=2):
    return f"#T {x} {y} simple P 0 N 1.6 1.8 0.65617 '{value}' 1;.nomenclature"


class TextParsingTests(unittest.TestCase):
    def test_number_orientation_mirror_and_attributes(self):
        for prefix in ("#T", "#15 #T", "#15 T"):
            for orientation in ("0", "90 Y", "0 N"):
                for tail in (" 1;.nomenclature", ";.nomenclature", " 1", ""):
                    row = f"{prefix} -1.25 2 simple P {orientation} 1.6 1.8 0.65617 '$$layer (-)'{tail}"
                    with self.subTest(row=row):
                        dynamic, = _dynamic_text_rows("### Layer - fb features data ###\n" + row)
                        spec = _text_spec(dynamic)
                        self.assertEqual(spec["text"], "$$layer (-)")
                        self.assertEqual((spec["x"], spec["y"]), ("-1.25", "2"))
                        self.assertEqual((spec["x_size"], spec["y_size"], spec["line_width"]),
                                         ("1.6", "1.8", "0.65617"))
                        self.assertEqual(spec["mirror"], "Y" if orientation == "90 Y" else "N")
                        self.assertEqual(spec["angle"], orientation.split()[0])

    def test_marker_in_attribute_is_not_dynamic(self):
        row = label(1, "STATIC") + ",.comment=$$job"
        self.assertFalse(_dynamic_text_rows(row))
        self.assertEqual(_text_spec(row)["text"], "STATIC")

    def test_orient_quarter_turns_and_mirrors(self):
        for orient in range(8):
            spec = _text_spec(f"#15 #T 3 4 simple P {orient} 1 2 0.5 '$$job';.attr")
            self.assertEqual(spec["angle"], str((orient % 4) * 90))
            self.assertEqual(spec["mirror"], "Y" if orient >= 4 else "N")


class TextProcessTests(PanelCase):
    def setUp(self):
        super().setUp()
        self.transport.set_layers(("t", "gtl"))

    def _run(self, mode="mesh_pnl", **kwargs):
        result = self.run_mode(mode, **kwargs)
        self.assertTrue(result.ok, result.message)
        return [_text_spec(row) for row in _text_rows(self.transport.data["gtl"])]

    def _merges(self, kind):
        return [p for name, p, _ in self.transport.events
                if name == "merge_layers" and p["source_layer"].startswith(f"xytd_{kind}_")]

    def _boxes(self):
        lines = self.transport.add_lines
        self.assertEqual(len(lines) % 4, 0)
        boxes = []
        for i in range(0, len(lines), 4):
            group = lines[i:i+4]
            points = {(x, y) for _, x, y, _, _ in group}
            self.assertEqual(points, {(x, y) for _, _, _, x, y in group})
            self.assertEqual(len(points), 4)
            self.assertTrue(all(x1 == x2 or y1 == y2 for _, x1, y1, x2, y2 in group))
            xs, ys = zip(*points)
            boxes.append((min(xs), min(ys), max(xs), max(ys)))
        return sorted(boxes)

    def test_two_static_labels_have_separate_trimmed_bases_and_original_knockouts(self):
        self.transport.data["t"] = label(1, "A") + "\n#15 " + label(101, "B", 50)
        rows = self._run("mesh_pnl")
        self.assertEqual([(s["text"], s["polarity"]) for s in rows], [("A", "N"), ("B", "N")])
        self.assertEqual(self._boxes(), [(0.75, 1.75, 3.25, 3.25), (100.75, 49.75, 103.25, 51.25)])
        self.assertTrue(all(p["symbol"] == "r1" for n, p, _ in self.transport.events if n == "add_line"))
        knockout, = self._merges("ftxt")
        self.assertEqual(knockout["invert"], "yes")
        self.assertTrue(knockout["dest_layer"].startswith("xytd_fs_"))
        self.assertFalse(self._merges("fx"))
        self.assertFalse(any(n == "sel_resize" and p["size"] == "500" for n, p, _ in self.transport.events))
        trims = self._merges("ft")
        self.assertEqual(len(trims), 1)
        self.assertTrue(trims[0]["dest_layer"].startswith("xytd_fbase_"))
        self.assertEqual(self._box_passes(), 1)
        self.assertTrue(all(p["invert"] == "yes" for p in trims))
        self.assertIn(";.nomenclature", self.transport.data["gtl"])

    def test_fully_trimmed_text_base_skips_merge_and_keeps_knockout(self):
        self.transport.data["t"] = label(1, "INSIDE")
        self.transport.issue = "empty text base"
        row, = self._run()
        self.assertEqual((row["text"], row["polarity"]), ("INSIDE", "N"))
        base, = [k for k in self.transport.removed if k.startswith("xytd_fbase_")]
        self.assertEqual(self.transport.removed[base], "")
        self.assertFalse(self._merges("fbase"))
        self.assertFalse(any(k.startswith("xytd_fclean_") for k in self.transport.created))

    def _box_passes(self):
        return sum(n == "sel_contourize" and p.get("clean_hole_size") == "8000"
                   and a[0].startswith(("xytd_fcu_", "xytd_fbase_")) for n, p, a in self.transport.events)

    def _info_layers(self, field):
        return [p["args"].split()[3].split("/")[-1] for n, p, _ in self.transport.events
                if n == "info" and p["args"].endswith("-d " + field)]

    def test_same_label_on_two_layers_reuses_relative_bounds(self):
        self.transport.set_layers(("t", "gtl", "b", "gbl"))
        self.transport.data.update(t=label(-2, "ID", 5), b=label(100.125, "ID", -1))
        self._run()
        self.assertEqual(self._boxes(), [(-2.25, 4.75, 0.25, 6.25), (99.875, -1.25, 102.375, 0.25)])
        self.assertEqual(len(self._info_layers("LIMITS")), 1)
        self.assertEqual(sum(n == "sel_contourize" and a[0].startswith("xytd_fcu_")
                             for n, _, a in self.transport.events), 1)

    def test_close_boxes_split_and_far_box_reuses_first_group(self):
        self.transport.data["t"] = "\n".join(label(x, "ID") for x in (1, 2, 10))
        self._run()
        self.assertEqual(self._box_passes(), 2)
        self.assertEqual(len(self._info_layers("LIMITS")), 1)
        self.assertEqual(self._boxes(), [(0.75, 1.75, 3.25, 3.25), (1.75, 1.75, 4.25, 3.25),
                                         (9.75, 1.75, 12.25, 3.25)])

    def test_version_and_orientation_change_measurement_but_attributes_do_not(self):
        self.transport.data["t"] = "\n".join((label(1, "ID"), label(10, "ID") + ",.comment=second",
                                              label(20, "ID").replace(" 1;", " 2;"),
                                              label(30, "ID").replace("0 N", "90 Y")))
        self._run()
        self.assertEqual(len(self._info_layers("LIMITS")), 3)
        self.assertEqual(self._box_passes(), 1)

    def test_dynamic_mesh_exports_stage_once_and_target_twice(self):
        self.transport.data["gtl"] = ""
        self.transport.data["t"] += "\n" + label(5, "$$layer")
        self._run()
        layers = self._info_layers("FEATURES")
        stage, = (k for k in self.transport.created if k.startswith("xytd_fs_"))
        self.assertEqual(layers.count(stage), 1)
        self.assertEqual(layers.count("gtl"), 2)

    def test_no_text_no_copper_base(self):
        self.assertEqual(self._run(), [])
        self.assertFalse(self.transport.add_lines)
        self.assertFalse(any(n in ("get_dynamic_text_value", "add_text") for n, _, _ in self.transport.events))
        self.assertFalse(any(k.startswith(("xytd_fcu_", "xytd_ftxt_", "xytd_fx_", "xytd_fz_"))
                             for k in self.transport.created))

    def _mixed_vent(self, mode, **kwargs):
        self.transport.data["t"] += "\n" + label(10, "$$layer") + "\n" + label(10.1, "NEAR")
        commit = _PanelWork.commit
        boundary = []

        def check_commit(work):
            boundary.append(len(self.transport.events))
            return commit(work)

        with patch.object(_PanelWork, "commit", check_commit):
            rows = self._run(mode, **kwargs)
        self.assertCountEqual([(s["text"], s["polarity"]) for s in rows], [("NEAR", "N"), ("$$layer", "P")])
        self.assertTrue(any(len(hit) > 1 for hit in self.transport.boxes))
        fx, = self._merges("fx")
        self.assertEqual((fx["dest_layer"], fx["invert"]), ("gtl", "no"))
        self.assertEqual(self.transport.removed[fx["source_layer"]], label(10, "$$layer"))
        self.assertEqual(self._boxes(), [(9.85, 1.75, 12.35, 3.25)])
        fz, = self._merges("fz")
        self.assertTrue(fz["dest_layer"].startswith("xytd_fs_"))
        self.assertEqual(fz["invert"], "yes")
        self.assertEqual([(p["source_layer"].split("_")[1], p["invert"])
                          for n, p, _ in self.transport.events
                          if n == "merge_layers" and p["dest_layer"] == fz["dest_layer"]],
                         [("fc", "no"), ("fb", "yes"), ("fbase", "no"), ("fz", "yes"), ("ftxt", "yes")])
        before, after = self.transport.events[:boundary[0]], self.transport.events[boundary[0]:]
        self.assertIn(fz, [p for n, p, _ in before if n == "merge_layers"])
        self.assertEqual([p for n, p, _ in after if n == "merge_layers"], [fx])
        self.assertFalse(any(n in ("add_text", "get_dynamic_text_value", "sel_resize", "sel_contourize")
                             for n, _, _ in after))
        self.assertTrue(any(n == "sel_resize" and p["size"] == "3000" and p["corner_ctl"] == "no"
                            and a == (fz["source_layer"],) for n, p, a in before))
        self.assertTrue(any(n == "add_text" and p["text"] == "GTL" and a == (fz["source_layer"],)
                            for n, p, a in before))

    def test_vent_nearby_mixed_labels(self):
        self._mixed_vent("vent_pnl")

    def test_complex_vent_nearby_mixed_labels(self):
        self._mixed_vent("complex", layer_styles=(("gtl", "vent:135"),))

    def test_dynamic_only_uses_target_for_local_base_and_restores_negative(self):
        self.transport.data["t"] = label(7, "$$layer (-)")
        row, = self._run()
        self.assertEqual((row["text"], row["polarity"]), ("$$layer (-)", "N"))
        self.assertFalse(self.transport.boxes)
        self.assertEqual(self._boxes(), [(6.75, 1.75, 9.25, 3.25)])
        self.assertEqual(self._merges("fx")[0]["invert"], "yes")
        self.assertFalse(self._merges("fz"))
        events = self.transport.events
        self.assertEqual([p["layer"] for n, p, _ in events if n == "get_dynamic_text_value"], ["gtl"])
        self.assertEqual([p["text"] for n, p, _ in events if n == "add_text"], ["GTL (-)"])

    def test_unresolved_variable_stops_before_backup_or_write(self):
        self.transport.data["t"] = label(1, "$$unknown")
        original = self.transport.data["gtl"]
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            self.assertFalse(self.run_mode("vent_pnl").ok)
        self.assertEqual(self.transport.data["gtl"], original)
        self.assertFalse(any(k.startswith("xytd_fbak_") for k in self.transport.created))

    def test_complex_solid_text_is_inverted_directly_and_mesh_uses_bases(self):
        self.transport.set_layers(("t", "gtl", "b", "gbl"))
        for layer in ("t", "b"):
            self.transport.data[layer] = "\n".join((label(5, "ID"), label(5.1, "$$layer"), label(60, "$$job")))
        self._run("complex", layer_styles=(("gtl", "mesh"), ("gbl", "solid")))
        self.assertFalse(self._merges("fz"))
        self.assertEqual(len(self._boxes()), 3)
        self.assertEqual(len(self._merges("fx")), 1)
        self.assertEqual(self._merges("fx")[0]["dest_layer"], "gtl")
        for layer in ("gtl", "gbl"):
            rows = [_text_spec(row) for row in _text_rows(self.transport.data[layer])]
            self.assertCountEqual([s["text"] for s in rows], ["ID", "$$layer", "$$job"])
            self.assertEqual({s["polarity"] for s in rows}, {"N"})
        self.assertCountEqual([p["text"] for n, p, _ in self.transport.events if n == "add_text"],
                              ["GTL", "JobX"])

    def test_indistinguishable_mixed_selection_never_writes_target(self):
        self.transport.data["t"] = label(1, "$$layer") + "\n" + label(1, "STATIC")
        before = self.transport.data.copy()
        with self.assertLogs("xytd_cam.modules.fengbian", "ERROR"):
            result = self.run_mode("vent_pnl")
        self.assertFalse(result.ok)
        self.assertIn("无法可靠分离", result.message)
        self.assertEqual(self.transport.data, before)

    def test_failed_dynamic_merge_restores_confirmed_stage(self):
        self.transport.data["t"] = label(3, "$$job")
        before = self.transport.data.copy()
        merge = _PanelWork._merge_checked

        def reject_variable(work, source, dest, invert="no"):
            if dest == "gtl":
                raise RuntimeError("变量合并被拒")
            return merge(work, source, dest, invert)

        with patch.object(_PanelWork, "_merge_checked", reject_variable), self.assertLogs(
            "xytd_cam.modules.fengbian", "ERROR"
        ):
            result = self.run_mode("vent_pnl")
        self.assertFalse(result.ok)
        self.assertIn("已恢复并复核", result.message)
        self.assertEqual(self.transport.data, before)

    def test_dynamic_text_can_be_interleaved_with_unchanged_features(self):
        self.transport.data["t"] += "\n" + label(3, "$$job") + "\n" + label(10, "STATIC")
        merge = _PanelWork._merge_checked

        def interleave(work, source, dest, invert="no"):
            merge(work, source, dest, invert)
            if dest == "gtl":
                rows = self.transport.data[dest].splitlines()
                rows.insert(1, rows.pop())
                self.transport.data[dest] = "\n".join(rows)

        with patch.object(_PanelWork, "_merge_checked", interleave):
            rows = self._run()
        self.assertEqual([row["text"] for row in rows], ["$$job", "STATIC"])

    def test_manual_pad_during_dynamic_merge_preserves_target_and_backup(self):
        self.transport.data["t"] = label(3, "$$job")
        original = self.transport.data["gtl"]
        merge = _PanelWork._merge_checked

        def add_pad(work, source, dest, invert="no"):
            if dest == "gtl":
                self.transport.data[dest] += "\n#P 8 9 r100 P 0 0 N ;.name=manual"
            merge(work, source, dest, invert)

        with patch.object(_PanelWork, "_merge_checked", add_pad), self.assertLogs(
            "xytd_cam.modules.fengbian", "ERROR"
        ):
            result = self.run_mode("mesh_pnl")
        self.assertFalse(result.ok)
        self.assertIn("保留备份", result.message)
        self.assertIn(";.name=manual", self.transport.data["gtl"])
        backup, = [k for k in self.transport.data if k.startswith("xytd_fbak_")]
        self.assertEqual(self.transport.data[backup], original)
