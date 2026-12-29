"""合成机台完整回读、加工次序和明确拒绝的输入。"""

import subprocess
import sys
import unittest
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path

from scripts.drl_hooks import PROTOTYPE, NcTool, TableRow
from scripts.drl_prototype import Section, expand_lettering, sample_drl, simulate_nc
from xytd_cam.modules.drl.compare import compare_drl, duplicate_warnings
from xytd_cam.modules.drl.selection import parse_layer
from xytd_cam.modules.drl.basics import parse_drl
from tests.temp_paths import temp_dir

if __package__:
    from .test_drl_text import synthetic_font
else:
    from test_drl_text import synthetic_font


ROOT = Path(__file__).resolve().parents[1]
TOOL = "TOOLS {\nNUM=7\nSHAPE=HOLE\nDRILL_SIZE=10\nFINISH_SIZE=10\n}\n"
PAD = "$0 r10\n@0 .drill_first_last\nP 1 2 0 P 7 0\nP 3 4 0 P 7 0\n"
SIZE = D("0.254")
ROW = TableRow(7, "hole", SIZE, 2)
NC = NcTool(1, SIZE, 2, (1,))


class PrototypeTests(unittest.TestCase):
    def test_standalone_sample_checks_both_references_without_writing_or_falling_back(self):
        with temp_dir() as folder:
            def run(*args):
                return subprocess.run(
                    [sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts/drl_prototype.py"), *args],
                    cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=15)

            good = run()
            self.assertEqual(good.returncode, 0, good.stderr)
            self.assertEqual(good.stdout.count("差异 0 项，告警 0 项，字节一致"), 2)
            self.assertIn("1.00001", good.stdout)
            bad = run("--machine", "lt_excellon")
            self.assertEqual(bad.returncode, 2)
            self.assertIn("仅接受机台", bad.stderr)
            self.assertNotIn("字节一致", bad.stdout)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_round_trip_two_equal_diameters_ordered_slot_endpoints_and_tail_only_tool(self):
        raw = sample_drl(scaled=True)
        actual = parse_drl(raw)
        self.assertEqual([(s.tool.number, s.tool.diameter_um, len(s.operations)) for s in actual.sections],
                         [("T01", 254, 3), ("T02", 254, 1)])
        first, slot, last = actual.sections[0].operations
        self.assertEqual((first.start, slot.start, slot.end, last.start),
                         ((12700, 0), (-25401, 50815), (76201, 101630), (50801, 25408)))
        self.assertEqual(actual.sections[1].operations[0].start, (25400, -25408))
        slot_text = b"X-25.401Y50.815G85X76.201Y101.630"
        reversed_slot = raw.replace(slot_text, b"G85".join(reversed(slot_text.split(b"G85"))))
        comparison = compare_drl(actual, parse_drl(reversed_slot))
        self.assertTrue(comparison.geometry_equal)
        self.assertEqual([d.code for d in comparison.differences], ["slot_reversed"])

    def test_no_drop_reuse_wrong_tool_or_implicit_reordering(self):
        layer = parse_layer(TOOL, PAD)
        for path, reason in (
            ((), "遗漏"), ((Section(1, (1,)),), "遗漏"), ((Section(1, ()),), "空刀段"),
            ((Section(1, (1, 1)),), "重复引用"), ((Section(1, (0, 2)),), "无效"),
            ((Section(1, (1, 3)),), "无效"), ((Section(2, (1, 2)),), "未知刀号"),
        ):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, reason):
                simulate_nc(PROTOTYPE, layer, (ROW,), (NC,), path)
        layer = parse_layer(TOOL + TOOL.replace("NUM=7", "NUM=3"), PAD.replace("P 7 0\nP", "P 3 0\nP"))
        rows = (replace(ROW, count=1), replace(ROW, num=3, count=1))
        tools = (replace(NC, hits=1), NcTool(2, SIZE, 1, (2,)))
        with self.assertRaisesRegex(ValueError, "NUM=3.*分刀"):
            simulate_nc(PROTOTYPE, layer, rows, tools, (Section(1, (1,)), Section(2, (2,))))

    def test_tagged_first_and_last_must_be_in_their_declared_positions(self):
        for marker, reason in (("first", "首孔"), ("1", "首孔"), ("last", "尾孔"), ("2", "尾孔")):
            features = (PAD.replace("7 0\nP", f"7 0;0={marker}\nP") if reason == "首孔"
                        else PAD.rstrip() + f";0={marker}")
            layer = parse_layer(TOOL, features)
            with self.subTest(marker=marker), self.assertRaisesRegex(ValueError, reason):
                simulate_nc(PROTOTYPE, layer, (ROW,), (NC,), (Section(1, (2, 1)),))
            data = simulate_nc(PROTOTYPE, layer, (ROW,), (NC,), (Section(1, (1, 2)),))
            self.assertIn(b"X25.400Y50.800\nX76.200Y101.600\n", data)

    def test_duplicate_positions_and_reselected_tool_are_preserved_and_reported(self):
        layer = parse_layer(TOOL, PAD.replace("P 3 4", "P 1 2"))
        data = simulate_nc(PROTOTYPE, layer, (ROW,), (NC,), (Section(1, (2,)), Section(1, (1,))))
        self.assertEqual(data.count(b"T01\nX25.400Y50.800\n"), 2)
        self.assertEqual([w.code for w in duplicate_warnings(parse_drl(data))], ["duplicate"])

    def test_unsupported_scales_and_collapsed_slot_never_return_valid_output(self):
        for scale in ("0", "-1", "NaN", "Infinity", "100"):
            with self.subTest(scale=scale), self.assertRaises(ValueError):
                simulate_nc(PROTOTYPE, parse_layer(TOOL, PAD), (ROW,), (NC,),
                            (Section(1, (1, 2)),), x_scale=D(scale))
        slot = parse_layer(TOOL.replace("HOLE", "SLOT"), "$0 r10\nL 1 0 1.000001 0 0 P 7\n")
        with self.assertRaisesRegex(ValueError, "G85.*重合"):
            simulate_nc(PROTOTYPE, slot, (replace(ROW, shape="slot", count=1),),
                        (replace(NC, hits=1),), (Section(1, (1,)),))

    def test_lettering_requires_explicit_tool_and_drills_the_temporary_layer_underscore(self):
        tools = TOOL.replace("SIZE=10", "SIZE=15.74808")
        text = "@0 .drill_first_last\nT 1 -2 canned_57 P 0 0.119 0.166 1.31234 '$$job $$layer -FK' 1"
        layer = parse_layer(tools, text)
        options = dict(job="cd", source_layer="z", font=synthetic_font(), text_num=7)
        expanded = expand_lettering(layer, **options)
        self.assertEqual(len(expanded.features), 7)
        self.assertEqual(expanded.features[3].start[0], D("1.38787404"))
        size = D("0.400001232")
        data = simulate_nc(PROTOTYPE, expanded, (TableRow(7, "hole", size, 7),),
                           (NcTool(1, size, 7, (1,)),), (Section(1, (1, 2, 3, 4, 5, 6, 7)),))
        self.assertEqual(parse_drl(data).sections[0].operations[3].start, (35252, -50600))
        with self.assertRaisesRegex(ValueError, "关联"):
            expand_lettering(layer, **dict(options, text_num=0))
        with self.assertRaisesRegex(ValueError, "点径"):
            expand_lettering(parse_layer(TOOL, text), **options)
        with self.assertRaisesRegex(ValueError, "缺少字符 '_'"):
            expand_lettering(layer, **dict(options, font=synthetic_font("CDZ-FK")))
        with self.assertRaisesRegex(ValueError, "首尾孔"):
            expand_lettering(parse_layer(tools, text + ";0=first"), **options)
