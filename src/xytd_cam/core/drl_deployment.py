"""只读核对隔离站专用机台。只接受已验证的布局和独立清单。"""

from __future__ import annotations

import ctypes
import json
import os
import re
import stat
from _sha256 import sha256
from ctypes import wintypes
from pathlib import Path
from typing import Dict


_LAB = Path("C:/DRLLAB")
_SHARE = Path("C:/genesis/share")
_NCD = "sys/hooks/ncd"
_MANIFEST = "98c8b131dbc0e2dcaa6606134c16d9ad851e25d7bf6a472fe7bec2f7752f1ef7"
_TWO_LAYER_MANIFEST = "b6c7ed8feebbb637c920e05c0c0ff4abea71231e775f4d2e7aa0392c1849d305"
# 第四阶段每批独立绑定。清单、工单及实录保留在实验站，不随产品分发。
_PHASE4_MANIFESTS = frozenset((
    "031e1b141d26806cc0b84eb93b6ca72f00e1c4fae9c3aa8e07f439f1623c7c7b",
    "67fc6a454866dbcc82c3e768ddbcf7d94b5ba815cee0f67b939444fb12491e51",
    "6ca2ba92660f92beca536af6657ad5b1566081066c31e9db1d9509359fe0f88f",
))
# PV04 部署时只替换观察器的试验根目录。此处绑定替换后的字节。
_OBSERVER = "b040443b0d3603b285045cc51089b5bbf5484b201d0bdf5a23dfbfe7e7d214b8"
_BRANCH = b"""if ( $ncMACHINE == 'xytd_excellon_proto') then
	set xytd_args = ( $#argv )
	@ xytd_i = 1
	while ( $xytd_i <= $#argv )
		set xytd_args = ( $xytd_args:q "x$argv[$xytd_i]" )
		@ xytd_i ++
	end
	%s -I -B -S %s/captures/candidate.py %s $xytd_args:q
	exit $status
endif
"""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _plain(path: Path, *, directory: bool = False) -> None:
    """逐级 lstat，先排除重解析点再读取下一级，不跟随链接。"""
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        folder = directory or part != path
        valid = stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        _require(valid and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                 f"{part.name} 不是独立的普通文件或目录，禁止链接和重解析点")


def _read(path: Path, expected: str = "") -> bytes:
    _plain(path)
    raw = path.read_bytes()
    _require(raw and (not expected or sha256(raw).hexdigest() == expected), f"{path.name} 为空或摘要不符")
    return raw


def _trusted(path: Path) -> dict:
    _require(path.is_absolute() and re.fullmatch("[a-zA-Z]:", path.drive) and path.name == "trusted.json"
             and all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", p) and not p.endswith(".")
                     for p in path.parts[1:]), "须指定本地独立的隔离站 trusted.json")
    drive = ctypes.WinDLL("kernel32").GetDriveTypeW
    drive.argtypes = (wintypes.LPCWSTR,)
    drive.restype = wintypes.UINT
    _require(drive(path.anchor) in (3, 5), "清单须位于本地固定磁盘或光盘")
    _plain(path)
    _require(path.stat().st_size <= 1024 * 1024, "清单过大")
    # 只在整份原始字节与独立基准完全相同后使用清单中的固定文件名。
    raw = _read(path)
    digest = sha256(raw).hexdigest()
    phase4 = digest in _PHASE4_MANIFESTS
    _require(phase4 or digest in (_MANIFEST, _TWO_LAYER_MANIFEST), "trusted.json 摘要不符")
    trusted = json.loads(raw)
    _require(("phase4" in trusted) == phase4, "专用机台清单与试验批次不符")
    return trusted


def _trial_baseline(root: Path, trusted: dict) -> Dict[str, dict]:
    """一轮只允许对应工单。第四阶段还要核实解包后的完整文件树，拒绝同名异版。"""
    if "phase4" not in trusted:
        return trusted["baseline"]
    job = trusted["phase4"].get(root.parent.name, "")
    _require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", job) and job in trusted["baseline"],
             "本轮未绑定专用机台工单")
    entry = trusted["baseline"][job]
    _require(not entry.get("trial_layers") and entry["ref"]["selection_sha256"] == sha256(
        json.dumps([job, "pnl", "f01_", "f01_"], separators=(",", ":")).encode("ascii")
    ).hexdigest(), "本轮仅核对指定工单的 pnl/f01")
    _require(_read(root / "archive.sha256") == trusted["archive"][job]["sha256"].encode("ascii"),
             "工单归档与独立基准不符")
    jobs = root / "fw/jobs"
    _plain(jobs, directory=True)
    _require([p.name for p in jobs.iterdir()] == [job], "试验库应仅含本轮工单")
    folders = [jobs / job]
    files = []
    while folders:
        folder = folders.pop()
        _plain(folder, directory=True)
        for path in folder.iterdir():
            if stat.S_ISDIR(path.lstat().st_mode):
                folders.append(path)
            else:
                files.append(path)
    # 与宿主按 Windows 路径排序的展开摘要一致。允许工单内部存在空文件。
    revision = sha256()
    for path in sorted(files):
        _plain(path)
        revision.update(path.relative_to(root).as_posix().encode("utf8") + b"\0")
        revision.update(sha256(path.read_bytes()).digest())
    _require(files and revision.hexdigest() == entry["ref"]["revision_sha256"], "试验工单内容与 LT 基准不符")
    return {job: entry}


