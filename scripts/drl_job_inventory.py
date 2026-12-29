"""钻带试验站工单内容清单。只在一次受控进程内、可证明未变时复用文件摘要。"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import stat
import struct
from pathlib import Path


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _sha(stream):
    h = hashlib.sha256()
    for data in iter(lambda: stream.read(65536), b""):
        h.update(data)
    return h.hexdigest()


def _directory(path):
    info = os.lstat(path)
    _require(stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
             "linked or invalid job directory")
    return info


def _job_identity(info):
    return info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", info.st_ctime_ns)


def _jobs(db):
    jobs = {}
    with os.scandir(db) as scan:
        for entry in scan:
            if entry.is_dir(follow_symlinks=False):
                jobs[entry.name] = (entry, _directory(entry.path))
            else:
                _require(not entry.is_symlink(), "linked job directory")
    return jobs


def _plain_hash(path):
    info = os.lstat(path)
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
             and not getattr(info, "st_file_attributes", 0) & 0x400, "linked or invalid job file")
    with open(path, "rb", buffering=0) as stream:
        opened = os.fstat(stream.fileno())
        _require(opened.st_nlink == 1 and os.path.samestat(info, opened), "job file changed at open")
        return _sha(stream)


class _Windows:
    """本地 NTFS。读取单个已打开文件的版本，不读取卷日志或改系统配置。"""

    INVALID = ctypes.c_void_p(-1).value
    WAIT_TIMEOUT = 258
    FILE_CHANGES = 0x01 | 0x02 | 0x04 | 0x08 | 0x10 | 0x40 | 0x100
    FSCTL_READ_FILE_USN_DATA = 0x000900EB
    BY_HANDLE = struct.Struct("<13I")
    USN = struct.Struct("<IHHQQq")

    def __init__(self):
        import msvcrt
        from ctypes import wintypes as w

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)

        def bind(name, result, *args):
            fn = getattr(kernel, name)
            fn.restype, fn.argtypes = result, args
            return fn

        self.watch = bind("FindFirstChangeNotificationW", w.HANDLE, w.LPCWSTR, w.BOOL, w.DWORD)
        self.stop = bind("FindCloseChangeNotification", w.BOOL, w.HANDLE)
        self.wait = bind("WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
        self.create = bind("CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID,
                           w.DWORD, w.DWORD, w.HANDLE)
        self.close = bind("CloseHandle", w.BOOL, w.HANDLE)
        self.info = bind("GetFileInformationByHandle", w.BOOL, w.HANDLE, w.LPVOID)
        self.control = bind("DeviceIoControl", w.BOOL, w.HANDLE, w.DWORD, w.LPVOID, w.DWORD,
                            w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID)
        self.local = bind("GetDriveTypeW", w.UINT, w.LPCWSTR)
        self.volume = bind("GetVolumeInformationW", w.BOOL, w.LPCWSTR, w.LPWSTR, w.DWORD,
                           w.LPVOID, w.LPVOID, w.LPVOID, w.LPWSTR, w.DWORD)
        self.open_handle = msvcrt.open_osfhandle
        self.basic = ctypes.create_string_buffer(self.BY_HANDLE.size)
        self.record = ctypes.create_string_buffer(1024)
        self.returned = w.DWORD()
        self.returned_ptr = ctypes.byref(self.returned)

    def supports(self, db):
        name = ctypes.create_unicode_buffer(32)
        return (self.local(db.anchor) == 3
                and self.volume(db.anchor, None, 0, None, None, None, name, len(name))
                and name.value == "NTFS")

    def guard(self, path):
        handle = self.watch(path, True, self.FILE_CHANGES)
        return None if handle in (None, self.INVALID) else handle

    def clean(self, guard):
        return guard is not None and self.wait(guard, 0) == self.WAIT_TIMEOUT

    def version(self, handle):
        if not self.info(handle, self.basic):
            raise ctypes.WinError(ctypes.get_last_error())
        info = self.BY_HANDLE.unpack(self.basic)
        _require(not info[0] & (0x10 | 0x40 | 0x400) and info[10] == 1, "linked or invalid job file")
        if not self.control(handle, self.FSCTL_READ_FILE_USN_DATA, None, 0, self.record,
                            len(self.record), self.returned_ptr, None):
            return None
        size, major, minor, file_id, parent, usn = self.USN.unpack_from(self.record)
        if (size != self.returned.value or not 60 <= size <= len(self.record) or (major, minor) != (2, 0)
                or usn <= 0 or not parent or not file_id or file_id != (info[11] << 32 | info[12])):
            return None
        # 去掉上次访问时间。包含卷、文件号、创建和最后写入时间、长度、父目录号和 USN。
        return self.basic[:12] + self.basic[20:] + self.record[16:32]

    def read(self, path, cached):
        # 不跟随重解析点。读版本和内容用同一个句柄，核验时禁止并发写入和删除。
        handle = self.create(path, 0x80000000, 1, None, 3, 0x00200000, None)
        if handle == self.INVALID:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            version = self.version(handle)
            if version is not None and cached is not None and cached[0] == version:
                return cached
            fd = self.open_handle(handle, os.O_RDONLY | os.O_BINARY)
            handle = None  # 所有权已交给 CRT
            with os.fdopen(fd, "rb", buffering=0) as stream:
                digest = _sha(stream)
            return version, digest
        finally:
            if handle is not None:
                self.close(handle)


def _native(root):
    if os.name == "nt":
        try:
            native = _Windows()
            if native.supports(root):
                return native
        except (AttributeError, OSError):
            pass
    return None


def _entries(path, prefix=""):
    with os.scandir(path) as scan:
        for entry in scan:
            name = prefix + entry.name
            if entry.is_dir(follow_symlinks=False):
                _directory(entry.path)
                yield name, None
                yield from _entries(entry.path, name + "/")
            else:
                yield name, entry.path


def _job_hash(name, info, dirs, files):
    rows = [name, info.st_ino, _job_identity(info)[2], sorted(dirs), files]
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode("ascii")).hexdigest()


class Inventory:
    """显式指定私有工单根。每次仍枚举整棵树，验证每个文件，绝不接受磁盘缓存。"""

    def __init__(self, db):
        self.db = Path(db).absolute()
        self._native = _native(self.db)
        self._guards = {}
        self._cache = {}
        self.stats = {}

    def _forget(self, name):
        self._cache.pop(name, None)
        guard = self._guards.pop(name, None)
        if guard is not None:
            self._native.stop(guard)

    def close(self):
        for name in list(self._guards):
            self._forget(name)
        self._cache.clear()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _job(self, entry, info, *, retry=True):
        api = self._native
        name, path = entry.name, entry.path
        guard = self._guards.get(name)
        if api is not None and not api.clean(guard):
            self._forget(name)
            guard = api.guard(path)
            if guard is not None:
                self._guards[name] = guard
        old = self._cache.get(name, {})
        files, current, dirs = {}, {}, []
        reused = 0
        for rel, fn in _entries(path):
            if fn is None:
                dirs.append(rel)
            elif guard is None:
                files[rel] = _plain_hash(fn)
            else:
                prior = old.get(rel)
                item = api.read(fn, prior)
                reused += item is prior
                files[rel] = item[1]
                if item[0] is not None:
                    current[rel] = item
        if guard is not None:
            if not api.clean(guard):
                # 新关闭的文件可能在首次打开时才收到最后写入通知。整件重读一次。
                self._forget(name)
                _require(retry, "job changed during inventory")
                self.stats["retried"] += 1
                self.stats["retry_hashes"] += len(files) - reused
                return self._job(entry, info, retry=False)
            self._cache[name] = current
        _require(_job_identity(info) == _job_identity(_directory(path)), "job directory replaced")
        self.stats["files"] += len(files)
        self.stats["reused"] += reused
        self.stats["hashed"] += len(files) - reused
        return _job_hash(name, info, dirs, files)

    def snapshot(self, *, full=False):
        if full:
            self.close()
        self.stats = {"files": 0, "hashed": 0, "reused": 0, "retried": 0, "retry_hashes": 0}
        try:
            for parent in reversed(self.db.parents):
                _directory(parent)
            root = _directory(self.db)
            jobs = {}
            before = _jobs(self.db)
            for name, (entry, info) in before.items():
                key = hashlib.sha256(name.lower().encode("utf8")).hexdigest()
                _require(key not in jobs, "duplicate job")
                jobs[key] = self._job(entry, info)
            for name in self._guards.keys() - before.keys():
                self._forget(name)
            after = _jobs(self.db)
            _require(_job_identity(root) == _job_identity(_directory(self.db)), "job root replaced")
            _require(before.keys() == after.keys() and
                     all(_job_identity(before[k][1]) == _job_identity(after[k][1]) for k in before),
                     "job list or identity changed during inventory")
            _require(all(self._native.clean(g) for g in self._guards.values()),
                     "job changed during inventory")
            return jobs
        except BaseException:
            self.close()
            raise
