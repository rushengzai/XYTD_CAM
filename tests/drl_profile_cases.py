"""Drl profile cases."""

from __future__ import annotations

import hashlib
import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import call, patch
from xytd_cam.modules.drl.basics import build_drill_filename
from xytd_cam.modules.drl.service import default_job_drill_dir, OutputDrlService
from xytd_cam.contracts import LayerMeta

if __package__:
    from .drl_export_fake import _DRL, _FEATURES, _TABLE
else:
    from drl_export_fake import _DRL, _FEATURES, _TABLE


class _DrlProfileCases:
    def test_lt_boundary_reproduction_and_no_one_micron_tolerance(self):
        self.genesis.features = _FEATURES.replace("#P 0 1", "#P 223.5255 31.0419")
        self.genesis.output = _DRL.replace(b"X0.000Y1.000", b"X223.525Y31.042")
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        previous = self.target / result.exported_files[0]
        good = previous.read_bytes()
        self.genesis.output = good.replace(b"X223.525", b"X223.526")
        with self.assertLogs("xytd_cam", "ERROR") as records:
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(previous.read_bytes(), good)
        self.assertIn("223525", result.message)
        self.assertIn("223526", result.message)
        self.assertIn("多项行号", "\n".join(records.output))
        self.assertIn(hashlib.sha256(self.genesis.output).hexdigest(), "\n".join(records.output))

    def test_lt_requires_same_layer_inch_coordinates_and_rejects_snapshot_drift(self):
        read = self.genesis.do_info_text
        for invalid in ("", "other layer", "other point", "other diameter"):
            def change(args, units="mm"):
                text = read(args, units)
                if units == "mm":
                    return text
                return {"": "", "other layer": text.replace("f01_", "f02_"),
                        "other point": text.replace("0.0393701", "0.0394094"),
                        "other diameter": text.replace("r7.913", "r7.914")}[invalid]

            with self.subTest(case=invalid), patch.object(self.genesis, "do_info_text", side_effect=change):
                request, previous = next(self._delivery_cases())
                result = self.service.run(request)
                self._assert_no_delivery(result, request, previous)
                self.assertIn("核验", result.message)

    def test_valid_excellon_with_wrong_content_cannot_replace_a_batch(self):
        hole = b"X0.000Y1.000\n"
        corrupt = (_DRL.replace(hole, hole * 2), _DRL.replace(hole, b""),
                   _DRL.replace(b"0.201", b"1.201"), _DRL.replace(b"Y1.000", b"Y1.001"),
                   _DRL.replace(b"G85X3.000", b"G85X3.001"))
        com = self.genesis.com

        def damage(command, **params):
            reply = com(command, **params)
            if command == "ncd_ncf_export" and " F02" in params["name"]:
                (Path(params["dir"]) / params["name"]).write_bytes(payload)
            return reply

        for payload in corrupt:
            with self.subTest(payload=payload), patch.object(self.genesis, "com", side_effect=damage):
                request, previous = next(self._delivery_cases())
                result = self.service.run(request)
                self._assert_no_delivery(result, request, previous)
                self.assertIn("f02", result.message)
                self.assertIn("核验", result.message)
                self.assertIn("未回滚", result.message)

    def test_nonzero_or_uncertain_profile_stops_before_dedup(self):
        original = self.genesis.profile
        for limits in ({}, dict(original, gPROF_LIMITSxmax="NaN")):
            with self.subTest(limits=limits):
                self.genesis.profile = limits
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertIn("未核验", result.message)
                self.genesis.calls.com.assert_not_called()
        for limits in (dict(original, gPROF_LIMITSxmin="0", gPROF_LIMITSymin="0",
                            gPROF_LIMITSxmax="0", gPROF_LIMITSymax="0"),
                       dict(original, gPROF_LIMITSymax="0"),
                       dict(original, gPROF_LIMITSxmin="-0.001"),
                       dict(original, gPROF_LIMITSymin="1")):
            for extra in ({"angle": 90}, {"mirror": True}):
                with self.subTest(limits=limits, extra=extra):
                    self.genesis.calls.com.reset_mock()
                    self.genesis.profile = limits
                    result = self.service.run(replace(self.request, **extra))
                    self.assertFalse(result.ok)
                    self.assertIn("未核验", result.message)
                    self.assertIn("旋转或镜像", result.message)
                    self.genesis.calls.com.assert_not_called()

    def test_unrotated_unmirrored_allows_empty_or_offset_profile_with_verification(self):
        self.genesis.steps.add("dwg")
        self.genesis.rotated_steps["dwg"] = ""
        self.genesis.sr_steps.clear()
        for name, limits in (
            ("empty", {"gPROF_LIMITSxmin": "0", "gPROF_LIMITSymin": "0",
                       "gPROF_LIMITSxmax": "0", "gPROF_LIMITSymax": "0"}),
            ("offset", {"gPROF_LIMITSxmin": "-12.5", "gPROF_LIMITSymin": "3.2",
                        "gPROF_LIMITSxmax": "180", "gPROF_LIMITSymax": "95"}),
        ):
            with self.subTest(case=name):
                self.genesis.calls.reset_mock()
                self.genesis.profile = dict(limits)
                result = self.service.run(replace(self.request, step="dwg",
                                                  output_dir=str(self.target / name)))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.genesis.drill_events(), [
                    ("chklist_run", "JobX", "dwg", ("f01",)),
                    ("flatten_layer", "JobX", "dwg", "f01"),
                ])

    def test_changed_profile_after_sync_cannot_use_preflight_dimensions(self):
        self.genesis.rotated_steps = {"pnl-90": "pnl"}
        self.genesis.steps.add("pnl-90")
        com = self.genesis.com

        def change(command, **params):
            if command == "update_dependent_step":
                self.genesis.profile["gPROF_LIMITSxmax"] = "251"
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=change):
            result = self.service.run(replace(self.request, step="pnl-90", mirror=True))
        self.assertFalse(result.ok)
        self.assertIn("边界已变化", result.message)
        self.assertIn("未回滚", result.message)
        self.assertNotIn("create_layer", [c.args[0] for c in self.genesis.calls.com.call_args_list])
        self.genesis.calls.reset_mock()
        self.genesis.profile = {"gPROF_LIMITSxmin": "1", "gPROF_LIMITSymin": "2",
                                "gPROF_LIMITSxmax": "100", "gPROF_LIMITSymax": "80"}

        def shift_origin(command, **params):
            if command == "update_dependent_step":
                self.genesis.profile["gPROF_LIMITSxmin"] = "5"
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=shift_origin):
            result = self.service.run(replace(self.request, step="pnl-90"))
        self.assertFalse(result.ok)
        self.assertIn("边界已变化", result.message)

    def test_nc_reports_must_belong_to_current_export_and_be_fresh(self):
        com = self.genesis.com

        def disrupt(command, **params):
            if command == "ncd_tools_table":
                if case == "missing":
                    return "0", ""
                if case == "error":
                    return "19", "report error"
                if case == "switch after table":
                    self.genesis.nc = "JobB pnl f01_ f01_"
            reply = com(command, **params)
            if command == "ncd_ncf_export":
                if case == "stale":
                    (Path(params["dir"]) / "xytd_nc_0.txt").write_text(_TABLE, encoding="ascii")
                if case == "switch after export":
                    self.genesis.nc = "JobX pnl f01_ f01_+1"
            return reply

        for case in ("missing", "stale", "error", "switch after export", "switch after table"):
            with self.subTest(case=case), patch.object(self.genesis, "com", side_effect=disrupt):
                request, previous = next(self._delivery_cases())
                self.genesis.units = "mm"
                result = self.service.run(request)
                self._assert_no_delivery(result, request, previous)
                self.assertIn("未核验", result.message)
                self.assertEqual(self.genesis.units, "mm")
                self.assertEqual(self.genesis.calls.mock_calls[-1], call.von())
                self.assertEqual(sum(c.args[0] == "ncd_ncf_export" for c in self.genesis.calls.com.call_args_list), 1)
                if case == "stale":
                    self.assertNotIn("ncd_tools_table", [c.args[0] for c in self.genesis.calls.com.call_args_list])

    def test_unavailable_or_unsupported_source_is_not_delivered(self):
        for features in ("", "#T 0 1 canned_57", "#P 0 1 r201 P 0 0 N ;.drill_first_last=last\n#L 1 2 3 2 r201 P 0"):
            with self.subTest(features=features):
                request, previous = next(self._delivery_cases())
                self.genesis.features = features
                result = self.service.run(request)
                self._assert_no_delivery(result, request, previous)
                self.assertIn("未核验", result.message)

    def test_staged_drl_routes_by_request_scale_even_without_filename_marker(self):
        job = "2S43556A0"
        self.genesis.live = (job, "pnl")
        target = self.target / "中文料号" / job
        filename = f"{job} F01_.DRL"
        with patch.dict(os.environ, {"TEMP": str(self.target.parent)}):
            for auto_sort, scale, folder in (
                (True, 1.0, target / "A0" / "DRL" / "一比一"),
                (True, 0.99999995, target / "A0" / "DRL"),
                (False, 1.0, target),
            ):
                with self.subTest(auto_sort=auto_sort, x_scale=scale):
                    self.genesis.calls.com.reset_mock()
                    request = replace(self.request, job=job, output_dir=str(target), x_scale=scale, auto_sort=auto_sort)
                    result = self.service.run(request)
                    self.assertTrue(result.ok, result.message)
                    path = folder / filename
                    self.assertEqual(result.output_dir, folder.as_posix())
                    self.assertEqual(result.exported_files, (filename,))
                    self.assertEqual(result.sorted_paths, (path.as_posix(),))
                    self.assertEqual(path.read_bytes(), _DRL)
                    output, = (entry for entry in self.genesis.calls.com.call_args_list
                               if entry.args[0] == "ncd_ncf_export")
                    staging = Path(output.kwargs["dir"])
                    self.assertEqual(staging.parent, self.target.parent)
                    self.assertFalse(staging.exists())

    def test_default_directory_and_filename_formats(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(default_job_drill_dir(" 2s43456a0 "), "D:/job/2S43456A0/2S43456A0_DRILL/")
        with patch.dict(os.environ, {"XYTD_JOB_EXPORT_ROOT": "D:/test"}):
            self.assertEqual(default_job_drill_dir("JobX"), "D:/test/JOBX/JOBX_DRILL/")
            self.assertEqual(default_job_drill_dir("JobX", "E:/explicit"), "E:/explicit/JOBX/JOBX_DRILL/")
        self.assertEqual(build_drill_filename(" 2s43456a0 ", " f01 ", 1, 1), "2S43456A0 F01_.DRL")
        self.assertEqual(build_drill_filename("2s43456a0", "f01", 1.0001, 1.0003), "2S43456A0 F01 X+1.0Y+3.0.DRL")
        self.assertEqual(build_drill_filename("2s43456a0", "f01", 0.9998, 1), "2S43456A0 F01 X-2.0Y+0.0.DRL")

    def test_context_defaults_matrix_without_unit_changes(self):
        with patch.dict(os.environ, self.step_naming_env, clear=True):
            context = self.service.load_context()
        self.assertEqual((context.job, context.step, context.steps), ("JobX", "pnl", ("edit", "pnl")))
        self.assertEqual(context.layers, (LayerMeta("f01", "board", "drill", "none"),
                                          LayerMeta("f02", "misc", "drill", "none")))
        self.assertEqual((context.default_output_dir, context.default_machine), ("D:/job/JOBX/JOBX_DRILL/", "lt_excellon"))
        self.genesis.calls.com.assert_not_called()

    def test_context_prefers_explicit_and_environment_parameters(self):
        self.genesis.units = "mm"
        env = {**self.step_naming_env, "job": "Ignore", "step": " edit "}
        with patch.dict(os.environ, env, clear=True):
            result = OutputDrlService(self.genesis, job=" JobX ").load_context()
        self.assertEqual((result.job, result.step), ("JobX", "edit"))
        self.genesis.calls.get_active_context.assert_not_called()
        self.assertNotIn(call("units", type="inch"), self.genesis.calls.com.call_args_list)

    def test_single_layer_command_order(self):
        target = self.target.as_posix()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.output_dir, result.exported_files), (target + "/", ("JOBX F01_.DRL",)))
        self.assertEqual(result.sorted_paths, ())
        self.assertEqual((self.target / "JOBX F01_.DRL").read_bytes(), _DRL)
        output, = (entry for entry in self.genesis.calls.com.call_args_list if entry.args[0] == "ncd_ncf_export")
        staging = Path(output.kwargs["dir"])
        self.assertEqual(staging.parent, self.target.parent)
        self.assertNotEqual(staging, self.target)
        self.assertFalse(staging.exists())
        calls = self.genesis.calls.mock_calls
        self.assertEqual(calls[0], call.vof())
        self.assertEqual(calls[3:5], [
            call.do_info("-t step -e JobX/pnl -d SR", units="mm"),
            call.do_info("-t step -e JobX/pnl -d ATTR", units="mm"),
        ])
        matrix_read = call.do_info("-t matrix -e JobX/matrix -d ROW -p name+context+layer_type+side", units="mm")
        expected = [
            call.com("open_entity", name="pnl", type="step", iconic="no", job="JobX"),
            call.aux("set_group", group="0"), call.get_active_context(live=True), call.com("get_units"),
            call.com("get_work_layer"), call.do_info("-t step -e JobX/pnl -d PROF_LIMITS", units="mm"), matrix_read,
            call.get_active_context(live=True),
            call.com("display_layer", number=1, name="f01", display="yes"),
            call.get_active_context(live=True), call.com("work_layer", name="f01"),
            call.get_active_context(live=True),
            call.com("create_layer", ins_layer="", layer="f01_", context="misc", polarity="positive", type="signal"),
            call.get_active_context(live=True),
            call.com("matrix_layer_type", layer="f01_", type="drill", matrix="matrix", job="JobX"),
            call.get_active_context(live=True),
            call.com("flatten_layer", target_layer="f01_", source_layer="f01"),
            call.get_active_context(live=True), call.com("display_layer", number=1, name="f01_", display="yes"),
            call.get_active_context(live=True), call.com("work_layer", name="f01_"),
            call.do_info_text("-t layer -e JobX/pnl/f01_ -d FEATURES", units="mm"),
            call.do_info_text("-t layer -e JobX/pnl/f01_ -d FEATURES", units="inch"),
            call.get_active_context(live=True),
            call.com("ncset_cur", ncset="", layer="f01_", step="pnl", job="JobX"),
            call.get_active_context(live=True),
            call.com("ncset_cur", ncset="f01_", layer="f01_", step="pnl", job="JobX"),
            call.com("ncd_get_current"),
            call.get_active_context(live=True), call.com("ncd_set_machine", thickness=0, machine="lt_excellon"),
            call.get_active_context(live=True), call.com("ncset_units", units="mm"),
            call.get_active_context(live=True), call.com("ncd_auto_all", create_drill="no"),
            call.get_active_context(live=True),
            call.com("ncd_register", xscale="1.0000", yorigin=0, yoff=0, yscale_o=0, xorigin=0, xoff=0,
                     yscale="1.0000", version=1, mirror="no", angle=0, xscale_o=0),
            call.get_active_context(live=True), call.com("ncd_cre_drill"),
            call.get_active_context(live=True),
            call.com("ncd_ncf_export", stage=1, name="JOBX F01_.DRL", dir=staging.as_posix(), split=1),
            call.com("ncd_get_current"),
            call.get_active_context(live=True),
            call.com("ncd_tools_table", stage=1, split=1, path=(staging / "xytd_nc_0.txt").as_posix()),
            call.com("ncd_get_current"),
            call.get_active_context(live=True), call.com("display_layer", number=1, name="f01", display="yes"),
            call.get_active_context(live=True), call.com("work_layer", name="f01"), call.com("get_work_layer"),
            call.get_active_context(live=True), call.com("delete_layer", layer="f01_"), matrix_read, call.von(),
        ]
        # 前面是删除重孔前置（edit/pnl 各一遍，只动勾选的 f01），导出段必须完整落在尾部
        self.assertEqual(self.genesis.calls.mock_calls[-len(expected):], expected)
        self.assertEqual(result.message.splitlines()[1:], [
            "edit：f01 已执行删除重孔", "pnl：f01 已执行删除重孔", "清孔结果　pnl 毫米展开孔位和记录数未变",
        ])

    def test_syncs_rotated_step_before_opening_panel_and_flattening_drill_layer(self):
        self.genesis.steps.add("edit_rot10")
        self.genesis.sr_steps["pnl"] = ("edit_rot10",)
        self.genesis.rotated_steps["edit_rot10"] = "edit"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "edit", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("update_dependent_step", "JobX", "edit_rot10"),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])
        commands = self.genesis.calls.com.call_args_list
        sync = call("update_dependent_step", job="JobX", step="edit_rot10")
        self.assertEqual(commands.count(sync), 1)
        idx = commands.index(sync)
        self.assertEqual(commands[idx + 1], call("open_entity", name="pnl", type="step", iconic="no", job="JobX"))
        self.assertLess(idx, commands.index(call("flatten_layer", target_layer="f01_", source_layer="f01")))

    def test_dedup_follows_related_writable_source_once_before_dependent_sync(self):
        for children, rotated, flipped, sync in (
            (("pcs-2",), {}, {}, ()),
            (("rotated",), {"rotated": "pcs-2"}, {}, ("rotated",)),
            (("edit-90",), {"edit-90": "pcs-2"}, {}, ("edit-90",)),
            (("flipped",), {}, {"flipped": "pcs-2"}, ("flipped",)),
            (("outer",), {"inner": "pcs-2"}, {"outer": "inner"}, ("inner", "outer")),
            (("left", "right"), {"left": "pcs-2"}, {"right": "pcs-2"}, ("left", "right")),
        ):
            with self.subTest(children=children):
                self.genesis.calls.reset_mock()
                self.genesis.steps = {"pnl", "edit", "pcs-2", *rotated, *flipped}
                self.genesis.sr_steps["pnl"] = children
                self.genesis.rotated_steps = rotated
                self.genesis.flipped_steps = flipped
                result = self.service.run(replace(self.request, output_dir=str(self.target / children[0])))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.genesis.drill_events(), [
                    ("chklist_run", "JobX", "pcs-2", ("f01",)),
                    ("chklist_run", "JobX", "pnl", ("f01",)),
                    *(("update_dependent_step", "JobX", name) for name in sync),
                    ("flatten_layer", "JobX", "pnl", "f01"),
                ])
                self.assertEqual(self.genesis.layers, {"f01", "f02"})

    def test_dedup_mixed_panel_cleans_all_unique_related_sources_in_sr_order(self):
        self.genesis.steps = {"pnl", "edit", "pcs", "pcs-2", "left", "right"}
        self.genesis.sr_steps["pnl"] = ("left", "edit", "right", "pcs-2")
        self.genesis.rotated_steps["left"] = "pcs-2"
        self.genesis.flipped_steps["right"] = "pcs-2"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "pcs-2", ("f01",)),
            ("chklist_run", "JobX", "edit", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("update_dependent_step", "JobX", "left"),
            ("update_dependent_step", "JobX", "right"),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])

    def test_dedup_dependent_export_follows_source_panel_sr_and_syncs_inner_first(self):
        self.genesis.steps = {"pnl-90", "pnl", "edit", "rotated", "pcs-2"}
        self.genesis.sr_steps["pnl"] = ("rotated",)
        self.genesis.rotated_steps = {"pnl-90": "pnl", "rotated": "pcs-2"}
        result = self.service.run(replace(self.request, step="pnl-90"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "pcs-2", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("update_dependent_step", "JobX", "rotated"),
            ("update_dependent_step", "JobX", "pnl-90"),
            ("flatten_layer", "JobX", "pnl-90", "f01"),
        ])
