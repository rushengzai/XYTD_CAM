"""PyInstaller CArchive 解析与套件产物校验辅助（零第三方依赖，兼容 Python 3.8）。"""

from __future__ import annotations

import os
import struct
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


@dataclass(frozen=True)
class CArchiveEntry:
    name: str
    offset: int
    length: int
    uncompressed_length: int
    compressed: bool
    typecode: str


def read_carchive_toc(path: Path) -> Tuple[CArchiveEntry, ...]:
    """用标准库 struct 解析 PyInstaller CArchive（PKG）TOC 条目。"""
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
        _, pkg_length, toc_offset, toc_length, _, _ = struct.unpack(
            _CARCHIVE_COOKIE_FORMAT, cookie_data,
        )
        pkg_end = cookie_offset + _CARCHIVE_COOKIE_LENGTH
        pkg_start = pkg_end - pkg_length
        if pkg_length < _CARCHIVE_COOKIE_LENGTH or pkg_start < 0:
            raise ValueError(f"{path.name}：CArchive 长度无效。")
        if toc_offset + toc_length > pkg_length:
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
    return tuple(entries)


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
    if internal_dir.is_dir():
        leaked_dlls = sorted(
            item.relative_to(internal_dir).as_posix()
            for item in internal_dir.rglob("*")
            if item.is_file() and item.name.lower() in _EXCLUDED_SUITE_DLLS
        )
        if leaked_dlls:
            failures.append(f"_internal/ 包含已排除 DLL：{', '.join(leaked_dlls)}")

    dock_pyz = None
    runner_pyz = None
    if dock_exe.exists() and runner_exe.exists():
        dock_entries = runner_entries = None
        for exe_path, slot in ((dock_exe, "dock"), (runner_exe, "runner")):
            try:
                parsed = read_toc(exe_path)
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
            if runner_pyz is None:
                failures.append("XYTD_Runner.exe 缺少内嵌 PYZ")

        if dock_entries is not None:
            dock_pyz = _find_pyz_entry(dock_entries)
            if dock_pyz is None:
                failures.append("XYTD_Dock.exe 缺少内嵌 PYZ")

        if dock_pyz is not None and runner_pyz is not None:
            if runner_pyz.length <= 0 or runner_pyz.length >= dock_pyz.length:
                failures.append(
                    f"XYTD_Runner.exe 内嵌 {runner_pyz.name}（{runner_pyz.length} B）"
                    f"未小于 XYTD_Dock.exe 内嵌 {dock_pyz.name}（{dock_pyz.length} B）"
                )

    return failures, dock_pyz, runner_pyz
