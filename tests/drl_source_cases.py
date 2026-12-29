"""Drl source cases."""

from __future__ import annotations

import hashlib
import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import call, patch
if __package__:
    from .fakes import FakeTransport, PanelFake, isolate_step_naming
else:
    from fakes import FakeTransport, PanelFake, isolate_step_naming
from xytd_cam.modules.drl.selection import PROTOTYPE_MACHINE
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.step_naming import PRESET_CUSTOM, StepNamingConfig
from xytd_cam.modules.drl.service import OutputDrlService

if __package__:
    from .drl_export_fake import _DRL, _FEATURES, _OLD_DRL, _TABLE
else:
    from drl_export_fake import _DRL, _FEATURES, _OLD_DRL, _TABLE


class _DrlSourceCases:
    def test_dedup_ignores_stale_sr_of_dependent_export(self):
        self.genesis.steps = {"pnl-90", "pnl", "edit", "pcs-2"}
        self.genesis.sr_steps = {"pnl-90": ("edit",), "pnl": ("pcs-2",)}
        self.genesis.rotated_steps["pnl-90"] = "pnl"
        result = self.service.run(replace(self.request, step="pnl-90"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "pcs-2", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("update_dependent_step", "JobX", "pnl-90"),
            ("flatten_layer", "JobX", "pnl-90", "f01"),
        ])

    def test_dedup_uses_actual_source_and_panel_names_with_custom_aliases(self):
        config = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "edit": ["unit"], "pnl": ["board"]})
        self.genesis.steps = {"UNIT", "Unit-2", "Unit_90", "BOARD", "Board-2"}
        self.genesis.sr_steps = {"Board-2": ("BOARD",), "BOARD": ("Unit_90",)}
        self.genesis.rotated_steps["Unit_90"] = "unit-2"
        with patch("xytd_cam.modules.drl.service.load_step_naming_config", return_value=config):
            result = self.service.run(replace(self.request, step="Board-2"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "Unit-2", ("f01",)),
            ("chklist_run", "JobX", "BOARD", ("f01",)),
            ("chklist_run", "JobX", "Board-2", ("f01",)),
            ("update_dependent_step", "JobX", "Unit_90"),
            ("flatten_layer", "JobX", "Board-2", "f01"),
        ])

    def test_dependent_export_does_not_edit_an_independent_main_panel_or_piece(self):
        self.genesis.steps = {"pnl", "pnl-2", "pnl-90", "edit", "pcs-2"}
        self.genesis.sr_steps["pnl-2"] = ("pcs-2",)
        self.genesis.rotated_steps["pnl-90"] = "pnl-2"
        result = self.service.run(replace(self.request, step="pnl-90"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "pcs-2", ("f01",)),
            ("chklist_run", "JobX", "pnl-2", ("f01",)),
            ("update_dependent_step", "JobX", "pnl-90"),
            ("flatten_layer", "JobX", "pnl-90", "f01"),
        ])

    def test_unconfigured_dependent_source_takes_precedence_over_unrelated_edit(self):
        self.genesis.steps = {"pnl", "edit", "edit-90", "real", "rotate"}
        self.genesis.sr_steps["pnl"] = ("edit-90", "rotate")
        self.genesis.rotated_steps = {"edit-90": "real", "rotate": "real"}
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "real", ("f01",)),
            ("chklist_run", "JobX", "pnl", ("f01",)),
            ("update_dependent_step", "JobX", "edit-90"),
            ("update_dependent_step", "JobX", "rotate"),
            ("flatten_layer", "JobX", "pnl", "f01"),
        ])

    def test_dependent_single_piece_clears_only_its_unconfigured_source(self):
        self.genesis.steps.update(("edit-90", "real"))
        self.genesis.rotated_steps = {"edit-90": "real"}
        result = self.service.run(replace(self.request, step="edit-90"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", "JobX", "real", ("f01",)),
            ("update_dependent_step", "JobX", "edit-90"),
            ("flatten_layer", "JobX", "edit-90", "f01"),
        ])

    def test_multilayer_scale_mirror_angle_and_snapshot(self):
        self.genesis.units = "mm"
        # 先涨缩，再顺时针 270° 并镜像 X，相当于交换涨缩后的两轴。
        self.genesis.features = "#P 1 0 r201 P 0 0 N\n#L 1.9998 .9997 1.9998 2.9991 r201 P 0\n"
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
        transport.opened = ("2S42931A0-S", "pnl")
        client = GenesisClient(transport)
        send = transport.send_line
        self.genesis.features = _FEATURES.replace(" 2 ", " 1.9994 ")

        def emit_drl(line):
            send(line)
            if line == "@%#%@COM ncd_get_current":
                transport.replies[-1] = f"{job} pnl f01_ f01_"
            if line.startswith("@%#%@COM ncd_tools_table,"):
                Path(line.split("path=")[1]).write_text(_TABLE, encoding="ascii")
            if line.startswith("@%#%@COM ncd_ncf_export,"):
                params = dict(pair.split("=", 1) for pair in line.split(",")[1:])
                (Path(params["dir"]) / params["name"]).write_bytes(_DRL)

        job = "2S42931A0-S"
        request = replace(self.request, job=job, x_scale=1.00001, y_scale=1.0003, auto_sort=True)
        with patch.object(client, "do_info", self.genesis.do_info), \
                patch.object(client, "do_info_text", self.genesis.do_info_text), \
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
                self.genesis.features = _FEATURES.replace("1 2 3 2", "100 2 200 2")
                ends = b"X99.808Y2.000G85X199.616" if nc_scale == "0.99808" else b"X0.001Y2.000G85X0.002"
                self.genesis.output = _DRL.replace(b"X1.000Y2.000G85X3.000", ends)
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
        with patch("xytd_cam.modules.drl.service.check_drl_dependencies",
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

        with patch("xytd_cam.modules.drl.service.check_drl_dependencies", return_value=baseline):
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
        self.genesis.steps.add("pcs-2")
        self.genesis.sr_steps["pnl"] = ("pcs-2", "pcs-2")
        read = self.genesis.do_info
        for query in ("-t step -e JobX/pnl -d SR", "-t step -e JobX/pcs-2 -d ATTR"):
            def fail_read(args, units="mm"):
                if args == query:
                    raise RuntimeError(f"{query} 19")
                return read(args, units=units)

            with self.subTest(query=query), patch.object(self.genesis, "do_info", side_effect=fail_read) as info:
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertIn(f"{query} 19", result.message)
                self.genesis.calls.com.assert_not_called()
                self.assertEqual(info.call_args_list.count(call(query, units="mm")), 1)
        self.genesis.calls.reset_mock()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        queries = [item.args[0] for item in self.genesis.calls.do_info.call_args_list
                   if item.args[0].startswith("-t step ")]
        self.assertCountEqual(queries, [f"-t step -e JobX/{step} -d {field}"
                                        for step in ("pnl", "pcs-2") for field in ("SR", "ATTR")]
                              + ["-t step -e JobX/pnl -d PROF_LIMITS"] * 2)
        self.assertIn("pcs-2：f01 已执行删除重孔", result.message)
        self.assertNotIn("edit：", result.message)

    def test_sr_and_mixed_dependency_cycles_stop_before_writing(self):
        self.genesis.steps.add("set")
        self.target.mkdir()
        previous = self.target / "JOBX F01_.DRL"
        for mixed in (False, True):
            with self.subTest(mixed=mixed):
                previous.write_bytes(_OLD_DRL)
                self.genesis.calls.reset_mock()
                self.genesis.sr_steps = {"pnl": ("set",)}
                self.genesis.rotated_steps = {"set": "pnl"} if mixed else {}
                if not mixed:
                    self.genesis.sr_steps["set"] = ("pnl",)
                result = self.service.run(self.request)
                self._assert_no_delivery(result, self.request, previous)
                self.genesis.calls.com.assert_not_called()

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
