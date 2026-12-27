"""Copper linear cases."""

from __future__ import annotations

from typing import List
from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper_dfm import run_dfm_action
from xytd_cam.modules.copper_separate import run_separate_action
from xytd_cam.ui.contracts import CopperRequest, LayerMeta


def _make_request(
    action: str,
    *,
    layers=("gtl", "gbl"),
    suffix: str = "_cu",
    outline: bool = False,
) -> CopperRequest:
    return CopperRequest(
        job="JobX",
        step="edit",
        action=action,
        layers=tuple(layers),
        suffix=suffix,
        outline=outline,
    )


class _StepOutputs(CopperGenesisFake):
    """当前 edit 无图元，末尾 pnl 独立回读，未刷新时只能看到旧 Step 列表。"""

    def __init__(self, scenario):
        super().__init__(fill_to_outline_creates_features=False)
        self.scenario = scenario
        self.checked = set()

    def list_steps(self, job, *, fresh=False):
        return super().list_steps(job, fresh=True) if fresh else ("edit",)

    def do_info(self, args, units="mm"):
        result = super().do_info(args, units)
        if args.endswith("/gtl_cu -d FEAT_HIST"):
            step = args.rsplit("/", 2)[1]
            seen = step in self.checked
            self.checked.add(step)
            if step == "pnl":
                if self.scenario == "unknown":
                    return {}
                if self.scenario == "nonempty" or (seen and self.scenario == "late"):
                    return {"gFEAT_HISTtotal": "1"}
                if self.scenario == "new_step" and "external" not in self.steps:
                    self.steps += ("external",)
        return result


