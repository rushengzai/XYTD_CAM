"""刀具表、取整及间距预演的回归用例。"""

from __future__ import annotations

from unittest.mock import patch

from xytd_cam.modules.slot_add_one import SlotAddOneService
from xytd_cam.modules.drill.table import read_tool_rows
from xytd_cam.modules.drill.resize import Hole, clearances, find_min_gap_place, select_safe, write_order
from xytd_cam.modules.drill.resize import (
    COMPENSATION_GRID_UM, DrillResizeService, compensated_size, needs_compensation,
    plan_compensation,
)
from xytd_cam.contracts import (
    DrillAnalysisResult, DrillClearance, DrillResizeContext, DrillResizeLayerInfo, DrillResizePick,
    DrillResizeRequest, LayerMeta, SlotAddOneRequest, SlotTool,
)

if __package__:
    from .drill_fakes import CheckedCase, CheckedGenesis, _tool
else:
    from drill_fakes import CheckedCase, CheckedGenesis, _tool


class DrillTableRegressionTests(CheckedCase):
    def _batch(self, slot):
        client = CheckedGenesis()
        layers = ("f01", "1.txt")
        for name in layers:
            client.tables[name] = [
                _tool("slot" if slot else "hole", 321, 300, num=7, count=5, slot_len="123.45"),
                _tool("hole", 400, 400, num=23, count=3, type_="non_plated"),
            ]
        if slot:
            service = SlotAddOneService(client)
            request = SlotAddOneRequest("JobX", "edit", layers)
        else:
            service = DrillResizeService(client)
            request = DrillResizeRequest("JobX", "edit", tuple(DrillResizePick(name, 7) for name in layers),
                                         service.load_context().snapshot)
        preview = {name: service.load_tools("JobX", "edit", name) for name in layers}
        return client, service, request, preview

    def test_each_tool_keeps_its_preview_and_changes_only_the_planned_diameter(self):
        for slot, target in ((True, 323), (False, 300)):
            with self.subTest(slot=slot):
                client, service, request, preview = self._batch(slot)
                self.assertEqual(preview["f01"][0].new_drill_size_um, 323 if slot else 0)
                original = read_tool_rows(client, "JobX", "edit", "f01")
                self.assertEqual([row.tool.number for row in original], [7, 23])
                self.assertEqual(original[0].tool.drill_size_um, 321)
                result = service.apply(request, preview=preview)
                self.assertTrue(result.ok, result.message)
                self.assertEqual((result.layers, result.changed), (("f01", "1.txt"), 2))
                for layer in result.layers:
                    rows = read_tool_rows(client, "JobX", "edit", layer)
                    self.assertEqual(rows[1], original[1])
                    self.assertEqual(rows[0].tool.drill_size_um, target)
                    self.assertEqual((rows[0].count, rows[0].slot_len), (5, "123.45"))
                self.assertTrue(all(arg.endswith(" -d TOOL") for arg in client.info_args))
                self.assertEqual(client.units, "inch")

    def test_second_layer_drift_lost_reply_and_bad_readback_have_distinct_results(self):
        for slot in (True, False):
            for phase, sets, confirmed in (("写前复核", 1, 1), ("写入结果未知", 2, 1), ("写后复核", 2, 2)):
                with self.subTest(slot=slot, phase=phase):
                    client, service, request, preview = self._batch(slot)
                    com = client.com

                    def interfere(command, **params):
                        reply = com(command, **params)
                        if command == "tools_set":
                            if params["layer"] == "f01" and phase == "写前复核":
                                client.tables["1.txt"][0]["bit"] = "other"
                            if params["layer"] == "1.txt":
                                if phase == "写入结果未知":
                                    raise EOFError("lost")
                                client.tables["1.txt"][0]["count"] = "9"
                        return reply

                    client.com = interfere
                    result = service.apply(request, preview=preview)
                    self.assertFalse(result.ok)
                    self.assertIn(phase, result.message)
                    self.assertIn("不要重复执行", result.message)
                    self.assertEqual(result.layers, ("f01", "1.txt")[:confirmed])
                    self.assertEqual((result.changed, len(result.details)), (1, 1))
                    self.assertEqual(client.command_names().count("tools_set"), sets)
                    self.assertEqual(client.command_names().count("tools_tab_reset"), sets)
                    self.assertEqual(client.units, "inch")