def _environment(trusted: dict) -> Path:
    root = Path(os.getenv("GENESIS_DIR", ""))
    _require(root.is_absolute() and root.parent.parent == _LAB and root.name == "lt"
             and re.fullmatch(r"20261220_DV[0-9]+", root.parent.name), "GENESIS_DIR 不是本批隔离试验目录")
    for key, folder in (("GENESIS_DIR", root), ("GENESIS_EDIR", root / "e105"), ("GENESIS_TMP", root / "tmp"),
                        ("HOME", root / "home"), ("GENESIS_SHAREDIR", _SHARE)):
        _require(os.getenv(key, "").replace("\\", "/").lower() == folder.as_posix().lower(),
                 f"{key} 与本轮部署不符")
        _plain(folder, directory=True)
    expected = [root / "e105/nt/bin", root / "e105/misc", root / "e105/nt",
                Path("C:/bin"), Path("C:/Windows/System32"), Path("C:/Windows")]
    actual = os.getenv("PATH", "").replace("\\", "/").lower().split(";")
    # 本版 GenFlex 在启动子程序时可前置同一副本的 e105/all。不能让它遮蔽已核对的程序。
    prefix = root / "e105/all"
    if actual[0] == prefix.as_posix().lower():
        _plain(prefix, directory=True)
        protected = {Path(name).stem.lower() for group in ("programs", "gnu", "python")
                     for name in trusted[group]}
        protected.update(("dbutil", "gzip", "cmd", "set_table", "out_file"))
        for item in prefix.iterdir():
            info = item.lstat()
            _require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                     f"PATH 首项 e105/all 内发现重解析点 {item.name}")
            if not stat.S_ISDIR(info.st_mode):
                _require(item.stem.lower() not in protected, f"PATH 首项 e105/all 可能覆盖依赖 {item.name}")
        actual = actual[1:]
    _require(actual == [p.as_posix().lower() for p in expected], "PATH 与已验证的程序搜索顺序不符")
    return root


def _hooks(root: Path, trusted: dict) -> None:
    location = root.as_posix().encode("ascii")
    _require(_read(root / "captures/trial.txt") == location, "trial.txt 不属于本轮副本")
    _require(_read(root / "edir_loc.w2k") == location + b"\n", "edir_loc.w2k 与本轮副本不符")
    for name, digest in trusted["generic"].items():
        hook = Path(name).name
        if hook not in ("set_table", "out_file"):
            _read(root / name, digest)
            continue
        raw = _read(root / "captures" / (hook + ".original"), digest)
        start, eol = (b"source $source_script", b"\r\n") if hook == "set_table" else (b"source $1", b"\n")
        needle = b"\n" + start + eol
        _require(raw.count(needle) == 1, f"{hook} 的通用脚本入口不唯一")
        block = (_BRANCH % (location + b"/python/python.exe", location, hook.encode("ascii"))).replace(b"\n", eol)
        _require(_read(root / name) == raw.replace(needle, needle + block),
                 f"{hook} 的通用代码、专用分支、解释器路径或退出码转发不符")


def check_deployment(manifest: Path) -> Dict[str, dict]:
    """首次 COM 前只读核验，返回同一份已验证清单中的工单基准，不重读外部文件。"""
    try:
        trusted = _trusted(Path(manifest))
        root = _environment(trusted)
        _require(not any(root.samefile(p) for p in Path(manifest).parents), "清单必须独立于试验副本")
        for folder in (root, root / _NCD, root / _NCD / "config/machines", root / "e105/nt/bin",
                       root / "e105/misc", root / "e105/get", root / "e105/gnd"):
            _plain(folder, directory=True)
            _require(not any(p.name.lower() in ("autocam.lt", "lt_excellon") or p.name.lower().endswith(".lt.exe")
                             for p in folder.iterdir()), "隔离副本发现 LT 程序或机台")
        for folder, names in (("python", set(trusted["python"])),
                              ("captures", set(trusted["captures"]) | {"trial.txt", "set_table.original",
                                                                        "out_file.original"})):
            target = root / folder
            _plain(target, directory=True)
            _require({p.name for p in target.iterdir()} == names, f"{folder} 存在缺件、多余文件或旧记录")
        _read(root / _NCD / "config/machines/xytd_excellon_proto", trusted["machine"])
        _hooks(root, trusted)
        for path, digest in trusted["programs"].items():
            _read(root / path, digest)
        for name, entry in trusted["gnu"].items():
            _read(root / "e105/nt/bin" / name, entry[-1])
        for name, digest in trusted["python"].items():
            _read(root / "python" / name, digest)
        for name, digest in trusted["captures"].items():
            _read(root / "captures" / name, _OBSERVER if name == "capture.py" else digest)
        # 专用入口在每次配刀和输出前都读取本轮同步记录。
        _read(root / "tmp/lab_export.txt")
        return _trial_baseline(root, trusted)
    except (OSError, ValueError, TypeError, RuntimeError, KeyError) as exc:
        raise RuntimeError(f"专用机台部署预检失败，{exc}") from exc
