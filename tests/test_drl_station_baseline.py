"""用完整的合成证据验证跨站基准，不需要接入 Genesis 或安装 LT。"""

import hashlib
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from scripts.drl_station_baseline import export_baseline, main, verify_baseline
from scripts.drl_station_baseline import _snapshot as _station_snapshot
from test_drl_nc_cycle import _make
from tests.temp_paths import temp_dir


def _change(folder, before, after, *more):
    # 每个文件只读写一次，替换顺序和每条替换必须命中的约束保持不变。
    pairs = [(before, after), *more]
    missing = set(range(len(pairs)))
    for p in folder.rglob("*"):
        if p.is_file():
            original = data = p.read_bytes()
            for index, (old, new) in enumerate(pairs):
                if old in data:
                    data = data.replace(old, new)
                    missing.discard(index)
            if data != original:
                p.write_bytes(data)
    if missing:
        raise AssertionError(pairs[min(missing)][0])


def _snapshot(folder):
    return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}


class StationBaselineTests(unittest.TestCase):
    def setUp(self):
        tmp = temp_dir()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lt = self.root / "lt"
        self.fresh = self.root / "new"
        for folder in (self.lt, self.fresh):
            _make(folder, lt=folder == self.lt)
            _change(folder, b'"revision": "test"', b'"revision": "' + b"a" * 64 + b'"')
        _change(self.fresh, b"sample", b"fresh")

    def cli(self, *args, stdin=""):
        output, error = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(error), patch("sys.stdin", StringIO(stdin)):
            code = main(list(map(str, args)))
        return code, output.getvalue(), error.getvalue()

    def test_export_is_read_only_minimal_and_checks_real_head_tail_and_all_five_tables(self):
        before = _snapshot(self.root)
        code, raw, error = self.cli("export", self.lt)
        self.assertEqual((code, error), (0, ""))
        data = json.loads(raw)
        self.assertEqual((data["tool_count"], data["operations"], data["slots"]), (2, 3, 1))
        self.assertEqual(data["options"]["xscale"], "1.00001")
        self.assertEqual(data["options"]["units"], "mm")
        for private in ("demo", "f01_", "pnl", "sample", "/", "\\", "genflex", "excellon", "M48",
                        "G85", "X1.000", "set_table.csh", "regular", "ncTOOL"):
            self.assertNotIn(private, raw)
        for key, name in (("header", "blocks/genflex111.113"), ("eof", "blocks/genflex112.113"),
                          ("drl", "output.DRL"), ("summary", "reports/summary.txt")):
            self.assertEqual(data[key + "_sha256"], hashlib.sha256((self.lt / name).read_bytes()).hexdigest())
        self.assertEqual(data["table_results_sha256"], [
            hashlib.sha256((self.lt / f"{i:03d}/set_table.txt").read_bytes()).hexdigest() for i in range(1, 6)])
        code, result, error = self.cli("verify", "-", self.fresh, stdin=raw)
        self.assertEqual((code, error), (0, ""))
        self.assertIn("仍需独立验收", result)
        self.assertEqual(before, _snapshot(self.root))

    def test_refuses_wrong_roles_reused_run_id_and_bad_revision(self):
        raw = export_baseline(self.lt)
        self.assertEqual(self.cli("export", self.fresh)[:2], (2, ""))
        self.assertEqual(self.cli("verify", "-", self.lt, stdin=raw)[:2], (2, ""))
        _change(self.fresh, b"fresh", b"sample")
        self.assertIn("两侧轮次标识相同", verify_baseline(raw, self.fresh))
        _change(self.lt, b"a" * 64, b"snapshot")
        self.assertEqual(self.cli("export", self.lt)[:2], (2, ""))

    def test_slot_reference_requires_a_distinct_valid_same_machine_pair_and_compensated_groups(self):
        with self.assertRaisesRegex(ValueError, "同轮实录"):
            _station_snapshot(self.lt, "lt_excellon", slot_reference=self.lt)
        with self.assertRaisesRegex(ValueError, "生成基准须用 LT"):
            _station_snapshot(self.lt, "lt_excellon", slot_reference=self.fresh)
        before = self.root / "before"
        _make(before, lt=True)
        _change(before, b'"revision": "test"', b'"revision": "' + b"a" * 64 + b'"')
        _change(before, b"sample", b"before")
        self.assertEqual(_station_snapshot(before, "lt_excellon")["operations"], 3)
        with self.assertRaisesRegex(ValueError, "同轮实录"):
            _station_snapshot(self.lt, "lt_excellon", slot_reference=before)
        _change(before, b"xscale=1.00001", b"xscale=1.00001,unexpected=1")
        with self.assertRaisesRegex(ValueError, "未识别"):
            _station_snapshot(self.lt, "lt_excellon", slot_reference=before)

    def test_matching_drl_cannot_hide_changed_job_snapshot_registration_or_hook_inputs(self):
        raw = export_baseline(self.lt)
        _change(self.fresh, b"demo", b"other")
        _change(self.fresh, b"a" * 64, b"b" * 64)
        _change(self.fresh, b"xscale=1.00001", b"xscale=1.00000")
        for i in range(1, 6):
            p = self.fresh / f"{i:03d}/set_table.csh"
            p.write_bytes(p.read_bytes() + b"set ncDESIGNATOR=(a b c)\n")
        self.assertEqual((self.lt / "output.DRL").read_bytes(), (self.fresh / "output.DRL").read_bytes())
        self.assertCountEqual(verify_baseline(raw, self.fresh),
                              ["selection_sha256", "revision_sha256", "options", "table_inputs_sha256"])
        _change(self.fresh, b"xscale=1.00000", b"xscale=1.00000,unknown=1")
        with self.assertRaisesRegex(ValueError, "未识别"):
            verify_baseline(raw, self.fresh)

    def test_changed_coordinate_or_native_report_is_not_hidden_by_equal_counts(self):
        raw = export_baseline(self.lt)
        _change(self.fresh, b"X1.000Y0.000", b"X1.001Y0.000")
        _change(self.fresh, b"Total 3 0.0 3.0", b"Total 3 0.0 3.1")
        self.assertCountEqual(verify_baseline(raw, self.fresh), ["drl_sha256", "summary_sha256"])

    def test_fails_closed_on_missing_pending_corrupted_block_table_or_invalid_version(self):
        for name in ("reports/004.pending", "blocks/genflex111.113", "blocks/genflex112.113",
                     "003/set_table.txt", "reports/tools-mm.txt", "reports/events.json"):
            with self.subTest(name=name):
                file = self.lt / name
                original = file.read_bytes()
                file.write_bytes(b"invalid\n")
                self.assertEqual(self.cli("export", self.lt)[:2], (2, ""))
                file.write_bytes(original)
        _change(self.lt, b"V3.5(187654)", b"V4.0(999999)")
        self.assertEqual(self.cli("export", self.lt)[:2], (2, ""))

    def test_manifest_rejects_duplicates_extra_fields_links_and_wrong_types(self):
        raw = export_baseline(self.lt)
        path = self.root / "baseline.json"
        path.write_text(raw, encoding="utf-8-sig")
        self.assertEqual(self.cli("verify", path, self.fresh)[0], 0)
        os.link(path, self.root / "linked.json")
        self.assertEqual(self.cli("verify", path, self.fresh)[0], 2)
        for invalid in ('{"format":"bogus",' + raw[1:], raw[:-1] + ',"extra":1}', "{}",
                        raw.replace('"slots":1,', ""), raw + " " * 16384):
            with self.subTest(raw=invalid[:30]):
                self.assertEqual(self.cli("verify", "-", self.fresh, stdin=invalid)[0], 2)
        data = json.loads(raw)
        data["slots"] = True
        data["table_results_sha256"][2] = "0" * 64
        code, result, _ = self.cli("verify", "-", self.fresh, stdin=json.dumps(data))
        self.assertEqual(code, 1)
        self.assertIn("slots", result)
        self.assertIn("table_results_sha256", result)