class DrillResizeTests(CheckedCase):
    def test_resize_window_and_service_share_compensation_and_readback(self):
        import xytd_cam.modules.drill.table as drill_table
        from xytd_cam.ui.tools import drill_resize_cards, drill_resize_rows, drill_resize_window

        self.assertIs(drill_resize_window.plan_compensation, plan_compensation)
        self.assertIs(drill_resize_window.select_safe, select_safe)
        self.assertIs(drill_resize_window.write_order, write_order)
        self.assertIs(drill_resize_window.verify_slot_table, drill_table.verify_slot_table)
        self.assertIs(drill_resize_rows.compensated_size, compensated_size)
        self.assertIs(drill_resize_rows.needs_compensation, needs_compensation)
        for module in (drill_resize_cards, drill_resize_rows, drill_resize_window):
            self.assertIs(module.format_mm, drill_table.format_mm)

    def test_fractional_resize_uses_real_sizes_and_excludes_rout_from_snapshot(self):
        from xytd_cam.core.rpc_codec import decode_response, encode_response
        client = CheckedGenesis()
        client.layers[1] = LayerMeta("1.txt", "misc", "drill")
        client.tables["1.txt"] = [_tool("hole", 150.12, 150.12, count=71)]
        client.tables["f01"] = [_tool("hole", 250.14, 250.14, num=1), _tool("hole", 150, 150, num=2, count=59)]
        client.categories = {"pth2pth": ("PTH to PTH", 1), "pth2rout": ("PTH to Rout", 50)}
        client.snapshots[("pth2pth", 1)] = ("f01", 0.3093725, 18.2526925, 335.58)
        client.snapshots[("pth2rout", 1)] = ("gko", 0.607575, 18.9283475, 0)
        service = DrillResizeService(client)
        ctx = service.load_context()
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual(decode_response(encode_response(True, ctx))[1], ctx)
        self.assertEqual((ctx.analysis.finding_count, ctx.analysis.min_distance_um), (1, 336))
        self.assertEqual(ctx.diameters, (("f01", ((1, 250.14), (2, 150))), ("1.txt", ((1, 150.12),))))
        self.assertEqual(tuple(dict(ctx.tools_by_layer)), ("f01",))
        self.assertEqual(select_safe(ctx, {("f01", 1), ("f01", 2)})[0], {("f01", 1)})
        with self.assertRaisesRegex(ValueError, "250.14"):
            read_tool_rows(client, "JobX", "edit", "f01")
        request = DrillResizeRequest("JobX", "edit", (DrillResizePick("f01", 1),), ctx.snapshot)
        client.categories["pth2rout"] = ("PTH to Rout", "BAD")
        client.categories["via2rout"] = ("Via to Rout", 200)
        client.categories["npth2rout"] = ("NPTH to Rout", 1)
        result = service.apply(request, preview=dict(ctx.tools_by_layer))
        self.assertTrue(result.ok, result.message)
        self.assertEqual([p["category"] for cmd, p in client.commands if cmd == "chklist_res_sel_category"],
                         ["pth2pth", "pth2pth"])
        self.assertTrue(all("Rout" not in p["params"] for cmd, p in client.commands if cmd == "chklist_cupd"))
        self.assertEqual([(r["finish_size"], r["drill_size"]) for r in client.tables["f01"]],
                         [("250.14", "250"), ("150", "150")])
        self.assertEqual(client.tables["1.txt"][0]["drill_size"], "150.12")
        self.assertIn("0.25014 → 0.250", result.message)

    def test_fractional_sizes_survive_unselected_rows_and_detect_writeback_drift(self):
        for drift in (None, "finish_size", "drill_size"):
            with self.subTest(drift=drift):
                client = CheckedGenesis()
                client.tables["f01"] = [_tool("hole", 124.99, 120.13, num=7),
                                        _tool("hole", 199.97, 198.76, num=9)]
                if drift:
                    client.mutate_after_set = lambda layer, rows: rows[0].update({drift: "100.01"})
                result = self._apply(client, (DrillResizePick("f01", 7),))
                self.assertEqual(result.ok, drift is None, result.message)
                self.assertEqual(client.command_names().count("tools_set"), 1)
                if not drift:
                    self.assertEqual([(r["finish_size"], r["drill_size"]) for r in client.tables["f01"]],
                                     [("120.13", "100"), ("198.76", "199.97")])
                else:
                    self.assertIn("100.01", result.message)

    def test_fractional_clearance_uses_unrounded_dimensions_and_detects_stale_preview(self):
        client = CheckedGenesis()
        client.tables["f01"] = [_tool("hole", 250.14, 250.14, num=1, count=2)]
        client.features["f01"] = "#P 0 0 r250.14 P 1\n#P 0.34999 0 r250.14 P 1"
        service = DrillResizeService(client)
        ctx = service.load_context()
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertAlmostEqual(ctx.clearances[0].gap_um, 99.85)
        self.assertFalse(select_safe(ctx, {("f01", 1)})[0])
        client.features["f01"] = client.features["f01"].replace("0.34999", "0.35")
        ctx = service.load_context()
        self.assertEqual(select_safe(ctx, {("f01", 1)})[0], {("f01", 1)})
        client.tables["f01"][0]["drill_size"] = "250.13"
        request = DrillResizeRequest("JobX", "edit", (DrillResizePick("f01", 1),), ctx.snapshot)
        result = service.apply(request, preview=dict(ctx.tools_by_layer))
        self.assertFalse(result.ok)
        self.assertIn("已变化", result.message)
        self.assertNotIn("tools_tab_reset", client.command_names())

    def test_fractional_preview_does_not_mask_invalid_or_missing_sizes(self):
        for bad in ("", "-1.1", "NaN", "150mil", "150.00000000000000001x", "150.00000000000000001"):
            with self.subTest(bad=bad):
                client = CheckedGenesis()
                client.tables["f01"] = [_tool("hole", bad, 150.12)]
                ctx = DrillResizeService(client).load_context()
                self.assertIn("f01", ctx.unread_layers)
                self.assertIsNone(dict(ctx.diameters)["f01"])
                self.assertFalse(ctx.ready)

    def test_all_drill_diameters_reuse_board_rows_without_changing_snapshot_or_writes(self):
        client = CheckedGenesis()
        client.layers.append(LayerMeta("aux", "misc", "drill"))
        client.tables["aux"] = [_tool("hole", 91, num=5, count=1)]
        client.tables["f01"] = [
            _tool("hole", 135, 120, num=7, count=1),
            _tool("slot", 1800, num=25, count=3, slot_len="900"),
            _tool("hole", 6000, num=30, count=0),
        ]
        client.tables["1.txt"] = [_tool("hole", 10, num=33, count=0)]
        service = DrillResizeService(client)
        ctx = service.load_context()
        self.assertTrue(ctx.ready, ctx.error_message)
        self.assertEqual(ctx.diameters, (("f01", ((7, 135), (25, 1800))), ("1.txt", ()), ("aux", ((5, 91),))))
        self.assertEqual([i.name for i in ctx.layers], ["f01", "1.txt"])
        self.assertEqual(set(dict(ctx.tools_by_layer)), {"f01", "1.txt"})
        self.assertEqual(len([arg for arg in client.info_args if arg.endswith("-d TOOL")]), 3)
        self.assertNotIn("tools_tab_reset", client.command_names())
        self.assertEqual(client.units, "inch")
        client.fail_layers.add("aux")
        partial = service.load_context()
        self.assertTrue(partial.ready, partial.error_message)
        self.assertIsNone(dict(partial.diameters)["aux"])
        self.assertEqual(ctx.snapshot, partial.snapshot)
        client.info_args.clear()
        result = service.apply(DrillResizeRequest("JobX", "edit", (DrillResizePick("f01", 7),), ctx.snapshot),
                               preview=dict(ctx.tools_by_layer))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.layers, ("f01",))
        self.assertFalse(any("/aux " in arg for arg in client.info_args))
        self.assertEqual([row["drill_size"] for row in client.tables["f01"]], ["150", "1800", "6000"])

    def test_switch_during_aux_read_invalidates_both_diameters_and_snapshot(self):
        client = CheckedGenesis()
        client.layers.append(LayerMeta("aux", "misc", "drill"))
        client.tables["aux"] = [_tool("hole", 91, num=5)]
        read = client.do_info

        def switch_editor(args, units="mm"):
            result = read(args, units)
            if "/aux -d TOOL" in args:
                client.get_active_context = lambda **kwargs: ("JobX", "pnl")
            return result

        with patch.object(client, "do_info", side_effect=switch_editor):
            ctx = DrillResizeService(client).load_context()
        self.assertFalse(ctx.ready)
        self.assertFalse(ctx.snapshot)
        self.assertFalse(ctx.diameters)
        self.assertIn("已切换", ctx.error_message)

    def test_incomplete_analysis_still_reports_diameters_without_enabling_resize(self):
        client = CheckedGenesis()
        client.categories.clear()
        client.tables["1.txt"] = [_tool("hole", 125, num=10, count=1)]
        service = DrillResizeService(client)
        ctx = service.load_context()
        self.assertFalse(ctx.ready)
        self.assertFalse(ctx.snapshot)
        self.assertFalse(ctx.tools_by_layer)
        self.assertEqual(dict(ctx.diameters)["1.txt"], ((10, 125),))
        with patch.object(client, "get_active_context", return_value=("JobX", "pnl")):
            self.assertFalse(service.load_context("edit").diameters)
        self.assertNotIn("tools_tab_reset", client.command_names())

    def test_nearest_grid_and_same_diameter_preserves_numbers(self):
        self.assertEqual(COMPENSATION_GRID_UM, 50)
        self.assertEqual(compensated_size(220), 200)
        self.assertEqual(compensated_size(270), 250)
        self.assertEqual(compensated_size(125), 150)
        self.assertEqual(compensated_size(200), 200)
        self.assertTrue(needs_compensation(220))
        self.assertFalse(needs_compensation(200))

        tools = (
            SlotTool(10, "hole", 220, 220),
            SlotTool(20, "hole", 0, 2000),
            SlotTool(30, "slot", 270, 270),
        )
        planned, conflicts = plan_compensation(tools, (10,))
        self.assertEqual(conflicts, ())
        self.assertEqual(planned[0].new_drill_size_um, 200)
        self.assertTrue(planned[0].changed)
        self.assertFalse(planned[2].changed)

        for a, b in ((135, 150), (135, 145)):
            planned, errors = plan_compensation(
                (SlotTool(7, "hole", 0, a), SlotTool(26, "hole", 0, b)), (7, 26))
            self.assertEqual(errors, ())
            self.assertEqual([(t.number, t.new_drill_size_um or t.drill_size_um) for t in planned],
                             [(7, 150), (26, 150)])
        self.assertTrue(plan_compensation(tools, (30,))[1])

    def test_load_context_exposes_unread_layer_errors_instead_of_empty_table(self):
        genesis = CheckedGenesis()
        genesis.fail_layers.add("1.txt")
        context = DrillResizeService(genesis).load_context()
        self.assertFalse(context.ready)
        self.assertIn("未读全", context.error_message)
        self.assertEqual(context.unread_layers, ("1.txt",))
        self.assertIsNone(dict(context.diameters)["1.txt"])
        self.assertIn("1.txt", context.warning_message)
        tables = dict(context.tools_by_layer)
        self.assertIn("f01", tables)
        self.assertNotIn("1.txt", tables)

        genesis.fail_layers.add("f01")
        all_failed = DrillResizeService(genesis).load_context()
        self.assertFalse(all_failed.ready)
        self.assertIn("读取钻孔层刀具表失败", all_failed.error_message)

    def test_apply_preserves_all_fields_real_numbers_and_non_plated_type(self):
        genesis = CheckedGenesis()
        genesis.tables["f01"] = [
            _tool(
                "hole", 220, 220, num=10, count=33, type_="non_plated",
                min_tol="25", max_tol="25", bit="b1", user_des="npth_a",
            ),
            _tool("slot", 500, 500, num=22, count=5, type_="plated", slot_len="1250.5"),
        ]
        result = self._apply(genesis, (DrillResizePick("f01", 10),))
        self.assertTrue(result.ok, result.message)
        self.assertTrue(all("-o break_sr" not in arg for arg in genesis.info_args))
        self.assertEqual(result.changed, 1)
        self.assertEqual(genesis.tables["f01"][0]["num"], "10")
        self.assertEqual(genesis.tables["f01"][0]["drill_size"], "200")
        self.assertEqual(genesis.tables["f01"][0]["finish_size"], "220")
        self.assertEqual(genesis.tables["f01"][0]["type"], "non_plated")
        self.assertEqual(genesis.tables["f01"][0]["count"], "33")
        self.assertEqual(genesis.tables["f01"][1]["slot_len"], "1250.5")
        add_calls = [params for name, params in genesis.commands if name == "tools_tab_add"]
        self.assertEqual(add_calls[0]["num"], 10)
        self.assertEqual(add_calls[0]["type"], "nplate")
        self.assertEqual(genesis.units, "inch")

    def test_apply_aborts_entire_batch_on_unsafe_clearance_with_zero_writes(self):
        genesis = CheckedGenesis()
        genesis.tables["1.txt"] = [_tool("hole", 125, 125, num=1, count=4)]
        genesis.tables["f01"] = [_tool("hole", 135, 135, num=1, count=2)]
        genesis.features["f01"] = "#P 0 0 r135 P 1\n#P .240 0 r135 P 1"
        result = self._apply(genesis, (DrillResizePick("1.txt", 1), DrillResizePick("f01", 1)))
        self.assertFalse(result.ok)
        self.assertIn("孔距不足", result.message)
        self.assertNotIn("tools_tab_reset", genesis.command_names())
        self.assertNotIn("tools_set", genesis.command_names())
        self.assertEqual(genesis.tables["1.txt"][0]["drill_size"], "125")

    def test_apply_detects_preserved_field_corruption_after_write(self):
        genesis = CheckedGenesis()
        genesis.tables["f01"] = [
            _tool("hole", 220, 220, num=1, count=15, type_="non_plated", min_tol="10"),
        ]
        genesis.mutate_after_set = lambda _layer, rows: rows[0].__setitem__("count", "14")
        result = self._apply(genesis, (DrillResizePick("f01", 1),))
        self.assertFalse(result.ok)
        self.assertIn("加工数", result.message)
        self.assertIn("不要重复执行", result.message)

    def test_apply_rejects_stale_preview_before_writing(self):
        genesis = CheckedGenesis()
        genesis.tables["f01"] = [_tool("hole", 220, 220, num=1, count=10)]
        stale_preview = {"f01": (SlotTool(1, "hole", 220, 210),)}
        result = self._apply(genesis, (DrillResizePick("f01", 1),), stale_preview)
        self.assertFalse(result.ok)
        self.assertIn("刀具表已变化", result.message)
        self.assertNotIn("tools_set", genesis.command_names())


