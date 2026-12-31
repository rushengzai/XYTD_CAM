from __future__ import annotations

import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import create_autospec, patch

from scripts.check_release import check_runner_no_qt
from xytd_cam.modules.add_mark_smt import AddMarkSmtService
from xytd_cam.modules.align_frame import AlignFrameService
from xytd_cam.modules.char_edit import CharEditService
from xytd_cam.modules.copper.dfm import CopperScriptService
from xytd_cam.modules.delete_dup_hole import DeleteDupHoleService
from xytd_cam.modules.drill.resize import DrillResizeService
from xytd_cam.modules.endhole import EndholeService
from xytd_cam.modules.fengbian import FengbianService
from xytd_cam.modules.gold_area import GoldAreaService
from xytd_cam.modules.impedance.service import ImpedanceService
from xytd_cam.modules.line_check.service import LineCheckService
from xytd_cam.modules.makedwg import MakeDwgService
from xytd_cam.modules.netlist_compare import NetlistCompareService
from xytd_cam.modules.drl.service import OutputDrlService
from xytd_cam.modules.output_dxf import OutputDxfService
from xytd_cam.modules.output_gerber import OutputGerberService
from xytd_cam.modules.output_tgz import OutputTgzService
from xytd_cam.modules.slot_add_one import SlotAddOneService
from xytd_cam.modules.stretch_edge import StretchEdgeService

from xytd_cam import app_runner
from xytd_cam.core.rpc_codec import decode_response, encode_request
from xytd_cam import contracts as dto
from tests.temp_paths import temp_dir


class RunnerDevSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = temp_dir()
        self.addCleanup(tmp.cleanup)
        self.src_dir = Path(tmp.name).resolve()

    def run_runner(self, src_dir, *, prelude=""):
        return subprocess.run(
            [sys.executable, "-c", prelude + "from xytd_cam import app_runner; raise SystemExit(app_runner.main())",
             "--dev-src", str(src_dir), "--self-check"],
            env={**os.environ, "PYTHONPATH": str(Path(app_runner.__file__).resolve().parents[1]), "PYTHONUTF8": "1"},
            capture_output=True, encoding="utf-8", timeout=15,
        )

    def test_current_sources_load_without_secrets_in_legacy_runner(self):
        src = Path(app_runner.__file__).resolve().parents[1]
        result = self.run_runner(src, prelude="import sys; sys.modules['secrets'] = None; ")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "OK")

    def test_self_check_delegates_to_disk_after_package_has_been_imported(self):
        package = self.src_dir / "xytd_cam"
        package.mkdir()
        (package / "__init__.py").write_text("VERSION = 'live source'\n", encoding="utf-8")
        (package / "app_runner.py").write_text(
            "from xytd_cam import VERSION\n"
            "def main(argv):\n"
            "    assert tuple(argv) == ('--self-check',), argv\n"
            "    print(VERSION)\n"
            "    return 0\n", encoding="utf-8",
        )

        result = self.run_runner(self.src_dir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "live source\n")
        self.assertEqual(result.stderr, "")

    def test_missing_source_directory_fails_on_stderr(self):
        missing = self.src_dir / "missing"
        result = self.run_runner(missing)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("--dev-src", result.stderr)
        self.assertIn(str(missing), result.stderr)

    def test_empty_source_directory_cannot_fall_back_to_original_runner(self):
        result = self.run_runner(self.src_dir)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("xytd_cam.app_runner", result.stderr)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = temp_dir()
        self.addCleanup(tmp.cleanup)
        self.request = Path(tmp.name) / "req.json"
        self.response = Path(tmp.name) / "res.json"
        self.args = ["--rpc", str(self.request), str(self.response)]

        logging = patch.object(app_runner, "setup_logging")
        self.setup_logging = logging.start()
        self.addCleanup(logging.stop)
        client = patch.object(app_runner, "GenesisClient", autospec=True)
        self.client = client.start()
        self.addCleanup(client.stop)

    def run_rpc(self):
        with redirect_stdout(io.StringIO()) as stdout:
            status = app_runner.main(self.args)
        self.assertEqual(stdout.getvalue(), "")
        return status

    def read_response(self):
        return decode_response(self.response.read_text(encoding="utf-8"))

    def test_self_check_passes_without_starting_genesis(self):
        with redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(app_runner.main(["--self-check"]), 0)
        self.assertEqual(stdout.getvalue(), "OK\n")
        self.assertEqual(stderr.getvalue(), "")
        self.client.assert_not_called()
        self.setup_logging.assert_not_called()

    def test_self_check_reports_missing_service_method(self):
        with patch("xytd_cam.modules.makedwg.service.MakeDwgService", object), redirect_stdout(
            io.StringIO(),
        ) as stdout, redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(app_runner.main(["--self-check"]), 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("makedwg 缺少动作 load_context", stderr.getvalue())
        self.client.assert_not_called()

    @staticmethod
    def _dispatch_cases(job, step, output):
        cases = (
            ("makedwg", MakeDwgService, "",
             dto.MakeDwgRequest(job, step, ("ct",)),
             {"export_dwg": (dto.MakeDwgExportRequest(job, step, "dwg", output),),
              "preview_layout": (dto.MakeDwgRequest(job, step, ("ct",)),)}),
            ("makedwg_smt", MakeDwgService, "",
             dto.MakeDwgRequest(job, step, ("gw-gtp",), frame_variant="smt"),
             {"export_dwg": (dto.MakeDwgExportRequest(job, step, "pnl-smt", output, frame_variant="smt"),),
              "preview_layout": (dto.MakeDwgRequest(job, step, ("gw-gtp",), frame_variant="smt"),)}),
            ("fengbian_pnl", FengbianService, "pnl", dto.FengbianRequest(job, step, "pnl"), {}),
            ("fengbian_mesh_pnl", FengbianService, "mesh_pnl", dto.FengbianRequest(job, step, "mesh_pnl"), {}),
            ("fengbian_vent_pnl", FengbianService, "vent_pnl",
             dto.FengbianRequest(job, step, "vent_pnl", (("gtl", "135"),), True), {}),
            ("fengbian_complex", FengbianService, "complex",
             dto.FengbianRequest(job, step, "complex", layer_styles=(("gtl", "mesh"),)), {}),
            ("fengbian_set", FengbianService, "set", dto.FengbianRequest(job, step, "set"), {}),
            ("output_tgz", OutputTgzService, "", dto.OutputTgzRequest(job, output), {}),
            ("output_dxf", OutputDxfService, "",
             dto.OutputDxfRequest(job, step, output, (dto.DxfLayerOption("ct"),)), {}),
            ("output_gerber", OutputGerberService, "",
             dto.OutputGerberRequest(job, step, output, (dto.GerberLayerOption("ct"),)), {}),
            ("output_drl", OutputDrlService, "",
             dto.OutputDrlRequest(job, step, output, ("drl",), board_layers=("drl", "aux"), manual_omissions=("aux",)),
             {"empty_drill_layers": (dto.OutputDrlRequest(job, step, output, ("drl", "aux")),)}),
            ("netlist_compare", NetlistCompareService, "",
             dto.NetlistCompareRequest(job, "orig", "edit"), {}),
            ("endhole", EndholeService, "", None,
             {"load_tools": (job, step, "drl"), "apply": (dto.EndholeRequest(job, step, "drl"),)}),
            ("align_frame", AlignFrameService, "", dto.AlignFrameRequest(job, step), {}),
            ("add_mark_smt", AddMarkSmtService, "", dto.AddMarkSmtRequest(job, step), {}),
            ("stretch_edge", StretchEdgeService, "", dto.StretchEdgeRequest(job, step, "ct"), {}),
            ("impedance_adjust", ImpedanceService, "",
             dto.ImpedanceRequest(job, step, "diff", "selected", 55, 95),
             {"locate": (dto.ImpedancePlace(job, step, "diff", 12., 3.4, "此段仅改宽"),)}),
            ("char_edit", CharEditService, "", dto.CharEditRequest(job, step, "gto"),
             {"inspect_selection": (dto.CharEditRequest(job, step), step, "gto:0")}),
            ("gold_area", GoldAreaService, "", None,
             {"compute": (dto.GoldAreaRequest(job, step),)}),
            ("slot_add_one", SlotAddOneService, "", None,
             {"load_tools": (job, step, "f01"),
              "apply": (dto.SlotAddOneRequest(job, step, ("f01",)),)}),
            ("delete_dup_hole", DeleteDupHoleService, "",
             dto.DeleteDupHoleRequest(job, step, ("f01",)), {}),
            ("drill_resize", DrillResizeService, "", None,
             {"load_tools": (job, step, "f01"),
              "locate": (dto.DrillAnalysisRequest(job, step, "f01"),),
              "clear_ruler": (job, step, ""),
              "apply": (dto.DrillResizeRequest(job, step, (dto.DrillResizePick("f01", 1),)),)}),
            ("line_check", LineCheckService, "",
             dto.LineCheckRequest(job, step, ("GTL",)),
             {"locate": (dto.LineCheckLocateRequest(
                 "spacing", dto.LineCheckPlace("c2c", "gtl", "7.5498", "16.3389")),),
              "close_results": (job, step),
              "clear_ruler": (job, step, "")}),
        )
        from xytd_cam.modules.origin.geometry import OriginGeometryService
        from xytd_cam.modules.origin.operations import OriginOperationsService
        cases += (("analyze_width_spacing", LineCheckService, "",
                   dto.LineCheckRequest(job, step, ("top.art",)),
                   {"locate": (dto.LineCheckLocateRequest("spacing", dto.LineCheckPlace()),),
                    "close_results": (job, step),
                    "clear_ruler": (job, step, "")}),)
        for name in dto.COPPER_TOOLS:
            request = dto.CopperRequest(job, step, name, "whole", "gtl", ("gtl",))
            cases += ((name, CopperScriptService, "", request, {}),)
        for name in (*dto.GEOMETRY_TOOLS, *dto.OPERATION_TOOLS):
            request = dto.OriginRequest(job, step, name)
            cls = OriginGeometryService if name in dto.GEOMETRY_TOOLS else OriginOperationsService
            cases += ((name, cls, "", request, {"preview": (request,), "locate": (request,)}),)
        return cases

    def test_dispatches_all_allowed_tools_and_actions_and_keeps_stdout_clear(self):
        job, step, output = "工单", "pnl", "D:/导出"
        cases = self._dispatch_cases(job, step, output)
        self.assertEqual(set(app_runner.TOOL_SPECS), {case[0] for case in cases})
        for tool_id, service_type, mode, run_request, extra in cases:
            tool = app_runner.TOOL_SPECS[tool_id]
            self.assertIs(tool.service, service_type)
            actions = {"load_context": (), **extra}
            if mode:
                actions["run_if_ready"] = ()
            if run_request is not None:
                actions["run"] = (run_request,)
            self.assertEqual(set(tool.actions), set(actions))

            for action, args in actions.items():
                with self.subTest(tool=tool_id, action=action):
                    kwargs = {}
                    if action == "load_context" and tool_id in ("align_frame", "add_mark_smt", "stretch_edge", "char_edit"):
                        kwargs["step"] = "edit"
                    self.request.write_text(encode_request(tool_id, action, args, kwargs), encoding="utf-8")
                    self.client.reset_mock()
                    self.setup_logging.reset_mock()
                    factory = create_autospec(service_type)
                    method = getattr(factory.return_value, action)
                    result = (job, True, action)
                    if tool_id == "drill_resize" and action == "load_context":
                        place = dto.DrillGapPlace("f01", "1.txt", "0", "1", "0.2", "1", 200.)
                        result = dto.DrillResizeContext(job, step, min_gap_place=place)
                    method.return_value = result
                    with patch(f"{tool.module}.{tool.class_name}", factory):
                        self.assertEqual(self.run_rpc(), 0)
                    self.assertEqual(self.read_response(), (True, result, "", ""))
                    self.setup_logging.assert_called_once_with()
                    options = {"mode": mode} if mode else {}
                    if tool_id in (*dto.GEOMETRY_TOOLS, *dto.OPERATION_TOOLS, *dto.COPPER_TOOLS):
                        options = {"action": tool_id}
                    elif tool_id == "analyze_width_spacing":
                        options = {"origin": True}
                    elif tool_id == "makedwg_smt":
                        options = {"frame_variant": "smt"}
                    factory.assert_called_once_with(self.client.return_value, **options)
                    method.assert_called_once_with(*args, **kwargs)
                    self.client.return_value.close.assert_called_once_with()

    def test_service_failure_closes_client_and_atomically_writes_error(self):
        self.request.write_text(encode_request("makedwg", "load_context"), encoding="utf-8")
        self.response.write_text("原响应", encoding="utf-8")
        tool = app_runner.TOOL_SPECS["makedwg"]
        factory = create_autospec(tool.service)
        factory.return_value.load_context.side_effect = RuntimeError("没有编辑器")
        expected = (False, None, "RuntimeError", "没有编辑器")
        real_replace = os.replace

        def replace(source, target):
            self.client.return_value.close.assert_called_once_with()
            self.assertEqual(source, self.response.with_suffix(".json.tmp"))
            self.assertEqual(target, self.response)
            self.assertEqual(self.response.read_text(encoding="utf-8"), "原响应")
            self.assertEqual(decode_response(source.read_text(encoding="utf-8")), expected)
            real_replace(source, target)

        with patch(f"{tool.module}.{tool.class_name}", factory), patch.object(
            app_runner.os, "replace", side_effect=replace,
        ) as atomic_replace, self.assertLogs(app_runner.__name__, "ERROR"):
            self.assertEqual(self.run_rpc(), 0)
        atomic_replace.assert_called_once()
        self.assertEqual(self.read_response(), expected)
        self.assertFalse(self.response.with_suffix(".json.tmp").exists())

    def test_business_result_ok_false_survives_successful_rpc(self):
        request = dto.MakeDwgRequest("job", "pnl", ())
        self.request.write_text(encode_request("makedwg", "run", (request,)), encoding="utf-8")
        result = dto.MakeDwgResult(False, message="未选择任何图层")
        tool = app_runner.TOOL_SPECS["makedwg"]
        factory = create_autospec(tool.service)
        factory.return_value.run.return_value = result
        with patch(f"{tool.module}.{tool.class_name}", factory):
            self.assertEqual(self.run_rpc(), 0)
        self.assertEqual(self.read_response(), (True, result, "", ""))

    def test_unknown_tools_and_actions_are_rejected_before_starting_genesis(self):
        for tool_id, action, message in (
            ("recorder", "load_context", "未知的 RPC 工具"),
            ("drill_big_small", "run", "未知的 RPC 工具"),
            ("netlist_legacy", "run", "未知的 RPC 工具"),
            ("makedwg", "__getattribute__", "不支持 RPC 动作"),
            ("endhole", "run", "不支持 RPC 动作"),
            ("output_dxf", "export_dwg", "不支持 RPC 动作"),
        ):
            with self.subTest(tool=tool_id, action=action), self.assertLogs(app_runner.__name__, "ERROR"):
                self.request.write_text(encode_request(tool_id, action), encoding="utf-8")
                self.assertEqual(self.run_rpc(), 0)
                ok, result, error_type, detail = self.read_response()
                self.assertEqual((ok, result, error_type), (False, None, "ValueError"))
                self.assertIn(message, detail)
        self.client.assert_not_called()

    def test_malformed_request_is_reported_without_starting_genesis(self):
        self.request.write_text("{", encoding="utf-8")
        with self.assertLogs(app_runner.__name__, "ERROR"):
            self.assertEqual(self.run_rpc(), 0)
        self.assertEqual(self.read_response()[:3], (False, None, "JSONDecodeError"))
        self.client.assert_not_called()

    def test_script_entry_logs_rpc_failure_to_application_log(self):
        self.request.write_text("invalid", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, app_runner.__file__, *self.args],
            env={**os.environ, "XYTD_LOG_DIR": str(self.request.parent), "PYTHONUTF8": "1"},
            capture_output=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.read_response()[0])
        logs = list(self.request.parent.glob("xytd_cam_*.log"))
        self.assertEqual(len(logs), 1, result.stderr)
        text = logs[0].read_text(encoding="utf-8")
        self.assertIn("ERROR xytd_cam.app_runner 执行 RPC 请求失败", text)
        self.assertIn("Traceback", text)

    def test_failed_atomic_replace_returns_one_and_cleans_pending_file(self):
        self.request.write_text(encode_request("makedwg", "load_context"), encoding="utf-8")
        tool = app_runner.TOOL_SPECS["makedwg"]
        factory = create_autospec(tool.service)
        factory.return_value.load_context.return_value = None
        with patch(f"{tool.module}.{tool.class_name}", factory), patch.object(
            app_runner.os, "replace", side_effect=PermissionError("无法替换响应"),
        ), self.assertLogs(app_runner.__name__, "ERROR"):
            self.assertEqual(self.run_rpc(), 1)
        self.assertFalse(self.response.exists())
        self.assertFalse(self.response.with_suffix(".json.tmp").exists())
        self.client.return_value.close.assert_called_once_with()

    def test_invalid_response_path_returns_one(self):
        self.request.write_text(encode_request("recorder", "load_context"), encoding="utf-8")
        self.args[-1] = "."
        with self.assertLogs(app_runner.__name__, "ERROR"):
            self.assertEqual(self.run_rpc(), 1)

    def test_invalid_cli_uses_only_stderr_and_returns_two(self):
        for args in ([], ["makedwg", "--preview"], ["--help"], ["--rpc", "req"], ["--rpc", "req", "res", "extra"],
                     ["--rpc", "--self-check", "res"], ["--self-check", "extra"]):
            with self.subTest(args=args), redirect_stdout(
                io.StringIO(),
            ) as stdout, redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(app_runner.main(args), 2)
                self.assertEqual(stdout.getvalue(), "")
                self.assertIn("--rpc", stderr.getvalue())
        self.client.assert_not_called()
        self.setup_logging.assert_not_called()

    def test_static_runner_imports_are_headless(self):
        result = check_runner_no_qt(Path(app_runner.__file__).resolve().parents[2])
        self.assertTrue(result.ok, result.detail)
