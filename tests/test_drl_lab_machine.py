"""用合成的静态数组验证副本机台协议，不访问站点或真实分块。"""

import unittest

from scripts.drl_hook_input import parse_hook_input
from scripts.drl_lab_machine import input_sha256, output, table
from scripts.drl_station_baseline import _PATHS, _digest
from xytd_cam.modules.drl.selection import PROTOTYPE_MACHINE

if __package__:
    from .drl_lab_fixture import (
        _drawing, _f01_output, _f01_table, _half_slot_trial, _lt_input, _output, _panel, _rebuilt_f01,
        _slot_trial, _table,
    )
else:
    from drl_lab_fixture import (
        _drawing, _f01_output, _f01_table, _half_slot_trial, _lt_input, _output, _panel, _rebuilt_f01,
        _slot_trial, _table,
    )
if __package__:
    from .drl_lab_drawing_cases import _DrlLabDrawingCases
else:
    from drl_lab_drawing_cases import _DrlLabDrawingCases


class LabMachineTests(_DrlLabDrawingCases, unittest.TestCase):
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
