"""用标准库只读检查 PyInstaller CArchive、安装包载荷及 Python 3.12 x64 套件。"""

from __future__ import annotations

import hashlib
import io
import os
import struct
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple


_CARCHIVE_MAGIC = b"MEI\x0c\x0b\x0a\x0b\x0e"
_CARCHIVE_COOKIE_FORMAT = "!8sIIII64s"
_CARCHIVE_COOKIE_LENGTH = struct.calcsize(_CARCHIVE_COOKIE_FORMAT)
_CARCHIVE_TOC_FORMAT = "!IIIIBc"
_CARCHIVE_TOC_LENGTH = struct.calcsize(_CARCHIVE_TOC_FORMAT)
_EXCLUDED_SUITE_DLLS = frozenset({"opengl32sw.dll", "d3dcompiler_47.dll", "libglesv2.dll"})
_FORBIDDEN_RUNNER_SCRIPTS = frozenset({"pyi_rth_pyqt5", "pyi_rth_multiprocessing"})
_REQUIRED_RUNTIME = (
    "python312.dll", "python3.dll", "VCRUNTIME140.dll", "VCRUNTIME140_1.dll",
    "PyQt5/Qt5/bin/Qt5Core.dll", "PyQt5/Qt5/bin/Qt5Gui.dll", "PyQt5/Qt5/bin/Qt5Widgets.dll",
    "PyQt5/Qt5/plugins/platforms/qwindows.dll",
    "Shapely.libs/geos-*.dll", "Shapely.libs/geos_c-*.dll",
    "shapely/lib.cp312-win_amd64.pyd", "shapely/_geos.cp312-win_amd64.pyd",
    "numpy.libs/libscipy_openblas64_*.dll", "numpy/_core/_multiarray_umath.cp312-win_amd64.pyd",
)


@dataclass(frozen=True)
class CArchiveEntry:
    name: str
    offset: int
    length: int
    uncompressed_length: int
    compressed: bool
    typecode: str


def read_carchive_toc(path: Path, *, require_py312: bool = False,
                      expected_entry: str | None = None) -> Tuple[CArchiveEntry, ...]:
    """用标准库 struct 解析 PyInstaller CArchive（PKG）TOC 条目。"""
    _, entries = _read_archive(path, require_py312)
    if expected_entry:
        _check_application(entries, expected_entry)
    return entries


def _check_application(entries, expected: str) -> None:
    """记录生成前就放错的程序也可能有匹配的摘要，须核对实际入口。"""
    scripts = [item for item in entries if item.typecode == "s" and item.name.startswith("app_")]
    if len(scripts) != 1 or scripts[0].name != expected or not scripts[0].length or not scripts[0].uncompressed_length:
        raise ValueError(f"需要唯一且非空的程序入口 {expected}")
    archives = [item for item in entries if item.typecode == "z"]
    if len(archives) != 1 or not archives[0].length or not archives[0].uncompressed_length:
        raise ValueError("缺少内嵌 PYZ、内容为空或存在多个 PYZ")


