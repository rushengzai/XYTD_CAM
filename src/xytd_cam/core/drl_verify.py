"""按同次 NC 刀表和展平层图元，独立核对普通入口的每一条钻带加工。"""

from __future__ import annotations

import logging
import re
from collections import Counter
from decimal import Decimal
from itertools import zip_longest
from typing import Callable, Optional

from .drl_parser import DrlFile
from .drl_registration import (
    AmbiguousPosition, DrillRegistration, DrillRepeat,
    _PER_INCH, _PER_MM, _axis_ticks, _check_mm_mil, _decimal, _lines, _lt_um,
    _parse_scaled12, _um,
)
from .drl_text import expand_lt_text
from .drl_types import NC_REPORT_SHAPES, NC_REPORT_TYPES, TOOL_TYPE2_VALUES, TOOL_TYPES

logger = logging.getLogger(__name__)

_COLUMNS = ("TOOL", "SIZE", "HITS", "SHAPE", "STEP", "TYPE")
_LT_HOLE_ROUNDING_UM = Decimal("0.01")
_ALLOWED_NC_SHAPES = NC_REPORT_SHAPES
_ALLOWED_NC_TYPES = NC_REPORT_TYPES
_ALLOWED_TOOL_TYPES = TOOL_TYPES
_ALLOWED_TOOL_TYPE2 = TOOL_TYPE2_VALUES
_WORD = re.compile(r"""(?:'([^']*)'|"([^"]*)"|([A-Za-z0-9_./+:-]+))(?=\s|$)""")
_TABLE_ROW_RES = {
    "ncrep": re.compile(r"\s*set\s+ncrep([A-Z_]+)\s*=\s*\((.*)\)\s*"),
    "gTOOL": re.compile(r"\s*set\s+gTOOL([a-z0-9_]+)\s*=\s*\((.*)\)\s*"),
}
_SAFE_FIELD_RE = re.compile(r"[#A-Za-z0-9_.+ -]{0,64}")
_NC_TOOL_NO_RE = re.compile(r"[0-9]{1,9}")
_NC_HITS_RE = re.compile(r"[0-9]{1,10}")
_OVAL_RE = re.compile(r"oval([0-9.]+)x([0-9.]+)")
_ROUND_SYMBOL_RE = re.compile(r"r[0-9.]+")
_ATTR_SEP_RE = re.compile(r"[,;\s]+")
_SOURCE_HITS_RE = re.compile(r"[1-9][0-9]{0,9}")
_GTOOL_TYPE2_RE = re.compile(r"^\s*set\s+gTOOLtype2\s*=", re.MULTILINE)
_TEXT_FEATURE = re.compile(r"^[ \t]*#?T[ \t]", re.MULTILINE)


def _table_rows(text: str, prefix="ncrep", fields=_COLUMNS):
    """报告为 C Shell 字面数组。拒绝重复字段、缺列和不等长的报告。"""
    columns, label = {}, ("NC 刀表" if prefix == "ncrep" else "TOOL 刀表")
    row_re = _TABLE_ROW_RES.get(prefix) or re.compile(
        r"\s*set\s+" + prefix + (r"([A-Z_]+)" if prefix == "ncrep" else r"([a-z0-9_]+)") + r"\s*=\s*\((.*)\)\s*"
    )
    for line in text.replace("\\\r\n", " ").replace("\\\n", " ").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = row_re.fullmatch(line)
        if not match or match[1] in columns:
            raise ValueError(f"{label}格式无效或字段重复。")
        name, body = match.groups()
        values, pos = [], 0
        for word in _WORD.finditer(body):
            if body[pos:word.start()].strip():
                raise ValueError(f"{label} {name} 字段无效。")
            values.append(next(value for value in word.groups() if value is not None))
            pos = word.end()
        if body[pos:].strip():
            raise ValueError(f"{label} {name} 字段不完整。")
        columns[name] = values
    count = len(columns.get(fields[0], ()))
    if prefix == "gTOOL" and not columns.get("type"):
        raise ValueError("TOOL 刀表为空或缺少 gTOOLtype。")
    if not count or not set(fields).issubset(columns) or any(len(c) != count for c in columns.values()):
        raise ValueError(f"{label}为空、缺列或行数不符。")
    return zip(*(columns[name] for name in fields))


