"""Drl lab fixture."""

from scripts.drl_hook_input import parse_hook_input
from scripts.drl_lab_machine import input_sha256
from xytd_cam.modules.drl.selection import PROTOTYPE_MACHINE


def _table():
    return parse_hook_input(f"""
set ncMACHINE = ({PROTOTYPE_MACHINE})
set ncLAYER = (f01_)
set ncSET = (f01_)
set ncTHICKNESS = (0)
set ncSHAPE = (hole hole hole hole)
set ncTYPE = (Plate Plate Nplate Plate)
set ncSIZE = (201 400 400 2010)
set ncTOUCH_COPPER = (no no no no)
set ncFLAG = (0 0 0 0)
set ncCOUNT = (1 2 3 4)
set ncSLOTLEN = (0 0 0 0)
set ncPLUS_TOL = (0 0 0 0)
set ncMINUS_TOL = (0 0 0 0)
set ncFINISH_SIZE = (201 400 -1 2010)
set ncDESIGNATOR = (.emp .emp .emp .emp)
""")


def _output():
    return parse_hook_input(f"""
set ncMACHINE = ({PROTOTYPE_MACHINE})
set ncLAYER = (f01_)
set ncSET = (f01_)
set ncNUM_STAGES = (1)
set ncNUM_SPLITS = (1)
set ncSTAGE = (1)
set ncSPLIT = (1)
set ncFORMAT = (Excellon2)
set ncZEROES = (trailing)
set ncINCREMENTAL = (no)
set ncREPETITIONS = (sr)
set ncUNITS = (mm)
set ncTOOL_UNITS = (mm)
set ncNF = (3.3)
set ncHEADER_PATH = (head)
set ncEOF_PATH = (tail)
set ncTOOL_NUM = (1 2 3)
set ncTOOL_SIZE = (201 2010 400)
set ncTOOL_SIZE2 = (.2010 2.0100 .4000)
set ncTOOL_MAX_HITS = (500 500 500)
set ncTOOL_HITS = (1 4 5)
set ncTOOL_SPEED = (300 300 300)
set ncTOOL_FEED = (84 84 84)
set ncTOOL_NIBBLE = (no no no)
set ncTOOL_SLOT = (no no no)
set ncTOOL_CHANGE = (a b c)
set ncTOOL_FINISH = (d e f)
set ncSR_NAME = (set set pnl)
set ncSERIAL = (1 2 3)
set ncSR_DX = (0.5 0.5 0)
set ncSR_DY = (0.5 4.5 0)
set ncSR_ANGLE = (0 0 0)
set ncSR_MIRROR = (0 0 0)
set ncSR_FULL = (0 0 0)
set ncSR_FLIP = (0 0 0)
""")


def _drawing(data):
    layer = ("fr4-1-2-f01_",)
    sizes = ("1399.79", "1399.82", "3000.17")
    if "ncSIZE" in data:
        return dict(data, ncLAYER=layer, ncSET=layer, ncSIZE=(*sizes, "3000.22"),
                    ncTYPE=("Plate",) * 4, ncFINISH_SIZE=("-1",) * 4)
    return dict(data, ncLAYER=layer, ncSET=layer, ncTOOL_SIZE=sizes,
                ncTOOL_SIZE2=("1.3998", "1.3998", "3.0002"), ncSR_NAME=("dwg",), ncSERIAL=("1",),
                **{k: ("0",) for k in data if k.startswith("ncSR_") and k != "ncSR_NAME"})


def _f01_table(sizes):
    count = len(sizes)
    non_plated = sizes.index("400") + 1
    data = {k: v[:1] * count if len(v) == 4 else v for k, v in _table().items()}
    return dict(data, ncSIZE=sizes,
                ncTYPE=tuple("Nplate" if i == non_plated else "Plate" for i in range(count)),
                ncFINISH_SIZE=tuple("-1" if size == "400" else size for size in sizes))


