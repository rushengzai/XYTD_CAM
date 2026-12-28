"""只读枚举交互桌面上同一 Genesis 实例的 Xmanager 图形窗口。"""

from __future__ import annotations

import ctypes as ct
import re
from contextlib import contextmanager
from ctypes import wintypes as wt
from dataclasses import dataclass
from functools import cache
from pathlib import PureWindowsPath

from xytd_cam.core.genesis_instance import (
    GenesisInstance, _birth_time, _INVALID_HANDLE, _kernel, _NO_MORE_FILES, _ProcessEntry,
    _SNAP_PROCESS, _windows_session,
)

_ERROR = "无法核实 Genesis 图形窗口。请核对编辑页后刷新。"
_DESKTOP_READOBJECTS = 0x0001


@dataclass(frozen=True, slots=True, repr=False)
class EditorWindows:
    host: tuple[int, int, int]  # Xmanager PID、创建时间、GenFlex 主窗口
    editors: frozenset[int]
    # 最小化时标题可能变成 Step 和料号。仅用于保留以前已核实的编辑页。
    iconic: frozenset[int]
    # 图标不能证明活动页。仅在显式选择工单后用于识别其他料号的最小化窗口。
    editor_icons: frozenset[int] = frozenset()
    icon_jobs: tuple[tuple[int, str], ...] = ()
    icon_pages: tuple[tuple[str, str], ...] = ()


@cache
def _user():
    dll = ct.WinDLL("user32", use_last_error=True)
    callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    signatures = (
        ("OpenInputDesktop", wt.HANDLE, (wt.DWORD, wt.BOOL, wt.DWORD)),
        ("EnumDesktopWindows", wt.BOOL, (wt.HANDLE, callback, wt.LPARAM)),
        ("CloseDesktop", wt.BOOL, (wt.HANDLE,)),
        ("GetWindowThreadProcessId", wt.DWORD, (wt.HWND, wt.LPDWORD)),
        ("IsWindowVisible", wt.BOOL, (wt.HWND,)),
        ("IsIconic", wt.BOOL, (wt.HWND,)),
        ("GetClassNameW", ct.c_int, (wt.HWND, wt.LPWSTR, ct.c_int)),
        ("GetWindowTextW", ct.c_int, (wt.HWND, wt.LPWSTR, ct.c_int)),
    )
    for name, result, args in signatures:
        function = getattr(dll, name)
        function.restype = result
        function.argtypes = args
    return dll, callback


