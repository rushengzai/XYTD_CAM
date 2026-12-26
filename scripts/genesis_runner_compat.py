"""仅为经过验证的旧版 Genesis 提供独立、可回退的 Runner 入口适配。"""

import argparse
import csv
import ctypes
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from contextlib import ExitStack
from ctypes import wintypes
from pathlib import Path

# 只匹配已验证的 e105 启动脚本、原始 Hook 和冻结套件，不能仅凭版本号启用。
START_SHA256 = "c102890630205346cb0fa5b1bbd451ba192c573219bdce123e9778e5907bf137"
ORIGINAL_SHA256 = "112ae14677e155e40f566ba26df42a286b23b59ddafec2d35040aa0f77f626fb"
RUNNER_SHA256 = "959ca0355fd66efcb63255883b7d71be652d120c0dfda8dd80c848bc814faa18"
DOCK_SHA256 = "ba67019f6dacdeb2c1423f2ea61276bc825026bda05b01134267e76242794c11"


def _plain(path: Path, *, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (directory and not stat.S_ISDIR(info.st_mode))
            or (not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))):
        raise ValueError(f"目录、链接或文件类型异常，已停止：{path}")
    return info


def _directory(path: Path, *, missing_leaf_ok: bool = False) -> None:
    if (not path.is_absolute() or not path.name or path.drive.startswith("\\")
            or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", item) or item.endswith(".")
                   or item.lower() == "e105" for item in path.parts[1:])):
        raise ValueError(f"仅支持无特殊字符的独立本地目录：{path}")
    for parent in reversed(path.parents):
        _plain(parent, directory=True)
    try:
        _plain(path, directory=True)
    except FileNotFoundError:
        if not missing_leaf_ok:
            raise


def _verify(path: Path, expected: str) -> None:
    _plain(path)
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"未经验证或已修改，未授权覆盖：{path}，SHA256={actual}")


def _check_install(root: Path, install: Path) -> None:
    # Hook 为同一根目录下的版本共用，不能只根据当前首选版本判断。
    for version in root.glob("e*"):
        if version.name.lower() != "e105" and re.match(r"e\d", version.name, re.I):
            raise ValueError("同一根目录含其他 Genesis 版本，不能修改共享 Hook。")
    # 原版安装器会给出绝对路径，其他环境只给版本目录名。两者必须指向同一个 e105。
    edir = os.environ.get("GENESIS_EDIR", "")
    if edir and Path(edir) not in (Path("e105"), root / "e105"):
        raise ValueError("当前 Genesis 版本目录与已验证版本不一致。")
    if os.environ.get("GENESIS_DIR") and Path(os.environ["GENESIS_DIR"]) != root:
        raise ValueError("当前 Genesis 根目录与目标不一致。")
    _plain(root / "e105/misc", directory=True)
    _plain(root / "e105/misc/gateway.exe")
    _verify(install / "XYTD_Dock.exe", DOCK_SHA256)
    config = install / "install_config.json"
    _plain(config)
    data = json.loads(config.read_text(encoding="utf-8-sig"))
    if (not isinstance(data, dict) or data.get("version") != "V3.36"
            or data.get("genesis_dir") != root.as_posix()):
        raise ValueError("套件版本或 Genesis 路径与已验证的安装不一致。")
    scripts = root / "sys/scripts"
    _plain(scripts, directory=True)
    launcher = scripts / "xytd_dock.csh"
    _plain(launcher)
    expected = f"#!/bin/csh -f\n{install.as_posix()}/XYTD_Dock.exe >&! /dev/null &\nexit\n"
    if launcher.read_bytes() != expected.encode("ascii"):
        raise ValueError("工作台启动脚本与安装位置不符。")


