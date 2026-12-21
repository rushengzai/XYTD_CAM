"""只读解析 NC Hook 示例中的 C Shell 数组赋值，不解释脚本或访问数组里的路径。"""

from __future__ import annotations

import re
import stat
from pathlib import Path
from typing import Dict, Iterator, Tuple


_SET = re.compile(r"set\s+(nc[A-Z][A-Z0-9_]*)\s*=\s*\((.*)\)", re.DOTALL)
_REPORT = re.compile(r"set\s+(gTOOL[a-z0-9_]+|ncrep[A-Z_]+)\s*=\s*\((.*)\)", re.DOTALL)
# 仅允许独立字面量，禁止变量、命令及历史展开，保留带引号的空值和空格。
_WORD = re.compile(r"""(?:'[^'\n$`!]*'|"[^"\n$`!]*"|[\w./:+,@-]+)(?=\s|$)""")


def evidence_files(folder: Path, names: Tuple[str, ...]) -> Dict[str, Path]:
    # 不用 resolve，避免先跟随链接再检查。只从固定名称取证，分块交给 check_output 限定目录。
    def check(path: Path, directory: bool) -> None:
        info = path.lstat()
        valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        if not valid or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"{path.name} 须为真实目录或独立普通文件，拒绝链接或重解析点")

    folder = folder.absolute()
    for parent in reversed(folder.parents):
        check(parent, True)
    check(folder, True)
    files = {}
    for name in names:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name):
            raise ValueError("实录文件名无效")
        try:
            check(folder / name, name == "blocks")
        except FileNotFoundError:
            continue
        files[name] = folder / name
    return files


def unique_fields(items):
    data = {}
    for key, value in items:
        if key in data:
            raise ValueError("JSON 含重复字段")
        data[key] = value
    return data


def _statements(text: str) -> Iterator[Tuple[int, str]]:
    parts = []
    for number, line in enumerate(text.replace("\r\n", "\n").split("\n"), 1):
        if re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]", line):
            raise ValueError(f"第 {number} 行含非法控制符")
        if not line.strip() or line.lstrip().startswith("#"):
            if parts:
                raise ValueError(f"第 {number - 1} 行续行中断")
            continue
        if line.endswith("\\"):
            parts.append(line[:-1])
            continue
        # 保留物理换行位置以便定位出错的数组元素。
        yield number - len(parts), "\n".join(parts + [line]).strip()
        parts.clear()
    if parts:
        raise ValueError(f"第 {number} 行续行中断")


def parse_hook_input(text: str) -> Dict[str, Tuple[str, ...]]:
    """按输入顺序保留字段和所有元素，数值不做换算。"""
    return _arrays(text, _SET, "ncNAME")


def parse_tool_report(text: str) -> Dict[str, Tuple[str, ...]]:
    """展平层 TOOL 与 NC 刀表是另外两套命名，不能混入 Hook 输入。"""
    return _arrays(text, _REPORT, "gTOOLname 或 ncrepNAME")


def _arrays(text: str, pattern: re.Pattern, names: str) -> Dict[str, Tuple[str, ...]]:
    fields = {}
    for number, statement in _statements(text):
        match = pattern.fullmatch(statement)
        if not match:
            raise ValueError(f"第 {number} 行仅支持 set {names} = (...)")
        name, body = match.groups()
        if name in fields:
            raise ValueError(f"第 {number} 行重复字段 {name}")
        values = []
        pos = 0
        while pos < len(body):
            if body[pos].isspace():
                pos += 1
                continue
            word = _WORD.match(body, pos)
            if not word:
                line = number + statement.count("\n", 0, match.start(2) + pos)
                raise ValueError(f"第 {line} 行 {name} 含不支持的数组元素或展开语法")
            token = word.group()
            values.append(token[1:-1] if token[0] in "'\"" else token)
            pos = word.end()
        fields[name] = tuple(values)
    return fields


def read_hook_text(path: Path) -> str:
    """仅读取指定文件，优先严格 UTF-8，未声明 BOM 时兼容 GBK。"""
    return decode_hook_text(path.read_bytes())


def decode_hook_text(data: bytes) -> str:
    """允许用同一份原始字节做文本解析和输出对照。"""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if data.startswith(b"\xef\xbb\xbf"):
            raise
        return data.decode("gbk")


def read_hook_input(path: Path) -> Dict[str, Tuple[str, ...]]:
    return parse_hook_input(read_hook_text(path))
