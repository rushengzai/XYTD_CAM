"""xytd_excellon 常规双面板 Hook 的纯计算部分。

输入为 Genesis 展平后的静态数组。这里不读取工单或路径，注册、工单版本、
分块归属与源图、NC 刀表和成品的逐孔核验由调用端负责。
"""

from __future__ import annotations

import re
from typing import Mapping, Tuple

if __package__:
    from . import drl_machine_input as inputs
else:
    import drl_machine_input as inputs


MACHINE = "xytd_excellon"
Fields = Mapping[str, Tuple[str, ...]]
Source = (tuple[tuple[int, str, int], ...] | tuple[tuple[int, str, int, str], ...]
          | tuple[tuple[int, str, int, str, int], ...])
# TOOL 百分之一微米 → (英制 mil 回显，NC 百分之一微米)。只接受逐项实测配对。
MEASURED_PAIRS = {50013: ("19.69", 50012), 15012: ("5.91", 15011)}

_COMMON = {"ncMACHINE": MACHINE, "ncLAYER": "f01_"}
_TABLE = {"ncTOUCH_COPPER": "no", "ncFLAG": "0", "ncPLUS_TOL": "0",
          "ncMINUS_TOL": "0", "ncDESIGNATOR": ".emp"}
_FORMAT = {"ncNUM_STAGES": "1", "ncNUM_SPLITS": "1", "ncSTAGE": "1", "ncSPLIT": "1",
           "ncFORMAT": "Excellon2", "ncZEROES": "trailing", "ncINCREMENTAL": "no",
           "ncREPETITIONS": "sr", "ncUNITS": "mm", "ncTOOL_UNITS": "mm", "ncNF": "3.3"}
_TOOLS = {"ncTOOL_MAX_HITS": "500", "ncTOOL_SPEED": "300", "ncTOOL_FEED": "84",
          "ncTOOL_NIBBLE": "no"}
_SR = {"ncSR_FULL": "0", "ncSR_FLIP": "0"}
_STEPS = ("ncSR_NAME", "ncSERIAL", "ncSR_DX", "ncSR_DY", "ncSR_ANGLE", "ncSR_MIRROR")
_SPECIAL = (201, 2010)
_LETTER_LENGTHS = ("0.44", "0.45", "0.46", "0.47", "0.49", "0.5", "0.51")
_SLOTS = {650: ("-1",), 1000: ("1000",), 1002: ("1000", "1002"), 1300: ("1300",)}


def _fields(data: Fields, scalars: Mapping[str, str], *columns: str) -> None:
    if not isinstance(data, Mapping) or set(data) != {*_COMMON, "ncSET", *scalars, *columns}:
        raise ValueError("Hook 字段缺失或含未验证字段")
    for name, values in data.items():
        if not isinstance(values, tuple) or not values or not all(isinstance(v, str) for v in values):
            raise ValueError(f"{name} 须为非空静态字符串数组")
    for name, value in {**_COMMON, **scalars}.items():
        if data[name] != (value,):
            raise ValueError(f"{name} 与独立机台要求不符")
    allowed = (("f01_",), ("f01_+1",)) if "ncTHICKNESS" in scalars else (("f01_",),)
    if data["ncSET"] not in allowed:
        raise ValueError("ncSET 与展平层不符")


def _rows(data: Fields, fixed: Mapping[str, str], columns: Tuple[str, ...]) -> None:
    count = len(data[columns[0]])
    for name in columns:
        if len(data[name]) != count:
            raise ValueError(f"{name} 行数不符")
    for name, value in fixed.items():
        if data[name] != (value,) * count:
            raise ValueError(f"{name} 不符合已验工艺")


def _positive(value: str, name: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,8}", value):
        raise ValueError(f"{name} 须为无前导零的正整数，收到 {value[:32]!r}")
    return int(value)


def hundredths(raw: str) -> int:
    """原始刀径按 0.01 µm 定点保存。禁止接受指数、正负号、尾零别名及半微米边界。"""
    if not re.fullmatch(r"[1-9][0-9]{0,3}(?:\.[0-9]?[1-9])?", raw):
        raise ValueError("独立机台刀径精度或格式未核实")
    whole, _, frac = raw.partition(".")
    value = int(whole) * 100 + int(frac.ljust(2, "0"))
    if value > 600000 or 45 <= value % 100 <= 55:
        raise ValueError("独立机台刀径超出范围或接近半微米边界")
    return value


