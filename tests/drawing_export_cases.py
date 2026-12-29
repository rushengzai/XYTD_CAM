"""Drawing export cases."""

import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from test_makedwg_frame import genesis_dxf
from xytd_cam.modules.makedwg.layout import (
    compute_dim_scale, compute_frame_placement, encode_dxf_unicode, inject_native_dxf_frame,
    inspect_makedwg_dxf, save_makedwg_frame_config,
)
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.contracts import MakeDwgExportRequest, MakeDwgFrameConfig, MakeDwgRequest
from tests.temp_paths import temp_dir


class _DrawingExportCases:
    def test_export_dwg_uses_recorded_commands_and_archives_to_dwg(self):
        with temp_dir() as scratch:
            root = Path(scratch).absolute()
            target = root / "中文料号" / "2S43556A0"
            self.cam.special_layers.add("edit-dwg")
            self.cam.export_names = ("EDIT-DWG.DXF", "other.dxf")
            self.cam.export_data = {"EDIT-DWG.DXF": genesis_dxf()}
            with patch.dict(os.environ, {"TEMP": str(root)}):
                result = self.service.export_dwg(MakeDwgExportRequest("2S43556A0", "edit", "edit-dwg", str(target)))
            self.assertTrue(result.ok, result.message)
            expected = target / "A0" / "DWG" / "2S43556A0-单体图.dxf"
            self.assertEqual(result.output_dir, expected.parent.as_posix())
            self.assertEqual(result.exported_file, expected.as_posix())
            self.assertEqual(result.sorted_paths, (expected.as_posix(),))
            exported_bytes = expected.read_bytes()
            self.assertTrue(inspect_makedwg_dxf(exported_bytes).eof)
            self.assertIn(b"XYTD_DIM", exported_bytes)
            self.assertIn(b"91.25", exported_bytes)
            self.assertFalse((target / "A0" / "JG").exists())

            commands = [(name, params) for name, params in self.cam.calls if name != "info"]
            self.assertEqual([name for name, _ in commands],
                             ["open_entity", "output_layer_reset", "output_layer_set", "output"])
            self.assertEqual(commands[2][1], dict(
                layer="edit-dwg", angle=0, mirror="no", x_scale=1, y_scale=1, comp=0,
                polarity="positive", setupfile="", setupfiletmp="", line_units="inch", gscl_file="", step_scale="no",
            ))
            output_args = dict(commands[3][1])
            staging = Path(output_args.pop("dir_path"))
            self.assertEqual(staging.parent, root)
            self.assertFalse(staging.exists())
            self.assertEqual(output_args, dict(
                job="2S43556A0", step="edit", format="DXF", prefix="", suffix=".dxf",
                break_sr="yes", break_symbols="yes", break_arc="yes", scale_mode="all",
                surface_mode="contour", min_brush=1, units="mm", x_anchor=0, y_anchor=0, x_offset=0, y_offset=0,
                line_units="inch", override_online="yes", pads_2circles="no", draft="no", contour_to_hatch="yes",
                pad_outline="no", output_files="multiple", file_ver="autocad2002",
            ))

    def test_export_dwg_direct_uses_only_changed_file_and_canonical_name(self):
        with temp_dir() as scratch:
            target = Path(scratch).absolute()
            self.cam.special_layers.add("drawing")
            self.cam.export_names = ("generated.dxf",)
            self.cam.export_data = {"generated.dxf": genesis_dxf()}
            (target / "drawing.dxf").write_bytes(b"old export")
            (target / "JOBX-单体图.dxf").write_bytes(b"old single drawing")
            result = self.service.export_dwg(MakeDwgExportRequest("JobX", "edit", "drawing", str(target), False))
            self.assertTrue(result.ok, result.message)
            self.assertEqual(result.output_dir, target.as_posix())
            self.assertEqual(result.exported_file, (target / "JOBX-单体图.dxf").as_posix())
            self.assertEqual(result.sorted_paths, ())
            exported_bytes = (target / "JOBX-单体图.dxf").read_bytes()
            self.assertTrue(inspect_makedwg_dxf(exported_bytes).eof)
            self.assertIn(b"XYTD_DIM", exported_bytes)
            self.assertIn(b"91.25", exported_bytes)
            self.assertEqual((target / "drawing.dxf").read_bytes(), b"old export")
            self.assertFalse((target / "generated.dxf").exists())
            staging = Path(self.cam.params("output")[0]["dir_path"])
            self.assertNotEqual(staging, target)
            self.assertFalse(staging.exists())

    def test_failed_export_preserves_existing_drawing_with_or_without_sorting(self):
        self.cam.special_layers.add("edit-dwg")
        name = "edit-dwg.dxf"
        original = genesis_dxf()
        start = original.index(b"  0\r\nLINE")
        end = original.index(b"  0\r\nENDSEC", start)
        for auto_sort in (False, True):
            target = self.scratch / "JobX"
            old = (target / "A0" / "DWG" if auto_sort else target) / "JOBX-单体图.dxf"
            old.parent.mkdir(parents=True, exist_ok=True)
            old.write_bytes(b"previous drawing")
            for data, frame, reason in (
                (b"", False, "为空"),
                (b"BAD DXF", False, "组码"),
                (b"BAD DXF", True, "组码"),
                (original[:-10], False, "EOF"),
                (original + b"\r\njunk", False, "EOF"),
                (original[:start] + original[end:], True, "不含图元"),
                (original.replace(b"AC1015", b"AC1009"), False, "AC1015"),
                (original.replace(b"\r\nSTYLE\r\n", b"\r\nOTHER\r\n"), True, "STYLE"),
            ):
                with self.subTest(auto_sort=auto_sort, frame=frame, reason=reason):
                    self.cam.export_names = (name,)
                    self.cam.export_data = {name: data}
                    result = self.service.export_dwg(
                        MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(target), auto_sort, add_frame=frame))
                    self.assertFalse(result.ok)
                    self.assertIn(reason, result.message)
                    self.assertEqual(old.read_bytes(), b"previous drawing")
                    staging = Path(self.cam.params("output")[-1]["dir_path"])
                    self.assertFalse(staging.exists())

    def test_missing_or_ambiguous_output_does_not_reuse_previous_drawing(self):
        self.cam.special_layers.add("edit-dwg")
        old = self.scratch / "JOBX-单体图.dxf"
        old.write_bytes(genesis_dxf())
        for names in ((), ("a.dxf", "b.dxf")):
            with self.subTest(names=names):
                self.cam.export_names = names
                self.cam.export_data = {name: genesis_dxf(seed="BB") for name in names}
                result = self.service.export_dwg(
                    MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False))
                self.assertFalse(result.ok)
                self.assertIn("唯一定位", result.message)
                self.assertEqual(old.read_bytes(), genesis_dxf())
                self.assertEqual(list(self.scratch.glob("*.dxf")), [old])

    def test_direct_export_restores_previous_drawing_if_delivery_fails(self):
        self.cam.special_layers.add("edit-dwg")
        old = self.scratch / "JOBX-单体图.dxf"
        old.write_bytes(b"previous drawing")
        self.cam.export_names = ("edit-dwg.dxf",)
        self.cam.export_data = {"edit-dwg.dxf": genesis_dxf()}
        rename = Path.rename

        def fail_publish(source, target):
            if target == old and source.suffix == ".tmp":
                raise OSError("模拟写回失败")
            return rename(source, target)

        with patch.object(Path, "rename", fail_publish):
            result = self.service.export_dwg(
                MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False))
        self.assertFalse(result.ok)
        self.assertIn("模拟写回失败", result.message)
        self.assertEqual(old.read_bytes(), b"previous drawing")
        self.assertEqual(list(self.scratch.iterdir()), [old])

    def test_invalid_framed_output_is_checked_before_replacing_previous_drawing(self):
        self.cam.special_layers.add("edit-dwg")
        old = self.scratch / "JOBX-单体图.dxf"
        old.write_bytes(b"previous drawing")
        self.cam.export_names = ("edit-dwg.dxf",)
        self.cam.export_data = {"edit-dwg.dxf": genesis_dxf()}

        def truncate(path, **kwargs):
            path.write_bytes(path.read_bytes()[:-10])

        with patch("xytd_cam.modules.makedwg_service.inject_native_dxf_frame", side_effect=truncate):
            result = self.service.export_dwg(
                MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False, add_frame=True))
        self.assertFalse(result.ok)
        self.assertIn("EOF", result.message)
        self.assertEqual(old.read_bytes(), b"previous drawing")

    def test_export_with_frame_uses_latest_bounds_and_injects_before_archiving(self):
        self.cam.special_layers.update({"edit-dwg", "edit-dwg-frame"})
        self.cam.export_names = ("edit-dwg.dxf",)
        self.cam.export_data = {"edit-dwg.dxf": genesis_dxf()}
        self.cam.output = dict(gLIMITSxmin=750, gLIMITSymin=-220, gLIMITSxmax=1950, gLIMITSymax=404)
        save_makedwg_frame_config(MakeDwgFrameConfig(revision="A5"))
        explicit = MakeDwgFrameConfig(revision="B3", drawer="张工")
        target = self.scratch / "2S43600A0"
        with patch.dict(os.environ, {"TEMP": str(self.scratch)}), patch(
            "xytd_cam.modules.makedwg_service.inject_native_dxf_frame", wraps=inject_native_dxf_frame,
        ) as inject:
            result = self.service.export_dwg(
                MakeDwgExportRequest("2S43600A0", "edit", "edit-dwg", str(target),
                                     add_frame=True, frame_config=explicit),
            )
        self.assertTrue(result.ok, result.message)
        staging = Path(self.cam.params("output")[0]["dir_path"])
        self.assertEqual(self.cam.params("output_layer_set")[0]["layer"], "edit-dwg")
        self.assertIn(("-t layer -e 2S43600A0/edit/edit-dwg -d LIMITS", "mm"), self.cam.params("info"))
        expected_placement = compute_frame_placement((750, -220, 1950, 404))
        inject.assert_called_once_with(
            staging / "2S43600A0-单体图.dxf", job="2S43600A0", config=explicit,
            placement=expected_placement, dim_scale=compute_dim_scale((750, -220, 1950, 404), expected_placement),
        )
        self.assertFalse(staging.exists())
        self.assertEqual(result.exported_file, (target / "A0" / "DWG" / "2S43600A0-单体图.dxf").as_posix())
        output = Path(result.exported_file).read_bytes()
        for value in (b"XYTD_FRAME_BORDER", b"AcDbText", b"B3", encode_dxf_unicode("张工").encode("ascii")):
            self.assertIn(value, output)
        self.assertIn(b"91.25", output)

    def test_export_without_frame_still_injects_dwg_dimstyle_without_frame_entities(self):
        self.cam.special_layers.add("edit-dwg")
        self.cam.export_names = ("edit-dwg.dxf",)
        self.cam.output = dict(gLIMITSxmin=0, gLIMITSymin=0, gLIMITSxmax=95, gLIMITSymax=55)
        original = genesis_dxf()
        self.cam.export_data = {"edit-dwg.dxf": original}
        with patch("xytd_cam.modules.makedwg_service.inject_native_dxf_frame", wraps=inject_native_dxf_frame) as inject:
            result = self.service.export_dwg(
                MakeDwgExportRequest("JobX", "edit", "edit-dwg", str(self.scratch), False, add_frame=False),
            )
        self.assertTrue(result.ok, result.message)
        inject.assert_called_once()
        self.assertEqual(inject.call_args.kwargs["dim_scale"], compute_dim_scale((0, 0, 95, 55), None))
        exported = Path(result.exported_file).read_bytes()
        self.assertIn(b"XYTD_DIM", exported)
        self.assertNotIn(b"XYTD_FRAME_BORDER", exported)
        self.assertNotIn(b"XYTD_CN", exported)
        self.assertIn(b"91.25", exported)

    def test_export_dwg_rejects_missing_layer_and_step_before_staging(self):
        for step, message in (("edit", "缺少单体图层"), ("unknown", "不存在 Step")):
            with self.subTest(step=step), patch("xytd_cam.modules.makedwg_service.run_staged_export") as staging:
                result = self.service.export_dwg(MakeDwgExportRequest("JobX", step, "edit-dwg", "output"))
                self.assertFalse(result.ok)
                self.assertIn(message, result.message)
                self.assertEqual(self.cam.params("open_entity"), [])
                self.assertEqual(self.cam.params("output"), [])
                staging.assert_not_called()

    def test_export_checks_step_content_even_if_matrix_has_the_drawing(self):
        self.cam.special_layers.add("edit-dwg")
        self.cam.drawing_features = "0"
        with patch("xytd_cam.modules.makedwg_service.run_staged_export") as staging:
            result = self.service.export_dwg(MakeDwgExportRequest("JobX", "edit", "edit-dwg", "output"))
        self.assertFalse(result.ok)
        self.assertIn("为空", result.message)
        self.assertIn(("-t layer -e JobX/edit/edit-dwg -d FEAT_HIST", "mm"), self.cam.params("info"))
        self.assertFalse(self.cam.params("open_entity"))
        staging.assert_not_called()

    def test_resume_uses_live_editor_instead_of_stale_environment_without_cleanup(self):
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("JobX", "SET")
        with patch.dict(os.environ, {"JOB": "other", "STEP": "edit"}):
            ctx = MakeDwgService(self.cam).load_context(resume_keys=(("other", "edit"),))
        self.assertEqual((ctx.job, ctx.step), ("JobX", "set"))
        self.cam.get_active_context.assert_called_once_with(live=True)
        self.assertFalse(self.cam.params("delete_unused_sym"))

    def test_resume_existing_drawing_without_outline_never_regenerates_it(self):
        self.cam.special_layers = {"edit-dwg"}
        ctx = self.service.load_context(resume_keys=(("jobx", "edit"),))
        self.assertIn("edit-dwg", [layer.name for layer in ctx.layers])
        with self.assertRaisesRegex(RuntimeError, "gko"):
            self.service.load_context(resume_keys=(("jobx", "set"),))
        self.assertFalse(self.generate("a").ok)
        self.assertFalse(self.cam.params("delete_layer"))
        self.cam.drawing_features = None
        result = self.service.export_dwg(MakeDwgExportRequest("JobX", "edit", "edit-dwg", "output"))
        self.assertFalse(result.ok)
        self.assertIn("无法核实", result.message)
        self.assertFalse(self.cam.params("output"))

    def test_active_job_switch_blocks_both_generation_and_export(self):
        self.cam.special_layers.add("edit-dwg")
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("AnotherJob", "edit")
        service = MakeDwgService(self.cam)
        generated = service.run(MakeDwgRequest("JobX", "edit", ("a",)))
        exported = service.export_dwg(MakeDwgExportRequest("JobX", "edit", "edit-dwg", "output"))
        for result in (generated, exported):
            self.assertFalse(result.ok)
            self.assertIn("活动料号已切换", result.message)
        self.assertFalse(self.cam.params("open_entity"))
        self.assertFalse(self.cam.params("delete_layer"))
        self.assertFalse(self.cam.params("output"))
