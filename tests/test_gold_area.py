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

_ALL_LAYERS = (
    LayerMeta("gtl", "board", "signal", "top"),
    LayerMeta("gbl", "board", "signal", "bottom"),
    LayerMeta("ct", "board", "solder_mask", "top"),
    LayerMeta("cb", "board", "solder_mask", "none"),
    LayerMeta("gko", "board", "document", "none"),
)


class FakeGenesis(GenesisClient):
    """只实现沉镀金面积计算用到的协议面，其余继承真实 GenesisClient 的公共逻辑。"""

    def __init__(self):
        self.units = "inch"
        self.work_layer = "gko"
        self.affected_layers = ["gbl", "gtl"]
        self.steps = ("edit", "pnl")
        self.layers = list(_ALL_LAYERS)
        self.extra_layers = ()
        self.answer = "Exposed area = 1234.56 mm2"
        self.status = "0"
        self.cut_status = "0"
        self.cut_backups = False
        self.boom = ""
        self.opened = ""
        self.calls = Mock()

    def get_active_context(self):
        self.calls.get_active_context()
        return "JobX", "edit"

    def list_steps(self, job):
        self.calls.list_steps(job)
        return self.steps

    def do_info(self, args, *, units):
        self.calls.do_info(args, units=units)
        return {"gROW" + field: [getattr(layer, field) for layer in self.layers]
                for field in ("name", "context", "layer_type", "side")}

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
        if command == "get_work_layer":
            return "0", self.work_layer
        if command == "get_affect_layer":
            return "0", " ".join(self.affected_layers)
        if command == "work_layer":
            self.work_layer = params["name"]
        if command == "affected_layer":
            if params["mode"] == "all":
                self.affected_layers.clear()
            else:
                self.affected_layers.append(params["name"])
        if command == "flatten_layer":
            # 现场 flatten 会生成同名加 "-" 的拍平层
            self.layers.append(LayerMeta(params["target_layer"], "board", "solder_mask", "none"))
            return "0", ""
        if command == "sel_cut_data":
            if self.cut_backups:
                self.layers.append(LayerMeta(self.work_layer + "+++"))
            return self.cut_status, ""
        if command == "exposed_area":
            if self.boom:
                raise RuntimeError(self.boom)
            self.layers.extend(LayerMeta(name, "misc", "document", "none") for name in self.extra_layers)
            return self.status, self.answer
        if command == "delete_layer":
            self.layers = [layer for layer in self.layers if layer.name != params["layer"]]
            if self.work_layer == params["layer"]:
                self.work_layer = ""
            return "0", ""
        return "0", ""

    def vof(self):
        self.calls.vof()

    def von(self):
        self.calls.von()


