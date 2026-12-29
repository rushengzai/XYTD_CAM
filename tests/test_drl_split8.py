"""同为 C0.250 的两刀仍须分别核实源刀号、原径、末孔和 NC 刀号。"""

from decimal import Decimal
import unittest
from unittest.mock import Mock, patch

from xytd_cam.modules.drl.machine_runtime import check_precise_order, verify_groups
from xytd_cam.modules.drl.review import check_xytd_tools
from xytd_cam.modules.drl.measured import needs_split, split_groups
from xytd_cam.modules import output_drl_temp


_DRILLS = (
    # NC 刀号，原刀号，微米，mil，加工数
    (1, 12, "2010", "79.134", 2), (2, 15, "150", "5.906", 2),
    (3, 21, "250", "9.843", 3), (4, 34, "250.09", "9.846", 2),
    (5, 42, "400", "15.748", 1), (5, 43, "400", "15.748", 13),
    (6, 57, "1000", "39.37", 2), (7, 61, "2000", "78.74", 2),
)


def _columns(prefix, fields, rows):
    return "".join(f"set {prefix}{field} = (" + " ".join(f"'{v}'" for v in col) + ")\n"
                   for field, col in zip(fields.split(), zip(*rows, strict=True), strict=True))


def _case(preflight=False):
    layer = "f01" if preflight else "f01_"

    def tools(inch=False, summary=False):
        rows = []
        for _, number, size, mil, hits in _DRILLS:
            raw = mil if inch else size
            zero = size == "400" or (preflight and size in ("150", "250"))
            kind = "non_plated" if number == 43 else "plated"
            rows.append(("" if summary else number, hits, "hole", kind, "standard", 0, 0,
                         0 if zero else raw, raw, "", 0, ""))
        names = "num count shape type type2 min_tol max_tol finish_size drill_size bit slot_len user_des"
        return _columns("gTOOL", names, rows)

    def features(inch):
        dims = "0.12 0.168" if inch else "3.048 4.2672"
        lines = [f"### Layer - {layer} features data ###",
                 f"#T 0 0 canned_57 P 0 N {dims} 1.31234 '$$job $$layer - FK' "
                 "1;.canned_text,.nomenclature,.drill=non_plated"]
        for _, number, size, mil, hits in _DRILLS:
            if number == 43:
                continue
            for j in range(hits):
                x = len(lines) if inch else Decimal("25.4") * len(lines)
                tail = ";.drill_first_last=last" if j + 1 == hits else ""
                lines.append(f"#P {x} 0 r{mil if inch else size} P {number} 0 N{tail}")
        return "\n".join(lines) + "\n"

    nc = [(rank, size, -1 if size == "400" else size, "text" if n == 43 else "hole",
           "Nplate" if n == 43 else "Plate", hits, ".overlay") for rank, n, size, _, hits in _DRILLS]
    return dict(source=tools(summary=True), features=features(False), inch_features=features(True), layer=layer,
                numbered_tools=None if preflight else (tools(), tools(inch=True)), preflight=preflight,
                table=None if preflight else _columns("ncrep", "TOOL SIZE FINISH_SIZE SHAPE TYPE HITS STEP", nc))


