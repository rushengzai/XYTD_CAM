from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

if __package__:
    from .fakes import PanelFake, isolate_step_naming
else:
    from fakes import PanelFake, isolate_step_naming
from xytd_cam.core.step_naming import PRESET_CUSTOM, StepNamingConfig
from xytd_cam.modules.output_drl import OutputDrlService, build_drill_filename, default_job_drill_dir
from xytd_cam.ui.contracts import DeleteDupHoleRequest, LayerMeta, OutputDrlRequest


class FakeGenesis(PanelFake):
    def __init__(self):
        self.layers = {"f01", "f02"}
        self.steps = {"pnl", "edit"}
        self.rotated_steps = {}
        self.units = "inch"
        self.calls = Mock()
        self.failure = ""

    def do_info(self, args, units="mm"):
        self.calls.do_info(args, units=units)
        _, _, _, entity, _, field = args.split()[:6]
        if field == "STEPS_LIST":
            return {"gSTEPS_LIST": sorted(self.steps)}
        if field == "ROW":
            return {"gROWname": sorted(self.layers), "gROWcontext": ["board", "misc"],
                    "gROWlayer_type": ["drill", "drill"], "gROWside": ["none"]}
        if field == "SR":
            return {"gSRstep": list(self.rotated_steps) if entity.endswith("/pnl") else []}
        if field == "ATTR":
            return {"gATTRname": ".rotated_of", "gATTRval": self.rotated_steps.get(entity.rsplit("/", 1)[-1], "")}
        raise AssertionError(args)

    def com(self, command, **params):
        self.calls.com(command, **params)
        if command == self.failure:
            return "19", "test error"
        if command == "get_units":
            return "0", self.units
        if command == "open_entity":
            return "0", " 0 "
        if command == "units":
            self.units = params["type"]
        elif command == "create_layer":
            self.layers.add(params["layer"])
        elif command == "delete_layer":
            self.layers.remove(params["layer"])
        elif command == "ncd_ncf_export":
            path = Path(params["dir"])
            (path / params["name"]).write_bytes(b"M48\nM30\n")
            (path / "output.log").touch()
        return "0", ""


class OutputDrlTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name).resolve() / "output"
        self.step_naming_env = isolate_step_naming(self, self.target.parent)
        self.genesis = FakeGenesis()
        self.service = OutputDrlService(self.genesis)
        self.request = OutputDrlRequest("JobX", "pnl", str(self.target), ("f01",))

    def test_staged_drl_routes_by_request_scale_even_without_filename_marker(self):
        job = "2S43556A0"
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
                    self.assertEqual(path.read_bytes(), b"M48\nM30\n")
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
        self.assertEqual(build_drill_filename("2s43456a0", "f01", 1.0001, 1.0003), "2S43456A0 F01_X+1.0Y+3.0.DRL")
        self.assertEqual(build_drill_filename("2s43456a0", "f01", 0.9998, 1), "2S43456A0 F01_X-2.0Y+0.0.DRL")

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
        # STEPS_LIST / ROW 属前置校验段（在删除重孔之前），导出段从从属 Step 同步开始
        expected = [
            call.do_info("-t step -e JobX/pnl -d SR", units="mm"),
            call.do_info("-t step -e JobX/pnl -d ATTR", units="mm"),
            call.com("open_entity", name="pnl", type="step", iconic="no", job="JobX"),
            call.aux("set_group", group="0"), call.com("get_units"),
            call.com("display_layer", number=1, name="f01", display="yes"), call.com("work_layer", name="f01"),
            call.com("create_layer", ins_layer="", layer="f01_", context="misc", polarity="positive", type="signal"),
            call.com("matrix_layer_type", layer="f01_", type="drill", matrix="matrix", job="JobX"),
            call.com("flatten_layer", target_layer="f01_", source_layer="f01"),
            call.com("display_layer", number=1, name="f01_", display="yes"), call.com("work_layer", name="f01_"),
            call.com("ncset_cur", ncset="", layer="f01_", step="pnl", job="JobX"),
            call.com("ncset_cur", ncset="f01_", layer="f01_", step="pnl", job="JobX"),
            call.com("ncd_set_machine", thickness=0, machine="lt_excellon"), call.com("ncset_units", units="mm"),
            call.com("ncd_auto_all", create_drill="no"),
            call.com("ncd_register", xscale="1.0000", yorigin=0, yoff=0, yscale_o=0, xorigin=0, xoff=0,
                     yscale="1.0000", version=1, mirror="no", angle=0, xscale_o=0),
            call.com("ncd_cre_drill"),
            call.com("ncd_ncf_export", stage=1, name="JOBX F01_.DRL", dir=target, split=1),
            call.com("display_layer", number=1, name="f01", display="yes"), call.com("work_layer", name="f01"),
            call.vof(), call.com("delete_layer", layer="f01_"), call.von(),
        ]
        # 前面是删除重孔前置（edit/pnl 各一遍，只动勾选的 f01），导出段必须完整落在尾部
        self.assertEqual(self.genesis.calls.mock_calls[-len(expected):], expected)
        self.assertEqual(result.message.splitlines()[1:], ["edit：f01 已删除重孔", "pnl：f01 已删除重孔"])

    def test_syncs_rotated_step_before_opening_panel_and_flattening_drill_layer(self):
        self.genesis.steps.add("edit_rot10")
        self.genesis.rotated_steps["edit_rot10"] = "edit"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        commands = self.genesis.calls.com.call_args_list
        sync = call("update_dependent_step", job="JobX", step="edit_rot10")
        self.assertEqual(commands.count(sync), 1)
        idx = commands.index(sync)
        self.assertEqual(commands[idx + 1], call("open_entity", name="pnl", type="step", iconic="no", job="JobX"))
        self.assertLess(idx, commands.index(call("flatten_layer", target_layer="f01_", source_layer="f01")))

    def test_multilayer_scale_mirror_angle_stale_temp_and_snapshot(self):
        self.genesis.units = "mm"
        self.genesis.layers.add("f01_")
        self.target.mkdir()
        (self.target / "unchanged.drl").touch()
        request = replace(self.request, layers=("f01", "f02"), x_scale=1.0001, y_scale=1.0003, angle=270, mirror=True)
        result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.exported_files, ("JOBX F01_X+1.0Y+3.0.DRL", "JOBX F02_X+1.0Y+3.0.DRL"))
        commands = self.genesis.calls.com.call_args_list
        regs = [item.kwargs for item in commands if item.args[0] == "ncd_register"]
        self.assertEqual([(p["xscale"], p["yscale"], p["mirror"], p["angle"]) for p in regs],
                         [("1.0001", "1.0003", "yes", 270)] * 2)
        self.assertEqual([item.kwargs["layer"] for item in commands if item.args[0] == "delete_layer"],
                         ["f01_", "f01_", "f02_"])
        self.assertEqual([item for item in commands if item.args[0] == "units"],
                         [call("units", type="inch"), call("units", type="mm")])
        self.assertEqual(self.genesis.layers, {"f01", "f02"})
        self.assertEqual(self.genesis.units, "mm")

    def test_dedup_runs_on_edit_and_pnl_before_export(self):
        self.genesis.steps = {"PNL", "EDIT"}
        result = self.service.run(replace(self.request, step="PNL"))
        self.assertTrue(result.ok, result.message)
        commands = self.genesis.calls.com.call_args_list
        runs = [i for i, item in enumerate(commands) if item.args[0] == "chklist_run"]
        self.assertEqual(len(runs), 2, "edit 与 pnl 各应跑一遍删除重孔")
        opened = [item.kwargs["name"] for item in commands if item.args[0] == "open_entity"]
        self.assertEqual(opened, ["EDIT", "PNL", "PNL"], "删除重孔各打开一次，导出前再打开所选 Step")
        export = next(i for i, item in enumerate(commands) if item.args[0] == "ncd_ncf_export")
        self.assertLess(max(runs), export, "删除重孔必须全部早于钻带导出")
        self.assertEqual(result.message.splitlines()[0], "钻带导出完成")

    def test_dedup_covers_pcs_main_panel_and_selected_export_step_once(self):
        self.genesis.steps = {"pcs", "pnl", "pnl-2", "set"}
        for step, dedup in (("pnl", ["pcs", "pnl"]), ("pnl-2", ["pcs", "pnl", "pnl-2"]),
                            ("set", ["pcs", "pnl", "set"])):
            with self.subTest(step=step):
                self.genesis.calls.com.reset_mock()
                result = self.service.run(replace(self.request, step=step, output_dir=str(self.target / step)))
                self.assertTrue(result.ok, result.message)
                commands = self.genesis.calls.com.call_args_list
                opened = [entry.kwargs["name"] for entry in commands if entry.args[0] == "open_entity"]
                self.assertEqual(opened, dedup + [step])
                self.assertEqual(result.message.splitlines()[1:], [f"{name}：f01 已删除重孔" for name in dedup])

    def test_dedup_prefers_related_single_piece_and_falls_back_on_missing_or_failed_tree(self):
        self.genesis.steps = {"edit", "pcs-2", "pnl"}
        for related, error, expected in (
            (("pnl", "pcs-2"), None, "pcs-2"), (("pnl",), None, "edit"), (None, RuntimeError("SR 失败"), "edit"),
        ):
            with self.subTest(related=related, error=error), patch.object(
                self.genesis, "list_related_steps", return_value=related, side_effect=error,
            ) as list_related:
                notes, failure = self.service._dedup_before_output(
                    "JobX", tuple(sorted(self.genesis.steps)), ("f01",), current_step="pnl",
                )
                list_related.assert_called_once_with("JobX", "pnl")
                self.assertEqual(failure, "")
                self.assertEqual(notes, [f"{expected}：f01 已删除重孔", "pnl：f01 已删除重孔"])

    def test_dedup_preflight_reads_matrix_once_and_delegates_step_opening(self):
        with patch.object(self.genesis, "list_layers", wraps=self.genesis.list_layers) as list_layers, \
                patch.object(self.genesis, "open_step") as open_step, \
                patch("xytd_cam.modules.output_drl.DeleteDupHoleService") as service_type:
            service_type.return_value.run.return_value.ok = True
            _, error = self.service._dedup_before_output("JobX", ("EDIT", "PNL"), ("f01", "gko"))
        self.assertEqual(error, "")
        list_layers.assert_called_once_with("JobX")
        open_step.assert_not_called()
        self.assertEqual(service_type.return_value.run.call_args_list, [
            call(DeleteDupHoleRequest("JobX", "EDIT", ("f01",))),
            call(DeleteDupHoleRequest("JobX", "PNL", ("f01",))),
        ])

    def test_dedup_failure_aborts_export(self):
        self.genesis.failure = "chklist_run"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("删除重孔前置失败", result.message)
        names = [item.args[0] for item in self.genesis.calls.com.call_args_list]
        self.assertEqual(names.count("chklist_run"), 1, "首个 Step 失败即中止，不再跑下一个")
        self.assertNotIn("ncd_ncf_export", names)
        self.assertNotIn("create_layer", names)
        self.assertFalse(self.target.exists())

    def test_dedup_skips_missing_step_and_layerless_step(self):
        self.genesis.steps = {"pnl"}
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("edit：工单无此 Step，跳过删除重孔", result.message)
        names = [item.args[0] for item in self.genesis.calls.com.call_args_list]
        self.assertEqual(names.count("chklist_run"), 1)

    def test_dedup_reports_configured_names_when_both_roles_are_missing(self):
        self.genesis.steps = {"set"}
        config = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "edit": ["unit"], "pnl": ["board"]})
        with patch("xytd_cam.modules.output_drl.load_step_naming_config", return_value=config):
            result = self.service.run(replace(self.request, step="set"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.message.splitlines()[1:], [
            "unit：工单无此 Step，跳过删除重孔",
            "board：工单无此 Step，跳过删除重孔",
            "set：f01 已删除重孔",
        ])

    def test_dedup_only_touches_selected_layers(self):
        """未勾选的钻孔层（f02）不能被删重孔波及。"""
        self.genesis.layers = {"f01", "f02", "f03"}
        result = self.service.run(replace(self.request, layers=("f01",)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.message.splitlines()[1:], ["edit：f01 已删除重孔", "pnl：f01 已删除重孔"])
        marked = [item.kwargs["name"] for item in self.genesis.calls.com.call_args_list
                  if item.args[0] == "affected_layer" and item.kwargs.get("affected") == "yes"]
        self.assertEqual(marked, ["f01", "f01"], "edit 与 pnl 各自只圈 f01 这一层")

    def test_dedup_skipped_when_selected_layer_is_not_drill(self):
        """勾选的层不是钻孔层时，整个 Step 跳过删重孔，但钻带导出照常进行。"""
        self.genesis.layers = {"f01", "gko"}
        original_do_info = self.genesis.do_info

        def row_with_signal(args, units="mm"):
            data = original_do_info(args, units=units)
            if args.split()[5] == "ROW":
                data = dict(data, gROWname=["f01", "gko"], gROWcontext=["board", "misc"],
                            gROWlayer_type=["drill", "document"], gROWside=["none"])
            return data

        self.genesis.do_info = row_with_signal
        self.genesis.calls.do_info.reset_mock()
        result = self.service.run(replace(self.request, layers=("gko",)))
        self.assertTrue(result.ok, result.message)
        names = [item.args[0] for item in self.genesis.calls.com.call_args_list]
        self.assertNotIn("chklist_run", names)
        self.assertIn("ncd_ncf_export", names)
        self.assertIn("所选图层无钻孔层，跳过删除重孔", result.message)
        self.assertEqual(names.count("open_entity"), 1)

    def test_validation_blocks_missing_step_layer_and_conflicting_names(self):
        for request in (replace(self.request, step="no-step"), replace(self.request, layers=("f03",)),
                        replace(self.request, layers=("f01", "F01_")), replace(self.request, angle=45),
                        replace(self.request, machine=" "), replace(self.request, layers=()),
                        replace(self.request, x_scale=float("inf")), replace(self.request, y_scale=0)):
            with self.subTest(request=request):
                self.assertFalse(self.service.run(request).ok)
        self.genesis.calls.com.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_create_drill_failure_still_cleans_temp_and_restores_units(self):
        self.genesis.units = "mm"
        self.genesis.failure = "ncd_cre_drill"
        with self.assertLogs("xytd_cam.modules.output_drl", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "ncd_cre_drill.*19")
        self.assertNotIn("f01_", self.genesis.layers)
        self.assertEqual(self.genesis.units, "mm")
        self.assertEqual(self.genesis.calls.com.call_args_list[-4:], [
            call("display_layer", number=1, name="f01", display="yes"), call("work_layer", name="f01"),
            call("delete_layer", layer="f01_"), call("units", type="mm"),
        ])