def proven_size(size: int, kind: str, shape: str) -> bool:
    """Runner 和 Hook 共用原径边界。仅允许已逐孔实测的非整数规格。"""
    if type(size) is not int or not 0 < size <= 600000 or kind not in ("Plate", "Nplate"):
        return False
    if shape == "slot":
        return kind == "Plate" and size in (50188, 50213)
    return shape == "hole" and (size % 100 == 0 or (kind == "Plate" and size in (
        19990, 25014, 30013, 57912, 100075, 109982, 140005, 200020)))


def _paired_order(source: Source) -> list[int]:
    """五列凭据最后一项是同次 TOOL 的显示值。只核对已实测的精确映射。"""
    if len(source) not in (7, 8) or any(len(row) != 5 for row in source):
        raise ValueError("双单位配刀凭据行数或列数不符")
    expected = {(size, "Plate") for size in (20100, 40000, 100000, 200000, 201000)}
    expected.add((40000, "Nplate"))
    if len(source) == 8:
        expected.add((19990, "Plate"))
    target = None
    for nc, kind, hits, shape, tool in source:
        if (type(nc) is not int or type(tool) is not int or type(hits) is not int or hits <= 0
                or shape != "hole" or kind not in ("Plate", "Nplate")):
            raise ValueError("双单位配刀仅核实标准圆孔组")
        if tool in MEASURED_PAIRS:
            if target is not None or kind != "Plate" or nc != MEASURED_PAIRS[tool][1]:
                raise ValueError("双单位 TOOL 与 NC 配对不唯一或未经验证")
            target = nc
        elif tool == nc and (nc, kind) in expected:
            if (nc, kind) == (40000, "Plate") and hits != 1:
                raise ValueError("双单位配刀要求 400 镀孔为单尾孔")
            expected.remove((nc, kind))
        else:
            raise ValueError("双单位配刀含未核实或重复的刀组")
    if len(source) == 8 and (target != 15011 or any(row[2] < 2 for row in source if row[0] in (15011, 19990))):
        raise ValueError("八组配刀要求 150.11 与 199.9 两把镀孔刀均含普通孔和末孔")
    if expected or target is None:
        raise ValueError("双单位配刀缺少已核实的刀组")
    return [20100, 201000, *sorted({row[0] for row in source} - {20100, 201000})]


def ordered_sizes(source: Source) -> list[int]:
    """按 NC 原径分刀，三位毫米声明永远不参与分组。"""
    if source and len(source[0]) == 5:
        return _paired_order(source)
    if any(row[0] == 25009 for row in source):
        return inputs.split_order(source)
    if any(not proven_size(size, kind, shape) or type(hits) is not int or hits <= 0
           for size, kind, hits, shape in source):
        raise ValueError("小数刀径 TOOL 凭据的原径、镀别、孔型或加工数未经验证")
    unique = {s[0] for s in source}
    priority = (20100, 201000)
    if not set(priority) <= unique or len(unique) > 99 or not any(n % 100 for n in unique):
        raise ValueError("小数刀径缺少已核实的双优先刀或刀数异常")
    if len({(n, kind, shape) for n, kind, _, shape in source}) != len(source):
        raise ValueError("小数刀径源 TOOL 同径同镀别同孔型重复分组")
    return [*priority, *sorted(unique.difference(priority))]


