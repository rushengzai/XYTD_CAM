"""双单位八组配刀。独立验证两把小数刀的原号、末孔和实际 NC 规格。"""

from hashlib import sha256
import unittest

from xytd_cam.modules.drl.drl_machine import MACHINE, ordered_sizes, output, table
from xytd_cam.modules.drl.measured import measure, measured_table_digest, needs_measured_preflight

if __package__:
    from .drl_lab_fixture import _f01_output, _f01_table, _panel
    from .test_drl_measured import _LAST, _NC, _TEXT, _TOOL, _table
else:
    from drl_lab_fixture import _f01_output, _f01_table, _panel
    from test_drl_measured import _LAST, _NC, _TEXT, _TOOL, _table


_ROWS = (
    ("201", "7.913", "201", 2), ("2010", "79.134", "2010", 2),
    ("150.12", "5.91", "150.11", 3), ("199.9", "7.87", "199.9", 5),
    ("400", "15.748", "400", 1), ("400", "15.748", "400", 27),
    ("1000", "39.37", "1000", 2), ("2000", "78.74", "2000", 2),
)


def _sample(preflight=False, merge=0):
    layer = "f01" if preflight else "f01_"
    report = []

    def tools(inch=False, summary=False):
        rows = []
        for i, (mm, mil, _, hits) in enumerate(_ROWS, 1):
            raw = mil if inch else mm
            finish = 0 if mm == "400" or i in (3, 4) else raw
            nums = [(i, hits - 1), (i + 10, 1)] if i in (3, 4) and i != merge else [(i, hits)]
            for n, count in ([("", hits)] if summary else nums):
                rows.append((n, count, "hole", "non_plated" if i == 6 else "plated", "standard",
                             0, 0, finish, raw, "", 0, ""))
        return _table("gTOOL", _TOOL, rows)

    def pads(inch=False):
        dims = "0.119 0.166" if inch else "3.0226 4.2164"
        lines = [f"### Layer - {layer} features data ###",
                 f"#T 0 0 canned_57 P 0 N {dims} 1.31234 '$$job $$layer -FK' 1{_TEXT}"]
        tails = []
        for i, (mm, mil, _, hits) in enumerate(_ROWS, 1):
            if i == 6:
                continue
            symbol = mil if inch else mm
            n = i + 10 if i in (3, 4) and i != merge else i
            direction = "90 N;.drill=plated" if i in (3, 4) else "0 N"
            # 实物的 150.12 与 2010 局部同号。合成表中 2010 是第 2 组。
            number = 2 if preflight and i == 3 else i
            for _ in range(hits - 1):
                lines.append(f"#P 0 0 r{symbol} P {number} {direction}")
            tails.append(f"#P 0 0 r{symbol} P {0 if preflight else n} 0 N{_LAST}")
        return "\n".join(lines + tails) + "\n"

    for i, (mm, _, size, count) in enumerate(_ROWS, 1):
        report.append((i - int(i >= 6), size, -1 if 3 <= i <= 6 else size, "text" if i == 6 else "hole",
                       "Nplate" if i == 6 else "Plate", count, ".overlay"))
    return dict(source=tools(summary=True), features=pads(), inch_features=pads(True), layer=layer,
                preflight=preflight, numbered_tools=None if preflight else (tools(), tools(True)),
                table=None if preflight else _table("ncrep", _NC, report))


