"""仅供隔离副本试验的 NC Hook。输入为静态数组，所有路径由调用方核验和写入。

数组不含注册变换及完整机台配置，调用方须先按 drl_lab_nc.Trial 限定注册组合。
此文件仅依赖标准库，便于与正式服务和站点程序隔离。
"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal, ROUND_HALF_EVEN
from typing import Dict, Mapping, Optional, Tuple


Fields = Mapping[str, Tuple[str, ...]]
_COMMON = {"ncMACHINE": "xytd_excellon_proto"}
_DRAWING_LAYERS = ("fr4-1-2-f01_", "fr4-3-f01_")
_SPECIAL = (Decimal(201), Decimal(2010))
_ROUND_GROUPS = {200, 400, 1000, 2000}
_REBUILT_HOLES = ("201", "250", "1000", "2000", "2010")
_SLOT_PAIRS = (("1000", "1270"), ("1002", "1272"))
_HALF_SLOTS = ("825.5", "952.5", "1206.5", "1333.5")
_PAIRED_SLOTS = _SLOT_PAIRS + tuple(("1000", size) for size in _HALF_SLOTS)
_SLOT_SOURCE = {"gTOOLnum": "", "gTOOLtype2": "standard", "gTOOLmin_tol": "0",
                "gTOOLmax_tol": "0", "gTOOLbit": "", "gTOOLslot_len": "0", "gTOOLuser_des": ""}
_TABLE = {"ncTOUCH_COPPER": "no", "ncFLAG": "0",
          "ncPLUS_TOL": "0", "ncMINUS_TOL": "0", "ncDESIGNATOR": ".emp"}
_FORMAT = {"ncNUM_STAGES": "1", "ncNUM_SPLITS": "1", "ncSTAGE": "1", "ncSPLIT": "1",
           "ncFORMAT": "Excellon2", "ncZEROES": "trailing", "ncINCREMENTAL": "no",
           "ncREPETITIONS": "sr", "ncUNITS": "mm", "ncTOOL_UNITS": "mm", "ncNF": "3.3"}
_TOOLS = {"ncTOOL_MAX_HITS": "500", "ncTOOL_SPEED": "300", "ncTOOL_FEED": "84",
          "ncTOOL_NIBBLE": "no"}
_SR = {"ncSR_FULL": "0", "ncSR_FLIP": "0"}
_PATH_FIELDS = {"ncHEADER_PATH", "ncEOF_PATH", "ncTOOL_CHANGE", "ncTOOL_FINISH",
                "ncFULL_SR_START", "ncFULL_SR_END"}
# 仅对逐次绑定独立 LT 输入摘要的圆孔刀组。键为保留重数和原行序的钻径，值为成品径标记 -1 的钻径。
_BOUND_HOLES = {
    (200, 201, 300, 400, 400, 1000, 2000, 2010): (300, 400),
    (150, 200, 201, 400, 1000, 2000, 2010): (400,),
    (200, 201, 400, 400, 600, 900, 1000, 2000, 2010): (200, 400, 600, 900),
    (201, 250, 400, 400, 1000, 2000, 2010): (250, 400),
    (200, 201, 400, 400, 1000, 2000, 2010): (200, 400),
}


def input_sha256(data: Fields) -> str:
    """按跨站核对的口径记录单次原始输入。宿主从独立 LT 实录生成，候选侧仅作比较。"""
    # 隔离站最小解释器只有 _sha256。旧调用无需引入摘要模块。
    import json
    try:
        from hashlib import sha256
    except ImportError:  # 兼容隔离站仅内置 _sha256 的最小解释器
        from _sha256 import sha256

    if data.get("ncMACHINE") not in (("lt_excellon",), (_COMMON["ncMACHINE"],)):
        raise ValueError("不是 LT 或专用机台的 Hook 输入")
    normalized = {k: tuple(map(bool, v)) if k in _PATH_FIELDS else v
                  for k, v in data.items() if k != "ncMACHINE"}
    raw = json.dumps(normalized, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return sha256(raw.encode("ascii")).hexdigest()


def _bound(data: Fields, expected: Optional[str], extended: bool, slot_reference: Optional[Fields]) -> bool:
    if expected is None:
        return False
    if extended is not True or data["ncLAYER"] != ("f01_",) or slot_reference is not None:
        raise ValueError("独立 LT 输入核对仅用于未叠加槽补偿试验的 F01 扩展")
    if not isinstance(expected, str) or input_sha256(data) != expected:
        raise ValueError("本次 Hook 参数与独立 LT 输入摘要不符")
    return True


def _additional_holes(data: Fields, sizes: Tuple[Decimal, ...]) -> bool:
    markers = _BOUND_HOLES.get(sizes)
    if not markers:
        return False
    # 本批新增圆孔刀组只有最后一条 400 为非镀孔，300 的负成品径仅见于单尾孔。
    non_plated = max(i for i, size in enumerate(sizes) if size == 400)
    for i, size in enumerate(sizes):
        kind = "Nplate" if i == non_plated else "Plate"
        finish = "-1" if size in markers else str(size)
        if (data["ncSHAPE"][i], data["ncTYPE"][i], data["ncFINISH_SIZE"][i],
                data["ncSLOTLEN"][i]) != ("hole", kind, finish, "0"):
            return False
        if size == 300 and data["ncCOUNT"][i] != "1":
            return False
    return True


def _fields(data: Fields, scalars: Dict[str, str], *columns: str, extended: bool) -> bool:
    if not isinstance(data, Mapping) or set(data) != {*_COMMON, "ncLAYER", "ncSET", *scalars, *columns}:
        raise ValueError("Hook 字段缺失或包含未验证字段")
    for name, values in data.items():
        if not isinstance(values, tuple) or not values or not all(isinstance(v, str) for v in values):
            raise ValueError(f"{name} 须为非空静态字符串数组")
    for name, value in {**_COMMON, **scalars}.items():
        if data[name] != (value,):
            raise ValueError(f"{name} 不符合副本试验条件")
    layer, = data["ncLAYER"]
    drawing = extended and layer in _DRAWING_LAYERS
    # 双层中断试验只有本轮从 F01 展平的 F02。服务另核对工单和两份成品摘要。
    if layer != "f01_" and not drawing and not (extended and layer == "f02_"):
        raise ValueError("未验证的 ncLAYER")
    allowed = ((layer,), (layer + "+1",)) if "ncTHICKNESS" in scalars else ((layer,),)
    if data["ncSET"] not in allowed:
        raise ValueError("ncSET 与当前试验层不符")
    return drawing


def _rows(data: Fields, fixed: Dict[str, str], *names: str) -> int:
    count = len(data[names[0]])
    for name in names:
        if len(data[name]) != count:
            raise ValueError(f"{name} 行数不符")
    for name, value in fixed.items():
        if data[name] != (value,) * count:
            raise ValueError(f"{name} 超出实测范围")
    return count


def _positive(value: str, where: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,8}", value):
        raise ValueError(f"{where} 需要无前导零的正整数")
    return int(value)


def _sizes(raw: Tuple[str, ...], drawing: bool, extended: bool) -> Tuple[Decimal, ...]:
    if not drawing:
        # 仅保留实测的半微米原文，调用处另核对完整槽组和槽标记。
        return tuple(Decimal(s) if extended and s in _HALF_SLOTS else Decimal(_positive(s, "刀径")) for s in raw)
    # dwg 的原始分组精度高于 DRL 头。同一三位小数声明可对应多把不同刀。
    if not all(re.fullmatch(r"[1-9][0-9]{3}(?:\.[0-9]{1,2})?", s) for s in raw):
        raise ValueError("补强层刀径仅核实千微米量级、至多两位小数")
    sizes = tuple(map(Decimal, raw))
    # 只实测了 1500.5 µm 这一处半格，不能外推其他半格的进位规则。
    if any(size % 1 == Decimal("0.5") and size != Decimal("1500.5") for size in sizes):
        raise ValueError("补强层半微米舍入边界未验证")
    return sizes


def _order(sizes: Tuple[Decimal, ...], drawing: bool, extended: bool) -> Tuple[Decimal, ...]:
    unique = set(sizes)
    if max(unique) > 6000 or len(unique) > 99:
        raise ValueError("超出常规圆孔刀径或两位刀号范围")
    if drawing:
        if unique.intersection(_SPECIAL) or len(unique) != len(sizes):
            raise ValueError("补强层未核实特殊刀或相同精确尺寸重复分组")
        return tuple(sorted(unique))
    priority = tuple(size for size in _SPECIAL if size in unique)
    regular = unique.difference(_SPECIAL)
    if priority != _SPECIAL and not (extended and regular == _ROUND_GROUPS):
        raise ValueError("缺少 201 或 2010 的组合仅验证过指定圆孔刀组")
    return (*priority, *sorted(regular))


def _rebuilt_slot_table(data: Fields) -> bool:
    # 试验调用方另限原大、无注册变换。重复行、槽长和加工数仍逐行检查。
    groups = set(zip(data["ncSHAPE"], data["ncTYPE"], data["ncSIZE"], data["ncFINISH_SIZE"]))
    common = {("hole", "Plate", s, s) for s in _REBUILT_HOLES}

    def matches(marker, first, second, finish):
        return groups == common | {
            ("hole", "Plate", "400", marker), ("hole", "Nplate", "400", marker),
            ("slot", "Plate", first, "1000"), ("slot", "Plate", second, finish),
        }

    # 两条 400 圆孔的成品径标记随实测刀组核实，不能把 0 和 -1 互换。
    return (any(matches("0", size, "1300", "1300") for size in ("1000", "1002"))
            or any(matches("-1", first, second, "1270") for first, second in _SLOT_PAIRS)
            or any(matches("-1", "1000", second, second) for second in _HALF_SLOTS))


def _slot_counts(reference: Fields, enabled: bool) -> Dict[Tuple[str, ...], int]:
    """以补偿前的独立展平 TOOL 限定双槽试验。汇总刀号为空，只用于核对分组数量。"""
    names = ("gTOOLshape", "gTOOLtype", "gTOOLdrill_size", "gTOOLfinish_size", "gTOOLcount")
    if (not enabled or not isinstance(reference, Mapping) or set(reference) != {*names, *_SLOT_SOURCE}
            or any(not isinstance(v, tuple) or not all(isinstance(s, str) for s in v)
                   for v in reference.values())):
        raise ValueError("须在 F01 扩展试验中提供补偿前完整的展平 TOOL")
    _rows(reference, _SLOT_SOURCE, *names)
    expected = {("hole", "plated", s, s) for s in (*_REBUILT_HOLES, "381")}
    expected.update(("hole", kind, "400", "0") for kind in ("plated", "non_plated"))
    expected.update(("slot", "plated", s, s) for s in _SLOT_PAIRS[0])
    counts = {}
    for shape, kind, size, finish, hits in zip(*(reference[name] for name in names)):
        key = (shape, kind, size, finish)
        if key not in expected:
            raise ValueError("补偿前 TOOL 含重复行或未核实的分组")
        expected.remove(key)
        drill = str(int(size) + 2) if shape == "slot" else size
        plating = "Plate" if kind == "plated" else "Nplate"
        counts[shape, plating, drill, "-1" if finish == "0" else finish] = _positive(hits, "gTOOLcount")
    if expected:
        raise ValueError("补偿前 TOOL 缺少已核实双槽试验的必要分组")
    return counts


def table(data: Fields, *, extended: bool = False, slot_reference: Optional[Fields] = None,
          reference_sha256: Optional[str] = None) -> bytes:
    """保留原行和微米刀径原文，按未舍入的数值分组，逐行返回 15 列。"""
    columns = ("ncSIZE", "ncTYPE", "ncFINISH_SIZE", "ncCOUNT", "ncSHAPE", "ncSLOTLEN")
    drawing = _fields(data, {"ncTHICKNESS": "0"}, *_TABLE, *columns, extended=extended)
    _rows(data, _TABLE, *columns)
    bound = _bound(data, reference_sha256, extended, slot_reference)
    sizes = _sizes(data["ncSIZE"], drawing, extended)
    ranks = {size: i for i, size in enumerate(_order(sizes, drawing, extended), 1)}
    partial = not drawing and not all(size in ranks for size in _SPECIAL)
    additional_holes = bound and _additional_holes(data, sizes)
    text_only = (bound and sizes == (200, 201, 400, 900, 1000, 2000, 2010)
                 and data["ncSHAPE"] == ("hole", "hole", "text", "hole", "hole", "hole", "hole"))
    rebuilt = extended and not drawing and _rebuilt_slot_table(data)
    if slot_reference is not None:
        expected = _slot_counts(slot_reference, extended and not drawing)
        groups = zip(data["ncSHAPE"], data["ncTYPE"], data["ncSIZE"], data["ncFINISH_SIZE"])
        if (len(sizes) != len(expected) or
                any(expected.get(key) != _positive(hits, "ncCOUNT") for key, hits in zip(groups, data["ncCOUNT"]))):
            raise ValueError("补偿后配刀分组或加工数与补偿前 TOOL 不符")
        rebuilt = True  # 同一分组重复仍由下方逐行检查拒绝。
    if not drawing and not rebuilt and any(second in data["ncSIZE"] for _, second in _PAIRED_SLOTS):
        raise ValueError("1270、1272 和实测半微米槽仅核实过完整的双槽刀组")
    seen = set()
    for i, size in enumerate(sizes):
        _positive(data["ncCOUNT"][i], "ncCOUNT")
        kind, finish = data["ncTYPE"][i], data["ncFINISH_SIZE"][i]
        shape, length = data["ncSHAPE"][i], data["ncSLOTLEN"][i]
        if drawing:
            valid = (shape, length, kind, finish) == ("hole", "0", "Plate", "-1")
        elif partial:
            # 缺特殊刀的实测 F01 只有圆孔，400 的两种镀别共用刀号。
            valid = (shape == "hole" and length == "0" and
                     ((size == 400 and kind in ("Plate", "Nplate") and finish == "-1")
                      or (size != 400 and kind == "Plate" and finish == str(size))))
        elif shape == "hole" and length == "0":
            valid = ((kind == "Plate" and finish == str(size))
                     or (kind == "Nplate" and size == 400 and finish == "-1")
                     or (rebuilt and size == 400 and finish == "0")
                     or additional_holes
                     or (extended and kind == "Plate" and size in (100, 400, 550, 650, 1020, 2490)
                         and finish == "-1"))
        elif extended and shape == "slot":
            # ncSLOTLEN 是整行的长度，不能拿它替换各 G85 的实际端点。
            # 1002/1000 的回传与 1002/1002 一致，按实际钻径分刀，不能再加一次。
            valid = (kind == "Plate" and (rebuilt or (size, finish) in (
                        (650, "-1"), (1000, "1000"), (1002, "1000"), (1002, "1002"), (1300, "1300")))
                     and re.fullmatch(r"[1-9][0-9]{0,8}(?:\.[0-9]{1,2})?", length))
        elif extended and shape == "text":
            # 此处的 1 为文字对象数，孔数由原生 NC 展开后独立核实。
            expected_length = "0.47" if text_only else "0.45"
            valid = (size, kind, finish, length, data["ncCOUNT"][i]) == (400, "Nplate", "0", expected_length, "1")
        else:
            valid = False
        if not valid:
            raise ValueError(f"原行 {i + 1} 孔型、类型、成品径或槽长未验证")
        if (size, kind, shape) in seen:
            raise ValueError(f"原行 {i + 1} 同径同类型重复分组未验证")
        seen.add((size, kind, shape))
    if partial and not {(400, "Plate", "hole"), (400, "Nplate", "hole")} <= seen:
        raise ValueError("缺特殊刀试验要求保留 400 的两种镀别")
    if (not (text_only or additional_holes) and any(kind == "Nplate" for _, kind, _ in seen)
            and (400, "Plate", "hole") not in seen):
        raise ValueError("未验证单独的 Nplate 分组")

    # 固定列、行末空格及 CRLF 按实测保留。第 6 列 85 与输出数组中的 84 各自核对。
    return "".join(
        f"{i} {size} n regular 300 85 machine 1 sep 500 {i} {size} {ranks[size]} {ranks[size]} 400 \r\n"
        for i, size in enumerate(sizes, 1)
    ).encode("ascii")


def _additional_steps(data: Fields) -> bool:
    """仅用于已按 LT 摘要核实的展平前阵列。子 Step 角度与注册角度分开处理。"""
    names, angles = data["ncSR_NAME"], data["ncSR_ANGLE"]
    if names[-1] != "pnl" or angles[-1] != "0" or any(x != "0" for x in data["ncSR_MIRROR"]):
        return False
    children = tuple(zip(names[:-1], angles[:-1]))
    return children in (
        (("set1", "0"), ("set2", "0")),
        (("set", "0"), ("set", "180")),
        (("set", "90"),) * 12,
        (("edit", "0"),) * 12,
        (("edit", "90"),) * 608,
    )


def _steps(data: Fields, drawing: bool, allow_transform: bool, bound: bool) -> None:
    # 数组描述展平前的子 Step，注册镜像和角度不会写在这里。两者均由 NC 处理。
    n = _rows(data, _SR, "ncSR_NAME", "ncSERIAL", "ncSR_DX", "ncSR_DY", "ncSR_MIRROR", "ncSR_ANGLE")
    zeros = ("0",) * n
    transforms = [(zeros, zeros)]
    if allow_transform and n == 3:
        transforms.extend([(("1", "1", "0"), zeros), (zeros, ("90", "90", "0"))])
    if drawing and n != 1:
        raise ValueError("补强层未核实拼版")
    additional = bound and allow_transform and _additional_steps(data)
    if not additional and (data["ncSR_MIRROR"], data["ncSR_ANGLE"]) not in transforms:
        raise ValueError("子 Step 镜像或旋转组合未验证")
    for i in range(n):
        name = "dwg" if drawing else ("pnl" if i == n - 1 else "set")
        if data["ncSERIAL"][i] != str(i + 1) or (not additional and data["ncSR_NAME"][i] != name):
            raise ValueError("ncSERIAL 或 ncSR_NAME 不符合实测拼版")
        for name in ("ncSR_DX", "ncSR_DY"):
            offset = data[name][i]
            if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", offset) or (i == n - 1 and offset != "0"):
                raise ValueError(f"{name} 未验证的拼版偏移")


def output(data: Fields, *, extended: bool = False,
           slot_reference: Optional[Fields] = None, reference_sha256: Optional[str] = None) -> Tuple[bytes, bytes]:
    """仅返回头、尾两块。换刀、收刀和坐标由副本 NC 引擎处理。"""
    columns = ("ncTOOL_NUM", "ncTOOL_SIZE", "ncTOOL_SIZE2", "ncTOOL_HITS",
               "ncTOOL_CHANGE", "ncTOOL_FINISH", "ncTOOL_SLOT")
    drawing = _fields(data, _FORMAT, "ncHEADER_PATH", "ncEOF_PATH",
                      *_TOOLS, *columns, *_SR, "ncSR_MIRROR", "ncSR_ANGLE",
                      "ncSR_NAME", "ncSERIAL", "ncSR_DX", "ncSR_DY",
                      extended=extended)
    _rows(data, _TOOLS, *columns)
    bound = _bound(data, reference_sha256, extended, slot_reference)
    paths = (*data["ncHEADER_PATH"], *data["ncEOF_PATH"], *data["ncTOOL_CHANGE"], *data["ncTOOL_FINISH"])
    if (len(data["ncHEADER_PATH"]) != 1 or len(data["ncEOF_PATH"]) != 1
            or any(not p.strip() for p in paths) or len({p.casefold() for p in paths}) != len(paths)):
        raise ValueError("分块路径须非空、独立，头尾各一项")

    sizes = _sizes(data["ncTOOL_SIZE"], drawing, extended)
    if sizes != _order(sizes, drawing, extended):
        raise ValueError("ncTOOL_SIZE 特殊刀顺序、同径分组或刀径顺序未验证")
    partial = not drawing and not all(size in sizes for size in _SPECIAL)
    raw = data["ncTOOL_SIZE"]
    paired = not drawing and any(second in raw for _, second in _PAIRED_SLOTS)
    if slot_reference is not None:
        expected_hits = Counter()
        for (_, _, size, _), hits in _slot_counts(slot_reference, extended and not drawing).items():
            expected_hits[size] += hits
        if (set(raw) != expected_hits.keys()
                or data["ncTOOL_HITS"] != tuple(str(expected_hits[s]) for s in raw)
                or data["ncTOOL_SLOT"] != tuple("yes" if s in _SLOT_PAIRS[1] else "no" for s in raw)):
            raise ValueError("补偿后输出刀组、槽标记或加工数与补偿前 TOOL 不符")
    elif paired:
        # 未加补偿时 1000 圆孔与槽共刀。半微米第二组槽仅实测了未加补偿这一种情况。
        if not extended or not any(
            set(raw) == {*_REBUILT_HOLES, "400", *pair}
            and data["ncTOOL_SLOT"] == tuple("yes" if size in pair else "no" for size in raw)
            for pair in _PAIRED_SLOTS
        ):
            raise ValueError("双槽输出刀组或槽标记与实测不符")
    _steps(data, drawing, allow_transform=extended and not drawing and not partial and not paired, bound=bound)
    if partial and any(value != "no" for value in data["ncTOOL_SLOT"]):
        raise ValueError("缺特殊刀试验仅核实过圆孔")
    header = ["M48", "METRIC,LZ", "VER,1", "FMAT,2"]
    for i, size in enumerate(sizes):
        slot = data["ncTOOL_SLOT"][i]
        if not paired and slot != "no" and not (
                extended and not drawing and slot == "yes" and size in (650, 1000, 1002, 1300)):
            raise ValueError(f"T{i + 1:02d} ncTOOL_SLOT 未验证")
        if data["ncTOOL_NUM"][i] != str(i + 1):
            raise ValueError("ncTOOL_NUM 须从 1 开始连续编号")
        _positive(data["ncTOOL_HITS"][i], "ncTOOL_HITS")
        mm = str((size / 1000).quantize(Decimal("0.001"), rounding=ROUND_HALF_EVEN))
        secondary = data["ncTOOL_SIZE2"][i]
        if drawing:
            # 第二列 mm 仅四位。两列各自量化后允许最后一位的半格差，不借它合并刀号。
            if (not re.fullmatch(r"[1-6]\.[0-9]{4}", secondary)
                    or abs(Decimal(secondary) * 1000 - size) > Decimal("0.05")):
                raise ValueError(f"T{i + 1:02d} 补强层两组刀径冲突")
        elif raw[i] in _HALF_SLOTS:
            if secondary != format(size / 1000, ".4f").lstrip("0"):
                raise ValueError(f"T{i + 1:02d} 半微米槽的两组刀径冲突")
            # 仅此处以精确的毫米数转双精度后格式化，可复现实测头块。未证实 LT 内部算法。
            mm = format(float(size / 1000), ".3f")
        elif secondary != mm.lstrip("0") + "0":
            raise ValueError(f"T{i + 1:02d} ncTOOL_SIZE2 与整数微米刀径冲突或格式未验证")
        header.append(f"T{i + 1:02d}C{mm}")
    header.extend(("DETECT,ON", "ATC,ON", "%", "G93X0Y0"))
    return ("\r\n".join(header) + "\r\n").encode("ascii"), b"M30\r\n"
