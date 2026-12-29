"""LT 299.98 → 300 µm 单号镀圆孔。相同整数声明、相同 mil 符号或总数均不能替代原编号。"""

import unittest
from unittest.mock import patch

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.review import load_review, review_id
from xytd_cam.modules.drl.review import read_review
from xytd_cam.modules.drl.verify import verify_drl
from xytd_cam.modules.drl.verify_tools import needs_flat_tools, needs_numbered_tools

if __package__:
    from .test_drl_lt_equivalence import _HEADER, _REG, OutputDrlCase
else:
    from test_drl_lt_equivalence import _HEADER, _REG, OutputDrlCase


_MM = """#P 1 1 r299.98 P 7 90 N
#P 2 1 r299.98 P 7 90 N
#P 4 1 r1000 P 2 0 N
#P 5 1 r1000 P 2 0 N;.drill_first_last=last
#L 6 1 7 1 r1299.97 P 3
"""
_INCH = """#P 0.0393701 0.0393701 r11.81 P 7 90 N
#P 0.0787402 0.0393701 r11.81 P 7 90 N
#P 0.1574803 0.0393701 r39.37 P 2 0 N
#P 0.1968504 0.0393701 r39.37 P 2 0 N;.drill_first_last=last
#L 0.2362205 0.0393701 0.2755906 0.0393701 r51.18 P 3
"""
_NC = """set ncrepTOOL=(1 2 3)
set ncrepSIZE=(300 1000 1300)
set ncrepHITS=(2 2 1)
set ncrepSHAPE=(hole hole slot)
set ncrepTYPE=(Plate Plate Plate)
set ncrepSTEP=(.overlay .overlay .overlay)
"""
_SUMMARY = """set gTOOLnum=('' '' '')
set gTOOLdrill_size=(299.98 1000 1299.97)
set gTOOLshape=(hole hole slot)
set gTOOLtype=(plated plated plated)
set gTOOLtype2=(standard standard standard)
set gTOOLcount=(2 2 1)
set gTOOLmin_tol=(0 0 0)
set gTOOLmax_tol=(0 0 0)
set gTOOLbit=('' '' '')
set gTOOLslot_len=(0 0 0)
set gTOOLuser_des=('' '' '')
"""
_DIRECT = _SUMMARY.replace("('' '' '')", "(7 2 3)", 1)
_MIL = _DIRECT.replace("299.98 1000 1299.97", "11.81 39.37 51.18")
_DRL = (b"M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.300\nT02C1.000\nT03C1.300\nDETECT,ON\nATC,ON\n%\n"
        b"G93X0Y0\nT01\nX2.000Y1.000\nX1.000Y1.000\nT02\nX4.000Y1.000\nX5.000Y1.000\n"
        b"T03\nX6.000Y1.000G85X7.000Y1.000\nM30\n")


def _verify(mm=_MM, inch=_INCH, nc=_NC, summary=_SUMMARY, pair=(_DIRECT, _MIL), data=_DRL, items=None):
    verify_drl(parse_drl(data), "f01_", _HEADER + mm, nc, _REG, source_tools=summary,
               inch_features=None if inch is None else _HEADER + inch, numbered_tools=pair, findings=items)


def _split(table):
    """复制第一行到第二行，保留其他刀具。"""
    def add_first(line):
        left, values = line.split("(")
        return left + "(" + values.split()[0] + " " + values

    return "\n".join(add_first(line) for line in table.splitlines())


