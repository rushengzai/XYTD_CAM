"""LT 同一圆刀的多源归属。汇总、原编号双单位和实际逐孔加工分别取证。"""

import unittest
from collections import Counter
from decimal import Decimal

from xytd_cam.modules.drl.verify_tools import needs_numbered_tools

if __package__:
    from .test_drl_numbered_tools import _check
else:
    from test_drl_numbered_tools import _check


_PLATING = {"plated": "Plate", "non_plated": "Nplate", "via": "Via"}
_MIL = {"400.64": "15.773", "400.63": "15.773", "600.64": "23.647"}
_PL = (("7", "plated", 1), ("12", "plated", 2))
_NP = (("7", "non_plated", 1), ("12", "non_plated", 2))
_MIX = (("7", "plated", 1), ("12", "non_plated", 2), ("3", "via", 3))
_HEAD = "M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT04C0.{}\nDETECT,ON\nATC,ON\n%\nG93X0Y0\nT04\n"


def _array(name, values):
    return f"set {name} = (" + " ".join(f"'{v}'" for v in values) + ")\n"


def _tools(rows, inch=False):
    # 展平汇总的 num 逐项为空，原号表沿用图元中的编号，不能把行序当编号。
    fields = ("num", "count", "shape", "type", "type2", "min_tol", "max_tol", "finish_size",
              "drill_size", "bit", "slot_len", "user_des")
    data = [(n, count, shape, kind, "standard", 0, 0, 0, _MIL[raw] if inch else raw, "", 0, "")
            for n, kind, count, shape, raw in rows]
    return "".join(_array("gTOOL" + key, col) for key, col in zip(fields, zip(*data), strict=True))


def _case(groups=_MIX, size="400.64", *, other=False, slot=False):
    rows = [(n, kind, count, "hole", "400.63" if other and i == 0 else size)
            for i, (n, kind, count) in enumerate(groups)]
    if slot:
        rows.append(("16", "plated", 1, "slot", size))
    total, nc = Counter(), Counter()
    metric, imperial, hits = [], [], []
    for number, kind, count, shape, raw in rows:
        total[kind, shape, raw] += count
        nc[kind, shape] += count
        attr = "" if kind == "plated" else f";.drill={kind}"
        for _ in range(count):
            x = len(hits) + 1
            ix = format(Decimal(x) / Decimal("25.4"), ".7f")
            if shape == "hole":
                metric.append(f"#P {x} 1 r{raw} P {number} 0 N{attr}\n")
                imperial.append(f"#P {ix} 0.0393701 r{_MIL[raw]} P {number} 0 N{attr}\n")
                hits.append(f"X{x}.000Y1.000\n")
            else:
                end = format(Decimal(x + 1) / Decimal("25.4"), ".7f")
                metric.append(f"#L {x} 1 {x+1} 1 r{raw} P {number}\n")
                imperial.append(f"#L {ix} 0.0393701 {end} 0.0393701 r{_MIL[raw]} P {number}\n")
                hits.append(f"X{x}.000Y1.000G85X{x+1}.000Y1.000\n")
    source = _tools([("", kind, count, shape, raw) for (kind, shape, raw), count in total.items()])
    size_nc = {"400.64": "400.63", "600.64": "600.63"}[size]
    columns = ("TOOL", "SIZE", "FINISH_SIZE", "SHAPE", "TYPE", "HITS", "STEP")
    grouped = [(4, size_nc, -1, shape, _PLATING[kind], count, ".overlay")
               for (kind, shape), count in nc.items()]
    table = "".join(_array("ncrep" + k, v) for k, v in zip(columns, zip(*grouped), strict=True))
    drl = _HEAD.format(401 if size == "400.64" else 601) + "".join(reversed(hits)) + "M30\n"
    return dict(mm="".join(metric), inch="".join(imperial), table=table, source=source,
                direct=(_tools(rows), _tools(rows, inch=True)), data=drl.encode("ascii"))


