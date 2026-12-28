"""独立于桌面和日志，核对本机 Gateway 对应的 Genesis 客户端进程。"""

from __future__ import annotations

import ctypes as ct
import re
from ctypes import wintypes as wt
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PureWindowsPath

_ERROR = "无法确认本机唯一的 Genesis 实例。请核对安装位置与运行中的会话，重新打开编辑页后刷新。"
_SNAP_PROCESS = 0x00000002
_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x100000
_WAIT_TIMEOUT = 258
_NO_MORE_FILES = 18
_INVALID_HANDLE = ct.c_void_p(-1).value


@dataclass(frozen=True, slots=True, repr=False)
class GenesisInstance:
    session: str
    windows_session: int
    image: str
    pid: int
    created: int  # FILETIME 原始 100 ns 计数，不能舍入到秒。


class _ProcessEntry(ct.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ct.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD),
        ("szExeFile", wt.WCHAR * 260),
    ]


@cache  # 仅复用 DLL 和函数签名，每次核对都重新读取进程表。
def _kernel():
    dll = ct.WinDLL("kernel32", use_last_error=True)
    time_ptr = ct.POINTER(wt.FILETIME)
    signatures = (
        ("GetComputerNameW", wt.BOOL, (wt.LPWSTR, wt.LPDWORD)),
        ("GetDriveTypeW", wt.UINT, (wt.LPCWSTR,)),
        ("GetCurrentProcessId", wt.DWORD, ()),
        ("ProcessIdToSessionId", wt.BOOL, (wt.DWORD, wt.LPDWORD)),
        ("CreateToolhelp32Snapshot", wt.HANDLE, (wt.DWORD, wt.DWORD)),
        ("Process32FirstW", wt.BOOL, (wt.HANDLE, ct.POINTER(_ProcessEntry))),
        ("Process32NextW", wt.BOOL, (wt.HANDLE, ct.POINTER(_ProcessEntry))),
        ("OpenProcess", wt.HANDLE, (wt.DWORD, wt.BOOL, wt.DWORD)),
        ("QueryFullProcessImageNameW", wt.BOOL, (wt.HANDLE, wt.DWORD, wt.LPWSTR, wt.LPDWORD)),
        ("GetProcessTimes", wt.BOOL, (wt.HANDLE, time_ptr, time_ptr, time_ptr, time_ptr)),
        ("WaitForSingleObject", wt.DWORD, (wt.HANDLE, wt.DWORD)),
        ("CloseHandle", wt.BOOL, (wt.HANDLE,)),
    )
    for name, result, args in signatures:
        function = getattr(dll, name)
        function.restype = result
        function.argtypes = args
    return dll


def _local_image(dll, gateway: Path, session: str) -> PureWindowsPath:
    # E105 可重复写入同一 NetBIOS 主机名。禁止仅用首段、后缀或环境变量猜测本机。
    route = re.fullmatch(r"[0-9]+@([A-Za-z0-9][A-Za-z0-9._-]*)", session)
    name = ct.create_unicode_buffer(16)
    size = wt.DWORD(len(name))
    if not route or not dll.GetComputerNameW(name, ct.byref(size)):
        raise RuntimeError(_ERROR)
    host = name.value.casefold()
    if (not host or not name.value.isascii() or size.value != len(name.value)
            or route[1].casefold() not in (host, f"{host}.{host}")):
        raise RuntimeError(_ERROR)

    path = PureWindowsPath(gateway)
    if (not path.is_absolute() or not re.fullmatch("[a-zA-Z]:", path.drive)
            or path.name.casefold() != "gateway.exe" or path.parent.name.casefold() != "misc"
            or any(part.endswith((" ", ".")) or ":" in part or "\0" in part for part in path.parts[1:])
            or dll.GetDriveTypeW(path.anchor) not in (2, 3, 6)):  # 本机可移动盘、固定盘、内存盘
        raise RuntimeError(_ERROR)
    return path.parent.parent / "get" / "get.exe"


def _windows_session(dll, pid: int) -> int:
    session = wt.DWORD()
    if not pid or not dll.ProcessIdToSessionId(pid, ct.byref(session)):
        raise RuntimeError(_ERROR)
    return session.value


def _unique_pid(dll, windows_session: int) -> int:
    snapshot = dll.CreateToolhelp32Snapshot(_SNAP_PROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE:
        raise RuntimeError(_ERROR)
    try:
        entry = _ProcessEntry()
        entry.dwSize = ct.sizeof(entry)
        if not dll.Process32FirstW(snapshot, ct.byref(entry)):
            raise RuntimeError(_ERROR)
        found = None
        while True:
            pid = entry.th32ProcessID
            if entry.szExeFile.casefold() == "get.exe" and _windows_session(dll, pid) == windows_session:
                if found is not None:
                    raise RuntimeError(_ERROR)
                found = pid
            ct.set_last_error(0)
            if not dll.Process32NextW(snapshot, ct.byref(entry)):
                if ct.get_last_error() != _NO_MORE_FILES or found is None:
                    raise RuntimeError(_ERROR)
                return found
    finally:
        if not dll.CloseHandle(snapshot):
            raise RuntimeError(_ERROR)


def _birth_time(dll, pid: int, windows_session: int, expected: PureWindowsPath) -> int:
    handle = dll.OpenProcess(_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, pid)
    if not handle or handle == _INVALID_HANDLE:
        raise RuntimeError(_ERROR)
    try:
        name = ct.create_unicode_buffer(32768)
        size = wt.DWORD(len(name))
        if (not dll.QueryFullProcessImageNameW(handle, 0, name, ct.byref(size))
                or size.value * 2 != len(name.value.encode("utf-16-le")) or PureWindowsPath(name.value) != expected
                or _windows_session(dll, pid) != windows_session):
            raise RuntimeError(_ERROR)
        # 在同一句柄上核对镜像、出生时间和存活状态，避免按 PID 分别查询时进程被替换。
        created, exited, kernel, user = (wt.FILETIME() for _ in range(4))
        if not dll.GetProcessTimes(handle, ct.byref(created), ct.byref(exited), ct.byref(kernel), ct.byref(user)):
            raise RuntimeError(_ERROR)
        stamp = (created.dwHighDateTime << 32) | created.dwLowDateTime
        if not stamp or dll.WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT:
            raise RuntimeError(_ERROR)
        return stamp
    finally:
        if not dll.CloseHandle(handle):
            raise RuntimeError(_ERROR)


def local_instance(gateway: Path, session: str) -> GenesisInstance:
    """每次重新取证。WHO、PID、路径或日志中的任何单一字段都不足以确认进程。"""
    try:
        dll = _kernel()
        image = _local_image(dll, gateway, session)
        windows_session = _windows_session(dll, dll.GetCurrentProcessId())
        pid = _unique_pid(dll, windows_session)
        stamp = _birth_time(dll, pid, windows_session, image)
        return GenesisInstance(session, windows_session, str(image).casefold(), pid, stamp)
    except (AttributeError, OSError, RuntimeError, ValueError, TypeError, ct.ArgumentError):
        raise RuntimeError(_ERROR) from None
