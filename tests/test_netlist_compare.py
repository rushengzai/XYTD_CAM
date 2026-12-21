from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

if __package__:
    from .fakes import isolate_step_naming
else:
    from fakes import isolate_step_naming

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.step_naming import PRESET_CUSTOM, PRESET_NET_PCS, StepNamingConfig
from xytd_cam.modules.netlist_compare import NetlistCompareService, compare_params
from xytd_cam.ui.contracts import LayerMeta, NetlistCompareRequest


class _FakeGenesis(GenesisClient):
    def __init__(self):
        self.units = "inch"
        self.steps = ("orig", "edit")
        self.layers = (LayerMeta("GKO"), LayerMeta("gtl"))
        self.calls = Mock()
        self.fail_command = ""

    def get_active_context(self):
        return "2p43217a0", "orig"

    def list_steps(self, job):
        return self.steps

    def list_layers(self, job):
        return self.layers

    def com(self, command, **params):
        self.calls.com(command, **params)
        if command == "get_units":
            return "0", self.units
        if command == "units":
            return "142001", "Graphic Editor Step group required"
        if self.fail_command == command:
            return "9", "forced failure"
        return "0", ""


class NetlistCompareCommandTests(unittest.TestCase):
    def setUp(self):
        isolate_step_naming(self)
        self.genesis = _FakeGenesis()
        self.service = NetlistCompareService(self.genesis)

    def _names(self):
        return [c.args[0] for c in self.genesis.calls.com.call_args_list]

    def test_native_chain_with_gko_preserves_layer_name(self):
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertTrue(result.ok, result.message)
        names = self._names()
        expected = [
            "open_entity", "matrix_layer_context", "matrix_page_close",
            "netlist_page_open", "netlist_recalc", "netlist_ref_update",
            "netlist_recalc", "netlist_ref_update", "netlist_recalc", "netlist_recalc",
            "netlist_compare",
        ]
        self.assertEqual(names, expected)
        self.genesis.calls.com.assert_any_call(
            "matrix_layer_context", layer="GKO", context="misc", matrix="matrix", job="2p43217a0",
        )
        self.assertEqual(result.message, "已打开 Genesis 网络对比窗口（orig ↔ edit）。")

    def test_without_gko_skips_matrix_and_continues(self):
        self.genesis.layers = (LayerMeta("gtl"),)
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertTrue(result.ok, result.message)
        names = set(self._names())
        self.assertTrue(names.isdisjoint({"open_entity", "matrix_layer_context", "matrix_page_close",
                                          "script_run", "info"}))
        self.assertIn("netlist_compare", names)
        self.assertIn("料号无 gko 层，跳过调整 gko 矩阵属性", result.cleanup_notes)
        self.assertIn(result.cleanup_notes[0], result.message)

    def test_recalc_and_compare_use_actual_step_names(self):
        self.genesis.steps = ("ORIG", "EDIT")
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertTrue(result.ok, result.message)
        self.assertIn("ORIG ↔ EDIT", result.message)
        recalcs = [c.kwargs for c in self.genesis.calls.com.call_args_list
                   if c.args[0] == "netlist_recalc"]
        self.assertEqual(
            [(r["step"], r["type"], r["display"]) for r in recalcs],
            [("ORIG", "cur", "top"), ("EDIT", "cur", "bottom"),
             ("ORIG", "ref", "top"), ("EDIT", "ref", "bottom")],
        )
        updates = [c.kwargs for c in self.genesis.calls.com.call_args_list
                   if c.args[0] == "netlist_ref_update"]
        self.assertEqual([(u["step"], u["source"]) for u in updates],
                         [("ORIG", "cur"), ("EDIT", "cur")])
        compare = next(c for c in self.genesis.calls.com.call_args_list if c.args[0] == "netlist_compare")
        self.assertEqual((compare.kwargs["step1"], compare.kwargs["step2"]), ("ORIG", "EDIT"))

    def test_net_and_pcs_are_detected_and_passed_to_genesis(self):
        self.genesis.steps = ("NET", "PCS")
        context = NetlistCompareService(self.genesis, "2p43217a0", "PCS").load_context()
        self.assertTrue(context.ready, context.error_message)
        self.assertEqual((context.orig_step, context.edit_step), ("NET", "PCS"))
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertTrue(result.ok, result.message)
        compare = self.genesis.calls.com.call_args
        self.assertEqual(compare.args[0], "netlist_compare")
        self.assertEqual((compare.kwargs["step1"], compare.kwargs["step2"]), ("NET", "PCS"))

    def test_missing_role_reports_the_configured_primary_name(self):
        config = StepNamingConfig.from_preset(PRESET_NET_PCS)
        with patch("xytd_cam.modules.netlist_compare.load_step_naming_config", return_value=config):
            for steps, missing in ((("PCS",), ("net",)), (("NET",), ("pcs",)), (("set",), ("net", "pcs"))):
                with self.subTest(steps=steps):
                    self.genesis.steps = steps
                    context = self.service.load_context()
                    self.assertEqual(context.missing_steps, missing)
                    self.assertFalse(context.ready)
                    result = self.service.run(NetlistCompareRequest("2p43217a0"))
                    self.assertFalse(result.ok)
                    self.assertIn("期望名称：" + "、".join(missing), result.message)
        self.assertEqual(self._names(), [])

    def test_custom_alias_cannot_compare_pcs_to_itself(self):
        self.genesis.steps = ("PCS", "set")
        # 自定义原稿独占 pcs，禁止单片回退到同一 Step。
        config = StepNamingConfig(PRESET_CUSTOM, orig=("pcs",), edit=("unit",))
        with patch("xytd_cam.modules.netlist_compare.load_step_naming_config", return_value=config):
            ctx = self.service.load_context()
            result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertFalse(ctx.ready)
        self.assertFalse(result.ok)
        self.assertEqual((ctx.orig_step, ctx.edit_step, ctx.missing_steps), ("PCS", "", ("unit",)))
        self.assertIn("缺少", result.message)
        self.assertIn("unit", result.message)
        self.genesis.calls.com.assert_not_called()

    def test_run_rechecks_aliases_after_valid_context(self):
        self.genesis.steps = ("net", "pcs")
        self.assertTrue(self.service.load_context().ready)
        conflict = StepNamingConfig(PRESET_CUSTOM, orig=("pcs",), edit=("PCS",))
        with patch("xytd_cam.modules.netlist_compare.load_step_naming_config", return_value=conflict):
            result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertFalse(result.ok)
        self.assertIn("同一", result.message)
        self.genesis.calls.com.assert_not_called()

    def test_compare_params_all_fixed_and_job_substituted(self):
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertTrue(result.ok, result.message)
        call = next(c for c in self.genesis.calls.com.call_args_list
                    if c.args[0] == "netlist_compare")
        expected = dict(compare_params("2p43217a0"))
        self.assertEqual(dict(call.kwargs), expected)
        self.assertEqual(expected["job1"], "2p43217a0")
        self.assertEqual(expected["job2"], "2p43217a0")
        self.assertEqual(expected["step1"], "orig")
        self.assertEqual(expected["step2"], "edit")
        self.assertEqual(expected["type1"], "ref")
        self.assertEqual(expected["type2"], "ref")
        self.assertEqual(expected["display"], "yes")
        # 除 job1/job2 外无料号占位泄漏
        for value in expected.values():
            self.assertNotIn("PLACEHOLDER", str(value))

    def test_runs_in_inch_mode_without_editor_unit_commands(self):
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.units, "inch")
        self.assertTrue({"get_units", "units"}.isdisjoint(self._names()))

    def test_missing_step_aborts_before_any_command(self):
        self.genesis.steps = ("orig",)
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertFalse(result.ok)
        self.assertIn("edit", result.message)
        self.assertEqual(self._names(), [])

    def test_blank_job_blocked(self):
        result = self.service.run(NetlistCompareRequest("  "))
        self.assertFalse(result.ok)
        self.assertEqual(self._names(), [])

    def test_command_failure_reports_and_stops(self):
        self.genesis.fail_command = "matrix_page_close"
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertFalse(result.ok)
        self.assertIn("网络对比执行失败", result.message)
        self.assertNotIn("netlist_compare", self._names(), "中途失败不应继续发对比命令")

    def test_load_context_marks_missing_steps(self):
        self.genesis.steps = ("orig", "set")
        ctx = self.service.load_context()
        self.assertEqual(ctx.missing_steps, ("edit",))
        self.assertFalse(ctx.ready)

    def test_load_context_uses_listed_step_or_falls_back_to_active_step(self):
        self.genesis.steps = ("ORIG", "EDIT")
        context = self.service.load_context(step="edit")
        self.assertTrue(context.ready, context.error_message)
        self.assertEqual((context.step, context.steps, context.missing_steps), ("EDIT", ("ORIG", "EDIT"), ()))
        self.assertEqual(self.service.load_context(step="unknown").step, "ORIG")


if __name__ == "__main__":
    unittest.main()
