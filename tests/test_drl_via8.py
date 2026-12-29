"""同钻径 Via 和镀尾孔使用相同 NC 刀号，仍须逐组追溯。"""

from decimal import Decimal
import unittest

from xytd_cam.modules.drl.machine_runtime import verify_groups
from xytd_cam.modules.drl.review import check_xytd_tools
from xytd_cam.modules.drl.measured import needs_via, via_groups


_VIA = ";.geometry=VIA_RoundD449.9991H199.9996C550.0014,.drill=via"
_LAST = ";.drill_first_last=last"
_TEXT = ";.canned_text,.nomenclature,.drill=non_plated"
_TOOL = "num count shape type type2 min_tol max_tol finish_size drill_size bit slot_len user_des"
_NC = "TOOL SIZE FINISH_SIZE SHAPE TYPE HITS STEP"
_GROUPS = (
    (201, "Plate", 2), (2010, "Plate", 2), (200, "Plate", 1), (200, "Via", 2),
    (400, "Plate", 1), (400, "Nplate", 13), (1000, "Plate", 2), (2000, "Plate", 3),
)


def _table(prefix, names, rows):
    return "".join(f"set {prefix}{name} = (" + " ".join(f"'{v}'" for v in col) + ")\n"
                   for name, col in zip(names.split(), zip(*rows, strict=True), strict=True))


def _case(preflight=False):
    layer = "f01" if preflight else "f01_"
    ids = (21, 33, 35, 77, 87, 89, 91, 93)
    mils = {201: "7.913", 2010: "79.134", 200: "7.874", 400: "15.748", 1000: "39.37", 2000: "78.74"}
    kinds = {"Plate": "plated", "Via": "via", "Nplate": "non_plated"}
    pads, ends, nc = [], [], []
    for number, (size, kind, hits) in zip(ids, _GROUPS, strict=True):
        rank = [201, 2010, 200, 400, 1000, 2000].index(size) + 1
        nc.append((rank, size, -1 if size in (200, 400) else size,
                   "text" if kind == "Nplate" else "hole", kind, hits, ".overlay"))
        if kind == "Via":
            pads.extend((size, 33 if preflight else number, angle, _VIA) for angle in (90, 270))
        elif kind == "Plate":
            pads.extend((size, 94 if size == 2000 else number, 180 if size == 2000 and i else 0, "")
                        for i in range(hits - 1))
            ends.append((size, 0 if preflight else number, 0, _LAST))

    def tools(summary=False, inch=False):
        rows = []
        for number, (size, kind, hits) in zip(ids, _GROUPS, strict=True):
            raw = mils[size] if inch else size
            if size == 2000 and not summary:
                rows.append((94, 2, "hole", "plated", "standard", 0, 0, raw, raw, "", 0, ""))
                hits -= 2
            rows.append(("" if summary else number, hits, "hole", kinds[kind], "standard",
                         0, 0, 0 if size in (200, 400) else raw, raw, "", 0, ""))
        return _table("gTOOL", _TOOL, rows)

    def features(inch):
        dims = "0.119 0.166" if inch else "3.0226 4.2164"
        lines = [f"### Layer - {layer} features data ###",
                 f"#T 0 0 canned_57 P 0 N {dims} 1.31234 '$$job $$layer -FK' 1{_TEXT}"]
        for i, (size, number, angle, attrs) in enumerate(pads + sorted(ends), 1):
            x = i if inch else Decimal("25.4") * i
            raw = mils[size] if inch else size
            lines.append(f"#P {x} 0 r{raw} P {number} {angle} N{attrs}")
        return "\n".join(lines) + "\n"

    return dict(source=tools(summary=True), features=features(False), inch_features=features(True), layer=layer,
                numbered_tools=None if preflight else (tools(), tools(inch=True)), preflight=preflight,
                table=None if preflight else _table("ncrep", _NC, nc))


