"""Drawing rebuild cases."""

from unittest.mock import patch
from xytd_cam.core.genesis_client import GenesisCommunicationError
from xytd_cam.modules.makedwg import MakeDwgService


class _DrawingRebuildCases:
    def _manually_adjusted(self):
        previous = {"edit-dwg": ["#P 0.001 2 r200 P 0 0 N ;.manual=yes", "#P 0.001 2 r100 N 0 0 N"],
                    "edit-dwg-frame": ["#L 0 0 100.002 0 r20 P 0"]}
        self.cam.special_layers.update(previous)
        self.cam.contents.update({layer: rows.copy() for layer, rows in previous.items()})
        return previous

    def test_rebuild_rejects_reordered_backup_before_clearing_either_original(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def reorder(command, **params):
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"].startswith("xytd_old0_"):
                self.cam.contents[params["target_layer"]].reverse()
            return reply

        with patch.object(self.cam, "com", side_effect=reorder):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("备份复核失败", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertEqual(self.cam.special_layers, {"gko", *previous})
        for layer in previous:
            self.assertEqual(self.cam.contents[layer], previous[layer])

    def test_rebuild_frame_write_error_restores_manual_adjustments_and_frame(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def fail(command, **params):
            if command == "sel_copy_other" and params["target_layer"] == "edit-dwg-frame" and "42ref" in self.cam.affected:
                return "18", "frame merge failed"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("frame merge failed", result.message)
        self.assertNotIn("恢复未确认", result.message)
        self.assertEqual(self.cam.special_layers, {"gko", *previous})
        for layer in previous:
            self.assertEqual(self.cam.contents[layer], previous[layer])
        self.assertEqual(len(self.cam.params("sel_delete")), 3)

    def test_rebuild_rollback_keeps_concurrent_manual_adjustment_and_backup(self):
        previous = self._manually_adjusted()
        send = self.cam.com
        manual = "#P 2 4 r200 P 0 0 N ;.manual=yes"

        def fail(command, **params):
            if command == "sel_copy_other" and params["target_layer"] == "edit-dwg-frame" and "42ref" in self.cam.affected:
                self.cam.contents["edit-dwg"].append(manual)
                return "18", "frame merge failed"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn(manual, self.cam.contents["edit-dwg"])
        self.assertEqual(self.cam.contents["edit-dwg-frame"], previous["edit-dwg-frame"])
        backup, = self.cam.special_layers.difference({"gko", *previous})
        self.assertIn(backup, result.message)
        self.assertIn("保留现场", result.message)
        self.assertEqual(self.cam.contents[backup], previous["edit-dwg"])

    def test_rebuild_refuses_wrong_affected_layers_before_clear(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def wrong_output(command, **params):
            if (command == "get_affect_layer" and self.cam.affected == {"edit-dwg"}
                    and any(p["target_layer"].startswith("xytd_old0_") for p in self.cam.params("sel_copy_other"))):
                return "0", "edit-dwg other"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=wrong_output):
            result = self.generate("a")
        self.assertTrue(self.cam.params("sel_move_other"))
        self.assertFalse(result.ok)
        self.assertIn("影响层", result.message)
        self.assertIn("停止清空", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        for layer in previous:
            self.assertEqual(self.cam.contents[layer], previous[layer])

    def test_rebuild_refuses_truncated_old_record_even_when_count_matches(self):
        self._manually_adjusted()
        self.cam.contents["edit-dwg"] = ["#P"]
        result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("图元记录", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertFalse(self.cam.params("create_layer"))

    def test_rebuild_no_commands_to_another_job_after_backup(self):
        previous = self._manually_adjusted()
        self.service = MakeDwgService(self.cam, pid=42)
        self.cam.get_active_context.side_effect = None
        self.cam.get_active_context.return_value = ("JobX", "edit")
        send = self.cam.com
        calls_after_switch = []

        def switch(command, **params):
            if self.cam.get_active_context.return_value != ("JobX", "edit"):
                calls_after_switch.append(command)
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"].startswith("xytd_old0_"):
                self.cam.get_active_context.return_value = ("JobB", "pnl")
            return reply

        with patch.object(self.cam, "com", side_effect=switch):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("已切换", result.message)
        self.assertFalse(calls_after_switch)
        backup, = [name for name in self.cam.special_layers if name.startswith("xytd_old0_")]
        self.assertIn(backup, result.message)
        self.assertEqual(self.cam.contents[backup], previous["edit-dwg"])

    def test_rebuild_missing_canvas_with_new_manual_edit_is_preserved(self):
        previous = self._manually_adjusted()
        self.cam.special_layers.remove("edit-dwg")
        self.cam.contents.pop("edit-dwg")
        send = self.cam.com
        manual = "#P 2 4 r200 P 0 0 N ;.manual=yes"

        def change(command, **params):
            reply = send(command, **params)
            if command == "create_layer" and params["layer"] == "edit-dwg":
                self.cam.contents["edit-dwg"].append(manual)
            return reply

        with patch.object(self.cam, "com", side_effect=change):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertEqual(self.cam.contents["edit-dwg"], [manual])
        self.assertEqual(self.cam.contents["edit-dwg-frame"], previous["edit-dwg-frame"])

    def test_rebuild_unknown_backup_creation_reports_exact_name(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def lose_reply(command, **params):
            reply = send(command, **params)
            if command == "create_layer" and params["layer"].startswith("xytd_old0_"):
                self.cam._communication_error = "reply lost"
                raise GenesisCommunicationError("reply lost")
            return reply

        with patch.object(self.cam, "com", side_effect=lose_reply):
            result = self.generate("a")
        self.assertFalse(result.ok)
        backup, = [name for name in self.cam.special_layers if name.startswith("xytd_old0_")]
        self.assertIn(backup, result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], previous["edit-dwg"])
        self.assertFalse(self.cam.params("sel_delete"))

    def test_rebuild_detects_adjustment_during_layout_before_backup(self):
        previous = self._manually_adjusted()
        send = self.cam.com
        pad = "#P 0 0 r300 P 0 0 N"

        def change(command, **params):
            reply = send(command, **params)
            if command == "sel_move_other" and params["target_layer"] == "42new":
                self.cam.contents["edit-dwg"].append(pad)
            return reply

        with patch.object(self.cam, "com", side_effect=change):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("排版期间", result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], previous["edit-dwg"] + [pad])
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertFalse([p for p in self.cam.params("create_layer") if p["layer"].startswith("xytd_old")])

    def test_rebuild_broken_restore_preserves_named_verified_backup(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def fail(command, **params):
            if command == "sel_copy_other" and params["target_layer"] == "edit-dwg":
                return "18", "cannot write"
            return send(command, **params)

        with patch.object(self.cam, "com", side_effect=fail):
            result = self.generate("a")
        self.assertFalse(result.ok)
        backup, = self.cam.special_layers.difference({"gko", *previous})
        self.assertIn(backup, result.message)
        self.assertIn("恢复未确认", result.message)
        self.assertEqual(self.cam.contents[backup], previous["edit-dwg"])
        self.assertEqual(self.cam.contents["edit-dwg-frame"], previous["edit-dwg-frame"])

    def test_rebuild_import_error_and_unrelated_new_layer_do_not_claim_old_graphics(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def fail(command, **params):
            if command == "input_manual":
                self.cam.special_layers.add("someone_else")
                self.cam.contents["someone_else"] = ["#P 0 2 r900 P 0 0 N"]
            return send(command, **params)

        self.cam.errors["input_manual", None] = ("12", "invalid DXF")
        with patch.object(self.cam, "com", side_effect=fail):
            result = self.generate("a", add_frame=True)
        self.assertFalse(result.ok)
        self.assertIn("invalid DXF", result.message)
        self.assertEqual(self.cam.special_layers, {"gko", *previous, "someone_else"})
        self.assertFalse(self.cam.params("sel_delete"))
        for layer in previous:
            self.assertEqual(self.cam.contents[layer], previous[layer])

    def test_rebuild_lost_reply_keeps_backup_without_sending_more_commands(self):
        previous = self._manually_adjusted()
        send = self.cam.com

        def disconnect(command, **params):
            if self.cam.communication_failed:
                self.fail(f"断管后仍下发 {command}")
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"] == "edit-dwg":
                self.cam._communication_error = "reply lost"
                raise GenesisCommunicationError("reply lost")
            return reply

        with patch.object(self.cam, "com", side_effect=disconnect):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("恢复未确认", result.message)
        self.assertIn("不要重复生成", result.message)
        backup, = [name for name in self.cam.special_layers if name.startswith("xytd_old0_")]
        self.assertIn(backup, result.message)
        self.assertEqual(self.cam.contents[backup], previous["edit-dwg"])
        self.assertEqual(self.cam.contents["edit-dwg-frame"], previous["edit-dwg-frame"])

    def test_rebuild_preserves_pad_moved_after_only_canvas_backup(self):
        self.cam.special_layers.add("edit-dwg")
        self.cam.contents["edit-dwg"] = ["#P 0 1 r50 P 0 0 N"]
        moved = "#P 1 1 r50 P 0 0 N"
        send = self.cam.com

        def adjust(command, **params):
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"].startswith("xytd_old0_"):
                self.cam.contents["edit-dwg"][0] = moved
            return reply

        with patch.object(self.cam, "com", side_effect=adjust):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("edit-dwg 备份后出现微调", result.message)
        self.assertFalse(self.cam.params("sel_delete"))
        self.assertEqual(self.cam.contents["edit-dwg"], [moved])
        self.assertEqual(self.cam.special_layers, {"gko", "edit-dwg"})

    def test_rebuild_preserves_changed_frame_width_and_restores_canvas(self):
        previous = self._manually_adjusted()
        adjusted = previous["edit-dwg-frame"][0].replace("r20", "r30")
        send = self.cam.com

        def adjust(command, **params):
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"] == "edit-dwg":
                self.cam.contents["edit-dwg-frame"][0] = adjusted
            return reply

        with patch.object(self.cam, "com", side_effect=adjust):
            result = self.generate("a", add_frame=False)
        self.assertFalse(result.ok)
        self.assertIn("edit-dwg-frame 备份后出现微调", result.message)
        self.assertNotIn("恢复未确认", result.message)
        self.assertEqual(self.cam.contents["edit-dwg-frame"], [adjusted])
        self.assertEqual(self.cam.contents["edit-dwg"], previous["edit-dwg"])
        self.assertEqual(self.cam.special_layers, {"gko", *previous})

    def test_rebuild_rollback_rechecks_content_after_isolating_target(self):
        previous = self._manually_adjusted()
        self.cam.errors["zoom_home", None] = ("17", "zoom error")
        moved = "#P 9 4 r100 P 0 0 N"
        send = self.cam.com

        def adjust(command, **params):
            reply = send(command, **params)
            if (command == "get_affect_layer" and self.cam.affected == {"edit-dwg"}
                    and self.cam.params("zoom_home")):
                self.cam.contents["edit-dwg"][0] = moved
            return reply

        with patch.object(self.cam, "com", side_effect=adjust):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("保留现场", result.message)
        self.assertEqual(self.cam.contents["edit-dwg"][0], moved)
        backup, = self.cam.special_layers.difference({"gko", *previous})
        self.assertIn(backup, result.message)
        self.assertEqual(self.cam.contents[backup], previous["edit-dwg"])

    def test_rebuild_cannot_overwrite_adjustment_after_backup(self):
        previous = self._manually_adjusted()
        send = self.cam.com
        pad = "#P 0 0 r300 P 0 0 N"

        def adjust(command, **params):
            reply = send(command, **params)
            if command == "sel_copy_other" and params["target_layer"].startswith("xytd_old1_"):
                self.cam.contents["edit-dwg"].append(pad)
            return reply

        with patch.object(self.cam, "com", side_effect=adjust):
            result = self.generate("a")
        self.assertFalse(result.ok)
        self.assertIn("微调", result.message)
        self.assertEqual(self.cam.contents["edit-dwg"], previous["edit-dwg"] + [pad])
        self.assertFalse(self.cam.params("sel_delete"))
