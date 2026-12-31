import unittest
from dataclasses import replace
from unittest.mock import Mock, call, patch

if __package__:
    from .fakes import isolate_step_naming
else:
    from fakes import isolate_step_naming

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.step_naming import PRESET_CUSTOM, StepNamingConfig
from xytd_cam.modules.add_mark_smt import AddMarkSmtService, calculate_corners, calculate_labels, resolve_targets
from xytd_cam.contracts import AddMarkSmtRequest, LayerMeta


_NAMES = ("F01", "T", "b", "ct", "CB", "YM-1", "ym-2", "gko", "MK")
_STANDARDS = (
    ("drill", "r2000", "", False),
    ("copper", "donut_r3200x2900", "donut_r2000x1000", True),
    ("copper", "donut_r3200x2900", "donut_r2000x1000", True),
    ("solder_mask", "r2500", "r1500", False),
    ("solder_mask", "r2500", "r1500", False),
    ("emi", "r2500", "r2500", False),
    ("emi", "r2500", "r2500", False),
    ("outline", "r2000", "r1000", False),
    ("outline", "r2000", "r1000", False),
)
_BOUNDS = (0, 0, 240, 635)
_RESTORE_EDITOR_CALLS = [
    call("cur_atr_reset"), call("affected_layer", affected="no", mode="all"),
    call("clear_layers"),
    call("display_layer", name="gko", display="yes", number=1), call("work_layer", name="gko"),
    call("affected_layer", affected="yes", mode="single", name="b"),
    call("affected_layer", affected="yes", mode="single", name="T"),
    call("units", type="inch"), call("get_units"),
]


def profile(bounds=_BOUNDS):
    return {f"gPROF_LIMITS{key}": str(value)
            for key, value in zip(("xmin", "ymin", "xmax", "ymax"), bounds)}


class TargetTests(unittest.TestCase):
    def test_matches_all_standard_names_with_matrix_case_and_f01_priority(self):
        layers = [LayerMeta("pth", layer_type="drill"), *(LayerMeta(name) for name in reversed(_NAMES[1:])),
                  LayerMeta("F01", layer_type="drill")]
        targets = resolve_targets(layers)
        self.assertEqual(tuple(target.layer_name for target in targets), _NAMES)
        self.assertTrue(all(target.exists for target in targets))
        self.assertEqual(tuple((t.role, t.smt_symbol, t.mark_symbol, t.add_labels) for t in targets), _STANDARDS)
        self.assertEqual([t.layer_name for t in targets if t.add_frame], ["gko"])

    def test_falls_back_to_first_drill_type_only(self):
        targets = resolve_targets((
            LayerMeta("drl"), LayerMeta("PTH", layer_type=" Drill "), LayerMeta("npth", layer_type="drill"),
        ))
        self.assertEqual((targets[0].layer_name, targets[0].exists), ("PTH", True))
        self.assertFalse(any(target.exists for target in resolve_targets((LayerMeta("drl"),))))

    def test_never_falls_back_to_gtl_or_gbl_for_copper(self):
        targets = resolve_targets((LayerMeta("gtl", layer_type="signal"), LayerMeta("gbl", layer_type="signal")))
        self.assertEqual(tuple((t.layer_name, t.exists) for t in targets[1:3]), (("t", False), ("b", False)))
        self.assertNotIn("gtl", {t.layer_name for t in targets})
        self.assertNotIn("gbl", {t.layer_name for t in targets})

    def test_drill_layer_cannot_double_as_any_other_standard_role(self):
        for name in _NAMES[1:]:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                resolve_targets([LayerMeta(name, layer_type=" Drill "), LayerMeta("pth", layer_type="drill")])

    def test_duplicate_names_cannot_hide_a_conflict(self):
        with self.assertRaisesRegex(ValueError, "同名"):
            resolve_targets([LayerMeta("F01", layer_type="signal"), LayerMeta("f01", layer_type="drill")])


