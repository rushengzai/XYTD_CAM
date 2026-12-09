from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.output_dxf import OutputDxfService, default_job_dxf_dir
from xytd_cam.ui.contracts import DxfLayerOption, LayerMeta, OutputDxfRequest


class FakeGenesis(GenesisClient):
    def __init__(self):
        self.steps = ("orig", "edit", "set", "pnl")
        self.layers = {step: {"ct", "cb"} for step in self.steps}
        self.sr = {"pnl": ["set", "set"], "set": "edit", "edit": ["pnl"]}
        self.current_step = "pnl"
        self.units = "inch"
        self.working = ""
        self.fail_command = ""
        self.calls = Mock()
        self.matrix = {"gROWname": ["ct", "", "cb"], "gROWcontext": ["board", "", "board"],
                       "gROWlayer_type": ["solder_mask", "", "solder_mask"], "gROWside": ["top"]}

    def get_active_context(self):
        self.calls.get_active_context()
        return "JobX", "pnl"

    def do_info(self, args, units="mm"):
        self.calls.do_info(args, units=units)
        _, _, _, entity, _, field = args.split()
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

    def test_preprocess_traverses_steps_and_exports_with_mirror_and_scale(self):
        self.target.mkdir()
        (self.target / "unchanged.dxf").touch()
        (self.target / "changed.dxf").touch()
        self.genesis.layers["pnl"].add("ct-")
        result = self.service.run(replace(self.request, y_scale=1.25))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.output_dir, self.target.as_posix() + "/")
        self.assertEqual(result.exported_files, ("changed.dxf", "new.DXF"))
        commands = self.genesis.calls.com.call_args_list
        names = [item.args[0] for item in commands]
        self.assertEqual([item.kwargs["name"] for item in commands if item.args[0] == "open_entity"],
                         ["pnl", "set", "edit", "pnl"])
        self.assertEqual(names.count("sel_copy_other"), 4)
        self.assertEqual(names.count("editor_page_close"), 2)
        self.assertIn(call("flatten_layer", target_layer="ct-", source_layer="ct"), commands)
        route = commands.index(call("sel_design2rout", det_tol=25.4, rad_tol=2.54, con_tol=25.4))
        self.assertEqual(commands[route + 1], call("sel_cut_data", ignore_width="yes", filter_overlaps="no",
                         use_order="yes", start_positive="yes", polarity_of_touching="same", con_tol=1,
                         det_tol=1, rad_tol=0.1, delete_doubles="no", ignore_holes="none"))
        self.assertEqual(commands.count(call("delete_layer", layer="ct-+++")), 1)
        self.assertFalse(any(" -d EXISTS" in item.args[0] for item in self.genesis.calls.do_info.call_args_list))
        for layer, mirror in (("ct-", "no"), ("cb-", "yes")):
            self.assertIn(call("output_layer_set", mirror=mirror, step_scale="no", angle=0, x_scale="1",
                               line_units="mm", y_scale="1.25", gscl_file="", layer=layer, comp=0,
                               setupfile="", setupfiletmp="", polarity="positive"), commands)
        self.assertIn(call("output", x_offset=0, contour_to_hatch="no", pad_outline="yes", break_sr="yes",
                           override_online="yes", break_symbols="yes", surface_mode="contour", min_brush=25.4,
                           dir_path=self.target.as_posix(), y_offset=0, line_units="mm", x_anchor=0, step="pnl",
                           break_arc="no", suffix=".dxf", y_anchor=0, pads_2circles="yes", scale_mode="all",
                           job="JobX", draft="yes", file_ver="autocad2002", format="DXF", output_files="multiple",
                           prefix="JOBX-", units="mm"), commands)
        self.assertEqual(commands[-7:], [
            call("units", type="inch"), call("clear_layers"), call("affected_layer", affected="no", mode="all"),
            call("delete_layer", layer="ct-"), call("delete_layer", layer="cb-"),
            call("delete_layer", layer="ct-+++"), call("delete_layer", layer="cb-+++"),
        ])
        self.assertEqual(self.genesis.units, "inch")
        self.assertTrue(all(names == {"ct", "cb"} for names in self.genesis.layers.values()))

    def test_no_preprocess_exports_original_layers_as_single(self):
        self.genesis.units = "mm"
        result = self.service.run(replace(self.request, step="set", output_files="single", outline_preprocess=False))
        self.assertTrue(result.ok, result.message)
        commands = self.genesis.calls.com.call_args_list
        self.assertEqual([item.kwargs["name"] for item in commands if item.args[0] == "open_entity"], ["set"])
        self.assertEqual([item.kwargs["layer"] for item in commands if item.args[0] == "output_layer_set"], ["ct", "cb"])
        self.assertEqual(next(item.kwargs["output_files"] for item in commands if item.args[0] == "output"), "single")
        self.assertFalse({"delete_layer", "sel_copy_other", "flatten_layer", "editor_page_close"}
                         & {item.args[0] for item in commands})
        self.assertNotIn(call("units", type="inch"), commands)
        self.genesis.calls.vof.assert_not_called()

    def test_failure_reopens_target_cleans_any_step_and_restores_units(self):
        self.genesis.fail_command = "sel_design2rout"
        with self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "sel_design2rout.*29")
        self.assertEqual(self.genesis.current_step, "pnl")
        self.assertEqual(self.genesis.units, "inch")
        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))
        self.assertIn(call("delete_layer", layer="cb-"), self.genesis.calls.com.call_args_list)
        self.assertNotIn("output", [item.args[0] for item in self.genesis.calls.com.call_args_list])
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
