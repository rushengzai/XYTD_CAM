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
