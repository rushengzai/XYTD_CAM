"""Genesis 实例、图形窗口、工单清单与编辑页识别。"""

from __future__ import annotations

import ctypes as ct
import re
import subprocess
import tempfile
from contextlib import contextmanager
from ctypes import wintypes as wt
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Callable

from .genesis_log import parse_group_timeline, read_instance_log

if TYPE_CHECKING:
    from .gateway_client import GatewayClient

_INSTANCE_ERROR = "无法确认本机唯一的 Genesis 实例。请核对安装位置与运行中的会话，重新打开编辑页后刷新。"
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
        raise RuntimeError(_INSTANCE_ERROR)
    host = name.value.casefold()
    if (not host or not name.value.isascii() or size.value != len(name.value)
            or route[1].casefold() not in (host, f"{host}.{host}")):
        raise RuntimeError(_INSTANCE_ERROR)

    path = PureWindowsPath(gateway)
    if (not path.is_absolute() or not re.fullmatch("[a-zA-Z]:", path.drive)
            or path.name.casefold() != "gateway.exe" or path.parent.name.casefold() != "misc"
            or any(part.endswith((" ", ".")) or ":" in part or "\0" in part for part in path.parts[1:])
            or dll.GetDriveTypeW(path.anchor) not in (2, 3, 6)):  # 本机可移动盘、固定盘、内存盘
        raise RuntimeError(_INSTANCE_ERROR)
    return path.parent.parent / "get" / "get.exe"


def _windows_session(dll, pid: int) -> int:
    session = wt.DWORD()
    if not pid or not dll.ProcessIdToSessionId(pid, ct.byref(session)):
        raise RuntimeError(_INSTANCE_ERROR)
    return session.value


