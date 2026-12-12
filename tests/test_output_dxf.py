from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.output_dxf import (
    OutputDxfService, build_dxf_output_suffix, build_dxf_scale_suffix, default_job_dxf_dir, is_scale_active,
)
from xytd_cam.ui.contracts import DxfLayerOption, LayerMeta, OutputDxfRequest

EMPTY_PROF_LIMITS = {"gPROF_LIMITSxmin": "0", "gPROF_LIMITSymin": "0",
                     "gPROF_LIMITSxmax": "0", "gPROF_LIMITSymax": "0"}
EMPTY_LAYER_LIMITS = {"gLIMITSxmin": "0", "gLIMITSymin": "0", "gLIMITSxmax": "0", "gLIMITSymax": "0"}


class FakeGenesis(GenesisClient):
    def __init__(self):
        self.steps = ("orig", "edit", "set", "pnl")
        self.layers = {step: {"ct", "cb"} for step in self.steps}
        self.sr = {"pnl": ["set", "set"], "set": "edit", "edit": ["pnl"]}
        self.current_step = "pnl"
        self.units = "inch"
        self.working = ""
        self.fail_command = ""
        self.fail_info = set()
        self.prof_limits = dict(EMPTY_PROF_LIMITS)
        self.layer_limits = {}
        self.calls = Mock()
        self.matrix = {"gROWname": ["ct", "", "cb"], "gROWcontext": ["board", "", "board"],
                       "gROWlayer_type": ["solder_mask", "", "solder_mask"], "gROWside": ["top"]}

    def get_active_context(self):
        self.calls.get_active_context()
        return "JobX", "pnl"

    def do_info(self, args, units="mm"):
        self.calls.do_info(args, units=units)
        _, _, _, entity, _, field = args.split()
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
        raise AssertionError(args)

    def com(self, command, **params):
        self.calls.com(command, **params)
        if command == self.fail_command:
            return "29", "test error"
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
        elif command == "work_layer":
            self.working = params["name"]
        elif command in ("flatten_layer", "sel_copy_other"):
            self.layers[self.current_step].add(params["target_layer"])
        elif command == "sel_cut_data":
            self.layers[self.current_step].add(f"{self.working}+++")
        elif command == "delete_layer":
            for layers in self.layers.values():
                layers.discard(params["layer"])
        elif command == "output":
            path = Path(params["dir_path"])
            (path / "changed.dxf").write_bytes(b"updated DXF file")
            (path / "new.DXF").write_bytes(b"new DXF file")
            (path / "program.log").touch()
        return "0", answer

    def aux(self, command, **params):
        self.calls.aux(command, **params)
        return "0", ""

    def vof(self):
        self.calls.vof()

    def von(self):
        self.calls.von()


class OutputDxfTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name).resolve() / "output"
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

    def test_staged_dxf_reports_final_filenames_in_chinese_destination(self):
        job = "2S43556A0"
        target = self.target / "中文料号" / job
        request = replace(self.request, job=job, output_dir=str(target), outline_preprocess=False)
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
        self.assertEqual(build_dxf_scale_suffix(1.0, 1.0002), "_X+0.0Y+2.0")
        self.assertEqual(build_dxf_scale_suffix(0.9995, 1.0003), "_X-5.0Y+3.0")
        self.assertEqual(build_dxf_scale_suffix(1.0, 0.9998), "_X+0.0Y-2.0")
        self.assertEqual(build_dxf_output_suffix(1.0, 1.0), ".dxf")
        self.assertEqual(build_dxf_output_suffix(1.0, 1.0002), "_X+0.0Y+2.0.dxf")

    def test_context_steps_matrix_defaults_and_default_path(self):
        with patch.dict(os.environ, {}, clear=True):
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
        with patch.dict(os.environ, {"JOB": "EnvJob", "STEP": "pnl", "XYTD_JOB_EXPORT_ROOT": "D:/test/"}, clear=True):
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
        self.assertEqual(result.exported_files, ("changed.dxf", "new.DXF"))
        names = self.names()
        self.assertNotIn("sel_transform", names)
        self.assertFalse(any("PROF_LIMITS" in arg for arg in self.info_args()))
        self.assertEqual([item.kwargs["name"] for item in self.commands() if item.args[0] == "open_entity"],
                         ["pnl", "set", "edit", "pnl"])
        self.assertEqual(names.count("sel_copy_other"), 4)
        self.assertIn(call("flatten_layer", target_layer="ct-", source_layer="ct"), self.commands())
        for layer, mirror in (("ct-", "no"), ("cb-", "yes")):
            self.assertIn(call("output_layer_set", mirror=mirror, step_scale="no", angle=0, x_scale="1",
                               line_units="mm", y_scale="1", gscl_file="", layer=layer, comp=0,
                               setupfile="", setupfiletmp="", polarity="positive"), self.commands())
        self.assertEqual(self.kwargs_of("output")["suffix"], ".dxf")
        self.assertEqual([item.kwargs["layer"] for item in self.commands() if item.args[0] == "delete_layer"],
                         ["ct-", "cb-", "ct-+++", "cb-+++"])
        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))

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
                          "sel_transform"} & set(names))
        self.assertNotIn(call("units", type="inch"), self.commands())
        self.genesis.calls.vof.assert_not_called()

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
        self.assertEqual(names.count("sel_transform"), 1)
        self.assertIn(call("sel_transform", mode="anchor", oper="scale", duplicate="no",
                           x_anchor="100", y_anchor="50", angle=0, x_scale="1", y_scale="1.0002",
                           x_offset=0, y_offset=0), commands)
        self.assertEqual([item.kwargs["name"] for item in commands
                          if item.args[0] == "affected_layer" and item.kwargs.get("mode") == "single"],
                         ["ct-", "cb-"])
        self.assertIn(call("sel_clear_feat"), commands)
        self.assertLess(commands.index(call("filter_reset", filter_name="popup")),
                        commands.index(call("sel_transform", mode="anchor", oper="scale", duplicate="no",
                                            x_anchor="100", y_anchor="50", angle=0, x_scale="1", y_scale="1.0002",
                                            x_offset=0, y_offset=0)))
        for layer in ("ct-", "cb-"):
            option = next(item.kwargs for item in commands
                          if item.args[0] == "output_layer_set" and item.kwargs["layer"] == layer)
            self.assertEqual((option["x_scale"], option["y_scale"]), ("1", "1"))
        self.assertEqual(self.kwargs_of("output")["suffix"], "_X+0.0Y+2.0.dxf")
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
        self.assertFalse(any(" -d SR" in arg for arg in self.info_args()))
        self.assertIn(call("flatten_layer", source_layer="ct", target_layer="ct-", selective="no"), commands)
        self.assertIn(call("flatten_layer", source_layer="cb", target_layer="cb-", selective="no"), commands)
        self.assertEqual(self.names().count("sel_transform"), 1)
        self.assertIn(call("sel_transform", mode="anchor", oper="scale", duplicate="no",
                           x_anchor="112", y_anchor="56", angle=0, x_scale="0.9995", y_scale="1.0003",
                           x_offset=0, y_offset=0), commands)
        self.assertEqual(self.kwargs_of("output")["suffix"], "_X-5.0Y+3.0.dxf")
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
        self.assertEqual(self.kwargs_of("output")["suffix"], "_X+100.0Y+0.0.dxf")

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