def _field_value(value: str) -> str:
    """故障摘要只回显短协议值，不带出路径、属性或任意引号内容。"""
    return repr(value) if _SAFE_FIELD_RE.fullmatch(value) else "[已隐藏]"


def _tool_map(table: str, drl: DrlFile, allow_text: bool):
    """NC 报告分列文字与普通孔，钻带成品按同一刀号合并核对圆孔次数。"""
    tools, diameters, groups, counts, text_hits = {}, {}, set(), Counter(), 0
    for number, size, hits, shape, step, plating in _table_rows(table):
        if not _NC_TOOL_NO_RE.fullmatch(number) or not int(number):
            raise ValueError(f"NC 刀表刀号（ncrepTOOL）无效：{_field_value(number)}。")
        if not _NC_HITS_RE.fullmatch(hits) or not int(hits):
            raise ValueError(f"NC 刀表加工数（ncrepHITS）无效：{_field_value(hits)}。")
        if shape not in _ALLOWED_NC_SHAPES:
            raise ValueError(f"NC 刀表孔型（ncrepSHAPE）暂不支持：{_field_value(shape)}。")
        if step != ".overlay":
            raise ValueError(f"NC 刀表 Step（ncrepSTEP）异常：{_field_value(step)}，预期 '.overlay'。")
        if plating not in _ALLOWED_NC_TYPES:
            raise ValueError(f"NC 刀表镀别（ncrepTYPE）暂不支持：{_field_value(plating)}。")
        tool = f"T{int(number):02d}"
        raw = _decimal(size, "NC 刀径")
        if raw <= 0 or raw % 1 == Decimal("0.5"):
            raise ValueError(f"{tool} 刀径非正或处于未确认的半微米舍入边界。")
        slot = shape == "slot"
        if shape == "text":
            if not allow_text or text_hits or raw != 400 or plating != "Nplate":
                raise ValueError("NC 文字刀组未核实。")
            text_hits = int(hits)
        if tools.setdefault((raw, shape), tool) != tool:
            raise ValueError(f"同径分刀缺少唯一图元归属，无法区分 {raw} µm 的多把刀。")
        if (raw, shape, plating) in groups:
            raise ValueError(f"{tool} NC 刀表原组重复，无法确认加工次数。")
        groups.add((raw, shape, plating))
        if diameters.setdefault(tool, raw) != raw:
            raise ValueError(f"NC 刀表 {tool} 对应多个刀径。")
        counts[tool, slot] += int(hits)
    if {t.number: t.diameter_um for t in drl.tools} != {tool: _um(d) for tool, d in diameters.items()}:
        raise ValueError("NC 刀号或刀径与钻带声明不符。")
    actual = Counter([(s.tool.number, op.end is not None) for s in drl.sections for op in s.operations])
    if counts != actual:
        raise ValueError("NC 刀表与钻带逐刀圆孔、槽孔加工数不符。")
    return tools, text_hits


def _log_feature(layer, number, mm, inch, reason):
    # 保存解析前文本，含编号、空格和属性。诊断包只取当前请求的一组异常行。
    logger.error("钻带异常图元 %s FEATURES 第 %d 行，%s mm=%r inch=%r",
                 layer, number, reason, mm, inch,
                 extra={"drl_feature": (layer, number, mm, inch)})


def _oval_dimensions(symbol):
    match = _OVAL_RE.fullmatch(symbol)
    if not match:
        raise ValueError("长圆槽符号格式不明。")
    return tuple(_decimal(value, "长圆槽尺寸") for value in match.groups())


