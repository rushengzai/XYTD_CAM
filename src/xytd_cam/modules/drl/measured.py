"""原刀号核对及独立机台实测圆孔、分刀、Via 刀组取证。"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from itertools import zip_longest

from .basics import TOOL_TYPE_TO_NC, _check_mm_mil, _decimal, _um, _xytd_layout, paired_text_origins
from .drl_machine import MEASURED_PAIRS, Source, hundredths, ordered_sizes
from .registration import _axis_ticks, _lines
from .verify_tools import _columns, _numbered_rows, _source_rows, _table_rows


# 同次展平层的原刀号、图元和汇总行相互核对。仅用于已实导的 LT 普通圆孔换算。
_KINDS = {"plated": "Plate", "non_plated": "Nplate", "via": "Via"}
_TEXT_ATTRS = {".canned_text,.drill=non_plated", ".canned_text,.nomenclature,.drill=non_plated"}
_ATTR_TYPES = {
    "": "plated", ".drill_first_last=last": "plated",
    **{f".drill={kind}": kind for kind in _KINDS},
}
_COLUMNS = {"num", "count", "shape", "type", "type2", "min_tol", "max_tol",
            "drill_size", "bit", "slot_len", "user_des"}


def _tool_totals(rows):
    totals = Counter()
    for row in rows:
        totals[row[:4] + row[5:]] += row[4]
    return totals


def _check_numbered_rows(metric, imperial, rows):
    if metric.keys() != imperial.keys() or any(metric[n][1:] != imperial[n][1:] for n in metric):
        raise ValueError("双单位原编号 TOOL 的刀号、孔型、镀别或加工数不一致。")
    if _tool_totals(metric.values()) != _tool_totals(rows):
        raise ValueError("未汇总 TOOL 与展平汇总 TOOL 的钻径、镀别或加工数不符。")


def _numbered_features(metric, imperial, features):
    actual = Counter()
    mm, inch = (text.splitlines()[1:] for text in features)
    if len(mm) != len(inch):
        raise ValueError("双单位图元行数不符。")
    for index, (line, other) in enumerate(zip(mm, inch, strict=True), 2):
        if not line.strip() and not other.strip():
            continue
        body, _, attrs = line.partition(";")
        parts, units = body.split(), other.partition(";")[0].split()
        if len(parts) != 8 or len(units) != 8 or parts[0] not in ("#P", "#L") or parts[0] != units[0]:
            raise ValueError(f"第 {index} 行存在无法按源刀号核实的图元。")
        i, shape = (3, "hole") if parts[0] == "#P" else (5, "slot")
        n = parts[i + 2]
        if n not in metric or units[i + 2] != n:
            raise ValueError(f"第 {index} 行源刀号与双单位 TOOL 不符。")
        row = metric[n]
        text_pad = shape == "hole" and attrs in _TEXT_ATTRS and parts[4] == units[4] == "P"
        kind = "non_plated" if text_pad else _ATTR_TYPES.get(attrs)
        if (attrs != other.partition(";")[2] or kind != row[2]
                or row[1] != shape or row[3] != "standard" or row[5:] != (0, 0)
                or parts[i] != f"r{row[0]}" or units[i] != f"r{imperial[n][0]}"):
            raise ValueError(f"第 {index} 行源刀号 {n} 与双单位 TOOL 的孔型、镀别、公差或钻径不符。")
        actual[n] += 1
    for n, row in metric.items():
        if actual[n] != row[4]:
            raise ValueError(f"源刀号 {n} 的图元 {actual[n]} 次，原编号 TOOL {row[4]} 次，次数不一致。")


_PAD = re.compile(r"(#P \S+ \S+ r(\S+) P )([1-9][0-9]{0,9})( [0-9]+ [NY];(.+))")


def check_converted_numbers(prior, fresh, converted):
    """新生成的点阵孔可由 0 分配正号，随后仍须由同批机台核验器逐号验证。"""
    pending = Counter(re.sub(r" P [0-9]+ ", " P 0 ", row, count=1) for row in converted)
    assigned = set()
    for mm, inch, new_mm, new_inch in zip(*(s.splitlines() for s in (*prior, *fresh)), strict=True):
        if (mm, inch) == (new_mm, new_inch):
            continue
        a, b = map(_PAD.fullmatch, (new_mm, new_inch))
        if (not pending[mm] or not a or not b or a[2] != "400" or b[2] != "15.748"
                or a.groups()[2:] != b.groups()[2:] or a[5] not in _TEXT_ATTRS
                or mm != a[1] + "0" + a[4] or inch != b[1] + "0" + b[4]):
            raise ValueError("实测圆孔在配刀前发生图元变更或拆号，拒绝绑定。")
        pending[mm] -= 1
        assigned.add(a[3])
    if len(assigned) != 1:
        raise ValueError("新转钻字非镀孔未分配唯一刀号。")


def check_split_numbers(initial, prior, fresh, rows, metric, imperial):
    """实测钻字改径后，TOOL 查询才使普通孔的源号更新。仅认同层两次回显证明的拆号。"""
    _check_numbered_rows(metric, imperial, rows)
    _numbered_features(metric, imperial, fresh)
    columns = [s.splitlines() for s in (initial, *prior, *fresh)]
    if len({len(c) for c in columns}) != 1:
        raise ValueError("钻字规范前后或 TOOL 回读后图元行数不符。")
    split, text, ordinary, occupied = {}, {}, {}, set()
    for line, (original, mm, inch, new_mm, new_inch) in enumerate(zip(*columns, strict=True), 1):
        body = mm.partition(";")[0].split()
        if len(body) == 8 and body[0] in ("#P", "#L"):
            occupied.add(body[5 if body[0] == "#P" else 7])
        if (mm, inch) == (new_mm, new_inch):
            if original != mm:
                old, pad, mil = map(_PAD.fullmatch, (original, mm, inch))
                if (not old or not pad or not mil or pad[2] != "400" or mil[2] != "15.748"
                        or pad[5] not in _TEXT_ATTRS or original != mm.replace(" r400 P ", f" r{old[2]} P ", 1)):
                    raise ValueError(f"第 {line} 行钻字规范前后有未核实的变化。")
                raw = _decimal(old[2], "钻字原径")
                if raw <= 0 or raw == 400 or text.setdefault(pad[3], raw) != raw:
                    raise ValueError(f"第 {line} 行钻字原径无效或同号多径。")
            continue
        a, b, c, d = map(_PAD.fullmatch, (mm, inch, new_mm, new_inch))
        if (not all((a, b, c, d)) or original != mm
                or a[5] != ".drill=non_plated" or a[3] != b[3] or c[3] != d[3]
                or a[1] != c[1] or a[4] != c[4] or b[1] != d[1] or b[4] != d[4]
                or split.setdefault(a[3], c[3]) != c[3]):
            raise ValueError(f"第 {line} 行 TOOL 回读前后并非仅普通非镀圆孔源刀号更新。")
        raw = _decimal(a[2], "普通孔原径")
        _check_mm_mil(a[2], b[2], raw, "普通孔原径", f"第 {line} 行普通孔双单位原径不符。")
        if ordinary.setdefault(a[3], raw) != raw:
            raise ValueError(f"第 {line} 行普通孔同号多径。")
    if (not split or not ordinary.items() <= text.items() or occupied.intersection(split.values())
            or len(set(split.values())) != len(split)):
        raise ValueError("双单位回读未证实钻字与普通孔同号拆分，或更新后号已被占用。")
    return split


def _check_tool_columns(columns, group, raw):
    """仅认可实测的标准刀，额外描述、钻针或槽长不能被汇总隐去。"""
    for i, table in enumerate(columns):
        # 成品径不是配刀依据，缺列也不影响原径核验。
        if table.keys() - {"finish_size"} != _COLUMNS:
            raise ValueError("圆孔的 TOOL 字段不完整或含未核实列。")
        for k, n in enumerate(table["num"]):
            if i == 0:
                if _decimal(table["drill_size"][k], "汇总 TOOL 原径") != raw:
                    continue
                if n:
                    raise ValueError("展平汇总 TOOL 存在未汇总的源刀号。")
            elif n not in group:
                continue
            if table["bit"][k] or table["user_des"][k] or _decimal(table["slot_len"][k], "槽长") != 0:
                raise ValueError("原刀的钻针、备注或槽长未经确认，请核对分刀依据。")


def numbered_holes(raw, mil: Decimal, hits, rows, metric, imperial, features, columns, *, single_plated=False):
    """先逐编号计算，再以孔型和镀别汇总。返回每个原编号自己的次数，禁止从成品猜刀。"""
    _check_numbered_rows(metric, imperial, rows)
    group = {n: r for n, r in metric.items() if _um(r[0]) == _um(raw)}
    if not group or group.keys() != {n for n, r in imperial.items() if r[0] == mil}:
        raise ValueError("双单位原号表中相同声明值的刀号不唯一对应。")
    if single_plated and (len(group) != 1 or hits.keys() != {"Plate"}):
        raise ValueError(f"{raw} µm 仅核实单一源刀号、单一 NC 镀圆刀的换算。")
    declared = [r for r in rows if _um(r[0]) == _um(raw)]
    if len(declared) != len(hits) or len({r[2] for r in declared}) != len(declared):
        raise ValueError("汇总 TOOL 与 NC 无法按镀别逐行唯一对应。")
    totals = Counter()
    result = {}
    for n, row in group.items():
        kind = row[2]
        if (kind not in _KINDS or row != (raw, "hole", kind, "standard", row[4], 0, 0)
                or imperial[n] != (mil, *row[1:])):
            raise ValueError(f"源刀号 {n} 的原径、孔型、镀别、标准刀或公差不符。")
        totals[_KINDS[kind]] += row[4]
        result[kind, n] = row[4]
    if totals != hits:
        raise ValueError("原编号 TOOL 按镀别汇总的次数与 NC 分行不符。")
    if single_plated or len(group) != len(hits) or "Via" in hits:
        _check_tool_columns(columns, group, raw)
    _numbered_features(metric, imperial, features)
    return result


# 独立机台的两组实测圆孔。分别核对显示原径、英制符号和 NC 实径，不使用近似容差。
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


# 独立机台单 2010 优先刀表。250 与 250.09 µm 必须按原号分刀，即使声明相同。
# 实际 NC 顺序。不得由三位毫米刀径还原原径、合刀或推导相邻规格。
_SPLIT_MILS = {"2010": "79.134", "150": "5.906", "250": "9.843", "250.09": "9.846",
         "400": "15.748", "1000": "39.37", "2000": "78.74"}
_FROM_MILS = {v: k for k, v in _SPLIT_MILS.items()}
_TEXT = ("400", "Nplate")
_SPLIT_KEYS = {(s, "Plate") for s in _SPLIT_MILS} | {_TEXT}
_SPLIT_NUMBER = re.compile("[1-9][0-9]{0,8}")
_TAIL = ";.drill_first_last=last"


def needs_split(source: str) -> bool:
    """仅决定是否需补取原编号和双单位证据，绝不据此认定可分刀。"""
    if not source or "250.09" not in source:
        return False
    try:
        return "250.09" in _columns(source, "gTOOL", ("drill_size",))["drill_size"]
    except ValueError:
        return False


def _tools(source, *, numbered=False, inch=False, preflight=False):
    data = _columns(source, "gTOOL", ("num",))
    if data.keys() != _COLUMNS | {"finish_size"}:
        raise ValueError("分刀 TOOL 字段缺失或有未知列。")
    for i, number in enumerate(data["num"]):
        raw = data["drill_size"][i]
        size = _FROM_MILS.get(raw) if inch else raw
        key = size, TOOL_TYPE_TO_NC.get(data["type"][i])
        count = data["count"][i]
        # 清孔前 break_sr 中 150、250 成品径为 0，展平后必须回显各自原径。
        zero = size == "400" or (preflight and size in ("150", "250"))
        if (key not in _SPLIT_KEYS or data["finish_size"][i] != ("0" if zero else raw)
                or data["type2"][i] != "standard" or data["shape"][i] != "hole"
                or data["bit"][i] or data["user_des"][i] or data["slot_len"][i] != "0"
                or data["min_tol"][i] != "0" or data["max_tol"][i] != "0"
                or not re.fullmatch("[1-9][0-9]{0,9}", count)
                or (not _SPLIT_NUMBER.fullmatch(number) if numbered else bool(number))):
            raise ValueError("分刀 TOOL 原径、成品径、刀号、计数或标准零公差圆孔条件不符。")
        yield number, key, int(count)


def _split_numbers(numbered, required):
    if not isinstance(numbered, tuple) or len(numbered) != 2 or not all(isinstance(s, str) and s for s in numbered):
        raise ValueError("分刀缺少双单位原编号 TOOL。")
    pair = []
    for inch, source in enumerate(numbered):
        by_number, totals = {}, Counter()
        for number, key, hits in _tools(source, numbered=True, inch=inch):
            if number in by_number or (key[0] not in ("1000", "2000") and key in totals):
                raise ValueError("分刀原编号重复或同一原径存在未验证的拆号。")
            by_number[number] = key, hits
            totals[key] += hits
        if totals != required:
            raise ValueError("分刀原编号与汇总 TOOL 钻径、镀别或孔数不符。")
        pair.append(by_number)
    if pair[0] != pair[1]:
        raise ValueError("分刀双单位原编号 TOOL 不一致。")
    return pair[0]


def _split_features(metric, imperial, layer, required, numbers):
    actual, counts, tails = Counter(), Counter(), Counter()
    origins, unique = {}, {}
    text = False
    for mm, inch in zip(_lines(metric, layer), _lines(imperial, layer), strict=True):
        if not mm.strip() and not inch.strip():
            continue
        a, b = mm.split(), inch.split()
        if a[:1] == ["#T"]:
            if text or _xytd_layout(mm, inch=False) != "spaced" or _xytd_layout(inch, inch=True) != "spaced":
                raise ValueError("分刀仅核实过一个双单位间隔钻字模板。")
            text = True
        else:
            if (len(a) != 8 or len(b) != 8 or a[0] != "#P" or b[0] != "#P" or a[4:] != b[4:]
                    or a[4] != "P" or not _SPLIT_NUMBER.fullmatch(a[5]) or a[6] != "0" or a[7] not in ("N", "N" + _TAIL)):
                raise ValueError("分刀双单位图元类型、属性、方向或刀号未经验证。")
            size, number = a[3].removeprefix("r"), a[5]
            if not a[3].startswith("r") or size not in _SPLIT_MILS or b[3] != "r" + _SPLIT_MILS[size]:
                raise ValueError("分刀双单位圆孔原径不配套。")
            if a[7] != "N":
                tails[size] += 1
            actual[size, "Plate"] += 1
            counts[number] += 1
            if size not in ("1000", "2000") and unique.setdefault(size, number) != number:
                raise ValueError("同一原径的普通孔与尾孔须使用同一原刀号。")
            prior = origins.setdefault(number, size)
            # 展平前子 Step 的 2000 与 2010 可能复用局部编号，展平后不允许。
            if prior != size and (numbers is not None or {prior, size} != {"2000", "2010"}):
                raise ValueError("分刀原编号混用不同原径。")
        for axis in (1, 2):
            _axis_ticks(a[axis], b[axis])
    plated = {k: v for k, v in required.items() if k != _TEXT}
    if not text or tails != Counter(_SPLIT_MILS.keys()) or actual != plated:
        raise ValueError("分刀图元、独立尾孔或钻字与汇总 TOOL 不符。")
    if numbers is not None:
        # 字符本身没有刀号。其点数和位置仍由字体展开、NC 表和成品逐孔核验。
        numbered_pads = {n: row for n, row in numbers.items() if row[0] != _TEXT}
        if {n: ((size, "Plate"), counts[n]) for n, size in origins.items()} != numbered_pads:
            raise ValueError("分刀逐号图元与原编号 TOOL 不符。")


def _split_nc_table(table, required):
    ranks = {s: str(i) for i, s in enumerate(_SPLIT_MILS, 1)}
    expected = required.copy()
    fields = ("TOOL", "SIZE", "HITS", "SHAPE", "STEP", "TYPE", "FINISH_SIZE")
    for tool, size, hits, shape, step, kind, finish in _table_rows(table, fields=fields):
        if (tool != ranks.get(size) or step != ".overlay" or shape != ("text" if kind == "Nplate" else "hole")
                or finish != ("-1" if size == "400" else size)
                or (size, kind) not in expected or str(expected.pop((size, kind))) != hits):
            raise ValueError("分刀 NC 刀号、原径、成品径、孔型、镀别或加工数不一致。")
    if expected:
        raise ValueError("分刀 NC 刀组缺失。")


def split_groups(source, features, inch_features, layer, numbered_tools=None, *, preflight=False, table=None) -> Source:
    """预检不签发配刀凭据。展平后逐号核对，独立保留 T03 与 T04 的百分之一微米原径。"""
    if not needs_split(source):
        return ()
    if (layer != ("f01" if preflight else "f01_") or not features or not inch_features
            or (preflight and (numbered_tools is not None or table is not None))):
        raise ValueError("分刀图层、双单位图元或取证阶段不符。")
    required = {}
    for _, key, hits in _tools(source, preflight=preflight):
        if key in required:
            raise ValueError("分刀汇总 TOOL 分组重复。")
        required[key] = hits
    if (required.keys() != _SPLIT_KEYS or required["400", "Plate"] != 1
            or any(required[s, "Plate"] < 2 for s in _SPLIT_MILS if s != "400")):
        raise ValueError("分刀需八组完整刀具，400 镀孔只允许一个尾孔，其他镀孔须含普通孔和尾孔。")
    numbers = None if preflight else _split_numbers(numbered_tools, required)
    _split_features(features, inch_features, layer, required, numbers)
    if table is not None:
        _split_nc_table(table, required)
    return () if preflight else tuple((hundredths(size), kind, hits, "hole") for (size, kind), hits in required.items())


# 独立机台同径 Via 与镀孔的逐号取证。仅支持实测的八个标准圆孔刀组。
_VIA_MILS = {201: "7.913", 2010: "79.134", 200: "7.874", 400: "15.748", 1000: "39.37", 2000: "78.74"}
_VIA_METRIC = {str(n): n for n in _VIA_MILS}
_IMPERIAL = {mil: n for n, mil in _VIA_MILS.items()}
_VIA_KEYS = {(n, "Plate") for n in _VIA_MILS} | {(200, "Via"), (400, "Nplate")}
_VIA_LAST = ".drill_first_last=last"
_VIA = ".geometry=VIA_RoundD449.9991H199.9996C550.0014,.drill=via"
_VIA_NUMBER = re.compile("[1-9][0-9]{0,8}")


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
        size = (_IMPERIAL if inch else _VIA_METRIC).get(raw)
        kind = TOOL_TYPE_TO_NC.get(data["type"][i])
        count = data["count"][i]
        if ((size, kind) not in _VIA_KEYS or data["shape"][i] != "hole" or data["type2"][i] != "standard"
                or data["bit"][i] or data["user_des"][i] or data["slot_len"][i] != "0"
                or data["min_tol"][i] != "0" or data["max_tol"][i] != "0"
                or not re.fullmatch("[1-9][0-9]{0,9}", count)
                or (not _VIA_NUMBER.fullmatch(number) if numbered else bool(number))):
            raise ValueError("Via 仅支持已核实的 standard 零公差圆孔刀组和原编号。")
        if data["finish_size"][i] != ("0" if size in (200, 400) else raw):
            raise ValueError("Via TOOL 成品径不符。")
        yield number, size, kind, int(count)


def _via_summary(source):
    result = {}
    for _, size, kind, hits in _tool_rows(source):
        if (size, kind) in result:
            raise ValueError("Via 汇总 TOOL 刀组重复。")
        result[size, kind] = hits
    if result.keys() != _VIA_KEYS or any(result[n, "Plate"] != 1 for n in (200, 400)):
        raise ValueError("Via 须配齐八个刀组，200 和 400 µm 镀孔均只允许一个尾孔。")
    return result


def _via_numbers(numbered, required):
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


def _via_pad(mm, inch, preflight):
    body, sep, attrs = mm.partition(";")
    other, sep_in, attrs_in = inch.partition(";")
    a, b = body.split(), other.split()
    if (len(a) != 8 or len(b) != 8 or a[0] != "#P" or b[0] != "#P" or a[4:] != b[4:]
            or a[4] != "P" or a[7] != "N"
            or (sep, attrs) != (sep_in, attrs_in) or (sep and not attrs) or not a[3].startswith("r")):
        raise ValueError("Via 双单位图元的孔型、属性、方向或刀号不一致。")
    size = _VIA_METRIC.get(a[3][1:])
    if not size or b[3] != "r" + _VIA_MILS[size]:
        raise ValueError("Via 双单位图元符号不配套。")
    if attrs == _VIA and size == 200 and a[6] in ("90", "270"):
        kind = "Via"
    elif attrs in ("", _VIA_LAST) and (a[6] == "0" or (size == 2000 and a[6] == "180" and not attrs)):
        kind = "Plate"
    else:
        raise ValueError("Via 图元的孔径、方向或属性未经核实。")
    # 源层未分号只能整组出现。展平后每个尾孔都必须能追溯到正整数刀号。
    if not _VIA_NUMBER.fullmatch(a[5]) and not (preflight and attrs == _VIA_LAST and a[5] == "0"):
        raise ValueError("Via 源层尾孔或展平图元刀号无效。")
    for axis in (1, 2):
        _axis_ticks(a[axis], b[axis])
    return size, kind, a[5], attrs == _VIA_LAST, a[6]


def _via_features(features, inch_features, layer, required, numbers):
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
        size, kind, number, tail, angle = _via_pad(mm, inch, preflight)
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
    if not text or tails != Counter(_VIA_MILS.keys()) or len(via) != 1 or via_angles["90"] != via_angles["270"]:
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


def _via_nc_table(table, required):
    ranks = {size: str(i) for i, size in enumerate(_VIA_MILS, 1)}
    expected = required.copy()
    fields = ("TOOL", "SIZE", "HITS", "SHAPE", "STEP", "TYPE", "FINISH_SIZE")
    for tool, raw, hits, shape, step, kind, finish in _table_rows(table, fields=fields):
        size = _VIA_METRIC.get(raw)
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
    required = _via_summary(source)
    numbers = None if preflight else _via_numbers(numbered_tools, required)
    _via_features(features, inch_features, layer, required, numbers)
    if table is not None:
        _via_nc_table(table, required)
    return () if preflight else tuple((n, kind, hits) for (n, kind), hits in required.items())
