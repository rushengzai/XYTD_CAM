"""合成拼板单引用、双单位与有向直槽。源坐标先独立生成，成品只参与最后逐孔核验。"""

from dataclasses import replace
from decimal import Decimal
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from xytd_cam.modules.drl import review as store
from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.registration import DrillRegistration, DrillRepeat, _axis_ticks
from xytd_cam.modules.drl.review import check_fractional_origin, check_xytd_tools
from xytd_cam.modules.drl.verify import verify_drl

_LIMITS = dict(gPROF_LIMITSxmin="0", gPROF_LIMITSymin="0", gPROF_LIMITSxmax="30", gPROF_LIMITSymax="18")
_REG = DrillRegistration.from_profile(_LIMITS, "1.00151", "1.0000", 0, False)
_NC = """set ncrepTOOL=(1 2 3 4)
set ncrepSIZE=(200 300 400 500)
set ncrepSHAPE=(hole hole slot hole)
set ncrepSTEP=(.overlay .overlay .overlay .overlay)
set ncrepHITS=(4 6 4 4)
set ncrepTYPE=(Plate Plate Plate Plate)
"""
_FILE = """M48
METRIC,LZ
VER,1
FMAT,2
T01C0.200
T02C0.300
T03C0.400
T04C0.500
DETECT,ON
ATC,ON
%
G93X0Y0
T01
X1.658Y7.750
X1.658Y1.750
X10.672Y1.750
X10.672Y7.750
T02
X25.038Y9.000
X12.419Y8.000
X3.405Y8.000
X3.405Y2.000
X12.419Y2.000
X26.039Y10.000
T03
X5.408Y8.000G85X6.410Y8.000
X5.408Y2.000G85X6.410Y2.000
X14.422Y2.000G85X15.423Y2.000
X14.422Y8.000G85X15.423Y8.000
T04
X3.405Y10.000
X3.405Y4.000
X12.419Y4.000
X12.419Y10.000
M30
"""
_CHILD = [("0.256", "0.75", 200, 1), ("2", "1", 300, 2), ("2", "3", 500, 4), ("4", "1", 400, 3)]
_LOCAL = [("25", "9", 300, 1), ("26", "10", 300, 1)]


def _fmt(value, inch=False, digits=7):
    return format(round(Decimal(value) / Decimal("25.4"), digits).normalize(), "f") if inch else str(value)


def _features(rows, layer="f01"):
    def build(inch):
        lines = [f"### Layer - {layer} features data ###"]
        for x, y, size, tool in rows:
            at = f"{_fmt(x, inch)} {_fmt(y, inch)}"
            tail = ";.drill_first_last=last" if str(x) == "26" else ""
            symbol = "r" + _fmt(size, inch, 3)
            if size == 400:
                lines.append(f"#L {at} {_fmt(Decimal(x)+1, inch)} {_fmt(y, inch)} {symbol} P {tool} ")
            else:
                lines.append(f"#P {at} {symbol} P {tool} 0 N{tail}")
        return "\n".join(lines) + "\n"
    return build(False), build(True)


def _case(nx=2, ny=2, *, order=None):
    def fields(inch):
        data = dict(step="edit", nx=str(nx), ny=str(ny), angle="0", mirror="no")
        for key, value in dict(xa="1.4", ya=1, dx=9, dy=6).items():
            data[key] = _fmt(value, inch)
        return {"gSR" + key: [value] for key, value in data.items()}

    flat = []
    for col, row in order or [(x, y) for x in range(nx) for y in range(ny)]:
        for x, y, diameter, tool in _CHILD:
            flat.append((Decimal(x) + Decimal("1.4") + 9 * col, Decimal(y) + 1 + 6 * row,
                         diameter, 5 if diameter == 200 else tool))
    proof = DrillRepeat(fields(False), fields(True), *_features(_CHILD), *_features(_LOCAL))
    return proof, *_features(flat + _LOCAL, "f01_")


