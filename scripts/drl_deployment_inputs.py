"""Drl deployment inputs."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import sys
from pathlib import Path, PureWindowsPath
from typing import Optional
from scripts.drl_hook_check import Report
from scripts.drl_hook_input import evidence_files, unique_fields
from scripts.drl_machine_check import compare_machines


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
