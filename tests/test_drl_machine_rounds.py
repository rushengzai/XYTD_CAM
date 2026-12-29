"""常规双面板独立配刀与同次展平 TOOL 凭据的合成回归。"""

from hashlib import sha256
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from xytd_cam.modules.drl.drl_machine import MACHINE, output, table
from xytd_cam.modules.drl.machine_runtime import bind_rounds, machine_cycle
from xytd_cam.modules.drl.drl_machine_hook import LOCK, _source, execute
from tests.temp_paths import temp_dir

if __package__:
    from .drl_lab_fixture import _f01_output, _table
else:
    from drl_lab_fixture import _f01_output, _table


# 刻意让 TOOL 原行次序、NC 原行次序和成品刀序都不同。
_TOOLS = """set gTOOLdrill_size=(400 2010 150 400)
set gTOOLfinish_size=(0 2010 150.11 -1)
set gTOOLshape=(hole hole hole hole)
set gTOOLtype=(non_plated plated plated plated)
set gTOOLtype2=(standard standard standard standard)
set gTOOLcount=(182 4 7 1)
set gTOOLmin_tol=(0 0 0 0)
set gTOOLmax_tol=(0 0 0 0)
"""
_SOURCE = ((400, "Nplate", 182), (2010, "Plate", 4), (150, "Plate", 7), (400, "Plate", 1))


def _input():
    return dict(_table(), ncMACHINE=(MACHINE,), ncSIZE=("150", "400", "400", "2010"),
                ncFINISH_SIZE=("150.11", "-1", "0", "2010"), ncSHAPE=("hole", "hole", "text", "hole"),
                ncSLOTLEN=("0", "0", "0.46", "0"), ncCOUNT=("7", "1", "1", "4"))


def _out():
    return dict(_f01_output(("2010", "150", "400")), ncMACHINE=(MACHINE,), ncTOOL_HITS=("4", "7", "183"))


