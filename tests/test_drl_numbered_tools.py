"""pnl 同原径镀孔的原编号追溯。总数相同不证明镀别、源刀和 NC 对应正确。"""

import unittest
from unittest.mock import patch

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.review import load_review, review_id
from xytd_cam.modules.drl.review import read_review
from xytd_cam.modules.drl.verify import verify_drl
from xytd_cam.modules.drl.verify_tools import needs_numbered_tools

if __package__:
    from .test_drl_lt_equivalence import _HEADER, _REG, OutputDrlCase
else:
    from test_drl_lt_equivalence import _HEADER, _REG, OutputDrlCase


def _features(inch=False):
    values = ("0.0393701", "0.0787402", "0.1181102", "0.1574803", "0.1968504") if inch else "12345"
    a, b, c, d, e = values
    raw, small, large = ("15.773", "7.874", "19.685") if inch else ("400.64", "200", "500")
    return (f"#P {a} {a} r{raw} P 7 0 N\n"
            f"#P {b} {b} r{raw} P 8 0 N;.drill=non_plated\n"
            f"#P {c} {c} r{raw} P 8 0 N;.drill=non_plated\n"
            f"#P {d} {d} r{small} P 5 0 N\n#P {e} {e} r{large} P 6 0 N\n")


_MM, _INCH = _features(), _features(True)
_NC = """set ncrepTOOL=(1 4 4 5)
set ncrepSIZE=(200 400.63 400.63 500)
set ncrepHITS=(1 1 2 1)
set ncrepSHAPE=(hole hole hole hole)
set ncrepTYPE=(Plate Plate Nplate Plate)
set ncrepSTEP=(.overlay .overlay .overlay .overlay)
"""
_SOURCE = """set gTOOLdrill_size=(200 400.64 400.64 500)
set gTOOLshape=(hole hole hole hole)
set gTOOLtype=(plated plated non_plated plated)
set gTOOLtype2=(standard standard standard standard)
set gTOOLcount=(1 1 2 1)
set gTOOLmin_tol=(0 0 0 0)
set gTOOLmax_tol=(0 0 0 0)
"""
_DIRECT = "set gTOOLnum=(5 7 8 6)\n" + _SOURCE
_MIL = _DIRECT.replace("200 400.64 400.64 500", "7.874 15.773 15.773 19.685")
_DRL = (b"M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.200\nT04C0.401\nT05C0.500\nDETECT,ON\nATC,ON\n%\n"
        b"G93X0Y0\nT01\nX4.000Y4.000\nT04\nX2.000Y2.000\nX1.000Y1.000\nX3.000Y3.000\nT05\nX5.000Y5.000\nM30\n")


def _check(mm=_MM, inch=_INCH, table=_NC, source=_SOURCE, direct=(_DIRECT, _MIL), data=_DRL, items=None):
    verify_drl(parse_drl(data), "f01_", _HEADER + mm, table, _REG, inch_features=_HEADER + inch,
               numbered_tools=direct, source_tools=source, findings=items)


