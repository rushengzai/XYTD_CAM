"""Excel 97–2003 的只读 BIFF8 子集，仅解析 Workbook 数据流。"""

import struct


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
