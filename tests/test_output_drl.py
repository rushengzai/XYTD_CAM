from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call, patch

if __package__:
    from .fakes import FakeTransport, PanelFake, isolate_step_naming
else:
    from fakes import FakeTransport, PanelFake, isolate_step_naming
from xytd_cam.core.drl_preflight import PROTOTYPE_MACHINE
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.core.step_naming import PRESET_CUSTOM, StepNamingConfig
from xytd_cam.modules.output_drl import OutputDrlService, build_drill_filename, default_job_drill_dir
from xytd_cam.ui.contracts import DeleteDupHoleRequest, LayerMeta, OutputDrlRequest


_DRL = (b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.201\r\n"
        b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n"
        b"T01\nX0.000Y1.000\nX1.000Y2.000G85X3.000Y2.000\nM30\r\n")
_OLD_DRL = _DRL.replace(b"X0.000", b"X4.000")


class FakeGenesis(PanelFake):
    def __init__(self):
        self.layers = {"f01", "f02"}
        self.steps = {"pnl", "edit"}
        self.rotated_steps = {}
        self.units = "inch"
        self.work_layer = ""
        self.calls = Mock()
        self.failure = ""

    def do_info(self, args, units="mm"):
        self.calls.do_info(args, units=units)
        _, _, _, entity, _, field = args.split()[:6]
        if field == "STEPS_LIST":
            return {"gSTEPS_LIST": sorted(self.steps)}
        if field == "ROW":
            return {"gROWname": sorted(self.layers), "gROWcontext": ["board", "misc"],
                    "gROWlayer_type": ["drill"] * len(self.layers), "gROWside": ["none"]}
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
        if command == "get_work_layer":
            return "0", self.work_layer
        if command == "open_entity":
            return "0", " 0 "
        if command == "units":
            self.units = params["type"]
        elif command == "work_layer":
            self.work_layer = params["name"]
        elif command == "create_layer":
            self.layers.add(params["layer"])
        elif command == "delete_layer":
            self.layers.remove(params["layer"])
        elif command == "ncd_ncf_export":
            path = Path(params["dir"])
            (path / params["name"]).write_bytes(_DRL)
            (path / "output.log").touch()
        return "0", ""


class OutputDrlTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name).resolve() / "output"
        self.step_naming_env = isolate_step_naming(self, self.target.parent)
        self.root = self.target.parent / "genesis"
        env = patch.dict(os.environ, {"GENESIS_DIR": str(self.root), "TEMP": str(self.target.parent)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("sys/hooks/ncd/config/machines/lt_excellon", "sys/hooks/ncd/set_table",
                     "sys/hooks/ncd/out_file", "AutoCAM.LT/ncd_set_table.LT.exe", "AutoCAM.LT/ncd_out_file.LT.exe"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        self.genesis = FakeGenesis()
        self.service = OutputDrlService(self.genesis)
        self.request = OutputDrlRequest("JobX", "pnl", str(self.target), ("f01",))

    def _delivery_cases(self):
        for auto_sort in (False, True):
            for name in ("ascii", "中文 空格"):
                target = self.target / ("sorted" if auto_sort else "selected") / name
                folder = target / "A0" / "DRL" / "一比一" if auto_sort else target
                folder.mkdir(parents=True, exist_ok=True)
                previous = folder / "JOBX F01_.DRL"
                previous.write_bytes(_OLD_DRL)
                self.genesis.calls.reset_mock()
                yield replace(self.request, layers=("f01", "f02"), auto_sort=auto_sort, output_dir=str(target)), previous

    def _assert_no_delivery(self, result, request, previous):
        self.assertFalse(result.ok, result.message)
        self.assertEqual((result.exported_files, result.sorted_paths), ((), ()))
        self.assertEqual(previous.read_bytes(), _OLD_DRL)
        self.assertEqual([p for p in Path(request.output_dir).rglob("*") if p.is_file()], [previous])
        self.assertEqual(self.genesis.layers.intersection({"f01_", "f02_"}), set())
        for item in self.genesis.calls.com.call_args_list:
            if item.args[0] == "ncd_ncf_export":
                self.assertFalse(Path(item.kwargs["dir"]).exists())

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
            call.aux("set_group", group="0"), call.com("get_units"),
            call.com("get_work_layer"), matrix_read,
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
            call.com("ncd_ncf_export", stage=1, name="JOBX F01_.DRL", dir=staging.as_posix(), split=1),
            call.com("display_layer", number=1, name="f01", display="yes"), call.com("work_layer", name="f01"),
            call.com("get_work_layer"), call.com("delete_layer", layer="f01_"), matrix_read, call.von(),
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

    def test_multilayer_scale_mirror_angle_and_snapshot(self):
        self.genesis.units = "mm"
        self.target.mkdir()
        (self.target / "unchanged.drl").touch()
        request = replace(self.request, layers=("f01", "f02"), x_scale=1.0001, y_scale=1.0003, angle=270, mirror=True)
        result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.exported_files, ("JOBX F01 X+1.0Y+3.0.DRL", "JOBX F02 X+1.0Y+3.0.DRL"))
        commands = self.genesis.calls.com.call_args_list
        regs = [item.kwargs for item in commands if item.args[0] == "ncd_register"]
        self.assertEqual([(p["xscale"], p["yscale"], p["mirror"], p["angle"]) for p in regs],
                         [("1.0001", "1.0003", "yes", 270)] * 2)
        self.assertEqual([item.kwargs["layer"] for item in commands if item.args[0] == "delete_layer"],
                         ["f01_", "f02_"])
        self.assertEqual([item for item in commands if item.args[0] == "units"],
                         [call("units", type="inch"), call("units", type="mm")])
        self.assertEqual(self.genesis.layers, {"f01", "f02"})
        self.assertEqual(self.genesis.units, "mm")

    def test_five_digit_scale_reaches_nc_command_and_sorted_delivery(self):
        transport = FakeTransport(self.genesis.layers)
        client = GenesisClient(transport)
        send = transport.send_line

        def emit_drl(line):
            send(line)
            if line.startswith("@%#%@COM ncd_ncf_export,"):
                params = dict(pair.split("=", 1) for pair in line.split(",")[1:])
                (Path(params["dir"]) / params["name"]).write_bytes(_DRL)

        job = "2S42931A0-S"
        request = replace(self.request, job=job, x_scale=1.00001, y_scale=1.0003, auto_sort=True)
        with patch.object(client, "do_info", self.genesis.do_info), \
                patch.object(transport, "send_line", side_effect=emit_drl):
            result = OutputDrlService(client).run(request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("COM ncd_register,xscale=1.00001,yorigin=0,yoff=0,yscale_o=0,xorigin=0,xoff=0,"
                      "yscale=1.0003,version=1,mirror=no,angle=0,xscale_o=0", transport.commands)
        filename = "2S42931A0-S F01 X+0.1Y+3.0.DRL"
        self.assertEqual(result.exported_files, (filename,))
        path = self.target / "A0" / "DRL" / filename
        self.assertEqual(result.sorted_paths, (path.as_posix(),))
        self.assertEqual(path.read_bytes(), _DRL)

    def test_drill_suffix_uses_registered_scale_on_both_axes(self):
        # 程序调用可多于五位。0.998085 直接换算万分比会得到 -19.1，与 NC 注册值不符。
        for x_scale, nc_scale, suffix in ((0.998085, "0.99808", "X-19.2"), (0.00001, "0.00001", "X-9999.9")):
            with self.subTest(x_scale=x_scale):
                self.genesis.calls.com.reset_mock()
                result = self.service.run(replace(self.request, x_scale=x_scale, y_scale=0.99999))
                self.assertTrue(result.ok, result.message)
                register, = (item.kwargs for item in self.genesis.calls.com.call_args_list
                             if item.args[0] == "ncd_register")
                self.assertEqual((register["xscale"], register["yscale"]), (nc_scale, "0.99999"))
                self.assertEqual(result.exported_files, (f"JOBX F01 {suffix}Y-0.1.DRL",))

    def test_preexisting_user_layers_on_second_target_block_whole_batch(self):
        for name in ("f02_", "F02_", "F02+++"):
            with self.subTest(name=name):
                self.genesis.layers = {"f01", "f02", name}
                result = self.service.run(replace(self.request, layers=("f01", "f02")))
                self.assertFalse(result.ok, result.message)
                self.assertIn(name.lower(), result.message.lower())
                self.genesis.calls.com.assert_not_called()
                self.assertEqual(self.genesis.layers, {"f01", "f02", name})
                self.assertFalse(self.target.exists())

    def test_missing_lt_executable_stops_before_dedup(self):
        (self.root / "AutoCAM.LT/ncd_out_file.LT.exe").unlink()
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("lt_excellon", result.message)
        self.assertIn("ncd_out_file.LT.exe", result.message)
        self.genesis.calls.com.assert_not_called()
        self.assertFalse(self.target.exists())

    def test_offline_machine_name_stops_before_any_genesis_call(self):
        (self.root / "sys/hooks/ncd/config/machines" / PROTOTYPE_MACHINE).write_bytes(b"fixture")
        self.target.mkdir()
        previous = self.target / "JOBX F01_.DRL"
        previous.write_bytes(_OLD_DRL)
        request = replace(self.request, machine=PROTOTYPE_MACHINE)
        result = self.service.run(request)
        self.assertIn("离线原型", result.message)
        self.assertEqual(self.genesis.calls.mock_calls, [])
        self._assert_no_delivery(result, request, previous)

    def test_isolated_deployment_checks_selection_before_dedup_and_digest_before_delivery(self):
        manifest = self.target.parent / "trusted.json"
        service = OutputDrlService(self.genesis, "jobx", "pnl", deployment=manifest)
        req = replace(self.request, machine=PROTOTYPE_MACHINE, job="jobx", x_scale=1.00001, y_scale=1.0003)
        ref = {"options": {"xscale": "1.00001", "yscale": "1.0003", "mirror": "no", "angle": "0"},
               "drl_sha256": hashlib.sha256(_OLD_DRL).hexdigest()}
        self.target.mkdir()
        previous = self.target / "JOBX F01 X+0.1Y+3.0.DRL"
        previous.write_bytes(_OLD_DRL)
        with patch("xytd_cam.modules.output_drl.check_drl_dependencies",
                   return_value={"jobx": {"ref": ref}}) as check:
            for change in (dict(job="other"), dict(step="edit"), dict(layers=("f01", "f02")),
                           dict(x_scale=1.0), dict(x_scale=1.000011), dict(y_scale=1.0),
                           dict(mirror=True), dict(angle=90)):
                with self.subTest(**change):
                    result = service.run(replace(req, **change))
                    self.assertIn("专用机台", result.message)
                    self.assertEqual(self.genesis.calls.mock_calls, [])
                    self._assert_no_delivery(result, req, previous)
            result = service.run(req)
            check.assert_called_with(PROTOTYPE_MACHINE, deployment=manifest)
            self.assertIn("基准摘要不符", result.message)
            self._assert_no_delivery(result, req, previous)
            ref["drl_sha256"] = hashlib.sha256(_DRL).hexdigest()
            result = service.run(req)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(previous.read_bytes(), _DRL)
            self.assertIn(call.com("ncd_set_machine", thickness=0, machine=PROTOTYPE_MACHINE),
                          self.genesis.calls.mock_calls)

    def test_isolated_service_cannot_fall_back_to_lt_or_use_missing_manifest(self):
        service = OutputDrlService(self.genesis, "JobX", "pnl", deployment=self.target.parent / "trusted.json")
        for machine in ("lt_excellon", PROTOTYPE_MACHINE, PROTOTYPE_MACHINE.upper()):
            result = service.run(replace(self.request, machine=machine))
            self.assertFalse(result.ok)
            self.assertEqual(self.genesis.calls.mock_calls, [])
            self.assertFalse(self.target.exists())

    def test_isolated_trial_rejects_mismatched_second_copy_before_publishing_first(self):
        service = OutputDrlService(self.genesis, "JobX", "pnl", deployment=self.target.parent / "trusted.json")
        request = replace(self.request, machine=PROTOTYPE_MACHINE, layers=("f01", "f02"))
        ref = {"options": {"xscale": "1.0000", "yscale": "1.0000", "mirror": "no", "angle": "0"},
               "drl_sha256": hashlib.sha256(_DRL).hexdigest()}
        baseline = {"JobX": {"ref": ref, "trial_layers": ["f01", "f02"]}}
        self.target.mkdir()
        previous = self.target / "JOBX F01_.DRL"
        previous.write_bytes(_OLD_DRL)
        send = self.genesis.com

        def change_second(command, **params):
            answer = send(command, **params)
            if command == "ncd_ncf_export" and params["name"] == "JOBX F02_.DRL":
                (Path(params["dir"]) / params["name"]).write_bytes(_OLD_DRL)
            return answer

        with patch("xytd_cam.modules.output_drl.check_drl_dependencies", return_value=baseline):
            with patch.object(self.genesis, "com", side_effect=change_second):
                rejected = service.run(request)
            self.assertIn("基准摘要不符", rejected.message)
            self._assert_no_delivery(rejected, request, previous)
            result = service.run(request)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(previous.read_bytes(), _DRL)
            self.assertEqual((self.target / "JOBX F02_.DRL").read_bytes(), _DRL)

    def test_ambiguous_retry_source_cannot_create_a_second_underscore(self):
        self.genesis.layers.add("f01_")
        result = self.service.run(replace(self.request, layers=("f01_",)))
        self.assertFalse(result.ok)
        self.assertIn("f01_", result.message)
        self.genesis.calls.com.assert_not_called()
        self.assertEqual(self.genesis.layers, {"f01", "f02", "f01_"})
        self.genesis.layers.remove("f01")
        result = self.service.run(replace(self.request, layers=("f01_",)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.layers, {"f02", "f01_"})

    def test_unusable_output_or_staging_blocks_before_dedup(self):
        blocked = self.target.parent / "blocked"
        blocked.write_bytes(b"old data")
        for target, auto_sort in ((blocked / "out", False), (self.target, True), (self.target, False)):
            with self.subTest(target=target), patch.dict(os.environ, {"TEMP": str(blocked)}):
                result = self.service.run(replace(self.request, output_dir=str(target), auto_sort=auto_sort))
                self.assertFalse(result.ok)
                self.genesis.calls.com.assert_not_called()
                self.assertEqual(blocked.read_bytes(), b"old data")
                self.assertFalse(self.target.exists())

    def test_related_tree_is_resolved_once_and_read_failure_stops_before_dedup(self):
        with patch.object(self.genesis, "list_related_steps", side_effect=RuntimeError("SR 19")) as read:
            result = self.service.run(self.request)
            self.assertFalse(result.ok)
            self.assertIn("SR 19", result.message)
            self.genesis.calls.com.assert_not_called()
            read.assert_called_once_with("JobX", "pnl")
        self.genesis.steps.add("pcs-2")
        with patch.object(self.genesis, "list_related_steps", return_value=("pnl", "pcs-2")) as read:
            result = self.service.run(self.request)
            self.assertTrue(result.ok, result.message)
            read.assert_called_once_with("JobX", "pnl")
            self.assertIn("pcs-2：f01 已删除重孔", result.message)
            self.assertNotIn("edit：", result.message)

    def test_newly_occupied_temp_is_never_claimed_or_deleted(self):
        def concurrent_change(*args, **kwargs):
            self.genesis.layers.add("f01_")

        with patch.object(self.genesis, "sync_dependent_steps", side_effect=concurrent_change):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("f01_", result.message)
        self.assertIn("f01_", self.genesis.layers)
        self.assertFalse({"create_layer", "delete_layer"}.intersection(
            entry.args[0] for entry in self.genesis.calls.com.call_args_list))

    def test_create_rejection_does_not_authorize_deletion(self):
        self.genesis.failure = "create_layer"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "create_layer.*19")
        self.assertNotIn("delete_layer", [entry.args[0] for entry in self.genesis.calls.com.call_args_list])

    def test_lost_create_reply_stops_real_client_transport_including_von(self):
        transport = FakeTransport(self.genesis.layers)
        client = GenesisClient(transport)
        send = transport.send_line

        def lose_reply(line):
            send(line)
            if line.startswith("@%#%@COM create_layer,"):
                transport.layers.add("f01_")
                transport.replies.clear()

        with patch.object(client, "do_info", self.genesis.do_info), \
                patch.object(transport, "send_line", side_effect=lose_reply):
            result = OutputDrlService(client).run(self.request)
        self.assertFalse(result.ok)
        self.assertTrue(client.communication_failed)
        self.assertRegex(result.message, "create_layer.*通信失败")
        for detail in ("f01_", "可能残留", "工作层", "mm", "VON"):
            self.assertIn(detail, result.message)
        self.assertIn("f01_", transport.layers)
        self.assertEqual(transport.commands.count("VOF "), 1)
        self.assertNotIn("VON ", transport.commands)
        self.assertTrue(transport.commands[-1].startswith("COM create_layer,"))

    def test_staged_von_failure_stops_delivery(self):
        def fail_final_restore():
            if not self.genesis._command_scope_active:
                raise OSError(22, "broken")

        with patch.object(self.genesis, "von", side_effect=fail_final_restore):
            result = self.service.run(replace(self.request, auto_sort=True))
        self.assertFalse(result.ok)
        self.assertIn("VON", result.message)
        self.assertFalse(self.target.exists())
        self.assertEqual(result.sorted_paths, ())
        self.assertEqual(list(self.target.parent.glob("xytd_export_*")), [])

        for request, previous in self._delivery_cases():
            with self.subTest(target=request.output_dir), patch.object(self.genesis, "von", side_effect=fail_final_restore):
                result = self.service.run(request)
                self.assertIn("VON", result.message)
                self.assertEqual([item.kwargs["name"] for item in self.genesis.calls.com.call_args_list
                                  if item.args[0] == "ncd_ncf_export"], ["JOBX F01_.DRL", "JOBX F02_.DRL"])
                self._assert_no_delivery(result, request, previous)

    def test_silent_delete_failure_blocks_next_layer_and_delivery(self):
        com = self.genesis.com

        def keep_layer(command, **params):
            return ("0", "") if command == "delete_layer" else com(command, **params)

        with patch.object(self.genesis, "com", side_effect=keep_layer):
            result = self.service.run(replace(self.request, auto_sort=True, layers=("f01", "f02")))
        self.assertFalse(result.ok)
        self.assertIn("仍存在 f01_", result.message)
        self.assertFalse(self.target.exists())
        self.assertEqual([item.kwargs["layer"] for item in self.genesis.calls.com.call_args_list
                          if item.args[0] == "create_layer"], ["f01_"])

    def test_local_info_read_error_during_cleanup_still_restores_mm(self):
        self.genesis.units = "mm"
        read = self.genesis.list_layers

        def busy_file(job):
            if call("delete_layer", layer="f01_") in self.genesis.calls.com.call_args_list:
                raise PermissionError("info file busy")
            return read(job)

        for request, previous in self._delivery_cases():
            with self.subTest(target=request.output_dir), patch.object(self.genesis, "list_layers", side_effect=busy_file):
                result = self.service.run(request)
                self.assertIn("info file busy", result.message)
                self.assertEqual(self.genesis.units, "mm")
                self.assertNotIn("通信中断", result.message)
                self._assert_no_delivery(result, request, previous)

    def test_machine_failure_keeps_original_command_and_restores_editor(self):
        self.genesis.units = "mm"
        self.genesis.work_layer = "f02"
        com = self.genesis.com

        def reject(command, **params):
            if command == "ncd_set_machine":
                self.assertTrue(self.genesis._command_scope_active)
                return "402003", "File does not exist"
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=reject):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "ncd_set_machine.*402003.*File does not exist")
        self.assertIn("lt_excellon", result.message)
        self.assertIn("pnl：f01 已删除重孔", result.message)
        self.assertIn("未回滚", result.message)
        self.assertEqual(self.genesis.layers, {"f01", "f02"})
        self.assertEqual((self.genesis.work_layer, self.genesis.units), ("f02", "mm"))
        self.assertFalse(self.genesis._command_scope_active)

    def test_pipe_failure_on_cleanup_keeps_machine_error_and_names_pending_state(self):
        self.genesis.units = "mm"
        self.genesis.work_layer = "f02"
        com = self.genesis.com
        rejected = False
        cleanup = []

        def disconnect(command, **params):
            nonlocal rejected
            if command == "ncd_set_machine":
                rejected = True
                return "402003", "File does not exist"
            if rejected:
                cleanup.append(command)
                raise GenesisCommunicationError("display_layer 通信失败 [Errno 22]")
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=disconnect):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(cleanup, ["display_layer"])
        self.assertRegex(result.message.splitlines()[0], "ncd_set_machine.*402003.*File does not exist")
        for detail in ("lt_excellon", "Errno 22", "工作层", "f02", "mm", "f01_", "残留"):
            self.assertIn(detail, result.message)
        self.assertEqual((self.genesis.units, self.genesis.work_layer), ("inch", "f01_"))
        self.assertIn("f01_", self.genesis.layers)

    def test_second_layer_failure_skips_third_and_protects_old_output(self):
        self.genesis.layers.add("f03")
        self.genesis.units = "mm"
        self.genesis.work_layer = "f03"
        com = self.genesis.com

        def reject_second(command, **params):
            if command == "ncd_auto_all" and self.genesis.work_layer == "f02_":
                return "72", "tool assignment"
            return com(command, **params)

        for request, previous in self._delivery_cases():
            with self.subTest(target=request.output_dir), patch.object(self.genesis, "com", side_effect=reject_second):
                result = self.service.run(replace(request, layers=("f01", "f02", "f03")))
                self.assertRegex(result.message, "ncd_auto_all.*72.*tool assignment")
                self.assertIn("f02", result.message.splitlines()[0])
                self.assertIn("未回滚", result.message)
                self.assertEqual([entry.kwargs["name"] for entry in self.genesis.calls.com.call_args_list
                                  if entry.args[0] == "ncd_ncf_export"], [previous.name])
                for command in ("create_layer", "delete_layer"):
                    self.assertEqual([entry.kwargs["layer"] for entry in self.genesis.calls.com.call_args_list
                                      if entry.args[0] == command], ["f01_", "f02_"])
                self.assertEqual(self.genesis.layers, {"f01", "f02", "f03"})
                self.assertEqual((self.genesis.units, self.genesis.work_layer), ("mm", "f03"))
                self._assert_no_delivery(result, request, previous)

    def test_missing_extra_misnamed_or_invalid_second_drl_rejects_the_batch(self):
        com = self.genesis.com
        name = "JOBX F02_.DRL"
        stale = self.target.parent / "xytd_export_old" / name
        stale.parent.mkdir()
        stale.write_bytes(_DRL)

        def damage_second(command, **params):
            reply = com(command, **params)
            if command == "ncd_ncf_export" and params["name"] == name:
                damage(Path(params["dir"]) / name)
            return reply

        for case, damage, details in (
            ("missing", lambda p: p.unlink(), (name,)),
            ("extra", lambda p: p.with_name("extra.drl").write_bytes(_DRL), ("extra.drl",)),
            ("side program", lambda p: p.with_name("extra.nc").write_bytes(_DRL), ("extra.nc",)),
            ("directory", lambda p: p.with_name("other.DRL").mkdir(), ("other.DRL",)),
            ("unexpected", lambda p: p.rename(p.with_name("wrong.DRL")), (name, "wrong.DRL")),
            ("empty", lambda p: p.write_bytes(b""), (name + ":1", "M48")),
            ("truncated", lambda p: p.write_bytes(_DRL[:-5]), (name + ":13", "T01", "M30")),
            ("bad tool", lambda p: p.write_bytes(_DRL.replace(b"T01\n", b"T99\n")), (name + ":10", "T99", "未定义")),
            ("invalid", lambda p: p.write_bytes(b"M48\nM30\n"), (name + ":2", "METRIC,LZ")),
        ):
            for request, previous in self._delivery_cases():
                with self.subTest(case=case, target=request.output_dir), patch.object(
                        self.genesis, "com", side_effect=damage_second):
                    result = self.service.run(request)
                    self._assert_no_delivery(result, request, previous)
                    for detail in details:
                        self.assertIn(detail, result.message)
                    self.assertEqual(stale.read_bytes(), _DRL)

    def test_custom_machine_must_also_produce_supported_drl(self):
        (self.root / "sys/hooks/ncd/config/machines/custom").write_bytes(b"fixture")
        request = replace(self.request, machine="custom")
        com = self.genesis.com

        def unsupported(command, **params):
            reply = com(command, **params)
            if command == "ncd_ncf_export":
                (Path(params["dir"]) / params["name"]).write_bytes(_DRL.replace(b"METRIC,LZ", b"INCH,LZ"))
            return reply

        with patch.object(self.genesis, "com", side_effect=unsupported):
            result = self.service.run(request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "custom.*JOBX F01_.DRL:2.*INCH,LZ")
        self.assertFalse(self.target.exists())
        result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((self.target / "JOBX F01_.DRL").read_bytes(), _DRL)
        self.assertEqual([item.kwargs["machine"] for item in self.genesis.calls.com.call_args_list
                          if item.args[0] == "ncd_set_machine"], ["custom", "custom"])

    def test_synthetic_hook_bytes_pass_through_batch_validation_and_delivery(self):
        from scripts.drl_prototype import sample_drl

        # 独立的模拟安装仅传递原型字节，不把离线机台接入正式服务。
        root = self.target.parent / "fixture_genesis"
        machine = root / "sys/hooks/ncd/config/machines/fixture_excellon"
        machine.parent.mkdir(parents=True)
        machine.write_bytes(b"fixture")
        request = replace(self.request, machine=machine.name, layers=("f01", "f02"))
        self.genesis.units, self.genesis.work_layer = "mm", "f01"
        self.target.mkdir()
        first, second = self.target / "JOBX F01_.DRL", self.target / "JOBX F02_.DRL"
        first.write_bytes(_OLD_DRL)
        sample = sample_drl()
        payloads = {first.name: sample, second.name: sample[:-5]}
        com = self.genesis.com

        def export_sample(command, **params):
            reply = com(command, **params)
            if command == "ncd_ncf_export":
                (Path(params["dir"]) / params["name"]).write_bytes(payloads[params["name"]])
            return reply

        with patch.dict(os.environ, {"GENESIS_DIR": str(root)}), patch.object(
                self.genesis, "com", side_effect=export_sample):
            result = self.service.run(request)
            self._assert_no_delivery(result, request, first)
            self.assertIn(second.name, result.message)
            self.assertIn("M30", result.message)
            self.assertEqual((self.genesis.units, self.genesis.work_layer), ("mm", "f01"))
            self.assertEqual(self.genesis.calls.mock_calls[-1], call.von())
            payloads[second.name] = sample
            result = self.service.run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.exported_files, (first.name, second.name))
        self.assertEqual((first.read_bytes(), second.read_bytes()), (sample, sample))
        self.assertEqual([item.kwargs["machine"] for item in self.genesis.calls.com.call_args_list
                          if item.args[0] == "ncd_set_machine"], [machine.name] * 4)

    def test_first_layer_cannot_supply_second_layers_file(self):
        com = self.genesis.com

        def prewrite_next(command, **params):
            reply = com(command, **params)
            if command == "ncd_ncf_export" and params["name"] == "JOBX F01_.DRL":
                (Path(params["dir"]) / "JOBX F02_.DRL").write_bytes(_DRL)
            return reply

        with patch.object(self.genesis, "com", side_effect=prewrite_next):
            result = self.service.run(replace(self.request, layers=("f01", "f02")))
        self.assertFalse(result.ok)
        self.assertIn("JOBX F02_.DRL", result.message)
        self.assertFalse(self.target.exists())
        self.assertEqual([entry.kwargs["layer"] for entry in self.genesis.calls.com.call_args_list
                          if entry.args[0] == "create_layer"], ["f01_"])
        self.assertEqual(self.genesis.layers, {"f01", "f02"})

    def test_late_second_file_blocks_export_even_after_drill_creation(self):
        self.genesis.units = "mm"
        self.genesis.work_layer = "f01"
        com = self.genesis.com
        exports = []
        second = "JOBX F02_.DRL"

        def delayed_file(command, **params):
            if command == "ncd_ncf_export":
                exports.append(Path(params["dir"]) / params["name"])
                if params["name"] == second:
                    return "0", ""
            reply = com(command, **params)
            if command == "ncd_cre_drill" and self.genesis.work_layer == "f02_":
                exports[0].with_name(second).write_bytes(_OLD_DRL)
            return reply

        with patch.object(self.genesis, "com", side_effect=delayed_file):
            result = self.service.run(replace(self.request, layers=("f01", "f02")))
        self.assertFalse(result.ok)
        self.assertIn(second, result.message)
        self.assertEqual([path.name for path in exports], ["JOBX F01_.DRL"])
        self.assertFalse(exports[0].parent.exists())
        self.assertFalse(self.target.exists())
        self.assertEqual(self.genesis.layers, {"f01", "f02"})
        self.assertEqual((self.genesis.units, self.genesis.work_layer), ("mm", "f01"))
        self.assertEqual(self.genesis.calls.mock_calls[-1], call.von())

    def test_previous_valid_output_cannot_fill_a_missing_export(self):
        self.target.mkdir()
        previous = self.target / "JOBX F01_.DRL"
        previous.write_bytes(_OLD_DRL)
        com = self.genesis.com

        def report_success_without_writing(command, **params):
            return ("0", "") if command == "ncd_ncf_export" else com(command, **params)

        with patch.object(self.genesis, "com", side_effect=report_success_without_writing):
            result = self.service.run(self.request)
        self.assertIn(previous.name, result.message)
        self._assert_no_delivery(result, self.request, previous)

    def test_rechecks_manifest_and_validated_bytes_after_von(self):
        def late_change():
            if not self.genesis._command_scope_active:
                output = next(item for item in self.genesis.calls.com.call_args_list if item.args[0] == "ncd_ncf_export")
                # 同长度且语法合法的内容也不能取代已校验的文件。
                (Path(output.kwargs["dir"]) / filename).write_bytes(_OLD_DRL)

        for filename in ("JOBX F01_.DRL", "extra.DRL"):
            with self.subTest(filename=filename), patch.object(self.genesis, "von", side_effect=late_change):
                self.genesis.calls.reset_mock()
                result = self.service.run(replace(self.request, layers=("f01", "f02")))
                self.assertFalse(result.ok)
                self.assertIn(filename, result.message)
                self.assertFalse(any(self.target.rglob("*.DRL")))

    def test_second_destination_busy_restores_first_and_reports_delivery_error(self):
        replace_path = Path.replace

        def busy_second(source, target):
            if target == second:
                observed.append(previous.read_bytes())
                raise PermissionError("destination busy")
            return replace_path(source, target)

        for request, previous in self._delivery_cases():
            with self.subTest(target=request.output_dir), patch.object(Path, "replace", busy_second):
                second = previous.with_name("JOBX F02_.DRL")
                second.write_bytes(b"old second")
                observed = []
                result = self.service.run(request)
                self.assertFalse(result.ok)
                self.assertIn(second.name, result.message.splitlines()[0])
                self.assertIn("destination busy", result.message.splitlines()[0])
                self.assertEqual(observed, [_DRL])
                self.assertEqual((result.exported_files, result.sorted_paths), ((), ()))
                self.assertEqual({p: p.read_bytes() for p in previous.parent.iterdir()},
                                 {previous: _OLD_DRL, second: b"old second"})
                self.assertEqual(list(self.target.parent.glob("xytd_export_*")), [])

    def test_target_changed_or_created_during_nc_is_not_overwritten(self):
        com = self.genesis.com
        concurrent = _DRL.replace(b"X0.000", b"X7.000")

        def update_target(command, **params):
            if command == "ncd_ncf_export" and params["name"] == previous.name:
                changed.write_bytes(concurrent)
            return com(command, **params)

        for layer in ("F01", "F02"):
            with self.subTest(layer=layer), patch.object(self.genesis, "com", side_effect=update_target):
                folder = self.target / layer
                folder.mkdir(parents=True)
                previous = folder / "JOBX F01_.DRL"
                previous.write_bytes(_OLD_DRL)
                changed = folder / f"JOBX {layer}_.DRL"
                request = replace(self.request, layers=("f01", "f02"), output_dir=str(folder))
                result = self.service.run(request)
                self.assertFalse(result.ok)
                self.assertIn(changed.as_posix(), result.message.replace("\\", "/"))
                self.assertEqual((result.exported_files, result.sorted_paths), ((), ()))
                self.assertEqual({p: p.read_bytes() for p in folder.iterdir()},
                                 {previous: _OLD_DRL, changed: concurrent})

    def test_unreadable_old_target_stops_before_any_genesis_write(self):
        self.target.mkdir()
        previous = self.target / "JOBX F01_.DRL"
        previous.write_bytes(_OLD_DRL)
        open_path = Path.open

        def deny_read(path, *args, **kwargs):
            if path == previous:
                raise PermissionError("cannot read old file")
            return open_path(path, *args, **kwargs)

        with patch.object(Path, "open", deny_read):
            result = self.service.run(self.request)
        self.assertIn(previous.name, result.message)
        self.assertIn("cannot read old file", result.message)
        self.genesis.calls.com.assert_not_called()
        self._assert_no_delivery(result, self.request, previous)

    def test_backup_cleanup_failure_reports_delivered_batch_and_residual_path(self):
        folder = self.target / "A0" / "DRL" / "一比一"
        folder.mkdir(parents=True)
        names = ("JOBX F01_.DRL", "JOBX F02_.DRL")
        (folder / names[0]).write_bytes(_OLD_DRL)
        unlink_path = Path.unlink

        def keep_backup(path, *args, **kwargs):
            if path.suffix == ".bak":
                raise PermissionError("backup busy")
            return unlink_path(path, *args, **kwargs)

        with patch.object(Path, "unlink", keep_backup):
            result = self.service.run(replace(self.request, layers=("f01", "f02"), auto_sort=True))
        self.assertFalse(result.ok)
        self.assertEqual((result.output_dir, result.exported_files), (folder.as_posix(), names))
        self.assertEqual(result.sorted_paths, tuple((folder / name).as_posix() for name in names))
        backup, = folder.glob("*.bak")
        self.assertIn("已交付", result.message)
        self.assertIn("backup busy", result.message)
        self.assertIn(backup.as_posix(), result.message.replace("\\", "/"))
        self.assertEqual(backup.read_bytes(), _OLD_DRL)
        self.assertEqual([(folder / name).read_bytes() for name in names], [_DRL, _DRL])

    def test_each_batch_uses_fresh_empty_directory_and_publishes_only_after_von(self):
        com = self.genesis.com
        von = self.genesis.von
        batches = set()
        names = ("JOBX F01_.DRL", "JOBX F02_.DRL")

        def record_directory(command, **params):
            if command == "ncd_ncf_export":
                directory = Path(params["dir"])
                if params["name"] == names[0]:
                    self.assertNotIn(directory, batches)
                    self.assertEqual(list(directory.iterdir()), [])
                    batches.add(directory)
                else:
                    self.assertIn(directory, batches)
                    self.assertTrue((directory / names[0]).is_file())
            return com(command, **params)

        def finish():
            if self.genesis._command_scope_active:
                return
            self.assertEqual(previous.read_bytes(), _OLD_DRL)
            self.assertFalse((previous.parent / names[1]).exists())
            von()

        for request, previous in self._delivery_cases():
            with self.subTest(target=request.output_dir), patch.object(self.genesis, "com", side_effect=record_directory), \
                    patch.object(self.genesis, "von", side_effect=finish):
                result = self.service.run(request)
                self.assertTrue(result.ok, result.message)
                self.genesis.calls.von.assert_called_once_with()
                self.assertEqual(result.exported_files, names)
                self.assertEqual({p.name: p.read_bytes() for p in previous.parent.iterdir()}, dict.fromkeys(names, _DRL))
                self.assertFalse(any(directory.exists() for directory in batches))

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
                        replace(self.request, x_scale=float("inf")), replace(self.request, y_scale=0),
                        replace(self.request, y_scale=float("nan")), replace(self.request, y_scale=0.0000049),
                        replace(self.request, layers=("f01", "f01")), replace(self.request, x_scale=0.000001),
                        replace(self.request, job="bad,job"), replace(self.request, machine="lt_excellon\nCOM")):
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
        self.assertEqual(self.genesis.calls.com.call_args_list[-6:], [
            call("display_layer", number=1, name="f01", display="yes"), call("work_layer", name="f01"),
            call("get_work_layer"), call("delete_layer", layer="f01_"), call("units", type="mm"), call("get_units"),
        ])