class ViaTests(unittest.TestCase):
    def test_assigned_source_tails_do_not_authorize_flat_number_reuse(self):
        case = _case(True)
        for key in ("features", "inch_features"):
            for number in (35, 21, 87, 91, 94, 33):
                case[key] = case[key].replace("P 0 0 N", f"P {number} 0 N", 1)
        self.assertEqual(via_groups(**case), ())
        for old, new in ((35, 0), (35, 33), (21, 91), (87, 94), (94, 97), (33, 91)):
            changed = case.copy()
            for key in ("features", "inch_features"):
                before = f"P {old} 0 N{_LAST}"
                self.assertIn(before, case[key])
                changed[key] = case[key].replace(before, f"P {new} 0 N{_LAST}")
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                via_groups(**changed)

    def test_review_and_final_verify_both_require_origin_evidence(self):
        case = _case()
        table = case.pop("table")
        self.assertEqual(check_xytd_tools(**case), _GROUPS)
        case.pop("preflight")
        case.pop("layer")
        verify_groups(**case, table=table)
        case["numbered_tools"] = None
        with self.assertRaises(ValueError):
            check_xytd_tools(**case)
        with self.assertRaises(ValueError):
            verify_groups(**case, table=table)

    def test_preflight_only_checks_and_flattened_groups_keep_both_types(self):
        self.assertTrue(needs_via(_case()["source"]))
        self.assertFalse(needs_via(_case()["source"].replace("'via'", "'plated'")))
        self.assertEqual(via_groups(**_case(True)), ())
        self.assertEqual(via_groups(**_case()), _GROUPS)
        self.assertEqual(via_groups(**dict(_case(), table=None)), _GROUPS)

    def test_reject_missing_evidence(self):
        for key, value in (("layer", "f01"), ("inch_features", ""), ("numbered_tools", None), ("table", "")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                via_groups(**dict(_case(), **{key: value}))

    def test_local_numbers_are_not_flat_numbers(self):
        for pre, old, new in ((True, "33 90", "21 90"), (True, "33 270", "21 270"),
                              (True, "P 0 0", "P 99 0"), (True, "33 90", "33 270"),
                              (False, "P 77 ", "P 33 "), (False, "P 35 ", "P 0 "),
                              (False, "P 94 180", "P 93 180")):
            case = _case(pre)
            for key in ("features", "inch_features"):
                self.assertIn(old, case[key])
                case[key] = case[key].replace(old, new)
            with self.subTest(pre=pre, changed=new), self.assertRaises(ValueError):
                via_groups(**case)

    def test_no_unverified_tool_or_nc_variants(self):
        for key, original, changed in (
            ("source", "'standard'", "'laser'"), ("source", "'standard'", "'photo'"),
            ("source", "min_tol = ('0'", "min_tol = ('1'"), ("source", "bit = (''", "bit = ('A'"),
            ("source", "'200'", "'200.01'"), ("source", "'hole'", "'slot'"),
            ("source", "'non_plated'", "'plated'"), ("source", "finish_size = ('201'", "finish_size = ('0'"),
            ("table", "'Via'", "'Plate'"), ("table", "'3' '3'", "'3' '4'"),
            ("table", "'text'", "'hole'"), ("table", "'-1'", "'200'"),
            ("table", "'2' '2' '1' '2'", "'2' '2' '2' '1'"),
        ):
            case = _case()
            self.assertIn(original, case[key])
            case[key] = case[key].replace(original, changed, 1)
            with self.subTest(key=key, changed=changed), self.assertRaises(ValueError):
                via_groups(**case)

    def test_even_matching_two_unit_features_must_prove_type_and_origin(self):
        for old, new in ((_VIA, ""), (_VIA, ";.drill=via"), ("C550.0014", "C550.1"),
                         ("P 77 ", "P 35 "), ("P 77 ", "P 0 "), ("77 90", "78 90"),
                         ("77 90", "77 45"), ("P 77", "N 77"), ("35 0 N" + _LAST, "35 0 N"),
                         ("canned_57", "canned_58"), ("N" + _VIA, "Y" + _VIA)):
            case = _case()
            for key in ("features", "inch_features"):
                self.assertIn(old, case[key])
                case[key] = case[key].replace(old, new)
            with self.subTest(changed=new), self.assertRaises(ValueError):
                via_groups(**case)

    def test_cross_unit_or_original_number_drift(self):
        for old, new in (("'77'", "'35'"), ("'77'", "'78'"), ("'7.874'", "'7.87'"),
                         ("'via'", "'plated'"), ("'2' '2' '1' '2'", "'2' '2' '2' '1'")):
            case = _case()
            mm, inch = case["numbered_tools"]
            self.assertIn(old, inch)
            case["numbered_tools"] = mm, inch.replace(old, new, 1)
            with self.subTest(changed=new), self.assertRaises(ValueError):
                via_groups(**case)
        for old, new in (("r7.874", "r7.913"), ("#P 1 ", "#P 4 "), ("P 77 ", "P 35 ")):
            case = _case()
            self.assertIn(old, case["inch_features"])
            case["inch_features"] = case["inch_features"].replace(old, new, 1)
            with self.subTest(changed=new), self.assertRaises(ValueError):
                via_groups(**case)
