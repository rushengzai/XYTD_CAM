from __future__ import annotations

import os
import unittest
from unittest.mock import Mock, call, patch

if __package__:
    from .fakes import isolate_step_naming
else:
    from fakes import isolate_step_naming

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.gold_area import (
    EXPOSED_AREA_PARAMS,
    SEL_CUT_DATA_PARAMS,
    GoldAreaService,
    format_area_pair,
    parse_area_answer,
)
from xytd_cam.ui.contracts import GoldAreaContext, GoldAreaRequest, LayerMeta

if __package__:
    from .gold_area_fake import _ALL_LAYERS, FakeGenesis
else:
    from gold_area_fake import _ALL_LAYERS, FakeGenesis
if __package__:
    from .gold_area_cleanup_cases import _GoldAreaCleanupCases
else:
    from gold_area_cleanup_cases import _GoldAreaCleanupCases


class GoldAreaCommandTests(_GoldAreaCleanupCases, unittest.TestCase):
    def setUp(self):
        self.step_naming_env = isolate_step_naming(self)
        self.genesis = FakeGenesis()
        self.service = GoldAreaService(self.genesis)
        self.request = GoldAreaRequest("JobX", "pnl")

    def test_exposed_area_uses_flattened_masks_and_recording_params(self):
        result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.message.splitlines()[0], "pnl 裸露铜面积 0.1235 dm²（1,234.56 mm²）")
        calls = [call for call in self.genesis.calls.com.call_args_list if call.args[0] == "exposed_area"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(list(calls[0].kwargs.items()), list(EXPOSED_AREA_PARAMS))
        # 现场口径：mask 必须是填铜拍平后的 ct-/cb-，不是原始 ct/cb
        self.assertEqual(calls[0].kwargs["mask1"], "ct-")
        self.assertEqual(calls[0].kwargs["mask2"], "cb-")
        self.assertEqual(calls[0].kwargs["dist_map"], "yes")
        # area=yes 表示「只算指定矩形」，整层必须 area=no（实机 214001 的根因）
        self.assertEqual(calls[0].kwargs["area"], "no")
        self.assertNotIn("x1", calls[0].kwargs)
        self.assertEqual(self.genesis.opened, "pnl")

    def test_flatten_fill_copper_then_cleanup_without_touching_routes(self):
        """CT/CB 各填一次铜；每次 sel_cut_data 前都把影响层/选中集锁死在目标层，绝不碰 GTL/GBL。"""
        result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
        calls = list(self.genesis.calls.com.call_args_list)
        names = [call.args[0] for call in calls]
        self.assertEqual(names.count("flatten_layer"), 2)
        self.assertEqual(names.count("sel_cut_data"), 2, "CT、CB 必须各填一次铜，否则面积口径不对")
        self.assertLess(names.index("flatten_layer"), names.index("exposed_area"))
        flattens = [call.kwargs for call in calls if call.args[0] == "flatten_layer"]
        self.assertEqual(
            [(item["source_layer"], item["target_layer"], item["selective"]) for item in flattens],
            [("ct", "ct-", "no"), ("cb", "cb-", "no")],
        )
        # 两次填铜的参数逐字等于现场采集包
        cuts = [call.kwargs for call in calls if call.args[0] == "sel_cut_data"]
        for kwargs in cuts:
            self.assertEqual(list(kwargs.items()), list(SEL_CUT_DATA_PARAMS))
        # 面积出来后辅助层必须删掉
        self.assertNotIn("ct-", [layer.name for layer in self.genesis.layers])
        self.assertNotIn("cb-", [layer.name for layer in self.genesis.layers])
        self.assertIn("ct→ct-", result.message)
        self.assertIn("GTL/GBL 未选中、未改动", result.message)

    def test_sel_cut_data_is_isolated_to_target_layer(self):
        """红线核心：每次 sel_cut_data 前，影响层只锁定目标层且刚做过 sel_all_feat；GTL/GBL 全程不进选中集。"""
        self.service.compute(self.request)
        self._assert_cuts_are_isolated(("ct-", "cb-"))
        calls = list(self.genesis.calls.com.call_args_list)
        self.assertEqual(calls[-7:], [
            call("delete_layer", layer="cb-"),
            call("affected_layer", affected="no", mode="all"),
            call("clear_layers"),
            call("display_layer", name="gko", display="yes", number=1),
            call("work_layer", name="gko"),
            call("affected_layer", affected="yes", mode="single", name="gbl"),
            call("affected_layer", affected="yes", mode="single", name="gtl"),
        ])
        self.assertEqual((self.genesis.work_layer, self.genesis.affected_layers), ("gko", ["gbl", "gtl"]))

    def _assert_cuts_are_isolated(self, expected_targets):
        calls = list(self.genesis.calls.com.call_args_list)
        names = [call.args[0] for call in calls]
        cut_positions = [i for i, n in enumerate(names) if n == "sel_cut_data"]
        self.assertEqual(len(cut_positions), len(expected_targets))
        for cut_i, target in zip(cut_positions, expected_targets):
            window = [(call.args[0], call.kwargs) for call in calls[max(0, cut_i - 6):cut_i]]
            # 顺序：affected(no,all) → display_layer → work_layer → affected(yes,single,target) → sel_clear_feat → sel_all_feat
            self.assertIn(("affected_layer", {"affected": "no", "mode": "all"}), window)
            self.assertIn(("work_layer", {"name": target}), window)
            self.assertIn(("affected_layer", {"affected": "yes", "mode": "single", "name": target}), window)
            self.assertIn(("sel_clear_feat", {}), window)
            self.assertIn(("sel_all_feat", {}), window)
            # sel_all_feat 必须是紧邻 sel_cut_data 的最后一次选择动作
            self.assertEqual(names[cut_i - 1], "sel_all_feat")
            # 收尾复位紧随其后
            self.assertEqual(names[cut_i + 1:cut_i + 3], ["sel_clear_feat", "affected_layer"])
            self.assertEqual(calls[cut_i + 2].kwargs, {"affected": "no", "mode": "all"})
        # 计算前只影响拍平层，辅助层删完后才恢复原有影响层。
        self.assertEqual([
            item.kwargs["name"] for item in calls[:names.index("exposed_area")]
            if item.args[0] == "affected_layer" and item.kwargs["affected"] == "yes"
        ], list(expected_targets))

    def test_single_side_calculations_use_only_the_paired_layers(self):
        for copper, mask in (("gtl", "ct"), ("gbl", "cb"), ("GbL", "CB")):
            with self.subTest(copper=copper, mask=mask):
                self.setUp()
                layers = [
                    LayerMeta(copper, "board", "signal", "none"),
                    LayerMeta(mask, "board", "solder_mask", "none"),
                    _ALL_LAYERS[-1],
                ]
                self.genesis.layers = layers.copy()
                self.genesis.affected_layers = [copper]
                self.genesis.extra_layers = ("dist_map",)
                with patch.dict(os.environ, self.step_naming_env, clear=True):
                    context = self.service.load_context()
                self.assertTrue(context.ready)
                self.assertEqual(context.active_sides, ((copper, mask),))

                result = self.service.compute(self.request)
                self.assertTrue(result.ok, result.message)
                target = mask + "-"
                calls = self.genesis.calls.com.call_args_list
                expected_params = (
                    ("layer1", copper), ("mask1", target), ("layer2", ""), ("mask2", ""),
                ) + EXPOSED_AREA_PARAMS[4:]
                for command, params in (
                    ("flatten_layer", (("source_layer", mask), ("target_layer", target), ("selective", "no"))),
                    ("sel_cut_data", SEL_CUT_DATA_PARAMS),
                    ("exposed_area", expected_params),
                ):
                    self.assertEqual(
                        [tuple(event.kwargs.items()) for event in calls if event.args[0] == command],
                        [params],
                    )
                self._assert_cuts_are_isolated((target,))
                self.assertEqual(
                    [event.kwargs["layer"] for event in calls if event.args[0] == "delete_layer"],
                    [target, "dist_map"],
                )
                self.assertNotIn(call("work_layer", name=copper), calls)
                self.assertEqual(self.genesis.layers, layers)
                self.assertEqual(self.genesis.work_layer, "gko")
                self.assertEqual(self.genesis.affected_layers, [copper])
                self.assertEqual(self.genesis.units, "inch")
                self.assertIn(f"{mask}→{target}（单面，sel_cut_data 1 次", result.message)
                self.assertIn(f"面积按 {target} 开窗计算；{copper.upper()} 未选中、未改动", result.message)

    def test_1s_with_bottom_copper_uses_only_complete_top(self):
        for job, has_cb in (("1s43586a0", False), ("1S43586A0", False), ("1S43586A0", True)):
            with self.subTest(job=job, has_cb=has_cb):
                genesis = FakeGenesis()
                layers = [layer for layer in _ALL_LAYERS if has_cb or layer.name != "cb"]
                genesis.layers = layers.copy()
                service = GoldAreaService(genesis, job, "pnl")
                context = service.load_context()
                self.assertTrue(context.ready)
                self.assertEqual(context.active_sides, (("gtl", "ct"),))
                result = service.compute(GoldAreaRequest(job, "pnl"))
                self.assertTrue(result.ok, result.message)
                calls = genesis.calls.com.call_args_list
                self.assertEqual([c.kwargs["source_layer"] for c in calls
                                  if c.args[0] == "flatten_layer"], ["ct"])
                self.assertEqual([c.kwargs for c in calls if c.args[0] == "exposed_area"],
                                 [dict(EXPOSED_AREA_PARAMS, layer2="", mask2="")])
                self.assertEqual(genesis.layers, layers)

    def test_without_original_layers_does_not_force_gtl_as_work_layer(self):
        self.genesis.work_layer = ""
        self.genesis.affected_layers.clear()
        result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertNotIn(call("work_layer", name="gtl"), self.genesis.calls.com.call_args_list)
        self.assertEqual((self.genesis.work_layer, self.genesis.affected_layers), ("", []))

    def test_ambiguous_area_is_not_reported_and_own_layers_are_cleaned(self):
        self.genesis.answer = "Area = 1.25 cm², Area = 2.5 cm²"
        result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(result.raw_text, self.genesis.answer)
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS)


