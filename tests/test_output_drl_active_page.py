"""普通钻带批次必须按实时编辑页清孔和导出，失去凭证后禁止跨页收尾。"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import call

if __package__:
    from . import test_output_drl as drl
else:
    import test_output_drl as drl


_EDIT = ("JobX", "edit")
_PANEL = ("JobX", "pnl")
_OTHER = ("Other", "pnl")


class _PageFault(drl.FakeGenesis):
    """按命令实际发生的时刻注入故障。open_entity 的请求参数不能证明当前页。"""

    def __init__(self, trigger="", *, opening=3, occurrence=1, wrong=_OTHER, once=False):
        super().__init__()
        self.units = "mm"
        self.live = _EDIT
        self.trigger = trigger
        self.opening = opening
        self.remaining = occurrence
        self.wrong = wrong
        self.once = once
        self.opens = []
        self.events = []
        self.cut = None
        self.previous = None
        self.preflight_read = False

    def _trip(self, name):
        if self.trigger != name or len(self.opens) != self.opening:
            return False
        self.remaining -= 1
        if self.remaining:
            return False
        self.previous = self.live
        self.live = self.wrong
        self.cut = len(self.events)
        return True

    def get_active_context(self, *, live=False):
        page = super().get_active_context(live=live)
        if live and self.once and self.previous is not None:
            self.live, self.previous = self.previous, None
        return page

    def do_info_text(self, args, units="mm"):
        text = super().do_info_text(args, units=units)
        if args.endswith(" -d FEATURES -o break_sr"):
            self.preflight_read = True
            self._trip("preflight")
        return text

    def do_info(self, args, units="mm"):
        result = super().do_info(args, units=units)
        if " -d ROW" in args:
            if self.opens and len(self.pages("chklist_close")) == len(self.opens):
                self._trip("matrix_after_close")
            elif self.preflight_read:
                self._trip("matrix_before_open")
        return result

    def aux(self, command, **params):
        self.events.append((command, self.live))
        result = super().aux(command, **params)
        if command == "set_group" and self._trip("reject_group"):
            return "19", "test rejection"
        self._trip(command)
        return result

    def com(self, command, **params):
        self.events.append((command, self.live))
        result = super().com(command, **params)
        if command == "open_entity":
            self.opens.append(params["name"])
            if self._trip("missing_group"):
                return "0", "  "
        self._trip(command)
        return result

    def pages(self, name):
        return [page for cmd, page in self.events if cmd == name]


class OutputDrlActivePageTests(drl.OutputDrlCase):
    def _run(self, client, **kwargs):
        # 每轮有独立的正式目标和原文件，避免待复核记录拦住下一轮注入。
        target = self.target / str(len(list(self.target.glob("*"))))
        target.mkdir(parents=True)
        previous = target / "JOBX F01_.DRL"
        previous.write_bytes(drl._OLD_DRL)
        request = replace(self.request, output_dir=str(target))
        result = drl.OutputDrlService(client).run(request, **kwargs)
        return result, previous

    def _assert_stopped(self, client, cleaned, reason="未确认当前编辑页", **kwargs):
        result, previous = self._run(client, **kwargs)
        self.assertIsNotNone(client.cut, result.message)
        writes = [(command, page) for command, page in client.events[client.cut:]
                  if not command.startswith("get_") and command != "ncd_get_current"]
        self.assertEqual(writes, [], result.message)
        self.assertFalse(result.ok, result.message)
        self.assertIn(reason, result.message)
        self.assertEqual(client.pages("chklist_run"), [_EDIT, _PANEL][:cleaned])
        self.assertEqual("删除重孔可能已修改工单" in result.message, bool(cleaned))
        self.assertEqual((result.exported_files, result.sorted_paths), ((), ()))
        self.assertEqual(previous.read_bytes(), drl._OLD_DRL)
        self.assertEqual(list(previous.parent.glob("*.DRL")), [previous])
        self.assertTrue({"f01", "f02"}.issubset(client.layers))
        return result

    def test_zero_group_supports_panel_and_manual_panel_from_edit(self):
        for page in (_PANEL, _EDIT):
            with self.subTest(page=page):
                client = _PageFault()
                client.live = page
                result, previous = self._run(client)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(client.opens, ["edit", "pnl", "pnl"])
                self.assertEqual(client.calls.aux.call_args_list, [call("set_group", group="0")] * 3)
                self.assertEqual(client.pages("chklist_run"), [_EDIT, _PANEL])
                for cmd in ("create_layer", "flatten_layer", "ncd_ncf_export", "delete_layer"):
                    self.assertEqual(client.pages(cmd), [_PANEL], cmd)
                self.assertEqual(client.units, "mm")
                self.assertEqual(client.layers, {"f01", "f02"})
                self.assertEqual(previous.read_bytes(), drl._DRL)

    def test_switch_during_preflight_cannot_be_hidden_by_open_entity(self):
        for wrong in (_OTHER, _PANEL, ("", "")):
            with self.subTest(wrong=wrong):
                client = _PageFault("preflight", opening=0, wrong=wrong)
                self._assert_stopped(client, 0)
                self.assertEqual(client.opens, [])

    def test_confirmed_conflict_opens_panel_before_cleaning_any_child(self):
        for page in (_EDIT, _PANEL):
            with self.subTest(page=page):
                client = _PageFault()
                client.live = page
                result, previous = self._run(client, confirmed_source_step="EDIT")
                self.assertTrue(result.ok, result.message)
                self.assertEqual(client.opens, ["pnl", "edit", "pnl", "pnl"])
                self.assertEqual(client.pages("set_group"), [_PANEL, _EDIT, _PANEL, _PANEL])
                self.assertEqual(client.pages("chklist_run"), [_EDIT, _PANEL])
                self.assertEqual(client.pages("ncd_ncf_export"), [_PANEL])
                self.assertEqual(previous.read_bytes(), drl._DRL)

    def test_confirmed_conflict_rejects_third_page_or_new_job_before_open(self):
        for page in (("JobX", "set"), _OTHER):
            with self.subTest(page=page):
                client = _PageFault()
                client.live = page
                result, previous = self._run(client, confirmed_source_step="edit")
                self.assertFalse(result.ok)
                self.assertTrue(result.requires_refresh)
                self.assertFalse(client.preflight_read)
                self.assertEqual(client.opens, [])
                self.assertEqual(client.pages("chklist_run"), [])
                self.assertEqual(previous.read_bytes(), drl._OLD_DRL)

    def test_confirmation_cannot_mask_a_switch_during_preflight(self):
        client = _PageFault("preflight", opening=0, wrong=_PANEL)
        self._assert_stopped(client, 0, confirmed_source_step="edit")
        self.assertEqual(client.opens, [])

    def test_confirmed_panel_must_still_be_live_before_the_first_child_open(self):
        client = _PageFault("matrix_before_open", opening=1, wrong=_EDIT)
        self._assert_stopped(client, 0, confirmed_source_step="edit")
        self.assertEqual(client.opens, ["pnl"])

    def test_confirmed_panel_requires_group_and_live_match_before_child_writes(self):
        for failure in ("missing_group", "reject_group", "set_group"):
            with self.subTest(failure=failure):
                client = _PageFault(failure, opening=1, wrong=_EDIT)
                reason = "未确认当前编辑页" if failure == "set_group" else "切页未确认"
                result = self._assert_stopped(client, 0, reason, confirmed_source_step="edit")
                self.assertTrue(result.requires_refresh)
                self.assertTrue(client.preflight_read)
                self.assertEqual(client.opens, ["pnl"])
                self.assertEqual(client.pages("ncd_ncf_export"), [])

    def test_missing_or_rejected_group_stops_each_open(self):
        for opening in (1, 2, 3):
            for failure in ("missing_group", "reject_group"):
                with self.subTest(opening=opening, failure=failure):
                    client = _PageFault(failure, opening=opening)
                    self._assert_stopped(client, opening - 1, "切页未确认")
                    self.assertEqual(len(client.opens), opening)
                    self.assertEqual(len(client.pages("set_group")), opening - (failure == "missing_group"))

    def test_switch_during_matrix_reread_cannot_be_hidden_by_next_open(self):
        for opening in (0, 1, 2):
            with self.subTest(opening=opening):
                trigger = "matrix_after_close" if opening else "matrix_before_open"
                client = _PageFault(trigger, opening=opening)
                self._assert_stopped(client, opening)
                self.assertEqual(len(client.opens), opening)

    def test_group_success_without_matching_live_job_and_step_stops_each_open(self):
        for opening in (1, 2, 3):
            for wrong in (_OTHER, _PANEL if opening == 1 else _EDIT, ("JobX", "")):
                with self.subTest(opening=opening, wrong=wrong):
                    client = _PageFault("set_group", opening=opening, wrong=wrong)
                    self._assert_stopped(client, opening - 1)

    def test_loss_before_or_after_checklist_stops_batch_and_recovery(self):
        for opening in (1, 2):
            for cmd in ("affected_layer", "clear_layers", "chklist_single", "chklist_cupd", "chklist_run"):
                with self.subTest(opening=opening, cmd=cmd):
                    client = _PageFault(cmd, opening=opening, once=True)
                    self._assert_stopped(client, opening - 1 + (cmd == "chklist_run"))
                    self.assertEqual(len(client.opens), opening)

    def test_loss_during_cleanup_of_affected_layers_skips_display_restore(self):
        for opening in (1, 2):
            with self.subTest(opening=opening):
                # 第一次撤销影响层，第二次选中 f01，第三次是清孔后恢复的起点。
                client = _PageFault("affected_layer", opening=opening, occurrence=3)
                self._assert_stopped(client, opening)

    def test_export_loss_before_temp_creation(self):
        for cmd in ("get_work_layer", "display_layer", "work_layer"):
            with self.subTest(command=cmd):
                client = _PageFault(cmd)
                self._assert_stopped(client, 2)
                self.assertEqual(client.pages("create_layer"), [])

    def test_export_loss_must_leave_temp_for_manual_check(self):
        for cmd, occurrence in (
            ("create_layer", 1), ("matrix_layer_type", 1), ("flatten_layer", 1),
            ("display_layer", 2), ("work_layer", 2), ("ncset_cur", 1), ("ncset_cur", 2),
            ("ncd_get_current", 1), ("ncd_set_machine", 1), ("ncset_units", 1),
            ("ncd_auto_all", 1), ("ncd_register", 1), ("ncd_cre_drill", 1),
            ("ncd_ncf_export", 1), ("ncd_get_current", 2), ("ncd_tools_table", 1),
        ):
            with self.subTest(command=cmd, occurrence=occurrence):
                client = _PageFault(cmd, occurrence=occurrence, wrong=_EDIT)
                result = self._assert_stopped(client, 2)
                self.assertIn("f01_", client.layers)
                self.assertIn("可能残留", result.message)

    def test_page_loss_around_normalization_prevents_wrong_page_symbol_change_and_cleanup(self):
        for command, occurrence in (
            ("affected_layer", 1), ("affected_layer", 2), ("filter_reset", 1), ("filter_set", 1),
            ("filter_atr_set", 1), ("filter_area_strt", 1), ("get_select_count", 1), ("sel_change_sym", 1),
            ("affected_layer", 3), ("clear_layers", 1),
        ):
            with self.subTest(command=command, occurrence=occurrence):
                client = _PageFault(command, occurrence=occurrence)
                client.features = "#P 10 20 r399.85 P 3 0 N;.canned_text,.drill=non_plated\n"
                self._assert_stopped(client, 2)
                changed = command in ("sel_change_sym", "clear_layers") or occurrence == 3
                self.assertEqual(client.pages("sel_change_sym"), [_PANEL] if changed else [])
                self.assertIn("f01_", client.layers)

    def test_one_bad_read_during_restore_stops_remaining_cleanup_even_if_page_returns(self):
        for cmd, occurrence in (("display_layer", 3), ("work_layer", 3), ("delete_layer", 1)):
            with self.subTest(command=cmd):
                client = _PageFault(cmd, occurrence=occurrence, once=True)
                self._assert_stopped(client, 2)
                self.assertEqual(client.live, _PANEL)
                self.assertEqual(client.units, "inch")
                self.assertEqual("f01_" in client.layers, cmd != "delete_layer")
