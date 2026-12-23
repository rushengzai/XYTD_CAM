"""钻孔分析分类、快照、异常与清理的回归用例。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from xytd_cam.modules import drill_analysis as da
from xytd_cam.modules.drill_analysis import (
    BRD_DRILL_PARAMS, DRILL_CATEGORIES, MAX_MEASUREMENTS_PER_CATEGORY, DrillAnalysisService,
    format_mm, parse_spacing_snapshot, spacing_categories,
)
from xytd_cam.ui.contracts import DrillAnalysisRequest, LayerMeta

if __package__:
    from .drill_fakes import FakeDrillGenesis, ROOT
else:
    from drill_fakes import FakeDrillGenesis, ROOT


class DrillAnalysisTests(unittest.TestCase):
    def _run_catalog(self, genesis, text):
        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.object(da, "PROBE_DIR", Path(tmp)):
            service = DrillAnalysisService(genesis)
            with patch.object(service, "_category_catalog", return_value=text):
                result = service.run(DrillAnalysisRequest("JobX", "edit"))
            self.assertEqual(list(Path(tmp).iterdir()), [])
            self.assertIn("chklist_res_close", genesis.command_names())
            return result

    def test_internal_category_selects_pth_even_when_rout_is_default(self):
        genesis = FakeDrillGenesis()
        genesis.categories = {"pth2pth": ("PTH to PTH ", 1), "pth2rout": ("PTH to Rout ", 1)}
        genesis.snapshots[("pth2pth", 1)] = ("f01", 0.3093725, 18.2526925, 335.58)
        genesis.snapshots[("pth2rout", 1)] = ("gko", 0.607575, 18.9283475, 0)
        catalog = ".category 'pth2pth' 'PTH to PTH ' 0 1 0 0 0 0\n.category 'pth2rout' 'PTH to Rout ' 1 0 0 0 0 0"
        result = self._run_catalog(genesis, catalog)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([p["category"] for cmd, p in genesis.commands if cmd == "chklist_res_sel_category"],
                         ["pth2pth", "pth2rout"])
        self.assertEqual([(f.category, f.screen, f.layer, f.distance_um) for f in result.findings],
                         [("pth2pth", "PTH to PTH", "f01", 336), ("pth2rout", "PTH to Rout", "gko", 0)])
        genesis.raw_snapshots[("pth2pth", 1)] = (
            "valor_analysis_brd_drill 1 valor_analysis_brd_drill pth2rout gko 0.607575 18.9283475 0 R 508"
        )
        mismatch = self._run_catalog(genesis, catalog)
        self.assertTrue(mismatch.incomplete)
        self.assertFalse(mismatch.ok)
        self.assertEqual([f.category for f in mismatch.findings], ["pth2rout"])

    def test_category_bands_preserve_counts_and_legacy_total(self):
        catalog = ".category 'pth2pth' 'PTH to PTH ' 1 33 55 0 0 0"
        self.assertEqual(da.spacing_category_bands(catalog),
                         (("pth2pth", "PTH to PTH", (1, 33, 55, 0, 0, 0)),))
        self.assertEqual(spacing_categories(catalog), (("pth2pth", "PTH to PTH", 89),))
        self.assertEqual(da.select_spacing_severity((0, 0, 3, 2)), ("0", 5))

    def test_reads_only_most_severe_nonempty_band(self):
        for counts, severity, size in (("1 33 55", "3", 1), ("0 2 80", "2", 2), ("0 0 3", "0", 3)):
            with self.subTest(counts=counts):
                genesis = FakeDrillGenesis()
                genesis.categories = {"pth2pth": ("PTH to PTH", size)}
                for index in range(1, size + 1):
                    genesis.snapshots[("pth2pth", index)] = ("f01", index, 2, 300 - index)
                result = self._run_catalog(genesis, f".category 'pth2pth' 'PTH to PTH ' {counts} 0 0 0")
                self.assertTrue(result.ok, result.message)
                self.assertFalse(result.incomplete)
                self.assertEqual(result.finding_count, size)
                self.assertNotIn("截断", "\n".join(result.notes))
                self.assertEqual([p for cmd, p in genesis.commands if cmd == "chklist_res_set_severity"],
                                 [dict(chklist=da.CHECKLIST, nact="1", severity=severity)])
                self.assertEqual(genesis.command_names().count("chklist_next_meas"), size - 1)
                self.assertEqual(genesis.command_names().count("chklist_res_snapshot"), size)

    def test_switches_before_selection_and_skips_only_failed_band(self):
        catalog = (".category 'via2via' 'Via to Via' 1 3 4\n"
                   ".category 'pth2pth' 'PTH to PTH' 0 1 0\n"
                   ".category 'npth2npth' 'NPTH to NPTH' 0 0 1")
        for fail in (False, True):
            with self.subTest(fail=fail):
                genesis = FakeDrillGenesis()
                genesis.categories = {"via2via": ("Via to Via", 1), "pth2pth": ("PTH to PTH", 1),
                                      "npth2npth": ("NPTH to NPTH", 1)}
                for index, key in enumerate(genesis.categories, 1):
                    genesis.snapshots[(key, 1)] = ("f01", index, 2, 100 * index)
                if fail:
                    genesis.fail_severities.add("2")
                result = self._run_catalog(genesis, catalog)
                self.assertEqual(result.ok, not fail, result.message)
                self.assertEqual(result.incomplete, fail)
                expected = ["3", "via2via", "2", "pth2pth", "0", "npth2npth"]
                if fail:
                    expected.remove("pth2pth")
                    self.assertIn("结果分类「PTH to PTH」严重度切换失败（Sv=2，状态码 9）", result.notes)
                self.assertEqual([p.get("severity", p.get("category")) for cmd, p in genesis.commands
                                  if cmd in ("chklist_res_set_severity", "chklist_res_sel_category")], expected)
                self.assertEqual([f.category for f in result.findings],
                                 [key for key in genesis.categories if key in expected])
                self.assertEqual(genesis.command_names().count("VOF"), genesis.command_names().count("VON"))

    def test_steps_through_category_and_detects_stuck_measurement(self):
        catalog = ".category 'pth2pth' 'PTH to PTH ' 0 3 0 0 0 0"
        for mode in ("ok", "stuck", "failure"):
            with self.subTest(mode=mode):
                genesis = FakeDrillGenesis()
                genesis.categories = {"pth2pth": ("PTH to PTH", 3)}
                genesis.snapshots[("pth2pth", 1)] = ("f01", 0.3093725, 18.2526925, 335.58)
                genesis.snapshots[("pth2pth", 2)] = ("f01", 0.3093725, 18.2526935, 335.58)
                genesis.snapshots[("pth2pth", 3)] = ("f01", 4.10718, 6.5549775, 507.75)
                if mode == "stuck":
                    genesis.snapshots[("pth2pth", 3)] = genesis.snapshots[("pth2pth", 1)]
                if mode == "failure":
                    genesis.fail_goto_indices.add(("pth2pth", 3))
                result = self._run_catalog(genesis, catalog)
                self.assertEqual(result.ok, mode == "ok", result.message)
                self.assertEqual(result.incomplete, mode != "ok")
                self.assertEqual(result.finding_count, 3 if mode == "ok" else 2)
                self.assertEqual(genesis.command_names().count("chklist_res_goto_measure"), 1)
                self.assertEqual(genesis.command_names().count("chklist_next_meas"), 2)
                self.assertEqual(genesis.command_names().count("VOF"), genesis.command_names().count("VON"))

    def test_missing_or_corrupt_spacing_catalog_is_not_zero(self):
        for catalog in (
            "", ".checklist valor_analysis_brd_drill", "invalid report",
            ".category 'npth2rout_p' 'NPTH to Rout %' 5 0 0",
            ".category 'via2via' 'Via to Via' BAD 0 0",
            ".category 'via2via' 'Via to Via' -1 0 0",
            ".category 'via2via' 'Via to Via'",
            ".category 'via2via' '' 0 0 0",
        ):
            with self.subTest(catalog=catalog):
                genesis = FakeDrillGenesis()
                result = self._run_catalog(genesis, catalog)
                self.assertFalse(result.ok)
                self.assertTrue(result.incomplete)
                self.assertEqual(result.finding_count, 0)
                self.assertTrue(result.notes)
                self.assertNotIn("未检出", result.message)
                self.assertNotIn("chklist_res_sel_category", genesis.command_names())

    def test_explicit_zero_is_complete_even_with_unrelated_categories(self):
        genesis = FakeDrillGenesis()
        result = self._run_catalog(genesis, (
            '.category "via2via" "Via to Via" 0 0 0\n'
            ".category 'npth2rout_p' 'NPTH to Rout %' 3 0 0\n"
            ".category 'unrelated' 'Other' BAD 0 0"
        ))
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.incomplete)
        self.assertIn("未检出", result.message)
        self.assertNotIn("chklist_res_sel_category", genesis.command_names())

    def test_damaged_target_never_promotes_other_category_to_global_minimum(self):
        for damaged in (
            ".category 'via2via' 'Via to Via' BAD 0 0",
            ".category 'via2via' 'Via to Via' 1.2 0",
            ".category 'via2via' 'Via to Via'",
            ".category 'via2via' 'Via to Via' 0 -1",
            ".category 'via2via' 'Via to Via' 0 ２",
            ".category 'via2via' 'Via to Via\" 0 0",
            ".category 'via2via' 'Via to Via' 0 0\n.category 'via2via' 'Via to Via' 1 0",
        ):
            with self.subTest(damaged=damaged):
                genesis = FakeDrillGenesis()
                genesis.categories = {"pth2pth": ("PTH to PTH", 1), "via2via": ("Via to Via", 1)}
                genesis.snapshots[("pth2pth", 1)] = ("f01", 10, 20, 300)
                genesis.snapshots[("via2via", 1)] = ("f01", 20, 30, 100)
                result = self._run_catalog(genesis, damaged + "\n.category 'pth2pth' 'PTH to PTH' 0 1")
                self.assertFalse(result.ok)
                self.assertTrue(result.incomplete)
                self.assertEqual((result.finding_count, result.min_distance_um), (1, 300))
                self.assertIn("via2via", "\n".join(result.notes))
                self.assertIn("局部参考", result.message)
                self.assertEqual(genesis.command_names().count("chklist_res_sel_category"), 1)

    def test_interrupted_snapshot_preserves_only_confirmed_readings(self):
        genesis = FakeDrillGenesis()
        genesis.categories = {"via2via": ("Via to Via", 3)}
        genesis.snapshots[("via2via", 1)] = ("f01", 1, 2, 254)
        genesis.snapshot_raise_on = ("via2via", 2)
        result = self._run_catalog(genesis, ".category 'via2via' 'Via to Via' 3 0 0")
        self.assertFalse(result.ok)
        self.assertTrue(result.incomplete)
        self.assertEqual((result.finding_count, result.min_distance_um), (1, 254))
        self.assertIn("snapshot exploded", result.message)
        self.assertIn("局部参考", result.message)
        self.assertEqual(genesis.command_names().count("chklist_res_snapshot"), 2)

    def test_failed_open_does_not_clean_unowned_layers_or_close_checklist(self):
        genesis = FakeDrillGenesis()

        def fail_open(job, step):
            genesis.layers.append(LayerMeta("user_new_signal", "board", "signal", "top"))
            raise RuntimeError("open_step failed")

        with patch.object(genesis, "open_step", fail_open), patch.object(da, "PROBE_DIR", ROOT):
            result = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
        self.assertFalse(result.ok)
        self.assertEqual(genesis.deleted, [])
        self.assertNotIn("chklist_res_close", genesis.command_names())
        self.assertNotIn("chklist_close", genesis.command_names())

    def test_only_fresh_checklist_layers_with_known_names_and_types_are_removed(self):
        genesis = FakeDrillGenesis()
        genesis.layers.append(LayerMeta("1.txt+++", "board", "misc", "none"))
        genesis.temp_layers = ("f01+++", "user_new_signal", "other+++")
        service = DrillAnalysisService(genesis)

        def catalog(stamp):
            genesis.layers.append(LayerMeta("xytd+++", "board", "misc", "none"))
            return ".category 'via2via' 'Via to Via' 0 0 0"

        with patch.object(service, "_category_catalog", catalog), patch.object(da, "PROBE_DIR", ROOT):
            result = service.run(DrillAnalysisRequest("JobX", "edit"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(genesis.deleted, ["f01+++"])

    def test_checklist_name_alone_does_not_authorize_signal_layer_cleanup(self):
        genesis = FakeDrillGenesis()
        com = genesis.com

        def insert_signal(command, **params):
            if command == "chklist_run":
                genesis.layers.append(LayerMeta("f01+++", "board", "signal", "top"))
            return com(command, **params)

        with tempfile.TemporaryDirectory(dir=".") as tmp, patch.object(da, "PROBE_DIR", Path(tmp)), \
                patch.object(genesis, "com", insert_signal):
            result = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
        self.assertEqual(genesis.deleted, [])
        self.assertIn("f01+++", "\n".join(result.notes))

    def test_cleanup_keeps_changed_layer_and_skips_switched_editor(self):
        for switched in (False, True):
            genesis = FakeDrillGenesis()
            genesis.temp_layers = ("f01+++",)
            service = DrillAnalysisService(genesis)

            def catalog(stamp):
                if switched:
                    genesis.get_active_context = lambda **kwargs: ("JobY", "edit")
                else:
                    genesis.layers[-1] = LayerMeta("f01+++", "board", "signal", "top")
                return ".category 'via2via' 'Via to Via' 0 0 0"

            with self.subTest(switched=switched), patch.object(service, "_category_catalog", catalog), \
                    patch.object(da, "PROBE_DIR", ROOT):
                result = service.run(DrillAnalysisRequest("JobX", "edit"))
                self.assertEqual(genesis.deleted, [])
                self.assertTrue(result.notes)
                if switched:
                    self.assertNotIn("chklist_close", genesis.command_names())
                    self.assertFalse(result.ok)

    def test_categories_exclude_percentage_and_strict_snapshot_parsing(self):
        keys = [key for key, _ in DRILL_CATEGORIES]
        self.assertEqual(
            keys,
            [
                "via2via", "via2pth", "via2npth", "via2rout",
                "pth2pth", "pth2npth", "pth2rout", "npth2npth", "npth2rout",
            ],
        )
        self.assertNotIn("npth2rout_p", keys)
        self.assertTrue(BRD_DRILL_PARAMS.startswith("((") and BRD_DRILL_PARAMS.endswith("))"))

        # 分类清单含 npth2rout_p 必须被过滤
        catalog = (
            ".category 'via2via' 'Via to Via' 2 0 0\n"
            ".category 'npth2rout_p' 'NPTH to Rout %' 5 0 0\n"
            ".category 'pth2pth' 'PTH to PTH' 0 0 0\n"
        )
        self.assertEqual(spacing_categories(catalog), (("via2via", "Via to Via", 2),))

        # 合法快照
        ok_text = "valor_analysis_brd_drill 1 valor_analysis_brd_drill via2via f01 12.3456 7.8900 254 R 200"
        finding = parse_spacing_snapshot(ok_text, "via2via", "Via to Via", 1)
        self.assertIsNotNone(finding)
        self.assertEqual((finding.distance_um, finding.layer), (254, "f01"))

        # 拒绝未知单位后缀、百分比、负数、NaN/Inf
        for bad_val in ("120mil", "0.25mm", "15%", "-10", "NaN", "inf", "abc"):
            bad_text = f"valor_analysis_brd_drill 1 valor_analysis_brd_drill via2via f01 1.0 2.0 {bad_val} R 200"
            self.assertIsNone(parse_spacing_snapshot(bad_text, "via2via", "Via to Via", 1), bad_val)

    def test_run_ignores_npth2rout_percentage_and_cleans_probes_and_temp_layers(self):
        with tempfile.TemporaryDirectory() as tmp:
            probe_dir = Path(tmp)
            genesis = FakeDrillGenesis()
            genesis.categories = {
                "via2via": ("Via to Via", 2),
                "npth2rout_p": ("NPTH to Rout %", 1),
                "pth2pth": ("PTH to PTH", 1),
            }
            genesis.snapshots = {
                ("via2via", 1): ("f01", 10.0, 20.0, 330),
                ("via2via", 2): ("f01", 12.3456, 7.89, 254),
                ("npth2rout_p", 1): ("f01", 1.0, 1.0, 5),  # 百分比极小值绝不能进入竞争
                ("pth2pth", 1): ("1.txt", 30.0, 40.0, 305),
            }
            genesis.temp_layers = ("xytd+++",)
            with patch.object(da, "PROBE_DIR", probe_dir):
                result = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertTrue(result.ok, result.message)
            self.assertFalse(result.incomplete)
            self.assertEqual(result.min_distance_um, 254)
            self.assertEqual(result.finding_count, 3)
            self.assertEqual(format_mm(254), "0.254")
            self.assertIn("xytd+++", genesis.deleted)
            self.assertEqual(genesis.units, "inch")
            self.assertEqual(list(probe_dir.glob("xytd_brddrill_*")), [])

    def test_run_flags_incomplete_when_category_exceeds_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            probe_dir = Path(tmp)
            genesis = FakeDrillGenesis()
            total = MAX_MEASUREMENTS_PER_CATEGORY + 5
            genesis.categories = {"via2via": ("Via to Via", total)}
            for idx in range(1, MAX_MEASUREMENTS_PER_CATEGORY + 1):
                genesis.snapshots[("via2via", idx)] = ("f01", 1.0, 2.0, 300 + idx)
            with patch.object(da, "PROBE_DIR", probe_dir):
                result = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertFalse(result.ok)
            self.assertTrue(result.incomplete)
            self.assertEqual(result.finding_count, MAX_MEASUREMENTS_PER_CATEGORY)
            self.assertIn("截断", "\n".join(result.notes))
            self.assertIn("结果不完整", result.message)
            self.assertEqual(list(probe_dir.glob("xytd_brddrill_*")), [])

    def test_run_flags_incomplete_on_bad_snapshot_or_sel_failure_and_cleans_on_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            probe_dir = Path(tmp)
            # 1) 快照含非法单位后缀 -> incomplete=True, ok=False
            genesis = FakeDrillGenesis()
            genesis.categories = {"via2via": ("Via to Via", 1)}
            genesis.raw_snapshots[("via2via", 1)] = (
                "valor_analysis_brd_drill 1 valor_analysis_brd_drill via2via f01 1.0 2.0 120mil R 200"
            )
            with patch.object(da, "PROBE_DIR", probe_dir):
                bad_snap = DrillAnalysisService(genesis).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertFalse(bad_snap.ok)
            self.assertTrue(bad_snap.incomplete)
            self.assertEqual(list(probe_dir.glob("xytd_brddrill_*")), [])

            # 2) 选择分类失败 -> incomplete=True, ok=False
            genesis2 = FakeDrillGenesis()
            genesis2.categories = {"via2via": ("Via to Via", 1), "pth2pth": ("PTH to PTH", 1)}
            genesis2.fail_sel_categories.add("PTH to PTH")
            genesis2.snapshots[("via2via", 1)] = ("f01", 1.0, 2.0, 250)
            with patch.object(da, "PROBE_DIR", probe_dir):
                sel_fail = DrillAnalysisService(genesis2).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertFalse(sel_fail.ok)
            self.assertTrue(sel_fail.incomplete)
            self.assertIn("选择失败", "\n".join(sel_fail.notes))

            # 3) 快照阶段抛出异常 -> finally 必须清理探针目录与关闭检查表
            genesis3 = FakeDrillGenesis()
            genesis3.categories = {"via2via": ("Via to Via", 1)}
            genesis3.snapshot_raise_on = ("via2via", 1)
            with patch.object(da, "PROBE_DIR", probe_dir):
                crashed = DrillAnalysisService(genesis3).run(DrillAnalysisRequest("JobX", "edit"))
            self.assertFalse(crashed.ok)
            self.assertIn("chklist_res_close", genesis3.command_names())
            self.assertIn("chklist_close", genesis3.command_names())
            self.assertEqual(list(probe_dir.glob("xytd_brddrill_*")), [])
