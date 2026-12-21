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


def limits(prefix, xmin, ymin, xmax, ymax):
    return {prefix + key: str(value) for key, value in zip(("xmin", "ymin", "xmax", "ymax"), (xmin, ymin, xmax, ymax))}


def frame_lines(bottom, top, left=5, right=7):
    return (
        f"#{right}\t#L 250 {top} 250 {bottom} r2 n 0\n"
        f"  #{left}   #L 0 {bottom} 0 {top} r50.8 P 0\n"
    )


def sr_info(*rows):
    steps, nxs, nys = zip(*rows) if rows else ((), (), ())
    return {"gSRstep": list(steps), "gSRnx": list(map(str, nxs)), "gSRny": list(map(str, nys))}


class AlignFrameFixture(unittest.TestCase):
    def setUp(self):
        isolate_step_naming(self)
        self.client = GenesisClient(Mock())
        self.units = "inch"
        self.service = AlignFrameService(self.client)
        self.request = AlignFrameRequest("board", "pnl")
        self.calls = Mock()
        self.layer_names = ["gtl", "gbl", "mk", "document"]
        self.layer_contexts = ["board", "board", "misc", "misc"]
        self.layer_types = ["document"] * len(self.layer_names)
        self.original_editor_state = ("document", ("gtl", "document"))
        self.work_layer, self.affected_layers = self.original_editor_state
        self.write_layers = []
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 710)
        self.layer_limits = limits("gLIMITS", -130, 0, 515, 414)
        self.features = frame_lines(0, 350)
        self.post_features = frame_lines(0, 350, 15, 17)
        self.moved = False
        self.selected_count = " 1 "
        self.fail_redraw_x = None
        self.redraw_failed = False
        self.fail_cleanup = False
        self.sr = {}
        self.calls.com.side_effect = self._com
        self.calls.aux.return_value = ("0", "")
        self.calls.info.side_effect = self._info
        self.calls.features.side_effect = self._features
        self.calls.list_steps.return_value = ("edit", "set", "pnl")
        patches = patch.multiple(self.client, resolve_context=Mock(return_value=("board", "pnl")),
                                 com=self.calls.com, aux=self.calls.aux, do_info=self.calls.info,
                                 do_info_text=self.calls.features, list_steps=self.calls.list_steps)
        patches.start()
        self.addCleanup(patches.stop)

    def _info(self, args, *, units):
        self.assertEqual(units, "mm")
        if args.endswith(" -d ROW -p name+context+layer_type+side"):
            return {"gROWname": self.layer_names, "gROWcontext": self.layer_contexts,
                    "gROWlayer_type": self.layer_types}
        if args.endswith(" -d FEAT_HIST"):
            return {"gFEAT_HISTtext": "1" if hasattr(self, "spec_layers") else "0"}
        if args.endswith(" -d PROF_LIMITS"):
            return self.profile
        if args.endswith(" -d LIMITS"):
            return self.layer_limits
        if args.endswith(" -d SR"):
            return self.sr.get(args.split(" -d SR")[0].rsplit("/", 1)[-1], {})
        self.fail(f"意外的 INFO 查询：{args}")

    def _features(self, args, *, units):
        self.assertEqual(units, "mm")
        data = self.post_features if self.moved else self.features
        if args.endswith(" -o feat_index"):
            return data if "/mk -d FEATURES" in args else ""
        if args.endswith(" -o select"):
            self.assertEqual(self.affected_layers, ("mk",))
            rows = []
            for row in data.splitlines():
                if "#L " not in row:
                    continue
                try:
                    x1, y1, x2, y2 = map(float, row.split("#L ")[1].split()[:4])
                except ValueError:
                    continue
                if all(self.box_left <= x <= self.box_right and self.box_bottom <= y <= self.box_top
                       for x, y in ((x1, y1), (x2, y2))):
                    rows.append(row)
            return "\n".join(rows)
        return ""

    def _com(self, command, /, **params):
        if command == "filter_area_strt":
            self.box_left = None
        if command == "filter_area_xy":
            if self.box_left is None:
                self.box_left, self.box_bottom = float(params["x"]), float(params["y"])
            else:
                self.box_right, self.box_top = float(params["x"]), float(params["y"])
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = params["type"]
        if command == "open_entity":
            return "0", "19"
        if command == "get_work_layer":
            return "0", self.work_layer
        if command == "get_affect_layer":
            return "0", " ".join(self.affected_layers)
        if command == "work_layer":
            self.work_layer = params["name"]
        if command == "clear_layers":
            self.work_layer = ""
        if command == "affected_layer":
            if params["mode"] == "all":
                self.affected_layers = ()
            elif params["mode"] == "board":
                self.affected_layers = tuple(layer for layer, context in zip(self.layer_names, self.layer_contexts)
                                             if context == "board")
            elif params["name"] not in self.affected_layers:
                self.affected_layers += (params["name"],)
        if command in ("sel_move", "sel_delete", "add_line", "sel_change_txt", "sel_break", "sel_line2pad"):
            self.write_layers.append((command, self.work_layer, self.affected_layers))
        if command == "sel_move":
            self.moved = True
        if command == "get_select_count":
            return "0", self.selected_count
        if command == "add_line" and params["xs"] == self.fail_redraw_x:
            self.redraw_failed = True
            return "9", "redraw failed"
        if command == "filter_reset" and self.redraw_failed and self.fail_cleanup:
            return "15", "cleanup failed"
        return "0", ""

    def assert_no_editor_changes(self):
        self.calls.com.assert_not_called()
        self.calls.aux.assert_not_called()

    def assert_cleanup(self):
        work_layer, affected_layers = self.original_editor_state
        end = [
            call("sel_clear_feat"), call("filter_reset", filter_name="popup"),
            call("affected_layer", affected="no", mode="all"),
            call("clear_layers"),
            call("display_layer", name=work_layer, display="yes", number=1),
            call("work_layer", name=work_layer),
            *(call("affected_layer", affected="yes", mode="single", name=layer) for layer in affected_layers),
            call("units", type="inch"), call("get_units"),
        ]
        self.assertEqual(self.calls.com.call_args_list[-len(end):], end)
        self.assertEqual((self.work_layer, self.affected_layers), self.original_editor_state)


