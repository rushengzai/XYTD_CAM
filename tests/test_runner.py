from __future__ import annotations

import unittest
from unittest.mock import DEFAULT, Mock, patch

from xytd_cam import app_runner
from xytd_cam.ui.contracts import FengbianContext, FengbianLayerStatus, FengbianRequest, FengbianResult


class RunnerTests(unittest.TestCase):
    def test_parse_arguments(self):
        for argv, expected in (
            ([], ("", False)),
            (["--preview"], ("", True)),
            (["  MakeDwg  "], ("makedwg", False)),
            (["--preview", "fengbian_2l"], ("fengbian_2l", True)),
            (["Output_TGZ", "--preview"], ("output_tgz", True)),
            (["Output_DXF", "--preview"], ("output_dxf", True)),
            (["Output_Gerber", "--preview"], ("output_gerber", True)),
            (["Output_DRL", "--preview"], ("output_drl", True)),
            (["Endhole", "--preview"], ("endhole", True)),
            (["Add_Mark_Smt", "--preview"], ("add_mark_smt", True)),
            (["--ignored", " FENGBIAN_4L ", "makedwg", "--preview"], ("fengbian_4l", True)),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(app_runner.parse_args(argv), expected)

    @patch.object(app_runner, "_show_error")
    def test_unknown_and_empty_tools_fail(self, error_dialog):
        for args, label in (([], "(空)"), (["--preview", "unknown"], "unknown")):
            with self.subTest(args=args):
                self.assertEqual(app_runner.main(args), 1)
                error_dialog.assert_called_with("模块启动失败", f"未知模块：{label}")

    def test_previews_load_only_requested_window_without_genesis(self):
        for tool in ("makedwg", "output_tgz", "output_dxf", "output_gerber", "output_drl", "endhole",
                     "fengbian_2l", "fengbian_4l", "align_frame", "add_mark_smt", "stretch_edge"):
            with self.subTest(tool=tool), patch.multiple(
                app_runner, GenesisClient=DEFAULT, setup_logging=DEFAULT, _load_window=DEFAULT,
            ) as mocks:
                window, preview_service = Mock(), Mock()
                mocks["_load_window"].return_value = window, preview_service
                self.assertEqual(app_runner.main([tool, "--preview"]), 0)
                mocks["_load_window"].assert_called_once_with(tool)
                args = (tool[-2:],) if tool.startswith("fengbian") else ()
                preview_service.assert_called_once_with(*args)
                window.assert_called_once_with(preview_service.return_value)
                window.return_value.show.assert_called_once_with()
                mocks["GenesisClient"].assert_not_called()
                mocks["setup_logging"].assert_not_called()

    def test_normal_window_routes(self):
        for tool, service_name in (
            ("makedwg", "MakeDwgService"), ("output_tgz", "OutputTgzService"), ("output_dxf", "OutputDxfService"),
            ("output_gerber", "OutputGerberService"), ("output_drl", "OutputDrlService"), ("endhole", "EndholeService"),
            ("align_frame", "AlignFrameService"), ("add_mark_smt", "AddMarkSmtService"),
            ("stretch_edge", "StretchEdgeService"),
        ):
            with self.subTest(tool=tool), patch.multiple(
                app_runner, GenesisClient=DEFAULT, setup_logging=DEFAULT, _load_window=DEFAULT, **{service_name: DEFAULT},
            ) as mocks:
                client = mocks["GenesisClient"].return_value
                service = mocks[service_name].return_value
                window = Mock()
                mocks["_load_window"].return_value = window, Mock()
                self.assertEqual(app_runner.main([tool]), 0)
                mocks["setup_logging"].assert_called_once_with()
                mocks[service_name].assert_called_once_with(client)
                service.load_context.assert_called_once_with()
                window.assert_called_once_with(service, service.load_context.return_value)
                client.close.assert_called_once_with()

    def test_fengbian_runs_without_window_when_ready_and_displays_errors(self):
        for mode in ("2l", "4l"):
            for ok in (True, False):
                with self.subTest(mode=mode, ok=ok), patch.multiple(
                    app_runner, GenesisClient=DEFAULT, setup_logging=DEFAULT, _load_window=DEFAULT,
                    FengbianService=DEFAULT, _show_error=DEFAULT,
                ) as mocks:
                    service = mocks["FengbianService"].return_value
                    service.load_context.return_value = FengbianContext("job", "pnl", mode, "封边")
                    service.run.return_value = FengbianResult(ok, mode, message="执行失败")
                    self.assertEqual(app_runner.main([f"fengbian_{mode}"]), 0 if ok else 1)
                    service.run.assert_called_once_with(FengbianRequest("job", "pnl", mode))
                    mocks["_load_window"].assert_not_called()
                    if ok:
                        mocks["_show_error"].assert_not_called()
                    else:
                        mocks["_show_error"].assert_called_once_with("封边", "执行失败")
                    mocks["GenesisClient"].return_value.close.assert_called_once_with()

    def test_fengbian_missing_layers_opens_diagnostic_without_running(self):
        for mode in ("2l", "4l"):
            with self.subTest(mode=mode), patch.multiple(
                app_runner, GenesisClient=DEFAULT, setup_logging=DEFAULT, _load_window=DEFAULT, FengbianService=DEFAULT,
            ) as mocks:
                service = mocks["FengbianService"].return_value
                context = FengbianContext("job", "pnl", mode, "封边",
                                          (FengbianLayerStatus("t", "t++", "gtl", source_exists=False),))
                service.load_context.return_value = context
                window = Mock()
                mocks["_load_window"].return_value = window, Mock()
                self.assertEqual(app_runner.main([f"fengbian_{mode}"]), 0)
                service.run.assert_not_called()
                window.assert_called_once_with(service, context)

    def test_normal_failure_reports_and_closes_client(self):
        with patch.multiple(app_runner, GenesisClient=DEFAULT, setup_logging=DEFAULT,
                            FengbianService=DEFAULT, _show_error=DEFAULT) as mocks:
            mocks["FengbianService"].return_value.load_context.side_effect = RuntimeError("没有编辑器")
            with self.assertLogs("xytd_cam.app_runner", "ERROR"):
                self.assertEqual(app_runner.main(["fengbian_2l"]), 1)
            mocks["_show_error"].assert_called_once_with("模块启动失败", "没有编辑器")
            mocks["GenesisClient"].return_value.close.assert_called_once_with()
