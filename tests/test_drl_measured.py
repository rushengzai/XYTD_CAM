"""合成双单位回显。源层预检、展平原号和 NC 表须分别提供证据。"""

from decimal import Decimal
import unittest
from unittest.mock import Mock, patch

from xytd_cam.modules.drl.drl_machine import MACHINE
from xytd_cam.modules.drl.machine_runtime import verify_groups
from xytd_cam.modules.drl.measured import measure, needs_measured
from xytd_cam.modules.drl.registration import DrillRegistration
from xytd_cam.modules.drl.review import _recheck, check_xytd_tools
from xytd_cam.modules.drl.review import ReviewLayer
from xytd_cam.modules.output_drl_temp import _flat_tool_evidence


_TOOL = "num count shape type type2 min_tol max_tol finish_size drill_size bit slot_len user_des"
_NC = "TOOL SIZE FINISH_SIZE SHAPE TYPE HITS STEP"
_LAST = ";.drill_first_last=last"
_TEXT = ";.canned_text,.nomenclature,.drill=non_plated"


def _table(prefix, names, rows):
    return "".join(f"set {prefix}{name} = (" + " ".join(f"'{v}'" for v in col) + ")\n"
                   for name, col in zip(names.split(), zip(*rows, strict=True), strict=True))


def _case(small=False, *, preflight=False, merged=False):
    raw, mil, nc = ("150.12", "5.91", "150.11") if small else ("500.13", "19.69", "500.12")
    layer = "f01" if preflight else "f01_"
    tail = 71 if merged else 53
    # 先按 NC 顺序生成汇总行。只有待证明的镀圆孔在原号表中拆成两行。
    rows = [(13, "201", "7.913", 2), (15, "2010", "79.134", 2),
            (18, "400", "15.748", 1), (25, "400", "15.748", 27 if small else 2),
            (28, "1000", "39.37", 2), (31, "2000", "78.74", 2)]
    rows.insert(2 if small else 4, (71, raw, mil, 3))
    tools, pads, nc_rows = [], [], []
    for number, mm, inch, count in rows:
        size = nc if mm == raw else mm
        index = len({r[1] for r in nc_rows} | {size})
        text = number == 25
        nc_rows.append((index, size, -1 if mm == "400" else size, "text" if small and text else "hole",
                        "Nplate" if text else "Plate", count, ".overlay"))
        if mm == raw and not merged:
            tools.extend([(tail, mm, inch, 1), (number, mm, inch, count - 1)])
        else:
            tools.append((number, mm, inch, count))
        if not (small and text):
            pads.extend([(mm, inch, number, _TEXT if text else "")] * (count if text else count - 1))

    def tool_table(summary=False, imperial=False):
        data = []
        for number, mm, inch, hits in (rows if summary else sorted(tools)):
            value = inch if imperial else mm
            finish = 0 if mm == "400" or (preflight and mm == raw) else value
            data.append(("" if summary else number, hits, "hole", "non_plated" if number == 25 else "plated",
                         "standard", 0, 0, finish, value, "", 0, ""))
        return _table("gTOOL", _TOOL, data)

    def features(imperial):
        lines = [f"### Layer - {layer} features data ###"]
        if small:
            dims = "0.119 0.166" if imperial else "3.0226 4.2164"
            lines.append(f"#T 0 0 canned_57 P 0 N {dims} 1.31234 '$$job $$layer -FK' 1{_TEXT}")
        ends = [(mm, inch, tail if mm == raw else n, _LAST)
                for n, mm, inch, _ in sorted(rows, key=lambda r: Decimal(r[1])) if n != 25]
        for i, (mm, inch, number, attrs) in enumerate(pads + ends, 1):
            angle = 180 if small and mm == raw and i % 2 and not attrs else 0
            x = i if imperial else Decimal("25.4") * i
            lines.append(f"#P {x} 0 r{inch if imperial else mm} P {number} {angle} N{attrs}")
        return "\n".join(lines) + "\n"

    pair = None if preflight else (tool_table(), tool_table(imperial=True))
    return tool_table(summary=True), features(False), features(True), pair, _table("ncrep", _NC, nc_rows)


