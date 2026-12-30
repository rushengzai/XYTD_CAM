"""按同次 NC 刀表和展平层图元，独立核对普通入口的每一条钻带加工。"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from itertools import islice, zip_longest
from typing import Callable, Optional

from .compare import (
    DrillFinding, DrillReport, RequiredCenters, _operation_differences, feature_context, operation_findings,
    feature_group, record_equivalences, tail_findings, wrong_tails,
)
from .measured import measure
from .basics import DrlFile
from .registration import (
    AmbiguousPosition, DrillRegistration, DrillRepeat,
    _ROUND_SYMBOL_RE, _is_zero_length_tail_line, _valid_tail_attrs,
    _PER_INCH, _PER_MM, _axis_ticks, _check_mm_mil, _decimal, _lines, _is_canned_text_dot, _parse_scaled12, _um,
)
from .basics import _TEXT_FEATURE, _text_origin, expand_lt_text, paired_text_origins
from .verify_tools import (
    _ALLOWED_NC_SHAPES, _ALLOWED_NC_TYPES, _ALLOWED_TOOL_TYPES, _ALLOWED_TOOL_TYPE2,
    HoleTools, _field_value, _slot_conversion, _source_rows, _tool_map, check_source_types,
)

__all__ = [
    "DrillRegistration", "DrillRepeat", "has_drill_text", "preflight_drill_features", "verify_drl",
    "_ALLOWED_NC_SHAPES", "_ALLOWED_NC_TYPES", "_ALLOWED_TOOL_TYPES", "_ALLOWED_TOOL_TYPE2",
]

logger = logging.getLogger(__name__)

_OVAL_RE = re.compile(r"oval([0-9.]+)x([0-9.]+)")
_LAYER_VARIABLE = re.compile(r"\$\$layer\b", re.IGNORECASE)


def _canonical_layer_variable(line: str) -> str:
    return _LAYER_VARIABLE.sub("$$layer", line)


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


def _feature_structure(body: str, attrs: str, allow_lt_features: bool, *, allow_zero_length_tail: bool = False):
    """只在源层预检时允许待转换的零长尾孔线。"""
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
    if tail:
        valid = (allow_zero_length_tail and _is_zero_length_tail_line(parts, attrs)) if slot else _valid_tail_attrs(attrs)
        if not valid:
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


def has_drill_text(features: str) -> bool:
    return bool(_TEXT_FEATURE.search(features))


def _text_points(mm: str, inch: str, job: str, layer: str, font: bytes, reg: DrillRegistration, *, xytd=False):
    ticks = [_axis_ticks(a, b) for a, b in paired_text_origins(mm, inch, xytd=xytd)]
    if any(len(values) != 1 for values in ticks):
        raise ValueError("钻孔文字原点不唯一。")
    position = tuple(Decimal(values[0]) / _PER_INCH for values in ticks)
    for x, y, diameter in expand_lt_text(position, job, layer, font, xytd_line=mm if xytd else None):
        if _um(diameter * Decimal("25.4")) != 400:
            raise ValueError("文字钻径与字体不符。")
        yield reg.lt_point(_um(x * _PER_INCH), _um(y * _PER_INCH))


def preflight_drill_features(layer: str, features: str, source_tools: str, *, allow_lt_features: bool, xytd=False,
                             findings: list[DrillFinding] | None = None) -> None:
    """清孔前检查图元结构、坐标格式及刀表类型。清孔后再核定实际数量和分刀。"""
    report = DrillReport(findings)
    _check_feature_rows(layer, features, allow_lt_features, report, xytd=xytd, allow_zero_length_tail=True)
    check_source_types(source_tools, report)
    report.finish()


def _check_feature_rows(layer, features, allow_lt_features, report, *, xytd=False, allow_zero_length_tail=False):
    found = seen_text = False
    try:
        records = _lines(features, layer)
    except ValueError as exc:
        report.reject(str(exc), f"{exc}请核对源图层与 FEATURES 表头。")
    else:
        for number, line in enumerate(records, 2):
            if not line.strip():
                continue
            found = True
            try:
                if _TEXT_FEATURE.match(line):
                    if seen_text:
                        raise ValueError("仅支持单条钻孔文字。")
                    coords = _text_origin(_canonical_layer_variable(line), xytd=xytd)
                    seen_text = True
                else:
                    body, _, attrs = line.partition(";")
                    parts, slot, *_ = _feature_structure(
                        body, attrs, allow_lt_features, allow_zero_length_tail=allow_zero_length_tail,
                    )
                    if slot:
                        _is_canned_text_dot(parts, attrs)
                    coords = parts[1:5 if slot else 3]
                for value in coords:
                    if _parse_scaled12(value) is None:
                        _decimal(value, "图元坐标")
            except ValueError as exc:
                _review_feature(report, number, line, exc)
        if not found:
            report.reject("FEATURES 无加工记录。", "FEATURES 无加工记录。请核对源图层及展开范围。")


def _review_feature(report, number, line, exc):
    reason = f"FEATURES 第 {number} 行，{exc}"
    parts = _split_feature_body((line or "").partition(";")[0])[0]
    context = feature_context(parts)
    tip = "" if "请" in reason else "请核对原图元、单位和对应刀表。"
    report.reject(reason, f"{reason}{context}{tip}", group=feature_group(str(exc), parts),
                  example=f"FEATURES 第 {number} 行 {context}", line=number)


def _check_minimum_hits(report, drl, layer, features, inch_features, registration, *, check_units=False, xytd=False):
    """配刀或部分行存疑时，核对可独立解析的数量下限及双单位圆孔中心。绝不重发补查。"""
    try:
        mm = _lines(features, layer)
        if inch_features is None:
            rows = ((line, None) for line in mm)
        else:
            rows = zip_longest(mm, _lines(inch_features, layer))
    except ValueError as exc:
        if check_units:
            report.reject(str(exc), f"{exc}请核对双单位 FEATURES 表头。")
        return
    minimum = Counter()
    examples = {}
    centers = RequiredCenters()
    for number, (line, inch) in enumerate(rows, 2):
        if line is None or (inch_features is not None and (
                inch is None or bool(line.strip()) != bool(inch.strip()))):
            if check_units:
                _review_feature(report, number, line, "双单位图元数量或顺序不一致。")
            continue
        if not line.strip():
            continue
        try:
            if _TEXT_FEATURE.match(line):
                if check_units and inch is not None:
                    for a, b in paired_text_origins(line, inch, xytd=xytd):
                        _axis_ticks(a, b)
                continue
            _, start, end, _, _ = _feature(line, registration, inch)
        except ValueError as exc:
            if check_units:
                # 结构错误已由毫米预检记录，只补充可独立判断的配对和坐标异常。
                body, _, attrs = line.partition(";")
                try:
                    if _TEXT_FEATURE.match(line):
                        _text_origin(line, xytd=xytd)
                    else:
                        _feature_structure(body, attrs, True)
                except ValueError:
                    continue
                _review_feature(report, number, line, exc)
            continue
        slot = end is not None
        minimum[slot] += 1
        examples.setdefault(slot, (number, line))
        if not slot and inch is not None:
            centers.add(start, number, line)
    located = centers.report_missing(report, drl)
    actual = Counter(op.end is not None for s in drl.sections for op in s.operations)
    for slot, count in minimum.items():
        if count <= actual[slot] + (0 if slot else located):
            continue
        shape = "槽孔" if slot else "圆孔"
        detail = f"至少缺{shape} {count - actual[slot]} 次，源层已确认 {count} 次，DRL 共 {actual[slot]} 次。"
        if not actual[slot]:
            number, line = examples[slot]
            detail += f"FEATURES 第 {number} 行，" + feature_context(_split_feature_body(line.partition(";")[0])[0])
        else:
            detail += "具体缺项尚不能定位。"
        report.reject(detail + "请核对展开结果、加工数和配刀。", confirmed=True)


@dataclass(frozen=True)
class _ExpectedOperations:
    """按加工类型保留计数和对应的 FEATURES 行号，供差集和尾孔核对。"""
    hits: dict
    ovals: Counter
    tails: Counter
    source_lines: dict
    tail_lines: dict
    resolved: dict | None
    converted: int
    slot_hits: int | None
    text_count: int
    uncertain: bool


def _collect_operations(report, layer, mm_lines, in_lines, registration, holes: HoleTools, *,
                        text_hits, job, font, xytd, read_repeat) -> _ExpectedOperations:
    """遍历展平图元，按刀号和位置累计加工。补查与缓存仅在本次遍历有效。"""
    features, inch_features = holes.features
    tools, source_tools, table = holes.tools, holes.source, holes.table
    paired = inch_features is not None
    uncertain = False
    ascii_ok = paired and features.isascii() and inch_features.isascii()
    rows = (zip(mm_lines, in_lines) if paired and len(mm_lines) == len(in_lines)
            else zip_longest(mm_lines, in_lines or ()))
    expected_map, ovals, tails, source_lines, tail_lines = {}, Counter(), Counter(), {}, {}
    resolved, slot_hits, converted, text_count = None, None, 0, 0
    hole_cache = {}

    def resolve():
        # 一次请求只补查一遍。无回执或不完整时，后续行不能重发。
        nonlocal resolved
        if resolved is None:
            resolved = {}
            if not report.first:
                resolved = read_repeat().resolve(layer, features, inch_features)
        return resolved

    paired_xy, hc_get, exp_get = registration._paired_xy, hole_cache.get, expected_map.get
    axes = ([{}, {}] if paired and type(registration) is DrillRegistration
            and not registration.angle and not registration.mirror else None)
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
                                    if axes:
                                        start = registration._repeated_xy(
                                            parts[1], parts[2], imp[1], imp[2], ascii_ok, axes, number)
                                    else:
                                        start = paired_xy(parts[1], parts[2], imp[1], imp[2], ascii_ok)
                                except AmbiguousPosition:
                                    if read_repeat is None:
                                        raise
                                    if number not in resolve():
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
                for point in _text_points(line, inch, job, layer, font, registration, xytd=xytd):
                    key = (tools[400, "text"], point, None)
                    source_lines[key], expected_map[key] = number, exp_get(key, 0) + 1
                    text_count += 1
                continue
            try:
                raw, start, end, tail, oval = _feature(line, registration, inch)
            except AmbiguousPosition:
                if read_repeat is None or not paired:
                    raise
                if number not in resolve():
                    raise
                raw, start, end, tail, oval = _feature(line, registration, inch, resolved[number])
            shape = "slot" if end is not None else "hole"
            if paired and end is not None:
                holes.observe_slot(raw, line, oval)
            tool = holes.match(raw, line, inch) if paired and shape == "hole" else tools.get((raw, shape))
            if not tool and paired and not oval and end is not None and raw == Decimal("1299.97"):
                if line.partition(";")[2] not in ("", ".drill=plated"):
                    raise ValueError("1299.97 µm 直槽镀别或属性与已核实的换算条件冲突。")
                if slot_hits is None:
                    slot_hits = _slot_conversion(source_tools, table)
                tool = tools.get((1300, shape))
                converted += 1
            if not tool:
                raise ValueError(holes.unmatched(raw, shape))
            if paired and not oval and end is None and tool not in holes.required:
                p_mm, p_in = line.partition(";")[0].split(), inch.partition(";")[0].split()
                if p_mm and p_mm[0] in ("#P", "P") and len(p_mm) in (6, 8) and len(p_in) == len(p_mm):
                    hole_cache[(p_mm[3], p_in[3], p_mm[5], p_mm[6], p_mm[7]) if len(p_mm) == 8
                               else (p_mm[3], p_in[3], p_mm[5])] = tool
        except ValueError as exc:
            if report.counts["review"] < 50:
                _log_feature(layer, number, line, inch, exc)
            _review_feature(report, number, line, exc)
            uncertain = True
            continue
        if oval:
            key = (tool, min(start, end), max(start, end))
            ovals[key] += 1
            source_lines.setdefault(key, number)
            continue
        key = (tool, start, end)
        source_lines[key], expected_map[key] = number, exp_get(key, 0) + 1
        if tail:
            tails[key], tail_lines[key] = tails[key] + 1, number
    return _ExpectedOperations(expected_map, ovals, tails, source_lines, tail_lines, resolved,
                               converted, slot_hits, text_count, uncertain)


def _check_tool_counts(report, holes, expected: _ExpectedOperations, text_hits, source_tools):
    slot_hits, converted, text_count = expected.slot_hits, expected.converted, expected.text_count
    holes.check_counts(report)
    if slot_hits is not None and slot_hits != converted:
        report.reject("直槽图元与展平 TOOL 的加工数不符。",
                      f"直槽图元 {converted} 次，展平 TOOL {slot_hits} 次，请核对 1299.97 µm 换刀依据。")
    if text_count != text_hits:
        report.reject("文字点阵与 NC 文字加工数不符。",
                      f"文字点阵 {text_count} 次，NC 文字 {text_hits} 次，请核对文字刀组和点阵。")
    if text_count:
        try:
            rows = [r for r in _source_rows(source_tools) if r[0] == 400 and r[1:3] == ("hole", "non_plated")]
            if len(rows) != 1 or rows[0][3] != "standard" or rows[0][4:] != (text_count, 0, 0):
                raise ValueError("文字点阵与展平 TOOL 的刀径、镀别、子类型或加工数不符。")
        except ValueError as exc:
            report.reject(str(exc), f"{exc}请核对文字对应的 400 µm 非镀刀。")


def verify_drl(drl: DrlFile, layer: str, features: str, table: str, registration: DrillRegistration, *,
               inch_features: Optional[str] = None, source_tools: str = "", job: str = "", font: bytes = b"",
               numbered_tools: tuple[str, str] | None = None, xytd: bool = False,
               read_repeat: Optional[Callable[[], DrillRepeat]] = None,
               findings: list[DrillFinding] | None = None) -> None:
    """有明细接收方时继续汇总能独立判定的差异。证据不足和加工错误均不放行。"""
    report = DrillReport(findings)
    paired = inch_features is not None

    def reject_batch():
        # 显式提供的 TOOL 也要核实类型。优先保留原有 NC、图元及特殊换刀的首错。
        if source_tools:
            check_source_types(source_tools, report)
        report.finish()

    tools, text_hits, diameters, complete = _tool_map(table, drl, paired, report)
    if not complete:
        # 配刀依据不全时，仍可独立检查源图元，但不能拿局部刀表计算差集。
        _check_feature_rows(layer, features, paired, report, xytd=xytd)
        _check_minimum_hits(report, drl, layer, features, inch_features, registration, check_units=paired, xytd=xytd)
        reject_batch()
    # 单独的声明取整疑点不影响已明确的刀号、次数和几何差集检查。
    header_reviews = report.counts["review"]
    measured = None
    if xytd:
        try:
            measured = measure(source_tools, features, inch_features, layer, numbered_tools, table=table)
        except ValueError as exc:
            report.reject(str(exc))
            reject_batch()
    holes = HoleTools(tools, source_tools, table, numbered_tools, (features, inch_features), measured)
    try:
        mm_lines = list(_lines(features, layer))
        in_lines = list(_lines(inch_features, layer)) if paired else None
    except ValueError as exc:
        report.reject(str(exc), f"{exc}请核对展平层与双单位 FEATURES 表头。")
        reject_batch()
    expected = _collect_operations(report, layer, mm_lines, in_lines, registration, holes,
                                   text_hits=text_hits, job=job, font=font, xytd=xytd, read_repeat=read_repeat)
    if expected.uncertain:
        # 不能依据残缺的图元集合推断多孔或具体漏孔位置。
        _check_minimum_hits(report, drl, layer, features, inch_features, registration)
        reject_batch()
    _check_tool_counts(report, holes, expected, text_hits, source_tools)
    if report.counts["review"] > header_reviews:
        _check_minimum_hits(report, drl, layer, features, inch_features, registration)
        reject_batch()
    expected_map, ovals, tails = expected.hits, expected.ovals, expected.tails
    source_lines, tail_lines = expected.source_lines, expected.tail_lines
    if findings is not None and not expected_map and not ovals:
        report.reject("FEATURES 无加工记录，无法确认该层加工内容。请核对展平层和图元回显是否完整。")
        reject_batch()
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
            for key in islice(missing, 50):
                line_number = source_lines[key]
                _log_feature(layer, line_number, mm_lines[line_number - 2],
                             in_lines[line_number - 2] if paired else None, f"钻带缺项 {key}")
        other = next(iter(extra), None)
        detail = f"多项示例 {other[0]} {other[1:]} µm。" if other else ""
        reason = (f"{sample[0]} 孔位、槽方向、端点或加工次数不符，缺 {sum(missing.values())} 条，"
                  f"多 {sum(extra.values())} 条。请核对 {sample[1:]} µm。{detail if missing else ''}")
        operation_findings(report, reason, drl, missing, extra, source_lines, diameters)
    if tails:
        if wrong := wrong_tails(drl, tails, ordered=xytd):
            number = tail_lines[next(iter(wrong))]
            _log_feature(layer, number, mm_lines[number - 2],
                         in_lines[number - 2] if paired else None, "尾孔位置不符")
            reason = "标记尾孔未按刀号、孔位和次数出现在刀段末尾。"
            tail_findings(report, reason, drl, wrong, tail_lines, diameters)
    if source_tools:
        check_source_types(source_tools, report)
    if findings is not None and not report.first:
        record_equivalences(report, diameters, holes, ovals, expected.converted,
                            tools.get((1300, "slot")), expected.resolved)
    report.finish()
