from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisCommunicationError
from xytd_cam.core.step_naming import StepNamingConfig, save_step_naming_config
from xytd_cam.modules import export_format
if __package__:
    from .fakes import PanelFake, isolate_step_naming
else:
    from fakes import PanelFake, isolate_step_naming
from xytd_cam.modules.output_dxf import (
    OutputDxfService, build_dxf_output_suffix, build_dxf_scale_suffix, default_job_dxf_dir,
    is_scale_active, should_convert_outline,
)
from xytd_cam.ui.contracts import DxfLayerOption, LayerMeta, OutputDxfRequest

if __package__:
    from .dxf_export_fake import EMPTY_LAYER_LIMITS, EMPTY_PROF_LIMITS, FakeGenesis
else:
    from dxf_export_fake import EMPTY_LAYER_LIMITS, EMPTY_PROF_LIMITS, FakeGenesis
if __package__:
    from .dxf_scale_cases import _DxfScaleCases
else:
    from dxf_scale_cases import _DxfScaleCases


class OutputDxfTests(_DxfScaleCases, unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name).resolve() / "output"
        temp = patch.dict(os.environ, {"TEMP": str(self.target.parent)})
        temp.start()
        self.addCleanup(temp.stop)
        self.step_naming_env = isolate_step_naming(self, self.target.parent)
        self.genesis = FakeGenesis()
        self.service = OutputDxfService(self.genesis)
        self.request = OutputDxfRequest("JobX", "pnl", str(self.target),
                                        (DxfLayerOption("ct"), DxfLayerOption("cb", True)), prefix="JOBX-")

    def commands(self):
        return self.genesis.calls.com.call_args_list

    def names(self):
        return [item.args[0] for item in self.commands()]

    def kwargs_of(self, command):
        return next(item.kwargs for item in self.commands() if item.args[0] == command)

    def info_args(self):
        return [item.args[0] for item in self.genesis.calls.do_info.call_args_list]

    def _add_rotated_step(self):
        self.genesis.steps += ("edit_rot10",)
        self.genesis.layers["edit_rot10"] = {"ct", "cb"}
        self.genesis.sr["set"] = "edit_rot10"
        self.genesis.sr["edit"] = []
        self.genesis.rotated_steps["edit_rot10"] = "edit"

    def test_existing_temp_in_another_step_prevents_all_writes(self):
        self.genesis.layers["pnl"].update(("ct-", "CB-+++"))
        self.genesis.checklist_replies["valor_dfm_nflr"] = ("1", "failure")
        result = self.service.run(replace(self.request, step="edit"))
        self.assertFalse(result.ok)
        self.assertIn("ct-", result.message)
        self.assertEqual(self.genesis.layers["pnl"], {"ct", "cb", "ct-", "CB-+++"})
        self.genesis.calls.com.assert_not_called()

    def test_unrelated_layer_created_during_output_is_preserved(self):
        com = self.genesis.com

        def reply(command, **params):
            if command == "output":
                self.genesis.layers["edit"].add("inspector")
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=reply):
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.layers["edit"], {"ct", "cb", "inspector"})

    def test_missing_partial_empty_and_unexpected_outputs_do_not_replace_existing(self):
        self.target.mkdir()
        previous = self.target / "JOBX-ct.dxf"
        previous.write_bytes(b"old")
        com = self.genesis.com

        def reply(command, **params):
            if command == "output":
                for name, content in payload.items():
                    (Path(params["dir_path"]) / name).write_bytes(content)
                return "0", ""
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=reply):
            for payload in ({}, {"JOBX-ct.dxf": b"new"}, {"JOBX-ct.dxf": b"", "JOBX-cb.dxf": b"ok"},
                            {"JOBX-ct.dxf": b"new", "other.dxf": b"new"}):
                with self.subTest(payload=payload):
                    result = self.service.run(replace(self.request, outline_preprocess=False))
                    self.assertFalse(result.ok)
                    self.assertEqual(previous.read_bytes(), b"old")
            result = self.service.run(replace(self.request, output_files="single", outline_preprocess=False))
            self.assertFalse(result.ok)

    def test_trimmed_scale_separator_is_restored_before_delivery(self):
        original = self.genesis.com

        def reply(command, **params):
            if command == "output":
                params["suffix"] = params["suffix"].lstrip(" ")
            return original(command, **params)

        with patch.object(self.genesis, "com", reply):
            for mode, stems in (("multiple", ("cb-", "ct-")), ("single", ("merged",))):
                for auto_sort in (False, True):
                    with self.subTest(mode=mode, auto_sort=auto_sort):
                        request = replace(self.request, output_files=mode, auto_sort=auto_sort,
                                          outline_preprocess=auto_sort, x_scale=0.9995, y_scale=1.0003)
                        result = self.service.run(request)
                        self.assertTrue(result.ok, result.message)
                        expected = tuple(f"JOBX-{stem} X-5.0Y+3.0.dxf" for stem in stems)
                        self.assertEqual(result.exported_files, expected)
                        folder = self.target / "A0" / "JG" if auto_sort else self.target
                        for name in expected:
                            self.assertEqual((folder / name).read_bytes(), b"DXF file")
                        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))
                        self.assertEqual(self.genesis.units, "inch")

    def test_merged_dxf_only_restores_exact_trailing_scale_marker(self):
        original = self.genesis.com

        def reply(command, **params):
            if command == "output":
                (Path(params["dir_path"]) / actual).write_bytes(b"merged")
                return "0", ""
            return original(command, **params)

        with patch.object(self.genesis, "com", reply):
            for actual, expected in (
                ("My Panelx+0.0y+2.0.DXF", "My Panel x+0.0y+2.0.DXF"),
                ("My Panel X+0.0Y+2.0.dxf", "My Panel X+0.0Y+2.0.dxf"),
                ("myX+0.0Y+2.0-copy.dxf", "myX+0.0Y+2.0-copy.dxf"),
            ):
                with self.subTest(actual=actual):
                    result = self.service.run(replace(self.request, output_files="single", y_scale=1.0002))
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual(result.exported_files, (expected,))
                    self.assertEqual((self.target / expected).read_bytes(), b"merged")

    def test_scaled_dxf_rejects_duplicates_wrong_scale_and_empty_files(self):
        self.target.mkdir()
        previous = self.target / "JOBX-ct- X-2.0Y-5.0.dxf"
        previous.write_bytes(b"old")
        compact = "JOBX-ct-X-2.0Y-5.0.dxf"
        original = self.genesis.com

        def reply(command, **params):
            if command == "output":
                for name, content in payload.items():
                    (Path(params["dir_path"]) / name).write_bytes(content)
                return "0", ""
            return original(command, **params)

        with patch.object(self.genesis, "com", reply):
            for mode in ("multiple", "single"):
                request = replace(self.request, layers=(DxfLayerOption("ct"),), output_files=mode,
                                  x_scale=0.9998, y_scale=0.9995)
                cases = [{previous.name: b"new", compact: b"duplicate"}, {compact: b""}]
                if mode == "multiple":
                    cases.append({"JOBX-ct-X-2.0Y-4.0.dxf": b"wrong"})
                for payload in cases:
                    with self.subTest(mode=mode, payload=payload):
                        result = self.service.run(request)
                        self.assertFalse(result.ok)
                        self.assertEqual(previous.read_bytes(), b"old")
                        self.assertEqual(list(self.target.iterdir()), [previous])
                        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))

    def test_staged_dxf_reports_final_filenames_in_chinese_destination(self):
        job = "2S43556A0"
        target = self.target / "中文料号" / job
        self.genesis.layers["pnl"].add("gko1-")
        request = replace(self.request, job=job, output_dir=str(target), outline_preprocess=False,
                          layers=(DxfLayerOption("gko1-"),), prefix="")
        original_com = self.genesis.com
        staging_dirs = []

        def reply(command, **params):
            if command == "output":
                staging = Path(params["dir_path"])
                staging_dirs.append(staging)
                (staging / "gko1-.dxf").write_bytes(b"outline")
                (staging / "program.log").touch()
                return "0", ""
            return original_com(command, **params)

        with patch.dict(os.environ, {"TEMP": str(self.target.parent)}), patch.object(self.genesis, "com", reply):
            for auto_sort, folder, filename in (
                (True, target / "A0" / "JG", "gko-.dxf"), (False, target, "gko1-.dxf"),
            ):
                with self.subTest(auto_sort=auto_sort):
                    result = self.service.run(replace(request, auto_sort=auto_sort))
                    self.assertTrue(result.ok, result.message)
                    path = folder / filename
                    self.assertEqual(result.output_dir, folder.as_posix())
                    self.assertEqual(result.exported_files, (filename,))
                    self.assertEqual(result.sorted_paths, (path.as_posix(),))
                    self.assertEqual(path.read_bytes(), b"outline")
                    self.assertFalse((folder / "program.log").exists())
                    self.assertEqual(staging_dirs[-1].parent, self.target.parent)
                    self.assertFalse(staging_dirs[-1].exists())

    def test_scale_rounding_does_not_disable_transformation_or_show_negative_zero(self):
        self.assertIs(is_scale_active, export_format.is_scale_active)
        self.assertIs(build_dxf_scale_suffix, export_format.build_dxf_scale_suffix)
        self.assertIs(build_dxf_output_suffix, export_format.build_dxf_output_suffix)
        self.assertTrue(is_scale_active(0.999999, 1.000001))
        self.assertEqual(build_dxf_output_suffix(0.999999, 1.000001), ".dxf")
        self.assertEqual(build_dxf_output_suffix(0.999999, 1.000011), " X+0.0Y+0.1.dxf")

    def test_scale_helpers_and_boundaries(self):
        self.assertFalse(is_scale_active(1.0, 1.0))
        self.assertFalse(is_scale_active(1.0 + 5e-10, 1.0 - 5e-10))
        self.assertTrue(is_scale_active(1.0, 1.0002))
        self.assertTrue(is_scale_active(0.9999, 1.0))
        self.assertEqual(build_dxf_scale_suffix(1.0, 1.0), "")
        self.assertEqual(build_dxf_scale_suffix(1.0, 1.0002), " X+0.0Y+2.0")
        self.assertEqual(build_dxf_scale_suffix(0.9995, 1.0003), " X-5.0Y+3.0")
        self.assertEqual(build_dxf_scale_suffix(1.0, 0.9998), " X+0.0Y-2.0")
        self.assertEqual(build_dxf_output_suffix(1.0, 1.0), ".dxf")
        self.assertEqual(build_dxf_output_suffix(1.0, 1.0002), " X+0.0Y+2.0.dxf")

    def test_context_steps_matrix_defaults_and_default_path(self):
        with patch.dict(os.environ, self.step_naming_env, clear=True):
            self.assertEqual(default_job_dxf_dir(" JobX "), "D:/job/JOBX/JOBX_DXF/")
            context = self.service.load_context()
        self.assertEqual((context.job, context.step, context.steps), ("JobX", "pnl", self.genesis.steps))
        self.assertEqual(context.layers, (LayerMeta("ct", "board", "solder_mask", "top"),
                                          LayerMeta("cb", "board", "solder_mask", "none")))
        self.assertEqual((context.default_output_dir, context.default_prefix), ("D:/job/JOBX/JOBX_DXF/", "JOBX-"))
        self.assertEqual(self.genesis.calls.do_info.call_count, 2)
        self.genesis.calls.com.assert_not_called()
        self.assertEqual(self.genesis.units, "inch")

    def test_context_accepts_single_step_and_export_root_override(self):
        self.genesis.steps = "pnl"
        env = {**self.step_naming_env, "JOB": "EnvJob", "STEP": "pnl", "XYTD_JOB_EXPORT_ROOT": "D:/test/"}
        with patch.dict(os.environ, env, clear=True):
            context = self.service.load_context()
            self.assertEqual(default_job_dxf_dir("EnvJob", "E:/explicit/"), "E:/explicit/ENVJOB/ENVJOB_DXF/")
        self.assertEqual((context.job, context.steps, context.default_output_dir),
                         ("EnvJob", ("pnl",), "D:/test/ENVJOB/ENVJOB_DXF/"))
        self.genesis.calls.get_active_context.assert_not_called()

    def test_one_to_one_with_preprocess_skips_scale_pipeline(self):
        self.target.mkdir()
        (self.target / "unchanged.dxf").touch()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.exported_files, ("JOBX-cb-.dxf", "JOBX-ct-.dxf"))
        self.assertEqual((self.target / "unchanged.dxf").read_bytes(), b"")
        names = self.names()
        self.assertNotIn("sel_transform", names)
        self.assertFalse(any("PROF_LIMITS" in arg for arg in self.info_args()))
        self.assertEqual([item.kwargs["name"] for item in self.commands() if item.args[0] == "open_entity"],
                         ["pnl", "set", "edit", "pnl"])
        self.assertEqual(names.count("sel_copy_other"), 4)
        self.assertIn(call("flatten_layer", target_layer="ct-", source_layer="ct"), self.commands())
        self.assertEqual(self.genesis.selection_writes, [
            ("edit", command, layer, (layer,), False)
            for layer in ("ct-", "cb-") for command in ("sel_design2rout", "sel_cut_data")
        ])
        self.assertEqual(self.genesis.checklist_runs, [
            (step, checklist, layer, (layer,), "mm")
            for step in ("edit", "pnl") for layer in ("ct-", "cb-")
            for checklist in ("valor_dfm_nflr", "valor_dfm_nfpr")
        ])
        for layer, mirror in (("ct-", "no"), ("cb-", "yes")):
            self.assertIn(call("output_layer_set", mirror=mirror, step_scale="no", angle=0, x_scale="1",
                               line_units="mm", y_scale="1", gscl_file="", layer=layer, comp=0,
                               setupfile="", setupfiletmp="", polarity="positive"), self.commands())
        self.assertEqual(self.kwargs_of("output")["suffix"], ".dxf")
        self.assertEqual([item.kwargs["layer"] for item in self.commands() if item.args[0] == "delete_layer"],
                         ["ct-", "cb-", "ct-+++", "cb-+++"])
        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))
        self.assertEqual((self.genesis.work_layers["pnl"], self.genesis.affected_layers["pnl"]), ("cb", ("ct", "cb")))
        deletes = [i for i, name in enumerate(names) if name == "delete_layer"]
        self.assertGreater(names.index("work_layer", max(deletes)), max(deletes))

    def test_outline_preprocess_routes_custom_edit_and_panel_and_only_copies_set(self):
        save_step_naming_config(StepNamingConfig.from_dict({"preset": "custom", "edit": ["pcs"], "pnl": ["panel"]}))
        self.genesis.steps = ("net", "pcs", "set", "panel")
        self.genesis.layers["pcs"] = self.genesis.layers.pop("edit")
        self.genesis.layers["panel"] = self.genesis.layers.pop("pnl")
        self.genesis.sr = {"panel": "set", "set": "pcs"}
        request = replace(self.request, step="panel", layers=(DxfLayerOption("ct"),))
        result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        preprocess = {}
        for entry in self.commands():
            command = entry.args[0]
            if command == "open_entity":
                step = entry.kwargs["name"]
            if command in ("flatten_layer", "chklist_run", "sel_design2rout", "sel_cut_data", "sel_copy_other"):
                preprocess.setdefault(step, []).append(entry.kwargs["chklist"] if command == "chklist_run" else command)
        self.assertEqual(preprocess, {
            "pcs": ["flatten_layer", "valor_dfm_nflr", "valor_dfm_nfpr", "sel_design2rout", "sel_cut_data"],
            "set": ["sel_copy_other"],
            "panel": ["sel_copy_other", "valor_dfm_nflr", "valor_dfm_nfpr"],
        })
        self.assertEqual(self.genesis.checklist_runs, [
            (step, checklist, "ct-", ("ct-",), "mm")
            for step in ("pcs", "panel") for checklist in ("valor_dfm_nflr", "valor_dfm_nfpr")
        ])
        self.assertEqual([item.kwargs["target_layer"] for item in self.commands()
                          if item.args[0] in ("flatten_layer", "sel_copy_other")], ["ct-"] * 3)

    def test_single_edit_step_runs_recorded_checklists_and_cleans_only_new_layers(self):
        self.genesis.steps = ("edit",)
        originals = {"ct", "cb", "+++", "fixture+++"}
        self.genesis.layers = {"edit": set(originals)}
        self.genesis.sr = {}
        self.genesis.checklist_layers = ("+++", "dfm-extra")
        result = self.service.run(replace(self.request, step="edit", layers=(DxfLayerOption("ct"),)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual([item.kwargs["name"] for item in self.commands() if item.args[0] == "open_entity"], ["edit"])
        self.assertEqual(self.genesis.layers, {"edit": originals | {"dfm-extra"}})
        self.assertEqual([item.kwargs["layer"] for item in self.commands() if item.args[0] == "delete_layer"],
                         ["ct-", "ct-+++"])
        self.assertGreaterEqual(sum(" -d ROW " in arg for arg in self.info_args()), 10)
        commands = self.commands()
        flatten = commands.index(call("flatten_layer", source_layer="ct", target_layer="ct-"))
        self.assertEqual(commands[flatten + 1], call("clear_layers"))
        self.assertEqual([item for item in commands if item.args[0].startswith("chklist_")], [
            call("chklist_single", action="valor_dfm_nflr", show="yes"),
            call("chklist_cupd", chklist="valor_dfm_nflr", nact="1", mode="regular", params=(
                "((pp_layer=.affected)(pp_min_line=0)(pp_max_line=508)(pp_margin=0)"
                "(pp_remove_item=Line\\;Arc)(pp_delete=Duplicated)(pp_work=Features)(pp_remove_mark=Remove))"
            )),
            call("chklist_run", chklist="valor_dfm_nflr", nact="1", area="global"),
            call("chklist_close", chklist="valor_dfm_nflr", mode="hide"),
            call("chklist_single", action="valor_dfm_nfpr", show="yes"),
            call("chklist_cupd", chklist="valor_dfm_nfpr", nact="1", mode="regular", params=(
                "((pp_layer=.affected)(pp_delete=Duplicate)(pp_work=Features)"
                "(pp_drill=NPTH)(pp_non_drilled=No)(pp_in_selected=All)(pp_remove_mark=Remove))"
            )),
            call("chklist_run", chklist="valor_dfm_nfpr", nact="1", area="global"),
            call("chklist_close", chklist="valor_dfm_nfpr", mode="hide"),
        ])
        self.assertIn(call("sel_cut_data", ignore_width="yes", filter_overlaps="no", use_order="yes",
                           start_positive="yes", polarity_of_touching="same", con_tol=25.4, det_tol=25.4,
                           rad_tol=2.54, delete_doubles="no", ignore_holes="none"), commands)

    def test_missing_panel_copy_is_not_masked_by_other_step_or_scaling(self):
        for sr, temp, scale in ((True, "cb-", 1.0), (False, "cb--", 1.0009)):
            with self.subTest(temp=temp):
                self.genesis = FakeGenesis()
                if not sr:
                    self.genesis.sr = {}
                self.genesis.skipped_copies.add(("pnl", temp))
                result = OutputDxfService(self.genesis).run(replace(self.request, x_scale=scale))
                self.assertFalse(result.ok)
                self.assertIn(temp, result.message)
                self.assertNotIn("sel_transform", self.names())
                self.assertNotIn("output", self.names())

    def test_panel_skips_missing_temp_during_check_and_blocks_partial_output(self):
        self.genesis.sr = {}
        self.genesis.skipped_copies.add(("pnl", "cb-"))
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("临时输出层", result.message)
        self.assertNotIn("output", self.names())
        self.assertEqual(self.genesis.checklist_runs, [])
        self.assertEqual(self.genesis.selection_writes, [])
        self.assertEqual([item for item in self.commands() if item.args[0] in ("sel_copy_other", "chklist_run")], [
            call("sel_copy_other", dest="layer_name", target_layer="ct-", invert="no", size=0),
            call("sel_copy_other", dest="layer_name", target_layer="cb-", invert="no", size=0),
        ])

    def test_one_to_one_without_preprocess_exports_original_layers(self):
        self.genesis.units = "mm"
        result = self.service.run(replace(self.request, step="set", output_files="single", outline_preprocess=False))
        self.assertTrue(result.ok, result.message)
        names = self.names()
        self.assertEqual([item.kwargs["name"] for item in self.commands() if item.args[0] == "open_entity"], ["set"])
        self.assertEqual([item.kwargs["layer"] for item in self.commands() if item.args[0] == "output_layer_set"],
                         ["ct", "cb"])
        output = self.kwargs_of("output")
        self.assertEqual((output["output_files"], output["suffix"]), ("single", ".dxf"))
        self.assertFalse({"delete_layer", "sel_copy_other", "flatten_layer", "editor_page_close",
                          "sel_transform", "sel_design2rout", "sel_cut_data"} & set(names))
        self.assertFalse(any(name.startswith("chklist_") for name in names))
        self.assertNotIn(call("units", type="inch"), self.commands())
        self.assertNotIn("delete_layer", names)

    def test_should_convert_outline_layer_classification(self):
        for name, layer_type in (
            ("ct", "solder_mask"), ("CB", "document"), ("ym-1", "document"), ("YM-2", ""),
            ("ym1", "misc"), ("ym_2", ""), ("gts", ""), ("gbs", "solder_mask"),
            ("gtp", ""), ("gw-gbp", "document"), ("ly1", ""), ("ly-2", ""),
            ("gtl", "signal"), ("gbl", "mixed"), ("l2", "power_ground"),
        ):
            with self.subTest(convert=(name, layer_type)):
                self.assertTrue(should_convert_outline(name, layer_type))

        for name, layer_type in (
            ("gko", "rout"), ("gko1", "document"), ("GKO1", "solder_mask"), ("gko-2", "signal"),
            ("outline", "solder_mask"), ("rout_1", "signal"), ("mk", "document"), ("mk1", "solder_mask"),
            ("drl", "drill"), ("f01", "signal"), ("gto", "silk_screen"), ("gbo", "document"),
            ("fr4", "document"), ("t-fr4", "document"), ("pi", "misc"), ("t-a", ""), ("notes", "document"),
            ("ct", "rout"), ("cb", "silk_screen"), ("ym-1", "drill"),
        ):
            with self.subTest(dedup_only=(name, layer_type)):
                self.assertFalse(should_convert_outline(name, layer_type))

    def test_outline_preprocess_only_converts_mask_layers_and_preserves_line_layers(self):
        layers = ("gko1", "mk", "fr4", "ym-1", "ct")
        for step in self.genesis.steps:
            self.genesis.layers[step] = set(layers)
        self.genesis.matrix = {
            "gROWname": list(layers),
            "gROWcontext": ["board"] * len(layers),
            "gROWlayer_type": ["solder_mask", "document", "document", "document", "solder_mask"],
            "gROWside": ["none", "none", "none", "top", "top"],
        }
        request = replace(self.request, layers=tuple(DxfLayerOption(name) for name in layers))
        result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.selection_writes, [
            ("edit", command, layer, (layer,), False)
            for layer in ("ym-1-", "ct-") for command in ("sel_design2rout", "sel_cut_data")
        ])
        self.assertEqual(self.genesis.checklist_runs, [
            (step, checklist, f"{layer}-", (f"{layer}-",), "mm")
            for step in ("edit", "pnl") for layer in layers
            for checklist in ("valor_dfm_nflr", "valor_dfm_nfpr")
        ])
        self.assertTrue(all(step_layers == set(layers) for step_layers in self.genesis.layers.values()))
