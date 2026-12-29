"""在工作区独立模拟安装，核验 Windows 实际文件权限和回退。"""

from __future__ import annotations

import ctypes
import os
import tempfile
import unittest
from ctypes import byref, wintypes as w
from pathlib import Path
from unittest.mock import patch

from tests.temp_paths import temp_dir
from xytd_cam.modules import installer
import xytd_cam.modules.installer as permissions

if __package__:
    from . import test_installer as fixtures
else:
    import test_installer as fixtures


def _dacl(path: Path) -> bytes:
    get_security = permissions._bind(permissions._security, "GetFileSecurityW", w.BOOL,
                                     w.LPCWSTR, w.DWORD, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD))
    size = w.DWORD()
    get_security(str(path), 4, None, 0, byref(size))
    descriptor = ctypes.create_string_buffer(size.value)
    permissions._require(get_security(str(path), 4, descriptor, len(descriptor), byref(size)))
    return descriptor.raw


@unittest.skipUnless(os.name == "nt", "Windows 文件权限")
class InstallerPermissionTests(fixtures.InstallerCase):
    def setUp(self):
        super().setUp()
        self.original = fixtures.binding("F10", "prior.csh").encode("ascii")
        self.bindings.write_bytes(self.original)
        self.csh.parent.mkdir()
        self.csh.write_bytes(b"prior launcher")
        self.dll = self.install_dir / "_internal/PyQt5/test.dll"
        self.runner = self.install_dir / "XYTD_Runner.exe"

    def snapshot(self):
        return {p: (_dacl(p), None if p.is_dir() else p.read_bytes())
                for p in self.root.rglob("*") if p != self.payload}

    def test_private_scratch_is_distinct_while_another_fixture_is_active(self):
        with temp_dir() as other, tempfile.TemporaryDirectory(dir=self.root) as private:
            reference = self.root / "inherited"
            reference.mkdir()
            self.assertEqual(_dacl(Path(other)), _dacl(self.root))
            self.assertNotEqual(_dacl(Path(private)), _dacl(reference))

    def assert_inherited(self, path):
        reference = path.with_name("reference")
        if path.is_dir():
            reference.mkdir()
        else:
            reference.touch()
        try:
            self.assertEqual(_dacl(path), _dacl(reference), path)
        finally:
            if reference.is_dir():
                reference.rmdir()
            else:
                reference.unlink()

    def test_new_upgrade_and_restored_genesis_files_inherit_actual_parent_permissions(self):
        for version in (b"v1", b"v2"):
            self.create_payload(version, extra="_internal/PyQt5/Qt5/module.pyd")
            with patch.object(permissions, "_verify_path", wraps=permissions._verify_path) as verify:
                result = self.service.install(self.request)
            self.assertTrue(result.ok, result.message)
            checked = {call.args[1]: call.args[2] for call in verify.call_args_list}
            for path in (self.install_dir, *self.install_dir.rglob("*"), self.csh, self.bindings):
                self.assert_inherited(path)
                self.assertEqual(checked[path], path.is_dir() or path.suffix in (".exe", ".dll", ".pyd"))
            self.assertEqual(self.runner.read_bytes(), version)
            for backup, live in ((self.backup, self.bindings), (Path(str(self.csh) + ".xytd.bak"), self.csh)):
                self.assertNotEqual(_dacl(backup), _dacl(live))
                self.assertNotIn(backup, checked)
        result = self.service.uninstall(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.csh.read_bytes(), b"prior launcher")
        self.assertEqual(self.bindings.read_bytes(), self.original)
        self.assert_inherited(self.csh)
        self.assert_inherited(self.bindings)

    def test_failed_inheritance_rolls_back_before_commit(self):
        before = self.snapshot()
        with patch.object(permissions, "_set_acl", return_value=5):
            result = self.service.install(self.request)
        self.assertFalse(result.ok)
        self.assertIn("无法继承", result.message)
        self.assertEqual(self.snapshot(), before)

    def test_access_denial_after_binding_update_restores_original_bytes_and_acl(self):
        self.assertTrue(self.service.install(self.request).ok)
        self.bindings.write_bytes(self.original)
        self.create_payload(b"v2")
        before = self.snapshot()
        actual = permissions._get_sd

        def read_only_dll(name, kind, flags, owner, group, dacl, sacl, descriptor):
            if Path(name) != self.dll:
                return actual(name, kind, flags, owner, group, dacl, sacl, descriptor)
            # 只替换本次查询的描述符，实际由 Windows AccessCheck 判断只读权限不足以加载 DLL。
            convert = permissions._bind(permissions._security, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
                                        w.BOOL, w.LPCWSTR, w.DWORD, ctypes.POINTER(w.LPVOID), w.LPVOID)
            permissions._require(convert("O:SYG:SYD:P(A;;0x120089;;;WD)", 1, descriptor, None))
            return 0

        with patch.object(permissions, "_get_sd", side_effect=read_only_dll):
            result = self.service.install(self.request)
        self.assertFalse(result.ok)
        self.assertIn("读取和执行", result.message)
        self.assertIn(str(self.dll), result.message)
        self.assertEqual(self.snapshot(), before)

    def test_failed_rollback_keeps_and_reports_originals_in_both_workspaces(self):
        self.assertTrue(self.service.install(self.request).ok)
        originals = {path: (path.read_bytes(), _dacl(path)) for path in (self.runner, self.csh)}
        self.create_payload(b"v2")
        replace = Path.replace

        def locked(path, destination):
            if path.name.startswith(".old-") and destination in originals:
                raise PermissionError("locked during rollback")
            return replace(path, destination)

        with patch.object(Path, "replace", locked), \
                patch.object(installer, "verify_install_access", side_effect=RuntimeError("access denied")):
            result = self.service.install(self.request)
        self.assertFalse(result.ok)
        self.assertIn("回退未完成", result.message)
        for target, original in originals.items():
            saved, = self.root.rglob(".old-" + target.name)
            self.assertIn(str(saved.parent), result.message)
            self.assertEqual((saved.read_bytes(), _dacl(saved)), original)
        self.assertFalse(any(self.root.rglob("*.xytd-install.lock")))

    def test_elevated_process_uses_linked_token_and_closes_handles(self):
        def open_token(process, flags, output):
            output._obj.value = 41
            return True

        def query(handle, kind, output, size, returned):
            output._obj.value = {18: 2, 19: 42}[kind]
            return True

        def duplicate(handle, level, output):
            self.assertEqual(handle.value, 42)
            output._obj.value = 43
            return True

        with patch.object(permissions, "_open_token", side_effect=open_token), \
                patch.object(permissions, "_token_info", side_effect=query), \
                patch.object(permissions, "_duplicate", side_effect=duplicate), \
                patch.object(permissions, "_close") as close:
            with permissions._reader_token() as token:
                self.assertEqual(token.value, 43)
        self.assertEqual([call.args[0].value for call in close.call_args_list], [43, 42, 41])
