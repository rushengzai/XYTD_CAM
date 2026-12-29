"""从工作台代理到钻带清孔，全程使用本地模拟的 Gateway、编辑页和钻带机台。"""

import subprocess
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_instance import GenesisInstance
from xytd_cam.core.genesis_windows import EditorWindows
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError
from xytd_cam.core.rpc_codec import decode_request, encode_response
from xytd_cam.modules.dock import DockService
from xytd_cam.ui.contracts import LayerMeta, OutputDrlContext

if __package__:
    from . import test_output_drl as drl
    from .test_output_drl_active_page import _PageFault, _EDIT, _PANEL
else:
    import test_output_drl as drl
    from test_output_drl_active_page import _PageFault, _EDIT, _PANEL


class DrillConfirmationTests(drl.OutputDrlCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("禁止连接现场")))
        self.enterContext(patch("xytd_cam.core.rpc_bridge._dev_src_dir", return_value=None))
        self.instance = GenesisInstance("1@SIM", 1, "get.exe", 101, 1001)
        self.enterContext(patch("xytd_cam.core.gateway_client.local_instance",
                                side_effect=lambda *args: self.instance))
        self.windows = EditorWindows((100, 101, 102), frozenset({1}), frozenset())
        self.enterContext(patch("xytd_cam.core.editor_binding.editor_windows", side_effect=lambda _: self.windows))
        self.folder = self.target.parent
        gateway = GatewayClient(self.folder / "gateway.exe")
        gateway._run = self.dispatch
        self.bridge = GenesisRpcBridge(gateway, lambda: self.folder / "runner.exe", self.folder)
        self.dock = DockService(gateway, self.bridge)
        self.window = self.dock.create_tool_service("output_drl")
        self.source = _EDIT
        self.second = _EDIT
        self.result = OutputDrlContext(*_PANEL, ("edit", "pnl", "set"), (LayerMeta("f01", "board", "drill"),))
        self.client = _PageFault()
        self.calls = []
        self.enterContext(patch("xytd_cam.core.genesis_context.read_instance_log", side_effect=self.log))
        self.assertEqual(self.window._job_options(), ())

    def log(self, instance):
        self.assertEqual(instance, self.instance)
        job, step = self.source
        group = {"edit": "2", "pnl": "3", "set": "4"}[step]
        commands = (f"open_entity,job={job},type=step,name={step} (-1)", f"set_group,group={group} (-1)")
        return "".join(f"***********COMMAND    28Dec2026.200602.649 GFX 101 1 03.05 Windows\n{cmd}\n"
                       for cmd in commands)

    def dispatch(self, session, command="", *, timeout):
        if session == "WHO":
            return subprocess.CompletedProcess([], 0, self.instance.session, "")
        self.assertEqual(session, self.instance.session)
        if command.startswith("COM list_open_jobs,file="):
            path = Path(command.partition("file=")[2])
            self.assertTrue(path.is_relative_to(self.folder))
            path.write_text(f"JobX {session}\nother {session}\n", "ascii")
        elif command.startswith("COM info,"):
            self.assertIn("-d STEPS_LIST", command)
            path = Path(command.partition("out_file=")[2].partition(",")[0])
            self.assertTrue(path.is_relative_to(self.folder))
            path.write_text("set gSTEPS_LIST = ('edit' 'pnl' 'set')\n", "ascii")
        else:
            self.assertTrue(command.startswith("COM script_run,"))
            req, = self.folder.glob("req_*.json")
            tool, action, args, kwargs = decode_request(req.read_text("utf-8"))
            self.assertEqual(tool, "output_drl")
            self.calls.append(action)
            route = kwargs.pop("_job_scope")
            if action == "load_context":
                self.assertEqual(route, (session, "JobX", "edit", "2", "readonly_entity"))
                self.assertEqual((args, kwargs), ((), {}))
                self.source = self.second
                result = self.result
            elif action == "empty_drill_layers":
                self.assertEqual(route, (session, "JobX", "pnl", None, "readonly_entity"))
                self.assertEqual((args, kwargs), ((self.request,), {}))
                result = ()
            else:
                group = "3" if self.source == _PANEL else None
                self.assertEqual(route, (session, "JobX", "pnl", group, "editor"))
                expected = {"expected_layer_types": {"f01": "drill"}}
                if self.result.step != "edit":
                    expected["confirmed_source_step"] = "edit"
                self.assertEqual(kwargs, expected)
                result = drl.OutputDrlService(self.client).run(*args, **kwargs)
            req.with_name(req.name.replace("req_", "res_")).write_text(encode_response(True, result), "utf-8")
        return subprocess.CompletedProcess([], 0, "0", "")

    def load_conflict(self):
        self.assertEqual(self.window.load_context().step, "pnl")
        self.assertEqual(self.window.drill_step_conflict, ("edit", "pnl"))
        return self.window.drill_step_conflict

    def test_read_only_board_query_preserves_but_does_not_grant_write_confirmation(self):
        conflict = self.load_conflict()
        self.assertEqual(self.window.empty_drill_layers(self.request), ())
        self.assertIs(self.window.drill_step_conflict, conflict)
        self.assertFalse(self.client.events)
        self.assertTrue(self.window.run_confirmed_drill(self.request, conflict).ok)
        self.assertEqual(self.calls, ["load_context", "empty_drill_layers", "run"])

    def test_manual_dropdown_keeps_original_matrix_and_binds_target_after_switching_jobs(self):
        self.result = replace(self.result, step="edit")
        self.assertEqual(self.window.load_context().step, "edit")
        self.assertIsNone(self.window.drill_step_conflict)
        self.source = "other", "edit"
        self.assertEqual(self.window.empty_drill_layers(self.request), ())
        self.assertEqual((self.window._job_scope.job, self.window._job_scope.step), _PANEL)
        self.assertTrue(self.window.run(self.request).ok)
        self.assertEqual(self.client.pages("chklist_run"), [_EDIT, _PANEL])
        self.assertEqual(self.calls, ["load_context", "empty_drill_layers", "run"])

    def test_read_only_board_query_needs_loaded_step_and_job(self):
        for changed in ({"job": "other"}, {"step": "not-loaded"}):
            self.load_conflict()
            with self.assertRaises(RpcError):
                self.window.empty_drill_layers(replace(self.request, **changed))
        self.assertEqual(self.calls, ["load_context", "load_context"])
        self.assertFalse(self.client.events)

    def test_confirmed_panel_verified_before_first_edit_write_and_dispatched_once(self):
        conflict = self.load_conflict()
        self.assertFalse(self.client.events)
        result = self.window.run_confirmed_drill(self.request, conflict)
        self.assertTrue(result.ok, result.message)
        # 现场脚本内切组成功后，下一次独立查询仍可能是 edit，不能复用上次确认。
        self.assertEqual(self.window.drill_step_conflict, ("edit", "pnl"))
        self.assertIsNot(self.window.drill_step_conflict, conflict)
        self.assertEqual(self.client.opens, ["pnl", "edit", "pnl", "pnl"])
        self.assertEqual(self.client.pages("chklist_run"), [_EDIT, _PANEL])
        self.assertEqual((self.target / "JOBX F01_.DRL").read_bytes(), drl._DRL)
        with self.assertRaises(RpcError):
            self.window.run_confirmed_drill(self.request, conflict)
        self.assertEqual(self.calls, ["load_context", "run"])
        self.assertIsNot(self.load_conflict(), conflict)

    def test_gateway_already_on_panel_while_runner_still_reports_the_confirmed_source(self):
        conflict = self.load_conflict()
        self.source = _PANEL
        result = self.window.run_confirmed_drill(self.request, conflict)
        self.assertTrue(result.ok, result.message)
        self.assertIsNone(self.window.drill_step_conflict)
        self.assertEqual(self.client.opens[0], "pnl")
        self.assertEqual(self.calls, ["load_context", "run"])

    def test_persistent_edit_allows_a_second_batch_only_after_new_confirmation(self):
        first = self.load_conflict()
        self.assertTrue(self.window.run_confirmed_drill(self.request, first).ok)
        second = self.window.drill_step_conflict
        self.assertEqual(second, first)
        self.assertIsNot(second, first)
        other = replace(self.request, output_dir=str(self.folder / "second"))
        result = self.window.run_confirmed_drill(other, second)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.calls, ["load_context", "run", "run"])
        self.assertEqual(self.client.opens, ["pnl", "edit", "pnl", "pnl"] * 2)

    def test_unconfirmed_or_stale_confirmation_cannot_dispatch(self):
        conflict = self.load_conflict()
        with self.assertRaises(RpcError):
            self.window.run(self.request)
        self.load_conflict()
        with self.assertRaises(RpcError):
            self.window.run_confirmed_drill(self.request, conflict)
        with self.assertRaises(RpcError):
            self.window.run(self.request, confirmed_source_step="edit")
        self.assertEqual(self.calls, ["load_context", "load_context"])

    def test_changed_job_third_page_unknown_or_ambiguous_targets_are_not_confirmable(self):
        original = self.result
        for second, result in ((("JobX", "set"), original), (("other", "edit"), original),
                               (_EDIT, replace(original, job="other")), (_EDIT, replace(original, step="absent")),
                               (_EDIT, replace(original, steps=("edit", "pnl", "PNL")))):
            with self.subTest(second=second, result=result):
                self.source, self.second, self.result = _EDIT, second, result
                with self.assertRaises(RpcError):
                    self.window.load_context()
                self.assertIsNone(self.window.drill_step_conflict)
        self.assertNotIn("run", self.calls)

    def test_session_change_and_closed_view_invalidate_confirmation(self):
        conflict = self.load_conflict()
        self.instance = replace(self.instance, created=1002)
        with self.assertRaises(RpcError):
            self.window.run_confirmed_drill(self.request, conflict)
        conflict = self.load_conflict()
        self.windows = replace(self.windows, editors=frozenset({2}))
        with self.assertRaises(RpcError):
            self.window.run_confirmed_drill(self.request, conflict)
        self.assertNotIn("run", self.calls)

    def test_third_page_and_changed_job_after_confirmation_never_dispatch(self):
        for page in (("JobX", "set"), ("other", "edit")):
            self.source = _EDIT
            conflict = self.load_conflict()
            self.source = page
            with self.assertRaises(RpcError):
                self.window.run_confirmed_drill(self.request, conflict)
        self.assertNotIn("run", self.calls)
