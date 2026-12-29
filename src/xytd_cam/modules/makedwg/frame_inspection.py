"""Frame inspection."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from itertools import count
from typing import Iterator, NamedTuple, Optional, Sequence, Tuple


class _Tag(NamedTuple):
    code: int
    value: bytes
    start: int
    end: int


def _dxf_records(data: bytes) -> Iterator[Tuple[_Tag, Sequence[_Tag]]]:
    """按组码 0 读取记录，保留原始字节位置供定点修改。"""
    source = io.BytesIO(data)
    marker = None
    fields = []
    while True:
        start = source.tell()
        code = source.readline()
        if not code.strip():
            break
        value = source.readline()
        if not value:
            raise ValueError("DXF 组码缺少对应值。")
        tag = _Tag(int(code), value.strip(), start, source.tell())
        if tag.code == 0:
            if marker is not None:
                yield marker, fields
            marker, fields = tag, []
        elif marker is None:
            if tag.code != 999:
                raise ValueError("DXF 首个记录缺少组码 0。")
        else:
            fields.append(tag)
    if marker is not None:
        yield marker, fields


def _tag_value(fields: Sequence[_Tag], code: int) -> bytes:
    return next((item.value for item in fields if item.code == code), b"")


@dataclass
class _TableIndex:
    handle: bytes
    size_tag: Optional[_Tag]
    names: set[bytes] = field(default_factory=set)
    records: int = 0
    end: Optional[int] = None


@dataclass
class _DxfIndex:
    header: dict[bytes, _Tag] = field(default_factory=dict)
    tables: dict[bytes, _TableIndex] = field(default_factory=dict)
    entity_layers: set[bytes] = field(default_factory=set)
    max_handle: int = 0
    header_end: Optional[int] = None
    entities_end: Optional[int] = None
    model_space: bytes = b""
    first_entity_owner: Optional[bytes] = None
    eof: bool = False


# 检查 Genesis 输出及原生图框使用的实体。组码 0 本身不能证明存在图形。
_ENTITY_FIELDS = {
    b"LINE": (10, 20, 11, 21), b"POINT": (10, 20),
    b"ARC": (10, 20, 40, 50, 51), b"CIRCLE": (10, 20, 40),
    b"ELLIPSE": (10, 20, 11, 21, 40), b"VERTEX": (10, 20),
    b"LWPOLYLINE": (10, 20, 90), b"INSERT": (10, 20),
    b"TEXT": (10, 20, 40), b"MTEXT": (10, 20, 40),
    b"ATTRIB": (10, 20, 40), b"ATTDEF": (10, 20, 40),
    b"HATCH": (91, 92), b"SPLINE": (71, 72, 73, 74),
    b"SOLID": (10, 20, 11, 21, 12, 22, 13, 23),
    b"TRACE": (10, 20, 11, 21, 12, 22, 13, 23),
    b"3DFACE": (10, 20, 11, 21, 12, 22, 13, 23),
}
_HATCH_EDGE_FIELDS = {
    1: _ENTITY_FIELDS[b"LINE"],
    2: _ENTITY_FIELDS[b"ARC"],
    3: (10, 20, 11, 21, 40, 50, 51),
    4: (10, 20, 94, 95, 96),
}


def _valid_points(fields: Sequence[_Tag], count: int, x_code: int = 10) -> bool:
    # 多段线、样条等重复使用同一组码，不能只看最后一个顶点。
    index = 0
    for tag in fields:
        if tag.code in (x_code, x_code + 10):
            if tag.code != x_code + 10 * (index % 2) or not math.isfinite(float(tag.value)):
                return False
            index += 1
    return index == 2 * count


def _valid_hatch(fields: Sequence[_Tag], count: int) -> bool:
    starts = [i for i, tag in enumerate(fields) if tag.code == 92]
    if not starts or len(starts) != count:
        return False
    for start, end in zip(starts, starts[1:] + [len(fields)]):
        # 填充环之后的种子点不计入轮廓。样条边内部也有 97，不能据此截断整环。
        stop = next((i for i in range(start, end) if fields[i].code in (75, 98)), end)
        boundary = fields[start:stop]
        size = int(_tag_value(boundary, 93))
        if int(fields[start].value) & 2:
            if size < 2 or not _valid_points(boundary, size):
                return False
        else:
            edges = [i for i, tag in enumerate(boundary) if tag.code == 72]
            if size < 1 or len(edges) != size:
                return False
            for first, last in zip(edges, edges[1:] + [len(boundary)]):
                edge = boundary[first:last]
                required = _HATCH_EDGE_FIELDS[int(edge[0].value)]
                if not all(math.isfinite(float(_tag_value(edge, key))) for key in required):
                    return False
    return True


def _check_entity(kind: bytes, fields: Sequence[_Tag]) -> None:
    required = _ENTITY_FIELDS.get(kind)
    if required is None:
        raise ValueError(f"无法核实单体图 DXF 图元类型 {kind!r}。")
    values = {tag.code: tag.value for tag in fields}
    try:
        valid = all(math.isfinite(float(values[code])) for code in required)
        if kind in (b"CIRCLE", b"ARC", b"TEXT", b"MTEXT", b"ELLIPSE"):
            valid = valid and float(values[40]) > 0
        if kind in (b"TEXT", b"MTEXT"):
            valid = valid and bool(values.get(1) or values.get(3))
        elif kind == b"INSERT":
            valid = valid and bool(values.get(2)) and values.get(66, b"0") in (b"0", b"1")
        elif kind == b"LWPOLYLINE":
            count = int(values[90])
            valid = valid and count >= 2 and _valid_points(fields, count)
        elif kind == b"HATCH":
            valid = valid and _valid_hatch(fields, int(values[91]))
        elif kind == b"SPLINE":
            degree, knots, controls, fits = (int(values[code]) for code in required)
            valid = (valid and degree > 0 and max(controls, fits) >= 2
                     and knots == sum(tag.code == 40 for tag in fields)
                     and _valid_points(fields, controls) and _valid_points(fields, fits, 11))
    except (ValueError, KeyError, OverflowError):
        valid = False
    if not valid:
        raise ValueError(f"单体图 DXF 的 {kind.decode('ascii')} 图元字段缺失或无效。")


def inspect_makedwg_dxf(data: bytes) -> _DxfIndex:
    """核对 Genesis 单体图结构，供原样交付和图框合成共用。"""
    index = _DxfIndex()
    section = b""
    table = None
    sequence = None
    sequence_size = 0
    for marker, fields in _dxf_records(data):
        kind = marker.value.upper()
        if index.eof or not kind:
            raise ValueError("DXF 存在多余或空白记录。")
        if section == b"ENTITIES":
            if kind not in (b"ENDSEC", b"SEQEND"):
                layer_name = _tag_value(fields, 8).upper()
                if layer_name:
                    index.entity_layers.add(layer_name)
            if sequence is not None:
                if kind == b"SEQEND":
                    if sequence == b"VERTEX" and sequence_size < 2:
                        raise ValueError("DXF POLYLINE 顶点不足。")
                    if sequence == b"ATTRIB" and not sequence_size:
                        raise ValueError("DXF INSERT 缺少声明的属性。")
                    sequence = None
                elif kind == sequence:
                    _check_entity(kind, fields)
                    sequence_size += 1
                else:
                    raise ValueError("DXF 图元序列未闭合。")
            elif kind == b"POLYLINE":
                sequence, sequence_size = b"VERTEX", 0
            elif kind in (b"SEQEND", b"VERTEX", b"ATTRIB"):
                raise ValueError("DXF 图元序列缺少起点。")
            elif kind != b"ENDSEC":
                _check_entity(kind, fields)
                if kind == b"INSERT" and _tag_value(fields, 66) == b"1":
                    sequence, sequence_size = b"ATTRIB", 0
        if kind == b"SECTION":
            if section:
                raise ValueError("DXF 分段未闭合。")
            section = _tag_value(fields, 2).upper()
            if not section:
                raise ValueError("DXF 分段缺少名称。")
            if section == b"ENTITIES" and index.entities_end is not None:
                raise ValueError("DXF 存在重复的 ENTITIES 分段。")
            if section == b"HEADER":
                index.header = {name.value: value for name, value in zip(fields, fields[1:]) if name.code == 9}
        elif kind == b"ENDSEC":
            if not section:
                raise ValueError("DXF 分段结束标记无对应起点。")
            if section == b"HEADER":
                index.header_end = marker.start
            elif section == b"ENTITIES":
                index.entities_end = marker.start
            section = b""
        elif kind == b"EOF":
            if section or data[marker.end:].strip():
                raise ValueError("DXF 分段未闭合或 EOF 后存在多余数据。")
            index.eof = True
        elif not section:
            raise ValueError("DXF 分段以外存在记录。")
        elif section == b"TABLES":
            if kind == b"TABLE":
                name = _tag_value(fields, 2).upper()
                if name in (b"LTYPE", b"STYLE", b"LAYER", b"DIMSTYLE", b"BLOCK_RECORD"):
                    table = _TableIndex(_tag_value(fields, 5), next((tag for tag in fields if tag.code == 70), None))
                    index.tables[name] = table
            elif kind == b"ENDTAB":
                if table is not None:
                    table.end = marker.start
                table = None
            elif table is not None:
                name = _tag_value(fields, 2).upper()
                table.names.add(name)
                table.records += 1
                if kind == b"BLOCK_RECORD" and name == b"*MODEL_SPACE":
                    index.model_space = _tag_value(fields, 5)
        elif section == b"ENTITIES" and index.first_entity_owner is None:
            depth = 0
            index.first_entity_owner = b""
            for tag in fields:
                if tag.code == 102 and tag.value.startswith(b"{"):
                    depth += 1
                elif tag.code == 102 and tag.value == b"}":
                    depth = max(0, depth - 1)
                elif tag.code == 330 and depth == 0:
                    index.first_entity_owner = tag.value
                    break
        seed = index.header.get(b"$HANDSEED")
        for tag in fields:
            if tag.code in (5, 105) and tag is not seed:
                index.max_handle = max(index.max_handle, int(tag.value, 16))
    version = index.header.get(b"$ACADVER")
    if version is None or version.value != b"AC1015":
        raise ValueError("单体图需要 Genesis 导出的 AC1015 DXF。")
    if index.header_end is None or index.entities_end is None or not index.eof:
        raise ValueError("DXF 缺少完整的 HEADER、ENTITIES 或 EOF。")
    if index.first_entity_owner is None:
        raise ValueError("单体图 DXF 不含图元。")
    return index


def validate_smt_dxf_layers(index: _DxfIndex, layers: Sequence[str]) -> None:
    """校验贴片图单文件 DXF 同时在 LAYER 表声明各工艺层且 ENTITIES 含对应实体。"""
    table = index.tables.get(b"LAYER")
    declared = table.names if table is not None else set()
    missing_layers = []
    empty_layers = []
    for name in layers:
        try:
            key = name.upper().encode("ascii")
        except UnicodeEncodeError as exc:
            raise RuntimeError(f"贴片图图层名包含非 ASCII 字符，无法校验 DXF 图层属性：{name}") from exc
        if key not in declared:
            missing_layers.append(name)
        elif key not in index.entity_layers:
            empty_layers.append(name)
    if missing_layers:
        raise RuntimeError("贴片图 DXF 缺少独立图层属性：" + "、".join(missing_layers))
    if empty_layers:
        raise RuntimeError("贴片图 DXF 独立图层缺少实体图元：" + "、".join(empty_layers))
