"""同次展平层的原刀号、图元和汇总行相互核对。仅用于已实导的 LT 普通圆孔换算。"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
import re

from .drl_numbers import _check_mm_mil, _decimal, _um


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