class AlignFrameTests(AlignFrameFixture):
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
            call.com("sel_move", dx=0, dy="360"), *finish,
            features, *only_mk, *left, call.com("sel_delete"),
            call.com("add_line", attributes="no", xs="0", ys="0", xe="0", ye="710", symbol="r50.8", polarity="positive"),
            *right, call.com("sel_delete"),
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


class AlignFrameTextTests(AlignFrameFixture):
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
        if command == "sel_break":
            self.awaiting_conversion = True
        if command == "sel_line2pad":
            self.awaiting_conversion = False
        if command == "get_select_count" and self.work_layer != "mk":
            if self.feature_filter == "text":
                return "0", self.text_selections.get(self.work_layer, "1")
            if self.feature_filter == "line":
                if self.awaiting_conversion:
                    return "0", self.stroke_counts.get(self.work_layer, "7")
                return "0", self.existing_lines.get(self.work_layer, "0")
        return super()._com(command, **params)

    def command_names(self):
        return [item.args[0] for item in self.calls.com.call_args_list]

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
        self.assertEqual(context.spec_text_layers, (*self.spec_layers, "ct", "f01"))
        self.assertEqual(context.break_text_layers, self.break_layers)
        self.assertNotIn("f01", context.break_text_layers)
        self.assertEqual(context.current_spec_sample, self.spec)
        self.assertEqual(context.detected_pcs, 10)
        self.assertEqual(self.calls.features.call_args_list, [
            *(call(f"-t layer -e board/pnl/{layer} -d FEATURES -o feat_index", units="mm")
              for layer in self.layer_names),
            *(call(f"-t layer -e board/pnl/{layer} -d FEATURES", units="mm")
              for layer in (*self.spec_layers, *self.marking_layers)),
        ])
        self.assert_no_editor_changes()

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
        result = self.service.run(replace(self.request, pcs_count=12))
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.delta_y, result.stretched_lines, result.updated_text_layers, result.broken_text_layers),
                         (0, 0, self.spec_layers, self.break_layers))
        self.assertEqual(result.spec_text, "250.5*350*12PCS/PNL $$yyyy -$$mm -$$dd  FW")
        self.assertEqual(self.calls.features.call_count, len(self.layer_names) + 13)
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
