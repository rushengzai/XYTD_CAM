from __future__ import annotations

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, call, patch

if __package__:
    from .fakes import FakeTransport, PanelFake
else:
    from fakes import FakeTransport, PanelFake
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.rpc_bridge import create_rpc_service
from xytd_cam.core.rpc_codec import decode_request, encode_request
from xytd_cam.modules.endhole import EndholeService, calculate_placements, format_endhole_coordinate
from xytd_cam.ui.contracts import EndholePlacement, EndholeRequest


class FakeGenesis(PanelFake):
    def __init__(self):
        self.units = "inch"
        self.step = "pnl"
        self.matrix = ["via", "", "f01"]
        self.tools = ["400", "200", "bad", "201", "200", "inf", "0", "-2"]
        self.failure = ""
        self.pads = []
        self.attributes = {}
        self.features = []
        self.calls = Mock()

    def get_active_context(self, *, live=False):
        self.calls.get_active_context()
        return "JobX", self.step

    def do_info(self, args, units="mm"):
        self.calls.do_info(args, units=units)
        _, _, _, _, _, field = args.split()[:6]
        if field == "STEPS_LIST":
            return {"gSTEPS_LIST": ["edit", "pnl"]}
        if field == "ROW":
            return {"gROWname": self.matrix, "gROWcontext": ["board", "", "misc"],
                    "gROWlayer_type": ["drill", "", "drill"], "gROWside": ["none", "", "none"]}
        if field == "TOOL":
            return {"gTOOLdrill_size": self.tools}
        raise AssertionError(args)

    def do_info_text(self, args, units="mm"):
        self.calls.do_info_text(args, units=units)
        if not args.endswith(" -d FEATURES") or units != "mm":
            raise AssertionError(args)
        layer = args.split()[3].split("/")[-1]
        return "\n".join([f"### Layer - {layer} features data ###", *self.features])

    def com(self, command, **params):
        self.calls.com(command, **params)
        if command == self.failure:
            return "19", "test error"
        if command == "get_units":
            return "0", self.units
        if command == "get_work_layer":
            return "0", "via"
        if command == "get_affect_layer":
            return "0", "via f01"
        if command == "open_entity":
            self.step = params["name"]
            return "0", " 0 "
        if command == "units":
            self.units = params["type"]
        elif command == "cur_atr_reset":
            self.attributes.clear()
        elif command == "cur_atr_set":
            self.attributes[params["attribute"]] = params["option"]
        elif command == "add_pad":
            self.pads.append(params)
            attrs = ",".join(f"{k}={v}" for k, v in self.attributes.items()) if params["attributes"] == "yes" else ""
            self.features.append(f"#P {params['x']} {params['y']} {params['symbol']} P 0 0 N ;{attrs}")
        return "0", ""


