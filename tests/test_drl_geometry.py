"""独立源核查只读合成工单和同轮命令，不依赖现场目录或机台。"""

import hashlib
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from io import StringIO
from pathlib import Path

from scripts.drl_geometry import _grid, check_geometry, main
from scripts.drl_lab_nc import Trial
from xytd_cam.modules.drl.delivery import DrillArchive
from xytd_cam.modules.drl.compare import expand_panel
from tests.temp_paths import temp_dir


HEADER = "X_DATUM=0\nY_DATUM=0\nX_ORIGIN=0\nY_ORIGIN=0\n"
PROFILE = ("#Layer features\nS P 0\nOB 0 0 I\nOS 0 11.811023622047\nOS 9.842519685039 11.811023622047\n"
           "OS 9.842519685039 0\nOS 0 0\nOE\nSE\n")
TOOL = "TOOLS {\nNUM=1\nSHAPE=SLOT\nDRILL_SIZE=10\nFINISH_SIZE=10\n}\n"
SLOT = "$0 r10\nL 2 3 4 5 0 P 1\n"


def _repeat(step, nx, ny, angle=0, mirror="NO"):
    return (f"STEP-REPEAT {{\nNAME={step}\nX=1\nY=2\nDX=5\nDY=3\nNX={nx}\nNY={ny}\n"
            f"ANGLE={angle}\nMIRROR={mirror}\n}}\n")


