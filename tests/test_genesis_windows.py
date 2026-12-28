"""仅模拟进程表和 Win32 调用，不加载真实 DLL 或访问用户桌面。"""

import ctypes as ct
import unittest
from ctypes import wintypes as wt
from dataclasses import FrozenInstanceError, replace
from pathlib import PureWindowsPath
from unittest.mock import Mock, call, patch

from xytd_cam.core import genesis_windows as windows
from xytd_cam.core.genesis_instance import GenesisInstance

_INSTANCE = GenesisInstance("7@CAM-01.CAM-01", 3, "D:/Suite/e105/get/get.exe", 456, 123456)
_HOST = PureWindowsPath("D:/Suite/sys/Xmanager/XMANAGER.EXE")
_PID, _STAMP = 234, (1 << 52) + 3
_MAIN, _EDITOR, _DESKTOP = (1 << 34) + 11, (1 << 34) + 12, (1 << 34) + 13
_MAIN_TITLE = "GenFlex 3.05(111111) (7@CAM-01 - Windows, pid:456)"
_TITLE = _MAIN_TITLE.replace("GenFlex", "Graphic Editor")
_CLASS = "Xmanager:XFrame"


class GenesisWindowTests(unittest.TestCase):
    def setUp(self):
        windows._user.cache_clear()
        self.addCleanup(windows._user.cache_clear)
        self.kernel, self.user = Mock(), Mock()
        self.enterContext(patch.object(windows, "_kernel", return_value=self.kernel))
        self.birth = self.enterContext(patch.object(windows, "_birth_time", return_value=_STAMP))
        self.loader = self.enterContext(patch.object(ct, "WinDLL", create=True, return_value=self.user))
        self.callback = self.enterContext(patch.object(ct, "WINFUNCTYPE", create=True, return_value=lambda fn: fn))
        self.last_error = 0
        self.enterContext(patch.object(ct, "set_last_error", create=True, side_effect=self._set_error))
        self.enterContext(patch.object(ct, "get_last_error", create=True, side_effect=lambda: self.last_error))
        self.processes = [(456, "get.exe"), (_PID, "Xmanager.exe"), (101, "xmanager.exe")]
        self.sessions = {_PID: 3, 101: 4}
        self.kernel.CreateToolhelp32Snapshot.return_value = 987
        self.kernel.Process32FirstW.side_effect = self._first
        self.kernel.Process32NextW.side_effect = self._next
        self.kernel.ProcessIdToSessionId.side_effect = self._session
        self.kernel.CloseHandle.return_value = True
        self.owners = {_MAIN: _PID, _EDITOR: _PID}
        self.titles = {_MAIN: _MAIN_TITLE, _EDITOR: _TITLE}
        self.classes = {}
        self.hidden, self.iconic = set(), set()
        self.user.OpenInputDesktop.return_value = _DESKTOP
        self.user.EnumDesktopWindows.side_effect = self._enumerate
        self.user.GetWindowThreadProcessId.side_effect = self._owner
        self.user.GetWindowTextW.side_effect = self._text
        self.user.GetClassNameW.side_effect = self._class
        self.user.IsWindowVisible.side_effect = lambda hwnd: hwnd not in self.hidden
        self.user.IsIconic.side_effect = self.iconic.__contains__
        self.user.CloseDesktop.return_value = True

    def _set_error(self, value):
        self.last_error = value

    def _first(self, handle, entry):
        self.entries = iter(self.processes)
        return self._next(handle, entry)

    def _next(self, handle, entry):
        try:
            entry._obj.th32ProcessID, entry._obj.szExeFile = next(self.entries)
        except StopIteration:
            self.last_error = 18
            return False
        return True

    def _session(self, pid, result):
        result._obj.value = self.sessions[pid]
        return True

    def _enumerate(self, desktop, visit, data):
        self.assertEqual(desktop, _DESKTOP)
        return all(visit(hwnd, data) for hwnd in self.owners)

    def _owner(self, hwnd, pid):
        pid._obj.value = self.owners[hwnd]
        return 66

    def _class(self, hwnd, buffer, size):
        buffer.value = self.classes.get(hwnd, _CLASS)
        return len(buffer.value)

    def _text(self, hwnd, buffer, size):
        buffer.value = self.titles[hwnd]
        return len(buffer.value)

    def reject(self):
        with self.assertRaisesRegex(RuntimeError, "刷新") as caught:
            windows.editor_windows(_INSTANCE)
        for private in ("CAM-01", "Suite", str(_PID), "secret"):
            self.assertNotIn(private, str(caught.exception))

    def test_input_desktop_read_only_and_pointer_sized_signatures(self):
        result = windows.editor_windows(_INSTANCE)
        self.assertEqual(result, windows.EditorWindows((_PID, _STAMP, _MAIN), frozenset({_EDITOR}), frozenset()))
        with self.assertRaises(FrozenInstanceError):
            result.editors = frozenset()
        self.loader.assert_called_once_with("user32", use_last_error=True)
        self.callback.assert_called_once_with(wt.BOOL, wt.HWND, wt.LPARAM)
        self.user.OpenInputDesktop.assert_called_once_with(0, False, 1)
        self.user.CloseDesktop.assert_called_once_with(_DESKTOP)
        self.assertIs(self.user.OpenInputDesktop.restype, wt.HANDLE)
        for name in ("GetWindowThreadProcessId", "GetWindowTextW", "GetClassNameW", "IsIconic", "IsWindowVisible"):
            self.assertIs(getattr(self.user, name).argtypes[0], wt.HWND)
        self.birth.assert_has_calls([call(self.kernel, _PID, 3, _HOST)] * 2)
        self.kernel.CloseHandle.assert_called_once_with(987)
        self.assertEqual({c[0] for c in self.user.method_calls}, {
            "OpenInputDesktop", "EnumDesktopWindows", "GetWindowThreadProcessId", "GetClassNameW",
            "GetWindowTextW", "IsIconic", "IsWindowVisible", "CloseDesktop",
        })

    def test_unsupported_host_distinct_from_last_editor_closed(self):
        self.assertIsNone(windows.editor_windows(replace(_INSTANCE, image="get.exe")))
        self.kernel.CreateToolhelp32Snapshot.assert_not_called()
        saved = self.processes
        self.processes = [(456, "get.exe"), (101, "Xmanager.exe")]
        self.assertIsNone(windows.editor_windows(_INSTANCE))
        self.loader.assert_not_called()
        self.processes = saved
        self.owners.pop(_EDITOR)
        result = windows.editor_windows(_INSTANCE)
        self.assertEqual(result, windows.EditorWindows((_PID, _STAMP, _MAIN), frozenset(), frozenset()))
        self.titles[_MAIN] = "Another viewer"
        self.assertIsNone(windows.editor_windows(_INSTANCE))

    def test_no_titles_from_unrelated_process_class_or_hidden_window(self):
        self.owners.update({801: 101, 802: 456, 803: _PID, 804: _PID})
        self.classes[803] = "Dialog"
        self.hidden.add(804)
        self.assertEqual(windows.editor_windows(_INSTANCE).editors, {_EDITOR})
        self.assertEqual([c.args[0] for c in self.user.GetWindowTextW.call_args_list], [_MAIN, _EDITOR])

    def test_only_exact_route_get_pid_and_role_count(self):
        variants = (
            _TITLE.replace("7@", "17@"), _TITLE.replace("CAM-01", "CAM-010"),
            _TITLE.replace("456", "4567"), _TITLE.replace("456", str(_PID)),
            "Prefix " + _TITLE, _TITLE + " extra", "Graphic Editor", "edit of sample",
        )
        for hwnd, title in enumerate(variants, 20):
            self.owners[hwnd], self.titles[hwnd] = _PID, title
        self.owners[90], self.titles[90] = _PID, _TITLE
        short = replace(_INSTANCE, session="7@cam-01", image="E:/Lab/e107/get/GET.EXE")
        self.assertEqual(windows.editor_windows(short).editors, {_EDITOR, 90})
        self.birth.assert_called_with(self.kernel, _PID, 3, PureWindowsPath("E:/Lab/sys/Xmanager/Xmanager.exe"))
        self.owners.pop(90)
        self.assertEqual(windows.editor_windows(short).editors, {_EDITOR})

    def test_iconic_hints_are_separate_and_scoped_to_host(self):
        self.titles[_EDITOR] = "edit of synthetic"
        self.owners.update({31: _PID, 32: _PID, 33: _PID})
        self.titles.update({31: _TITLE, 32: "other viewer"})
        self.classes[33] = "dialog"
        self.iconic.update({_MAIN, _EDITOR, 31, 32, 33})
        result = windows.editor_windows(_INSTANCE)
        self.assertEqual(result.editors, {31})
        self.assertEqual(result.iconic, {_EDITOR, 31, 32})
        self.assertEqual(result.editor_icons, {_EDITOR})
        self.assertEqual(result.icon_jobs, ((_EDITOR, "synthetic"),))
        self.assertEqual(result.icon_pages, (("synthetic", "edit"),))
        self.iconic.clear()
        self.titles[_EDITOR] = _TITLE
        self.assertEqual(windows.editor_windows(_INSTANCE).editors, {_EDITOR, 31})

    def test_orphan_duplicate_main_and_inconsistent_build_are_conflicts(self):
        self.owners.pop(_MAIN)
        self.reject()
        self.owners.update({_MAIN: _PID, 89: _PID})
        self.titles[89] = _MAIN_TITLE
        self.reject()
        self.titles[89] = _TITLE.replace("3.05", "3.06")
        self.reject()

    def test_windows_on_two_matching_processes_are_not_combined(self):
        self.sessions[101] = 3
        self.owners[_EDITOR] = 101
        self.reject()
        self.iconic.add(_EDITOR)
        self.titles[_EDITOR] = "edit of unrelated"
        self.assertEqual(windows.editor_windows(_INSTANCE).iconic, frozenset())

    def test_pid_reuse_host_image_mismatch_and_hwnd_change_fail_closed(self):
        self.birth.side_effect = RuntimeError("secret")
        self.reject()
        self.user.OpenInputDesktop.assert_not_called()
        self.birth.side_effect = [_STAMP, _STAMP + 1]
        self.reject()
        self.birth.side_effect = None
        original = self._text

        def replace_owner(hwnd, buffer, size):
            self.owners[hwnd] = 999
            return original(hwnd, buffer, size)

        self.user.GetWindowTextW.side_effect = replace_owner
        self.reject()

    def test_enumeration_error_never_returns_partial_result(self):
        self.user.OpenInputDesktop.return_value = None
        self.reject()
        self.user.CloseDesktop.assert_not_called()
        self.user.OpenInputDesktop.return_value = _DESKTOP
        self.user.EnumDesktopWindows.side_effect = lambda desk, visit, data: visit(_MAIN, data) and False
        self.reject()
        self.user.CloseDesktop.assert_called_once_with(_DESKTOP)
        self.user.EnumDesktopWindows.side_effect = self._enumerate
        self.user.GetClassNameW.side_effect = OSError("secret")
        self.reject()
        self.assertEqual(self.user.CloseDesktop.call_count, 2)
        self.user.GetClassNameW.side_effect = self._class
        self.user.CloseDesktop.return_value = False
        self.reject()

    def test_reassigned_handle_is_rejected_before_reading_its_caption(self):
        def reuse(hwnd, buffer, size):
            self.owners[hwnd] = 123
            return self._class(hwnd, buffer, size)

        self.user.GetClassNameW.side_effect = reuse
        self.reject()
        self.user.GetWindowTextW.assert_not_called()
        self.user.CloseDesktop.assert_called_once_with(_DESKTOP)

    def test_text_access_failure_is_not_an_empty_editor_set(self):
        def denied(hwnd, buffer, size):
            if hwnd == _EDITOR:
                self.last_error = 5
                return 0
            return self._text(hwnd, buffer, size)

        self.user.GetWindowTextW.side_effect = denied
        self.reject()
        self.user.CloseDesktop.assert_called_once_with(_DESKTOP)

    def test_process_snapshot_failure_is_not_an_unsupported_host(self):
        self.kernel.Process32FirstW.side_effect = None
        self.kernel.Process32FirstW.return_value = False
        self.reject()
        self.kernel.CloseHandle.assert_called_once_with(987)
        self.loader.assert_not_called()
