"""用 mb 和 mb+4 的五点位置，在内存中验证全层平移和框线重绘。"""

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

    def record(self):
        if self.xe is None:
            return f"#P {self.x} {self.y} {self.symbol} {self.polarity} 0 0"
        return f"#L {self.x} {self.y} {self.xe} {self.ye} {self.symbol} {self.polarity} 0"

    def inside(self, xmin, ymin, xmax, ymax):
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
            self.lines_only = False
        elif command == "filter_set":
            self.lines_only = params.get("feat_types") == "line"
        elif command == "sel_clear_feat":
            self.selected = []
        elif command == "filter_area_strt":
            self.box = []
        elif command == "filter_area_xy":
            self.box.extend((float(params["x"]), float(params["y"])))
        elif command == "filter_area_end":
            self.assertEqual((params["inside_area"], params["intersect_area"]), ("yes", "no"))
            self.selected.extend((name, item) for name in self.affected_layers for item in self.layers[name]
                                 if (not self.lines_only or item.xe is not None) and item.inside(*self.box))
        elif command == "get_select_count":
            return "0", str(len(self.selected))
        elif command == "sel_move":
            self.assertCountEqual(self.affected_layers, self.layer_names)
            self.assertEqual(float(params["dx"]), 0)
            dy = float(params["dy"])
            for name, item in self.selected:
                if name == self.unmoved_top_layer and item.y == item.ye:
                    continue
                items = self.layers[name]
                items[items.index(item)] = item._replace(y=item.y + dy, ye=None if item.ye is None else item.ye + dy)
        elif command == "sel_delete":
            self.assertEqual(len(self.selected), 1)
            name, item = self.selected.pop()
            self.assertEqual((self.work_layer, self.affected_layers), (name, (name,)))
            self.layers[name].remove(item)
        elif command == "add_line":
            self.assertEqual(self.affected_layers, (self.work_layer,))
            coords = [float(params[key]) for key in ("xs", "ys", "xe", "ye")]
            self.layers[self.work_layer].append(Feature(params["symbol"], *coords, params["polarity"][0].upper()))
        return super()._com(command, **params)

    def test_unconfirmed_mm_stops_template_move_and_redraw(self):
        self._template(350, 2.5)
        self.calls.com.side_effect = lambda cmd, **params: (
            ("0", "") if cmd == "units" else self._com(cmd, **params)
        )
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("未切换到 mm", result.message)
        self.assertEqual(self.write_layers, [])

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
