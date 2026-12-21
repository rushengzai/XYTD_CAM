"""只读物料清单。只取工作表内的值和合并关系，不启动 Office 或更新外部链接。"""

import math
import posixpath
import re
import struct
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Tuple
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .smt_xls import read_biff

Rect = Tuple[int, int, int, int]  # 首行、首列、末行、末列，均从零起，含端点
_MAX_BYTES = 16 * 1024 * 1024


def column(index):
    name = ""
    while index >= 0:
        index, n = divmod(index, 26)
        name = chr(65 + n) + name
        index -= 1
    return name


def address(rect):
    a, b, c, d = rect
    return f"{column(b)}{a + 1}:{column(d)}{c + 1}"


def _point(ref):
    m = re.fullmatch(r"([A-Z]{1,3})([1-9]\d{0,6})", ref)
    if not m:
        raise ValueError("无法识别 Excel 单元格地址。")
    col = 0
    for ch in m[1]:
        col = col * 26 + ord(ch) - 64
    return int(m[2]) - 1, col - 1


@dataclass
class Sheet:
    name: str
    cells: Dict[Tuple[int, int], str] = field(default_factory=dict)
    merges: List[Rect] = field(default_factory=list)
    errors: set = field(default_factory=set)
    formulas: set = field(default_factory=set)
    hidden: bool = False

    def put(self, row, col, value, error=False, formula=False):
        if error:
            self.errors.add((row, col))
            value = "⚠ 无有效值"
        if formula:
            self.formulas.add((row, col))
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("Excel 数值无效。")
            value = str(int(value)) if value.is_integer() else str(value)
        if value is not None and str(value).strip():
            self.cells[row, col] = str(value).replace("\r\n", "\n").replace("\r", "\n")

    @property
    def size(self):
        rows = max((p[0] for p in self.cells), default=-1)
        cols = max((p[1] for p in self.cells), default=-1)
        for a, b, c, d in self.merges:
            if (a, b) in self.cells:
                rows, cols = max(rows, c), max(cols, d)
        if rows >= 5000 or cols >= 256 or (rows + 1) * (cols + 1) > 150000:
            raise ValueError(f"工作表 {self.name} 超出预览范围，请只保留 BOM 后导入。")
        return rows + 1, cols + 1


def _xlsx(stream):
    with ZipFile(stream) as book:
        if sum(item.file_size for item in book.infolist()) > 2 * _MAX_BYTES:
            raise ValueError("Excel 解压后超过 32 MB，请只保留 BOM 工作表。")

        def xml(name):
            data = book.read(name)
            if b"<!DOCTYPE" in data.upper() or b"\0" in data:
                raise ValueError("不支持该 Excel XML 编码或文档声明。")
            return ET.fromstring(data)

        def rich_text(node):
            return "".join(t.text or "" for t in node.iter() if t.tag.split("}")[-1] == "t")

        rels = {r.get("Id"): posixpath.normpath(posixpath.join("xl", r.get("Target"))).lstrip("/")
                for r in xml("xl/_rels/workbook.xml.rels")
                if r.get("TargetMode") != "External" and r.get("Type", "").endswith("/worksheet")}
        strings = [rich_text(s) for s in xml("xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in book.namelist() else []
        for node in xml("xl/workbook.xml").findall(".//{*}sheet"):
            path = rels.get(next((v for k, v in node.items() if k.endswith("}id")), ""))
            if not path or node.get("state", "visible") != "visible":
                continue
            root = xml(path)
            sheet = Sheet(node.attrib["name"])
            sheet.hidden = any(n.get("hidden") in ("1", "true") for n in root.iter())
            for merged in root.findall(".//{*}mergeCell"):
                a, b = merged.attrib["ref"].split(":")
                sheet.merges.append((*_point(a), *_point(b)))
            for cell in root.findall(".//{*}row/{*}c"):
                loc = _point(cell.attrib["r"])
                kind = cell.get("t", "n")
                value = cell.findtext("{*}v")
                formula = cell.find("{*}f") is not None
                error = kind == "e" or (formula and value in (None, ""))
                if kind == "inlineStr":
                    value = rich_text(cell)
                elif kind == "s" and value:
                    index = int(value)
                    if not 0 <= index < len(strings):
                        raise ValueError("Excel 共享字符串索引无效。")
                    value = strings[index]
                elif kind == "b" and value:
                    value = "TRUE" if value == "1" else "FALSE"
                elif kind == "n" and value:
                    value = float(value)
                sheet.put(*loc, value, error, formula)
            yield sheet


def read_bom_file(path):
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            raise ValueError("文件超过 16 MB，请只保留 BOM 后导入。")
        if data.startswith(b"PK"):
            source = _xlsx(BytesIO(data))
        elif data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
            source = read_biff(data, Sheet)
        else:
            raise ValueError("请选择未加密的 Excel .xlsx 或 Excel 97–2003 .xls 文件。")
        sheets = []
        for sheet in source:
            if sheet.cells and sheet.size[0]:
                sheets.append(sheet)
        if not sheets:
            raise ValueError("没有可导入的非空可见工作表。")
        return sheets
    except (BadZipFile, KeyError, IndexError, TypeError, ET.ParseError, struct.error, UnicodeError) as exc:
        raise ValueError("Excel 文件损坏或格式不受支持，请另存为 .xlsx 后重试。") from exc
