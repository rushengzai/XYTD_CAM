"""Gold area cleanup cases."""

from __future__ import annotations

from unittest.mock import call, patch
from xytd_cam.modules.gold_area import GoldAreaService, SEL_CUT_DATA_PARAMS
from xytd_cam.ui.contracts import GoldAreaRequest, LayerMeta

if __package__:
    from .gold_area_fake import _ALL_LAYERS, FakeGenesis
else:
    from gold_area_fake import _ALL_LAYERS, FakeGenesis


class _GoldAreaCleanupCases:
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

    def test_coverlay_masks_and_inherited_backups_are_cleaned(self):
        for attrs in (("board", "coverlay", "top"), ("misc", "misc", "top")):
            with self.subTest(attrs=attrs):
                genesis = FakeGenesis()
                genesis.layers[2] = LayerMeta("ct", *attrs)
                baseline = genesis.layers.copy()
                original_com = genesis.com

                def inherit(command, **params):
                    response = original_com(command, **params)
                    if command == "flatten_layer":
                        genesis.layers[-1] = LayerMeta("ct-", *attrs)
                    if command == "sel_cut_data":
                        genesis.layers.insert(1, LayerMeta("ct-+++", *attrs))
                    return response

                with patch.object(genesis, "com", side_effect=inherit):
                    result = GoldAreaService(genesis).compute(GoldAreaRequest("1S123", "pnl"))
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.area_mm2, 1234.56)
                self.assertEqual(genesis.layers, baseline)
                self.assertEqual([c.kwargs["layer"] for c in genesis.calls.com.call_args_list
                                  if c.args[0] == "delete_layer"], ["ct-", "ct-+++"])

    def test_unproven_ordinary_backups_are_preserved(self):
        for additions in (
            (LayerMeta("ct-+++", "", "document", "none"),),
            (LayerMeta("ct-+++", "misc", "", "none"),),
            (LayerMeta("ct-+++", "misc", "document", ""),),
            (LayerMeta("ct-+++", "board", "coverlay", "top"),),
            (LayerMeta("CT-+++"),),
            (LayerMeta("ct-+++"), LayerMeta("external")),
        ):
            with self.subTest(additions=additions):
                genesis = FakeGenesis()
                original_com = genesis.com

                def inject(command, **params):
                    response = original_com(command, **params)
                    if command == "sel_cut_data":
                        genesis.layers.extend(additions)
                    return response

                with patch.object(genesis, "com", side_effect=inject):
                    result = GoldAreaService(genesis).compute(GoldAreaRequest("1S123", "pnl"))
                self.assertTrue(result.ok, result.message)
                self.assertIn(additions[0].name, result.message)
                self.assertEqual(tuple(genesis.layers), _ALL_LAYERS + additions)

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
        self.assertIn("拍平后未确认目标层 ct-", result.message)
        mask = LayerMeta("ct-", "board", "solder_mask", "none")
        self.assertEqual(tuple(self.genesis.layers), _ALL_LAYERS + (mask, collision))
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
