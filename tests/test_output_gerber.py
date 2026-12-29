from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

if __package__:
    from .fakes import isolate_step_naming
else:
    from fakes import isolate_step_naming

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules import export_format
from xytd_cam.modules.output_gerber import (
    OutputGerberService, build_gerber_output_suffix, default_job_gerber_dir, format_netlist_mismatch_lines,
    is_scale_active, parse_netlist_compare_report,
)
from xytd_cam.ui.contracts import (
    GerberLayerOption, LayerMeta, NetlistCompareReport, NetlistMismatchGroup, OutputGerberRequest, OutputGerberResult,
)
from tests.temp_paths import temp_dir

if __package__:
    from .gerber_netlist_cases import BROKEN_REPORT, CLEAN_REPORT, _GerberNetlistCases, SHORTED_REPORT
else:
    from gerber_netlist_cases import BROKEN_REPORT, CLEAN_REPORT, _GerberNetlistCases, SHORTED_REPORT


class NetlistCompareReportTests(unittest.TestCase):
    def test_shared_formatters_preserve_mixed_mismatch_order_and_numbering(self):
        self.assertIs(is_scale_active, export_format.is_scale_active)
        self.assertIs(build_gerber_output_suffix, export_format.build_gerber_output_suffix)
        self.assertIs(format_netlist_mismatch_lines, export_format.format_netlist_mismatch_lines)
        report = NetlistCompareReport("orig", "edit", 2, 1, (
            NetlistMismatchGroup("short", ("A", "C"), ("B",)),
            NetlistMismatchGroup("broken", ("D",), ("E", "F")),
            NetlistMismatchGroup("short", ("G", "H"), ("I",)),
        ), "")
        self.assertEqual(format_netlist_mismatch_lines(report), (
            "短路 #1：orig [A, C] → edit B",
            "开路 #1：orig D → edit [E, F]",
            "短路 #2：orig [G, H] → edit I",
        ))

    def test_parses_and_formats_2s43556a0_shorted_report(self):
        report = parse_netlist_compare_report(SHORTED_REPORT, "orig", "edit")
        self.assertEqual(report, NetlistCompareReport("orig", "edit", 3, 0, (
            NetlistMismatchGroup("short", ("NET00000", "NET00004"), ("NET00000",)),
            NetlistMismatchGroup("short", ("NET00002", "NET00005"), ("NET00001",)),
            NetlistMismatchGroup("short", ("NET00001", "NET00003"), ("NET00002",)),
        ), SHORTED_REPORT))
        self.assertEqual(format_netlist_mismatch_lines(report), (
            "短路 #1：orig [NET00000, NET00004] → edit NET00000",
            "短路 #2：orig [NET00002, NET00005] → edit NET00001",
            "短路 #3：orig [NET00001, NET00003] → edit NET00002",
        ))

    def test_groups_broken_continuations_and_ignores_other_sections(self):
        text = """MISMATCH SUMMARY REPORT
Mismatch Type: Missing
  MISSING - NET00000
Total : 90
  mismatch   TYPE :   BrOkEn
  NET00010 - NET00011
  "        - NET00010
  "        - NET00011
  NET00020 - NET00021
  "        - NET00022
  NET00010 - NET00012
  ToTaL    : 2
  Page - 1
Mismatch Type: Extra
  NET00020 - EXTRA
Total : unavailable
Mismatch Type: Shorted
  NET00004 - NET00000
  NET00000 - "
  NET00004 - "
Total:1
"""
        report = parse_netlist_compare_report(text, "orig", "edit")
        self.assertEqual((report.short_count, report.broken_count), (1, 2))
        self.assertEqual(report.mismatches, (
            NetlistMismatchGroup("broken", ("NET00010",), ("NET00011", "NET00010", "NET00012")),
            NetlistMismatchGroup("broken", ("NET00020",), ("NET00021", "NET00022")),
            NetlistMismatchGroup("short", ("NET00004", "NET00000"), ("NET00000",)),
        ))
        self.assertEqual(format_netlist_mismatch_lines(report), (
            "开路 #1：orig NET00010 → edit [NET00011, NET00010, NET00012]",
            "开路 #2：orig NET00020 → edit [NET00021, NET00022]",
            "短路 #1：orig [NET00004, NET00000] → edit NET00000",
        ))

    def test_rejects_missing_malformed_or_ambiguous_counts(self):
        for broken_section in ("", "Mismatch Type: Broken\n", "Mismatch Type: Broken\nTotal : -1",
                               "Mismatch Type: Broken\nTotal : 0.0", "Mismatch Type: Broken\nTotal : 0 unexpected",
                               "Mismatch Type: Broken\nTotal : 1\nTotal : 0", "Mismatch Type: Extra\nTotal : 0"):
            with self.subTest(broken_section=broken_section):
                text = "Mismatch Type: Shorted\nTotal : 0\n" + broken_section
                with self.assertRaisesRegex(ValueError, r"(?i)broken.*Total"):
                    parse_netlist_compare_report(text, "orig", "edit")
        with self.assertRaisesRegex(ValueError, r"Shorted.*Total"):
            parse_netlist_compare_report("Mismatch Type: Broken\nTotal : 0", "orig", "edit")