class ClearanceTests(CheckedCase):
    def test_compensation_requires_shrink_first_and_rejects_cyclic_order(self):
        a, b, c, d = ("a", 1), ("b", 1), ("a", 2), ("b", 2)
        tables = tuple((layer, (SlotTool(1, "hole", 200, 200), SlotTool(2, "hole", 200, 200)))
                       for layer in ("a", "b"))
        targets = {a: 240, b: 160, c: 160, d: 240}
        ctx = DrillResizeContext("j", "edit", layers=(DrillResizeLayerInfo("a"), DrillResizeLayerInfo("b")),
                                 tools_by_layer=tables, clearances=(DrillClearance(a, b, 105, "a1-b1"),
                                                                   DrillClearance(c, d, 105, "a2-b2")))
        chosen, reasons = select_safe(ctx, set(targets), targets)
        self.assertEqual((chosen, reasons), (set(targets), {}))
        self.assertEqual(write_order(ctx, {a, b}, ("a", "b"), targets), ("b", "a"))
        with self.assertRaisesRegex(ValueError, "跨层扩径与缩径相互依赖"):
            write_order(ctx, chosen, ("a", "b"), targets)

    def _context(self, sizes, edges, counts=()):
        tools = tuple(SlotTool(n, "hole", size, size) for n, size in enumerate(sizes, 1))
        return DrillResizeContext(
            "JobX", "edit", ("edit",), (DrillResizeLayerInfo("f01", len(tools), len(tools)),),
            (("f01", tools),), analysis=DrillAnalysisResult(True, "edit"), snapshot="ok",
            counts=tuple(("f01", n, c) for n, c in enumerate(counts, 1)),
            diameters=(("f01", tuple((n, size) for n, size in enumerate(sizes, 1)
                                     if not counts or counts[n - 1] > 0)),),
            clearances=tuple(DrillClearance(("f01", a), ("f01", b), gap, "xy")
                             for a, b, gap in edges))

    def test_priority_exact_boundary_and_exclusions(self):
        cases = (
            ((135, 185), 110, (1, 2), {2}),
            ((135, 185), 110, (2, 2), {1}),
            ((135, 195), 108, (999, 1), {2}),
            ((135, 185), 115, (1, 1), {1, 2}),
            ((135, 185), 114.9999, (1, 1), {1}),
            ((135, 165), 100, (1, 1), {1, 2}),
            ((110, 210), 90, (1, 1), {1, 2}),
            ((110, 210), 89, (1, 1), set()),
            ((24, 135), 120, (1, 0), set()),
        )
        for sizes, gap, counts, expected in cases:
            with self.subTest(sizes=sizes, gap=gap, counts=counts):
                ctx = self._context(sizes, [(1, 2, gap)], counts)
                selected, _ = select_safe(ctx, {("f01", 1), ("f01", 2)})
                self.assertEqual(selected, {("f01", n) for n in expected})

    def test_rejected_shrink_cascades_and_unrelated_tool_still_changes(self):
        ctx = self._context((110, 210, 310, 135), [(1, 2, 89), (2, 3, 90)])
        picked, reasons = select_safe(ctx, {("f01", n) for n in range(1, 5)})
        self.assertEqual(picked, {("f01", 4)})
        self.assertEqual(len(reasons), 3)
        self.assertIn("原稿异常", reasons[("f01", 3)])

    def test_custom_targets_and_dynamic_margin(self):
        client = CheckedGenesis()
        client.tables["f01"] = [_tool("hole", d, d, num=n, count=1) for n, d in ((1, 200), (2, 223))]
        picks = (DrillResizePick("f01", 1, 211), DrillResizePick("f01", 2, 219))
        result = self._apply(client, picks)
        self.assertTrue(result.ok, result.message)
        self.assertIn("设定目标孔径", result.message)
        self.assertEqual([t.drill_size_um for t in DrillResizeService(client).load_tools("JobX", "edit", "f01")],
                         [211, 219])
        for distance, target in ((0.38, 400), (1.5, 2700)):
            client = CheckedGenesis()
            client.tables["f01"] = [_tool("hole", 200, 200, num=1, count=2)]
            client.features["f01"] = f"#P 0 0 r200 P 1\n#P {distance} 0 r200 P 1"
            result = self._apply(client, (DrillResizePick("f01", 1, target),))
            self.assertFalse(result.ok)
            self.assertIn("孔距不足", result.message)
            self.assertNotIn("tools_set", client.command_names())

    def test_invalid_conflicting_or_unchanged_target_never_writes(self):
        for sizes in ((-1,), (200,), (0, 220), (220, 230)):
            client = CheckedGenesis()
            result = self._apply(client, tuple(DrillResizePick("f01", 1, n) for n in sizes))
            self.assertFalse(result.ok)
            self.assertNotIn("tools_set", client.command_names())

    def test_gap_endpoints_and_custom_order(self):
        a, b = ("f01", 1), ("1.txt", 1)
        holes = [Hole(a, 0, 0, 200), Hole(a, 500, 0, 200), Hole(b, 1600, 0, 200)]
        self.assertEqual(find_min_gap_place(holes, expected_um=9999).gap_um, 300)
        self.assertEqual(find_min_gap_place(holes, expected_um=898).gap_um, 900)
        self.assertEqual(find_min_gap_place(holes, expected_um=897).gap_um, 300)
        self.assertIsNone(find_min_gap_place([holes[0], Hole(b, 2e10, 0, 200)]))
        self.assertEqual(find_min_gap_place(holes, expected_um=900, layer_hint="1.txt").layer, "1.txt")
        for key in (a, b):
            place = find_min_gap_place([Hole(a, 0, 0, 200), Hole(key, 3500, 0, 400)])
            self.assertEqual((place.x1, place.x2, place.gap_um), ("0.100000", "3.300000", 3200))
            self.assertEqual(place.layer2, "" if key == a else "1.txt")
        self.assertEqual(Hole(a, 0, 0, 200).closest_endpoints(Hole(b, 500, 50, 200, 0, 100)),
                         (100, 0, 400, 0, 300))
        ctx = DrillResizeContext("J", "edit", tools_by_layer=tuple(
            (k[0], (SlotTool(1, "hole", 200, 200),)) for k in (a, b)),
            clearances=(DrillClearance(a, b, 105, "pair"),))
        self.assertEqual(write_order(ctx, {a, b}, ("f01", "1.txt"), {a: 240, b: 160}), ("1.txt", "f01"))

    def test_cross_layer_order_and_slot_to_circle_minimum(self):
        a, b = ("f01", 1), ("1.txt", 1)
        holes = [Hole(a, 0, 0, 135), Hole(b, 250, 0, 165),
                 Hole(("f01", 2), -220, 0, 100, 0, 500)]
        edges = clearances(holes)
        self.assertEqual(sorted(e.gap_um for e in edges), [100., 102.5, 337.5])
        self.assertEqual(sorted(e.gap_um for e in clearances(holes, margin_um=25)), [100., 102.5])
        ctx = DrillResizeContext("J", "edit", tools_by_layer=(
            ("f01", (SlotTool(1, "hole", 135, 135),)),
            ("1.txt", (SlotTool(1, "hole", 165, 165),))), clearances=edges)
        self.assertEqual(write_order(ctx, {a, b}, ("f01", "1.txt")), ("1.txt", "f01"))

    def test_same_diameter_preserves_real_numbers_and_slot_on_write(self):
        client = CheckedGenesis()
        client.tables["f01"] = [_tool("hole", v, v, num=n, count=1)
                                for n, v in ((7, 135), (9, 145), (26, 150), (33, 165))]
        client.tables["f01"].append(_tool("slot", 502, 500, num=77, count=1, slot_len="1700"))
        result = self._apply(client, tuple(DrillResizePick("f01", n) for n in (7, 9, 33)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual([(r["num"], r["drill_size"], r["finish_size"]) for r in client.tables["f01"]],
                         [("7", "150", "135"), ("9", "150", "145"), ("26", "150", "150"),
                          ("33", "150", "165"), ("77", "502", "500")])
        self.assertLess(client.command_names().index("chklist_run"), client.command_names().index("tools_set"))

    def test_missing_analysis_wrong_count_or_shifted_geometry_blocks_batch(self):
        client = CheckedGenesis()
        client.tables["f01"] = [_tool("hole", 135, 135, num=1, count=1)]
        service = DrillResizeService(client)
        ctx = service.load_context()
        request = DrillResizeRequest("JobX", "edit", (DrillResizePick("f01", 1),), ctx.snapshot)
        for feature in ("", "#P 2 3 r135 P 1", "#P 5 0 r135 P 0", "#P 5 0 r135 N 1"):
            client.features["f01"] = feature
            self.assertFalse(service.apply(request, preview=dict(ctx.tools_by_layer)).ok)
        client.features.clear()
        client.categories.clear()
        self.assertFalse(service.load_context().ready)
        self.assertFalse(service.apply(request, preview=dict(ctx.tools_by_layer)).ok)
        self.assertNotIn("tools_tab_reset", client.command_names())
