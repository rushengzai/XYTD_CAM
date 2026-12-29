"""原始钻径分组的独立回归。毫米三位小数显示相同的刀仍须按原径逐号核对。"""

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from xytd_cam.modules.drl.drl_machine import MACHINE, hundredths, output, table
from xytd_cam.modules.drl.machine_runtime import (
    bind_rounds, check_precise_order, machine_cycle, precise_groups, verify_groups,
)
from xytd_cam.modules.drl.drl_machine_hook import LOCK, _source, execute
from tests.temp_paths import temp_dir

if __package__:
    from .drl_lab_fixture import _f01_output, _table
else:
    from drl_lab_fixture import _f01_output, _table


def _sample(slots):
    # TOOL、Hook 原行与最终刀序刻意不同，后两把刀都应单独保留。
    a, b = ("501.88", "502.13") if slots else ("2000", "2000.2")
    shape = "slot" if slots else "hole"
    symbols = ("oval1480.52x501.88", "oval1482.98x502.13") if slots else ("r2000", "r2000.2")
    tools = f"""set gTOOLnum=('' '' '' '')
set gTOOLcount=(1 2 1 1)
set gTOOLshape=(hole {shape} hole {shape})
set gTOOLtype=(plated plated plated plated)
set gTOOLtype2=(standard standard standard standard)
set gTOOLdrill_size=(2010 {b} 201 {a})
set gTOOLfinish_size=(2010 0 201 0)
set gTOOLmin_tol=(0 0 0 0)
set gTOOLmax_tol=(0 0 0 0)
"""
    features = f"""### Layer - f01_ features data ###
#P 1 1 r201 P 1 0 N
#P 2 2 {symbols[0]} P 2 90 N;.drill=plated
#P 3 3 {symbols[1]} P 3 90 N;.drill=plated
#P 4 4 {symbols[1]} P 3 90 N;.drill=plated
#P 5 5 r2010 P 4 0 N
"""
    nc = f"""set ncrepTOOL=(1 2 3 4)
set ncrepSIZE=(201 2010 {a} {b})
set ncrepHITS=(1 1 1 2)
set ncrepSHAPE=(hole hole {shape} {shape})
set ncrepTYPE=(Plate Plate Plate Plate)
set ncrepSTEP=(.overlay .overlay .overlay .overlay)
"""
    finish = "0" if slots else "-1"
    fields = dict(_table(), ncMACHINE=(MACHINE,), ncSIZE=("201", a, b, "2010"), ncCOUNT=("1", "1", "2", "1"),
                  ncTYPE=("Plate",) * 4, ncSHAPE=("hole", shape, shape, "hole"),
                  ncFINISH_SIZE=("201", finish, finish, "2010"),
                  ncSLOTLEN=("0", "978.64", "1961.7", "0") if slots else ("0",) * 4)
    out = dict(_f01_output(("201", "2010", a, b)), ncMACHINE=(MACHINE,),
               ncTOOL_SIZE2=(".2010", "2.0100", *((".5019", ".5021") if slots else ("2.0000", "2.0002"))),
               ncTOOL_HITS=("1", "1", "1", "2"), ncTOOL_SLOT=("no", "no", "yes", "yes") if slots else ("no",) * 4)
    return tools, features, nc, fields, out


def _change(fields, key, pos, value):
    column = fields[key]
    return {**fields, key: (*column[:pos], value, *column[pos + 1:])}


