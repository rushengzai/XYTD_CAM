"""Slot readback cases."""

from __future__ import annotations

from unittest.mock import patch
from xytd_cam.modules.slot_add_one import SlotAddOneService, verify_slot_table
from xytd_cam.ui.contracts import SlotAddOneRequest

if __package__:
    from .slot_tool_fake import FakeGenesis, _tool
else:
    from slot_tool_fake import FakeGenesis, _tool


class _SlotReadbackCases:
    def test_slot_host_mil_echo_keeps_original_write_and_refresh_checks(self):
        from dataclasses import replace

        self.client.tables["f01"] = [dict(_tool("slot", 499.87), num=2), dict(_tool("slot", 500.13), num=3)]
        preview = dict(self.service.load_context().tools_by_layer)
        original = self.client.com

        def com(command, **params):
            reply = original(command, **params)
            if command == "tools_set":
                self.client.tables["f01"][0]["drill_size"] = "501.88"
            return reply

        with patch.object(self.client, "com", side_effect=com):
            result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01",)), preview=preview)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.changed, 2)
        self.assertIn("实际回读 501.88", result.message)
        self.assertEqual([p["drill_size"] for c, p in self.client.commands if c == "tools_tab_add"],
                         ["501.87", "502.13"])
        actual = dict(self.service.load_context().tools_by_layer)["f01"]
        verify_slot_table("JobX/edit/f01", preview["f01"], actual, "刷新复核")
        for index, patch_values in ((0, dict(drill_size_um=501.86)), (0, dict(drill_size_um=501.89)),
                                    (0, dict(finish_size_um=0.01)), (1, dict(drill_size_um=502.14)),
                                    (0, dict(number=9)), (0, dict(shape="hole"))):
            rows = list(actual)
            rows[index] = replace(rows[index], **patch_values)
            with self.subTest(values=patch_values), self.assertRaises(ValueError):
                verify_slot_table("JobX/edit/f01", preview["f01"], rows, "刷新复核")

    def test_fractional_slots_survive_preview_rpc_write_and_refresh(self):
        from xytd_cam.core.rpc_codec import decode_request, decode_response, encode_request, encode_response

        self.client.tables["f01"] = [
            dict(_tool("hole", 400, 400), num=1, count=47),
            dict(_tool("slot", 499.87), num=2, count=1),
            dict(_tool("slot", 500.13), num=3, count=2),
            dict(_tool("hole", 250.14, 249.875), num=26, count=5),
            dict(_tool("slot", 1299.975, 1299.25), num=34, count=3),
        ]
        _, context, _, _ = decode_response(encode_response(True, self.service.load_context()))
        self.assertEqual(context.default_layers, ("f01",))
        self.assertEqual(context.layers[0].slot_count, 3)
        preview = dict(context.tools_by_layer)
        self.assertEqual([tool.new_drill_size_um for tool in preview["f01"]],
                         [0, 501.87, 502.13, 0, 1301.975])
        request = SlotAddOneRequest("JobX", "edit", ("f01",))
        _, _, args, kwargs = decode_request(encode_request("slot_add_one", "apply", (request,),
                                                          {"preview": preview}))
        result = self.service.apply(*args, **kwargs)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.changed, 3)
        self.assertIn("499.87 → 501.87", result.message)
        adds = [p for cmd, p in self.client.commands if cmd == "tools_tab_add"]
        self.assertEqual([(p["num"], p["shape"], p["finish_size"], p["drill_size"]) for p in adds], [
            (1, "hole", 400, 400), (2, "slot", 0, "501.87"), (3, "slot", 0, "502.13"),
            (26, "hole", "249.875", "250.14"), (34, "slot", "1299.25", "1301.975"),
        ])
        _, fresh, _, _ = decode_response(encode_response(True, self.service.load_context()))
        actual = dict(fresh.tools_by_layer)["f01"]
        verify_slot_table("JobX/edit/f01", preview["f01"], actual, "刷新复核")
        self.assertEqual([t.drill_size_um for t in actual], [400, 501.87, 502.13, 250.14, 1301.975])

    def test_fractional_conflict_or_precision_loss_on_second_layer_prevents_all_writes(self):
        for rows, reason in (
                ([_tool("slot", 499.87), _tool("hole", 501.87)], "重复"),
                ([_tool("slot", 499.87), _tool("hole", 501.88)], "重复"),
                ([_tool("slot", 499.87), _tool("slot", 499.88)], "重复"),
                ([_tool("slot", 126.02), _tool("hole", 128.02)], "重复"),
                ([_tool("slot", "499.87000000000000001")], "drill_size"),
                ([_tool("slot", "0.1234567890123456")], "精度")):
            with self.subTest(rows=rows):
                self.client.tables["1.txt"] = rows
                result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01", "1.txt")))
                self.assertFalse(result.ok)
                self.assertIn("1.txt", result.message)
                self.assertIn(reason, result.message)
                self.assertFalse(any(cmd.startswith("tools_") for cmd, _ in self.client.commands))

    def test_fractional_slot_rounded_by_host_stops_before_next_layer(self):
        self.client.tables["f01"] = [dict(_tool("slot", 499.87), num=26)]
        self.client.tables["1.txt"] = [_tool("slot", 500.13)]
        original = self.client.com

        def com(command, **params):
            reply = original(command, **params)
            if command == "tools_set":
                self.client.tables["f01"][0]["drill_size"] = "502"
            return reply

        with patch.object(self.client, "com", side_effect=com):
            result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01", "1.txt")))
        self._assert_readback_failure(result, 26, "501.87", "502")
        self.assertEqual([p["layer"] for c, p in self.client.commands if c == "tools_set"], ["f01"])

    def test_conflict_anywhere_aborts_before_writing(self):
        self.client.tables["1.txt"] = [_tool("hole", 504), _tool("slot", 502, 500)]
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("1.txt", "f01")))
        self.assertFalse(result.ok)
        self.assertIn("重复", result.message)
        self.assertEqual(self._planned("f01"), [200, 2000, 501])
        self.assertEqual(self._planned("1.txt"), [504, 502])
        self.assertFalse([name for name, _ in self.client.commands if name.startswith("tools_tab")])

    def test_unknown_layer_is_rejected(self):
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("gtl",)))
        self.assertFalse(result.ok)
        self.assertIn("不存在钻孔层", result.message)

    def test_empty_selection_is_rejected(self):
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ()))
        self.assertFalse(result.ok)
        self.assertIn("至少勾选", result.message)

    def test_unsafe_attribute_fails_closed(self):
        self.client.tables["f01"] = [_tool("slot", 500, 500, bit="ab c")]
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01",)))
        self.assertFalse(result.ok)
        self.assertIn("刀具表", result.message)
        self.assertEqual(self._planned("f01"), [500])

    def test_unknown_tool_type_fails_closed(self):
        self.client.tables["f01"] = [_tool("slot", 500, 500, type_="mystery")]
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01",)))
        self.assertFalse(result.ok)
        self.assertEqual(self._planned("f01"), [500])

    def test_readback_mismatch_is_reported(self):
        self.client.ignore_set = True
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01",)))
        self.assertFalse(result.ok)
        self.assertIn("不一致", result.message)

    def test_preview_round_trip_rejects_stale_repeat_before_any_write(self):
        from xytd_cam.core.rpc_codec import decode_request, encode_request

        preview = dict(self.service.load_context().tools_by_layer)
        request = SlotAddOneRequest("JobX", "edit", ("f01",))
        _, _, args, kwargs = decode_request(encode_request("slot_add_one", "apply", (request,),
                                                          {"preview": preview}))
        result = self.service.apply(*args, **kwargs)
        self.assertTrue(result.ok, result.message)
        self.client.commands.clear()
        duplicate = self.service.apply(*args, **kwargs)
        self.assertFalse(duplicate.ok)
        self.assertIn("刷新", duplicate.message)
        self.assertEqual(self._planned("f01")[-1], 503)
        self.assertFalse(any(cmd.startswith("tools_") for cmd, _ in self.client.commands))

    def test_incomplete_second_table_is_not_prefetched_as_empty_or_written(self):
        self.client.tables["1.txt"] = [_tool("slot", 800, 800)]
        self.client.tables["1.txt"][0]["finish_size"] = ""
        with self.assertLogs("xytd_cam.modules.slot_add_one", "WARNING"):
            context = self.service.load_context()
            result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01", "1.txt")))
        self.assertIn("f01", dict(context.tools_by_layer))
        self.assertNotIn("1.txt", dict(context.tools_by_layer))
        self.assertFalse(result.ok)
        self.assertIn("1.txt", result.message)
        self.assertFalse(any(cmd.startswith("tools_") for cmd, _ in self.client.commands))

    def _apply_with_readback(self, field, value):
        """仅改变 tools_set 后的 TOOL 回显，不影响写前计划。"""
        original = self.client.do_info

        def read(args, units="mm"):
            info = original(args, units)
            if any(name == "tools_set" for name, _ in self.client.commands):
                if value is None:
                    del info[field]
                else:
                    info[field][-1] = value
            return info

        with patch.object(self.client, "do_info", side_effect=read):
            result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01",)))
        self.assertEqual(self._planned("f01")[-1], 503)
        return result

    def _assert_readback_failure(self, result, number, expected, actual):
        self.assertFalse(result.ok, result.message)
        self.assertIn("f01", result.message)
        self.assertRegex(result.message, rf"(?:刀号?|#)\s*{number}(?!\d)")
        self.assertRegex(result.message, "期望|预期")
        self.assertIn("实际", result.message)
        self.assertRegex(result.message, rf"(?<!\d){expected}(?!\d)")
        self.assertIn(actual, result.message)
        self.assertIn("不要重复执行", result.message)

    def test_readback_rejects_wrong_shape_even_when_drill_size_matches(self):
        result = self._apply_with_readback("gTOOLshape", "hole")
        self._assert_readback_failure(result, 3, "slot", "hole")

    def test_readback_rejects_reassigned_number_with_matching_sizes(self):
        result = self._apply_with_readback("gTOOLnum", "26")
        self._assert_readback_failure(result, 3, "503", "26")

    def test_swapped_round_counts_stop_next_layer_even_if_sizes_match(self):
        self.client.tables["f01"][0]["count"] = 17
        self.client.tables["1.txt"] = [_tool("slot", 800, 800)]
        original = self.client.do_info

        def read(args, units="mm"):
            info = original(args, units)
            if "/f01 " in args and any(c == "tools_set" for c, _ in self.client.commands):
                info["gTOOLcount"][:2] = ["1", "17"]
            return info

        with patch.object(self.client, "do_info", side_effect=read):
            result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01", "1.txt")))
        self._assert_readback_failure(result, 1, "17", "实际 1")
        self.assertIn("加工数", result.message)
        self.assertEqual(result.layers, ("f01",))
        self.assertEqual([p["layer"] for c, p in self.client.commands if c == "tools_set"], ["f01"])
        self.assertEqual(self.client.units, "inch")

    def test_readback_rejects_changed_finish_size(self):
        result = self._apply_with_readback("gTOOLfinish_size", "501")
        self._assert_readback_failure(result, 3, "500", "501")

    def test_missing_readback_column_is_not_a_verified_zero(self):
        self.client.tables["f01"] = [_tool("slot", 501, 0)]
        result = self._apply_with_readback("gTOOLfinish_size", None)
        self._assert_readback_failure(result, 1, "0", "finish_size")
        self.assertRegex(result.message, "缺失|缺少|未返回")

    def test_readback_rejects_fractional_drill_size_before_rounding(self):
        result = self._apply_with_readback("gTOOLdrill_size", "502.6")
        self._assert_readback_failure(result, 3, "503", "502.6")

    def test_failed_readback_stops_before_rebuilding_the_next_layer(self):
        self.client.tables["1.txt"] = [_tool("slot", 800, 800)]
        self.client.ignore_set = True
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("f01", "1.txt")))
        self.assertEqual([p["layer"] for cmd, p in self.client.commands if cmd == "tools_set"], ["f01"])
        self.assertEqual(sum(cmd == "tools_tab_reset" for cmd, _ in self.client.commands), 1)
        self.assertEqual(self.client.units, "inch")
        self._assert_readback_failure(result, 3, "503", "501")

    def test_success_and_failure_log_job_step_layer_and_readback_sizes(self):
        for actual, ok in (("503", True), ("502.6", False)):
            with self.subTest(actual=actual):
                self.client = FakeGenesis()
                self.service = SlotAddOneService(self.client)
                with self.assertLogs("xytd_cam.modules.slot_add_one", "INFO") as logs:
                    result = self._apply_with_readback("gTOOLdrill_size", actual)
                self.assertEqual(result.ok, ok, result.message)
                text = "\n".join(logs.output)
                for value in ("JobX", "edit", "f01", "503", actual):
                    self.assertIn(value, text)
                self.assertRegex(text, "期望|预期|expected")
                self.assertRegex(text, "实际|actual")

    def test_multiple_layers_are_written_in_selection_order(self):
        self.client.tables["1.txt"] = [_tool("slot", 800, 800)]
        result = self.service.apply(SlotAddOneRequest("JobX", "edit", ("1.txt", "f01")))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.layers, ("1.txt", "f01"))
        self.assertEqual(self._planned("1.txt"), [802])
        self.assertEqual(self._planned("f01"), [200, 2000, 503])
