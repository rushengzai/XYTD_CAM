import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from test_makedwg_frame import genesis_dxf
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.modules.makedwg.layout import (
    build_reference_frame_segments, compute_frame_placement, encode_dxf_unicode, inject_native_dxf_frame,
    save_makedwg_frame_config,
)
from xytd_cam.modules.makedwg import MakeDwgService, build_adaptive_layout_plan, build_layout_preview
from xytd_cam.contracts import (
    LayerMeta, MakeDwgContext, MakeDwgExportRequest, MakeDwgFrameConfig, MakeDwgRequest, MakeDwgResult, TOOL_SPECS,
)
from tests.temp_paths import temp_dir

if __package__:
    from .drawing_fake import bounds, FakeGenesis
else:
    from drawing_fake import bounds, FakeGenesis
if __package__:
    from .drawing_export_cases import _DrawingExportCases
else:
    from drawing_export_cases import _DrawingExportCases
if __package__:
    from .drawing_preview_cases import _DrawingPreviewCases
else:
    from drawing_preview_cases import _DrawingPreviewCases
if __package__:
    from .drawing_cleanup_cases import _DrawingCleanupCases
else:
    from drawing_cleanup_cases import _DrawingCleanupCases
if __package__:
    from .drawing_publish_cases import _DrawingPublishCases
else:
    from drawing_publish_cases import _DrawingPublishCases
if __package__:
    from .drawing_rebuild_cases import _DrawingRebuildCases
else:
    from drawing_rebuild_cases import _DrawingRebuildCases


