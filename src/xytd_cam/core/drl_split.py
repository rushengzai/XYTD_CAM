"""独立机台单 2010 优先刀表。250 与 250.09 µm 必须按原号分刀，即使声明相同。"""

from __future__ import annotations

from collections import Counter
import re

from .drl_machine import Source, hundredths
from .drl_numbered import _COLUMNS
from .drl_registration import _axis_ticks, _lines
from .drl_text import _xytd_layout
from .drl_types import TOOL_TYPE_TO_NC
from .drl_verify_tools import _columns, _table_rows


# 实际 NC 顺序。不得由三位毫米刀径还原原径、合刀或推导相邻规格。
_MILS = {"2010": "79.134", "150": "5.906", "250": "9.843", "250.09": "9.846",
         "400": "15.748", "1000": "39.37", "2000": "78.74"}
_FROM_MILS = {v: k for k, v in _MILS.items()}
_TEXT = ("400", "Nplate")
_KEYS = {(s, "Plate") for s in _MILS} | {_TEXT}
_NUMBER = re.compile("[1-9][0-9]{0,8}")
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
        if (key not in _KEYS or data["finish_size"][i] != ("0" if zero else raw)
                or data["type2"][i] != "standard" or data["shape"][i] != "hole"
                or data["bit"][i] or data["user_des"][i] or data["slot_len"][i] != "0"
                or data["min_tol"][i] != "0" or data["max_tol"][i] != "0"
                or not re.fullmatch("[1-9][0-9]{0,9}", count)
                or (not _NUMBER.fullmatch(number) if numbered else bool(number))):
            raise ValueError("分刀 TOOL 原径、成品径、刀号、计数或标准零公差圆孔条件不符。")
        yield number, key, int(count)


def _numbers(numbered, required):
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


def _features(metric, imperial, layer, required, numbers):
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
                    or a[4] != "P" or not _NUMBER.fullmatch(a[5]) or a[6] != "0" or a[7] not in ("N", "N" + _TAIL)):
                raise ValueError("分刀双单位图元类型、属性、方向或刀号未经验证。")
            size, number = a[3].removeprefix("r"), a[5]
            if not a[3].startswith("r") or size not in _MILS or b[3] != "r" + _MILS[size]:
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
    if not text or tails != Counter(_MILS.keys()) or actual != plated:
        raise ValueError("分刀图元、独立尾孔或钻字与汇总 TOOL 不符。")
    if numbers is not None:
        # 字符本身没有刀号。其点数和位置仍由字体展开、NC 表和成品逐孔核验。
        numbered_pads = {n: row for n, row in numbers.items() if row[0] != _TEXT}
        if {n: ((size, "Plate"), counts[n]) for n, size in origins.items()} != numbered_pads:
            raise ValueError("分刀逐号图元与原编号 TOOL 不符。")


def _nc_table(table, required):
    ranks = {s: str(i) for i, s in enumerate(_MILS, 1)}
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
    if (required.keys() != _KEYS or required["400", "Plate"] != 1
            or any(required[s, "Plate"] < 2 for s in _MILS if s != "400")):
        raise ValueError("分刀需八组完整刀具，400 镀孔只允许一个尾孔，其他镀孔须含普通孔和尾孔。")
    numbers = None if preflight else _numbers(numbered_tools, required)
    _features(features, inch_features, layer, required, numbers)
    if table is not None:
        _nc_table(table, required)
    return () if preflight else tuple((hundredths(size), kind, hits, "hole") for (size, kind), hits in required.items())
