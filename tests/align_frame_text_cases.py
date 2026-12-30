"""Align frame text cases."""

from dataclasses import replace
from unittest.mock import call

if __package__:
    from .align_frame_fixture import limits, sr_info
else:
    from align_frame_fixture import limits, sr_info


class _AlignFrameTextCases:
    def test_counts_nested_pcs_and_caches_repeated_children(self):
        self.assertEqual(self.service.load_context().detected_pcs, 10)
        self.sr["pnl"] = sr_info(("set", 1, 2), ("set", 1, 3), ("edit", 0, -1))
        self.calls.info.reset_mock()
        self.assertEqual(self.service.load_context().detected_pcs, 26)
        self.assertEqual(self.calls.info.call_args_list.count(call("-t step -e board/set -d SR", units="mm")), 1)
        self.assertEqual(self.calls.info.call_args_list.count(call("-t step -e board/edit -d SR", units="mm")), 1)

    def test_counts_direct_scalar_sr_and_empty_root(self):
        self.sr = {"pnl": {"gSRstep": "edit", "gSRnx": "3", "gSRny": "4"}}
        self.assertEqual(self.service.load_context().detected_pcs, 12)
        self.sr = {}
        self.assertEqual(self.service.load_context().detected_pcs, 0)
        self.assert_no_editor_changes()

    def test_cycles_and_invalid_sr_return_zero_and_leave_alignment_ready(self):
        cases = (
            {"pnl": sr_info(("set", 1, 2)), "set": sr_info(("PNL", 1, 1))},
            {"pnl": {"gSRstep": "edit", "gSRnx": "not a number", "gSRny": "2"}},
            {"pnl": {"gSRstep": "edit", "gSRnx": "2"}},
        )
        for sr in cases:
            with self.subTest(sr=sr), self.assertLogs("xytd_cam.modules.align_frame", "WARNING"):
                self.sr = sr
                context = self.service.load_context()
                self.assertEqual((context.ready, context.detected_pcs), (True, 0))
        self.assert_no_editor_changes()

    def test_failed_sr_or_board_text_scan_degrades_without_blocking_main_alignment(self):
        original = self.calls.info.side_effect

        def fail_sr(args, *, units):
            if args.endswith(" -d SR"):
                raise RuntimeError("SR 查询失败")
            return original(args, units=units)

        self.calls.info.side_effect = fail_sr
        self.scans_to_fail.add(("gto", False))
        with self.assertLogs("xytd_cam.modules.align_frame", "WARNING") as log:
            context = self.service.load_context()
            result = self.service.run(replace(self.request, update_spec_text=False, break_top_text=False))
        self.assertTrue(context.ready)
        self.assertEqual(context.detected_pcs, 0)
        self.assertNotIn("gto", context.spec_text_layers)
        self.assertTrue(any("无法读取 board/pnl/gto" in message for message in log.output))
        self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (True, 295, 2), result.message)
        self.assert_cleanup()

    def test_context_scans_each_eligible_layer_once_and_reports_only_matching_layers(self):
        self.lines_to_append["ct"] = "\n#T 15 345 simple P 0 2 5 .4 '240*350*8PCS/PNL' 1"
        self.lines_to_append["f01"] = self.lines_to_append["ct"]
        self.lines_to_append["notes"] = self.lines_to_append["ct"]
        context = self.service.load_context()
        self.assertEqual(context.spec_text_layers, (*self.spec_layers, "ct", "f01", "notes"))
        self.assertEqual(context.break_text_layers, self.break_layers)
        self.assertNotIn("f01", context.break_text_layers)
        self.assertEqual(context.current_spec_sample, self.spec)
        self.assertEqual(context.detected_pcs, 10)
        self.assertEqual(self.calls.features.call_args_list, [
            *(call(f"-t layer -e board/pnl/{layer} -d FEATURES -o feat_index", units="mm")
              for layer in self.layer_names),
            *(call(f"-t layer -e board/pnl/{layer} -d FEATURES", units="mm")
              for layer in self.layer_names),
        ])
        self.assert_no_editor_changes()

    def test_misc_specs_keep_individual_styles_and_unrelated_fk_is_not_broken(self):
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 350)
        self.lines_to_append["notes"] = (
            "\n#T 12 346 custom N 90 Y 2.5 4 .35 '240*350*8PCS/PNL' 1"
            "\n#T 60 346 simple P 180 N 3 5 .5 '240*350*8PCS/PNL FW' 1"
            "\n#T 10 348 simple P 0 2 5 .4 '$$job -FK' 1"
        )
        context = self.service.load_context()
        self.assertEqual(context.board_layer_count, len(self.spec_layers) + len(self.marking_layers))
        self.assertEqual(context.spec_text_layers, (*self.spec_layers, "notes"))
        self.assertEqual(context.break_text_layers, self.break_layers)
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.updated_text_layers, context.spec_text_layers)
        self.assertEqual(result.broken_text_layers, self.break_layers)
        self.assertEqual([item for item in self.write_layers if item[1] == "notes"],
                         [("sel_change_txt", "notes", ("notes",))] * 2)
        changes = [item for item in self.calls.com.call_args_list if item.args == ("sel_change_txt",)]
        self.assertEqual(changes[-2:], [
            call("sel_change_txt", text="250*350*10PCS/PNL", x_size="2.5", x_space=0, y_size="4",
                 w_factor="0.35", polarity="negative", angle="90", mirror="yes", fontname="custom"),
            call("sel_change_txt", text="250*350*10PCS/PNL FW", x_size="3", x_space=0, y_size="5",
                 w_factor="0.5", polarity="positive", angle="180", mirror="no", fontname="simple"),
        ])
        self.assert_cleanup()

    def test_alignment_then_eight_spec_layers_and_four_top_markings(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.delta_y, result.stretched_lines), (295, 2))
        self.assertEqual(result.updated_text_layers, self.spec_layers)
        self.assertEqual(result.broken_text_layers, self.break_layers)
        self.assertNotIn("f01", result.broken_text_layers)
        self.assertEqual(result.spec_text, "250*645*10PCS/PNL $$yyyy -$$mm -$$dd  FW")

        trace = self.calls.mock_calls
        changed = [item for item in trace if item[:2] == ("com", ("sel_change_txt",))]
        self.assertEqual(changed, [
            call.com("sel_change_txt", text=result.spec_text, x_size="3.5", x_space=0, y_size="4.75",
                     w_factor="0.43", polarity="negative", angle="270" if slot % 2 else "0",
                     mirror="yes" if slot % 2 else "no", fontname="custom")
            for slot in range(8)
        ])
        commands = self.command_names()
        self.assertLess(commands.index("sel_move"), commands.index("add_line"))
        self.assertLess(max(i for i, name in enumerate(commands) if name == "add_line"), commands.index("sel_change_txt"))
        self.assertLess(max(i for i, name in enumerate(commands) if name == "sel_change_txt"), commands.index("sel_break"))
        self.assertEqual(commands.count("sel_break"), 4)
        self.assertEqual(commands.count("sel_line2pad"), 4)
        self.assertEqual(self.changed_pads, [(layer, [f"new{i}" for i in range(7)]) for layer in self.break_layers])
        self.assertNotIn("filter_atr_set", commands)
        self.assertEqual(self.write_layers[0], ("sel_move", "mk", (*self.spec_layers, *self.marking_layers, "mk", "notes")))
        self.assertEqual([(command, layer, affected) for command, layer, affected in self.write_layers
                          if command in ("sel_change_txt", "sel_break", "sel_line2pad")], [
            *(("sel_change_txt", layer, (layer,)) for layer in self.spec_layers),
            *((command, layer, (layer,)) for layer in self.break_layers for command in ("sel_break", "sel_line2pad")),
        ])
        self.assertNotIn("stretch_feat", commands)
        last_change = max(i for i, item in enumerate(trace) if item == changed[-1])
        for layer in self.break_layers:
            query = call.features(f"-t layer -e board/pnl/{layer} -d FEATURES", units="mm")
            self.assertEqual(trace.count(query), 2)
            reread = trace.index(query, last_change)
            next_break = trace.index(call.com("sel_break"), reread)
            next_convert = trace.index(call.com("sel_line2pad"), next_break)
            self.assertIn(call.com("filter_set", filter_name="popup", update_popup="no", feat_types="line"),
                          trace[next_break:next_convert])
        self.assertEqual(trace.count(call.features("-t layer -e board/pnl/f01 -d FEATURES", units="mm")), 1)
        self.assertIn(call("filter_area_xy", x="2.7", y="642.7"), self.calls.com.call_args_list)
        self.assertIn(call("filter_area_xy", x="246.7", y="642.7"), self.calls.com.call_args_list)
        self.assertNotIn(call("filter_area_xy", x="2.7", y="645.7"), self.calls.com.call_args_list)
        self.assertIn(call("filter_area_xy", x="255", y="651"), self.calls.com.call_args_list)
        self.assertIn(call("filter_area_xy", x="-5", y="641"), self.calls.com.call_args_list)
        self.assertNotIn(call("filter_area_xy", x="2.7", y="4.7"), self.calls.com.call_args_list)
        self.assert_cleanup()

    def test_existing_registration_pad_is_excluded_from_symbol_change(self):
        self.pads = {layer: [("registration", False)] for layer in self.break_layers}
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.changed_pads, [(layer, [f"new{i}" for i in range(7)]) for layer in self.break_layers])
        self.assert_cleanup()

    def test_missing_canned_attribute_skips_change_even_if_old_pad_offsets_count(self):
        self.new_canned = 6
        self.pads = {layer: [("registration", False)] for layer in self.break_layers}
        self.pads["ct"].append(("old_mark", True))
        with self.assertLogs(level="WARNING") as logs:
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(sum("跳过 r400" in line for line in logs.output), len(self.break_layers))
        self.assertNotIn("sel_change_sym", self.command_names())
        self.assert_cleanup()

    def test_same_fk_at_bottom_never_breaks_even_after_reread(self):
        self.lines_to_append["ct"] = "\n#T 3 5 simple P 0 2 5 .4 '$$job $$layer -fK' 1"
        result = self.service.run(replace(self.request, update_spec_text=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.broken_text_layers, self.break_layers)
        self.assertEqual(self.command_names().count("sel_break"), 4)
        self.assertNotIn(call("filter_area_xy", x="2.7", y="4.7"), self.calls.com.call_args_list)

    def test_bottom_only_not_advertised_or_broken_on_aligned_template(self):
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 350)
        for layer in self.break_y:
            self.break_y[layer] = 5
        self.assertEqual(self.service.load_context().break_text_layers, ())
        result = self.service.run(replace(self.request, update_spec_text=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.broken_text_layers, ())
        self.assert_no_editor_changes()

    def test_drill_type_excludes_even_a_named_break_layer(self):
        self.layer_types[self.layer_names.index("ct")] = "DRILL"
        self.layer_types[self.layer_names.index("f01")] = "document"
        expected_layers = self.break_layers[1:]
        context = self.service.load_context()
        self.assertEqual(context.break_text_layers, expected_layers)

        self.calls.reset_mock()
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 350)
        result = self.service.run(replace(self.request, update_spec_text=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.broken_text_layers, expected_layers)
        self.assertEqual(self.calls.features.call_args_list, [
            *(call(f"-t layer -e board/pnl/{layer} -d FEATURES -o feat_index", units="mm")
              for layer in self.layer_names),
            *(call(f"-t layer -e board/pnl/{layer} -d FEATURES", units="mm") for layer in expected_layers),
        ])
        self.assertEqual(self.write_layers, [
            (command, layer, (layer,)) for layer in expected_layers for command in ("sel_break", "sel_line2pad")
        ])
        self.assert_cleanup()

    def test_already_aligned_processes_selected_text_without_rereading_or_moving(self):
        self.profile = limits("gPROF_LIMITS", 0, 0, 250.5, 350)
        self.features = self.features.replace("#L 250 350 250 0", "#L 250.5 350 250.5 0")
        result = self.service.run(replace(self.request, pcs_count=12))
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.delta_y, result.stretched_lines, result.updated_text_layers, result.broken_text_layers),
                         (0, 0, self.spec_layers, self.break_layers))
        self.assertEqual(result.spec_text, "250.5*350*12PCS/PNL $$yyyy -$$mm -$$dd  FW")
        self.assertEqual(self.calls.features.call_count, 2 * len(self.layer_names))
        self.assertNotIn("sel_move", self.command_names())
        self.assertNotIn("add_line", self.command_names())
        self.assert_cleanup()

    def test_aligned_individual_switches_and_no_operation(self):
        for update, break_top in ((True, False), (False, True), (False, False)):
            with self.subTest(update=update, break_top=break_top):
                self.calls.reset_mock()
                self.profile = limits("gPROF_LIMITS", 0, 0, 250, 350)
                result = self.service.run(replace(self.request, update_spec_text=update, break_top_text=break_top))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.updated_text_layers, self.spec_layers if update else ())
                self.assertEqual(result.broken_text_layers, self.break_layers if break_top else ())
                if not update:
                    expected = self.break_layers if break_top else ()
                    self.assertEqual([item for item in self.calls.info.call_args_list
                                      if item.args[0].endswith(" -d FEAT_HIST")], [
                        call(f"-t layer -e board/pnl/{layer} -d FEAT_HIST", units="mm") for layer in expected
                    ])
                    self.assertNotIn("sel_change_txt", self.command_names())
                if not update and not break_top:
                    self.assert_no_editor_changes()

    def test_negative_override_stops_before_even_reading_editor(self):
        result = self.service.run(replace(self.request, pcs_count=-1))
        self.assertFalse(result.ok)
        self.assertEqual(result.message, "PCS 数量不能为负数。")
        self.assertEqual(self.calls.mock_calls, [])

    def test_refresh_error_after_movement_skips_only_unreadable_layer(self):
        self.scans_to_fail.add(("ct", True))
        with self.assertLogs("xytd_cam.modules.align_frame", "WARNING"):
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.stretched_lines, 2)
        self.assertEqual(result.broken_text_layers, self.break_layers[1:])
        self.assertIn("已跳过 ct", result.message)
        self.assert_cleanup()

    def test_multiple_spec_features_on_same_layer_and_unsafe_second_value(self):
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 350)
        self.lines_to_append["t"] = "\n#T 30 346 custom P 0 3 4 .4 '240*350*8PCS/PNL,FW' 1"
        with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(result.updated_text_layers, ())
        self.assertIn("t 层更新规格文字已完成 1 条", result.message)
        self.assertIn("包含逗号", result.message)
        self.assertEqual(self.command_names().count("sel_change_txt"), 1)
        self.assertNotIn("sel_break", self.command_names())
        self.assert_cleanup()

    def test_ambiguous_text_selection_stops_before_changing_or_breaking(self):
        for update, layer, count in ((True, "t", "2"), (False, "ct", "0")):
            with self.subTest(layer=layer):
                self.calls.reset_mock()
                self.profile = limits("gPROF_LIMITS", 0, 0, 250, 350)
                self.text_selections = {layer: count}
                with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
                    result = self.service.run(replace(self.request, update_spec_text=update))
                self.assertFalse(result.ok)
                self.assertIn(f"选中 {count} 个文字图元", result.message)
                self.assertNotIn("sel_change_txt", self.command_names())
                self.assertNotIn("sel_break", self.command_names())
                self.assert_cleanup()

    def test_no_strokes_after_break_reports_partial_work_and_skips_conversion(self):
        self.stroke_counts["ct"] = "0"
        with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual((result.delta_y, result.stretched_lines, result.updated_text_layers, result.broken_text_layers),
                         (295, 2, self.spec_layers, ()))
        self.assertIn("文字已打散，转焊盘未确认", result.message)
        self.assertIn("未选中打散后的笔画线段", result.message)
        self.assertIn("请核对现场", result.message)
        self.assertEqual(self.command_names().count("sel_break"), 1)
        self.assertNotIn("sel_line2pad", self.command_names())
        self.assert_cleanup()

    def test_existing_lines_in_text_strip_are_never_converted(self):
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 350)
        self.existing_lines["ct"] = "1"
        with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
            result = self.service.run(replace(self.request, update_spec_text=False))
        self.assertFalse(result.ok)
        self.assertIn("已有线段", result.message)
        self.assertNotIn("sel_break", self.command_names())
        self.assertNotIn("sel_line2pad", self.command_names())
        self.assert_cleanup()
