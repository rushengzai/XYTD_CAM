from __future__ import annotations

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, call, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.endhole import EndholeService, calculate_placements
from xytd_cam.ui.contracts import EndholePlacement, EndholeRequest


class FakeGenesis(GenesisClient):
    def __init__(self):
        self.units = "inch"
        self.step = "pnl"
        self.matrix = ["via", "", "f01"]
        self.tools = ["400", "200", "bad", "201", "200", "inf", "0", "-2"]
        self.failure = ""
        self.pads = []
        self.calls = Mock()

    def get_active_context(self):
        self.calls.get_active_context()
        return "JobX", "pnl"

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
        elif command == "add_pad":
            self.pads.append(params)
        return "0", ""

    def aux(self, command, **params):
        self.calls.aux(command, **params)
        return "0", ""

    def vof(self):
        self.calls.vof()

    def von(self):
        self.calls.von()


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
            call("get_units"), call("units", type="mm"),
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
            call("display_layer", name="via", display="yes", number=1),
            call("work_layer", name="via"),
            call("affected_layer", affected="yes", mode="single", name="via"),
            call("affected_layer", affected="yes", mode="single", name="f01"), call("units", type="inch"),
        ])
        self.assertEqual(tuple(p.symbol for p in result.placements), ("r200", "r201", "r400"))
        self.assertEqual(len(self.genesis.pads), 3)

    def test_validation_and_empty_tools_stop_before_modifying_editor(self):
        for request in (replace(self.request, step="missing"), replace(self.request, drill_layer="other"),
                        replace(self.request, start_x=float("nan")), replace(self.request, gap_mm=float("inf")),
                        replace(self.request, gap_mm=0), replace(self.request, direction="diagonal")):
            with self.subTest(request=request):
                self.assertFalse(self.service.apply(request).ok)
        self.genesis.tools = ["bad", "0"]
        self.assertIn("未检测到有效钻孔刀径", self.service.apply(self.request).message)
        self.genesis.calls.com.assert_not_called()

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
        self.assertEqual(self.genesis.calls.com.call_args_list[-8:], [
            call("cur_atr_reset"),
            call("affected_layer", affected="no", mode="all"),
            call("affected_layer", affected="no", mode="all"),
            call("display_layer", name="via", display="yes", number=1),
            call("work_layer", name="via"),
            call("affected_layer", affected="yes", mode="single", name="via"),
            call("affected_layer", affected="yes", mode="single", name="f01"), call("units", type="inch"),
        ])