class EndholeTests(unittest.TestCase):
    def setUp(self):
        self.genesis = FakeGenesis()
        self.service = EndholeService(self.genesis)
        self.request = EndholeRequest("JobX", "pnl", "f01")

    def test_historical_horizontal_positions(self):
        for sizes, expected in (
            ([200, 201, 400, 1000, 2000, 2010], (20, 21.2005, 22.501, 24.201, 26.701, 29.706)),
            ([201, 300, 400, 850, 1000, 2000, 2010], (20, 21.2505, 22.6005, 24.2255, 26.1505, 28.6505, 31.6555)),
        ):
            with self.subTest(sizes=sizes):
                result = calculate_placements(reversed(sizes))
                self.assertEqual(tuple((p.symbol, p.x, p.y) for p in result),
                                 tuple((f"r{size}", x, -10) for size, x in zip(sizes, expected)))

    def test_vertical_rounding_deduplication_and_filtering(self):
        result = calculate_placements([200, 100, 100, 0, -1, float("inf"), float("nan")],
                                      start_x=1.1234567, start_y=-3, gap_mm=0.125, direction="vertical")
        self.assertEqual(result, (EndholePlacement("r100", 100, 1.123457, -3),
                                  EndholePlacement("r200", 200, 1.123457, -2.725)))
        with self.assertRaises(ValueError):
            calculate_placements([100], direction="diagonal")

    def test_context_prefetches_tools_without_units_or_default_layer(self):
        with patch.dict(os.environ, {}, clear=True):
            context = self.service.load_context()
        self.assertEqual((context.job, context.step, context.steps), ("JobX", "pnl", ("edit", "pnl")))
        self.assertEqual((context.default_drill_layer, context.tool_sizes_um), ("", ()))
        self.assertEqual(self.genesis.calls.mock_calls, [
            call.get_active_context(),
            call.do_info("-t job -e JobX -d STEPS_LIST", units="mm"),
            call.do_info("-t matrix -e JobX/matrix -d ROW -p name+context+layer_type+side", units="mm"),
            *(call.do_info(f"-t layer -e JobX/pnl/{name} -d TOOL -o break_sr", units="mm")
              for name in ("via", "f01")),
        ])
        self.assertEqual(dict(context.tools_by_layer)["f01"], (200, 201, 400))
        self.genesis.tools = "250.5"
        self.assertEqual(self.service.load_tools("JobX", "pnl", "f01"), (250.5,))

    def test_apply_writes_directly_and_sets_attribute_once(self):
        result = self.service.apply(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.units, "inch")
        calls = self.genesis.calls.com.call_args_list
        self.assertEqual(calls, [
            call("open_entity", name="pnl", type="step", iconic="no", job="JobX"),
            call("get_units"), call("units", type="mm"), call("get_units"),
            call("get_work_layer"), call("get_affect_layer"), call("get_disp_layers"),
            call("clear_layers"),
            call("affected_layer", affected="no", mode="all"),
            call("display_layer", number=1, name="f01", display="yes"),
            call("work_layer", name="f01"),
            call("affected_layer", affected="yes", mode="single", name="f01"),
            call("cur_atr_reset"), call("cur_atr_set", attribute=".drill_first_last", option="last"),
            *(call("add_pad", xscale=1, symbol=p.symbol, nx=1, yscale=1, mirror="no", dx=0,
                   angle=0, x=f"{p.x:g}", y=f"{p.y:g}", ny=1, dy=0, polarity="positive", attributes="yes")
              for p in result.placements),
            call("cur_atr_reset"),
            call("affected_layer", affected="no", mode="all"),
            call("affected_layer", affected="no", mode="all"),
            call("clear_layers"),
            call("display_layer", name="via", display="yes", number=1),
            call("work_layer", name="via"),
            call("affected_layer", affected="yes", mode="single", name="via"),
            call("affected_layer", affected="yes", mode="single", name="f01"), call("units", type="inch"),
            call("get_units"),
        ])
        self.assertEqual(tuple(p.symbol for p in result.placements), ("r200", "r201", "r400"))
        self.assertEqual(len(self.genesis.pads), 3)

    def test_preview_change_across_runner_calls_requires_new_confirmation(self):
        def dispatch(tool_id, action, args, kwargs):
            # 工作台和 Runner 间每次调用独立编解码并创建服务。
            _, method, args, kwargs = decode_request(encode_request(tool_id, action, args, kwargs))
            return getattr(EndholeService(self.genesis), method)(*args, **kwargs)

        bridge = Mock()
        bridge.call.side_effect = dispatch
        proxy = create_rpc_service("endhole", bridge)
        self.genesis.tools = ["200", "201"]
        preview = dict(proxy.load_context().tools_by_layer)["f01"]
        self.genesis.tools = ["300", "200", "201"]
        result = proxy.apply(self.request, expected_tool_sizes_um=preview)
        self.assertFalse(result.ok)
        self.assertIn("刷新", result.message)
        self.assertIn("未写入", result.message)
        self.genesis.calls.com.assert_not_called()
        refreshed = proxy.load_tools("JobX", "pnl", "f01")
        self.genesis.tools = ["201", "200", "300", "200"]
        result = proxy.apply(self.request, expected_tool_sizes_um=refreshed)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([p["symbol"] for p in self.genesis.pads], ["r200", "r201", "r300"])

    def test_same_instance_rejects_changed_diameter_until_reloaded(self):
        self.genesis.tools = ["200", "300"]
        self.service.load_tools("jobx", "pnl", "f01")
        self.genesis.tools = ["201", "300"]
        for _ in range(2):
            result = self.service.apply(self.request)
            self.assertFalse(result.ok)
            self.assertIn("刀径", result.message)
        self.genesis.calls.com.assert_not_called()
        self.service.load_tools("JobX", "pnl", "f01")
        self.assertTrue(self.service.apply(self.request).ok)

    def test_change_during_step_open_stops_before_modifying_layers(self):
        read = self.genesis.do_info
        for change in ("tools", "layer"):
            def changed(args, units="mm"):
                data = read(args, units=units)
                if self.genesis.step == "edit":
                    if change == "tools" and "gTOOLdrill_size" in data:
                        data["gTOOLdrill_size"] = ["200", "201"]
                    if change == "layer" and "gROWlayer_type" in data:
                        data["gROWlayer_type"][-1] = "signal"
                return data

            self.genesis.step = "pnl"
            with self.subTest(change=change), patch.object(self.genesis, "do_info", side_effect=changed):
                result = self.service.apply(replace(self.request, step="edit"))
                self.assertFalse(result.ok)
                self.assertEqual(self.genesis.pads, [])
                self.assertEqual(self.genesis.units, "inch")
                self.assertTrue(all(c.args[0] not in ("clear_layers", "cur_atr_set", "add_pad")
                                    for c in self.genesis.calls.com.call_args_list))

    def test_live_job_mismatch_cannot_reopen_previous_job(self):
        with patch.object(self.genesis, "get_active_context", return_value=("JobB", "pnl")) as active:
            result = self.service.apply(self.request)
        self.assertFalse(result.ok)
        self.assertIn("JobB", result.message)
        active.assert_called_once_with(live=True)
        self.genesis.calls.com.assert_not_called()

    def test_user_selected_step_must_become_active(self):
        with patch.object(self.genesis, "get_active_context", return_value=("JobX", "pnl")):
            result = self.service.apply(replace(self.request, step="edit"))
        self.assertFalse(result.ok)
        self.assertEqual(self.genesis.pads, [])
        result = self.service.apply(replace(self.request, step="edit"))
        self.assertTrue(result.ok, result.message)
        read = call("-t layer -e JobX/edit/f01 -d FEATURES", units="mm")
        self.assertEqual(self.genesis.calls.do_info_text.call_args_list[-2:], [read, read])

    def test_bad_baseline_never_writes(self):
        for features in ("", "### Layer - via features data ###\n", "failed"):
            with self.subTest(features=features), patch.object(self.genesis, "do_info_text", return_value=features):
                result = self.service.apply(self.request)
                self.assertFalse(result.ok, result.message)
                self.assertEqual(self.genesis.pads, [])
                self.assertEqual(self.genesis.units, "inch")

    def test_verifies_new_tail_pads_even_when_old_identical_pad_exists(self):
        self.genesis.tools = ["200"]
        head = "### Layer - f01 features data ###\n"
        old = "#P 20 -10 r200 P 0 0 N ;.drill_first_last=last\n"
        good = "#5 #P 20.000000 -10.000 r200.0 P 0 0 N ;.a=yes,.drill_first_last=last\n"
        wrong = (old.replace("last=last", "last=first"), old.replace("last=last", "last=lastx"),
                 old.replace(".drill_first_last=last", ".other.drill_first_last=last"),
                 old.replace(".drill_first_last=last", '.comment="text .drill_first_last=last text"'),
                 old.replace(" P 0 0 N", " P bad"), old.replace(" P 0 0 N", " P 0 0"),
                 old.replace("=last", "=last,.drill_first_last=first"), old.split(";")[0],
                 old.replace("r200", "r201"), old.replace("20 ", "20.000001 "),
                 old.replace(" P 0", " N 0"), old + old, "")
        for added in wrong:
            with self.subTest(added=added), patch.object(
                self.genesis, "do_info_text", side_effect=[head + old, head + old + added],
            ):
                self.genesis.pads.clear()
                result = self.service.apply(self.request)
                self.assertFalse(result.ok, result.message)
                self.assertIn("复核", result.message)
                self.assertIn("不要重复写入", result.message)
                self.assertNotIn("已确认写入", result.message)
                self.assertEqual(len(self.genesis.pads), 1)
                self.assertEqual(self.genesis.units, "inch")
        with patch.object(self.genesis, "do_info_text", side_effect=[head + old, head + good + old]):
            result = self.service.apply(self.request)
        self.assertTrue(result.ok, result.message)

    def test_old_hole_relabelled_or_readback_error_is_not_an_added_tail(self):
        self.genesis.tools = ["200"]
        head = "### Layer - f01 features data ###\n"
        plain = "#P 20 -10 r200 P 0 0 N"
        for after in (head + plain + " ;.drill_first_last=last", RuntimeError("info failure")):
            with self.subTest(after=after), patch.object(
                self.genesis, "do_info_text", side_effect=[head + plain, after],
            ):
                self.genesis.pads.clear()
                result = self.service.apply(self.request)
                self.assertFalse(result.ok)
                self.assertIn("复核", result.message)
                self.assertNotIn("已确认写入", result.message)
                self.assertEqual(len(self.genesis.pads), 1)
                self.assertEqual(self.genesis.units, "inch")

    def test_validation_and_empty_tools_stop_before_modifying_editor(self):
        for request in (replace(self.request, step="missing"), replace(self.request, drill_layer="other"),
                        replace(self.request, start_x=float("nan")), replace(self.request, gap_mm=float("inf")),
                        replace(self.request, gap_mm=0), replace(self.request, direction="diagonal")):
            with self.subTest(request=request):
                self.assertFalse(self.service.apply(request).ok)
        self.genesis.tools = ["bad", "0"]
        self.assertIn("未检测到有效钻孔刀径", self.service.apply(self.request).message)
        self.genesis.calls.com.assert_not_called()

    def test_fixed_decimal_coordinates_reach_each_pad_in_both_directions(self):
        self.genesis.tools = ["200", "201", "300"]
        for direction in ("horizontal", "vertical"):
            with self.subTest(direction=direction):
                self.genesis.pads.clear()
                horizontal = direction == "horizontal"
                result = self.service.apply(replace(self.request, direction=direction,
                                                    start_x=1000.004 if horizontal else -0.000001,
                                                    start_y=-0.000001 if horizontal else 1000.004))
                self.assertTrue(result.ok, result.message)
                fixed = ("1000.004", "1001.2045", "1002.455")
                self.assertEqual([(pad["x"], pad["y"]) for pad in self.genesis.pads],
                                 [(n, "-0.000001") if horizontal else ("-0.000001", n) for n in fixed])

    def test_decimal_diameters_keep_distinct_symbols(self):
        placements = calculate_placements((0.000001, 200.1234567, 200.1234568, 2010.0))
        self.assertEqual(tuple(p.symbol for p in placements),
                         ("r0.000001", "r200.1234567", "r200.1234568", "r2010"))
        self.assertEqual(format_endhole_coordinate(-0.0), "0")

    def test_unconfirmed_units_or_editor_snapshot_stop_before_layer_changes(self):
        for command in ("get_units", "get_work_layer", "get_affect_layer", "get_disp_layers"):
            with self.subTest(command=command):
                self.genesis.failure = command
                self.genesis.calls.reset_mock()
                result = self.service.apply(self.request)
                self.assertFalse(result.ok, result.message)
                self.assertEqual(self.genesis.units, "inch")
                self.assertEqual(self.genesis.pads, [])
                self.assertFalse({"clear_layers", "affected_layer", "cur_atr_set", "add_pad"}.intersection(
                    item.args[0] for item in self.genesis.calls.com.call_args_list))

    def test_ignored_mm_switch_is_read_back_before_any_write(self):
        com = self.genesis.com

        def ignore_mm(command, **params):
            if command == "units" and params["type"] == "mm":
                self.genesis.calls.com(command, **params)
                return "0", ""
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=ignore_mm):
            result = self.service.apply(self.request)
        self.assertFalse(result.ok, result.message)
        self.assertIn("mm", result.message)
        self.assertEqual(self.genesis.pads, [])
        self.assertEqual(self.genesis.calls.com.call_args_list[1:], [
            call("get_units"), call("units", type="mm"), call("get_units"),
            call("units", type="inch"), call("get_units"),
        ])

    def test_failed_unit_restore_reports_all_acknowledged_pads(self):
        com = self.genesis.com

        def ignore_inches(command, **params):
            if command == "units" and params["type"] == "inch":
                return "0", ""
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=ignore_inches):
            result = self.service.apply(self.request)
        self.assertFalse(result.ok, result.message)
        self.assertIn("inch", result.message)
        self.assertIn("已确认写入 3 颗尾孔", result.message)
        self.assertIn("不要重复写入", result.message)
        self.assertEqual(len(self.genesis.pads), 3)

    def test_attribute_setup_failure_never_writes_and_resets_attributes(self):
        self.genesis.failure = "cur_atr_set"
        result = self.service.apply(self.request)
        self.assertFalse(result.ok)
        self.assertIn("cur_atr_set", result.message)
        self.assertEqual(self.genesis.pads, [])
        self.assertEqual(self.genesis.calls.com.call_args_list.count(call("cur_atr_reset")), 2)
        self.assertEqual(self.genesis.units, "inch")

    def test_attribute_reset_failure_reports_written_pads_and_still_restores_units(self):
        com = self.genesis.com

        def fail_reset(command, **params):
            if command == "cur_atr_reset" and self.genesis.pads:
                self.genesis.failure = command
            return com(command, **params)

        with patch.object(self.genesis, "com", side_effect=fail_reset):
            result = self.service.apply(self.request)
        self.assertFalse(result.ok)
        self.assertIn("cur_atr_reset", result.message)
        self.assertIn("已确认写入 3 颗尾孔", result.message)
        self.assertIn("不要重复写入", result.message)
        self.assertEqual(self.genesis.units, "inch")
        self.assertEqual(len(self.genesis.pads), 3)

    def test_lost_pad_reply_stops_without_replaying_or_claiming_completion(self):
        for lost in (1, 2):
            with self.subTest(lost=lost):
                transport = FakeTransport({"f01", "via"})
                client = GenesisClient(transport)
                send = transport.send_line
                pads = []

                def drop_reply(line):
                    send(line)
                    if line.startswith("@%#%@COM add_pad,"):
                        pads.append(line)
                        if len(pads) == lost:
                            transport.replies.clear()

                with patch.object(client, "do_info", self.genesis.do_info), \
                        patch.object(client, "get_active_context", self.genesis.get_active_context), \
                        patch.object(client, "do_info_text", return_value="### Layer - f01 features data ###\n"), \
                        patch.object(transport, "send_line", side_effect=drop_reply):
                    result = EndholeService(client).apply(self.request)
                self.assertFalse(result.ok)
                self.assertTrue(client.communication_failed)
                self.assertEqual(len(pads), lost)
                self.assertTrue(transport.commands[-1].startswith("COM add_pad,"))
                self.assertIn("JobX/pnl/f01", result.message)
                self.assertIn(f"已确认写入 {lost - 1} 颗尾孔", result.message)
                self.assertRegex(result.message, rf"第 {lost} 颗.*r{199 + lost}.*结果未知")
                self.assertIn("不要重复写入", result.message)

    def test_write_failure_clears_attributes_and_restores_editor_layers_and_inches(self):
        com = self.genesis.com

        def fail_after_first_pad(command, **params):
            if command == "add_pad" and self.genesis.pads:
                self.genesis.failure = "add_pad"
            return com(command, **params)

        self.genesis.com = fail_after_first_pad
        with self.assertLogs("xytd_cam.modules.endhole", "ERROR"):
            result = self.service.apply(self.request)
        self.assertFalse(result.ok)
        self.assertIn("19", result.message)
        self.assertIn("已确认写入 1 颗尾孔", result.message)
        self.assertEqual(self.genesis.units, "inch")
        self.assertIn("第 2 颗尾孔（r201）写入失败", result.message)
        self.assertIn("不要重复写入", result.message)
        self.assertEqual(self.genesis.calls.com.call_args_list[-10:], [
            call("cur_atr_reset"),
            call("affected_layer", affected="no", mode="all"),
            call("affected_layer", affected="no", mode="all"),
            call("clear_layers"),
            call("display_layer", name="via", display="yes", number=1),
            call("work_layer", name="via"),
            call("affected_layer", affected="yes", mode="single", name="via"),
            call("affected_layer", affected="yes", mode="single", name="f01"), call("units", type="inch"),
            call("get_units"),
        ])
