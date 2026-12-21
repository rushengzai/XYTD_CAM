"""Drl lab drawing cases."""

from scripts.drl_lab_machine import output, table
from scripts.drl_station_baseline import _digest, _PATHS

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


class _DrlLabDrawingCases:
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
