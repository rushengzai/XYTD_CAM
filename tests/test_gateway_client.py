from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xytd_cam.core.gateway_client import GatewayClient, read_install_config
from xytd_cam.core.genesis_client import _temp_path


class GatewayTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.exe = self.root / "gateway.exe"
        self.exe.touch()
        self.client = GatewayClient(self.exe)

    @patch("subprocess.run")
    def test_who_splits_multiple_sessions_and_empty_output(self, run):
        run.side_effect = [
            subprocess.CompletedProcess([], 0, " 1@LOCAL\r\n\t2@LOCAL ", ""),
            subprocess.CompletedProcess([], 0, " \r\n", ""),
        ]
        self.assertEqual(self.client.list_sessions(timeout=2), ("1@LOCAL", "2@LOCAL"))
        self.assertEqual(self.client.list_sessions(), ())
        run.assert_called_with(
            [str(self.exe), "WHO"], capture_output=True, text=True, errors="replace",
            timeout=5.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(run.call_args_list[0].kwargs["timeout"], 2)

    @patch("subprocess.run")
    def test_who_filters_temporary_gateway_handles(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "gateway24716@HOST\r\n1@HOST\nGateway42@HOST", "")
        self.assertEqual(self.client.list_sessions(), ("1@HOST",))

    @patch("subprocess.run")
    def test_run_script_reports_no_session_when_who_only_lists_gateway(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "gateway24716@HOST", "")
        self.assertEqual(self.client.list_sessions(), ())
        run.reset_mock()
        with self.assertRaisesRegex(RuntimeError, "未检测到运行中的 Genesis 会话"):
            self.client.run_script("tool.exe")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], [str(self.exe), "WHO"])

    @patch("subprocess.run")
    def test_missing_explicit_gateway(self, run):
        client = GatewayClient(self.root / "missing.exe")
        with self.assertRaisesRegex(FileNotFoundError, "missing.exe"):
            client.list_sessions()
        run.assert_not_called()

    def test_discovery_prefers_edir_then_root_then_default(self):
        paths = [self.root / version / "misc/gateway.exe" for version in ("e106", "e105", "default")]
        for path in paths:
            path.parent.mkdir(parents=True)
            path.touch()
        with patch("xytd_cam.core.gateway_client.DEFAULT_GATEWAY", paths[2]), \
                patch("xytd_cam.core.gateway_client.GENESIS_ROOTS", ()), \
                patch("xytd_cam.core.gateway_client.configured_genesis_dir", return_value=""):
            for edir, expected in (("e106", paths[0]), (str(paths[0].parents[1]), paths[0]),
                                   ("missing", paths[1])):
                with self.subTest(edir=edir), patch.dict(os.environ, {
                    "GENESIS_EDIR": edir, "GENESIS_DIR": str(self.root),
                }, clear=True):
                    self.assertEqual(GatewayClient().exe, expected)
                    self.assertEqual(GatewayClient(self.exe).exe, self.exe)
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(GatewayClient().exe, paths[2])

    def test_configured_gateway_detects_other_genesis_versions_and_temp_root(self):
        bundled_exe = self.root / "XYTD_Dock.exe"
        installed = self.root / "registered_genesis"
        gateway = installed / "e107/misc/gateway.exe"
        gateway.parent.mkdir(parents=True)
        gateway.touch()
        config = self.root / "install_config.json"
        import json
        config.write_text(json.dumps({"genesis_dir": installed.as_posix()}), encoding="utf-8")
        frozen = SimpleNamespace(frozen=True, executable=str(bundled_exe))
        with patch("xytd_cam.core.gateway_client.sys", frozen), patch.dict(os.environ, {}, clear=True), \
                patch("xytd_cam.core.gateway_client.GENESIS_ROOTS", ()):
            self.assertEqual(GatewayClient().exe, gateway)
            self.assertEqual(_temp_path("temp.txt"), installed / "share/tmp/temp.txt")
            with patch.dict(os.environ, {"GENESIS_DIR": str(self.root / "overridden")}):
                self.assertEqual(_temp_path("temp.txt"), self.root / "overridden/share/tmp/temp.txt")
            config.write_text("{invalid", encoding="utf-8")
            self.assertEqual(read_install_config(), {})

    @patch("subprocess.run")
    def test_run_script_selects_first_session_and_normalizes_path(self, run):
        run.side_effect = [
            subprocess.CompletedProcess([], 0, "gateway24716@HOST\n1@HOST\n2@HOST", ""),
            subprocess.CompletedProcess([], 0, "0\nstarted\n", ""),
        ]
        self.assertEqual(self.client.run_script(r"D:\XYTD CAM\tool.csh", "one two", timeout=4),
                         (0, "0\nstarted"))
        run.assert_called_with(
            [str(self.exe), "1@HOST", "COM script_run,name=D:/XYTD CAM/tool.csh,params=one two"],
            capture_output=True, text=True, errors="replace", timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    @patch("subprocess.run")
    def test_run_script_passes_executable_directly(self, run):
        # 执行器的 stdin/stdout 就是 Genesis 的 COM 管道，不能再套 csh 包装
        run.side_effect = [
            subprocess.CompletedProcess([], 0, "1@HOST", ""),
            subprocess.CompletedProcess([], 0, "0\n", ""),
        ]
        self.assertEqual(
            self.client.run_script(r"D:\XYTD_CAM\XYTD_Runner.exe", "--rpc a.json b.json", timeout=4),
            (0, "0"),
        )
        run.assert_called_with(
            [str(self.exe), "1@HOST",
             "COM script_run,name=D:/XYTD_CAM/XYTD_Runner.exe,params=--rpc a.json b.json"],
            capture_output=True, text=True, errors="replace", timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertFalse(list(Path(self.root).rglob("xytd_rpc/*.csh")), "不应再生成 csh 启动器")

    @patch("subprocess.run")
    def test_run_script_checks_genesis_status_and_process_exit(self, run):
        for process_code, stdout, stderr, expected in (
            (0, "13\ninvalid\r\n", "", (13, "13\ninvalid")),
            (5, "0\r\n", "not reachable\n", (5, "0\nnot reachable")),
        ):
            with self.subTest(process_code=process_code):
                run.reset_mock()
                run.return_value = subprocess.CompletedProcess([], process_code, stdout, stderr)
                self.assertEqual(self.client.run_script("tool.csh", session_id="2@HOST"), expected)
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.args[0][1:], ["2@HOST", "COM script_run,name=tool.csh,params="])

    @patch("subprocess.run")
    def test_run_script_requires_session(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "", "")
        with self.assertRaisesRegex(RuntimeError, "未检测到运行中的 Genesis 会话"):
            self.client.run_script("tool.exe")
        self.assertEqual(run.call_count, 1)

    @patch("subprocess.run")
    def test_who_reports_process_failure(self, run):
        run.return_value = subprocess.CompletedProcess([], 7, "", "unreachable")
        with self.assertRaisesRegex(RuntimeError, "WHO.*7.*unreachable"):
            self.client.list_sessions()

    @patch("subprocess.run")
    def test_stale_session_retries_only_read_only_queries(self, run):
        for query in (False, True):
            client = GatewayClient(self.exe)
            run.reset_mock()
            run.side_effect = [subprocess.CompletedProcess([], code, text, "") for code, text in
                               [(0, "1@HOST"), (0, "0"), (1, ""), (0, "2@HOST"), (0, "0")]]
            client.run_script("runner.exe")
            status, _ = client.run_script("runner.exe", retry_query=query)
            self.assertEqual(status, 0 if query else 1)
            self.assertEqual(run.call_count, 5 if query else 4)