def _read_archive(path, require_py312):
    chunk_size = 65536
    magic_len = len(_CARCHIVE_MAGIC)
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        file_size = stream.tell()
        end_pos = file_size
        cookie_offset = -1
        while end_pos >= magic_len:
            start_pos = max(end_pos - chunk_size, 0)
            stream.seek(start_pos, os.SEEK_SET)
            buf = stream.read(end_pos - start_pos)
            pos = buf.rfind(_CARCHIVE_MAGIC)
            if pos != -1:
                cookie_offset = start_pos + pos
                break
            if start_pos == 0:
                break
            end_pos = start_pos + magic_len - 1
        if cookie_offset == -1:
            raise ValueError(f"{path.name}：未找到 PyInstaller CArchive 标记。")
        if cookie_offset + _CARCHIVE_COOKIE_LENGTH > file_size:
            raise ValueError(f"{path.name}：CArchive Cookie 截断。")
        stream.seek(cookie_offset, os.SEEK_SET)
        cookie_data = stream.read(_CARCHIVE_COOKIE_LENGTH)
        _, pkg_length, toc_offset, toc_length, version, dll = struct.unpack(
            _CARCHIVE_COOKIE_FORMAT, cookie_data,
        )
        dll = dll.rstrip(b"\0").decode("ascii")
        if require_py312 and (version != 312 or dll.lower() != "python312.dll"):
            raise ValueError(f"{path.name} 运行时 {version} / {dll} 与 Python 3.12 不符")
        pkg_end = cookie_offset + _CARCHIVE_COOKIE_LENGTH
        pkg_start = pkg_end - pkg_length
        if pkg_length < _CARCHIVE_COOKIE_LENGTH or pkg_start < 0:
            raise ValueError(f"{path.name}：CArchive 长度无效。")
        if toc_offset + toc_length > pkg_length - _CARCHIVE_COOKIE_LENGTH:
            raise ValueError(f"{path.name}：CArchive TOC 越界。")
        stream.seek(pkg_start + toc_offset, os.SEEK_SET)
        toc_data = stream.read(toc_length)

    if len(toc_data) != toc_length:
        raise ValueError(f"{path.name}：CArchive TOC 截断。")
    entries = []
    pos = 0
    while pos < toc_length:
        if pos + _CARCHIVE_TOC_LENGTH > toc_length:
            raise ValueError(f"{path.name}：CArchive TOC 条目头截断。")
        entry_len, offset, length, uncompressed, comp_flag, typecode = struct.unpack_from(
            _CARCHIVE_TOC_FORMAT, toc_data, pos,
        )
        if entry_len < _CARCHIVE_TOC_LENGTH or pos + entry_len > toc_length:
            raise ValueError(f"{path.name}：CArchive TOC 条目长度无效。")
        if offset + length > toc_offset or comp_flag not in (0, 1):
            raise ValueError(f"{path.name}：CArchive 数据越界或压缩标记无效。")
        raw_name = toc_data[pos + _CARCHIVE_TOC_LENGTH:pos + entry_len]
        name = raw_name.rstrip(b"\x00").decode("utf-8", errors="replace")
        entries.append(CArchiveEntry(
            name=name,
            offset=offset,
            length=length,
            uncompressed_length=uncompressed,
            compressed=bool(comp_flag),
            typecode=typecode.decode("ascii", errors="replace"),
        ))
        pos += entry_len
    return pkg_start, tuple(entries)


def _suite_zip(setup: Path):
    start, entries = _read_archive(setup, True)
    _check_application(entries, "app_installer")
    payloads = [e for e in entries if e.name.replace("\\", "/").casefold() == "payload/xytd_cam_suite.zip"]
    if len(payloads) != 1 or payloads[0].typecode not in ("b", "x"):
        raise ValueError("缺少或重复 payload/XYTD_CAM_Suite.zip")
    entry = payloads[0]
    with setup.open("rb") as stream:
        stream.seek(start + entry.offset)
        packed = stream.read(entry.length)
    if len(packed) != entry.length:
        raise ValueError("CArchive 中的套件 ZIP 数据截断")
    if entry.compressed:
        decoder = zlib.decompressobj()
        payload = decoder.decompress(packed, entry.uncompressed_length + 1)
        if not decoder.eof or decoder.unused_data:
            raise ValueError("套件 ZIP 压缩流异常")
    else:
        payload = packed
    if len(payload) != entry.uncompressed_length:
        raise ValueError("套件 ZIP 长度不符")
    return io.BytesIO(payload)


def _compare_payload(archive, suite_dir):
    files = {p.relative_to(suite_dir).as_posix(): p for p in suite_dir.rglob("*") if p.is_file()}
    names = set()
    failures = []
    for info in archive.infolist():
        name = info.filename
        key = name.replace("\\", "/").casefold()
        if key in names:
            failures.append(f"载荷重复路径 {name}")
            continue
        names.add(key)
        path = files.pop(name, None)
        if path is None:
            failures.append(f"载荷多出 {name}")
            continue
        if info.file_size != path.stat().st_size:
            failures.append(f"载荷大小不一致 {name}")
            continue
        with archive.open(info) as member, path.open("rb") as source:
            if hashlib.file_digest(member, "sha256").digest() != hashlib.file_digest(source, "sha256").digest():
                failures.append(f"载荷内容不一致 {name}")
    failures.extend(f"载荷缺失 {name}" for name in sorted(files))
    return failures