class Plated300Tests(unittest.TestCase):
    def assert_blocked(self, *, confirmed=False, **kwargs):
        items = []
        with self.assertRaises(ValueError):
            _verify(**kwargs, items=items)
        self.assertNotIn("equivalent", {i.level for i in items})
        self.assertIn("error" if confirmed else "review", {i.level for i in items})

    def test_single_standard_plated_number_with_independent_tail_and_directed_slot(self):
        self.assertTrue(needs_flat_tools("#P 1 1 r299.98 P 7 90 N"))
        self.assertTrue(needs_numbered_tools(_SUMMARY))
        findings = []
        _verify(items=findings)
        self.assertEqual({i.level for i in findings}, {"equivalent"})
        line, = (i.message for i in findings if "299.98" in i.message)
        for text in ("T01", "镀孔", "11.81 mil", "源刀号 7", "300 µm", "共 2 次"):
            self.assertIn(text, line)
        _verify(mm=_MM.replace("90 N", "90 N;.drill=plated"), inch=_INCH.replace("90 N", "90 N;.drill=plated"),
                summary=_SUMMARY + "set gTOOLfinish_size=(302 901 1280)\n",
                nc=_NC + "set ncrepFINISH_SIZE=(299 998 1298)\n")
        # 毫米整微米回显允许相邻网格简写。2 mm 与 0.0787403 inch 仍得同一加工中心。
        _verify(inch=_INCH.replace("0.0787402", "0.0787403"))

    def test_source_must_match_each_number_in_both_units(self):
        for kwargs in (
            {"summary": ""}, {"inch": None}, {"pair": None}, {"pair": (_DIRECT, "")}, {"pair": ("", _MIL)},
            {"pair": (_DIRECT, _MIL.replace("11.81", "11.811"))},
            {"pair": (_DIRECT.replace("7 2", "9 2"), _MIL.replace("7 2", "9 2"))},
            {"pair": (_DIRECT.replace("7 2", "0 2"), _MIL.replace("7 2", "0 2"))},
            {"pair": (_DIRECT.replace("7 2", "2 2"), _MIL.replace("7 2", "2 2"))},
            {"mm": _MM.replace("P 7", "P 9", 1), "inch": _INCH.replace("P 7", "P 9", 1)},
            {"mm": _MM.replace("90 N", "90 N;.canned_text", 1), "inch": _INCH.replace("90 N", "90 N;.canned_text", 1)},
            {"inch": _INCH.replace("0.0787402", "0.0787502")},
            {"summary": _SUMMARY.replace("2 2 1", "1 2 1")},
            {"summary": _SUMMARY.replace("num=(''", "num=('7'")},
            {"summary": _SUMMARY.replace("user_des=(''", "user_des=('x'")},
            {"pair": (_DIRECT.replace("bit=(''", "bit=('x'"), _MIL)},
            {"pair": (_DIRECT, _MIL.replace("slot_len=(0", "slot_len=(1"))},
        ):
            with self.subTest(case=kwargs):
                self.assert_blocked(**kwargs)

    def test_measured_pair_does_not_widen_other_diameters_or_slots(self):
        self.assertFalse(needs_flat_tools("#L 1 1 2 1 r299.98 P 7"))
        self.assertFalse(needs_flat_tools("#P 1 1 r299.981 P 7 90 N"))
        self.assertFalse(needs_numbered_tools(_SUMMARY.replace("hole hole", "slot hole")))
        for size in ("299.97", "299.979", "299.981"):
            with self.subTest(size=size):
                self.assert_blocked(mm=_MM.replace("299.98", size), summary=_SUMMARY.replace("299.98", size),
                                    pair=(_DIRECT.replace("299.98", size), _MIL))
        self.assert_blocked(nc=_NC.replace("300 1000", "300.01 1000"))
        self.assert_blocked(nc=_NC.replace("300 1000", "299.99 1000"))
        self.assert_blocked(mm=_MM.replace("1299.97", "299.98"), inch=_INCH.replace("51.18", "11.81"),
                            summary=_SUMMARY.replace("1299.97", "299.98"),
                            pair=(_DIRECT.replace("1299.97", "299.98"), _MIL.replace("51.18", "11.81")),
                            nc=_NC.replace("1300", "300"), data=_DRL.replace(b"C1.300", b"C0.300"))

    def test_no_slot_conversion_and_no_extra_condition_on_exact_original_diameter(self):
        # 保留原有精确匹配。此时无需用原号表证明 299.98 → 300。
        _verify(nc=_NC.replace("300 1000", "299.98 1000"), pair=None)
        # 没有同径圆孔、没有同档冲突，单独的 299.98 槽同样不能按圆孔换刀。
        self.assert_blocked(mm=_MM.replace("299.98", "200").replace("1299.97", "299.98"),
                            inch=_INCH.replace("11.81", "7.874").replace("51.18", "11.81"),
                            summary=_SUMMARY.replace("299.98", "200").replace("1299.97", "299.98"),
                            nc=_NC.replace("300 1000 1300", "200 1000 300"), pair=None,
                            data=_DRL.replace(b"C0.300", b"C0.200").replace(b"C1.300", b"C0.300"))

    def test_nc_duplicate_or_split_cannot_be_justified_by_the_declared_total(self):
        split = _split(_NC).replace("2 2 2 1", "1 1 2 1")
        self.assert_blocked(nc=split)
        self.assert_blocked(nc=split.replace("1 1 2 3", "1 4 2 3"))
        self.assert_blocked(nc=_NC.replace(".overlay", "pnl", 1))
        self.assert_blocked(nc=_NC.replace("2 2 1", "1 2 1"), confirmed=True)

    def test_multiple_source_numbers_or_plating_groups_are_not_equivalent_even_with_same_total(self):
        def split_source(table):
            return _split(table).replace("7 7 2 3", "7 8 2 3").replace("2 2 2 1", "1 1 2 1")

        for original, nc_type in (("plated", "Plate"), ("non_plated", "Nplate"), ("via", "Via")):
            def change(table):
                return split_source(table).replace("plated", original, 1)

            def pads(text):
                first, rest = text.split("\n", 1)
                return first + f";.drill={original}\n" + rest.replace("P 7", "P 8", 1)

            same = original == "plated"
            grouped = _split(_NC).replace("2 2 2 1", "1 1 2 1").replace("Plate", nc_type, 1)
            with self.subTest(kind=original):
                self.assert_blocked(mm=pads(_MM), inch=pads(_INCH), nc=_NC if same else grouped,
                                    summary=_SUMMARY if same else change(_SUMMARY), pair=(change(_DIRECT), change(_MIL)))

    def test_unsupported_tool_groups_cannot_use_the_single_number_rule(self):
        for original, nc_type in (("non_plated", "Nplate"), ("via", "Via")):
            attr = f"90 N;.drill={original}"
            for pair in (None, (_DIRECT.replace("plated", original, 1), _MIL.replace("plated", original, 1))):
                self.assert_blocked(mm=_MM.replace("90 N", attr), inch=_INCH.replace("90 N", attr),
                                    nc=_NC.replace("Plate", nc_type, 1), pair=pair,
                                    summary=_SUMMARY.replace("plated", original, 1))
        for old, new in (("standard", "press_fit"), ("min_tol=(0", "min_tol=(1"), ("max_tol=(0", "max_tol=(1")):
            self.assert_blocked(summary=_SUMMARY.replace(old, new, 1),
                                pair=(_DIRECT.replace(old, new, 1), _MIL.replace(old, new, 1)))

    def test_declaration_coordinates_hits_slot_direction_and_tail_are_still_strict(self):
        for old, new in (
            (b"T01", b"T08"), (b"C0.300", b"C0.301"), (b"X1.000", b"X1.001"),
            (b"X1.000", b"X2.000"), (b"X2.000Y1.000\n", b""),
            (b"X6.000Y1.000G85X7.000", b"X7.000Y1.000G85X6.000"),
            (b"X4.000Y1.000\nX5.000", b"X5.000Y1.000\nX4.000"),
        ):
            with self.subTest(new=new):
                self.assert_blocked(data=_DRL.replace(old, new), confirmed=True)


