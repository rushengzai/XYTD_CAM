"""Keep test scratch directories in the ignored, workspace-local build tree."""

import os
import shutil
import stat
import tempfile
import time
import weakref
from pathlib import Path
from uuid import uuid4


_BASE = Path(__file__).resolve().parents[1] / "build" / "test_tmp"


def test_tmp_dir() -> Path:
    _BASE.mkdir(parents=True, exist_ok=True)
    return _BASE


test_tmp_dir.__test__ = False  # pytest must not collect the imported helper.


def _remove_readonly(func, path, exc):
    # Windows 不能直接删除 Git 写入的只读对象。保留其他清理错误。
    if func is not os.unlink or not isinstance(exc, PermissionError):
        raise exc
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _restricted_token():
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes as w

    restricted = ctypes.WinDLL("advapi32").IsTokenRestricted
    restricted.argtypes = [w.HANDLE]
    restricted.restype = w.BOOL
    return bool(restricted(w.HANDLE(-4)))  # GetCurrentProcessToken()


def _sandbox_private_dir(path: Path):
    """受限令牌无法访问 CPython 的 0700 目录，用当前登录会话模拟私有暂存区。"""
    import ctypes
    from ctypes import byref, wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)

    def bind(library, name, result, *args):
        func = getattr(library, name)
        func.restype, func.argtypes = result, args
        return func

    def require(ok):
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("descriptor", w.LPVOID), ("inherit", w.BOOL)]

    token_info = bind(security, "GetTokenInformation", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID,
                      w.DWORD, ctypes.POINTER(w.DWORD))
    sid_string = bind(security, "ConvertSidToStringSidW", w.BOOL, w.LPVOID, ctypes.POINTER(w.LPWSTR))
    convert = bind(security, "ConvertStringSecurityDescriptorToSecurityDescriptorW", w.BOOL,
                   w.LPCWSTR, w.DWORD, ctypes.POINTER(w.LPVOID), w.LPVOID)
    create = bind(kernel, "CreateDirectoryW", w.BOOL, w.LPCWSTR, ctypes.POINTER(SecurityAttributes))
    free = bind(kernel, "LocalFree", w.HANDLE, w.HANDLE)
    size, sid, descriptor = w.DWORD(), w.LPWSTR(), w.LPVOID()
    token = w.HANDLE(-4)  # GetCurrentProcessToken()
    token_info(token, 28, None, 0, byref(size))  # TokenLogonSid
    groups = ctypes.create_string_buffer(size.value)
    require(token_info(token, 28, groups, len(groups), byref(size)))
    # TOKEN_GROUPS 的首个 SID_AND_ATTRIBUTES 按指针宽度对齐。
    require(sid_string(w.LPVOID.from_buffer(groups, ctypes.sizeof(w.LPVOID)), byref(sid)))
    try:
        sddl = f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;{sid.value})"
        require(convert(sddl, 1, byref(descriptor), None))
        attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        require(create(str(path), byref(attributes)))
    finally:
        free(descriptor)
        free(ctypes.cast(sid, w.LPVOID))


class _TempOS:
    """仅为受限令牌下活动夹具内的 tempfile 保留独立的私有 ACL。"""

    def __getattr__(self, name):
        return getattr(os, name)

    def mkdir(self, path, mode=0o777, **kwargs):
        if mode == 0o700 and kwargs.get("dir_fd") is None:
            target = Path(os.fsdecode(path)).resolve()
            if target.is_relative_to(_BASE) and any(target.is_relative_to(root) for root in tuple(_active)):
                return _sandbox_private_dir(target)
        return os.mkdir(path, mode, **kwargs)


_active = set()


def _cleanup(path):
    try:
        for attempt in range(5):
            try:
                shutil.rmtree(path, onexc=_remove_readonly)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05)
    finally:
        _active.discard(path)
        if not _active and isinstance(tempfile._os, _TempOS):
            tempfile._os = os


class _TempDir:
    def __init__(self, parent: Path, prefix: str):
        # Windows 的 mkdtemp 使用 0700，私有 ACL 会阻止沙箱令牌访问。
        path = parent / (prefix + uuid4().hex[:16])
        path.mkdir()
        self.name = str(path)
        if not _active and tempfile._os is os and _restricted_token():
            tempfile._os = _TempOS()
        _active.add(path)
        self._finalizer = weakref.finalize(self, _cleanup, path)

    def cleanup(self):
        self._finalizer()

    def __enter__(self) -> str:
        return self.name

    def __exit__(self, *_):
        self.cleanup()


def temp_dir(*, prefix="tmp", dir=None) -> _TempDir:
    return _TempDir(test_tmp_dir() if dir is None else Path(dir), prefix)