def _hosts(kernel, instance: GenesisInstance, image: PureWindowsPath) -> dict[int, int]:
    """先筛选同一 Windows 会话的宿主，读标题前核验完整镜像。"""
    snapshot = kernel.CreateToolhelp32Snapshot(_SNAP_PROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE:
        raise RuntimeError(_ERROR)
    found = {}
    try:
        entry = _ProcessEntry()
        entry.dwSize = ct.sizeof(entry)
        if not kernel.Process32FirstW(snapshot, ct.byref(entry)):
            raise RuntimeError(_ERROR)
        while True:
            pid = entry.th32ProcessID
            if (entry.szExeFile.casefold() == "xmanager.exe"
                    and _windows_session(kernel, pid) == instance.windows_session):
                found[pid] = _birth_time(kernel, pid, instance.windows_session, image)
            ct.set_last_error(0)
            if not kernel.Process32NextW(snapshot, ct.byref(entry)):
                if ct.get_last_error() != _NO_MORE_FILES:
                    raise RuntimeError(_ERROR)
                return found
    finally:
        if not kernel.CloseHandle(snapshot):
            raise RuntimeError(_ERROR)


@contextmanager
def _input_desktop(user):
    desktop = user.OpenInputDesktop(0, False, _DESKTOP_READOBJECTS)
    if not desktop:
        raise RuntimeError(_ERROR)
    try:
        yield desktop
    finally:
        if not user.CloseDesktop(desktop):
            raise RuntimeError(_ERROR)


def _enumerate(user, callback, desktop, hosts: dict[int, int]) -> list[tuple[int, int]]:
    windows = []

    @callback
    def visit(hwnd, unused):
        try:
            pid = wt.DWORD()
            if user.GetWindowThreadProcessId(hwnd, ct.byref(pid)) and pid.value in hosts:
                windows.append((pid.value, hwnd))
            return True
        except Exception:
            # ctypes 不会将回调异常传回 Python 调用者，必须让枚举失败。
            return False

    if not user.EnumDesktopWindows(desktop, visit, 0):
        raise RuntimeError(_ERROR)
    return windows


def _confirm_owner(user, hwnd: int, pid: int) -> None:
    owner = wt.DWORD()
    if not user.GetWindowThreadProcessId(hwnd, ct.byref(owner)) or owner.value != pid:
        raise RuntimeError(_ERROR)


def _collect(instance: GenesisInstance, hosts: dict[int, int], user, windows) -> EditorWindows | None:
    session = instance.session.split(".", 1)[0]
    title = re.compile(
        r"(GenFlex|Graphic Editor) ([0-9]+(?:\.[0-9]+)+\([0-9]+\)) "
        rf"\({re.escape(session)} - Windows, pid:{instance.pid}\)", re.ASCII | re.IGNORECASE,
    )
    main = []
    editors = {}
    iconic = {}
    hints = {}
    for pid, hwnd in windows:
        minimized = user.IsIconic(hwnd)
        if not minimized and not user.IsWindowVisible(hwnd):
            continue
        name = ct.create_unicode_buffer(256)
        if not user.GetClassNameW(hwnd, name, len(name)):
            raise RuntimeError(_ERROR)
        if name.value != "Xmanager:XFrame":
            continue
        if minimized:
            iconic[hwnd] = pid
        # 从枚举到逐窗核对之间 HWND 可能被复用，读取标题前后都要确认归属。
        _confirm_owner(user, hwnd, pid)
        caption = ct.create_unicode_buffer(512)
        ct.set_last_error(0)
        if not user.GetWindowTextW(hwnd, caption, len(caption)) and ct.get_last_error():
            raise RuntimeError(_ERROR)
        match = title.fullmatch(caption.value)
        _confirm_owner(user, hwnd, pid)
        if minimized and re.fullmatch(r"\S+ of \S+", caption.value):
            step, _, job = caption.value.partition(" of ")
            hints[hwnd] = job, step
        if not match:
            continue
        if match[1].casefold() == "genflex":
            main.append((pid, hwnd, match[2]))
        else:
            editors[hwnd] = (pid, match[2])
    if not main and not editors:
        return None
    if len(main) != 1:
        raise RuntimeError(_ERROR)
    host, parent, version = main[0]
    if any(owner != (host, version) for owner in editors.values()):
        raise RuntimeError(_ERROR)
    icons = frozenset(h for h, pid in iconic.items() if pid == host and h != parent)
    return EditorWindows((host, hosts[host], parent), frozenset(editors), icons, icons.intersection(hints),
                         tuple((h, page[0]) for h, page in hints.items() if h in icons),
                         tuple(page for h, page in hints.items() if h in icons))


def editor_windows(instance: GenesisInstance) -> EditorWindows | None:
    """仅识别本地安装的 Xmanager。主窗口存在、编辑页全关时仍返回宿主证据。"""
    image = PureWindowsPath(instance.image)
    if not image.is_absolute():
        return None
    if image.name.casefold() != "get.exe" or image.parent.name.casefold() != "get":
        raise RuntimeError(_ERROR)
    expected = image.parent.parent.parent / "sys" / "Xmanager" / "XMANAGER.EXE"
    try:
        kernel = _kernel()
        hosts = _hosts(kernel, instance, expected)
        if not hosts:
            return None
        user, callback = _user()
        with _input_desktop(user) as desktop:
            windows = _enumerate(user, callback, desktop, hosts)
            result = _collect(instance, hosts, user, windows)
        for pid, stamp in hosts.items():
            if _birth_time(kernel, pid, instance.windows_session, expected) != stamp:
                raise RuntimeError(_ERROR)
        return result
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, ct.ArgumentError):
        raise RuntimeError(_ERROR) from None
