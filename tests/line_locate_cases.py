"""Line locate cases."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
import xytd_cam.modules.line_check.service as lc
from xytd_cam.modules.line_check.service import CHECKLIST
from xytd_cam.contracts import LineCheckLocateRequest, LineCheckPlace


class _LineLocateCases:
    def test_annular_marker_ignores_spacing_threshold_and_confirms_location(self):
        self.genesis.categories["pth_ar"] = ("PTH (Comp) Annular ring", 4, "40")
        place = lc.replace(self.place, category="PTH (Comp) Annular ring", size_mm="0.040")
        request = LineCheckLocateRequest("annular", place)
        result = self._locate_with_snapshot(request, "pth_ar GTL 7.54980002 16.33889996 39.999")
        self.assertTrue(result.ok, result.message)
        self.assertIn("DFM 原生箭标高亮最小孔环尺寸", result.message)
        self.assertNotIn("filter_area_end", dict(self.genesis.commands))
        for row in ("pth_ar gbl 7.5498 16.3389 40", "pth_ar gtl 7.5498 16.3389 50",
                    "pth_ar gtl 7.5499 16.3389 40", "p2p gtl 7.5498 16.3389 40"):
            with self.subTest(row=row):
                self.genesis.commands.clear()
                fallback = self._locate_with_snapshot(request, row)
                self.assertIn("选中最小孔环尺寸附近图元作局部高亮", fallback.message)
                self.assertNotIn("最小线距", fallback.message)
                self.assertIn("filter_area_end", dict(self.genesis.commands))
                self.assertFalse(list(self.report_dir.iterdir()))
        self.genesis.result_show_status = "7"
        self.genesis.selection_count = "0"
        self.assertIn("定位到最小孔环尺寸位置", self.service.locate(request).message)

    def _locate_with_snapshot(self, request, row):
        original = self.genesis.reply

        def reply(command, params):
            if command != "chklist_res_snapshot":
                return original(command, params)
            if row is not None:
                stem = Path(params["dir_path"])
                stem.mkdir()
                (stem / f"{stem.name}.txt").write_text(f"{CHECKLIST} 1 {CHECKLIST} {row} R 200", encoding="utf-8")
            return "0", ""

        with patch.object(self.genesis, "reply", side_effect=reply):
            return self.service.locate(request)

    def test_locate_spacing_uses_native_marker_then_zooms_and_restores_units(self):
        with patch.object(self.genesis, "get_active_context") as active_context:
            result = self._locate_with_snapshot(LineCheckLocateRequest("spacing", self.place, index=0),
                                                "c2c GTL 7.54980002 16.33889996 64.01")
        active_context.assert_not_called()
        self.assertTrue(result.ok, result.message)
        names = [name for name, _ in self.genesis.commands]
        self.assertEqual(names, ["open_step", "get_units", "units", "get_units", "affected_layer", "clear_layers",
                                 "display_layer", "work_layer", "VOF", "clear_highlight", "sel_clear_feat", "VON",
                                 "VOF", "chklist_res_show", "chklist_report_cat", "chklist_res_set_severity",
                                 "chklist_res_sel_category", "chklist_res_goto_measure",
                                 "chklist_res_snapshot", "VON", "zoom_area", "units", "get_units"])
        commands = dict(self.genesis.commands)
        self.assertEqual(commands["open_step"], {"job": "JobX", "step": "EDIT"})
        self.assertEqual(commands["display_layer"], {"name": "gtl", "display": "yes", "number": "1"})
        self.assertEqual(commands["work_layer"], {"name": "gtl"})
        self.assertEqual(commands["chklist_res_set_severity"],
                         {"chklist": CHECKLIST, "nact": "1", "severity": "3"})
        self.assertEqual(commands["chklist_res_sel_category"]["category"], "Circuit to circuit")
        self.assertEqual(commands["chklist_res_goto_measure"]["ind"], "4")
        self.assertEqual(commands["chklist_res_snapshot"]["mode"], "txt")
        self.assertEqual(list(self.report_dir.iterdir()), [])
        self.assertEqual(commands["zoom_area"], {"x1": "6.0498", "y1": "14.8389",
                                                "x2": "9.0498", "y2": "17.8389"})
        self.assertEqual(self.genesis.units, "inch", "定位结束恢复原单位")
        self.assertIn("EDIT / gtl 用 DFM 原生箭标高亮最小线距", result.message)
        self.assertIn("3.0 × 3.0 mm", result.message)

    def test_locate_spacing_keeps_native_index_when_request_defaults_to_one(self):
        place = lc.replace(self.place, category="c2c")
        result = self._locate_with_snapshot(LineCheckLocateRequest("spacing", place),
                                            "c2c gtl 7.5498 16.3389 64")
        self.assertTrue(result.ok, result.message)
        self.assertIn("DFM 原生箭标", result.message)
        commands = dict(self.genesis.commands)
        self.assertEqual(commands["chklist_res_sel_category"]["category"], "Circuit to circuit")
        self.assertEqual(commands["chklist_res_goto_measure"]["ind"], "4")

    def test_locate_spacing_hides_unverified_marker_before_local_selection(self):
        for row in ("p2p gtl 7.5498 16.3389 64", "c2c gbl 7.5498 16.3389 64",
                    "c2c gtl 7.549871 16.3389 64", "c2c gtl 7.5498 16.3389001 64",
                    "c2c gtl 7.5498 16.3389 64.061", "c2c gtl 7.5498 16.3389 64mm", None):
            with self.subTest(row=row):
                self.genesis.commands.clear()
                result = self._locate_with_snapshot(LineCheckLocateRequest("spacing", self.place, 4), row)
                self.assertTrue(result.ok, result.message)
                self.assertIn("局部高亮", result.message)
                self.assertNotIn("原生箭标", result.message)
                names = [name for name, _ in self.genesis.commands]
                hide = names.index("chklist_res_close")
                self.assertEqual(self.genesis.commands[hide][1]["mode"], "hide")
                self.assertLess(names.index("chklist_res_snapshot"), hide)
                selected = names.index("filter_area_end")
                self.assertLess(names.index("clear_highlight", hide), selected)
                work = names.index("work_layer", hide)
                self.assertEqual(self.genesis.commands[work][1], {"name": self.place.layer})
                self.assertLess(work, selected)
                self.assertLess(selected, names.index("zoom_area"))
                self.assertEqual(self.genesis.units, "inch")
                self.assertEqual(list(self.report_dir.iterdir()), [])

    def test_locate_without_limit_accepts_size_within_tolerance(self):
        place = lc.replace(self.place, size_mm="0.040")
        result = self._locate_with_snapshot(LineCheckLocateRequest("spacing", place, 4),
                                            "c2c gtl 7.5498 16.3389 39.999")
        self.assertTrue(result.ok, result.message)
        self.assertIn("原生箭标", result.message)

    def test_locate_spacing_rejects_marker_across_process_limit_even_within_size_tolerance(self):
        place = lc.replace(self.place, size_mm="0.040")
        result = self._locate_with_snapshot(LineCheckLocateRequest("spacing", place, 4, spacing_limit_mm=.040),
                                            "c2c gtl 7.5498 16.3389 39.999")
        self.assertTrue(result.ok, result.message)
        self.assertIn("局部高亮", result.message)

    def test_locate_spacing_never_guesses_missing_size_or_conflicting_index(self):
        for request in (LineCheckLocateRequest("spacing", lc.replace(self.place, size_mm="")),
                        LineCheckLocateRequest("spacing", lc.replace(self.place, index=0)),
                        LineCheckLocateRequest("spacing", self.place, index=3)):
            with self.subTest(request=request):
                self.genesis.commands.clear()
                result = self.service.locate(request)
                self.assertTrue(result.ok, result.message)
                self.assertIn("局部高亮", result.message)
                self.assertNotIn("chklist_res_show", dict(self.genesis.commands))

    def test_locate_spacing_cleans_only_its_own_partial_snapshot_on_error(self):
        other = self.report_dir / "xytd_snap_other_locate"
        other.mkdir()
        original = self.genesis.reply

        def fail(command, params):
            answer = original(command, params)
            if command == "chklist_res_snapshot":
                raise OSError("快照导出中断")
            return answer

        with patch.object(self.genesis, "reply", side_effect=fail):
            result = self.service.locate(LineCheckLocateRequest("spacing", self.place, 4))
        self.assertTrue(result.ok, result.message)
        self.assertIn("局部高亮", result.message)
        self.assertIn("chklist_res_snapshot", dict(self.genesis.commands))
        self.assertEqual(list(self.report_dir.iterdir()), [other])
        self.assertEqual(self.genesis.units, "inch")

    def test_locate_spacing_does_not_read_stale_measurement_when_select_or_goto_fails(self):
        original = self.genesis.reply
        for failed in ("chklist_report_cat", "chklist_res_set_severity", "chklist_res_sel_category",
                       "chklist_res_goto_measure"):
            with self.subTest(failed=failed):
                self.genesis.commands.clear()

                def fail(command, params):
                    return ("8002", "") if command == failed else original(command, params)

                with patch.object(self.genesis, "reply", side_effect=fail):
                    result = self.service.locate(LineCheckLocateRequest("spacing", self.place, 4))
                self.assertTrue(result.ok, result.message)
                self.assertIn("局部高亮", result.message)
                commands = dict(self.genesis.commands)
                self.assertIn(failed, commands)
                self.assertNotIn("chklist_res_snapshot", commands)
                self.assertEqual(commands["chklist_res_close"]["mode"], "hide")

    def test_locate_spacing_falls_back_to_rectangle_when_result_is_gone(self):
        self.genesis.result_show_status = "58001"
        place = LineCheckPlace("Circuit to circuit", "gtl", "10", "20", size_mm="0.200")
        result = self.service.locate(LineCheckLocateRequest("spacing", place, job="JobY", step="pnl"))
        self.assertTrue(result.ok, result.message)
        expected = [
            ("VOF", {}),
            ("chklist_res_show", {"chklist": CHECKLIST, "nact": "1", "x": 0, "y": 0, "w": 0, "h": 0}),
            ("affected_layer", {"mode": "single", "name": "gtl", "affected": "yes"}),
            ("filter_reset", {"filter_name": "popup"}),
            ("filter_area_strt", {}),
            ("filter_area_xy", {"x": "9.5000", "y": "19.5000"}),
            ("filter_area_xy", {"x": "10.5000", "y": "20.5000"}),
            ("filter_area_end", {"layer": "", "filter_name": "popup", "operation": "select",
                                 "area_type": "rectangle", "inside_area": "yes", "intersect_area": "yes"}),
            ("get_select_count", {}),
            ("affected_layer", {"mode": "all", "affected": "no"}),
            ("VON", {}),
            ("zoom_area", {"x1": "6.0000", "y1": "16.0000", "x2": "14.0000", "y2": "24.0000"}),
            ("units", {"type": "inch"}), ("get_units", {}),
        ]
        self.assertEqual(self.genesis.commands[0], ("open_step", {"job": "JobY", "step": "pnl"}))
        self.assertEqual(self.genesis.commands[-len(expected):], expected)
        self.assertIn("pnl / gtl 选中最小线距附近图元作局部高亮", result.message)
        self.assertIn("8.0 × 8.0 mm", result.message)

    def test_local_selection_never_reports_highlight_without_selected_features(self):
        place = lc.replace(self.place, index=0)
        for count in ("0", "", "invalid"):
            with self.subTest(count=count):
                self.genesis.commands.clear()
                self.genesis.selection_count = count
                result = self.service.locate(LineCheckLocateRequest("spacing", place))
                self.assertTrue(result.ok, result.message)
                self.assertIn("定位到最小线距位置", result.message)
                self.assertNotIn("局部高亮", result.message)
                commands = dict(self.genesis.commands)
                self.assertEqual(commands["filter_area_end"]["inside_area"], "yes")
                self.assertEqual(commands["filter_area_end"]["intersect_area"], "yes")
                self.assertIn("zoom_area", commands)
                self.assertEqual(self.genesis.units, "inch")

    def test_locate_width_highlights_dcode_and_zooms_for_thin_and_wide_lines(self):
        for size, length, symbol, half_span, tolerance, view in (
            ("0.070", "1", "r2.754", 1.5, "0.0500", "3.0"),
            ("2.530", "10", "r99.611", 10.12, "1.5180", "20.2"),
        ):
            with self.subTest(size=size):
                self.genesis.commands.clear()
                place = LineCheckPlace(symbol, "gbl", "10", "20", job="Original", step="orig",
                                       size_mm=size, span_mm=length)
                request = LineCheckLocateRequest("width", place, job="JobX", step="edit")
                result = self.service.locate(request)
                self.assertTrue(result.ok, result.message)
                names = [name for name, _ in self.genesis.commands]
                self.assertEqual(names, ["open_step", "get_units", "units", "get_units", "affected_layer", "clear_layers",
                                         "display_layer", "work_layer", "VOF", "clear_highlight", "sel_clear_feat",
                                         "VON", "affected_layer", "VOF", "filter_reset", "filter_set",
                                         "filter_highlight", "filter_reset", "sel_single_feat", "VON",
                                         "affected_layer", "zoom_area", "units", "get_units"])
                commands = dict(self.genesis.commands)
                self.assertEqual(commands["open_step"], {"job": "JobX", "step": "edit"})
                self.assertEqual(commands["display_layer"], {"name": "gbl", "display": "yes", "number": "1"})
                self.assertEqual(commands["filter_set"], {"filter_name": "popup", "update_popup": "no",
                                                          "active": "yes", "feat_types": "line",
                                                          "include_syms": symbol})
                self.assertEqual(commands["filter_highlight"], {"layer": "gbl", "filter_name": "popup"})
                self.assertEqual(commands["sel_single_feat"], {"operation": "select", "x": "10.0000",
                                                               "y": "20.0000", "tol": tolerance, "cyclic": "no"})
                self.assertEqual(commands["affected_layer"], {"mode": "all", "affected": "no"})
                self.assertEqual(commands["zoom_area"], {"x1": f"{10 - half_span:.4f}", "y1": f"{20 - half_span:.4f}",
                                                        "x2": f"{10 + half_span:.4f}", "y2": f"{20 + half_span:.4f}"})
                self.assertIn(f"edit / gbl 高亮最小线宽（{symbol}）", result.message)
                self.assertIn(f"{view} × {view} mm", result.message)

    def test_locate_legacy_width_uses_active_context_and_minimum_view(self):
        place = LineCheckPlace("Conductor width", "gbl", "10", "20")
        result = self.service.locate(LineCheckLocateRequest("width", place))
        self.assertTrue(result.ok, result.message)
        commands = dict(self.genesis.commands)
        self.assertEqual(commands["open_step"], {"job": "JobX", "step": "edit"})
        self.assertNotIn("filter_highlight", commands)
        self.assertIn("选中最小线宽图元", result.message)
        self.assertIn("3.0 × 3.0 mm", result.message)

    def test_locate_width_resets_affected_layers_and_zooms_when_selection_misses(self):
        original = self.genesis.com

        def miss_selection(command, **params):
            response = original(command, **params)
            return ("58001", "") if command == "sel_single_feat" else response

        place = LineCheckPlace("Conductor width", "gbl", "10", "20", size_mm="0.070")
        with patch.object(self.genesis, "com", side_effect=miss_selection):
            result = self.service.locate(LineCheckLocateRequest("width", place))
        self.assertTrue(result.ok, result.message)
        self.assertIn("定位到最小线宽位置", result.message)
        self.assertEqual(self.genesis.commands[-6:], [
            ("sel_single_feat", {"operation": "select", "x": "10.0000", "y": "20.0000",
                                 "tol": "0.0500", "cyclic": "no"}),
            ("VON", {}),
            ("affected_layer", {"mode": "all", "affected": "no"}),
            ("zoom_area", {"x1": "8.5000", "y1": "18.5000", "x2": "11.5000", "y2": "21.5000"}),
            ("units", {"type": "inch"}), ("get_units", {}),
        ])

    def test_view_scales_with_feature_span_and_caps_at_maximum(self):
        self.assertEqual(lc.width_locate_half_span(0.070, 10.0), 8.0)
        self.assertEqual(lc.width_locate_half_span(2.530, 100.0), 15.0)
        self.assertEqual(lc.spacing_locate_half_span(0.508), 8.0)

    def test_locate_rejects_invalid_and_nonfinite_coordinates(self):
        for x in ("bad", "nan", "inf"):
            with self.subTest(x=x):
                place = LineCheckPlace("r2.754", "gbl", x, "20")
                result = self.service.locate(LineCheckLocateRequest("width", place))
                self.assertFalse(result.ok)
                self.assertIn("坐标无效", result.message)
        self.assertEqual(self.genesis.commands, [])

    def test_locate_without_place_does_not_touch_genesis(self):
        result = self.service.locate(LineCheckLocateRequest("spacing"))
        self.assertFalse(result.ok)
        self.assertIn("没有可用", result.message)
        self.assertNotIn("zoom_area", [name for name, _ in self.genesis.commands])

    def test_locate_rejects_unknown_kind(self):
        result = self.service.locate(LineCheckLocateRequest("other", self.place))
        self.assertFalse(result.ok)
        self.assertNotIn("zoom_area", [name for name, _ in self.genesis.commands])

    def test_locate_reports_genesis_failure_instead_of_raising(self):
        original = self.genesis.com

        def boom(command, **params):
            if command == "zoom_area":
                self.genesis.commands.append((command, params))
                return "58001", ""
            return original(command, **params)

        self.genesis.com = boom
        result = self.service.locate(LineCheckLocateRequest("width", self.place))
        self.assertFalse(result.ok)
        self.assertIn("定位失败", result.message)

    def test_close_results_rebinds_step_and_clears_markers_under_vof(self):
        self.assertIsNone(self.service.close_results("JobX", "EDIT"))
        self.assertEqual(self.genesis.commands, [
            ("open_step", {"job": "JobX", "step": "EDIT"}),
            ("VOF", {}),
            ("chklist_res_close", {"chklist": CHECKLIST, "nact": "1", "mode": "close"}),
            ("chklist_close", {"mode": "hide", "chklist": CHECKLIST}),
            ("clear_highlight", {}),
            ("sel_clear_feat", {}),
            ("VON", {}),
        ])

    def test_close_results_must_not_reopen_a_job_or_step_that_is_no_longer_active(self):
        for job, step in (("JobY", "edit"), ("JobX", "pnl")):
            with self.subTest(job=job, step=step), patch.object(
                self.genesis, "get_active_context", return_value=(job, step)
            ) as read:
                self.service.close_results("JobX", "edit")
                self.assertEqual(self.genesis.commands, [])
                read.assert_called_once_with(live=True)

    def test_close_results_after_switch_while_binding_does_not_clear_new_page(self):
        with patch.object(self.genesis, "get_active_context", side_effect=[("JobX", "edit"), ("JobX", "pnl")]):
            self.service.close_results("JobX", "edit")
        self.assertEqual(self.genesis.commands, [("open_step", {"job": "JobX", "step": "edit"})])

    def test_close_results_without_location_does_not_clear_markers(self):
        self.service.close_results("JobX", "edit", clear_markers=False)
        names = [name for name, _ in self.genesis.commands]
        self.assertIn("chklist_res_close", names)
        self.assertNotIn("clear_highlight", names)
        self.assertNotIn("sel_clear_feat", names)

    def test_close_results_switch_during_unload_preserves_new_page_selection(self):
        with patch.object(self.genesis, "get_active_context", side_effect=[
            ("JobX", "edit"), ("JobX", "edit"), ("JobX", "set")
        ]):
            self.service.close_results("JobX", "edit")
        names = [name for name, _ in self.genesis.commands]
        self.assertEqual(names, ["open_step", "VOF", "chklist_res_close", "chklist_close", "VON"])