def _precise_table(data: Fields, source: Source) -> bytes:
    ordered = ordered_sizes(source)
    paired = len(source[0]) == 5
    split = 25009 in ordered
    if split:
        inputs.check_group_table(data, via=False)
    ranks = {v: k for k, v in enumerate(ordered, 1)}
    groups = {(row[0], row[1], row[3]): row[2] for row in source}
    result = []
    for i, raw in enumerate(data["ncSIZE"]):
        size = hundredths(raw)
        kind, shape = data["ncTYPE"][i], data["ncSHAPE"][i]
        finish, length = data["ncFINISH_SIZE"][i], data["ncSLOTLEN"][i]
        count = _positive(data["ncCOUNT"][i], "ncCOUNT")
        hits = groups.pop((size, kind, "hole" if shape == "text" else shape), 0)
        if paired:
            # 400 非镀组在两种输入中分别是离散钻字点和一个文字对象。
            text = 15011 in ranks and size == 40000 and kind == "Nplate"
            unset = size == 40000 or (len(source) == 8 and size in (15011, 19990))
            required = ("text", "0", "0.49" if len(source) == 8 else "0.51") if text else (
                "hole", "-1" if unset else raw, "0")
            if (shape, finish, length) != required:
                raise ValueError(f"原行 {i + 1} 双单位配刀的孔型、成品径或文字参数不符")
        if shape == "text":
            valid = (size == 40000 and kind == "Nplate" and hits > 0 and count == 1 and finish == "0"
                     and (length in _LETTER_LENGTHS or (split and length == "0.48")))
        elif shape == "slot":
            valid = (kind == "Plate" and size in (50188, 50213) and finish == "0" and hits == count
                     and re.fullmatch(r"[1-9][0-9]{0,8}(?:\.[0-9]{1,2})?", length))
        else:
            valid = (shape == "hole" and kind in ("Plate", "Nplate") and length == "0" and hits == count
                     and (finish in ("-1", raw) or (size == 15000 and kind == "Plate" and finish == "150.11")))
        if not valid:
            raise ValueError(f"原行 {i + 1} 与原径 TOOL 不一致或未验证"
                             f"（{shape}/{kind}，钻径 {raw}，成品径 {finish}，槽长 {length}，数量 {count}/{hits}）")
        rank = ranks[size]
        result.append(f"{i + 1} {raw} n regular 300 85 machine 1 sep 500 {i + 1} {raw} {rank} {rank} 400 \r\n")
    if groups:
        raise ValueError("NC 遗漏源 TOOL 原径分组")
    return "".join(result).encode("ascii")


def _precise_header(data: Fields, source: Source) -> Tuple[bytes, bytes]:
    ordered = ordered_sizes(source)
    sizes = [hundredths(v) for v in data["ncTOOL_SIZE"]]
    if sizes != ordered:
        raise ValueError("输出原径刀组与 TOOL 不符，禁止合刀、漏刀或换序")
    _check_steps(data, False, bound=True)
    if 25009 in ordered:
        inputs.check_vertical_sets(data, via=False)
    if len(source[0]) == 5:
        child = "edit" if 50012 in ordered else "set"
        names = data["ncSR_NAME"]
        if (len(names) < 2 or any(name != child for name in names[:-1])
                or any(flag != "0" for key in ("ncSR_MIRROR", "ncSR_ANGLE") for flag in data[key])):
            raise ValueError("双单位配刀的子 Step 或变换未经验证")
        if len(source) == 8:
            if names != ("set", "set", "pnl"):
                raise ValueError("八组配刀仅核实双 set 拼版")
            x1, x2 = map(_sr_grid, data["ncSR_DX"][:-1])
            y1, y2 = map(_sr_grid, data["ncSR_DY"][:-1])
            if not (x1 == x2 > 0 and 0 < y1 < y2):
                raise ValueError("八组配刀双 set 排列与已验方向不符")
    header = ["M48", "METRIC,LZ", "VER,1", "FMAT,2"]
    for i, size in enumerate(sizes):
        rows = [row for row in source if row[0] == size]
        slot = "yes" if any(row[3] == "slot" for row in rows) else "no"
        if (data["ncTOOL_NUM"][i] != str(i + 1) or data["ncTOOL_SLOT"][i] != slot
                or data["ncTOOL_HITS"][i] != str(sum(row[2] for row in rows))):
            raise ValueError(f"T{i + 1:02d} 刀号、原径孔型或加工数与 TOOL 不符")
        # SIZE2 只显示到 0.1 µm。两处刚好半格的回显方向不同，只接受实测值。
        mm = data["ncTOOL_SIZE2"][i]
        tenth = (size + 5) // 10
        expected = f"{tenth // 10000}.{tenth % 10000:04d}".lstrip("0")
        if size % 10 == 5:
            expected = {100075: "1.0007", 140005: "1.4001"}.get(size)
        if mm != expected:
            raise ValueError(f"T{i + 1:02d} ncTOOL_SIZE2 与本次原径冲突：{mm}")
        um = (size + 50) // 100
        header.append(f"T{i + 1:02d}C{um // 1000}.{um % 1000:03d}")
    header.extend(("DETECT,ON", "ATC,ON", "%", "G93X0Y0"))
    return ("\r\n".join(header) + "\r\n").encode("ascii"), b"M30\r\n"


