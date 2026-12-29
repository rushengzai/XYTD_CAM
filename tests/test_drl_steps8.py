"""整数圆孔 Hook 的同径文字和混向拼版边界。"""

import unittest
from decimal import Decimal

from xytd_cam.modules.drl.drl_machine import MACHINE, output, table

if __package__:
    from .drl_lab_fixture import _f01_output, _f01_table, _panel
else:
    from drl_lab_fixture import _f01_output, _f01_table, _panel


def _replace(data, key, index, value):
    values = list(data[key])
    values[index] = value
    return dict(data, **{key: tuple(values)})


def _inch(mm):
    return format(Decimal(str(mm)) / Decimal("25.4"), ".7f").rstrip("0").rstrip(".")


def _mixed(name):
    if name == "set":
        sizes = ("201", "2010", "250", "400", "1000", "2000")
        angles = ("0",) * 10 + ("90",) * 8
        xs = [7] * 5 + [74] * 5 + [141] * 4 + [193] * 4
        ys = [11, 63, 115, 167, 219, 219, 167, 115, 63, 11, 72, 139, 206, 273, 273, 206, 139, 72]
    else:
        sizes = ("201", "2010", "300", "400", "700", "1000", "2000", "2150", "3800")
        angles = ("0", "0", "180", "180", "0", "0", "0", "0", "180", "180", "180", "180")
        xs = [40, 160, 90, 210, 49.5292, 169.5292, 59.0584, 179.0584, 80.4708, 200.4708, 70.9416, 190.9416]
        ys = [y for y in (135, 115, 171, 207, 79, 43) for _ in range(2)]
    source = tuple((int(s), "Plate", 1) for s in sizes if s != "400" or name == "edit")
    source += ((400, "Nplate", 2 if name == "set" else 1),)
    data = dict(_f01_output(sizes), ncMACHINE=(MACHINE,))
    data.update({k: v for k, v in _panel((name,) * len(xs), angles).items() if k.startswith("ncS")})
    data.update(ncSR_DX=(*map(_inch, xs), "0"), ncSR_DY=(*map(_inch, ys), "0"))
    return data, source


class IntegerHookTest(unittest.TestCase):
    def test_letter_048_requires_exact_companion_and_source(self):
        sizes = ("200", "250", "400", "400", "1000", "2000", "2010")
        data = dict(_f01_table(sizes), ncMACHINE=(MACHINE,), ncSHAPE=("hole",) * 3 + ("text",) + ("hole",) * 3,
                    ncSLOTLEN=("0",) * 3 + ("0.48",) + ("0",) * 3,
                    ncFINISH_SIZE=("200", "250", "-1", "0", "1000", "2000", "2010"))
        source = tuple((int(s), k, 177 if k == "Nplate" else 1) for s, k in zip(sizes, data["ncTYPE"]))
        rows = table(data, source=source).splitlines()
        ranks = (2, 3, 4, 4, 5, 6, 1)
        self.assertEqual([row.split()[12:14] for row in rows], [[str(rank).encode()] * 2 for rank in ranks])
        with self.assertRaises(ValueError):
            table(data)
        for key, i, value in (("ncFINISH_SIZE", 2, "400"), ("ncCOUNT", 3, "177"),
                              ("ncSLOTLEN", 3, "0.480"), ("ncSHAPE", 3, "slot")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                table(_replace(data, key, i, value), source=source)
        with self.assertRaises(ValueError):
            table(_replace(data, "ncCOUNT", 2, "2"), source=source[:2] + ((400, "Plate", 2),) + source[3:])
        # 同步更换刀表和 TOOL，仍不能将该文字回显套到其他配刀。
        altered = _replace(_replace(data, "ncSIZE", 1, "300"), "ncFINISH_SIZE", 1, "300")
        other = source[:1] + ((300, "Plate", 1),) + source[2:]
        table(_replace(altered, "ncSLOTLEN", 3, "0.47"), source=other)
        with self.assertRaises(ValueError):
            table(altered, source=other)
        swapped = {k: v[:2] + (v[3], v[2]) + v[4:] if len(v) == 7 else v for k, v in data.items()}
        with self.assertRaises(ValueError):
            table(swapped, source=source)

    def test_two_mixed_patterns_require_integer_binding_and_preserve_header(self):
        for name in ("set", "edit"):
            data, source = _mixed(name)
            plain = dict(data, ncSR_ANGLE=("0",) * len(data["ncSR_NAME"]))
            self.assertEqual(output(data, source=source), output(plain, source=source))
            with self.assertRaises(ValueError):
                output(data)
            with self.assertRaises(ValueError):
                output(data, source=source[:-1] + ((400, "Plate", source[-1][-1]),))
            for key, i, value in (("ncSR_MIRROR", 1, "1"), ("ncSR_DX", -1, "1"),
                                  ("ncSR_ANGLE", 0, "90"), ("ncSERIAL", 1, "1"),
                                  ("ncSR_NAME", 0, name + "1"), ("ncTOOL_HITS", 0, "2"),
                                  ("ncSR_DY", 2, data["ncSR_DY"][2] + "0"),
                                  ("ncSR_DX", 0, str(Decimal(data["ncSR_DX"][0]) + Decimal("0.0000001")))):
                with self.subTest(name=name, key=key, i=i), self.assertRaises(ValueError):
                    output(_replace(data, key, i, value), source=source)
            for key in ("ncSR_DX", "ncSR_DY"):
                for i in range(len(data[key]) - 1):
                    with self.subTest(name=name, key=key, i=i), self.assertRaises(ValueError):
                        output(_replace(data, key, i, _inch(23)), source=source)

    def test_central_symmetry_and_snake_order(self):
        data, source = _mixed("edit")
        shifted = tuple(_inch(y) for y in (136, 136, 116, 116, 172, 172, 208, 208, 80, 80, 44, 44))
        with self.assertRaises(ValueError):
            output(dict(data, ncSR_DY=(*shifted, "0")), source=source)
        data, source = _mixed("set")
        ys = data["ncSR_DY"]
        with self.assertRaises(ValueError):
            output(dict(data, ncSR_DY=ys[:5] * 2 + ys[10:]), source=source)

    def test_even_consistent_tool_substitution_cannot_authorize_mixed_layout(self):
        for name in ("set", "edit"):
            data, source = _mixed(name)
            other = source[:2] + ((350, "Plate", 1),) + source[3:]
            altered = _replace(_replace(data, "ncTOOL_SIZE", 2, "350"), "ncTOOL_SIZE2", 2, ".3500")
            output(dict(altered, ncSR_ANGLE=("0",) * len(data["ncSR_NAME"])), source=other)
            with self.subTest(name=name), self.assertRaises(ValueError):
                output(altered, source=other)
        # T04 合计仍与 TOOL 一致，但实际镀孔不再是单尾孔。
        data, source = _mixed("edit")
        for plated, unplated in ((2, 1), (0, 3), (1, 0)):
            other = tuple((s, k, n if s != 400 else plated if k == "Plate" else unplated)
                          for s, k, n in source)
            with self.subTest(plated=plated, unplated=unplated), self.assertRaises(ValueError):
                output(_replace(data, "ncTOOL_HITS", 3, str(plated + unplated)), source=other)

    def test_coherent_translation_still_requires_exact_metric_projection(self):
        data, source = _mixed("set")
        translated = tuple(str(Decimal(s) + Decimal("0.0000001")) for s in data["ncSR_DX"][:-1])
        with self.assertRaises(ValueError):
            output(dict(data, ncSR_DX=(*translated, "0")), source=source)
