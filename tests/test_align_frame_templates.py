"""用 mb 和 mb+4 的五点位置，在内存中验证全层平移和框线重绘。"""

from dataclasses import replace
from typing import NamedTuple, Optional

if __package__:
    from .test_align_frame import AlignFrameFixture, limits
else:
    from test_align_frame import AlignFrameFixture, limits


class Feature(NamedTuple):
    symbol: str
    x: float
    y: float
    xe: Optional[float] = None
    ye: Optional[float] = None
    polarity: str = "P"
    text_width: float = 0.0

    def record(self):
        if self.symbol.startswith("text"):
            return f"#T {self.x} {self.y} simple P {self.symbol[4]} 2 4 .4 '{self.symbol[5:]}' 1"
        if self.xe is None:
            return f"#P {self.x} {self.y} {self.symbol} {self.polarity} 0 0"
        return f"#L {self.x} {self.y} {self.xe} {self.ye} {self.symbol} {self.polarity} 0"

    def inside(self, xmin, ymin, xmax, ymax, *, intersect=False):
        if self.symbol.startswith("text"):
            right = self.x + self.text_width
            return ymin <= self.y <= ymax and (
                self.x <= xmax and right >= xmin if intersect else xmin <= self.x and right <= xmax)
        # 模拟 inside_area=yes、intersect_area=no，粗线必须完整落入选区。
        radius = float(self.symbol[1:]) / 2000
        points = [(self.x, self.y)]
        if self.xe is not None:
            points.append((self.xe, self.ye))
        return all(xmin + radius <= x <= xmax - radius and ymin + radius <= y <= ymax - radius
                   for x, y in points)


def holes(symbol, height, inset):
    return [Feature(symbol, x, inset) for x in (2.5, 15.5, 247.5)] + [
        Feature(symbol, x, height - inset) for x in (2.5, 247.5)]


def frame(symbol, height):
    return [Feature(symbol, 250, height, 0, height), Feature(symbol, 0, height, 0, 0),
            Feature(symbol, 0, 0, 250, 0), Feature(symbol, 250, 0, 250, height)]