def _sizes(raw: Tuple[str, ...], source: Source = ()) -> Tuple[Tuple[int, ...], Tuple[int, ...], bool]:
    # 只认规范整数微米文本，禁止以舍入后的声明反推分组。
    if any(row[1] == "Via" for row in source):
        inputs.check_via_source(source)
    if len({(size, kind) for size, kind, _ in source}) != len(source):
        raise ValueError("源 TOOL 同径同镀别分组不唯一")
    sizes = tuple(_positive(x, "刀径") for x in raw)
    unique = set(sizes)
    if max(unique) > 6000 or len(unique) > 99:
        raise ValueError("超过常规钻径或两位刀号范围")
    priority = tuple(s for s in _SPECIAL if s in unique)
    others = unique.difference(priority)
    partial = priority != _SPECIAL
    if (partial and others != {200, 400, 1000, 2000}
            and not (priority == (2010,) and source and unique == {row[0] for row in source})):
        raise ValueError("缺特殊刀时仅核实过指定圆孔刀组")
    return sizes, (*priority, *sorted(others)), partial


def _check_round_source(data: Fields, sizes: Tuple[int, ...], source: Source) -> None:
    """逐项核对本次整数微米圆孔。文字在 TOOL 中已展开，在 NC 中仍是对象。"""
    remaining = {(size, kind): hits for size, kind, hits in source}
    via = (200, "Via") in remaining
    if via:
        inputs.check_group_table(data, via=True)
    # 两种整数刀表的 0.48 均须核对整组，不能外推至其他组合或无凭据刀表。
    paired = (sizes == (200, 250, 400, 400, 1000, 2000, 2010)
              and data["ncTYPE"] == ("Plate",) * 3 + ("Nplate",) + ("Plate",) * 3
              and data["ncFINISH_SIZE"] == ("200", "250", "-1", "0", "1000", "2000", "2010")
              and data["ncCOUNT"][2] == "1")
    single = (sizes == (150, 201, 400, 1000, 2000, 2010)
              and data["ncTYPE"] == ("Plate", "Plate", "Nplate", "Plate", "Plate", "Plate")
              and data["ncFINISH_SIZE"] == ("150", "201", "0", "1000", "2000", "2010"))
    for i, size in enumerate(sizes):
        kind, shape = data["ncTYPE"][i], data["ncSHAPE"][i]
        finish, length = data["ncFINISH_SIZE"][i], data["ncSLOTLEN"][i]
        count = _positive(data["ncCOUNT"][i], "ncCOUNT")
        hits = remaining.pop((size, kind), 0)
        # 展开点数还须在 out_file 及成品回读时复核，文字长度不参与配刀。
        if (shape == "text" and kind == "Nplate" and size == 400 and hits > 0
                and finish == "0" and count == 1 and (length in _LETTER_LENGTHS or ((paired or single) and length == "0.48"))):
            continue
        if via and kind == "Via" and hits == count:
            continue
        if (shape == "hole" and kind in ("Plate", "Nplate") and hits == count and length == "0"
                and (finish in ("-1", str(size)) or (size == 150 and kind == "Plate" and finish == "150.11"))):
            continue
        raise ValueError(f"原行 {i + 1} 与本次 TOOL 不一致或工艺未验证"
                         f"（{shape}/{kind}，钻径 {size}，成品径 {finish}，槽长 {length}，数量 {count}/{hits}）")
    if remaining:
        raise ValueError("NC 遗漏源 TOOL 钻组")


