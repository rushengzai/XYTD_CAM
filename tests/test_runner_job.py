"""模拟单工单和多工单共用管道，验证显式目标、同单切页、异步清理的边界。"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from xytd_cam import app_runner
from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError
from xytd_cam.core.rpc_codec import decode_response, encode_request
from xytd_cam.core.runner_job import AutoPageUncertain, bind_runner_job, check_request_job
from xytd_cam.ui.contracts import GoldAreaRequest, LineCheckLocateRequest, LineCheckPlace
from tests.temp_paths import temp_dir


_MULTI = ("1@host", "job-b", "pnl", None, "editor")
_AUTO = ("1@host", "job-b", "pnl", "3", "editor")
_STRICT = ("1@host", "job-b", "pnl", "3", "strict_existing")
_PAGE = ("job={}\nstep={}\nlayers=\nx1=0\ny1=0\nx2=10\ny2=20\n"
         "width=off\nsr=yes\nprofile=yes\nnegative=no\n")


class RunnerJobTests(unittest.TestCase):
    def setUp(self):
        directory = temp_dir()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.enterContext(patch.dict(os.environ, GENESIS_DIR=str(self.root), JOB="job-a", STEP="orig"))
        self.page = "job-a", "orig"
        self.jobs = "job-b 1@host\njob-a 1@host\n"
        self.steps = ("orig", "edit", "pnl")
        self.group = "0"
        self.target = "job-b", "pnl"
        self.set_status = "0"
        self.page_status = "0"
        self.returned = None
        self.commands = []
        self.writes = []
        self.transport = Mock()
        self.transport.send_line.side_effect = self.send
        self.client = GenesisClient(self.transport, log_dir=self.root)
        self.client._detect_active_step_from_logs = Mock(return_value=("job-a", "edit"))

    def send(self, line):
        command, *pairs = line.split(" ", 1)[1].split(",")
        params = dict(pair.split("=", 1) for pair in pairs)
        self.commands.append(command)
        if line in ("@%#%@VOF ", "@%#%@VON "):
            self.commands[-1] = line[5:].strip()
            return
        status, answer = "0", ""
        if command == "list_open_jobs":
            Path(params["file"]).write_text(self.jobs, encoding="ascii")
        elif command == "info":
            self.assertIn("-t job -e job-b -d STEPS_LIST", params["args"])
            names = " ".join(f"'{s}'" for s in self.steps)
            Path(params["out_file"]).write_text(f"set gSTEPS_LIST = ({names})\n", encoding="ascii")
        elif command == "open_entity":
            self.target = params["job"], params["name"]
            answer = self.group
        elif command == "set_group":
            self.assertEqual(params["group"], self.group)
            self.page = self.target
            status = self.set_status
        elif command == "display_get_conf":
            status = self.page_status
            reply = self.returned if self.returned is not None else _PAGE.format(*self.page)
            Path(params["file"]).write_text(reply, encoding="ascii")
        elif command == "sel_clear_feat":
            self.writes.append(self.page)
        else:
            self.fail(f"意外命令 {command}")
        self.transport.recv_line.side_effect = [status, answer]

    def dispatch(self, scope, *, service_effect=None):
        request, response = self.root / "req.json", self.root / "res.json"
        request.write_text(encode_request("output_drl", "load_context", (), {"_job_scope": scope}),
                           encoding="utf-8")
        with (patch.object(app_runner, "setup_logging"),
              patch.object(app_runner, "GenesisClient", return_value=self.client),
              patch("xytd_cam.modules.output_drl.OutputDrlService.load_context",
                    side_effect=service_effect or self.client.resolve_context) as service,
              patch("logging.Logger.exception") as self.logged):
            status = app_runner._dispatch_rpc(request, response, Mock())
        self.assertEqual(status, 0)
        return decode_response(response.read_text(encoding="utf-8")), service

    def test_runner_switches_before_loading_ignores_environment_and_logs_and_strips_private_field(self):
        result, service = self.dispatch(_MULTI)
        self.assertEqual(result, (True, ("job-b", "pnl"), "", ""))
        service.assert_called_once_with()
        self.assertEqual(self.commands, ["list_open_jobs", "info", "open_entity", "set_group",
                                         "display_get_conf"])
        self.client._detect_active_step_from_logs.assert_not_called()

    def test_automatic_group_uses_existing_group_including_zero_without_opening_a_page(self):
        for self.group in ("0", "3"):
            with self.subTest(group=self.group):
                self.commands.clear()
                self.client = GenesisClient(self.transport)
                result, service = self.dispatch((*_MULTI[:3], self.group, "editor"))
                self.assertEqual(result, (True, self.target, "", ""))
                service.assert_called_once_with()
                self.assertEqual(self.commands, ["list_open_jobs", "info", "VOF", "set_group",
                                                 "display_get_conf", "VON"])

    def test_strict_mismatch_or_rejected_group_never_reopens_a_page(self):
        self.group = "3"
        for self.set_status, self.returned in (("19", None), ("0", _PAGE.format("job-a", "pnl")),
                                               ("0", _PAGE.format("job-b", "edit")),
                                               ("0", "job=job-b\nstep=pnl\n")):
            with self.subTest(status=self.set_status, reply=self.returned):
                self.commands.clear()
                self.client = GenesisClient(self.transport)
                result, service = self.dispatch(_STRICT)
                self.assertEqual(result[:3], (False, None, "RuntimeError"))
                self.assertIn("刷新", result[3])
                service.assert_not_called()
                self.assertEqual(self.commands.count("set_group"), 1)
                self.assertEqual(self.commands.count("display_get_conf"), int(self.set_status == "0"))
                self.assertNotIn("open_entity", self.commands)
                self.assertFalse(self.writes)

    def test_editor_reopens_and_verifies_stale_group_before_service(self):
        for rejected in (True, False):
            with self.subTest(rejected=rejected):
                self.commands.clear()
                self.client = GenesisClient(self.transport)
                self.group = "3"
                self.target = "job-a", "orig"
                self.set_status = "19" if rejected else "0"

                def respond(line):
                    if "open_entity," in line:
                        self.group = "9"
                        self.set_status = "0"
                    self.send(line)

                self.transport.send_line.side_effect = respond
                result, service = self.dispatch(_AUTO)
                self.assertEqual(result, (True, ("job-b", "pnl"), "", ""))
                service.assert_called_once_with()
                self.assertEqual(self.commands.count("open_entity"), 1)
                self.assertEqual(self.commands[-3:], ["open_entity", "set_group", "display_get_conf"])

    def test_invalid_scope_and_closed_target_stop_before_switch(self):
        for scope in ((*_AUTO, "4"), (*_MULTI[:3], None, "invalid"), (*_MULTI[:3], None, "strict_existing"),
                      *[(*_MULTI[:3], value, "editor") for value in (3, "", "-1", "３", " 3", "3,job=other", "4\n")]):
            with self.subTest(scope=scope):
                result, service = self.dispatch(scope)
                service.assert_not_called()
                self.assertEqual(result[:3], (False, None, "RuntimeError"))
        self.assertEqual(self.commands, [])
        self.jobs = "job-a 1@host\n"
        result, service = self.dispatch(_AUTO)
        self.assertEqual(result[:3], (False, None, "RuntimeError"))
        service.assert_not_called()
        self.assertEqual(self.commands, ["list_open_jobs"])

    def test_automatic_group_does_not_hide_pipe_or_close_failures(self):
        self.group = "3"
        for method in ("aux", "get_active_context", "close"):
            with self.subTest(method=method):
                self.client = GenesisClient(self.transport)
                self.set_status = "19" if method == "close" else "0"
                with patch.object(self.client, method, side_effect=GenesisCommunicationError("断管")):
                    result, service = self.dispatch(_STRICT)
                self.assertEqual(result, (False, None, "GenesisCommunicationError", "断管"))
                service.assert_not_called()
                self.logged.assert_called_once()
        self.assertNotIn("open_entity", self.commands)

    def test_business_exception_with_reserved_name_cannot_authorize_a_new_attempt(self):
        self.group = "3"
        for error in (AutoPageUncertain, type("AutoPageUncertain", (RuntimeError,), {})):
            self.client = GenesisClient(self.transport)
            result, service = self.dispatch(_AUTO, service_effect=error("业务失败"))
            self.assertEqual(result, (False, None, "RuntimeError", "业务失败"))
            self.logged.assert_called_once()
            service.assert_called_once_with()

    def test_invalid_protocol_status_does_not_open_an_editor_as_fallback(self):
        self.group = "3"
        for self.set_status, self.page_status in (("", "0"), ("0", "invalid")):
            self.client = GenesisClient(self.transport)
            result, service = self.dispatch(_AUTO)
            self.assertEqual(result[:3], (False, None, "GenesisCommunicationError"))
            service.assert_not_called()
        self.assertNotIn("open_entity", self.commands)

    def test_binding_failure_on_an_execution_is_never_an_initial_load_reply(self):
        self.group, self.set_status = "3", "19"
        request, response = self.root / "req.json", self.root / "res.json"
        request.write_text(encode_request("gold_area", "compute", (GoldAreaRequest("job-b", "pnl"),),
                                          {"_job_scope": _STRICT}), encoding="utf-8")
        with (patch.object(app_runner, "setup_logging"),
              patch.object(app_runner, "GenesisClient", return_value=self.client),
              patch("xytd_cam.modules.gold_area.GoldAreaService.compute") as compute,
              patch("logging.Logger.exception") as logged):
            self.assertEqual(app_runner._dispatch_rpc(request, response, Mock()), 0)
        self.assertEqual(decode_response(response.read_text(encoding="utf-8"))[:3],
                         (False, None, "RuntimeError"))
        compute.assert_not_called()
        logged.assert_called_once()
        self.assertEqual(self.commands, ["list_open_jobs", "info", "VOF", "set_group", "VON"])

    def test_netlist_recalc_leaves_virtual_group_and_open_step_restores_pnl(self):
        self.group = "1"
        bind_runner_job(self.client, (*_MULTI[:3], self.group, "editor"), "load_context", (), {})
        self.assertEqual(self.client._runner_job.group, "1")

        def respond(line):
            if "netlist_recalc," in line:
                self.page = None  # E105 已切到虚拟网络组 718001。
                self.transport.recv_line.side_effect = ["0", ""]
                return
            if "display_get_conf," in line and self.page is None:
                self.page = "job-b", "orig"
            self.send(line)

        self.transport.send_line.side_effect = respond
        self.client.checked_com("netlist_recalc", step="orig")
        self.assertIsNone(self.page)
        self.commands.clear()
        self.client.open_step("job-b", "pnl")
        self.assertEqual(self.commands, ["VOF", "set_group", "display_get_conf", "VON"])
        self.assertEqual(self.page, ("job-b", "pnl"))
        self.assertEqual(self.client._runner_job.group, "1")

    def test_closed_group_reopens_target_and_remembers_replacement(self):
        self.group = "1"
        bind_runner_job(self.client, (*_MULTI[:3], self.group, "editor"), "load_context", (), {})
        self.commands.clear()
        self.set_status = "19"

        def respond(line):
            if "open_entity," in line:
                self.assertIsNone(self.client._runner_job.group)
                self.assertFalse(self.client._runner_job.grouped)
                self.group, self.set_status = "7", "0"
            self.send(line)

        self.transport.send_line.side_effect = respond
        self.client.open_step("job-b", "pnl")
        self.assertEqual(self.commands, ["VOF", "set_group", "VON", "open_entity", "set_group", "display_get_conf"])
        self.assertEqual(self.client._runner_job.group, "7")
        self.assertEqual(self.page, ("job-b", "pnl"))
        self.commands.clear()
        self.client.open_step("job-b", "pnl")
        self.assertEqual(self.commands, ["VOF", "set_group", "display_get_conf", "VON"])

    def test_automatic_group_does_not_override_manual_same_job_step_switch(self):
        self.group = "3"
        bind_runner_job(self.client, _AUTO, "load_context", (), {})
        self.client.open_step("job-b", "pnl")
        self.assertEqual(self.commands[-4:], ["VOF", "set_group", "display_get_conf", "VON"])
        self.assertNotIn("open_entity", self.commands)
        self.group = "4"
        self.client.open_step("job-b", "edit")
        self.assertEqual(self.commands[-3:], ["open_entity", "set_group", "display_get_conf"])
        self.client.checked_com("sel_clear_feat")
        self.assertEqual(self.writes, [("job-b", "edit")])

    def test_foreground_and_cleanup_cannot_downgrade_to_editor(self):
        for tool in ("select_pad", "delete_plus_layers"):
            with self.assertRaises(RuntimeError):
                bind_runner_job(self.client, _MULTI, "load_context", (), {}, tool_id=tool)
        for action in ("close_results", "clear_ruler"):
            with self.assertRaises(RuntimeError):
                bind_runner_job(self.client, _AUTO, action, ("job-b", "pnl"), {})
            with self.assertRaises(RuntimeError):
                bind_runner_job(self.client, _STRICT, action, ("job-b", "edit"), {})
        self.assertFalse(self.commands)

    def test_refuses_invalid_or_changed_scope_before_switch(self):
        for scope in (None, (), ("1@host", ["job-a", "job-b"], "job-b", "pnl"),
                      (*_MULTI[:3], ""), ("1@host", "job-b", "pnl,x", None, "editor"),
                      ("2@host", *_MULTI[1:]), ("1@host", "other", *_MULTI[2:])):
            with self.subTest(scope=scope), self.assertRaises(RuntimeError):
                bind_runner_job(self.client, scope, "load_context", (), {})
        self.assertNotIn("open_entity", self.commands)

    def test_unknown_or_ambiguous_step_stops_before_switch(self):
        for self.steps in ((), ("orig",), ("pnl", "PNL")):
            with self.subTest(steps=self.steps), self.assertRaises(RuntimeError):
                bind_runner_job(self.client, _MULTI, "load_context", (), {})
        self.assertNotIn("open_entity", self.commands)

    def test_bad_group_or_bad_live_page_prevents_dispatch(self):
        for self.group, self.set_status, self.returned in (
                ("", "0", None), ("-1", "0", None), ("3", "19", None),
                ("3", "0", _PAGE.format("job-a", "pnl")), ("3", "0", _PAGE.format("job-b", "edit")),
                ("3", "0", "job=job-b\nstep=pnl\n"), ("3", "0", _PAGE.format("job-b", "pnl") + "job=job-b\n")):
            with self.subTest(group=self.group, status=self.set_status, reply=self.returned):
                self.client = GenesisClient(self.transport)
                result, service = self.dispatch(_MULTI)
                self.assertFalse(result[0])
                service.assert_not_called()

    def test_request_job_in_every_argument_form_checked_before_opening(self):
        request = GoldAreaRequest("job-a", "pnl")
        place = LineCheckPlace(job="job-a", step="pnl")
        locate = LineCheckLocateRequest("width", place, job="job-b", step="pnl")
        for action, args, kwargs in (
                ("compute", (request,), {}), ("run", (), {"request": request}),
                ("load_tools", ("job-a", "pnl", "f01"), {}),
                ("load_tools", (), dict(job="job-a", step="pnl", layer="f01")),
                ("load_context", (), {"expected_editor": ("job-a", "pnl")}),
                ("clear_ruler", ("job-a", "pnl"), {}), ("close_results", (), {}),
                ("locate", (locate,), {})):
            with self.subTest(action=action), self.assertRaises(RuntimeError):
                bind_runner_job(self.client, _MULTI, action, args, kwargs)
        self.assertFalse(self.commands)
        check_request_job("job-b", "load_context", ("edit",), {"resume_keys": (("job-a", "pnl"),)})
        check_request_job("job-b", "run_if_ready", (), {})
        check_request_job("job-b", "load_tools", ("job-b", "edit", "f01"), {})
        check_request_job("job-b", "compute", (GoldAreaRequest("job-b", "edit"),), {})

    def test_single_job_uses_explicit_step_and_ignores_even_same_job_log(self):
        self.jobs = "job-b 1@host\n"
        self.client._detect_active_step_from_logs.return_value = ("job-b", "edit")
        self.group = "3"
        bind_runner_job(self.client, _AUTO, "load_context", (), {})
        self.assertEqual(self.client.resolve_context(), ("job-b", "pnl"))
        self.assertEqual(self.client.get_active_context(), ("job-b", "pnl"))
        self.assertEqual(self.client.get_active_context(live=True), ("job-b", "pnl"))
        self.client._detect_active_step_from_logs.assert_not_called()
        self.assertNotIn("open_entity", self.commands)

    def test_readonly_missing_or_stale_group_uses_entity_and_cannot_write(self):
        for hint in (None, "3"):
            self.commands.clear()
            self.group = "3"
            self.target = "job-a", "orig"
            self.client = GenesisClient(self.transport)
            with patch.object(self.client, "_detect_active_step_from_logs") as logs:
                bind_runner_job(self.client, (*_AUTO[:3], hint, "readonly_entity"), "load_context", (), {})
                self.assertEqual(self.client.resolve_context(), ("job-b", "pnl"))
                self.assertEqual(self.client.get_active_context(live=True), ("job-b", "pnl"))
                with self.assertRaises(RuntimeError):
                    self.client.resolve_context("job-b", "orig")
                with self.assertRaises(RuntimeError):
                    self.client.checked_com("sel_clear_feat")
                with self.assertRaises(RuntimeError):
                    self.client.open_step("job-b", "pnl")
                logs.assert_not_called()
            self.assertEqual(self.commands.count("display_get_conf"), int(hint is not None))
            self.assertNotIn("open_entity", self.commands)
            self.assertFalse(self.writes)

    def test_manual_switch_gets_new_group_and_verifies_it_and_cannot_follow_another_job(self):
        bind_runner_job(self.client, _MULTI, "load_context", (), {})
        self.group = "5"
        self.client.open_step("job-b", "edit")
        self.assertEqual(self.commands[-3:], ["open_entity", "set_group", "display_get_conf"])
        self.assertEqual(self.client.resolve_context(), ("job-b", "edit"))
        with self.assertRaises(RuntimeError):
            self.client.open_step("job-a", "edit")
        with self.assertRaises(RuntimeError):
            self.client.resolve_context("job-a", "edit")
        self.assertEqual(self.commands.count("open_entity"), 2)

    def test_bad_second_open_does_not_allow_cleanup_on_other_job(self):
        bind_runner_job(self.client, _MULTI, "load_context", (), {})
        self.returned = _PAGE.format("job-a", "edit")
        with self.assertRaises(RuntimeError):
            self.client.open_step("job-b", "edit")
        with self.assertRaisesRegex(RuntimeError, "已失去"):
            self.client.checked_com("sel_clear_feat")
        self.assertNotIn("sel_clear_feat", self.commands)

    def test_cross_job_params_and_live_mismatch_block_writes_before_send(self):
        bind_runner_job(self.client, _MULTI, "load_context", (), {})
        for key in ("job", "source_job", "dest_job"):
            with self.assertRaises(RuntimeError):
                self.client.checked_com("save_job", **{key: "job-a"})
        self.page = ("job-a", "pnl")
        with self.assertRaises(RuntimeError):
            self.client.get_active_context(live=True)
        for command in ("sel_clear_feat", "editor_page_close"):
            with self.assertRaisesRegex(RuntimeError, "已失去"):
                self.client.checked_com(command)
            self.assertNotIn(command, self.commands)
        self.assertNotIn("save_job", self.commands)
        self.assertFalse(self.writes)

    def test_repeated_writes_only_verify_on_group_entry_and_step_change(self):
        bind_runner_job(self.client, _MULTI, "load_context", (), {})
        for _ in range(3):
            self.client.checked_com("sel_clear_feat")
        self.assertEqual(self.commands.count("display_get_conf"), 1)
        self.client.open_step("job-b", "edit")
        for _ in range(3):
            self.client.checked_com("sel_clear_feat")
        self.assertEqual(self.commands.count("display_get_conf"), 2)
        self.assertEqual(self.writes, [("job-b", "pnl")] * 3 + [("job-b", "edit")] * 3)

    def test_read_after_same_job_step_change_cannot_override_the_selected_group(self):
        bind_runner_job(self.client, _MULTI, "load_context", (), {})
        self.page = "job-b", "edit"
        with self.assertRaisesRegex(RuntimeError, "job-b/pnl"):
            self.client.get_active_context()
        with self.assertRaisesRegex(RuntimeError, "已失去"):
            self.client.checked_com("sel_clear_feat")

    def test_async_cleanup_only_uses_verified_existing_group(self):
        self.group = "3"
        for action in ("close_results", "clear_ruler"):
            with self.subTest(action=action):
                self.client = GenesisClient(self.transport)
                self.target = "job-b", "pnl"
                bind_runner_job(self.client, _STRICT, action, self.target, {})
                self.client.open_step(*self.target)
                self.page = "job-b", "edit"
                with self.assertRaises(RuntimeError):
                    self.client.open_step("job-b", "pnl")
                self.client = GenesisClient(self.transport)
                self.target = "job-a", "pnl"
                with self.assertRaises(RuntimeError):
                    bind_runner_job(self.client, _STRICT, action, ("job-b", "pnl"), {})
        self.assertNotIn("open_entity", self.commands)
        self.assertEqual(self.commands.count("set_group"), 4)
