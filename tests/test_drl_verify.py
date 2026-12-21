"""从独立构造的本层图元、NC 报告和 Excellon 字节核对，禁止从成品反算输入。"""

import unittest

from xytd_cam.core.drl_parser import parse_drl
from xytd_cam.core.drl_verify import DrillRegistration, verify_drl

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