class TemplateAlignmentTests(AlignFrameFixture):
    def _template(self, height, inset, frames=()):
        self.layers = {
            "f01": holes("r2010", height, inset),
            "gko": holes("r2000", height, inset),
            "gtl": [Feature("r50", 35, 0, 35, height)],
            "document": [Feature("r100", -900, height + 15, -890, height + 15)],
        }
        for name, symbol in frames:
            self.layers.setdefault(name, []).extend(frame(symbol, height))
        self.layer_names = list(self.layers)
        self.layer_contexts = ["misc" if name in ("document", "0") else "board" for name in self.layers]
        self.layer_types = ["drill" if name == "f01" else "document" for name in self.layers]
        self.text_only = False
        self.unmoved_right_layer = None
        self.moves = []
        self.selected = []
        self.lines_only = False
        self.wrong_selection = None
        self.unmoved_top_layer = None
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 300)

    def _info(self, args, *, units):
        if args.endswith("/document -d LIMITS"):
            y = self.layers["document"][0].y
            return limits("gLIMITS", -901, y - 1, -889, y + 1)
        return super()._info(args, units=units)

    def _features(self, args, *, units):
        self.assertEqual(units, "mm")
        name = args.split(" -d ")[0].rsplit("/", 1)[1]
        if args.endswith(" -o select"):
            if self.wrong_selection == "segment":
                return "#L 0 10 0 20 r1500 P 0"
            if self.wrong_selection == "polarity" and self.moved:
                return self.selected[0][1]._replace(polarity="N").record()
            return "\n".join(item.record() for layer, item in self.selected if layer == name)
        return "\n".join(f"#{index} {item.record()}" for index, item in enumerate(self.layers[name], 1))

    def _com(self, command, /, **params):
        if command == "filter_reset":
            self.lines_only = self.text_only = False
        elif command == "filter_set":
            self.text_only = params.get("feat_types") == "text"
            self.lines_only = params.get("feat_types") == "line"
        elif command == "sel_clear_feat":
            self.selected = []
        elif command == "filter_area_strt":
            self.box = []
        elif command == "filter_area_xy":
            self.box.extend((float(params["x"]), float(params["y"])))
        elif command == "filter_area_end":
            self.assertEqual(params["inside_area"], "yes")
            if not self.text_only:
                self.assertEqual(params["intersect_area"], "no")
            self.selected.extend((name, item) for name in self.affected_layers for item in self.layers[name]
                                 if (not self.text_only or item.symbol.startswith("text"))
                                 and (not self.lines_only or item.xe is not None)
                                 and item.inside(*self.box, intersect=params["intersect_area"] == "yes"))
        elif command == "get_select_count":
            return "0", str(len(self.selected))
        elif command == "sel_move":
            self.assertCountEqual(self.affected_layers, self.layer_names)
            dx, dy = float(params["dx"]), float(params["dy"])
            self.assertNotEqual(bool(dx), bool(dy))
            self.moves.append((dx, dy))
            if dx:
                self.assertEqual(self.box[1], float(self.profile["gPROF_LIMITSymin"]) - 15)
            for name, item in self.selected:
                if name == self.unmoved_top_layer and item.y == item.ye:
                    continue
                if name == self.unmoved_right_layer and item.x == item.xe:
                    continue
                items = self.layers[name]
                items[items.index(item)] = item._replace(
                    x=item.x + dx, y=item.y + dy, xe=None if item.xe is None else item.xe + dx,
                    ye=None if item.ye is None else item.ye + dy)
        elif command in ("sel_change_txt", "sel_break", "sel_line2pad"):
            (name, item), = self.selected
            if command == "sel_change_txt":
                updated = item._replace(symbol=item.symbol[:5] + params["text"])
            elif command == "sel_break":
                updated = Feature("r100", item.x, item.y, item.x + 1, item.y)
            else:
                updated = Feature("r100", item.x, item.y)
            self.layers[name][self.layers[name].index(item)] = updated
        elif command == "sel_delete":
            self.assertEqual(len(self.selected), 1)
            name, item = self.selected.pop()
            self.assertEqual((self.work_layer, self.affected_layers), (name, (name,)))
            self.layers[name].remove(item)
        elif command == "add_line" and params["xs"] != self.fail_redraw_x:
            self.assertEqual(self.affected_layers, (self.work_layer,))
            coords = [float(params[key]) for key in ("xs", "ys", "xe", "ye")]
            self.layers[self.work_layer].append(Feature(params["symbol"], *coords, params["polarity"][0].upper()))
        return super()._com(command, **params)

    def _assert_frame(self, name, symbol, width, height):
        edges = [item for item in self.layers[name] if item.xe is not None]
        self.assertCountEqual(edges, [Feature(symbol, width, height, 0, height),
                                      Feature(symbol, 0, height, 0, 0),
                                      Feature(symbol, 0, 0, width, 0),
                                      Feature(symbol, width, 0, width, height)])

    def test_mb_width_and_combined_moves_keep_spares_and_process_text(self):
        for height in (350, 645):
            with self.subTest(height=height):
                self._template(350, 2.5, [("mk", "r50.8"), ("t", "r50"), ("b", "r50"), ("ct", "r50")])
                self.layers["ct"] = [Feature("text0JOB-FK", 143.6, 348)]
                self.spec_layers = ("t", "b")
                for name, x, orientation in (("t", 71, 0), ("b", 174, 4)):
                    self.layers[name].append(Feature(f"text{orientation}250*350*8PCS/PNL", x, 4))
                spares = [Feature("r2000", 220, -78), Feature("r100", 190, -78, 220, -78)]
                self.layers["document"].extend(spares)
                self.profile = limits("gPROF_LIMITS", 0, 0, 260, height)
                ctx = self.service.load_context()
                self.assertFalse(ctx.already_aligned)
                self.assertEqual((ctx.template_width, ctx.template_xmax, ctx.delta_x, ctx.horizontal_line_count),
                                 (250, 250, 10, 6))
                result = self.service.run(replace(self.request, pcs_count=12))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.moves, [(10, 0)] + ([(0, 295)] if height == 645 else []))
                self.assertEqual((result.stretched_horizontal_lines, result.stretched_lines),
                                 (6, 6 if height == 645 else 0))
                self.assertEqual(self.layers["document"][1:], spares)
                self.assertIn(Feature("r2010", 257.5, height - 2.5), self.layers["f01"])
                self.assertIn(Feature("r2010", 2.5, 2.5), self.layers["f01"])
                self._assert_frame("mk", "r50.8", 260, height)
                self.assertIn(Feature(f"text0260*{height}*12PCS/PNL", 71, 4), self.layers["t"])
                self.assertIn(Feature(f"text4260*{height}*12PCS/PNL", 174, 4), self.layers["b"])
                self.assertEqual(self.layers["ct"], [Feature("r100", 143.6, height - 2)])

    def test_mb4_round_trip_six_frames_and_targets(self):
        frames = list(zip(("0", "gko", "2", "3", "t", "b"), ("r9.906", "r50", "r100", "r150", "r1500", "r60")))
        self._template(250, 3.5, frames)
        self.layers["gtl"].extend([Feature("r3000", 50, 10), Feature("r3000", 200, 10),
                                   Feature("r1200", 244.25, 125.0149), Feature("text0ABC", 71, 5)])
        for width, height in ((260, 600), (250, 200)):
            self.profile = limits("gPROF_LIMITS", 0, 0, width, height)
            result = self.service.run(self.request)
            self.assertTrue(result.ok, result.message)
            self.assertEqual((result.stretched_horizontal_lines, result.stretched_lines), (12, 12))
            for name, symbol in frames:
                self._assert_frame(name, symbol, width, height)
            self.assertEqual(self.layers["gtl"][1:3], [Feature("r3000", 50, 10), Feature("r3000", width - 50, 10)])
            self.assertAlmostEqual(self.layers["gtl"][3].x, width - 5.75)
            self.assertAlmostEqual(self.layers["gtl"][3].y, height - 124.9851)
            self.assertEqual(self.layers["gtl"][4], Feature("text0ABC", 71, 5))
            self.assertTrue(self.service.load_context().already_aligned)

    def test_long_fk_crossing_cut_stays_fixed_on_width_round_trip(self):
        self._template(350, 2.5, [("mk", "r50")])
        self.spec_layers = ()
        long_fk = Feature("text02S43484A0 ym-1 -FK", 143.6, 348, text_width=210 - 143.6)
        self.layers["gtl"].append(long_fk)
        for width in (260, 250):
            self.profile = limits("gPROF_LIMITS", 0, 0, width, 350)
            result = self.service.run(self.request)
            self.assertTrue(result.ok, result.message)
            self.assertIn(long_fk, self.layers["gtl"])
            self._assert_frame("mk", "r50", width, 350)
        self.assertEqual(self.moves, [(10, 0), (-10, 0)])

    def test_right_side_text_blocks_width_move_even_without_text_scan(self):
        self._template(350, 2.5)
        self.profile = limits("gPROF_LIMITS", 0, 0, 260, 350)
        self.layers["gtl"].append(Feature("text0RIGHT", 200, 348, text_width=10))
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("文字", result.message)
        self.assertEqual(self.write_layers, [])

    def test_unsafe_width_changes_stop_before_opening(self):
        for left, width, extra, message in (
            (1, 260, [], "左边界"), (0, 110, [], "左侧固定区域"), (0, 99, [], "100 mm"),
            (0, 260, [Feature("r50", 196, 30, 198, 30)], "跨越 X"),
            (0, 260, [Feature("r50", 196, 30, 198, 40)], "跨越 X"),
            (0, 240, [Feature("text0ABC", 190, 5)], "文字"),
        ):
            with self.subTest(message=message):
                self._template(350, 2.5)
                self.spec_layers = ()
                self.layers["gtl"].extend(extra)
                self.profile = limits("gPROF_LIMITS", left, 0, width, 350)
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertIn(message, result.message)
                self.assert_no_editor_changes()

    def test_horizontal_preflight_and_last_right_side_verification_stop_deletion(self):
        self._template(350, 2.5, [("mk", "r50"), ("t", "r100")])
        self.profile = limits("gPROF_LIMITS", 0, 0, 260, 645)
        self.wrong_selection = "segment"
        self.assertFalse(self.service.run(self.request).ok)
        self.assertEqual(self.write_layers, [])
        self.wrong_selection = None
        self.unmoved_right_layer = "t"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("右竖框线", result.message)
        self.assertIn("dx=+10", result.message)
        self.assertEqual((result.delta_x, result.delta_y, result.stretched_horizontal_lines), (10, 0, 0))
        self.assertEqual([cmd for cmd, *_ in self.write_layers], ["sel_move"])

    def test_partial_horizontal_redraw_reports_progress_and_blocks_retry(self):
        self._template(350, 2.5, [("mk", "r50")])
        self.profile = limits("gPROF_LIMITS", 0, 0, 260, 645)
        self.fail_redraw_x = "260"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual((result.delta_x, result.delta_y, result.stretched_horizontal_lines), (10, 0, 1))
        self.assertIn("未自动重试", result.message)
        self.assertIn("未闭合", self.service.load_context().error_message)
        self.assertEqual(self.moves, [(10, 0)])

    def test_vertical_preflight_after_width_move_uses_new_right_edge(self):
        self._template(350, 2.5, [("mk", "r1500")])
        self.profile = limits("gPROF_LIMITS", 0, 0, 260, 645)
        self.layers["mk"].append(Feature("r100", 249.5, 10, 249.5, 20))
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("X=260", result.message)
        self.assertEqual((result.delta_x, result.delta_y, result.stretched_horizontal_lines), (10, 0, 2))
        self.assertEqual(self.moves, [(10, 0)])

    def test_unconfirmed_mm_stops_template_move_and_redraw(self):
        self._template(350, 2.5)
        self.calls.com.side_effect = lambda cmd, **params: (
            ("0", "") if cmd == "units" else self._com(cmd, **params)
        )
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("未切换到 mm", result.message)
        self.assertEqual(self.write_layers, [])

    def test_same_layers_and_count_on_another_page_block_first_move_and_restore(self):
        for style, width in (("mb", 250), ("mb", 260), ("no_mk", 250), ("mb4", 250), ("mb4", 260)):
            with self.subTest(style=style, width=width):
                frames = [("mk", "r50.8")] if style == "mb" else []
                if style == "mb4":
                    frames = [(n, "r9.906" if n in ("0", "gko") else "r1500")
                              for n in ("0", "gko", "2", "3", "t", "b")]
                self._template(250 if style == "mb4" else 350, 3.5 if style == "mb4" else 2.5, frames)
                self.profile = limits("gPROF_LIMITS", 0, 0, width, 300)
                self.work_layer, self.affected_layers = self.original_editor_state
                self.units = "inch"
                page = "pnl"
                after_switch = []

                def active(*, live):
                    self.assertTrue(live)
                    return "board", page

                def switch(command, **params):
                    nonlocal page
                    if page == "other":
                        after_switch.append(command)
                    response = self._com(command, **params)
                    if (command == "get_select_count" and self.selected and not self.text_only
                            and len(self.affected_layers) > 1):
                        page = "other"
                    return response

                self.client.get_active_context.side_effect = active
                self.calls.com.side_effect = switch
                with self.assertLogs(level="ERROR"):
                    result = self.service.run(self.request)
                self.assertEqual(page, "other")
                self.assertEqual((result.ok, result.delta_x, result.delta_y), (False, 0, 0))
                self.assertIn("board/other", result.message)
                self.assertIn("board/pnl", result.message)
                self.assertEqual(self.write_layers, [])
                self.assertLessEqual(set(after_switch), {"get_work_layer", "get_affect_layer", "get_units"})

    def test_mb_five_points_without_mk_or_any_frame_moves_auxiliary_features(self):
        self._template(350, 2.5)
        ctx = self.service.load_context()
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual((ctx.template_height, ctx.delta_y, ctx.all_layer_count), (350, -50, 4))
        self.assertEqual(ctx.frame_layers, ())
        self.assertCountEqual(ctx.reference_layers, ("f01", "gko"))
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([cmd for cmd, *_ in self.write_layers], ["sel_move"])
        self.assertEqual(self.layers["f01"], holes("r2010", 300, 2.5))
        self.assertEqual(self.layers["gko"], holes("r2000", 300, 2.5))
        self.assertEqual(self.layers["document"], [Feature("r100", -900, 315, -890, 315)])
        self.assertEqual(self.layers["gtl"], [Feature("r50", 35, 0, 35, 350)])

    def test_mb4_six_frames_retain_their_own_widths_and_directions_across_readjustments(self):
        frames = [(name, "r9.906" if name in ("0", "gko") else "r1500")
                  for name in ("0", "gko", "2", "3", "t", "b")]
        self._template(250, 3.5, frames)
        ctx = self.service.load_context()
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual(ctx.template_height, 250)
        self.assertCountEqual(ctx.frame_layers, dict(frames))
        self.assertEqual(len(ctx.vertical_lines), 12)
        for target, delta in ((200, -50), (600, 400), (600, 0), (250, -350)):
            with self.subTest(target=target, delta=delta):
                self.profile = limits("gPROF_LIMITS", 0, 0, 250, target)
                self.write_layers.clear()
                result = self.service.run(self.request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual((result.delta_y, result.stretched_lines), (delta, 12 if delta else 0))
                if not delta:
                    self.assertEqual(self.write_layers, [])
                self.assertEqual(self.layers["f01"], holes("r2010", target, 3.5))
                for name, symbol in frames:
                    pads = holes("r2000", target, 3.5) if name == "gko" else []
                    self.assertCountEqual(self.layers[name], pads + frame(symbol, target))
                self.assertEqual(self.layers["gtl"], [Feature("r50", 35, 0, 35, 250)])

    def _check_hole_groups(self, layer, height, upper, lower, targets):
        self.layer_names.append(layer)
        self.layer_types.append("drill" if layer == "f02" else "document")
        self.layer_contexts.append("board")
        self.layers[layer] = upper + lower
        for target in targets:
            with self.subTest(layer=layer, target=target):
                self.profile = limits("gPROF_LIMITS", 0, 0, 250, target)
                result = self.service.run(self.request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(len(self.layers[layer]), len(upper) + len(lower))
                for i, (original, current) in enumerate(zip(upper + lower, self.layers[layer])):
                    self.assertEqual(current.symbol, original.symbol)
                    self.assertAlmostEqual(current.x, original.x, places=6)
                    if i < len(upper):
                        self.assertAlmostEqual(target - current.y, height - original.y, places=6)
                    else:
                        self.assertAlmostEqual(current.y, original.y, places=6)

    def test_mb4_moving_group_includes_holes_straddling_the_original_midline(self):
        self._template(250, 3.5)
        upper = [Feature("r1200", x, y) for x in (5.75, 7.25)
                 for y in (125.0149, 128.0149, 131.0149, 134.0149)]
        lower = [Feature("r1200", x, y) for x in (5.75, 7.25)
                 for y in (52.4619, 55.4619, 58.4619, 61.4619)]
        self._check_hole_groups("f02", 250, upper, lower, (200, 600, 250))

    def test_mb_top_holes_below_the_new_midline_follow_subsequent_adjustments(self):
        self._template(350, 2.5)
        upper = [Feature("r3000", 2.7457, 197.2878), Feature("r3000", 246.9331, 202.2878)]
        lower = [Feature("r3000", 2.7457, 82.2878), Feature("r3000", 246.9331, 87.2878)]
        self._check_hole_groups("ct", 350, upper, lower, (260, 600, 350))

    def test_middle_group_would_cross_fixed_group_stops_before_opening_editor(self):
        self._template(350, 2.5, [("mk", "r50.8")])
        self.layers["gtl"].extend(Feature("r3000", 2.7457, y) for y in (82.2878, 197.2878))
        self.profile = limits("gPROF_LIMITS", 0, 0, 250, 200)
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("底部固定区域", result.message)
        self.assert_no_editor_changes()

    def test_mismatched_frame_height_or_style_stops_before_moving(self):
        self._template(250, 3.5, [("t", "r1500")])
        for height, symbol in ((251, "r1500"), (250, "r100")):
            with self.subTest(height=height, symbol=symbol):
                edges = frame("r1500", height)
                edges[1] = edges[1]._replace(symbol=symbol)
                self.layers["t"] = edges
                result = self.service.run(self.request)
                self.assertFalse(result.ok)
                self.assertIn("t 层", result.message)
                self.assert_no_editor_changes()

    def test_negative_origin_and_five_point_frame_without_mk(self):
        self._template(350, 2.5, [("gko", "r50.8")])
        for name in ("f01", "gko"):
            self.layers[name] = [
                item._replace(x=item.x - 10, y=item.y - 20,
                              xe=None if item.xe is None else item.xe - 10,
                              ye=None if item.ye is None else item.ye - 20)
                for item in self.layers[name]
            ]
        self.profile = limits("gPROF_LIMITS", -10, -20, 240, 280)
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((result.delta_y, result.stretched_lines), (-50, 2))
        self.assertIn(Feature("r50.8", -10, 280, -10, -20), self.layers["gko"])
        self.assertTrue(self.service.load_context().already_aligned)

    def test_conflicting_five_point_heights_block_writes(self):
        self._template(350, 2.5)
        self.layers["gko"] = holes("r2000", 360, 2.5)
        self.assertFalse(self.service.load_context().ready)
        self.assertFalse(self.service.run(self.request).ok)
        self.assertEqual(self.write_layers, [])

    def test_five_points_do_not_authorize_deleting_an_isolated_mk_side(self):
        self._template(350, 2.5)
        line = Feature("r50", 0, 0, 0, 350)
        self.layer_names.append("mk")
        self.layer_types.append("document")
        self.layer_contexts.append("misc")
        self.layers["mk"] = [line]
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([cmd for cmd, *_ in self.write_layers], ["sel_move"])
        self.assertEqual(self.layers["mk"], [line])

    def test_four_corners_and_unrelated_hole_cannot_identify_a_template(self):
        self._template(350, 2.5)
        self.layers["gko"].pop(1)
        self.layers["f01"][1] = Feature("r1000", 15.5, 2.5)
        self.assertFalse(self.service.run(self.request).ok)
        self.assertEqual(self.write_layers, [])

    def test_wrong_selected_segment_blocks_move_even_when_count_is_one(self):
        self._template(250, 3.5, [("t", "r1500")])
        self.wrong_selection = "segment"
        self.assertFalse(self.service.run(self.request).ok)
        self.assertTrue(any(args[0].endswith(" -o select") for args, _ in self.calls.features.call_args_list))
        self.assertEqual(self.write_layers, [])

    def test_nearby_short_line_in_wide_frame_selection_aborts_before_any_write(self):
        self._template(250, 3.5, [("gko", "r9.906"), ("t", "r1500")])
        self.layers["t"].append(Feature("r100", 249.5, 10, 249.5, 20))
        self.assertFalse(self.service.run(self.request).ok)
        self.assertEqual(self.write_layers, [])

    def test_duplicate_side_of_complete_frame_blocks_move(self):
        self._template(250, 3.5, [("t", "r1500")])
        self.layers["t"].append(Feature("r1500", 0, 250, 0, 0))
        self.assertFalse(self.service.load_context().ready)
        self.assertFalse(self.service.run(self.request).ok)
        self.assertEqual(self.write_layers, [])

    def test_polarity_changed_after_preflight_blocks_delete(self):
        self._template(250, 3.5, [("t", "r1500")])
        self.wrong_selection = "polarity"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(result.delta_y, 50)
        self.assertEqual([cmd for cmd, *_ in self.write_layers], ["sel_move"])

    def test_unmoved_top_on_last_frame_blocks_delete_on_all_layers(self):
        self._template(250, 3.5, [("gko", "r9.906"), ("t", "r1500")])
        self.unmoved_top_layer = "t"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(result.delta_y, 50)
        self.assertEqual([cmd for cmd, *_ in self.write_layers], ["sel_move"])
        self.assertCountEqual(self.layers["t"], frame("r1500", 250))