def _check_table(data: Fields, sizes: Tuple[int, ...], partial: bool) -> None:
    seen = set()
    lettering = ""
    for i, size in enumerate(sizes):
        kind, shape = data["ncTYPE"][i], data["ncSHAPE"][i]
        finish, length = data["ncFINISH_SIZE"][i], data["ncSLOTLEN"][i]
        hits = _positive(data["ncCOUNT"][i], "ncCOUNT")
        if (size, kind, shape) in seen:
            raise ValueError(f"原行 {i + 1} 同径同镀别同孔型分组不唯一")
        seen.add((size, kind, shape))
        valid = False
        if partial:
            valid = (shape == "hole" and length == "0" and
                     ((size == 400 and kind in ("Plate", "Nplate") and finish == "-1")
                      or (size != 400 and kind == "Plate" and finish == str(size))))
        elif shape == "hole" and length == "0":
            # -1 只表示已见过的无效成品径，刀径始终取自 ncSIZE。300 仅有单尾孔证据。
            valid = ((kind == "Plate" and finish == str(size))
                     or (kind == "Nplate" and size == 400 and finish == "-1")
                     or (kind == "Plate" and finish == "-1" and
                         (size in (100, 200, 250, 400, 550, 600, 650, 900, 1020, 2490)
                          or (size == 300 and hits == 1))))
        elif shape == "slot":
            # 补偿后的实际刀径直接参与分组。槽长不用于计算 G85 端点。
            valid = (kind == "Plate" and finish in _SLOTS.get(size, ())
                     and re.fullmatch(r"[1-9][0-9]{0,8}(?:\.[0-9]{1,2})?", length))
        elif shape == "text":
            # 此处是文字对象数，展开后的点数由成品核验独立检查。
            valid = ((size, kind, finish, hits) == (400, "Nplate", "0", 1)
                     and length in ("0.45", "0.47"))
            lettering = length
        if not valid:
            raise ValueError(f"原行 {i + 1} 孔型、镀别、成品径或槽长未验证"
                             f"（{shape}/{kind}，钻径 {size}，成品径 {finish}，槽长 {length}，数量 {hits}）")
    if partial and not {(400, "Plate", "hole"), (400, "Nplate", "hole")} <= seen:
        raise ValueError("缺特殊刀时须保留 400 圆孔的两种镀别")
    if lettering:
        # 0.45 只见过一个同刀镀孔尾孔，0.47 仅见单独的文字刀。
        holes = [(data["ncTYPE"][i], data["ncFINISH_SIZE"][i], data["ncCOUNT"][i])
                 for i, size in enumerate(sizes) if size == 400 and data["ncSHAPE"][i] == "hole"]
        if holes != ([("Plate", "-1", "1")] if lettering == "0.45" else []):
            raise ValueError(f"文字与同径圆孔组合未验证（文字长度字段 {lettering}，同径圆孔 {holes}）")


def table(data: Fields, *, source: Source = ()) -> bytes:
    """按原行回传 15 列，保留同刀不同组、行末空格和 CRLF。"""
    columns = ("ncSIZE", "ncTYPE", "ncFINISH_SIZE", "ncCOUNT", "ncSHAPE", "ncSLOTLEN")
    _fields(data, {"ncTHICKNESS": "0"}, *_TABLE, *columns)
    _rows(data, _TABLE, columns)
    if source and len(source[0]) in (4, 5):
        return _precise_table(data, source)
    sizes, ordered, partial = _sizes(data["ncSIZE"], source)
    if source:
        _check_round_source(data, sizes, source)
    else:
        _check_table(data, sizes, partial)
    ranks = {size: i for i, size in enumerate(ordered, 1)}
    # 第六列 85 与输出数组的 84 依各自协议保留。
    return "".join(
        f"{i} {size} n regular 300 85 machine 1 sep 500 {i} {size} {ranks[size]} {ranks[size]} 400 \r\n"
        for i, size in enumerate(sizes, 1)
    ).encode("ascii")


def _sr_grid(raw: str) -> int:
    """检查拼版相对排列。英寸七位回显须唯一对应 0.0025 µm 网格。"""
    points = inputs.grid_candidates(raw)
    if len(points) != 1:
        raise ValueError("拼版偏移无法唯一还原")
    return points[0]


