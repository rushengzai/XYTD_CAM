"""部署共享 CAM 套件并维护 Genesis 快捷键。"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from contextlib import ExitStack, contextmanager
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
from xytd_cam.ui.contracts import InstallerContext, InstallRequest, InstallResult
from xytd_cam.ui.tokens import APP_VERSION

CSH_FILENAME = "xytd_dock.csh"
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
_BINDING = re.compile(r"^[ \t]*BINDING[ \t\r\n]*\{(?P<body>[^}]*)\}", re.IGNORECASE | re.MULTILINE)
_FIELD = re.compile(r"[#;][^\r\n]*|(?<!\S)(?P<key>KEY|SCRIPT)[ \t]*=[ \t]*(?P<value>[^\s#;{}]*)",
                    re.IGNORECASE)
_BOM = b"\xef\xbb\xbf"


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
    return "D:/XYTD_CAM" if Path("D:/").exists() else "C:/XYTD_CAM"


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


def _decode_bindings(data: bytes) -> Tuple[bytes, str]:
    bom = _BOM if data.startswith(_BOM) else b""
    raw = data[len(bom):]
    if b"\0" in raw:
        raise ValueError("bindings 文件编码不受支持。")
    return bom, raw.decode("latin-1")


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


def _replace(target: Path, source: Optional[Path], workspace: Path, rollback: ExitStack) -> None:
    if target.exists():
        with tempfile.NamedTemporaryFile(dir=workspace, delete=False) as slot:
            previous = Path(slot.name)
        previous.unlink()
        target.replace(previous)
        rollback.callback(previous.replace, target)
    if source is not None:
        source.replace(target)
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
        preset = normalize_preset_name(read_install_config(directory).get("step_naming_preset"))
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
            for path in (bindings, backup, csh, csh_backup, install_dir / INSTALL_CONFIG_NAME):
                _check_path(path)
            for name in _SUITE_ITEMS:
                _check_path(install_dir / name, directory=name == "_internal")
            _check_path(install_dir, directory=True)
            config = read_install_config(install_dir)
            configured = config.get("genesis_dir")
            if isinstance(configured, str) and configured and Path(configured).resolve() != root:
                raise ValueError("该安装目录已关联其他 Genesis 目录，请先卸载对应安装。")
            owned = (install_dir / _DOCK_EXE).is_file() or bool(configured and config.get("version"))
            script = build_dock_csh_content(install_dir).encode("ascii")
            old_script = csh.read_bytes() if csh.is_file() else None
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
            old_bindings = bindings.read_bytes() if bindings.is_file() else None
            original = backup.read_bytes() if backup.is_file() else None
            message = "卸载完成" if uninstall else "安装完成"
            prior = None
            if uninstall and not suite_only:
                prior = csh_backup.read_bytes() if csh_backup.is_file() else None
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
            suite_work = Path(scope.enter_context(tempfile.TemporaryDirectory(dir=install_dir.parent)))
            genesis_work = Path(scope.enter_context(tempfile.TemporaryDirectory(dir=sys_dir)))
            if not uninstall:
                progress(25, "正在解压并校验共享套件")
                staged = suite_work / "suite"
                _extract_payload(self._resolve_payload_zip(), staged)
                progress(70, "共享套件校验完成")
                new_config = {
                    "genesis_dir": root.as_posix(), "version": APP_VERSION, "hotkey": hotkey,
                    "step_naming_preset": normalize_preset_name(step_naming_preset),
                    INSTALL_INTEGRITY_KEY: compute_install_integrity(staged, APP_VERSION, root.as_posix()),
                }
                (staged / INSTALL_CONFIG_NAME).write_text(
                    json.dumps(new_config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
                )

            with ExitStack() as rollback:
                if not uninstall and not install_dir.exists():
                    install_dir.mkdir()
                    rollback.callback(install_dir.rmdir)
                for name in (*_SUITE_ITEMS, INSTALL_CONFIG_NAME):
                    _replace(install_dir / name, None if uninstall else staged / name, suite_work, rollback)
                progress(78, "已处理套件配置")
                if not uninstall and not scripts.exists():
                    scripts.mkdir()
                    rollback.callback(scripts.rmdir)

                def update(path: Path, content: Optional[bytes]) -> None:
                    source = None
                    if content is not None:
                        source = genesis_work / (path.name + ".new")
                        source.write_bytes(content)
                    _replace(path, source, genesis_work, rollback)

                if uninstall and not suite_only:
                    if active_dir == install_dir or (old_script is None and csh_backup.is_file()):
                        update(csh, prior)
                    update(csh_backup, None)
                    update(backup, None)
                elif not uninstall:
                    if not csh_backup.exists() and not config and old_script is not None:
                        update(csh_backup, old_script)
                    with (genesis_work / (CSH_FILENAME + ".new")).open("w", encoding="ascii", newline="\n") as stream:
                        stream.write(script.decode("ascii"))
                    csh_source = genesis_work / (CSH_FILENAME + ".new")
                    if b"\r" in csh_source.read_bytes():
                        raise ValueError("Genesis 启动脚本必须使用 LF 换行。")
                    _replace(csh, csh_source, genesis_work, rollback)
                    if old_bindings is not None and not backup.exists() and not config:
                        update(backup, old_bindings)
                progress(85, "已处理 Genesis 启动脚本")
                if updated != old_bindings:
                    update(bindings, updated if updated or original is not None else None)
                progress(95, "已处理 F10 绑定")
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