class PanelRepeatTests(unittest.TestCase):
    def setUp(self):
        self.proof, self.mm, self.inch = _case()
        self.findings = []

    def verify(self, raw=_FILE, reader=None):
        verify_drl(parse_drl(raw.encode("ascii")), "f01_", self.mm, _NC, _REG, inch_features=self.inch,
                   read_repeat=reader, findings=self.findings)

    @staticmethod
    def _tail_source(features, index):
        lines = features.splitlines()
        _, x, y, symbol, _, number, *_ = lines[index].split()
        lines[index] = f"#L {x} {y} {x} {y} {symbol} P {number};.drill_first_last=last"
        return "\n".join(lines)

    def test_local_tail_line_and_converted_text_keep_separate_evidence(self):
        row = store.ReviewLayer("f01", "preflight", self._tail_source(self.proof.local_mm, 2),
                                self._tail_source(self.proof.local_inch, 2))
        check_fractional_origin(row, "jobx", _REG, "risk")
        self.assertFalse(row.findings)
        for proof, mm, inch in ((self.proof, self.mm, self.inch), self._converted()):
            source = replace(proof, local_mm=self._tail_source(proof.local_mm, 2),
                             local_inch=self._tail_source(proof.local_inch, 2))
            self.assertEqual(source.resolve("f01_", mm, inch), proof.resolve("f01_", mm, inch))
            for bad in (replace(source, local_mm=source.local_mm.replace("26 10 26", "26 10 27")),
                        replace(source, local_inch=source.local_inch.replace("1.023622", "1.023621", 1)),
                        replace(source, local_mm=source.local_mm.replace("=last", "=first"),
                                local_inch=source.local_inch.replace("=last", "=first"))):
                with self.assertRaises(ValueError):
                    bad.resolve("f01_", mm, inch)
        self.verify(reader=lambda: replace(self.proof, local_mm=self._tail_source(self.proof.local_mm, 2),
                                           local_inch=self._tail_source(self.proof.local_inch, 2)))

    def test_translated_child_tail_lines_keep_flat_indices_and_copy_order(self):
        proof = replace(self.proof, child_mm=self._tail_source(self.proof.child_mm, 1),
                        child_inch=self._tail_source(self.proof.child_inch, 1))

        def converted(features, append=False, reverse=False):
            lines = features.splitlines()
            targets = list(range(1, 17, 4))
            for i in targets:
                lines[i] += ";.drill_first_last=last"
            if append:
                pads = [lines[i] for i in targets]
                lines = [line for i, line in enumerate(lines) if i not in targets] + (pads[::-1] if reverse else pads)
            return "\n".join(lines)

        # LT 每个刀段只认可最后一个孔。四个子板尾孔分别作为 T01 的四段末孔。
        raw = _FILE.replace("\nX1.658Y1.750", "\nT01\nX1.658Y1.750").replace("\nX10.672", "\nT01\nX10.672")
        self.mm, self.inch = converted(self.mm), converted(self.inch)
        with self.assertRaisesRegex(ValueError, "尾孔"):
            self.verify(reader=lambda: proof)
        self.verify(raw, reader=lambda: proof)
        _, mm, inch = _case()
        self.mm, self.inch = converted(mm, True), converted(inch, True)
        self.verify(raw, reader=lambda: proof)
        self.assertEqual(proof.resolve("f01_", self.mm, self.inch)[16], (662400, 700000))
        with self.assertRaises(ValueError):
            proof.resolve("f01_", converted(mm, True, True), converted(inch, True, True))
        with self.assertRaises(ValueError):
            proof.resolve("f01_", self.mm.replace("=last", "=last,.drill=plated"),
                          self.inch.replace("=last", "=last,.drill=plated"))

    def _converted(self):
        attrs = ";.canned_text,.drill=non_plated"
        text = ("#T 0 0 canned_57 P 0 N 3.0226 4.2164 1.31234 '$$job $$LaYer -FK' "
                "1;.canned_text,.nomenclature,.drill=non_plated")
        dot = "#L 1 1 1 1 r350 P 4;.canned_text"
        old = "#P 2 1 r350 P 4 0 N" + attrs
        local = self.proof.local_mm + "\n".join((text, dot, old))
        inch = self.proof.local_inch + "\n".join((
            text.replace("3.0226 4.2164", "0.119 0.166"),
            "#L 0.0393701 0.0393701 0.0393701 0.0393701 r13.78 P 4;.canned_text",
            "#P 0.0787402 0.0393701 r13.78 P 4 0 N" + attrs,
        ))
        pads = tuple(f"#P {x} 1 r400 P 2 0 N{attrs}" for x in (0, 1))
        proof = replace(self.proof, local_mm=local, local_inch=inch, normalized_canned_text=("r350",),
                        converted_sources=(text, dot), converted_pads=pads)
        mm = self.mm + "\n".join((old.replace("r350", "r400"), *pads))
        inch = self.inch + "\n".join(f"#P {x} 0.0393701 r15.748 P {tool} 0 N{attrs}"
                                     for x, tool in (("0.0787402", 4), ("0", 2), ("0.0393701", 2)))
        return proof, mm, inch

    def test_only_confirmed_text_and_dots_are_removed_from_panel_comparison(self):
        proof, mm, inch = self._converted()
        expected = self.proof.resolve("f01_", self.mm, self.inch)
        self.assertEqual(proof.resolve("f01_", mm, inch), expected)
        for bad in (replace(proof, converted_sources=()), replace(proof, converted_pads=()),
                    replace(proof, normalized_canned_text=()), replace(proof, converted_pads=proof.converted_pads[:1]),
                    replace(proof, local_mm=proof.local_mm.replace("#T 0 0", "#T 1 0")),
                    replace(proof, local_mm=proof.local_mm.replace("1 1 1 1", "1 1 1 2"))):
            with self.assertRaises(ValueError):
                bad.resolve("f01_", mm, inch)
        for change in (mm.replace("#P 25 9", "#P 25 8"), mm.replace("#P 1 1 r400", "#P 2 1 r400"),
                       mm.replace("6.4 2", "6.5 2"), mm.replace(".canned_text", ".comment"),
                       mm.replace("non_plated", "plated")):
            with self.assertRaises(ValueError):
                proof.resolve("f01_", change, inch)

    def test_child_dot_must_follow_every_translation_and_keep_actual_flat_line_indices(self):
        proof, mm, inch = _case(2, 1)
        dot = "#L 0 0 0 0 r350 P 4;.canned_text"
        sources = tuple(dot.replace("0 0 0 0", f"{x} 1 {x} 1") for x in ("1.4", "10.4"))
        attrs = ";.canned_text,.drill=non_plated"
        pads = tuple(f"#P {x} 1 r400 P 4 0 N{attrs}" for x in ("1.4", "10.4"))
        proof = replace(proof, child_mm=proof.child_mm + dot, child_inch=proof.child_inch + dot.replace("350", "13.78"),
                        converted_sources=sources, converted_pads=pads)
        mm = mm.replace("#P", "\n".join(pads) + "\n#P", 1)
        converted = "".join(f"#P {_fmt(x, True)} 0.0393701 r15.748 P 4 0 N{attrs}\n" for x in ("1.4", "10.4"))
        inch = inch.replace("#P", converted + "#P", 1)
        self.assertEqual(proof.resolve("f01_", mm, inch)[4], (662400, 700000))
        with self.assertRaisesRegex(ValueError, "源坐标"):
            replace(proof, converted_sources=sources[::-1]).resolve("f01_", mm, inch)

    def test_review_store_round_trip_and_missing_conversion_fields(self):
        proof, _, _ = self._converted()
        row = store.ReviewLayer("f01", "verify", repeat=proof)
        raw = dict(store._files([row], ""))["0001.json"]
        with patch.object(store, "_read", return_value=raw):
            self.assertEqual(store._layer(Path(), {"0001.json": ""}, 1).repeat, proof)
        legacy = json.loads(raw)
        del legacy["repeat"]["converted_sources"], legacy["repeat"]["converted_pads"]
        with patch.object(store, "_read", return_value=json.dumps(legacy).encode()):
            loaded = store._layer(Path(), {"0001.json": ""}, 1).repeat
        self.assertEqual(loaded, replace(proof, converted_sources=(), converted_pads=()))

    def test_fractional_text_uses_source_name_and_actual_pad_for_risk(self):
        proof, _, _ = self._converted()
        row = store.ReviewLayer("f01", "preflight", proof.local_mm, proof.local_inch)
        with patch("xytd_cam.modules.drl.review._text_points", return_value=()) as points:
            check_fractional_origin(row, "jobx", _REG, "risk")
        self.assertEqual(points.call_args.args[3], "f01")
        self.assertIn("$$job $$layer -FK", points.call_args.args[0])
        self.assertFalse(row.findings, row.findings)

    def test_nonstandard_decimal_only_preflight_for_proven_non_plated_text_pads(self):
        source = ("set gTOOLdrill_size=(350.56)\nset gTOOLshape=(hole)\nset gTOOLtype=(non_plated)\n"
                  "set gTOOLtype2=(standard)\nset gTOOLcount=(1)\nset gTOOLmin_tol=(0)\nset gTOOLmax_tol=(0)\n")
        feature = "### Layer - f01 features data ###\n#P 1 1 r350.56 P 2 0 N;.canned_text,.drill=non_plated"
        for raw in ("350.56", "150.12", "500.13", "250.09"):
            with self.subTest(raw=raw):
                check_xytd_tools(source.replace("350.56", raw), feature.replace("350.56", raw),
                                 "f01", preflight=True)
        dot = feature.replace("#P 1 1", "#L 1 1 1 1").replace("P 2 0 N", "P 2").replace(",.drill=non_plated", "")
        check_xytd_tools(source.replace("hole", "slot"), dot, "f01", preflight=True)
        mixed = source.replace("350.56)", "350.56 552)").replace("hole)", "hole slot)").replace(
            "non_plated)", "non_plated plated)").replace("standard)", "standard standard)").replace(
            "(1)", "(1 1)").replace("(0)", "(0 0)")
        check_xytd_tools(mixed, feature + "\n#L 2 2 2 2 r552 P 3;.drill_first_last=last", "f01", preflight=True)
        with self.assertRaisesRegex(ValueError, "未验证的小数刀径"):
            check_xytd_tools(source.replace("hole", "slot"), dot.replace(";.canned_text", ""), "f01", preflight=True)
        for invalid in (feature.replace(".canned_text,", ""), feature.replace("non_plated", "plated"),
                        feature.replace("350.56", "350.55"), feature + "\n" + feature.splitlines()[1]):
            with self.assertRaisesRegex(ValueError, "未验证的小数刀径"):
                check_xytd_tools(source, invalid, "f01", preflight=True)
        with self.assertRaisesRegex(ValueError, "未验证的小数刀径"):
            check_xytd_tools(source, feature, "f01")

    def test_no_selection_by_result_and_one_lookup_for_all_ambiguous_holes(self):
        self.assertEqual(_axis_ticks("1.656", "0.0651969"), (662400, 662401))
        for x in ("1.658", "1.659"):
            with self.assertRaisesRegex(ValueError, "多个不同"):
                self.verify(_FILE.replace("1.658", x))
        reader = Mock(return_value=self.proof)
        self.findings.clear()
        self.verify(reader=reader)
        reader.assert_called_once_with()
        self.assertTrue(any(f.level == "equivalent" and "S&R" in f.message for f in self.findings))

    def test_each_micron_each_endpoint_direction_count_and_tail_remain_strict(self):
        for old, new in (("1.658Y7", "1.659Y7"), ("1.658Y1", "1.659Y1"), ("10.672Y1", "10.671Y1"),
                         ("X14.422Y2", "X14.423Y2"), ("G85X15.423Y8.000", "G85X15.423Y8.001"),
                         ("X5.408Y2.000G85X6.410", "X6.410Y2.000G85X5.408"),
                         ("X5.408Y8.000G85X6.410Y8.000\n", ""),
                         ("X12.419Y2.000\nX26.039Y10.000", "X26.039Y10.000\nX12.419Y2.000")):
            with self.subTest(old=old):
                self.findings.clear()
                with self.assertRaises(ValueError):
                    self.verify(_FILE.replace(old, new), lambda: self.proof)
                self.assertIn("error", {f.level for f in self.findings})

    def test_y_first_rectangular_array_and_line_arrays_retain_only_round_hole_indices(self):
        for nx, ny in ((2, 2), (3, 2), (2, 3), (1, 3), (3, 1)):
            proof, mm, inch = _case(nx, ny)
            points = proof.resolve("f01_", mm, inch)
            self.assertEqual(set(points), {i*4+j for i in range(nx*ny) for j in (2, 3, 4)})
            for col in range(nx):
                for row in range(ny):
                    self.assertEqual(points[2 + 4 * (col * ny + row)], (662400 + col*3600000, 700000 + row*2400000))

    def test_incomplete_unknown_rotated_or_mirrored_sr_is_not_translation(self):
        for key, value in (("step", ["edit", "next"]), ("nx", ["0"]), ("ny", ["3"]), ("dx", ["0"]),
                           ("angle", ["90"]), ("mirror", ["yes"]), ("flip", ["yes"]), ("step", [])):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                change = {"gSR" + key: value}
                replace(self.proof, metric={**self.proof.metric, **change},
                        imperial={**self.proof.imperial, **change}).resolve("f01_", self.mm, self.inch)

    def test_same_unit_tool_number_may_change_by_level_only(self):
        for attr, old, new in (("child_mm", "P 3 ", "P 8 "), ("child_inch", "P 1 ", "P 7 "),
                               ("local_inch", "P 1 ", "P 7 "), ("local_mm", "=last", "=first"),
                               ("child_mm", "4 1 5 1", "5 1 4 1"), ("child_mm", "r400", "r401"),
                               ("child_mm", "r200", "r201"), ("child_inch", "0 N", "90 N")):
            with self.subTest(attr=attr, old=old), self.assertRaises(ValueError):
                source = getattr(self.proof, attr)
                self.assertIn(old, source)
                replace(self.proof, **{attr: source.replace(old, new)}).resolve("f01_", self.mm, self.inch)

    def test_other_traversals_broken_slot_and_inconsistent_copies_are_not_accepted(self):
        proof, mm, inch = _case(order=[(0, 0), (1, 0), (0, 1), (1, 1)])
        with self.assertRaises(ValueError):
            proof.resolve("f01_", mm, inch)
        for bad in (self.mm.replace("6.4 8", "6.401 8"), self.mm.replace("#L", "#P"),
                    self.mm.replace("P 3 ", "P 3 ;.drill=plated"), self.mm.replace("r400", "r401"),
                    self.mm.replace("0 N;.drill_first_last=last", "0 N"), self.mm.replace("#P 3.4", "#S 3.4"),
                    self.mm + "#P 26 10 r300 P 1 0 N\n"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                proof.resolve("f01_", bad, self.inch)

    def test_two_copies_cannot_select_different_candidates_for_the_same_child_hole(self):
        proof, _, _ = _case(2, 1)
        child = _features([("1.656", "1", 200, 1)])
        empty = _features([])
        proof = DrillRepeat(proof.metric, proof.imperial, *child, *empty)
        # 子孔 662400、662401 两格均可能，每个副本单独看都可成立，合在一起必须唯一。
        mm, inch = _features([("3.056", "2", 200, 1), ("12.0560025", "2", 200, 1)], "f01_")
        with self.assertRaisesRegex(ValueError, "其他副本"):
            proof.resolve("f01_", mm, inch)

    def test_a_slot_ambiguity_cannot_be_resolved_by_supplying_the_start_point_only(self):
        proof, _, _ = _case(1, 1)
        child = _features([("0.256", "0.75", 400, 3)])
        flat = _features([("1.656", "1.75", 400, 3)], "f01_")
        proof = DrillRepeat(proof.metric, proof.imperial, *child, *_features([]))
        self.assertEqual(proof.resolve("f01_", *flat), {})
        nc = ("set ncrepTOOL=(1)\nset ncrepSIZE=(400)\nset ncrepSHAPE=(slot)\n"
              "set ncrepSTEP=(.overlay)\nset ncrepHITS=(1)\nset ncrepTYPE=(Plate)\n")
        for start in ("1.658", "1.659"):
            raw = ("M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.400\nDETECT,ON\nATC,ON\n%\n"
                   f"G93X0Y0\nT01\nX{start}Y1.750G85X2.660Y1.750\nM30\n")
            with self.assertRaisesRegex(ValueError, "多个不同"):
                verify_drl(parse_drl(raw.encode()), "f01_", flat[0], nc, _REG,
                           inch_features=flat[1], read_repeat=lambda: proof)

    def test_slot_source_and_flat_must_agree_even_if_both_flat_units_are_consistent(self):
        for mm, inch in (("6.401", "0.2520079"), ("4.4", "0.1732283")):
            with self.subTest(mm=mm), self.assertRaisesRegex(ValueError, "网格位置"):
                self.proof.resolve("f01_", self.mm.replace("6.4 2", f"{mm} 2"),
                                   self.inch.replace("0.2519685 0.0787402", f"{inch} 0.0787402"))

    def test_cross_unit_and_multi_reference_sr_reject_regardless_of_output(self):
        for key, value in (("nx", ["1"]), ("step", ["set"]), ("dy", ["0.2362305"]),
                           ("step", ["edit", "set"]), ("mirror", ["yes"])):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                proof = replace(self.proof, imperial={**self.proof.imperial, "gSR"+key: value})
                self.verify(reader=lambda: proof)

    def test_oval_pad_stays_independently_checked_and_does_not_get_a_repeat_override(self):
        proof, _, _ = _case(1, 1)
        child = _features([("0.256", "0.75", 200, 1), ("4.5", "1", 400, 3)])
        flat = _features([("1.656", "1.75", 200, 5), ("5.9", "2", 400, 3)], "f01_")

        def pads(pair):
            lines = []
            for text, symbol in zip(pair, ("oval1400x400", "oval55.118x15.748")):
                header, hole, slot = text.splitlines()
                x, y = slot.split()[1:3]
                lines.append(f"{header}\n{hole}\n#P {x} {y} {symbol} P 3 0 N\n")
            return lines

        proof = DrillRepeat(proof.metric, proof.imperial, *pads(child), *_features([]))
        mm, inch = pads(flat)
        self.assertEqual(proof.resolve("f01_", mm, inch), {2: (662400, 700000)})
        with self.assertRaises(ValueError):
            proof.resolve("f01_", mm.replace("0 N\n", "90 N\n"), inch.replace("0 N\n", "90 N\n"))
