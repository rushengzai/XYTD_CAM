"""仅模拟 kernel32。无实际进程、桌面、网关或 Genesis 日志访问。"""

import ctypes as ct
import unittest
from ctypes import wintypes as wt
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.core.genesis_instance import GenesisInstance, _kernel, _ProcessEntry, local_instance


_HOST = "SIM-12345678901"
_WHO = f"1@{_HOST}.{_HOST}"
_GATEWAY = Path("D:/MockSuite/e105/misc/gateway.exe")
_IMAGE = "D:\\MockSuite\\e105\\get\\GET.EXE"
_SNAPSHOT, _HANDLE = (1 << 35) + 1, (1 << 36) + 2


class GenesisInstanceTests(unittest.TestCase):
    def setUp(self):
        _kernel.cache_clear()
        self.addCleanup(_kernel.cache_clear)
        self.dll = Mock()
        self.loader = self.enterContext(patch.object(ct, "WinDLL", create=True, return_value=self.dll))
        self.last_error = 0
        self.enterContext(patch.object(ct, "set_last_error", create=True, side_effect=self._set_error))
        self.enterContext(patch.object(ct, "get_last_error", create=True, side_effect=lambda: self.last_error))
        self.host, self.image = _HOST, _IMAGE
        self.created = (0x01DABCDF << 32) | 0xFE123456
        self.rows = [(51, "gfx.exe"), (64, "GeT.Exe"), (98, "get.exe"), (201, "Xmanager.exe")]
        self.sessions = {42: 3, 64: 3, 98: 4}
        self.end_error = 18
        self.dll.GetComputerNameW.side_effect = self._hostname
        self.dll.GetDriveTypeW.return_value = 3
        self.dll.GetCurrentProcessId.return_value = 42
        self.dll.ProcessIdToSessionId.side_effect = self._session
        self.dll.CreateToolhelp32Snapshot.return_value = _SNAPSHOT
        self.dll.Process32FirstW.side_effect = self._first
        self.dll.Process32NextW.side_effect = self._next
        self.dll.OpenProcess.return_value = _HANDLE
        self.dll.QueryFullProcessImageNameW.side_effect = self._image
        self.dll.GetProcessTimes.side_effect = self._times
        self.dll.WaitForSingleObject.return_value = 258
        self.dll.CloseHandle.return_value = True

    def _set_error(self, value):
        self.last_error = value

    def _hostname(self, buffer, length):
        self.assertEqual(length._obj.value, 16)
        buffer.value = self.host
        length._obj.value = len(self.host)
        return True

    def _session(self, pid, target):
        if pid not in self.sessions:
            return False
        target._obj.value = self.sessions[pid]
        return True

    def _first(self, handle, address):
        self.entries = iter(self.rows)
        return self._next(handle, address)

    def _next(self, handle, address):
        self.assertEqual(handle, _SNAPSHOT)
        self.assertEqual(address._obj.dwSize, ct.sizeof(_ProcessEntry))
        try:
            address._obj.th32ProcessID, address._obj.szExeFile = next(self.entries)
        except StopIteration:
            self.assertEqual(self.last_error, 0)
            self.last_error = self.end_error
            return False
        return True

    def _image(self, handle, flags, buffer, count):
        self.assertEqual((handle, flags), (_HANDLE, 0))
        buffer.value = self.image
        count._obj.value = len(self.image)
        return True

    def _times(self, handle, created, exited, kernel, user):
        self.assertEqual(handle, _HANDLE)
        created._obj.dwHighDateTime = self.created >> 32
        created._obj.dwLowDateTime = self.created & 0xFFFFFFFF
        return True

    def reject(self, path=_GATEWAY, who=_WHO):
        with self.assertRaisesRegex(RuntimeError, "刷新") as caught:
            local_instance(path, who)
        for text in (_HOST, "MockSuite", "64", "D:", "secret"):
            self.assertNotIn(text, str(caught.exception))

    def test_identity_is_immutable_and_compares_full_birth_time_and_pid(self):
        first = local_instance(_GATEWAY, _WHO)
        self.assertEqual(first, GenesisInstance(_WHO, 3, _IMAGE.casefold(), 64, self.created))
        with self.assertRaises(FrozenInstanceError):
            first.pid = 90
        self.assertEqual(first, local_instance(_GATEWAY, _WHO))
        self.created += 1
        self.assertNotEqual(first, local_instance(_GATEWAY, _WHO))
        self.created -= 1
        self.created += 1 << 32
        self.assertNotEqual(first, local_instance(_GATEWAY, _WHO))
        self.created = first.created
        self.rows[1], self.sessions[65] = (65, "get.exe"), 3
        self.assertNotEqual(first, local_instance(_GATEWAY, _WHO))
        self.assertEqual(self.dll.CreateToolhelp32Snapshot.call_count, 5)
        self.loader.assert_called_once()

    def test_only_limited_read_and_zero_wait_same_process_handle(self):
        local_instance(_GATEWAY, _WHO)
        self.loader.assert_called_once_with("kernel32", use_last_error=True)
        self.dll.CreateToolhelp32Snapshot.assert_called_once_with(2, 0)
        self.dll.GetDriveTypeW.assert_called_once_with("D:\\")
        self.dll.OpenProcess.assert_called_once_with(0x101000, False, 64)
        self.dll.WaitForSingleObject.assert_called_once_with(_HANDLE, 0)
        self.assertEqual([c.args[0] for c in self.dll.CloseHandle.call_args_list], [_SNAPSHOT, _HANDLE])
        self.assertIs(self.dll.OpenProcess.restype, wt.HANDLE)
        self.assertIs(self.dll.CreateToolhelp32Snapshot.restype, wt.HANDLE)
        self.assertIs(self.dll.GetProcessTimes.argtypes[0], wt.HANDLE)
        self.assertIs(self.dll.GetProcessTimes.argtypes[1], ct.POINTER(wt.FILETIME))
        self.assertIs(self.dll.Process32FirstW.argtypes[1], ct.POINTER(_ProcessEntry))

    def test_other_local_version_and_drive_with_short_who_and_case_variation(self):
        self.image = "E:\\Gen\\E107\\Get\\Get.exe"
        path = Path("E:/gen/e107/MISC/GATEWAY.EXE")
        for host in (_HOST.lower(), _HOST + "." + _HOST.lower()):
            with self.subTest(host=host):
                self.assertEqual(local_instance(path, "17@" + host).image, self.image.casefold())

    def test_no_unqualified_guesses_for_remote_or_malformed_routes(self):
        for host in ("other", _HOST + ".other", _HOST + ".", "X" + _HOST, _HOST + ".other." + _HOST,
                     _HOST + ".example.net", _HOST + "." + _HOST + ".domain", "localhost", "127.0.0.1"):
            with self.subTest(host=host):
                self.reject(who="1@" + host)
        for route in ("", "gateway7@" + _HOST, "1@" + _HOST + "\n", _WHO + " 2@" + _HOST, None):
            with self.subTest(route=route):
                self.reject(who=route)
        self.host = ""
        self.reject()
        self.dll.CreateToolhelp32Snapshot.assert_not_called()

    def test_remote_unknown_or_wrong_gateway_location(self):
        for bad in ("//server/share/misc/gateway.exe", "D:relative/misc/gateway.exe",
                    "misc/gateway.exe", "D:/bin/gateway.exe", "D:/e105/misc/another.exe",
                    "D:/e105/../e106/misc/gateway.exe"):
            with self.subTest(path=bad):
                self.reject(Path(bad))
        for kind in (0, 1, 4, 5):
            with self.subTest(kind=kind):
                self.dll.GetDriveTypeW.return_value = kind
                self.reject()
        self.dll.OpenProcess.assert_not_called()

    def test_process_enumeration_is_complete_and_session_must_be_unambiguous(self):
        for rows in ([], [(98, "get.exe")], [(64, "gfx.exe")], [(64, "get.exe.bak")],
                     [(64, "get.exe"), (101, "get.exe")], [(64, "get.exe"), (65, "get.exe")]):
            with self.subTest(rows=rows):
                self.last_error = 0
                self.sessions[65] = 3
                self.rows = rows
                self.reject()
        self.rows = [(64, "get.exe")]
        for self.end_error in (0, 5, 299):
            self.reject()
        self.dll.OpenProcess.assert_not_called()

    def test_changed_windows_session_or_runtime_path_blocks_even_with_matching_basename(self):
        for self.image in ("D:\\other\\e105\\get\\get.exe", "D:\\MockSuite\\e106\\get\\get.exe",
                           "D:\\MockSuite\\e105\\get\\gfx.exe", "get.exe", ""):
            self.reject()
        self.image = _IMAGE
        self.rows = [(64, "get.exe")]

        def change(*args):
            self.sessions[64] = 4
            return self._image(*args)

        self.dll.QueryFullProcessImageNameW.side_effect = change
        self.reject()
        self.dll.GetProcessTimes.assert_not_called()

    def test_early_failures_cannot_bind_or_disclose_paths(self):
        for name, value in (("GetComputerNameW", False), ("ProcessIdToSessionId", False),
                            ("CreateToolhelp32Snapshot", None), ("CreateToolhelp32Snapshot", ct.c_void_p(-1).value),
                            ("Process32FirstW", False), ("OpenProcess", None), ("CloseHandle", False)):
            with self.subTest(name=name), patch.object(self.dll, name, return_value=value):
                self.reject()
        self.dll.GetProcessTimes.assert_not_called()
        _kernel.cache_clear()
        self.loader.side_effect = OSError("D:\\MockSuite\\secret")
        self.reject()

    def test_incomplete_image_or_unavailable_birth_time_fails_closed(self):
        def truncated(handle, flags, buffer, count):
            self._image(handle, flags, buffer, count)
            count._obj.value -= 1
            return True

        with patch.object(self.dll, "QueryFullProcessImageNameW", side_effect=truncated):
            self.reject()
        self.dll.GetProcessTimes.assert_not_called()
        self.dll.GetProcessTimes.side_effect = OSError("secret")
        self.reject()
        self.assertEqual([c.args[0] for c in self.dll.CloseHandle.call_args_list], [_SNAPSHOT, _HANDLE] * 2)

    def test_unreadable_or_exited_process_always_releases_handles(self):
        for name, value in (("QueryFullProcessImageNameW", False), ("GetProcessTimes", False),
                            ("WaitForSingleObject", 0), ("WaitForSingleObject", 0xFFFFFFFF)):
            with self.subTest(name=name), patch.object(self.dll, name, return_value=value):
                self.dll.CloseHandle.reset_mock()
                self.reject()
                self.assertEqual([c.args[0] for c in self.dll.CloseHandle.call_args_list], [_SNAPSHOT, _HANDLE])
        self.created = 0
        self.reject()