class OutputGerberTests(_GerberNetlistCases, unittest.TestCase):
    def setUp(self):
        scratch = temp_dir()
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name).resolve() / "output"
        temp = patch.dict(os.environ, {"TEMP": str(self.target.parent)})
        temp.start()
        self.addCleanup(temp.stop)
        cache = patch.object(tempfile, "tempdir", str(self.target.parent))
        cache.start()
        self.addCleanup(cache.stop)
        self.step_naming_env = isolate_step_naming(self, self.target.parent)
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
        self.assertEqual(build_gerber_output_suffix(1.0, 1.0002), " X+0.0Y+2.0.gbr")
        self.assertEqual(build_gerber_output_suffix(0.9998, 0.9995), " X-2.0Y-5.0.gbr")
        self.assertEqual(build_gerber_output_suffix(0.9998, 0.9995, " .art "), " X-2.0Y-5.0.art")
        self.assertEqual(build_gerber_output_suffix(1.0, 1.0, " .art "), ".art")
        self.assertEqual(build_gerber_output_suffix(1.0000000001, 1.0), ".gbr")
        self.assertEqual(build_gerber_output_suffix(1.0, 0.9998), " X+0.0Y-2.0.gbr")
        self.assertEqual(build_gerber_output_suffix(1.0002, 1.0003), " X+2.0Y+3.0.gbr")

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
        with patch.dict(os.environ, self.step_naming_env, clear=True):
            context = self.service.load_context()
        self.assertEqual((context.job, context.step, context.steps, context.default_prefix),
                         ("JobX", "PNL", ("edit", "PNL"), "JOBX-"))
        self.assertEqual(context.layers, (LayerMeta("gto", "board", "silk_screen", "top"),
                                          LayerMeta("cb", "board", "solder_mask", "none")))
        self.assertEqual(self.transport.mock_calls, [
            call.get_active_context(),
            call.do_info("-t job -e JobX -d STEPS_LIST", units="mm"),
            call.do_info("-t matrix -e JobX/matrix -d ROW -p name+context+layer_type+side", units="mm"),
        ])

    def test_panel_aliases_and_variants_default_to_job_prefix(self):
        for step, expected in (("pnl-1", "JOBX-"), ("panel", "JOBX-"), ("panelize", "")):
            with self.subTest(step=step):
                self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pcs", step]}, {"gROWname": []}]
                context = OutputGerberService(self.client, job="JobX", step=step).load_context()
                self.assertEqual(context.default_prefix, expected)

    def test_context_edit_has_no_prefix_and_respects_explicit_job(self):
        self.client.com.return_value = ("0", "mm")
        self.client.do_info.side_effect = [{"gSTEPS_LIST": "edit"}, {"gROWname": []}]
        env = {**self.step_naming_env, "job": "Other", "step": " edit "}
        with patch.dict(os.environ, env, clear=True):
            context = OutputGerberService(self.client, job="JobX", export_root="E:/explicit").load_context()
        self.assertEqual((context.job, context.step, context.steps, context.default_prefix),
                         ("JobX", "edit", ("edit",), ""))
        self.assertEqual(context.default_output_dir, "E:/explicit/JOBX/JOBX/")
        self.client.get_active_context.assert_not_called()

    def test_partial_empty_or_unexpected_outputs_do_not_replace_previous_files(self):
        self.target.mkdir()
        old = self.target / "JOBX-cb.gbr"
        old.write_bytes(b"previous")

        def reply(command, **params):
            if command == "output" and params["suffix"] == ".gbr":
                for name, payload in files.items():
                    (Path(params["dir_path"]) / name).write_bytes(payload)
            return "0", "mm" if command == "get_units" else ""

        self.client.com.side_effect = reply
        for files in ({}, {"JOBX-cb.gbr": b"x"}, {"JOBX-cb.gbr": b"", "JOBX-gto X-2.0Y-5.0.gbr": b"x"},
                      {"JOBX-cb.gbr": b"x", "JOBX-gto.gbr": b"wrong scale"},
                      {"JOBX-cb.gbr": b"x", "JOBX-gtoX-2.0Y-4.0.gbr": b"wrong scale"},
                      {"JOBX-cb.gbr": b"x", "JOBX-gtoX-2.0Y-5.0.gbr": b""},
                      {"JOBX-cb.gbr": b"x", "JOBX-gto X-2.0Y-5.0.gbr": b"a", "JOBX-gtoX-2.0Y-5.0.gbr": b"b"}):
            with self.subTest(files=files):
                self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gto", "cb"]}, {}, {}]
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertEqual(old.read_bytes(), b"previous")

    def test_export_splits_scale_groups_in_first_seen_order(self):
        self.target.mkdir()
        (self.target / "unchanged.gbr").touch()
        (self.target / "JOBX-cb.GBR").touch()
        self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gto", "cb"]}, {}, {}]
        self.client.aux.return_value = ("0", "")

        units = "inch"

        def response(command, **params):
            nonlocal units
            if command == "get_units":
                return "0", units
            if command == "units":
                units = params["type"]
            if command == "open_entity":
                return "0", " 0 "
            if command == "output":
                if params["suffix"] == ".gbr":
                    (Path(params["dir_path"]) / "JOBX-cb.GBR").write_bytes(b"changed gerber")
                else:
                    (Path(params["dir_path"]) / "JOBX-gto X-2.0Y-5.0.gbr").write_bytes(b"scaled gerber")
                (Path(params["dir_path"]) / "program.log").touch()
            return "0", ""

        self.client.com.side_effect = response
        result = self.service.run(self.request)
        self.assertEqual(result, OutputGerberResult(True, self.target.as_posix() + "/",
                                                   ("JOBX-cb.GBR", "JOBX-gto X-2.0Y-5.0.gbr"), "GBR 导出完成"))
        staging = next(item.kwargs["dir_path"] for item in self.client.com.call_args_list if item.args[0] == "output")
        self.assertNotEqual(staging, self.target.as_posix())
        self.assertFalse(Path(staging).exists())
        self.assertEqual((self.target / "JOBX-cb.GBR").read_bytes(), b"changed gerber")
        self.assertEqual(self.transport.mock_calls, [
            call.do_info("-t job -e JobX -d STEPS_LIST", units="mm"),
            call.do_info("-t matrix -e JobX/matrix -d ROW -p name+context+layer_type+side", units="mm"),
            call.do_info("-t step -e JobX/pnl -d SR", units="mm"),
            call.do_info("-t step -e JobX/pnl -d ATTR", units="mm"),
            call.com("open_entity", name="pnl", type="step", iconic="no", job="JobX"),
            call.aux("set_group", group="0"), call.com("get_units"), call.com("units", type="mm"),
            call.com("get_units"),
            call.com("output_layer_reset"),
            call.com("output_layer_set", mirror="no", step_scale="no", angle=0, x_scale="0.9998", line_units="mm",
                     y_scale="0.9995", gscl_file="", layer="gto", comp=0, setupfile="", setupfiletmp="", polarity="positive"),
            call.com("output", x_offset=0, coordinates="absolute", break_sr="yes", override_online="yes",
                     break_symbols="yes", surface_mode="contour", min_brush=25.4, dir_path=staging,
                     film_size_along_scan=0, y_offset=0, line_units="mm", x_anchor=0, zeroes="leading", step="pnl",
                     break_arc="no", suffix=" X-2.0Y-5.0.gbr", nf1=3, y_anchor=0, film_size_cross_scan=0,
                     scale_mode="all", ds_model="RG6500", job="JobX", format="Gerber274x", nf2=5, wheel="",
                     prefix="JOBX-", units="mm"),
            call.com("output_layer_reset"),
            call.com("output_layer_set", mirror="yes", step_scale="no", angle=90, x_scale="1.0000", line_units="mm",
                     y_scale="1.0000", gscl_file="", layer="cb", comp=0, setupfile="", setupfiletmp="", polarity="negative"),
            call.com("output", x_offset=0, coordinates="absolute", break_sr="yes", override_online="yes",
                     break_symbols="yes", surface_mode="contour", min_brush=25.4, dir_path=staging,
                     film_size_along_scan=0, y_offset=0, line_units="mm", x_anchor=0, zeroes="leading", step="pnl",
                     break_arc="no", suffix=".gbr", nf1=3, y_anchor=0, film_size_cross_scan=0,
                     scale_mode="all", ds_model="RG6500", job="JobX", format="Gerber274x", nf2=5, wheel="",
                     prefix="JOBX-", units="mm"),
            call.com("units", type="inch"), call.com("get_units"),
        ])

    def test_layers_sharing_scale_export_in_single_batch(self):
        self.target.mkdir()
        self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gtl", "gbl"]}, {}, {}]

        def response(command, **params):
            if command == "output":
                for name in ("gtl", "gbl"):
                    (Path(params["dir_path"]) / ("JOBX-" + name + params["suffix"])).write_bytes(b"gbr")
            return "0", "mm" if command == "get_units" else ""

        self.client.com.side_effect = response
        request = replace(self.request, layers=(
            GerberLayerOption("gtl", y_scale=1.0002),
            GerberLayerOption("gbl", y_scale=1.0002),
        ))
        result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.exported_files, ("JOBX-gbl X+0.0Y+2.0.gbr", "JOBX-gtl X+0.0Y+2.0.gbr"))
        commands = [item for item in self.transport.mock_calls if item[0] == "com"]
        names = [item.args[0] for item in commands]
        self.assertEqual(names.count("output_layer_reset"), 1)
        self.assertEqual(names.count("output"), 1)
        self.assertEqual([item.kwargs["layer"] for item in commands if item.args[0] == "output_layer_set"],
                         ["gtl", "gbl"])
        self.assertEqual(next(item.kwargs["suffix"] for item in commands if item.args[0] == "output"),
                         " X+0.0Y+2.0.gbr")

    def test_genesis_trims_scale_separator_for_three_layers(self):
        job = "2S43512A0-S"
        names = ("ct", "gtl", "gto")
        request = replace(self.request, job=job, prefix=job + "-", layers=tuple(
            GerberLayerOption(name, x_scale=0.9998, y_scale=0.9995) for name in names
        ))

        def response(command, **params):
            if command == "output":
                for name in names:
                    filename = f"2s43512a0-s-{name}x-2.0y-5.0.gbr"
                    (Path(params["dir_path"]) / filename).write_bytes(name.encode())
            return "0", "mm" if command == "get_units" else ""

        self.client.com.side_effect = response
        for auto_sort in (False, True):
            with self.subTest(auto_sort=auto_sort):
                self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": list(names)}, {}, {}]
                result = self.service.run(replace(request, auto_sort=auto_sort))
                self.assertTrue(result.ok, result.message)
                expected = tuple(f"{job}-{name} X-2.0Y-5.0.gbr" for name in names)
                self.assertEqual(result.exported_files, expected)
                folder = self.target / "A0" / "飞针资料" / "生产稿" if auto_sort else self.target
                self.assertEqual(sorted(path.name for path in folder.iterdir()), list(expected))
                for name, filename in zip(names, expected):
                    self.assertEqual((folder / filename).read_bytes(), name.encode())

    def test_compact_scale_name_cannot_collide_with_unscaled_layer(self):
        layers = (self.request.layers[0], GerberLayerOption("gtox-2.0y-5.0"))
        result = self.service.run(replace(self.request, layers=layers))
        self.assertFalse(result.ok)
        self.assertIn("冲突", result.message)
        self.assertFalse(self.transport.mock_calls)

    def test_suffix_uses_default_when_blank_and_tracks_custom_extension(self):
        self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gto", "cb"]}, {}, {}] * 2

        def response(command, **params):
            if command == "output":
                name = "JOBX-gto" if " X" in params["suffix"] else "JOBX-cb"
                (Path(params["dir_path"]) / (name + params["suffix"].upper())).write_bytes(b"gbr")
            return "0", "mm" if command == "get_units" else ""

        self.client.com.side_effect = response
        for suffix, expected in ((" ", ("JOBX-cb.GBR", "JOBX-gto X-2.0Y-5.0.GBR")),
                                 (" .art ", ("JOBX-cb.ART", "JOBX-gto X-2.0Y-5.0.ART"))):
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
        self.client.do_info.side_effect = [{"gSTEPS_LIST": ["pnl"]}, {"gROWname": ["gto", "cb"]}, {}, {}]
        units = iter(("inch", "mm", "inch"))
        self.client.com.side_effect = lambda command, **params: (
            ("13", "bad wheel") if command == "output" else ("0", next(units) if command == "get_units" else "")
        )
        with self.assertLogs("xytd_cam.modules.output_gerber", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "output.*13.*bad wheel")
        self.assertEqual(self.client.com.call_args_list[-2:], [call("units", type="inch"), call("get_units")])