class GoldAreaGuardTests(unittest.TestCase):
    def setUp(self):
        self.step_naming_env = isolate_step_naming(self)
        self.genesis = FakeGenesis()
        self.service = GoldAreaService(self.genesis)

    def _assert_missing_layers_block(self, missing, requirement):
        with patch.dict(os.environ, self.step_naming_env, clear=True):
            context = self.service.load_context()
        self.assertFalse(context.ready)
        self.assertEqual(context.active_sides, ())
        self.assertEqual(context.missing_layers, missing)
        result = self.service.compute(GoldAreaRequest("JobX", "pnl"))
        self.assertFalse(result.ok)
        self.assertIn(f"缺少必需层：{'、'.join(missing)}", result.message)
        self.assertIn(requirement, result.message)
        self.assertIn("不回退", result.message)
        self.genesis.calls.open_step.assert_not_called()
        self.genesis.calls.com.assert_not_called()

    def test_1s_requires_top_pair_and_2s_still_requires_cb(self):
        for job, missing in (("1S43586A0", "ct"), ("1S43586A0", "gtl"), ("2S43586A0", "cb")):
            with self.subTest(job=job, missing=missing):
                genesis = FakeGenesis()
                genesis.layers = [layer for layer in _ALL_LAYERS if layer.name != missing]
                service = GoldAreaService(genesis, job, "pnl")
                self.assertEqual(service.load_context().missing_layers, (missing,))
                self.assertFalse(service.compute(GoldAreaRequest(job, "pnl")).ok)
                genesis.calls.com.assert_not_called()

    def test_incomplete_dual_side_blocks_before_any_editor_change(self):
        for missing in ("ct", "cb", "gtl", "gbl"):
            with self.subTest(missing=missing):
                self.genesis.layers = [layer for layer in _ALL_LAYERS if layer.name != missing]
                self.genesis.calls = Mock()
                self._assert_missing_layers_block((missing,), "成对齐备")

    def test_incomplete_single_side_blocks_before_any_editor_change(self):
        for present, missing in (("gtl", "ct"), ("ct", "gtl"), ("gbl", "cb"), ("cb", "gbl")):
            with self.subTest(present=present):
                self.genesis.layers = [layer for layer in _ALL_LAYERS if layer.name in (present, "gko")]
                self.genesis.calls = Mock()
                self._assert_missing_layers_block((missing,), "成对齐备")

    def test_no_paired_layers_blocks_even_with_gts_and_gbs(self):
        self.genesis.layers = [
            _ALL_LAYERS[-1],
            LayerMeta("gts", "board", "solder_mask", "top"),
            LayerMeta("gbs", "board", "solder_mask", "bottom"),
        ]
        self._assert_missing_layers_block(("gtl", "ct", "gbl", "cb"), "至少一面齐备")

    def test_unknown_step_and_blank_request_block(self):
        self.assertIn("不存在 Step", self.service.compute(GoldAreaRequest("JobX", "pnl_rot")).message)
        self.assertIn("请提供有效", self.service.compute(GoldAreaRequest(" ", "pnl")).message)

    def test_context_prefers_pnl_and_falls_back_to_active_step(self):
        with patch.dict(os.environ, self.step_naming_env, clear=True):
            context = self.service.load_context()
        self.assertEqual((context.job, context.step, context.steps), ("JobX", "pnl", ("edit", "pnl")))
        self.assertTrue(context.pnl_available)
        self.assertEqual(context.missing_layers, ())
        self.assertEqual(context.active_sides, (("gtl", "ct"), ("gbl", "cb")))
        self.assertTrue(context.ready)

        self.genesis.steps = ("edit", "set")
        self.genesis.get_active_context = Mock(return_value=("JobX", "edit"))
        with patch.dict(os.environ, self.step_naming_env, clear=True):
            context = self.service.load_context()
        self.assertEqual(context.step, "edit")
        self.assertFalse(context.pnl_available)

    def test_context_prefers_panel_aliases_with_a_single_step_query(self):
        service = GoldAreaService(self.genesis, "JobX", "pcs")
        for panel in ("panel", "PNL-1"):
            with self.subTest(panel=panel):
                self.genesis.steps = ("pcs", panel)
                self.genesis.calls.list_steps.reset_mock()
                context = service.load_context()
                self.assertTrue(context.ready, context.error_message)
                self.assertEqual(context.step, panel)
                self.assertTrue(context.pnl_available)
                self.genesis.calls.list_steps.assert_called_once_with("JobX")
                self.assertEqual(service.load_context("pcs").step, "pcs")
                invalid = service.load_context("unknown")
                self.assertFalse(invalid.ready)
                self.assertIn("不存在 Step unknown", invalid.error_message)
                self.assertTrue(invalid.pnl_available)

    def test_context_and_compute_preserve_listed_step_case(self):
        self.genesis.steps = ("EDIT", "PNL")
        self.assertEqual(self.service.load_context().step, "PNL")
        self.assertEqual(self.service.load_context(step="pnl").step, "PNL")
        result = self.service.compute(GoldAreaRequest("JobX", "pnl"))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.step, "PNL")
        self.assertIn("PNL 裸露铜面积", result.message)
        self.genesis.calls.open_step.assert_called_once_with("JobX", "PNL")

    def test_context_reports_missing_layers_and_error(self):
        self.genesis.layers = [layer for layer in _ALL_LAYERS if layer.name not in ("ct", "cb")]
        with patch.dict(os.environ, self.step_naming_env, clear=True):
            context = self.service.load_context()
        self.assertEqual(context.missing_layers, ("ct", "cb"))
        self.assertFalse(context.ready)

        self.genesis.get_active_context = Mock(side_effect=RuntimeError("未检测到当前打开的编辑器窗口"))
        with patch.dict(os.environ, self.step_naming_env, clear=True):
            context = self.service.load_context()
        self.assertIn("未检测到当前打开的编辑器窗口", context.error_message)
        self.assertFalse(context.ready)
        self.assertEqual(context.active_sides, ())

    def test_context_preserves_positional_error_message(self):
        context = GoldAreaContext("JobX", "pnl", (), (), True, (), "错误")
        self.assertEqual(context.error_message, "错误")
        self.assertEqual(context.active_sides, ())
        self.assertFalse(context.ready)


