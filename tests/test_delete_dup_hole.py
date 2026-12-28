from __future__ import annotations

import os
import unittest
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.modules.delete_dup_hole import CHECKLIST, DFM_PARAMS, DeleteDupHoleService, drill_layers
from xytd_cam.ui.contracts import DeleteDupHoleRequest, LayerMeta

if __package__:
    from .dup_hole_fake import _DRILL, FakeGenesis, _SIGNAL
else:
    from dup_hole_fake import _DRILL, FakeGenesis, _SIGNAL


class DrillLayerSelectionTests(unittest.TestCase):
    def test_only_drill_type_layers_are_selected(self):
        layers = (
            LayerMeta("1.txt", "board", _DRILL, "none"),
            LayerMeta("gko", "misc", "document", "none"),
            LayerMeta("F01", "board", "DRILL", "none"),
        )
        self.assertEqual(drill_layers(layers), ("1.txt", "F01"))

    def test_context_reads_all_drill_layers_of_active_step(self):
        genesis = FakeGenesis()
        context = DeleteDupHoleService(genesis).load_context()
        self.assertEqual((context.job, context.step), ("JobX", "edit"))
        self.assertEqual(context.steps, ("orig", "edit", "set", "pnl"))
        self.assertEqual(context.layers, ("1.txt", "f01"))
        self.assertTrue(context.ready)
        self.assertEqual(context.error_message, "")

    def test_context_switches_step_on_request(self):
        context = DeleteDupHoleService(FakeGenesis()).load_context("pnl")
        self.assertEqual(context.step, "pnl")

    def test_context_refresh_ignores_stale_environment(self):
        with patch.dict(os.environ, {"JOB": "OldJob", "STEP": "pnl"}):
            context = DeleteDupHoleService(FakeGenesis()).load_context()
        self.assertEqual((context.job, context.step), ("JobX", "edit"))

    def test_context_rejects_unknown_step(self):
        context = DeleteDupHoleService(FakeGenesis()).load_context("dwg")
        self.assertIn("不存在 Step dwg", context.error_message)
        self.assertFalse(context.ready)

    def test_context_reports_missing_drill_layers(self):
        genesis = FakeGenesis()
        genesis.layers = [LayerMeta("gtl", "board", _SIGNAL, "top")]
        context = DeleteDupHoleService(genesis).load_context()
        self.assertIn("没有钻孔层", context.error_message)
        self.assertFalse(context.ready)

    def test_context_wraps_communication_errors(self):
        class Broken(FakeGenesis):
            def list_steps(self, job):
                raise RuntimeError("管道中断")

        context = DeleteDupHoleService(Broken()).load_context()
        self.assertEqual(context.error_message, "管道中断")
        self.assertFalse(context.ready)


class DfmParamsTests(unittest.TestCase):
    def test_params_are_wrapped_in_outer_parentheses(self):
        # 实机 58010 的真正原因：params 少一层外层括号 = 参数串不合法
        self.assertTrue(DFM_PARAMS.startswith("(("), DFM_PARAMS)
        self.assertTrue(DFM_PARAMS.endswith("))"), DFM_PARAMS)
        self.assertEqual(DFM_PARAMS.count("("), DFM_PARAMS.count(")"))

    def test_params_keep_recorded_switches(self):
        for token in ("(pp_layer=.affected)", "(pp_delete=Duplicate)", "(pp_work=Features)",
                      "(pp_non_drilled=No)", "(pp_in_selected=All)", "(pp_remove_mark=Remove)"):
            self.assertIn(token, DFM_PARAMS)