def _mixed_grid(raw: str) -> int:
    """混拼按 0.1 µm 公制格检查，须能逐字回显。七位英寸末位与此格的比值为 127/5000。"""
    if not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,7})?", raw):
        raise ValueError("混拼偏移精度未验证")
    whole, _, frac = raw.partition(".")
    metric = (int(whole + frac.ljust(7, "0")) * 127 + 2500) // 5000
    units, digits = divmod((metric * 5000 + 63) // 127, 10_000_000)
    if not metric or f"{units}.{digits:07d}".rstrip("0").rstrip(".") != raw:
        raise ValueError("混拼偏移须为正且能由公制格精确回显")
    return metric


def _mixed_steps(data: Fields, rounds: Source) -> bool:
    names, angles = data["ncSR_NAME"][:-1], data["ncSR_ANGLE"][:-1]
    if len(set(angles)) != 2 or any(hits <= 0 for _, _, hits in rounds):
        return False
    plated = {size for size, kind, _ in rounds if kind == "Plate"}
    if len(plated) + 1 != len(rounds) or not any(d == 400 and k == "Nplate" for d, k, _ in rounds):
        return False
    x = tuple(map(_mixed_grid, data["ncSR_DX"][:-1]))
    y = tuple(map(_mixed_grid, data["ncSR_DY"][:-1]))
    points = list(zip(x, y))
    if (names == ("set",) * 18 and angles == ("0",) * 10 + ("90",) * 8
            and plated == {201, 250, 1000, 2000, 2010}):
        # 两列五行接两列四行，均蛇形，转向后交换行列节距。
        dx, dy = x[5] - x[0], x[14] - x[10]
        if not (dx > dy > 0 and y[0] < y[10] < y[0] + 4 * dy < y[10] + 3 * dx):
            return False
        expected = [(x[0] + col * dx, y[0] + row * dy)
                    for col in range(2) for row in (range(5) if not col else range(4, -1, -1))]
        expected.extend((x[0] + 2 * dx + col * dy, y[10] + row * dx)
                        for col in range(2) for row in (range(4) if not col else range(3, -1, -1)))
        return points == expected
    if (names == ("edit",) * 12 and angles == ("0",) * 2 + ("180",) * 2 + ("0",) * 4 + ("180",) * 4
            and plated == {201, 300, 400, 700, 1000, 2000, 2010, 2150, 3800}
            and (400, "Plate", 1) in rounds):
        # 正反各三排，每排两件。各排等距斜移，反向组绕方形拼板中心对称。
        pitch, dx, dy = x[1] - x[0], x[4] - x[0], y[4] - y[0]
        if not (dy > dx > 0 and x[0] + 4 * dx < x[2] < x[1] and y[2] < y[0]
                and x[1] + x[2] == y[0] + y[2]):
            return False
        rows = ((0, 0), (2, 0), (0, 1), (0, 2), (2, -1), (2, -2))
        return points == [(x[i] + n * dx + offset, y[i] + n * dy) for i, n in rows for offset in (0, pitch)]
    return False


def _check_steps(data: Fields, partial: bool, *, bound: bool, rounds: Source = ()) -> None:
    _rows(data, _SR, _STEPS)
    names = data["ncSR_NAME"]
    angles, mirrors = data["ncSR_ANGLE"], data["ncSR_MIRROR"]
    zeros = ("0",) * len(names)
    plain = bound and not partial and angles == mirrors == zeros
    auxiliary = plain and names == ("set", "zkt", "zkt", "pnl")
    if names[-1] != "pnl" or (not auxiliary and any(
            not re.fullmatch(r"(?:set|edit|pcs)[0-9]*", name) for name in names[:-1])):
        raise ValueError("ncSR_NAME 仅支持常规 pnl 拼版")
    for i, serial in enumerate(data["ncSERIAL"], 1):
        if serial != str(i):
            raise ValueError("ncSERIAL 未按原顺序连续编号")
        for key in ("ncSR_DX", "ncSR_DY"):
            value = data[key][i - 1]
            # 已绑定的双 set 子板允许相对拼版原点负移。末行注册不接受任何偏移。
            if plain and names == ("set", "set", "pnl") and i < len(names) and value.startswith("-"):
                if re.fullmatch(r"-(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value) and re.search("[1-9]", value):
                    continue
            if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value) or (i == len(names) and value != "0"):
                raise ValueError(f"{key} 拼版偏移未验证")
    # 这里描述展平前子 Step，不代表注册参数。禁止对坐标再做一次变换。
    if angles == mirrors == zeros:
        return
    if bound and mirrors == zeros and angles[-1] == "0":
        if (partial and data["ncTOOL_SIZE"][0] == "2010" and "201" not in data["ncTOOL_SIZE"]
                and names == ("set", "set", "set", "pnl") and angles == ("90", "90", "90", "0")):
            a, b, c = map(_sr_grid, data["ncSR_DX"][:-1])
            ys = set(map(_sr_grid, data["ncSR_DY"][:-1]))
            if 0 < a < b < c and b - a == c - b and len(ys) == 1 and min(ys) > 0:
                return
            raise ValueError("三组 set 须在同一 Y 正向等距排列")
        if not partial and names == ("edit",) * 4 + ("pnl",) and angles[:-1] == ("0", "0", "180", "180"):
            return
        if set(names[:-1]) == {"pcs"} and set(angles[:-1]) in ({"90"}, {"90", "270"}):
            return
        if not partial and rounds and len(names) in (13, 19) and _mixed_steps(data, rounds):
            return
    if not partial:
        if names == ("set", "set", "pnl") and angles == zeros and mirrors == ("1", "1", "0"):
            return
        if mirrors == zeros and angles[-1] == "0":
            if names == ("set", "set", "pnl") and angles == ("0", "180", "0"):
                return
            if len(names) > 1 and angles[:-1] == ("90",) * (len(names) - 1):
                return
    raise ValueError("子 Step 镜像或旋转组合未验证")


def output(data: Fields, *, source: Source = ()) -> Tuple[bytes, bytes]:
    """回传公制头尾块。换刀、收刀、坐标和加工路径由原生 NC 生成。"""
    columns = ("ncTOOL_NUM", "ncTOOL_SIZE", "ncTOOL_SIZE2", "ncTOOL_HITS",
               "ncTOOL_CHANGE", "ncTOOL_FINISH", "ncTOOL_SLOT")
    _fields(data, _FORMAT, "ncHEADER_PATH", "ncEOF_PATH", *_TOOLS, *columns, *_SR, *_STEPS)
    _rows(data, _TOOLS, columns)
    paths = (*data["ncHEADER_PATH"], *data["ncEOF_PATH"], *data["ncTOOL_CHANGE"], *data["ncTOOL_FINISH"])
    if (len(data["ncHEADER_PATH"]) != 1 or len(data["ncEOF_PATH"]) != 1
            or any(not p.strip() for p in paths) or len({p.casefold() for p in paths}) != len(paths)):
        raise ValueError("分块路径须非空、独立，头尾各一项")
    if source and len(source[0]) in (4, 5):
        return _precise_header(data, source)
    sizes, ordered, partial = _sizes(data["ncTOOL_SIZE"], source)
    if source:
        expected = {size: sum(n for d, _, n in source if d == size) for size, _, _ in source}
        if (set(sizes) != set(expected) or data["ncTOOL_HITS"] != tuple(str(expected[d]) for d in sizes)
                or any(slot != "no" for slot in data["ncTOOL_SLOT"])):
            raise ValueError("输出刀径、孔数或孔型与同次源 TOOL 不一致")
    if sizes != ordered:
        raise ValueError("ncTOOL_SIZE 刀径重复或刀序不符")
    _check_steps(data, partial, bound=bool(source), rounds=source)
    if any(row[1] == "Via" for row in source):
        inputs.check_vertical_sets(data, via=True)
    header = ["M48", "METRIC,LZ", "VER,1", "FMAT,2"]
    for i, size in enumerate(sizes):
        slot = data["ncTOOL_SLOT"][i]
        if slot != "no" and not (slot == "yes" and size in _SLOTS and not partial):
            raise ValueError(f"T{i + 1:02d} ncTOOL_SLOT 未验证")
        if data["ncTOOL_NUM"][i] != str(i + 1):
            raise ValueError("ncTOOL_NUM 须从 1 开始连续编号")
        _positive(data["ncTOOL_HITS"][i], "ncTOOL_HITS")
        mm = f"{size // 1000}.{size % 1000:03d}"
        if data["ncTOOL_SIZE2"][i] != mm.lstrip("0") + "0":
            raise ValueError(f"T{i + 1:02d} ncTOOL_SIZE2 与整数微米刀径冲突或格式不符")
        header.append(f"T{i + 1:02d}C{mm}")
    header.extend(("DETECT,ON", "ATC,ON", "%", "G93X0Y0"))
    return ("\r\n".join(header) + "\r\n").encode("ascii"), b"M30\r\n"
