"""Line viewer cases."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
import xytd_cam.modules.line_check.service as lc
from xytd_cam.modules.line_check.service import CHECKLIST, LineCheckService
from xytd_cam.contracts import LayerMeta, LineCheckLocateRequest, LineCheckPlace, LineCheckRequest

if __package__:
    from .line_check_fake import _SIGNAL
else:
    from line_check_fake import _SIGNAL


class _LineViewerCases:
    def _filtered_viewer(self, rows, *, first=1, next_status="0", all_rows=None, key="p2p"):
        """模拟结果窗口的 Index 有偏移，筛选后仍由箭头逐条移动。"""
        original = self.genesis.reply
        red = [row for row in rows if " R " in row]
        screen = dict(lc.SPACING_CATEGORY_KEYS)[key]
        self.genesis.categories[key] = (screen, len(red), "1")
        visible = rows
        cursor = 0

        def reply(command, params):
            nonlocal visible, cursor
            status = original(command, params)
            if command == "chklist_report_cat":
                path = Path(params["out_file"])
                prefix = f"'{screen}' {len(red)} "
                path.write_text(path.read_text().replace(prefix + "0", prefix + str(len(rows)-len(red))))
            elif command == "chklist_res_set_severity":
                visible = red if params["severity"] == "3" else (all_rows or rows)
            elif command == "chklist_res_sel_category":
                cursor = 0
            elif command == "chklist_res_goto_measure":
                cursor = min(len(visible)-1, max(0, int(params["ind"])-first))
            elif command == "chklist_next_meas":
                self.assertEqual(params, {})
                if next_status != "0":
                    return next_status, ""
                cursor = (cursor + 1) % len(visible)
            elif command == "chklist_res_snapshot":
                self.assertEqual(self.genesis.units, "mm")
                stem = Path(params["dir_path"])
                (stem / (stem.name + ".txt")).write_text(
                    f"{CHECKLIST} 1 {CHECKLIST} {key} {visible[cursor]}", encoding="utf-8")
            return status

        return patch.object(self.genesis, "reply", side_effect=reply)

    def test_locate_verifies_offset_and_replays_if_catalog_does_not_predict_index(self):
        self.genesis.categories["p2p"] = ("Pad to pad", 1, "25.4")
        rows = [f"gtl 2.67208 {y} 10.16 R 200" for y in range(1, 130)]
        place = LineCheckPlace("Pad to circuit", "gtl", "2.67208", "128", 128,
                               job="JobX", step="edit", size_mm="0.01016")
        for first, gotos, steps in ((2, ["128", "129"], 0), (8, ["128", "129", "1"], 127)):
            with self.subTest(first=first), self._filtered_viewer(rows, first=first, key="p2c"):
                self.genesis.commands.clear()
                result = self.service.locate(LineCheckLocateRequest("spacing", place, 128))
                self.assertIn("原生箭标", result.message)
                self.assertEqual([p["ind"] for cmd, p in self.genesis.commands
                                  if cmd == "chklist_res_goto_measure"], gotos)
                self.assertEqual(self._names().count("chklist_next_meas"), steps)
                self.assertEqual(self._names().count("chklist_res_snapshot"), len(gotos) + steps)
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_locate_invalid_offset_snapshot_clears_arrow_and_uses_local_selection(self):
        self.genesis.categories["p2p"] = ("Pad to pad", 1, "25.4")
        place = LineCheckPlace("Pad to circuit", "gtl", "2.67208", "4.572", 2,
                               job="JobX", step="edit", size_mm="0.01016")
        rows = ["gtl 2.67208 67.564 10.16 R 200", "gtl 2.67208 4.572 10.16mil R 200"]
        with self._filtered_viewer(rows, first=2, key="p2c"):
            result = self.service.locate(LineCheckLocateRequest("spacing", place, 2))
        self.assertIn("局部高亮", result.message)
        self.assertEqual(self._names().count("chklist_res_snapshot"), 2)
        self.assertNotIn("chklist_next_meas", self._names())
        self.assertLess(self._names().index("chklist_res_close"), self._names().index("filter_area_end"))
        self.assertEqual(self.genesis.units, "inch")
        self.assertFalse(list(self.report_dir.iterdir()))

    def test_real_metric_round_pad_rows_match_submicron_gap_and_restore_units(self):
        self._prepare_gtl_without_profile()
        # E105 的 r10 圆焊盘，中心距按英寸回读。同一处快照在 inch 下为 0.02 mil。
        self.genesis.layer_features["GTL"] = "\n".join(
            f"#P {x} {y} r10 P 0 0 N" for y, right in
            (("0.1", "0.11002"), ("0.2", "0.1104"), ("0.3", "0.1112"), ("0.4", "0.119"))
            for x in ("0.1", right))
        rows = ["gtl 2.6672525 2.54 0.51 R 200", "gtl 2.67208 5.08 10.16 R 200",
                "gtl 2.68224 7.62 30.5 R 200", "gtl 2.7813 10.16 228.6 Y 250"]
        for units in ("inch", "mm"):
            with self.subTest(units=units), self._filtered_viewer(rows):
                self.genesis.units = units
                result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",), spacing_limit_mm=0.040))
                self.assertEqual(result.states, ("制程异常",), result.message)
                self.assertEqual([(f.kind, f.place.index, f.place.size_mm) for f in result.findings],
                                 [("limit", 1, "0.000508000"), ("limit", 2, "0.010160000"),
                                  ("limit", 3, "0.030480000"), ("spacing", 4, "0.228600000")])
                self.assertEqual(self.genesis.units, units)
                self.assertEqual((result.min_spacing, result.min_spacing_count), ("0.000508000", 1))
                located = self.service.locate(LineCheckLocateRequest("spacing", result.findings[0].place, spacing_limit_mm=result.spacing_limit_mm))
                self.assertIn("原生箭标", located.message)
                self.assertEqual(self.genesis.units, units)
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_filtered_indices_preserve_consecutive_limits_and_locate_out_of_order(self):
        self._prepare_gtl_without_profile()
        gaps = (0.508, 10.16, 30.48, 50.8, 76.2)
        self.genesis.layer_features["GTL"] = "\n".join(
            f"#P {x / 25.4:.15f} {y / 25.4:.15f} s10 P 0"
            for y, gap in enumerate(gaps, 1)
            for x in (3 - .127 - gap / 2000, 3 + .127 + gap / 2000))
        rows = [f"gtl 3 {y} {gap:.2f} R 200" for y, gap in enumerate(gaps, 1)]
        with self._filtered_viewer(rows, first=27):
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",), spacing_limit_mm=0.040))
            self.assertEqual(result.states, ("制程异常",), result.message)
            verified = [f for f in result.findings if f.place.index]
            self.assertEqual([(f.kind, f.place.index, f.place.size_mm) for f in verified],
                             [("limit", 1, "0.000508000"), ("limit", 2, "0.010160000"),
                              ("limit", 3, "0.030480000"), ("spacing", 4, "0.050800000")])
            self.assertEqual((result.min_spacing, result.min_spacing_count), ("0.000508000", 1))
            self.assertEqual(result.spacing_place, verified[0].place)
            for i in (3, 2, 4, 1, 2):
                p = verified[i-1].place
                located = self.service.locate(LineCheckLocateRequest("spacing", p, spacing_limit_mm=result.spacing_limit_mm))
                self.assertIn("原生箭标", located.message)
                self.assertEqual(self.genesis.units, "inch")
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_switch_to_all_does_not_skip_yellow_before_red(self):
        self._prepare_gtl_without_profile()
        self.genesis.layers.append(LayerMeta("GBL", "board", _SIGNAL, "bottom"))
        self.genesis.do_info = lambda query, **kw: (
            {"gPROF_LENGTH": "0"} if query.endswith("PROF_LENGTH") else
            {"gROWname": ["GTL", "GBL"], "gROWpolarity": ["positive", "positive"]})
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0", "GBL": "#P 2 2 r8 P 0"}
        rows = ["gtl 3 5 225 Y 250", "gbl 3 1 20 R 200", "gbl 3 2 30 R 200"]
        with self._filtered_viewer(rows):
            result = self.service.run(lc.replace(self.request, spacing_limit_mm=0.040))
            self.assertEqual(result.states, ("待复核",), result.message)
            self.assertEqual([(f.place.index, f.place.layer, f.place.y) for f in result.findings],
                             [(1, "GBL", "1.0000000"), (2, "GBL", "2.0000000"), (3, "GTL", "5.0000000")])
            located = self.service.locate(LineCheckLocateRequest("spacing", result.findings[2].place, spacing_limit_mm=result.spacing_limit_mm))
            self.assertIn("原生箭标", located.message)
        self.assertFalse(list(self.report_dir.iterdir()))

    def test_failed_advance_or_true_duplicate_never_skips_to_later_measurement(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features["GTL"] = "#P 0 0 r8 P 0"
        rows = ["gtl 3 1 20 R 200", "gtl 3 1 20 R 200", "gtl 3 2 50 R 200"]
        for status, reason in (("8002", "8002"), ("0", "与第 1 处")):
            with self.subTest(status=status), self._filtered_viewer(rows, first=27, next_status=status):
                result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",), spacing_limit_mm=0.040))
                self.assertIn("检查不完整", result.states)
                self.assertIn(reason, result.message)
                self.assertEqual([f.place.index for f in result.findings], [1])
                self.assertEqual(self.genesis.units, "inch")
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_consecutive_limit_prefix_still_stops_at_128(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features["GTL"] = "#P 0 0 r8 P 0"
        rows = [f"gtl 3 {y} 20 R 200" for y in range(1, 130)]
        with self._filtered_viewer(rows, first=27):
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",), spacing_limit_mm=0.040))
        self.assertIn("检查不完整", result.states)
        self.assertIn("128", result.message)
        self.assertEqual([f.place.index for f in result.findings], list(range(1, 129)))
        self.assertFalse(list(self.report_dir.iterdir()))

    def test_changed_red_result_cannot_replace_first_yellow_after_switch(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features["GTL"] = "#P 0 0 r8 P 0"
        rows = ["gtl 3 1 20 R 200", "gtl 3 3 225 Y 250"]
        with self._filtered_viewer(rows, all_rows=["gtl 3 2 30 R 200", rows[1]]):
            result = self.service.run(LineCheckRequest("JobX", "edit", ("GTL",), spacing_limit_mm=0.040))
        self.assertIn("检查不完整", result.states)
        self.assertIn("切换档位后红档测量与已读记录不符", result.message)
        self.assertEqual([f.place.index for f in result.findings], [1])
        self.assertFalse(list(self.report_dir.iterdir()))

    def test_run_discards_snapshot_from_stale_category(self):
        """快照里的分类与目标不符时丢弃（空分类会残留上一次选择）。"""
        self.genesis.snapshot_override = "c2c"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([i.category for i in result.findings], ["c2c"])
        self.assertEqual(result.min_spacing, "")
        self.assertIn("检查不完整", result.states)
        self.assertIn("分类不符，期望 p2c，实际 c2c", result.message)

    def test_snapshot_diagnostics_distinguish_field_and_index_without_raw_data(self):
        self._prepare_gtl_without_profile()
        self.genesis.layer_features = {"GTL": "#P 0 0 r8 P 0"}
        self.genesis.categories["p2c"] = ("Pad to circuit", 2, "1")
        original = self.genesis.reply
        def snapshot(command, params):
            status = original(command, params)
            if command == "chklist_res_snapshot":
                stem = Path(params["dir_path"])
                (stem / (stem.name + ".txt")).write_text("private 1 b " + row, encoding="utf-8")
            return status

        for row, index, reason in (
                ("p2p gtl 1 2 236.38 Y 250", 1, "分类不符，期望 p2c，实际 p2p"),
                ("p2c gtl 1 2 236.38 Y 250", 1, "严重度不符"),
                ("p2c gbl 1 2 236.38", 1, "图层不在勾选范围"),
                ("p2c gtl x 2 236.38", 1, "坐标格式无效"),
                ("p2c gtl nan 2 236.38", 1, "坐标非有限值"),
                ("p2c gtl 1 2", 1, "字段不足"),
                ("p2c gtl 1 2 -2", 1, "尺寸非有限值或为负数"),
                ("p2c gtl 1 2 .23638 mm", 1, "尺寸单位未确认"),
                ("p2c gtl 1 2 236.38micron", 1, "尺寸格式或单位未确认"),
                ("p2c gtl 1 2 1", 2, "与第 1 处的图层、位置和尺寸重复")):
            with self.subTest(row=row), patch.object(self.genesis, "reply", side_effect=snapshot), \
                    self.assertLogs(lc.logger, "INFO") as logs:
                result = self.service.run(LineCheckRequest("JobX", "orig", ("GTL",), spacing_limit_mm=0.040))
                self.assertIn("检查不完整", result.states)
                self.assertIn(f"Pad to circuit 第 {index} 处", result.message)
                self.assertIn(reason, result.message)
                self.assertNotIn("private", result.message + str(logs.output))
                self.assertEqual(len(result.findings), index - 1)
                self.assertFalse(list(self.report_dir.iterdir()))

    def test_run_stops_reading_categories_when_select_fails(self):
        original = self.genesis.com

        def boom(command, **params):
            if command == "chklist_res_sel_category" and params.get("category") == "Circuit to circuit":
                self.genesis.commands.append((command, params))
                return "58101", ""
            return original(command, **params)

        self.genesis.com = boom
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertIn("选择失败", result.message)
        selected = [dict(params)["category"] for name, params in self.genesis.commands
                    if name == "chklist_res_sel_category"]
        self.assertEqual(selected, ["Pad to circuit", "Circuit to circuit"])
        self.assertEqual([i.place.size_mm for i in result.findings], ["0.120000000"])

    def test_run_restores_units_and_hides_results_when_spacing_was_found(self):
        self.genesis.units = "inch"
        self.genesis.report_text = "Spacing 6.0\n"
        self.service.run(self.request)
        self.assertEqual(self.genesis.units, "inch")
        names = self._names()
        self.assertIn("chklist_close", names)
        self.assertIn("chklist_res_close", names, "跑完要关掉结果窗口")
        self.assertLess(names.index("chklist_res_close"), names.index("chklist_close"),
                        "先关结果窗口再关检查表")
        commands = dict(self.genesis.commands)
        self.assertEqual(commands["chklist_res_close"], {"chklist": CHECKLIST, "nact": "1", "mode": "hide"})
        self.assertEqual(commands["chklist_close"], {"mode": "hide", "chklist": CHECKLIST})
        self.assertEqual(names.count("units"), 2, "切 mm 与恢复各一次")

    def test_origin_role_and_manual_step(self):
        service = LineCheckService(self.genesis, origin=True)
        self.genesis.steps = ("NET", "PCS")
        self.assertEqual(service.load_context().step, "NET")
        self.assertEqual(self.service.load_context().step, "PCS")
        self.genesis.steps = ("custom", "PCS")
        self.assertEqual(service.load_context().step, "")
        self.assertFalse(service.load_context().ready)
        self.assertEqual(service.load_context("custom").step, "custom")

    def test_ui_request_rejects_new_job_before_check(self):
        request = LineCheckRequest("jobY", "orig", ("GTL",), check_job=True)
        self.assertFalse(self.service.run(request).ok)
        self.assertNotIn("open_step", self._names())

    def test_preserves_unrelated_layers_added_during_analysis(self):
        self.genesis.temp_layers = ("GTL+++", "operator", "L2+++", "xytd_bk_abcdef01")
        self.assertTrue(self.service.run(self.request).ok)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])

    def test_run_cleans_up_temp_layers_created_by_check(self):
        self.genesis.temp_layers = ("GTL+++",)
        self.genesis.report_text = "Spacing 6.0\n"
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])

    def test_unit_failure_before_dfm_cannot_delete_another_source_layer(self):
        added = LayerMeta("GTL+++", "board", "misc")

        def units():
            if added not in self.genesis.layers:
                self.genesis.layers.append(added)
            return "inch"

        with patch.object(self.genesis, "get_units", side_effect=units):
            self.service.run(self.request)
        self.assertNotIn("chklist_run", self._names())
        self.assertEqual(self.genesis.deleted, [])
        self.assertIn(added, self.genesis.layers)
        self.assertNotIn("chklist_close", self._names())
        self.assertNotIn("chklist_res_close", self._names())

    def test_layer_created_during_dfm_setup_is_not_owned(self):
        original = self.genesis.com
        added = LayerMeta("gtl+++", "board", "misc")

        def send(command, **params):
            if command == "chklist_cupd":
                self.genesis.layers.append(added)
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=send):
            result = self.service.run(self.request)
        self.assertEqual(self.genesis.deleted, [])
        self.assertIn(added, self.genesis.layers)
        self.assertNotIn("chklist_run", self._names())
        self.assertIn("gtl+++", result.message)
        self.assertIn("chklist_close", self._names())
        self.assertNotIn("chklist_res_close", self._names())

    def test_layer_added_after_dfm_during_report_is_not_a_dfm_temp(self):
        original = self.genesis.com
        self.genesis.temp_layers = ("GTL+++",)
        added = LayerMeta("GBL+++", "board", "misc")

        def send(command, **params):
            if command == "chklist_report_cat":
                self.genesis.layers.append(added)
            return original(command, **params)

        with patch.object(self.genesis, "com", side_effect=send):
            self.service.run(self.request)
        self.assertEqual(self.genesis.deleted, ["GTL+++"])
        self.assertIn(added, self.genesis.layers)

    def test_unconfirmed_post_dfm_matrix_leaves_new_layers_untouched(self):
        read = self.genesis.list_layers
        self.genesis.temp_layers = ("GTL+++",)

        def fail_after_run(job):
            if self._names()[-1:] == ["chklist_run"]:
                raise OSError("矩阵不可读")
            return read(job)

        with patch.object(self.genesis, "list_layers", side_effect=fail_after_run):
            result = self.service.run(self.request)
        self.assertIn("无法核实 DFM 新增临时层", result.message)
        self.assertEqual(self.genesis.deleted, [])