class AreaParsingTests(unittest.TestCase):
    def test_grouped_numbers_are_parsed_in_full(self):
        for answer, value, unit in (
            ("Area = 1,234.56 mm²", 1234.56, "mm2"),
            ("1,234,567.89 1.25", 1234567.89, ""),
            ("Exposed area is 12,345.67 cm²", 1234567., "cm2"),
            ("1,234", 1234., ""),
        ):
            with self.subTest(answer=answer):
                self.assertEqual(parse_area_answer(answer), (value, unit))

    def test_invalid_grouping_trailing_text_and_ambiguous_areas_are_rejected(self):
        for answer in ("Area = 1,23.45 mm²", "Area = 1,234,5", "Area = 12,34", "Area = 1.2.3",
                       "Area = 1.25 cm², Area = 2.5 cm²", "Area 1 Area 2", "Area = 1.23e",
                       "Area = 12.5 unknown", "top 50 bottom 10", "1e999 10", "1e308 m²",
                       "1.0 cm² 2.0 mm²", "Area = 1234.56 mm2 45", "1,23", "error 53"):
            with self.subTest(answer=answer):
                self.assertEqual(parse_area_answer(answer), (None, ""))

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

    def test_prefix_and_suffix_units_are_equivalent(self):
        for answer in ("Total Area (cm²): 12.5", "Area = 12.5 cm²", "cm² 12.5", "Area = cm² 12.5",
                       "Area cm2: 12.5", "Area cm² = 12.5", "cm2=12.5", "cm² 12.5 21.3",
                       "cm²12.5", "Area cm^2 = 12.5", "Exposed Area (cm2) = 12.5 cm²"):
            with self.subTest(answer=answer):
                self.assertEqual(parse_area_answer(answer), (1250.0, "cm2"))
        self.assertEqual(parse_area_answer("Total Area (sq. in): 1"), (645.16, "in2"))
        self.assertEqual(parse_area_answer("Area (DM2): 2"), (20000.0, "dm2"))
        self.assertEqual(parse_area_answer("Area (cm²): 1.25e2"), (12500.0, "cm2"))

    def test_conflicting_and_unknown_units_do_not_default_to_mm(self):
        for answer in ("Area (cm²) = 4 mm²", "Area (ft²): 3", "Area = 3 ft²", "cm² 3 dm²",
                       "area 12.5 cm2 = 3", "Area (cm²) = 3 mm2=4"):
            with self.subTest(answer=answer):
                self.assertEqual(parse_area_answer(answer), (None, ""))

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
        self.assertEqual(format_area_pair(-1), ("0.00", "0.0000"))
        self.assertEqual(format_area_pair(0.001), ("0.00", "0.0000"))
        self.assertEqual(format_area_pair(999.995), ("1,000.00", "0.1000"))
        self.assertEqual(format_area_pair(1000002.007), ("1,000,002.01", "100.0002"))


if __name__ == "__main__":
    unittest.main()
