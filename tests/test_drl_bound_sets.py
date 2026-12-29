"""原径分刀、Via 分组和非镀文字独立占刀的 Hook 边界。"""

import json
from pathlib import Path
import unittest

from xytd_cam.modules.drl.drl_machine import MACHINE, ordered_sizes, output, proven_size, table
from xytd_cam.modules.drl.drl_machine_hook import _source
from tests.temp_paths import temp_dir

if __package__:
    from .drl_lab_fixture import _f01_output, _f01_table, _panel
else:
    from drl_lab_fixture import _f01_output, _f01_table, _panel


def _changed(data, key, i, value):
    column = list(data[key])
    column[i] = value
    return dict(data, **{key: tuple(column)})


def _fixture(via):
    sizes = ("200", "200", "201") if via else ("150", "250", "250.09")
    sizes += ("400", "400", "1000", "2000", "2010")
    kinds = ("Plate", "Via" if via else "Plate", "Plate", "Plate", "Nplate", "Plate", "Plate", "Plate")
    finish = ("-1", "-1", "201") if via else sizes[:3]
    data = dict(_f01_table(sizes), ncMACHINE=(MACHINE,), ncTYPE=kinds,
                ncCOUNT=("1", "9", "3", "1", "1", "1", "1", "1"),
                ncSHAPE=("hole",) * 4 + ("text",) + ("hole",) * 3,
                ncSLOTLEN=("0",) * 4 + ("0.45" if via else "0.48",) + ("0",) * 3,
                ncFINISH_SIZE=finish + ("-1", "0", "1000", "2000", "2010"))
    source = tuple((int(n), k, h) if via else (25009 if n == "250.09" else int(n) * 100, k, h, "hole")
                   for n, k, h in zip(sizes, kinds, (1, 9, 3, 1, 7, 1, 1, 1)))
    order = ("201", "2010", "200") if via else ("2010", "150", "250", "250.09")
    hits = ("3", "1", "10") if via else ("1", "1", "9", "3")
    steps = {k: v for k, v in _panel(("set",) * 3, ("0",) * 3).items() if k.startswith("ncS")}
    steps["ncSR_DX"] = (("0.25" if via else "0"),) * 3 + ("0",)
    steps["ncSR_DY"] = ("0.5", "4.5", "8.5", "0") if via else ("0.1105458", "5.6798932", "11.2492406", "0")
    out = dict(_f01_output(order + ("400", "1000", "2000")), ncMACHINE=(MACHINE,),
               ncTOOL_HITS=hits + ("8", "1", "1"), **steps)
    if not via:
        out = _changed(out, "ncTOOL_SIZE2", 3, ".2501")
    return data, out, source


class BoundSetsTest(unittest.TestCase):
    def test_via_and_tail_share_tool_only_after_independent_counts(self):
        data, out, source = _fixture(True)
        rows = table(data, source=source).splitlines()
        self.assertEqual([r.split()[12] for r in rows[:2]], [b"3", b"3"])
        self.assertIn(b"T03C0.200\r\n", output(out, source=source)[0])
        for field, index, bad in (("ncTYPE", 1, "Plate"), ("ncTYPE", 0, "Via"), ("ncFINISH_SIZE", 1, "200"),
                                  ("ncCOUNT", 1, "10"), ("ncSHAPE", 4, "hole"), ("ncSLOTLEN", 4, "0.48")):
            with self.subTest(field=field, index=index), self.assertRaises(ValueError):
                table(_changed(data, field, index, bad), source=source)
        with self.assertRaises(ValueError):
            output(_changed(out, "ncTOOL_HITS", 2, "9"), source=source)
        with self.assertRaises(ValueError):
            table(data)

    def test_split_never_merges_equal_declarations(self):
        data, out, source = _fixture(False)
        self.assertFalse(proven_size(25009, "Plate", "hole"))
        self.assertEqual(ordered_sizes(source)[2:4], [25000, 25009])
        rows = table(data, source=source).splitlines()
        self.assertEqual([(r.split()[1], r.split()[12]) for r in rows[1:3]], [(b"250", b"3"), (b"250.09", b"4")])
        self.assertIn(b"T03C0.250\r\nT04C0.250\r\n", output(out, source=source)[0])
        for field, index, bad in (("ncSIZE", 2, "250"), ("ncSLOTLEN", 4, "0.45"), ("ncCOUNT", 2, "12"),
                                  ("ncTYPE", 2, "Nplate"), ("ncFINISH_SIZE", 2, "250")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                table(_changed(data, field, index, bad), source=source)
        for key, bad in (("ncTOOL_SIZE2", ".2500"), ("ncTOOL_SIZE", "250"), ("ncTOOL_HITS", "12")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                output(_changed(out, key, 3, bad), source=source)

    def test_no_other_grouping_or_unbound_receipt(self):
        with temp_dir() as d:
            folder = Path(d)
            for via in (True, False):
                data, out, source = _fixture(via)
                path = folder / "rounds.txt"
                path.write_text(json.dumps(source), "ascii")
                self.assertEqual(_source(folder)[0], source)
                shifted = list(source)
                shifted[3] = (source[3][0], "Plate", 2, *source[3][3:])
                shifted[4] = (source[4][0], "Nplate", 6, *source[4][3:])
                for rows in (source[:-1], (*source, source[0]), tuple(shifted)):
                    path.write_text(json.dumps(rows), "ascii")
                    with self.assertRaises(ValueError):
                        _source(folder)
                    with self.assertRaises(ValueError):
                        table(data, source=rows)
                    with self.assertRaises(ValueError):
                        output(out, source=rows)

    def test_vertical_set_requires_unique_equal_spacing_without_rotation(self):
        for via in (True, False):
            _, out, source = _fixture(via)
            for field, bad in (("ncSR_DX", "0.1"), ("ncSR_DY", "5.6798933"), ("ncSR_NAME", "edit"),
                               ("ncSERIAL", "3"), ("ncSR_ANGLE", "90"), ("ncSR_MIRROR", "1")):
                with self.subTest(field=field, via=via), self.assertRaises(ValueError):
                    output(_changed(out, field, 1, bad), source=source)
            # 三个英寸回显看似严格等距，却对应两套不同的内部格点。
            ambiguous = ("1.0000031", "2.0000031", "3.0000031", "0")
            with self.assertRaises(ValueError):
                output(dict(out, ncSR_DY=ambiguous), source=source)

    def test_text_without_plated_tail_uses_own_group(self):
        sizes = ("150", "201", "400", "1000", "2000", "2010")
        kinds = ("Plate", "Plate", "Nplate", "Plate", "Plate", "Plate")
        source = tuple((int(n), kind, 4 if n == "400" else 1) for n, kind in zip(sizes, kinds))
        data = dict(_f01_table(sizes), ncMACHINE=(MACHINE,), ncTYPE=kinds, ncCOUNT=("1",) * 6,
                    ncSHAPE=("hole", "hole", "text", "hole", "hole", "hole"),
                    ncSLOTLEN=("0", "0", "0.48", "0", "0", "0"),
                    ncFINISH_SIZE=("150", "201", "0", "1000", "2000", "2010"))
        self.assertEqual(len(table(data, source=source).splitlines()), 6)
        with self.assertRaises(ValueError):
            table(data)
        with self.assertRaises(ValueError):
            table(_changed(data, "ncFINISH_SIZE", 0, "-1"), source=source)
