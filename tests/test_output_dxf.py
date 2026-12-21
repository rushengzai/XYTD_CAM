from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisCommunicationError
from xytd_cam.core.step_naming import StepNamingConfig, save_step_naming_config
if __package__:
    from .fakes import PanelFake, isolate_step_naming
else:
    from fakes import PanelFake, isolate_step_naming
from xytd_cam.modules.output_dxf import (
    OutputDxfService, build_dxf_output_suffix, build_dxf_scale_suffix, default_job_dxf_dir, is_scale_active,
)
from xytd_cam.ui.contracts import DxfLayerOption, LayerMeta, OutputDxfRequest

EMPTY_PROF_LIMITS = {"gPROF_LIMITSxmin": "0", "gPROF_LIMITSymin": "0",
                     "gPROF_LIMITSxmax": "0", "gPROF_LIMITSymax": "0"}
EMPTY_LAYER_LIMITS = {"gLIMITSxmin": "0", "gLIMITSymin": "0", "gLIMITSxmax": "0", "gLIMITSymax": "0"}


class FakeGenesis(PanelFake):
    def __init__(self):
        self.steps = ("orig", "edit", "set", "pnl")
        self.layers = {step: {"ct", "cb"} for step in self.steps}
        self.sr = {"pnl": ["set", "set"], "set": "edit", "edit": ["pnl"]}
        self.rotated_steps = {}
        self.current_step = "pnl"
        self.units = "inch"
        self.work_layers = {step: "cb" for step in self.steps}
        self.affected_layers = {step: ("ct", "cb") for step in self.steps}
        self.preselected_steps = set(self.steps)
        self.selection_writes = []
        self.checklist_runs = []
        self.checklist_replies = {}
        self.checklist_layers = ()
        self.skipped_copies = set()
        self.fail_command = ""
        self.fail_info = set()
        self.prof_limits = dict(EMPTY_PROF_LIMITS)
        self.layer_limits = {}
        self.calls = Mock()
        self.matrix = {"gROWname": ["ct", "", "cb"], "gROWcontext": ["board", "", "board"],
                       "gROWlayer_type": ["solder_mask", "", "solder_mask"], "gROWside": ["top"]}

    def do_info(self, args, units="mm"):
        self.calls.do_info(args, units=units)
        _, _, _, entity, _, field = args.split()[:6]
        if field in self.fail_info:
            raise RuntimeError(f"{field} 查询失败")
        if field == "PROF_LIMITS":
            return dict(self.prof_limits)
        if field == "LIMITS":
            return dict(self.layer_limits.get(entity.rsplit("/", 1)[-1], EMPTY_LAYER_LIMITS))
        if field == "STEPS_LIST":
            return {"gSTEPS_LIST": list(self.steps) if not isinstance(self.steps, str) else self.steps}
        if field == "ROW":
            existing = set.union(*self.layers.values())
            names = [name if name in existing else "" for name in self.matrix["gROWname"]]
            return dict(self.matrix, gROWname=names + sorted(existing.difference(names)))
        if field == "SR":
            return {"gSRstep": self.sr.get(entity.rsplit("/", 1)[-1], [])}
        if field == "ATTR":
            return {"gATTRname": ".rotated_of", "gATTRval": self.rotated_steps.get(entity.rsplit("/", 1)[-1], "")}
        if field == "EXISTS":
            _, step, layer = entity.split("/")
            return {"gEXISTS": "yes" if layer in self.layers[step] else "no"}
        raise AssertionError(args)

    def com(self, command, **params):
        self.calls.com(command, **params)
        step = self.current_step
        if command in ("sel_design2rout", "sel_cut_data", "sel_transform"):
            self.selection_writes.append((step, command, self.work_layers.get(step, ""),
                                          self.affected_layers.get(step, ()), step in self.preselected_steps))
        if command == self.fail_command:
            return "29", "test error"
        if self.current_step in self.rotated_steps and command in (
            "flatten_layer", "sel_copy_other", "chklist_run", "sel_design2rout", "sel_cut_data", "sel_transform",
        ):
            return "40025", "Changing a dependent entity is not allowed"
        answer = ""
        if command == "get_units":
            answer = self.units
        elif command == "units":
            self.units = params["type"]
        elif command == "open_entity":
            self.current_step = params["name"]
            answer = " 0 "
        elif command == "editor_page_close":
            self.current_step = None
        elif command == "get_work_layer":
            answer = self.work_layers.get(step, "")
        elif command == "get_affect_layer":
            answer = " ".join(self.affected_layers.get(step, ()))
        elif command == "work_layer":
            self.work_layers[step] = params["name"]
        elif command == "clear_layers":
            self.work_layers[step] = ""
        elif command == "affected_layer":
            if params["mode"] == "all":
                self.affected_layers[step] = ()
            else:
                self.affected_layers[step] += (params["name"],)
        elif command == "sel_clear_feat":
            self.preselected_steps.discard(step)
        elif command == "chklist_run":
            checklist = params["chklist"]
            self.checklist_runs.append((step, checklist, self.work_layers.get(step, ""),
                                        self.affected_layers.get(step, ()), self.units))
            self.layers[step].update(self.checklist_layers)
            return self.checklist_replies.get(checklist, ("0", ""))
        elif command in ("flatten_layer", "sel_copy_other"):
            target = params["target_layer"]
            if command != "sel_copy_other" or (step, target) not in self.skipped_copies:
                self.layers[step].add(target)
        elif command == "sel_cut_data":
            self.layers[step].add(f"{self.work_layers[step]}+++")
        elif command == "update_dependent_step":
            dependent = params["step"]
            self.layers[dependent] = set(self.layers[self.rotated_steps[dependent]])
        elif command == "delete_layer":
            for layers in self.layers.values():
                layers.discard(params["layer"])
        elif command == "output_layer_reset":
            self.output_layers = []
        elif command == "output_layer_set":
            self.output_layers.append(params["layer"])
        elif command == "output":
            path = Path(params["dir_path"])
            names = ["merged"] if params["output_files"] == "single" else self.output_layers
            for name in names:
                (path / (params["prefix"] + name + params["suffix"])).write_bytes(b"DXF file")
            (path / "program.log").touch()
        return "0", answer