class DeleteDupHoleRunTests(unittest.TestCase):
    def setUp(self):
        self.genesis = FakeGenesis()
        self.service = DeleteDupHoleService(self.genesis)
        self.request = DeleteDupHoleRequest("JobX", "edit", ("1.txt", "f01"))

    def test_run_drives_checklist_in_recording_order(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(
            self.genesis.commands[:14], [
                ("open_step", {"job": "JobX", "step": "edit"}),
                ("get_units", {}), ("units", {"type": "mm"}), ("get_units", {}),
                ("get_work_layer", {}), ("get_affect_layer", {}), ("get_disp_layers", {}),
                ("affected_layer", {"affected": "no", "mode": "all"}),
                ("affected_layer", {"affected": "yes", "mode": "single", "name": "1.txt"}),
                ("affected_layer", {"affected": "yes", "mode": "single", "name": "f01"}),
                ("clear_layers", {}),
                ("chklist_single", {"show": "no", "action": CHECKLIST}),
                ("chklist_cupd", {"params": DFM_PARAMS, "mode": "regular", "nact": "1", "chklist": CHECKLIST}),
                ("chklist_run", {"area": "global", "nact": "1", "chklist": CHECKLIST}),
            ],
        )
        self.assertIn("(pp_delete=Duplicate)", DFM_PARAMS)

    def test_strict_group_must_be_numeric_and_activated(self):
        cam = self.genesis
        with patch.object(cam, "checked_com") as com, patch.object(cam, "aux", return_value=("0", "")) as aux:
            for group in ("", " ", "-1", "2,3", "２", "abc", None):
                com.return_value = group
                with self.subTest(group=group), self.assertRaisesRegex(RuntimeError, "切页未确认"):
                    GenesisClient.open_step(cam, "JobX", "edit", require_group=True)
            aux.assert_not_called()
            com.return_value = " 0 "
            GenesisClient.open_step(cam, "JobX", "edit", require_group=True)
            aux.assert_called_once_with("set_group", group="0")
            aux.return_value = ("19", "failed")
            with self.assertRaisesRegex(RuntimeError, "切页未确认.*19"):
                GenesisClient.open_step(cam, "JobX", "edit", require_group=True)

    def test_batch_page_loss_stops_before_run_restore_or_each_temp_deletion(self):
        for last, attempted in (("open_entity", False), ("chklist_cupd", False), ("chklist_run", True),
                                ("chklist_close", True), ("delete_layer", True)):
            with self.subTest(last=last):
                cam = FakeGenesis()
                cam.temp_layers = ("1.txt+++", "f01+++")
                cam.open_step = GenesisClient.open_step.__get__(cam)
                cam.aux = Mock(return_value=("0", ""))
                reply = cam.reply
                cam.reply = lambda cmd, args: ("0", "0") if cmd == "open_entity" else reply(cmd, args)
                cam.get_active_context = Mock(side_effect=lambda *, live:
                                              ("JobX", "pnl") if last in cam.command_names() else ("jobx", "EDIT"))
                service = DeleteDupHoleService(cam, metadata=(cam.steps, {}), verify_batch=True)
                result = service.run(self.request)
                self.assertFalse(result.ok)
                self.assertIn("未确认当前编辑页", result.message)
                self.assertIn("已尝试清孔" if attempted else "未尝试清孔", result.message)
                self.assertEqual(service.checklist_attempted, attempted)
                self.assertEqual(cam.command_names()[-1], last)
                self.assertEqual(len(cam.deleted), int(last == "delete_layer"))
                self.assertTrue(all(item == call(live=True) for item in cam.get_active_context.call_args_list))

    def test_disconnected_batch_never_reopens_a_step(self):
        self.genesis._communication_error = "测试断管"
        service = DeleteDupHoleService(self.genesis, metadata=(self.genesis.steps, {}), verify_batch=True)
        result = service.run(self.request)
        self.assertFalse(result.ok or service.checklist_attempted)
        self.assertIn("未确认当前编辑页", result.message)
        self.assertFalse(self.genesis.commands)

    def test_context_and_run_preserve_listed_step_name(self):
        self.genesis.steps = ("EDIT", "PNL")
        self.assertEqual(self.service.load_context().step, "EDIT")
        self.assertEqual(self.service.load_context(step="pnl").step, "PNL")
        result = self.service.run(DeleteDupHoleRequest("JobX", "pnl", ("f01",)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.step, "PNL")
        self.assertEqual(self.genesis.commands[0], ("open_step", {"job": "JobX", "step": "PNL"}))

    def test_run_restores_editor_layers_and_closes_checklist(self):
        self.service.run(self.request)
        self.assertEqual(self.genesis.commands[14:], [
            ("affected_layer", {"affected": "no", "mode": "all"}), ("clear_layers", {}),
            ("display_layer", {"name": "gtl", "display": "yes", "number": 1}),
            ("work_layer", {"name": "gtl"}),
            ("affected_layer", {"affected": "yes", "mode": "single", "name": "gtl"}),
            ("affected_layer", {"affected": "yes", "mode": "single", "name": "f01"}),
            ("units", {"type": "inch"}), ("get_units", {}), ("chklist_close", {"mode": "hide", "chklist": CHECKLIST}),
        ])

    def test_run_removes_dfm_temp_layers_and_reports_cleanup(self):
        self.genesis.temp_layers = ("1.txt+++", "f01+++")
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.deleted, ["1.txt+++", "f01+++"])
        self.assertTrue(any("1.txt+++" in note for note in result.cleanup_notes))
        self.assertIn("已清理本次新增临时层", result.message)
        self.assertEqual([layer.name for layer in self.genesis.layers], ["1.txt", "f01", "gtl"])

    def test_only_selected_drill_temp_layers_can_be_deleted(self):
        self.genesis.temp_layers = ("f01+++", "1.txt+++", "f01_", "other")
        result = self.service.run(DeleteDupHoleRequest("JobX", "edit", ("f01",)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.deleted, ["f01+++"])
        self.assertEqual([layer.name for layer in self.genesis.layers][-3:], ["1.txt+++", "f01_", "other"])

    def test_rechecks_for_name_collision_after_export_snapshot(self):
        metadata = (self.genesis.steps, tuple(self.genesis.layers))
        self.genesis.layers.append(LayerMeta("F01+++", "misc", _SIGNAL, "none"))
        result = DeleteDupHoleService(self.genesis, metadata=metadata).run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("F01+++", result.message)
        self.assertEqual(self.genesis.commands, [])
        self.assertEqual(self.genesis.deleted, [])

    def test_live_job_changed_before_open_does_not_reopen_old_job(self):
        with patch.object(self.genesis, "get_active_context", return_value=("JobY", "edit")) as active:
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        active.assert_called_once_with(live=True)
        self.assertIn("JobY", result.message)
        self.assertEqual(self.genesis.commands, [])

    def test_step_not_activated_stops_checklist(self):
        with patch.object(self.genesis, "get_active_context", return_value=("JobX", "edit")):
            result = self.service.run(DeleteDupHoleRequest("JobX", "pnl", ("f01",)))
        self.assertFalse(result.ok)
        self.assertFalse(self.service.checklist_attempted)
        self.assertNotIn("affected_layer", self.genesis.command_names())

    def test_temp_layer_created_during_setup_survives(self):
        original = self.genesis.reply

        def reply(command, params):
            if command == "chklist_cupd":
                self.genesis.layers.append(LayerMeta("F01+++", "misc", _SIGNAL, "none"))
            return original(command, params)

        with patch.object(self.genesis, "reply", side_effect=reply):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("F01+++", result.message)
        self.assertFalse(self.service.checklist_attempted)
        self.assertNotIn("chklist_run", self.genesis.command_names())
        self.assertEqual(self.genesis.deleted, [])
        self.assertIn("chklist_close", self.genesis.command_names())
        self.assertEqual(self.genesis.units, "inch")

    def test_switch_to_mm_ignored_stops_before_editor_changes(self):
        original = self.genesis.com

        def ignored(command, **params):
            if command == "units" and params["type"] == "mm":
                return "0", ""
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=ignored):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("mm", result.message)
        self.assertNotIn("affected_layer", self.genesis.command_names())
        self.assertFalse(self.service.checklist_attempted)

    def test_unconfirmed_restore_reports_applied_layers_and_cleans_temps(self):
        original = self.genesis.com
        self.genesis.temp_layers = ("f01+++",)

        def ignored(command, **params):
            if command == "units" and params["type"] == "inch":
                return "0", ""
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=ignored):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "JobX.*edit.*1.txt.*f01.*已执行删除重孔")
        self.assertRegex(result.message, "inch.*mm")
        self.assertTrue(any("inch" in note for note in result.cleanup_notes))
        self.assertEqual(self.genesis.deleted, ["f01+++"])
        self.assertIn("chklist_close", self.genesis.command_names())

    def test_nonzero_run_reports_batch_scope_without_per_layer_success(self):
        self.genesis.run_status = "13"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "JobX.*edit.*1.txt.*f01")
        self.assertIn("可能已部分", result.message)
        self.assertNotIn("已执行删除重孔", result.message)

    def test_unknown_units_stop_before_editor_changes(self):
        self.genesis.units = ""
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("get_units", result.message)
        self.assertEqual(self.genesis.command_names(), ["open_step", "get_units"])

    def test_failed_get_units_preserves_status_and_does_not_write(self):
        original = self.genesis.com

        def com(command, **params):
            if command == "get_units":
                return "403", "unavailable"
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=com):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, "get_units.*403.*unavailable")
        self.assertEqual(self.genesis.command_names(), ["open_step"])

    def test_incomplete_editor_snapshot_stops_before_any_layer_operation(self):
        class SnapshotFailed(FakeGenesis):
            def reply(self, command, params):
                if command == self.failure:
                    return "421", "snapshot unavailable"
                return super().reply(command, params)

        for field in ("get_work_layer", "get_affect_layer", "get_disp_layers"):
            with self.subTest(field=field):
                genesis = SnapshotFailed()
                genesis.failure = field
                result = DeleteDupHoleService(genesis).run(self.request)
                self.assertFalse(result.ok)
                self.assertRegex(result.message, field + ".*421.*snapshot unavailable")
                self.assertNotIn("affected_layer", genesis.command_names())
                self.assertNotIn("clear_layers", genesis.command_names())
                self.assertNotIn("chklist_run", genesis.command_names())
                self.assertEqual(genesis.units, "inch")

    def test_does_not_delete_a_layer_if_run_never_started(self):
        class FailsBeforeRun(FakeGenesis):
            def reply(self, command, params):
                if command == "chklist_cupd":
                    self.layers.append(LayerMeta("f01+++", "misc", _SIGNAL, "none"))
                    return "58010", "invalid params"
                return super().reply(command, params)

        genesis = FailsBeforeRun()
        result = DeleteDupHoleService(genesis).run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("58010", result.message)
        self.assertNotIn("chklist_run", genesis.command_names())
        self.assertIn("chklist_close", genesis.command_names())
        self.assertEqual(genesis.deleted, [])

    def test_failed_matrix_read_after_checklist_reports_possible_residue(self):
        self.genesis.temp_layers = ("f01+++",)
        with patch.object(self.genesis, "list_layers", side_effect=[
            tuple(self.genesis.layers), tuple(self.genesis.layers), RuntimeError("无法读取矩阵"),
        ]):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("已执行删除重孔", result.message)
        self.assertIn("无法读取矩阵", result.message)
        self.assertIn("f01+++", result.message)
        self.assertEqual(self.genesis.deleted, [])

    def test_delete_acknowledged_but_temp_still_exists(self):
        self.genesis.temp_layers = ("f01+++", "1.txt+++")
        original = self.genesis.com

        def com(command, **params):
            if command == "delete_layer" and params["layer"] == "f01+++":
                return "0", ""
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=com):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message, r"残留.*f01\+\+\+")
        successes = [note for note in result.cleanup_notes if "已清理" in note]
        self.assertEqual(successes, ["已清理本次新增临时层：1.txt+++"])

    def test_cleanup_errors_are_fatal_and_follow_the_original_failure(self):
        self.genesis.temp_layers = ("f01+++",)
        self.genesis.run_status = "13"
        self.genesis.run_answer = "checklist failed"
        original = self.genesis.com

        def com(command, **params):
            if command in ("chklist_close", "delete_layer"):
                return "44", "cleanup failed"
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=com):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertRegex(result.message.splitlines()[0], "chklist_run.*13.*checklist failed")
        self.assertRegex(result.message, "chklist_close.*44")
        self.assertRegex(result.message, r"f01\+\+\+.*delete_layer.*44")
        self.assertEqual(self.genesis.deleted, [])

    def test_work_layer_restore_failure_stops_even_if_checklist_succeeded(self):
        class RestoreFailed(FakeGenesis):
            def reply(self, command, params):
                if command == "work_layer":
                    return "131004", "layer not displayed"
                return super().reply(command, params)

        genesis = RestoreFailed()
        genesis.temp_layers = ("f01+++",)
        result = DeleteDupHoleService(genesis).run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("已执行删除重孔", result.message)
        self.assertRegex(result.message, "work_layer.*131004")
        self.assertEqual(genesis.units, "inch")
        self.assertEqual(genesis.deleted, ["f01+++"])

    def test_unit_restore_failure_cannot_report_success(self):
        original = self.genesis.com

        def com(command, **params):
            if command == "units" and params["type"] == "inch":
                return "47", "unit failure"
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=com):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("已执行删除重孔", result.message)
        self.assertRegex(result.message, "inch.*47")
        self.assertIn("chklist_close", self.genesis.command_names())

    def test_disconnect_during_close_does_not_probe_or_delete_layers(self):
        class Broken(FakeGenesis):
            communication_failed = False

            def reply(self, command, params):
                if command == "chklist_close":
                    self.communication_failed = True
                    raise GenesisCommunicationError("chklist_close 断管")
                return super().reply(command, params)

        genesis = Broken()
        genesis.temp_layers = ("f01+++",)
        with patch.object(genesis, "list_layers", wraps=genesis.list_layers) as read_matrix:
            result = DeleteDupHoleService(genesis).run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("chklist_close 断管", result.message)
        self.assertIn("f01+++", result.message)
        for field in ("工作层", "影响层", "单位"):
            self.assertIn(field, result.message)
        self.assertEqual(read_matrix.call_args_list, [call("JobX", strict_types=True)] * 2)
        self.assertEqual(genesis.deleted, [])

    def test_run_reports_no_cleanup_when_nothing_new(self):
        result = self.service.run(self.request)
        self.assertEqual(result.cleanup_notes, ())
        self.assertEqual(self.genesis.deleted, [])

    def test_run_restores_inch_units(self):
        self.assertEqual(self.genesis.units, "inch")
        self.service.run(self.request)
        self.assertEqual(self.genesis.units, "inch")

    def test_run_reports_nonzero_status_and_still_cleans_up(self):
        self.genesis.run_status = "13"
        self.genesis.run_answer = "checklist failed"
        self.genesis.temp_layers = ("f01+++",)
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("13", result.message)
        self.assertIn("checklist failed", result.message)
        self.assertEqual(self.genesis.deleted, ["f01+++"])
        self.assertIn("chklist_close", self.genesis.command_names())

    def test_reject_invalid_target_before_writing(self):
        for step, layer, message in (("edit", "gtl", "不存在钻孔层"), ("dwg", "f01", "不存在 Step dwg")):
            with self.subTest(step=step, layer=layer):
                result = self.service.run(DeleteDupHoleRequest("JobX", step, (layer,)))
                self.assertFalse(result.ok)
                self.assertIn(message, result.message)
                self.assertEqual(self.genesis.commands, [])

    def test_run_requires_job_step_and_layers(self):
        for request in (DeleteDupHoleRequest("", "edit", ("f01",)),
                        DeleteDupHoleRequest("JobX", "", ("f01",)),
                        DeleteDupHoleRequest("JobX", "edit")):
            with self.subTest(request=request):
                result = self.service.run(request)
                self.assertFalse(result.ok)
                self.assertTrue(result.message)

    def test_run_wraps_open_step_failure(self):
        self.genesis.open_error = "Step 打不开"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("Step 打不开", result.message)
        self.assertEqual(self.genesis.commands, [])

    def test_run_cleans_up_when_checklist_update_fails(self):
        # 58010 之类的失败也要收尾：关检查表、撤销 affected，不在现场留标记
        class CUPDFails(FakeGenesis):
            def com(self, command, **params):
                if command == "chklist_cupd":
                    raise RuntimeError("Genesis 命令 chklist_cupd 失败，状态码 58010：")
                return super().com(command, **params)

        genesis = CUPDFails()
        result = DeleteDupHoleService(genesis).run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("58010", result.message)
        self.assertEqual(genesis.commands[-9:], [
            ("affected_layer", {"affected": "no", "mode": "all"}), ("clear_layers", {}),
            ("display_layer", {"name": "gtl", "display": "yes", "number": 1}),
            ("work_layer", {"name": "gtl"}),
            ("affected_layer", {"affected": "yes", "mode": "single", "name": "gtl"}),
            ("affected_layer", {"affected": "yes", "mode": "single", "name": "f01"}),
            ("units", {"type": "inch"}), ("get_units", {}), ("chklist_close", {"mode": "hide", "chklist": CHECKLIST}),
        ])

    def test_success_message_lists_layers(self):
        result = self.service.run(self.request)
        self.assertIn("1.txt", result.message)
        self.assertIn("f01", result.message)
        self.assertIn("Duplicate", result.message)


if __name__ == "__main__":
    unittest.main()
