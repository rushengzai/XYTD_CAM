"""普通钻带的拒交等级、组合诊断、等效记录，不依赖真实 Genesis。"""

from __future__ import annotations

import unittest
from unittest.mock import Mock

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.verify import DrillRegistration, preflight_drill_features, verify_drl


_LIMITS = dict(gPROF_LIMITSxmin="0", gPROF_LIMITSymin="0", gPROF_LIMITSxmax="8", gPROF_LIMITSymax="5")
_REG = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
_HEADER = "### Layer - f01_ features data ###\n"
_PAD = "#P 1 1 r300 P 1 0 N\n#P 2 1 r300 P 1 0 N\n"
_MM = _HEADER + _PAD + "#L 4 1 5 1 r400 P 2\n"
_NC = """set ncrepTOOL=(1 2)
set ncrepSIZE=(300 400)
set ncrepHITS=(2 1)
set ncrepSHAPE=(hole slot)
set ncrepTYPE=(Plate Plate)
set ncrepSTEP=(.overlay .overlay)
"""
_DRL = ("M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.300\nT02C0.400\nDETECT,ON\nATC,ON\n%\nG93X0Y0\n"
        "T01\nX1.000Y1.000\nX2.000Y1.000\nT02\nX4.000Y1.000G85X5.000Y1.000\nM30\n")


