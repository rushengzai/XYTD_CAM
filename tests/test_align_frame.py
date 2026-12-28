import unittest
from dataclasses import replace
from unittest.mock import Mock, call, patch

if __package__:
    from .fakes import isolate_step_naming
else:
    from fakes import isolate_step_naming

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.align_frame import AlignFrameService, _parse_text_features, replace_spec_text
from xytd_cam.ui.contracts import AlignFrameLine, AlignFrameRequest

if __package__:
    from .align_frame_fixture import AlignFrameFixture, frame_lines, limits, sr_info
else:
    from align_frame_fixture import AlignFrameFixture, frame_lines, limits, sr_info
if __package__:
    from .align_frame_text_cases import _AlignFrameTextCases
else:
    from align_frame_text_cases import _AlignFrameTextCases


class AlignFrameTests(AlignFrameFixture):
    def test_legacy_width_mismatch_blocks_near_and_distant_right_edge(self):
        for width in (249, 250.5, 260, 240):
            with self.subTest(width=width):
                self.profile = limits("gPROF_LIMITS", 0, 0, width, 350)
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertIn("仅五点定位模板支持宽度 X", result.message)
                self.assert_no_editor_changes()

    def test_load_context_fills_steps_and_switches_step(self):
        context = self.service.load_context()
        self.assertEqual((context.job, context.step), ("board", "pnl"))
        self.assertEqual(context.steps, ("edit", "set", "pnl"))
        switched = self.service.load_context("edit")
        self.assertEqual((switched.job, switched.step), ("board", "edit"))
        self.assertEqual(switched.steps, ("edit", "set", "pnl"))

    def test_grow_redraws_only_narrowly_selected_lines_with_original_symbol_and_polarity(self):
        self.features += "\n".join((
            "#8 #L 1 2 30 350 r100 P 0", "#9 #L 10 30 10 360 r100 P 0", "#10 #L 20 0 20 45 r100 P 0",
            "#11 #L 300 0 300 300 r100 P 0", "#12 #L 0 nan 0 710 r100 P 0", "#13 #P 0 710 r100 P 0",
            "#L 100 0 100 35 r100 P 0", "#14 #L 0 0 0 invalid r100 P 0",
        ))
        context = self.service.load_context()
        self.assertTrue(context.ready)
        self.assertEqual((context.profile_width, context.profile_height, context.template_height, context.delta_y),
                         (250, 710, 350, 360))
        self.assertEqual(context.board_layer_count, 2)
        self.assertEqual(context.vertical_lines, (
            AlignFrameLine(5, 0, 0, 350, False), AlignFrameLine(7, 250, 0, 350, True),
        ))
        self.assert_no_editor_changes()
        self.calls.reset_mock()
        result = self.service.run(self.request)
        self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (True, 360, 2), result.message)
        features = call.features("-t layer -e board/pnl/mk -d FEATURES -o feat_index", units="mm")
        select_area = call.com("filter_area_end", layer="", filter_name="popup", operation="select",
                               area_type="rectangle", inside_area="yes", intersect_area="no")
        selected = call.features("-t layer -e board/pnl/mk -d FEATURES -o select", units="mm")
        only_mk = [
            call.com("affected_layer", affected="no", mode="all"),
            call.com("display_layer", number=1, name="mk", display="yes"),
            call.com("work_layer", name="mk"),
            call.com("affected_layer", affected="yes", mode="single", name="mk"), call.com("sel_clear_feat"),
        ]
        def check_line(x1, x2):
            return [
                call.com("sel_clear_feat"), call.com("filter_reset", filter_name="popup"),
                call.com("filter_set", filter_name="popup", update_popup="no", feat_types="line"),
                call.com("filter_area_strt"), call.com("filter_area_xy", x=x1, y="-0.1"),
                call.com("filter_area_xy", x=x2, y="350.1"), select_area, call.com("get_select_count"), selected,
            ]
        left = check_line("-0.1", "0.1")
        right = check_line("249.9", "250.1")
        finish = [call.com("sel_clear_feat"), call.com("affected_layer", affected="no", mode="all")]
        verify_write = [call.com("get_work_layer"), call.com("get_affect_layer"), call.com("get_units")]
        self.assertEqual(self.calls.mock_calls[:-10], [
            call.info("-t matrix -e board/matrix -d ROW -p name+context+layer_type+side", units="mm"),
            call.list_steps("board"),
            call.info("-t step -e board/pnl -d PROF_LIMITS", units="mm"),
            *(call.features(f"-t layer -e board/pnl/{name} -d FEATURES -o feat_index", units="mm")
              for name in self.layer_names),
            call.info("-t step -e board/pnl -d SR", units="mm"),
            call.info("-t layer -e board/pnl/gtl -d FEAT_HIST", units="mm"),
            call.info("-t layer -e board/pnl/gbl -d FEAT_HIST", units="mm"),
            *(call.info(f"-t layer -e board/pnl/{name} -d LIMITS", units="mm") for name in self.layer_names),
            call.com("open_entity", name="pnl", type="step", iconic="no", job="board"),
            call.aux("set_group", group="19"), call.com("get_units"), call.com("units", type="mm"),
            call.com("get_units"),
            call.com("get_work_layer"), call.com("get_affect_layer"), call.com("get_disp_layers"),
            *only_mk, *left, *right, *finish,
            call.com("affected_layer", mode="all", affected="no"),
            call.com("display_layer", name="mk", display="yes", number=1), call.com("work_layer", name="mk"),
            *(call.com("affected_layer", name=name, mode="single", affected="yes") for name in self.layer_names),
            call.com("sel_clear_feat"), call.com("filter_reset", filter_name="popup"),
            call.com("filter_area_strt"), call.com("filter_area_xy", x="-630", y="175"),
            call.com("filter_area_xy", x="1015", y="914"), select_area, call.com("get_select_count"),
            *verify_write, call.com("sel_move", dx=0, dy="360"), *finish,
            features, *only_mk, *left, *verify_write, call.com("sel_delete"), *verify_write,
            call.com("add_line", attributes="no", xs="0", ys="0", xe="0", ye="710", symbol="r50.8", polarity="positive"),
            *right, *verify_write, call.com("sel_delete"), *verify_write,
            call.com("add_line", attributes="no", xs="250", ys="710", xe="250", ye="0", symbol="r2", polarity="negative"),
            call.com("sel_clear_feat"), call.com("affected_layer", affected="no", mode="all"),
        ])
        self.assertEqual(self.write_layers, [
            ("sel_move", "mk", ("gtl", "gbl", "mk", "document")),
            *((command, "mk", ("mk",)) for command in ("sel_delete", "add_line") * 2),
        ])
        self.assert_cleanup()

    def test_shrink_preserves_x_coordinates_and_uses_profile_offset(self):
        self.profile = limits("gPROF_LIMITS", 0, -20, 250, 300)
        self.layer_limits = {}
        self.features = "#5 #L -1.23456789 -20 -1.20456789 330 r100 P 0"
        self.post_features = self.features.replace("#5", "#15")
        result = self.service.run(self.request)
        self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (True, -30, 1))
        self.assertIn(call("filter_area_xy", x="-501.20456789", y="155"), self.calls.com.call_args_list)
        self.assertIn(call("filter_area_xy", x="-1.33456789", y="-20.1"), self.calls.com.call_args_list)
        self.assertIn(call("filter_area_xy", x="-1.10456789", y="330.1"), self.calls.com.call_args_list)
        self.assertIn(call("sel_move", dx=0, dy="-30"), self.calls.com.call_args_list)
        self.assertIn(call("add_line", attributes="no", xs="-1.23456789", ys="-20", xe="-1.20456789", ye="300",
                           symbol="r100", polarity="positive"), self.calls.com.call_args_list)
        self.assertIn("320 mm", result.message)

    def test_readjust_uses_current_710_mm_height_and_midline(self):
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 600)
        self.features = frame_lines(0, 710)
        self.post_features = frame_lines(0, 710, 25, 27)
        result = self.service.run(self.request)
        self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (True, -110, 2))
        self.assertIn(call("filter_area_xy", x="-630", y="355"), self.calls.com.call_args_list)
        self.assertIn(call("sel_move", dx=0, dy="-110"), self.calls.com.call_args_list)
        self.assertIn(call("add_line", attributes="no", xs="0", ys="0", xe="0", ye="600", symbol="r50.8",
                           polarity="positive"), self.calls.com.call_args_list)

    def test_unindexed_features_and_default_symbol_and_polarity(self):
        self.features = self.post_features = "#L 0 0 0 350\n#L 250 350 250 0 r2 X 0"
        result = self.service.run(self.request)
        self.assertEqual((result.ok, result.stretched_lines), (True, 2), result.message)
        added = [item for item in self.calls.com.call_args_list if item.args[0] == "add_line"]
        self.assertEqual([(item.kwargs["symbol"], item.kwargs["polarity"]) for item in added],
                         [("r50.8", "positive"), ("r2", "positive")])

    def test_already_aligned_does_not_change_editor(self):
        for height in (350, 350.009):
            with self.subTest(height=height):
                self.profile = limits("gPROF_LIMITS", 0, 0, 250, height)
                context = self.service.load_context()
                self.assertTrue(context.ready and context.already_aligned)
                result = self.service.run(self.request)
                self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (True, 0, 0))
        self.assert_no_editor_changes()

    def test_missing_layer_and_invalid_profile_block_writes(self):
        self.layer_names = ["gtl", "gbl"]
        context = self.service.load_context()
        self.assertFalse(context.ready or context.frame_layer_exists)
        self.assertIn("未识别到五点定位孔", self.service.run(self.request).message)
        self.calls.features.reset_mock()
        self.layer_names.append("mk")
        invalid_profiles = [{}] + [
            limits("gPROF_LIMITS", 0, 0, width, height) for width, height in ((0, 350), (250, 0), (250, -1), (250, "inf"))
        ]
        for profile in invalid_profiles:
            with self.subTest(profile=profile):
                self.profile = profile
                context = self.service.load_context()
                self.assertTrue(context.frame_layer_exists)
                self.assertFalse(context.ready)
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertIn("未定义有效的拼板外形", result.message)
        self.calls.features.assert_not_called()
        self.assert_no_editor_changes()

    def test_no_through_verticals_or_missing_request_block_writes(self):
        for request in (AlignFrameRequest("", "pnl"), AlignFrameRequest("board", " "), AlignFrameRequest("board", "pnl", "")):
            self.assertFalse(self.service.run(request).ok)
        self.assertEqual(self.calls.mock_calls, [])
        self.features = "#5 #L 0 0 250 0 r100 P 0\n#7 #L 0 0 0 49 r100 P 0"
        self.assertFalse(self.service.load_context().ready)
        self.assertIn("未检测到从底边延伸", self.service.run(self.request).message)
        self.assert_no_editor_changes()

    def test_non_panel_step_warns_but_is_ready(self):
        self.client.resolve_context.return_value = ("board", "pcs")
        context = self.service.load_context()
        self.assertTrue(context.ready)
        self.assertIn("当前 Step（pcs）未识别为拼板 Step（pnl）", context.warning_message)
        self.assert_no_editor_changes()

    def test_panel_alias_and_variant_are_ready_without_warning(self):
        self.calls.list_steps.return_value = ("pcs", "panel", "pnl-2")
        for step in ("panel", "pnl-2"):
            with self.subTest(step=step):
                context = self.service.load_context(step)
                self.assertTrue(context.ready, context.error_message)
                self.assertEqual(context.warning_message, "")
        self.assert_no_editor_changes()

    def test_disappearing_lines_after_move_are_reported_before_redraw(self):
        for remaining, message in (("", "未重新定位到"), ("#15 #L 0 0 0 350 r100 P 0", "数量发生变化")):
            with self.subTest(remaining=remaining):
                self.calls.reset_mock()
                self.moved = False
                self.post_features = remaining
                with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
                    result = self.service.run(self.request)
                self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (False, 360, 0))
                self.assertIn(message, result.message)
                commands = [item.args[0] for item in self.calls.com.call_args_list]
                self.assertNotIn("sel_delete", commands)
                self.assertNotIn("add_line", commands)
                self.assert_cleanup()

    def test_zero_invalid_or_multiple_selection_aborts_before_delete_and_cleans_up(self):
        for selected, message in (("0", "未选中"), ("bad count", "未选中"), ("2", "选中 2 个图元")):
            with self.subTest(selected=selected):
                self.selected_count = selected
                self.moved = False
                self.calls.reset_mock()
                with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
                    result = self.service.run(self.request)
                self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (False, 0, 0))
                self.assertEqual(self.write_layers, [])
                self.assertIn(message, result.message)
                self.calls.com.assert_any_call("get_select_count")
                commands = [item.args[0] for item in self.calls.com.call_args_list]
                self.assertNotIn("sel_delete", commands)
                self.assertNotIn("add_line", commands)
                self.assert_cleanup()

    def test_redraw_failure_and_cleanup_failure_preserve_partial_progress(self):
        self.fail_redraw_x = "250"
        self.fail_cleanup = True
        with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
            result = self.service.run(self.request)
        self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (False, 360, 1))
        self.assertIn("redraw failed", result.message)
        self.assertIn("X=250 处的旧竖线已删除，重绘未确认", result.message)
        self.assertIn("cleanup failed", result.message)
        self.assertIn("已调整 1 条竖框线", result.message)
        self.assert_cleanup()

    def test_unconfirmed_page_after_open_stops_before_changing_units_or_layers(self):
        self.client.get_active_context.side_effect = RuntimeError("读不到活动页")
        with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("读不到活动页", result.message)
        self.client.get_active_context.assert_called_once_with(live=True)
        self.assertEqual([item.args[0] for item in self.calls.com.call_args_list], ["open_entity"])

    def test_unreadable_snapshot_never_clears_existing_layers(self):
        self.calls.com.side_effect = lambda command, **params: (
            ("1", "cannot read display") if command == "get_disp_layers" else self._com(command, **params)
        )
        with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("cannot read display", result.message)
        self.assertEqual(self.units, "inch")
        self.assertEqual(self.write_layers, [])
        self.assertEqual((self.work_layer, self.affected_layers), self.original_editor_state)
        self.assertNotIn("clear_layers", [item.args[0] for item in self.calls.com.call_args_list])

    def test_drift_in_editor_state_after_selection_prevents_move(self):
        for attribute, value, message in (
            ("work_layer", "gtl", "工作层"), ("affected_layers", ("gtl", "mk", "document", "extra"), "影响层"),
            ("units", "inch", "mm"),
        ):
            with self.subTest(attribute=attribute):
                def drift(command, **params):
                    response = self._com(command, **params)
                    if command == "get_select_count" and len(self.affected_layers) > 1:
                        setattr(self, attribute, value)
                    return response
                self.calls.com.side_effect = drift
                with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
                    result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertIn(message, result.message)
                self.assertEqual(self.write_layers, [])
                self.assert_cleanup()

    def test_switch_job_after_delete_keeps_partial_write_and_does_not_redraw_elsewhere(self):
        def switch(command, **params):
            response = self._com(command, **params)
            if command == "sel_delete":
                self.client.get_active_context.return_value = ("other", "pnl")
            return response
        self.calls.com.side_effect = switch
        with self.assertLogs("xytd_cam.modules.align_frame", "ERROR"):
            result = self.service.run(self.request)
        self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (False, 360, 0))
        self.assertEqual([command for command, *_ in self.write_layers], ["sel_move", "sel_delete"])
        self.assertIn("旧竖线已删除，重绘未确认", result.message)
        self.assertIn("other/pnl", result.message)
        self.assertIn("收尾失败", result.message)
        self.assertNotIn(call("units", type="inch"), self.calls.com.call_args_list)

    def test_failed_move_reply_and_unit_restore_are_both_reported(self):
        def fail(command, **params):
            if command == "sel_move":
                return "9", "move reply failed"
            if command == "units" and params["type"] == "inch":
                return "9", "unit restore failed"
            return self._com(command, **params)
        self.calls.com.side_effect = fail
        with self.assertLogs(level="ERROR"):
            result = self.service.run(self.request)
        self.assertEqual((result.ok, result.delta_y, result.stretched_lines), (False, 0, 0))
        self.assertIn("sel_move 写入结果未确认", result.message)
        self.assertIn("move reply failed", result.message)
        self.assertIn("unit restore failed", result.message)
        self.assertNotIn(call("sel_delete"), self.calls.com.call_args_list)