class NumberedToolsTests(unittest.TestCase):
    def test_unique_per_plating_and_different_counts_in_either_order(self):
        self.assertTrue(needs_numbered_tools(_SOURCE))
        self.assertFalse(needs_numbered_tools(_SOURCE.replace("400.64", "400.63")))
        self.assertFalse(needs_numbered_tools(_SOURCE.replace("plated plated", "plated via")))
        items = []
        _check(items=items)
        self.assertEqual({i.level for i in items}, {"equivalent"})
        for kind, n, total in (("镀孔", 7, 1), ("普通非镀孔", 8, 2)):
            self.assertTrue(any(f"T04 {kind} " in i.message and f"源刀号 {n}" in i.message
                                and f"共 {total} 次" in i.message for i in items))
        _check(table=_NC.replace("Plate Nplate", "Nplate Plate").replace("1 1 2 1", "1 2 1 1"))
        _check(mm=_MM.replace("P 7 0 N", "P 7 0 N;.drill=plated"),
               inch=_INCH.replace("P 7 0 N", "P 7 0 N;.drill=plated"))
        _check(mm=_MM.replace("400.64", "600.64"), inch=_INCH.replace("15.773", "23.647"),
               table=_NC.replace("400.63", "600.63"), source=_SOURCE.replace("400.64", "600.64"),
               direct=(_DIRECT.replace("400.64", "600.64"), _MIL.replace("15.773", "23.647")),
               data=_DRL.replace(b".401", b".601"))

    def test_single_plated_group_also_needs_both_original_numbered_tables(self):
        src = _SOURCE.replace("400.64 400.64", "400.64").replace(" non_plated", "").replace("1 1 2 1", "1 3 1")
        src = src.replace("standard standard standard standard", "standard standard standard")
        src = src.replace("0 0 0 0", "0 0 0").replace("hole hole hole hole", "hole hole hole")
        direct = "set gTOOLnum=(5 7 6)\n" + src
        mil = direct.replace("200 400.64 500", "7.874 15.773 19.685")
        nc = _NC.replace("4 4", "4").replace("400.63 400.63", "400.63").replace("1 1 2 1", "1 3 1")
        nc = nc.replace(" Nplate", "").replace("hole hole hole hole", "hole hole hole")
        nc = nc.replace(".overlay .overlay .overlay .overlay", ".overlay .overlay .overlay")
        mm, inch = (text.replace(";.drill=non_plated", "").replace("P 8 ", "P 7 ") for text in (_MM, _INCH))
        _check(mm, inch, nc, src, (direct, mil))
        for pair in (None, (direct, ""), ("", mil), (direct, mil.replace("15.773", "15.774"))):
            with self.subTest(direct=pair), self.assertRaises(ValueError):
                _check(mm, inch, nc, src, pair)

    def test_equal_totals_do_not_cover_changed_assignment_or_incomplete_evidence(self):
        for kwargs in (
            {"direct": None}, {"direct": (_DIRECT, "")}, {"direct": (_SOURCE, _MIL)},
            {"direct": (_DIRECT.replace("7 8", "8 7"), _MIL.replace("7 8", "8 7"))},
            {"direct": (_DIRECT.replace("7 8", "7 7"), _MIL.replace("7 8", "7 7"))},
            {"direct": (_DIRECT.replace("7 8", "7 0"), _MIL.replace("7 8", "7 0"))},
            {"direct": (_DIRECT, _MIL.replace("15.773", "15.774"))},
            {"direct": (_DIRECT, _MIL.replace("19.685", "19.686"))},
            {"direct": (_DIRECT, _MIL.replace("0 0 0 0", "0 0 0 1"))},
            {"direct": (_DIRECT.replace("7 8", "9 8"), _MIL)},
            {"direct": (_DIRECT.replace("1 1 2 1", "1 2 1 1"), _MIL.replace("1 1 2 1", "1 2 1 1"))},
            {"source": _SOURCE.replace("plated plated", "plated via")},
            {"source": _SOURCE.replace("1 1 2 1", "2 1 2 1")},
            {"table": _NC.replace("1 1 2 1", "1 2 1 1")}, {"table": _NC.replace("Nplate", "Via")},
            {"table": _NC.replace("4 4", "4 6")}, {"table": _NC.replace("400.63", "400.62")},
            {"table": _NC.replace("hole hole", "hole slot")},
        ):
            items = []
            with self.subTest(case=kwargs), self.assertRaises(ValueError):
                _check(**kwargs, items=items)
            self.assertNotIn("equivalent", {i.level for i in items})

    def test_source_identifier_and_attribute_changes_in_both_units_stay_isolated(self):
        for swap in (
            lambda x: x.replace("P 8 ", "P 7 ", 1),
            lambda x: x.replace("P 5 ", "P x ").replace("P 6 ", "P 5 ").replace("P x ", "P 6 "),
            lambda x: x.replace(";.drill=non_plated", "", 1),
            lambda x: x.replace("non_plated", "plated", 1),
            lambda x: x.replace("non_plated", "non_plated,.canned_text"),
            lambda x: x.replace("P 7 0 N", "P 7 0 N;.drill=via"),
            lambda x: x.replace("P 7 0 N", "P 7 0 N;.plated_type=press_fit"),
        ):
            with self.subTest(case=swap), self.assertRaises(ValueError):
                _check(mm=swap(_MM), inch=swap(_INCH))

    def test_same_tool_cannot_mask_shift_duplicate_or_wrong_declaration(self):
        for old, new in ((b"X2.000", b"X2.001"), (b"X1.000Y1.000", b"X2.000Y2.000"),
                         (b"X3.000Y3.000\n", b""), (b"0.401", b"0.400"), (b"T04", b"T09")):
            items = []
            with self.subTest(change=new), self.assertRaises(ValueError):
                _check(data=_DRL.replace(old, new), items=items)
            self.assertIn("error", {i.level for i in items})
            self.assertNotIn("equivalent", {i.level for i in items})


class NumberedExportTests(OutputDrlCase):
    def setUp(self):
        super().setUp()
        g = self.genesis
        g.features = g.source_features = _MM
        g.table, g.source_tools, g.output = _NC, _SOURCE, _DRL
        self.requests = []
        original = g.do_info_text

        def read(args, units="mm"):
            if args.endswith(" -d TOOL"):
                self.requests.append((args, units))
                return _DIRECT if units == "mm" else _MIL
            return original(args, units)

        self.enterContext(patch.object(g, "do_info_text", side_effect=read))

    def test_numbers_come_only_from_the_flattened_temporary_layer(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.requests, [("-t layer -e JobX/pnl/f01_ -d TOOL", unit) for unit in ("mm", "inch")])
        self.assertEqual((self.target / result.exported_files[0]).read_bytes(), _DRL)
        self.assertNotIn("sel_change_sym", [call.args[0] for call in self.genesis.calls.com.call_args_list])

    def test_replay_recovers_only_the_two_original_tables_without_live_requery(self):
        with patch("xytd_cam.modules.output_drl_checks.verify_drl", side_effect=ValueError("旧判据")):
            result = self.service.run(self.request)
        key = review_id(result.message)
        _, _, rows, _ = read_review(key)
        self.assertEqual(rows[0].numbered_tools, (_DIRECT, _MIL))
        self.requests.clear()
        self.genesis.calls.reset_mock()
        report = load_review(key, recheck=True)
        self.assertEqual(report.level, "equivalent", report.text)
        self.assertIn("源刀号 7", report.text)
        self.assertFalse(self.requests or self.genesis.calls.mock_calls or self.target.exists())
