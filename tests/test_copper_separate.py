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

if __package__:
    from .copper_linear_cases import _CopperLinearCases, _make_request
else:
    from copper_linear_cases import _CopperLinearCases, _make_request


class TestCopperSeparate(_CopperLinearCases, unittest.TestCase):
    def test_invalid_initial_output_or_backup_blocks_all_deletes(self):
        for context, kind, backup in (
            ("board", "drill", "gtl+++"), ("board", "document", "gtl+++"),
            ("misc", "signal", "gtl+++"), ("board", "signal", "GTL+++"),
        ):
            for empty in (True, False):
                with self.subTest(context=context, kind=kind, backup=backup, empty=empty):
                    client = CopperGenesisFake()
                    data = [] if empty else [{"type": "surface", "selected": False}]

                    def generated(_params):
                        client._ensure_layer(backup)
                        client._ensure_layer("gtl_cu", context=context, layer_type=kind)
                        client.features["gtl_cu"] = [item.copy() for item in data]
                        return "0", ""

                    client.fail_on["chklist_run"] = generated
                    failure = self._assert_first_layer_stopped(client)
                    self.assertIn(backup if backup == "GTL+++" else "gtl_cu", failure)
                    self.assertIn(backup, client.features)
                    self.assertEqual(client.features["gtl_cu"], data)
                    self.assertNotIn("sel_ref_feat", [cmd for cmd, _ in client.commands])

    def test_linear_preflights_both_suffix_forms_across_batch(self) -> None:
        for layers in (("gtl", "gbl"), ("gtl", "gtl_"), ("gtl_", "gtl")):
            with self.subTest(layers=layers):
                client = CopperGenesisFake()
                if "gbl" in layers:
                    client._ensure_layer("GBL__CU")
                    conflict = "gbl__cu"
                else:
                    client._ensure_layer("gtl_", context="board", layer_type="signal")
                    conflict = "gtl__cu"
                req = _make_request("linear_separate", layers=layers)
                count, attempted, failure = run_separate_action(
                    client, req.job, req.step, req.action, layers, req, [], [],
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertIn(conflict, failure.casefold())
                self.assertEqual(client.commands, [])

    def test_linear_rechecks_output_names_after_checklist_setup(self) -> None:
        for suffix, name in (("_cu", "GTL_CU"), ("_cu", "GTL__CU"), ("lin", "GTL_LIN")):
            with self.subTest(suffix=suffix, name=name):
                client = CopperGenesisFake()

                def occupy(_params):
                    client._ensure_layer(name)
                    client.features[name].append({"tag": "external"})

                client.fail_on["chklist_cupd"] = occupy
                req = _make_request("linear_separate", suffix=suffix)
                count, attempted, failure = run_separate_action(
                    client, req.job, req.step, req.action, req.layers, req, [], [],
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertIn(name.casefold(), failure.casefold())
                self.assertEqual(client.features[name], [{"tag": "external"}])
                self.assertNotIn("chklist_run", [cmd for cmd, _ in client.commands])
                self.assertEqual(client.open_checklists, set())

    def test_linear_preserves_unexpected_dfm_layers_and_stops_before_reference_delete(self) -> None:
        # E105 的 _cu 参数曾产生 gtl__cu，线段位置不变，线宽由 r200 变为 r200.66。
        lines = [
            dict(type="line", symbol="r200", polarity="P", selected=False, covered=True, start=(2, y), end=(6, y))
            for y in (2, 2.3)
        ]
        for extra in ("gtl__cu", "other_result"):
            for exact in (False, True):
                with self.subTest(extra=extra, exact=exact):
                    client = CopperGenesisFake(features={"gtl": lines})
                    products = {extra: [dict(line, symbol="r200.66") for line in lines]}
                    if exact:
                        products["gtl_cu"] = [{"type": "surface", "selected": False}]

                    def generate(_params):
                        for name, features in products.items():
                            client._ensure_layer(name, context="misc", layer_type="signal")
                            client.features[name] = [item.copy() for item in features]
                        return "0", ""

                    client.fail_on["chklist_run"] = generate
                    req = _make_request("linear_separate")
                    count, attempted, failure = run_separate_action(
                        client, req.job, req.step, req.action, req.layers, req, [], [],
                    )
                    self.assertIn(extra, failure)
                    self.assertEqual((count, attempted), (0, True))
                    self.assertEqual(client.features["gtl"], lines)
                    for name, features in products.items():
                        self.assertIn(LayerMeta(name, "misc", "signal", "none"), client.layers)
                        self.assertEqual(client.features[name], features)
                    commands = [cmd for cmd, _ in client.commands]
                    self.assertEqual(commands.count("chklist_single"), 1)
                    self.assertEqual(commands.count("chklist_run"), 1)
                    self.assertFalse({"sel_ref_feat", "sel_delete", "delete_layer"}.intersection(commands))
                    self.assertEqual(client.open_checklists, set())

    def _assert_late_alias_stops_delete(self, client, output_tags):
        req = _make_request("linear_separate")
        original = [item.copy() for item in client.features["gtl"]]
        count, attempted, failure = run_separate_action(
            client, req.job, req.step, req.action, req.layers, req, [], [],
        )
        self.assertEqual((count, attempted), (0, True))
        self.assertIn("GTL__CU", failure)
        self.assertEqual(client.features["gtl"], original)
        self.assertEqual([item["tag"] for item in client.features["gtl_cu"]], output_tags)
        self.assertEqual(client.features["GTL__CU"], [{"tag": "external"}])
        commands = [cmd for cmd, _ in client.commands]
        self.assertFalse({"delete_layer", "sel_delete"}.intersection(commands))
        self.assertEqual(commands.count("chklist_single"), 1)
        self.assertEqual(commands.count("chklist_run"), 1)
        self.assertEqual(client.open_checklists, set())

    def test_late_alias_after_reference_selection_blocks_original_delete(self) -> None:
        class LateAlias(CopperGenesisFake):
            def com(self, command, **params):
                result = super().com(command, **params)
                if command == "sel_ref_feat" and self._selected_in_targets():
                    self._ensure_layer("GTL__CU")
                    self.features["GTL__CU"].append({"tag": "external"})
                return result

        self._assert_late_alias_stops_delete(LateAlias(), ["gtl_drawn_cu"])

    def test_late_alias_after_empty_histogram_blocks_output_cleanup(self) -> None:
        class LateAlias(CopperGenesisFake):
            def do_info(self, args, units="mm"):
                result = super().do_info(args, units)
                if (args.endswith("/gtl_cu -d FEAT_HIST") and result.get("gFEAT_HISTtotal") == "0"
                        and "GTL__CU" not in self.features):
                    self._ensure_layer("GTL__CU")
                    self.features["GTL__CU"].append({"tag": "external"})
                return result

        self._assert_late_alias_stops_delete(LateAlias(fill_to_outline_creates_features=False), [])

    def test_surface_ignores_dfm_only_alias(self) -> None:
        client = CopperGenesisFake()
        client._ensure_layer("gtl__cu")
        client.features["gtl__cu"].append({"tag": "external"})
        req = _make_request("surface_separate", layers=("gtl",))
        result = run_separate_action(client, req.job, req.step, req.action, req.layers, req, [], [])
        self.assertEqual(result, (1, True, ""))
        self.assertEqual(client.features["gtl__cu"], [{"tag": "external"}])
        self.assertEqual([item["tag"] for item in client.features["gtl_cu"]], ["gtl_surf"])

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
