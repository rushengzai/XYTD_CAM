"""Copper dfm params cases."""

from __future__ import annotations

from typing import List
from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper_dfm import (
    build_chamfer_params, build_fill_gap_params, build_teardrop_params, CHAMFER_CHECKLIST,
    FILL_GAP_CHECKLIST, run_dfm_action, TEARDROP_CHECKLIST,
)
from xytd_cam.ui.contracts import CopperRequest


class _CopperDfmParamsCases:
    def test_build_teardrop_params_exact_format(self) -> None:
        self.assertEqual(
            build_teardrop_params("100", "100"),
            "((pp_layer=.affected)(pp_type=Filleted)(pp_target=Drilled Pads;Undrilled Pads)"
            "(pp_ar=200)(pp_min_hole=0)(pp_max_hole=3175)(pp_spacing=100)(pp_hole_spacing=100)"
            "(pp_del_old=No)(pp_selected=All)(pp_work_mode=Repair))",
        )
        self.assertEqual(
            build_teardrop_params("125.5", "300"),
            "((pp_layer=.affected)(pp_type=Filleted)(pp_target=Drilled Pads;Undrilled Pads)"
            "(pp_ar=200)(pp_min_hole=0)(pp_max_hole=3175)(pp_spacing=125.5)(pp_hole_spacing=300)"
            "(pp_del_old=No)(pp_selected=All)(pp_work_mode=Repair))",
        )

    def test_build_fill_gap_params_exact_format(self) -> None:
        self.assertEqual(
            build_fill_gap_params("100"),
            "((pp_layer=.affected)(pp_size=100)(pp_overlap=20)(pp_mode=Width)"
            "(pp_hi=Cover holes)(pp_cover_f=Lines))",
        )
        self.assertEqual(
            build_fill_gap_params("250.25"),
            "((pp_layer=.affected)(pp_size=250.25)(pp_overlap=20)(pp_mode=Width)"
            "(pp_hi=Cover holes)(pp_cover_f=Lines))",
        )

    def test_build_chamfer_params_exact_format(self) -> None:
        self.assertEqual(
            build_chamfer_params("300"),
            "((pp_layer=.affected)(pp_selected=All)(pp_fix=Fix angles ; Fix bottlenecks)"
            "(pp_max_angle=179)(pp_min_spacing=70)(pp_drill_spacing=70)(pp_rout_spacing=70)"
            "(pp_optimal_radius=300))",
        )
        self.assertEqual(
            build_chamfer_params("450.5"),
            "((pp_layer=.affected)(pp_selected=All)(pp_fix=Fix angles ; Fix bottlenecks)"
            "(pp_max_angle=179)(pp_min_spacing=70)(pp_drill_spacing=70)(pp_rout_spacing=70)"
            "(pp_optimal_radius=450.5))",
        )

    def test_teardrop_default_and_custom_params_success(self) -> None:
        cases = [
            ("", "", "100", "100"),
            ("120.5", "240", "120.5", "240"),
            ("508", "6858", "508", "6858"),
        ]
        for copper_in, hole_in, copper_exp, hole_exp in cases:
            with self.subTest(copper=copper_in, hole=hole_in):
                client = CopperGenesisFake(work_layer="gtl", displayed=["gtl", "gts"], affected=["gbl"])
                req = CopperRequest(
                    "JobX", "edit", "teardrop",
                    layers=("gtl", "gbl"),
                    teardrop_copper=copper_in,
                    teardrop_hole=hole_in,
                )
                notes: List[str] = []
                errors: List[str] = []

                raw_echo, attempted, failure = run_dfm_action(
                    client, "JobX", "edit", "teardrop", ("gtl", "gbl"), req, notes, errors,
                )

                self.assertEqual(raw_echo, "chklist ok")
                self.assertTrue(attempted)
                self.assertEqual(failure, "")
                self.assertEqual(errors, [])
                self.assertEqual(client.open_checklists, set())
                self.assertEqual(
                    client.checklist_params[TEARDROP_CHECKLIST],
                    build_teardrop_params(copper_exp, hole_exp),
                )
                # 确认按规范顺序执行核心命令且 area="profile"
                cmd_names = [name for name, _ in client.commands]
                idx_clear = cmd_names.index("clear_layers")
                idx_single = cmd_names.index("chklist_single")
                idx_cupd = cmd_names.index("chklist_cupd")
                idx_run = cmd_names.index("chklist_run")
                idx_close = cmd_names.index("chklist_close")
                self.assertTrue(idx_clear < idx_single < idx_cupd < idx_run < idx_close)
                self.assertEqual(
                    dict(client.commands[idx_run][1]),
                    {"area": "profile", "nact": "1", "chklist": TEARDROP_CHECKLIST},
                )
                # 编辑器原状态应恢复
                self.assertEqual(client.work_layer, "gtl")
                self.assertEqual(client.displayed_layers, ["gtl", "gts"])
                self.assertEqual(client.affected_layers, ["gbl"])

    def test_fill_gap_default_and_custom_params_success(self) -> None:
        cases = [
            ("", "100"),
            ("150.5", "150.5"),
            ("5080", "5080"),
        ]
        for gap_in, gap_exp in cases:
            with self.subTest(gap_size=gap_in):
                client = CopperGenesisFake()
                req = CopperRequest("JobX", "edit", "fill_gap", layers=("gtl",), gap_size=gap_in)
                notes: List[str] = []
                errors: List[str] = []

                raw_echo, attempted, failure = run_dfm_action(
                    client, "JobX", "edit", "fill_gap", ("gtl",), req, notes, errors,
                )

                self.assertEqual(raw_echo, "chklist ok")
                self.assertTrue(attempted)
                self.assertEqual(failure, "")
                self.assertEqual(errors, [])
                self.assertEqual(client.open_checklists, set())
                self.assertEqual(
                    client.checklist_params[FILL_GAP_CHECKLIST],
                    build_fill_gap_params(gap_exp),
                )
                run_cmds = [params for name, params in client.commands if name == "chklist_run"]
                self.assertEqual(
                    run_cmds,
                    [{"area": "profile", "nact": "1", "chklist": FILL_GAP_CHECKLIST}],
                )

    def test_chamfer_default_and_custom_params_success(self) -> None:
        cases = [
            ("", "300"),
            ("350.5", "350.5"),
            ("5080", "5080"),
        ]
        for radius_in, radius_exp in cases:
            with self.subTest(chamfer_radius=radius_in):
                client = CopperGenesisFake(
                    work_layer="gtl", displayed=["gtl", "gts"], affected=["gbl"], dfm_creates_plus_layers=True,
                )
                req = CopperRequest(
                    "JobX", "edit", "chamfer", layers=("gtl", "gbl"), chamfer_radius=radius_in,
                )
                notes: List[str] = []
                errors: List[str] = []

                raw_echo, attempted, failure = run_dfm_action(
                    client, "JobX", "edit", "chamfer", ("gtl", "gbl"), req, notes, errors,
                )

                self.assertEqual(raw_echo, "chklist ok")
                self.assertTrue(attempted)
                self.assertEqual(failure, "")
                self.assertEqual(errors, [])
                self.assertEqual(client.open_checklists, set())
                self.assertEqual(
                    client.checklist_params[CHAMFER_CHECKLIST],
                    build_chamfer_params(radius_exp),
                )
                cmd_names = [name for name, _ in client.commands]
                self.assertTrue(
                    cmd_names.index("clear_layers")
                    < cmd_names.index("chklist_single")
                    < cmd_names.index("chklist_cupd")
                    < cmd_names.index("chklist_run")
                    < cmd_names.index("chklist_close")
                )
                run_cmds = [params for name, params in client.commands if name == "chklist_run"]
                self.assertEqual(
                    run_cmds,
                    [{"area": "profile", "nact": "1", "chklist": CHAMFER_CHECKLIST}],
                )
                # 自动清理本次生成的 +++ 备份层并还原编辑器状态
                remaining = [layer.name for layer in client.layers]
                self.assertNotIn("gtl+++", remaining)
                self.assertNotIn("gbl+++", remaining)
                self.assertEqual(client.work_layer, "gtl")
                self.assertEqual(client.displayed_layers, ["gtl", "gts"])
                self.assertEqual(client.affected_layers, ["gbl"])
