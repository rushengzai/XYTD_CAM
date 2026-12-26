"""Windows 同卷发布的权限继承和事务提交前的访问检查。"""

from __future__ import annotations

import ctypes
import os
import stat
from contextlib import contextmanager
from ctypes import byref, wintypes as w
from pathlib import Path
from typing import Sequence


if os.name == "nt":
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _security = ctypes.WinDLL("advapi32", use_last_error=True)

    def _bind(library, name, result, *args):
        function = getattr(library, name)
        function.restype = result
        function.argtypes = args
        return function

    _open = _bind(_kernel, "CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID,
                  w.DWORD, w.DWORD, w.HANDLE)
    _close = _bind(_kernel, "CloseHandle", w.BOOL, w.HANDLE)
    _process = _bind(_kernel, "GetCurrentProcess", w.HANDLE)
    _free = _bind(_kernel, "LocalFree", w.HANDLE, w.HANDLE)
    _init_acl = _bind(_security, "InitializeAcl", w.BOOL, w.LPVOID, w.DWORD, w.DWORD)
    _set_acl = _bind(_security, "SetSecurityInfo", w.DWORD, w.HANDLE, w.DWORD, w.DWORD,
                     w.LPVOID, w.LPVOID, w.LPVOID, w.LPVOID)
    _get_sd = _bind(_security, "GetNamedSecurityInfoW", w.DWORD, w.LPWSTR, w.DWORD, w.DWORD,
                    w.LPVOID, w.LPVOID, w.LPVOID, w.LPVOID, ctypes.POINTER(w.LPVOID))
    _open_token = _bind(_security, "OpenProcessToken", w.BOOL, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE))
    _token_info = _bind(_security, "GetTokenInformation", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID,
                        w.DWORD, ctypes.POINTER(w.DWORD))
    _duplicate = _bind(_security, "DuplicateToken", w.BOOL, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE))
    _access = _bind(_security, "AccessCheck", w.BOOL, w.LPVOID, w.HANDLE, w.DWORD, w.LPVOID,
                    w.LPVOID, ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD), ctypes.POINTER(w.BOOL))


_FILE_READ = 0x120089
_FILE_EXECUTE = 0x1200A0
_SE_FILE_OBJECT = 1


def _require(success) -> None:
    if not success:
        raise ctypes.WinError(ctypes.get_last_error())


@contextmanager
def inherit_destination_acl(source: Path, target: Path):
    """提前打开私有暂存件，改名并登记回滚后再按新父目录继承，避免按路径修改其他对象。"""
    if os.name != "nt":
        yield
        return
    # READ_CONTROL | WRITE_DAC，允许共享删除以便改名，支持目录且不跟随重解析点。
    handle = _open(str(source), 0x60000, 7, None, 3, 0x02200000, None)
    _require(handle != w.HANDLE(-1).value)
    try:
        yield
        # 有效的空 ACL（绝不能传 NULL DACL）清除暂存件私有规则。
        # DACL_SECURITY_INFORMATION | UNPROTECTED_DACL_SECURITY_INFORMATION
        # 由系统从正式父目录重新继承，目录变更同步传播到未保护的载荷子树。
        empty = ctypes.create_string_buffer(8)
        _require(_init_acl(empty, len(empty), 2))
        status = _set_acl(handle, _SE_FILE_OBJECT, 0x20000004, None, None, empty, None)
        if status:
            raise RuntimeError(f"无法继承安装目标的权限：{target}（Windows 错误 {status}）")
    finally:
        _close(handle)


@contextmanager
def _reader_token():
    """UAC 提权进程取关联的受限令牌。未拆分的令牌只能核验当前身份。"""
    process, linked, reader = w.HANDLE(), w.HANDLE(), w.HANDLE()
    _require(_open_token(_process(), 0x000A, byref(process)))  # TOKEN_QUERY | TOKEN_DUPLICATE
    try:
        size, elevation = w.DWORD(), w.DWORD()
        _require(_token_info(process, 18, byref(elevation), ctypes.sizeof(elevation), byref(size)))
        if elevation.value == 2:  # TokenElevationTypeFull
            _require(_token_info(process, 19, byref(linked), ctypes.sizeof(linked), byref(size)))
        _require(_duplicate(linked if linked else process, 1, byref(reader)))  # SecurityIdentification
        yield reader
    finally:
        for token in (reader, linked, process):
            if token:
                _close(token)


def _verify_path(token, path: Path, execute: bool) -> None:
    descriptor = w.LPVOID()
    # AccessCheck 要求安全描述符同时包含所有者、主组与 DACL。
    status = _get_sd(str(path), _SE_FILE_OBJECT, 7, None, None, None, None, byref(descriptor))
    if status:
        raise ctypes.WinError(status)
    try:
        mapping = (w.DWORD * 4)(_FILE_READ, 0x120116, _FILE_EXECUTE, 0x1F01FF)
        required = _FILE_READ | (_FILE_EXECUTE if execute else 0)
        privileges = ctypes.create_string_buffer(256)
        size, granted, allowed = w.DWORD(len(privileges)), w.DWORD(), w.BOOL()
        _require(_access(descriptor, token, required, mapping, privileges, byref(size),
                         byref(granted), byref(allowed)))
        if not allowed.value:
            action = "读取和执行" if execute else "读取"
            raise RuntimeError(f"安装目标缺少{action}权限，请检查目标目录的继承权限：{path}")
    finally:
        _free(descriptor)


def verify_install_access(directory: Path, items: Sequence[str], script: Path, bindings: Path) -> None:
    """仅核验活动入口和受管载荷，不遍历安装目录中的其他用户文件。"""
    if os.name != "nt":
        return
    try:
        with _reader_token() as token:
            def check(path: Path) -> None:
                info = path.lstat()
                if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise RuntimeError(f"安装目标含有重定向路径：{path}")
                is_dir = stat.S_ISDIR(info.st_mode)
                _verify_path(token, path, is_dir or path.suffix.lower() in (".exe", ".dll", ".pyd"))
                if is_dir:
                    for child in path.iterdir():
                        check(child)

            _verify_path(token, directory, True)
            for name in items:
                check(directory / name)
            _verify_path(token, script, False)
            _verify_path(token, bindings, False)
    except OSError as exc:
        raise RuntimeError(f"无法核验安装目标的读取和执行权限：{exc}") from exc