def _f01_output(sizes):
    count = len(sizes)
    data = {k: v[:1] * count if k.startswith("ncTOOL_") and len(v) == 3 else v
            for k, v in _output().items()}
    return dict(data, ncTOOL_SIZE=sizes,
                ncTOOL_SIZE2=tuple(f"{s[:-3]}.{s[-3:]}0" for s in sizes),
                ncTOOL_HITS=tuple("2" if s == "400" else "1" for s in sizes),
                ncTOOL_NUM=tuple(str(i + 1) for i in range(count)),
                ncTOOL_CHANGE=tuple(f"change{i}" for i in range(count)),
                ncTOOL_FINISH=tuple(f"finish{i}" for i in range(count)))


def _rebuilt_f01(slot, second="1300"):
    data = _f01_table(("201", "250", "400", "400", "1000", slot, second, "2000", "2010"))
    marker, finish = ("0", "1300") if second == "1300" else ("-1", "1270")
    return dict(data, ncSHAPE=("hole",) * 5 + ("slot", "slot", "hole", "hole"),
                ncSLOTLEN=("0",) * 5 + ("123.45", "6500", "0", "0"),
                ncFINISH_SIZE=("201", "250", marker, marker, "1000", "1000", finish, "2000", "2010"))


def _slot_trial():
    # 独立源 TOOL 的顺序与配刀顺序不同，两个 400 在输出阶段才合并计数。
    sizes = ("201", "250", "381", "400", "400", "1000", "1002", "1272", "2000", "2010")
    data = dict(_f01_table(sizes),
                ncSHAPE=("hole",) * 6 + ("slot", "slot", "hole", "hole"),
                ncCOUNT=tuple(map(str, range(1, 11))),
                ncSLOTLEN=("0",) * 6 + ("3456", "7890", "0", "0"),
                ncFINISH_SIZE=("201", "250", "381", "-1", "-1", "1000", "1000", "1270", "2000", "2010"))
    out = dict(_f01_output(("201", "2010", "250", "381", "400", "1000", "1002", "1272", "2000")),
               ncTOOL_SLOT=("no",) * 6 + ("yes", "yes", "no"),
               ncTOOL_HITS=("1", "10", "2", "3", "9", "6", "7", "8", "9"))
    reference = dict(gTOOLshape=data["ncSHAPE"][::-1], gTOOLcount=data["ncCOUNT"][::-1],
                     gTOOLdrill_size=("2010", "2000", "1270", "1000", "1000", "400", "400", "381", "250", "201"),
                     gTOOLfinish_size=("2010", "2000", "1270", "1000", "1000", "0", "0", "381", "250", "201"),
                     gTOOLtype=("plated",) * 5 + ("non_plated",) + ("plated",) * 4,
                     gTOOLtype2=("standard",) * 10, gTOOLnum=("",) * 10, gTOOLbit=("",) * 10, gTOOLuser_des=("",) * 10,
                     gTOOLmin_tol=("0",) * 10, gTOOLmax_tol=("0",) * 10, gTOOLslot_len=("0",) * 10)
    return data, out, reference


def _half_slot_trial(size, secondary):
    raw = _rebuilt_f01("1000", size)
    data = dict(raw, ncFINISH_SIZE=(*raw["ncFINISH_SIZE"][:6], size, "2000", "2010"))
    # 小于 1 mm 时，斜槽刀排在共用的 1000 圆槽刀之前。
    pair = (size, "1000") if secondary.startswith(".") else ("1000", size)
    out = _f01_output(("201", "2010", "250", "400", *pair, "2000"))
    return data, dict(out, ncTOOL_SLOT=("no",) * 4 + ("yes", "yes", "no"),
                      ncTOOL_SIZE2=tuple(secondary if s == size else v
                                         for s, v in zip(out["ncTOOL_SIZE"], out["ncTOOL_SIZE2"])))


def _lt_input(data):
    return input_sha256(dict(data, ncMACHINE=("lt_excellon",)))


def _panel(names, angles):
    n = len(names) + 1
    return dict(_output(), ncSR_NAME=(*names, "pnl"), ncSR_ANGLE=(*angles, "0"),
                ncSERIAL=tuple(map(str, range(1, n + 1))), ncSR_MIRROR=("0",) * n, ncSR_FLIP=("0",) * n,
                ncSR_FULL=("0",) * n, ncSR_DX=(*("0.5",) * (n - 1), "0"),
                ncSR_DY=tuple(map(str, range(n - 1, -1, -1))))