def _unique_pid(dll, windows_session: int) -> int:
    snapshot = dll.CreateToolhelp32Snapshot(_SNAP_PROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE:
        raise RuntimeError(_INSTANCE_ERROR)
    try:
        entry = _ProcessEntry()
        entry.dwSize = ct.sizeof(entry)
        if not dll.Process32FirstW(snapshot, ct.byref(entry)):
            raise RuntimeError(_INSTANCE_ERROR)
        found = None
        while True:
            pid = entry.th32ProcessID
            if entry.szExeFile.casefold() == "get.exe" and _windows_session(dll, pid) == windows_session:
                if found is not None:
                    raise RuntimeError(_INSTANCE_ERROR)
                found = pid
            ct.set_last_error(0)
            if not dll.Process32NextW(snapshot, ct.byref(entry)):
                if ct.get_last_error() != _NO_MORE_FILES or found is None:
                    raise RuntimeError(_INSTANCE_ERROR)
                return found
    finally:
        if not dll.CloseHandle(snapshot):
            raise RuntimeError(_INSTANCE_ERROR)


def _birth_time(dll, pid: int, windows_session: int, expected: PureWindowsPath) -> int:
    handle = dll.OpenProcess(_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, pid)
    if not handle or handle == _INVALID_HANDLE:
        raise RuntimeError(_INSTANCE_ERROR)
    try:
        name = ct.create_unicode_buffer(32768)
        size = wt.DWORD(len(name))
        if (not dll.QueryFullProcessImageNameW(handle, 0, name, ct.byref(size))
                or size.value * 2 != len(name.value.encode("utf-16-le")) or PureWindowsPath(name.value) != expected
                or _windows_session(dll, pid) != windows_session):
            raise RuntimeError(_INSTANCE_ERROR)
        # 在同一句柄上核对镜像、出生时间和存活状态，避免按 PID 分别查询时进程被替换。
        created, exited, kernel, user = (wt.FILETIME() for _ in range(4))
        if not dll.GetProcessTimes(handle, ct.byref(created), ct.byref(exited), ct.byref(kernel), ct.byref(user)):
            raise RuntimeError(_INSTANCE_ERROR)
        stamp = (created.dwHighDateTime << 32) | created.dwLowDateTime
        if not stamp or dll.WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT:
            raise RuntimeError(_INSTANCE_ERROR)
        return stamp
    finally:
        if not dll.CloseHandle(handle):
            raise RuntimeError(_INSTANCE_ERROR)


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
        raise RuntimeError(_INSTANCE_ERROR) from None


_WINDOW_ERROR = "无法核实 Genesis 图形窗口。请核对编辑页后刷新。"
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
        raise RuntimeError(_WINDOW_ERROR)
    found = {}
    try:
        entry = _ProcessEntry()
        entry.dwSize = ct.sizeof(entry)
        if not kernel.Process32FirstW(snapshot, ct.byref(entry)):
            raise RuntimeError(_WINDOW_ERROR)
        while True:
            pid = entry.th32ProcessID
            if (entry.szExeFile.casefold() == "xmanager.exe"
                    and _windows_session(kernel, pid) == instance.windows_session):
                found[pid] = _birth_time(kernel, pid, instance.windows_session, image)
            ct.set_last_error(0)
            if not kernel.Process32NextW(snapshot, ct.byref(entry)):
                if ct.get_last_error() != _NO_MORE_FILES:
                    raise RuntimeError(_WINDOW_ERROR)
                return found
    finally:
        if not kernel.CloseHandle(snapshot):
            raise RuntimeError(_WINDOW_ERROR)


@contextmanager
def _input_desktop(user):
    desktop = user.OpenInputDesktop(0, False, _DESKTOP_READOBJECTS)
    if not desktop:
        raise RuntimeError(_WINDOW_ERROR)
    try:
        yield desktop
    finally:
        if not user.CloseDesktop(desktop):
            raise RuntimeError(_WINDOW_ERROR)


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
        raise RuntimeError(_WINDOW_ERROR)
    return windows


def _confirm_owner(user, hwnd: int, pid: int) -> None:
    owner = wt.DWORD()
    if not user.GetWindowThreadProcessId(hwnd, ct.byref(owner)) or owner.value != pid:
        raise RuntimeError(_WINDOW_ERROR)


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
            raise RuntimeError(_WINDOW_ERROR)
        if name.value != "Xmanager:XFrame":
            continue
        if minimized:
            iconic[hwnd] = pid
        # 从枚举到逐窗核对之间 HWND 可能被复用，读取标题前后都要确认归属。
        _confirm_owner(user, hwnd, pid)
        caption = ct.create_unicode_buffer(512)
        ct.set_last_error(0)
        if not user.GetWindowTextW(hwnd, caption, len(caption)) and ct.get_last_error():
            raise RuntimeError(_WINDOW_ERROR)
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
        raise RuntimeError(_WINDOW_ERROR)
    host, parent, version = main[0]
    if any(owner != (host, version) for owner in editors.values()):
        raise RuntimeError(_WINDOW_ERROR)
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
        raise RuntimeError(_WINDOW_ERROR)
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
                raise RuntimeError(_WINDOW_ERROR)
        return result
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, ct.ArgumentError):
        raise RuntimeError(_WINDOW_ERROR) from None


class EditorChanged(RuntimeError):
    """派发脚本前无法核实当前实例或编辑页。"""


def window_view(instance: GenesisInstance) -> EditorWindows | None:
    try:
        return editor_windows(instance)
    except (RuntimeError, OSError) as exc:
        raise EditorChanged(str(exc)) from exc


def validate_name(value: str) -> str:
    """名称将直接用于 COM 参数和 INFO 的 -e 实体名，不做转义或截短。"""
    if (not isinstance(value, str) or value in (".", "..")
            or not re.fullmatch(r"[A-Za-z0-9_.+][A-Za-z0-9_.+-]*", value)):
        raise RuntimeError("料号或 Step 名称无效，无法安全核对工单。")
    return value


