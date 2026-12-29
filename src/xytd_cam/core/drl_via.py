"""独立机台同径 Via 与镀孔的逐号取证。仅支持实测的八个标准圆孔刀组。"""

from __future__ import annotations

from collections import Counter
from itertools import zip_longest
import re

from .drl_machine import Source
from .drl_measured import check_source_tails
from .drl_numbered import _COLUMNS
from .drl_registration import _axis_ticks, _lines
from .drl_text import paired_text_origins
from .drl_types import TOOL_TYPE_TO_NC
from .drl_verify_tools import _columns, _table_rows


_MILS = {201: "7.913", 2010: "79.134", 200: "7.874", 400: "15.748", 1000: "39.37", 2000: "78.74"}
_METRIC = {str(n): n for n in _MILS}
_IMPERIAL = {mil: n for n, mil in _MILS.items()}
_KEYS = {(n, "Plate") for n in _MILS} | {(200, "Via"), (400, "Nplate")}
_LAST = ".drill_first_last=last"
_VIA = ".geometry=VIA_RoundD449.9991H199.9996C550.0014,.drill=via"
_NUMBER = re.compile("[1-9][0-9]{0,8}")


def needs_via(source: str) -> bool:
    """用于决定是否追加双单位取证。其余 TOOL 仍由原入口检查。"""
    if not source:
        return False
    try:
        return "via" in _columns(source, "gTOOL", ("type",))["type"]
    except ValueError:
        return False


def _tool_rows(source, *, numbered=False, inch=False):
    data = _columns(source, "gTOOL", ("num",))
    if data.keys() != _COLUMNS | {"finish_size"}:
        raise ValueError("Via TOOL 字段不完整或含未知列。")
    for i, number in enumerate(data["num"]):
        raw = data["drill_size"][i]
        size = (_IMPERIAL if inch else _METRIC).get(raw)
        kind = TOOL_TYPE_TO_NC.get(data["type"][i])
        count = data["count"][i]
        if ((size, kind) not in _KEYS or data["shape"][i] != "hole" or data["type2"][i] != "standard"
                or data["bit"][i] or data["user_des"][i] or data["slot_len"][i] != "0"
                or data["min_tol"][i] != "0" or data["max_tol"][i] != "0"
                or not re.fullmatch("[1-9][0-9]{0,9}", count)
                or (not _NUMBER.fullmatch(number) if numbered else bool(number))):
            raise ValueError("Via 仅支持已核实的 standard 零公差圆孔刀组和原编号。")
        if data["finish_size"][i] != ("0" if size in (200, 400) else raw):
            raise ValueError("Via TOOL 成品径不符。")
        yield number, size, kind, int(count)


def _summary(source):
    result = {}
    for _, size, kind, hits in _tool_rows(source):
        if (size, kind) in result:
            raise ValueError("Via 汇总 TOOL 刀组重复。")
        result[size, kind] = hits
    if result.keys() != _KEYS or any(result[n, "Plate"] != 1 for n in (200, 400)):
        raise ValueError("Via 须配齐八个刀组，200 和 400 µm 镀孔均只允许一个尾孔。")
    return result


def _numbers(numbered, required):
    if not isinstance(numbered, tuple) or len(numbered) != 2 or not all(isinstance(t, str) and t for t in numbered):
        raise ValueError("Via 缺少同批双单位原编号 TOOL。")
    pairs = []
    for inch, source in enumerate(numbered):
        numbers, totals = {}, Counter()
        for number, size, kind, hits in _tool_rows(source, numbered=True, inch=inch):
            if number in numbers:
                raise ValueError("Via 原编号 TOOL 刀号重复。")
            numbers[number] = size, kind, hits
            totals[size, kind] += hits
        if totals != required:
            raise ValueError("Via 原编号与汇总 TOOL 的原径、镀别或加工数不符。")
        pairs.append(numbers)
    if pairs[0] != pairs[1]:
        raise ValueError("Via 双单位原编号 TOOL 不一致。")
    return pairs[0]


def _pad(mm, inch, preflight):
    body, sep, attrs = mm.partition(";")
    other, sep_in, attrs_in = inch.partition(";")
    a, b = body.split(), other.split()
    if (len(a) != 8 or len(b) != 8 or a[0] != "#P" or b[0] != "#P" or a[4:] != b[4:]
            or a[4] != "P" or a[7] != "N"
            or (sep, attrs) != (sep_in, attrs_in) or (sep and not attrs) or not a[3].startswith("r")):
        raise ValueError("Via 双单位图元的孔型、属性、方向或刀号不一致。")
    size = _METRIC.get(a[3][1:])
    if not size or b[3] != "r" + _MILS[size]:
        raise ValueError("Via 双单位图元符号不配套。")
    if attrs == _VIA and size == 200 and a[6] in ("90", "270"):
        kind = "Via"
    elif attrs in ("", _LAST) and (a[6] == "0" or (size == 2000 and a[6] == "180" and not attrs)):
        kind = "Plate"
    else:
        raise ValueError("Via 图元的孔径、方向或属性未经核实。")
    # 源层未分号只能整组出现。展平后每个尾孔都必须能追溯到正整数刀号。
    if not _NUMBER.fullmatch(a[5]) and not (preflight and attrs == _LAST and a[5] == "0"):
        raise ValueError("Via 源层尾孔或展平图元刀号无效。")
    for axis in (1, 2):
        _axis_ticks(a[axis], b[axis])
    return size, kind, a[5], attrs == _LAST, a[6]