def _oval_shape(parts):
    if len(parts) != 8 or parts[7] not in ("N", "Y"):
        raise ValueError("长圆槽缺少角度或镜像字段无效。")
    angle = _decimal(parts[6], "长圆槽角度")
    if angle % 90:
        raise ValueError(f"长圆槽角度 {angle}° 不是 90° 的整数倍，仅支持水平或垂直中心线。")
    width, height = _oval_dimensions(parts[3])
    if min(width, height) <= 0 or width == height:
        raise ValueError("长圆槽尺寸无效。")
    return width, height, angle


def _oval_geometry(parts, imperial, registration, shape):
    """长圆焊盘的短边为刀径，长短边之差为中心线长度。先求端点再做 NC 注册。"""
    width, height, angle = shape
    imp_match = _OVAL_RE.fullmatch(imperial[3])
    if not imp_match:
        raise ValueError("长圆槽符号格式不明。")
    mm_match = _OVAL_RE.fullmatch(parts[3])
    for metric, mm_txt, mil_txt in zip((width, height), mm_match.groups(), imp_match.groups()):
        _check_mm_mil(mm_txt, mil_txt, metric, "长圆槽尺寸", "双单位长圆槽尺寸不一致。")
    half = abs(width - height) * (_PER_MM // 2000)
    if half % 1:
        raise ValueError("长圆槽端点不在 Genesis 网格上。")
    horizontal = (width > height) != bool(angle % 180)
    dx, dy = (int(half), 0) if horizontal else (0, int(half))
    xs, ys = _axis_ticks(parts[1], imperial[1]), _axis_ticks(parts[2], imperial[2])
    first = (registration.lt_point(xs[0] - dx, ys[0] - dy), registration.lt_point(xs[0] + dx, ys[0] + dy))
    if len(xs) > 1 or len(ys) > 1:
        for x in xs:
            for y in ys:
                if (registration.lt_point(x - dx, y - dy), registration.lt_point(x + dx, y + dy)) != first:
                    raise ValueError("双单位长圆槽端点无法唯一核验。")
    start, end = first
    if start == end:
        raise ValueError("长圆槽起终点重合。")
    return min(width, height), start, end


def _split_feature_body(body: str):
    raw = body.split()
    if len(raw) >= 2 and raw[0][0] == "#" and len(raw[0]) > 1 and raw[0][1:].isdecimal():
        return raw[1:], raw[0]
    return raw, (raw[0] if raw else "")


def _feature_structure(body: str, attrs: str, allow_lt_features: bool):
    """源层预检和展平后核验共用，不读取坐标。"""
    parts, _ = _split_feature_body(body)
    slot = bool(parts and parts[0] in ("L", "#L"))
    index = 5 if slot else 3
    if not parts or (not slot and parts[0] not in ("P", "#P")):
        kind = _field_value(parts[0]) if parts else "空"
        raise ValueError(f"无法按正圆孔或直槽核对图元，图元类型 {kind} 不支持。")
    if len(parts) not in ((8,) if slot else (6, 8)):
        raise ValueError(f"无法按正圆孔或直槽核对图元，字段数为 {len(parts)}。")
    symbol = parts[index]
    if parts[index + 1] != "P" or not parts[index + 2].isdecimal():
        raise ValueError("无法按正圆孔或直槽核对图元，极性或刀号无效。")
    tail = bool(attrs) and ".drill_first_last" in attrs.casefold()
    if not slot and symbol.startswith("oval"):
        if not allow_lt_features or tail:
            raise ValueError("长圆槽缺少双单位图元或含首尾孔属性。")
        try:
            oval = _oval_shape(parts)
        except ValueError as exc:
            raise ValueError(f"符号 {_field_value(symbol)}，{exc}") from exc
        return parts, slot, None, tail, oval
    if not _ROUND_SYMBOL_RE.fullmatch(symbol):
        raise ValueError(f"无法按正圆孔或直槽核对图元，刀具符号 {_field_value(symbol)} 不支持。")
    raw = _decimal(symbol[1:], "图元刀径")
    if raw <= 0:
        raise ValueError("图元刀径必须为正。")
    if not slot and len(parts) == 8:
        if _parse_scaled12(parts[6]) is None:
            _decimal(parts[6], "圆孔角度")
        if parts[7] not in ("N", "Y"):
            raise ValueError("圆孔镜像字段无效。")
    if tail and (slot or '"' in attrs or "'" in attrs or attrs.casefold().count(".drill_first_last") != 1
                 or ".drill_first_last=last" not in _ATTR_SEP_RE.split(attrs)):
        raise ValueError("首尾孔属性无法确认。")
    return parts, slot, raw, tail, None


def _feature(line: str, registration: DrillRegistration, inch: Optional[str], resolved=None):
    body, _, attrs = line.partition(";")
    parts, slot, raw, tail, oval = _feature_structure(body, attrs, inch is not None)
    index = 5 if slot else 3
    if inch is not None:
        other, _, other_attrs = inch.partition(";")
        imperial, imp_first = _split_feature_body(other)
        if (len(imperial) != len(parts) or imperial[0] != parts[0]
                or imperial[index + 1:] != parts[index + 1:] or attrs != other_attrs
                or imp_first != body.split()[0]):
            raise ValueError("双单位图元类型、编号或属性不一致。")
        if oval:
            return (*_oval_geometry(parts, imperial, registration, oval), False, True)
    if inch is None:
        start = registration.point(parts[1], parts[2])
        end = registration.point(parts[3], parts[4]) if slot else None
    else:
        imp_sym = imperial[index]
        if not imp_sym.startswith("r"):
            raise ValueError("双单位图元刀具符号不一致。")
        # 英制符号按 mil 保留三位，成品和 NC 原径仍逐值比较。
        _check_mm_mil(parts[index][1:], imp_sym[1:], raw, "英制图元刀径", "双单位图元刀径不一致。")
        start = (registration.lt_point(*resolved) if resolved is not None
                 else registration._paired_xy(parts[1], parts[2], imperial[1], imperial[2]))
        end = registration._paired_xy(parts[3], parts[4], imperial[3], imperial[4]) if slot else None
    return raw, start, end, tail, False


def _check_tool_type(number: int, plating: str) -> None:
    if plating not in _ALLOWED_TOOL_TYPES:
        raise ValueError(f"TOOL 第 {number} 行，钻孔类型（gTOOLtype）暂不支持：{_field_value(plating)}。")


def _check_tool_type2(number: int, kind: str) -> None:
    if kind and kind not in _ALLOWED_TOOL_TYPE2:
        raise ValueError(f"TOOL 第 {number} 行，钻孔子类型（gTOOLtype2）暂不支持：{_field_value(kind)}。")


def _source_rows(text: str):
    fields = ("drill_size", "shape", "type", "type2", "count", "min_tol", "max_tol")
    for number, row in enumerate(_table_rows(text, "gTOOL", fields), 1):
        size, shape, plating, kind, hits, lo, hi = row
        _check_tool_type(number, plating)
        _check_tool_type2(number, kind)
        if not _SOURCE_HITS_RE.fullmatch(hits):
            raise ValueError("展平 TOOL 加工数无效。")
        yield (_decimal(size, "TOOL 钻径"), shape,
               plating, kind, int(hits), _decimal(lo, "下公差"), _decimal(hi, "上公差"))


def _slot_conversion(source: str, table: str) -> int:
    """仅限实导证实的 r51.18 槽。禁止按最近刀径猜分刀或补偿。"""
    size = Decimal("1299.97")
    origin = [row for row in _source_rows(source) if row[1] == "slot" and row[0] in (size, 1300)]
    assigned = [row for row in _table_rows(table) if row[3] == "slot" and Decimal(row[1]) == 1300]
    if len(origin) == len(assigned) == 1:
        _, _, hits, _, _, plating = assigned[0]
        if (plating == "Plate"
                and origin[0] == (size, "slot", "plated", "standard", int(hits), 0, 0)):
            return int(hits)
    raise ValueError("1299.97 µm 直槽缺少唯一同批 TOOL、NC 刀径和加工数依据。")


def has_drill_text(features: str) -> bool:
    return bool(_TEXT_FEATURE.search(features))


def _text_origin(line: str, *, inch=False):
    parts = line.split()
    width, height = ("0.119", "0.166") if inch else ("3.0226", "4.2164")
    template = ["canned_57", "P", "0", "N", width, height, "1.31234", "'$$job", "$$layer",
                "-FK'", "1;.canned_text,.nomenclature,.drill=non_plated"]
    if not _TEXT_FEATURE.match(line) or parts[3:] != template:
        raise ValueError("未核实的钻孔文字格式、字号、方向或属性，须符合 canned_57 模板。")
    return parts[1:3]


def _text_points(mm: str, inch: str, job: str, layer: str, font: bytes, reg: DrillRegistration):
    metric = _text_origin(mm)
    imperial = _text_origin(inch, inch=True)
    if mm.split(None, 1)[0] != inch.split(None, 1)[0]:
        raise ValueError("双单位钻孔文字标记不一致。")
    ticks = [_axis_ticks(a, b) for a, b in zip(metric, imperial)]
    if any(len(values) != 1 for values in ticks):
        raise ValueError("钻孔文字原点不唯一。")
    position = tuple(Decimal(values[0]) / _PER_INCH for values in ticks)
    for x, y, diameter in expand_lt_text(position, job, layer, font):
        if _um(diameter * Decimal("25.4")) != 400:
            raise ValueError("文字钻径与字体不符。")
        yield reg.lt_point(_um(x * _PER_INCH), _um(y * _PER_INCH))


def preflight_drill_features(layer: str, features: str, source_tools: str, *, allow_lt_features: bool) -> None:
    """清孔前只查展开结构。坐标、加工次数和配刀仍以清孔后同批证据为准。"""
    found = seen_text = False
    for number, line in enumerate(_lines(features, layer), 2):
        if not line.strip():
            continue
        found = True
        try:
            if _TEXT_FEATURE.match(line):
                if not allow_lt_features or seen_text:
                    raise ValueError("仅 LT 支持单条钻孔文字。")
                _text_origin(line)
                seen_text = True
            else:
                body, _, attrs = line.partition(";")
                _feature_structure(body, attrs, allow_lt_features)
        except ValueError as exc:
            raise ValueError(f"FEATURES 第 {number} 行，{exc}") from exc
    if not found:
        raise ValueError("FEATURES 无加工记录。")
    # 清孔会改变数量，预检只要求源刀表提供钻孔类型；若含 gTOOLtype2 一并核对。
    has_type2 = bool(_GTOOL_TYPE2_RE.search(source_tools))
    fields = ("type", "type2") if has_type2 else ("type",)
    for number, row in enumerate(_table_rows(source_tools, "gTOOL", fields), 1):
        _check_tool_type(number, row[0])
        if has_type2:
            _check_tool_type2(number, row[1])


def _operation_differences(expected, ovals, actual):
    """先逐条扣除有向直槽和普通孔。只有剩余的 G85 可以匹配未指定起钻端的 oval。"""
    missing, extra = expected - actual, actual - expected
    if ovals:
        remaining = ovals.copy()
        for key in list(extra):
            tool, start, end = key
            if end is None:
                continue
            pair = (tool, min(start, end), max(start, end))
            used = min(extra[key], remaining[pair])
            if used:
                remaining[pair] -= used
                extra[key] -= used
                if not extra[key]:
                    del extra[key]
        missing += remaining
    return missing, extra


def verify_drl(drl: DrlFile, layer: str, features: str, table: str, registration: DrillRegistration, *,
               inch_features: Optional[str] = None, source_tools: str = "", job: str = "", font: bytes = b"",
               read_repeat: Optional[Callable[[], DrillRepeat]] = None) -> None:
    paired = inch_features is not None
    tools, text_hits = _tool_map(table, drl, paired)
    hole_tools_per_um = Counter(_um(size) for size, shape in tools if shape == "hole")
    mm_lines = list(_lines(features, layer))
    in_lines = list(_lines(inch_features, layer)) if paired else None
    ascii_ok = paired and features.isascii() and inch_features.isascii()
    rows = (zip(mm_lines, in_lines) if paired and len(mm_lines) == len(in_lines)
            else zip_longest(mm_lines, in_lines or ()))
    expected_map, ovals, tails, source_lines, tail_lines = {}, Counter(), Counter(), {}, {}
    resolved, slot_hits, converted, text_count = None, None, 0, 0
    hole_cache, source_hole_sizes = {}, {}
    paired_xy, hc_get, exp_get = registration._paired_xy, hole_cache.get, expected_map.get
    for number, (line, inch) in enumerate(rows, 2):
        try:
            if paired and line and inch:
                if ";" in line or ";" in inch:
                    body, _, attrs = line.partition(";")
                    other, _, other_attrs = inch.partition(";")
                    fast_attrs = attrs == other_attrs and (not attrs or ".drill_first_last" not in attrs.casefold())
                else:
                    body, other, fast_attrs = line, inch, True
                if fast_attrs:
                    parts = body.split()
                    if parts and parts[0] in ("#P", "P"):
                        plen, imp = len(parts), other.split()
                        if (len(imp) == plen and imp[0] == parts[0] and plen in (6, 8)
                                and parts[4] == "P" and imp[4] == "P" and imp[5] == parts[5]
                                and (plen == 6 or (imp[6] == parts[6] and imp[7] == parts[7]))):
                            sig = ((parts[3], imp[3], parts[5], parts[6], parts[7]) if plen == 8
                                   else (parts[3], imp[3], parts[5]))
                            tool = hc_get(sig)
                            if tool is not None:
                                try:
                                    start = paired_xy(parts[1], parts[2], imp[1], imp[2], ascii_ok)
                                except AmbiguousPosition:
                                    if read_repeat is None:
                                        raise
                                    if resolved is None:
                                        resolved = read_repeat().resolve(layer, features, inch_features)
                                    if number not in resolved:
                                        raise
                                    start = registration.lt_point(*resolved[number])
                                key = (tool, start, None)
                                source_lines[key], expected_map[key] = number, exp_get(key, 0) + 1
                                continue
            line_ok = bool(line and line.strip())
            if line is None or (paired and (inch is None or line_ok != bool(inch.strip()))):
                raise ValueError("双单位图元数量或顺序不一致。")
            if not line_ok:
                continue
            if paired and _TEXT_FEATURE.match(line):
                if not text_hits or text_count:
                    raise ValueError("无唯一 NC 文字刀组或存在多条文字。")
                for point in _text_points(line, inch, job, layer, font, registration):
                    key = (tools[400, "text"], point, None)
                    source_lines[key], expected_map[key] = number, exp_get(key, 0) + 1
                    text_count += 1
                continue
            try:
                raw, start, end, tail, oval = _feature(line, registration, inch)
            except AmbiguousPosition:
                if read_repeat is None or not paired:
                    raise
                if resolved is None:
                    resolved = read_repeat().resolve(layer, features, inch_features)
                if number not in resolved:
                    raise
                raw, start, end, tail, oval = _feature(line, registration, inch, resolved[number])
            shape = "slot" if end is not None else "hole"
            tool = tools.get((raw, shape))
            if paired and shape == "hole":
                # LT 仅允许原径到唯一整微米圆刀的微小取整，禁止不同图元原径合刀。
                if not tool:
                    nominal = _um(raw)
                    if abs(raw - nominal) <= _LT_HOLE_ROUNDING_UM and hole_tools_per_um[nominal] == 1:
                        tool = tools.get((nominal, shape))
                if tool and source_hole_sizes.setdefault(tool, raw) != raw:
                    raise ValueError(f"{tool} 对应多个圆孔图元刀径（{source_hole_sizes[tool]}、{raw} µm），无法确认取整归属。")
            if not tool and paired and not oval and end is not None and raw == Decimal("1299.97"):
                if ".drill=non_plated" in line.casefold():
                    raise ValueError("直槽镀别与已核实的换算条件冲突。")
                if slot_hits is None:
                    slot_hits = _slot_conversion(source_tools, table)
                tool = tools.get((1300, shape))
                converted += 1
            if not tool:
                raise ValueError(f"{raw} µm 无对应的 NC 刀径与孔型。")
            if paired and not oval and end is None:
                p_mm, p_in = line.partition(";")[0].split(), inch.partition(";")[0].split()
                if p_mm and p_mm[0] in ("#P", "P") and len(p_mm) in (6, 8) and len(p_in) == len(p_mm):
                    hole_cache[(p_mm[3], p_in[3], p_mm[5], p_mm[6], p_mm[7]) if len(p_mm) == 8
                               else (p_mm[3], p_in[3], p_mm[5])] = tool
        except ValueError as exc:
            _log_feature(layer, number, line, inch, exc)
            raise ValueError(f"FEATURES 第 {number} 行，{exc}") from exc
        if oval:
            key = (tool, min(start, end), max(start, end))
            ovals[key] += 1
            source_lines.setdefault(key, number)
            continue
        key = (tool, start, end)
        source_lines[key], expected_map[key] = number, exp_get(key, 0) + 1
        if tail:
            tails[key], tail_lines[key] = tails[key] + 1, number
    if slot_hits is not None and slot_hits != converted:
        raise ValueError("直槽图元与展平 TOOL 的加工数不符。")
    if text_count != text_hits:
        raise ValueError("文字点阵与 NC 文字加工数不符。")
    if text_count:
        rows = [r for r in _source_rows(source_tools) if r[0] == 400 and r[1:3] == ("hole", "non_plated")]
        if len(rows) != 1 or rows[0][3] != "standard" or rows[0][4:] != (text_count, 0, 0):
            raise ValueError("文字点阵与展平 TOOL 的刀径、镀别、子类型或加工数不符。")
    actual = Counter([(s.tool.number, op.start, op.end) for s in drl.sections for op in s.operations])
    missing, extra = ((Counter(), Counter()) if not ovals and expected_map == actual
                      else _operation_differences(Counter(expected_map), ovals, actual))
    if missing or extra:
        sample = next(iter(missing or extra))
        # 分开保留差集和原始行号，不能将最近邻当成同一个加工。
        logger.error("钻带差集 %s/%s 注册=%s 缺项=%s 多项=%s 多项行号=%s",
                     job, layer, registration, missing, extra,
                     [op.line for s in drl.sections for op in s.operations
                      if (s.tool.number, op.start, op.end) in extra])
        if missing:
            metric_lines = features.splitlines()
            inch_lines = inch_features.splitlines() if paired else None
            for key in list(missing)[:50]:
                line_number = source_lines[key]
                _log_feature(layer, line_number, metric_lines[line_number - 1],
                             inch_lines[line_number - 1] if paired else None, f"钻带缺项 {key}")
        other = next(iter(extra), None)
        detail = f"多项示例 {other[0]} {other[1:]} µm。" if other else ""
        raise ValueError(f"{sample[0]} 孔位、槽方向、端点或加工次数不符，缺 {sum(missing.values())} 条，"
                         f"多 {sum(extra.values())} 条。请核对 {sample[1:]} µm。{detail if missing else ''}")
    if tails:
        ends = Counter([(s.tool.number, s.operations[-1].start, s.operations[-1].end) for s in drl.sections])
        if tails - ends:
            number = tail_lines[next(iter(tails - ends))]
            _log_feature(layer, number, features.splitlines()[number - 1],
                         inch_features.splitlines()[number - 1] if paired else None, "尾孔位置不符")
            raise ValueError("标记尾孔未按刀号、孔位和次数出现在刀段末尾。")
