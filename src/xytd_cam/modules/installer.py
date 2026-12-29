"""部署共享 CAM 套件并维护 Genesis 快捷键。"""

from __future__ import annotations

import csv
import ctypes
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from contextlib import ExitStack, contextmanager, nullcontext
from ctypes import byref, wintypes, wintypes as w
from pathlib import Path, PureWindowsPath
from typing import Optional, Sequence, Tuple

from xytd_cam.core.access_code import (
    INSTALL_INTEGRITY_KEY,
    compute_install_integrity,
    is_verified_upgrade,
    verify_install_password,
)
from xytd_cam.core.gateway_client import GENESIS_ROOTS, INSTALL_CONFIG_NAME, read_install_config
from xytd_cam.core.step_naming import PRESET_ORIG_EDIT, normalize_preset_name
from xytd_cam.contracts import APP_VERSION, InstallerContext, InstallRequest, InstallResult


CSH_FILENAME = "xytd_dock.csh"


_BINDING = re.compile(r"^[ \t]*BINDING[ \t\r\n]*\{(?P<body>[^}]*)\}", re.IGNORECASE | re.MULTILINE)
_FIELD = re.compile(r"[#;][^\r\n]*|(?<!\S)(?P<key>KEY|SCRIPT)[ \t]*=[ \t]*(?P<value>[^\s#;{}]*)",
                    re.IGNORECASE)
_BOM = b"\xef\xbb\xbf"


def _matching_bindings(text: str, hotkey: str):
    for block in _BINDING.finditer(text):
        fields = {}
        for field in _FIELD.finditer(block["body"]):
            if field["key"]:
                fields.setdefault(field["key"].upper(), field)
        key = fields.get("KEY")
        if key is not None and key["value"].casefold() == hotkey.casefold():
            yield block, fields.get("SCRIPT")


def find_bound_script(text: str, hotkey: str = "F10") -> str:
    match = next(_matching_bindings(text, hotkey), None)
    return match[1]["value"] if match is not None and match[1] is not None else ""


def patch_bindings_text(text: str, hotkey: str = "F10", script: str = CSH_FILENAME) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    matches = list(_matching_bindings(text, hotkey))
    if not matches:
        separator = newline if text and not text.endswith(("\r", "\n")) else ""
        return text + separator + newline.join((
            "   BINDING {", f"       KEY={hotkey}", f"       SCRIPT={script}", "   }", "",
        ))
    for block, field in reversed(matches):
        if field is not None:
            start, end = field.span("value")
            start, end = start + block.start("body"), end + block.start("body")
            text = text[:start] + script + text[end:]
        else:
            closing = block.end() - 1
            line = text.rfind("\n", block.start(), closing) + 1
            if line > block.start() and not text[line:closing].strip():
                text = text[:line] + f"       SCRIPT={script}" + newline + text[line:]
            else:
                text = text[:closing] + newline + f"       SCRIPT={script}" + newline + text[closing:]
    return text


def remove_binding_text(text: str, hotkey: str = "F10", script: str = CSH_FILENAME) -> str:
    for block, field in reversed(list(_matching_bindings(text, hotkey))):
        if field is not None and field["value"].casefold() == script.casefold():
            end = block.end()
            line_break = re.match(r"[ \t]*\r?\n", text[end:])
            if line_break:
                end += line_break.end()
            text = text[:block.start()] + text[end:]
    return text


def _decode_bindings(data: bytes) -> Tuple[bytes, str]:
    bom = _BOM if data.startswith(_BOM) else b""
    raw = data[len(bom):]
    if b"\0" in raw:
        raise ValueError("bindings 文件编码不受支持。")
    return bom, raw.decode("latin-1")


