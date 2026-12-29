"""解析和核对独立机台所需的 Genesis 静态 NC 数组，不执行输入脚本。"""

from __future__ import annotations

import re

_ARRAY = re.compile(r"set\s+(nc[A-Z][A-Z0-9_]*)\s*=\s*\((.*)\)")
_LITERAL = re.compile(r"""(?:'([a-zA-Z0-9_.:+~/@,-]*)'|"([a-zA-Z0-9_.:+~/@,-]*)"|([a-zA-Z0-9_.:+~/@,-]+))(?=\s|$)""")


def parse_fields(raw: bytes) -> dict[str, tuple[str, ...]]:
    text = raw.decode("ascii").replace("\r\n", "\n")
    if re.search(r"[^\t\n -~]", text) or not text.strip():
        raise ValueError("空 NC 脚本或非法控制符")
    parts, result = [], {}
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            if parts:
                raise ValueError(f"第 {number} 行续行中断")
            continue
        if line.endswith("\\"):
            parts.append(line[:-1])
            continue
        item = _ARRAY.fullmatch(" ".join((*parts, line)).strip())
        parts.clear()
        if not item or item[1] in result:
            raise ValueError(f"第 {number} 行须为唯一的 NC 字段赋值")
        values = []
        for word in item[2].split():
            match = _LITERAL.fullmatch(word)
            if not match:
                raise ValueError(f"第 {number} 行含未知 NC 字面量")
            values.append(match[match.lastindex])
        if not values:
            raise ValueError(f"第 {number} 行缺少数组元素")
        result[item[1]] = tuple(values)
    if parts or not result:
        raise ValueError("缺少 NC 数组或末行不完整")
    return result


def check_via_source(source) -> None:
    """200 的两种镀别共用原径，各自保留独立的计数和尾孔凭据。"""
    keys = {(n, "Plate") for n in (200, 201, 400, 1000, 2000, 2010)} | {(200, "Via"), (400, "Nplate")}
    for size, kind, hits in source:
        if (type(size) is not int or type(hits) is not int or hits <= 0 or (size, kind) not in keys
                or (kind == "Plate" and size in (200, 400) and hits != 1)):
            raise ValueError("Via 源 TOOL 原径、镀别、次数或独立尾孔不符")
        keys.remove((size, kind))
    if keys:
        raise ValueError("Via 源 TOOL 八组凭据不完整")


def split_order(source) -> list[int]:
    """原径以百分之一微米表示。250 与 250.09 不能按相同的三位声明合刀。"""
    order = [201000, 15000, 25000, 25009, 40000, 100000, 200000]
    keys = {(n, "Plate") for n in order} | {(40000, "Nplate")}
    for size, kind, hits, shape in source:
        if (type(size) is not int or type(hits) is not int or hits <= 0 or shape != "hole"
                or (size, kind) not in keys or (size == 40000 and kind == "Plate" and hits != 1)):
            raise ValueError("250.09 分刀的源 TOOL、镀别、孔型或独立尾孔不符")
        keys.remove((size, kind))
    if keys:
        raise ValueError("250.09 分刀缺少独立的源 TOOL 刀组")
    return order


def check_group_table(data, *, via: bool) -> None:
    """只核实特定八组的原行。各行数量还须与本批 TOOL 按组比对。"""
    if via:
        sizes = ("200", "200", "201", "400", "400", "1000", "2000", "2010")
        plating = ("Plate", "Via", "Plate", "Plate")
        finish = ("-1", "-1", "201")
    else:
        sizes = ("150", "250", "250.09", "400", "400", "1000", "2000", "2010")
        plating = ("Plate",) * 4
        finish = sizes[:3]
    if (data["ncSIZE"] != sizes or data["ncTYPE"] != (*plating, "Nplate", "Plate", "Plate", "Plate")
            or data["ncFINISH_SIZE"] != (*finish, "-1", "0", *sizes[-3:])
            or data["ncSHAPE"] != ("hole",) * 4 + ("text",) + ("hole",) * 3
            or data["ncSLOTLEN"] != ("0",) * 4 + ("0.45" if via else "0.48",) + ("0",) * 3):
        raise ValueError("原行刀径、镀别、成品径、孔型或钻字参数与已核实的八组配刀不符")


def grid_candidates(raw: str) -> tuple[int, ...]:
    """10,160,000 tick/in 与七位英寸末位的比例为 127/125。"""
    if not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,7})?", raw):
        raise ValueError("拼版偏移精度未验证")
    whole, _, frac = raw.partition(".")
    value = int(whole + frac.ljust(7, "0")) * 127
    low = value // 125
    return tuple(n for n in (low, low + 1) if 2 * abs(n * 125 - value) <= 127)


def check_vertical_sets(data, *, via: bool) -> None:
    """英寸末位可能对应两个内部格点。要求三个子板合起来只有一种等距排列。"""
    dx = data["ncSR_DX"][:-1]
    if (data["ncSR_NAME"] != ("set", "set", "set", "pnl") or len(set(dx)) != 1
            or any(data[k] != ("0",) * 4 for k in ("ncSR_ANGLE", "ncSR_MIRROR"))):
        raise ValueError("八组配刀仅核实同向、无镜像的纵向三拼")
    x = grid_candidates(dx[0])
    a, b, c = map(grid_candidates, data["ncSR_DY"][:-1])
    if (len(x) != 1 or (x[0] > 0) != via
            or sum(0 < u < v < w and v - u == w - v for u in a for v in b for w in c) != 1):
        raise ValueError("纵向三拼偏移或等距排列不能唯一确认")
