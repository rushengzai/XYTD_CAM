"""在不依赖 PYTHONPATH 的独立解释器中检查 DRL 诊断入口。"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SLOT = b"X1.000Y2.000G85X2.000Y3.000"
HOLE = b"X-1.123Y5.456"
SAMPLE = (
    b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.201\r\nT02C0.201\r\n"
    b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n"
    b"T01\n" + HOLE + b"\n" + SLOT + b"\nT02\nX0.000Y1.000\nM30\r\n"
)
SCALED = (
    b"M48\nMETRIC,LZ\nVER,1\nFMAT,2\nT01C0.254\nDETECT,ON\nATC,ON\n%\nG93X0Y0\n"
    b"T01\nX50.801Y50.815\nX101.601Y25.408\nM30\n"
)


class CheckDrlTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.expected = self.root / "基准 F01.DRL"
        self.actual = self.root / "待查 F01.DRL"
        self.expected.write_bytes(SAMPLE)

    def _run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-I", "-X", "utf8", str(ROOT / "scripts/check_drl.py"), *map(str, args)],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )

    def _source_args(self):
        job = self.root / "case"
        step = job / "steps/pnl"
        layer = step / "layers/f01"
        layer.mkdir(parents=True)
        (step / "stephdr").write_bytes(b"X_DATUM=0\nY_DATUM=0\nX_ORIGIN=0\nY_ORIGIN=0\n")
        (layer / "tools").write_bytes(b"TOOLS {\nNUM=1\nSHAPE=HOLE\nFINISH_SIZE=10\nDRILL_SIZE=10\n}\n")
        (layer / "features").write_bytes(b"$0 r10\nP 4 1 0 P 1 0\nP 2 2 0 P 1 0\n")
        self.actual.write_bytes(SCALED)
        return self.actual, "--source", job, "--step", "pnl", "--layer", "f01"

    def test_one_file_mixed_endings_and_section_counts(self):
        result = self._run_cli(self.expected)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("不能作为生产放行依据", result.stdout)
        self.assertIn("2 个刀段，3 条加工记录", result.stdout)
        self.assertIn("CRLF 11，LF 5，末行无换行 0", result.stdout)
        self.assertIn("第 11 行  T01  直径 0.201 mm  圆孔 1，槽孔 1，合计 2", result.stdout)
        self.assertIn("第 14 行  T02  直径 0.201 mm  圆孔 1，槽孔 0，合计 1", result.stdout)
        self.assertEqual(list(self.root.iterdir()), [self.expected])
        self.assertEqual(self.expected.read_bytes(), SAMPLE)

    def test_newlines_reported_separately_from_operations(self):
        self.actual.write_bytes(SAMPLE.replace(b"\r\n", b"\n").rstrip(b"\n"))
        result = self._run_cli(self.expected, self.actual)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("CRLF 0，LF 15，末行无换行 1", result.stdout)
        self.assertIn("刀表与有序加工记录 一致", result.stdout)
        self.assertIn("差异共 0 项", result.stdout)

    def test_reversed_slot_reports_both_locations_and_unchanged_geometry(self):
        self.actual.write_bytes(SAMPLE.replace(SLOT, b"X2.000Y3.000G85X1.000Y2.000"))
        result = self._run_cli(self.expected, self.actual)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("几何与重复次数（按刀径，槽孔不计方向） 一致", result.stdout)
        self.assertIn("刀表与有序加工记录 不一致", result.stdout)
        self.assertIn("[slot_reversed]", result.stdout)
        for path in (self.expected, self.actual):
            self.assertIn(f"{path} 第 13 行 T01", result.stdout)

    def test_duplicate_warning_changes_exit_code_even_if_files_match(self):
        duplicate = SAMPLE.replace(HOLE, HOLE + b"\n" + HOLE)
        self.expected.write_bytes(duplicate)
        self.actual.write_bytes(duplicate)
        single = self._run_cli(self.expected)
        self.assertEqual(single.returncode, 1, single.stderr)
        self.assertIn("[duplicate]", single.stdout)
        both = self._run_cli(self.expected, self.actual, "--limit", "1")
        self.assertEqual(both.returncode, 1, both.stderr)
        self.assertIn("差异共 0 项", both.stdout)
        self.assertIn("告警共 2 项", both.stdout)
        self.assertEqual(both.stdout.count("[duplicate]"), 1)
        self.assertIn("另有 1 项未显示", both.stdout)

    def test_zero_limit_preserves_difference_count_and_exit_code(self):
        self.actual.write_bytes(SAMPLE.replace(HOLE, b"X-1.124Y5.456"))
        result = self._run_cli(self.expected, self.actual, "--limit", "0")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("差异共 1 项", result.stdout)
        self.assertIn("另有 1 项未显示", result.stdout)
        self.assertNotIn("[shift]", result.stdout)

    def test_missing_and_invalid_input_never_report_equality(self):
        for data in (None, SAMPLE.replace(HOLE, b"G99")):
            with self.subTest(missing=data is None):
                if data is not None:
                    self.actual.write_bytes(data)
                result = self._run_cli(self.expected, self.actual)
                self.assertEqual(result.returncode, 2)
                self.assertIn(self.actual.name, result.stderr)
                if data is not None:
                    self.assertIn(":12 T01", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("一致", result.stdout)
                self.assertNotIn("差异共 0", result.stdout)

    def test_source_uses_five_decimal_scale_and_distinguishes_order(self):
        args = self._source_args()
        result = self._run_cli(*args, "--x-scale", "1.00001", "--y-scale", "1.0003")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("X 系数 1.00001", result.stdout)
        self.assertIn("源图元展开 2 条，精确匹配 2 条", result.stdout)
        self.assertIn("几何与重复次数 一致", result.stdout)
        self.assertIn("图元展开顺序与成品加工顺序 不一致", result.stdout)
        self.assertIn("无法从展开图元确认成品对应的工单版本", result.stdout)
        unscaled = self._run_cli(*args)
        self.assertEqual(unscaled.returncode, 1, unscaled.stderr)
        self.assertIn("几何与重复次数 不一致", unscaled.stdout)
        self.assertIn("源图元 pnl/f01/features", unscaled.stdout)
        self.assertIn(f"成品 {self.actual}", unscaled.stdout)

    def test_source_duplicate_warnings_are_assigned_to_finished_file(self):
        args = self._source_args()
        self.actual.write_bytes(SCALED.replace(b"X50.801Y50.815", b"X101.601Y25.408"))
        result = self._run_cli(*args, "--x-scale", "1.00001", "--y-scale", "1.0003")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("duplicate 1", result.stdout)
        self.assertIn(f"[duplicate] 成品 {self.actual} 第 12 行 T01", result.stdout)

    def test_source_mirror_x_before_nc_requires_explicit_unscaled_mode(self):
        args = self._source_args()
        self.actual.write_bytes(SCALED.replace(b"X50.801Y50.815", b"X-50.800Y50.800")
                                .replace(b"X101.601Y25.408", b"X-101.600Y25.400"))
        default = self._run_cli(*args)
        self.assertEqual(default.returncode, 1, default.stderr)
        self.assertIn("几何与重复次数 不一致", default.stdout)
        mirrored = self._run_cli(*args, "--mirror-x-before-nc", "--x-scale", "1.0000")
        self.assertEqual(mirrored.returncode, 0, mirrored.stderr + mirrored.stdout)
        self.assertIn("展平后、NC 前按原点将 X 取反", mirrored.stdout)
        self.assertIn("几何与重复次数 一致", mirrored.stdout)
        for invalid in ((self.actual,), (*args, "--x-scale", "1.00001"), (*args, "--y-scale", "1.0003")):
            with self.subTest(args=invalid):
                result = self._run_cli(*invalid, "--mirror-x-before-nc")
                self.assertEqual(result.returncode, 2)
                self.assertIn("--mirror-x-before-nc", result.stderr)
                self.assertNotIn("几何与重复次数 一致", result.stdout)

    def test_source_requires_unambiguous_job_step_layer_and_finite_positive_scale(self):
        args = self._source_args()
        for invalid in (
            args[:-2], (self.expected, *args), (self.actual, "--x-scale", "1"),
            (*args, "--x-scale", "NaN"), (*args, "--y-scale", "0"), (*args[:-1], "missing"),
        ):
            with self.subTest(args=invalid):
                result = self._run_cli(*invalid)
                self.assertEqual(result.returncode, 2)
                self.assertTrue(result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("几何与重复次数 一致", result.stdout)

    def test_source_rejects_unit_conflict_duplicate_declaration_and_unknown_features(self):
        args = self._source_args()
        features = self.root / "case/steps/pnl/layers/f01/features"
        data = features.read_bytes()
        for prefix in (b"UNITS=MM\n", b"$0 r10\n", b"UNKNOWN\n"):
            with self.subTest(prefix=prefix):
                features.write_bytes(prefix + data)
                result = self._run_cli(*args, "--x-scale", "1.00001", "--y-scale", "1.0003")
                self.assertEqual(result.returncode, 2)
                self.assertIn("features", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertNotIn("一致", result.stdout)
                self.assertNotIn("差异共 0", result.stdout)

    def test_source_uncertain_tool_remains_visible_with_zero_detail_limit(self):
        args = self._source_args()
        features = self.root / "case/steps/pnl/layers/f01/features"
        features.write_bytes(features.read_bytes().replace(b"P 1 0", b"P 0 0"))
        result = self._run_cli(*args, "--x-scale", "1.00001", "--y-scale", "1.0003", "--limit", "0")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("仅按符号核对几何", result.stdout)
        self.assertIn("source_tool 2", result.stdout)
        self.assertNotIn("[source_tool]", result.stdout)


if __name__ == "__main__":
    unittest.main()