class BoundRoundsTests(unittest.TestCase):
    def test_bound_panel_offsets_and_child_rotations_do_not_transform_coordinates(self):
        fields = dict(_f01_output(("201", "2010", "150", "400")), ncMACHINE=(MACHINE,),
                      ncTOOL_HITS=("1", "4", "7", "183"))
        source = _SOURCE + ((201, "Plate", 1),)
        normal = output(fields, source=source)
        shifted = dict(fields, ncSR_DX=("-11.3", "-11.3", "0"), ncSR_DY=("-1.42", "4.95", "0"))
        self.assertEqual(output(shifted, source=source), normal)
        for key, values in (("ncSR_DX", ("1", "1", "-1")), ("ncSR_DY", ("-0.0", "1", "0")),
                            ("ncSR_MIRROR", ("1", "1", "0")), ("ncSR_ANGLE", ("0", "0", "90"))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                output(dict(shifted, **{key: values}), source=source)
        with self.assertRaises(ValueError):
            output(shifted)
        for names, angles in ((("edit",) * 4, ("0", "0", "180", "180")),
                              (("set", "zkt", "zkt"), ("0",) * 3),
                              (("pcs", "pcs"), ("90", "270"))):
            length = len(names) + 1
            data = dict(fields, ncSR_NAME=names + ("pnl",), ncSR_ANGLE=angles + ("0",),
                        ncSERIAL=tuple(str(k) for k in range(1, length + 1)))
            for key in ("ncSR_DX", "ncSR_DY", "ncSR_MIRROR", "ncSR_FULL", "ncSR_FLIP"):
                data[key] = ("0",) * length
            self.assertEqual(output(data, source=source), normal)
            with self.assertRaises(ValueError):
                output(dict(data, ncSR_ANGLE=("45", *angles[1:], "0")), source=source)
        partial = dict(_out(), ncSR_NAME=("pcs", "pcs", "pnl"), ncSR_ANGLE=("90", "90", "0"))
        self.assertEqual(output(partial, source=_SOURCE), output(_out(), source=_SOURCE))
        with self.assertRaises(ValueError):
            output(partial)

    def test_three_rotated_sets_only_accept_unique_even_grid_when_201_absent(self):
        data = dict(_out(), ncSR_NAME=("set", "set", "set", "pnl"), ncSERIAL=("1", "2", "3", "4"),
                    ncSR_DX=("0.183311", "3.4731772", "6.7630433", "0"),
                    ncSR_DY=("10.7468937",) * 3 + ("0",), ncSR_ANGLE=("90", "90", "90", "0"),
                    ncSR_MIRROR=("0",) * 4, ncSR_FULL=("0",) * 4, ncSR_FLIP=("0",) * 4)
        self.assertEqual(output(data, source=_SOURCE), output(_out(), source=_SOURCE))
        with self.assertRaises(ValueError):
            output(data)
        for key, i, change in (("ncSR_DX", 2, "6.7630434"), ("ncSR_DX", 0, "0.0000031"),
                               ("ncSR_DY", 1, "10.7468938"), ("ncSR_DY", 3, "1"), ("ncSR_ANGLE", 2, "270"),
                               ("ncSR_NAME", 0, "pcs"), ("ncSR_MIRROR", 0, "1"), ("ncSR_FLIP", 0, "1")):
            col = data[key]
            bad = {key: (*col[:i], change, *col[i + 1:])}
            with self.subTest(key=key, change=change), self.assertRaises(ValueError):
                output(dict(data, **bad), source=_SOURCE)

    def test_absent_201_orders_2010_first_and_uses_actual_drill_size(self):
        rows = [r.split() for r in table(_input(), source=_SOURCE).splitlines()]
        self.assertEqual([r[1] for r in rows], [b"150", b"400", b"400", b"2010"])
        self.assertEqual([r[12:14] for r in rows], [[b"2"] * 2, [b"3"] * 2, [b"3"] * 2, [b"1"] * 2])
        header, tail = output(_out(), source=_SOURCE)
        self.assertEqual(header.splitlines()[4:7], [b"T01C2.010", b"T02C0.150", b"T03C0.400"])
        self.assertEqual(tail, b"M30\r\n")
        for fn, fields in ((table, _input()), (output, _out())):
            with self.subTest(fn=fn), self.assertRaisesRegex(ValueError, "特殊刀"):
                fn(fields)

    def test_text_is_one_object_in_table_and_all_points_in_output(self):
        for length in ("0.44", "0.45", "0.46", "0.47", "0.49", "0.5", "0.51"):
            fields = dict(_input(), ncSLOTLEN=("0", "0", length, "0"))
            self.assertEqual(table(fields, source=_SOURCE), table(_input(), source=_SOURCE))
        for change in (dict(ncCOUNT=("7", "1", "182", "4")), dict(ncCOUNT=("6", "1", "1", "4")),
                       dict(ncSLOTLEN=("0", "0", "0.48", "0")), dict(ncTYPE=("Plate",) * 4),
                       dict(ncFINISH_SIZE=("150.12", "-1", "0", "2010")),
                       dict(ncFINISH_SIZE=("150.11", "-1", "-1", "2010")),
                       dict(ncSIZE=("150.11", "400", "400", "2010"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                table(dict(_input(), **change), source=_SOURCE)
        for change in (dict(ncTOOL_HITS=("4", "7", "2")), dict(ncTOOL_HITS=("4", "7", "182")),
                       dict(ncTOOL_NUM=("1", "3", "2")), dict(ncTOOL_SLOT=("no", "no", "yes")),
                       dict(ncTOOL_SIZE2=("2.0100", ".1510", ".4000"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                output(dict(_out(), **change), source=_SOURCE)

    def test_mixed_plating_cannot_hide_missing_or_duplicate_source_groups(self):
        fields = dict(_input(), ncFINISH_SIZE=("-1", "-1", "-1", "-1"),
                      ncSHAPE=("hole",) * 4, ncSLOTLEN=("0",) * 4, ncCOUNT=("7", "1", "182", "4"))
        self.assertEqual(table(fields, source=_SOURCE), table(_input(), source=_SOURCE))
        for bad in (((400, "Nplate", 183), *_SOURCE[1:3]),
                    ((400, "Nplate", 1), *_SOURCE[1:3], (400, "Plate", 182)),
                    ((400, "Nplate", 181), *_SOURCE[1:], (400, "Nplate", 1)),
                    (*_SOURCE, (150, "Nplate", 1))):
            with self.subTest(source=bad), self.assertRaises(ValueError):
                table(fields, source=bad)

    def test_equal_total_does_not_allow_ambiguous_duplicate_group_in_either_hook(self):
        split = ((400, "Nplate", 181), *_SOURCE[1:], (400, "Nplate", 1))
        for fn, fields in ((table, _input()), (output, _out())):
            with self.subTest(fn=fn), self.assertRaisesRegex(ValueError, "同径同镀别"):
                fn(fields, source=split)


class RoundProofTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(temp_dir())).resolve()
        self.enterContext(patch.dict(os.environ, GENESIS_TMP=str(self.base)))
        self.drl = self.base / "out.DRL"

    def folder(self):
        return self.base / ("xytd_excellon_" + (self.base / LOCK).read_text("ascii"))

    def cycle(self):
        return machine_cycle(MACHINE, self.base, (self.drl.name,))

    def test_binding_is_exclusive_and_uses_drill_not_finish(self):
        with self.assertRaises(FileExistsError):
            with self.cycle():
                bind_rounds(_TOOLS)
                proof = self.folder() / "rounds.txt"
                self.assertEqual(_source(self.folder()), (_SOURCE, sha256(proof.read_bytes()).hexdigest()))
                try:
                    bind_rounds(_TOOLS.replace("182 4", "183 4"))
                finally:
                    self.assertEqual(_source(self.folder())[0], _SOURCE)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_slot_fraction_and_tolerance_do_not_enable_integer_round_exception(self):
        with self.assertRaisesRegex(RuntimeError, "试验结束"):
            with self.cycle():
                for altered in (_TOOLS.replace("hole hole)", "hole slot)"),
                                _TOOLS.replace("150 400)", "150.11 400)"),
                                _TOOLS.replace("max_tol=(0", "max_tol=(1")):
                    bind_rounds(altered)
                    self.assertEqual(_source(self.folder()), ((), ""))
                raise RuntimeError("试验结束")

    def test_invalid_proof_cannot_activate_round_groups(self):
        proof = self.base / "rounds.txt"
        for raw in (b"", b"[]", b"[true]", b'[[true,"Plate",1]]', b'[[400,"Plate",0]]',
                    b'[[400,"Other",1]]', b'[[400,"Nplate",1.0]]'):
            proof.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                _source(self.base)

    def run_hooks(self):
        def local(i):
            return self.base / f"genflex{i:x}.555"

        def args(i, fields):
            path = local(i)
            path.write_bytes("".join(f"set {k}=({' '.join(v)})\n" for k, v in fields.items()).encode("ascii"))
            return "x" + path.as_posix()

        for i, name in enumerate(("f01_", "f01_+1", "f01_", "f01_+1", "f01_"), 1):
            execute(["set_table", "2", args(i, dict(_input(), ncSET=(name,))), "x" + local(i + 10).as_posix()])
            self.assertEqual(local(i + 10).read_bytes(), table(_input(), source=_SOURCE))
        fields = dict(_out(), ncHEADER_PATH=(local(20).as_posix(),), ncEOF_PATH=(local(21).as_posix(),),
                      ncTOOL_CHANGE=tuple(local(i).as_posix() for i in range(22, 25)),
                      ncTOOL_FINISH=tuple(local(i).as_posix() for i in range(25, 28)))
        execute(["out_file", "1", args(6, fields)])
        self.drl.write_bytes(local(20).read_bytes() + local(21).read_bytes())

    def test_all_six_receipts_bind_same_source(self):
        with self.cycle():
            bind_rounds(_TOOLS)
            self.run_hooks()
            folder = self.folder()
            receipts = list(folder.glob("*.json"))
            self.assertEqual(len(receipts), 6)
            digest = sha256((folder / "rounds.txt").read_bytes()).hexdigest()
            self.assertEqual({json.loads(r.read_bytes())["tools"] for r in receipts}, {digest})
        self.assertFalse(folder.exists())

    def test_lost_proof_after_output_rejects_whole_cycle(self):
        with self.assertRaisesRegex(ValueError, "凭据"):
            with self.cycle():
                bind_rounds(_TOOLS)
                self.run_hooks()
                (self.folder() / "rounds.txt").unlink()
        self.assertFalse((self.base / LOCK).exists())

    def test_rewriting_proof_before_all_six_receipts_is_detected(self):
        with self.assertRaisesRegex(ValueError, "首次写入"):
            with self.cycle():
                bind_rounds(_TOOLS)
                proof = self.folder() / "rounds.txt"
                proof.write_bytes(proof.read_bytes() + b" ")
                self.run_hooks()
        self.assertFalse((self.base / LOCK).exists())
