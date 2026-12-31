"""字符编辑选区直读。模拟 Gateway 进程，实际校验请求、读取文件和测量。"""

from dataclasses import replace
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from tests.temp_paths import temp_dir
from xytd_cam.contracts import CharEditContext, CharEditRequest, CharSelectionInfo
from xytd_cam.core.gateway_client import GatewayClient
from xytd_cam.core.genesis_session import EditorWindows, GenesisInstance, ResolvedContext
from xytd_cam.core.job_scope import JobScope
from xytd_cam.core.rpc_bridge import GenesisRpcBridge, create_rpc_service
from xytd_cam.modules.char_edit import CharEditService
from xytd_cam.modules.rpc_proxies import CharEditRpcProxy


_INSTANCE = GenesisInstance("1@host.lab", 1, "C:/genesis/e105/get/get.exe", 325, 981)
_VIEW = EditorWindows((99, 100, 101), frozenset({120}), frozenset())
_LIVE = ResolvedContext(_INSTANCE, ("sample",), (("sample", ("edit",)),), "sample", "edit", "0", "log_group",
                        view=_VIEW)
_REQUEST = CharEditRequest("sample", "edit")
_JOBS = b"sample 1@host.lab\r\n"
_PAGE = (b"job=sample\nstep=edit\nlayers=gbo;\nx1=0\ny1=0\nx2=600\ny2=400\n"
         b"width=on\nsr=no\nprofile=no\nnegative=no\n")
_HEADER = b"### Layer - gbo features data ###\n"
_LINES = _HEADER + b"#1 #L 0 0 0 0.68 r120 P 0\n#2 L 0.22 0 0.22 0.68 r120 P 0\n"


class CharSelectionGatewayTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(temp_dir())).resolve()
        self.paths = set()
        self.jobs = _JOBS
        self.page = _PAGE
        self.after_read = _PAGE
        self.raw = _LINES
        self.feature_reads = 0
        self.gateway = GatewayClient(self.folder / "gateway.exe")
        self.gateway._instance = _INSTANCE
        self.gateway._session = _INSTANCE.session
        self.gateway._run = self.dispatch
        self.bridge = GenesisRpcBridge(self.gateway, rpc_dir=self.folder)
        self.proxy = create_rpc_service("char_edit", self.bridge)
        self.assertIsInstance(self.proxy, CharEditRpcProxy)
        self.scope = replace(JobScope.from_context(_LIVE), loaded=True)
        self.proxy._job_scope = self.scope
        self.proxy._accept_proxy_target(
            self.scope, "load_context", CharEditContext("sample", "edit", work_layer="gbo"),
            None, _LIVE, None, self.folder,
        )
        self.start_instance = self.enterContext(patch(
            "xytd_cam.core.gateway_client.local_instance", return_value=_INSTANCE))
        self.end_instance = self.enterContext(patch(
            "xytd_cam.modules.char_selection.local_instance", return_value=_INSTANCE))
        self.view = self.enterContext(patch("xytd_cam.modules.char_selection.window_view", return_value=_VIEW))
        self.runner = self.enterContext(patch.object(self.bridge, "_call", side_effect=self.fallback))
        self.reply = subprocess.CompletedProcess([], 0, "0\n", "")
        self.slow = CharSelectionInfo(status="unsupported", message="Runner")

    def tearDown(self):
        self.assertFalse(self.bridge._lock.locked())
        self.assertEqual(list(self.folder.iterdir()), [])

    def dispatch(self, session, command=None, *, timeout):
        self.assertTrue(self.bridge._lock.locked())
        if session == "WHO":
            return subprocess.CompletedProcess([], 0, _INSTANCE.session + "\n", "")
        self.assertEqual(session, _INSTANCE.session)
        path = Path(command.partition("file=")[2].partition(",")[0])
        self.assertEqual(path.parent.parent, self.folder)
        self.assertNotIn(path, self.paths)
        self.assertFalse(path.exists())
        self.paths.add(path)
        if command == f"COM list_open_jobs,file={path.as_posix()}":
            data = self.jobs
        elif command == f"COM display_get_conf,file={path.as_posix()}":
            data = self.page
        else:
            self.assertEqual(command, f"COM info,out_file={path.as_posix()},write_mode=replace,units=mm,"
                             "args= -t layer -e sample/edit/gbo -d FEATURES -o select")
            self.feature_reads += 1
            self.page = self.after_read
            data = self.raw
        if isinstance(data, Exception):
            raise data
        if data is not None:
            path.write_bytes(data)
        return self.reply

    def fallback(self, tool, action, args, kwargs, *, owner):
        # 不能在已持有非重入锁时进入标准 RPC，否则测试和生产都会死锁。
        self.assertFalse(self.bridge._lock.locked())
        self.assertIs(owner, self.proxy)
        self.assertEqual(tool, "char_edit")
        return self.slow

    def inspect(self, token=""):
        return self.proxy.inspect_selection(_REQUEST, "edit", token)

    def assert_fallback(self):
        self.runner.reset_mock()
        self.assertIs(self.inspect("previous"), self.slow)
        self.runner.assert_called_once_with(
            "char_edit", "inspect_selection", (_REQUEST, "edit", "previous"), {}, owner=self.proxy)

    def test_same_count_reselection_reads_full_features_and_matches_runner(self):
        client = Mock()
        client.get_active_context.return_value = ("sample", "edit")
        client.checked_com.side_effect = ["gbo", "2"]
        client.do_info_text.return_value = self.raw.decode("ascii")
        first = self.inspect()
        self.assertEqual(first, CharEditService(client).inspect_selection(_REQUEST, "edit"))
        self.assertEqual(self.proxy.selection_editor, 120)
        self.assertEqual((first.selected_count, first.height, first.dot_diameter, first.spacing), (2, 0.8, 0.12, 0.1))
        self.assertFalse(self.inspect(first.selection_token).changed)
        self.raw = _HEADER + b"#L 1 0 1 0.85 r150 P 0\n#L 1.35 0 1.35 0.85 r150 P 0\n"
        next_info = self.inspect(first.selection_token)
        self.assertEqual((next_info.selected_count, next_info.height, next_info.dot_diameter, next_info.spacing),
                         (2, 1.0, 0.15, 0.2))
        self.assertTrue(next_info.changed)
        self.assertNotEqual(next_info.selection_token, first.selection_token)
        self.assertEqual(self.feature_reads, 3)
        self.runner.assert_not_called()

    def test_header_only_empty_and_distant_groups(self):
        self.raw = _HEADER
        empty = self.inspect()
        self.assertEqual((empty.status, empty.selected_count, empty.selection_token), ("empty", 0, "gbo:0"))
        self.assertFalse(self.inspect(empty.selection_token).changed)
        self.raw = _LINES + b"#L 20 0 20 0.68 r120 P 0\n#L 20.22 0 20.22 0.68 r120 P 0\n"
        info = self.inspect(empty.selection_token)
        self.assertEqual((info.status, info.selected_count, info.group_count), ("multi_group", 4, 2))
        self.assertIsNone(info.height)
        self.runner.assert_not_called()

    def test_drag_prechecks_only_page_then_reads_fresh_selection_once(self):
        start = time.monotonic()
        self.proxy._prepare_selection_drag(120, start)
        self.assertEqual(self.feature_reads, 0)
        self.assertEqual(self.start_instance.call_count, 1)
        self.raw = _HEADER + b"#L 0 0 0 1.5 r100 P 0\n"
        item = self.proxy.inspect_selection(_REQUEST, "edit", "", drag_started=start)
        self.assertEqual((item.selected_count, item.height), (1, 1.6))
        self.assertEqual(self.start_instance.call_count, 1)
        self.assertEqual(self.end_instance.call_count, 1)
        self.assertEqual(self.feature_reads, 1)
        self.proxy.inspect_selection(_REQUEST, "edit", item.selection_token, drag_started=start)
        self.assertEqual(self.start_instance.call_count, 2)
        self.assertEqual(self.feature_reads, 2)
        self.runner.assert_not_called()

    def test_drag_rejects_stale_or_unrelated_page_and_checks_layer_after_read(self):
        for other, elapsed in ((False, 2), (True, 0.3)):
            start = time.monotonic()
            self.proxy._prepare_selection_drag(120, start)
            before = self.start_instance.call_count
            with patch("xytd_cam.modules.rpc_proxies.time.monotonic", return_value=start + elapsed):
                self.proxy.inspect_selection(_REQUEST, "edit", "", drag_started=start + int(other))
            self.assertEqual(self.start_instance.call_count, before + 1)
        start = time.monotonic()
        self.proxy._prepare_selection_drag(120, start)
        self.after_read = _PAGE.replace(b"gbo;", b"gto;")
        self.assertIs(self.proxy.inspect_selection(_REQUEST, "edit", "", drag_started=start), self.slow)
        self.runner.assert_called_once()

    def test_count_features_independently_of_numbering_and_text_length(self):
        self.raw = _HEADER + b"#25 #T 1 2 standard P 0 N 0.4 0.8 0.4 'AB12' 1\n"
        info = self.inspect()
        self.assertEqual((info.status, info.selected_count, info.char_count, info.height), ("ok", 1, 4, 0.8))
        # 两个同方向半圆排成一行，左侧半圆的端点另含一个圆点。
        self.raw = (_HEADER + b"#37 A -1 0 1 0 0 0 r120 P 0 Y\n#59 #P 1 0 r120 P 0 0 N\n"
                    b"#60 #A 1.32 0 3.32 0 2.32 0 r120 P 0 Y\n")
        info = self.inspect()
        self.assertEqual((info.status, info.selected_count, info.char_count, info.height), ("ok", 3, 2, 1.12))
        self.runner.assert_not_called()

    def test_editor_handle_requires_unique_visible_target(self):
        self.assertEqual(self.proxy.selection_editor, 120)
        for live in (replace(_LIVE, view=None), replace(_LIVE, job="other"), replace(_LIVE, step="orig"),
                     replace(_LIVE, view=replace(_VIEW, iconic=_VIEW.editors)),
                     replace(_LIVE, view=replace(_VIEW, editors=frozenset({120, 121})))):
            with self.subTest(live=live):
                self.proxy._accept_proxy_target(
                    self.scope, "load_context", CharEditContext("sample", "edit", work_layer="gbo"),
                    None, live, None, self.folder,
                )
                self.assertIsNone(self.proxy.selection_editor)
                self.inspect()
                self.assertEqual(self.proxy.selection_editor, 120)

    def test_missing_or_mismatched_scope_and_invalid_layers_never_issue_info(self):
        for scope in (None, replace(self.scope, loaded=False), replace(self.scope, jobs=("sample", "job2")),
                      replace(self.scope, job="another"), replace(self.scope, step="orig")):
            with self.subTest(scope=scope):
                self.proxy._job_scope = scope
                self.assert_fallback()
        self.proxy._job_scope = self.scope
        for name in ("", "gbo,mode=all", "gbo/other", "gbo\n", "..", "gbo -o all"):
            with self.subTest(name=name):
                self.proxy._work_layer = name
                self.assert_fallback()
        self.assertFalse(self.paths)

    def test_instance_or_editor_changed_before_read(self):
        other = replace(_INSTANCE, created=999)
        self.gateway._instance = other
        self.assert_fallback()
        self.gateway._instance = _INSTANCE
        self.start_instance.return_value = other
        self.assert_fallback()
        self.start_instance.return_value = _INSTANCE
        for view in (None, replace(_VIEW, editors=frozenset()), replace(_VIEW, editors=frozenset({120, 121})),
                     replace(_VIEW, iconic=_VIEW.editors), replace(_VIEW, editor_icons=frozenset({121}))):
            with self.subTest(view=view):
                self.view.return_value = view
                self.assert_fallback()
        self.assertFalse(self.paths)

    def test_live_job_or_layer_is_ambiguous(self):
        for jobs in (b"", _JOBS + b"other 1@host.lab\n", b"sample 2@host.lab\n"):
            self.jobs = jobs
            self.assert_fallback()
        self.jobs = _JOBS
        for page in (_PAGE.replace(b"sample", b"other"), _PAGE.replace(b"edit", b"orig"),
                     _PAGE.replace(b"gbo;", b"gbo;gto;"), _PAGE.replace(b"gbo;", b"gto;"),
                     _PAGE + b"layers=gbo;\n", _PAGE[:-1]):
            with self.subTest(page=page):
                self.page = page
                self.assert_fallback()
        self.assertEqual(self.feature_reads, 0)

    def test_late_page_layer_window_or_instance_change_discards_snapshot(self):
        for changed in (_PAGE.replace(b"edit", b"orig"), _PAGE.replace(b"gbo;", b"gto;")):
            self.page, self.after_read = _PAGE, changed
            self.feature_reads = 0
            self.assert_fallback()
            self.assertEqual(self.feature_reads, 1)
        self.page = self.after_read = _PAGE
        self.end_instance.return_value = replace(_INSTANCE, pid=345)
        self.assert_fallback()
        self.end_instance.return_value = _INSTANCE
        self.view.side_effect = [_VIEW, replace(_VIEW, editors=frozenset({321}))]
        self.assert_fallback()
        self.assertEqual(self.feature_reads, 3)

    def test_incomplete_complex_non_ascii_or_invalid_geometry_uses_runner(self):
        for data in (None, b"", _LINES[:-1], _LINES.replace(b"gbo", b"gto"), _LINES + b"#S P 0\n#OE\n",
                     _HEADER + b"#L broken\n", _LINES + b"\n", _LINES + b"#P 0 0 r120 P 0 0 N;\xff\n",
                     _LINES + "丝印\n".encode(), _HEADER + b"#L " + b"1" * 1048576 + b"\n",
                     subprocess.TimeoutExpired("gateway", 5)):
            with self.subTest(kind=type(data).__name__, size=len(data) if isinstance(data, bytes) else None):
                self.raw = data
                self.assert_fallback()
        self.reply = subprocess.CompletedProcess([], 0, "10004", "")
        self.assert_fallback()

    def test_load_and_run_stay_on_standard_rpc(self):
        self.proxy.load_context("edit")
        self.runner.assert_called_once_with("char_edit", "load_context", ("edit",), {}, owner=self.proxy)
        self.runner.reset_mock()
        self.proxy.run(_REQUEST)
        self.runner.assert_called_once_with("char_edit", "run", (_REQUEST,), {}, owner=self.proxy)
        self.assertFalse(self.paths)
