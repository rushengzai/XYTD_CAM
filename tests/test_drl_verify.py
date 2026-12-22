"""从独立构造的本层图元、NC 报告和 Excellon 字节核对，禁止从成品反算输入。"""

import unittest
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

from xytd_cam.core.drl_parser import parse_drl
from xytd_cam.core.drl_verify import DrillRegistration, DrillRepeat, verify_drl

_LIMITS = dict(gPROF_LIMITSxmin="0", gPROF_LIMITSymin="0", gPROF_LIMITSxmax="250", gPROF_LIMITSymax="300")
_HEADER = "### Layer - f01_ features data ###\n"
_DRL = ("M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.201\nDETECT,ON\nATC,ON\n%\nG93X0Y0\n"
        "T01\nX1.000Y1.000\nX2.000Y2.000\nM30\n")
_TABLE = """set ncrepTOOL=(1)
set ncrepSIZE=(201)
set ncrepHITS=(2)
set ncrepSHAPE=(hole)
set ncrepTYPE=(Plate)
set ncrepFINISH_SIZE=(-1)
set ncrepSTEP=(.overlay)
"""
_PADS = "#P 1 1 r201 P 0 0 N\n#2 #P 2 2 r201 P 0 0 N"
_SPLIT = """set ncrepTOOL=(1 2)
set ncrepSIZE=(201.1 201.2)
set ncrepHITS=(1 1)
set ncrepSHAPE=(hole hole)
set ncrepTYPE=(Plate Plate)
set ncrepFINISH_SIZE=(-1 -1)
set ncrepSTEP=(.overlay .overlay)
"""