def _read_reply(directory: Path, session: str, issue: Callable[[str], None]) -> str:
    if not isinstance(session, str) or not re.fullmatch(r"[0-9]+@[A-Za-z0-9][A-Za-z0-9._-]*", session):
        raise RuntimeError("无法识别 Genesis 会话。")
    try:
        root = directory.resolve(strict=True)
        if not re.fullmatch(r"[A-Za-z0-9_./:~()+-]+", root.as_posix()):
            raise RuntimeError("无法安全使用工单核对目录。")
        folder = Path(tempfile.mkdtemp(dir=root, prefix="jobs_"))
        path = folder / "reply.txt"
        try:
            issue(path.as_posix())
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
                raise RuntimeError("未取得有效的 Genesis 工单核对文件。")
            data = path.read_bytes()
            if data and (not data.isascii() or not data.endswith(b"\n")):
                raise RuntimeError("Genesis 工单核对文件无效或不完整。")
            return data.decode("ascii").replace("\r\n", "\n")
        finally:
            path.unlink(missing_ok=True)
            folder.rmdir()
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("读取 Genesis 工单清单失败，请核对当前会话。") from exc


def _gateway_read(gateway, session: str, directory: Path, command: str) -> str:
    def issue(filename: str) -> None:
        reply = gateway._run(session, command.format(file=filename), timeout=5)
        if reply.returncode or reply.stderr.strip() or reply.stdout.strip() != "0":
            raise RuntimeError("Gateway 未能核实 Genesis 工单清单。")

    return _read_reply(directory, session, issue)


def _unique(names: list[str], kind: str = "Step") -> tuple[str, ...]:
    groups: dict[str, list[str]] = {}
    for name in names:
        groups.setdefault(name.casefold(), []).append(name)
    detail = "、".join(
        f"{'/'.join(dict.fromkeys(group))}（{len(group)} 次）"
        for group in groups.values() if len(group) > 1
    )
    if detail:
        if kind == "工单":
            raise RuntimeError(
                f"检测到同一工单被重复打开：{detail}。请关闭多余的 Genesis 窗口或实例，"
                "只保留一个该工单的编辑窗口后重新加载。"
            )
        raise RuntimeError(f"Genesis 返回的 Step 清单存在同名 Step：{detail}，请核对工单的 Step 清单。")
    return tuple(names)


def _jobs(text: str, session: str) -> tuple[str, ...]:
    jobs = []
    for line in text.split("\n")[:-1]:
        fields = re.fullmatch(r"(\S+)[ \t]+(\S+)", line)
        if not fields or fields[2] != session:
            raise RuntimeError("已打开工单的会话不一致或清单无效，请重新核对。")
        jobs.append(validate_name(fields[1]))
    return _unique(sorted(jobs, key=str.casefold), "工单")


def gateway_jobs(gateway, session: str, directory: Path) -> tuple[str, ...]:
    text = _gateway_read(gateway, session, directory, "COM list_open_jobs,file={file}")
    return _jobs(text, session)


def runner_jobs(client, session: str) -> tuple[str, ...]:
    from xytd_cam.core.genesis_transport import _temp_path

    def issue(filename: str) -> None:
        client.checked_com("list_open_jobs", file=filename)

    return _jobs(_read_reply(_temp_path("jobs").parent, session, issue), session)


def gateway_steps(gateway, session: str, directory: Path, job: str) -> tuple[str, ...]:
    text = _gateway_read(gateway, session, directory, "COM info,out_file={file},write_mode=replace,units=mm,"
                         f"args= -t job -e {validate_name(job)} -d STEPS_LIST")
    # 仅接受完整的 C shell 清单。不能从破损的回复中提取部分名称供用户确认。
    match = re.fullmatch(r"set[ \t]+gSTEPS_LIST[ \t]*=[ \t]*\(([^\r\n]*)\)[ \t]*\n", text)
    if not match:
        raise RuntimeError("未取得完整的 Step 清单，请重新核对工单。")
    steps = []
    body = match[1].strip(" \t")
    for token in re.split(r"[ \t]+", body) if body else ():
        if len(token) < 3 or token[0] != "'" or token[-1] != "'":
            raise RuntimeError("Genesis Step 清单格式无效。")
        steps.append(validate_name(token[1:-1]))
    return _unique(steps)