class DrillFindingsTests(unittest.TestCase):
    def setUp(self):
        self.findings = []

    def check(self, raw=_DRL, mm=_MM, nc=_NC, reg=_REG, **kwargs):
        return verify_drl(parse_drl(raw.encode()), "f01_", mm, nc, reg, findings=self.findings, **kwargs)

    def assert_level(self, level):
        self.assertEqual({item.level for item in self.findings}, {level})
        return "\n".join(item.message for item in self.findings)

    def test_preflight_collects_independent_fields_coordinates_and_rows_without_exposing_attributes(self):
        samples = _HEADER + "#S\n#P ? 2 r300 P 1 0 N;.note=PRIVATE\n#L 1 2 3 NaN r400 P 2\n"
        tools = ("set gTOOLnum=(7 15)\nset gTOOLdrill_size=(300 400)\n"
                 "set gTOOLtype=(unknown via)\nset gTOOLtype2=(alien photoX)\n")
        with self.assertRaisesRegex(ValueError, "FEATURES 第 2 行"):
            preflight_drill_features("f01_", samples, tools, allow_lt_features=True, findings=self.findings)
        text = self.assert_level("review")
        for expected in ("FEATURES 第 2 行", "FEATURES 第 3 行", "FEATURES 第 4 行", "坐标",
                         "unknown", "alien", "photoX", "300", "400", "15", "核对"):
            self.assertIn(expected, text)
        self.assertNotIn("PRIVATE", text)

    def test_preflight_bad_header_still_checks_tool_report(self):
        with self.assertRaisesRegex(ValueError, "层名"):
            preflight_drill_features("other", _MM, "set gTOOLtype=(bad)", allow_lt_features=True,
                                     findings=self.findings)
        text = self.assert_level("review")
        self.assertIn("层名", text)
        self.assertIn("bad", text)

    def test_table_and_geometry_discrepancies_collected_together(self):
        bad = (_DRL.replace("0.300", "0.301").replace("0.400", "0.399")
               .replace("X1.000Y1.000\n", "").replace("X2.000", "X2.001")
               .replace("X4.000Y1.000G85X5.000", "X5.000Y1.000G85X4.000"))
        with self.assertRaisesRegex(ValueError, "刀号或刀径"):
            self.check(raw=bad)
        text = self.assert_level("error")
        for expected in ("T01", "T02", "300", "301", "400", "399", "加工数", "1000", "2001",
                         "4000", "5000", "槽", "缺", "多", "FEATURES", "DRL", "µm", "核对"):
            self.assertIn(expected, text)

    def test_duplicate_differences_preserve_counts_and_exact_micron(self):
        bad = _DRL.replace("X1.000Y1.000\nX2.000Y1.000", "X1.001Y1.000\nX1.001Y1.000")
        with self.assertRaisesRegex(ValueError, "缺 2 条，多 2 条"):
            self.check(raw=bad, mm=_MM.replace("#P 2 1", "#P 1 1"))
        text = self.assert_level("error")
        self.assertIn("1001", text)
        self.assertIn("2 次", text)
        self.assertIn("T01", text)
        self.assertNotIn("T02", text)

    def test_tail_wrong_while_other_tool_has_geometry_error(self):
        bad = _DRL.replace("G85X5.000", "G85X5.001")
        with self.assertRaisesRegex(ValueError, "端点"):
            self.check(raw=bad, mm=_MM.replace("1 0 N\n", "1 0 N;.drill_first_last=last\n", 1))
        text = self.assert_level("error")
        for expected in ("尾孔", "T01", "1000", "2000", "T02", "5001"):
            self.assertIn(expected, text)

    def test_unknown_tool_types_are_not_missing_holes(self):
        with self.assertRaisesRegex(ValueError, "孔型"):
            self.check(nc=_NC.replace("hole slot", "other holeX").replace("Plate Plate", "Mystery invalid"))
        text = self.assert_level("review")
        for expected in ("other", "holeX", "Mystery", "invalid", "T01", "T02", "300", "400"):
            self.assertIn(expected, text)
        self.assertNotIn("缺孔", text)

    def test_unknown_features_do_not_create_false_excess_holes(self):
        with self.assertRaisesRegex(ValueError, "FEATURES 第 2 行"):
            self.check(mm=_MM.replace("#P 1", "#S 1").replace("r400", "rect400"))
        text = self.assert_level("review")
        self.assertIn("FEATURES 第 2 行", text)
        self.assertIn("FEATURES 第 4 行", text)
        self.assertNotIn("多孔", text)

    def test_multiple_ambiguous_features_do_not_trigger_multiple_live_queries(self):
        reg = DrillRegistration.from_profile(_LIMITS, "1.00001", "1.0003", 0, False)
        metric = _HEADER + "#P 50.15 79.68708 r300 P 1 0 N\n" * 2 + "#L 4 1 5 1 r400 P 2\n"
        inch = (_HEADER + "#P 1.9744094 3.1372866 r11.811 P 1 0 N\n" * 2
                + "#L 0.1574803 0.0393701 0.1968504 0.0393701 r15.748 P 2\n")
        lookup = Mock(side_effect=ValueError("拼版凭据不完整"))
        with self.assertRaisesRegex(ValueError, "拼版凭据"):
            self.check(mm=metric, inch_features=inch, reg=reg, read_repeat=lookup)
        lookup.assert_called_once_with()
        text = self.assert_level("review")
        self.assertIn("FEATURES 第 3 行", text)
        self.assertIn("50.15", text)

    def test_rounding_and_reverse_oval_only_recorded_after_all_points_match(self):
        mm = _HEADER + _PAD.replace("r300", "r299.99") + "#P 4.5 1 oval1400x400 P 2 0 N\n"
        inch = _HEADER + ("#P 0.0393701 0.0393701 r11.811 P 1 0 N\n"
                          "#P 0.0787402 0.0393701 r11.811 P 1 0 N\n"
                          "#P 0.1771654 0.0393701 oval55.118x15.748 P 2 0 N\n")
        raw = _DRL.replace("X4.000Y1.000G85X5.000", "X5.000Y1.000G85X4.000")
        self.assertIsNone(self.check(raw, mm, inch_features=inch))
        text = self.assert_level("equivalent")
        for expected in ("299.99", "300", "T01", "T02", "长圆"):
            self.assertIn(expected, text)
        self.findings.clear()
        with self.assertRaisesRegex(ValueError, "端点"):
            self.check(raw.replace("G85X4.000", "G85X4.001"), mm, inch_features=inch)
        self.assert_level("error")

    def test_a_failed_layer_does_not_taint_another_layer(self):
        with self.assertRaisesRegex(ValueError, "层名"):
            self.check(mm="bad header")
        self.assert_level("review")
        before = list(self.findings)
        self.assertIsNone(self.check())
        self.assertEqual(self.findings, before)

    def test_swapped_number_with_unchanged_diameter_keeps_both_tool_numbers(self):
        with self.assertRaisesRegex(ValueError, "刀号或刀径"):
            self.check(raw=_DRL.replace("T01", "T03"))
        text = self.assert_level("error")
        for expected in ("T03", "T01", "300", "1000", "2000"):
            self.assertIn(expected, text)

    def test_multiple_invalid_rows_do_not_shift_drl_or_source_line_number(self):
        mm = _MM.replace("r300", "r301").replace("#L", "#9 L")
        with self.assertRaisesRegex(ValueError, "第 2 行"):
            self.check(mm=mm)
        text = self.assert_level("review")
        for expected in ("源刀号 1", "FEATURES 第 2 行", "FEATURES 第 3 行", "301", "X=2"):
            self.assertIn(expected, text)

    def test_large_difference_list_is_bounded_and_omissions_counted(self):
        count = 700
        mm = _HEADER + "".join(f"#P {i} 1 r300 P 1 0 N\n" for i in range(count)) + "#L 4 1 5 1 r400 P 2\n"
        raw = _DRL.replace("X1.000Y1.000\nX2.000Y1.000", "\n".join(f"X{i}.001Y1.000" for i in range(count)))
        with self.assertLogs("xytd_cam.modules.drl.verify", "ERROR"), self.assertRaisesRegex(
                ValueError, "缺 700 条，多 700 条"):
            self.check(raw=raw, mm=mm, nc=_NC.replace("HITS=(2 1)", "HITS=(700 1)"))
        self.assertEqual(len(self.findings), 501)
        self.assertIn("900 项未展开", self.findings[-1].message)

    def test_extra_hole_when_nc_is_valid_but_drl_misses_whole_slot_is_confirmed(self):
        wrong = _DRL.replace("X4.000Y1.000G85X5.000Y1.000", "X4.000Y1.000")
        with self.assertRaisesRegex(ValueError, "加工数不符"):
            self.check(wrong)
        text = self.assert_level("error")
        for expected in ("T02", "400", "缺槽孔", "多圆孔", "4000", "5000"):
            self.assertIn(expected, text)

    def test_unknown_table_cannot_hide_complete_loss_of_slots(self):
        raw = _DRL.replace("X4.000Y1.000G85X5.000Y1.000", "X4.000Y1.000")
        with self.assertRaisesRegex(ValueError, "镀别"):
            self.check(raw, nc=_NC.replace("Plate Plate", "Plate Unknown"))
        self.assertEqual({item.level for item in self.findings}, {"review", "error"})
        confirmed = "\n".join(item.message for item in self.findings if item.level == "error")
        for expected in ("缺槽孔", "400", "FEATURES 第 4 行", "源刀号 2", "X=4", "X=5"):
            self.assertIn(expected, confirmed)
        self.assertNotIn("T02", confirmed)

    def test_unassigned_holes_with_proven_shortage_do_not_guess_missing_position(self):
        raw = _DRL.replace("X1.000Y1.000\n", "")
        with self.assertRaisesRegex(ValueError, "无对应"):
            self.check(raw=raw, mm=_MM.replace("r300", "r301"), nc=_NC.replace("HITS=(2 1)", "HITS=(1 1)"))
        self.assertEqual({item.level for item in self.findings}, {"review", "error"})
        confirmed = "\n".join(item.message for item in self.findings if item.level == "error")
        self.assertIn("缺圆孔 1 次", confirmed)
        self.assertNotIn("X=", confirmed)

    def test_invalid_table_and_invalid_source_structure_are_both_reported(self):
        with self.assertRaisesRegex(ValueError, "NC 刀表"):
            self.check(mm=_MM.replace("r400", "other"), nc="missing")
        text = self.assert_level("review")
        for expected in ("NC 刀表", "FEATURES 第 4 行", "other"):
            self.assertIn(expected, text)

    def test_unknown_text_cannot_be_interpreted_as_drilling_at_text_origin(self):
        with self.assertRaisesRegex(ValueError, "NC 刀表"):
            self.check(mm=_MM + "#T 8 5 custom\n", nc="bad")
        self.assert_level("review")

    def test_tool_subtype_and_type_bad_without_tool_number_does_not_infer_row_number(self):
        with self.assertRaisesRegex(ValueError, "gTOOLtype"):
            preflight_drill_features("f01_", _MM, "set gTOOLnum=('' '')\n"
                                     "set gTOOLtype=(plated other)\nset gTOOLtype2=(standard other)",
                                     allow_lt_features=True, findings=self.findings)
        text = self.assert_level("review")
        self.assertIn("TOOL 第 2 行", text)
        self.assertNotIn("源刀号", text)
        self.assertNotIn("T02", text)

    def test_equivalent_slot_uses_explicit_nc_number_and_verified_tool_table(self):
        mm = _MM.replace("r400", "r1299.97")
        inch = _HEADER + ("#P 0.0393701 0.0393701 r11.811 P 1 0 N\n"
                          "#P 0.0787402 0.0393701 r11.811 P 1 0 N\n"
                          "#L 0.1574803 0.0393701 0.1968504 0.0393701 r51.18 P 2\n")
        source = ("set gTOOLdrill_size=(1299.97)\nset gTOOLshape=(slot)\n"
                  "set gTOOLtype=(plated)\nset gTOOLtype2=(standard)\n"
                  "set gTOOLcount=(1)\nset gTOOLmin_tol=(0)\nset gTOOLmax_tol=(0)\n")
        raw = _DRL.replace("0.400", "1.300").replace("T02", "T03")
        nc = _NC.replace("300 400", "300 1300").replace("TOOL=(1 2)", "TOOL=(1 3)")
        self.check(raw, mm, nc, inch_features=inch, source_tools=source)
        text = self.assert_level("equivalent")
        for expected in ("T03", "1299.97", "1300"):
            self.assertIn(expected, text)
        self.findings.clear()
        with self.assertRaisesRegex(ValueError, "FEATURES 第 4 行，TOOL 刀表为空或缺少 gTOOLtype"):
            self.check(raw, mm, nc, inch_features=inch)
        self.assert_level("review")
        self.findings.clear()
        with self.assertRaisesRegex(ValueError, "同批 TOOL"):
            self.check(raw, mm, nc, inch_features=inch, source_tools=source.replace("tol=(0)", "tol=(1)"))
        self.assert_level("review")

    def test_half_micron_ambiguity_still_reports_confirmed_shift_on_that_tool(self):
        nc = _NC.replace("300", "300.5")
        mm = _MM.replace("r300", "r300.5")
        for code, shifted, levels in (("300", False, {"review"}), ("301", False, {"review"}),
                                      ("300", True, {"error", "review"}), ("302", False, {"error", "review"})):
            self.findings = []
            raw = _DRL.replace("0.300", "0." + code)
            if shifted:
                raw = raw.replace("X1.000", "X1.001")
            with self.subTest(code=code, shifted=shifted), self.assertRaisesRegex(ValueError, "半微米"):
                self.check(raw, mm, nc)
            self.assertEqual({i.level for i in self.findings}, levels)
            self.assertIn("声明 " + code, self.findings[0].message)
            if shifted:
                self.assertTrue(any(i.level == "error" and "X=1001" in i.message for i in self.findings))

    def test_half_micron_boundary_does_not_hide_other_source_assignment_problems(self):
        nc = _NC.replace("300 400", "300.5 400.47")
        mm = _MM.replace("r300", "r300.5").replace("r400", "r400.48")
        with self.assertRaisesRegex(ValueError, "半微米"):
            self.check(mm=mm, nc=nc)
        text = self.assert_level("review")
        for token in ("T01", "300.5", "T02", "400.47", "400.48", "FEATURES 第 4 行", "终点 X=5 mm"):
            self.assertIn(token, text)

    def test_detailed_and_legacy_checks_always_agree_on_acceptance_and_first_error(self):
        def result(drl, mm, nc, findings):
            try:
                verify_drl(drl, "f01_", mm, nc, _REG, findings=findings)
            except ValueError as exc:
                return str(exc)
            return None

        with self.assertLogs("xytd_cam.modules.drl.verify", "ERROR"):
            for raw in (_DRL, _DRL.replace("T01", "T03"), _DRL.replace("X1.000", "X1.001"),
                        _DRL.replace("0.300", "0.299"), _DRL.replace("X1.000Y1.000\n", "")):
                drl = parse_drl(raw.encode())
                for mm in (_MM, _MM.replace("r300", "other"), "", _MM.replace("r400", "r399")):
                    for nc in (_NC, _NC.replace("slot", "other"), _NC.replace("2 1", "1 1"),
                               _NC.replace("300", "300.5"), ""):
                        with self.subTest(raw=raw, mm=mm, nc=nc):
                            items = []
                            reason = result(drl, mm, nc, None)
                            self.assertEqual(result(drl, mm, nc, items), reason)
                            self.assertEqual(any(i.level != "equivalent" for i in items), bool(reason))

    def test_high_volume_reviews_do_not_hide_a_proven_shortage(self):
        mm = _MM + "#S\n" * 510
        with self.assertLogs("xytd_cam.modules.drl.verify"), self.assertRaisesRegex(ValueError, "FEATURES 第 5 行"):
            self.check(raw=_DRL.replace("X1.000Y1.000\n", ""), mm=mm, nc=_NC.replace("2 1", "1 1"))
        self.assertIn("10 项未展开", self.findings[-1].message)
        self.assertTrue(any(i.level == "error" and "缺圆孔" in i.message for i in self.findings))

    def test_empty_source_has_no_basis_for_excess_holes(self):
        for inch in (None, _HEADER + "\n"):
            self.findings.clear()
            with self.assertRaisesRegex(ValueError, "FEATURES 无加工记录") as result:
                self.check(mm=_HEADER + "\n", inch_features=inch)
            self.assertNotIn("多 3 条", str(result.exception))
            text = self.assert_level("review")
            self.assertIn("无加工记录", text)
            self.assertNotIn("多", text)
            with self.assertRaisesRegex(ValueError, "多 3 条"):
                verify_drl(parse_drl(_DRL.encode()), "f01_", _HEADER + "\n", _NC, _REG, inch_features=inch)

    def test_explicit_tool_types_required_even_for_plain_holes_and_slots(self):
        source = "set gTOOLtype=(unknown via)\nset gTOOLtype2=(standard mystery)"
        with self.assertRaisesRegex(ValueError, "gTOOLtype"):
            self.check(source_tools=source)
        text = self.assert_level("review")
        for token in ("unknown", "mystery", "第 2 行"):
            self.assertIn(token, text)
        with self.assertRaisesRegex(ValueError, "gTOOLtype"):
            verify_drl(parse_drl(_DRL.encode()), "f01_", _MM, _NC, _REG, source_tools=source)
        self.findings.clear()
        self.check(source_tools="set gTOOLtype=(plated via)")
        self.assertFalse(self.findings)

    def test_incomplete_nc_does_not_mask_independent_wrong_tool_units_and_tool_type(self):
        nc = _NC.replace("Plate Plate", "unknown Plate")
        raw = _DRL.replace("0.400", "0.401").replace("0.300", "0.302")
        with self.assertRaisesRegex(ValueError, "镀别"):
            self.check(raw, nc=nc, inch_features=_MM, source_tools="set gTOOLtype=(unknown)")
        errors = [f.message for f in self.findings if f.level == "error"]
        self.assertEqual(len(errors), 1)
        self.assertIn("T02", errors[0])
        self.assertIn("401", errors[0])
        reviews = "\n".join(f.message for f in self.findings if f.level == "review")
        for token in ("镀别", "gTOOLtype", "双单位", "FEATURES 第 4 行"):
            self.assertIn(token, reviews)

    def test_unknown_nc_does_not_prove_missing_numbers_or_ambiguous_counts(self):
        for nc in (_NC.replace("TOOL=(1 2)", "TOOL=(bad 2)"),
                   _NC.replace("TOOL=(1 2)", "TOOL=(2 2)").replace("Plate Plate", "unknown Plate")):
            self.findings.clear()
            with self.assertRaises(ValueError):
                self.check(raw=_DRL.replace("0.400", "0.402").replace("T01", "T03"), nc=nc)
            self.assert_level("review")

    def test_bad_nc_preserves_independent_hit_counts_and_inch_row_count_error(self):
        raw = _DRL.replace("G85X5.000Y1.000", "")
        nc = _NC.replace("Plate Plate", "unknown Plate")
        with self.assertRaisesRegex(ValueError, "镀别"):
            self.check(raw, nc=nc, inch_features=_HEADER)
        confirmed = "\n".join(f.message for f in self.findings if f.level == "error")
        self.assertIn("T02", confirmed)
        self.assertIn("加工数", confirmed)
        self.assertNotIn("T01", confirmed)
        self.assertTrue(any("双单位" in f.message for f in self.findings))

    def test_bad_nc_and_bad_inch_header_do_not_hide_bad_metric_features(self):
        with self.assertRaisesRegex(ValueError, "NC 刀表"):
            self.check(mm=_MM.replace("r400", "rect400"), nc="bad", inch_features="wrong")
        text = self.assert_level("review")
        self.assertIn("层名", text)
        self.assertIn("rect400", text)