class Plated300ExportTests(OutputDrlCase):
    def setUp(self):
        super().setUp()
        g = self.genesis
        # 直槽精确命中，不让 1299.97 直槽现有的取表路径掩盖新圆孔漏取证。
        g.features = g.source_features = _MM.replace("1299.97", "1300")
        g.table, g.source_tools, g.output = _NC, _SUMMARY.replace("1299.97", "1300"), _DRL
        self.queries = []
        self.tables = (_DIRECT.replace("1299.97", "1300"), _MIL.replace("51.18", "51.181"))
        original = g.do_info_text

        def read(args, units="mm"):
            if args.endswith(" -d TOOL"):
                self.queries.append((args, units))
                return self.tables[0 if units == "mm" else 1]
            if args.endswith(" -d FEATURES") and units == "inch":
                return _HEADER + _INCH.replace("51.18", "51.181")
            return original(args, units)

        self.enterContext(patch.object(g, "do_info_text", side_effect=read))

    def test_export_collects_flat_original_numbers_and_delivers_unchanged(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("T01 镀孔 299.98 µm / 11.81 mil，源刀号 7，NC 300 µm，DRL 300 µm", result.message)
        self.assertIn("同批 TOOL、次数及孔位均相符，共 2 次", result.message)
        self.assertEqual(self.queries, [("-t layer -e JobX/pnl/f01_ -d TOOL", u) for u in ("mm", "inch")])
        self.assertEqual((self.target / result.exported_files[0]).read_bytes(), _DRL)
        self.assertNotIn("sel_change_sym", [c.args[0] for c in self.genesis.calls.com.call_args_list])

    def test_replay_uses_only_the_proof_from_this_export(self):
        with patch("xytd_cam.modules.output_drl_checks.verify_drl", side_effect=ValueError("未核验")):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        key = review_id(result.message)
        _, _, rows, _ = read_review(key)
        self.assertEqual(rows[0].numbered_tools, self.tables)
        self.queries.clear()
        self.genesis.calls.reset_mock()
        checked = load_review(key, recheck=True)
        self.assertEqual(checked.level, "equivalent", checked.text)
        self.assertFalse(self.queries or self.genesis.calls.mock_calls or self.target.exists())

    def test_old_batch_without_original_numbers_stays_in_review(self):
        with patch("xytd_cam.modules.output_drl_temp.needs_numbered_tools", return_value=False):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        key = review_id(result.message)
        _, _, rows, _ = read_review(key)
        self.assertIsNone(rows[0].numbered_tools)
        self.assertEqual(rows[0].data, _DRL)
        self.genesis.calls.reset_mock()
        checked = load_review(key, recheck=True)
        self.assertEqual(checked.level, "review", checked.text)
        self.assertIn("双单位原编号 TOOL", checked.text)
        self.assertFalse(self.queries or self.genesis.calls.mock_calls or self.target.exists())
