"""限受控试验的留存输入，在内存中复算配刀字节。禁止用于机台或生产 Hook。"""

from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from scripts.drl_hook_check import Fields, _columns, _integer, _scalar, _size


_FIXED = {
    "ncTYPE": "PLATE", "ncTOUCH_COPPER": "no", "ncFLAG": "0",
    "ncPLUS_TOL": "0", "ncMINUS_TOL": "0", "ncDESIGNATOR": "",
}
_COLUMNS = ("ncSIZE", "ncSHAPE", "ncCOUNT", *_FIXED)
_FIELDS = {"ncMACHINE", "ncLAYER", "ncSET", "ncTHICKNESS", *_COLUMNS}


def replay_table(data: Fields, diameters_mm: Sequence[str]) -> bytes:
    """每个原行须有独立实测的 mm 刀径，同径行也不得省略。"""
    for name, values in data.items():
        if name not in _FIELDS:
            raise ValueError(f"受控试验未核实字段 {name}")
        if not isinstance(values, tuple) or not all(isinstance(v, str) for v in values):
            raise ValueError(f"{name} 须为静态脚本的字符串数组")
    if _scalar(data, "ncMACHINE") != "lt_excellon":
        raise ValueError("仅复算 ncMACHINE 为 lt_excellon 的留存试验")
    if _scalar(data, "ncLAYER") != _scalar(data, "ncSET"):
        raise ValueError("受控试验要求 ncLAYER 与 ncSET 相同")
    if _scalar(data, "ncTHICKNESS") != "0":
        raise ValueError("受控试验仅核实 ncTHICKNESS=0")

    count = len(data.get("ncSIZE", ()))
    _columns(data, count, _COLUMNS, ())
    if (not isinstance(diameters_mm, Sequence) or isinstance(diameters_mm, (str, bytes))
            or len(diameters_mm) != count):
        raise ValueError(f"须按输入原序给足 {count} 行独立刀径，单位 mm")
    sizes = []
    for i, raw in enumerate(data["ncSIZE"]):
        where = f"原行 {i + 1}"
        for name, expected in _FIXED.items():
            if data[name][i] != expected:
                raise ValueError(f"{where} {name} 超出受控试验范围")
        if data["ncSHAPE"][i] not in ("hole", "slot"):
            raise ValueError(f"{where} ncSHAPE 仅核实 hole 和 slot")
        _integer(data["ncCOUNT"][i], f"{where} ncCOUNT")
        size = _integer(raw, f"{where} ncSIZE")
        if str(size) != raw:
            raise ValueError(f"{where} ncSIZE 未核实含前导零的刀径")
        if size > 30000:
            raise ValueError(f"{where} ncSIZE 超出受控试验的最大输入 30000")
        mm = diameters_mm[i]
        if not isinstance(mm, str) or _size(mm, f"{where} 独立刀径") != Decimal(f"{size}e-3"):
            raise ValueError(f"{where} ncSIZE 按 μm 换算后与独立刀径不符")
        sizes.append(size)

    # 序号仅对应受控结果的第 13、14 列，不能推断生产分刀或最终刀号。
    ordered = sorted(set(sizes), key=lambda size: (size not in (201, 2010), size))
    ranks = {size: rank for rank, size in enumerate(ordered, 1)}
    # 固定字段按试验字节比对，不解释为设备工艺参数。每行末尾保留一个空格。
    rows = []
    for i, size in enumerate(sizes, 1):
        # 圆孔和槽孔在 6000、6001 两侧分别实测。序号仍按第 12 列的输入值比较。
        tool, mode = (3200, "nibble") if size > 6000 else (size, "regular")
        rows.append(f"{i} {tool} n {mode} 300 85 machine 1 sep 500 {i} {size} "
                    f"{ranks[size]} {ranks[size]} 400 \r\n")
    return "".join(rows).encode("ascii")
