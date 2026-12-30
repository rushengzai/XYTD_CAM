"""只读物料清单。只取工作表内的值和合并关系，不启动 Office 或更新外部链接。"""

import math
import posixpath
import re
import struct
import unicodedata
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Tuple
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from xytd_cam.contracts import SmtBom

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


# Excel 97–2003 的只读 BIFF8 子集，仅解析 Workbook 数据流。
def _u16(data, pos):
    return struct.unpack_from("<H", data, pos)[0]


def _u32(data, pos):
    return struct.unpack_from("<I", data, pos)[0]


def _workbook(data):
    sector_size = 1 << _u16(data, 30)
    if sector_size not in (512, 4096) or _u16(data, 32) != 6:
        raise ValueError("不支持该 XLS 扇区格式。")

    def sector(i):
        start = (i + 1) * sector_size
        if start + sector_size > len(data):
            raise ValueError("XLS 文件扇区不完整。")
        return data[start:start + sector_size]

    # 头部最多存放 109 个 FAT 地址，更大的工作簿沿 DIFAT 链取其余地址。
    ids = list(struct.unpack_from("<109I", data, 76))
    nxt = _u32(data, 68)
    for _ in range(min(_u32(data, 72), len(data) // sector_size)):
        block = sector(nxt)
        ids.extend(v for v, in struct.iter_unpack("<I", block[:-4]))
        nxt = _u32(block, sector_size - 4)
        if len(ids) >= _u32(data, 44):
            break
    count = _u32(data, 44)
    if count > len(data) // sector_size or count > len(ids):
        raise ValueError("XLS 文件分配表无效。")
    fat = b"".join(sector(i) for i in ids[:count])

    def chain(start, table=fat, read=sector):
        seen = set()
        while start != 0xFFFFFFFE:
            if start in seen:
                raise ValueError("XLS 文件扇区链异常。")
            seen.add(start)
            yield read(start)
            start = _u32(table, 4 * start)

    directory = b"".join(chain(_u32(data, 48)))
    for pos in range(0, len(directory), 128):
        if directory[pos + 66] != 2:
            continue
        name = directory[pos:pos + min(64, _u16(directory, pos + 64))].decode("utf-16-le").rstrip("\0")
        if name not in ("Workbook", "Book"):
            continue
        start, length = struct.unpack_from("<II", directory, pos + 116)
        if length >= _u32(data, 56):
            return b"".join(chain(start))[:length]
        mini = b"".join(chain(_u32(directory, 116)))
        mini_fat = b"".join(chain(_u32(data, 60)))
        return b"".join(chain(start, mini_fat, lambda i: mini[64*i:64*i+64]))[:length]
    raise ValueError("找不到 XLS 工作簿，请检查文件是否加密。")


def _records(wb, start):
    while start + 4 <= len(wb):
        kind, length = struct.unpack_from("<HH", wb, start)
        start += 4
        if start + length > len(wb):
            break
        yield kind, wb[start:start + length]
        start += length
        if kind == 10:
            return
    raise ValueError("XLS 记录不完整。")


class _Strings:
    """跨 CONTINUE 边界的字符段有独立的压缩标志，格式和扩展字段没有。"""

    def __init__(self, blocks):
        self.blocks = iter(blocks)
        self.buf = b""
        self.pos = 0

    def take(self, size):
        out = bytearray()
        while len(out) < size:
            if self.pos == len(self.buf):
                self.buf = next(self.blocks, b"")
                self.pos = 0
                if not self.buf:
                    raise ValueError("XLS 字符串被截断。")
            length = min(size - len(out), len(self.buf) - self.pos)
            out.extend(self.buf[self.pos:self.pos + length])
            self.pos += length
        return bytes(out)

    def text(self, short=False):
        remaining = int.from_bytes(self.take(1 if short else 2), "little")
        flags = self.take(1)[0]
        runs = _u16(self.take(2), 0) if flags & 8 else 0
        extra = _u32(self.take(4), 0) if flags & 4 else 0
        result = []
        while remaining:
            if self.pos == len(self.buf):
                flags = self.take(1)[0]
            size = 1 + (flags & 1)
            chars = min(remaining, (len(self.buf) - self.pos) // size)
            if not chars:
                raise ValueError("XLS 字符串编码异常。")
            result.append(self.take(chars * size).decode("utf-16-le" if size == 2 else "latin1"))
            remaining -= chars
        self.take(runs * 4 + extra)
        return "".join(result)


def _rk(buf, pos):
    bits = _u32(buf, pos)
    value = (struct.unpack_from("<i", buf, pos)[0] >> 2 if bits & 2 else
             struct.unpack("<d", struct.pack("<II", 0, bits & ~3))[0])
    return value / 100 if bits & 1 else value


def read_biff(data, sheet_type):
    wb = _workbook(data)
    if wb[:6] != b"\x09\x08\x10\x00\x00\x06":
        raise ValueError("仅支持 Excel 97–2003 XLS，请另存为 .xlsx 后重试。")
    sheets, strings = [], []
    records = list(_records(wb, 0))
    for idx, (kind, buf) in enumerate(records):
        if kind == 0x2F:
            raise ValueError("无法读取加密的 XLS。")
        if kind == 0x85 and buf[4:6] == b"\0\0":
            sheets.append((_u32(buf, 0), _Strings([buf[6:]]).text(short=True)))
        if kind == 0xFC:
            blocks = [buf[8:]]
            for tag, more in records[idx + 1:]:
                if tag != 0x3C:
                    break
                blocks.append(more)
            reader = _Strings(blocks)
            strings = [reader.text() for _ in range(_u32(buf, 4))]
    for offset, name in sheets:
        sheet = sheet_type(name)
        records = _records(wb, offset)
        for kind, buf in records:
            if kind == 0xE5:
                for n in range(_u16(buf, 0)):
                    a, c, b, d = struct.unpack_from("<4H", buf, 2 + n * 8)
                    sheet.merges.append((a, b, c, d))
            elif (kind == 0x208 and _u16(buf, 12) & 32) or (kind == 0x7D and _u16(buf, 8) & 1):
                sheet.hidden = True
            elif kind in (0xFD, 0x27E, 0xBD, 0x203, 0x204, 0x205, 6):
                r, c = struct.unpack_from("<HH", buf)
                if kind == 0xBD:
                    for j, pos in enumerate(range(6, len(buf) - 2, 6)):
                        sheet.put(r, c + j, _rk(buf, pos))
                    continue
                if kind == 0xFD:
                    val = strings[_u32(buf, 6)]
                elif kind == 0x27E:
                    val = _rk(buf, 6)
                elif kind == 0x204:
                    val = _Strings([buf[6:]]).text()
                elif kind == 0x205:
                    sheet.put(r, c, "TRUE" if buf[6] else "FALSE", error=bool(buf[7]))
                    continue
                elif kind == 6 and buf[12:14] == b"\xff\xff":
                    val = None
                    if buf[6] == 0:
                        tag, text = next(records, (0, b""))
                        if tag != 0x207:
                            raise ValueError("无法确认 XLS 公式结果，请另存为值后导入。")
                        val = _Strings([text]).text()
                    elif buf[6] == 1:
                        val = "TRUE" if buf[8] else "FALSE"
                    sheet.put(r, c, val, error=not val, formula=True)
                    continue
                else:
                    val = struct.unpack_from("<d", buf, 6)[0]
                sheet.put(r, c, val, formula=kind == 6)
        yield sheet


# 贴片图 BOM 选区和 A0 模板坐标下的表格排版。
_HEADERS = (
    ("位号", "位號", "designator", "reference", "refdes", "ref"),
    ("规格", "規格", "物料名称", "品名", "型号", "comment", "description", "value", "partvalue"),
    ("用量", "数量", "數量", "qty", "quantity", "count"),
    ("封装", "封裝", "footprint", "package"),
    ("料号", "物料编码", "嘉立创编号", "partnumber", "mpn"),
)
_NOTE = re.compile(r"^[*#※]*(?:note[s\d]*\b|备注|備註|注意事项|工艺要求|说明)", re.I)
_END = re.compile(r"^(?:发行|發行|修订记录|变更记录|签核|revisionhistory|合计|总计|total)$", re.I)


def _key(value):
    return re.sub(r"\s+", "", value).casefold()


def _rows(sheet):
    data = {}
    for (r, c), text in sorted(sheet.cells.items()):
        data.setdefault(r, {})[c] = text
    return data


def _note(row):
    first = _key(next(iter(row.values())))
    return bool(_NOTE.match(first)) and (len(row) > 1 or first.rstrip(":：") not in ("备注", "備註", "说明"))


def detect(sheet):
    """表头必须匹配至少两类字段。空位号和替代料都属于物料区。"""
    rows = _rows(sheet)
    for r, row in rows.items():
        names = [_key(text) for text in row.values()]
        score = sum(any(word == name or len(word) >= 4 and word in name
                        for word in group for name in names) for group in _HEADERS)
        if score < 2 or len(row) < 2:
            continue
        last, left, right = r, min(row), max(row)
        for i, values in rows.items():
            if i <= r:
                continue
            first = _key(next(iter(values.values())))
            if _END.fullmatch(first) or _NOTE.match(first):
                break
            if i > last + 1:
                break
            last, left, right = i, min(left, min(values)), max(right, max(values))
        if last > r:
            return r, left, last, right
    return None


def notes_after(sheet, rect):
    result = []
    for i, row in _rows(sheet).items():
        if i > rect[2] and _note(row):
            result.append((i, "  ".join(row.values())))
    return result


def select_bom(sheet, rect, include_notes=True):
    top, left, bottom, right = rect
    nr, nc = sheet.size
    if not (0 <= top <= bottom < nr and 0 <= left <= right < nc):
        raise ValueError("请在工作表中框选连续的矩形区域。")
    merges = []
    for a, b, c, d in sheet.merges:
        if a > bottom or b > right or c < top or d < left:
            continue
        if a < top or b < left or c > bottom or d > right:
            raise ValueError(f"选区切开了合并单元格 {address((a,b,c,d))}，请完整框选。")
        merges.append((a - top, b - left, c - top, d - left))
    rows = [tuple(sheet.cells.get((i, j), "") for j in range(left, right + 1)) for i in range(top, bottom + 1)]
    if not any(any(row) for row in rows):
        raise ValueError("选区为空，请重新框选。")
    notes = notes_after(sheet, rect) if include_notes else []
    for r, c in sheet.errors:
        if (top <= r <= bottom and left <= c <= right) or any(r == n for n, _ in notes):
            raise ValueError(f"{column(c)}{r+1} 有错误或公式无缓存，请在 Excel 中重算并保存。")
    for _, text in notes:
        if right > left:
            merges.append((len(rows), 0, len(rows), right - left))
        rows.append((text,) + ("",) * (right - left))
    label = f"{sheet.name}!{address(rect)}"
    if notes:
        label += f" + {len(notes)} 条备注"
    return SmtBom(tuple(rows), tuple(merges), label)


@dataclass(frozen=True)
class TablePlan:
    bottom: float
    lines: Tuple[Tuple[float, float, float, float], ...] = ()
    text: Tuple[Tuple[float, float, float, float, str], ...] = ()
    height: float = 0
    placement: str = "top"
    left: float = 0.0


class TableLayoutError(ValueError):
    """选区内容有效，但在指定位置放不下。"""


def _units(ch):
    return 2 if unicodedata.east_asian_width(ch) in "WFA" else 1


def _wrap(text, capacity):
    for paragraph in text.split("\n"):
        line, width = "", 0
        for ch in paragraph:
            if width + _units(ch) > capacity:
                # 优先在位号分隔处折行，所有字符按原顺序保留。
                split = max(line.rfind(mark) for mark in ",，;； ") + 1 or len(line)
                yield line[:split]
                line = line[split:]
                width = sum(map(_units, line))
            line += ch
            width += _units(ch)
        yield line


def _spans(bom, nr, nc):
    spans = {}
    for a, b, c, d in bom.merges:
        if not (0 <= a <= c < nr and 0 <= b <= d < nc):
            raise ValueError("BOM 合并区域超出表格。")
        for i in range(a, c + 1):
            for j in range(b, d + 1):
                if (i, j) in spans or ((i, j) != (a, b) and bom.rows[i][j]):
                    raise ValueError("BOM 合并区域重叠或覆盖有效数据。")
                spans[i, j] = (a, b, c, d)
    for i, row in enumerate(bom.rows):
        for j, value in enumerate(row):
            span = spans.get((i, j), (i, j, i, j))
            if span[:2] == (i, j):
                yield span, value


def _fit_table(cells, natural, nr, width, font, limit):
    """按自然列宽分配剩余空间，合并单元格只补足所跨行的总高度。"""
    nc = len(natural)
    unit = .8 * font
    minimum = 6 + 4 * unit
    padding = 3 if font >= 7 else 2
    heights = [1.45 * font + padding] * nr
    if width < nc * minimum or sum(heights) > limit:
        return None
    extra = [n - 4 for n in natural]
    factor = min(unit, (width - nc * minimum) / max(1, sum(extra)))
    slack = (width - nc * minimum - factor * sum(extra)) / nc
    offsets = [0.]
    for n in extra:
        offsets.append(offsets[-1] + minimum + n * factor + slack)
    wrapped = {}
    for span, value in cells:
        a, b, c, d = span
        lines = list(_wrap(value, int((offsets[d+1] - offsets[b] - 6) / unit + 1e-6)))
        wrapped[span] = lines
        heights[c] += max(0, len(lines) * 1.35 * font + padding - sum(heights[a:c+1]))
        if sum(heights) > limit:
            return None
    return offsets, heights, wrapped


def _candidates(placement, width):
    if placement in ("top", "auto"):
        for limit, start, end in ((145, 22, 19), (235, 19, 13), (300, 19, 13), (235, 13, 9), (340, 19, 9)):
            for size in range(start, end, -1):
                yield "top", width, size / 2, limit
    if placement in ("right", "auto"):
        # 同一可读档内优先窄栏，所有宽度都放不下再降档。
        for sizes in (range(19, 13, -1), range(13, 9, -1)):
            for side in (300., 360., 420., 480., 500.):
                for size in sizes:
                    yield "right", side, size / 2, 455


def plan_table(bom, box, placement="top"):
    """auto 仅用于导入时确认存在可行位置，实际图形择优需分别试排。"""
    if placement not in ("top", "right", "auto"):
        raise ValueError("不支持的 BOM 位置。")
    left, bottom, right, top = box
    if bom.reserve_pct:
        if bom.rows or bom.merges or not 30 <= bom.reserve_pct <= 70:
            raise ValueError("手动预留高度应为 30%～70%，不能同时导入表格。")
        return TablePlan(top - (top - bottom) * bom.reserve_pct / 100, left=left)
    nr = len(bom.rows)
    nc = len(bom.rows[0]) if nr else 0
    if not nc or not any(any(row) for row in bom.rows) or any(len(row) != nc for row in bom.rows):
        raise ValueError("BOM 不能为空或缺列。")
    if nr > 64 or nc > 32 or sum(len(v) for row in bom.rows for v in row) > 30000:
        raise TableLayoutError("BOM 超出单页容量，请缩小选区或分表。")
    cells = list(_spans(bom, nr, nc))
    natural = [4] * nc
    for (_, b, _, d), value in cells:
        if b == d:
            natural[b] = max(natural[b], min(44, max(sum(map(_units, s)) for s in value.split("\n"))))
    cells.sort(key=lambda item: item[0][2] - item[0][0])
    for position, width, font, limit in _candidates(placement, right - left):
        fit = _fit_table(cells, natural, nr, width, font, limit)
        if fit:
            break
    else:
        if placement == "auto":
            raise TableLayoutError("BOM 排版过高，无法在一页内清晰显示，请缩小选区或分表。")
        here, other = ("上方", "右侧") if placement == "top" else ("右侧", "上方")
        raise TableLayoutError(f"BOM 在{here}无法清晰显示，请改选{other}、缩小选区或分表。")
    offsets, heights, wrapped = fit
    left = right - width
    x = [left + offset for offset in offsets]
    x[-1] = right
    y = [top]
    for h in heights:
        y.append(y[-1] - h)
    grid = [(x[0], y[0], x[-1], y[0]), (x[0], y[0], x[0], y[-1])]
    texts = []
    for (a, b, c, d), lines in wrapped.items():
        x0, x1, y0, y1 = x[b], x[d+1], y[c+1], y[a]
        grid.extend(((x0, y0, x1, y0), (x1, y0, x1, y1)))
        pitch = (y1 - y0) / len(lines)
        for i, line in enumerate(lines):
            if line.strip():
                mid = y1 - (i + .5) * pitch
                texts.append((x0, mid - pitch / 2, x1, mid + pitch / 2, line))
    return TablePlan(y[-1], tuple(grid), tuple(texts), font, position, left)
