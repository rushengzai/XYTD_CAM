"""铜皮分离组（linear_separate / surface_separate）单元测试。"""

from __future__ import annotations

import unittest
from typing import List

from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper_separate import (
    FILL_TO_OUTLINE_CHECKLIST,
    build_fill_to_outline_params,
    run_separate_action,
)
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


class TestCopperSeparate(unittest.TestCase):
    def test_build_fill_to_outline_params(self) -> None:
        self.assertEqual(
            build_fill_to_outline_params("_cu"),
            "((pp_layers=.affected)(pp_suffix=_cu)(pp_clean_pinholes=No)(pp_size=76.2)(pp_brk_surface=No))",
        )
        self.assertEqual(
            build_fill_to_outline_params(" _lin "),
            "((pp_layers=.affected)(pp_suffix=_lin)(pp_clean_pinholes=No)(pp_size=76.2)(pp_brk_surface=No))",
        )
        self.assertEqual(
            build_fill_to_outline_params("_123456789"),
            "((pp_layers=.affected)(pp_suffix=_123456789)(pp_clean_pinholes=No)(pp_size=76.2)(pp_brk_surface=No))",
        )
        with self.assertRaises(ValueError):
            build_fill_to_outline_params("_1234567890")
        with self.assertRaises(ValueError):
            build_fill_to_outline_params("_cu/bad")

    def test_linear_separate_multi_layers_keeps_copper_and_removes_covered_only(self) -> None:
        features = {
            "gtl": [
                {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_drawn_line", "covered": True},
                {"type": "arc", "symbol": "r100", "selected": False, "tag": "gtl_drawn_arc", "covered": True},
                {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_trace", "covered": False},
                {"type": "pad", "symbol": "r600", "selected": False, "tag": "gtl_pad", "covered": True},
            ],
            "gbl": [
                {"type": "line", "symbol": "r100", "selected": False, "tag": "gbl_trace", "covered": False},
                {"type": "pad", "symbol": "r600", "selected": False, "tag": "gbl_pad"},
            ],
        }
        client = CopperGenesisFake(
            features=features,
            work_layer="gtl",
            displayed=["gtl", "gbl"],
            affected=["gtl"],
            dfm_creates_plus_layers=True,
        )
        notes: List[str] = []
        errors: List[str] = []
        req = _make_request("linear_separate", layers=("gtl", "gbl"), suffix="_lin")

        count, attempted, failure = run_separate_action(
            client, "JobX", "edit", "linear_separate", ("gtl", "gbl"), req, notes, errors,
        )

        self.assertEqual(failure, "")
        self.assertTrue(attempted)
        self.assertEqual(count, 2)
        self.assertEqual(errors, [])
        self.assertEqual(client.open_checklists, set())
        self.assertEqual(client.multi_layer_sel_ops, [])
        self.assertEqual(client.zero_selection_destructive_ops, [])

        # 输出层保留
        layer_names = {layer.name for layer in client.layers}
        self.assertIn("gtl_lin", layer_names)
        self.assertIn("gbl_lin", layer_names)
        self.assertEqual([f["tag"] for f in client.features["gtl_lin"]], ["gtl_drawn_cu"])
        self.assertEqual([f["tag"] for f in client.features["gbl_lin"]], ["gbl_drawn_cu"])

        # DFM 备份层已清理
        self.assertNotIn("gtl+++", layer_names)
        self.assertNotIn("gbl+++", layer_names)

        # 原层仅移除被包络线/弧，保护非包络走线与焊盘
        self.assertEqual([f["tag"] for f in client.features["gtl"]], ["gtl_trace", "gtl_pad"])
        self.assertEqual([f["tag"] for f in client.features["gbl"]], ["gbl_trace", "gbl_pad"])

        # 检查表参数格式正确，且编辑器状态完整恢复
        self.assertEqual(
            client.checklist_params[FILL_TO_OUTLINE_CHECKLIST],
            build_fill_to_outline_params("_lin"),
        )
        self.assertEqual(client.work_layer, "gtl")
        self.assertEqual(client.displayed_layers, ["gtl", "gbl"])
        self.assertEqual(client.affected_layers, ["gtl"])

    def test_linear_separate_cleans_empty_output_layer_and_skips(self) -> None:
        client = CopperGenesisFake(fill_to_outline_creates_features=False)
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
        self.assertNotIn("gtl_cu", {layer.name for layer in client.layers})
        self.assertEqual(len(client.features["gtl"]), 4)
        self.assertEqual(client.zero_selection_destructive_ops, [])
        self.assertTrue(any("未识别到线性铺铜" in note for note in notes))

    def test_linear_closes_each_checklist_while_only_its_layer_is_affected(self) -> None:
        client = CopperGenesisFake(affected=["gts"], dfm_creates_plus_layers=True)
        req = _make_request("linear_separate", layers=(" gtl ", "GTL", "gbl"))
        observed = []
        client.fail_on["chklist_close"] = lambda _: observed.append(tuple(client.affected_layers))
        count, attempted, failure = run_separate_action(
            client, req.job, req.step, req.action, req.layers, req, [], [],
        )
        self.assertEqual((count, attempted, failure), (2, True, ""))
        self.assertEqual(observed, [("gtl",), ("gbl",)])
        self.assertEqual(client.affected_layers, ["gts"])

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
            client._ensure_layer("gtl_cu")
            client.features["gtl_cu"].append({"type": "pad", "tag": "unexpected"})
            return "0", ""

        client.fail_on["chklist_run"] = unexpected_output
        req = _make_request("linear_separate", layers=("gtl",))
        count, attempted, failure = run_separate_action(
            client, req.job, req.step, req.action, req.layers, req, [], [],
        )
        self.assertEqual((count, attempted), (0, True))
        self.assertIn("gtl_cu", failure)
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

    def test_surface_separate_basic_multi_layers(self) -> None:
        client = CopperGenesisFake(work_layer="gtl", displayed=["gtl"], affected=["gbl"])
        notes: List[str] = []
        errors: List[str] = []
        req = _make_request("surface_separate", layers=("gtl", "gbl"), suffix="_cu", outline=False)

        count, attempted, failure = run_separate_action(
            client, "JobX", "edit", "surface_separate", ("gtl", "gbl"), req, notes, errors,
        )

        self.assertEqual(failure, "")
        self.assertTrue(attempted)
        self.assertEqual(count, 2)
        self.assertEqual(errors, [])
        self.assertEqual(client.multi_layer_sel_ops, [])
        self.assertEqual(client.zero_selection_destructive_ops, [])

        # 输出层保留铜皮面，原层保留走线、焊盘及未勾选外框线
        self.assertEqual([f["tag"] for f in client.features["gtl_cu"]], ["gtl_surf"])
        self.assertEqual([f["tag"] for f in client.features["gtl"]], ["gtl_trace", "gtl_outline", "gtl_pad"])
        self.assertEqual([f["tag"] for f in client.features["gbl_cu"]], ["gbl_surf"])
        self.assertEqual([f["tag"] for f in client.features["gbl"]], ["gbl_trace", "gbl_pad"])

        # 编辑器状态恢复
        self.assertEqual(client.work_layer, "gtl")
        self.assertEqual(client.displayed_layers, ["gtl"])
        self.assertEqual(client.affected_layers, ["gbl"])

    def test_surface_separate_blocks_output_occupied_after_selection(self) -> None:
        client = CopperGenesisFake()

        def occupy(_params):
            client._ensure_layer("gtl_cu")
            client.features["gtl_cu"].append({"tag": "external"})

        client.fail_on["get_select_count"] = occupy
        req = _make_request("surface_separate", layers=("gtl",))
        count, attempted, failure = run_separate_action(
            client, req.job, req.step, req.action, req.layers, req, [], [],
        )
        self.assertEqual((count, attempted), (0, False))
        self.assertIn("gtl_cu", failure)
        self.assertEqual(client.features["gtl_cu"], [{"tag": "external"}])
        self.assertNotIn("sel_move_other", [cmd for cmd, _ in client.commands])

    def test_output_name_must_not_form_a_reserved_backup_name(self) -> None:
        for action in ("linear_separate", "surface_separate"):
            with self.subTest(action=action):
                client = CopperGenesisFake()
                client._ensure_layer("gtl+", context="board", layer_type="signal")
                req = _make_request(action, layers=("gtl", "gtl+"), suffix="++")
                count, attempted, failure = run_separate_action(
                    client, req.job, req.step, req.action, req.layers, req, [], [],
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertIn("+++", failure)
                self.assertEqual(client.commands, [])

    def test_missing_reference_layer_stops_before_moving_or_deleting_outline(self) -> None:
        for action in ("linear_separate", "surface_separate"):
            with self.subTest(action=action):
                client = CopperGenesisFake()

                def remove_reference(_params):
                    client.layers = [layer for layer in client.layers if layer.name != "gtl_cu"]

                client.fail_on["sel_ref_feat"] = remove_reference
                req = _make_request(action, layers=("gtl",), outline=True)
                _, attempted, failure = run_separate_action(
                    client, req.job, req.step, req.action, req.layers, req, [], [],
                )
                self.assertTrue(attempted)
                self.assertIn("gtl_cu", failure)
                self.assertIn("gtl_outline", [item["tag"] for item in client.features["gtl"]])

    def test_surface_separate_with_outline_moves_only_covered_lines_and_arcs(self) -> None:
        features = {
            "gtl": [
                {"type": "surface", "symbol": "", "selected": False, "tag": "gtl_surf"},
                {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_trace", "covered": False},
                {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_outline_line", "covered": True},
                {"type": "arc", "symbol": "r100", "selected": False, "tag": "gtl_outline_arc", "covered": True},
                {"type": "pad", "symbol": "r600", "selected": False, "tag": "gtl_pad", "covered": True},
            ],
            "gbl": [
                {"type": "surface", "symbol": "", "selected": False, "tag": "gbl_surf"},
                {"type": "line", "symbol": "r100", "selected": False, "tag": "gbl_trace", "covered": False},
                {"type": "pad", "symbol": "r600", "selected": False, "tag": "gbl_pad"},
            ],
        }
        client = CopperGenesisFake(features=features)
        notes: List[str] = []
        errors: List[str] = []
        req = _make_request("surface_separate", layers=("gtl", "gbl"), suffix="_cu", outline=True)

        count, attempted, failure = run_separate_action(
            client, "JobX", "edit", "surface_separate", ("gtl", "gbl"), req, notes, errors,
        )

        self.assertEqual(failure, "")
        self.assertTrue(attempted)
        self.assertEqual(count, 2)
        self.assertEqual(errors, [])
        self.assertEqual(client.multi_layer_sel_ops, [])
        self.assertEqual(client.zero_selection_destructive_ops, [])

        self.assertEqual(
            [f["tag"] for f in client.features["gtl_cu"]],
            ["gtl_surf", "gtl_outline_line", "gtl_outline_arc"],
        )
        self.assertEqual([f["tag"] for f in client.features["gtl"]], ["gtl_trace", "gtl_pad"])
        self.assertEqual([f["tag"] for f in client.features["gbl_cu"]], ["gbl_surf"])
        self.assertEqual([f["tag"] for f in client.features["gbl"]], ["gbl_trace", "gbl_pad"])
        self.assertTrue(any("2 个被包络外框线/弧" in note for note in notes))

    def test_surface_separate_skips_layer_without_surface(self) -> None:
        features = {
            "gtl": [
                {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_trace"},
                {"type": "pad", "symbol": "r600", "selected": False, "tag": "gtl_pad"},
            ],
            "gbl": [
                {"type": "surface", "symbol": "", "selected": False, "tag": "gbl_surf"},
                {"type": "line", "symbol": "r100", "selected": False, "tag": "gbl_trace"},
            ],
        }
        client = CopperGenesisFake(features=features)
        notes: List[str] = []
        errors: List[str] = []
        req = _make_request("surface_separate", layers=("gtl", "gbl"), suffix="_cu")

        count, attempted, failure = run_separate_action(
            client, "JobX", "edit", "surface_separate", ("gtl", "gbl"), req, notes, errors,
        )

        self.assertEqual(failure, "")
        self.assertTrue(attempted)
        self.assertEqual(count, 1)
        self.assertEqual(errors, [])
        self.assertEqual(client.multi_layer_sel_ops, [])
        self.assertEqual(client.zero_selection_destructive_ops, [])
        self.assertNotIn("gtl_cu", {layer.name for layer in client.layers})
        self.assertEqual([f["tag"] for f in client.features["gtl"]], ["gtl_trace", "gtl_pad"])
        self.assertEqual([f["tag"] for f in client.features["gbl_cu"]], ["gbl_surf"])
        self.assertTrue(any("gtl：未找到 surface 图元，已跳过" in note for note in notes))

    def test_surface_separate_all_layers_without_surface_not_attempted(self) -> None:
        features = {
            "gtl": [{"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_trace"}],
        }
        client = CopperGenesisFake(features=features)
        notes: List[str] = []
        errors: List[str] = []
        req = _make_request("surface_separate", layers=("gtl",), suffix="_cu")

        count, attempted, failure = run_separate_action(
            client, "JobX", "edit", "surface_separate", ("gtl",), req, notes, errors,
        )

        self.assertEqual((count, attempted, failure), (0, False, ""))
        self.assertNotIn("gtl_cu", {layer.name for layer in client.layers})
        self.assertEqual(client.zero_selection_destructive_ops, [])

    def test_rejects_occupied_output_layer_invalid_and_long_suffix(self) -> None:
        for action in ("linear_separate", "surface_separate"):
            with self.subTest(action=action, case="occupied_case_insensitive"):
                client = CopperGenesisFake()
                client.layers.append(LayerMeta("GTL_CU", "misc", "document", "none"))
                notes: List[str] = []
                errors: List[str] = []
                req = _make_request(action, layers=("gtl", "gbl"), suffix="_cu")
                count, attempted, failure = run_separate_action(
                    client, "JobX", "edit", action, ("gtl", "gbl"), req, notes, errors,
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertIn("GTL_CU", failure)
                self.assertEqual([cmd for cmd, _ in client.commands], [])

            for bad_suffix in ("_cu/1", "_cu 1", "_cu=1", "_cu,1", "_cu;1", "_1234567890"):
                with self.subTest(action=action, bad_suffix=bad_suffix):
                    client = CopperGenesisFake()
                    notes = []
                    errors = []
                    req = _make_request(action, layers=("gtl",), suffix=bad_suffix)
                    count, attempted, failure = run_separate_action(
                        client, "JobX", "edit", action, ("gtl",), req, notes, errors,
                    )
                    self.assertEqual((count, attempted), (0, False))
                    self.assertIn("参数设置错误", failure)
                    self.assertEqual([cmd for cmd, _ in client.commands], [])

        # 非法动作与空层列表拦截
        client = CopperGenesisFake()
        self.assertIn(
            "不支持",
            run_separate_action(client, "JobX", "edit", "unknown", ("gtl",), _make_request("linear_separate"), [], [])[2],
        )
        self.assertIn(
            "未指定目标图层",
            run_separate_action(client, "JobX", "edit", "linear_separate", (), _make_request("linear_separate"), [], [])[2],
        )


if __name__ == "__main__":
    unittest.main()