def _require_idle(root: Path, install: Path) -> None:
    if os.name != "nt":
        raise OSError("仅支持 Windows。")
    exe = Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"
    out = subprocess.check_output([str(exe), "/FO", "CSV", "/NH"], timeout=10,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
    rows = list(csv.reader(out.decode("mbcs", "replace").splitlines()))
    if not rows or any(len(row) != 5 or not row[1].isdigit() for row in rows):
        raise RuntimeError("不能确认程序已退出。")
    busy = {"genesis.exe", "genflex.exe", "get.exe", "gfx.exe", "gateway.exe", "xytd_dock.exe", "xytd_runner.exe"}
    if any(row[0].lower() in busy for row in rows):
        raise RuntimeError("请先正常退出工作台和 Genesis。")


def _patch(original: bytes, runner: Path) -> bytes:
    # 此处必须由外层 Shell 同步启动。不要用 exec 替换父进程。
    prefix, end = original[:-5], original[-5:]
    if not prefix.endswith(b"\n") or end != b"exit\n":
        raise ValueError("原始 Hook 结束位置异常。")
    block = (
        "\nif ( $?PROG ) then\n"
        f'    if ( "$PROG" == "{runner.as_posix()}" ) then\n'
        "        alias sed 'echo XYTD'\n"
        "        alias source '\\!:1 $argv'\n"
        "    endif\nendif\n"
    )
    return prefix + block.encode("ascii") + end


def _save_backup(backup: Path, original: bytes, info: os.stat_result) -> None:
    with tempfile.TemporaryDirectory(dir=backup.parent) as folder:
        temp = Path(folder) / backup.name
        with temp.open("xb") as stream:
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
        os.utime(temp, ns=(info.st_atime_ns, info.st_mtime_ns))
        _verify(temp, ORIGINAL_SHA256)
        if temp.stat().st_mtime_ns != info.st_mtime_ns:
            raise ValueError("无法保留原始 Hook 的修改时间。")
        # Windows 同卷重命名，目标若已存在则失败。
        temp.rename(backup)


def _exclusive(path: Path):
    import msvcrt

    # 不替换文件对象。旧版 Windows 上 ReplaceFileW 可能改变 ACL 继承标记。
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_file.restype = wintypes.HANDLE
    handle = open_file(str(path), 0xC0000000, 0, None, 3, 0x00200000, None)  # OPEN_EXISTING, OPEN_REPARSE_POINT
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except OSError:
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle(handle)
        raise
    return os.fdopen(fd, "r+b", buffering=0)


def _tail(stream, start: int, data: bytes) -> None:
    stream.seek(start)
    if stream.write(data[start:]) != len(data) - start:
        raise OSError("写入不完整。")
    stream.truncate(len(data))
    os.fsync(stream.fileno())
    stream.seek(0)
    if stream.read() != data:
        raise OSError("回读不一致。")


def _publish(hook: Path, old: bytes, new: bytes, mtime: int | None = None) -> None:
    info = _plain(hook)
    start = min(len(old), len(new)) - len(b"exit\n")
    if start < 0 or old[:start] != new[:start]:
        raise ValueError("仅允许变更已知 Hook 的结尾。")
    with _exclusive(hook) as stream:
        actual = os.fstat(stream.fileno())
        if actual.st_nlink != 1 or not os.path.samestat(info, actual) or stream.read() != old:
            raise ValueError("写入前 Hook 已变化。")
        try:
            _tail(stream, start, new)
        except OSError as failure:
            try:
                _tail(stream, start, old)
            except OSError as recovery:
                raise RuntimeError("回退未完成，保留备份并停止启动 Genesis。") from recovery
            stream.close()
            os.utime(hook, ns=(info.st_atime_ns, info.st_mtime_ns))
            raise failure
    if mtime is not None:
        os.utime(hook, ns=(info.st_atime_ns, mtime))
    if hook.read_bytes() != new or (mtime is not None and hook.stat().st_mtime_ns != mtime):
        raise RuntimeError("写入后复核失败，请保留原件并停止启动。")


def manage(root: Path, install: Path, action: str) -> str:
    if action not in {"check", "apply", "restore"}:
        raise ValueError("未知操作。")
    _directory(root)
    _directory(install, missing_leaf_ok=action == "restore")
    if root == install or root in install.parents or install in root.parents:
        raise ValueError("Genesis 和套件目录不能重叠。")
    hooks = root / "sys/hooks"
    _plain(root / "sys", directory=True)
    _plain(hooks, directory=True)
    hook = hooks / "script_start.csh"
    backup = hook.with_name(hook.name + ".xytd-original")
    runner = install / "XYTD_Runner.exe"
    with ExitStack() as stack:
        if action != "check":
            for lock in sorted({root / "sys/.xytd-install.lock", install.parent / f".{install.name}.xytd-install.lock"}):
                lock.mkdir()
                stack.callback(lock.rmdir)
            _require_idle(root, install)
        if action != "restore":
            version = root / "e105"
            _plain(version, directory=True)
            _plain(version / "all", directory=True)
            _verify(version / "all/scr_start.csh", START_SHA256)
            _verify(runner, RUNNER_SHA256)
            _check_install(root, install)
        info = _plain(hook)
        current = hook.read_bytes()
        clean = hashlib.sha256(current).hexdigest() == ORIGINAL_SHA256
        try:
            prior = backup.lstat()
        except FileNotFoundError:
            prior = None
        if prior is None:
            if not clean:
                raise ValueError("Hook 未知或缺少原始备份。")
            original = current
        else:
            _plain(backup)
            original = backup.read_bytes()
            if hashlib.sha256(original).hexdigest() != ORIGINAL_SHA256:
                raise ValueError("备份与原始 Hook 不符。")
            if clean and prior.st_mtime_ns != info.st_mtime_ns:
                raise ValueError("现有备份与 Hook 时间不同。")
        adapted = _patch(original, runner)
        if not clean and current != adapted:
            raise ValueError("Hook 与此安装位置的兼容内容不符。")
        if action == "apply" and clean:
            if prior is None:
                _save_backup(backup, original, info)
            _verify(backup, ORIGINAL_SHA256)
            _publish(hook, current, adapted)
            return "installed"
        if action == "restore" and not clean:
            _publish(hook, current, original, prior.st_mtime_ns)
            return "original"
        return "original" if clean else "installed"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "apply", "restore"))
    parser.add_argument("root", type=Path)
    parser.add_argument("install", type=Path)
    args = parser.parse_args()
    try:
        print(manage(args.root, args.install, args.action))
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f"STOP: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
