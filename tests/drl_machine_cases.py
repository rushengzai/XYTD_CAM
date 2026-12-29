"""Drl machine cases."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import call, patch
if __package__:
    from .fakes import FakeTransport, PanelFake, isolate_step_naming
else:
    from fakes import FakeTransport, PanelFake, isolate_step_naming
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.modules.drl.service import OutputDrlService

if __package__:
    from .drl_export_fake import _DRL, _OLD_DRL
else:
    from drl_export_fake import _DRL, _OLD_DRL


class _DrlMachineCases:
    def test_lost_create_reply_stops_real_client_transport_including_von(self):
        transport = FakeTransport(self.genesis.layers)
        transport.opened = ("JobX", "pnl")
        client = GenesisClient(transport)
        send = transport.send_line

        def lose_reply(line):
            send(line)
            if line.startswith("@%#%@COM create_layer,"):
                transport.layers.add("f01_")
                transport.replies.clear()

        with patch.object(client, "do_info", self.genesis.do_info), \
                patch.object(client, "do_info_text", self.genesis.do_info_text), \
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

        def busy_file(job, **kwargs):
            if call("delete_layer", layer="f01_") in self.genesis.calls.com.call_args_list:
                raise PermissionError("info file busy")
            return read(job, **kwargs)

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
        self.assertIn("pnl：f01 已执行删除重孔", result.message)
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
        # 两个独立原径在三位毫米成品中均显示 0.254，由同次报告区分刀号。
        self.genesis.features = ("#P 50.8 25.4 r254 P 0 0 N ;.drill_first_last=last\n"
                                 "#L -25.400254 50.8 76.200254 101.6 r254 P 0\n"
                                 "#P 25.4 -25.4 r254.1 P 0 0 N ;.drill_first_last=last\n"
                                 "#P 12.7 0 r254 P 0 0 N\n")
        self.genesis.table = """set ncrepTOOL=(1 1 2)
set ncrepSIZE=(254 254 254.1)
set ncrepHITS=(2 1 1)
set ncrepSHAPE=(hole slot hole)
set ncrepTYPE=(Plate Plate Plate)
set ncrepFINISH_SIZE=(-1 -1 -1)
set ncrepSTEP=(.overlay .overlay .overlay)
"""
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