class SharedSourceTests(unittest.TestCase):
    def assert_passes(self, case):
        self.assertTrue(needs_numbered_tools(case["source"], case["mm"]))
        items = []
        _check(**case, items=items)
        self.assertEqual({i.level for i in items}, {"equivalent"})
        per_number = Counter(line.split()[5] for line in case["mm"].splitlines())
        for number, hits in per_number.items():
            self.assertTrue(any("T04" in i.message and f"源刀号 {number}，" in i.message
                                and f"共 {hits} 次" in i.message for i in items))

    def assert_stopped(self, case, confirmed=False):
        items = []
        with self.assertRaises(ValueError):
            _check(**case, items=items)
        self.assertNotIn("equivalent", {i.level for i in items})
        self.assertTrue(items)
        if confirmed:
            self.assertIn("error", {i.level for i in items})

    def test_both_diameters_same_plating_multiple_sources_or_distinct_nc_plating_rows(self):
        for raw in ("400.64", "600.64"):
            for groups in (_PL, _NP, _MIX, _MIX[1:], _MIX[::2], _NP + (("3", "plated", 3),)):
                with self.subTest(size=raw, groups=groups):
                    self.assert_passes(_case(groups, raw))

    def test_renumber_in_both_units_and_ignore_finish_size_only(self):
        case = _case((("17", "via", 2), ("5", "plated", 1)))
        case["table"] = case["table"].replace("'-1' '-1'", "'20' '999'")

        def finish(text, value):
            return text.replace("gTOOLfinish_size = ('0' '0')", f"gTOOLfinish_size = ('{value}' '21')")

        case["source"] = finish(case["source"], "120")
        case["direct"] = tuple(finish(text, str(50 + i)) for i, text in enumerate(case["direct"]))
        self.assert_passes(case)

        def omit(text):
            return "".join(line for line in text.splitlines(True) if "finish_size" not in line.lower())

        self.assert_passes(dict(case, source=omit(case["source"]), table=omit(case["table"]),
                                direct=tuple(map(omit, case["direct"]))))

    def test_standalone_standard_via_needs_original_number_and_explicit_attribute(self):
        for size in ("400.64", "600.64"):
            case = _case((("8", "via", 2),), size)
            with self.subTest(size=size):
                self.assert_passes(case)
                self.assert_stopped(dict(case, direct=None))
                self.assert_stopped(dict(case, **{u: case[u].replace(";.drill=via", "") for u in ("mm", "inch")}))

    def test_standalone_converted_slot_is_for_manual_review_with_direction_and_tool(self):
        for size in ("400.64", "600.64"):
            case = _case((), size, slot=True)
            items = []
            with self.subTest(size=size), self.assertRaises(ValueError):
                _check(**case, items=items)
            self.assertEqual({item.level for item in items}, {"review"})
            for detail in ("直槽", "人工复核", "T04", size, "X=1", "X=2"):
                self.assertIn(detail, items[0].message)

    def test_shared_sources_cannot_hide_extra_fields_or_unverified_metadata(self):
        for groups in (_PL, _MIX):
            case = _case(groups)
            for index in range(3):
                for old, new in (("bit = (''", "bit = ('X'"), ("user_des = (''", "user_des = ('A'"),
                                 ("slot_len = ('0'", "slot_len = ('1'"), ("gTOOLbit", "gTOOLextra")):
                    with self.subTest(groups=groups, table=index, edit=new):
                        tables = [case["source"], *case["direct"]]
                        self.assertIn(old, tables[index])
                        tables[index] = tables[index].replace(old, new, 1)
                        self.assert_stopped(dict(case, source=tables[0], direct=tuple(tables[1:])))
            self.assert_stopped(dict(case, source=case["source"].replace("num = (''", "num = ('7'")))

    def test_multi_number_nonplated_requires_the_numbered_pair_even_with_correct_summary(self):
        case = _case(_NP)
        mm, mil = case["direct"]
        for pair in (None, (mm, ""), ("", mil)):
            with self.subTest(pair=pair):
                self.assert_stopped(dict(case, direct=pair))

    def test_matching_uses_actual_ids_and_plating_instead_of_table_row_order(self):
        def reverse_columns(text):
            output = []
            for line in text.splitlines():
                key, values = line.split(" = ")
                output.append(_array(key.removeprefix("set "), (s.strip("'") for s in values[1:-1].split()[::-1])))
            return "".join(output)

        case = _case()
        mm, mil = case["direct"]
        self.assert_passes(dict(case, table=reverse_columns(case["table"]), direct=(mm, reverse_columns(mil))))

    def test_same_nc_plating_split_into_two_rows_is_not_an_equivalent_summary(self):
        case = _case(_PL)
        split = _case(_MIX[:2])["table"].replace("'Nplate'", "'Plate'")
        self.assert_stopped(dict(case, table=split))

    def test_per_source_counts_and_ids_cannot_be_replaced_by_matching_totals(self):
        for group in (_PL, _NP):
            case = _case(group)
            for old, new in (("'1' '2'", "'2' '1'"), ("'7' '12'", "'12' '7'"),
                             ("'7' '12'", "'7' '7'"), ("'7' '12'", "'0' '12'")):
                direct = tuple(t.replace(old, new, 1) for t in case["direct"])
                with self.subTest(group=group, edit=new):
                    self.assert_stopped(dict(case, direct=direct))
            for units in (("mm",), ("inch",), ("mm", "inch")):
                with self.subTest(group=group, units=units):
                    self.assert_stopped(dict(case, **{k: case[k].replace("P 12 ", "P 7 ", 1) for k in units}))

    def test_incomplete_columns_source_count_and_dual_unit_disagreement(self):
        case = _case()
        mm, mil = case["direct"]
        for pair in (None, (mm, ""), ("", mil), (mm, mil.replace("15.773", "15.774", 1)),
                     (mm.replace("gTOOLtype2", "gTOOLmissing"), mil),
                     (mm, mil.replace("'7' '12' '3'", "'7' '12'")),
                     (mm, mil.replace("'7' '12' '3'", "'7' '12' '9'")),
                     (mm + mm.splitlines()[0] + "\n", mil), (mm, mil.replace("standard", "laser", 1))):
            with self.subTest(pair=pair):
                self.assert_stopped(dict(case, direct=pair))
        for source in (case["source"].replace("'1' '2' '3'", "'2' '1' '3'"),
                       case["source"].replace("gTOOLdrill_size", "gTOOLmissing"),
                       case["source"].replace("gTOOLbit = ('' '' '')", "gTOOLbit = ('' '')")):
            with self.subTest(source=source):
                self.assert_stopped(dict(case, source=source))

    def test_same_mil_and_declaration_do_not_identify_the_original_metric_diameter(self):
        self.assert_stopped(_case(_PL, other=True))
        self.assert_stopped(_case(_MIX, other=True))

    def test_all_tables_agreeing_on_nonstandard_via_or_tolerance_is_still_unverified(self):
        case = _case()
        for old, new in (("'standard' 'standard' 'standard'", "'standard' 'standard' 'laser'"),
                         ("min_tol = ('0' '0' '0'", "min_tol = ('0' '0' '1'"),
                         ("max_tol = ('0' '0' '0'", "max_tol = ('0' '0' '1'")):
            with self.subTest(edit=new):
                source = case["source"].replace(old, new)
                direct = tuple(t.replace(old, new) for t in case["direct"])
                self.assert_stopped(dict(case, source=source, direct=direct))

    def test_plating_or_nc_allocation_cannot_change_when_totals_match(self):
        case = _case()
        for old, new in (("'1' '2' '3'", "'3' '2' '1'"), ("'Plate' 'Nplate'", "'Nplate' 'Plate'"),
                         ("'Via'", "'Plate'"), ("'4' '4' '4'", "'4' '4' '6'"),
                         ("'400.63'", "'400.62'"), ("'hole'", "'slot'")):
            with self.subTest(change=new):
                self.assert_stopped(dict(case, table=case["table"].replace(old, new, 1)))
        for change in ("", ";.drill=non_plated", ";.drill=via,.via_type=laser", ";.drill=plated"):
            with self.subTest(change=change):
                self.assert_stopped(dict(case, **{k: case[k].replace(";.drill=via", change, 1)
                                                  for k in ("mm", "inch")}))

    def test_same_declaration_converted_slot_remains_isolated(self):
        for size in ("400.64", "600.64"):
            with self.subTest(size=size):
                case = _case(_MIX, size, slot=True)
                self.assertIn(b"G85", case["data"])
                self.assert_stopped(case)

    def test_single_tool_does_not_hide_one_micron_duplicate_wrong_tool_or_g85(self):
        case = _case()
        for old, new in ((b"X2.000", b"X2.001"), (b"X4.000Y1.000", b"X4.000Y1.001"),
                         (b"X1.000", b"X5.000"), (b"X2.000Y1.000", b"X2.000Y1.000G85X3.000Y1.000"),
                         (b"T04", b"T06"), (b"0.401", b"0.400")):
            with self.subTest(change=new):
                self.assert_stopped(dict(case, data=case["data"].replace(old, new)), confirmed=True)