class AlignFrameTextFormatTests(unittest.TestCase):
    def test_reads_indexed_and_unindexed_text_and_both_orientation_formats(self):
        features = _parse_text_features(
            "#15 #T 1.5 345.25 custom N 450 Y 4 5 .44 '240*350*8PCS/PNL $$yyyy -$$mm -$$dd  FW' 1 ;23\n"
            "  #T 2 350 simple P 0 3.5 4.5 0.42 '$$job $$layer -FK' 1\n"
            "#1 #T 248 350 simple P 4 3.5 4.5 .42 'mixed case -fK' 1\n"
            "#2 #T 3 4 simple P 7 3.5 4.5 .42 'turned over' 1\n"
            "#3 #T 3 4 simple P -89.5 N 3.5 4.5 .42 'fractional angle' 1\n"
        )
        self.assertEqual([(f.angle, f.mirror, f.polarity) for f in features], [
            (90, "yes", "negative"), (0, "no", "positive"), (0, "yes", "positive"),
            (270, "yes", "positive"), (270.5, "no", "positive"),
        ])
        first = features[0]
        self.assertEqual((first.x, first.y, first.fontname, first.x_size, first.y_size, first.w_factor),
                         (1.5, 345.25, "custom", 4.0, 5.0, 0.44))
        self.assertEqual(first.text, "240*350*8PCS/PNL $$yyyy -$$mm -$$dd  FW")
        self.assertEqual(features[2].text, "mixed case -fK")

    def test_ignores_non_finite_numbers_and_bad_orientation_or_records(self):
        self.assertEqual(_parse_text_features(
            "#T inf 4 simple P 0 1 2 .42 'position'\n"
            "#T 3 4 simple P 0 nan 2 .42 'size'\n"
            "#T 3 4 simple P inf Y 1 2 .42 'angle'\n"
            "#T 3 4 simple P 0 N 1 2 inf 'factor'\n"
            "#T 3 4 simple P 8 1 2 .42 'orient'\n"
            "#T 3 4 simple P 90 X 1 2 .42 'mirror'\n"
            "#T 3 4 simple P 0 1 2 'truncated'\n"
            "#1 #L 0 0 5 5 r100 P 0\n"
        ), ())

    def test_replaces_only_first_spec_and_preserves_suffix_spacing_and_case(self):
        text = "240*350*8PCS/PNL $$yyyy -$$mm -$$dd  FW  100*200*3 pcs/pnl"
        whole = replace_spec_text(text, 250.001, 645.0, 10)
        self.assertEqual(whole, "250*645*10PCS/PNL $$yyyy -$$mm -$$dd  FW  100*200*3 pcs/pnl")
        self.assertEqual(replace_spec_text(whole, 250.5, 645.25, 12),
                         "250.5*645.25*12PCS/PNL $$yyyy -$$mm -$$dd  FW  100*200*3 pcs/pnl")
        self.assertEqual(replace_spec_text("250*350*8 pcs/pnl", 250.5, 645, 0), "250.5*645*0 pcs/pnl")
        self.assertEqual(replace_spec_text("$$job -FK", 250, 645, 10), "$$job -FK")