class TestSplitGroups(unittest.TestCase):
    def test_bind_only_after_numbered_readback(self):
        case = _case()
        table = case.pop("table")
        groups = check_xytd_tools(**case)
        mm, inch = case["features"], case["inch_features"]
        source, numbered = case["source"], case["numbered_tools"]
        for fresh in (inch, inch.replace("9.846", "9.843")):
            client = Mock()
            client.do_info_text.side_effect = [*numbered, mm, fresh]
            with patch.object(output_drl_temp, "bind_rounds") as bind:
                args = client, "query", "f01", "f01_", mm, (mm, inch), source, (), []
                if fresh == inch:
                    proof = output_drl_temp._flat_tool_evidence(*args, xytd=True, need_numbers=False)
                    self.assertEqual(proof, (mm, inch, numbered))
                    bind.assert_called_once_with(source, precise=groups)
                else:
                    with self.assertRaises(ValueError):
                        output_drl_temp._flat_tool_evidence(*args, xytd=True, need_numbers=False)
                    bind.assert_not_called()
        verify_groups(source, mm, table, inch_features=inch, numbered_tools=numbered)
        check_precise_order(groups, table, [2010, 150, 250, 250, 400, 1000, 2000])
        with self.assertRaises(ValueError):
            check_precise_order(groups, table, [2010, 150, 250, 400, 1000, 2000])

    def test_independent_original_sizes(self):
        self.assertFalse(needs_split(""))
        self.assertFalse(needs_split(_case()["source"].replace("250.09", "250.14")))
        self.assertTrue(needs_split(_case()["source"]))
        self.assertEqual(split_groups(**_case(True)), ())
        groups = split_groups(**_case())
        self.assertEqual(len(groups), 8)
        self.assertEqual(groups[2:4], ((25000, "Plate", 3, "hole"), (25009, "Plate", 2, "hole")))
        self.assertEqual(groups[5], (40000, "Nplate", 13, "hole"))
        self.assertEqual(split_groups(**dict(_case(), table=None)), groups)

    def test_source_step_local_numbers_never_bind(self):
        for preflight in (True, False):
            case = _case(preflight)
            for key in ("features", "inch_features"):
                case[key] = case[key].replace(" P 61 ", " P 12 ")
            if preflight:
                self.assertEqual(split_groups(**case), ())
            else:
                with self.assertRaises(ValueError):
                    split_groups(**case)
        with self.assertRaises(ValueError):
            split_groups(**dict(_case(True), numbered_tools=_case()["numbered_tools"]))

    def test_dual_units_required(self):
        case = _case()
        mm, inch = case["numbered_tools"]
        for invalid in (None, (mm,), (mm, mm), (mm, ""), (mm, inch.replace("9.846", "9.843")),
                        (mm, inch.replace("'34'", "'33'")), (mm.replace("'34'", "'21'"), inch),
                        (mm.replace("'34'", "'33'"), inch.replace("'34'", "'33'"))):
            with self.subTest(invalid=str(invalid)[:40]), self.assertRaises(ValueError):
                split_groups(**dict(case, numbered_tools=invalid))
        with self.assertRaises(ValueError):
            split_groups(**dict(case, inch_features=None))

    def test_mismatched_diameter_template_and_table(self):
        case = _case()
        for key, old, new in (
            ("source", "standard", "press_fit"), ("source", "'plated'", "'non_plated'"),
            ("source", "250.09", "250.1"), ("source", "min_tol = ('0'", "min_tol = ('1'"),
            ("features", "r250.09", "r250.10"), ("inch_features", "r9.846", "r9.843"),
            ("features", " P 34 ", " P 21 "), ("features", "50.8", "50.9"),
            ("features", "- FK", "-FK"), ("inch_features", "0.168", "0.166"),
            ("table", "'3' '4'", "'3' '3'"), ("table", "'3' '4'", "'4' '3'"),
            ("table", "'250.09'", "'250'"), ("table", "FINISH_SIZE = ('2010'", "FINISH_SIZE = ('0'"),
            ("table", "'3' '2'", "'2' '3'"), ("table", "'Nplate'", "'Plate'"),
        ):
            with self.subTest(key=key, old=old, new=new):
                self.assertIn(old, case[key])
                with self.assertRaises(ValueError):
                    split_groups(**{**case, key: case[key].replace(old, new, 1)})

    def test_consistent_but_unproven_pad_changes(self):
        for old, new in ((" P 34 ", " P 21 "), (" P 21 0 N;", " P 21 0 N;.drill=plated,"),
                         (" P 21 0 N;.drill_first_last=last", " P 21 0 N"),
                         ("- FK", "-FK"), (" P 21 0 N", " P 21 90 N")):
            case = _case()
            for key in ("features", "inch_features"):
                self.assertIn(old, case[key])
                case[key] = case[key].replace(old, new)
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                split_groups(**case)