class GeometryTests(unittest.TestCase):
    def test_default_left_right_corners(self):
        corners = calculate_corners(*_BOUNDS)
        self.assertEqual([c.corner for c in corners], ["BL", "TL", "TR", "BR"])
        self.assertEqual([c.label for c in corners], ["左下", "左上", "右上", "右下（防呆）"])
        self.assertEqual([(c.smt_x, c.smt_y, c.mark_x, c.mark_y) for c in corners], [
            (2.5, 2.5, 2.5, 7.5), (2.5, 632.5, 2.5, 627.5),
            (237.5, 632.5, 237.5, 627.5), (237.5, 2.5, 237.5, 12.5),
        ])
        self.assertEqual([c.is_asymmetric for c in corners], [False, False, False, True])

    def test_top_bottom_corners_and_nonzero_profile_origin(self):
        for xmin, ymin in ((0, 0), (-15.1234567, 106.0000016)):
            with self.subTest(origin=(xmin, ymin)):
                corners = calculate_corners(xmin, ymin, xmin + 240, ymin + 635, edge_side="top_bottom")
                expected = ((2.5, 2.5, 7.5, 2.5), (2.5, 632.5, 7.5, 632.5),
                            (237.5, 632.5, 232.5, 632.5), (237.5, 2.5, 227.5, 2.5))
                self.assertEqual([(c.smt_x, c.smt_y, c.mark_x, c.mark_y) for c in corners], [
                    (round(xmin + sx, 6), round(ymin + sy, 6), round(xmin + mx, 6), round(ymin + my, 6))
                    for sx, sy, mx, my in expected
                ])

    def test_zero_offset_is_symmetric_in_both_directions(self):
        for edge_side, mark in (("left_right", (237.5, 7.5)), ("top_bottom", (232.5, 2.5))):
            with self.subTest(edge_side=edge_side):
                bottom_right = calculate_corners(*_BOUNDS, edge_side=edge_side, asymmetric_offset_mm=0)[-1]
                self.assertEqual((bottom_right.mark_x, bottom_right.mark_y), mark)
                self.assertEqual(bottom_right.label, "右下")
                self.assertFalse(bottom_right.is_asymmetric)

    def test_invalid_parameters_and_exact_fit_are_rejected(self):
        for options, error in (
            ({"edge_side": "diagonal"}, "工艺边"),
            ({"edge_x_mm": 0}, "边距"),
            ({"edge_y_mm": -1}, "边距"),
            ({"mark_spacing_mm": 0}, "间距"),
            ({"asymmetric_offset_mm": -1}, "防呆偏移"),
            ({"edge_x_mm": 120}, "板宽"),
            ({"edge_y_mm": 318}, "板高"),
            ({"mark_spacing_mm": 312.5}, "板高"),
            ({"edge_side": "top_bottom", "mark_spacing_mm": 115}, "板宽"),
            ({"edge_x_mm": float("nan")}, "有限"),
            ({"asymmetric_offset_mm": float("inf")}, "有限"),
        ):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, error):
                calculate_corners(*_BOUNDS, **options)

    def test_exact_label_locations_sizes_and_angles(self):
        for edge_side, smt_angle, points in (
            ("left_right", 0, ((1.4, 4.65), (2, 9.01), (1.4, 629.55), (2, 624.99),
                               (236.4, 629.55), (237, 624.99), (236.4, 4.65), (237, 14.01))),
            ("top_bottom", 90, ((4.9, 3.6), (9.01, 2), (4.9, 633.6), (9.01, 632),
                                 (234.3, 633.6), (229.99, 632), (234.3, 3.6), (224.99, 2))),
        ):
            with self.subTest(edge_side=edge_side):
                labels = calculate_labels(calculate_corners(*_BOUNDS, edge_side=edge_side), edge_side)
                self.assertEqual(tuple((label.x, label.y) for label in labels), points)
                self.assertEqual(tuple((label.text, *label[3:]) for label in labels), (
                    ("SMT", 0.8, 0.8, 0.42651, smt_angle), ("M", 1.0, 1.0, 0.49213, 0),
                ) * 4)


