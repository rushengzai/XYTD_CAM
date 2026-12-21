"""只读访问单工单目录或 TGZ 中指定 Step、钻层的原始文本。"""

from __future__ import annotations

import re
import stat
import tarfile
import zlib
from pathlib import Path, PureWindowsPath
from typing import Dict, Optional, Tuple, Union


_READ_ERRORS = (OSError, EOFError, tarfile.TarError, zlib.error, ValueError)


def _component(name: str) -> str:
    if (not re.fullmatch(r"[A-Za-z0-9_+.-]+", name) or name.endswith(".")
            or PureWindowsPath(name).is_reserved()):
        raise ValueError(f"不支持的 Step 或层名 {name!r}")
    return name.lower()


def _check_path(path: Path, directory: bool) -> None:
    info = path.lstat()
    # Windows 目录联接也会将读取重定向到工单外，不能仅判断 is_symlink()。
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"不支持链接或重解析点 {path}")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"不是目录 {path}")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"不是独立普通文件 {path}")


class DrillArchive:
    """使用 with 管理归档句柄，仅在内存中读取目标文件，保持原始行尾。"""

    def __init__(self, path: Union[Path, str]):
        self.path = Path(path).absolute()
        self.job = ""
        self._tar: Optional[tarfile.TarFile] = None
        self._files: Dict[str, tarfile.TarInfo] = {}

    def __enter__(self) -> DrillArchive:
        if self.job:
            raise ValueError(f"{self.path} 已打开")
        try:
            if self.path.is_dir():
                _check_path(self.path, True)
                _check_path(self.path / "steps", True)
                self.job = self.path.name
            else:
                _check_path(self.path, False)
                if self.path.suffix.lower() != ".tgz":
                    raise ValueError("仅支持工单根目录或 .tgz")
                self._tar = tarfile.open(self.path, "r:gz")
                self._index(self._tar)
        except _READ_ERRORS as exc:
            self._close()
            raise ValueError(f"{self.path} 无法打开工单，{exc}") from exc
        return self

    def _index(self, tar: tarfile.TarFile) -> None:
        for member in tar:
            name = member.name
            if name.startswith("./"):
                name = name[2:]
            if name == "." and member.isdir():
                continue
            parts = name.split("/")
            if (any(part in ("", ".", "..") for part in parts) or "\\" in name or ":" in name
                    or not (member.isdir() or member.isfile())):
                raise ValueError(f"不安全的归档路径或成员类型 {member.name}")
            if not self.job:
                self.job = parts[0]
            if self.job != parts[0]:
                raise ValueError(f"归档包含多个根目录 {self.job}、{parts[0]}")
            if member.isfile() and len(parts) > 2 and parts[1].lower() == "steps":
                key = "/".join(parts[1:]).lower()
                if key in self._files:
                    raise ValueError(f"重复的归档文件 {member.name}")
                self._files[key] = member
        if not self._files:
            raise ValueError("未找到单工单的 steps 文件")

    def _close(self) -> None:
        if self._tar is not None:
            self._tar.close()
            self._tar = None
        self._files.clear()
        self.job = ""

    def __exit__(self, exc_type, exc, traceback) -> None:
        self._close()

    def _exists(self, relative: str) -> bool:
        if self._tar is not None:
            return relative.lower() in self._files
        path = self.path
        *parents, filename = relative.split("/")
        try:
            for parent in parents:
                path /= parent
                _check_path(path, True)
            _check_path(path / filename, False)
        except FileNotFoundError:
            return False
        return True

    def _read(self, relative: str) -> str:
        exists = self._exists(relative)
        if relative.endswith("/features") and self._exists(relative + ".Z"):
            reason = "原文与压缩文件并存" if exists else "暂不支持压缩图元"
            raise ValueError(f"{reason} {relative}.Z")
        if not exists:
            raise ValueError(f"缺少 {relative}")
        try:
            if self._tar is None:
                data = (self.path / relative).read_bytes()
            else:
                with self._tar.extractfile(self._files[relative.lower()]) as stream:
                    data = stream.read()
            return data.decode("ascii")
        except _READ_ERRORS as exc:
            raise ValueError(f"{relative} 读取失败，{exc}") from exc

    def read_step(self, step: str, layer: str) -> Tuple[str, str, str]:
        if not self.job:
            raise ValueError(f"{self.path} 请在 with DrillArchive(...) 中读取")
        try:
            base = f"steps/{_component(step)}"
            target = f"{base}/layers/{_component(layer)}"
            return self._read(f"{base}/stephdr"), self._read(f"{target}/tools"), self._read(f"{target}/features")
        except _READ_ERRORS as exc:
            raise ValueError(f"{self.path}，{exc}") from exc
