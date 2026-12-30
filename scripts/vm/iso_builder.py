"""仅用标准库写入单卷 ISO 9660 Level 2，附带保留原名的 Joliet 目录。"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re


BLOCK = 2048


def _sectors(size):
    return (size + BLOCK - 1) // BLOCK


def _both(value, width=4):
    return value.to_bytes(width, "little") + value.to_bytes(width, "big")


@dataclass
class _Node:
    path: Path
    directory: bool
    name: bytes = b"\0"
    sector: int = 0
    size: int = 0
    number: int = 1
    parent: int = 1
    children: list = field(default_factory=list)


def _primary_name(node, used):
    name = re.sub("[^A-Z0-9_.]", "_", node.path.name.upper())
    stem, ext = name, ""
    if not node.directory and "." in name[1:]:
        stem, ext = name.rsplit(".", 1)
    stem = stem.replace(".", "_")
    tail = "" if node.directory else "." + ext[:20] + ";1"
    limit = 31 - len(tail)
    alias = stem[:limit] + tail
    index = 0
    while alias in used:
        index += 1
        suffix = f"_{index}"
        alias = stem[:limit - len(suffix)] + suffix + tail
    used.add(alias)
    return alias.encode("ascii")


def _tree(sizes, joliet):
    root = _Node(Path(), True)
    nodes = {root.path: root}
    for rel, size in sizes.items():
        if len(rel.parts) > 8 or len(rel.as_posix()) > 240 or size >= 2**32:
            raise ValueError(f"路径过深、过长或文件达到 4 GiB，无法写入单区段 ISO：{rel}")
        parent = root
        for part in rel.parts:
            path = parent.path / part
            if path not in nodes:
                child = nodes[path] = _Node(path, path != rel, size=sizes.get(path, 0))
                parent.children.append(child)
            parent = nodes[path]

    # 广度优先编号，同级目录按标识符排序，两套路径表各自使用对应的编号。
    dirs = [root]
    for directory in dirs:
        used = set()
        for child in directory.children:
            if joliet:
                name = child.path.name
                if len(name) > 64 or any(ord(c) > 0xffff or c in "*?\\/;:" for c in name):
                    raise ValueError(f"文件名不符合 Joliet UCS-2 或 64 字符限制：{child.path}")
                child.name = name.encode("utf-16-be")
            else:
                child.name = _primary_name(child, used)
        directory.children.sort(key=lambda c: c.name)
        for child in directory.children:
            if child.directory:
                dirs.append(child)
                child.number, child.parent = len(dirs), directory.number
    if len(dirs) > 65535:
        raise ValueError("ISO 目录数超出路径表限制")
    return dirs, nodes


def _record(node, name, stamp):
    length = 33 + len(name) + (len(name) % 2 == 0)
    return (bytes([length, 0]) + _both(node.sector) + _both(node.size) + stamp
            + bytes([2 if node.directory else 0, 0, 0]) + _both(1, 2)
            + bytes([len(name)]) + name).ljust(length, b"\0")


def _directory_data(dirs, directory, stamp):
    data = bytearray(_record(directory, b"\0", stamp))
    data.extend(_record(dirs[directory.parent - 1], b"\1", stamp))
    for child in directory.children:
        record = _record(child, child.name, stamp)
        if len(data) % BLOCK + len(record) > BLOCK:
            data.extend(bytes(-len(data) % BLOCK))
        data.extend(record)
    data.extend(bytes(-len(data) % BLOCK))
    return data


def _path_table(dirs, order):
    data = bytearray()
    for node in dirs:
        data.extend((len(node.name), 0))
        data.extend(node.sector.to_bytes(4, order))
        data.extend(node.parent.to_bytes(2, order))
        data.extend(node.name)
        if len(node.name) % 2:
            data.append(0)
    return data


def _descriptor(joliet, label, total, table, length, root, now, stamp):
    data = bytearray(BLOCK)
    data[:7] = bytes([2 if joliet else 1]) + b"CD001\1"
    encoding = "utf-16-be" if joliet else "ascii"
    space = " ".encode(encoding)
    data[8:40] = space * (32 // len(space))
    data[40:72] = label.ljust(32).encode(encoding)[:32]
    data[80:88] = _both(total)
    if joliet:
        data[88:91] = b"%/E"
    data[120:132] = _both(1, 2) * 2 + _both(BLOCK, 2)
    data[132:140] = _both(length)
    data[140:144] = table.to_bytes(4, "little")
    data[148:152] = (table + _sectors(length)).to_bytes(4, "big")
    data[156:190] = _record(root, b"\0", stamp)
    data[190:702] = space * (512 // len(space))
    data[702:813] = b" " * 111
    data[813:847] = (now.strftime("%Y%m%d%H%M%S00").encode("ascii") + b"\0") * 2
    data[847:881] = (b"0" * 16 + b"\0") * 2
    data[881] = 1
    return data


def _layout(sizes, label):
    now = datetime.now(timezone.utc)
    stamp = bytes([now.year - 1900, now.month, now.day, now.hour, now.minute, now.second, 0])
    trees = []
    sector = 19  # 系统区、主卷、Joliet 补充卷和终止符
    for joliet in (False, True):
        dirs, nodes = _tree(sizes, joliet)
        length = len(_path_table(dirs, "little"))
        trees.append((dirs, nodes, sector, length))
        sector += 2 * _sectors(length)
        for directory in dirs:
            directory.size = len(_directory_data(dirs, directory, stamp))
            directory.sector = sector
            sector += _sectors(directory.size)
    for rel, size in sizes.items():
        for _, nodes, _, _ in trees:
            nodes[rel].sector = sector
        sector += max(1, _sectors(size))
    if sector >= 2**32:
        raise ValueError("ISO 超出单卷容量限制")

    blocks = {18: b"\xffCD001\1"}
    for index, (dirs, _, table, length) in enumerate(trees):
        blocks[16 + index] = _descriptor(index, label, sector, table, length, dirs[0], now, stamp)
        blocks[table] = _path_table(dirs, "little")
        blocks[table + _sectors(length)] = _path_table(dirs, "big")
        for directory in dirs:
            blocks[directory.sector] = _directory_data(dirs, directory, stamp)
    return blocks, trees[0][1], sector


def verify_iso(stream):
    """只读检查本生成器的卷描述符、根记录和扇区总数。"""
    size = stream.seek(0, 2)
    stream.seek(16 * BLOCK)
    pvd = stream.read(BLOCK)
    if (len(pvd) != BLOCK or pvd[:7] != b"\1CD001\1" or size % BLOCK
            or pvd[80:88] != _both(size // BLOCK) or pvd[128:132] != _both(BLOCK, 2)
            or pvd[156] != 34 or pvd[181] != 2
            or stream.read(BLOCK)[:7] != b"\2CD001\1" or stream.read(7) != b"\xffCD001\1"):
        raise ValueError("ISO 卷描述符或长度核验失败")


def write_iso(stream, source, selected, label):
    """向新建的二进制读写流顺序写入，两个目录树共享同一份数据区。"""
    if not re.fullmatch("[A-Z0-9_]{1,32}", label):
        raise ValueError("ISO 卷标需为 1–32 位大写字母、数字或下划线")
    sizes = {rel: (source / rel).stat().st_size for rel in selected}
    blocks, nodes, total = _layout(sizes, label)
    stream.write(bytes(16 * BLOCK))
    for sector, data in sorted(blocks.items()):
        if stream.tell() != sector * BLOCK:
            raise ValueError("ISO 元数据扇区不连续")
        stream.write(data)
        stream.write(bytes(-len(data) % BLOCK))

    entries = []
    for rel, size in sizes.items():
        if stream.tell() != nodes[rel].sector * BLOCK:
            raise ValueError("ISO 文件扇区偏移不符")
        digest = hashlib.sha256()
        with (source / rel).open("rb") as reader:
            remaining = size
            while remaining:
                chunk = reader.read(min(remaining, 1024 * 1024))
                if not chunk:
                    raise ValueError(f"写入时文件缩短：{rel}")
                stream.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
            if reader.read(1):
                raise ValueError(f"写入时文件增长：{rel}")
        stream.write(bytes(-size % BLOCK if size else BLOCK))
        entries.append({"path": rel.as_posix(), "bytes": size, "sha256": digest.hexdigest()})
    verify_iso(stream)
    stream.seek(0)
    return entries, total * BLOCK, hashlib.file_digest(stream, "sha256").hexdigest()
