"""独立机台的两组实测圆孔。分别核对显示原径、英制符号和 NC 实径，不使用近似容差。"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from itertools import zip_longest
import re

from .drl_machine import MEASURED_PAIRS, Source, hundredths, ordered_sizes
from .drl_numbered import _COLUMNS, _check_numbered_rows
from .drl_registration import _axis_ticks, _lines
from .drl_text import paired_text_origins
from .drl_verify_tools import _columns, _numbered_rows, _source_rows, _table_rows

_MILS = {19990: "7.87", 20100: "7.913", 40000: "15.748", 100000: "39.37", 200000: "78.74", 201000: "79.134",
         **{raw: pair[0] for raw, pair in MEASURED_PAIRS.items()}}
_METRIC = {str(Decimal(n) / 100): n for n in _MILS}
_TARGETS = {Decimal(n) / 100 for n in MEASURED_PAIRS}
_LAST = ".drill_first_last=last"
_TEXT_PAD = ".canned_text,.nomenclature,.drill=non_plated"


@dataclass(frozen=True)
class Measured:
    groups: Source
    raw: Decimal
    nc: Decimal
    mil: str
    ordinary: str
    tail: str
    hits: int


def needs_measured(source: str) -> bool:
    """仅决定是否追加取证。常规刀表及其错误仍由原入口判定。"""
    if not source:
        return False
    try:
        return any(row[0] in _TARGETS for row in _source_rows(source))
    except ValueError:
        return False


def _fields(source, *, numbered=False, inch=False, preflight=False, eight=False):
    data = _columns(source, "gTOOL", ("num",))
    if data.keys() != _COLUMNS | {"finish_size"}:
        raise ValueError("实测圆孔 TOOL 字段不完整或含未知列。")
    for i, number in enumerate(data["num"]):
        raw = data["drill_size"][i]
        if (bool(number) != numbered or (number and not re.fullmatch("[1-9][0-9]{0,8}", number))
                or data["bit"][i] or data["user_des"][i] or data["slot_len"][i] != "0"
                or data["min_tol"][i] != "0" or data["max_tol"][i] != "0"
                or not re.fullmatch("[1-9][0-9]{0,9}", data["count"][i])):
            raise ValueError("实测圆孔的源刀号、钻针、备注、槽长、公差或加工数异常。")
        if raw not in (_MILS.values() if inch else _METRIC):
            raise ValueError("实测圆孔 TOOL 原径或精度未经核实。")
        # 成品径只作一致性检查，不能代替原径。源层在展平前可尚未填写目标成品径。
        finish = data["finish_size"][i]
        expected = "0" if raw == ("15.748" if inch else "400") else raw
        if eight and raw in (("5.91", "7.87") if inch else ("150.12", "199.9")):
            expected = "0"
        unset = preflight and not eight and finish == "0" and _METRIC[raw] in MEASURED_PAIRS
        if finish != expected and not unset:
            raise ValueError("实测圆孔 TOOL 成品径与已核实的刀组不符。")


def _summary(source, preflight):
    groups, rows = [], list(_source_rows(source))
    _fields(source, preflight=preflight, eight=len(rows) == 8)
    for raw, shape, plating, subtype, hits, lo, hi in rows:
        if (shape != "hole" or plating not in ("plated", "non_plated") or subtype != "standard"
                or hits <= 0 or lo or hi):
            raise ValueError("实测配刀仅支持标准零公差圆孔。")
        n = int(raw * 100)
        nc = MEASURED_PAIRS[n][1] if n in MEASURED_PAIRS else n
        groups.append((nc, "Plate" if plating == "plated" else "Nplate", hits, shape, n))
    groups = tuple(groups)
    ordered_sizes(groups)
    return rows, groups


def needs_measured_preflight(source: str) -> bool:
    """只有源层七组或八组完整时才追加读取英寸图元。其余候选在清孔前照常拒绝。"""
    if not needs_measured(source):
        return False
    try:
        _summary(source, True)
    except ValueError:
        return False
    return True


def _numbers(numbered, rows):
    if not isinstance(numbered, tuple) or len(numbered) != 2 or not all(isinstance(t, str) and t for t in numbered):
        raise ValueError("实测圆孔缺少同批双单位原编号 TOOL。")
    _fields(numbered[0], numbered=True, eight=len(rows) == 8)
    _fields(numbered[1], numbered=True, inch=True, eight=len(rows) == 8)
    metric, imperial = map(_numbered_rows, numbered)
    _check_numbered_rows(metric, imperial, rows)
    expected = {}
    for number, row in metric.items():
        n = int(row[0] * 100)
        if imperial[number][0] != Decimal(_MILS[n]):
            raise ValueError(f"源刀号 {number} 的公英制 TOOL 原径不配套。")
        expected[number] = n, row[2], row[4]
    return expected


def _pad(mm, inch, target, eight, preflight):
    body, sep, attrs = mm.partition(";")
    other, sep_in, attrs_in = inch.partition(";")
    a, b = body.split(), other.split()
    if (len(a) != 8 or len(b) != 8 or a[0] != "#P" or b[0] != "#P" or a[4:] != b[4:]
            or a[4] != "P" or a[7] != "N"
            or (not re.fullmatch("[1-9][0-9]{0,8}", a[5]) and not (eight and preflight and attrs == _LAST and a[5] == "0"))
            or (sep, attrs) != (sep_in, attrs_in) or (sep and not attrs) or not a[3].startswith("r")):
        raise ValueError("实测圆孔双单位图元的孔型、属性、方向或刀号不一致。")
    n = _METRIC.get(a[3][1:])
    if not n or b[3] != "r" + _MILS[n]:
        raise ValueError("实测圆孔双单位图元符号不配套。")
    if eight and n in (15012, 19990) and attrs != _LAST:
        if (a[6], attrs) != ("90", ".drill=plated"):
            raise ValueError("八组配刀的小数普通孔必须为 90 度显式镀孔。")
    elif a[6] != "0" and not (target == 15012 and n in (target, 200000) and a[6] == "180" and not attrs):
        raise ValueError("实测圆孔方向未经核实。")
    elif attrs not in ("", _LAST) and not (target == 50013 and n == 40000 and attrs == _TEXT_PAD):
        raise ValueError("实测圆孔的镀别或属性未经核实。")
    for axis in (1, 2):
        _axis_ticks(a[axis], b[axis])
    return n, "non_plated" if attrs == _TEXT_PAD else "plated", a[5], attrs == _LAST


def check_source_tails(tails, local, unit=1):
    """源层先读 FEATURES 可见整组未分号，先读 TOOL 则已分号。两种状态均不能用于配刀。"""
    ids = set(tails.values())
    if ids == {"0"}:
        return
    if "0" in ids or len(ids) != len(tails):
        raise ValueError("源层尾孔混用已分号与未分号状态，或跨径复用刀号。")
    for size, number in tails.items():
        if size in (201 * unit, 2010 * unit, 1000 * unit, 2000 * unit):
            if local.get(number) != size:
                raise ValueError("源层普通镀孔与同径标记尾孔的刀号不对应。")
        elif number in local:
            raise ValueError("源层独立尾孔与其他普通孔共用刀号。")


def _features(features, inch_features, layer, target, groups, numbers):
    required = {(raw, "plated" if k == "Plate" else "non_plated"): hits for _, k, hits, _, raw in groups}
    actual, counts, tails = Counter(), Counter(), Counter()
    origins, source_tails, local = {}, {}, {}
    # 八组中两把小数刀都须独立证明普通孔与尾孔的源刀号。
    pairs = {raw: (set(), set()) for raw, _ in required if raw % 100}
    eight = len(groups) == 8
    text = False
    for mm, inch in zip_longest(_lines(features, layer), _lines(inch_features, layer)):
        if mm is None or inch is None or bool(mm.strip()) != bool(inch.strip()):
            raise ValueError("实测圆孔双单位图元数量不一致。")
        if not mm.strip():
            continue
        if mm.startswith("#T "):
            if target != 15012 or text:
                raise ValueError("实测圆孔钻字模板或条数未经核实。")
            for a, b in paired_text_origins(mm, inch, xytd=False):
                _axis_ticks(a, b)
            text = True
            continue
        n, kind, number, tail = _pad(mm, inch, target, eight, numbers is None)
        # 源层跨 Step 可复用局部刀号。展平后一律按同批唯一正刀号逐项核对。
        key = number
        if eight and numbers is None:
            key = (n if tail else "rotated" if n in pairs else "plain", number)
            if tail:
                source_tails[n] = number
            elif n not in pairs:
                local[number] = n
        if origins.setdefault(key, (n, kind)) != (n, kind):
            raise ValueError("实测圆孔同一源刀号存在多种原径或镀别。")
        counts[key] += 1
        actual[n, kind] += 1
        if tail:
            tails[n] += 1
        if n in pairs:
            ordinary, last = pairs[n]
            (last if tail else ordinary).add(number)
    if text:
        # 文字记录不带刀号。只允许一个非镀刀号，实际点数和位置由 verify_drl 用同批字库展开。
        key = 40000, "non_plated"
        actual[key] = required[key]
        if numbers is not None:
            keys = [number for number, row in numbers.items() if row[:2] == key]
            if len(keys) != 1 or keys[0] in origins:
                raise ValueError("实测圆孔钻字缺少唯一的 400 µm 非镀源刀号。")
            origins[keys[0]], counts[keys[0]] = key, required[key]
    if actual != required or tails != Counter(n for n, kind in required if kind == "plated"):
        raise ValueError("实测圆孔双单位图元与汇总 TOOL 的原径、镀别、次数或标记尾孔不符。")
    if eight and numbers is None:
        check_source_tails(source_tails, local, unit=100)
        # 未分号的是尾孔，已分号的普通孔仍须核对跨 Step 的复用关系。
        local.update((v, k) for k, v in source_tails.items() if v != "0")
        for raw, (ordinary, _) in pairs.items():
            if any(number in local and (raw, local[number]) not in ((15012, 201000), (19990, 15012))
                   for number in ordinary):
                raise ValueError("实测圆孔的局部刀号复用未经核实。")
    for ordinary, last in pairs.values():
        if len(ordinary) != 1 or len(last) != 1 or not ordinary.isdisjoint(last):
            raise ValueError("实测圆孔须分别有唯一的普通孔源刀号和独立尾孔源刀号。")
    if numbers is not None and {k: (*v, counts[k]) for k, v in origins.items()} != numbers:
        raise ValueError("双单位图元与原编号 TOOL 的逐号原径、镀别或加工数不符。")
    ordinary, last = pairs[target]
    return ordinary.pop(), last.pop()


def _nc_table(table, groups, target):
    ranks = {size: str(i) for i, size in enumerate(ordered_sizes(groups), 1)}
    expected = {(nc, kind): str(hits) for nc, kind, hits, _, _ in groups}
    fields = ("TOOL", "SIZE", "HITS", "SHAPE", "STEP", "TYPE", "FINISH_SIZE")
    for tool, raw, hits, shape, step, kind, finish in _table_rows(table, fields=fields):
        n = hundredths(raw)
        text = target == 15012 and n == 40000 and kind == "Nplate"
        unset = n == 40000 or (len(groups) == 8 and n in (15011, 19990))
        if (tool != ranks.get(n) or step != ".overlay" or shape != ("text" if text else "hole")
                or finish != ("-1" if unset else raw) or expected.pop((n, kind), None) != hits):
            raise ValueError("实测圆孔 NC 刀号、原径、成品径、孔型、镀别或加工数不符。")
    if expected:
        raise ValueError("实测圆孔 NC 刀组不完整。")


def measured_table_digest(groups: Source) -> str:
    """从已核的五列凭据独立还原实测配刀表。相同的五份回执本身不足以证明内容。"""
    ranks = {n: i for i, n in enumerate(ordered_sizes(groups), 1)}
    result = []
    # 原行按 NC 实径升序，同径先镀后非镀。第 13、14 列才是双优先刀排序。
    for i, row in enumerate(sorted(groups, key=lambda r: (r[0], r[1] == "Nplate")), 1):
        n = row[0]
        size, rank = Decimal(n) / 100, ranks[n]
        result.append(f"{i} {size} n regular 300 85 machine 1 sep 500 {i} {size} {rank} {rank} 400 \r\n")
    return sha256("".join(result).encode("ascii")).hexdigest()


def measure(source, features, inch_features, layer, numbered_tools=None, *, preflight=False, table=None):
    """预检无权生成配刀凭据。正式配刀及复核均需清孔后同批双单位原编号表和图元。"""
    if not needs_measured(source):
        return None
    if (layer != ("f01" if preflight else "f01_") or not features or not inch_features
            or (preflight and (numbered_tools is not None or table is not None))):
        raw = next(row[0] for row in _source_rows(source) if row[0] in _TARGETS)
        raise ValueError(f"实际钻径 {raw} µm 为未验证的小数刀径，需同批 F01 双单位图元及正确的取证阶段。")
    rows, groups = _summary(source, preflight)
    numbers = None if preflight else _numbers(numbered_tools, rows)
    target, hits = next((n, count) for _, _, count, _, n in groups if n in MEASURED_PAIRS)
    ordinary, tail = _features(features, inch_features, layer, target, groups, numbers)
    if table is not None:
        _nc_table(table, groups, target)
    mil, nc = MEASURED_PAIRS[target]
    return Measured(() if preflight else groups, Decimal(target) / 100, Decimal(nc) / 100, mil, ordinary, tail, hits)
