from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.netlist_compare import (
    NETLIST_COMPARE_PARAMS,
    NETLIST_SCRIPT,
    NetlistCompareService,
    compare_params,
)
from xytd_cam.ui.contracts import NetlistCompareRequest


class _FakeGenesis(GenesisClient):
    def __init__(self):
        self.units = "inch"
        self.steps = ("orig", "edit")
        self.calls = Mock()
        self.fail_command = ""

    def get_active_context(self):
        return "2p43217a0", "edit"

    def resolve_context(self, job=None, step=None, **kwargs):
        return (job or "2p43217a0").strip(), (step or "edit").strip()

    def list_steps(self, job):
        return self.steps

    def com(self, command, **params):
        self.calls.com(command, **params)
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = params["type"]
            return "0", ""
        if self.fail_command == command:
            return "9", "forced failure"
        return "0", ""


class NetlistCompareCommandTests(unittest.TestCase):
    def setUp(self):
        self.genesis = _FakeGenesis()
        self.service = NetlistCompareService(self.genesis)

    def _names(self):
        return [c.args[0] for c in self.genesis.calls.com.call_args_list]

    def test_full_chain_matches_recording_order(self):
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertTrue(result.ok, result.message)
        names = self._names()
        expected = [
            "get_units", "units", "script_run", "units", "info", "info", "info",
            "open_entity", "matrix_layer_context", "matrix_page_close",
            "netlist_page_open", "netlist_recalc", "netlist_ref_update",
            "netlist_recalc", "netlist_ref_update", "netlist_recalc", "netlist_recalc",
            "netlist_compare", "units",
        ]
        self.assertEqual(names, expected)

    def test_script_run_direct_exe_with_env_and_params(self):
        self.service.run(NetlistCompareRequest("2p43217a0"))
        call = next(c for c in self.genesis.calls.com.call_args_list if c.args[0] == "script_run")
        self.assertEqual(call.kwargs["name"], NETLIST_SCRIPT)
        self.assertEqual(call.kwargs["params"], "netlist")
        self.assertEqual(call.kwargs["env1"], "JOB=2p43217a0")
        self.assertEqual(call.kwargs["env2"], "STEP=edit")
        self.assertEqual(call.kwargs["env3"], "ver=")
        self.assertNotIn(".csh", str(call.kwargs["name"]), "script_run 的 name 必须直传 EXE，不套 .csh")

    def test_ver_is_forwarded(self):
        self.service.run(NetlistCompareRequest("2p43217a0", ver="1.2"))
        call = next(c for c in self.genesis.calls.com.call_args_list if c.args[0] == "script_run")
        self.assertEqual(call.kwargs["env3"], "ver=1.2")

    def test_info_checks_and_matrix_context(self):
        self.service.run(NetlistCompareRequest("2p43217a0"))
        calls = [c for c in self.genesis.calls.com.call_args_list if c.args[0] == "info"]
        self.assertEqual(len(calls), 3)
        self.assertIn("-t step -e 2p43217a0/orig -d EXISTS", calls[0].kwargs["args"])
        self.assertIn("-t step -e 2p43217a0/edit -d EXISTS", calls[1].kwargs["args"])
        self.assertIn("-t matrix -e 2p43217a0/matrix -d ROW", calls[2].kwargs["args"])
        mc = next(c for c in self.genesis.calls.com.call_args_list
                  if c.args[0] == "matrix_layer_context")
        self.assertEqual(mc.kwargs["layer"], "gko")
        self.assertEqual(mc.kwargs["context"], "misc")

    def test_recalc_display_and_order(self):
        self.service.run(NetlistCompareRequest("2p43217a0"))
        recalcs = [c.kwargs for c in self.genesis.calls.com.call_args_list
                   if c.args[0] == "netlist_recalc"]
        self.assertEqual(
            [(r["step"], r["type"], r["display"]) for r in recalcs],
            [("orig", "cur", "top"), ("edit", "cur", "bottom"),
             ("orig", "ref", "top"), ("edit", "ref", "bottom")],
        )
        updates = [c.kwargs for c in self.genesis.calls.com.call_args_list
                   if c.args[0] == "netlist_ref_update"]
        self.assertEqual([(u["step"], u["source"]) for u in updates],
                         [("orig", "cur"), ("edit", "cur")])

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

    def test_units_restored_to_inch(self):
        self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertEqual(self.genesis.units, "inch")

    def test_missing_step_aborts_before_any_command(self):
        self.genesis.steps = ("orig",)
        result = self.service.run(NetlistCompareRequest("2p43217a0"))
        self.assertFalse(result.ok)
        self.assertIn("edit", result.message)
        self.assertNotIn("script_run", self._names())

    def test_blank_job_blocked(self):
        result = self.service.run(NetlistCompareRequest("  "))
        self.assertFalse(result.ok)
        self.assertNotIn("script_run", self._names())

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


if __name__ == "__main__":
    unittest.main()
