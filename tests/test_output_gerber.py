from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.output_gerber import (
    OutputGerberService, build_gerber_output_suffix, default_job_gerber_dir, is_scale_active,
)
from xytd_cam.ui.contracts import GerberLayerOption, LayerMeta, OutputGerberRequest, OutputGerberResult


class OutputGerberTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name).resolve() / "output"
        self.transport = Mock()
        self.client = GenesisClient()
        self.client.com = self.transport.com
        self.client.get_active_context = self.transport.get_active_context
        self.client.aux = self.transport.aux
        self.client.do_info = self.transport.do_info
        self.service = OutputGerberService(self.client)
        self.request = OutputGerberRequest("JobX", "pnl", str(self.target), (
            GerberLayerOption("gto", x_scale=0.9998, y_scale=0.9995),
            GerberLayerOption("cb", mirror=True, polarity="negative", angle=90),
        ), prefix="JOBX-")

    def test_build_gerber_output_suffix_boundaries(self):
        self.assertFalse(is_scale_active(1.0, 1.0))
        self.assertTrue(is_scale_active(1.0, 1.0002))
        self.assertEqual(build_gerber_output_suffix(1.0, 1.0), ".gbr")
        self.assertEqual(build_gerber_output_suffix(1.0, 1.0, "   "), ".gbr")
        self.assertEqual(build_gerber_output_suffix(1.0, 1.0002), "_X+0.0Y+2.0.gbr")
        self.assertEqual(build_gerber_output_suffix(0.9998, 0.9995), "_X-2.0Y-5.0.gbr")
        self.assertEqual(build_gerber_output_suffix(0.9998, 0.9995, " .art "), "_X-2.0Y-5.0.art")
        self.assertEqual(build_gerber_output_suffix(1.0, 1.0, " .art "), ".art")
        self.assertEqual(build_gerber_output_suffix(1.0000000001, 1.0), ".gbr")
        self.assertEqual(build_gerber_output_suffix(1.0, 0.9998), "_X+0.0Y-2.0.gbr")
        self.assertEqual(build_gerber_output_suffix(1.0002, 1.0003), "_X+2.0Y+3.0.gbr")

    def test_output_directory_and_root_precedence(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(default_job_gerber_dir(" JobX "), "D:/job/JOBX/JOBX/")
        with patch.dict(os.environ, {"XYTD_JOB_EXPORT_ROOT": "D:/test/"}, clear=True):
            self.assertEqual(default_job_gerber_dir("JobX"), "D:/test/JOBX/JOBX/")
            self.assertEqual(default_job_gerber_dir("JobX", "E:/explicit/"), "E:/explicit/JOBX/JOBX/")

    def test_context_queries_steps_and_metadata_without_unit_switch_and_with_panel_prefix(self):
        self.client.get_active_context.return_value = ("JobX", "PNL")
        self.client.com.side_effect = [("0", " INCH "), ("0", ""), ("0", "")]
        self.client.do_info.side_effect = [
            {"gSTEPS_LIST": ["edit", "PNL"]},
            {"gROWname": ["gto", "", "cb"], "gROWcontext": ["board", "", "board"],
             "gROWlayer_type": ["silk_screen", "", "solder_mask"], "gROWside": ["top"]},
        ]
        with patch.dict(os.environ, {}, clear=True):
            context = self.service.load_context()
        self.assertEqual((context.job, context.step, context.steps, context.default_prefix),
                         ("JobX", "PNL", ("edit", "PNL"), "JOBX-"))
        self.assertEqual(context.layers, (LayerMeta("gto", "board", "silk_screen", "top"),
                                          LayerMeta("cb", "board", "solder_mask", "none")))
        self.assertEqual(self.transport.mock_calls, [
            call.get_active_context(),
            call.do_info("-t job -e JobX -d STEPS_LIST", units="mm"),
            call.do_info("-t matrix -e JobX/matrix -d ROW", units="mm"),
        ])

    def test_context_edit_has_no_prefix_and_respects_explicit_job(self):
        self.client.com.return_value = ("0", "mm")
        self.client.do_info.side_effect = [{"gSTEPS_LIST": "edit"}, {"gROWname": []}]
        with patch.dict(os.environ, {"job": "Other", "step": " edit "}, clear=True):
            context = OutputGerberService(self.client, job="JobX", export_root="E:/explicit").load_context()
        self.assertEqual((context.job, context.step, context.steps, context.default_prefix),
                         ("JobX", "edit", ("edit",), ""))
        self.assertEqual(context.default_output_dir, "E:/explicit/JOBX/JOBX/")
        self.client.get_active_context.assert_not_called()

    def test_export_splits_scale_groups_in_first_seen_order(self):
        self.target.mkdir()
        (self.target / "unchanged.gbr").touch()
        (self.target / "changed.GBR").touch()
        self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gto", "cb"]}]
        self.client.aux.return_value = ("0", "")

        def response(command, **params):
            if command == "get_units":
                return "0", "inch"
            if command == "open_entity":
                return "0", " 0 "
            if command == "output":
                if params["suffix"] == ".gbr":
                    (self.target / "changed.GBR").write_bytes(b"changed gerber")
                    (self.target / "new.gbr").write_bytes(b"new gerber")
                else:
                    (self.target / "scaled.gbr").write_bytes(b"scaled gerber")
                (self.target / "program.log").touch()
            return "0", ""

        self.client.com.side_effect = response
        result = self.service.run(self.request)
        self.assertEqual(result, OutputGerberResult(True, self.target.as_posix() + "/",
                                                   ("changed.GBR", "new.gbr", "scaled.gbr"), "GBR 导出完成"))
        self.assertEqual(self.transport.mock_calls, [
            call.do_info("-t job -e JobX -d STEPS_LIST", units="mm"),
            call.do_info("-t matrix -e JobX/matrix -d ROW", units="mm"),
            call.com("open_entity", name="pnl", type="step", iconic="no", job="JobX"),
            call.aux("set_group", group="0"), call.com("get_units"), call.com("units", type="mm"),
            call.com("output_layer_reset"),
            call.com("output_layer_set", mirror="no", step_scale="no", angle=0, x_scale="0.9998", line_units="mm",
                     y_scale="0.9995", gscl_file="", layer="gto", comp=0, setupfile="", setupfiletmp="", polarity="positive"),
            call.com("output", x_offset=0, coordinates="absolute", break_sr="yes", override_online="yes",
                     break_symbols="yes", surface_mode="contour", min_brush=25.4, dir_path=self.target.as_posix(),
                     film_size_along_scan=0, y_offset=0, line_units="mm", x_anchor=0, zeroes="leading", step="pnl",
                     break_arc="no", suffix="_X-2.0Y-5.0.gbr", nf1=3, y_anchor=0, film_size_cross_scan=0,
                     scale_mode="all", ds_model="RG6500", job="JobX", format="Gerber274x", nf2=5, wheel="",
                     prefix="JOBX-", units="mm"),
            call.com("output_layer_reset"),
            call.com("output_layer_set", mirror="yes", step_scale="no", angle=90, x_scale="1.0000", line_units="mm",
                     y_scale="1.0000", gscl_file="", layer="cb", comp=0, setupfile="", setupfiletmp="", polarity="negative"),
            call.com("output", x_offset=0, coordinates="absolute", break_sr="yes", override_online="yes",
                     break_symbols="yes", surface_mode="contour", min_brush=25.4, dir_path=self.target.as_posix(),
                     film_size_along_scan=0, y_offset=0, line_units="mm", x_anchor=0, zeroes="leading", step="pnl",
                     break_arc="no", suffix=".gbr", nf1=3, y_anchor=0, film_size_cross_scan=0,
                     scale_mode="all", ds_model="RG6500", job="JobX", format="Gerber274x", nf2=5, wheel="",
                     prefix="JOBX-", units="mm"),
            call.com("units", type="inch"),
        ])

    def test_layers_sharing_scale_export_in_single_batch(self):
        self.target.mkdir()
        self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gtl", "gbl"]}]

        def response(command, **params):
            if command == "output":
                (self.target / ("layer" + params["suffix"])).touch()
            return "0", ""

        self.client.com.side_effect = response
        request = replace(self.request, layers=(
            GerberLayerOption("gtl", y_scale=1.0002),
            GerberLayerOption("gbl", y_scale=1.0002),
        ))
        result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.exported_files, ("layer_X+0.0Y+2.0.gbr",))
        commands = [item for item in self.transport.mock_calls if item[0] == "com"]
        names = [item.args[0] for item in commands]
        self.assertEqual(names.count("output_layer_reset"), 1)
        self.assertEqual(names.count("output"), 1)
        self.assertEqual([item.kwargs["layer"] for item in commands if item.args[0] == "output_layer_set"],
                         ["gtl", "gbl"])
        self.assertEqual(next(item.kwargs["suffix"] for item in commands if item.args[0] == "output"),
                         "_X+0.0Y+2.0.gbr")

    def test_suffix_uses_default_when_blank_and_tracks_custom_extension(self):
        self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gto", "cb"]}] * 2

        def response(command, **params):
            if command == "output":
                (self.target / ("layer" + params["suffix"].upper())).touch()
            return "0", ""

        self.client.com.side_effect = response
        for suffix, expected in ((" ", ("layer.GBR", "layer_X-2.0Y-5.0.GBR")),
                                 (" .art ", ("layer.ART", "layer_X-2.0Y-5.0.ART"))):
            with self.subTest(suffix=suffix):
                result = self.service.run(replace(self.request, suffix=suffix))
                self.assertEqual(result.exported_files, expected)

    def test_invalid_options_do_not_call_genesis(self):
        for kwargs in ({"layers": ()}, {"job": " "}, {"step": " "}, {"output_dir": " "},
                       {"layers": (GerberLayerOption(" "),)}, {"layers": (GerberLayerOption("gto", polarity="bad"),)},
                       {"layers": (GerberLayerOption("gto", y_scale=0),)},
                       {"layers": (GerberLayerOption("gto", x_scale=float("nan")),)},
                       {"layers": (GerberLayerOption("gto", x_scale=float("inf")),)}):
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.service.run(replace(self.request, **kwargs)).ok)
        self.assertFalse(self.transport.mock_calls)

    def test_missing_step_or_layer_do_not_issue_com_commands(self):
        self.client.do_info.return_value = {"gSTEPS_LIST": ["edit"]}
        self.assertIn("不存在 Step pnl", self.service.run(self.request).message)
        self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gto"]}]
        self.assertIn("缺少图层：cb", self.service.run(self.request).message)
        self.client.com.assert_not_called()

    def test_failed_output_restores_inches_and_retains_error(self):
        self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gto", "cb"]}]
        self.client.com.side_effect = lambda command, **params: (
            ("13", "bad wheel") if command == "output" else ("0", "inch" if command == "get_units" else "")
        )
        with self.assertLogs("xytd_cam.modules.output_gerber", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "output.*13.*bad wheel")
        self.client.com.assert_called_with("units", type="inch")