def _features(features, inch_features, layer, required, numbers):
    actual, counts, tails = Counter(), Counter(), Counter()
    origins, source_tails = {}, {}
    via_angles, via = Counter(), set()
    preflight = numbers is None
    text = False
    for mm, inch in zip_longest(_lines(features, layer), _lines(inch_features, layer)):
        if mm is None or inch is None or bool(mm.strip()) != bool(inch.strip()):
            raise ValueError("Via 双单位图元数量不一致。")
        if not mm.strip():
            continue
        if mm.startswith("#T "):
            if text:
                raise ValueError("Via 钻字条数未经核实。")
            for a, b in paired_text_origins(mm, inch, xytd=False):
                _axis_ticks(a, b)
            text = True
            continue
        size, kind, number, tail, angle = _pad(mm, inch, preflight)
        actual[size, kind] += 1
        if tail:
            tails[size] += 1
            if preflight:
                source_tails[size] = number
                continue
        if kind == "Via":
            via_angles[angle] += 1
            via.add(number)
            # 展平前 Step 可复用局部刀号，后面单独核对。展平后必须逐号唯一。
            if preflight:
                continue
        if origins.setdefault(number, (size, kind)) != (size, kind):
            raise ValueError("Via 同一源刀号存在多种原径或镀别。")
        counts[number] += 1
    if not text or tails != Counter(_MILS.keys()) or len(via) != 1 or via_angles["90"] != via_angles["270"]:
        raise ValueError("Via 须有唯一的过孔源刀号、独立镀尾孔和已核实的钻字。")
    if preflight:
        local = {number: row[0] for number, row in origins.items()}
        check_source_tails(source_tails, local)
        local.update((v, k) for k, v in source_tails.items() if v != "0")
        if any(local[n] != 2010 for n in via & local.keys()):
            raise ValueError("Via 局部刀号复用未经核实。")
    # 文字图元没有刀号。非镀点数与坐标仍由成品核验按本批字库逐点展开。
    key = 400, "Nplate"
    actual[key] = required[key]
    if actual != required:
        raise ValueError("Via 图元与汇总 TOOL 的原径、镀别或加工数不符。")
    if numbers is not None:
        keys = [number for number, row in numbers.items() if row[:2] == key]
        if len(keys) != 1 or keys[0] in origins:
            raise ValueError("Via 钻字缺少唯一的 400 µm 非镀源刀号。")
        origins[keys[0]], counts[keys[0]] = key, required[key]
        if {k: (*v, counts[k]) for k, v in origins.items()} != numbers:
            raise ValueError("Via 图元与原编号 TOOL 的逐号原径、镀别或加工数不符。")


def _nc_table(table, required):
    ranks = {size: str(i) for i, size in enumerate(_MILS, 1)}
    expected = required.copy()
    fields = ("TOOL", "SIZE", "HITS", "SHAPE", "STEP", "TYPE", "FINISH_SIZE")
    for tool, raw, hits, shape, step, kind, finish in _table_rows(table, fields=fields):
        size = _METRIC.get(raw)
        if (tool != ranks.get(size) or step != ".overlay" or shape != ("text" if kind == "Nplate" else "hole")
                or finish != ("-1" if size in (200, 400) else raw)
                or (size, kind) not in expected or str(expected.pop((size, kind))) != hits):
            raise ValueError("Via NC 刀号、原径、成品径、孔型、镀别或加工数不符。")
    if expected:
        raise ValueError("Via NC 刀组不完整。")


def via_groups(source, features, inch_features, layer, numbered_tools=None, *, preflight=False, table=None) -> Source:
    """预检仅验证。展平后额外核对双单位原编号，才可将独立刀组交给机台。"""
    if not needs_via(source):
        return ()
    if (layer != ("f01" if preflight else "f01_") or not features or not inch_features
            or (preflight and (numbered_tools is not None or table is not None))):
        raise ValueError("Via 双单位图元、层名或取证阶段不符。")
    required = _summary(source)
    numbers = None if preflight else _numbers(numbered_tools, required)
    _features(features, inch_features, layer, required, numbers)
    if table is not None:
        _nc_table(table, required)
    return () if preflight else tuple((n, kind, hits) for (n, kind), hits in required.items())
