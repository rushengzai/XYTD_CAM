"""从工作台窗口到 Runner 管道模拟 E105，裸查询始终滞留在 alpha/edit。"""

import os
import subprocess
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam import app_runner
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.genesis_session import GenesisInstance
from xytd_cam.core.genesis_session import EditorWindows
from xytd_cam.core.job_scope import _mode
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, RpcError, create_rpc_service
from xytd_cam.core.rpc_codec import decode_request
from xytd_cam.modules.align_frame import AlignFrameService
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.modules.origin.operations import OriginOperationsService
from xytd_cam.contracts import (
    RPC_TOOL_POLICIES,
    AlignFrameContext, AlignFrameRequest, AlignFrameResult, FengbianRequest, FengbianResult,
    LineCheckRequest, LineCheckResult, MakeDwgRequest, OriginRequest, OriginResult,
)
from tests.temp_paths import temp_dir


_PAGE = ("job={}\nstep={}\nlayers=gko;\nx1=0\ny1=0\nx2=10\ny2=20\n"
         "width=on\nsr=no\nprofile=yes\nnegative=no\n")
_MATRIX = ("set gROWname = ('gko' 'gw-gtp' 'tmp+++' 'gtl')\n"
           "set gROWlayer_type = ('document' 'solder_paste' 'document' 'signal')\n"
           "set gROWcontext = ('board' 'board' 'misc' 'board')\n"
           "set gROWside = ('none' 'top' 'none' 'top')\n")
_STEPS = ("edit", "pnl", "set")
_PREVIEW = MakeDwgRequest("alpha", "edit", ("gw-gtp",), add_frame=False, frame_variant="smt")


class StepSwitchContextTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(temp_dir()))
        self.enterContext(patch.dict(os.environ, GENESIS_DIR=str(self.root), XYTD_GENESIS_LOG_DIR=str(self.root),
                                     JOB="alpha", STEP="edit", XYTD_THEME_PREFS_PATH=str(self.root / "prefs.json")))
        self.log = self.root / "log-genflex186a1.42"
        born = int((datetime(2026, 12, 28, 19).timestamp() + 11644473600) * 10_000_000)
        self.instance = GenesisInstance("1@LOCAL", 1, "get.exe", 42, born)
        self.jobs = ("alpha",)
        self.groups = {}
        self.default = ("alpha", "edit")
        self.routes, self.commands, self.probes, self.geometry = [], [], [], []
        gateway = GatewayClient(self.root / "gateway.exe")
        gateway._run = self.gateway_command
        self.bridge = GenesisRpcBridge(gateway, lambda: self.root / "runner.exe", self.root)
        self.enterContext(patch("xytd_cam.core.gateway_client.local_instance", side_effect=lambda *_: self.instance))
        self.enterContext(patch("xytd_cam.core.genesis_session.editor_windows", side_effect=self.windows))
        self.enterContext(patch("xytd_cam.core.rpc_bridge._dev_src_dir", return_value=None))
        self.enterContext(patch.object(app_runner, "setup_logging"))
        self.enterContext(patch.object(GenesisClient, "_detect_active_step_from_logs",
                                       side_effect=AssertionError("Runner 不应自行重选 Step")))
        self.enterContext(patch.object(AlignFrameService, "_inspect", side_effect=self.inspect_frame))
        self.open_page("2", "edit")

    def windows(self, instance):
        self.assertEqual(instance, self.instance)
        return EditorWindows((100, 11, 17), frozenset(int(g) + 20 for g in self.groups), frozenset())

    def record(self, *commands):
        with self.log.open("a", encoding="ascii") as stream:
            for command in commands:
                stream.write("***********COMMAND    28Dec2026.200113.967 GFX 42 1 03.05 Windows\n")
                stream.write(command + "\n")

    def open_page(self, group, step, job="alpha"):
        self.groups[group] = job, step
        self.record(f"open_entity,job={job},type=step,name={step} (-1)", f"units,type=inch ({group})",
                    f"set_group,group={group} (-1)")

    def close_page(self, group):
        del self.groups[group]
        self.record(f"editor_page_close ({group})")

    def inspect_frame(self, job, step, frame):
        return AlignFrameContext(job, step, frame, ready=True, steps=_STEPS), None, {}

    def info(self, args):
        if args.endswith("STEPS_LIST"):
            return "set gSTEPS_LIST = (" + " ".join(map(repr, _STEPS)) + ")\n"
        if "-t matrix" in args:
            return _MATRIX
        self.geometry.append(args)
        if args.endswith("EXISTS"):
            return "set gEXISTS = no\n"
        if args.endswith("PROF_LENGTH"):
            return "set gPROF_LENGTH = 0\n"
        if args.endswith("FEAT_HIST"):
            return "set gFEAT_HISTtotal = 1\nset gFEAT_HISTline = 1\nset gFEAT_HISTarc = 0\n"
        if args.endswith("LIMITS"):
            return "set gLIMITSxmin = 0\nset gLIMITSxmax = 10\nset gLIMITSymin = 0\nset gLIMITSymax = 20\n"
        if args.endswith("FEATURES"):
            return "#L 0 0 10 0 r1 P 0\n"
        self.fail(args)

    def query(self, name, fields, page):
        if name == "list_open_jobs":
            reply = "".join(f"{job} {self.instance.session}\n" for job in self.jobs)
        elif name == "info":
            reply = self.info(fields["args"].strip())
        elif name == "display_get_conf":
            reply = _PAGE.format(*page)
        else:
            self.fail(name)
        path = Path(fields.get("out_file") or fields["file"])
        self.assertTrue(path.resolve().is_relative_to(self.root))
        path.write_text(reply, encoding="ascii")

    def send(self, line):
        kind, command = line.split(" ", 1)
        if kind.endswith(("VOF", "VON")):
            return
        name, *fields = command.split(",")
        params = dict(item.split("=", 1) for item in fields)
        self.commands.append(name)
        status, answer = "0", ""
        if name == "set_group":
            self.assertTrue(kind.endswith("AUX"))
            if params["group"] in self.groups:
                self.page = self.groups[params["group"]]
            else:
                status = "19"
        elif name == "open_entity":
            answer = str(max(map(int, self.groups), default=0) + 1)
            self.groups[answer] = params["job"], params["name"]
        elif name == "delete_unused_sym":
            self.assertEqual((params["job"], self.page), (self.routes[-1][1], self.routes[-1][1:3]))
        elif name == "get_work_layer":
            answer = "gko"
        else:
            self.query(name, params, self.page)
        self.pipe.recv_line.side_effect = [status, answer]

    def gateway_command(self, session, command="", *, timeout):
        if session == "WHO":
            return subprocess.CompletedProcess([], 0, self.instance.session, "")
        self.assertEqual(session, self.instance.session)
        if command.startswith("COM script_run,"):
            req, res = map(Path, command.partition("--rpc ")[2].split())
            tool, action, _, kwargs = decode_request(req.read_text("utf-8"))
            route = kwargs["_job_scope"]
            self.routes.append(route)
            if tool.startswith("makedwg") and action == "load_context":
                self.assertEqual(kwargs["expected_editor"], route[1:3])
            self.page = self.default
            self.pipe = Mock()
            self.pipe.send_line.side_effect = self.send
            self.client = GenesisClient(self.pipe, log_dir=self.root)
            self.record("script_run,name=runner.exe (-1)")
            with patch.object(app_runner, "GenesisClient", return_value=self.client):
                self.assertEqual(app_runner._dispatch_rpc(req, res, Mock()), 0)
            self.record("origin_on (-1)", "set_group,group=2 (-1)", "display_get_conf,file=default (2)")
        else:
            name, *fields = command.removeprefix("COM ").split(",")
            if name == "display_get_conf":
                self.probes.append(self.default)
            self.query(name, dict(field.split("=", 1) for field in fields), self.default)
        return subprocess.CompletedProcess([], 0, "0", "")

    def window(self, tool="align_frame"):
        service = create_rpc_service(tool, self.bridge, interactive=True)
        self.assertEqual(service._job_options(), ())
        return service

    def preview(self, window, request=_PREVIEW):
        self.geometry.clear()
        result = window.preview_layout(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.routes[-1][1:3], (request.job, request.step))
        self.assertEqual(self.routes[-1][-1], "readonly_entity")
        self.assertTrue(self.geometry)
        for query in self.geometry:
            self.assertIn(f"-e {request.job}/{request.step}", query)

    def test_all_load_routes_and_fengbian_execution(self):
        readonly = set("""
            output_tgz output_dxf output_gerber output_drl
            prepare_origin zero_point tidy_outline build_profile construct_pads copy_edit
            endhole slot_add_one delete_dup_hole line_check analyze_width_spacing
            align_frame add_mark_smt gold_area fengbian_vent_pnl fengbian_complex
            fengbian_set fengbian_pnl fengbian_mesh_pnl netlist_compare
            linear_separate surface_separate copper_to_mesh mesh_to_copper
            fill_gap teardrop chamfer smooth_copper
        """.split())
        self.assertEqual(len(readonly), 32)
        self.assertEqual({tool for tool, policy in RPC_TOOL_POLICIES.items() if policy.readonly_load}, readonly)
        for tool in sorted(readonly):
            with self.subTest(tool=tool):
                self.assertEqual(_mode(tool, "load_context"), "readonly_entity")
                self.assertEqual(_mode(tool, "run"), "editor")
                if tool.startswith("fengbian_"):
                    self.assertEqual(_mode(tool, "run_if_ready"), "editor")
                context = self.window(tool).load_context()
                self.assertEqual(self.routes[-1][-1], "readonly_entity")
                self.assertFalse(self.client.communication_failed)
                self.assertNotIn("只读实体查询禁止", getattr(context, "error_message", ""))
        self.assertNotIn("open_entity", self.commands)
        self.assertNotIn("get_work_layer", self.commands)
        for tool in ("char_edit", "stretch_edge", "makedwg", "makedwg_smt", "drill_resize"):
            self.assertEqual(_mode(tool, "load_context"), "editor", tool)
        for tool in ("select_pad", "delete_plus_layers"):
            self.assertEqual(_mode(tool, "load_context"), "strict_existing", tool)

    def test_locked_drawing_rejects_local_step_change_before_restoring_progress(self):
        from xytd_cam.ui.tools.makedwg_progress import _MakedwgProgress

        drawing = create_rpc_service("makedwg_smt", self.bridge, interactive=True)
        drawing._lock_target("alpha", "edit")
        context = drawing.load_context()
        window = Mock(_service=drawing, _context=context)
        _MakedwgProgress._on_step_changed(window, "set")
        window.sync_step_combo.assert_called_once_with(window.step_combo, context.steps, "edit")
        window._restore_progress.assert_not_called()
        self.assertEqual(drawing._job_scope.step, "edit")

    def test_single_job_new_step_beats_stale_default(self):
        self.close_page("2")
        self.open_page("3", "pnl")
        context = self.window().load_context()
        self.assertTrue(context.ready, context.error_message)
        self.assertEqual((context.job, context.step), ("alpha", "pnl"))
        self.assertEqual(self.routes, [("1@LOCAL", "alpha", "pnl", "3", "readonly_entity")])
        self.assertEqual(self.probes, [])
        self.assertNotIn("open_entity", self.commands)

    @patch(__name__ + "._STEPS", (*_STEPS, "orig"))
    def test_unbound_set_routes_to_set_even_when_default_is_orig(self):
        self.close_page("2")
        self.default = ("alpha", "orig")
        self.groups.update({"0": self.default, "2": ("alpha", "set")})
        self.record("open_entity,job=alpha,type=step,name=set (-1)", "disp_on (-1)", "origin_on (-1)",
                    "list_open_jobs (-1)", "info (-1)")
        context = self.window("makedwg_smt").load_context()
        self.assertEqual((context.job, context.step), ("alpha", "set"))
        self.assertEqual(self.routes, [("1@LOCAL", "alpha", "set", None, "editor")])
        self.assertEqual(self.page, ("alpha", "set"))
        self.assertFalse(self.probes)
        self.record("zoom_home (2)")
        self.assertEqual(self.window().load_context().step, "set")
        self.assertEqual(self.routes[-1][2:4], ("set", "2"))
        self.assertFalse(self.probes)

    def test_script_opened_pnl_becomes_target_only_after_user_interaction(self):
        self.groups["4"] = "alpha", "pnl"
        self.record("script_run,name=setup.exe (-1)", "open_entity,job=alpha,type=step,name=pnl (-1)",
                    "set_group,group=4 (-1)", "add_pad (4)", "origin_on (-1)", "set_group,group=2 (-1)")
        self.assertEqual(self.window().load_context().step, "edit")
        self.record("filter_area_strt (4)")
        self.assertEqual(self.window().load_context().step, "pnl")
        self.assertEqual([route[2:4] for route in self.routes], [("edit", "2"), ("pnl", "4")])
        self.assertFalse(self.probes)
        self.assertNotIn("open_entity", self.commands)

    def test_e105_external_display_query_reset_does_not_steal_pnl_focus(self):
        self.open_page("3", "pnl")
        # 同一毫秒内的外部查询和内部复位，前面没有 script_run 或 origin_on。
        self.record("display_get_conf,file=C:/tmp/live.conf (-1)", "set_group,group=2 (-1)")
        context = self.window("align_frame").load_context()
        self.assertTrue(context.ready, context.error_message)
        self.assertEqual((context.job, context.step), ("alpha", "pnl"))
        self.assertEqual(self.routes, [("1@LOCAL", "alpha", "pnl", "3", "readonly_entity")])
        self.assertEqual(self.page, ("alpha", "pnl"))
        self.assertFalse(self.probes)
        self.assertNotIn("open_entity", self.commands)

    def test_e105_open_entity_alone_reactivates_existing_edit_group(self):
        self.close_page("2")
        self.open_page("0", "edit")
        self.open_page("1", "pnl")
        self.assertEqual(self.window("align_frame").load_context().step, "pnl")
        # 两页保持打开。激活已有页面时，E105 不再写 units 或 set_group。
        self.record("open_entity,job=alpha,type=step,name=edit,iconic=no (-1)")
        drawing = self.window("makedwg_smt").load_context()
        self.assertEqual((drawing.job, drawing.step), ("alpha", "edit"))
        self.assertIn("delete_unused_sym", self.commands)
        frame = self.window("align_frame").load_context()
        self.assertTrue(frame.ready, frame.error_message)
        self.assertEqual((frame.job, frame.step), ("alpha", "edit"))
        self.assertEqual(self.routes, [
            ("1@LOCAL", "alpha", "pnl", "1", "readonly_entity"),
            ("1@LOCAL", "alpha", "edit", "0", "editor"),
            ("1@LOCAL", "alpha", "edit", "0", "readonly_entity"),
        ])
        self.assertEqual(self.commands.count("set_group"), 3)
        self.assertFalse(self.probes)
        self.assertNotIn("open_entity", self.commands)

    def test_interactive_window_without_picker_discovers_its_own_target_on_first_load(self):
        first = create_rpc_service("align_frame", self.bridge, interactive=True)
        second = create_rpc_service("align_frame", self.bridge, interactive=True)
        self.assertEqual(first.load_context().step, "edit")
        self.open_page("3", "pnl")
        self.assertEqual(second.load_context().step, "pnl")
        self.assertIsNot(first._job_scope, second._job_scope)
        self.assertEqual((first._job_scope.group, second._job_scope.group), ("2", "3"))
        self.assertEqual([route[2:4] for route in self.routes], [("edit", "2"), ("pnl", "3")])
        self.assertFalse(self.probes)

    def test_two_windows_and_remote_errors_leave_both_targets_usable(self):
        drawing = self.window("makedwg_smt")
        self.assertEqual(drawing.load_context().step, "edit")
        self.assertIn("delete_unused_sym", self.commands)
        self.open_page("3", "pnl")
        frame = self.window()
        self.assertEqual(frame.load_context().step, "pnl")
        with patch("logging.Logger.exception"):
            with patch.object(AlignFrameService, "run", side_effect=ValueError("对齐失败")):
                with self.assertRaisesRegex(RpcError, "对齐失败"):
                    frame.run(AlignFrameRequest("alpha", "pnl"))
            self.preview(drawing)
            with patch.object(MakeDwgService, "preview_layout", side_effect=ValueError("排版失败")):
                with self.assertRaisesRegex(RpcError, "排版失败"):
                    drawing.preview_layout(_PREVIEW)
        self.assertTrue(frame._job_scope.loaded and drawing._job_scope.loaded)
        self.preview(drawing)
        self.assertEqual(frame._job_scope.step, "pnl")

    def test_interactions_choose_latest_expanded_group_across_script_noise(self):
        self.open_page("3", "pnl")
        for group, step in (("3", "pnl"), ("2", "edit"), ("3", "pnl"), ("2", "edit")):
            self.record(f"zoom_area,x1=0 ({group})", "script_run,name=cleanup.exe (-1)",
                        "open_entity,job=alpha,type=step,name=pnl (-1)", "set_group,group=8 (-1)",
                        "work_layer,name=gko (8)", "origin_on (-1)", "set_group,group=2 (-1)")
            self.assertEqual(self.window().load_context().step, step)
            self.assertEqual(self.routes[-1][3], group)
        self.assertFalse(self.probes)

    def test_close_and_reopen_same_name_uses_new_group(self):
        window = self.window()
        self.assertEqual(window.load_context().step, "edit")
        self.close_page("2")
        self.open_page("9", "edit")
        self.assertEqual(window.load_context().step, "edit")
        self.assertEqual(self.routes[-1][3], "9")
        self.assertNotIn("open_entity", self.commands)

    def test_failed_refresh_does_not_commit_an_unverified_target(self):
        drawing = self.window("makedwg_smt")
        drawing.load_context()
        self.open_page("3", "pnl")
        with (patch.object(MakeDwgService, "load_context", side_effect=ValueError("模拟加载失败")),
              patch("logging.Logger.exception"), self.assertRaisesRegex(RpcError, "模拟加载失败")):
            drawing.load_context()
        self.assertEqual(self.routes[-1][2:4], ("pnl", "3"))
        self.assertEqual((drawing._job_scope.step, drawing._job_scope.group), ("edit", "2"))
        self.preview(drawing)
        self.assertEqual(drawing.load_context().step, "pnl")

    def test_refresh_follows_new_step_and_dropdown_updates_only_its_window(self):
        frame = self.window()
        self.assertEqual(frame.load_context().step, "edit")
        self.open_page("3", "pnl")
        self.assertEqual(frame.load_context().step, "pnl")
        self.assertEqual(frame.load_context(step="edit").step, "edit")
        with patch.object(AlignFrameService, "run", return_value=AlignFrameResult(True)):
            self.assertTrue(frame.run(AlignFrameRequest("alpha", "edit")).ok)
        self.assertEqual(self.page, ("alpha", "edit"))
        self.assertEqual(self.routes[-1][2:], ("edit", "2", "editor"))
        drawing = self.window("makedwg_smt")
        context = drawing.load_context()
        self.assertEqual(context.step, "pnl")
        drawing._select_drawing_step(replace(context, step="edit"))
        self.preview(drawing)
        self.assertEqual(self.routes[-1][3], "2")

    def test_multiple_jobs_automatic_refresh_manual_fallback_and_cross_job_writes(self):
        frame = self.window()
        frame.load_context()
        self.jobs = ("alpha", "beta")
        self.open_page("5", "pnl", "beta")
        self.assertEqual(frame.load_context().job, "beta")
        self.assertEqual(self.routes[-1][1:4], ("beta", "pnl", "5"))
        before = len(self.routes)
        with self.assertRaises(RpcError):
            frame.run(AlignFrameRequest("alpha", "pnl"))
        self.assertEqual(len(self.routes), before)
        self.log.write_text("", encoding="ascii")
        self.default = "closed", "edit"
        manual = create_rpc_service("align_frame", self.bridge, interactive=True)
        self.assertEqual(manual._job_options(), tuple((job, _STEPS) for job in self.jobs))
        manual._choose_job("alpha", "edit")
        self.assertEqual(manual.load_context().job, "alpha")
        self.assertEqual(frame._job_scope.job, "beta")
        with patch.object(AlignFrameService, "run", side_effect=self.try_foreign_writes):
            self.assertTrue(manual.run(AlignFrameRequest("alpha", "edit")).ok)
        self.assertNotIn("copy_layer", self.commands)

    def try_foreign_writes(self, request):
        self.assertEqual(self.page, ("alpha", "edit"))
        for key in ("job", "source_job", "dest_job"):
            with self.assertRaises(RuntimeError):
                self.client.checked_com("copy_layer", **{key: "beta"})
        return AlignFrameResult(True)

    def test_current_page_operations_block_until_refresh(self):
        self.open_page("3", "pnl")
        for tool, action in (("select_pad", "run"), ("delete_plus_layers", "preview"),
                             ("delete_plus_layers", "run")):
            with self.subTest(tool=tool, action=action):
                self.record("pan_left (2)")
                window = self.window(tool)
                self.assertEqual(window.load_context().step, "edit")
                request = OriginRequest("alpha", "edit", tool)
                before = len(self.routes)
                self.record("work_layer,name=gko (3)")
                with self.assertRaisesRegex(RpcError, "pnl.*edit.*刷新"):
                    getattr(window, action)(request)
                self.assertEqual(len(self.routes), before)
                self.assertTrue(window._job_scope.loaded)
                self.assertEqual(window.load_context().step, "pnl")
                with patch.object(OriginOperationsService, action, return_value=OriginResult(True)):
                    self.assertTrue(getattr(window, action)(replace(request, step="pnl")).ok)
                self.assertEqual(self.routes[-1][2:], ("pnl", "3", "strict_existing"))
        self.assertNotIn("open_entity", self.commands)

    def test_deleted_page_cannot_use_the_confirmation_after_refresh(self):
        window = self.window("delete_plus_layers")
        window.load_context()
        request = OriginRequest("alpha", "edit", "delete_plus_layers", layers=("tmp+++",))
        with patch.object(OriginOperationsService, "_deletion_version", return_value="fixed"):
            preview = window.preview(request)
        self.assertTrue(preview.ok and preview.token, preview.message)
        confirmed = replace(request, confirmed=True, token=preview.token)
        self.close_page("2")
        before = len(self.routes)
        with self.assertRaises(RpcError):
            window.run(confirmed)
        self.assertEqual(len(self.routes), before)
        self.open_page("9", "edit")
        window.load_context()
        with self.assertRaisesRegex(RpcError, "预览"):
            window.run(confirmed)
        self.assertEqual(len(self.routes), before + 1)
        self.assertNotIn("open_entity", self.commands)

    def test_preview_closed_target_is_entity_only(self):
        drawing = self.window("makedwg_smt")
        drawing.load_context()
        self.close_page("2")
        self.commands.clear()
        self.preview(drawing)
        self.assertNotIn("open_entity", self.commands)
        self.assertNotIn("delete_unused_sym", self.commands)

    def test_fengbian_set_uses_live_inventory_for_context_without_steps_field(self):
        window = self.window("fengbian_set")
        context, result = window.run_if_ready()
        self.assertIsNone(result)
        self.assertFalse(hasattr(context, "steps"))
        self.assertEqual((context.job, context.step), ("alpha", "set"))
        self.assertEqual((window._job_scope.step, window._job_scope.group), ("set", None))
        with patch("xytd_cam.modules.fengbian.FengbianService.run", return_value=FengbianResult(True, "set")):
            self.assertTrue(window.run(FengbianRequest("alpha", "set", "set")).ok)
        self.assertEqual(self.routes[-1][2:], ("set", None, "editor"))
        self.assertEqual(self.page, ("alpha", "set"))

    def test_line_check_preferred_step_becomes_the_execution_target(self):
        self.open_page("3", "pnl")
        self.record("zoom_home (2)")
        window = self.window("line_check")
        with patch("xytd_cam.modules.line_check.service.LineCheckService._empty_layer", return_value=False):
            context = window.load_context(preferred_step="PNL")
        self.assertFalse(context.error_message)
        self.assertEqual((context.job, context.step, context.layers), ("alpha", "pnl", ("gtl",)))
        self.assertEqual((window._job_scope.step, window._job_scope.group), ("pnl", "3"))
        with patch("xytd_cam.modules.line_check.service.LineCheckService.run", return_value=LineCheckResult(True)):
            self.assertTrue(window.run(LineCheckRequest("alpha", "pnl", context.layers)).ok)
        self.assertEqual(self.routes[-1][2:], ("pnl", "3", "editor"))
        self.assertEqual(self.page, ("alpha", "pnl"))
        self.assertNotIn("open_entity", self.commands)