class DrillVerificationTests(unittest.TestCase):
    def check(self, pads=_PADS, table=_TABLE, raw=_DRL, layer="f01_"):
        reg = DrillRegistration.from_profile(_LIMITS, "1.0000", "1.0000", 0, False)
        verify_drl(parse_drl(raw.encode("ascii")), layer, _HEADER + pads, table, reg)

    def test_same_location_must_have_source_and_report_multiplicity(self):
        both = _PADS.replace("2 2", "1 1")
        double = _DRL.replace("X2.000Y2.000", "X1.000Y1.000")
        self.check(both, raw=double)
        with self.assertRaisesRegex(ValueError, "加工次数"):
            self.check(raw=double)
        with self.assertRaisesRegex(ValueError, "加工数"):
            self.check(both, _TABLE.replace("HITS=(2)", "HITS=(1)"), double)

    def test_distinct_original_diameters_sharing_rounded_size_cannot_swap_tools(self):
        raw = _DRL.replace("DETECT", "T02C0.201\nDETECT").replace("X2.", "T02\nX2.")
        pads = _PADS.replace("1 1 r201", "1 1 r201.1").replace("2 2 r201", "2 2 r201.2")
        self.check(pads, _SPLIT, raw)
        with self.assertRaisesRegex(ValueError, "孔位"):
            self.check(pads, _SPLIT.replace("(1 2)", "(2 1)"), raw)
        with self.assertRaisesRegex(ValueError, "同径分刀"):
            self.check(_PADS, _SPLIT.replace("201.1 201.2", "201 201"), raw)

    def test_table_groups_and_finish_must_be_unambiguous(self):
        rows = _SPLIT.replace("201.1 201.2", "201 201").replace("(1 2)", "(1 1)")
        self.check(table=rows.replace("Plate Plate", "Plate Nplate"))
        for table in (rows, _TABLE.replace("-1", "-0.2"), _TABLE.replace("-1", "9999999999"),
                      _TABLE.replace("(201)", "(201.5)"), _TABLE.replace("Plate", "other"),
                      _TABLE.replace(".overlay", "edit"), _TABLE.replace("hole", "text"),
                      _TABLE + "set ncrepSIZE=(201)\n", _TABLE.replace("(201)", "(201 201)"),
                      _TABLE.replace("HITS=(2)", "HITS=(2x)"), "", "not a table"):
            with self.subTest(table=table), self.assertRaises(ValueError):
                self.check(table=table)

    def test_tail_must_close_the_right_section_and_only_once(self):
        self.check(_PADS + " ;.drill_first_last=last")
        for attrs in (".drill_first_last=last", ".DRILL_FIRST_LAST=last", ".drill_first_last=first",
                      ".drill_first_last=2", '.comment=" .drill_first_last=last"'):
            with self.subTest(attrs=attrs), self.assertRaisesRegex(ValueError, "尾孔"):
                self.check(_PADS.replace("\n", " ;" + attrs + "\n"))
        with self.assertRaisesRegex(ValueError, "尾孔"):
            self.check(_PADS + " ;.drill_first_last=last,.drill_first_last=last")

    def test_incomplete_wrong_layer_or_uninterpreted_features_block(self):
        for pads in ("", _PADS.replace(" P 0", " N 0"), _PADS.replace("r201", "r202"),
                     _PADS.replace("#P", "#T"), _PADS.replace("2 2", "2 NaN"),
                     _PADS.replace("0 N", "X N"), _PADS + "\n#S", _PADS.replace("r201", "rect201")):
            with self.subTest(pads=pads), self.assertRaises(ValueError):
                self.check(pads)
        with self.assertRaisesRegex(ValueError, "层名"):
            self.check(layer="f02_")

    def test_g85_directed_endpoints_and_slot_plus_two(self):
        raw = _DRL.replace("0.201", "1.002").replace("\nX2.", "G85X2.")
        table = _TABLE.replace("(201)", "(1002)").replace("(-1)", "(1000)").replace("(2)", "(1)")
        table = table.replace("(hole)", "(slot)")
        self.check("#L 1 1 2 2 r1002 P 0", table, raw)
        for coords in ("2 2 1 1", "1 1 2 2.001", "1.001 1 2 2"):
            with self.subTest(coords=coords), self.assertRaisesRegex(ValueError, "端点"):
                self.check(f"#L {coords} r1002 P 0", table, raw)

    def test_registration_scales_first_rotates_clockwise_and_mirrors_last(self):
        # 250 × 300 涨缩后为 250.025 × 300.09，点 (10,20) 变为 (10.001,20.006)。
        for angle, x, y, reflected in ((0, 10001, 20006, 240024), (90, 20006, 240024, 280084),
                                       (180, 240024, 280084, 10001), (270, 280084, 10001, 20006)):
            for mirror in (True, False):
                reg = DrillRegistration.from_profile(_LIMITS, "1.0001", "1.0003", angle, mirror)
                self.assertEqual(reg.point("10", "20"), (reflected if mirror else x, y))
        reg = DrillRegistration.from_profile(_LIMITS, "1.00001", "1", 0, False)
        self.assertEqual(reg.point("50", "-0.0005"), (50001, -1))

    def test_lt_reads_both_units_before_rounding_and_rejects_one_micron_changes(self):
        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
        scaled = DrillRegistration.from_profile(_LIMITS, "1.0001", "1.0003", 0, False)
        for registration, mm, inch, expected in (
                (reg, "223.5255", "8.8002165", 223525),
                (scaled, "90.6914325", "3.5705288", 90700),
                (scaled, "84.918", "3.3432288", 84927),
                (scaled, "165", "6.4960621", 165016),
                (scaled, "183.4931525", "7.2241399", 183511),
                (scaled, "205.155", "8.0769676", 205175)):
            with self.subTest(mm=mm):
                self.assertEqual(registration.paired_point((mm, "0"), (inch, "0")), (expected, 0))
        with self.assertRaisesRegex(ValueError, "不一致"):
            reg.paired_point(("165", "0"), ("6.4961", "0"))
        with self.assertRaisesRegex(ValueError, "网格"):
            reg.paired_point(("1.0000001", "0"), ("0.0393701", "0"))

    def test_dual_units_do_not_select_candidate_from_output(self):
        reg = DrillRegistration.from_profile(_LIMITS, "1.00001", "1.0003", 0, False)
        table = _TABLE.replace("(2)", "(1)")
        metric = _HEADER + "#P 50.15 79.68708 r201 P 1 0 N"
        inch = _HEADER + "#P 1.9744094 3.1372866 r7.913 P 1 0 N"
        raw = _DRL.replace("X1.000Y1.000\nX2.000Y2.000", "X50.151Y79.711")
        child = _HEADER.replace("f01_", "f01")
        sr = {"gSR" + k: [v] for k, v in dict(step="set", nx="1", ny="1", xa="5", ya="5",
                                               dx="0", dy="0", angle="0", mirror="no").items()}
        proof = DrillRepeat(sr, dict(sr, gSRxa=["0.1968504"], gSRya=["0.1968504"]),
                            child + "#P 45.15 74.68708 r201 P 7 0 N",
                            child + "#P 1.7775591 2.9404362 r7.913 P 7 0 N", child, child)

        def check(payload, witness=None):
            verify_drl(parse_drl(payload.encode()), "f01_", metric, table, reg,
                       inch_features=inch, read_repeat=witness)

        wrong = raw.replace("50.151", "50.150")
        for value in (raw, wrong):
            with self.assertRaisesRegex(ValueError, "多个不同"):
                check(value)
        check(raw, lambda: proof)
        with self.assertRaisesRegex(ValueError, "孔位"):
            check(wrong, lambda: proof)
        for invalid in (replace(proof, metric=dict(sr, gSRangle=["90"])),
                        replace(proof, child_mm=child),
                        replace(proof, child_inch=proof.child_inch.replace("1.777", "1.778"))):
            with self.assertRaises(ValueError):
                check(raw, lambda: invalid)

    def test_lt_slot_conversion_requires_all_source_and_assignment_evidence(self):
        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
        drl = parse_drl(_DRL.replace("0.201", "1.300").replace("\nX2.", "G85X2.").encode())
        nc = _TABLE.replace("(201)", "(1300)").replace("(-1)", "(1300)").replace("(2)", "(1)")
        nc = nc.replace("(hole)", "(slot)")
        mm = _HEADER + "#L 1 1 2 2 r1299.97 P 7"
        inch = _HEADER + "#L 0.0393701 0.0393701 0.0787402 0.0787402 r51.18 P 7"
        report = ("set gTOOLdrill_size=(1299.97)\nset gTOOLfinish_size=(1299.97)\n"
                  "set gTOOLshape=(slot)\nset gTOOLtype=(plated)\nset gTOOLtype2=(standard)\n"
                  "set gTOOLcount=(1)\nset gTOOLmin_tol=(0)\nset gTOOLmax_tol=(0)\n")
        verify_drl(drl, "f01_", mm, nc, reg, inch_features=inch, source_tools=report)
        for bad in ("", report.replace("97", "98"), report.replace("(1)", "(2)"),
                    report.replace("plated", "non_plated"), report.replace("tol=(0)", "tol=(1)")):
            with self.assertRaises(ValueError):
                verify_drl(drl, "f01_", mm, nc, reg, inch_features=inch, source_tools=bad)
        for bad in (inch.replace("51.18", "51.181"), inch.replace("P 7", "P 8"),
                    inch.replace("f01_", "f02_"), inch + "\n" + inch, ""):
            with self.assertRaises(ValueError):
                verify_drl(drl, "f01_", mm, nc, reg, inch_features=bad, source_tools=report)
        with self.assertRaises(ValueError):
            verify_drl(drl, "f01_", mm, nc.replace("FINISH_SIZE=(1300)", "FINISH_SIZE=(1299)"),
                       reg, inch_features=inch, source_tools=report)

    def test_lt_text_shared_tool_accepts_matching_finish_and_still_checks_each_hole(self):
        # 同一把刀分别加工普通镀孔和非镀文字孔。仅替代外部字体的点阵展开。
        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
        raw = _DRL.replace("0.201", "0.400").replace("X2.000Y2.000", "X2.540Y2.540")
        nc = (_SPLIT.replace("(1 2)", "(1 1)").replace("201.1 201.2", "400 400")
              .replace("hole hole", "hole text").replace("Plate Plate", "Plate Nplate")
              .replace("-1 -1", "400 400"))
        mm = _HEADER + ("#P 1 1 r400 P 0 0 N\n#T 0 0 canned_57 P 0 N 3.0226 4.2164 1.31234 "
                        "'$$job $$layer -FK' 1;.canned_text,.nomenclature,.drill=non_plated")
        inch = mm.replace("1 1 r400", "0.0393701 0.0393701 r15.748").replace("3.0226 4.2164", "0.119 0.166")
        report = ("set gTOOLdrill_size=(400)\nset gTOOLfinish_size=(400)\n"
                  "set gTOOLshape=(hole)\nset gTOOLtype=(non_plated)\nset gTOOLtype2=(standard)\n"
                  "set gTOOLcount=(1)\nset gTOOLmin_tol=(0)\nset gTOOLmax_tol=(0)\n")

        def check(finish=400, source=report, payload=raw, table=nc):
            table = table.replace("FINISH_SIZE=(400 400)", f"FINISH_SIZE=(400 {finish})")
            verify_drl(parse_drl(payload.encode()), "f01_", mm, table, reg, inch_features=inch,
                       source_tools=source, job="board")

        dots = [(Decimal("0.1"), Decimal("0.1"), Decimal("15.748"))]
        with patch("xytd_cam.core.drl_verify.expand_lt_text", return_value=dots):
            check()
            zero = report.replace("finish_size=(400)", "finish_size=(0)")
            for finish in (-1, 0, 400):
                check(finish, zero)
            with self.assertRaisesRegex(ValueError, "文字刀组"):
                check(399)
            with self.assertRaisesRegex(ValueError, "文字刀组"):
                check(table=nc.replace("Nplate", "Plate"))
            for bad in (report.replace("finish_size=(400)", "finish_size=(399)"),
                        report.replace("count=(1)", "count=(2)")):
                with self.assertRaisesRegex(ValueError, "展平 TOOL"):
                    check(source=bad)
            with self.assertRaisesRegex(ValueError, "孔位"):
                check(payload=raw.replace("X2.540", "X2.541"))

    def test_lt_text_cannot_be_accepted_from_count_or_an_unverified_font(self):
        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
        drl = parse_drl(_DRL.replace("0.201", "0.400").encode())
        nc = _TABLE.replace("(201)", "(400)").replace("(hole)", "(text)").replace("(Plate)", "(Nplate)")
        mm = _HEADER + ("#T 0 0 canned_57 P 0 N 3.0226 4.2164 1.31234 '$$job $$layer -FK' "
                        "1;.canned_text,.nomenclature,.drill=non_plated")
        inch = mm.replace("3.0226 4.2164", "0.119 0.166")
        for invalid in (mm, mm.replace("-FK", "-XX"), mm.replace("canned_57", "other")):
            with self.assertRaisesRegex(ValueError, "字体|文字"):
                verify_drl(drl, "f01_", invalid, nc, reg, inch_features=inch, job="board", font=b"changed")