def verify_payload(setup: Path, suite_dir: Path) -> List[str]:
    """不解包落盘，逐项比较最终 Setup 内的 ZIP 与正式套件。"""
    try:
        with _suite_zip(setup) as payload, zipfile.ZipFile(payload) as archive:
            return _compare_payload(archive, suite_dir)
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as exc:
        return [f"安装包载荷读取失败：{exc}"]


def _find_pyz_entry(entries: Tuple[CArchiveEntry, ...]) -> Optional[CArchiveEntry]:
    for entry in entries:
        if entry.typecode == "z":
            return entry
    for entry in entries:
        if entry.name.lower().endswith(".pyz"):
            return entry
    return None


def inspect_suite_carchive_and_dlls(
    suite_dir: Path,
    dock_exe: Path,
    runner_exe: Path,
    *,
    read_toc: Callable[[Path], Tuple[CArchiveEntry, ...]] = read_carchive_toc,
) -> Tuple[List[str], Optional[CArchiveEntry], Optional[CArchiveEntry]]:
    """校验套件 _internal/ 排除 DLL 以及 Dock/Runner 内嵌 CArchive 约束。"""
    failures: List[str] = []
    internal_dir = suite_dir / "_internal"
    try:
        leaked_dlls = sorted(
            item.relative_to(internal_dir).as_posix()
            for item in internal_dir.rglob("*")
            if item.is_file() and item.name.lower() in _EXCLUDED_SUITE_DLLS
        )
        if leaked_dlls:
            failures.append(f"_internal/ 包含已排除 DLL：{', '.join(leaked_dlls)}")
        for pattern in _REQUIRED_RUNTIME:
            if not any(item.is_file() and item.stat().st_size
                       for item in internal_dir.glob(pattern, case_sensitive=False)):
                failures.append(f"_internal/{pattern} 缺失或为空")
    except OSError as exc:
        failures.append(f"_internal 运行库读取失败：{exc}")

    dock_pyz = None
    runner_pyz = None
    if dock_exe.exists() and runner_exe.exists():
        dock_entries = runner_entries = None
        for exe_path, slot in ((dock_exe, "dock"), (runner_exe, "runner")):
            try:
                parsed = read_toc(exe_path)
                _check_application(parsed, f"app_{slot}")
            except (OSError, ValueError) as exc:
                failures.append(f"{exe_path.name} CArchive 解析失败：{exc}")
            else:
                if slot == "dock":
                    dock_entries = parsed
                else:
                    runner_entries = parsed

        if runner_entries is not None:
            forbidden_scripts = sorted({
                entry.name
                for entry in runner_entries
                if entry.typecode == "s" and (
                    entry.name in _FORBIDDEN_RUNNER_SCRIPTS
                    or Path(entry.name).stem in _FORBIDDEN_RUNNER_SCRIPTS
                )
            })
            if forbidden_scripts:
                failures.append(
                    f"XYTD_Runner.exe 包含禁用运行时脚本：{', '.join(forbidden_scripts)}"
                )
            runner_pyz = _find_pyz_entry(runner_entries)

        if dock_entries is not None:
            dock_pyz = _find_pyz_entry(dock_entries)

        if dock_pyz is not None and runner_pyz is not None:
            if runner_pyz.length <= 0 or runner_pyz.length >= dock_pyz.length:
                failures.append(
                    f"XYTD_Runner.exe 内嵌 {runner_pyz.name}（{runner_pyz.length} B）"
                    f"未小于 XYTD_Dock.exe 内嵌 {dock_pyz.name}（{dock_pyz.length} B）"
                )

    return failures, dock_pyz, runner_pyz
