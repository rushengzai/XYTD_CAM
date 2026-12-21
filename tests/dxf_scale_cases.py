"""Dxf scale cases."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import call, patch
from xytd_cam.core.genesis_client import GenesisCommunicationError
from xytd_cam.modules.output_dxf import OutputDxfService
from xytd_cam.ui.contracts import DxfLayerOption

if __package__:
    from .dxf_export_fake import FakeGenesis
else:
    from dxf_export_fake import FakeGenesis


class _DxfScaleCases:
    def test_preprocesses_rotated_steps_source_and_syncs_before_output_and_after_cleanup(self):
        self._add_rotated_step()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        commands, names = self.commands(), self.names()
        self.assertEqual([entry.kwargs["name"] for entry in commands if entry.args[0] == "open_entity"],
                         ["pnl", "set", "edit", "pnl"])
        source_open = commands.index(call("open_entity", name="edit", type="step", iconic="no", job="JobX"))
        source_close = names.index("editor_page_close", source_open)
        source_commands = names[source_open:source_close]
        edits = {"flatten_layer", "sel_design2rout", "sel_cut_data", "sel_copy_other"}
        self.assertEqual([name for name in source_commands if name in edits],
                         ["flatten_layer", "sel_design2rout", "sel_cut_data"] * 2)
        sync = call("update_dependent_step", job="JobX", step="edit_rot10")
        before, after = [i for i, entry in enumerate(commands) if entry == sync]
        panel_open = names.index("open_entity", source_close)
        self.assertLess(source_close, before)
        self.assertLess(before, panel_open)
        self.assertLess(panel_open, names.index("output"))
        deletes = [i for i, name in enumerate(names) if name == "delete_layer"]
        self.assertLess(names.index("output"), min(deletes))
        self.assertLess(max(deletes), after)
        self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))

    def test_without_preprocess_syncs_rotated_step_before_opening_and_exporting_panel(self):
        self._add_rotated_step()
        result = self.service.run(replace(self.request, outline_preprocess=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.commands()[:2], [
            call("update_dependent_step", job="JobX", step="edit_rot10"),
            call("open_entity", name="pnl", type="step", iconic="no", job="JobX"),
        ])
        self.assertEqual(self.names().count("update_dependent_step"), 1)
        self.assertIn("output", self.names())

    def test_rotated_target_can_export_at_one_to_one_with_preprocessing_in_its_source(self):
        self._add_rotated_step()
        result = self.service.run(replace(self.request, step="edit_rot10"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual([entry.kwargs["name"] for entry in self.commands() if entry.args[0] == "open_entity"],
                         ["edit_rot10", "edit", "edit_rot10"])
        self.assertNotIn("sel_copy_other", self.names())
        self.assertEqual(self.kwargs_of("output")["step"], "edit_rot10")
        self.assertEqual(self.names().count("update_dependent_step"), 2)

    def test_rotated_target_cannot_be_scaled(self):
        self._add_rotated_step()
        for preprocess in (False, True):
            with self.subTest(preprocess=preprocess):
                result = self.service.run(replace(
                    self.request, step="edit_rot10", x_scale=1.0002, outline_preprocess=preprocess,
                ))
                self.assertFalse(result.ok)
                self.assertEqual(result.message,
                                 "目标 Step edit_rot10 为只读旋转/翻转从属步骤，不支持直接涨缩导出，"
                                 "请切换到源 Step 或拼板 Step 后再导出。")
        self.genesis.calls.com.assert_not_called()

    def test_communication_failure_skips_cleanup_sync(self):
        self._add_rotated_step()
        com = self.genesis.com

        def reply(command, **params):
            if command == "output":
                raise GenesisCommunicationError("Genesis 命令 output 通信失败：连接中断")
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=reply), \
                self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("通信失败", result.message)
        self.assertIn("delete_layer", self.names())
        self.assertEqual(self.names().count("update_dependent_step"), 1)

    def test_nonzero_checklist_status_closes_checklist_and_aborts_before_output(self):
        checklists = ("valor_dfm_nflr", "valor_dfm_nfpr")
        for index, checklist in enumerate(checklists):
            with self.subTest(checklist=checklist):
                self.genesis = FakeGenesis()
                self.genesis.checklist_replies[checklist] = ("58001", "  " + "x" * 401 + "  ")
                self.genesis.checklist_layers = ("ct-+++", "+++")
                if index == 0:
                    self.genesis.fail_command = "chklist_close"
                with self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
                    result = OutputDxfService(self.genesis).run(self.request)
                self.assertFalse(result.ok)
                self.assertEqual(result.message.splitlines()[0],
                                 f"DXF 导出失败：edit/ct- 检查表 {checklist} 返回非零状态码 58001：" + "x" * 400)
                if index == 0:
                    self.assertIn("chklist_close", result.message)
                self.assertEqual([item for item in self.commands() if item.args[0] == "chklist_close"],
                                 [call("chklist_close", chklist=name, mode="hide") for name in checklists[:index + 1]])
                self.assertEqual(self.names().count("chklist_run"), index + 1)
                self.assertFalse({"sel_design2rout", "sel_cut_data", "output"} & set(self.names()))
                self.assertTrue(all(layers == {"ct", "cb"} for layers in self.genesis.layers.values()))
                self.assertEqual({item.kwargs["layer"] for item in self.commands() if item.args[0] == "delete_layer"},
                                 {"ct-", "cb-", "ct-+++", "+++"})
                self.assertEqual(self.genesis.current_step, "pnl")
                self.assertEqual(self.genesis.units, "inch")

    def test_checklist_update_failure_still_closes_checklist(self):
        self.genesis.fail_command = "chklist_cupd"
        with self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("chklist_cupd", result.message)
        self.assertIn(call("chklist_close", chklist="valor_dfm_nflr", mode="hide"), self.commands())
        self.assertFalse({"chklist_run", "output"} & set(self.names()))

    def test_checklist_run_exception_only_closes_while_connected(self):
        for error in (RuntimeError, GenesisCommunicationError, BrokenPipeError):
            with self.subTest(error=error):
                self.genesis = FakeGenesis()
                self.genesis.checklist_layers = ("+++",)
                com = self.genesis.com

                def reply(command, **params):
                    result = com(command, **params)
                    if command == "chklist_run":
                        raise error("运行检查表失败")
                    return result

                with patch.object(self.genesis, "com", side_effect=reply), \
                        self.assertLogs("xytd_cam.modules.output_dxf", "ERROR"):
                    result = OutputDxfService(self.genesis).run(self.request)
                self.assertFalse(result.ok)
                self.assertIn("运行检查表失败", result.message)
                self.assertEqual("chklist_close" in self.names(), error is RuntimeError)
                self.assertEqual(call("delete_layer", layer="+++") in self.commands(), error is RuntimeError)
                self.assertNotIn("output", self.names())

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
        self.assertEqual(self.genesis.checklist_runs, [
            (step, checklist, layer, (layer,), "mm")
            for step in ("edit", "pnl") for layer in ("ct--", "cb--")
            for checklist in ("valor_dfm_nflr", "valor_dfm_nfpr")
        ])
        self.assertEqual(names.count("sel_transform"), 1)
        self.assertIn(call("sel_transform", mode="anchor", oper="scale", duplicate="no",
                           x_anchor="100", y_anchor="50", angle=0, x_scale="1", y_scale="1.0002",
                           x_offset=0, y_offset=0), commands)
        self.assertEqual(self.genesis.selection_writes[-1], ("pnl", "sel_transform", "", ("ct-", "cb-"), False))
        self.assertIn(call("sel_clear_feat"), commands)
        self.assertLess(commands.index(call("filter_reset", filter_name="popup")),
                        commands.index(call("sel_transform", mode="anchor", oper="scale", duplicate="no",
                                            x_anchor="100", y_anchor="50", angle=0, x_scale="1", y_scale="1.0002",
                                            x_offset=0, y_offset=0)))
        for layer in ("ct-", "cb-"):
            option = next(item.kwargs for item in commands
                          if item.args[0] == "output_layer_set" and item.kwargs["layer"] == layer)
            self.assertEqual((option["x_scale"], option["y_scale"]), ("1", "1"))
        self.assertEqual(self.kwargs_of("output")["suffix"], " X+0.0Y+2.0.dxf")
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
        self.assertIn("-t step -e JobX/pnl -d SR", self.info_args())
        self.assertIn(call("flatten_layer", source_layer="ct", target_layer="ct-", selective="no"), commands)
        self.assertIn(call("flatten_layer", source_layer="cb", target_layer="cb-", selective="no"), commands)
        self.assertFalse(any(name.startswith("chklist_") for name in self.names()))
        self.assertFalse({"sel_design2rout", "sel_cut_data"} & set(self.names()))
        self.assertEqual(self.names().count("sel_transform"), 1)
        self.assertIn(call("sel_transform", mode="anchor", oper="scale", duplicate="no",
                           x_anchor="112", y_anchor="56", angle=0, x_scale="0.9995", y_scale="1.0003",
                           x_offset=0, y_offset=0), commands)
        self.assertEqual(self.kwargs_of("output")["suffix"], " X-5.0Y+3.0.dxf")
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
        self.assertEqual(self.kwargs_of("output")["suffix"], " X+100.0Y+0.0.dxf")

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
        self.assertEqual((self.genesis.work_layers["pnl"], self.genesis.affected_layers["pnl"]), ("cb", ("ct", "cb")))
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
