"""常规双面板机台纯计算回归，输入仅用合成的 Genesis 字段。"""

import unittest

from xytd_cam.modules.drl.drl_machine import MACHINE, output, table

if __package__:
    from .drl_lab_fixture import _f01_output, _f01_table, _output, _panel, _table
else:
    from drl_lab_fixture import _f01_output, _f01_table, _output, _panel, _table


def _machine(data, **changes):
    return dict(data, ncMACHINE=(MACHINE,), **changes)


def _replace(data, key, index, value):
    values = data[key]
    return {**data, key: (*values[:index], value, *values[index + 1:])}


class IndependentMachineTests(unittest.TestCase):
    def test_table_rows_and_blocks_have_exact_wire_bytes(self):
        self.assertEqual(MACHINE, "xytd_excellon")
        for ncset in ("f01_", "f01_+1"):
            self.assertEqual(table(_machine(_table(), ncSET=(ncset,))), (
                b"1 201 n regular 300 85 machine 1 sep 500 1 201 1 1 400 \r\n"
                b"2 400 n regular 300 85 machine 1 sep 500 2 400 3 3 400 \r\n"
                b"3 400 n regular 300 85 machine 1 sep 500 3 400 3 3 400 \r\n"
                b"4 2010 n regular 300 85 machine 1 sep 500 4 2010 2 2 400 \r\n"))
        self.assertEqual(output(_machine(_output())), (
            b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.201\r\nT02C2.010\r\nT03C0.400\r\n"
            b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n", b"M30\r\n"))

    def test_unseen_sizes_keep_raw_rows_and_order_numerically(self):
        sizes = ("2305", "201", "137", "2010", "400", "400", "6000")
        data = _machine(_f01_table(sizes), ncCOUNT=("7", "4", "29", "3", "12", "13", "1"))
        rows = [x.split() for x in table(data).splitlines()]
        self.assertEqual([r[1].decode() for r in rows], list(sizes))
        self.assertEqual([int(r[12]) for r in rows], [5, 1, 3, 2, 4, 4, 6])
        self.assertTrue(all(r[12] == r[13] and len(r) == 15 for r in rows))
        head, _ = output(_machine(_f01_output(("201", "2010", "137", "400", "2305", "6000"))))
        self.assertIn(b"T03C0.137\r\nT04C0.400\r\nT05C2.305\r\nT06C6.000\r\n", head)

    def test_partial_special_pair_only_for_verified_round_group(self):
        for priority, first in ((("201",), b"0.201"), (("2010",), b"2.010"), ((), b"0.200")):
            raw = (*priority, "200", "400", "400", "1000", "2000")
            data = _machine(_f01_table(raw))
            self.assertEqual(len(table(data).splitlines()), len(raw))
            ordered = (*priority, "200", "400", "1000", "2000")
            head, _ = output(_machine(_f01_output(ordered)))
            self.assertEqual(head.splitlines()[4], b"T01C" + first)
            with self.assertRaises(ValueError):
                table(_machine(_f01_table((*raw, "2100"))))
            with self.assertRaises(ValueError):
                output(_machine(_f01_output((*ordered, "2100"))))
            with self.assertRaises(ValueError):
                output(_replace(_machine(_f01_output(ordered)), "ncTOOL_SLOT", len(ordered) - 2, "yes"))

    def test_slot_and_hole_share_only_the_actual_drill_size(self):
        for drill, rank in (("1000", b"3"), ("1002", b"4")):
            data = _machine(_table(), ncSIZE=("201", "1000", drill, "2010"),
                            ncFINISH_SIZE=("201", "1000", "1000", "2010"), ncTYPE=("Plate",) * 4,
                            ncSHAPE=("hole", "hole", "slot", "hole"), ncSLOTLEN=("0", "0", "123.45", "0"))
            rows = table(data).splitlines()
            self.assertEqual(rows[1].split()[12], b"3")
            self.assertEqual(rows[2].split()[12], rank)
            self.assertEqual(rows[2].split()[1], drill.encode())
            tools = ("201", "2010", "1000") if rank == b"3" else ("201", "2010", "1000", "1002")
            out = _machine(_f01_output(tools), ncTOOL_SLOT=("no",) * (len(tools) - 1) + ("yes",))
            self.assertIn(b"C1.000\r\n", output(out)[0])
            self.assertEqual(b"C1.002\r\n" in output(out)[0], drill == "1002")
            for key, value in (("ncSLOTLEN", "0"), ("ncTYPE", "Nplate"), ("ncSIZE", "1004"),
                               ("ncFINISH_SIZE", "1001"), ("ncSHAPE", "arc")):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    table(_replace(data, key, 2, value))

    def test_text_count_is_object_count_and_tail_row_is_kept(self):
        data = _machine(_table(), ncSHAPE=("hole", "hole", "text", "hole"),
                        ncCOUNT=("2", "1", "1", "3"), ncFINISH_SIZE=("201", "-1", "0", "2010"),
                        ncSLOTLEN=("0", "0", "0.45", "0"))
        rows = table(data).splitlines()
        self.assertEqual(rows[1].split()[12], rows[2].split()[12])
        for key, value in (("ncCOUNT", "182"), ("ncTYPE", "Plate"), ("ncSLOTLEN", "0.48"),
                           ("ncSLOTLEN", "0.47"), ("ncSIZE", "401"), ("ncFINISH_SIZE", "-1")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                table(_replace(data, key, 2, value))
        alone = {k: (v[0], *v[2:]) if len(v) == 4 else v for k, v in data.items()}
        with self.assertRaises(ValueError):
            table(alone)
        self.assertEqual(len(table(_replace(alone, "ncSLOTLEN", 1, "0.47")).splitlines()), 3)

    def test_invalid_finish_marker_does_not_guess_another_drill_size(self):
        data = _machine(_table(), ncTYPE=("Plate",) * 4, ncSIZE=("201", "300", "500", "2010"),
                        ncFINISH_SIZE=("201", "-1", "500", "2010"), ncCOUNT=("3", "1", "3", "5"))
        self.assertEqual(table(data).splitlines()[1].split()[1], b"300")
        for key, value in (("ncCOUNT", "2"), ("ncSIZE", "350"), ("ncFINISH_SIZE", "0")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                table(_replace(data, key, 1, value))

    def test_machine_layer_and_field_schema_are_strict(self):
        for fn, source in ((table, _table()), (output, _output())):
            data = _machine(source)
            for key, value in (("ncMACHINE", "lt_excellon"), ("ncMACHINE", "xytd_excellon_proto"),
                               ("ncMACHINE", MACHINE.upper()), ("ncLAYER", "f02_"), ("ncSET", "f02_")):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    fn(_replace(data, key, 0, value))
            for bad in (source, None, dict(data, ncSET=[]), dict(data, ncSET=()), dict(data, extra=("1",)),
                        dict(data, ncSET=(1,)), {k: v for k, v in data.items() if k != "ncSET"}):
                with self.assertRaises(ValueError):
                    fn(bad)

    def test_table_stops_on_unverified_process_or_ambiguous_grouping(self):
        data = _machine(_table())
        for key, value in (("ncSIZE", "201.0"), ("ncSIZE", "825.5"), ("ncSIZE", "0201"),
                           ("ncCOUNT", "0"), ("ncTYPE", "Blind"), ("ncTHICKNESS", "1"),
                           ("ncPLUS_TOL", "1"), ("ncMINUS_TOL", "1"), ("ncDESIGNATOR", ""),
                           ("ncFLAG", "1"), ("ncTOUCH_COPPER", "yes"), ("ncFINISH_SIZE", "-1")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                table(_replace(data, key, 0, value))
        for bad in (dict(data, ncTYPE=("Plate",) * 4, ncFINISH_SIZE=data["ncSIZE"]),
                    dict(data, ncCOUNT=("1",)), dict(data, ncSIZE=("201", "400", "400", "2010", "6001"))):
            with self.assertRaises(ValueError):
                table(bad)
        for tools in (("201", "2010", "6001"), ("201", "2010", *map(str, range(300, 398)))):
            with self.assertRaises(ValueError):
                output(_machine(_f01_output(tools)))

    def test_output_validates_units_sizes_order_and_paths(self):
        data = _machine(_output())
        for key, value in (("ncSET", "f01_+1"), ("ncTOOL_SIZE2", ".2011"), ("ncTOOL_NUM", "2"),
                           ("ncTOOL_FEED", "85"), ("ncTOOL_HITS", "0"), ("ncTOOL_NIBBLE", "yes"),
                           ("ncTOOL_SLOT", "yes"), ("ncUNITS", "inch"), ("ncINCREMENTAL", "yes"),
                           ("ncNUM_STAGES", "2"), ("ncNF", "2.4"), ("ncTOOL_CHANGE", "TAIL"),
                           ("ncHEADER_PATH", " "), ("ncEOF_PATH", "HEAD")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                output(_replace(data, key, 0, value))
        for tools in (("400", "201", "2010"), ("201", "2010", "400", "400")):
            with self.assertRaises(ValueError):
                output(_machine(_f01_output(tools)))

    def test_panel_offsets_and_rotation_do_not_change_blocks(self):
        data = _machine(_output())
        for names, angles in ((("set1", "set2"), ("0", "0")), (("set", "set"), ("0", "180")),
                              (("edit",) * 12, ("0",) * 12), (("set",) * 12, ("90",) * 12)):
            self.assertEqual(output(_machine(_panel(names, angles))), output(data))
        for key, value in (("ncSR_NAME", "dwg"), ("ncSR_ANGLE", "45"), ("ncSR_MIRROR", "1"),
                           ("ncSR_DX", "-1"), ("ncSR_DY", "nan"), ("ncSERIAL", "2"), ("ncSR_FULL", "1")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                output(_replace(data, key, 0, value))
        with self.assertRaises(ValueError):
            output(_replace(data, "ncSR_DY", 2, "1"))