class OutputDxfTests(unittest.TestCase):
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
            (step, command, layer, (layer,), False)
            for step, writes in (("edit", ("sel_design2rout", "sel_cut_data")), ("pnl", ("sel_design2rout",)))
            for layer in ("ct-", "cb-") for command in writes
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
            "panel": ["sel_copy_other", "valor_dfm_nflr", "valor_dfm_nfpr", "sel_design2rout"],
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
                "(pp_remove_item=Line\\;Arc)(pp_delete=Covered)(pp_work=Features)(pp_remove_mark=Remove))"
            )),
            call("chklist_run", chklist="valor_dfm_nflr", nact="1", area="profile"),
            call("chklist_close", chklist="valor_dfm_nflr", mode="hide"),
            call("chklist_single", action="valor_dfm_nfpr", show="yes"),
            call("chklist_cupd", chklist="valor_dfm_nfpr", nact="1", mode="regular", params=(
                "((pp_layer=.affected)(pp_delete=Duplicate\\;Drilled Over)(pp_work=Features)"
                "(pp_drill=NPTH)(pp_non_drilled=No)(pp_in_selected=All)(pp_remove_mark=Remove))"
            )),
            call("chklist_run", chklist="valor_dfm_nfpr", nact="1", area="profile"),
            call("chklist_close", chklist="valor_dfm_nfpr", mode="hide"),
        ])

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

    def test_preprocesses_rotated_steps_source_and_syncs_before_output_and_after_cleanup(self):
        self._add_rotated_step()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        commands, names = self.commands(), self.names()
        self.assertEqual([entry.kwargs["name"] for entry in commands if entry.args[0] == "open_entity"],
                         ["pnl", "set", "edit", "pnl"])
        source_open = commands.index(call("open_entity", name="edit", type="step", iconic="no", job="JobX"))
        source_close = names.index("editor_page_close", source_open)
        source_commands = names[source_open:source_close]
        edits = {"flatten_layer", "sel_design2rout", "sel_cut_data", "sel_copy_other"}
        self.assertEqual([name for name in source_commands if name in edits],
                         ["flatten_layer", "sel_design2rout", "sel_cut_data"] * 2)
        sync = call("update_dependent_step", job="JobX", step="edit_rot10")
        before, after = [i for i, entry in enumerate(commands) if entry == sync]
        panel_open = names.index("open_entity", source_close)
        self.assertLess(source_close, before)
        self.assertLess(before, panel_open)
        self.assertLess(panel_open, names.index("output"))
        deletes = [i for i, name in enumerate(names) if name == "delete_layer"]
        self.assertLess(names.index("output"), min(deletes))
        self.assertLess(max(deletes), after)
        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))

    def test_without_preprocess_syncs_rotated_step_before_opening_and_exporting_panel(self):
        self._add_rotated_step()
        result = self.service.run(replace(self.request, outline_preprocess=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.commands()[:2], [
            call("update_dependent_step", job="JobX", step="edit_rot10"),
            call("open_entity", name="pnl", type="step", iconic="no", job="JobX"),
        ])
        self.assertEqual(self.names().count("update_dependent_step"), 1)
        self.assertIn("output", self.names())

    def test_rotated_target_can_export_at_one_to_one_with_preprocessing_in_its_source(self):
        self._add_rotated_step()
        result = self.service.run(replace(self.request, step="edit_rot10"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual([entry.kwargs["name"] for entry in self.commands() if entry.args[0] == "open_entity"],
                         ["edit_rot10", "edit", "edit_rot10"])
        self.assertNotIn("sel_copy_other", self.names())
        self.assertEqual(self.kwargs_of("output")["step"], "edit_rot10")
        self.assertEqual(self.names().count("update_dependent_step"), 2)

    def test_rotated_target_cannot_be_scaled(self):
        self._add_rotated_step()
        for preprocess in (False, True):
            with self.subTest(preprocess=preprocess):
                result = self.service.run(replace(
                    self.request, step="edit_rot10", x_scale=1.0002, outline_preprocess=preprocess,
                ))
                self.assertFalse(result.ok)
                self.assertEqual(result.message,
                                 "目标 Step edit_rot10 为只读旋转/翻转从属步骤，不支持直接涨缩导出，"
                                 "请切换到源 Step 或拼板 Step 后再导出。")
        self.genesis.calls.com.assert_not_called()

    def test_communication_failure_skips_cleanup_sync(self):
        self._add_rotated_step()
        com = self.genesis.com

        def reply(command, **params):
            if command == "output":
                raise GenesisCommunicationError("Genesis 命令 output 通信失败：连接中断")
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=reply), \
                self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("通信失败", result.message)
        self.assertIn("delete_layer", self.names())
        self.assertEqual(self.names().count("update_dependent_step"), 1)

    def test_nonzero_checklist_status_closes_checklist_and_aborts_before_output(self):
        checklists = ("valor_dfm_nflr", "valor_dfm_nfpr")
        for index, checklist in enumerate(checklists):
            with self.subTest(checklist=checklist):
                self.genesis = FakeGenesis()
                self.genesis.checklist_replies[checklist] = ("58001", "  " + "x" * 401 + "  ")
                self.genesis.checklist_layers = ("ct-+++", "+++")
                if index == 0:
                    self.genesis.fail_command = "chklist_close"
                with self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
                    result = OutputDxfService(self.genesis).run(self.request)
                self.assertFalse(result.ok)
                self.assertEqual(result.message.splitlines()[0],
                                 f"DXF 导出失败：edit/ct- 检查表 {checklist} 返回非零状态码 58001：" + "x" * 400)
                if index == 0:
                    self.assertIn("chklist_close", result.message)
                self.assertEqual([item for item in self.commands() if item.args[0] == "chklist_close"],
                                 [call("chklist_close", chklist=name, mode="hide") for name in checklists[:index + 1]])
                self.assertEqual(self.names().count("chklist_run"), index + 1)
                self.assertFalse({"sel_design2rout", "sel_cut_data", "output"} & set(self.names()))
                self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))
                self.assertEqual({item.kwargs["layer"] for item in self.commands() if item.args[0] == "delete_layer"},
                                 {"ct-", "cb-", "ct-+++", "+++"})
                self.assertEqual(self.genesis.current_step, "pnl")
                self.assertEqual(self.genesis.units, "inch")

    def test_checklist_update_failure_still_closes_checklist(self):
        self.genesis.fail_command = "chklist_cupd"
        with self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("chklist_cupd", result.message)
        self.assertIn(call("chklist_close", chklist="valor_dfm_nflr", mode="hide"), self.commands())
        self.assertFalse({"chklist_run", "output"} & set(self.names()))

    def test_checklist_run_exception_only_closes_while_connected(self):
        for error in (RuntimeError, GenesisCommunicationError, BrokenPipeError):
            with self.subTest(error=error):
                self.genesis = FakeGenesis()
                self.genesis.checklist_layers = ("+++",)
                com = self.genesis.com

                def reply(command, **params):
                    result = com(command, **params)
                    if command == "chklist_run":
                        raise error("运行检查表失败")
                    return result

                with patch.object(self.genesis, "com", side_effect=reply), \
                        self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
                    result = OutputDxfService(self.genesis).run(self.request)
                self.assertFalse(result.ok)
                self.assertIn("运行检查表失败", result.message)
                self.assertEqual("chklist_close" in self.names(), error is RuntimeError)
                self.assertEqual(call("delete_layer", layer="+++") in self.commands(), error is RuntimeError)
                self.assertNotIn("output", self.names())

    def test_scale_with_preprocess_scales_all_layers_once(self):
        self.genesis.prof_limits = {"gPROF_LIMITSxmin": "0", "gPROF_LIMITSymin": "0",
                                    "gPROF_LIMITSxmax": "200", "gPROF_LIMITSymax": "100"}
        self.target.mkdir()
        result = self.service.run(replace(self.request, y_scale=1.0002))
        self.assertTrue(result.ok, result.message)
        commands, names = self.commands(), self.names()
        self.assertEqual([item.kwargs["name"] for item in commands if item.args[0] == "open_entity"],
                         ["pnl", "set", "edit", "pnl"])
        self.assertEqual(names.count("sel_copy_other"), 4)
        self.assertIn(call("flatten_layer", source_layer="ct--", target_layer="ct-", selective="no"), commands)
        self.assertIn(call("flatten_layer", source_layer="cb--", target_layer="cb-", selective="no"), commands)
        self.assertEqual(self.genesis.checklist_runs, [
            (step, checklist, layer, (layer,), "mm")
            for step in ("edit", "pnl") for layer in ("ct--", "cb--")
            for checklist in ("valor_dfm_nflr", "valor_dfm_nfpr")
        ])
        self.assertEqual(names.count("sel_transform"), 1)
        self.assertIn(call("sel_transform", mode="anchor", oper="scale", duplicate="no",
                           x_anchor="100", y_anchor="50", angle=0, x_scale="1", y_scale="1.0002",
                           x_offset=0, y_offset=0), commands)
        self.assertEqual(self.genesis.selection_writes[-1], ("pnl", "sel_transform", "", ("ct-", "cb-"), False))
        self.assertIn(call("sel_clear_feat"), commands)
        self.assertLess(commands.index(call("filter_reset", filter_name="popup")),
                        commands.index(call("sel_transform", mode="anchor", oper="scale", duplicate="no",
                                            x_anchor="100", y_anchor="50", angle=0, x_scale="1", y_scale="1.0002",
                                            x_offset=0, y_offset=0)))
        for layer in ("ct-", "cb-"):
            option = next(item.kwargs for item in commands
                          if item.args[0] == "output_layer_set" and item.kwargs["layer"] == layer)
            self.assertEqual((option["x_scale"], option["y_scale"]), ("1", "1"))
        self.assertEqual(self.kwargs_of("output")["suffix"], " X+0.0Y+2.0.dxf")
        self.assertEqual({item.kwargs["layer"] for item in commands if item.args[0] == "delete_layer"},
                         {"ct-", "cb-", "ct--", "cb--", "ct--+++", "cb--+++"})
        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))
        self.assertEqual(self.genesis.units, "inch")

    def test_scale_without_preprocess_flattens_in_target_step(self):
        self.genesis.prof_limits = {"gPROF_LIMITSxmin": "0", "gPROF_LIMITSymin": "0",
                                    "gPROF_LIMITSxmax": "224", "gPROF_LIMITSymax": "112"}
        self.target.mkdir()
        result = self.service.run(replace(self.request, x_scale=0.9995, y_scale=1.0003,
                                          outline_preprocess=False))
        self.assertTrue(result.ok, result.message)
        commands = self.commands()
        self.assertEqual([item.kwargs["name"] for item in commands if item.args[0] == "open_entity"], ["pnl"])
        self.assertIn("-t step -e JobX/pnl -d SR", self.info_args())
        self.assertIn(call("flatten_layer", source_layer="ct", target_layer="ct-", selective="no"), commands)
        self.assertIn(call("flatten_layer", source_layer="cb", target_layer="cb-", selective="no"), commands)
        self.assertFalse(any(name.startswith("chklist_") for name in self.names()))
        self.assertFalse({"sel_design2rout", "sel_cut_data"} & set(self.names()))
        self.assertEqual(self.names().count("sel_transform"), 1)
        self.assertIn(call("sel_transform", mode="anchor", oper="scale", duplicate="no",
                           x_anchor="112", y_anchor="56", angle=0, x_scale="0.9995", y_scale="1.0003",
                           x_offset=0, y_offset=0), commands)
        self.assertEqual(self.kwargs_of("output")["suffix"], " X-5.0Y+3.0.dxf")
        self.assertEqual([item.kwargs["layer"] for item in commands if item.args[0] == "output_layer_set"],
                         ["ct-", "cb-"])
        self.assertEqual({item.kwargs["layer"] for item in commands if item.args[0] == "delete_layer"},
                         {"ct-", "cb-"})
        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))

    def test_anchor_falls_back_to_layer_limits_then_origin(self):
        self.genesis.layer_limits = {"ct-": {"gLIMITSxmin": "10", "gLIMITSymin": "20",
                                             "gLIMITSxmax": "50", "gLIMITSymax": "60"}}
        self.target.mkdir()
        result = self.service.run(replace(self.request, x_scale=1.01, outline_preprocess=False))
        self.assertTrue(result.ok, result.message)
        transform = self.kwargs_of("sel_transform")
        self.assertEqual((transform["x_anchor"], transform["y_anchor"]), ("30", "40"))
        infos = self.info_args()
        self.assertLess(next(i for i, arg in enumerate(infos) if "PROF_LIMITS" in arg),
                        next(i for i, arg in enumerate(infos) if " -d LIMITS" in arg))
        self.assertEqual(self.kwargs_of("output")["suffix"], " X+100.0Y+0.0.dxf")

        for layers in self.genesis.layers.values():
            layers.clear()
            layers.update({"ct", "cb"})
        self.genesis.layer_limits = {}
        self.genesis.fail_info = {"PROF_LIMITS"}
        self.genesis.calls.reset_mock()
        result = self.service.run(replace(self.request, y_scale=1.0002, outline_preprocess=False))
        self.assertTrue(result.ok, result.message)
        transform = self.kwargs_of("sel_transform")
        self.assertEqual((transform["x_anchor"], transform["y_anchor"]), ("0", "0"))

    def test_scale_conflict_with_temp_layer_blocks_all_com(self):
        result = self.service.run(replace(self.request, y_scale=1.0002,
                                          layers=(DxfLayerOption("ct"), DxfLayerOption("ct--"))))
        self.assertIn("冲突", result.message)
        self.genesis.calls.com.assert_not_called()

    def test_sel_transform_failure_returns_error_and_still_cleans_up(self):
        self.genesis.fail_command = "sel_transform"
        self.target.mkdir()
        with self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
            result = self.service.run(replace(self.request, y_scale=1.0002))
        self.assertFalse(result.ok)
        self.assertIn("sel_transform", result.message)
        self.assertEqual(self.genesis.units, "inch")
        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))
        self.assertIn(call("affected_layer", affected="no", mode="all"), self.commands())
        self.assertNotIn("output", self.names())

    def test_failure_reopens_target_cleans_any_step_and_restores_units(self):
        self.genesis.fail_command = "sel_design2rout"
        with self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "sel_design2rout.*29")
        self.assertEqual(self.genesis.current_step, "pnl")
        self.assertEqual((self.genesis.work_layers["pnl"], self.genesis.affected_layers["pnl"]), ("cb", ("ct", "cb")))
        self.assertEqual(self.genesis.units, "inch")
        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))
        self.assertIn(call("delete_layer", layer="cb-"), self.commands())
        self.assertNotIn("output", self.names())
        self.assertEqual(self.genesis.calls.vof.call_count, self.genesis.calls.von.call_count)

    def test_invalid_requests_and_missing_step_issue_no_write_commands(self):
        for kwargs in ({"layers": ()}, {"output_files": "bad"}, {"x_scale": 0}, {"y_scale": float("inf")},
                       {"x_scale": float("nan")}, {"step": "missing"}, {"job": " "}, {"output_dir": " "}):
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.service.run(replace(self.request, **kwargs)).ok)
        self.genesis.calls.com.assert_not_called()

    def test_nonexistent_source_and_temp_collision_do_not_write(self):
        for layers in self.genesis.layers.values():
            layers.remove("cb")
        self.assertIn("cb", self.service.run(self.request).message)
        result = self.service.run(replace(self.request, layers=(DxfLayerOption("ct"), DxfLayerOption("ct-"))))
        self.assertIn("冲突", result.message)
        self.genesis.calls.com.assert_not_called()
