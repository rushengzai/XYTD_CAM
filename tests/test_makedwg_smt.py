"""跑贴片图（makedwg_smt）后端服务与前端窗体回归测试。"""

from __future__ import annotations

import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QMessageBox, QTableWidgetSelectionRange

from test_makedwg import FakeGenesis, bounds
from test_makedwg_frame import _pairs, _records, _section, _table, genesis_dxf
from xytd_cam.modules.makedwg.layout import (
    clear_box, compute_frame_placement, encode_dxf_unicode, inspect_makedwg_dxf,
)
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.modules.makedwg.smt_bom import Sheet
from xytd_cam.ui.tools.smt_bom_dialog import SmtBomDialog
from xytd_cam.contracts import (
    LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgFrameConfig, MakeDwgRequest, SmtBom, TOOL_SPECS,
)
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
from xytd_cam.ui.tools.makedwg_smt_window import MakeDwgSmtWindow
from xytd_cam.ui.previews.preview import _PreviewMockService
from xytd_cam.ui.theme.tokens import APP_TITLE_MAKEDWG_SMT, THEME_DARK, THEME_LIGHT, get_active_theme, module_version
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir


def _smt_cam(names=("gw-gtp", "gw-gto", "gw-gbp", "gw-gbo"), *, sides=None) -> FakeGenesis:
    cam = FakeGenesis()
    side_list = list(sides) if sides is not None else ["none"] * len(names)
    cam.matrix = {
        "gROWname": list(names),
        "gROWcontext": ["misc"] * len(names),
        "gROWlayer_type": [
            "solder_paste" if n.lower().endswith(("gtp", "gbp")) else "silk_screen"
            for n in names
        ],
        "gROWside": side_list,
    }
    for idx, name in enumerate(names, 1):
        cam.contents[name] = [f"#P {idx} {idx} r100 P 0 0 N"]
    return cam


