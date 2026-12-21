"""Slot readback cases."""

from __future__ import annotations

from unittest.mock import patch
from xytd_cam.modules.slot_add_one import SlotAddOneService
from xytd_cam.ui.contracts import SlotAddOneRequest

if __package__:
    from .slot_tool_fake import FakeGenesis, _tool
else:
    from slot_tool_fake import FakeGenesis, _tool


class _SlotReadbackCases:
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