def _read_optional(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _check_snapshot(path: Path, expected: Optional[bytes], *, moved: Optional[Path] = None) -> None:
    if _read_optional(moved or path) != expected:
        raise ValueError(f"{path.name} 在操作期间已更改，请核对最新内容后重试。")


def _check_upgrade_binding(current: bytes, backup: Optional[bytes], hotkey: str) -> None:
    """旧版允许重新接管已还原的原绑定，不接管没有对应备份的外部改动。"""
    _, text = _decode_bindings(current)
    matches = list(_matching_bindings(text, hotkey))
    if matches and all(field and field["value"].casefold() == CSH_FILENAME.casefold() for _, field in matches):
        return
    _, original = _decode_bindings(backup or b"")
    if [block[0] for block, _ in matches] != [block[0] for block, _ in _matching_bindings(original, hotkey)]:
        raise ValueError(f"{hotkey} 绑定已被修改，升级已停止。请另存当前 bindings，"
                         f"核对并恢复套件或原备份中的 {hotkey} 绑定后重试。")


def _restore_bindings(current: bytes, backup: Optional[bytes], hotkey: str) -> bytes:
    bom, text = _decode_bindings(current)
    if backup is None:
        return bom + remove_binding_text(text, hotkey).encode("latin-1")
    old_bom, original = _decode_bindings(backup)
    if current == old_bom + patch_bindings_text(original, hotkey).encode("latin-1"):
        return backup
    original_blocks = [block[0] for block, _ in _matching_bindings(original, hotkey)]
    managed = [block for block, field in _matching_bindings(text, hotkey)
               if field is not None and field["value"].casefold() == CSH_FILENAME.casefold()]
    if not original_blocks:
        return bom + remove_binding_text(text, hotkey).encode("latin-1")
    for index in reversed(range(len(managed))):
        block = managed[index]
        restored = original_blocks[index] if index < len(original_blocks) else ""
        text = text[:block.start()] + restored + text[block.end():]
    return bom + text.encode("latin-1")


def _undo_f10(original: bytes, published: bytes, current: bytes) -> Optional[bytes]:
    """只有单一 F10 块仍与发布时完全一致，且能逐字节往返时，才合并外部改动。"""
    def publish(data):
        bom, text = _decode_bindings(data)
        return bom + patch_bindings_text(text).encode("latin-1")

    def blocks(data):
        return [block[0] for block, _ in _matching_bindings(_decode_bindings(data)[1], "F10")]

    if publish(original) != published or len(blocks(published)) != 1 or blocks(current) != blocks(published):
        return None
    merged = _restore_bindings(current, original, "F10")
    return merged if publish(merged) == current else None


def _rollback_file(target: Path, previous: Path, published: bytes) -> None:
    """先移走本次发布件。无法合并时由事务保留 .old-live-*，原件仍走既有回退。"""
    live = previous.with_name(".old-live-" + target.name)
    target.replace(live)
    current = live.read_bytes()
    if current != published:
        merged = None
        if target.name == "bindings" and previous.exists():
            original = previous.read_bytes()
            try:
                merged = _undo_f10(original, published, current)
            except ValueError:
                pass
        if merged is None:
            raise RuntimeError(f"{target.name} 在发布后又被修改，无法安全合并。最新内容保留在 {live}，请核对后恢复。")
        # 在保留原权限的文件上更新内容，写入异常时两份输入均留在暂存区。
        saved = previous.with_name(".old-before-bindings")
        saved.write_bytes(original)
        previous.write_bytes(merged)
        saved.unlink()
    live.unlink()


def _restore_previous(previous: Path, target: Path) -> None:
    # ExitStack 在上一项撤回失败后仍会继续。此时目标可能仍包含用户的最新改动。
    if target.exists():
        raise RuntimeError(f"未覆盖现有文件 {target}，请核对暂存原件 {previous}。")
    previous.replace(target)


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


BACKUP_FILENAME = "bindings.xytd.bak"
SCR_START_FILENAME = "scr_start.csh"
_DOCK_EXE = "XYTD_Dock.exe"
_RUNNER_EXE = "XYTD_Runner.exe"
_SUITE_ITEMS = (_DOCK_EXE, _RUNNER_EXE, "_internal")
_CSH_BACKUP = CSH_FILENAME + ".xytd.bak"
_SCR_START_MISSING_HINT = (
    "Genesis 缺少 scr_start.csh（script_run 执行外部程序的入口脚本），"
    "安装后 CAM 功能可能无法启动（报错 10004）。"
    "请把该文件放回 Genesis 版本目录的 all 子目录（如 C:/genesis/e105/all/），"
    "或重新安装完整版 Genesis 后重试。"
)
def normalize_genesis_dir(raw: str) -> Optional[Path]:
    if not raw.strip():
        return None
    path = Path(raw.strip()).resolve()
    if (path / "sys").is_dir():
        return path
    if (path.is_dir() and (path.name.lower() == "sys" or path.name.lower().startswith("e"))
            and (path.parent / "sys").is_dir()):
        return path.parent
    return None


def detect_genesis_dirs(extra_roots: Sequence[Path] = ()) -> Tuple[str, ...]:
    roots = {}
    for value in (os.getenv("GENESIS_DIR", ""), *extra_roots, *GENESIS_ROOTS):
        try:
            root = normalize_genesis_dir(str(value))
        except (OSError, RuntimeError, ValueError):
            continue
        if root is not None:
            roots.setdefault(root, root.as_posix())
    return tuple(roots.values())


def find_scr_start(genesis_root: Path) -> Optional[Path]:
    """定位 Genesis 的 scr_start.csh（script_run 执行外部程序的入口脚本）。"""
    edir = os.getenv("GENESIS_EDIR", "").strip()
    candidates = []
    if (edir and not PureWindowsPath(edir).is_absolute()
            and "/" not in edir and "\\" not in edir and edir not in (".", "..")):
        candidates.append(genesis_root / edir / "all" / SCR_START_FILENAME)
    candidates.append(genesis_root / "e105/all" / SCR_START_FILENAME)
    candidates.extend(sorted(genesis_root.glob("e*/all/" + SCR_START_FILENAME), reverse=True))
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def default_install_dir() -> str:
    # 安装光盘也可能占用 D:，先判盘型，避免访问光驱或映射网络盘。
    try:
        drive_type = ctypes.WinDLL("kernel32").GetDriveTypeW
        drive_type.argtypes = (wintypes.LPCWSTR,)
        drive_type.restype = wintypes.UINT
        if drive_type("D:\\") == 3 and Path("D:/").is_dir():  # DRIVE_FIXED
            return "D:/XYTD_CAM"
    except OSError:
        pass
    system_drive = os.getenv("SystemDrive", "C:")
    if not re.fullmatch(r"[A-Za-z]:", system_drive):
        system_drive = "C:"
    return f"{system_drive}/XYTD_CAM"


def validate_install_dir(install_dir: str, genesis_dir: Path) -> Path:
    if not install_dir or any(not c.isascii() or c.isspace() for c in install_dir):
        raise ValueError("安装路径不能包含中文字符或空格，请填写有效路径。")
    path = Path(install_dir).resolve()
    if not path.as_posix().isascii() or any(c.isspace() for c in path.as_posix()):
        raise ValueError("安装路径不能包含中文字符或空格。")
    if not all(re.fullmatch(r"[A-Za-z0-9_.~()-]+", part) and not PureWindowsPath(part).is_reserved()
               and not part.endswith(".") for part in path.parts[1:]):
        raise ValueError("安装路径含有不受支持的字符或目录名。")
    genesis_dir = genesis_dir.resolve()
    if path == path.parent or path == genesis_dir or path in genesis_dir.parents or genesis_dir in path.parents:
        raise ValueError("安装路径不能是磁盘根目录，也不能与 Genesis 目录重叠。")
    return path


def build_dock_csh_content(install_dir: Path) -> str:
    executable = install_dir.as_posix().replace("\\", "/") + "/" + _DOCK_EXE
    if not re.fullmatch(r"[A-Za-z0-9_./:~()-]+", executable):
        raise ValueError("安装路径无法用于 Genesis 启动脚本。")
    if "(" in executable or ")" in executable:
        executable = f"'{executable}'"
    return f"#!/bin/csh -f\n{executable} >&! /dev/null &\nexit\n"


def _launcher_directory(content: Optional[bytes]) -> Optional[Path]:
    """仅识别套件生成的启动脚本，不执行或访问脚本中指定的路径。"""
    if not content:
        return None
    lines = content.splitlines()
    if len(lines) != 3 or not lines[1].endswith(b" >&! /dev/null &"):
        return None
    try:
        executable = lines[1][:-len(b" >&! /dev/null &")].decode("ascii").strip("'")
        directory = Path(executable).parent
        if directory.is_absolute() and build_dock_csh_content(directory).encode("ascii").splitlines() == lines:
            return directory
    except ValueError:
        pass
    return None


def _extract_payload(payload: Path, destination: Path) -> None:
    seen = set()
    with zipfile.ZipFile(payload) as archive:
        for entry in archive.infolist():
            name = entry.filename
            parts = name.rstrip("/").split("/")
            mode = entry.external_attr >> 16
            if (parts[0] not in _SUITE_ITEMS or "\\" in name or stat.S_ISLNK(mode)
                    or any(not re.fullmatch(r"[A-Za-z0-9_.~() +@,-]+", part) or part in (".", "..")
                           or part.endswith((".", " ")) or PureWindowsPath(part).is_reserved() for part in parts)):
                raise ValueError(f"安装载荷含有不安全的路径：{name}")
            key = tuple(part.casefold() for part in parts)
            if key in seen:
                raise ValueError(f"安装载荷含有重复路径：{name}")
            seen.add(key)
            target = destination.joinpath(*parts)
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
    if not all((destination / name).is_file() for name in (_DOCK_EXE, _RUNNER_EXE)):
        raise ValueError("安装载荷缺少 Dock 或 Runner。")
    if not (destination / "_internal").is_dir():
        raise ValueError("安装载荷缺少共享运行库。")


def _check_path(path: Path, *, directory: bool = False) -> None:
    if path.is_symlink() or path.resolve() != path:
        raise ValueError(f"安装目标含有重定向路径：{path}")
    if path.exists() and not (path.is_dir() if directory else path.is_file()):
        raise ValueError(f"安装目标类型不符：{path}")


@contextmanager
def _lock(path: Path):
    try:
        path.mkdir()
    except FileExistsError as exc:
        raise RuntimeError(f"安装目录正被另一个操作使用：{path.parent}") from exc
    try:
        yield
    finally:
        path.rmdir()


@contextmanager
def _workspace(parent: Path):
    """只有提交成功或原件已全部移回时，才清理私有暂存区。"""
    scratch = tempfile.TemporaryDirectory(dir=parent, delete=False)
    folder = Path(scratch.name)
    try:
        yield folder
    except BaseException as exc:
        if any(path.name.startswith(".old-") for path in folder.iterdir()):
            raise RuntimeError(f"回退未完成，原件以 .old- 前缀保留在 {folder}，请勿删除。{exc}") from exc
        scratch.cleanup()
        raise
    else:
        scratch.cleanup()


def _replace(target: Path, source: Optional[Path], workspace: Path, rollback: ExitStack, snapshot=None) -> None:
    previous = workspace / (".old-" + target.name)
    if target.exists():
        if previous.exists():
            raise RuntimeError(f"重复替换安装目标：{target}")
        target.replace(previous)
        rollback.callback(_restore_previous, previous, target)
    watched = snapshot is not None and target in snapshot
    if watched:
        # 核对实际移走的原件，涵盖预检后到改名之间最后一次外部写入。
        _check_snapshot(target, snapshot[target], moved=previous)
    if source is not None:
        # 只发布新件的权限。历史备份保持私有，失败回退时原件连同原 ACL 原样移回。
        backup = target.name in (BACKUP_FILENAME, _CSH_BACKUP)
        published = source.read_bytes() if watched else None
        with nullcontext() if backup else inherit_destination_acl(source, target):
            source.replace(target)
            if watched:
                rollback.callback(_rollback_file, target, previous, published)
            else:
                rollback.callback(target.replace, source)


def _stop_dock(install_dir: Path) -> None:
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    result = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {_DOCK_EXE}", "/FO", "CSV", "/NH"],
        capture_output=True, text=True, errors="replace", check=True, timeout=8,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    )
    kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    for row in csv.reader(result.stdout.splitlines()):
        if len(row) < 2 or row[0].casefold() != _DOCK_EXE.casefold() or not row[1].isdigit():
            continue
        handle = kernel.OpenProcess(0x1000 | 0x100000 | 1, False, int(row[1]))
        if not handle:
            continue
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buffer))
            if (kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
                    and Path(buffer.value).resolve() == install_dir / _DOCK_EXE):
                if not kernel.TerminateProcess(handle, 1) or kernel.WaitForSingleObject(handle, 1000) != 0:
                    raise RuntimeError("无法关闭目标目录中正在运行的 CAM 侧栏。")
        finally:
            kernel.CloseHandle(handle)


