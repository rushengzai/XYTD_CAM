"""只读核对隔离试验的机台、Hook 分派、作业进程和收尾证据。不会启动副本或访问日志中的路径。"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path, PureWindowsPath
from typing import Optional

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "src"), str(root)]

from scripts.drl_hook_check import Report
from scripts.drl_hook_input import evidence_files, unique_fields
from scripts.drl_machine_check import compare_machines
from scripts.drl_nc_report import _GFX


_NCD = "sys/hooks/ncd"
_MACHINES = _NCD + "/config/machines"
_NAME = "xytd_excellon_proto"
_GENERIC = "default_excellon"
_COMMON = (f"{_NCD}/create_slot", f"{_NCD}/create_nibble",
           f"{_MACHINES}/basic_excellon", f"{_MACHINES}/{_GENERIC}")
_HOOKS = ("set_table", "out_file")
_CALLS = ("set_table",) * 5 + ("out_file",)
_ORIGINALS = tuple(f"captures/{name}.original" for name in _HOOKS)
_HELPERS = ("candidate.py", "capture.py", "drl_hook_input.py", "drl_lab_machine.py", "trial.txt")
_SLOT = "captures/slot_reference.txt"
_SHELL = "e105/nt/bin/csh.exe"
_HEAD = "e105/nt/bin/head.exe"
_RUNTIME = (_HEAD, "e105/nt/bin/win32gnu.dll", *(
    "python/" + name for name in (
        "python.exe", "python38.dll", "python38.zip", "python38._pth", "libffi-7.dll",
        "_ctypes.pyd", "_decimal.pyd", "_bz2.pyd", "_lzma.pyd", "vcruntime140.dll", "vcruntime140_1.dll"
    )
))
_PROGRAMS = (_SHELL, "e105/gnd/gnd.exe", "e105/get/gfx.exe", "e105/get/get.exe",
             "e105/misc/gateway.exe", "e105/misc/gbc.exe")
_SOURCE = b"\nsource $source_script\n"
_BRANCH = b"""if ( $ncMACHINE == 'xytd_excellon_proto') then
\tset xytd_args = ( $#argv )
\t@ xytd_i = 1
\twhile ( $xytd_i <= $#argv )
\t\tset xytd_args = ( $xytd_args:q "x$argv[$xytd_i]" )
\t\t@ xytd_i ++
\tend
\t%s -I -B -S %s/captures/candidate.py %s $xytd_args:q
\texit $status
endif
"""


def _root(path: Path) -> Path:
    if (path.as_posix().startswith("//") or PureWindowsPath(path).drive.startswith("\\\\")
            or ".." in path.parts or (path.anchor and not path.is_absolute())):
        raise ValueError("仅接受本地副本路径，拒绝共享路径和上级路径")
    path = path.absolute()
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        drive_type = ctypes.WinDLL("kernel32").GetDriveTypeW
        drive_type.argtypes = (wintypes.LPCWSTR,)
        drive_type.restype = wintypes.UINT
        if drive_type(path.anchor) != 3:  # DRIVE_FIXED，禁止映射的网络驱动器。
            raise ValueError("试验副本须位于本地固定磁盘")
    evidence_files(path, ())
    return path


def _file(root: Path, name: str) -> Path:
    # 只传入下方固定的相对文件名。逐级 lstat，不能按清单键、脚本或进程路径取证。
    path = root / name
    if path.name not in evidence_files(path.parent, (path.name,)) or not path.stat().st_size:
        raise ValueError(f"{name} 缺失或为空")
    return path


def _object(raw: bytes) -> dict:
    value = json.loads(raw, object_pairs_hook=unique_fields)
    if not isinstance(value, dict):
        raise ValueError("JSON 记录须为对象")
    return value


def _json(root: Path, name: str) -> dict:
    return _object(_file(root, name).read_bytes())


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _inputs(site: Path, dedicated: bool) -> dict:
    manifest = _json(site, "logs/inputs.json")
    machine = _NAME if dedicated else "lt_excellon"
    names = [*_COMMON, *_ORIGINALS, f"{_MACHINES}/{machine}"]
    if dedicated:
        names.extend(f"{_NCD}/{hook}" for hook in _HOOKS)
        names.extend(f"captures/{name}" for name in _HELPERS)
        if _SLOT in manifest:
            names.append(_SLOT)
        if set(manifest) != set(names):
            raise ValueError("专用副本启动清单有缺项或额外文件")
    else:
        names.extend(("captures/drl_hook_input.py", "captures/capture.py"))
    files = {}
    for name in names:
        data = _file(site, name).read_bytes()
        if manifest.get(name) != _digest(data):
            raise ValueError(f"{name} 与启动前摘要不符")
        files[name] = data
    return files


def _generic(original: bytes, hook: str) -> bytes:
    # 只允许从同版基准移除这一段。其余代码（含其他机台分支）逐字节保留。
    echo = b'\techo "this machine is $ncMACHINE"' if hook == "set_table" else b'   echo "autocam"'
    branch = (b"if ( $ncMACHINE == 'lt_excellon') then\n" + echo + b"\n\t$GENESIS_DIR/AutoCAM.LT/ncd_"
              + hook.encode("ascii") + b".LT.exe $source_script $out_file\n\texit\nendif\n")
    if original.count(branch) != 1 or original.count(_SOURCE) != 1:
        raise ValueError(f"基准 {hook} 不符合已核对的 LT 分支")
    return original.replace(branch, b"")


def _private_runtime(site: Path, reference: Path, *, helpers_installed: bool = True) -> dict:
    """只接受独立提供的同版运行文件摘要。清单里的路径不参与本地文件寻址。"""
    folder = _root(reference.parent)
    # 两侧均已逐级排除链接。Windows 短路径或目录尾点仍能指向同一实体。
    if any(site.samefile(p) for p in (folder, *folder.parents)):
        raise ValueError("运行文件基准须在本轮副本以外")
    ref = _json(folder, reference.name)
    helpers = {"captures/" + name for name in _HELPERS if name.endswith(".py")}
    expected = set(_RUNTIME) | helpers | {"modules_sha256"}
    if (set(ref) != expected
            or any(not isinstance(v, str) or not re.fullmatch("[a-f0-9]{64}", v) for v in ref.values())):
        raise ValueError("运行文件基准的摘要或文件名不完整")
    if _json(site, "logs/runtime.json") != {k: ref[k] for k in _RUNTIME}:
        raise ValueError("启动清单与独立运行文件基准不符")
    # 部署前没有采集目录，独立基准仍须完整，部署后再逐项核对辅助脚本。
    for name in sorted(set(_RUNTIME) | (helpers if helpers_installed else set())):
        if _digest(_file(site, name).read_bytes()) != ref[name]:
            raise ValueError(f"{name} 与独立运行文件基准不符")
    if {p.name for p in (site / "python").iterdir()} != {
            Path(n).name for n in _RUNTIME if n.startswith("python/")}:
        raise ValueError("副本 Python 目录存在额外文件")
    if (site / "python/python38._pth").read_bytes().splitlines() != [b"python38.zip", b"."]:
        raise ValueError("副本 Python 搜索路径不符")
    return ref


def _modules(site: Path, ref: dict, processes: dict, report: Report, launches: dict) -> None:
    python = site / "python/python.exe"
    paths = [str(site / p) for p in ("captures", "python/python38.zip", "python")]
    seen = set()
    for n in range(1, len(_CALLS) + 1):
        info = _json(site, f"captures/{n:03d}/modules.json")
        pid, modules = info.get("pid"), info.get("modules")
        if (type(pid) is not int or pid in seen or n not in launches or launches[n][1] != pid
                or processes.get(pid, []).count(python.as_posix().lower()) != 1
                or info.get("executable") != str(python) or info.get("paths") != paths
                or any(type(info.get(k)) is not int or info[k] != 1 for k in ("isolated", "no_site"))
                or not isinstance(modules, list) or not modules
                or not all(isinstance(m, str) and re.fullmatch(r"(?:python|captures)/[\w./]+", m)
                           and ".." not in m and "//" not in m for m in modules)
                or _digest(json.dumps(modules, separators=(",", ":")).encode("ascii")) != ref["modules_sha256"]):
            raise ValueError(f"第 {n} 次 Hook 的解释器、模块路径或进程归属不符")
        seen.add(pid)
    report.details.append("六次 Hook 的独立解释器、搜索路径和已载入 Python 模块清单一致")


def _helper_sources(baseline: dict, files: dict, private: bool = False) -> None:
    # 共用采集模块本身含 LT 代理函数。去除 LT 侧附加的时序采集后比较，不将声明当作调用。
    capture = "captures/capture.py"
    pending = (b"    with (folder/'pending.txt').open('xb') as current:\n"
               b"        current.write((tmp/'lab_export.txt').read_bytes())\n\n")
    source = baseline[capture].replace(b"\r\n", b"\n").replace(pending, b"", 1)
    if not private and source != files[capture].replace(b"\r\n", b"\n"):
        raise ValueError("capture.py 与基准采集模块不符")
    if not private and files["captures/drl_hook_input.py"] != baseline["captures/drl_hook_input.py"]:
        raise ValueError("drl_hook_input.py 与基准解析模块不符")
    if private and re.search(rb"autocam\.lt|\.lt\.exe|lt_excellon|_relay\b|_capture\b", files[capture], re.I):
        raise ValueError("独立退出码观察器仍包含 LT 代理")
    # 只读静态字符串，不导入副本脚本。不能发现动态拼接或系统搜索路径上的依赖。
    for name in ("candidate.py", "drl_lab_machine.py", "drl_hook_input.py"):
        text = files[f"captures/{name}"].decode("utf-8-sig")
        if name == "candidate.py":
            text = text.replace("check(not (root/'AutoCAM.LT').exists() and ", "check(", 1)
        try:
            parsed = ast.parse(text)
        except SyntaxError as exc:
            raise ValueError(f"{name} 第 {exc.lineno} 行无法解析") from exc
        for node in ast.walk(parsed):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and re.search(r"autocam\.lt|\.lt\.exe|lt_excellon|[a-z]:[/\\]|[/\\]{2}", node.value, re.I)):
                raise ValueError(f"{name} 第 {node.lineno} 行含 LT、绝对或共享路径字面量")


def _layout(reference: Path, site: Path, slot_reference: Optional[Path], report: Report, private: bool = False) -> str:
    baseline = _inputs(reference, False)
    files = _inputs(site, True)
    slot_file = evidence_files(site / "captures", ("slot_reference.txt",))
    if bool(slot_file) != (_SLOT in files):
        report.issues.append("slot_reference.txt 与启动清单不符")
    if slot_reference is not None:
        if files.get(_SLOT) != _file(slot_reference, "reports/tools-mm.txt").read_bytes():
            report.issues.append("补偿前 TOOL 缺失或与 --slot-reference 指定的基准不符")
    elif _SLOT in files:
        report.issues.append("使用了 slot_reference.txt，缺少 --slot-reference 补偿前基准")
    _helper_sources(baseline, files, private)
    if any(baseline[name] != files[name] for name in _COMMON):
        report.issues.append("通用机台或 create_slot、create_nibble 与基准不同")
    machine = f"{_MACHINES}/{_NAME}"
    if files[machine] != baseline[f"{_MACHINES}/lt_excellon"]:
        report.issues.append("专用机台与 LT 基准字节不同")
    report.issues.extend(compare_machines(reference / _MACHINES / "lt_excellon", site / machine))
    location = site.as_posix().encode("ascii")
    if files["captures/trial.txt"] != location or not re.fullmatch(rb"[A-Za-z0-9_:./-]+", location):
        raise ValueError("trial.txt 与本轮副本路径不符或路径不适合 C Shell")
    interpreters = set()
    for hook in _HOOKS:
        name = f"captures/{hook}.original"
        generic = _generic(baseline[name], hook)
        actual = files[f"{_NCD}/{hook}"]
        launch = re.findall(rb"^\t([A-Za-z]:/[A-Za-z0-9_./-]+/python\.exe) -I -B -S ", actual, re.M)
        if (len(launch) != 1 or b".." in launch[0].split(b"/") or b"//" in launch[0]
                or re.search(rb"autocam\.lt|\.lt\.exe|lt_excellon|\\\\|//", actual, re.I)):
            raise ValueError(f"{hook} 存在 LT、共享路径或未核实的解释器调用")
        branch = _BRANCH % (launch[0], location, hook.encode("ascii"))
        if generic != files[name] or actual != generic.replace(_SOURCE, _SOURCE + branch):
            raise ValueError(f"{hook} 通用代码、专名分支、入口路径或退出码转发与基准不符")
        interpreters.add(launch[0].decode("ascii"))
    if len(interpreters) != 1:
        raise ValueError("两个 Hook 的解释器路径不一致")
    python = interpreters.pop()
    if python == (site / "python/python.exe").as_posix():
        _file(site, "python/python.exe")
    else:
        report.issues.append("两个 Hook 使用副本外 python.exe，解释器和标准库来源待核对")
    report.details.append(f"复核 {len(files)} 个启动输入、两处 Hook 和两台通用机台")
    return python


def _inventory(site: Path, preflight: bool, *, generic_after: Optional[bool] = None,
               allow_slot: bool = True) -> None:
    expected = {
        _NCD: {"config", "create_slot", "create_nibble", *_HOOKS},
        _NCD + "/config": {"machines"},
        _MACHINES: {"basic_excellon", _GENERIC, _NAME},
        "captures": {*_HELPERS, "set_table.original", "out_file.original"},
    }
    if generic_after is False:
        expected[_MACHINES].remove(_NAME)
        del expected["captures"]
        if (any(p.name.lower() == "captures" for p in site.iterdir())
                or evidence_files(site / "logs", ("inputs.json",))):
            raise ValueError("通用机台部署前已有采集目录或专用启动清单")
    elif generic_after is None and not preflight:
        expected["captures"].update(f"{n:03d}" for n in range(1, len(_CALLS) + 1))
    for folder, names in expected.items():
        directory = site / folder
        evidence_files(directory, ())
        actual = {p.name for p in directory.iterdir()}
        if folder == "captures" and generic_after is None:
            # 可选的补偿前 TOOL 另与启动清单和独立 evidence 目录逐字节核对。
            if allow_slot:
                actual.discard("slot_reference.txt")
            if preflight:
                actual -= {f"{n:03d}" for n in range(1, len(_CALLS) + 1)}
        if actual != names:
            raise ValueError(f"{folder} 文件清单与试验布局不符，须核对缺件、其他机台或同名模块")
    for name in _PROGRAMS:
        _file(site, name)
    for folder in {site, *((site / p).parent for p in _PROGRAMS)}:
        if any(p.name.lower() == "autocam.lt" or p.name.lower().endswith(".lt.exe") for p in folder.iterdir()):
            raise ValueError("副本根目录或运行目录有 LT 程序或目录")


def _private_launches(site: Path, events: list, session: dict, report: Report, *, generic: bool = False) -> dict:
    """按作业通知顺序核对同一轮的 C Shell 与 Hook，不能只在全部 PID 中查找。"""
    shell, python, head, gnd, gfx, get = (
        (site / name).as_posix().lower() for name in
        (_SHELL, "python/python.exe", _HEAD, "e105/gnd/gnd.exe", "e105/get/gfx.exe", "e105/get/get.exe")
    )
    client_starts = [(str(pid), PureWindowsPath(path).name) for pid, path in events if path in (gfx, get)]
    clients = dict(client_starts)
    gnd_pid = next((pid for pid, image in events if image == gnd), None)
    launcher_pid = next((pid for pid, image in events if image == "c:/windows/system32/cmd.exe"), None)
    # gfx_pid 来自实际生成日志的客户端，本版可以是 get.exe。
    if (len(client_starts) != 2 or len(clients) != 2 or clients != session.get("images")
            or any(type(session.get(k)) is not int for k in ("gfx_pid", "gnd_pid", "launcher_pid"))
            or str(session["gfx_pid"]) not in clients or session["gnd_pid"] != gnd_pid
            or session["launcher_pid"] != launcher_pid):
        report.issues.append("会话进程与作业记录中的启动器、GND 或客户端 PID 不符")

    # 权限检查、探测和导出脚本之后，每轮先取首行，再依次启动入口及退出码观察器。
    # 忽略不相关的控制台等事件，两个入口之间可复用已退出的其他程序 PID。
    starts = []
    parent = None
    for pid, image in events:
        if image == shell:
            parent = pid
        elif image in (python, head):
            starts.append((image, parent, pid))
            parent = None
    if generic:
        # 两次权限检查发生在启动 Genesis 之前，探测、导出和六次通用 Hook 均只取首行。
        sequence = [image for _, image in events if image != "c:/windows/system32/conhost.exe"]
        if (sequence[:2] != [python, python] or sequence.count("c:/windows/system32/cmd.exe") != 1
                or [image for image, _, _ in starts] != [python, python] + [head] * (2 + len(_CALLS))
                or any(parent is None for _, parent, _ in starts[2:])):
            report.issues.append("通用机台启动顺序或次数不符，应仅有两次 Python 权限检查和八次 head.exe")
        return {}
    prefix = [python, python, head, head]
    cycle = [head, python, python]
    if [image for image, _, _ in starts] != prefix + cycle * len(_CALLS):
        report.issues.append("副本内 head.exe 或 Python 启动顺序或次数与两次权限检查及六次 Hook 不符")
        return {}
    entries = starts[len(prefix) + 1::len(cycle)]
    return {n: (parent, pid) for n, (_, parent, pid) in enumerate(entries, 1)}


def _images(site: Path, python: str, session: dict, report: Report, private: bool = False, *,
            generic: bool = False) -> tuple:
    local = {(site / name).as_posix().lower() for name in _PROGRAMS}
    processes = defaultdict(list)
    counts = Counter()
    events = []
    last_time = 0
    lines = _file(site, "logs/images.jsonl").read_bytes().splitlines()
    for n, line in enumerate(lines, 1):
        event = _object(line)
        pid, image = event.get("pid"), event.get("image")
        if type(pid) is not int or pid <= 0 or not isinstance(image, str) or not image.strip():
            report.issues.append(f"进程记录第 {n} 行 PID 或路径不完整")
            continue
        path = image.replace("\\", "/").lower()
        processes[pid].append(path)
        counts[path] += 1
        if private:
            at = event.get("at")
            if type(at) not in (float, int) or not 0 < at < float("inf") or at < last_time:
                report.issues.append(f"进程记录第 {n} 行时间缺失、异常或倒序")
            else:
                last_time = at
            events.append((pid, path))
    job = session.get("accounting")
    if (not isinstance(job, dict) or type(job.get("started")) is not int or job["started"] != len(lines)
            or any(type(job.get(k)) is not int or job[k] for k in ("active", "terminated_by_limit"))):
        report.issues.append("作业启动数与进程记录不符、作业未清空或发生限制终止")
    if local.difference(counts) or (not generic and counts[python.lower()] < len(_CALLS)):
        report.issues.append("未完整观察到本轮 GenFlex 程序或 Hook 解释器进程")
    launches = {}
    if private:
        launches = _private_launches(site, events, session, report, generic=generic)
        local.add((site / _HEAD).as_posix().lower())
    other = Counter()
    for image, count in counts.items():
        if re.search(r"autocam\.lt|\.lt\.exe", image):
            report.issues.append(f"观察到 LT 程序 {count} 次")
        elif image.startswith("//") or ".." in image.split("/"):
            report.issues.append(f"观察到共享路径或上级路径程序 {count} 次")
        elif not generic and image == (site / "e105/misc/gzip.exe").as_posix().lower():
            _file(site, "e105/misc/gzip.exe")
        elif image in local or image == python.lower():
            continue
        elif not re.fullmatch(r"c:/windows/(system32/(cmd|conhost)|syswow64/ping)\.exe", image):
            other[PureWindowsPath(image).name] += count
    for name, count in sorted(other.items()):
        report.issues.append(f"副本外或未识别的程序 {name!r} 共 {count} 次，须核对来源")
    role = "权限检查" if generic else "Hook 指定的解释器路径"
    report.details.append(f"进程启动记录 {len(lines)} 条，{role}出现 {counts[python.lower()]} 次")
    return processes, launches


def _temp_paths(site: Path) -> set:
    # 只对已核实的本轮 tmp 取 8.3 路径，绝不解析实录传入的目录或共享路径。
    tmp = site / "tmp"
    evidence_files(tmp, ())
    paths = {tmp.as_posix().lower()}
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        short = ctypes.WinDLL("kernel32").GetShortPathNameW
        short.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        short.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        if 0 < short(str(tmp), buffer, len(buffer)) < len(buffer):
            paths.add(buffer.value.replace("\\", "/").lower())
    return paths


def _calls(site: Path, run: dict, processes: dict, report: Report, launches: dict) -> None:
    calls = run.get("calls")
    if not isinstance(calls, list) or len(calls) != len(_CALLS) or not all(isinstance(c, dict) for c in calls):
        raise ValueError("run.json 须保留五次配刀和一次输出的调用记录")
    temp = _temp_paths(site)
    for n, (hook, call) in enumerate(zip(_CALLS, calls), 1):
        folder = f"captures/{n:03d}"
        raw = _json(site, f"{folder}/call.json")
        argv, pid = raw.get("argv"), raw.get("parent_pid")
        if (raw.get("hook") != hook or call.get("hook") != hook or raw.get("program") != "candidate.py"
                or not isinstance(argv, list) or argv != call.get("argv")
                or len(argv) != (2 if hook == "set_table" else 1)
                or not all(isinstance(v, str) and v for v in argv)):
            report.issues.append(f"第 {n} 次 {hook} 的入口或参数与实录不符")
        else:
            for value in argv:
                parent, _, filename = value.replace("\\", "/").rpartition("/")
                if parent.lower() not in temp or not re.fullmatch(r"genflex[a-f0-9]+\.[0-9]+", filename):
                    report.issues.append(f"第 {n} 次 {hook} 的参数未指向本轮临时文件")
        if (type(pid) is not int or processes.get(pid) != [(site / _SHELL).as_posix().lower()]
                or (n in launches and launches[n][0] != pid)):
            report.issues.append(f"第 {n} 次 {hook} 的父 PID 缺失、被复用或非本轮 C Shell")
        for key in ("exit_code", "program_exit_code"):
            code = _file(site, f"{folder}/{key}").read_bytes().strip()
            if code != b"0" or type(call.get(key)) is not int or call[key] != 0:
                report.issues.append(f"第 {n} 次 {hook} 的 {key} 非零或与实录不符")


def _station_process(site: Path, session: dict, report: Report, *, generic: bool = False) -> None:
    # 同时启动了 get.exe 和 gfx.exe。只有实际导出的 GFX 记录能区分两者。
    source = "evidence/gfx.log" if generic else "evidence/reports/station.log"
    logs = [line.strip() for line in _file(site, source).read_bytes().splitlines() if line.strip()]
    positions = [i for i, line in enumerate(logs) if line.startswith(b"ncd_ncf_export,")]
    if len(positions) != 1 or not positions[0]:
        raise ValueError("缺少唯一的 GFX 导出命令及进程标识")
    index = positions[0]
    marker = _GFX.search(logs[index - 1])
    command = f"ncd_ncf_export,stage=1,name=output.DRL,dir={site.as_posix()}/evidence,split=1".encode("ascii")
    if (not marker or marker[1] != b"COMMAND" or marker[2].decode("ascii") != str(session.get("gfx_pid"))
            or logs[index] not in (command + b" (0)", command + b" (1)")):
        report.issues.append("GFX 实际导出进程或路径与本轮会话不符")
    if generic:
        machines = [i for i, line in enumerate(logs) if line.startswith(b"ncd_set_machine,")]
        if len(machines) != 1 or not 0 < machines[0] < index:
            raise ValueError("通用机台缺少唯一且在导出前的 GFX 设机记录")
        selected = _GFX.search(logs[machines[0] - 1])
        expected = f"ncd_set_machine,thickness=0,machine={_GENERIC}".encode("ascii")
        if (not selected or not marker or selected.groups() != marker.groups()
                or logs[machines[0]] != expected + logs[index][-4:]):
            report.issues.append("通用机台的 GFX 设机进程、机台或编辑器组不符")


def _private_paths(site: Path, phase: str, run: dict, commands: list, report: Report) -> None:
    # 只比较固定的命令文本，不按实录提供的目录打开文件。
    evidence = (site / "evidence").as_posix()
    job, step, layer = (run.get(k) for k in ("job", "step", "layer"))
    if not all(isinstance(v, str) and re.fullmatch(r"[\w.-]+", v) and v not in (".", "..")
               for v in (job, step, layer)):
        report.issues.append(f"{phase} 缺少有效的导出工单、Step 或层名")
        return
    expected = [("open", f"COM open_job,job={job}")]
    if phase == "export":
        expected.extend((
            ("installed", f"COM license,op=installed,name=drlopti,out_file={evidence}/reports/license-installed.txt"),
            ("tools", f"COM info,out_file={evidence}/reports/tools-mm.txt,write_mode=replace,units=mm,"
                      f"args= -t layer -e {job}/{step}/{layer} -d TOOL -o break_sr"),
            ("machine", f"COM ncd_set_machine,thickness=0,machine={_NAME}"),
            ("generate", "COM ncd_cre_drill"),
            ("export", f"COM ncd_ncf_export,stage=1,name=output.DRL,dir={evidence},split=1"),
            ("summary", f"COM ncd_tool_sum_report,stage=1,split=1,path={evidence}/reports/summary.txt"),
            ("table", f"COM ncd_tools_table,stage=1,split=1,path={evidence}/reports/table.txt"),
        ))
    watched = {wire.partition(",")[0] for _, wire in expected}
    actual = []
    for command in commands:
        wire = command.get("command")
        if (not isinstance(wire, str) or wire.partition(",")[0] in watched
                or re.search(r"[/\\:]|,(?:out_file|dir|path)=", wire, re.I)):
            actual.append((command.get("label"), wire))
    if actual != expected:
        report.issues.append(f"{phase} 的工单、导出顺序、输出或报告路径与本轮副本不符")


def _commands(site: Path, run: dict, report: Report, private: bool = False) -> None:
    for phase in ("probe", "export"):
        result = _json(site, f"evidence/{phase}.json")
        commands = result.get("commands")
        if not isinstance(commands, list) or not commands or not all(isinstance(c, dict) for c in commands):
            raise ValueError(f"{phase} 缺少有效命令记录")
        failed = [c for c in commands if c.get("status") != "0"]
        if failed:
            first = failed[0]
            report.issues.append(f"{phase} 首错 {first.get('label')!r}，状态 {first.get('status')!r}")
        if (result.get("ok") is not True or result.get("finished") is not True or result.get("error")
                or result.get("errors") or result.get("version") != run.get("genesis_version")):
            report.issues.append(f"{phase} 的版本、错误或完成状态待核对")
        if private:
            _private_paths(site, phase, run, commands, report)
        if phase == "probe":
            continue
        by_label = {c.get("label"): c for c in commands if isinstance(c.get("label"), str)}
        if (len(by_label) != len(commands) or not {"open", "generate", "export"} <= by_label.keys()
                or by_label.get("machine", {}).get("command") !=
                f"COM ncd_set_machine,thickness=0,machine={_NAME}"):
            report.issues.append("专用机台选择或命令标签不符")
        units = by_label.get("units", {}).get("answer")
        work = by_label.get("work", {}).get("answer")
        expected_work = work or "f01"  # 本轮脚本在新开 Step 无原工作层时选中 f01。
        end = ("restore", "work_check", "delete", "reset", "units_check", "hide", "close")
        if (tuple(c.get("label") for c in commands[-len(end):]) != end
                or any(by_label[k].get("status") != "0" for k in end)
                or units not in ("inch", "mm") or by_label["units_check"].get("answer") != units
                or by_label["reset"].get("command") != f"COM units,type={units}"
                or by_label["units_check"].get("command") != "COM get_units"
                or not isinstance(work, str) or by_label["work_check"].get("answer") != expected_work
                or by_label["restore"].get("command") != f"COM work_layer,name={expected_work}"
                or by_label["work_check"].get("command") != "COM get_work_layer"
                or by_label["delete"].get("command") != f"COM delete_layer,layer={run.get('layer')}"
                or by_label["hide"].get("command") != "COM editor_page_close"
                or by_label["close"].get("command") != f"COM close_job,job={run.get('job')}"):
            report.issues.append("工作层、删除临时层、单位或关闭工单的收尾记录异常")


def _session(site: Path, session: dict, run: dict, report: Report) -> None:
    for key in ("run_id", "job", "revision", "machine", "machine_source", "genesis_version"):
        if not isinstance(run.get(key), str) or not run[key] or run[key] != session.get(key):
            report.issues.append(f"session.json 与 run.json 的 {key} 缺失或不符")
    if (session.get("run_id") != site.parent.name or session.get("machine") != _NAME
            or session.get("machine_source") != _digest(_file(site, f"{_MACHINES}/{_NAME}").read_bytes())):
        report.issues.append("会话身份或机台摘要与本轮副本不一致")
    _session_end(site, session, report, run=run)


def _session_end(site: Path, session: dict, report: Report, *, run: Optional[dict] = None) -> None:
    for key in ("permissions_ok", "group_empty", "login_absent", "site_check", "share_restored",
                "unchanged", "temporary_layer_absent", "detached", "markers_absent"):
        if session.get(key) is not True:
            report.issues.append(f"session.json 未确认 {key}")
    if (session.get("error") or session.get("client_remaining") is not False
            or any(type(session.get(k)) is not int or session[k] != v
                   for k, v in (("initial_sessions", 0), ("sessions", 1), ("who_after_close", 0)))):
        report.issues.append("会话未按 0 → 1 → 0 结束、异常或客户端残留")
    if evidence_files(site / "home/.genesis", ("login",)):
        report.issues.append("登录文件残留")
    comms = site / "share/.comms"
    evidence_files(comms, ())
    if any(comms.iterdir()):
        report.issues.append("副本通信目录非空")
    gnd = _file(site, "logs/gnd.log").read_bytes()
    installed = _file(site, "evidence/reports/license-installed.txt").read_bytes()
    if ((run is not None and run.get("drlopti") is not True)
            or not re.fullmatch(rb"drlopti\s+[1-9]\d*\s*", installed)
            or re.findall(rb"(?m)^License drlopti (opened|closed)\b", gnd) != [b"opened", b"closed"]):
        report.issues.append("drlopti 安装、打开或关闭证据不完整")


def check_deployment(reference: Path, candidate: Path, *, preflight: bool = False,
                     slot_reference: Optional[Path] = None, runtime_reference: Optional[Path] = None) -> Report:
    """仅查已有副本。各项分开报告，缺少导出结果时仍检查作业退出和会话清理。"""
    reference, site = _root(reference), _root(candidate)
    if reference == site or reference in site.parents or site in reference.parents:
        raise ValueError("基准和专用副本须为两个互不包含的目录")
    if slot_reference is not None:
        slot_reference = _root(slot_reference)
        if slot_reference == site or site in slot_reference.parents or slot_reference in site.parents:
            raise ValueError("补偿前基准须来自独立 evidence 目录")
    return _check_site(site, reference, runtime_reference, preflight=preflight, slot_reference=slot_reference)


def check_station_runtime(site: Path, runtime_reference: Path) -> Report:
    """供跨站批次核对运行实录。机台、启动清单和静态分支由批次工具另行对照。"""
    if runtime_reference is None:
        raise ValueError("跨站运行核对须提供独立运行文件基准")
    return _check_site(_root(site), None, runtime_reference)


def check_generic_runtime(site: Path, runtime_reference: Path, *, after: bool) -> Report:
    """检查部署前或部署后的通用机台运行实录。原生脚本及成品的可信摘要由批次工具核对。"""
    if runtime_reference is None or type(after) is not bool:
        raise ValueError("须指定部署前后状态并提供独立运行文件基准")
    return _check_site(_root(site), None, runtime_reference, generic_after=after)


def _generic_identity(site: Path, session: dict, after: bool) -> None:
    # 部署前没有 inputs.json，两份原生脚本在批次核对中另与独立摘要比对。
    files = _inputs(site, True) if after else {
        k: _file(site, k).read_bytes() for k in (*_COMMON, *(f"{_NCD}/{hook}" for hook in _HOOKS))
    }
    if (session.get("run_id") != site.parent.name or session.get("machine") != _GENERIC
            or session.get("machine_source") != _digest(files[f"{_MACHINES}/{_GENERIC}"])
            or _file(site, "logs/gnd.pid").read_bytes().strip() != str(session.get("gnd_pid")).encode("ascii")):
        raise ValueError("通用机台、轮次或 GND 进程号与会话不符")
    location = site.as_posix().encode("ascii")
    if after and files["captures/trial.txt"] != location:
        raise ValueError("部署后的 trial.txt 与本轮副本路径不符")
    for hook in _HOOKS:
        script = files[f"captures/{hook}.original" if after else f"{_NCD}/{hook}"]
        if re.search(rb"autocam\.lt|\.lt\.exe|\blt_excellon\b|xytd_excellon_proto|(?:set_table|out_file)\.exe",
                     script, re.I):
            raise ValueError(f"{hook} 通用脚本包含 LT、专名分支或其他可执行入口")
        if script.count(_SOURCE) != 1:
            raise ValueError(f"{hook} 通用脚本缺少唯一的参数加载入口")
        if after:
            branch = _BRANCH % (location + b"/python/python.exe", location, hook.encode("ascii"))
            if files[f"{_NCD}/{hook}"] != script.replace(_SOURCE, _SOURCE + branch):
                raise ValueError(f"{hook} 部署后的分派与本轮专名分支不符")


def _check_site(site: Path, reference: Optional[Path], runtime_reference: Optional[Path], *,
                preflight: bool = False, slot_reference: Optional[Path] = None,
                generic_after: Optional[bool] = None) -> Report:
    report = Report()

    def check(label, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, OSError) as exc:
            report.issues.append(f"{label}，{exc}")
            return None

    generic = generic_after is not None
    check("副本清单", _inventory, site, preflight, generic_after=generic_after, allow_slot=reference is not None)
    private = runtime_reference is not None
    runtime = check("运行文件", _private_runtime, site, runtime_reference,
                    helpers_installed=generic_after is not False) if private else None
    if reference is not None:
        python = check("静态对照", _layout, reference, site, slot_reference, report, private)
    else:
        python = (site / "python/python.exe").as_posix()
    if not preflight:
        session = check("会话", _json, site, "session.json") or {}
        if generic:
            check("通用机台", _generic_identity, site, session, generic_after)
            check("进程", _images, site, python, session, report, private, generic=True)
            check("GFX 导出", _station_process, site, session, report, generic=True)
            check("会话和许可", _session_end, site, session, report)
            return report
        run = check("导出", _json, site, "evidence/run.json") or {}
        processes, launches = check("进程", _images, site, python or "", session, report, private) or ({}, {})
        if runtime:
            check("模块", _modules, site, runtime, processes, report, launches)
        if private:
            check("GFX 导出", _station_process, site, session, report)
        check("Hook", _calls, site, run, processes, report, launches)
        check("命令", _commands, site, run, report, private)
        check("会话和许可", _session, site, session, run, report)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("reference", type=Path, help="同版 LT 基准副本根目录（仅取预存的静态输入）")
    parser.add_argument("candidate", type=Path, help="专用机台试验副本根目录")
    parser.add_argument("--preflight", action="store_true", help="仅检查启动清单和静态分派，不查实录")
    parser.add_argument("--slot-reference", type=Path, help="另含补偿前 TOOL 时提供其独立的 evidence 目录")
    parser.add_argument("--runtime-reference", type=Path, help="副本内 Python 3.8 及 head.exe 的独立可信摘要文件")
    args = parser.parse_args(argv)
    try:
        report = check_deployment(args.reference, args.candidate, preflight=args.preflight,
                                  slot_reference=args.slot_reference, runtime_reference=args.runtime_reference)
    except (ValueError, OSError) as exc:
        print(f"无法读取副本，{exc}", file=sys.stderr)
        return 2
    for line in report.details:
        print(line)
    for issue in report.issues:
        print(f"待核对  {issue}")
    print("仅查选定副本的已知布局和证据，不能排除 DLL、共享目录或其他安装的读取，也不能作为无 LT 站点验收。")
    return int(bool(report.issues))


if __name__ == "__main__":
    sys.exit(main())