class PreciseGroupsTests(unittest.TestCase):
    def test_same_declaration_retains_distinct_exact_sizes_and_numbers(self):
        for slots, sizes, exact, label in ((True, [201, 2010, 502, 502], (50188, 50213), b"0.502"),
                                          (False, [201, 2010, 2000, 2000], (200000, 200020), b"2.000")):
            with self.subTest(slots=slots):
                tools, features, nc, fields, out = _sample(slots)
                groups = precise_groups(tools, features, "f01_")
                self.assertEqual([x[0] for x in groups], [201000, exact[1], 20100, exact[0]])
                verify_groups(tools, features, nc)
                check_precise_order(groups, nc, sizes)
                rows = [row.split() for row in table(fields, source=groups).splitlines()]
                self.assertEqual([row[1].decode() for row in rows], list(fields["ncSIZE"]))
                self.assertEqual([row[12:14] for row in rows], [[t] * 2 for t in (b"1", b"3", b"4", b"2")])
                self.assertTrue(all(len(row) == 15 and row[1] == row[11] for row in rows))
                header, tail = output(out, source=groups)
                self.assertIn(b"T03C" + label + b"\r\nT04C" + label + b"\r\n", header)
                self.assertEqual(tail, b"M30\r\n")
                for fn, data in ((table, fields), (output, out)):
                    with self.assertRaises(ValueError):
                        fn(data)

    def test_unsupported_source_cannot_issue_precise_proof(self):
        tools, features, *_ = _sample(False)
        for size in ("500.13", "150.12", "2000.21", "2000.19", "2000.201", "6000.01", "2000.5"):
            with self.subTest(size=size):
                self.assertFalse(precise_groups(tools.replace("2000.2", size),
                                                features.replace("r2000.2", "r" + size), "f01_"))
        for source, pads in ((tools, ""), (tools, features.replace("2000.2", "2000.21")),
                             (tools.replace("1 2 1 1", "1 1 1 1"), features),
                             (tools.replace("201 2000)", "200 2000)"), features),
                             (tools.replace("max_tol=(0", "max_tol=(1"), features),
                             (tools.replace("plated plated", "plated non_plated"), features)):
            self.assertEqual(precise_groups(source, pads, "f01_"), ())
        with self.assertRaisesRegex(ValueError, "层名"):
            precise_groups(tools, features, "f02_")
        with self.assertRaisesRegex(ValueError, "重复"):
            precise_groups(tools.replace("201 2000)", "201 2000.2)"), features, "f01_")

    def test_hook_cannot_take_unproven_sizes_from_four_column_file(self):
        with temp_dir() as root:
            for size, kind, shape in ((50013, "Plate", "hole"), (15011, "Plate", "hole"),
                                      (50188, "Plate", "hole"), (19990, "Nplate", "hole")):
                rows = [[20100, "Plate", 1, "hole"], [201000, "Plate", 1, "hole"], [size, kind, 1, shape]]
                (Path(root) / "rounds.txt").write_text(json.dumps(rows), "ascii")
                with self.subTest(size=size), self.assertRaises(ValueError):
                    _source(Path(root))

    def test_secondary_display_half_ties_are_exact_not_a_tolerance(self):
        *_, original = _sample(False)
        for size, raw, correct, wrong in ((100075, "1000.75", "1.0007", "1.0008"),
                                          (140005, "1400.05", "1.4001", "1.4000")):
            groups = ((20100, "Plate", 1, "hole"), (201000, "Plate", 1, "hole"),
                      (size, "Plate", 1, "hole"), (200020, "Plate", 2, "hole"))
            data = _change(_change(original, "ncTOOL_SIZE", 2, raw), "ncTOOL_SIZE2", 2, correct)
            output(data, source=groups)
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, "SIZE2"):
                output(_change(data, "ncTOOL_SIZE2", 2, wrong), source=groups)

    def test_noncanonical_precision_and_boundaries_rejected(self):
        for value in ("0", "-1", "+501.88", "0501.88", "501.880", "502.130", "1e2", "6000.01",
                      "199.45", "199.5", "199.55", "199.90"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                hundredths(value)

    def test_mixed_plating_and_lettering_share_rank_but_not_counts(self):
        groups = ((20100, "Plate", 2, "hole"), (40000, "Plate", 1, "hole"),
                  (40000, "Nplate", 181, "hole"), (109982, "Plate", 3, "hole"),
                  (110000, "Plate", 1, "hole"), (201000, "Plate", 1, "hole"))
        data = {k: v[:1] * 6 if len(v) == 4 else v for k, v in _table().items()}
        data.update(ncMACHINE=(MACHINE,), ncSIZE=("201", "400", "400", "1099.82", "1100", "2010"),
                    ncCOUNT=("2", "1", "1", "3", "1", "1"), ncTYPE=("Plate", "Plate", "Nplate") + ("Plate",) * 3,
                    ncSHAPE=("hole", "hole", "text") + ("hole",) * 3, ncSLOTLEN=("0", "0", "0.5", "0", "0", "0"),
                    ncFINISH_SIZE=("201", "-1", "0", "1099.82", "-1", "2010"))
        rows = table(data, source=groups).splitlines()
        self.assertEqual([int(r.split()[12]) for r in rows], [1, 3, 3, 4, 5, 2])
        out = dict(_f01_output(("201", "2010", "400", "1099.82", "1100")), ncMACHINE=(MACHINE,),
                   ncTOOL_SIZE2=(".2010", "2.0100", ".4000", "1.0998", "1.1000"), ncTOOL_HITS=("2", "1", "182", "3", "1"))
        self.assertIn(b"T04C1.100\r\nT05C1.100\r\n", output(out, source=groups)[0])
        with self.assertRaises(ValueError):
            table(_change(data, "ncCOUNT", 2, "181"), source=groups)
        with self.assertRaises(ValueError):
            output(_change(out, "ncTOOL_HITS", 2, "2"), source=groups)
        with self.assertRaises(ValueError):
            table(data, source=(*groups, (109982, "Plate", 3, "hole")))

    def test_no_merge_or_permutation_in_nc_report_or_drl_declarations(self):
        tools, features, nc, *_ = _sample(True)
        groups = precise_groups(tools, features, "f01_")
        sizes = [201, 2010, 502, 502]
        for altered in (nc.replace("3 4)", "4 3)"), nc.replace("3 4)", "3 3)"),
                        nc.replace("501.88 502.13", "502.13 501.88"), nc.replace("502.13", "502.12")):
            with self.subTest(nc=altered), self.assertRaises(ValueError):
                check_precise_order(groups, altered, sizes)
        for wrong in (sizes[:-1], [2010, 201, 502, 502], [201, 2010, 501, 502]):
            with self.assertRaises(ValueError):
                check_precise_order(groups, nc, wrong)
        for altered in (nc.replace("1 1 1 2", "1 1 2 1"), nc.replace("slot slot", "hole slot"),
                        nc.replace("Plate Plate", "Plate Nplate")):
            with self.assertRaises(ValueError):
                verify_groups(tools, features, altered)
            with self.assertRaises(ValueError):
                check_precise_order(groups, altered, sizes)

    def test_precise_rows_reject_wrong_shape_count_and_size_even_at_one_hundredth(self):
        tools, features, _, fields, out = _sample(True)
        groups = precise_groups(tools, features, "f01_")
        for key, val in (("ncTYPE", "Nplate"), ("ncSHAPE", "hole"), ("ncCOUNT", "1"), ("ncSIZE", "502.12"),
                         ("ncSLOTLEN", "0"), ("ncFINISH_SIZE", "-1"), ("ncSIZE", "501.88")):
            with self.subTest(key=key, val=val), self.assertRaises(ValueError):
                table(_change(fields, key, 2, val), source=groups)
        for key, val in (("ncTOOL_SIZE", "502.12"), ("ncTOOL_SIZE", "501.88"), ("ncTOOL_SIZE2", ".5022"),
                         ("ncTOOL_SIZE2", "0.5021"), ("ncTOOL_NUM", "3"), ("ncTOOL_SLOT", "no"),
                         ("ncTOOL_HITS", "1")):
            with self.subTest(key=key, val=val), self.assertRaises(ValueError):
                output(_change(out, key, 3, val), source=groups)
        with self.assertRaises(ValueError):
            output(dict(out, ncTOOL_SIZE=("201", "2010", "502.13", "501.88")), source=groups)
        with self.assertRaises(ValueError):
            output({k: v[:-1] if k.startswith("ncTOOL_") and len(v) == 4 else v for k, v in out.items()},
                   source=groups)


class PreciseReceiptTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(temp_dir())).resolve()
        self.enterContext(patch.dict(os.environ, GENESIS_TMP=str(self.base)))
        self.path = self.base / "export.DRL"

    def run_batch(self, tamper=None):
        def local(i):
            return self.base / f"genflex{i:x}.115"

        def args(i, fields):
            local(i).write_bytes("".join(f"set {k}=({' '.join(v)})\n" for k, v in fields.items()).encode("ascii"))
            return "x" + local(i).as_posix()

        tools, features, _, fields, out = _sample(False)
        groups = precise_groups(tools, features, "f01_")
        with machine_cycle(MACHINE, self.base, (self.path.name,)):
            folder = self.base / ("xytd_excellon_" + (self.base / LOCK).read_text("ascii"))
            bind_rounds(tools, precise=groups)
            self.assertEqual(_source(folder)[0], groups)
            with self.assertRaises(FileExistsError):
                bind_rounds(tools, precise=groups)
            for i, name in enumerate(("f01_", "f01_+1", "f01_", "f01_+1", "f01_"), 1):
                execute(["set_table", "2", args(i, dict(fields, ncSET=(name,))), "x" + local(i + 6).as_posix()])
            data = dict(out, ncHEADER_PATH=(local(12).as_posix(),), ncEOF_PATH=(local(13).as_posix(),),
                        ncTOOL_CHANGE=tuple(local(i).as_posix() for i in range(14, 18)),
                        ncTOOL_FINISH=tuple(local(i).as_posix() for i in range(18, 22)))
            execute(["out_file", "1", args(6, data)])
            self.path.write_bytes(local(12).read_bytes() + local(13).read_bytes())
            receipts = list(folder.glob("*.json"))
            self.assertEqual(len(receipts), 6)
            for receipt in receipts:
                item = json.loads(receipt.read_bytes())
                self.assertEqual(item["exact"], [20100, 201000, 200000, 200020])
                self.assertEqual(item["sizes"], [201, 2010, 2000, 2000])
                if tamper and item["index"] == tamper:
                    item["exact"][-1] -= 1
                    receipt.write_bytes(json.dumps(item).encode("ascii"))

    def test_receipts_keep_original_precision_before_formatting(self):
        self.run_batch()
        self.assertFalse((self.base / LOCK).exists())

    def test_altered_table_receipt_rejected_despite_unchanged_display(self):
        with self.assertRaisesRegex(ValueError, "原径"):
            self.run_batch(3)

    def test_altered_output_receipt_rejected_despite_unchanged_display(self):
        with self.assertRaisesRegex(ValueError, "原径"):
            self.run_batch(6)