class InstallerService:
    def __init__(self, payload_zip: Optional[Path] = None, search_roots: Sequence[Path] = (),
                 kill_running: bool = True) -> None:
        self._payload_zip = payload_zip
        self._search_roots = search_roots
        self._kill_running = kill_running

    def _resolve_payload_zip(self) -> Path:
        if self._payload_zip is not None:
            candidates = [Path(self._payload_zip)]
        else:
            frozen = getattr(sys, "_MEIPASS", None)
            candidates = [Path(frozen) / "payload/XYTD_CAM_Suite.zip"] if frozen else []
            candidates.append(Path(__file__).resolve().parents[3] / "build/payload/XYTD_CAM_Suite.zip")
        for path in candidates:
            if path.is_file():
                return path
        raise FileNotFoundError("未找到安装载荷 XYTD_CAM_Suite.zip。")

    @staticmethod
    def saved_step_preset(directory: Path) -> str:
        return normalize_preset_name(read_install_config(directory).get("step_naming_preset"))

    def load_context(self) -> InstallerContext:
        roots = detect_genesis_dirs(self._search_roots)
        install_dir = default_install_dir()
        genesis_dir = roots[0] if roots else ""
        existing = ""
        if genesis_dir:
            bindings = Path(genesis_dir) / "sys/bindings"
            if bindings.is_file():
                existing = find_bound_script(_decode_bindings(bindings.read_bytes())[1])
        directory = Path(install_dir)
        preset = self.saved_step_preset(directory)
        return InstallerContext(
            "鑫盈通达 CAM 套件", APP_VERSION, install_dir, genesis_dir, roots,
            existing_f10_script=existing, already_installed=is_verified_upgrade(directory),
            step_naming_preset=preset,
        )

    def inspect_genesis_dir(self, genesis_dir: str) -> Tuple[bool, str]:
        try:
            root = normalize_genesis_dir(genesis_dir)
        except (OSError, ValueError, RuntimeError):
            root = None
        if root is not None:
            return True, f"已检测到有效 Genesis 目录：{root.as_posix()}/sys"
        return False, "未找到 sys 子目录，请选择正确的 Genesis 根目录（如 C:/genesis）。"

    def install(self, request: InstallRequest, on_progress=None) -> InstallResult:
        return self._deploy(request, on_progress, uninstall=False)

    def uninstall(self, request: InstallRequest, on_progress=None) -> InstallResult:
        return self._deploy(request, on_progress, uninstall=True)

    def _deploy(self, request: InstallRequest, on_progress, *, uninstall: bool) -> InstallResult:
        progress = on_progress or (lambda percent, message: None)
        try:
            root = normalize_genesis_dir(request.genesis_dir)
            if root is None:
                raise ValueError("未找到 sys 子目录，请选择正确的 Genesis 根目录。")
            install_dir = validate_install_dir(request.install_dir, root)
            hotkey = request.hotkey.strip().upper()
            if hotkey != "F10":
                raise ValueError("安装器使用 F10 绑定。")
            if not uninstall:
                allowed, message = verify_install_password(request.password, install_dir)
                if not allowed:
                    return InstallResult(False, message=message)
            progress(10, "已验证安装目录和 Genesis 目录")
            return self._apply(root, install_dir, hotkey, progress, uninstall,
                               step_naming_preset=request.step_naming_preset)
        except PermissionError:
            return InstallResult(False, message="权限不足，请右键安装程序选择「以管理员身份运行」。")
        except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
            return InstallResult(False, message=str(exc))

    def _apply(self, root: Path, install_dir: Path, hotkey: str, progress, uninstall: bool,
               step_naming_preset: str = PRESET_ORIG_EDIT) -> InstallResult:
        sys_dir = root / "sys"
        scripts = sys_dir / "scripts"
        bindings, backup = (sys_dir / name for name in ("bindings", BACKUP_FILENAME))
        csh, csh_backup = (scripts / name for name in (CSH_FILENAME, _CSH_BACKUP))
        _check_path(sys_dir, directory=True)
        _check_path(scripts, directory=True)
        if not uninstall:
            install_dir.parent.mkdir(parents=True, exist_ok=True)
        if not install_dir.parent.is_dir():
            raise ValueError("未找到安装目录。")
        with ExitStack() as scope:
            for lock in sorted({sys_dir / ".xytd-install.lock",
                                install_dir.parent / f".{install_dir.name}.xytd-install.lock"}):
                scope.enter_context(_lock(lock))
            config_path = install_dir / INSTALL_CONFIG_NAME
            watched = (bindings, backup, csh, csh_backup, config_path)
            for path in watched:
                _check_path(path)
            for name in _SUITE_ITEMS:
                _check_path(install_dir / name, directory=name == "_internal")
            _check_path(install_dir, directory=True)
            snapshot = {path: _read_optional(path) for path in watched}
            config = read_install_config(install_dir)
            configured = config.get("genesis_dir")
            if isinstance(configured, str) and configured and Path(configured).resolve() != root:
                raise ValueError("该安装目录已关联其他 Genesis 目录，请先卸载对应安装。")
            owned = (install_dir / _DOCK_EXE).is_file() or bool(configured and config.get("version"))
            script = build_dock_csh_content(install_dir).encode("ascii")
            old_script = snapshot[csh]
            active_dir = _launcher_directory(old_script)
            if not uninstall and active_dir is not None and active_dir != install_dir:
                raise ValueError(f"该 Genesis 已关联 {active_dir}，请先卸载该目录中的套件。")
            # 旧版可能在同一 Genesis 保留两份安装。只有当前启动脚本对应的目录能恢复绑定。
            suite_only = uninstall and old_script is not None and active_dir != install_dir
            if uninstall and not owned and (install_dir.exists() or old_script != script):
                raise ValueError("未找到套件安装标记，未卸载该目录。")
            if not uninstall and not owned and any(
                (install_dir / name).exists() for name in (*_SUITE_ITEMS, INSTALL_CONFIG_NAME)
            ):
                raise ValueError("安装目录中存在同名文件，请选择其他目录。")
            old_bindings, original = snapshot[bindings], snapshot[backup]
            message = "卸载完成" if uninstall else "安装完成"
            prior = snapshot[csh_backup]
            if not uninstall and config:
                if active_dir is None and old_script != prior:
                    raise ValueError(f"{CSH_FILENAME} 已被修改或移除，升级已停止。请另存现有脚本，"
                                     "核对并恢复套件或原备份中的启动脚本后重试。")
                _check_upgrade_binding(old_bindings or b"", original, hotkey)
            if uninstall and not suite_only:
                # 旧版跨目录安装可能把上一套生成的脚本和 F10 再备份一次。
                if _launcher_directory(prior) is not None:
                    prior = None
                if original is not None:
                    bom, saved = _decode_bindings(original)
                    if find_bound_script(saved, hotkey).casefold() == CSH_FILENAME.casefold():
                        if prior is None:
                            restored = remove_binding_text(saved, hotkey)
                            original = bom + restored.encode("latin-1") if restored else None
                        else:
                            message = "卸载完成，已保留原启动脚本及绑定，请核对 F10。"
            if suite_only:
                updated = old_bindings
                message = "已移除所选目录的套件，当前启动脚本、F10 和备份均未更改。"
            elif uninstall and old_bindings is None:
                updated = original
            elif uninstall:
                updated = _restore_bindings(old_bindings, original, hotkey)
            else:
                bom, text = _decode_bindings(old_bindings or b"")
                updated = bom + patch_bindings_text(text, hotkey).encode("latin-1")

            if self._kill_running:
                _stop_dock(install_dir)
            progress(20, "已检查目标侧栏进程")
            suite_work = scope.enter_context(_workspace(install_dir.parent))
            genesis_work = scope.enter_context(_workspace(sys_dir))
            if not uninstall:
                progress(25, "正在解压并校验共享套件")
                staged = suite_work / "suite"
                _extract_payload(self._resolve_payload_zip(), staged)
                progress(70, "共享套件校验完成")
                new_config = {
                    "genesis_dir": root.as_posix(), "version": APP_VERSION, "hotkey": hotkey,
                    "step_naming_preset": normalize_preset_name(step_naming_preset or config.get("step_naming_preset")),
                    INSTALL_INTEGRITY_KEY: compute_install_integrity(staged, APP_VERSION, root.as_posix()),
                }
                (staged / INSTALL_CONFIG_NAME).write_text(
                    json.dumps(new_config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                )

            for path, content in snapshot.items():
                _check_snapshot(path, content)
            with ExitStack() as rollback:
                if not uninstall and not install_dir.exists():
                    install_dir.mkdir()
                    rollback.callback(install_dir.rmdir)
                for name in (*_SUITE_ITEMS, INSTALL_CONFIG_NAME):
                    _replace(install_dir / name, None if uninstall else staged / name, suite_work, rollback, snapshot)
                progress(78, "已处理套件配置")
                if not uninstall and not scripts.exists():
                    scripts.mkdir()
                    rollback.callback(scripts.rmdir)

                def update(path: Path, content: Optional[bytes]) -> None:
                    source = None
                    if content is not None:
                        source = genesis_work / (path.name + ".new")
                        source.write_bytes(content)
                    _replace(path, source, genesis_work, rollback, snapshot)

                if uninstall and not suite_only:
                    if active_dir == install_dir or (old_script is None and csh_backup.is_file()):
                        update(csh, prior)
                    update(csh_backup, None)
                    update(backup, None)
                elif not uninstall:
                    if prior is None and not config and old_script is not None:
                        update(csh_backup, old_script)
                    with (genesis_work / (CSH_FILENAME + ".new")).open("w", encoding="ascii", newline="\n") as stream:
                        stream.write(script.decode("ascii"))
                    csh_source = genesis_work / (CSH_FILENAME + ".new")
                    if b"\r" in csh_source.read_bytes():
                        raise ValueError("Genesis 启动脚本必须使用 LF 换行。")
                    _replace(csh, csh_source, genesis_work, rollback, snapshot)
                    if old_bindings is not None and original is None and not config:
                        update(backup, old_bindings)
                progress(85, "已处理 Genesis 启动脚本")
                if updated != old_bindings:
                    update(bindings, updated if updated or original is not None else None)
                progress(95, "已处理 F10 绑定")
                if not uninstall:
                    verify_install_access(install_dir, (*_SUITE_ITEMS, INSTALL_CONFIG_NAME), csh, bindings)
                if uninstall and install_dir.is_dir() and not any(install_dir.iterdir()):
                    install_dir.rmdir()
                    rollback.callback(install_dir.mkdir)
                rollback.pop_all()
        progress(100, "卸载完成" if uninstall else "安装完成")
        warning = ""
        if not uninstall and find_scr_start(root) is None:
            warning = _SCR_START_MISSING_HINT
        return InstallResult(True, install_dir.as_posix(), root.as_posix(), csh.as_posix(), bindings.as_posix(),
                             backup.as_posix() if backup.is_file() else "", message, warning)
