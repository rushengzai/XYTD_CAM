"""仅供新建的本机试验副本使用。由试验控制器安装和收集，不接入正式导出。

只在 LT 分支原程序调用前插入代理。C Shell 仍负责 source、参数展开、输出提示
和无参 exit。代理不读 stdin，不解释输入脚本，按原通道即时转发程序的输出。
退出码观察和收集也可供无 LT 的对照试验复用。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from pathlib import Path
from typing import List


_LAB = Path(r"D:\XYTD_DRL_LAB")
_HOOKS = ("set_table", "out_file")
_BLOCKS = ("ncHEADER_PATH", "ncEOF_PATH", "ncTOOL_CHANGE", "ncTOOL_FINISH",
           "ncFULL_SR_START", "ncFULL_SR_END")


def _plain(path: Path, directory=False) -> os.stat_result:
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not valid or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"须为真实目录或独立普通文件，拒绝链接 {path.name}")
    return info


def _site(root: Path) -> Path:
    root = Path(root)
    trial = root.parent.name
    if (root.parent.parent != _LAB or root.name != "lt" or not re.fullmatch(r"[A-Za-z0-9_-]+", trial)
            or trial.upper() in ("20261219_A", "20261220_B")):
        raise ValueError("只允许新的本机 LT 试验副本")
    for folder in (_LAB, root.parent, root, root / "tmp"):
        _plain(folder, True)
    return root


def _save(path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(data)


def _copy(source: Path, dest: Path) -> None:
    _plain(source)
    with source.open("rb") as inp, dest.open("xb") as out:
        shutil.copyfileobj(inp, out)


def _instrument(hook: str, original: bytes, launcher: str) -> bytes:
    # argv 每项加前缀，避免 Windows C Shell 丢失显式空串。末尾保留原命令的展开方式。
    command = f"$GENESIS_DIR/AutoCAM.LT/ncd_{hook}.LT.exe $source_script $out_file".encode("ascii")
    branch = b"if ( $ncMACHINE == 'lt_excellon') then\n"
    body, end, _ = original.partition(branch)[2].partition(b"\nendif")
    if (not end or original.count(branch) != 1 or original.count(command) != 1
            or not body.endswith(b"\t" + command + b"\n\texit")):
        raise ValueError(f"{hook} 的 LT 分支与已核对版本不符")
    prefix = (
        "set xytd_args = ( $#argv )\n"
        "\t@ xytd_i = 1\n"
        "\twhile ( $xytd_i <= $#argv )\n"
        '\t\tset xytd_args = ( $xytd_args:q "x$argv[$xytd_i]" )\n'
        "\t\t@ xytd_i ++\n"
        "\tend\n"
        f"\t{launcher} {hook} $xytd_args:q "
    )
    return original.replace(command, prefix.encode("ascii") + command)


def install(lt_root: Path) -> Path:
    """登录前调用一次。验证两份原脚本后只改本轮的独立副本，保留原件。"""
    root = _site(lt_root)
    _plain(root / "AutoCAM.LT", True)
    archive = root / "captures"
    python = Path(sys.executable).as_posix()
    helper = archive / "capture.py"
    if not all(re.fullmatch(r"[A-Za-z0-9_:./-]+", s) for s in (python, helper.as_posix())):
        raise ValueError("解释器与试验路径必须是无空格的 ASCII 路径")
    folder = root
    for component in ("sys", "hooks", "ncd"):
        folder /= component
        _plain(folder, True)
    patches = {}
    for hook in _HOOKS:
        _plain(folder / hook)
        _plain(root / "AutoCAM.LT" / f"ncd_{hook}.LT.exe")
        raw = (folder / hook).read_bytes()
        patches[hook] = raw, _instrument(hook, raw, f"{python} -I -B -S {helper.as_posix()}")
    archive.mkdir()
    _copy(Path(__file__), helper)
    _copy(Path(__file__).with_name("drl_hook_input.py"), archive / "drl_hook_input.py")
    for hook, (raw, patched) in patches.items():
        _save(archive / (hook + ".original"), raw)
        (folder / hook).write_bytes(patched)
    return archive


def _local(value: str, base: Path) -> Path:
    # Genesis 可能传入 8.3 形式。只允许本卷上的直接文件，拒绝 UNC、ADS 和上级路径。
    path = Path(value)
    if (not path.is_absolute() or path.drive.lower() != base.drive.lower() or ".." in path.parts
            or ":" in value[len(path.drive):] or not path.parent.samefile(base)):
        raise ValueError(f"路径不属于本轮 {base.name}")
    return path


def _new_call(archive: Path) -> Path:
    for number in range(1, 1000):
        folder = archive / f"{number:03d}"
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        return folder
    raise ValueError("本轮记录数超限")


def _watch_shell(folder: Path, shell: Path) -> None:
    # 只给观察进程继承已核对的父进程句柄。它不持有任何 COM 管道，也不按 PID 重连。
    import ctypes
    from ctypes import wintypes as w

    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    dll.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    dll.OpenProcess.restype = w.HANDLE
    dll.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, w.LPDWORD)
    dll.QueryFullProcessImageNameW.restype = w.BOOL
    dll.CloseHandle.argtypes = (w.HANDLE,)
    dll.CloseHandle.restype = w.BOOL
    handle = dll.OpenProcess(0x100000 | 0x1000, True, os.getppid())  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        name = ctypes.create_unicode_buffer(1024)
        count = w.DWORD(len(name))
        if not dll.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(count)):
            raise ctypes.WinError(ctypes.get_last_error())
        if Path(name.value).resolve() != shell.resolve():
            raise ValueError("父进程非本轮 C Shell，外层退出码未知")
        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {"handle_list": [handle]}
        subprocess.Popen(
            [sys.executable, "-I", "-B", "-S", __file__, "observe", folder.name, str(handle)],
            close_fds=True, startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    finally:
        dll.CloseHandle(handle)


def _observe(folder: Path, handle: int) -> None:
    import ctypes
    from ctypes import wintypes as w

    dll = ctypes.WinDLL("kernel32")
    dll.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    dll.WaitForSingleObject.restype = w.DWORD
    dll.GetExitCodeProcess.argtypes = (w.HANDLE, w.LPDWORD)
    dll.GetExitCodeProcess.restype = w.BOOL
    code = w.DWORD()
    if dll.WaitForSingleObject(handle, 60000) == 0 and dll.GetExitCodeProcess(handle, ctypes.byref(code)):
        _save(folder / "exit_code", str(code.value).encode("ascii"))


def _relay(command: List[str], folder: Path) -> int:
    # COM 可能等到回送后才继续写。按字节流即时转发，不能用 communicate 或等待完整行。
    lock = threading.Lock()
    with (folder / "program.log").open("xb", buffering=0) as log:
        def forward(pipe, target):
            with pipe:
                while True:
                    chunk = pipe.read(65536)
                    if not chunk:
                        break
                    with lock:
                        log.write(chunk)
                    target.write(chunk)
                    target.flush()

        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0) as child:
            thread = threading.Thread(target=forward, args=(child.stderr, sys.stderr.buffer))
            thread.start()
            forward(child.stdout, sys.stdout.buffer)
            thread.join()
            return child.wait()


def _snapshot(tmp: Path) -> dict:
    result = {}
    for path in tmp.iterdir():
        try:
            info = _plain(path)
        except (FileNotFoundError, ValueError):
            continue
        result[path.name] = (info.st_ino, info.st_size, info.st_mtime_ns)
    return result


def _check_destinations(tmp: Path, hook: str, source: Path, command: List[str]) -> None:
    """只允许本轮临时目录中尚不存在的结果和分块。保留原始空参数。"""
    if not 2 <= len(command) <= 3 or (hook == "set_table" and (len(command) != 3 or not command[2])):
        raise ValueError("LT 程序参数数量或配刀结果路径异常")
    values = command[2:]
    if hook == "out_file":
        if __name__ == "__main__":
            # 副本以 -I 启动，仅从已部署的采集目录导入静态解析器。
            sys.path.insert(0, str(Path(__file__).absolute().parent))
            from drl_hook_input import read_hook_input
        else:
            from scripts.drl_hook_input import read_hook_input
        data = read_hook_input(source)
        values.extend(v for key in _BLOCKS for v in data.get(key, ()))
    for value in values:
        if not value:
            continue
        path = _local(value, tmp)
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise ValueError("LT 结果或分块路径已存在，拒绝覆盖")


def _capture(root: Path, hook: str, argv: List[str], command: List[str]) -> int:
    _plain(root / "AutoCAM.LT", True)
    tmp = root / "tmp"
    program = root / "AutoCAM.LT" / f"ncd_{hook}.LT.exe"
    _plain(program)
    if len(command) < 2:
        raise ValueError("缺少原程序或输入脚本")
    if (not Path(os.environ["GENESIS_DIR"]).samefile(root)
            or not Path(os.environ["GENESIS_TMP"]).samefile(tmp)
            or not _local(command[0], program.parent).samefile(program)):
        raise ValueError("程序或环境不属于本轮试验副本")
    folder = _new_call(root / "captures")
    meta = {"hook": hook, "argv": argv, "command": command, "parent_pid": os.getppid()}
    _save(folder / "call.json", json.dumps(meta, ensure_ascii=False).encode("utf-8"))
    source = _local(command[1], tmp)
    _copy(source, folder / (hook + ".csh"))
    _check_destinations(tmp, hook, folder / (hook + ".csh"), command)
    before = _snapshot(tmp)
    try:
        _watch_shell(folder, root / "e105/nt/bin/csh.exe")
    except (OSError, ValueError) as exc:
        _save(folder / "observer-error.txt", str(exc).encode("utf-8"))
    code = _relay(command, folder)
    # 即使程序失败也留取结果及旁文件。后处理失败不能代替程序的退出码。
    try:
        _save(folder / "program_exit_code", str(code).encode("ascii"))
        after = _snapshot(tmp)
        _save(folder / "tmp.json", json.dumps({"before": before, "after": after}).encode("utf-8"))
        files = folder / "files"
        files.mkdir()
        raw = (folder / (hook + ".csh")).read_bytes()
        if len(command) > 2 and command[2]:
            try:
                result = _local(command[2], tmp)
                _copy(result, folder / (hook + ".txt"))
            except (ValueError, OSError) as exc:
                _save(folder / "result-error.txt", str(exc).encode("utf-8"))
        for name, info in after.items():
            if info != before.get(name) or os.fsencode(name) in raw:
                try:
                    _copy(tmp / name, files / name)
                except OSError as exc:
                    _save(folder / (name + ".error"), str(exc).encode("utf-8"))
    except (ValueError, OSError) as exc:
        print(f"LT capture: {exc}", file=sys.stderr)
    return code


def _code(path: Path):
    if path.exists():
        _plain(path)
        return int(path.read_text(encoding="ascii"))
    return None


def collect(lt_root: Path, run_dir: Path) -> List[dict]:
    """按实录顺序收集。多次配刀分目录保留，重复输出仍只保留原件，不择取基准。"""
    from scripts.drl_hook_input import read_hook_input

    root = _site(lt_root)
    run_dir = Path(run_dir)
    if run_dir.parent != root or not re.fullmatch(r"[A-Za-z0-9_-]+", run_dir.name):
        raise ValueError("留存目录须在本轮 lt 下")
    if not run_dir.exists():
        run_dir.mkdir()
    _plain(run_dir, True)
    archive = root / "captures"
    _plain(archive, True)
    calls = []
    folders = sorted(archive.glob("[0-9][0-9][0-9]"))
    for folder in folders:
        _plain(folder, True)
        _plain(folder / "call.json")
        meta = json.loads((folder / "call.json").read_text(encoding="utf-8"))
        hook = meta["hook"]
        if hook not in _HOOKS:
            raise ValueError("未知的 NC Hook")
        calls.append({"hook": hook, "argv": meta["argv"], "exit_code": _code(folder / "exit_code"),
                      "program_exit_code": _code(folder / "program_exit_code")})
    order = [call["hook"] for call in calls]
    for call, folder in zip(calls, folders):
        hook = call["hook"]
        dest = run_dir
        if order.count(hook) > 1:
            if hook != "set_table":
                continue
            call["evidence_dir"] = folder.name
            dest = run_dir / folder.name
            dest.mkdir()
        for name in (hook + ".csh", hook + ".txt", "program.log"):
            if (folder / name).exists():
                _copy(folder / name, dest / (hook + ".log" if name == "program.log" else name))
        if hook == "out_file" and (folder / "files").exists() and (folder / "out_file.csh").exists():
            _plain(folder / "files", True)
            try:
                fields = read_hook_input(folder / "out_file.csh")
            except ValueError:
                continue  # 保留原件，交由核对工具报告解析错误
            blocks = run_dir / "blocks"
            blocks.mkdir()
            names = {Path(p).name.lower() for key in _BLOCKS for p in fields.get(key, ()) if p}
            for path in (folder / "files").iterdir():
                if path.name.lower() in names:
                    _copy(path, blocks / path.name)
    return calls


def _main(args: List[str]) -> int:
    archive = Path(__file__).absolute().parent
    root = _site(archive.parent)
    _plain(archive, True)
    if archive.name != "captures":
        raise ValueError("仅允许控制器部署的本轮采集程序")
    if args[0] == "observe" and re.fullmatch(r"[0-9]{3}", args[1]):
        _plain(archive / args[1], True)
        _observe(archive / args[1], int(args[2]))
        return 0
    count = int(args[1])
    encoded = args[2:2 + count]
    if args[0] not in _HOOKS or len(encoded) != count or not all(s.startswith("x") for s in encoded):
        raise ValueError("Hook 参数数量或编码异常")
    return _capture(root, args[0], [s[1:] for s in encoded], args[2 + count:])


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
