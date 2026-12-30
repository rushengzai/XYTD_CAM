"""从独立构造的本层图元、NC 报告和 Excellon 字节核对，禁止从成品反算输入。"""

import unittest
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.verify import DrillRegistration, DrillRepeat, preflight_drill_features, verify_drl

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

    def test_nc_field_errors_are_specific_and_ordered(self):
        table = _TABLE
        for old, new, expected in (
            ("Plate", "Laser", "NC 刀表镀别（ncrepTYPE）暂不支持：'Laser'。"),
            (".overlay", "edit", "NC 刀表 Step（ncrepSTEP）异常：'edit'，预期 '.overlay'。"),
            ("hole", "arc", "NC 刀表孔型（ncrepSHAPE）暂不支持：'arc'。"),
            ("HITS=(2)", "HITS=(2x)", "NC 刀表加工数（ncrepHITS）无效：'2x'。"),
            ("TOOL=(1)", "TOOL=(0)", "NC 刀表刀号（ncrepTOOL）无效：'0'。"),
        ):
            table = table.replace(old, new)
            with self.subTest(field=old), self.assertRaises(ValueError) as caught:
                self.check(table=table)
            self.assertEqual(str(caught.exception), expected)
        for value in ("C:/private/data", "10.001,20.003", "x" * 100):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "ncrepTYPE.*已隐藏"):
                self.check(table=_TABLE.replace("Plate", f"'{value}'"))

    def test_protocol_enum_contract(self):
        from xytd_cam.modules.drl import basics as drl_types
        from xytd_cam.modules.drl import verify as drl_verify
        from xytd_cam.modules import delete_dup_hole
        import xytd_cam.modules.drill.table as drill_table

        self.assertEqual(drl_verify._ALLOWED_NC_SHAPES, drl_types.NC_REPORT_SHAPES)
        self.assertEqual(drl_verify._ALLOWED_NC_TYPES, drl_types.NC_REPORT_TYPES)
        self.assertEqual(drl_verify._ALLOWED_TOOL_TYPES, drl_types.TOOL_TYPES)
        self.assertEqual(drl_verify._ALLOWED_TOOL_TYPE2, drl_types.TOOL_TYPE2_VALUES)
        self.assertIs(drill_table._TYPE_PARAM, drl_types.TOOLS_TAB_TYPE_PARAM)
        self.assertIn(f"(pp_drill={drl_types.DFM_DRILL_PARAM})", delete_dup_hole.DFM_PARAMS)
        self.assertEqual(drl_types.NC_REPORT_SHAPES, ("hole", "slot", "text"))
        self.assertEqual(drl_types.NC_REPORT_TYPES, ("Plate", "Nplate", "Via"))
        self.assertEqual(drl_types.TOOL_TYPES, ("plated", "non_plated", "via"))
        self.assertEqual(drl_types.TOOL_TYPE2_VALUES, ("standard", "press_fit", "laser", "photo"))
        for plating in ("Plate", "Nplate", "Via"):
            self.check(table=_TABLE.replace("Plate", plating))
        for plating in ("via", "Pressfit", "Laser", "Photo", "other", "PTH - Pressfit", "Via - Laser", "Via - Photo"):
            with self.subTest(plating=plating), self.assertRaisesRegex(ValueError, "ncrepTYPE.*" + plating):
                self.check(table=_TABLE.replace("Plate", f"'{plating}'"))
        for shape in ("Hole", "Slot", "TEXT", "oval", "other"):
            with self.subTest(shape=shape), self.assertRaisesRegex(ValueError, "ncrepSHAPE.*" + shape):
                self.check(table=_TABLE.replace("hole", shape))
        for plating in ("Via", "pressfit", "laser", "photo", "other"):
            with self.subTest(plating=plating), self.assertRaisesRegex(ValueError, "第 2 行.*gTOOLtype.*" + plating):
                preflight_drill_features("f01_", _HEADER + _PADS, f"set gTOOLtype=(plated {plating})",
                                         allow_lt_features=True)
        preflight_drill_features(
            "f01_", _HEADER + _PADS,
            "set gTOOLtype=(plated plated via via via non_plated)\n"
            "set gTOOLtype2=(standard press_fit standard laser photo standard)\n",
            allow_lt_features=True,
        )
        for bad_type2 in ("pressfit", "blind", "buried", "other"):
            with self.subTest(type2=bad_type2), self.assertRaisesRegex(ValueError, "第 2 行.*gTOOLtype2.*" + bad_type2):
                preflight_drill_features(
                    "f01_", _HEADER + _PADS,
                    f"set gTOOLtype=(plated via)\nset gTOOLtype2=(standard {bad_type2})\n",
                    allow_lt_features=True,
                )

    def test_e105_mixed_type2_and_via_slot_replay(self):
        # 2026-12-22 e105 实测回放：同径 press_fit/laser/photo 在 ncd_tools_table 合并为单行，slot+Via 正常导出。
        reg = DrillRegistration.from_profile(_LIMITS, "1.0000", "1.0000", 0, False)
        features = _HEADER + (
            "#P 10 10 r250 P 1 0 N;.drill=plated\n"
            "#P 15 10 r250 P 2 0 N;.drill=plated,.plated_type=press_fit\n"
            "#P 20 10 r350 P 3 0 N;.drill=via\n"
            "#P 25 10 r350 P 4 0 N;.drill=via,.via_type=laser\n"
            "#P 30 10 r350 P 5 0 N;.drill=via,.via_type=photo\n"
            "#L 40 10 42 10 r1000 P 6 ;.drill=via"
        )
        source_tools = (
            "set gTOOLtype=(plated plated via via via via)\n"
            "set gTOOLtype2=(standard press_fit standard laser photo standard)\n"
        )
        table = (
            "set ncrepTOOL=(1 2 3)\n"
            "set ncrepSIZE=(250 350 1000)\n"
            "set ncrepFINISH_SIZE=(-1 -1 -1)\n"
            "set ncrepSHAPE=(hole hole slot)\n"
            "set ncrepTYPE=(Plate Via Via)\n"
            "set ncrepHITS=(2 3 1)\n"
            "set ncrepSTEP=(.overlay .overlay .overlay)\n"
        )
        raw = (
            "M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.250\nT02C0.350\nT03C1.000\nDETECT,ON\nATC,ON\n%\nG93X0Y0\n"
            "T01\nX10.000Y10.000\nX15.000Y10.000\n"
            "T02\nX20.000Y10.000\nX25.000Y10.000\nX30.000Y10.000\n"
            "T03\nX40.000Y10.000G85X42.000Y10.000\nM30\n"
        )
        preflight_drill_features("f01_", features, source_tools, allow_lt_features=True)
        verify_drl(parse_drl(raw.encode("ascii")), "f01_", features, table, reg)

    def test_preflight_blocks_unsupported_features_before_dedup(self):
        def check(line, lt=True):
            preflight_drill_features("f01_", _HEADER + _PADS + "\n" + line, "set gTOOLtype=(plated via)",
                                     allow_lt_features=lt)

        oval = "#P 1 2 oval1480.52x501.88 P 5 90 N"
        slot = "L 1 2 3 4 r201 P 1"
        pad = "P 1 2 r201 P 1"
        text = ("T 0 0 canned_57 P 0 N 3.0226 4.2164 1.31234 '$$job $$layer -FK' "
                "1;.canned_text,.nomenclature,.drill=non_plated")
        tail = ";.drill_first_last=last"
        dot = "#L 1 2 1.0 2.00 r350 P 1;.canned_text"
        for good in (oval, text, "#" + text, text.replace("$$layer", "$$LaYeR"), slot, pad + tail, dot,
                     slot + ";.comment='note .canned_text'", "#12 " + dot):
            check(good)
        for bad, reason in (("#A 1 2", "#A"), ("#S", "#S"), (pad.replace("r201", "rect201"), "rect201"),
                            (slot + ";.canned_text", "非零长"), (dot.replace(" P ", " N "), "极性"),
                            (slot.replace(" P ", " N "), "极性"), (pad + ";.drill_first_last=first", "尾孔"),
                            (oval.replace("90", "45"), "oval1480.52x501.88.*45"), (oval + tail, "尾孔"),
                            (slot + tail, "尾孔"), (text.replace("canned_57", "custom"), "文字"),
                            (text.replace("-FK", "-XX"), "文字"), (text + "\n" + text, "单条")):
            number = 5 if "\n" in bad else 4
            with self.subTest(line=bad), self.assertRaisesRegex(ValueError, f"FEATURES 第 {number} 行.*{reason}"):
                check(bad)
        check(text, lt=False)
        for special in (text + "\n" + text, oval):
            with self.assertRaises(ValueError):
                check(special, lt=False)
        with self.assertRaisesRegex(ValueError, "无加工记录"):
            preflight_drill_features("f01_", _HEADER + "\n", "set gTOOLtype=()", allow_lt_features=True)

    def test_only_source_preflight_accepts_exact_zero_length_tail_lines(self):
        def check(rows):
            preflight_drill_features("f01_", _HEADER + rows, "set gTOOLtype=(plated)", allow_lt_features=True)

        tail = ".drill_first_last=last"
        line = "#L 27.8582375 3.948865 27.8582375 3.948865 r552 P 3 ;" + tail
        check(line)
        check(line + "\n#12 L 1 2 1.0 2.00 r201 P 1;.drill=plated," + tail)
        for bad in (line.replace("27.8582375", "27.8582376", 1), line.replace("=last", "=first"),
                    line + "," + tail, line + ",.note='x'", line + ',.note="x"', line + ",.canned_text",
                    line.replace("r552", "r0"), line.replace("r552", "rect552"), line.replace("P 3", "N 3"),
                    line.replace("P 3", "P ?"), line.replace("=last", "=lastx")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check(bad)
        text = ("#T 0 0 canned_57 P 0 N 3.0226 4.2164 1.31234 '$$job $$layer -FK' "
                "1;.canned_text,.nomenclature,.drill=non_plated")
        check(text)
        with self.assertRaisesRegex(ValueError, "文字"):
            check(text.replace("1.31234", "1.64042"))
        with self.assertRaisesRegex(ValueError, "首尾孔属性无法确认"):
            self.check("#P 1 1 r201 P 0 0 N\n#L 2 2 2 2 r201 P 0;" + tail)
        findings = []
        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
        with self.assertRaises(ValueError):
            verify_drl(parse_drl(_DRL.encode()), "f01_", _HEADER + line, "", reg, findings=findings)
        self.assertTrue(any("首尾孔属性无法确认" in item.message for item in findings))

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

    def test_lt_hole_rounding_needs_one_integer_nc_diameter_and_one_source_diameter(self):
        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
        raw = _DRL.replace("0.201", "0.850")
        nc = _TABLE.replace("(201)", "(850)")
        mm = _HEADER + "#P 1 1 r849.99 P 1 0 N\n#P 2 2 r849.99 P 1 0 N"
        inch = _HEADER + "#P 0.0393701 0.0393701 r33.464 P 1 0 N\n#P 0.0787402 0.0787402 r33.464 P 1 0 N"

        def check(metric=mm, imperial=inch, table=nc, payload=raw):
            verify_drl(parse_drl(payload.encode()), "f01_", metric, table, reg, inch_features=imperial)

        check()
        check(mm.replace("849.99", "850.01"), inch.replace("33.464", "33.465"))
        for size in ("849.989999999999", "849.98"):
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, "无对应"):
                check(mm.replace("849.99", size))
        with self.assertRaisesRegex(ValueError, "无对应"):
            check(imperial=None)
        with self.assertRaisesRegex(ValueError, "无对应"):
            check(table=nc.replace("(850)", "(849.995)"))
        with self.assertRaisesRegex(ValueError, "双单位图元刀径不一致"):
            check(imperial=inch.replace("33.464", "33.465"))
        for point, coord in (("1 1", "0.0393701"), ("2 2", "0.0787402")):
            with self.subTest(point=point), self.assertRaisesRegex(ValueError, "多个圆孔图元刀径"):
                check(mm.replace(point + " r849.99", point + " r850"),
                      inch.replace(coord + " r33.464", coord + " r33.465"))
        split = _SPLIT.replace("201.1 201.2", "850 849.98")
        two = raw.replace("DETECT", "T02C0.850\nDETECT").replace("X2.", "T02\nX2.")
        second = mm.replace("2 2 r849.99", "2 2 r849.98")
        check(second.replace("849.99", "850"), inch.replace("33.464", "33.465", 1), split, two)
        with self.assertRaisesRegex(ValueError, "FEATURES 第 2 行.*无对应"):
            check(second, inch, split, two)

    def test_table_groups_must_be_unambiguous(self):
        rows = _SPLIT.replace("201.1 201.2", "201 201").replace("(1 2)", "(1 1)")
        self.check(table=rows.replace("Plate Plate", "Plate Nplate"))
        for table in (rows, _TABLE.replace("(201)", "(201.5)"), _TABLE.replace("Plate", "other"),
                      _TABLE.replace("Plate", "via"), _TABLE.replace(".overlay", "edit"),
                      _TABLE.replace("hole", "text"), _TABLE + "set ncrepSIZE=(201)\n",
                      _TABLE.replace("(201)", "(201 201)"), _TABLE.replace("HITS=(2)", "HITS=(2x)"),
                      "", "not a table"):
            with self.subTest(table=table), self.assertRaises(ValueError):
                self.check(table=table)

    def test_finished_diameter_is_not_checked(self):
        # 现场 T03：钻径 150 µm、成品径 150.11 µm。成品径不参与导出核验。
        raw = _DRL.replace("0.201", "0.150")
        pads = _PADS.replace("r201", "r150")
        table = _TABLE.replace("(201)", "(150)")
        for finish in ("150.11", "-2", "9999999999", "unknown"):
            with self.subTest(finish=finish):
                self.check(pads, table.replace("FINISH_SIZE=(-1)", f"FINISH_SIZE=({finish})"), raw)
        self.check(pads, table.replace("set ncrepFINISH_SIZE=(-1)\n", ""), raw)

    def test_via_plating_merges_holes_and_slots_while_keeping_guards(self):
        preflight_drill_features("f01_", _HEADER + _PADS, "set gTOOLtype=(plated via)", allow_lt_features=True)
        rows = _SPLIT.replace("201.1 201.2", "201 201").replace("(1 2)", "(1 1)")
        self.check(table=_TABLE.replace("Plate", "Via"))
        self.check(table=rows.replace("Plate Plate", "Plate Via"))

        slot_raw = _DRL.replace("0.201", "1.002").replace("\nX2.", "G85X2.")
        slot_table = (_TABLE.replace("(201)", "(1002)").replace("(-1)", "(1000)")
                      .replace("(2)", "(1)").replace("(hole)", "(slot)"))
        self.check("#L 1 1 2 2 r1002 P 0", slot_table.replace("Plate", "Via"), slot_raw)

        slot2_raw = slot_raw.replace("M30\n", "X1.000Y3.000G85X2.000Y3.000\nM30\n")
        slot2_table = (_SPLIT.replace("(1 2)", "(1 1)").replace("201.1 201.2", "1002 1002")
                       .replace("hole hole", "slot slot").replace("Plate Plate", "Plate Via")
                       .replace("-1 -1", "1000 1000"))
        self.check("#L 1 1 2 2 r1002 P 0\n#L 1 3 2 3 r1002 P 0", slot2_table, slot2_raw)

        split_raw = _DRL.replace("DETECT", "T02C0.201\nDETECT").replace("X2.", "T02\nX2.")
        with self.assertRaisesRegex(ValueError, "同径分刀"):
            self.check(_PADS, _SPLIT.replace("201.1 201.2", "201 201").replace("Plate Plate", "Plate Via"), split_raw)
        with self.assertRaisesRegex(ValueError, "原组重复"):
            self.check(table=rows.replace("Plate Plate", "Via Via"))
        with self.assertRaisesRegex(ValueError, "加工数"):
            self.check(table=_TABLE.replace("Plate", "Via").replace("HITS=(2)", "HITS=(1)"))
        with self.assertRaisesRegex(ValueError, "孔位"):
            self.check(table=_TABLE.replace("Plate", "Via"), raw=_DRL.replace("X2.000", "X2.001"))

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

    def test_oval_geometry_uses_short_side_and_registers_endpoints_before_rounding(self):
        from xytd_cam.modules.drl.verify import _feature

        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)
        mm = "#P 25.4 50.8 oval1482.52x501.88 P 2 90 N"
        inch = "#P 1 2 oval58.367x19.759 P 2 90 N"
        self.assertEqual(_feature(mm, reg, inch),
                         (Decimal("501.88"), (25400, 50310), (25400, 51290), False, True))
        rotated = DrillRegistration.from_profile(_LIMITS, "1", "1.001", 90, True)
        self.assertEqual(_feature(mm, rotated, inch)[1:3],
                         ((249940, 224600), (248958, 224600)))
        for a, b in (("90", "0"), ("90", "180")):
            self.assertEqual(_feature(mm.replace(a, b), reg, inch.replace(a, b))[1:3],
                             ((24910, 50800), (25890, 50800)))
        for bad in (inch.replace("19.759", "19.76"), inch.replace("58.367", "58.368"),
                    inch.replace("90 N", "0 N"), inch.replace("P 2", "P 3"), inch + ";.x=1", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _feature(mm, reg, bad)
        for a, b in (("90 N", "45 N"), ("90 N", "90 Z"), ("90 N", ""), ("P 2", "N 2"),
                     ("90 N", "90 N;.drill_first_last=last")):
            with self.subTest(value=b), self.assertRaises(ValueError):
                _feature(mm.replace(a, b), reg, inch.replace(a, b))

    def test_panel_oval_slots_keep_two_nc_tools_with_the_same_rounded_header_diameter(self):
        # 现场三种长圆符号。两把刀在 DRL 中都声明 0.502 mm，仍须按 NC 原径分别归属。
        mm = _HEADER + "\n" * 47 + (
            "#P 23.0995 53.8402625 oval1480.52x501.88 P 5 90 N;.drill=plated\n"
            "#P 20.8994775 53.8413625 oval1482.98x502.13 P 3 90 N;.drill=plated\n"
            "#P 25.29952 53.8487675 oval1497.79x502.13 P 3 90 N;.drill=plated")
        inch = _HEADER + "\n" * 47 + (
            "#P 0.9094291 2.1196954 oval58.288x19.759 P 5 90 N;.drill=plated\n"
            "#P 0.8228141 2.1197387 oval58.385x19.769 P 3 90 N;.drill=plated\n"
            "#P 0.9960441 2.1200302 oval58.968x19.769 P 3 90 N;.drill=plated")
        table = (_SPLIT.replace("201.1 201.2", "501.88 502.13").replace("hole hole", "slot slot")
                 .replace("HITS=(1 1)", "HITS=(1 2)").replace("-1 -1", "0 0"))
        payload = (_DRL.replace("T01C0.201", "T01C0.502\nT02C0.502")
                   .replace("X1.000Y1.000", "X23.099Y54.330G85X23.099Y53.351")
                   .replace("X2.000Y2.000", "T02\nX20.899Y54.332G85X20.899Y53.351\n"
                                            "X25.300Y54.347G85X25.300Y53.351"))
        reg = DrillRegistration.from_profile(_LIMITS, "1", "1", 0, False)

        def verify(data, metric=mm, imperial=inch):
            verify_drl(parse_drl(data.encode()), "f01_", metric, table, reg, inch_features=imperial)

        preflight_drill_features("f01_", mm, "set gTOOLtype=(plated plated)", allow_lt_features=True)
        verify(payload)
        verify(payload.replace("Y54.330G85X23.099Y53.351", "Y53.351G85X23.099Y54.330"))
        for bad in (payload.replace("54.330", "54.331"), payload.replace("53.351", "53.350", 1),
                    payload.replace("X23.099", "X20.899").replace("X20.899Y54.332", "X23.099Y54.332"),
                    payload.replace("X25.300Y54.347G85X25.300", "X20.899Y54.332G85X20.899")):
            with self.subTest(data=bad), self.assertRaisesRegex(ValueError, "端点"):
                verify(bad)
        with self.assertLogs("xytd_cam.modules.drl.verify", "ERROR") as logs, self.assertRaisesRegex(
                ValueError, "FEATURES 第 49 行"):
            verify(payload, imperial=inch.replace("58.288", "58.289"))
        self.assertEqual(logs.records[0].drl_feature[2:], (mm.splitlines()[48],
                         inch.splitlines()[48].replace("58.288", "58.289")))

    def test_oval_cannot_hide_reversal_or_duplicate_of_directed_slot(self):
        from collections import Counter
        from xytd_cam.modules.drl.verify import _operation_differences
        a, b = (1000, 2000), (2000, 2000)
        forward, reverse = ("T01", a, b), ("T01", b, a)
        directed, ovals = Counter([forward]), Counter([forward])
        for actual in ([forward, forward], [forward, reverse]):
            self.assertEqual(_operation_differences(directed, ovals, Counter(actual)), ({}, {}))
        self.assertEqual(_operation_differences(directed, ovals, Counter([reverse, reverse])),
                         ({forward: 1}, {reverse: 1}))
        self.assertEqual(_operation_differences(directed, ovals, Counter([forward, forward, reverse])),
                         ({}, {reverse: 1}))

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
        for bad in ("", report.replace("drill_size=(1299.97)", "drill_size=(1299.98)"), report.replace("(1)", "(2)"),
                    report.replace("plated", "non_plated"), report.replace("tol=(0)", "tol=(1)")):
            with self.assertRaises(ValueError):
                verify_drl(drl, "f01_", mm, nc, reg, inch_features=inch, source_tools=bad)
        for bad in (inch.replace("51.18", "51.181"), inch.replace("P 7", "P 8"),
                    inch.replace("f01_", "f02_"), inch + "\n" + inch, ""):
            with self.assertRaises(ValueError):
                verify_drl(drl, "f01_", mm, nc, reg, inch_features=bad, source_tools=report)
        for finish in ("1299", "150.11", "-2", "unknown"):
            with self.subTest(finish=finish):
                changed_nc = nc.replace("FINISH_SIZE=(1300)", f"FINISH_SIZE=({finish})")
                changed_report = report.replace("finish_size=(1299.97)", f"finish_size=({finish})")
                verify_drl(drl, "f01_", mm, changed_nc, reg, inch_features=inch, source_tools=changed_report)
        verify_drl(drl, "f01_", mm, nc.replace("set ncrepFINISH_SIZE=(1300)\n", ""), reg,
                   inch_features=inch, source_tools=report.replace("set gTOOLfinish_size=(1299.97)\n", ""))

    def test_lt_text_shared_tool_ignores_finish_and_still_checks_each_hole(self):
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

        def check(finish=400, source=report, payload=raw, table=nc, marker="#T"):
            table = table.replace("FINISH_SIZE=(400 400)", f"FINISH_SIZE=(400 {finish})")
            verify_drl(parse_drl(payload.encode()), "f01_", mm.replace("#T", marker), table, reg,
                       inch_features=inch.replace("#T", marker),
                       source_tools=source, job="board")

        dots = [(Decimal("0.1"), Decimal("0.1"), Decimal("15.748"))]
        preflight_drill_features("f01_", mm, report, allow_lt_features=True)
        with patch("xytd_cam.modules.drl.verify.expand_lt_text", return_value=dots):
            check()
            check(marker="T")
            for finish in (-1, 0, 399, "150.11", "unknown"):
                check(finish)
                check(finish, report.replace("finish_size=(400)", f"finish_size=({finish})"))
            check(table=nc.replace("set ncrepFINISH_SIZE=(400 400)\n", ""),
                  source=report.replace("set gTOOLfinish_size=(400)\n", ""))
            for bad_plating in ("Plate", "Via"):
                with self.assertRaisesRegex(ValueError, "文字刀组"):
                    check(table=nc.replace("Nplate", bad_plating))
            for bad in (report.replace("count=(1)", "count=(2)"),
                        report.replace("gTOOLtype=(non_plated)", "gTOOLtype=(plated)"),
                        report.replace("gTOOLtype2=(standard)", "gTOOLtype2=(laser)")):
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

    def test_registration_allows_empty_or_offset_profile_only_when_unrotated_and_unmirrored(self):
        empty = {"gPROF_LIMITSxmin": "0", "gPROF_LIMITSymin": "0", "gPROF_LIMITSxmax": "0", "gPROF_LIMITSymax": "0"}
        offset = {"gPROF_LIMITSxmin": "-5", "gPROF_LIMITSymin": "10", "gPROF_LIMITSxmax": "120", "gPROF_LIMITSymax": "80"}
        for limits in (empty, offset):
            reg = DrillRegistration.from_profile(limits, "1.0001", "1.0002", 0, False)
            self.assertEqual(reg.point("10", "20"), (10001, 20004))
            for angle, mirror in ((90, False), (180, False), (270, False), (0, True)):
                with self.assertRaisesRegex(ValueError, "旋转或镜像"):
                    DrillRegistration.from_profile(limits, "1", "1", angle, mirror)
        self.assertNotEqual(
            DrillRegistration.from_profile(empty, "1", "1", 0, False),
            DrillRegistration.from_profile(offset, "1", "1", 0, False),
        )
