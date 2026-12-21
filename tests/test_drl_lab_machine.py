"""用合成的静态数组验证副本机台协议，不访问站点或真实分块。"""

import unittest

from scripts.drl_hook_input import parse_hook_input
from scripts.drl_lab_machine import input_sha256, output, table
from scripts.drl_station_baseline import _PATHS, _digest
from xytd_cam.core.drl_preflight import PROTOTYPE_MACHINE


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


class LabMachineTests(unittest.TestCase):
    def test_reference_binds_the_exact_call_excluding_machine_and_dynamic_paths(self):
        for fn, data in ((table, _table()), (output, _output())):
            baseline = {k: tuple(map(bool, v)) if k in _PATHS else v
                        for k, v in data.items() if k != "ncMACHINE"}
            expected = _digest(baseline)
            self.assertEqual(_lt_input(data), expected)
            self.assertEqual(fn(data, extended=True, reference_sha256=expected), fn(data))
            with self.assertRaises(ValueError):
                fn(data, reference_sha256=expected)
            for wrong in ("", 1, "0" * 64, expected.upper()):
                with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "摘要"):
                    fn(data, extended=True, reference_sha256=wrong)
            for other in (_drawing(data), dict(data, ncLAYER=("f02_",), ncSET=("f02_",))):
                with self.assertRaises(ValueError):
                    fn(other, extended=True, reference_sha256=_lt_input(other))
        original = _output()
        moved = dict(original, ncHEADER_PATH=("new",), ncTOOL_CHANGE=("first", "second", "third"))
        self.assertEqual(output(moved, extended=True, reference_sha256=_lt_input(original)), output(original))
        for change in (dict(ncTOOL_HITS=("2", "4", "5")), dict(ncSR_DX=("0.6", "0.5", "0"))):
            with self.assertRaisesRegex(ValueError, "摘要"):
                output(dict(original, **change), extended=True, reference_sha256=_lt_input(original))
        with self.assertRaisesRegex(ValueError, "分块路径"):
            output(dict(moved, ncHEADER_PATH=("first",)), extended=True, reference_sha256=_lt_input(original))
        for change in (dict(ncSET=("f01_+1",)), dict(ncCOUNT=("2", "1", "3", "4"))):
            with self.assertRaisesRegex(ValueError, "摘要"):
                table(dict(_table(), **change), extended=True, reference_sha256=_lt_input(_table()))
        data, _, ref = _slot_trial()
        with self.assertRaises(ValueError):
            table(data, extended=True, reference_sha256=_lt_input(data), slot_reference=ref)

    def test_single_tail_negative_finish_requires_exact_tool_group_count_and_reference(self):
        sizes = ("200", "201", "300", "400", "400", "1000", "2000", "2010")
        data = dict(_f01_table(sizes), ncFINISH_SIZE=("200", "201", "-1", "-1", "-1", "1000", "2000", "2010"))
        with self.assertRaises(ValueError):
            table(data, extended=True)
        rows = table(data, extended=True, reference_sha256=_lt_input(data)).splitlines()
        self.assertEqual([int(r.split()[12]) for r in rows], [3, 1, 4, 5, 5, 6, 7, 2])
        self.assertEqual(rows[2], b"3 300 n regular 300 85 machine 1 sep 500 3 300 4 4 400 ")
        for key, value in (("ncCOUNT", "2"), ("ncSIZE", "350"), ("ncTYPE", "Nplate"), ("ncSLOTLEN", "1")):
            bad = {**data, key: (*data[key][:2], value, *data[key][3:])}
            with self.subTest(key=key), self.assertRaises(ValueError):
                table(bad, extended=True, reference_sha256=_lt_input(bad))

    def test_independent_text_tool_requires_object_count_layout_and_reference(self):
        sizes = ("200", "201", "400", "900", "1000", "2000", "2010")
        data = dict(_f01_table(sizes), ncTYPE=("Plate", "Plate", "Nplate") + ("Plate",) * 4,
                    ncSHAPE=("hole", "hole", "text") + ("hole",) * 4,
                    ncFINISH_SIZE=("200", "201", "0", *sizes[3:]), ncSLOTLEN=("0", "0", "0.47") + ("0",) * 4)
        with self.assertRaises(ValueError):
            table(data, extended=True)
        rows = table(data, extended=True, reference_sha256=_lt_input(data)).splitlines()
        self.assertEqual(rows[2], b"3 400 n regular 300 85 machine 1 sep 500 3 400 4 4 400 ")
        for key, value in (("ncCOUNT", "188"), ("ncSLOTLEN", "0.45"), ("ncSLOTLEN", "0.48"),
                           ("ncSHAPE", "hole"), ("ncFINISH_SIZE", "-1")):
            bad = {**data, key: (*data[key][:2], value, *data[key][3:])}
            with self.subTest(key=key), self.assertRaises(ValueError):
                table(bad, extended=True, reference_sha256=_lt_input(bad))

    def test_independent_nonplated_tool_must_match_the_whole_round_group(self):
        sizes = ("150", "200", "201", "400", "1000", "2000", "2010")
        data = dict(_f01_table(sizes), ncTYPE=("Plate",) * 3 + ("Nplate",) + ("Plate",) * 3)
        with self.assertRaises(ValueError):
            table(data, extended=True)
        rows = table(data, extended=True, reference_sha256=_lt_input(data)).splitlines()
        self.assertEqual([int(r.split()[12]) for r in rows], [3, 4, 1, 5, 6, 7, 2])
        for key, value in (("ncSIZE", "100"), ("ncTYPE", "Nplate"), ("ncFINISH_SIZE", "-1")):
            bad = {**data, key: (value, *data[key][1:])}
            with self.subTest(key=key), self.assertRaises(ValueError):
                table(bad, extended=True, reference_sha256=_lt_input(bad))

    def test_negative_markers_cannot_be_transferred_to_partial_or_different_groups(self):
        for sizes, finish, ranks in (
            (("200", "201", "400", "400", "600", "900", "1000", "2000", "2010"),
             ("-1", "201", "-1", "-1", "-1", "-1", "1000", "2000", "2010"),
             [3, 1, 4, 4, 5, 6, 7, 8, 2]),
            (("201", "250", "400", "400", "1000", "2000", "2010"),
             ("201", "-1", "-1", "-1", "1000", "2000", "2010"), [1, 3, 4, 4, 5, 6, 2]),
            (("200", "201", "400", "400", "1000", "2000", "2010"),
             ("-1", "201", "-1", "-1", "1000", "2000", "2010"), [3, 1, 4, 4, 5, 6, 2]),
        ):
            data = dict(_f01_table(sizes), ncFINISH_SIZE=finish)
            with self.subTest(sizes=sizes):
                with self.assertRaises(ValueError):
                    table(data, extended=True)
                rows = table(data, extended=True, reference_sha256=_lt_input(data)).splitlines()
                self.assertEqual([int(r.split()[12]) for r in rows], ranks)
                changed = dict(data, ncFINISH_SIZE=(*finish[:-2], "-1", "2010"))
                partial = {k: v[:-2] + v[-1:] if len(v) == len(sizes) else v for k, v in data.items()}
                for bad in (changed, partial):
                    with self.assertRaises(ValueError):
                        table(bad, extended=True, reference_sha256=_lt_input(bad))

    def test_additional_arrays_require_independent_reference_and_observed_rotation(self):
        for names, angles in (
            (("set1", "set2"), ("0", "0")),
            (("set", "set"), ("0", "180")),
            (("set",) * 12, ("90",) * 12),
            (("edit",) * 12, ("0",) * 12),
            (("edit",) * 608, ("90",) * 608),
        ):
            data = _panel(names, angles)
            with self.subTest(names=names[:2], count=len(names)):
                with self.assertRaises(ValueError):
                    output(data, extended=True)
                self.assertEqual(output(data, extended=True, reference_sha256=_lt_input(data)), output(_output()))
        for names, angles in (
            (("set2", "set1"), ("0", "0")),
            (("set1", "set2"), ("90", "90")),
            (("set", "set"), ("180", "0")),
            (("set",) * 11, ("90",) * 11),
            (("edit",) * 12, ("90",) * 12),
            (("edit",) * 608, ("0",) * 608),
        ):
            bad = _panel(names, angles)
            with self.subTest(names=names[:2], count=len(names)), self.assertRaises(ValueError):
                output(bad, extended=True, reference_sha256=_lt_input(bad))
        data = _panel(("edit",) * 608, ("90",) * 608)
        for key, value in (("ncSR_ANGLE", "180"), ("ncSR_NAME", "set"), ("ncSR_MIRROR", "1"),
                           ("ncSERIAL", "2"), ("ncSR_DX", "-1"), ("ncSR_FULL", "1")):
            bad = {**data, key: (value, *data[key][1:])}
            with self.subTest(key=key), self.assertRaises(ValueError):
                output(bad, extended=True, reference_sha256=_lt_input(bad))

    def test_second_layer_trial_requires_explicit_extension_and_matching_ncset(self):
        for fn, source in ((table, _table()), (output, _output())):
            second = dict(source, ncLAYER=("f02_",), ncSET=("f02_",))
            with self.assertRaises(ValueError):
                fn(second)
            with self.assertRaises(ValueError):
                fn(dict(second, ncSET=("f01_",)), extended=True)
            self.assertEqual(fn(second, extended=True), fn(source, extended=True))

    def test_fractional_sizes_keep_separate_ranks_before_header_rounding(self):
        data = _drawing(_table())
        with self.assertRaises(ValueError):
            table(data)
        rows = table(data, extended=True).splitlines()
        for i, value in enumerate(data["ncSIZE"], 1):
            self.assertEqual(rows[i - 1],
                             f"{i} {value} n regular 300 85 machine 1 sep 500 {i} {value} {i} {i} 400 ".encode())
        swapped = dict(data, ncSIZE=("1399.82", "1399.79", "3000.22", "3000.17"),
                       ncSET=("fr4-1-2-f01_+1",))
        self.assertEqual([r.split()[12] for r in table(swapped, extended=True).splitlines()],
                         [b"2", b"1", b"4", b"3"])
        data = _drawing(_output())
        with self.assertRaises(ValueError):
            output(data)
        self.assertIn(b"T01C1.400\r\nT02C1.400\r\nT03C3.000\r\n", output(data, extended=True)[0])

    def test_drawing_rejects_ambiguous_or_unverified_inputs(self):
        data = _drawing(_table())
        for size in ("1399.790", "1399.82", "1399.50", "2010", "201", "6001", "NaN", "1.4e3", "01399"):
            with self.subTest(size=size), self.assertRaises(ValueError):
                table(dict(data, ncSIZE=(size, *data["ncSIZE"][1:])), extended=True)
        for change in ({"ncSET": ("f01_",)}, {"ncLAYER": ("f01_",), "ncSET": ("f01_",)},
                       {"ncTYPE": ("Nplate",) * 4}, {"ncSHAPE": ("slot",) * 4},
                       {"ncFINISH_SIZE": data["ncSIZE"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                table(dict(data, **change), extended=True)
        data = _drawing(_output())
        for change in ({"ncSR_NAME": ("pnl",)}, {"ncTOOL_SIZE": ("1399.82", "1399.79", "3000.17")},
                       {"ncTOOL_SIZE2": ("1.3999", "1.3998", "3.0002")}, {"ncSET": ("fr4-1-2-f01_+1",)},
                       {"ncTOOL_SIZE": ("1399.5", "1399.82", "3000.17"),
                        "ncTOOL_SIZE2": ("1.3995", "1.3998", "3.0002")}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                output(dict(data, **change), extended=True)

    def test_observed_half_micron_tool_keeps_its_rank_and_three_decimal_header(self):
        layer = ("fr4-3-f01_",)
        sizes = ("1500.45", "1500.48", "1500.5")
        data = dict(_drawing(_table()), ncLAYER=layer, ncSET=layer, ncSIZE=(*sizes, "3000.2"))
        self.assertEqual(table(data, extended=True).splitlines()[2],
                         b"3 1500.5 n regular 300 85 machine 1 sep 500 3 1500.5 3 3 400 ")
        data = dict(_drawing(_output()), ncLAYER=layer, ncSET=layer, ncTOOL_SIZE=sizes,
                    ncTOOL_SIZE2=("1.5005",) * 3)
        self.assertIn(b"T01C1.500\r\nT02C1.500\r\nT03C1.500\r\n", output(data, extended=True)[0])

    def test_observed_half_micron_slots_keep_exact_rows_and_separate_header_precision(self):
        for raw, secondary, rank, header in (
            ("1333.5", "1.3335", 6, b"T06C1.333\r\n"),
            ("1206.5", "1.2065", 6, b"T06C1.206\r\n"),
            ("952.5", ".9525", 5, b"T05C0.953\r\n"),
            ("825.5", ".8255", 5, b"T05C0.826\r\n"),
        ):
            with self.subTest(size=raw):
                data, out = _half_slot_trial(raw, secondary)
                with self.assertRaises(ValueError):
                    table(data)
                with self.assertRaises(ValueError):
                    output(out)
                rows = table(data, extended=True).splitlines()
                self.assertEqual(rows[6].split()[11:14], [raw.encode(), str(rank).encode(), str(rank).encode()])
                self.assertEqual(rows[4].split()[12:], rows[5].split()[12:])
                self.assertIn(header, output(out, extended=True)[0])
                with self.assertRaisesRegex(ValueError, "半微米槽"):
                    sizes = list(out["ncTOOL_SIZE2"])
                    sizes[rank - 1] = secondary[:-1] + "0"
                    output(dict(out, ncTOOL_SIZE2=tuple(sizes)), extended=True)

    def test_half_slot_extension_rejects_unknown_sizes_finish_changes_and_transforms(self):
        for raw in ("1333.50", "1333.49", "1334.5", "1500.5"):
            with self.subTest(size=raw), self.assertRaises(ValueError):
                table(_half_slot_trial(raw, "1.3335")[0], extended=True)
        data, out = _half_slot_trial("1333.5", "1.3335")
        for field, index, value in (("ncSIZE", 5, "1002"), ("ncSIZE", 4, "1001"),
                                     ("ncFINISH_SIZE", 6, "1333"), ("ncFINISH_SIZE", 2, "0"),
                                     ("ncTYPE", 6, "Nplate"), ("ncSHAPE", 6, "hole")):
            values = data[field]
            with self.subTest(field=field, index=index), self.assertRaises(ValueError):
                table({**data, field: (*values[:index], value, *values[index + 1:])}, extended=True)
        for changes in ({"ncSR_MIRROR": ("1", "1", "0")}, {"ncSR_ANGLE": ("90", "90", "0")},
                        {"ncTOOL_SLOT": ("no",) * 7}, {"ncTOOL_SLOT": ("no",) * 4 + ("yes", "no", "no")}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                output(dict(out, **changes), extended=True)

    def test_mixed_holes_and_slots_preserve_rows_and_share_rank(self):
        d = dict(_table(), ncTYPE=("Plate",) * 4, ncSIZE=("201", "1000", "1000", "2010"),
                 ncFINISH_SIZE=("201", "1000", "1000", "2010"), ncSHAPE=("hole", "hole", "slot", "hole"),
                 ncSLOTLEN=("0", "0", "1245.78", "0"))
        with self.assertRaises(ValueError):
            table(d)
        rows = table(d, extended=True).splitlines()
        self.assertEqual(rows[2], b"3 1000 n regular 300 85 machine 1 sep 500 3 1000 3 3 400 ")
        self.assertEqual(rows[1].split()[12:], rows[2].split()[12:])
        for length in ("", "0", "1e2", "-1", "123.456", "NaN"):
            with self.subTest(length=length), self.assertRaises(ValueError):
                table(dict(d, ncSLOTLEN=("0", "0", length, "0")), extended=True)
        for size, mm, finish in (("650", ".6500", "-1"), ("1300", "1.3000", "1300")):
            t = dict(d, ncSIZE=("201", "400", size, "2010"), ncFINISH_SIZE=("201", "400", finish, "2010"))
            self.assertEqual(table(t, extended=True).splitlines()[2].split()[12], b"4")
            data = dict(_output(), ncTOOL_SLOT=("no", "no", "yes"), ncTOOL_SIZE=("201", "2010", size),
                        ncTOOL_SIZE2=(".2010", "2.0100", mm))
            with self.assertRaises(ValueError):
                output(data)
            self.assertIn(b"T03C" + mm[:-1].rjust(5, "0").encode() + b"\r\n", output(data, extended=True)[0])
        with self.assertRaises(ValueError):
            output(dict(_output(), ncTOOL_SLOT=("no", "no", "yes")), extended=True)

    def test_slot_drill_and_finish_differ_without_losing_the_round_tool(self):
        data = dict(_table(), ncTYPE=("Plate",) * 4, ncSIZE=("201", "1000", "1002", "2010"),
                    ncSHAPE=("hole", "hole", "slot", "hole"), ncSLOTLEN=("0", "0", "234.56", "0"),
                    ncFINISH_SIZE=("201", "1000", "1000", "2010"))
        with self.assertRaises(ValueError):
            table(data)
        rows = table(data, extended=True)
        self.assertEqual(rows.splitlines()[1].split()[12:14], [b"3", b"3"])
        self.assertEqual(rows.splitlines()[2], b"3 1002 n regular 300 85 machine 1 sep 500 3 1002 4 4 400 ")
        self.assertEqual(rows, table(dict(data, ncFINISH_SIZE=data["ncSIZE"]), extended=True))
        for drill, finish in (("1002", "1001"), ("1002", "-1"), ("1302", "1300"), ("1000", "1002")):
            with self.subTest(drill=drill, finish=finish), self.assertRaises(ValueError):
                table(dict(data, ncSIZE=("201", "1000", drill, "2010"),
                           ncFINISH_SIZE=("201", "1000", finish, "2010")), extended=True)
        out = dict(_f01_output(("201", "2010", "1000", "1002")), ncTOOL_SLOT=("no", "no", "no", "yes"))
        self.assertIn(b"T03C1.000\r\nT04C1.002\r\n", output(out, extended=True)[0])
        with self.assertRaises(ValueError):
            output(out)
        with self.assertRaises(ValueError):
            output(dict(out, ncTOOL_SIZE2=(".2010", "2.0100", "1.0000", "1.0000")), extended=True)

    def test_rebuilt_f01_zero_finish_keeps_both_400_rows_and_slot_ranks(self):
        for slot, rank in (("1000", 5), ("1002", 6)):
            data = _rebuilt_f01(slot)
            previous = dict(data, ncFINISH_SIZE=("201", "250", "-1", "-1", *data["ncFINISH_SIZE"][4:]))
            with self.subTest(slot=slot):
                with self.assertRaises(ValueError):
                    table(data)
                for ncset in ("f01_", "f01_+1"):
                    result = table(dict(data, ncSET=(ncset,)), extended=True)
                    self.assertEqual(result, table(dict(previous, ncSET=(ncset,)), extended=True))
                    rows = result.splitlines()
                    self.assertEqual(rows[2:4], [
                        b"3 400 n regular 300 85 machine 1 sep 500 3 400 4 4 400 ",
                        b"4 400 n regular 300 85 machine 1 sep 500 4 400 4 4 400 "])
                    self.assertEqual(rows[5].split()[12:14], [str(rank).encode()] * 2)

    def test_rebuilt_f01_zero_finish_requires_the_whole_observed_group(self):
        data = _rebuilt_f01("1002")
        for key, index, value in (
            ("ncFINISH_SIZE", 2, "-1"), ("ncFINISH_SIZE", 3, "-1"), ("ncFINISH_SIZE", 5, "1002"),
            ("ncTYPE", 3, "Plate"), ("ncSLOTLEN", 2, "1"), ("ncSLOTLEN", 5, "0"),
        ):
            values = data[key]
            with self.subTest(key=key, index=index), self.assertRaises(ValueError):
                table({**data, key: (*values[:index], value, *values[index + 1:])}, extended=True)
        for i in range(len(data["ncSIZE"])):
            with self.subTest(missing=i), self.assertRaises(ValueError):
                table({k: v[:i] + v[i + 1:] if len(v) > 1 else v for k, v in data.items()}, extended=True)
        extra = {k: v + v[:1] if len(v) > 1 else v for k, v in data.items()}
        for size in ("201", "350"):
            with self.subTest(extra=size), self.assertRaises(ValueError):
                table(dict(extra, ncSIZE=(*data["ncSIZE"], size),
                           ncFINISH_SIZE=(*data["ncFINISH_SIZE"], size)), extended=True)
        # 错用汇总行号重建的反例，201 槽取代了第一组槽，仍存在 400 的两条零成品径。
        wrong = _f01_table(("201", "201", "250", "400", "400", "1000", "1300", "2000", "2010"))
        with self.assertRaises(ValueError):
            table(dict(wrong, ncSHAPE=("hole", "slot", "hole", "hole", "hole", "hole", "slot", "hole", "hole"),
                       ncSLOTLEN=("0", "6500", "0", "0", "0", "0", "123.45", "0", "0"),
                       ncFINISH_SIZE=("201", "201", "250", "0", "0", "1000", "1300", "2000", "2010")),
                  extended=True)

    def test_two_slot_diameters_share_or_split_the_1000_round_tool(self):
        for first, second, rank, declarations in (
            ("1000", "1270", 5, b"T05C1.000\r\nT06C1.270\r\nT07C2.000\r\n"),
            ("1002", "1272", 6, b"T05C1.000\r\nT06C1.002\r\nT07C1.272\r\nT08C2.000\r\n"),
        ):
            with self.subTest(first=first, second=second):
                data = _rebuilt_f01(first, second)
                with self.assertRaises(ValueError):
                    table(data)
                for ncset in ("f01_", "f01_+1"):
                    rows = table(dict(data, ncSET=(ncset,)), extended=True).splitlines()
                    self.assertEqual(len(rows), 9)
                    for i, number in ((4, 5), (5, rank), (6, rank + 1)):
                        self.assertEqual(rows[i].split()[11:14],
                                         [data["ncSIZE"][i].encode(), str(number).encode(), str(number).encode()])
                sizes = ("201", "2010", "250", "400") + (("1000",) if rank == 6 else ()) + (first, second, "2000")
                flags = ("no",) * (rank - 1) + ("yes", "yes", "no")
                out = dict(_f01_output(sizes), ncTOOL_SLOT=flags)
                with self.assertRaises(ValueError):
                    output(out)
                self.assertIn(declarations, output(out, extended=True)[0])
                for change in ({"ncSR_ANGLE": ("90", "90", "0")}, {"ncSR_MIRROR": ("1", "1", "0")},
                               {"ncTOOL_SLOT": ("no",) * len(sizes)},
                               {"ncTOOL_SLOT": (*flags[:-2], "no", "no")},
                               {"ncTOOL_SLOT": (*flags[:-3], "no", "yes", "no")}):
                    with self.subTest(change=change), self.assertRaises(ValueError):
                        output(dict(out, **change), extended=True)

    def test_two_slot_groups_reject_mixed_compensation_and_misassigned_tools(self):
        for pair in (("1000", "1272"), ("1002", "1270")):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                table(_rebuilt_f01(*pair), extended=True)
        data = _rebuilt_f01("1002", "1272")
        # 保留 1272，逐项移除同组关联行。第二槽改成圆孔也不能放行。
        with self.assertRaises(ValueError):
            table(dict(data, ncSHAPE=("hole",) * 5 + ("slot", "hole", "hole", "hole"),
                       ncSLOTLEN=("0",) * 5 + ("123.45", "0", "0", "0"),
                       ncFINISH_SIZE=(*data["ncFINISH_SIZE"][:6], "1272", "2000", "2010")), extended=True)
        for i in (0, 1, 2, 3, 4, 5, 7, 8):
            with self.subTest(missing=i), self.assertRaises(ValueError):
                table({k: v[:i] + v[i + 1:] if len(v) > 1 else v for k, v in data.items()}, extended=True)
        for i, finish in ((2, "0"), (3, "0"), (5, "1002"), (6, "1272")):
            values = data["ncFINISH_SIZE"]
            with self.subTest(i=i), self.assertRaises(ValueError):
                table(dict(data, ncFINISH_SIZE=(*values[:i], finish, *values[i + 1:])), extended=True)
        # 两槽被分到 1270、1272，并把 1002 分给了圆孔。
        wrong = _f01_table(("201", "250", "400", "400", "1000", "1002", "1270", "1272", "2000", "2010"))
        with self.assertRaises(ValueError):
            table(dict(wrong, ncSHAPE=("hole",) * 6 + ("slot", "slot", "hole", "hole"),
                       ncSLOTLEN=("0",) * 6 + ("6500", "123.45", "0", "0"),
                       ncFINISH_SIZE=(*wrong["ncFINISH_SIZE"][:7], "1270", "2000", "2010")), extended=True)
        for sizes in (("201", "2010", "250", "400", "1000", "1002", "1270", "1272", "2000"),
                      ("201", "2010", "250", "400", "1000", "1272", "2000"),
                      ("201", "2010", "400", "1000", "1270", "2000")):
            with self.subTest(sizes=sizes), self.assertRaises(ValueError):
                output(dict(_f01_output(sizes), ncTOOL_SLOT=("no",) * (len(sizes) - 3) + ("yes", "yes", "no")),
                       extended=True)

    def test_extra_round_tool_needs_independent_counts_before_slot_compensation(self):
        data, out, ref = _slot_trial()
        rows = table(data, extended=True, slot_reference=ref).splitlines()
        self.assertEqual([int(r.split()[12]) for r in rows], [1, 3, 4, 5, 5, 6, 7, 8, 9, 2])
        header, tail = output(out, extended=True, slot_reference=ref)
        self.assertIn(b"T03C0.250\r\nT04C0.381\r\nT05C0.400\r\nT06C1.000\r\nT07C1.002\r\nT08C1.272\r\n", header)
        self.assertEqual(tail, b"M30\r\n")
        for func, fields, key, pos in ((table, data, "ncCOUNT", 1), (output, out, "ncTOOL_HITS", 2)):
            with self.subTest(field=key):
                values = list(fields[key])
                values[pos], values[pos + 1] = values[pos + 1], values[pos]
                with self.assertRaisesRegex(ValueError, "加工数"):
                    func({**fields, key: tuple(values)}, extended=True, slot_reference=ref)
                with self.assertRaises(ValueError):
                    func(fields, extended=True)
                with self.assertRaises(ValueError):
                    func(fields, slot_reference=ref)
        with self.assertRaises(ValueError):
            output(dict(out, ncTOOL_SLOT=("no",) * 9), extended=True, slot_reference=ref)
        with self.assertRaises(ValueError):
            output(dict(out, ncSR_MIRROR=("1", "1", "0")), extended=True, slot_reference=ref)

    def test_slot_reference_cannot_be_replaced_by_an_adjusted_or_partial_tool_report(self):
        data, out, ref = _slot_trial()
        for name, i, value in (("gTOOLnum", 2, "3"), ("gTOOLtype", 5, "plated"), ("gTOOLcount", 4, "0"),
                               ("gTOOLdrill_size", 2, "1272"), ("gTOOLfinish_size", 2, "1272")):
            values = ref[name]
            bad = {**ref, name: (*values[:i], value, *values[i + 1:])}
            with self.subTest(name=name), self.assertRaises(ValueError):
                table(data, extended=True, slot_reference=bad)
        for bad in ({}, {k: v[1:] for k, v in ref.items()}, dict(ref, gTOOLcount=("1",))):
            with self.assertRaises(ValueError):
                output(out, extended=True, slot_reference=bad)

    def test_one_text_object_uses_the_round_hole_rank_without_expanding_hits(self):
        data = dict(_table(), ncSHAPE=("hole", "hole", "text", "hole"),
                    ncSLOTLEN=("0", "0", "0.45", "0"), ncCOUNT=("3", "1", "1", "2"),
                    ncFINISH_SIZE=("201", "-1", "0", "2010"))
        with self.assertRaises(ValueError):
            table(data)
        rows = table(data, extended=True).splitlines()
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[2], b"3 400 n regular 300 85 machine 1 sep 500 3 400 3 3 400 ")
        self.assertEqual(rows[1].split()[12:14], rows[2].split()[12:14])
        alone = {k: v[:1] + v[2:] if len(v) == 4 else v for k, v in data.items()}
        with self.assertRaisesRegex(ValueError, "单独"):
            table(alone, extended=True)
        for field, value in (("ncTYPE", "Plate"), ("ncSLOTLEN", "0"), ("ncCOUNT", "182"),
                             ("ncSIZE", "401"), ("ncFINISH_SIZE", "-1"), ("ncSHAPE", "hole")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                table({**data, field: (*data[field][:2], value, data[field][3])}, extended=True)

    def test_child_step_transform_is_not_a_registration_or_a_full_sr_block(self):
        base = _output()
        for field, value in (("ncSR_MIRROR", "1"), ("ncSR_ANGLE", "90")):
            data = {**base, field: (value, value, "0")}
            with self.subTest(field=field):
                self.assertEqual(output(data, extended=True), output(base))
                with self.assertRaises(ValueError):
                    output(data)
            for change in ({field: (value, "0", "0")}, {field: (value,) * 3},
                           {"ncSR_MIRROR": ("1", "1", "0"), "ncSR_ANGLE": ("90", "90", "0")},
                           {"ncSR_FULL": ("1", "1", "0")}, {"ncSR_FLIP": ("1", "1", "0")},
                           {"ncSR_ANGLE": ("45", "45", "0")}):
                with self.subTest(field=field, change=change), self.assertRaises(ValueError):
                    output({**data, **change}, extended=True)
        with self.assertRaises(ValueError):
            output(dict(_drawing(base), ncSR_MIRROR=("1",)), extended=True)

    def test_negative_finish_is_only_a_marker_for_known_drill_sizes(self):
        for size in ("400", "1020", "2490", "350"):
            d = dict(_table(), ncTYPE=("Plate",) * 4, ncSIZE=("201", size, "500", "2010"),
                     ncFINISH_SIZE=("201", "-1", "500", "2010"))
            with self.assertRaises(ValueError):
                table(d)
            if size == "350":
                with self.assertRaises(ValueError):
                    table(d, extended=True)
            else:
                self.assertEqual(table(d, extended=True).splitlines()[1].split()[1], size.encode())

    def test_table_keeps_input_lines_even_when_two_types_share_one_size(self):
        data = _table()
        expected = (
            b"1 201 n regular 300 85 machine 1 sep 500 1 201 1 1 400 \r\n"
            b"2 400 n regular 300 85 machine 1 sep 500 2 400 3 3 400 \r\n"
            b"3 400 n regular 300 85 machine 1 sep 500 3 400 3 3 400 \r\n"
            b"4 2010 n regular 300 85 machine 1 sep 500 4 2010 2 2 400 \r\n"
        )
        self.assertEqual(table(data), expected)
        self.assertEqual(table(dict(data, ncSET=("f01_+1",))), expected)
        self.assertEqual(data, _table())

    def test_rank_uses_numeric_size_after_special_pair(self):
        data = dict(_table(), ncTYPE=("Plate",) * 4,
                    ncSIZE=("1000", "201", "240", "2010"), ncFINISH_SIZE=("1000", "201", "240", "2010"))
        self.assertEqual([line.split()[12:14] for line in table(data).splitlines()],
                         [[b"4", b"4"], [b"1", b"1"], [b"3", b"3"], [b"2", b"2"]])

    def test_f01_missing_special_tools_keep_original_rows_and_use_contiguous_ranks(self):
        for sizes, ranks, ordered in (
            (("200", "201", "400", "400", "1000", "2000"), (2, 1, 3, 3, 4, 5),
             ("201", "200", "400", "1000", "2000")),
            (("200", "400", "400", "1000", "2000", "2010"), (2, 3, 3, 4, 5, 1),
             ("2010", "200", "400", "1000", "2000")),
            (("200", "400", "400", "1000", "2000"), (1, 2, 2, 3, 4),
             ("200", "400", "1000", "2000")),
        ):
            with self.subTest(sizes=sizes):
                data = _f01_table(sizes)
                with self.assertRaises(ValueError):
                    table(data)
                expected = "".join(
                    f"{i} {size} n regular 300 85 machine 1 sep 500 {i} {size} {rank} {rank} 400 \r\n"
                    for i, (size, rank) in enumerate(zip(sizes, ranks), 1)
                ).encode("ascii")
                for ncset in ("f01_", "f01_+1"):
                    self.assertEqual(table(dict(data, ncSET=(ncset,)), extended=True), expected)
                data = _f01_output(ordered)
                with self.assertRaises(ValueError):
                    output(data)
                declarations = "".join(f"T{i:02d}C{int(s) // 1000}.{int(s) % 1000:03d}\r\n"
                                       for i, s in enumerate(ordered, 1))
                self.assertEqual(output(data, extended=True), (
                    b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\n" + declarations.encode("ascii")
                    + b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n", b"M30\r\n"))
                with self.assertRaises(ValueError):
                    output(_f01_output((ordered[1], ordered[0], *ordered[2:])), extended=True)

    def test_f01_missing_special_tools_do_not_enable_other_groups_or_slots(self):
        sizes = ("200", "400", "400", "1000", "2000", "2010")
        data = _f01_table(sizes)
        for change in ({"ncFINISH_SIZE": ("200", "400", "-1", "1000", "2000", "2010")},
                       {"ncFINISH_SIZE": ("200", "-1", "400", "1000", "2000", "2010")},
                       {"ncFINISH_SIZE": ("200", "-1", "-1", "998", "2000", "2010")},
                       {"ncSHAPE": ("hole", "hole", "hole", "slot", "hole", "hole"),
                        "ncSLOTLEN": ("0", "0", "0", "10", "0", "0")}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                table(dict(data, **change), extended=True)
        with self.assertRaises(ValueError):
            table(_f01_table(("250", *sizes[1:])), extended=True)
        with self.assertRaises(ValueError):
            table({k: v[:2] + v[3:] if len(v) == len(sizes) else v for k, v in data.items()}, extended=True)
        with self.assertRaises(ValueError):
            output(_f01_output(("2010", "250", "400", "1000", "2000")), extended=True)
        with self.assertRaises(ValueError):
            output(dict(_f01_output(("2010", "200", "400", "1000", "2000")),
                        ncTOOL_SLOT=("no", "no", "no", "yes", "no")), extended=True)
        with self.assertRaises(ValueError):
            output(dict(_f01_output(("200", "400", "1000", "2000")),
                        ncSR_MIRROR=("1", "1", "0")), extended=True)

    def test_only_header_and_eof_are_returned(self):
        data = _output()
        self.assertEqual(output(data), (
            b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.201\r\nT02C2.010\r\n"
            b"T03C0.400\r\nDETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n", b"M30\r\n"))
        self.assertEqual(data, _output())

    def test_field_set_machine_and_shape_are_mandatory(self):
        for call, data in ((table, _table()), (output, _output())):
            for name in data:
                with self.subTest(call=call.__name__, missing=name), self.assertRaises(ValueError):
                    call({key: values for key, values in data.items() if key != name})
                with self.subTest(call=call.__name__, extra=name), self.assertRaises(ValueError):
                    call({**data, name: data[name] + ("1",)})
            for change in ({"ncMACHINE": ("lt_excellon",)}, {"ncMACHINE": ("default_excellon",)},
                           {"ncOTHER": ("1",)}, {"ncLAYER": ("other",)}, {"ncSET": ("f01_+2",)},
                           {"ncMACHINE": [PROTOTYPE_MACHINE]}, {"ncLAYER": (None,)}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    call({**data, **change})

    def test_table_rejects_unverified_rows_without_rounding_or_regrouping(self):
        data = _table()
        for name, raw in (("ncSIZE", "201.0"), ("ncSIZE", "0201"), ("ncSIZE", "0"),
                          ("ncSHAPE", "slot"), ("ncTYPE", "Blind"), ("ncCOUNT", "0"),
                          ("ncTHICKNESS", "1"), ("ncTOUCH_COPPER", "yes"), ("ncSLOTLEN", "50"),
                          ("ncFLAG", "1"), ("ncPLUS_TOL", "1"), ("ncMINUS_TOL", "-1"),
                          ("ncFINISH_SIZE", "-1"), ("ncDESIGNATOR", "x")):
            with self.subTest(name=name, raw=raw), self.assertRaises(ValueError):
                table({**data, name: (raw,) + data[name][1:]})
        for change in (
            {"ncSIZE": ("200", "400", "400", "2010"), "ncFINISH_SIZE": ("200", "400", "-1", "2010")},
            {"ncSIZE": ("201", "400", "400", "1000"), "ncFINISH_SIZE": ("201", "400", "-1", "1000")},
            {"ncSIZE": ("201", "350", "400", "2010"), "ncFINISH_SIZE": ("201", "350", "-1", "2010")},
            {"ncSIZE": ("201", "400", "500", "2010")},
            {"ncTYPE": ("Plate",) * 4, "ncFINISH_SIZE": data["ncSIZE"]},
            {"ncTYPE": ("Plate",) * 4, "ncSIZE": ("201", "400", "6001", "2010"),
             "ncFINISH_SIZE": ("201", "400", "6001", "2010")},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                table({**data, **change})

    def test_output_rejects_conflicting_format_tool_and_sr_fields(self):
        data = _output()
        for name, raw in (("ncSTAGE", "2"), ("ncNUM_SPLITS", "2"), ("ncUNITS", "inch"),
                          ("ncTOOL_UNITS", "mil"), ("ncINCREMENTAL", "yes"), ("ncFORMAT", "Excellon"),
                          ("ncNF", "2.4"), ("ncTOOL_SIZE", "201.0"), ("ncTOOL_SIZE2", ".2011"),
                          ("ncTOOL_NUM", "2"), ("ncTOOL_HITS", "0"), ("ncTOOL_FEED", "85"),
                          ("ncTOOL_NIBBLE", "yes"), ("ncTOOL_SLOT", "yes"), ("ncSR_ANGLE", "90"),
                          ("ncSR_MIRROR", "1"), ("ncSR_FLIP", "1"), ("ncSR_FULL", "1"),
                          ("ncSERIAL", "2"), ("ncSR_DX", "nan"), ("ncSR_NAME", "other"),
                          ("ncHEADER_PATH", ""), ("ncEOF_PATH", "HEAD"), ("ncTOOL_CHANGE", "tail"),
                          ("ncTOOL_FINISH", " ")):
            with self.subTest(name=name, raw=raw), self.assertRaises(ValueError):
                output({**data, name: (raw,) + data[name][1:]})
        for sizes, mm in ((("2010", "201", "400"), ("2.0100", ".2010", ".4000")),
                          (("201", "2010", "201"), (".2010", "2.0100", ".2010")),
                          (("200", "2010", "400"), (".2000", "2.0100", ".4000"))):
            with self.subTest(sizes=sizes), self.assertRaises(ValueError):
                output(dict(data, ncTOOL_SIZE=sizes, ncTOOL_SIZE2=mm))