class AddMarkSmtTests(unittest.TestCase):
    def setUp(self):
        isolate_step_naming(self)
        self.client = GenesisClient(Mock())
        self.service = AddMarkSmtService(self.client)
        self.request = AddMarkSmtRequest("board", "set")
        self.names = _NAMES
        self.units = "inch"
        self.matrix = None
        self.profile = profile()
        self.calls = Mock()
        self.calls.resolve_context.return_value = ("board", "set")
        self.calls.get_active_context.return_value = ("board", "set")
        self.calls.do_info.side_effect = self.read_info
        self.calls.com.side_effect = self.com_reply
        self.calls.aux.return_value = ("0", "")
        self.calls.list_steps.return_value = ("edit", "set")
        patches = patch.multiple(self.client, resolve_context=self.calls.resolve_context, do_info=self.calls.do_info,
                                 get_active_context=self.calls.get_active_context,
                                 com=self.calls.com, aux=self.calls.aux, list_steps=self.calls.list_steps)
        patches.start()
        self.addCleanup(patches.stop)

    def read_info(self, args, *, units):
        self.assertEqual(units, "mm")
        if args == "-t matrix -e board/matrix -d ROW -p name+context+layer_type+side":
            if self.matrix is not None:
                return self.matrix
            return {"gROWname": list(self.names),
                    "gROWlayer_type": ["drill" if name == "F01" else "document" for name in self.names]}
        if args in tuple(f"-t step -e board/{step} -d PROF_LIMITS"
                         for step in ("set", "pnl", "set-1", "array", "offset")):
            return self.profile
        self.fail(f"意外的 INFO 查询：{args}")

    def com_reply(self, command, **params):
        if command == "units":
            self.units = params["type"]
        return "0", {
            "get_units": self.units, "open_entity": "12", "get_work_layer": "gko", "get_affect_layer": "b T",
        }.get(command, "")

    def test_load_context_fills_steps_and_switches_step(self):
        context = self.service.load_context()
        self.assertEqual((context.job, context.step), ("board", "set"))
        self.assertEqual(context.steps, ("edit", "set"))
        switched = self.service.load_context("pnl")
        self.assertEqual((switched.job, switched.step), ("board", "pnl"))
        self.assertEqual(switched.steps, ("edit", "set"))

    def test_set_context_and_non_set_warning_use_current_step(self):
        context = self.service.load_context()
        self.assertTrue(context.ready)
        self.assertEqual((context.job, context.step, context.profile_width, context.profile_height), ("board", "set", 240, 635))
        self.assertEqual(context.warning_message, "")
        self.calls.resolve_context.return_value = ("board", "pnl")
        alternate = self.service.load_context()
        self.assertTrue(alternate.ready)
        self.assertIn("pnl（非连片 set）", alternate.warning_message)
        self.calls.com.assert_not_called()

    def test_set_variant_and_custom_alias_are_ready_and_offset_still_warns(self):
        config = StepNamingConfig.from_dict({"preset": PRESET_CUSTOM, "set": ["array"]})
        with patch("xytd_cam.core.step_naming.load_step_naming_config", return_value=config):
            for step in ("set-1", "array"):
                with self.subTest(step=step):
                    context = self.service.load_context(step)
                    self.assertTrue(context.ready, context.error_message)
                    self.assertTrue(context.is_set_step)
                    self.assertEqual(context.warning_message, "")
            context = self.service.load_context("offset")
            self.assertTrue(context.ready)
            self.assertFalse(context.is_set_step)
            self.assertIn("offset（非连片 array）", context.warning_message)
        self.calls.com.assert_not_called()

    def test_rejects_absent_non_finite_and_degenerate_profile(self):
        for invalid in ({}, profile((0, 0, 0, 635)), profile((0, 1, 240, 0)), profile((0, 0, "nan", 635))):
            with self.subTest(invalid=invalid):
                self.profile = invalid
                context = self.service.load_context()
                result = self.service.run(self.request)
                self.assertFalse(context.ready)
                self.assertFalse(result.ok)
                self.assertIn("未定义有效的板框外形", context.error_message)
                self.assertEqual(result.message, context.error_message)
        self.calls.com.assert_not_called()

    def test_no_matching_layers_produces_clear_error(self):
        self.names = ("gtl", "gbl")
        context = self.service.load_context()
        self.assertFalse(context.ready)
        self.assertIn("未命中任何目标图层", context.error_message)
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(result.skipped_layers, ("f01", "t", "b", "ct", "cb", "ym-1", "ym-2", "gko", "mk"))
        self.calls.com.assert_not_called()

    def test_conflicts_block_every_layer_even_with_another_valid_drill(self):
        for names, types, conflict in (
            (["F01", "pth", "t"], ["signal", "drill", "signal"], "F01"),
            (["f01", "t"], ["document", "signal"], "f01"),
            (["mk", "pth", "t"], ["drill", "drill", "signal"], "mk"),
            (["f01", "MK"], ["drill", "drill"], "MK"),
            (["f01", "GKO", "t"], ["drill", "drill", "signal"], "GKO"),
            (["pth", "ct", "t"], ["drill", "drill", "signal"], "ct"),
        ):
            with self.subTest(names=names), patch("xytd_cam.modules.add_mark_smt.logger"):
                self.matrix = {"gROWname": names, "gROWlayer_type": types}
                context = self.service.load_context()
                self.assertFalse(context.ready)
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertEqual(result.message, context.error_message)
                self.assertIn(conflict, result.message)
                self.assertIn("drill", result.message)
                self.assertEqual((result.total_features, result.written_layers), (0, ()))
        self.calls.com.assert_not_called()

    def test_valid_fallback_drill_writes_only_four_holes_and_outline_keeps_both_sets(self):
        self.matrix = {"gROWname": ["pth", "npth", "mk"], "gROWlayer_type": ["Drill", "drill", "document"]}
        result = self.service.run(replace(self.request, edge_side="top_bottom"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.written_layers, result.total_features), (("pth", "mk"), 12))
        pads = [(c.kwargs["symbol"], c.kwargs["x"], c.kwargs["y"]) for c in self.calls.com.call_args_list
                if c.args[0] == "add_pad"]
        smt = [("r2000", "2.5", "2.5"), ("r2000", "2.5", "632.5"),
               ("r2000", "237.5", "632.5"), ("r2000", "237.5", "2.5")]
        self.assertEqual(pads, smt * 2 + [("r1000", "7.5", "2.5"), ("r1000", "7.5", "632.5"),
                                          ("r1000", "232.5", "632.5"), ("r1000", "227.5", "2.5")])

    def test_missing_ambiguous_or_unreadable_layer_types_never_open_step(self):
        for matrix in (
            {"gROWname": ["f01", "t"]},
            {"gROWname": ["f01", "t"], "gROWlayer_type": ["drill"]},
            {"gROWname": ["f01", "t"], "gROWlayer_type": ["", "signal"]},
            {"gROWname": ["f01", "t"], "gROWlayer_type": ["drill", " "]},
            {"gROWname": ["other", "pth"], "gROWlayer_type": ["", "drill"]},
            {"gROWname": ["F01", "f01"], "gROWlayer_type": ["drill", "signal"]},
        ):
            with self.subTest(matrix=matrix):
                self.matrix = matrix
                with patch("xytd_cam.modules.add_mark_smt.logger"):
                    context = self.service.load_context()
                self.assertFalse(context.ready)
                self.assertTrue(context.error_message)
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertEqual(result.message, context.error_message)
                self.assertEqual(result.total_features, 0)
        self.calls.com.assert_not_called()

    def test_drill_target_change_during_step_open_stops_before_writes(self):
        self.matrix = {"gROWname": ["pth", "npth", "t"], "gROWlayer_type": ["drill", "drill", "signal"]}

        def switch_drill(command, **params):
            if command == "open_entity":
                self.matrix["gROWlayer_type"][0] = "document"
            return self.com_reply(command, **params)

        self.calls.com.side_effect = switch_drill
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("变化", result.message)
        self.assertEqual(result.total_features, 0)
        self.assertEqual(self.calls.com.call_args_list, [call("open_entity", name="set", type="step",
                                                              iconic="no", job="board")])

    def test_step_switch_stops_mark_writes_and_cross_page_cleanup(self):
        for after, count in (("open_entity", 0), ("cur_atr_reset", 0), ("add_pad", 1),
                             ("add_text", 13), ("add_line", 77)):
            active = ("board", "set")
            foreign = []

            def switch(command, **params):
                nonlocal active
                if active[1] == "edit" and not command.startswith("get_"):
                    foreign.append(command)
                if command == after:
                    active = ("board", "edit")
                return self.com_reply(command, **params)

            with self.subTest(after=after), self.assertLogs("xytd_cam", "ERROR"):
                self.units = "inch"
                self.calls.com.side_effect = switch
                self.calls.get_active_context.side_effect = lambda *, live=False: active if live else ("board", "set")
                result = self.service.run(self.request)
                self.assertEqual((result.ok, result.total_features), (False, count), result.message)
                if after == "add_line":
                    self.assertEqual(result.written_layers, _NAMES[:-1])
                    self.assertEqual(sum(c.args[0] == "add_line" for c in self.calls.com.call_args_list), 1)
                self.assertEqual(foreign, [], "切页后不得向新页面写图、重置属性、图层或单位")

    def test_conflict_after_a_valid_preview_blocks_all_layers(self):
        self.assertTrue(self.service.load_context().ready)
        self.matrix = {"gROWname": ["f01", "t", "mk"], "gROWlayer_type": ["drill", "signal", "drill"]}
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("mk", result.message)
        self.calls.com.assert_not_called()

    def test_missing_drill_is_still_skipped_when_no_conflict_exists(self):
        self.names = ("gko",)
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.written_layers, result.total_features), (("gko",), 12))
        self.assertIn("f01", result.skipped_layers)

    def test_disabled_frame_keeps_all_eight_gko_pads(self):
        self.names = ("gko",)
        result = self.service.run(replace(self.request, add_gko_frame=False))
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.written_layers, result.total_features), (("gko",), 8))
        features = [c for c in self.calls.com.call_args_list if c.args[0].startswith("add_")]
        self.assertEqual([(c.args[0], c.kwargs["symbol"]) for c in features],
                         [("add_pad", "r2000")] * 4 + [("add_pad", "r1000")] * 4)

    def test_uppercase_gko_uses_matrix_name_and_offset_profile(self):
        self.names = ("GKO",)
        self.profile = profile((-10.25, 20, 229.75, 655))
        self.assertEqual([t.layer_name for t in resolve_targets([LayerMeta("GKO")]) if t.add_frame], ["GKO"])
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.written_layers, result.total_features), (("GKO",), 12))
        self.calls.com.assert_any_call("work_layer", name="GKO")
        lines = [c.kwargs for c in self.calls.com.call_args_list if c.args[0] == "add_line"]
        self.assertEqual([(p["xs"], p["ys"], p["xe"], p["ye"]) for p in lines], [
            ("-10.25", "20", "229.75", "20"), ("229.75", "20", "229.75", "655"),
            ("229.75", "655", "-10.25", "655"), ("-10.25", "655", "-10.25", "20"),
        ])

    def test_unconfirmed_units_or_snapshot_cannot_write_any_layer(self):
        for failed in ("get_units", "units", "get_work_layer", "get_affect_layer", "get_disp_layers"):
            def fail(command, **params):
                if command == failed:
                    return ("0", "") if command == "units" else ("1", "failed")
                return self.com_reply(command, **params)

            with self.subTest(failed=failed), patch("xytd_cam.modules.add_mark_smt.logger"):
                self.calls.com.reset_mock()
                self.calls.com.side_effect = fail
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertEqual(result.total_features, 0)
                self.assertEqual(self.units, "inch")
                self.assertFalse(any(c.args[0] in ("clear_layers", "add_pad", "add_text", "add_line")
                                     for c in self.calls.com.call_args_list))

    def test_resolve_context_and_info_errors_return_context(self):
        self.calls.resolve_context.side_effect = RuntimeError("当前没有打开 Step")
        with self.assertLogs("xytd_cam.modules.add_mark_smt", "ERROR"):
            context = self.service.load_context()
        self.assertEqual((context.job, context.step, context.ready, context.error_message),
                         ("", "", False, "当前没有打开 Step"))
        self.calls.resolve_context.side_effect = None
        self.calls.do_info.side_effect = OSError("INFO 读取失败")
        with self.assertLogs("xytd_cam.modules.add_mark_smt", "ERROR"):
            context = self.service.load_context()
        self.assertEqual((context.job, context.step, context.ready, context.error_message),
                         ("board", "set", False, "INFO 读取失败"))

    def test_full_workflow_writes_expected_commands_symbols_and_labels(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok)
        self.assertEqual((result.written_layers, result.skipped_layers, result.total_features), (_NAMES, (), 88))
        pad_symbols = {item.kwargs["symbol"] for item in self.calls.com.call_args_list if item.args[0] == "add_pad"}
        self.assertEqual(pad_symbols, {"r1000", "r1500", "r2000", "r2500", "donut_r2000x1000", "donut_r3200x2900"})
        self.calls.aux.assert_called_once_with("set_group", group="12")
        expected = [
            call("open_entity", name="set", type="step", iconic="no", job="board"),
            call("get_units"),
            call("units", type="mm"),
            call("get_units"),
            call("get_work_layer"),
            call("get_affect_layer"),
            call("get_disp_layers"),
        ]
        for name, (_, smt, mark, labels) in zip(_NAMES, _STANDARDS):
            expected.extend((
                call("clear_layers"),
                call("affected_layer", affected="no", mode="all"),
                call("display_layer", number=1, name=name, display="yes"),
                call("work_layer", name=name),
                call("affected_layer", affected="yes", mode="single", name=name),
                call("cur_atr_reset"),
            ))
            for symbol, points in (
                (smt, (("2.5", "2.5"), ("2.5", "632.5"), ("237.5", "632.5"), ("237.5", "2.5"))),
                (mark, (("2.5", "7.5"), ("2.5", "627.5"), ("237.5", "627.5"), ("237.5", "12.5"))),
            ):
                if symbol:
                    expected.extend(call("add_pad", attributes="no", x=x, y=y, symbol=symbol, polarity="positive",
                                         angle=0, mirror="no", nx=1, ny=1, dx=0, dy=0, xscale=1, yscale=1)
                                    for x, y in points)
            if labels:
                for text, x, y in (("SMT", "1.4", "4.65"), ("M", "2", "9.01"),
                                   ("SMT", "1.4", "629.55"), ("M", "2", "624.99"),
                                   ("SMT", "236.4", "629.55"), ("M", "237", "624.99"),
                                   ("SMT", "236.4", "4.65"), ("M", "237", "14.01")):
                    size, factor = ("0.8", "0.42651") if text == "SMT" else ("1", "0.49213")
                    expected.append(call(
                        "add_text", attributes="no", type="string", x=x, y=y, text=text, x_size=size, y_size=size,
                        w_factor=factor, polarity="positive", angle=0, mirror="no", fontname="simple", ver=1,
                    ))
            if name == "gko":
                for xs, ys, xe, ye in (("0", "0", "240", "0"), ("240", "0", "240", "635"),
                                       ("240", "635", "0", "635"), ("0", "635", "0", "0")):
                    expected.append(call("add_line", attributes="no", xs=xs, ys=ys, xe=xe, ye=ye,
                                         symbol="r1", polarity="positive"))
            expected.append(call("affected_layer", affected="no", mode="all"))
        expected.extend(_RESTORE_EDITOR_CALLS)
        self.assertEqual(self.calls.com.call_args_list, expected)

    def test_disabling_labels_keeps_68_pads_and_frame(self):
        result = self.service.run(replace(self.request, include_labels=False))
        self.assertTrue(result.ok)
        self.assertEqual(result.total_features, 72)
        commands = [item.args[0] for item in self.calls.com.call_args_list]
        self.assertEqual((commands.count("add_pad"), commands.count("add_line")), (68, 4))
        self.assertNotIn("add_text", commands)

    def test_single_sided_board_skips_missing_and_refreshes_profile_at_execution(self):
        context = self.service.load_context()
        self.assertTrue(context.ready)
        self.names = ("F01", "T", "ct", "YM-1", "MK", "gbl")
        self.profile = profile((-10, 20, 230, 655))
        result = self.service.run(replace(self.request, edge_side="top_bottom"))
        self.assertTrue(result.ok)
        self.assertEqual(result.written_layers, self.names[:-1])
        self.assertEqual(result.skipped_layers, ("b", "cb", "ym-2", "gko"))
        self.assertEqual(result.total_features, 44)
        self.assertFalse(any(c.args[0] in ("add_line", "create_layer") for c in self.calls.com.call_args_list))
        self.assertEqual((result.corners[0].smt_x, result.corners[0].smt_y), (-7.5, 22.5))
        self.assertEqual(self.calls.do_info.call_count, 5)
        self.assertEqual(self.calls.do_info.call_args_list[-1],
                         call("-t matrix -e board/matrix -d ROW -p name+context+layer_type+side", units="mm"))
        texts = [item.kwargs for item in self.calls.com.call_args_list if item.args[0] == "add_text"]
        self.assertEqual([text["angle"] for text in texts], [90, 0] * 4)

    def test_invalid_request_returns_error_before_opening_step(self):
        for request, expected in ((replace(self.request, job=" "), "有效的工单"),
                                  (replace(self.request, edge_y_mm=0), "边距必须大于")):
            with self.subTest(request=request):
                result = self.service.run(request)
                self.assertFalse(result.ok)
                self.assertIn(expected, result.message)
                self.assertEqual(result.total_features, 0)
        self.calls.com.assert_not_called()

    def test_partial_layer_failure_counts_confirmed_features_and_performs_cleanup(self):
        def fail_seventh_pad(command, **params):
            if command == "add_pad" and params["symbol"] == _STANDARDS[1][1] and params["x"] == "237.5":
                return "9", "测试写入失败"
            return self.com_reply(command, **params)

        self.calls.com.side_effect = fail_seventh_pad
        with self.assertLogs("xytd_cam.modules.add_mark_smt", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual((result.written_layers, result.total_features), (("F01", "T"), 6))
        self.assertIn("测试写入失败", result.message)
        self.assertIn("F01、T，共 6 个图元，请核对", result.message)
        self.assertNotIn(call("work_layer", name="b"), self.calls.com.call_args_list)
        self.assertEqual(self.calls.com.call_args_list[-len(_RESTORE_EDITOR_CALLS):], _RESTORE_EDITOR_CALLS)

    def test_cleanup_failures_keep_counts_and_attempt_remaining_cleanup(self):
        def fail_cleanup(command, **params):
            if command == "cur_atr_reset" and self.calls.com.call_args_list.count(call("cur_atr_reset")) == 10:
                return "9", "无法重置属性"
            if command == "units" and params["type"] == "inch":
                return "12", "无法恢复单位"
            return self.com_reply(command, **params)

        self.calls.com.side_effect = fail_cleanup
        with self.assertLogs("xytd_cam.modules.add_mark_smt", "ERROR"), self.assertLogs(
            "xytd_cam.core.genesis_client", "ERROR",
        ):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual((result.written_layers, result.total_features), (_NAMES, 88))
        for message in ("收尾失败", "无法重置属性", "无法恢复单位", "共 88 个图元"):
            self.assertIn(message, result.message)
        expected = _RESTORE_EDITOR_CALLS[:-1]  # 恢复命令已明确失败，无需回读。
        self.assertEqual(self.calls.com.call_args_list[-len(expected):], expected)

    def test_ignored_unit_restore_keeps_confirmed_counts_without_success(self):
        def ignore_restore(command, **params):
            if command == "units" and params["type"] == "inch":
                return "0", ""
            return self.com_reply(command, **params)

        self.calls.com.side_effect = ignore_restore
        with self.assertLogs("xytd_cam", "ERROR"):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("恢复 Genesis 单位", result.message)
        self.assertEqual((result.written_layers, result.total_features), (_NAMES, 88))
        self.assertEqual(self.calls.com.call_args_list[-2:], [call("units", type="inch"), call("get_units")])