class _CopperLinearCases:
    def _assert_first_layer_stopped(self, client, *, attempted=True, output_removed=False):
        req = _make_request("linear_separate")
        original = [item.copy() for item in client.features["gtl"]]
        count, ran, failure = run_separate_action(client, req.job, req.step, req.action, req.layers, req, [], [])
        self.assertTrue(failure.strip())
        self.assertEqual((count, ran), (0, attempted))
        self.assertEqual(client.features["gtl"], original)
        commands = [cmd for cmd, _ in client.commands]
        self.assertFalse({"delete_layer", "sel_delete"}.intersection(commands))
        self.assertEqual(commands.count("chklist_single"), 1)
        self.assertEqual(commands.count("chklist_run"), int(attempted))
        self.assertEqual(client.open_checklists, set())
        if output_removed:
            self.assertNotIn("gtl_cu", client.features)
        elif attempted:
            self.assertIn("gtl_cu", client.features)
        return failure

    def test_output_changes_during_scope_restore_after_close_stop_batch(self):
        class RestoreRace(CopperGenesisFake):
            changed = False

            def com(self, command, **params):
                result = super().com(command, **params)
                if command == "sel_clear_feat" and self.checklist_params and not self.open_checklists and not self.changed:
                    self.changed = True
                    if change in ("empty", "nonempty"):
                        self._ensure_layer("gtl_cu", context="board", layer_type="signal")
                        if change == "nonempty":
                            self.features["gtl_cu"].append({"type": "surface", "tag": "external", "selected": False})
                    else:
                        idx = next(i for i, row in enumerate(self.layers) if row.name == "gtl_cu")
                        if change == "drill":
                            self.layers[idx] = LayerMeta("gtl_cu", "board", "drill", "none")
                        else:
                            self.layers.pop(idx)
                            self.features.pop("gtl_cu")
                return result

        for change in ("empty", "nonempty", "drill", "removed"):
            with self.subTest(change=change):
                client = RestoreRace()
                if change in ("empty", "nonempty"):
                    client.fail_on["chklist_run"] = lambda _: ("0", "no output")
                self._assert_first_layer_stopped(client, output_removed=change == "removed")
                self.assertTrue(client.changed)
                self.assertNotIn("sel_ref_feat", [cmd for cmd, _ in client.commands])
                if change == "drill":
                    self.assertIn(LayerMeta("gtl_cu", "board", "drill", "none"), client.layers)
                elif change != "removed":
                    tags = [item["tag"] for item in client.features["gtl_cu"]]
                    self.assertEqual(tags, ["external"] if change == "nonempty" else [])

    def test_output_type_change_after_restored_matrix_read_blocks_reference(self):
        class ChangedAfterRead(CopperGenesisFake):
            restored = False

            def com(self, command, **params):
                result = super().com(command, **params)
                if command == "sel_clear_feat" and self.checklist_params and not self.open_checklists:
                    self.restored = True
                return result

            def list_layers(self, job, **kwargs):
                rows = super().list_layers(job, **kwargs)
                if self.restored and kwargs.get("fresh"):
                    idx = next(i for i, row in enumerate(self.layers) if row.name == "gtl_cu")
                    self.layers[idx] = LayerMeta("gtl_cu", "board", "drill", "none")
                return rows

        client = ChangedAfterRead()
        self._assert_first_layer_stopped(client)
        self.assertIn(LayerMeta("gtl_cu", "board", "drill", "none"), client.layers)
        self.assertNotIn("sel_ref_feat", [cmd for cmd, _ in client.commands])

    def test_second_setup_matrix_change_stops_before_next_run(self):
        client = CopperGenesisFake()

        def insert(_params):
            if client.affected_layers == ["gbl"]:
                client._ensure_layer("unrelated")
                client.features["unrelated"].append({"tag": "external"})

        client.fail_on["chklist_cupd"] = insert
        req = _make_request("linear_separate")
        count, ran, failure = run_separate_action(client, req.job, req.step, req.action, req.layers, req, [], [])
        self.assertEqual((count, ran), (1, True))
        self.assertIn("unrelated", failure)
        self.assertEqual(client.features["unrelated"], [{"tag": "external"}])
        self.assertEqual([item["tag"] for item in client.features["gtl_cu"]], ["gtl_drawn_cu"])
        self.assertNotIn("gbl_cu", client.features)
        self.assertEqual([cmd for cmd, _ in client.commands].count("chklist_run"), 1)
        self.assertEqual(client.open_checklists, set())

    def test_dfm_empty_eof_after_output_still_stops(self):
        client = CopperGenesisFake()

        def disconnect(_params):
            client._ensure_layer("gtl_cu", context="board", layer_type="signal")
            client.features["gtl_cu"].append({"type": "surface", "selected": False})
            raise EOFError()

        client.fail_on["chklist_run"] = disconnect
        self._assert_first_layer_stopped(client)
        self.assertEqual(client.features["gtl_cu"], [{"type": "surface", "selected": False}])

    def test_dfm_original_row_reordering_stops(self):
        client = CopperGenesisFake()
        client.fail_on["chklist_run"] = lambda _: client.layers.reverse()
        self._assert_first_layer_stopped(client)

    def test_external_layer_after_affected_read_is_not_owned_by_dfm(self):
        class LateLayer(CopperGenesisFake):
            def list_layers(self, job, *, fresh=False, **kwargs):
                if not fresh and hasattr(self, "cached"):
                    return self.cached
                return super().list_layers(job, fresh=fresh, **kwargs)

            def com(self, command, **params):
                result = super().com(command, **params)
                if command == "get_affect_layer" and self.checklist_params and self.open_checklists:
                    if name not in self.features:
                        self.cached = tuple(self.layers)
                        self._ensure_layer(name)
                        self.features[name].append({"tag": "external"})
                return result

        for action in ("linear_separate", "chamfer", "teardrop", "fill_gap"):
            for name in (("gtl+++", "gtl__cu") if action == "linear_separate" else ("gtl+++",)):
                with self.subTest(action=action, name=name):
                    client = LateLayer()
                    if action == "linear_separate":
                        failure = self._assert_first_layer_stopped(client, attempted=False)
                    else:
                        req = _make_request(action, layers=("gtl",))
                        _, ran, failure = run_dfm_action(client, req.job, req.step, action, req.layers, req, [], [])
                        self.assertFalse(ran)
                        self.assertFalse({"delete_layer", "chklist_run"}.intersection(cmd for cmd, _ in client.commands))
                    self.assertIn(name, failure)
                    self.assertEqual(client.features[name], [{"tag": "external"}])

    def test_backup_appearing_at_checklist_close_is_not_dfm_output(self):
        client = CopperGenesisFake()

        def external(_params):
            client._ensure_layer("gtl+++")
            client.features["gtl+++"].append({"tag": "external"})

        client.fail_on["chklist_close"] = external
        self._assert_first_layer_stopped(client)
        self.assertEqual(client.features["gtl+++"], [{"tag": "external"}])

    def test_reference_selection_rechecks_full_matrix_even_without_hits(self):
        class Changed(CopperGenesisFake):
            def com(self, command, **params):
                result = super().com(command, **params)
                if command == "sel_ref_feat":
                    self.hit = bool(self._selected_in_targets())
                    if change == "drill":
                        idx = next(i for i, row in enumerate(self.layers) if row.name == "gtl_cu")
                        self.layers[idx] = LayerMeta("gtl_cu", "board", "drill", "none")
                    else:
                        self._ensure_layer(change)
                return result

        for selected in (True, False):
            for change in ("drill", "unrelated", "gtl__cu"):
                with self.subTest(selected=selected, change=change):
                    client = Changed()
                    for item in client.features["gtl"]:
                        item["covered"] = selected and item["type"] == "line"
                    self._assert_first_layer_stopped(client)
                    self.assertEqual(client.hit, selected)

    def test_empty_output_requires_known_stable_counts_for_all_steps(self):
        for scenario in ("nonempty", "unknown", "late", "new_step"):
            with self.subTest(scenario=scenario):
                client = _StepOutputs(scenario)
                self._assert_first_layer_stopped(client)
                self.assertIn("pnl", client.checked)

    def test_confirmed_empty_output_across_fresh_steps_can_be_deleted(self):
        client = _StepOutputs("empty")
        req = _make_request("linear_separate", layers=("gtl",))
        result = run_separate_action(client, req.job, req.step, req.action, req.layers, req, [], [])
        self.assertEqual(result, (0, True, ""))
        self.assertEqual(client.checked, set(client.steps))
        self.assertEqual([p["layer"] for cmd, p in client.commands if cmd == "delete_layer"], ["gtl_cu"])
        self.assertNotIn("gtl_cu", client.features)

    def test_linear_separate_skips_when_output_layer_not_generated(self) -> None:
        client = CopperGenesisFake()
        client.fail_on["chklist_run"] = lambda _params: ("0", "no drawn copper")
        notes: List[str] = []
        errors: List[str] = []
        req = _make_request("linear_separate", layers=("gtl",), suffix="_cu")

        count, attempted, failure = run_separate_action(
            client, "JobX", "edit", "linear_separate", ("gtl",), req, notes, errors,
        )

        self.assertEqual(failure, "")
        self.assertTrue(attempted)
        self.assertEqual(count, 0)
        self.assertEqual(errors, [])
        self.assertEqual(client.open_checklists, set())
        self.assertNotIn("gtl_cu", {layer.name for layer in client.layers})
        self.assertTrue(any("未识别到线性铺铜" in note for note in notes))

    def test_linear_separate_preserves_nonempty_output_with_unexpected_features(self) -> None:
        client = CopperGenesisFake()

        def unexpected_output(_params):
            # 使用合法铜层，确保实际走到图元总数核对。
            client._ensure_layer("gtl_cu", context="board", layer_type="mixed")
            client.features["gtl_cu"].append({"type": "pad", "tag": "unexpected"})
            return "0", ""

        client.fail_on["chklist_run"] = unexpected_output
        req = _make_request("linear_separate", layers=("gtl",))
        count, attempted, failure = run_separate_action(
            client, req.job, req.step, req.action, req.layers, req, [], [],
        )
        self.assertEqual((count, attempted), (0, True))
        self.assertIn("gtl_cu", failure)
        self.assertIn("无法确认输出层", failure)
        self.assertEqual(client.features["gtl_cu"][0]["tag"], "unexpected")
        self.assertFalse(any(cmd in ("sel_delete", "delete_layer") for cmd, _ in client.commands))

    def test_linear_separate_preserves_layers_appearing_during_second_setup(self) -> None:
        for name, status in (("gbl+++", "901"), ("gbl+++", "0"), ("GBL_CU", "0")):
            with self.subTest(name=name, status=status):
                client = CopperGenesisFake(dfm_creates_plus_layers=True)

                def occupy(_params):
                    if client.affected_layers == ["gbl"]:
                        client._ensure_layer(name)
                        client.features[name].append({"tag": "external"})
                        return status, ""

                client.fail_on["chklist_cupd"] = occupy
                req = _make_request("linear_separate")
                count, attempted, failure = run_separate_action(
                    client, req.job, req.step, req.action, req.layers, req, [], [],
                )
                self.assertEqual((count, attempted), (1, True))
                self.assertIn(name if status == "0" else status, failure)
                self.assertEqual(client.features[name], [{"tag": "external"}])
                self.assertEqual(client.open_checklists, set())
                self.assertEqual([cmd for cmd, _ in client.commands].count("chklist_run"), 1)
                self.assertEqual([p["layer"] for cmd, p in client.commands if cmd == "delete_layer"], ["gtl+++"])

    def test_linear_separate_checklist_run_error_closes_checklist_and_cleans_plus(self) -> None:
        client = CopperGenesisFake(dfm_creates_plus_layers=True)

        def fail_run(_params):
            client._ensure_layer("gtl+++")
            return "501", "dfm internal failure"

        client.fail_on["chklist_run"] = fail_run
        notes: List[str] = []
        errors: List[str] = []
        req = _make_request("linear_separate", layers=("gtl", "gbl"), suffix="_cu")

        count, attempted, failure = run_separate_action(
            client, "JobX", "edit", "linear_separate", ("gtl", "gbl"), req, notes, errors,
        )

        self.assertEqual(count, 0)
        self.assertTrue(attempted)
        self.assertIn("线性铜皮分离失败", failure)
        self.assertIn("501", failure)
        self.assertEqual(errors, [])
        self.assertEqual(client.open_checklists, set())
        self.assertNotIn("gtl+++", {layer.name for layer in client.layers})

    def test_linear_separate_checklist_cupd_exception_still_closes_checklist(self) -> None:
        client = CopperGenesisFake()
        client.fail_on["chklist_cupd"] = lambda _params: ("901", "bad params")
        notes: List[str] = []
        errors: List[str] = []
        req = _make_request("linear_separate", layers=("gtl",), suffix="_cu")

        count, attempted, failure = run_separate_action(
            client, "JobX", "edit", "linear_separate", ("gtl",), req, notes, errors,
        )

        self.assertEqual((count, attempted), (0, False))
        self.assertIn("901", failure)
        self.assertEqual(client.open_checklists, set())
        self.assertEqual(errors, [])

    def test_linear_cleanup_failure_stops_before_outline_deletion_and_next_checklist(self) -> None:
        for command in ("chklist_close", "delete_layer", "work_layer", "affected_layer"):
            with self.subTest(command=command):
                client = CopperGenesisFake(dfm_creates_plus_layers=True)

                def fail_restore(_params):
                    if any(name == "chklist_run" for name, _ in client.commands):
                        return "9", "cleanup failure"

                client.fail_on[command] = fail_restore
                req = _make_request("linear_separate")
                errors = []
                _, attempted, failure = run_separate_action(
                    client, req.job, req.step, req.action, req.layers, req, [], errors,
                )
                self.assertTrue(attempted)
                self.assertTrue(failure)
                self.assertTrue(any("cleanup failure" in err for err in errors), errors)
                commands = [cmd for cmd, _ in client.commands]
                self.assertEqual(commands.count("chklist_run"), 1)
                self.assertNotIn("sel_delete", commands)
                self.assertNotIn("gbl_cu", client.features)

    def test_empty_output_cleanup_failure_stops_before_next_checklist(self) -> None:
        client = CopperGenesisFake(fill_to_outline_creates_features=False)
        client.fail_on["delete_layer"] = lambda _: ("9", "locked")
        req = _make_request("linear_separate")
        errors = []
        _, attempted, failure = run_separate_action(
            client, req.job, req.step, req.action, req.layers, req, [], errors,
        )
        self.assertTrue(attempted)
        self.assertTrue(failure)
        self.assertTrue(errors)
        self.assertIn("gtl_cu", client.features)
        self.assertNotIn("gbl_cu", client.features)

    def test_surface_cleanup_failure_stops_next_layer_even_if_first_was_skipped(self) -> None:
        for empty in (False, True):
            with self.subTest(empty=empty):
                client = CopperGenesisFake()
                if empty:
                    client.features["gtl"] = []
                client.fail_on["clear_layers"] = lambda _: ("9", "restore failed")
                req = _make_request("surface_separate")
                errors = []
                _, attempted, failure = run_separate_action(
                    client, req.job, req.step, req.action, req.layers, req, [], errors,
                )
                self.assertEqual(attempted, not empty)
                self.assertTrue(failure)
                self.assertTrue(errors)
                self.assertNotIn("gbl_cu", client.features)

    def test_changed_step_stops_checklist_move_and_outline_writes(self) -> None:
        for action, trigger, expected_moves in (
            ("linear_separate", "chklist_cupd", 0),
            ("linear_separate", "sel_ref_feat", 0),
            ("surface_separate", "sel_multi_feat", 0),
            ("surface_separate", "sel_ref_feat", 1),
        ):
            with self.subTest(action=action, trigger=trigger):
                client = CopperGenesisFake()
                client.fail_on[trigger] = lambda _: setattr(client, "active_step", "orig")
                req = _make_request(action, outline=True)
                _, attempted, failure = run_separate_action(
                    client, req.job, req.step, req.action, req.layers, req, [], [],
                )
                self.assertEqual(attempted, trigger == "sel_ref_feat")
                self.assertIn("orig", failure)
                commands = [cmd for cmd, _ in client.commands]
                self.assertEqual(commands.count("sel_move_other"), expected_moves)
                self.assertEqual(commands.count("chklist_run"), int(action == "linear_separate" and attempted))
                self.assertNotIn("sel_delete", commands)

    def test_selection_changed_during_scope_check_stops_before_move_or_delete(self) -> None:
        for action, selected_type, expected_moves in (
            ("linear_separate", "line", 0),
            ("surface_separate", "surface", 0),
            ("surface_separate", "line", 1),
        ):
            for clear in (True, False):
                with self.subTest(action=action, selected_type=selected_type, clear=clear):
                    client = CopperGenesisFake()

                    def change_selection(_params):
                        features = client.features["gtl"]
                        if any(f["type"] == selected_type and f["selected"] for f in features):
                            for feature in features:
                                feature["selected"] = not clear

                    client.fail_on["get_affect_layer"] = change_selection
                    req = _make_request(action, outline=True)
                    _, attempted, failure = run_separate_action(
                        client, req.job, req.step, req.action, req.layers, req, [], [],
                    )
                    self.assertIn("选区数量", failure)
                    self.assertEqual(attempted, selected_type == "line")
                    commands = [cmd for cmd, _ in client.commands]
                    self.assertEqual(commands.count("sel_move_other"), expected_moves)
                    self.assertNotIn("sel_delete", commands)
                    self.assertEqual(client.zero_selection_destructive_ops, [])
                    self.assertNotIn("gbl_cu", client.features)

    def test_step_changed_after_run_does_not_delete_backup_in_another_step(self) -> None:
        client = CopperGenesisFake(dfm_creates_plus_layers=True)
        client.fail_on["chklist_close"] = lambda _: setattr(client, "active_step", "orig")
        req = _make_request("linear_separate")
        errors = []
        _, attempted, failure = run_separate_action(
            client, req.job, req.step, req.action, req.layers, req, [], errors,
        )
        self.assertTrue(attempted)
        self.assertTrue(failure)
        self.assertTrue(any("gtl+++" in err and "orig" in err for err in errors), errors)
        self.assertIn("gtl+++", client.features)
        self.assertFalse(any(c in ("sel_delete", "delete_layer") for c, _ in client.commands))

    def test_linear_separate_rejects_existing_plus_layer(self) -> None:
        client = CopperGenesisFake()
        client.layers.append(LayerMeta("gtl+++", "misc", "document", "none"))
        notes: List[str] = []
        errors: List[str] = []
        req = _make_request("linear_separate", layers=("gtl", "gbl"), suffix="_cu")

        count, attempted, failure = run_separate_action(
            client, "JobX", "edit", "linear_separate", ("gtl", "gbl"), req, notes, errors,
        )

        self.assertEqual((count, attempted), (0, False))
        self.assertIn("gtl+++", failure)
        self.assertEqual([cmd for cmd, _ in client.commands], [])