class MakeDwgSmtServiceTests(unittest.TestCase):
    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).absolute()
        prefs = patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self.scratch / "dock_prefs.json"),
                                        "TEMP": str(self.scratch)})
        staging = patch("xytd_cam.modules.makedwg.service._GENESIS_TEMP_ROOT", self.scratch)
        for setting in (prefs, staging):
            setting.start()
            self.addCleanup(setting.stop)

    def test_merges_two_groups_mirrors_bottom_and_isolates_smt_canvas(self):
        cam = _smt_cam(("GW-GTP", "GW-GTO", "GW-GBP", "GW-GBO"))
        # 预先存在同 Step 的单体图画布和参考框，验证跑贴片图绝不覆盖。
        cam.special_layers.update({"edit-dwg", "edit-dwg-frame"})
        cam.contents["edit-dwg"] = ["#L 1 2 3 4 r10 P 0"]
        cam.contents["edit-dwg-frame"] = ["#L 0 0 100 0 r10 P 0"]
        cam.cells = [bounds(100, 40)] * 4

        service = MakeDwgService(cam, "2s43600a0", "edit", 42, frame_variant="smt")
        req = MakeDwgRequest(
            "2s43600a0", "edit", ("gw-gtp", "gw-gto", "gw-gbp", "gw-gbo"),
            add_frame=True, frame_config=MakeDwgFrameConfig(drawer="测试员", revision="B1"),
            frame_variant="smt",
        )
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.output_layer, "edit-smt-silk")
        self.assertEqual(result.output_layers, ("edit-smt-silk", "edit-smt-paste"))
        self.assertEqual(result.processed_layers, ("GW-GTP", "GW-GTO", "GW-GBP", "GW-GBO"))
        self.assertTrue(result.frame_applied and result.canvas_digest and result.frame_digest)
        self.assertTrue({"edit-smt-silk", "edit-smt-paste", "edit-smt-frame"} <= cam.special_layers)
        self.assertEqual(cam.contents["edit-dwg"], ["#L 1 2 3 4 r10 P 0"])
        self.assertEqual(cam.contents["edit-dwg-frame"], ["#L 0 0 100 0 r10 P 0"])
        move_targets = [p["target_layer"] for p in cam.params("sel_move_other")
                        if p["target_layer"] in ("42new", "42pnew")]
        self.assertEqual(move_targets, ["42new", "42pnew", "42new", "42pnew"])
        self.assertEqual(cam.params("lyr_profile_create"), [dict(apply_to="layers", layers="42gko", oper="replace")])
        self.assertEqual(cam.params("lyr_profile_copy"), [
            dict(apply_to="layers", layers=name, from_layer="42gko") for name in ("42", "42_2", "42_3", "42_4")])
        self.assertEqual(cam.params("clip_area_end"), [
            dict(layers_mode="layer_name", layer=name, area="lyr_profile", area_type="rectangle",
                 inout="outside", contour_cut="no", margin=0) for name in ("42", "42_2", "42_3", "42_4")])
        operations = [cmd for cmd, _ in cam.calls]
        self.assertLess(operations.index("clip_area_end"), operations.index("sel_transform"))
        mirror_ops = [p for p in cam.params("sel_transform") if p["oper"] == "mirror"]
        self.assertEqual(len(mirror_ops), 2)
        self.assertEqual({(p["x_anchor"], p["y_anchor"]) for p in mirror_ops}, {(40, 25)})
        silk, paste = cam.contents["edit-smt-silk"], cam.contents["edit-smt-paste"]
        self.assertEqual((len(silk), len(paste)), (4, 4))
        self.assertTrue(any("2 2" in r for r in silk) and any("4 4" in r for r in silk))
        self.assertTrue(any("1 1" in r for r in paste) and any("3 3" in r for r in paste))
        self.assertFalse(any("1 1" in r or "3 3" in r for r in silk))
        self.assertFalse(any("2 2" in r or "4 4" in r for r in paste))
        self.assertEqual(result.frame_scale, round(compute_frame_placement((-10, 5, 590, 405), variant="smt").scale, 6))

    def test_skips_missing_layers_and_errors_when_all_four_missing_or_invalid(self):
        cam = _smt_cam(("gw-gtp", "gw-gbo"))
        cam.cells = [bounds(100, 40)] * 4
        service = MakeDwgService(cam, "2s43600a0", "edit", 42, frame_variant="smt")
        res = service.run(MakeDwgRequest(
            "2s43600a0", "edit", ("GW-GTP", "GW-GTO", "GW-GBP", "GW-GBO"),
            add_frame=False, frame_variant="smt",
        ))
        self.assertTrue(res.ok, res.message)
        self.assertEqual(res.output_layer, "edit-smt-silk")
        self.assertEqual(res.output_layers, ("edit-smt-silk", "edit-smt-paste"))
        self.assertEqual(res.processed_layers, ("gw-gtp", "gw-gbo"))
        empty_cam = _smt_cam(("gtl", "gbl"))
        empty_svc = MakeDwgService(empty_cam, "2s43600a0", "edit", 42, frame_variant="smt")
        failed = empty_svc.run(MakeDwgRequest("2s43600a0", "edit", ("GW-GTP", "GW-GTO", "GW-GBP", "GW-GBO"),
                                              add_frame=False, frame_variant="smt"))
        self.assertFalse(failed.ok)
        self.assertIn("缺少贴片图固定源层", failed.message)
        self.assertNotIn("edit-smt-silk", empty_cam.special_layers)
        bad = empty_svc.run(MakeDwgRequest("2s43600a0", "edit", ("gtl",), add_frame=False, frame_variant="smt"))
        self.assertFalse(bad.ok)
        self.assertIn("固定源层", bad.message)

    def test_clip_failure_preserves_previous_smt_canvas(self):
        cam = _smt_cam()
        cam.special_layers.update({"edit-smt-silk", "edit-smt-paste"})
        previous_silk, previous_paste = ["#L 1 2 3 4 r10 P 0"], ["#L 5 6 7 8 r10 P 0"]
        cam.contents["edit-smt-silk"] = previous_silk.copy()
        cam.contents["edit-smt-paste"] = previous_paste.copy()
        cam.cells = [bounds(100, 40)] * 4
        cam.errors["clip_area_end", "42_2"] = ("13", "clip failed")
        service = MakeDwgService(cam, "JobX", "edit", 42, frame_variant="smt")
        result = service.run(MakeDwgRequest("JobX", "edit", ("gw-gtp",), False, frame_variant="smt"))
        self.assertFalse(result.ok)
        self.assertIn("clip failed", result.message)
        self.assertFalse(cam.params("sel_delete"))
        self.assertEqual(cam.contents["edit-smt-silk"], previous_silk)
        self.assertEqual(cam.contents["edit-smt-paste"], previous_paste)

    def test_preview_layout_merges_groups_and_uses_smt_note_column(self):
        cam = _smt_cam(("gw-gtp", "gw-gto", "gw-gbp", "gw-gbo"))
        cam.outline = bounds(100, 40)
        cam.cells = [bounds(120, 50), bounds(100, 45), bounds(110, 40), bounds(105, 55)]
        service = MakeDwgService(cam, "2s43600a0", "edit", 42, frame_variant="smt")
        req = MakeDwgRequest(
            "2s43600a0", "edit", ("GW-GTP", "GW-GTO", "GW-GBP", "GW-GBO"),
            add_frame=True, clip_outside=False, mirror_mode="y_mirror", frame_variant="smt",
        )
        preview = service.preview_layout(req)
        self.assertTrue(preview.ok, preview.message)
        self.assertEqual(len(preview.cells), 2)
        self.assertEqual([c.name for c in preview.cells], ["gw-gtp + gw-gto", "gw-gbp + gw-gbo"])
        self.assertEqual([c.mirrored for c in preview.cells], [False, True])
        self.assertEqual([c.group for c in preview.cells], ["顶层贴片", "底层贴片"])
        self.assertTrue(preview.frame_applied)
        self.assertEqual(preview.resolved_bom_placement, "")
        self.assertEqual(clear_box("smt"), (36, 170, 837, 752))
        expected_scale = round(
            compute_frame_placement((0.0, 0.0, preview.width, preview.height), variant="smt").scale, 6,
        )
        self.assertEqual(preview.frame_scale, expected_scale)
        # 预览绝不写层。
        self.assertFalse(cam.params("create_layer"))

    def test_export_smt_dxf_naming_sorting_native_frame_and_cleanup(self):
        cam = _smt_cam(("gw-gtp", "gw-gto", "gw-gbp", "gw-gbo"))
        cam.special_layers.update({"edit-dwg", "edit-dwg-frame"})
        cam.contents["edit-dwg"] = ["#L 1 1 9 9 r10 P 0"]
        cam.contents["edit-dwg-frame"] = ["#L 0 0 10 0 r10 P 0"]
        cam.cells = [bounds(100, 40)] * 4

        service = MakeDwgService(cam, "2s43600a0", "edit", 42, frame_variant="smt")
        gen = service.run(MakeDwgRequest(
            "2s43600a0", "edit", ("gw-gtp", "gw-gto", "gw-gbp", "gw-gbo"),
            add_frame=True, frame_variant="smt",
        ))
        self.assertTrue(gen.ok, gen.message)
        self.assertEqual(gen.created_layers, ("edit-smt-silk", "edit-smt-paste", "edit-smt-frame"))
        cam.export_names = ("edit-smt-silk.dxf",)
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=("edit-smt-silk", "edit-smt-paste"))}
        cam.calls.clear()
        target = self.scratch / "2S43600A0"
        exp = service.export_dwg(MakeDwgExportRequest(
            job="2s43600a0", step="edit", output_layer="edit-smt-silk",
            output_layers=("edit-smt-silk", "edit-smt-paste"), output_dir=str(target),
            auto_sort=True, add_frame=True, frame_config=MakeDwgFrameConfig(drawer="王工", revision="A2"),
            cleanup_after_export=True, canvas_digest=gen.canvas_digest, frame_digest=gen.frame_digest,
            frame_variant="smt", created_layers=gen.created_layers,
        ))
        self.assertTrue(exp.ok and exp.cleaned, exp.message)
        expected_file = target / "A0" / "SMT" / "2S43600A0-贴片图.dxf"
        self.assertEqual(exp.exported_file, expected_file.as_posix())
        self.assertEqual(exp.output_dir, expected_file.parent.as_posix())
        self.assertTrue(expected_file.is_file() and not (target / "A0" / "DWG").exists())
        self.assertEqual([p["layer"] for p in cam.params("output_layer_set")],
                         ["edit-smt-silk", "edit-smt-paste"])
        expected = dict(break_arc="yes", surface_mode="contour", contour_to_hatch="yes", output_files="single")
        self.assertEqual({key: cam.params("output")[0][key] for key in expected}, expected)
        self.assertEqual(exp.deleted_layers, ("edit-smt-frame", "edit-smt-silk", "edit-smt-paste"))
        for removed in exp.deleted_layers:
            self.assertNotIn(removed, cam.special_layers)
        self.assertEqual(cam.contents["edit-dwg"], ["#L 1 1 9 9 r10 P 0"])
        self.assertEqual(cam.contents["edit-dwg-frame"], ["#L 0 0 10 0 r10 P 0"])

        raw = expected_file.read_bytes()
        self.assertTrue(raw.isascii() and inspect_makedwg_dxf(raw).eof)
        pairs = _pairs(raw)
        layers = {dict(rec)[2] for rec in _table(pairs, "LAYER")[1:]}
        self.assertTrue({"XYTD_FRAME_NOTE", "edit-smt-silk", "edit-smt-paste"} <= layers)
        texts = {dict(rec)[1] for rec in _records(_section(pairs, "ENTITIES")) if rec[0] == (0, "TEXT")}
        for label in ("2S43600A0-贴片图", "贴片图", "焊盘上锡", "连接器、IC客供", "注意事项：测试点不上锡"):
            self.assertIn(encode_dxf_unicode(label), texts)
        self.assertNotIn(encode_dxf_unicode("单体图"), texts)

        cam.special_layers.update({"edit-smt-silk", "edit-smt-paste"})
        cam.contents["edit-smt-silk"] = ["#L 0 0 50 0 r10 P 0"]
        cam.contents["edit-smt-paste"] = ["#L 5 5 55 5 r10 P 0"]
        cam.export_names = ("edit-smt-silk.dxf",)
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=("edit-smt-silk", "edit-smt-paste"))}
        direct = self.scratch / "direct_out"
        exp_direct = service.export_dwg(MakeDwgExportRequest(
            job="2s43600a0", step="edit", output_layer="edit-smt-silk",
            output_layers=("edit-smt-silk", "edit-smt-paste"), output_dir=str(direct),
            auto_sort=False, add_frame=False, frame_variant="smt",
        ))
        self.assertTrue(exp_direct.ok and (direct / "2S43600A0-贴片图.dxf").is_file(), exp_direct.message)
        self.assertEqual(exp_direct.exported_file, (direct / "2S43600A0-贴片图.dxf").as_posix())

    def test_bom_preview_run_and_export_match_without_touching_dwg(self):
        for setting, resolved in (("auto", "top"), ("top", "top"), ("right", "right")):
            with self.subTest(setting=setting):
                self._check_bom_geometry(setting, resolved)

    def _check_bom_geometry(self, setting, resolved):
        cam = _smt_cam()
        cam.outline = bounds(180, 40)
        cam.cells = [bounds(180, 40)] * 4
        cam.output = None  # 由实际移入画布的两组图元确定边界。
        svc = MakeDwgService(cam, "2s43600a0", "edit", 42, frame_variant="smt")
        bom = SmtBom((("位号", "规格"), ("C1", "10V"), ("", "替代料"), ("备注 全检", "")),
                     ((1, 0, 2, 0), (3, 0, 3, 1)))
        req = MakeDwgRequest("2s43600a0", "edit", ("gw-gtp", "gw-gbp"), frame_variant="smt", bom=bom,
                             bom_placement=setting)
        self.assertFalse(svc.preview_layout(replace(req, add_frame=False)).ok)
        self.assertFalse(svc.preview_layout(replace(req, frame_variant="dwg")).ok)
        preview = svc.preview_layout(req)
        self.assertTrue(preview.ok, preview.message)
        self.assertEqual((preview.columns, preview.rows), (1, 2))
        self.assertAlmostEqual(preview.frame_outer_width / preview.frame_outer_height, 286.5 / 199.5, places=6)
        self.assertEqual(preview.resolved_bom_placement, resolved)
        if resolved == "top":
            self.assertAlmostEqual(180 * 286.5 / preview.frame_outer_width, 801 * 286.5 * 0.99 / 1189, delta=0.01)
            self.assertTrue(all(y + h < 0 for _, y, _, h, _ in preview.bom_text))
        else:
            self.assertTrue(all(x > preview.width for x, *_ in preview.bom_text))
        result = svc.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.resolved_bom_placement, resolved)
        self.assertEqual(preview.frame_scale, result.frame_scale)
        self.assertEqual(len(cam.moved_cells), 4)
        for silk_rect, paste_rect in zip(cam.moved_cells[::2], cam.moved_cells[1::2]):
            self.assertEqual(silk_rect, paste_rect)
        left = min(rect[0] for rect in cam.moved_cells)
        top = max(rect[3] for rect in cam.moved_cells)
        for cell, (x0, y0, x1, y1) in zip(preview.cells, cam.moved_cells[::2]):
            self.assertAlmostEqual(x0 - left, cell.x)
            self.assertAlmostEqual(top - y1, cell.y)
            self.assertAlmostEqual(x1 - x0, 180)
            self.assertAlmostEqual(y1 - y0, 40)
        cam.export_names = ("edit-smt-silk.dxf",)
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=("edit-smt-silk", "edit-smt-paste"))}
        exp = svc.export_dwg(MakeDwgExportRequest(
            req.job, req.step, result.output_layers[0], str(self.scratch / setting), auto_sort=False,
            add_frame=True, frame_variant="smt", bom=bom, output_layers=result.output_layers,
            bom_placement=result.resolved_bom_placement,
        ))
        self.assertTrue(exp.ok, exp.message)
        raw = Path(exp.exported_file).read_bytes()
        self.assertTrue(inspect_makedwg_dxf(raw).eof)
        pairs = _pairs(raw)
        records = _records(_section(pairs, "ENTITIES"))
        border = next(row for row in records if dict(row).get(8) == "XYTD_FRAME_BORDER")
        for code, expected in ((10, preview.frame_outer_width), (20, preview.frame_outer_height)):
            coords = [float(value) for key, value in border if key == code]
            self.assertAlmostEqual(max(coords) - min(coords), expected, delta=0.0001)
        entities = [dict(rec) for rec in records]
        bom_text = [rec for rec in entities if rec.get(8) == "XYTD_BOM_TEXT"]
        for rec, (x, y, width, height, text) in zip(bom_text, preview.bom_text):
            self.assertEqual(rec[1], encode_dxf_unicode(text))
            self.assertAlmostEqual(float(rec[11]) - left, x + width / 2)
            self.assertAlmostEqual(top - float(rec[21]), y + height / 2)
        labels = [rec[1] for rec in entities if rec.get(8) == "XYTD_BOM_TEXT"]
        self.assertCountEqual(labels, [encode_dxf_unicode(text) for *_, text in preview.bom_text])
        self.assertIn(encode_dxf_unicode("替代料"), labels)
        self.assertIn(encode_dxf_unicode("备注 全检"), labels)
        right_notes = [rec for rec in entities if rec.get(8) == "XYTD_FRAME_NOTE" and
                       rec[1] in {encode_dxf_unicode(v) for v in (
                           "元件客供 036客户 不接收锡珠/助焊剂/气泡小于25%", "焊盘上锡", "连接器、IC客供")}]
        self.assertEqual(len(right_notes), 3)
        self.assertEqual(len({rec[40] for rec in right_notes}), 1)
        self.assertTrue(all(float(rec[11]) > left + preview.width for rec in right_notes))
        factors = sorted(float(rec[41]) for rec in right_notes)
        self.assertEqual(factors[1:], [1.0, 1.0])
        self.assertTrue(0 < factors[0] < 1.0)
        table_bottom = min(float(value) for row in records if dict(row).get(8) == "XYTD_BOM_LINE"
                           for key, value in row if key == 20)
        self.assertTrue(all(float(rec[21]) + float(rec[40]) < table_bottom for rec in right_notes))
        self.assertEqual(sum(rec.get(8) == "XYTD_BOM_LINE" for rec in entities), 14)
        layers = _table(pairs, "LAYER")
        layer_names = {dict(rec)[2] for rec in layers[1:]}
        self.assertTrue({"edit-smt-silk", "edit-smt-paste"} <= layer_names)
        self.assertEqual(int(dict(layers[0])[70]), len(layers) - 1)

    def test_export_locks_auto_choice_when_adjusted_product_bounds_favor_right(self):
        cam = _smt_cam()
        cam.outline = bounds(180, 40)
        cam.cells = [cam.outline] * 4
        cam.output = None
        service = MakeDwgService(cam, "2s43600a0", "edit", 42, frame_variant="smt")
        bom = SmtBom((("位号", "规格"), ("C1", "10V")))
        req = MakeDwgRequest("2s43600a0", "edit", ("gw-gtp", "gw-gbp"), frame_variant="smt", bom=bom)
        result = service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.resolved_bom_placement, "top")
        cam.output = bounds(180, 180)
        adjusted = (-10, 5, 170, 185)
        top, right = (compute_frame_placement(adjusted, variant="smt", bom=bom, bom_placement=side)
                      for side in ("top", "right"))
        self.assertLess(right.scale, top.scale * 0.98)
        cam.export_names = ("edit-smt-silk.dxf",)
        cam.export_data = {"edit-smt-silk.dxf": genesis_dxf(layers=result.output_layers)}
        exp = service.export_dwg(MakeDwgExportRequest(
            req.job, req.step, result.output_layers[0], str(self.scratch / "locked"), auto_sort=False,
            add_frame=True, frame_variant="smt", bom=bom, output_layers=result.output_layers,
            bom_placement=result.resolved_bom_placement,
        ))
        self.assertTrue(exp.ok, exp.message)
        raw = Path(exp.exported_file).read_bytes()
        self.assertTrue(inspect_makedwg_dxf(raw).eof)
        records = _records(_section(_pairs(raw), "ENTITIES"))
        grid = [row for row in records if dict(row).get(8) == "XYTD_BOM_LINE"]
        self.assertEqual(len(grid), len(top.table.lines))
        bottom = min(float(value) for row in grid for key, value in row if key == 20)
        self.assertAlmostEqual(bottom, top.origin_y + top.scale_y * top.table.bottom, places=5)
        self.assertGreater(bottom, adjusted[3])

    def test_load_context_resumes_smt_canvas_without_gko(self):
        cam = _smt_cam(("gw-gtp",))
        cam.special_layers = {"edit-smt-silk", "edit-smt-paste"}
        service = MakeDwgService(cam, "2s43600a0", "edit", 42, frame_variant="smt")
        ctx = service.load_context(resume_keys=(("2s43600a0", "edit"),))
        self.assertEqual((ctx.job, ctx.step), ("2s43600a0", "edit"))

        with self.assertRaisesRegex(RuntimeError, "贴片图"):
            service.load_context()
        cam.special_layers = {"edit-smt-silk"}
        with self.assertRaisesRegex(RuntimeError, "贴片图"):
            service.load_context(resume_keys=(("2s43600a0", "edit"),))

    def test_tool_spec_binds_makedwg_service_with_smt_variant(self):
        spec = TOOL_SPECS["makedwg_smt"]
        self.assertIs(spec.service, MakeDwgService)
        self.assertEqual(spec.options, {"frame_variant": "smt"})
        self.assertEqual(set(spec.actions), {"load_context", "run", "export_dwg", "preview_layout"})


class MakeDwgSmtWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._windows = []
        self._tmp = temp_dir()
        self._env = patch.dict(os.environ, {
            "XYTD_EXPORT_STATE_PATH": str(Path(self._tmp.name) / "export_dir_state.json"),
            "XYTD_THEME_PREFS_PATH": str(Path(self._tmp.name) / "dock_prefs.json"),
        })
        self._env.start()

    def tearDown(self) -> None:
        for win in reversed(self._windows):
            if hasattr(win, "wait_for_idle"):
                win.wait_for_idle()
            win.close()
        self._windows.clear()
        self._env.stop()
        self._tmp.cleanup()

    def _track(self, win):
        self._windows.append(win)
        return win

    def test_window_filters_four_fixed_layers_and_uses_no_qmessagebox(self):
        source = (Path(__file__).resolve().parents[1] / "src/xytd_cam/ui/tools/makedwg_smt_window.py").read_text("utf-8")
        self.assertNotIn("QMessageBox", source)
        captured_run, captured_export = [], []

        class _CaptureSmt(_PreviewMockService):
            def run(self, request):
                captured_run.append(request); return super().run(request)

            def export_dwg(self, request):
                captured_export.append(request); return super().export_dwg(request)

        dlg = self._track(MakeDwgSmtWindow(_CaptureSmt(frame_variant="smt")))
        self.assertIn(APP_TITLE_MAKEDWG_SMT, dlg.windowTitle())
        self.assertIn(module_version("makedwg_smt"), dlg.windowTitle())
        self.assertEqual(dlg._header_subtitle_label.text(), "输出 edit-smt-silk / edit-smt-paste")
        self.assertEqual([layer.name for layer in dlg._visible_layers()], ["gw-gtp", "gw-gto", "gw-gbp", "gw-gbo"])
        self.assertEqual(dlg.layer_list.count(), 4)
        self.assertEqual(dlg.btn_ok.text(), "生成贴片图")
        dlg._select_all_visible()
        self.assertEqual(dlg.get_selected_layers(), ["gw-gtp", "gw-gto", "gw-gbp", "gw-gbo"])
        dlg._on_confirm()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(len(captured_run), 1)
        self.assertEqual(captured_run[0].frame_variant, "smt")
        self.assertEqual(dlg._generated_layer, "edit-smt-silk")
        self.assertEqual(dlg._generated_layers, ("edit-smt-silk", "edit-smt-paste"))
        self.assertEqual(dlg.export_layer_badge.text(), "edit-smt-silk / paste")
        self.assertEqual(dlg.export_layer_badge.toolTip(), "edit-smt-silk / edit-smt-paste")

        # 窗高收敛至约 560px 且移除底部冗余 warning_banner
        self.assertFalse(hasattr(dlg, "warning_banner"))
        self.assertLessEqual(dlg.height(), 580)

        # 未选目录时统一归口顶栏下 validation_banner 并触发 shake_widget，严禁调用 QMessageBox.warning
        dlg.dir_card.path_input.setText("")
        with mock.patch.object(QMessageBox, "warning") as warn_box, mock.patch("xytd_cam.ui.tools.makedwg_window.shake_widget") as shake:
            dlg._on_export_dwg()
            warn_box.assert_not_called()
            shake.assert_called_once_with(dlg.dir_card.path_input)
        self.assertFalse(dlg.validation_banner.isHidden())
        self.assertIn("请先选择", dlg.validation_banner.label.text())
        self.assertIn("请先选择", dlg.status_label.text())
        self.assertEqual(len(captured_export), 0)

        # 填入目录后自动清除横幅并携带 frame_variant="smt" 导出
        dlg.dir_card.path_input.setText(self._tmp.name)
        self.assertTrue(dlg.validation_banner.isHidden())
        dlg._on_export_dwg()
        self.assertTrue(dlg.wait_for_idle())
        self.assertEqual(len(captured_export), 1)
        self.assertEqual(captured_export[0].frame_variant, "smt")
        self.assertEqual(captured_export[0].output_layer, "edit-smt-silk")
        self.assertEqual(captured_export[0].output_layers, ("edit-smt-silk", "edit-smt-paste"))
        self.assertTrue(captured_export[0].cleanup_after_export)
        self.assertEqual(captured_export[0].created_layers,
                         ("edit-smt-silk", "edit-smt-paste", "edit-smt-frame"))
        self.assertTrue(dlg.export_panel.isHidden())

        # 双主题切换不抛异常
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, get_active_theme(), persist=False)
        for theme in (THEME_DARK, THEME_LIGHT):
            manager.apply_theme(theme, persist=False)
            self._app.processEvents()

    def test_mouse_drag_on_sheet_with_merged_cells(self):
        items = Sheet("明细", {(0, 0): "标题", (1, 0): "位号", (1, 1): "规格", (1, 2): "备注",
                               (2, 0): "J1", (2, 1): "主料", (3, 1): "替代料"},
                      [(0, 0, 0, 2), (2, 0, 3, 0)])
        dlg = self._track(SmtBomDialog([items], "test.xlsx"))
        dlg.setAttribute(Qt.WA_DontShowOnScreen)
        dlg.show()
        self._app.processEvents()
        self.assertIsNotNone(dlg._header_card)
        notes_h = dlg.notes.height()
        self.assertTrue(dlg.notes.isVisible())
        self.assertFalse(dlg.notes.isEnabled())
        grid = dlg.grid
        viewport = grid.viewport()
        start = grid.visualRect(grid.model().index(1, 0)).center()
        end = grid.visualRect(grid.model().index(3, 1)).center()
        QTest.mousePress(viewport, Qt.LeftButton, Qt.NoModifier, start)
        self._app.sendEvent(viewport, QMouseEvent(QEvent.MouseMove, end, Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
        QTest.mouseRelease(viewport, Qt.LeftButton, Qt.NoModifier, end)
        self.assertTrue(dlg.btn_ok.isEnabled(), dlg.banner.label.text())
        self.assertEqual(dlg.range_label.text(), "A2:B4")
        self.assertEqual(dlg.bom.merges, ((1, 0, 2, 0),))
        self.assertEqual(dlg.notes.height(), notes_h)
        dlg.auto.click()
        self.assertEqual(dlg.range_label.text(), "A2:C4")

    def test_bom_dialog_recognition_and_task_isolation(self):
        other = Sheet("自定义", {(0, 0): "说明", (1, 0): "001", (1, 1): "C1"})
        items = Sheet("明细", {(0, 0): "位号", (0, 1): "规格", (1, 0): "J1", (1, 1): "连接器"})
        dialog = self._track(SmtBomDialog([other, items], "test.xlsx"))
        self.assertEqual(dialog.bom.rows[1], ("J1", "连接器"))
        dialog.combo.setCurrentIndex(0)
        self.assertFalse(dialog.btn_ok.isEnabled())
        dialog.grid.setRangeSelected(QTableWidgetSelectionRange(1, 0, 1, 1), True)
        self.assertEqual(dialog.bom.rows, (("001", "C1"),))
        dialog._confirm()
        self.assertEqual(dialog.result(), dialog.Accepted)
        progress = {}
        svc = _PreviewMockService(frame_variant="smt")
        win = self._track(MakeDwgSmtWindow(svc, progress=progress))
        self.assertEqual(win.bom_mode.currentData(), "none")
        win._apply_bom(dialog.bom)
        self.assertEqual(win.bom_mode.currentData(), "excel")
        self.assertTrue(win.frame_toggle.is_checked())
        self.assertFalse(win.frame_toggle.isEnabled())
        restored = self._track(MakeDwgSmtWindow(svc, progress=progress))
        self.assertEqual(restored._bom, dialog.bom)
        self.assertEqual(restored.bom_mode.currentData(), "excel")
        restored._on_step_changed("different")
        self.assertIsNone(restored._bom)
        self.assertEqual(restored.bom_mode.currentData(), "none")
        restored._on_step_changed("edit")
        restored._select_all_visible()
        self.assertEqual(restored._build_request(restored.get_selected_layers()).bom, dialog.bom)
        restored._on_confirm()
        self.assertTrue(restored.wait_for_idle())
        self.assertTrue(restored._generated_layer)
        restored.btn_remove_bom.click()
        self.assertFalse(restored._generated_layer)
        self.assertEqual(restored.bom_mode.currentData(), "none")
        self.assertTrue(restored.frame_toggle.isEnabled())
        restored.bom_mode.setCurrentData("reserve", animate=False)
        self.assertEqual(restored._bom.reserve_pct, 40)
        restored._reserve_bom(2)
        self.assertEqual(restored._bom.reserve_pct, 50)
        restored._restart()
        self.assertIsNone(restored._bom)
        self.assertEqual(restored.bom_mode.currentData(), "none")

    def test_window_warns_inline_when_all_four_fixed_layers_missing(self):
        ctx = MakeDwgContext(
            "2S43600A0", "edit",
            (LayerMeta("gko", "board", "rout", "none"), LayerMeta("gtl", "board", "signal", "top")), ("edit",),
        )
        dlg = self._track(MakeDwgSmtWindow(_PreviewMockService(frame_variant="smt"), ctx))
        self.assertEqual(dlg.layer_list.count(), 0)
        self.assertFalse(dlg.btn_ok.isEnabled())
        self.assertFalse(dlg.validation_banner.isHidden())
        self.assertIn("固定源层", dlg.validation_banner.label.text())


if __name__ == "__main__":
    unittest.main()
