from __future__ import annotations

import os
import unittest
from unittest.mock import Mock, patch

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.gold_area import (
    EXPOSED_AREA_PARAMS,
    GoldAreaService,
    format_area_pair,
    parse_area_answer,
)
from xytd_cam.ui.contracts import GoldAreaRequest, LayerMeta

_ALL_LAYERS = (
    LayerMeta("gtl", "board", "signal", "top"),
    LayerMeta("gbl", "board", "signal", "bottom"),
    LayerMeta("ct", "board", "solder_mask", "top"),
    LayerMeta("cb", "board", "solder_mask", "none"),
    LayerMeta("gko", "board", "document", "none"),
)


class FakeGenesis(GenesisClient):
    """只实现算金面积用到的协议面，其余继承真实 GenesisClient 的公共逻辑。"""

    def __init__(self):
        self.units = "inch"
        self.steps = ("edit", "pnl")
        self.layers = list(_ALL_LAYERS)
        self.extra_layers = ()
        self.answer = "Exposed area = 1234.56 mm2"
        self.status = "0"
        self.boom = ""
        self.opened = ""
        self.calls = Mock()

    def get_active_context(self):
        self.calls.get_active_context()
        return "JobX", "edit"

    def list_steps(self, job):
        self.calls.list_steps(job)
        return self.steps

    def list_layers(self, job):
        self.calls.list_layers(job)
        return tuple(self.layers)

    def open_step(self, job, step):
        self.calls.open_step(job, step)
        self.opened = step

    def com(self, command, **params):
        self.calls.com(command, **params)
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = params["type"]
            return "0", ""
        if command == "exposed_area":
            if self.boom:
                raise RuntimeError(self.boom)
            self.layers.extend(LayerMeta(name, "misc", "document", "none") for name in self.extra_layers)
            return self.status, self.answer
        if command == "delete_layer":
            self.layers = [layer for layer in self.layers if layer.name != params["layer"]]
            return "0", ""
        return "0", ""

    def vof(self):
        self.calls.vof()

    def von(self):
        self.calls.von()


class GoldAreaCommandTests(unittest.TestCase):
    def setUp(self):
        self.genesis = FakeGenesis()
        self.service = GoldAreaService(self.genesis)
        self.request = GoldAreaRequest("JobX", "pnl")

    def test_exposed_area_params_match_recording_with_only_dist_map_changed(self):
        result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
        calls = [call for call in self.genesis.calls.com.call_args_list if call.args[0] == "exposed_area"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(list(calls[0].kwargs.items()), list(EXPOSED_AREA_PARAMS))
        # area=yes 表示「只算指定矩形」，整板必须 area=no（实机 214001 的根因）
        self.assertEqual(calls[0].kwargs["area"], "no")
        self.assertEqual(calls[0].kwargs["dist_map"], "no")
        self.assertNotIn("x1", calls[0].kwargs)
        self.assertEqual(self.genesis.opened, "pnl")

    def test_only_expected_commands_and_units_restored(self):
        self.service.compute(self.request)
        issued = {call.args[0] for call in self.genesis.calls.com.call_args_list}
        self.assertEqual(issued, {"get_units", "units", "exposed_area"})
        self.assertEqual(self.genesis.units, "inch")

    def test_result_reports_both_units_and_formats(self):
        result = self.service.compute(self.request)
        self.assertAlmostEqual(result.area_mm2, 1234.56, places=6)
        self.assertAlmostEqual(result.area_dm2, 0.123456, places=6)
        self.assertEqual(result.unit_hint, "mm2")
        self.assertIn("1,234.56 mm²", result.message)
        self.assertIn("0.1235 dm²", result.message)

    def test_compute_uses_listed_step_name_regardless_of_request_case(self):
        self.genesis.steps = ("EDIT", "PNL")
        for requested in ("pnl", "PNL"):
            with self.subTest(requested=requested):
                self.genesis.calls.open_step.reset_mock()
                result = self.service.compute(GoldAreaRequest("JobX", requested))
                self.assertTrue(result.ok, result.message)
                self.genesis.calls.open_step.assert_called_once_with("JobX", "PNL")
                self.assertEqual(result.step, "PNL")
                self.assertTrue(result.message.startswith("PNL 裸露铜面积"))

    def test_multiple_numbers_without_label_fail_loudly(self):
        self.genesis.answer = "top 700.0 bottom 534.56"
        result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertIn("未从 Genesis 回显解析到面积数值", result.message)
        self.assertIn("top 700.0", result.message)

    def test_non_zero_status_fails_and_keeps_raw_text(self):
        self.genesis.status = "3"
        self.genesis.answer = "unknown parameter area"
        result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertIn("非零状态码 3", result.message)
        self.assertEqual(result.raw_text, "unknown parameter area")

    def test_genesis_exception_fails_without_leaking_layers(self):
        self.genesis.boom = "Genesis 命令 exposed_area 通信失败"
        with self.assertLogs("xytd_cam.modules.gold_area", "ERROR"):
            result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertIn("计算金面积失败", result.message)
        self.assertEqual(self.genesis.units, "inch")

    def test_new_layers_are_deleted_and_noted(self):
        self.genesis.extra_layers = ("dist_map",)
        result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.cleanup_notes, ("已清理本次新增图层：dist_map",))
        self.assertNotIn("dist_map", [layer.name for layer in self.genesis.layers])
        self.assertIn("delete_layer", {call.args[0] for call in self.genesis.calls.com.call_args_list})