class PairEightTests(unittest.TestCase):
    def test_assigned_source_tails_must_match_the_whole_panel(self):
        sample = _sample(True)
        for key in ("features", "inch_features"):
            text = sample[key].replace("P 4 90 N", "P 13 90 N")
            for number in (1, 2, 13, 14, 5, 7, 8):
                text = text.replace("P 0 0 N", f"P {number} 0 N", 1)
            sample[key] = text
        self.assertEqual(measure(**sample).groups, ())
        for old, new in ((1, 0), (7, 2), (8, 11), (14, 13), (13, 2), (5, 7)):
            altered = sample.copy()
            for key in ("features", "inch_features"):
                before = f"P {old} 0 N{_LAST}"
                self.assertIn(before, sample[key])
                altered[key] = sample[key].replace(before, f"P {new} 0 N{_LAST}")
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                measure(**altered)

    def test_preflight_only_and_independent_numbers(self):
        source = _sample(True)
        self.assertTrue(needs_measured_preflight(source["source"]))
        self.assertEqual(measure(**source).groups, ())
        evidence = measure(**_sample())
        self.assertEqual((evidence.ordinary, evidence.tail), ("3", "13"))
        self.assertEqual(ordered_sizes(evidence.groups), [20100, 201000, 15011, 19990, 40000, 100000, 200000])
        for merged in (3, 4):
            with self.assertRaisesRegex(ValueError, "独立尾孔"):
                measure(**_sample(merge=merged))

    def test_no_source_exceptions_after_flattening(self):
        for preflight, before, after in (
            (True, "P 0 0 N", "P 8 0 N"), (True, "P 4 90 N", "P 1 90 N"),
            (True, "P 4 90 N", "P 2 90 N"), (True, "P 2 90 N", "P 1 90 N"),
            (True, "P 2 90 N", "P 7 90 N"),
            (False, "P 4 90 N", "P 1 90 N"), (False, "P 14 0 N", "P 0 0 N"),
            (False, "90 N;.drill=plated", "90 N"), (False, "90 N", "0 N"),
        ):
            sample = _sample(preflight)
            for key in ("features", "inch_features"):
                sample[key] = sample[key].replace(before, after)
            with self.subTest(preflight=preflight, before=before), self.assertRaises(ValueError):
                measure(**sample)

    def test_corrupt_companion(self):
        sample = _sample()
        for key, before, after in (
            ("source", "'199.9'", "'200'"), ("inch_features", "r7.87", "r7.871"),
            ("features", "r199.9", "r200"), ("table", "'199.9'", "'200'"),
            ("table", "'5'", "'6'"), ("source", "'5'", "'6'"),
        ):
            with self.subTest(key=key, before=before), self.assertRaises(ValueError):
                measure(**{**sample, key: sample[key].replace(before, after, 1)})
        mm, inch = sample["numbered_tools"]
        with self.assertRaises(ValueError):
            measure(**dict(sample, numbered_tools=(mm, inch.replace("'7.87'", "'7.871'", 1))))
        for marker in ("", ";.drill_first_last=first"):
            changed = dict(sample)
            for k in ("features", "inch_features"):
                changed[k] = sample[k].replace("P 14 0 N" + _LAST, "P 14 0 N" + marker)
            with self.assertRaises(ValueError):
                measure(**changed)

    def test_only_the_complete_eight_group_combination(self):
        source = measure(**_sample()).groups
        for row in ((20000, "Plate", 5, "hole", 19990), (19990, "Nplate", 5, "hole", 19990),
                    (19990, "Plate", 1, "hole", 19990), (19990, "Plate", 5, "slot", 19990),
                    (19990, "Plate", 5, "hole", 20000)):
            with self.subTest(row=row), self.assertRaises(ValueError):
                ordered_sizes((*source[:3], row, *source[4:]))
        with self.assertRaises(ValueError):
            ordered_sizes((*source[:2], (50012, "Plate", 3, "hole", 50013), *source[3:]))

    def test_hook(self):
        source = measure(**_sample()).groups
        sizes = ("150.11", "199.9", "201", "400", "400", "1000", "2000", "2010")
        rows = dict(_f01_table(sizes), ncMACHINE=(MACHINE,), ncCOUNT=("3", "5", "2", "1", "1", "2", "2", "2"),
                    ncSHAPE=("hole",) * 4 + ("text",) + ("hole",) * 3,
                    ncSLOTLEN=("0",) * 4 + ("0.49",) + ("0",) * 3,
                    ncFINISH_SIZE=("-1", "-1", "201", "-1", "0", *sizes[5:]))
        self.assertEqual(sha256(table(rows, source=source)).hexdigest(), measured_table_digest(source))
        order = ("201", "2010", "150.11", "199.9", "400", "1000", "2000")
        out = dict(_f01_output(order), ncMACHINE=(MACHINE,),
                   ncTOOL_SIZE2=(".2010", "2.0100", ".1501", ".1999", ".4000", "1.0000", "2.0000"),
                   ncTOOL_HITS=("2", "2", "3", "5", "28", "2", "2"))
        out.update({k: v for k, v in _panel(("set", "set"), ("0", "0")).items() if k.startswith("ncS")})
        out["ncSR_DY"] = ("1", "2", "0")
        self.assertIn(b"T03C0.150\r\nT04C0.200\r\n", output(out, source=source)[0])
        for data, func, field, index, value in (
            (rows, table, "ncSIZE", 1, "200"), (rows, table, "ncCOUNT", 1, "6"),
            (rows, table, "ncSLOTLEN", 4, "0.51"), (rows, table, "ncFINISH_SIZE", 1, "200"),
            (out, output, "ncTOOL_SIZE2", 3, ".2000"), (out, output, "ncTOOL_HITS", 3, "6"),
            (out, output, "ncTOOL_SIZE", 3, "200"), (out, output, "ncSR_ANGLE", 0, "90"),
            (out, output, "ncSR_DY", 0, "2"), (out, output, "ncSR_DX", 0, "0.6"),
        ):
            col = data[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                func({**data, field: (*col[:index], value, *col[index + 1:])}, source=source)