class MakeDwgTests(
    _DrawingExportCases, _DrawingPreviewCases, _DrawingCleanupCases, _DrawingPublishCases,
    _DrawingRebuildCases, unittest.TestCase,
):
    def setUp(self):
        self.cam = FakeGenesis()
        self.service = MakeDwgService(self.cam, "JobX", "edit", 42)
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name).absolute()
        prefs = patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self.scratch / "dock_prefs.json"),
                                       "TEMP": str(self.scratch)})
        staging = patch("xytd_cam.modules.makedwg.service._GENESIS_TEMP_ROOT", self.scratch)
        for setting in (prefs, staging):
            setting.start()
            self.addCleanup(setting.stop)

    def generate(self, *names, add_frame=False, frame_config=None):
        return self.service.run(MakeDwgRequest("JobX", "edit", names, add_frame, frame_config))

    def test_full_ten_group_disorder_sorting(self):
        from xytd_cam.modules.makedwg import group_layers_for_makedwg, sort_layers_for_makedwg
        names = ("gbl", "steel", "gto", "cb", "gtl", "ym-2", "gbs", "tape", "ly2", "drl",
                 "gko", "ct", "gts", "gbo", "l10", "l2", "l3", "gtp", "gbp", "ly1", "ym-1",
                 "f02", "f01", "mk", "3", "2", "t", "b")
        layers = [LayerMeta(name) for name in names]
        self.assertEqual([layer.name for layer in sort_layers_for_makedwg(layers)], [
            "gtl", "t", "l2", "2", "l3", "3", "l10", "gbl", "b",
            "ct", "cb", "gts", "gbs", "ly1", "ly2", "gto", "gbo", "gtp", "gbp",
            "ym-1", "ym-2", "drl", "f01", "f02", "gko", "mk", "steel", "tape",
        ])
        grouped = group_layers_for_makedwg(layers)
        self.assertEqual([gid for gid, _, _ in grouped],
                         ["signal", "solder_mask_cover", "solder_mask_ink", "green_oil",
                          "silk_screen", "solder_paste", "emi", "drill", "rout", "other"])
        self.assertEqual([layer.name for layer in grouped[1][2]], ["ct", "cb"])
        self.assertEqual([layer.name for layer in grouped[2][2]], ["gts", "gbs"])
        self.assertEqual([layer.name for layer in grouped[3][2]], ["ly1", "ly2"])
        self.assertEqual([layer.name for layer in grouped[6][2]], ["ym-1", "ym-2"])
        self.assertEqual([layer.name for layer in grouped[9][2]], ["steel", "tape"])

    def test_self_named_layers_always_fall_to_other(self):
        from xytd_cam.modules.makedwg import classify_makedwg_layer
        for name in ("fr4-b", "pi-b", "cad-t", "gko1", "gko-gtl", "steel", "tape"):
            for layer_type, side in (("signal", "bottom"), ("signal", "top"), ("rout", "bottom"), ("solder_mask", "top")):
                with self.subTest(name=name, layer_type=layer_type, side=side):
                    self.assertEqual(classify_makedwg_layer(LayerMeta(name, layer_type=layer_type, side=side))[0], 9)

    def test_real_job_layout_puts_signal_top_and_self_named_bottom(self):
        from xytd_cam.modules.makedwg import build_layout_plan, group_layers_for_makedwg
        layers = [
            LayerMeta("gtl", layer_type="signal", side="top"),
            LayerMeta("gbl", layer_type="signal", side="bottom"),
            LayerMeta("fr4-b", context="misc", layer_type="signal", side="bottom"),
            LayerMeta("pi-b", layer_type="signal", side="bottom"),
            LayerMeta("cad-t", layer_type="signal", side="top"),
            LayerMeta("gko1", layer_type="signal", side="bottom"),
            LayerMeta("gko-gtl", layer_type="rout", side="bottom"),
            LayerMeta("fr4-b", context="board", layer_type="signal", side="bottom"),
            LayerMeta("ct", layer_type="solder_mask", side="top"),
            LayerMeta("cb", layer_type="solder_mask", side="bottom"),
            LayerMeta("gto", layer_type="silk_screen", side="top"),
            LayerMeta("gbo", layer_type="silk_screen", side="bottom"),
            LayerMeta("f01", layer_type="drill"),
            LayerMeta("gko", layer_type="rout"),
            LayerMeta("mk", layer_type="rout"),
        ]
        grouped = group_layers_for_makedwg(layers)
        self.assertEqual([gid for gid, _, _ in grouped],
                         ["signal", "solder_mask_cover", "silk_screen", "drill", "rout", "other"])
        self.assertEqual([layer.name for layer in grouped[-1][2]],
                         ["fr4-b", "pi-b", "cad-t", "gko1", "gko-gtl", "fr4-b"])
        plan = build_layout_plan(layers)
        max_row = max(row for _, row, _ in plan)
        signal_rows = {row for layer, row, _ in plan if layer.name in ("gtl", "gbl")}
        self_named_rows = {row for layer, row, _ in plan if layer.name in ("fr4-b", "pi-b", "cad-t", "gko1", "gko-gtl")}
        self.assertEqual(signal_rows, {0})
        self.assertEqual(max(self_named_rows), max_row)
        self.assertTrue(min(self_named_rows) > max(signal_rows))

    def test_layout_plan_group_rows_and_wrapping(self):
        from xytd_cam.modules.makedwg import build_layout_plan
        layers = [
            LayerMeta("gtl", layer_type="signal", side="top"),
            LayerMeta("l2", layer_type="signal"),
            LayerMeta("l3", layer_type="signal"),
            LayerMeta("l4", layer_type="signal"),
            LayerMeta("gbl", layer_type="signal", side="bottom"),
            LayerMeta("gts", layer_type="solder_mask"),
            LayerMeta("gbs", layer_type="solder_mask"),
            LayerMeta("steel"),
            LayerMeta("tape"),
        ]
        self.assertEqual([(layer.name, row, col) for layer, row, col in build_layout_plan(layers)], [
            ("gtl", 0, 0), ("l2", 0, 1), ("l3", 0, 2), ("l4", 0, 3),
            ("gbl", 1, 0), ("gts", 2, 0), ("gbs", 2, 1), ("steel", 3, 0), ("tape", 3, 1),
        ])
        with self.assertRaisesRegex(ValueError, "max_cols"):
            build_layout_plan(layers, max_cols=0)

    def test_group_rows_wrap_and_negative_dy_end_to_end(self):
        self.cam.matrix = {
            "gROWname": ["gtl", "gbl", "l2", "l3", "l4", "gts", "gbs", "steel", "tape"],
            "gROWcontext": ["board"] * 9,
            "gROWlayer_type": ["signal", "signal", "signal", "signal", "signal", "solder_mask", "solder_mask", "document", "document"],
            "gROWside": ["top", "bottom", "", "", "", "", "", "", ""],
        }
        result = self.generate("gtl", "gbl", "l2", "l3", "l4", "gts", "gbs", "steel", "tape")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_layers,
                         ("gtl", "l2", "l3", "l4", "gbl", "gts", "gbs", "steel", "tape"))
        self.assertEqual([p["dy"] for p in self.cam.params("sel_move_other")],
                         [0, 0, 0, -70, -70, -140, -140, -210, -210])

    def test_disordered_selected_layers_end_to_end_correction(self):
        self.cam.matrix = {
            "gROWname": ["gbl", "gbs", "gtl", "gts"],
            "gROWcontext": ["board"] * 4,
            "gROWlayer_type": ["signal", "solder_mask", "signal", "solder_mask"],
            "gROWside": ["bottom", "bottom", "top", "top"],
        }
        result = self.generate("gko", "gbl", "gbs", "gtl", "gts")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_layers, ("gtl", "gbl", "gts", "gbs", "gko"))
        self.assertEqual([p["dy"] for p in self.cam.params("sel_move_other")],
                         [0, 0, -70, -70, -140])

    def test_explicit_gaps_keep_original_offsets(self):
        layers = [LayerMeta(name) for name in ("gko", "gbs", "ct", "cb", "gtl", "drl", "gbl", "gts")]
        expected = [
            ("gtl", 0, 0), ("gbl", 120, 0), ("ct", 260, 0), ("cb", 380, 0),
            ("gts", 0, -75), ("gbs", 120, -75), ("drl", 260, -75), ("gko", 400, -75),
        ]
        for spacing in ({"gap_mm": 20}, {"group_gap_mm": 40}, {"gap_mm": 20, "group_gap_mm": 40}):
            with self.subTest(spacing=spacing):
                plan = build_adaptive_layout_plan(layers, 100, 55, **spacing)
                self.assertEqual([(layer.name, x, y) for layer, x, y in plan], expected)

    def test_auto_layout_joins_short_groups_with_aligned_columns_and_caps_vertical_gap(self):
        layers = [LayerMeta(name) for name in ("gko", "gbs", "ct", "cb", "gtl", "drl", "gbl", "gts")]
        expected = [
            ("gtl", 0, 0), ("gbl", 125, 0), ("ct", 270, 0), ("cb", 415, 0),
            ("gts", 0, -142.5), ("gbs", 125, -142.5), ("drl", 270, -142.5), ("gko", 415, -142.5),
        ]
        self.cam.set_layers([layer.name for layer in layers if layer.name != "gko"])
        self.cam.cells = [bounds(100, 55) for _ in layers]
        result = self.generate(*(layer.name for layer in layers))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.processed_layers, tuple(name for name, _, _ in expected))
        self.assertEqual([(p["dx"], p["dy"]) for p in self.cam.params("sel_move_other")],
                         [(x, y) for _, x, y in expected])

    def test_auto_layout_spreads_moderate_extra_space_to_match_target_aspect(self):
        layers = [LayerMeta(name) for name in ("gtl", "l2", "l3", "gbl")]
        for cell_h, expected_gap_x, expected_gap_y in ((45, 30, 25), (35, 25, 42.5)):
            with self.subTest(cell_height=cell_h):
                plan = build_adaptive_layout_plan(layers, 100, cell_h, target_aspect=2)
                offsets = [(x, y) for _, x, y in plan]
                right, bottom = 100 + expected_gap_x, -(cell_h + expected_gap_y)
                self.assertEqual(offsets, [(0, 0), (right, 0), (0, bottom), (right, bottom)])
                self.assertAlmostEqual((right + 100) / (cell_h - bottom), 2)

    def test_nine_long_boards_keep_true_size_and_fill_clear_area_with_annotation_gaps(self):
        names = ("gtl", "gbl", "ct", "cb", "gts", "gbs", "gto", "gtp", "gbp")
        self.cam.set_layers(names)
        self.cam.outline = bounds(504.5, 122)
        self.cam.cells = [bounds(504.5, 122) for _ in names]
        self.cam.output = None
        self.cam.import_suffixes = (".frame",)
        with patch("xytd_cam.modules.makedwg.service.build_reference_frame_segments", wraps=build_reference_frame_segments) as render:
            result = self.generate(*names, add_frame=True)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.frame_applied)
        self.assertEqual(result.processed_layers, names)
        self.assertEqual(len(self.cam.moved_cells), len(names))
        for x0, y0, x1, y1 in self.cam.moved_cells:
            self.assertAlmostEqual(x1 - x0, 504.5)
            self.assertAlmostEqual(y1 - y0, 122)
        xs, ys, rights, tops = zip(*self.cam.moved_cells)
        columns = sorted(set(xs))
        rows = sorted(set(tops))
        self.assertEqual((len(columns), len(rows)), (2, 5))
        self.assertAlmostEqual(columns[1] - columns[0] - 504.5, 504.5 * 0.30)
        for lower, upper in zip(rows, rows[1:]):
            self.assertAlmostEqual(upper - lower - 122, 122 * 0.16)
        placement = render.call_args.args[0]
        left, bottom, right, top = placement.clear_bounds
        fill_x = (max(rights) - min(xs)) / (right - left)
        fill_y = (max(tops) - min(ys)) / (top - bottom)
        for fill in (fill_x, fill_y):
            self.assertGreaterEqual(fill, 0.72)
            self.assertLessEqual(fill, 0.99 + 1e-10)
        self.assertAlmostEqual(fill_y, 0.99)
        self.assertAlmostEqual(fill_x, 1160.35 / (688.08 / 0.99 * (1117 * 286.5 / 1189) / (522 * 199.5 / 841)))

    def test_imports_reference_frame_separately_displays_both_layers_and_cleans_temporary_resources(self):
        config = MakeDwgFrameConfig(drawer="存档绘图员", revision="B1")
        save_makedwg_frame_config(config)
        with patch("xytd_cam.modules.makedwg.service.build_reference_frame_segments", wraps=build_reference_frame_segments) as render:
            result = self.service.run(MakeDwgRequest("2s43600a0", "edit", ("a",)))
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.frame_applied)
        placement = compute_frame_placement((-10, 5, 590, 405))
        self.assertEqual(result.frame_scale, round(placement.scale, 6))
        render.assert_called_once_with(placement)
        self.assertIn(("-t layer -e 2s43600a0/edit/42new -d LIMITS", "mm"), self.cam.params("info"))
        staging = Path(self.cam.input_params["path"])
        self.assertEqual(staging.name, "frame.dxf")
        self.assertFalse(staging.parent.exists())
        self.assertEqual(self.cam.input_dxf.count("0\nLINE\n8\n42frm\n"), 44)
        self.assertNotIn("TEXT", self.cam.input_dxf)
        self.assertEqual(self.cam.params("input_manual_set"), [dict(
            path=staging.as_posix(), job="2s43600a0", step="edit", format="DXF", data_type="ascii", units="mm",
            coordinates="absolute", zeroes="none", nf1=2, nf2=4, decimal="no", separator="*",
            tool_units="inch", wheel="", wheel_template="", nf_comp=0, multiplier=1, text_line_width=0.0024,
            signed_coords="no", break_sr="yes", drill_only="no", merge_by_rule="no", threshold=200,
            resolution=3, layer="42frm",
        )])
        self.assertEqual([(command, params) for command, params in self.cam.calls if command.startswith("input_manual")],
                         [("input_manual_reset", {}), ("input_manual_set", self.cam.input_params),
                          ("input_manual", {"script_path": ""})])
        self.assertEqual(self.cam.params("sel_change_sym")[-1], dict(symbol="r10", reset_angle="no"))
        self.assertEqual([move["target_layer"] for move in self.cam.params("sel_move_other")],
                         ["42new", "42ref"])
        self.assertEqual([p["target_layer"] for p in self.cam.params("sel_copy_other")[-2:]],
                         ["edit-dwg", "edit-dwg-frame"])
        self.assertEqual(self.cam.params("sel_move_other")[-1], dict(
            rotation=0, x_anchor=0, dy=0, mirror="none", target_layer="42ref",
            dx=0, invert="no", y_anchor=0, size=0,
        ))
        self.assertEqual(self.cam.selection_writes[-1], ("sel_move_other", {"42frm"}))
        self.assertEqual(self.cam.params("delete_layer")[-3:],
                         [{"layer": name} for name in ("42frm", "42new", "42ref")])
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg", "edit-dwg-frame"})
        self.assertEqual(self.cam.params("display_layer"), [
            {"number": 1, "name": "edit-dwg", "display": "yes"},
            {"number": 2, "name": "edit-dwg-frame", "display": "yes"},
        ])
        self.assertEqual(self.cam.calls[-6:], [
            ("work_layer", {"name": "edit-dwg"}), ("zoom_home", {}), ("VOF", {}),
            ("delete_layer", {"layer": "42new"}), ("delete_layer", {"layer": "42ref"}), ("VON", {}),
        ])

    def test_merges_and_deletes_all_layers_created_with_dxf_suffixes(self):
        self.cam.import_suffixes = (".frame", ".part")
        self.cam.special_layers.update({"42frm", "42frm.frame", "other.frame"})
        self.cam.output = bounds(4200, 1800)
        result = self.generate("a", add_frame=True)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.frame_applied)
        imported = self.cam.input_params["layer"]
        self.assertNotEqual(imported, "42frm")
        self.assertEqual(self.cam.symbol_writes[-2:], [("r10", {imported + ".frame"}), ("r10", {imported + ".part"})])
        self.assertEqual(self.cam.selection_writes[-2:],
                         [("sel_move_other", {imported + ".frame"}), ("sel_move_other", {imported + ".part"})])
        for move in self.cam.params("sel_move_other")[-2:]:
            self.assertEqual((move["target_layer"], move["dx"], move["dy"]), (imported[:-3] + "ref", 0, 0))
        self.assertFalse({"42frm", "42frm.frame"}.intersection(p["layer"] for p in self.cam.params("delete_layer")))
        self.assertEqual(self.cam.params("delete_layer")[-4:], [
            {"layer": imported + ".frame"}, {"layer": imported + ".part"},
            {"layer": imported[:-3] + "new"}, {"layer": imported[:-3] + "ref"},
        ])
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg", "edit-dwg-frame", "other.frame", "42frm", "42frm.frame"})
        self.assertFalse(Path(self.cam.input_params["path"]).exists())

    def test_skips_frame_when_request_or_saved_preference_disables_it(self):
        save_makedwg_frame_config(MakeDwgFrameConfig(enabled=False))
        saved_result = self.generate("a", add_frame=True)
        self.assertTrue(saved_result.ok, saved_result.message)
        self.assertFalse(saved_result.frame_applied)
        self.cam.special_layers.add("edit-dwg-frame")
        self.cam.contents["edit-dwg-frame"] = ["#L 0 0 100 0 r10 P 0"]
        self.cam.calls.clear()
        with patch("xytd_cam.modules.makedwg.service.load_makedwg_frame_config") as load:
            result = self.generate("a", add_frame=False, frame_config=MakeDwgFrameConfig())
            load.assert_not_called()
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.frame_applied)
        self.assertEqual(result.frame_scale, 0.0)
        self.assertNotIn({"layer": "edit-dwg-frame"}, self.cam.params("delete_layer"))
        self.assertIn("edit-dwg-frame", self.cam.special_layers)
        self.assertEqual(self.cam.contents["edit-dwg-frame"], [])
        self.assertEqual(self.cam.params("display_layer"), [{"number": 1, "name": "edit-dwg", "display": "yes"}])
        self.assertFalse(self.cam.params("input_manual_reset"))
        self.assertFalse(self.cam.params("input_manual_set"))
        self.assertFalse(any("edit-dwg -d LIMITS" in args for args, _ in self.cam.params("info")))

    def test_explicit_config_wins_and_unsafe_preferred_temp_falls_back(self):
        save_makedwg_frame_config(MakeDwgFrameConfig(enabled=False))
        preferred = self.scratch / "with spaces"
        preferred.mkdir()
        self.cam.output = bounds(12, 8)
        config = MakeDwgFrameConfig(revision="C1", max_fill_ratio=0.86)
        with patch("xytd_cam.modules.makedwg.service._GENESIS_TEMP_ROOT", preferred), patch(
            "xytd_cam.modules.makedwg.service.tempfile.gettempdir", return_value=str(self.scratch),
        ):
            result = self.generate("a", add_frame=True, frame_config=config)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.frame_applied)
        self.assertAlmostEqual(result.frame_scale, 8 / (522 * 0.86) * 841 * 286.5 / (1189 * 199.5), places=6)
        self.assertEqual(self.cam.params("sel_change_sym")[-1], {"symbol": "r10", "reset_angle": "no"})
        directory = Path(self.cam.input_params["path"]).parent
        self.assertEqual(directory.parent, self.scratch)
        self.assertFalse(directory.exists())
        self.assertFalse(list(preferred.iterdir()))

    def test_failed_frame_import_cleans_partial_layer_and_temporary_files(self):
        self.cam.import_suffixes = (".frame", ".part")
        self.cam.errors["input_manual", None] = ("12", "invalid DXF")
        with self.assertLogs("xytd_cam.modules.makedwg", "ERROR"):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertFalse(result.frame_applied)
        self.assertEqual(result.frame_scale, 0.0)
        self.assertRegex(result.message, "input_manual.*12.*invalid DXF")
        self.assertFalse(Path(self.cam.input_params["path"]).parent.exists())
        self.assertEqual(self.cam.params("delete_layer")[-3:],
                         [{"layer": name} for name in ("42frm.frame", "42frm.part", "42new")])
        self.assertEqual(self.cam.special_layers, {"gko"})
        self.assertFalse(self.cam.affected)

    def test_failed_frame_merge_cleans_every_detected_import_layer(self):
        self.cam.import_suffixes = (".frame", ".part")
        checked_com = self.cam.checked_com

        def fail_frame_move(command, **params):
            if command == "sel_move_other" and self.cam.affected == {"42frm.frame"}:
                raise RuntimeError("图框合层失败")
            return checked_com(command, **params)

        with patch.object(self.cam, "checked_com", side_effect=fail_frame_move), self.assertLogs(
            "xytd_cam.modules.makedwg", "ERROR",
        ):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertFalse(result.frame_applied)
        self.assertIn("图框合层失败", result.message)
        self.assertEqual({entry["layer"] for entry in self.cam.params("delete_layer")},
                         {"42gko", "42", "42new", "42ref", "42frm.frame", "42frm.part"})
        self.assertEqual(self.cam.special_layers, {"gko"})
        self.assertFalse(self.cam.affected)

    def test_rejects_selected_frame_layer_before_deleting_it(self):
        for name in ("42frm", "42frm.frame", "edit-dwg-frame"):
            with self.subTest(layer=name):
                self.cam.special_layers.add(name)
                result = self.generate(name, add_frame=True)
                self.assertFalse(result.ok)
                self.assertIn("重名", result.message)
                self.assertFalse(self.cam.params("delete_layer"))

    def test_import_without_detectable_layer_reports_error(self):
        self.cam.import_suffixes = ()
        with self.assertLogs("xytd_cam.modules.makedwg", "ERROR"):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertFalse(result.frame_applied)
        self.assertIn("图框 DXF 导入后未检测到新图层。", result.message)
        self.assertEqual(self.cam.symbol_writes, [("r10", {"42gko"})])
        self.assertEqual(self.cam.special_layers, {"gko"})

    def test_outline_source_rpc_defaults_for_legacy_requests_and_round_trips_gko(self):
        from xytd_cam.core.rpc_codec import decode_value, encode_value

        request = MakeDwgRequest("JobX", "edit", ("a",), False, outline_source="gko")
        payload = encode_value(request)
        self.assertEqual(decode_value(payload), request)
        del payload["fields"]["outline_source"]
        self.assertEqual(decode_value(payload), MakeDwgRequest("JobX", "edit", ("a",), False))
        self.assertEqual(decode_value(payload).outline_source, "profile")

    def test_gko_source_bypasses_live_profile_and_only_resizes_the_outline_copy(self):
        self.cam.profile_length = 280
        original = list(self.cam.contents["gko"])
        request = MakeDwgRequest("JobX", "edit", ("a", "b"), False, outline_source="gko")
        result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.output_layer, "edit-dwg")
        self.assertFalse(any("PROF_LENGTH" in args for args, _ in self.cam.params("info")))
        self.assertFalse(self.cam.params("profile_to_rout"))
        self.assertEqual(self.cam.params("sel_copy_other")[0]["target_layer"], "42gko")
        self.assertEqual(self.cam.params("sel_change_sym"), [{"symbol": "r10", "reset_angle": "no"}])
        self.assertEqual(self.cam.symbol_writes, [("r10", {"42gko"})])
        self.assertEqual(self.cam.contents["gko"], original)
        self.assertEqual(self.cam.contents[result.output_layer].count(original[0]), 2)
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg"})

    def test_profile_source_uses_live_profile_or_falls_back_on_zero_length(self):
        for length in (280, 0):
            with self.subTest(length=length):
                cam = FakeGenesis()
                cam.profile_length = length
                request = MakeDwgRequest("JobX", "edit", ("a",), False, outline_source="profile")
                result = MakeDwgService(cam, "JobX", "edit", 42).run(request)
                self.assertTrue(result.ok, result.message)
                self.assertIn(("-t step -e JobX/edit -d PROF_LENGTH", "mm"), cam.params("info"))
                self.assertEqual(cam.params("profile_to_rout"), [{"layer": "42gko", "width": 1}] if length else [])
                self.assertEqual(cam.symbol_writes, [] if length else [("r10", {"42gko"})])

    def test_invalid_or_smt_outline_source_rejected_before_genesis_access(self):
        for variant, source, message in (
            ("dwg", "invalid", "外形来源仅支持 profile 或 gko。"),
            ("dwg", 123, "外形来源仅支持 profile 或 gko。"),
            ("smt", "gko", "贴片图不支持切换外形来源。"),
        ):
            request = MakeDwgRequest("JobX", "edit", ("a",), False, frame_variant=variant, outline_source=source)
            for operation in (self.service.preview_layout, self.service.run):
                with self.subTest(variant=variant, source=source, operation=operation.__name__):
                    result = operation(request)
                    self.assertFalse(result.ok)
                    self.assertIn(message, result.message)
                    self.assertFalse(self.cam.calls)

    def test_default_request_uses_dwg_variant_without_touching_smt_canvas(self):
        self.cam.special_layers.update({"edit-smt", "edit-smt-silk", "edit-smt-paste"})
        self.cam.contents["edit-smt"] = ["#L 5 5 15 5 r10 P 0"]
        self.cam.contents["edit-smt-silk"] = ["#L 6 6 16 6 r10 P 0"]
        self.cam.contents["edit-smt-paste"] = ["#L 7 7 17 7 r10 P 0"]
        req = MakeDwgRequest("JobX", "edit", ("a",), False)
        self.assertEqual(req.frame_variant, "dwg")
        result = self.service.run(req)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.output_layer, "edit-dwg")
        self.assertEqual(self.cam.contents["edit-smt"], ["#L 5 5 15 5 r10 P 0"])
        self.assertEqual(self.cam.contents["edit-smt-silk"], ["#L 6 6 16 6 r10 P 0"])
        self.assertEqual(self.cam.contents["edit-smt-paste"], ["#L 7 7 17 7 r10 P 0"])