class GoldAreaGuardTests(unittest.TestCase):
    def setUp(self):
        self.genesis = FakeGenesis()
        self.service = GoldAreaService(self.genesis)

    def test_missing_mask_layer_blocks_before_any_editor_change(self):
        for missing in ("ct", "cb", "gtl", "gbl"):
            with self.subTest(missing=missing):
                self.genesis.layers = [layer for layer in _ALL_LAYERS if layer.name != missing]
                self.genesis.calls = Mock()
                result = self.service.compute(GoldAreaRequest("JobX", "pnl"))
                self.assertFalse(result.ok)
                self.assertIn(f"缺少必需层：{missing}", result.message)
                self.assertIn("不回退", result.message)
                self.genesis.calls.open_step.assert_not_called()
                self.genesis.calls.com.assert_not_called()

    def test_unknown_step_and_blank_request_block(self):
        self.assertIn("不存在 Step", self.service.compute(GoldAreaRequest("JobX", "pnl_rot")).message)
        self.assertIn("请提供有效", self.service.compute(GoldAreaRequest(" ", "pnl")).message)

    def test_context_prefers_pnl_and_falls_back_to_active_step(self):
        with patch.dict(os.environ, {}, clear=True):
            context = self.service.load_context()
        self.assertEqual((context.job, context.step, context.steps), ("JobX", "pnl", ("edit", "pnl")))
        self.assertTrue(context.pnl_available)
        self.assertEqual(context.missing_layers, ())
        self.assertTrue(context.ready)

        self.genesis.steps = ("edit", "set")
        with patch.dict(os.environ, {}, clear=True):
            context = self.service.load_context()
        self.assertEqual(context.step, "edit")
        self.assertFalse(context.pnl_available)

    def test_context_uses_listed_step_names_with_original_case(self):
        self.genesis.steps = ("EDIT", "PNL")
        with patch.dict(os.environ, {}, clear=True):
            default = self.service.load_context()
            selected = self.service.load_context("edit")
            missing = self.service.load_context("pnl_rot")
            self.genesis.steps = ("EdIt", "set")
            fallback = self.service.load_context()

        self.assertEqual((default.step, default.steps), ("PNL", ("EDIT", "PNL")))
        self.assertTrue(default.pnl_available)
        self.assertTrue(default.ready)
        self.assertEqual(selected.step, "EDIT")
        self.assertTrue(selected.ready)
        self.assertEqual(missing.error_message, "工单 JobX 中不存在 Step pnl_rot。")
        self.assertEqual(fallback.step, "EdIt")
        self.assertFalse(fallback.pnl_available)

    def test_context_reports_missing_layers_and_error(self):
        self.genesis.layers = [layer for layer in _ALL_LAYERS if layer.name not in ("ct", "cb")]
        with patch.dict(os.environ, {}, clear=True):
            context = self.service.load_context()
        self.assertEqual(context.missing_layers, ("ct", "cb"))
        self.assertFalse(context.ready)

        self.genesis.get_active_context = Mock(side_effect=RuntimeError("未检测到当前打开的编辑器窗口"))
        with patch.dict(os.environ, {}, clear=True):
            context = self.service.load_context()
        self.assertIn("未检测到当前打开的编辑器窗口", context.error_message)
        self.assertFalse(context.ready)


