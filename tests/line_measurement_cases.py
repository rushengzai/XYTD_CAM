"""Line measurement cases."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
from xytd_cam.modules import line_check as lc
from xytd_cam.modules.line_check import (
    build_params, CHECKLIST, parse_category_catalog, result_categories, size_from_snapshot,
)
from xytd_cam.ui.contracts import LayerMeta, LineCheckLocateRequest, LineCheckPlace, LineCheckRequest

if __package__:
    from .line_check_fake import _FEATURES_SAMPLE, _SIGNAL
else:
    from line_check_fake import _FEATURES_SAMPLE, _SIGNAL


class _LineMeasurementCases:
    def _annular_viewer(self, rows, *, fail=None, fail_on=2, key="pth_ar", screen="PTH (Comp) Annular ring", start_index=1):
        """按当前严重度和全局起始 Index 生成附加分类快照，行内尺寸单位为微米。"""
        original = self.genesis.reply
        red = [r for r in rows if r.endswith(" R")]
        self.genesis.categories[key] = (screen, len(red), "")
        visible = rows
        cursor = 0

        def reply(command, params):
            nonlocal visible, cursor
            if command == fail and self._names().count(command) == fail_on:
                return "7", ""
            status = original(command, params)
            if command == "chklist_report_cat":
                path = Path(params["out_file"])
                prefix = f"'{screen}' {len(red)} "
                path.write_text(path.read_text().replace(prefix + "0", prefix + str(len(rows) - len(red))))
            elif command == "chklist_res_set_severity":
                visible = red if params["severity"] == "3" else rows
                cursor = 0
            elif command == "chklist_res_sel_category":
                cursor = 0
            elif command == "chklist_res_goto_measure":
                target = int(params["ind"]) - start_index
                cursor = max(0, min(len(visible) - 1, target)) if visible else 0
            elif command == "chklist_next_meas":
                cursor = min(len(visible) - 1, cursor + 1) if visible else 0
            elif command == "chklist_res_snapshot":
                self.assertEqual(self.genesis.selected_key, key)
                self.assertEqual(self.genesis.units, "mm")
                stem = Path(params["dir_path"])
                row = visible[cursor]
                (stem / (stem.name + ".txt")).write_text(f"{CHECKLIST} 1 {CHECKLIST} {key} {row} 200")
            return status

        return patch.object(self.genesis, "reply", side_effect=reply)

    def test_annular_only_keeps_results_and_stops_at_first_larger_selected_measurement(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0\n#L 0 0 1 0 r2.754 P 0"}
        request = LineCheckRequest("JobX", "edit", ("GTL",))
        baseline = self.service.run(request)
        self.assertEqual((baseline.min_annular, baseline.min_annular_count, baseline.annular_place),
                         ("", 0, LineCheckPlace()))
        self.assertFalse(baseline.annular_place.ready)
        self.genesis.commands.clear()
        rows = ["gbl 1 2 5 R", "gtl 4 2 30 R", "GTL 3 2 30 R", "gtl 2 2 31 R"]
        rows.extend(f"gtl {i} 1 40 R" for i in range(150))
        rows.append("gtl 5 5 80 Y")
        with self._annular_viewer(rows):
            result = self.service.run(request)
            self.assertTrue(result.ok, result.message)
            self.assertEqual((result.min_annular, result.min_annular_count), ("0.030", 2))
            self.assertEqual(result.annular_place, LineCheckPlace(
                "PTH (Comp) Annular ring", "GTL", "3.0000000", "2.0000000", 3, "JobX", "edit",
                "0.030000000", "0.0000000"))
            self.assertEqual(result.message.splitlines()[2], "最小孔环尺寸 0.030 mm")
            self.assertEqual((result.states, result.warning_level, result.findings, result.min_width),
                             (baseline.states, baseline.warning_level, baseline.findings, baseline.min_width))
            self.assertEqual(dict(self.genesis.commands)["chklist_res_close"]["mode"], "hide")
            self.assertEqual([p["severity"] for c, p in self.genesis.commands if c == "chklist_res_set_severity"],
                             ["3"])
            self.assertEqual(self._names().count("chklist_res_goto_measure"), 1)
            self.assertEqual(self._names().count("chklist_next_meas"), 3)
            snaps = [Path(p["dir_path"]).name for c, p in self.genesis.commands if c == "chklist_res_snapshot"]
            self.assertEqual(len(snaps), 4)
            for i, stem in enumerate(snaps, 1):
                self.assertRegex(stem, rf"^xytd_snap_[a-f0-9]+_ann_{i}$")
            self.assertEqual(list(self.report_dir.iterdir()), [])
            located = self.service.locate(LineCheckLocateRequest("annular", result.annular_place))
            self.assertIn("DFM 原生箭标高亮最小孔环尺寸", located.message)
            self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_annular_falls_back_to_all_bands_and_locates_actual_all_band_index(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        request = LineCheckRequest("JobX", "edit", ("GTL",))
        for red in ([], ["gbl 2 3 5 R"]):
            with self.subTest(red=red), self._annular_viewer(["gtl 1 2 41 Y", "gtl 4 2 50 Y"] + red):
                self.genesis.commands.clear()
                result = self.service.run(request)
                self.assertEqual((result.min_annular, result.min_annular_count), ("0.041", 1))
                self.assertEqual(result.annular_place.index, 1)
                self.assertEqual([p["severity"] for c, p in self.genesis.commands if c == "chklist_res_set_severity"],
                                 ["3", "0"] if red else ["0"])
                located = self.service.locate(LineCheckLocateRequest("annular", result.annular_place))
                self.assertIn("原生箭标高亮最小孔环尺寸", located.message)
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_annular_limit_keeps_minimum_without_partial_count(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        with self._annular_viewer([f"gtl 1 {i} 30 R" for i in range(129)]):
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
            self.assertEqual(self._names().count("chklist_res_snapshot"), 128)
            self.assertEqual((result.min_annular, result.min_annular_count), ("0.030", 0))
            self.assertTrue(result.annular_place.ready)
            self.assertEqual(result.annular_place.index, 1)
            self.assertTrue(any("超过 128 处" in note for note in result.notes))
            self.assertEqual(result.states, ("检查通过",))
            located = self.service.locate(LineCheckLocateRequest("annular", result.annular_place))
            self.assertIn("原生箭标高亮最小孔环尺寸", located.message)
            self.assertFalse(list(self.report_dir.iterdir()))

    def test_annular_command_failure_stops_once_and_discards_partial_minimum(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        request = LineCheckRequest("JobX", "edit", ("GTL",))
        baseline = self.service.run(request)
        for command, fail_on in (("chklist_next_meas", 1), ("chklist_res_snapshot", 2)):
            rows = [f"gtl 1 {i} 30 R" for i in range(150)]
            with self.subTest(command=command), self._annular_viewer(rows, fail=command, fail_on=fail_on):
                self.genesis.commands.clear()
                result = self.service.run(request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self._names().count("chklist_res_goto_measure"), 1)
                self.assertEqual(self._names().count("chklist_next_meas"), 1)
                self.assertEqual(self._names().count("chklist_res_snapshot"), 2 if command.endswith("snapshot") else 1)
                self.assertEqual(result.notes.count("最小孔环尺寸读取未完成"), 1)
                self.assertEqual((result.min_annular, result.min_annular_count, result.annular_place),
                                 ("", 0, LineCheckPlace()))
                self.assertEqual((result.states, result.warning_level), (baseline.states, baseline.warning_level))
                self.assertEqual(dict(self.genesis.commands)["chklist_res_close"]["mode"], "close")
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_retest_retains_verified_first_pass_temps_only(self):
        self._clear_spacing_and_width_counts()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0", "GBL": "", "L2": ""}
        self.genesis.temp_layers = ("GTL+++",)
        original = self.genesis.com
        external = LayerMeta("GBL+++", "board", "misc")

        def send(command, **params):
            if command == "chklist_cupd" and "(pp_spacing=508)" in params["params"]:
                self.genesis.layers.append(external)
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=send):
            result = self.service.run(self.request)
        self.assertIn("GBL+++", result.message)
        self.assertEqual(self._names().count("chklist_run"), 1)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])
        self.assertIn(external, self.genesis.layers)

    def test_retest_does_not_delete_external_replacement_of_retired_first_pass_temp(self):
        self._clear_spacing_and_width_counts()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0", "GBL": "", "L2": ""}
        self.genesis.temp_layers = ("GTL+++",)
        original = self.genesis.com
        replacement = LayerMeta("GTL+++", "board", "signal")

        def send(command, **params):
            if command == "chklist_run" and self._names().count(command) == 1:
                self.genesis.temp_layers = ()
                self.genesis.layers = [layer for layer in self.genesis.layers if layer.name != "GTL+++"]
            if command == "chklist_report_cat" and self._names().count(command) == 1:
                self.genesis.layers.append(replacement)
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=send):
            self.service.run(self.request)
        self.assertEqual(self._names().count("chklist_run"), 2)
        self.assertEqual(self.genesis.deleted, [])
        self.assertIn(replacement, self.genesis.layers)

    def test_run_rejects_layer_outside_copper_layers(self):
        result = self.service.run(LineCheckRequest("JobX", "edit", ("f01",)))
        self.assertFalse(result.ok)
        self.assertIn("不存在可检查的线路层", result.message)
        self.assertNotIn("chklist_run", self._names())

    def test_run_requires_at_least_one_layer(self):
        result = self.service.run(LineCheckRequest("JobX", "edit", ()))
        self.assertFalse(result.ok)
        self.assertIn("至少勾选一个", result.message)

    def test_run_closes_checklist_when_check_raises(self):
        original = self.genesis.com

        def boom(command, **params):
            if command == "chklist_run":
                raise RuntimeError("管道断了")
            return original(command, **params)

        self.genesis.com = boom
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("管道断了", result.message)
        self.assertEqual(self.genesis.units, "inch")
        names = [name for name, _ in self.genesis.commands]
        self.assertIn("chklist_close", names, "中途失败也必须关检查表")
        self.assertEqual(dict(self.genesis.commands)["chklist_res_close"]["mode"], "close")

    def test_run_aborts_on_nonzero_status_and_cleans_up(self):
        self.genesis.run_status = "58001"
        self.genesis.run_answer = "检查表执行失败"
        self.genesis.temp_layers = ("GTL+++",)
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("Genesis chklist_run 返回非零状态码 58001：检查表执行失败", result.message)
        names = self._names()
        self.assertNotIn("chklist_res_show", names)
        self.assertNotIn("chklist_report_cat", names)
        self.assertIn("chklist_close", names)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])
        self.assertEqual(self.genesis.units, "inch")

    def test_run_leaves_existing_layers_when_matrix_read_fails(self):
        with patch.object(self.genesis, "list_layers", side_effect=[OSError("无法读取矩阵"), self.genesis.layers]):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("无法读取矩阵", result.message)
        self.assertEqual(self.genesis.deleted, [])
        self.assertNotIn("chklist_run", self._names())

    def test_run_reports_positions_for_both_values(self):
        self.genesis.layer_features = {
            "GTL": "#P 0 0 r5 P 0\n#L 0 0 1 0 r2 P 0\n#P 0.5 0.1 r10 P 0",
            "GBL": "", "L2": "", "f01": "", "drl": "",
        }
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        for p in (result.spacing_place, result.width_place):
            self.assertTrue(p.ready)
            self.assertEqual((p.job, p.step, p.layer, p.index), ("JobX", "edit", "GTL", 0))
        self.assertGreater(float(result.min_spacing), 0.508)
        self.assertEqual(result.min_width, "0.051")

    def test_run_survives_snapshot_failure(self):
        """快照导出失败不能让整个检查失败；已读到的分类值照常保留。"""
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0\n#L 0 0 1 0 r2.36 P 0"}
        original = self.genesis.com

        def boom(command, **params):
            if command == "chklist_res_snapshot":
                self.genesis.commands.append((command, params))
                return "58001", ""
            return original(command, **params)

        self.genesis.com = boom
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("检查不完整", result.states)
        self.assertEqual(result.min_width, "0.060", "快照失败仍保留已验证的走线")
        self.assertEqual(result.min_spacing, "")
        self.assertIn("chklist_close", self._names(), "失败也要关检查表")

    def test_parse_category_catalog_reads_single_quoted_lines(self):
        """实机导出用单引号，且分类有 60+ 个。"""
        text = "\n".join([
            ".checklist valor_analysis_signal",
            ".action Signal Layer Checks",
            ".category 'l2l' 'Line to Line' 3 5 10 0 0",
            ".category 'p2p' 'Pad to pad' 1 2 3 0 0",
        ])
        self.assertEqual(
            parse_category_catalog(text),
            [("l2l", "Line to Line", 18), ("p2p", "Pad to pad", 6)],
        )
        self.assertEqual(parse_category_catalog(""), [])

    def test_invalid_severity_counts_are_missing_and_cannot_trigger_retest(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        for invalid in ("N/A", "0 0 0 0 ?", "0 -1 0 0 0", "1.5"):
            catalog = "\n".join(f".category '{key}' '{screen}' " + (invalid if key == "p2c" else "0 0 0 0 0")
                                for key, screen in lc.SPACING_CATEGORY_KEYS)
            with self.subTest(invalid=invalid), patch.object(self.service, "_category_catalog", return_value=catalog):
                self.genesis.commands.clear()
                result = self.service.run(LineCheckRequest("JobX", "orig", ("GTL",)))
                self.assertEqual(self._names().count("chklist_run"), 1)
                self.assertIn("检查不完整", result.states)
                self.assertIn("分类清单不完整", result.message)
                self.assertNotIn("chklist_res_set_severity", self._names())

    def test_result_categories_pick_spacing_and_width_only(self):
        text = "\n".join([
            ".category 'p2p' 'Pad to pad' 0 0 0 0 0",
            ".category 'c2c' 'Circuit to circuit' 1998 1089 108 0 0",
            ".category 'l2l' 'Line to Line' 0 0 0 0 0",
            ".category 'self_spacing' 'Same Net Spacing' 80 5 8 0 0",
            ".category 'conductor_width' 'Conductor width' 11684 1267 6479 39 0",
            ".category 'sliver' 'Slivers' 5978 0 0 0 0",
        ])
        spacing, width = result_categories(text)
        self.assertEqual(spacing, [("c2c", "Circuit to circuit", 3195)], "0 处跳过、同网络不取")
        self.assertEqual(width, ("conductor_width", "Conductor width", 19469))
        self.assertEqual(result_categories(""), ([], ("", "", 0)))

    def test_size_from_snapshot_reads_space_separated_fields(self):
        line = "valor_analysis_signal 1 valor_analysis_signal {} gtl 3.1466 199.1445 {} R 200"
        self.assertEqual(size_from_snapshot(line.format("c2c", "149.89")), ("c2c", "0.150"))
        self.assertEqual(size_from_snapshot(line.format("c2c", "0.1499")), ("c2c", "0.150"), "已是 mm 不再折算")
        self.assertEqual(size_from_snapshot("too few fields"), ("", ""))

    def test_run_reads_unsaved_features_once_per_layer_and_reports_empty_layer(self):
        self.genesis.layers[1] = LayerMeta("gbl", "board", _SIGNAL, "bottom")
        self.genesis.layer_features = {
            "GTL": "#P 0 0 r10 P 0\n#L 0 0 1 0 r2.754 P 0",
            "gbl": "",
            "L2": "#L 0 0 1 1 r125 P 0",
        }
        disk_file = self._features_file("")
        with patch.object(lc, "layer_features_path", return_value=disk_file) as features_path:
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL", "gbl")))
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.min_width, result.min_width_count), ("0.070", 1))
        self.assertEqual(result.width_place.layer, "GTL")
        self.assertEqual((result.empty_layers, result.no_trace_layers), (("gbl",), ()))
        self.assertIn("检查不完整", result.states)
        features_path.assert_not_called()
        self.assertEqual(
            self.genesis.commands[:2],
            [("do_info_text", {"args": f"-t layer -e JobX/edit/{layer} -d FEATURES", "units": "inch"})
             for layer in ("GTL", "gbl")],
        )
        self.assertEqual(self._names().count("do_info_text"), 5, "补读内层及两钻孔层，所选层不重复")
        self.assertTrue({"feat_hist_open", "feat_hist_close"}.isdisjoint(self._names()))

    def test_run_skips_checklist_when_all_selected_layers_are_empty(self):
        self.genesis.layer_features = {"GTL": "", "GBL": "# comment\n", "L2": "#L 0 0 1 1 r100 P"}
        result = self.service.run(lc.replace(self.request, spacing_limit_mm=.060))
        self.assertEqual(result.spacing_limit_mm, .060)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.empty_layers, self.request.layers)
        self.assertEqual((result.min_spacing, result.min_width, result.spacing_threshold_mm), ("", "", ""))
        self.assertEqual(result.warning_level, "danger")
        self.assertIn("所选线路层均为空层（GTL、GBL）", result.warning_banner)
        self.assertEqual(self._names(), ["do_info_text"] * 2)

    def test_run_reports_pads_and_surfaces_without_traces(self):
        self.genesis.layer_features = {"GTL": "#P 1 2 r100 P 0", "GBL": "", "L2": "#S P 0\n#T 0 0 std P"}
        self._clear_spacing_and_width_counts()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.empty_layers, result.no_trace_layers), (("GBL",), ("GTL",)))
        self.assertEqual((result.min_spacing, result.min_width), ("", ""))
        self.assertIn("检查不完整", result.states)
        self.assertIn("L2 铜面读取失败", result.message)

    def test_run_retests_zero_spacing_catalog_and_reads_expanded_measurements(self):
        self.genesis.layer_features = {"GTL": "#A 0 0 1 1 0.5 0.5 r100 P 0 N", "GBL": "", "L2": ""}
        self._clear_spacing_and_width_counts()
        self.genesis.expanded_categories = dict(self.genesis.categories, l2l=("Line to Line", 3, "440"))
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(any(i.place.size_mm == "0.440000000" for i in result.findings))
        self.assertEqual((result.min_width, result.min_width_count), ("", 0))
        self.assertEqual(result.spacing_threshold_mm, "0.508")
        self.assertIn("默认 0.254 mm 阈值内无间距检出，已自动放大至 Genesis DFM 上限 0.508 mm（20 mil）复测",
                      result.notes)
        params = [args["params"] for name, args in self.genesis.commands if name == "chklist_cupd"]
        self.assertEqual(params, [build_params(self.request.layers, spacing) for spacing in ("254", "508")])
        steps = {"chklist_single", "chklist_erf", "chklist_cupd", "chklist_run",
                 "chklist_res_show", "chklist_report_cat", "chklist_res_set_severity",
                 "chklist_res_sel_category", "VOF", "VON"}
        self.assertEqual([name for name in self._names() if name in steps], [
            "chklist_single", "chklist_erf", "chklist_cupd", "chklist_run", "chklist_res_show",
            "chklist_report_cat", "VOF", "chklist_cupd", "VON", "chklist_run", "chklist_res_show",
            "chklist_report_cat", "VOF", "chklist_res_set_severity", "VON", "chklist_res_sel_category",
        ])
        self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_run_logs_one_timing_summary_without_feature_or_snapshot_text(self):
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0", "GBL": "", "L2": "", "f01": "", "drl": ""}
        self._clear_spacing_and_width_counts()
        self.genesis.expanded_categories = dict(self.genesis.categories, c2c=("Circuit to circuit", 3, "149.89"))
        with self.assertLogs(lc.logger, "INFO") as logs:
            result = self.service.run(self.request)
        self.assertEqual(len(logs.records), 1)
        stats = logs.records[0].args
        self.assertEqual((stats["ok"], stats["states"]), (result.ok, result.states))
        self.assertEqual(stats["dfm_254um"]["counts"]["c2c"], 0)
        self.assertEqual(stats["dfm_508um"]["counts"]["c2c"], 3)
        for key in ("dfm_254um", "dfm_508um"):
            self.assertGreaterEqual(stats[key]["chklist_run_ms"], 0)
            self.assertEqual(stats[key]["categories"], len(self.genesis.categories))
        self.assertEqual((stats["goto"], stats["snapshots"], stats["valid_snapshots"]), (1, 1, 1))
        for name, layer in stats["layers"].items():
            self.assertEqual(layer["selected"], name in self.request.layers)
            self.assertEqual(layer["copper_features"], int(name == "GTL"))
            self.assertGreaterEqual(layer["features_ms"], 0)
            self.assertGreaterEqual(layer["build_ms"], 0)
        self.assertEqual(set(stats["layers"]), {"GTL", "GBL", "L2"})
        self.assertGreaterEqual(stats["layers"]["GTL"]["width_ms"], 0)
        for phase in ("vias", "snapshots", "cleanup", "spacing", "reconcile"):
            self.assertGreaterEqual(stats[phase + "_ms"], 0)
            self.assertLessEqual(stats[phase + "_ms"], stats["total_ms"])
        for private in ("#P 0 0", ".category ", "199.1445 149.89", "xytd_snap_"):
            self.assertNotIn(private, logs.output[0])

    def test_run_logs_failed_snapshot_attempt_and_cleanup(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        self.genesis.categories["c2c"] = ("Circuit to circuit", 1, "149.89")
        reply = self.genesis.reply

        def fail_snapshot(command, params):
            if command == "chklist_res_snapshot":
                raise RuntimeError("模拟通信中断")
            return reply(command, params)

        with patch.object(self.genesis, "reply", side_effect=fail_snapshot), self.assertLogs(lc.logger, "INFO") as logs:
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",)))
        self.assertIn("检查不完整", result.states)
        stats = logs.records[-1].args
        self.assertEqual((stats["goto"], stats["snapshots"], stats["valid_snapshots"]), (1, 1, 0))
        self.assertGreaterEqual(stats["snapshots_ms"], 0)
        self.assertGreaterEqual(stats["cleanup_ms"], 0)
        self.assertEqual(stats["states"], result.states)
        self.assertEqual(self.genesis.units, "inch")
        self.assertFalse(list(self.report_dir.iterdir()))

    def test_run_keeps_first_results_when_genesis_rejects_expanded_spacing(self):
        self.genesis.layer_features = {"GTL": "#P 1 2 r100 P 0", "GBL": "", "L2": ""}
        for key, screen in lc.SPACING_CATEGORY_KEYS:
            self.genesis.categories[key] = (screen, 0, "")
        self.genesis.expanded_cupd_status = "58006"
        self.genesis.run_answer = "首轮检查完成"
        self.genesis.temp_layers = ("GTL+++",)

        result = self.service.run(self.request)

        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.spacing_threshold_mm, result.warning_level), ("0.254", "danger"))
        self.assertEqual((result.min_spacing, result.min_width, result.min_width_count), ("", "", 0))
        self.assertIn("Genesis 回显：首轮检查完成", result.message)
        self.assertIn("检查不完整", result.states)
        self.assertIn("自动放大至 0.508 mm 复测被 Genesis 拒绝（状态码 58006），保留 0.254 mm 阈值结果",
                      result.notes)
        names = self._names()
        expanded = self.genesis.commands.index(("chklist_cupd", {
            "params": build_params(self.request.layers, "508"), "mode": "regular", "nact": "1", "chklist": CHECKLIST,
        }))
        self.assertEqual(names[expanded - 1:expanded + 2], ["VOF", "chklist_cupd", "VON"])
        self.assertEqual(names.count("chklist_run"), 1)
        self.assertEqual(names.count("chklist_report_cat"), 1)
        self.assertLess(expanded, names.index("chklist_res_close"))
        self.assertLess(names.index("chklist_res_close"), names.index("chklist_close"))
        self.assertEqual(self.genesis.deleted, ["GTL+++"])
        self.assertEqual(self.genesis.units, "inch")
        self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_run_logs_von_failure_after_expanded_spacing_update(self):
        self.genesis.layer_features = {"GTL": "#L 0 0 1 1 r98.43 P", "GBL": "", "L2": ""}
        self._clear_spacing_and_width_counts()
        with self.assertLogs(lc.logger, level="WARNING") as logs:
            with patch.object(self.genesis, "von", side_effect=OSError(22, "模拟管道写入失败")) as von:
                result = self.service.run(self.request)

        von.assert_called_once_with()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.spacing_threshold_mm, "0.508")
        self.assertIn("恢复 Genesis VON 失败", logs.output[0])

    def test_run_skips_all_zero_categories_after_retest(self):
        self.genesis.layer_features = {"GTL": "#L 0 0 1 1 r98.43 P", "GBL": "", "L2": ""}
        self._clear_spacing_and_width_counts()
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.min_spacing, result.min_width), ("", ""), "孤立线不统计")
        self.assertEqual(result.spacing_threshold_mm, "0.508")
        self.assertEqual(result.empty_layers, ("GBL",))
        self.assertEqual(self._names().count("chklist_run"), 2)
        self.assertTrue({"chklist_res_sel_category", "chklist_res_snapshot"}.isdisjoint(self._names()))
        self.assertEqual(dict(self.genesis.commands)["chklist_res_close"]["mode"], "close")

    def test_run_width_only_on_selected_layers(self):
        self.genesis.layer_features = {n: f"#P 0 0 r10 P 0\n#L 0 0 1 0 {sym} P 0"
                                       for n, sym in [("GTL", "r2.754"), ("GBL", "r4"), ("L2", "r2.36")]}
        for names, width, layer in [(("GTL", "GBL"), "0.070", "GTL"),
                                    (("GTL", "GBL", "L2"), "0.060", "L2")]:
            result = self.service.run(LineCheckRequest("JobX", "edit", names))
            self.assertEqual((result.min_width, result.width_place.layer), (width, layer))

    def test_no_fallback_to_disk_dcode_or_conductor_width(self):
        with patch.object(lc, "layer_features_path", return_value=self._features_file(_FEATURES_SAMPLE)):
            result = self.service.run(self.request)
        self.assertEqual(result.min_width, "")
        self.assertIn("检查不完整", result.states)
        self.assertNotIn("Conductor width", result.message)
