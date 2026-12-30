import hashlib
import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from test_makedwg import FakeGenesis, bounds
from test_makedwg_frame import genesis_dxf, _pairs, _records, _section
from xytd_cam.modules.makedwg.layout import encode_dxf_unicode, inspect_makedwg_dxf
from xytd_cam.modules.makedwg.layout import relabel
from xytd_cam.modules.makedwg.rules import (
    RULE_FILE, Material, Override, Standard, compare_rules, default_rules, load_rules, merge_rules, read_rules,
    resolve_units, rules_path, save_rules, suggest_materials, write_rules,
)
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.contracts import LayerMeta, MakeDwgRequest, MakeDwgExportRequest
from tests.temp_paths import temp_dir


class RuleCase(unittest.TestCase):
    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        for p in (patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self.root / "prefs.json"),
                                        "XYTD_EXPORT_STATE_PATH": str(self.root / "state.json"),
                                        "TEMP": str(self.root)}),
                  patch("xytd_cam.modules.makedwg.service._GENESIS_TEMP_ROOT", self.root)):
            p.start()
            self.addCleanup(p.stop)
        self.rules = default_rules()


class RuleTests(RuleCase):
    def test_factory_rules_match_supplied_file_and_group_by_prefix(self):
        source = Path(__file__).resolve().parents[1] / "assets" / RULE_FILE
        digest = hashlib.sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        self.assertEqual(digest, "2d2948e1bbe14f00ef5139f76381bf769975b7531e5587fa8cfd4c873b65b107")
        self.assertEqual(load_rules(), read_rules(source))
        self.assertFalse(rules_path().exists())
        self.assertEqual((len(self.rules.standard), len(self.rules.materials)), (16, 7))
        bases = ("fr4", "pi", "a", "sus", "gwj", "ad", "pm")
        top, bottom = [tuple(prefix + name for name in bases) for prefix in ("t-", "b-")]
        names = ("GKO", "F01", "l2", "mk", "outline", "fr4-b") + bottom + top
        units = resolve_units([LayerMeta(n) for n in names], self.rules)
        self.assertEqual([(u.members, u.title) for u in units[:2]], [(("F01",), "钻孔+外形"), (("GKO",), "外形")])
        self.assertEqual([u.unknown for u in units[2:-2]], [(n,) for n in names[2:6]])
        self.assertEqual([(u.members, u.title, u.side) for u in units[-2:]],
                         [(top, "正面辅料", "top"), (bottom, "反面辅料", "bottom")])

    def test_frozen_defaults_are_independent_of_saved_preferences(self):
        bundled = self.root / "_internal"
        factory = replace(self.rules, top_title="包内正面")
        write_rules(bundled / "assets" / RULE_FILE, factory)
        with patch("sys._MEIPASS", str(bundled), create=True):
            self.assertEqual(load_rules(), factory)
            save_rules(self.rules)
            self.assertEqual(load_rules(), self.rules)
            self.assertEqual(default_rules(), factory)

    def test_inner_copper_aliases_resolve_independently_without_conflicts(self):
        # 旧用户保存的内层规则在升级后仍可用。
        inner = (Standard("l2, in2, mid2, sig2, l3, in3, mid3, sig3", "内层线路", "top"),
                 Standard("l4, in4, mid4, sig4, l5, in5, mid5, sig5", "内层线路", "bottom"))
        save_rules(replace(self.rules, standard=self.rules.standard + inner))
        layers = [LayerMeta(f"{prefix}{i}") for i in range(2, 6) for prefix in ("L", "in", "mid", "sig")]
        units = resolve_units(layers, load_rules())
        self.assertEqual([(u.members, u.title, u.side) for u in units],
                         [((layer.name,), "内层线路", "top" if i < 8 else "bottom")
                          for i, layer in enumerate(layers)])

    def test_round_trip_and_last_valid_backup(self):
        self.assertEqual(load_rules(), self.rules)
        self.assertEqual(self.rules.materials[0], Material("FR4补强", "fr4", "t-fr4", "b-fr4"))
        save_rules(self.rules)
        updated = replace(self.rules, top_title="正面补强", standard=self.rules.standard[::-1])
        save_rules(updated)
        self.assertEqual(load_rules(), updated)
        self.assertEqual(read_rules(rules_path().with_suffix(".bak.json")), self.rules)
        invalid = self.root / "import.json"
        for value in ('{"version":2}', '{"version":1,"version":1}', '[1]', '{}', '{'):
            invalid.write_text(value)
            with self.assertRaises(ValueError):
                read_rules(invalid)
            self.assertEqual(load_rules(), updated)

    def test_conflicts_and_import(self):
        addition = Standard("new", "新增", "none")
        collision = Standard("B-fr4", "独立", "top")
        for rule in (collision, Standard("a， A", "重名", "top"), Standard("x", "特殊", "left"),
                     Standard("x", "", "bottom"), Standard("y", "非法", "none", 1)):
            with self.assertRaises(ValueError):
                save_rules(replace(self.rules, standard=self.rules.standard + (rule,)))
        self.assertFalse(rules_path().exists())
        update = replace(self.rules.standard[0], title="正面铜箔")
        other = replace(self.rules, standard=(addition, collision, update, self.rules.standard[1]),
                        materials=(), bottom_title="背面补强")
        diff = list(compare_rules(self.rules, other))
        self.assertEqual([item[0] for item in diff], ["新增", "冲突", "修改", "相同"])
        merged = merge_rules(self.rules, other, [addition, update])
        self.assertEqual(merged.standard[0], update)
        self.assertEqual(merged.standard[-1], addition)
        self.assertEqual(merged.materials, self.rules.materials)
        self.assertEqual(merged.bottom_title, self.rules.bottom_title)
        other = merge_rules(self.rules, other, [collision], use_titles=True)
        self.assertEqual(other.materials, self.rules.materials[1:])
        self.assertEqual(other.bottom_title, "背面补强")

    def test_pairing_aliases_order_and_override(self):
        pi, gp = suggest_materials(["PI-T", "pi-b", "gp-b"])
        self.assertEqual((pi.top, pi.bottom, gp.top, gp.bottom), ("PI-T", "pi-b", "", "gp-b"))
        rules = replace(self.rules, standard=self.rules.standard[::-1],
                        materials=(Material("FR4补强", "fr4", "fr4-t", "fr4-b"), pi, gp))
        layers = [LayerMeta(n) for n in ("fr4-b", "pi-b", "cad-t", "top", "gbo", "PI-T", "drl", "tape")]
        units = resolve_units(layers, rules)
        self.assertEqual([u.title for u in units], ["钻孔+外形", "反面字符", "正面线路", "cad-t", "tape",
                                                    "正面辅料", "反面辅料"])
        self.assertEqual(units[-1].members, ("fr4-b", "pi-b"))
        self.assertEqual(units[3].unknown, ("cad-t",))
        edits = (Override("PI-T", side="bottom", kind="material"), Override("@bottom", title="合并"),
                 Override("fr4-b", side="none", kind="single"), Override("gbo", side="top"))
        revised = resolve_units(layers, rules, edits)
        self.assertEqual(revised[-1].members, ("pi-b", "PI-T"))
        self.assertEqual(revised[-1].title, "合并")
        self.assertEqual(revised[1].title, "正面字符")
        self.assertEqual(revised[3].side, "none")
        self.assertFalse(revised[3].material)

    def test_disabled_and_unmatched_are_never_merged(self):
        rules = replace(self.rules, materials=(replace(self.rules.materials[0], enabled=False),))
        units = resolve_units([LayerMeta("b-fr4"), LayerMeta("gp-b", side="bottom")], rules)
        self.assertEqual([(u.side, u.material) for u in units], [("none", False), ("bottom", False)])