class AreaParsingTests(unittest.TestCase):
    def test_labeled_answers(self):
        for text, expected in (
            ("Exposed area = 1234.56 mm2", 1234.56),
            ("Total Area (mm2): 78.5", 78.5),
            ("area: 2000", 2000.0),
            ("Exposed area 12.5 sq mm", 12.5),
        ):
            with self.subTest(text=text):
                self.assertAlmostEqual(parse_area_answer(text)[0], expected, places=6)

    def test_single_unlabeled_number_is_accepted(self):
        self.assertAlmostEqual(parse_area_answer("1234.56")[0], 1234.56, places=6)
        self.assertAlmostEqual(parse_area_answer("2.5 mm2")[0], 2.5, places=6)

    def test_official_area_percentage_pair_takes_the_area(self):
        # 官方语法：ccccc ppppp（面积 + 铜占比）
        self.assertAlmostEqual(parse_area_answer("1234.56 45.67")[0], 1234.56, places=6)
        self.assertAlmostEqual(parse_area_answer("78.5 12.3 mm2")[0], 78.5, places=6)
        self.assertAlmostEqual(parse_area_answer("0 0")[0], 0.0, places=6)
        self.assertEqual(parse_area_answer("0 0")[1], "")

    def test_pair_keeps_percentage_as_second_number_only(self):
        # 第二个数超过 100 说明不是铜占比 → 判失败，不猜
        self.assertEqual(parse_area_answer("700.0 534.56"), (None, ""))
        self.assertEqual(parse_area_answer("1 2 3"), (None, ""))

    def test_unit_conversion(self):
        self.assertAlmostEqual(parse_area_answer("Area = 12.5 cm2")[0], 1250.0, places=6)
        self.assertAlmostEqual(parse_area_answer("Area = 1.234 dm2")[0], 12340.0, places=6)
        self.assertAlmostEqual(parse_area_answer("Area = 1 in2")[0], 645.16, places=6)
        self.assertEqual(parse_area_answer("Area = 12.5 cm2")[1], "cm2")

    def test_parameter_echo_and_ambiguous_text_are_rejected(self):
        echo = ("exposed_area,layer1=gtl,mask1=ct,mask2=cb,area=no,dist_map=yes,"
                "resolution_value=25.4,x_boxes=3,y_boxes=3")
        self.assertEqual(parse_area_answer(echo), (None, ""))
        self.assertEqual(parse_area_answer("Area = 0"), (None, ""))
        self.assertEqual(parse_area_answer("ok"), (None, ""))
        self.assertEqual(parse_area_answer(""), (None, ""))

    def test_format_area_pair(self):
        self.assertEqual(format_area_pair(12845.621), ("12,845.62", "1.2846"))
        self.assertEqual(format_area_pair(0), ("0.00", "0.0000"))


if __name__ == "__main__":
    unittest.main()
