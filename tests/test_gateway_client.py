from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from xytd_cam.core.genesis_session import EditorChanged
from xytd_cam.core.gateway_client import GatewayClient, read_install_config
from xytd_cam.core.genesis_client import _temp_path
from xytd_cam.core.genesis_session import GenesisInstance
from xytd_cam.core.genesis_session import EditorWindows
from tests.temp_paths import temp_dir


class GatewayTests(unittest.TestCase):
    def setUp(self):
        directory = temp_dir()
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


_DISPLAY = (
    "job=lab_board\nstep=orig\nlayers=gko;\n"
    "x1=-0.1489429133858268\ny1=-0.01161427165354331\n"
    "x2=0.1489430118110236\ny2=0.2482715551181103\n"
    "width=on\nsr=no\nprofile=yes\nnegative=no\n"
)
_WHO = "gateway12@SIM\r\n7@SIM\r\n"
_VIEW = EditorWindows((1, 2, 3), frozenset({4}), frozenset())


class GatewayProbeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(temp_dir())).resolve()
        self.instance = GenesisInstance("7@SIM", 1, "genesis.exe", 123, 456)
        self.enterContext(patch("xytd_cam.core.gateway_client.local_instance", return_value=self.instance))

    def probe(self, conf=_DISPLAY, *, sessions=_WHO, cached=None, views=(_VIEW, _VIEW), fault=None,
              can_dispatch=lambda: True, expected=None):
        client = GatewayClient(self.root / "gateway.exe")
        client._session = cached
        self.events = []

        def dispatch(session, command="", *, timeout):
            if session == "WHO":
                self.assertFalse(command)
                phase, stdout = "who", sessions
            else:
                self.assertEqual(session, self.instance.session)
                self.assertTrue(command.startswith("COM display_get_conf,file="))
                phase, stdout = "display", "0\r\n"
                path = Path(command.partition("file=")[2]).resolve()
                self.assertTrue(path.is_relative_to(self.root))
                if conf is not None:
                    path.write_bytes(conf if isinstance(conf, bytes) else conf.encode("ascii"))
            self.events.append(phase)
            if fault and fault[0] == phase:
                if fault[1] == "timeout":
                    raise subprocess.TimeoutExpired(phase, timeout)
                if fault[1] == "exit":
                    return subprocess.CompletedProcess([], 1, stdout, "")
                if fault[1] == "stderr":
                    return subprocess.CompletedProcess([], 0, stdout, "simulated failure")
                stdout = fault[1]
            return subprocess.CompletedProcess([], 0, stdout, "")

        with patch.object(client, "_run", dispatch), patch(
            "xytd_cam.core.genesis_session.editor_windows", side_effect=views
        ):
            try:
                return client.probe_editor(self.root, timeout=5, can_dispatch=can_dispatch, expected=expected)
            finally:
                self.assertFalse(list(self.root.iterdir()))

    def test_gateway_reads_page_without_transport_or_install_lookup(self):
        with (
            patch.dict(sys.modules, {"xytd_cam.core.genesis_transport": None}),
            patch("xytd_cam.core.genesis_transport.ENCODING", "cp936"),
            patch("xytd_cam.core.gateway_client.read_install_config", side_effect=AssertionError("配置重复读取")),
        ):
            for encoding in ("cp936", "utf-8-sig"):
                with self.subTest(encoding=encoding):
                    current = _DISPLAY.replace("layers=gko;", "layers=图层;").replace("\n", "\r\n").encode(encoding)
                    self.assertEqual(self.probe(current, cached="7@SIM"), ("7@SIM", "lab_board", "orig"))
                    self.assertEqual(self.events, ["who", "display"])
                    with self.assertRaisesRegex(RuntimeError, "不一致"):
                        self.probe(current.replace(b"step=orig", b"step=edit"), expected=("lab_board", "orig"))

    def test_session_must_be_unique_well_formed_and_consistent_with_cache(self):
        for session in ("gateway12@SIM", _WHO+"8@SIM", "not-a-session", "7@", "@SIM", "7@@SIM",
                        "gateway@SIM", "1;@SIM", "7@SIM,invalid", _WHO):
            for cached in (None, "7@SIM") if session != _WHO else ("8@SIM",):
                with self.subTest(session=session, cached=cached):
                    with self.assertRaises(RuntimeError):
                        self.probe(sessions=session, cached=cached)
                    self.assertEqual(self.events, ["who"])

    def test_gateway_failure_rejects_even_valid_display_files(self):
        for phase in ("who", "display"):
            for error in ("exit", "stderr", "timeout") + (("8008", "10004", "", "n/a") if phase == "display" else ()):
                with self.subTest(phase=phase, error=error):
                    with self.assertRaises(subprocess.TimeoutExpired if error == "timeout" else RuntimeError):
                        self.probe(fault=(phase, error))
                    self.assertEqual(self.events, ["who"] if phase == "who" else ["who", "display"])

    def test_probe_stops_when_receipt_appears(self):
        for phase in ("who", "display"):
            with self.subTest(phase=phase):
                with self.assertRaisesRegex(RuntimeError, "回执"):
                    self.probe(can_dispatch=lambda: phase not in self.events)
                self.assertEqual(self.events, ["who"] if phase == "who" else ["who", "display"])

    def test_missing_duplicate_or_truncated_display_is_rejected(self):
        for text in (None, "", "job=lab_board\nstep=orig\n", _DISPLAY.rstrip("\n"),
                     _DISPLAY.replace("negative=no\n", ""), _DISPLAY.replace("step=orig\n", ""),
                     _DISPLAY.replace("job=lab_board\n", ""), _DISPLAY+"job=lab_board\n",
                     "step=edit\n"+_DISPLAY, _DISPLAY+"negative=no\n"):
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                self.probe(text)

    def test_bad_coordinates_and_damaged_switches_are_rejected(self):
        for key, value in (
            ("x1", "nan"), ("y1", "broken"), ("x2", "1e309"), ("y2", "-inf"),
            ("x2", "-10"), ("y1", "10"),
            ("width", "?"), ("sr", "y"), ("profile", "ye"), ("negative", "n"),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(RuntimeError):
                conf = "".join(f"{key}={value}\n" if row.startswith(key + "=") else row
                               for row in _DISPLAY.splitlines(keepends=True))
                self.probe(conf)
        conf = _DISPLAY.replace("sr=no", "sr=yes").replace("layers=gko;", "layers=")
        self.assertEqual(self.probe(conf), ("7@SIM", "lab_board", "orig"))

    def test_no_visible_editor_or_changed_window_rejects_probe(self):
        empty = EditorWindows(_VIEW.host, frozenset(), frozenset())
        minimized = EditorWindows(_VIEW.host, _VIEW.editors, _VIEW.editors)
        changed = EditorWindows(_VIEW.host, frozenset({5}), frozenset())
        for views in ((empty,), (minimized,), (_VIEW, empty), (_VIEW, minimized), (_VIEW, changed)):
            with self.subTest(views=views):
                with self.assertRaises(EditorChanged):
                    self.probe(views=views)
                self.assertEqual(self.events, ["who"] if len(views) == 1 else ["who", "display"])