Choices = tuple[tuple[str, tuple[str, ...]], ...]


class NoOpenTargets(EditorChanged):
    """已成功查询清单，但没有可用目标。"""


@dataclass(frozen=True)
class EditorGroup:
    job: str
    step: str
    group: str


@dataclass(frozen=True)
class ResolvedContext:
    instance: GenesisInstance
    jobs: tuple[str, ...]
    choices: Choices
    job: str
    step: str
    group: str | None
    source: str
    groups: tuple[EditorGroup, ...] = ()
    view: EditorWindows | None = None

    def group_for(self, job: str, step: str) -> str | None:
        return next((page.group for page in self.groups if _key(page.job, page.step) == _key(job, step)), None)


def _key(job: str, step: str) -> tuple[str, str]:
    return job.casefold(), step.casefold()


def _fallback(gateway, directory, instance):
    try:
        session, job, step = gateway.probe_editor(directory, timeout=5, can_dispatch=lambda: True, fresh=True)
    except EditorChanged:
        raise
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return None
    if session != instance.session:
        raise EditorChanged("核对编辑页期间 Genesis 会话已变化，请刷新。")
    return _key(job, step)


def resolve_editor(instance: GenesisInstance, jobs: tuple[str, ...], choices: Choices,
                   gateway: GatewayClient, directory: Path, *, allow_display: bool = True) -> ResolvedContext:
    """已取到清单时复用同一次决策，避免旧入口与工作台采用不同排序。"""
    inventory = {_key(job, step): (job, step) for job, steps in choices for step in steps}
    view = window_view(instance)
    visible = view is None or bool(view.editors - view.iconic)
    hidden = {_key(*page) for page in view.icon_pages} if view else set()
    groups: tuple[EditorGroup, ...] = ()
    job = step = source = ""
    group = None
    if visible:
        timeline = parse_group_timeline(read_instance_log(instance), instance)
        groups = tuple(EditorGroup(*inventory[_key(*page)], gid)
                       for gid, page in timeline.groups if _key(*page) in inventory and _key(*page) not in timeline.closed)
        active_key = _key(*timeline.active) if timeline.active else None
        if active_key in inventory and active_key not in hidden and active_key not in timeline.closed:
            candidate = next((item for item in groups if _key(item.job, item.step) == active_key), None)
            if candidate is None:
                job, step = inventory[active_key]
                source = "log_open"
        else:
            candidate = next((item for item in groups if _key(item.job, item.step) not in hidden), None)
        if candidate:
            job, step, group, source = candidate.job, candidate.step, candidate.group, "log_group"
        elif not job and view and allow_display:
            fallback = _fallback(gateway, directory, instance)
            if fallback in inventory and fallback not in hidden and fallback not in timeline.closed:
                job, step = inventory[fallback]
                source = "display_conf"
    if not job and len(jobs) == 1 and len(inventory) == 1:
        job, step = next(iter(inventory.values()))
        source = "single_step"
    if window_view(instance) != view:
        raise EditorChanged("识别期间 Genesis 图形窗口已变化，请刷新。")
    return ResolvedContext(instance, jobs, choices, job, step, group, source, groups, view)


def resolve_context(gateway: GatewayClient, directory: Path, *, allow_display: bool = True) -> ResolvedContext:
    instance = gateway.unique_instance()
    jobs = gateway_jobs(gateway, instance.session, directory)
    if not jobs:
        raise NoOpenTargets("请先打开工单及目标 Step 编辑页。")
    choices = tuple((job, steps) for job in jobs
                    if (steps := gateway_steps(gateway, instance.session, directory, job)))
    if not choices:
        raise NoOpenTargets("当前工单没有可用的 Step，请核对后刷新。")
    context = resolve_editor(instance, jobs, choices, gateway, directory, allow_display=allow_display)
    if gateway.unique_instance() != instance:
        raise EditorChanged("识别期间 Genesis 实例已变化，请刷新。")
    return context