class AlignFrameTextTests(_AlignFrameTextCases, AlignFrameFixture):
    spec_layers = ("t", "b", "gto", "gbo", "gts", "gbs", "ly1", "ly2")
    break_layers = ("ct", "CB", "ym-1", "ym-2")
    marking_layers = (*break_layers, "f01")
    spec = "240*350*8PCS/PNL $$yyyy -$$mm -$$dd  FW"

    def setUp(self):
        super().setUp()
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 645)
        self.layer_names = [*self.spec_layers, *self.marking_layers, "mk", "notes"]
        self.layer_contexts = ["board"] * (len(self.spec_layers) + len(self.marking_layers)) + ["misc"] * 2
        self.layer_types = ["drill" if layer == "f01" else "document" for layer in self.layer_names]
        self.sr = {"pnl": sr_info(("set", 1, 2)), "set": sr_info(("edit", 5, 1))}
        self.original_editor_state = ("notes", ("ct", "notes"))
        self.work_layer, self.affected_layers = self.original_editor_state
        self.feature_filter = ""
        self.text_selections = {}
        self.existing_lines = {}
        self.pads = {}
        self.canned_filter = False
        self.new_canned = 7
        self.changed_pads = []
        self.stroke_counts = {}
        self.awaiting_conversion = False
        self.scans_to_fail = set()
        self.lines_to_append = {}
        self.break_y = {"ct": 348, "CB": 348, "ym-1": 348, "ym-2": 348, "f01": 351}

    def _features(self, args, *, units):
        if args.endswith((" -o feat_index", " -o select")):
            return super()._features(args, units=units)
        self.assertEqual(units, "mm")
        layer = args.split(" -d FEATURES")[0].rsplit("/", 1)[-1]
        if (layer, self.moved) in self.scans_to_fail:
            raise OSError("无法读取图层文字")
        rows = []
        if layer in self.spec_layers:
            slot = self.spec_layers.index(layer)
            orientation = "270 Y" if slot % 2 else "0"
            y = 641 if self.moved else 346
            rows.append(f"#8 #T {12 + slot} {y} custom N {orientation} 3.5 4.75 .43 '{self.spec}' 1")
        if layer in self.marking_layers:
            slot = self.marking_layers.index(layer)
            x = 247 if slot % 2 else 3
            y = self.break_y[layer]
            if self.moved:
                y += 295
            rows.extend((f"#T {x} {y} simple P {4 if slot % 2 else 0} 2 5 .4 '$$job $$layer -fK' 1",
                         "#T 3 5 simple P 0 2 5 .4 '$$job $$layer -BK' 1"))
        return "\n".join(rows) + self.lines_to_append.get(layer, "")

    def _com(self, command, /, **params):
        if command == "filter_set":
            self.feature_filter = params["feat_types"]
        if command == "filter_reset":
            self.feature_filter = ""
            self.canned_filter = False
        if command == "filter_atr_set":
            self.assertEqual(params, dict(filter_name="popup", condition="yes", attribute=".canned_text"))
            self.canned_filter = True
        if command == "sel_break":
            self.awaiting_conversion = True
        if command == "sel_line2pad":
            self.awaiting_conversion = False
            self.pads.setdefault(self.work_layer, []).extend(
                (f"new{i}", i < self.new_canned) for i in range(7)
            )
        if command == "sel_change_sym":
            self.assertEqual(params, dict(symbol="r400", reset_angle="no"))
            self.changed_pads.append((self.work_layer, self.selected_pads))
        if command == "get_select_count" and self.work_layer != "mk":
            if self.feature_filter == "pad":
                self.selected_pads = [name for name, canned in self.pads.get(self.work_layer, ())
                                      if not self.canned_filter or canned]
                return "0", str(len(self.selected_pads))
            if self.feature_filter == "text":
                return "0", self.text_selections.get(self.work_layer, "1")
            if self.feature_filter == "line":
                if self.awaiting_conversion:
                    return "0", self.stroke_counts.get(self.work_layer, "7")
                return "0", self.existing_lines.get(self.work_layer, "0")
        return super()._com(command, **params)

    def command_names(self):
        return [item.args[0] for item in self.calls.com.call_args_list]

    def test_switch_during_spec_selection_stops_text_only_update(self):
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 350)

        def switch(command, **params):
            response = self._com(command, **params)
            if command == "get_select_count" and self.work_layer == "t":
                self.client.get_active_context.return_value = ("board", "other")
            return response

        self.calls.com.side_effect = switch
        with self.assertLogs(level="ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("board/other", result.message)
        self.assertIn("t 层更新规格文字已完成 0 条", result.message)
        self.assertEqual(self.write_layers, [])

    def test_switch_after_break_prevents_conversion_and_reports_partial_write(self):
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 350)

        def switch(command, **params):
            response = self._com(command, **params)
            if command == "sel_break":
                self.client.get_active_context.return_value = ("board", "other")
            return response

        self.calls.com.side_effect = switch
        with self.assertLogs(level="ERROR"):
            result = self.service.run(replace(self.request, update_spec_text=False))
        self.assertFalse(result.ok)
        self.assertIn("文字已打散，转焊盘未确认", result.message)
        self.assertIn("board/other", result.message)
        self.assertEqual([command for command, *_ in self.write_layers], ["sel_break"])