class DrawingFlowTests(RuleCase):
    def setUp(self):
        super().setUp()
        self.cam = FakeGenesis()
        self.service = MakeDwgService(self.cam, "JobX", "edit", 42)
        names = ("gp-b", "gto", "ct", "cb", "fr4-b", "pi-t", "gtl", "ddj-b", "drl", "smj-t", "gbl", "fr4-t")
        self.cam.set_layers(names)
        self.cam.matrix["gROWside"] = ["top"] * len(names)
        for i, n in enumerate(names):
            self.cam.contents[n] = [f"#P {i} 1 r10 P 0 0 N"]
        self.cam.output = None
        self.cam.cells = [bounds(100, 40) for _ in range(8)]
        rules = replace(self.rules, materials=suggest_materials(("fr4-t", "fr4-b", "gp-b", "pi-t", "ddj-b", "smj-t")))
        self.request = MakeDwgRequest("JobX", "edit", names, False, rules=rules, max_cols=4, row_gap_mm=1,
                                      label_height_mm=2, label_gap_mm=3, mirror_mode="y_mirror")
        self.cam.export_names = ("edit-dwg.dxf",)
        self.cam.export_data["edit-dwg.dxf"] = genesis_dxf()

    def export_request(self, result):
        self.assertTrue(result.ok, result.message)
        return MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.root), False,
                                    canvas_digest=result.canvas_digest, labels=result.labels,
                                    cleanup_after_export=False)

    def test_a4_ten_views_match_preview_genesis_and_exported_border(self):
        names = ("gtl", "gbl", "ct", "cb", "ly2", "gto", "ym-1", "ym-2", "t-fr4", "b-fr4")
        self.cam.set_layers(names)
        self.cam.outline = bounds(192, 78)
        self.cam.cells = [self.cam.outline] * (2 * len(names))
        req = MakeDwgRequest("JobX", "edit", names, rules=self.rules)
        preview = self.service.preview_layout(req)
        self.assertTrue(preview.ok, preview.message)
        self.assertEqual((preview.columns, preview.rows), (4, 3))
        self.assertEqual([c.x for c in preview.cells[8:]], [c.x for c in preview.cells[1:3]])
        self.assertAlmostEqual(preview.frame_outer_width / preview.frame_outer_height, 286.5 / 199.5, places=6)
        mm = 286.5 / preview.frame_outer_width
        self.assertAlmostEqual(preview.cells[0].width * mm, 64, delta=0.5)
        self.assertAlmostEqual(preview.labels[0].box_height * mm, 4.95, places=3)
        result = self.service.run(req)
        export = self.export_request(result)
        self.assertEqual(len(result.labels), 10)
        self.assertEqual(len(self.cam.moved_cells), 10)
        self.assertAlmostEqual(result.frame_scale, preview.frame_scale, places=5)
        for cell, label, rect in zip(preview.cells, result.labels, self.cam.moved_cells):
            self.assertAlmostEqual(rect[2] - rect[0], 192)
            self.assertAlmostEqual(rect[3] - rect[1], 78)
            self.assertAlmostEqual(rect[0] - self.cam.moved_cells[0][0], cell.x, places=4)
            self.assertAlmostEqual(self.cam.moved_cells[0][3] - rect[3], cell.y - preview.cells[0].y, delta=0.0001)
            self.assertAlmostEqual(label.x, rect[0] + 96, places=5)
            self.assertGreater(label.y - label.box_height / 2, rect[3])
        output = self.service.export_dwg(replace(export, add_frame=True))
        self.assertTrue(output.ok, output.message)
        records = _records(_section(_pairs(Path(output.exported_file).read_bytes()), "ENTITIES"))
        border = next(row for row in records if dict(row).get(8) == "XYTD_FRAME_BORDER")
        for code, expected in ((10, preview.frame_outer_width), (20, preview.frame_outer_height)):
            coords = [float(value) for key, value in border if key == code]
            self.assertAlmostEqual(max(coords) - min(coords), expected, delta=0.0001)
        labels = [dict(row) for row in records if dict(row).get(8) == "XYTD_DWG_LABEL"]
        self.assertEqual(len(labels), 10)
        for entity, label in zip(labels, result.labels):
            self.assertEqual(entity[1], encode_dxf_unicode(label.text))
            self.assertAlmostEqual(float(entity[40]), label.height)
            self.assertAlmostEqual(float(entity[11]), label.x)
            self.assertAlmostEqual(float(entity[21]), label.y)

    def test_twelve_layers_eight_drawings_and_labels(self):
        before = dict(self.cam.contents)
        self.cam.cells = [self.cam.outline] * (12 + 8)
        preview = self.service.preview_layout(self.request)
        self.assertTrue(preview.ok, preview.message)
        self.assertFalse(self.cam.params("create_layer"))
        self.assertEqual((len(preview.cells), preview.columns, preview.rows), (8, 4, 2))
        result = self.service.run(self.request)
        request = self.export_request(result)
        self.assertEqual(result.units, preview.units)
        self.assertEqual([l.text for l in result.labels], ["正面线路", "反面线路", "正面开窗", "反面开窗",
                                                           "正面字符", "钻孔+外形", "正面辅料", "反面辅料"])
        self.assertEqual([len(u.members) for u in result.units], [1] * 6 + [3, 3])
        self.assertEqual([p["oper"] for p in self.cam.params("sel_transform")], ["y_mirror"] * 3)
        for command in ("clip_area_end", "lyr_profile_create", "lyr_profile_copy"):
            self.assertFalse(self.cam.params(command))
        self.assertCountEqual(result.processed_layers, self.request.selected_layers)
        self.assertEqual(self.cam.contents["edit-dwg"].count(before["gko"][0]), 8)
        for n, rows in before.items():
            self.assertEqual(self.cam.contents[n], rows)
        for i, (label, p, rect) in enumerate(zip(result.labels, preview.labels, self.cam.moved_cells)):
            self.assertAlmostEqual(label.x, (rect[0] + rect[2]) / 2, places=5)
            self.assertAlmostEqual(label.y - label.box_height / 2 - rect[3], 3, places=5)
            self.assertAlmostEqual(label.x - result.labels[0].x, p.x - preview.labels[0].x)
            self.assertAlmostEqual(label.y - result.labels[0].y, preview.labels[0].y - p.y)
            if i >= 4:
                self.assertLess(label.y + label.box_height / 2, self.cam.moved_cells[i-4][1])
        exported = self.service.export_dwg(request)
        self.assertTrue(exported.ok, exported.message)
        data = Path(exported.exported_file).read_bytes()
        inspect_makedwg_dxf(data)
        self.assertNotIn(b"XYTD_FRAME_TEXT", data)
        self.assertEqual(data.count(b"XYTD_DWG_LABEL"), 9)
        for label in result.labels:
            self.assertIn(encode_dxf_unicode(label.text).encode("ascii"), data)
        texts = [dict(row) for row in _records(_section(_pairs(data), "ENTITIES")) if row[0] == (0, "TEXT")]
        self.assertEqual(len(texts), 8)
        for row, label in zip(texts, result.labels):
            self.assertEqual(row[8], "XYTD_DWG_LABEL")
            self.assertEqual(row[1], encode_dxf_unicode(label.text))
            self.assertEqual((row[72], row[73]), ("1", "2"))
            self.assertAlmostEqual(float(row[11]), label.x)
            self.assertAlmostEqual(float(row[21]), label.y)
            self.assertAlmostEqual(float(row[40]), 2.0)

    def test_framed_labels_and_manual_edits(self):
        req = replace(self.request, add_frame=True, rotation_deg=90, max_cols=2, label_height_mm=0)
        result = self.service.run(req)
        export = self.export_request(result)
        self.assertTrue(result.frame_applied)
        self.assertEqual(len(self.cam.params("sel_transform")), 11)
        changed = (replace(result.units[0], title="铜箔"),) + result.units[1:]
        labels = relabel(changed, result.labels)
        with self.assertRaises(ValueError):
            relabel((replace(changed[0], title="长" * 100),) + changed[1:], labels)
        exported = self.service.export_dwg(replace(export, labels=labels, add_frame=True))
        self.assertTrue(exported.ok, exported.message)
        data = Path(exported.exported_file).read_bytes()
        self.assertIn(encode_dxf_unicode("铜箔").encode("ascii"), data)
        self.assertIn(b"XYTD_FRAME_TEXT", data)
        self.assertIn(b"XYTD_DWG_LABEL", data)
        self.cam.contents["edit-dwg"].append("#P 10 10 r10 P 0 0 N")
        stale = self.service.export_dwg(export)
        self.assertFalse(stale.ok)
        self.assertTrue(stale.labels_stale)
        self.assertEqual(Path(exported.exported_file).read_bytes(), data)
        bare = self.service.export_dwg(replace(export, labels=()))
        self.assertTrue(bare.ok, bare.message)
        bare_data = Path(bare.exported_file).read_bytes()
        self.assertIn(b"XYTD_DIM", bare_data)
        self.assertNotIn(b"XYTD_FRAME_TEXT", bare_data)
        self.assertNotIn(b"XYTD_DWG_LABEL", bare_data)
        self.assertIn(b"91.25", bare_data)

    def test_drawing_changed_during_output_preserves_old_file(self):
        request = self.export_request(self.service.run(self.request))
        previous = self.root / "JOBX-单体图.dxf"
        previous.write_bytes(b"original")
        original = self.cam.com

        def change(command, **params):
            response = original(command, **params)
            if command == "output":
                self.cam.contents["edit-dwg"].append("#P 5 9 r10 P 0 0 N")
            return response

        with patch.object(self.cam, "com", change):
            result = self.service.export_dwg(request)
        self.assertTrue(result.labels_stale)
        self.assertEqual(previous.read_bytes(), b"original")
        self.assertIn("edit-dwg", self.cam.special_layers)

    def test_mixed_mask_only_converts_the_mask_copy(self):
        index = self.cam.matrix["gROWname"].index("fr4-b")
        self.cam.matrix["gROWlayer_type"][index] = "solder_mask"
        req = replace(self.request, selected_layers=("gp-b", "fr4-b"))
        observed = []
        original = self.cam.com

        def capture(command, **params):
            if command == "sel_surf2outline":
                observed.append(list(self.cam.contents[next(iter(self.cam.affected))]))
            return original(command, **params)

        with patch.object(self.cam, "com", capture):
            result = self.service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(observed, [self.cam.contents["fr4-b"]])
        self.assertIn(self.cam.contents["gp-b"][0], self.cam.contents["edit-dwg"])
        self.assertEqual(result.processed_layers, req.selected_layers)

    def test_no_labels_and_mixed_extents(self):
        self.cam.cells = [dict(gLIMITSxmin=-25, gLIMITSxmax=70, gLIMITSymin=10, gLIMITSymax=36),
                          dict(gLIMITSxmin=10, gLIMITSxmax=140, gLIMITSymin=-2, gLIMITSymax=25)]
        req = replace(self.request, selected_layers=("fr4-b", "gp-b"), show_labels=False)
        preview = self.service.preview_layout(req)
        self.assertTrue(preview.ok, preview.message)
        self.assertFalse(preview.labels)
        self.assertEqual(len(preview.cells), 1)
        cell = preview.cells[0]
        self.assertEqual((cell.width, cell.height, cell.outline_x, cell.outline_y), (165, 47, 15, 7))
        self.assertTrue(cell.mirrored)
        result = self.service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.labels)
        self.assertEqual(len(self.cam.params("sel_transform")), 1)