class GoldAreaCommandTests(unittest.TestCase):
    def setUp(self):
        self.step_naming_env = isolate_step_naming(self)
        self.genesis = FakeGenesis()
        self.service = GoldAreaService(self.genesis)
        self.request = GoldAreaRequest("JobX", "pnl")

    def test_exposed_area_uses_flattened_masks_and_recording_params(self):
        result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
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

    def test_failed_selection_blocks_fill_and_exposed_area(self):
        original_com = self.genesis.com

        def reject_selection(command, **params):
            response = original_com(command, **params)
            return ("9", "无法选中拍平层") if command == "sel_all_feat" else response

        with patch.object(self.genesis, "com", side_effect=reject_selection), self.assertLogs(
            "xytd_cam.modules.gold_area", "ERROR",
        ):
            result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertIn("无法选中拍平层", result.message)
        commands = {item.args[0] for item in self.genesis.calls.com.call_args_list}
        self.assertTrue({"sel_cut_data", "exposed_area"}.isdisjoint(commands))

    def test_sel_cut_data_failure_aborts_before_exposed_area(self):
        """填铜失败必须中止，不能用错误口径的面积回报。"""
        self.genesis.cut_status = "5"
        result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertIn("sel_cut_data", result.message)
        names = [call.args[0] for call in self.genesis.calls.com.call_args_list]
        self.assertNotIn("exposed_area", names, "填铜失败后不得继续算面积")

    def test_sel_cut_data_exception_resets_selection_and_removes_new_layer(self):
        original_com = self.genesis.com

        def cut_raises(command, **params):
            response = original_com(command, **params)
            if command == "sel_cut_data":
                raise OSError("填铜管道中断")
            return response

        with patch.object(self.genesis, "com", side_effect=cut_raises):
            result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertIn("填铜管道中断", result.message)
        calls = self.genesis.calls.com.call_args_list
        cut_index = calls.index(call("sel_cut_data", **dict(SEL_CUT_DATA_PARAMS)))
        self.assertEqual(calls[cut_index + 1:cut_index + 3], [
            call("sel_clear_feat"), call("affected_layer", affected="no", mode="all"),
        ])
        self.assertNotIn("exposed_area", [item.args[0] for item in calls])
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS)
        self.assertEqual((self.genesis.work_layer, self.genesis.affected_layers), ("gko", ["gbl", "gtl"]))

    def test_only_expected_commands_and_units_restored(self):
        self.service.compute(self.request)
        issued = {call.args[0] for call in self.genesis.calls.com.call_args_list}
        self.assertEqual(issued, {"get_units", "units", "get_work_layer", "get_affect_layer", "get_disp_layers",
                                  "clear_layers", "display_layer", "work_layer",
                                  "flatten_layer", "affected_layer", "sel_clear_feat",
                                  "sel_all_feat", "sel_cut_data", "exposed_area", "delete_layer"})
        self.assertEqual(self.genesis.units, "inch")

    def test_result_reports_both_units_and_formats(self):
        result = self.service.compute(self.request)
        self.assertAlmostEqual(result.area_mm2, 1234.56, places=6)
        self.assertAlmostEqual(result.area_dm2, 0.123456, places=6)
        self.assertEqual(result.unit_hint, "mm2")
        self.assertIn("1,234.56 mm²", result.message)
        self.assertIn("0.1235 dm²", result.message)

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
        self.assertIn("计算沉镀金面积失败", result.message)
        self.assertEqual(self.genesis.units, "inch")

    def test_new_layers_are_deleted_and_noted(self):
        self.genesis.extra_layers = ("dist_map",)
        result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertTrue(any("dist_map" in note for note in result.cleanup_notes))
        names = [layer.name for layer in self.genesis.layers]
        self.assertNotIn("dist_map", names)
        self.assertNotIn("ct-", names)
        self.assertNotIn("cb-", names)
        self.assertIn("delete_layer", {call.args[0] for call in self.genesis.calls.com.call_args_list})

    def test_unrelated_new_layers_are_preserved_even_when_dist_map_is_created(self):
        self.genesis.extra_layers = ("manually_added", "dist_map", "dist_map_2")
        result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS + (LayerMeta("manually_added"), LayerMeta("dist_map_2")))
        self.assertEqual([c.kwargs["layer"] for c in self.genesis.calls.com.call_args_list
                          if c.args[0] == "delete_layer"], ["ct-", "cb-", "dist_map"])

    def test_cut_backups_are_cleaned_only_for_the_participating_sides(self):
        for job, backups in (("JobX", ["ct-+++", "cb-+++"]), ("1S123", ["ct-+++"])):
            with self.subTest(job=job):
                genesis = FakeGenesis()
                genesis.cut_backups = True
                genesis.layers.append(LayerMeta("fixture+++"))
                if job.startswith("1S"):
                    genesis.layers.append(LayerMeta("cb-+++"))
                baseline = genesis.layers.copy()
                genesis.extra_layers = ("dist_map", "manual+++")
                result = GoldAreaService(genesis).compute(GoldAreaRequest(job, "pnl"))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.area_mm2, 1234.56)
                self.assertEqual(genesis.layers, baseline + [LayerMeta("manual+++")])
                self.assertEqual([c.kwargs["layer"] for c in genesis.calls.com.call_args_list
                                  if c.args[0] == "delete_layer" and c.kwargs["layer"].endswith("+++")], backups)

    def test_backup_collision_after_flatten_stops_before_cut(self):
        original_com = self.genesis.com
        collision = LayerMeta("CT-+++")

        def inject(command, **params):
            response = original_com(command, **params)
            if command == "flatten_layer":
                self.genesis.layers.append(collision)
            return response

        with patch.object(self.genesis, "com", side_effect=inject):
            result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertIn(collision.name, result.message)
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS + (collision,))
        self.assertNotIn("sel_cut_data", [c.args[0] for c in self.genesis.calls.com.call_args_list])

    def test_unconfirmed_changed_and_late_backups_are_preserved(self):
        for stage in ("unexpected", "changed", "late"):
            with self.subTest(stage=stage):
                genesis = FakeGenesis()
                original_com = genesis.com
                backup = LayerMeta("ct-+++")
                signal = LayerMeta("ct-+++", "board", "signal", "top")

                def inject(command, **params):
                    if command == "sel_cut_data" and genesis.work_layer == "ct-" and stage != "late":
                        genesis.layers.append(signal if stage == "unexpected" else backup)
                    if command == "exposed_area" and stage == "changed":
                        genesis.layers[genesis.layers.index(backup)] = signal
                    if command == "exposed_area" and stage == "late":
                        genesis.layers.append(backup)
                    return original_com(command, **params)

                with patch.object(genesis, "com", side_effect=inject):
                    result = GoldAreaService(genesis).compute(self.request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(tuple(genesis.layers), _ALL_LAYERS + (backup if stage == "late" else signal,))
                if stage != "late":
                    self.assertIn("ct-+++", result.message)

    def test_failed_exposure_still_cleans_confirmed_cut_backups(self):
        self.genesis.cut_backups = True
        self.genesis.status = "9"
        result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS)

    def test_delete_success_with_remaining_backup_is_reported_without_retry(self):
        self.genesis.cut_backups = True
        original_com = self.genesis.com

        def leave_backup(command, **params):
            if command == "delete_layer" and params["layer"] == "ct-+++":
                return "0", ""
            return original_com(command, **params)

        with patch.object(self.genesis, "com", side_effect=leave_backup) as commands:
            result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(commands.call_args_list.count(call("delete_layer", layer="ct-+++")), 1)
        self.assertIn("删除后仍有同名辅助层，请核对：ct-+++", result.message)
        self.assertNotIn("已清理本次新增图层", result.message)

    def test_occupied_names_block_before_opening_either_side(self):
        for name in ("ct-", "CT-", "cb-", "CB-", "ct-+++", "CB-+++", "dist_map", "Dist_Map"):
            with self.subTest(name=name):
                genesis = FakeGenesis()
                genesis.layers.append(LayerMeta(name, "board", "signal", "top"))
                baseline = genesis.layers.copy()
                result = GoldAreaService(genesis).compute(self.request)
                self.assertFalse(result.ok)
                self.assertIn(name, result.message)
                genesis.calls.open_step.assert_not_called()
                genesis.calls.com.assert_not_called()
                self.assertEqual(genesis.layers, baseline)

    def test_single_side_guards_only_active_mask(self):
        layers = [layer for layer in _ALL_LAYERS if layer.name in ("gtl", "ct", "gko")]
        self.genesis.layers = layers + [LayerMeta("cb-")]
        self.genesis.affected_layers = ["gtl"]
        result = self.service.compute(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.layers, layers + [LayerMeta("cb-")])
        self.genesis.layers.append(LayerMeta("CT-"))
        self.genesis.calls.reset_mock()
        self.assertFalse(self.service.compute(self.request).ok)
        self.genesis.calls.com.assert_not_called()
        self.assertEqual(self.genesis.layers, layers + [LayerMeta("cb-"), LayerMeta("CT-")])

    def test_new_collision_before_second_flatten_spares_other_layer(self):
        original_com = self.genesis.com

        def inject(command, **params):
            if command == "sel_cut_data":
                self.genesis.layers.append(LayerMeta("cb-"))
            return original_com(command, **params)

        with patch.object(self.genesis, "com", side_effect=inject):
            result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS + (LayerMeta("cb-"),))
        self.assertEqual([c.kwargs["target_layer"] for c in self.genesis.calls.com.call_args_list
                          if c.args[0] == "flatten_layer"], ["ct-"])

    def test_unconfirmed_flatten_never_cuts_or_deletes(self):
        original_com = self.genesis.com

        def missing_target(command, **params):
            if command == "flatten_layer":
                self.genesis.layers.append(LayerMeta("manually_added"))
                return "0", ""
            return original_com(command, **params)

        with patch.object(self.genesis, "com", side_effect=missing_target):
            result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS + (LayerMeta("manually_added"),))
        self.assertTrue({"sel_cut_data", "delete_layer", "exposed_area"}.isdisjoint(
            c.args[0] for c in self.genesis.calls.com.call_args_list))

    def test_unconfirmed_dist_map_is_preserved(self):
        original_com = self.genesis.com
        distance = LayerMeta("dist_map", "board", "signal", "top")

        def add_signal(command, **params):
            if command == "exposed_area":
                self.genesis.layers.append(distance)
            return original_com(command, **params)

        with patch.object(self.genesis, "com", side_effect=add_signal):
            result = self.service.compute(self.request)
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS + (distance,))
        self.assertTrue(any("dist_map" in note for note in result.cleanup_notes))

    def test_replaced_mask_invalidates_area_and_is_preserved(self):
        original_com = self.genesis.com
        replacement = LayerMeta("ct-", "board", "signal", "top")

        def replace_layers(command, **params):
            if command == "exposed_area":
                self.genesis.layers = [layer for layer in self.genesis.layers if layer.name != "ct-"] + [replacement]
            return original_com(command, **params)

        with patch.object(self.genesis, "com", side_effect=replace_layers):
            result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS + (replacement,))
        self.assertTrue(any("ct-" in note for note in result.cleanup_notes))

    def test_wrong_or_incomplete_flattened_mask_is_never_cut_or_deleted(self):
        for unexpected in (
            LayerMeta("ct-", "board", "signal", "top"), LayerMeta("ct-", "", "solder_mask", "none"),
            LayerMeta("ct-", "misc", "document", ""), LayerMeta("ct-", "board", "", "top"),
        ):
            with self.subTest(layer=unexpected):
                genesis = FakeGenesis()
                original_com = genesis.com

                def inject(command, **params):
                    if command == "flatten_layer":
                        genesis.layers.append(unexpected)
                        return "0", ""
                    return original_com(command, **params)

                with patch.object(genesis, "com", side_effect=inject):
                    result = GoldAreaService(genesis).compute(self.request)
                self.assertFalse(result.ok)
                self.assertEqual(tuple(genesis.layers), _ALL_LAYERS + (unexpected,))
                self.assertTrue({"sel_cut_data", "delete_layer", "exposed_area"}.isdisjoint(
                    c.args[0] for c in genesis.calls.com.call_args_list))

    def test_failed_exposed_area_does_not_claim_new_layers(self):
        self.genesis.extra_layers = ("dist_map", "manual")
        self.genesis.status = "9"
        result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS + (LayerMeta("dist_map"), LayerMeta("manual")))

    def test_missing_metadata_never_authorizes_cleanup_by_default_values(self):
        self.genesis.extra_layers = ("dist_map",)
        original_info = self.genesis.do_info

        def missing_context(*args, **kwargs):
            matrix = original_info(*args, **kwargs)
            if "dist_map" in matrix["gROWname"]:
                del matrix["gROWcontext"]
            return matrix

        with patch.object(self.genesis, "do_info", side_effect=missing_context):
            result = self.service.compute(self.request)
        self.assertFalse(result.ok)
        self.assertIn("dist_map", [layer.name for layer in self.genesis.layers])
        self.assertNotIn("delete_layer", [event.args[0] for event in self.genesis.calls.com.call_args_list])
        self.assertTrue(any("清理未确认" in note for note in result.cleanup_notes))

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


if __name__ == "__main__":
    unittest.main()