class DrlGeometryTests(unittest.TestCase):
    def setUp(self):
        temp = temp_dir()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.source = self.folder / "board"
        self.step("pnl", _repeat("set", 1, 2))
        self.step("set", _repeat("edit_rot45", 14, 3, 90), TOOL, SLOT)
        self.step("edit_rot45")
        self.profile = self.source / "steps/pnl/profile"
        self.profile.write_text(PROFILE, encoding="ascii")
        self.drl("X76.200Y127.000G85X127.000Y177.800", "X76.200Y203.200G85X127.000Y254.000")

    def step(self, name, repeats="", tools="", features=""):
        step = self.source / "steps" / name
        layer = step / "layers/f01"
        layer.mkdir(parents=True, exist_ok=True)
        (step / "stephdr").write_text(HEADER + repeats, encoding="ascii")
        (layer / "tools").write_text(tools, encoding="ascii")
        (layer / "features").write_text(features, encoding="ascii")

    def drl(self, *body, tools=("T01C0.254",)):
        lines = ("M48", "METRIC,LZ", "VER,1", "FMAT,2", *tools, "DETECT,ON", "ATC,ON", "%",
                 "G93X0Y0", "T01", *body, "M30")
        (self.folder / "output.DRL").write_bytes("\n".join(lines).encode("ascii"))

    def trial(self, sync=False, **opts):
        trial = Trial("board", **opts)
        digest = hashlib.sha256()
        for file in sorted(p for p in self.source.rglob("*") if p.is_file()):
            digest.update(("fw/jobs/" + file.relative_to(self.folder).as_posix()).encode("ascii") + b"\0")
            digest.update(hashlib.sha256(file.read_bytes()).digest())
        version = "V3.5(187654) (30Aug17)"
        run = dict(job="board", step="pnl", layer="f01_", ncset="f01_", genesis_version=version,
                   machine="lt_excellon", revision=digest.hexdigest())
        commands = [
            "flatten_layer,target_layer=f01_,source_layer=f01",
            "ncset_cur,ncset=,layer=f01_,step=pnl,job=board",
            "ncset_cur,ncset=f01_,layer=f01_,step=pnl,job=board",
            "ncd_get_current", "ncd_set_machine,thickness=0,machine=lt_excellon",
            "ncset_units,units=mm", "ncd_auto_all,create_drill=no", trial.register, "ncd_cre_drill",
            "ncd_ncf_export,stage=1,name=output.DRL,dir=unused,split=1",
            "ncd_tool_sum_report,stage=1", "ncd_tools_table,stage=1",
        ]
        trace = "".join(f"COM {c} status=0\n" for c in commands[1:10])
        rows = [dict(command="COM " + c, status="0") for c in commands]
        rows[3]["answer"] = "board pnl f01_ f01_"
        rows[:0] = [dict(command="COM open_job,job=board", status="0"),
                    dict(command="COM open_entity,name=pnl,type=step,iconic=no,job=board", status="0")]
        if sync:
            rows.insert(1, dict(command="COM update_dependent_step,job=board,step=edit_rot45", status="0", answer="0"))
        log = dict(version=version, ok=True, finished=True, errors=[], error="", warnings=[], commands=rows)
        for name, item in [("run", run), ("export", log)]:
            (self.folder / f"{name}.json").write_text(json.dumps(item), encoding="ascii")
        (self.folder / "trace.log").write_text(trace, encoding="ascii")

    def cli(self, *args):
        output = StringIO()
        with redirect_stderr(output), redirect_stdout(output):
            code = main([str(self.folder), "--source", str(self.source), "--limit", "1", *args])
        return code, output.getvalue()

    def test_registration_uses_profile_dimensions_and_directed_endpoints(self):
        for mirror, angle, first, second in (
            ("yes", "0", "X173.800Y127.000G85X123.000Y177.800", "X173.800Y203.200G85X123.000Y254.000"),
            ("no", "90", "X127.000Y173.800G85X177.800Y123.000", "X203.200Y173.800G85X254.000Y123.000"),
            ("yes", "90", "X173.000Y173.800G85X122.200Y123.000", "X96.800Y173.800G85X46.000Y123.000"),
        ):
            with self.subTest(mirror=mirror, angle=angle):
                self.trial(mirror=mirror, angle=angle)
                self.drl(first, second)
                check = check_geometry(self.folder, self.source)
                self.assertEqual((check.strict.matched, check.slots), (2, 2))
                self.assertTrue(check.strict.source_order_equal)
                self.assertIsNone(check.grid)
                self.assertEqual(self.cli()[0], 0)
                self.drl("G85".join(reversed(first.split("G85"))), second)
                code, output = self.cli()
                self.assertEqual(code, 1)
                self.assertIn("同径有向命中 1/2", output)
                self.assertIn("slot_reversed", output)

    def test_local_mirror_before_array_offsets_keeps_negative_endpoints(self):
        self.step("pnl", _repeat("set", 1, 2, mirror="YES"))
        self.drl("X-25.400Y127.000G85X-76.200Y177.800", "X-25.400Y203.200G85X-76.200Y254.000")
        self.trial()
        check = check_geometry(self.folder, self.source)
        self.assertEqual((check.strict.matched, check.negative_x, check.negative_y), (2, 4, 0))
        self.assertTrue(check.step_mirror)
        self.assertEqual(self.cli()[0], 0)
        with DrillArchive(self.source) as archive, self.assertRaisesRegex(ValueError, "镜像"):
            expand_panel(archive, "pnl", "f01", Decimal(1), Decimal(1), None)

    def test_local_rotation_does_not_rotate_parent_pitch(self):
        self.step("pnl", _repeat("set", 1, 2, angle=90))
        self.drl("X101.600Y0.000G85X152.400Y-50.800", "X101.600Y76.200G85X152.400Y25.400")
        self.trial()
        check = check_geometry(self.folder, self.source)
        self.assertEqual((check.strict.matched, check.negative_x, check.negative_y), (2, 0, 1))
        self.assertEqual(check.step_angle, 90)
        self.assertEqual(self.cli()[0], 0)

    def test_rotated_repeat_then_five_digit_scale_checks_negative_slot_end(self):
        self.step("pnl", _repeat("set", 1, 2, angle=90))
        self.step("set", _repeat("edit_rot45", 14, 3, 90), TOOL, "$0 r10\nL 2 3 2.1945676207874024 5 0 P 1\n")
        self.rotation_attrs()
        self.trial(sync=True, x="1.00001", y="1.0003")
        first = "X101.601Y0.000G85X152.402Y-4.943"
        second = "X101.601Y76.223G85X152.402Y71.279"
        self.drl(first, second)
        check = check_geometry(self.folder, self.source, compare_grid_models=True)
        self.assertEqual((check.step_angle, check.slots, check.negative_y), (90, 2, 1))
        self.assertEqual([d.code for d in check.strict.differences], ["rounding_delta"])
        self.assertFalse(check.reversed_mismatches)
        self.assertEqual((check.strict.matched, check.grid.matched), (1, 2))
        self.assertEqual(dict(check.grid_models)["0.0025 µm 向下取整"].matched, 1)
        self.assertEqual(self.cli("--grid-models")[0], 1)
        self.drl("G85".join(reversed(first.split("G85"))), second)
        reversed_slot = check_geometry(self.folder, self.source)
        self.assertEqual([d.code for d in reversed_slot.strict.differences], ["rounding_delta"])
        self.assertEqual([d.code for d in reversed_slot.reversed_mismatches], ["slot_reversed_mismatch"])
        self.assertEqual([w.code for w in reversed_slot.grid.warnings], ["slot_reversed"])
        self.assertFalse(reversed_slot.grid.source_order_equal)
        code, output = self.cli()
        self.assertEqual(code, 1)
        self.assertIn("slot_reversed_mismatch", output)

    def test_diameter_difference_does_not_hide_reverse_or_mislabel_another_repeat(self):
        self.trial()
        self.drl("X127.000Y177.800G85X76.200Y127.000", "X76.200Y203.200G85X127.000Y254.000",
                 tools=("T01C0.255",))
        result = check_geometry(self.folder, self.source)
        self.assertEqual([d.code for d in result.strict.differences], ["diameter", "diameter"])
        self.assertEqual([d.actual.line for d in result.reversed_mismatches], [11])
        self.assertEqual(result.reversed_mismatches[0].actual, result.strict.differences[0].actual)
        self.assertEqual(self.cli()[0], 1)

    def test_micron_delta_alone_cannot_determine_direction_of_a_short_slot(self):
        self.step("pnl", _repeat("set", 1, 2), TOOL, "$0 r10\nL 0 0 0.00004 0 0 P 1\n")
        self.step("set")
        self.trial()
        self.drl("X0.001Y0.001G85X0.000Y0.001")
        check = check_geometry(self.folder, self.source)
        self.assertEqual([d.code for d in check.strict.differences], ["rounding_delta"])
        self.assertFalse(check.reversed_mismatches)

    def test_rotated_repeat_rejects_unverified_scales_or_incomplete_sync(self):
        self.step("pnl", _repeat("set", 1, 2, angle=90))
        for sx, sy in (("1.0001", "1.0003"), ("1.0002", "1.0005")):
            self.trial(sync=True, x=sx, y=sy)
            with self.assertRaisesRegex(ValueError, "组合"):
                check_geometry(self.folder, self.source)
        self.trial(x="1.00001", y="1.0003")
        with self.assertRaisesRegex(ValueError, "同步"):
            check_geometry(self.folder, self.source)
        self.trial(sync=True, x="1.00001", y="1.0003")
        self.assertEqual(self.cli()[0], 2)  # 同步指令不能代替旋转来源属性
        self.rotation_attrs()
        self.trial(sync=True, x="1.00001", y="1.0003")
        with self.assertRaisesRegex(ValueError, "叠加"):
            check_geometry(self.folder, self.source, expect_slot_plus_two=True)
        path = self.folder / "export.json"
        path.write_text(path.read_text("ascii").replace("step=edit_rot45", "step=edit_rot90"), encoding="ascii")
        self.assertEqual(self.cli()[0], 2)

    def test_mirrored_repeat_then_five_digit_scale_checks_negative_x(self):
        self.step("pnl", _repeat("set", 1, 2, mirror="YES"))
        self.step("set", _repeat("edit_rot45", 14, 3, 90), TOOL.replace("SLOT", "HOLE"),
                  "$0 r10\nP 2.2017005897637796 3 0 P 1 0\n")
        self.rotation_attrs()
        self.trial(sync=True, x="1.00001", y="1.0003")
        self.drl("X-30.523Y127.038", "X-30.523Y203.261")
        check = check_geometry(self.folder, self.source, compare_grid_models=True)
        self.assertEqual((check.step_mirror, check.negative_x, check.negative_y), (True, 2, 0))
        self.assertEqual([d.code for d in check.strict.differences], ["rounding_delta"] * 2)
        self.assertEqual(check.grid.matched, 2)
        self.assertEqual(dict(check.grid_models)["0.0025 µm 向下取整"].matched, 0)
        self.assertEqual(self.cli("--grid-models")[0], 1)
        self.trial(sync=True, x="1.0001", y="1.0003")
        with self.assertRaisesRegex(ValueError, "组合"):
            check_geometry(self.folder, self.source)

    def test_grid_hypothesis_does_not_override_strict_rounding_or_tail_warnings(self):
        # 3400 格的 8.5 µm 边界。先除再取三位得到 8，按倒数乘法与 17 位换算得到 9。
        self.assertEqual(_grid(Decimal(3400) / 10160000, Decimal(1)), 9)
        features = "$0 r10\n@0 .drill_first_last\nP 0.0984252 0.11811024 0 P 1 0;0=last\n"
        self.step("pnl", _repeat("set", 1, 2), TOOL.replace("SLOT", "HOLE"), features)
        self.step("set")
        self.trial(x="1.0002", y="1.0005")
        self.drl("X2.500Y3.001")
        check = check_geometry(self.folder, self.source)
        self.assertEqual((check.strict.matched, check.strict.matched_tails), (0, 0))
        self.assertEqual([i.code for i in check.strict.differences], ["rounding_delta"])
        self.assertEqual([i.code for i in check.strict.warnings], ["tail"])
        self.assertEqual((check.grid.matched, check.grid.matched_tails), (1, 1))
        code, output = self.cli()
        self.assertEqual(code, 1)
        self.assertIn("网格假设", output)
        self.drl("X2.500Y3.001", "X2.500Y3.001")
        duplicate = check_geometry(self.folder, self.source)
        self.assertIn("extra", [i.code for i in duplicate.grid.differences])
        self.assertIn("duplicate", [i.code for i in duplicate.grid.warnings])

    def test_grid_models_compare_whole_layer_and_leave_strict_differences_intact(self):
        # 四个边界分别区分倒数乘法、粗网格、细网格和负坐标向下取整。
        features = ("$0 r10\nP 0.0003346456692913 0 0 P 1 0\nP 7.23266388 1 0 P 1 0\n"
                    "P 0.005137795275591 0 0 P 1 0\nP 1 -0.1945676207874024 0 P 1 0\n")
        self.step("pnl", _repeat("set", 1, 2), TOOL.replace("SLOT", "HOLE"), features)
        self.step("set")
        self.trial(x="1.00001", y="1.0003")
        self.drl("X0.009Y0.000", "X183.711Y25.408", "X0.130Y0.000", "X25.400Y-4.943")
        baseline = check_geometry(self.folder, self.source)
        check = check_geometry(self.folder, self.source, compare_grid_models=True)
        self.assertFalse(baseline.grid_models)
        self.assertEqual((check.strict, check.grid), (baseline.strict, baseline.grid))
        self.assertEqual((check.strict.matched, check.grid.matched), (2, 4))
        self.assertEqual({name: [d.expected.line for d in result.differences]
                          for name, result in check.grid_models}, {
            "0.005 µm 向零截断": [3],
            "0.00125 µm 向零截断": [4],
            "0.0025 µm 向下取整": [5],
            "0.0025 µm 四舍五入": [3, 4],
            "0.0025 µm 向零截断后直接相除": [2],
        })
        code, output = self.cli("--grid-models")
        self.assertEqual(code, 1)
        self.assertIn("0.0025 µm 向下取整", output)
        self.assertIn("严格复算  同径有向命中 2/4", output)

    def test_negative_slot_endpoint_distinguishes_division_from_reciprocal(self):
        # 子阵列下移 8 µm 后的负 Y 边界，取一个有向槽单独验证。
        self.step("pnl", _repeat("set", 1, 2), TOOL, "$0 r10\nL 0 0 1 -5.3821452751968506 0 P 1\n")
        self.step("set")
        self.trial(x="1.00001", y="1.0003")
        self.drl("X0.000Y0.000G85X25.400Y-136.748")
        check = check_geometry(self.folder, self.source, compare_grid_models=True)
        self.assertEqual((check.strict.matched, check.grid.matched, check.slots), (1, 1, 1))
        division = dict(check.grid_models)["0.0025 µm 向零截断后直接相除"]
        self.assertEqual([d.code for d in division.differences], ["rounding_delta"])
        self.assertEqual(_grid(Decimal("-5.3821452751968506"), Decimal("1.0003"), divide=True), -136747)
        self.assertEqual(self.cli("--grid-models")[0], 0)

    def test_grid_models_never_fail_an_exact_layer_or_apply_to_original_scale(self):
        self.trial()
        self.assertEqual(self.cli("--grid-models")[0], 0)
        self.assertFalse(check_geometry(self.folder, self.source, compare_grid_models=True).grid_models)
        self.step("pnl", _repeat("set", 1, 2), TOOL, "$0 r10\nL 0 0 1 -0.1945676207874024 0 P 1\n")
        self.step("set")
        self.trial(x="1.00001", y="1.0003")
        self.drl("X0.000Y0.000G85X25.400Y-4.944")
        check = check_geometry(self.folder, self.source, compare_grid_models=True)
        self.assertEqual((check.strict.matched, check.grid.matched), (1, 0))
        self.assertEqual(self.cli("--grid-models")[0], 0)

    def rotation_attrs(self):
        attrs = self.source / "steps/edit_rot45/attrlist"
        attrs.write_text(".source_name=edit\n.rotated_of=edit\n.transform_data=45 0 0 0\n.rotation_angle=45\n",
                         encoding="ascii")

    def slot_job(self, *, wrong=False, overlap=False):
        inner = _repeat("edit_rot45", 14, 3, 90).replace("DX=5", "DX=0.25").replace("DY=3", "DY=1")
        self.step("set", inner)
        # 旋转层留存的是旧刀径、旧刀号和不同的图元顺序。
        self.step("edit_rot45", tools=TOOL + TOOL.replace("SLOT", "HOLE").replace("NUM=1", "NUM=2"),
                  features=("$0 r10\nP 0 -2.82842716 0 P 2 0\nL 0 0 1.41421358 0 0 P 1\n"
                            "P 0 -1.41421358 0 P 2 0\n"))
        self.rotation_attrs()
        tool = TOOL.replace("NUM=1", "TYPE=PLATED\nTYPE2=STANDARD\nNUM=7")
        hole = tool.replace("SLOT", "HOLE").replace("NUM=7", "NUM=2")
        self.step("edit", tools=tool + hole + hole.replace("NUM=2", "NUM=26").replace("SIZE=10", "SIZE=15"),
                  features=("$0 r10\n$1 r15\nL 0 0 1 1 0 P 7\nP 1 -1 0 P 2 0\nP 2 -2 1 P 26 0\n"
                            + ("P 1 -1 0 P 2 0\n" if overlap else "")))

        def xy(x, y):
            return f"X{Decimal(x) / 1000:.3f}Y{Decimal(y) / 1000:.3f}"

        # 单位 µm，整数给出合成阵列的中心和两种斜距，不调用待测旋转算法。
        bases = [(50800 + 6350 * i, 101600 + 25400 * j) for j in range(6) for i in range(14)]
        first = [xy(x - 35921, y) for x, y in bases]
        second = [xy(x - 71842, y) for x, y in bases]
        slots = [xy(x, y) + "G85" + xy(x, y - 35921) for x, y in bases]
        if wrong:
            first[0], second[0] = second[0], first[0]
        self.drl(*first, "T02", *second, "T03", *slots, tools=("T01C0.254", "T02C0.381", "T03C0.256"))

    def test_slot_projection_uses_directed_geometry_instead_of_array_index_or_stale_diameters(self):
        self.slot_job()
        self.trial(sync=True)
        self.assertEqual(self.cli()[0], 1)  # 默认仅查写前归档
        self.assertEqual(self.cli("--expect-slot-plus-two")[0], 0)
        self.slot_job(wrong=True)
        result = check_geometry(self.folder, self.source, expect_slot_plus_two=True)
        self.assertEqual((result.strict.matched, result.slots), (250, 84))
        self.assertCountEqual([(d.code, d.expected.source, d.expected.tool) for d in result.strict.differences],
                              [("diameter", "edit/f01/features", f"NUM={n}") for n in (2, 26)])
        self.assertEqual(self.cli("--expect-slot-plus-two")[0], 1)

    def test_slot_projection_requires_sync_exact_rotation_and_unambiguous_positions(self):
        self.slot_job()
        self.trial()
        self.assertEqual(self.cli("--expect-slot-plus-two")[0], 2)
        self.trial(sync=True, mirror="yes")
        self.assertEqual(self.cli("--expect-slot-plus-two")[0], 2)
        features = self.source / "steps/edit_rot45/layers/f01/features"
        features.write_text(features.read_text("ascii").replace("L 0 0 1.41421358 0", "L 1.41421358 0 0 0"),
                            encoding="ascii")
        self.trial(sync=True)
        with self.assertRaisesRegex(ValueError, "有向端点"):
            check_geometry(self.folder, self.source, expect_slot_plus_two=True)
        self.slot_job(overlap=True)
        self.trial(sync=True)
        with self.assertRaisesRegex(ValueError, "重叠"):
            check_geometry(self.folder, self.source, expect_slot_plus_two=True)

    def test_slot_projection_rejects_wrong_attributes_and_non_integer_or_compensated_tools(self):
        for filename, before, after in (
            ("edit_rot45/attrlist", "45 0 0 0", "45 1 0 0"),
            ("edit/layers/f01/features", "L 0 0 1 1 0 P 7", "L 0 0 1 1 0 P 0"),
            ("edit/layers/f01/features", "L 0 0 1 1 0 P 7", "L 0 0 1 1 0 P 7\nL 1 1 0 0 0 P 7"),
            ("edit/layers/f01/tools", "TYPE=PLATED", "TYPE=NON_PLATED"),
            ("edit/layers/f01/tools", "FINISH_SIZE=10", "FINISH_SIZE=9"),
            ("edit/layers/f01/tools", "SIZE=10", "SIZE=10.00001"),
        ):
            with self.subTest(filename=filename, after=after):
                self.slot_job()
                path = self.source / "steps" / filename
                content = path.read_text("ascii")
                self.assertIn(before, content)
                path.write_text(content.replace(before, after), encoding="ascii")
                self.trial(sync=True)
                self.assertEqual(self.cli("--expect-slot-plus-two")[0], 2)

    def test_bad_version_wrong_command_and_failed_export_are_not_comparisons(self):
        for file, old, new in (
            ("run.json", "f01_", "f03_"),
            ("trace.log", "xorigin=0", "xorigin=1"),
            ("trace.log", "mirror=no", "mirror=no,mirror=yes"),
            ("trace.log", "status=0", "status=1"),
            ("export.json", "open_job,job=board", "open_job,job=other"),
            ("export.json", '"warnings": []', '"warnings": ["warning"]'),
            ("export.json", "source_layer=f01", "source_layer=f02"),
            ("export.json", "mirror=no", "mirror=yes"),
            ("export.json", "board pnl f01_", "board set f01_"),
            ("export.json", '"ok": true', '"ok": false'),
        ):
            with self.subTest(file=file, old=old):
                self.trial()
                path = self.folder / file
                content = path.read_text("ascii")
                self.assertIn(old, content)
                path.write_text(content.replace(old, new), encoding="ascii")
                self.assertEqual(self.cli()[0], 2)
        self.trial()
        self.profile.write_text("#revision\n" + PROFILE, encoding="ascii")
        with self.assertRaisesRegex(ValueError, "revision"):
            check_geometry(self.folder, self.source)

    def test_unknown_mirror_combinations_and_unverified_profiles_fail_closed(self):
        self.step("pnl", _repeat("set", 1, 2, mirror="YES"))
        for opts in (dict(x="1.00001", y="1.0003"), dict(angle="90"), dict(mirror="yes")):
            self.trial(**opts)
            with self.subTest(opts=opts), self.assertRaisesRegex(ValueError, "组合"):
                check_geometry(self.folder, self.source)
        self.step("pnl", _repeat("set", 1, 2, mirror="YES", angle=90))
        self.trial()
        self.assertEqual(self.cli()[0], 2)
        self.step("pnl", _repeat("set", 1, 2))
        self.step("set", _repeat("edit_rot45", 14, 3, mirror="YES"), TOOL, SLOT)
        self.trial()
        self.assertEqual(self.cli()[0], 2)
        self.step("set", _repeat("edit_rot45", 14, 3, 90), TOOL, SLOT)
        for shape in (PROFILE.replace("9.842519685039", "9.842519685000"), PROFILE + "SE\n"):
            self.profile.write_text(shape, encoding="ascii")
            self.trial(mirror="yes")
            with self.assertRaisesRegex(ValueError, "Profile"):
                check_geometry(self.folder, self.source)