class MeasuredTests(unittest.TestCase):
    def test_bind_only_assigns_numbers_to_confirmed_new_text_pads(self):
        source, mm, inch, pair, _ = _case()
        converted = tuple(line for line in mm.splitlines() if _TEXT in line)
        prior = tuple(value.replace(" P 25 ", " P 0 ") for value in (mm, inch))
        for change in ("", "ordinary", "inch", "unproven", "position", "wrong_tool"):
            with self.subTest(change=change), patch("xytd_cam.modules.output_drl_temp.bind_rounds") as bind:
                client = Mock()
                fresh = mm.replace(" P 13 ", " P 0 ", 1) if change == "ordinary" else mm
                if change == "position":
                    fresh = fresh.replace("#P 76.2 ", "#P 76.3 ")
                imperial = prior[1] if change == "inch" else inch
                if change == "wrong_tool":
                    fresh, imperial = (v.replace(" P 25 ", " P 18 ") for v in (fresh, imperial))
                client.do_info_text.side_effect = [*pair, fresh, imperial]
                args = client, "layer", "f01", "f01_", prior[0], prior, source, (), []
                proof = converted[:1] if change == "unproven" else converted
                if change:
                    with self.assertRaises(ValueError):
                        _flat_tool_evidence(*args, xytd=True, need_numbers=False, converted=proof)
                    bind.assert_not_called()
                else:
                    result = _flat_tool_evidence(*args, xytd=True, need_numbers=False, converted=proof)
                    self.assertEqual(result, (mm, inch, pair))
                    bind.assert_called_once_with(source, precise=measure(source, mm, inch, "f01_", pair).groups)

    def test_bind_only_after_reading_both_tables_and_unchanged_features(self):
        source, mm, inch, pair, _ = _case()
        for change in ("", "move", "number", "missing", "normalized"):
            with self.subTest(change=change), patch("xytd_cam.modules.output_drl_temp.bind_rounds") as bind:
                client, records = Mock(), []
                fresh = mm.replace("P 71 ", "P 53 ") if change == "number" else mm
                fresh_inch = inch.replace("#P 1 0", "#P 2 0") if change == "move" else inch
                client.do_info_text.side_effect = [pair[0], "" if change == "missing" else pair[1], fresh, fresh_inch]
                args = (client, "layer", "f01", "f01_", mm, (mm, inch), source,
                        ("r399.99",) if change == "normalized" else (), records)
                if change:
                    with self.assertRaises(ValueError):
                        _flat_tool_evidence(*args, xytd=True, need_numbers=False)
                    bind.assert_not_called()
                    self.assertTrue(records[0].findings)
                else:
                    result = _flat_tool_evidence(*args, xytd=True, need_numbers=False)
                    self.assertEqual(result, (mm, inch, pair))
                    bind.assert_called_once_with(source, precise=measure(source, mm, inch, "f01_", pair).groups)
                self.assertEqual([(c.args[0], c.kwargs["units"]) for c in client.do_info_text.call_args_list],
                                 [(f"layer -d {k}", u) for k in ("TOOL", "FEATURES") for u in ("mm", "inch")])

    def test_recheck_needs_independent_machine_original_numbers_and_exact_points(self):
        source, mm, inch, pair, table = _case()
        head = (b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.201\r\nT02C2.010\r\nT03C0.400\r\n"
                b"T04C0.500\r\nT05C1.000\r\nT06C2.000\r\nDETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n")
        body = ""
        for i, points in enumerate(((1, 9), (2, 14), (3, 4, 10), (5, 6, 11), (7, 12), (8, 13)), 1):
            body += f"T{i:02d}\n" + "".join(f"X{Decimal('25.4') * x:.3f}Y0.000\n" for x in points)
        data = head + body.encode("ascii") + b"M30\r\n"
        reg = DrillRegistration(Decimal(1), Decimal(1), Decimal(400), Decimal(400), 0, False)

        def replay(*, machine=MACHINE, numbered=pair, raw=data):
            row = ReviewLayer("f01", "verify", mm, inch, source, table, numbered_tools=numbered, data=raw)
            _recheck(row, dict(machine=machine, job="2s12345a0"), reg)
            return row.findings

        passed = replay()
        self.assertTrue(any("普通源刀号 71" in f.message and "尾孔源刀号 53" in f.message for f in passed))
        self.assertTrue(all(f.level == "equivalent" for f in passed))
        swapped = data.replace(b"X152.400Y0.000\nX279.400", b"X279.400Y0.000\nX152.400")
        for failed in (replay(machine="lt_excellon"), replay(numbered=None), replay(raw=swapped),
                       replay(raw=data.replace(b"X127.000", b"X127.001"))):
            self.assertTrue(any(f.level != "equivalent" for f in failed))

    def test_integer_tool_does_not_use_this_path(self):
        source, mm, inch, (metric, imperial), _ = _case()
        pair = metric.replace("500.13", "500"), imperial.replace("19.69", "19.685")
        self.assertIsNone(measure(source.replace("500.13", "500"), mm.replace("r500.13", "r500"),
                                  inch.replace("r19.69", "r19.685"), "f01_", pair))

    def test_separate_tail_proves_only_the_observed_conversion(self):
        for small, source_size, nc_size in ((True, 15012, 15011), (False, 50013, 50012)):
            with self.subTest(small=small):
                source, mm, inch, pair, table = _case(small)
                self.assertTrue(needs_measured(source))
                proof = measure(source, mm, inch, "f01_", pair, table=table)
                self.assertEqual((proof.ordinary, proof.tail, proof.hits), ("71", "53", 3))
                self.assertEqual((proof.raw * 100, proof.nc * 100), (source_size, nc_size))
                self.assertEqual(proof.mil, "5.91" if small else "19.69")
                self.assertIn((nc_size, "Plate", 3, "hole", source_size), proof.groups)
                self.assertEqual(len(proof.groups), 7)
                kwargs = dict(inch_features=inch, numbered_tools=pair)
                self.assertEqual(check_xytd_tools(source, mm, "f01_", **kwargs), proof.groups)
                verify_groups(source, mm, table, **kwargs)

    def test_preflight_cannot_bind_or_replace_flattened_input(self):
        for small in (False, True):
            source, mm, inch, _, table = _case(small, preflight=True)
            self.assertEqual(measure(source, mm, inch, "f01", preflight=True).groups, ())
            with self.assertRaises(ValueError):
                measure(source, mm, inch.replace(_LAST, ""), "f01", preflight=True)
            with self.assertRaises(ValueError):
                measure(source, mm, inch, "f01", preflight=True, table=table)
            source, mm, inch, _, _ = _case(small)
            with self.assertRaises(ValueError):
                measure(source, mm, inch, "f01_")

    def test_merged_tail_even_with_consistent_totals_is_not_evidence(self):
        for small in (False, True):
            source, mm, inch, pair, table = _case(small, merged=True)
            with self.assertRaises(ValueError):
                measure(source, mm, inch, "f01_", pair, table=table)

    def test_number_count_kind_marker_and_diameter_must_agree(self):
        source, mm, inch, pair, _ = _case()
        metric, imperial = pair
        swapped = tuple(t.replace("'1' '2')", "'2' '1')") for t in pair)
        for label, changes in (
            ("swapped counts", (source, mm, inch, swapped)),
            ("inch tool", (source, mm, inch, (metric, imperial.replace("19.69", "19.691")))),
            ("inch pad", (source, mm, inch.replace("r19.69", "r19.691"), pair)),
            ("shifted pad", (source, mm, inch.replace("#P 1 0 ", "#P 2 0 "), pair)),
            ("tail number", (source, mm, inch.replace("P 53 ", "P 71 "), pair)),
            ("ordinary count", (source, mm.replace("P 71 ", "P 53 ", 1),
                                inch.replace("P 71 ", "P 53 ", 1), pair)),
            ("summary count", (source.replace("'3'", "'4'"), mm, inch, pair)),
            ("nonstandard", (source, mm, inch, (metric.replace("standard", "special"), imperial))),
            ("plating", (source.replace("'plated'", "'non_plated'"), mm, inch, pair)),
            ("no last", (source, mm.replace(_LAST, ""), inch.replace(_LAST, ""), pair)),
            ("extra last", (source, mm.replace("P 71 0 N", "P 71 0 N" + _LAST), inch, pair)),
            ("undeclared", (source, mm, inch, (metric, imperial.replace("'71'", "'99'")))),
            ("same wrong attribute", (source, mm.replace(_LAST, ";.drill_first_last=first"),
                                      inch.replace(_LAST, ";.drill_first_last=first"), pair)),
        ):
            with self.subTest(label=label), self.assertRaises(ValueError):
                measure(*changes[:3], "f01_", changes[3])

    def test_nc_must_match_the_observed_diameter_not_just_rounded_declaration(self):
        source, mm, inch, pair, table = _case(True)
        for label, bad in (
            ("size", table.replace("150.11", "150.12")),
            ("rounded", table.replace("150.11", "150")),
            ("finish", "150.12".join(table.rsplit("150.11", 1))),
            ("hits", table.replace("'2' '2' '3'", "'2' '2' '4'")),
            ("step", table.replace(".overlay", "edit")),
            ("shape", table.replace("text", "hole")),
        ):
            with self.subTest(label=label), self.assertRaises(ValueError):
                verify_groups(source, mm, bad, inch_features=inch, numbered_tools=pair)
