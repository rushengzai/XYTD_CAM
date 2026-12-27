"""铜皮工具 DFM 组（teardrop / fill_gap / chamfer）单元测试。"""

from __future__ import annotations

import unittest
from typing import List

from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper_common import RAW_TEXT_LIMIT
from xytd_cam.modules.copper_dfm import (
    CHAMFER_CHECKLIST,
    CHAMFER_RADIUS_MAX,
    FILL_GAP_CHECKLIST,
    FILL_GAP_SIZE_MAX,
    TEARDROP_CHECKLIST,
    TEARDROP_HOLE_SPACING_MAX,
    TEARDROP_SPACING_MAX,
    build_chamfer_params,
    build_fill_gap_params,
    build_teardrop_params,
    run_dfm_action,
)
from xytd_cam.ui.contracts import CopperRequest, LayerMeta

if __package__:
    from .copper_dfm_params_cases import _CopperDfmParamsCases
else:
    from copper_dfm_params_cases import _CopperDfmParamsCases


class TestCopperDfm(_CopperDfmParamsCases, unittest.TestCase):
    def test_unexpected_layer_at_run_or_close_prevents_backup_cleanup(self):
        for action in ("teardrop", "fill_gap", "chamfer"):
            for trigger in ("chklist_run", "chklist_close"):
                with self.subTest(action=action, trigger=trigger):
                    client = CopperGenesisFake()

                    def inject(_):
                        client._ensure_layer("gtl+++")
                        client.features["gtl+++"].append({"tag": "foreign"})
                        if trigger == "chklist_run":
                            client._ensure_layer("unexpected")
                            return "0", ""

                    client.fail_on[trigger] = inject
                    req = CopperRequest("JobX", "edit", action, layers=("gtl",))
                    _, ran, failure = run_dfm_action(client, req.job, req.step, action, req.layers, req, [], [])
                    self.assertTrue(ran)
                    self.assertIn("gtl+++", failure)
                    self.assertEqual(client.features["gtl+++"], [{"tag": "foreign"}])
                    self.assertNotIn("delete_layer", [cmd for cmd, _ in client.commands])

    def test_case_mismatched_backup_preserves_entire_batch(self):
        for action in ("chamfer", "teardrop", "fill_gap"):
            with self.subTest(action=action):
                client = CopperGenesisFake()

                def generated(_params):
                    for name in ("GTL+++", "gbl+++"):
                        client._ensure_layer(name)
                        client.features[name].append({"tag": "keep"})
                    return "0", ""

                client.fail_on["chklist_run"] = generated
                req = CopperRequest("JobX", "edit", action, layers=("gtl", "gbl"))
                _, ran, failure = run_dfm_action(client, req.job, req.step, action, req.layers, req, [], [])
                self.assertTrue(ran)
                self.assertIn("GTL+++", failure)
                self.assertEqual(client.open_checklists, set())
                self.assertNotIn("delete_layer", [cmd for cmd, _ in client.commands])
                for name in ("GTL+++", "gbl+++"):
                    self.assertEqual(client.features[name], [{"tag": "keep"}])

    def test_chamfer_preexisting_plus_layer_blocks_without_deleting_user_layer(self) -> None:
        layers = [
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("GTL+++", "misc", "document", "none"),
        ]
        client = CopperGenesisFake(layers=layers)
        req = CopperRequest("JobX", "edit", "chamfer", layers=("gtl", "gbl"))
        raw_echo, attempted, failure = run_dfm_action(
            client, "JobX", "edit", "chamfer", ("gtl", "gbl"), req, [], [],
        )
        self.assertEqual(raw_echo, "")
        self.assertFalse(attempted)
        self.assertIn("DFM 临时层已存在", failure)
        self.assertIn("GTL+++", failure)
        self.assertEqual(client.commands, [])
        self.assertIn("GTL+++", [layer.name for layer in client.layers])

    def test_batch_checklist_keeps_selection_and_restores_layers_before_closing(self) -> None:
        client = CopperGenesisFake(affected=["gts"], dfm_creates_plus_layers=True)
        client.features["gtl"][0]["selected"] = True
        req = CopperRequest("JobX", "edit", "fill_gap", layers=(" gtl ", "GTL", "gbl"))
        observed = []
        for command in ("chklist_run", "chklist_close"):
            client.fail_on[command] = lambda _: observed.append(tuple(client.affected_layers))
        _, attempted, failure = run_dfm_action(
            client, req.job, req.step, req.action, req.layers, req, [], [],
        )
        self.assertEqual((attempted, failure), (True, ""))
        self.assertEqual(observed, [("gtl", "gbl"), ("gts",)])
        self.assertTrue(client.features["gtl"][0]["selected"])

    def test_invalid_params_rejected_without_sending_commands(self) -> None:
        common_bad = ("0", "0.0", "-1", "-0.5", "abc", "100um", "NaN", "nan", "Inf", "inf", "-inf", "1e2", "1E2", "1e-1", "100)(pp_x=1")
        teardrop_copper_bad = common_bad + (str(TEARDROP_SPACING_MAX + 0.1), "509")
        teardrop_hole_bad = common_bad + (str(TEARDROP_HOLE_SPACING_MAX + 0.1), "6859")
        fill_gap_bad = common_bad + (str(FILL_GAP_SIZE_MAX + 0.1), "5081")
        chamfer_bad = common_bad + (str(CHAMFER_RADIUS_MAX + 0.1), "5081")

        for bad in teardrop_copper_bad:
            with self.subTest(action="teardrop", teardrop_copper=bad):
                client = CopperGenesisFake()
                req = CopperRequest("JobX", "edit", "teardrop", layers=("gtl",), teardrop_copper=bad)
                notes: List[str] = []
                errors: List[str] = []
                raw_echo, attempted, failure = run_dfm_action(
                    client, "JobX", "edit", "teardrop", ("gtl",), req, notes, errors,
                )
                self.assertEqual(raw_echo, "")
                self.assertFalse(attempted)
                self.assertTrue(failure.startswith("参数设置错误："), failure)
                self.assertEqual(client.commands, [])
                self.assertEqual(errors, [])

        for bad in teardrop_hole_bad:
            with self.subTest(action="teardrop", teardrop_hole=bad):
                client = CopperGenesisFake()
                req = CopperRequest("JobX", "edit", "teardrop", layers=("gtl",), teardrop_hole=bad)
                notes = []
                errors = []
                raw_echo, attempted, failure = run_dfm_action(
                    client, "JobX", "edit", "teardrop", ("gtl",), req, notes, errors,
                )
                self.assertEqual(raw_echo, "")
                self.assertFalse(attempted)
                self.assertTrue(failure.startswith("参数设置错误："), failure)
                self.assertEqual(client.commands, [])

        for bad in fill_gap_bad:
            with self.subTest(action="fill_gap", gap_size=bad):
                client = CopperGenesisFake()
                req = CopperRequest("JobX", "edit", "fill_gap", layers=("gtl",), gap_size=bad)
                notes = []
                errors = []
                raw_echo, attempted, failure = run_dfm_action(
                    client, "JobX", "edit", "fill_gap", ("gtl",), req, notes, errors,
                )
                self.assertEqual(raw_echo, "")
                self.assertFalse(attempted)
                self.assertTrue(failure.startswith("参数设置错误："), failure)
                self.assertEqual(client.commands, [])

        for bad in chamfer_bad:
            with self.subTest(action="chamfer", chamfer_radius=bad):
                client = CopperGenesisFake()
                req = CopperRequest("JobX", "edit", "chamfer", layers=("gtl",), chamfer_radius=bad)
                notes = []
                errors = []
                raw_echo, attempted, failure = run_dfm_action(
                    client, "JobX", "edit", "chamfer", ("gtl",), req, notes, errors,
                )
                self.assertEqual(raw_echo, "")
                self.assertFalse(attempted)
                self.assertTrue(failure.startswith("参数设置错误："), failure)
                self.assertEqual(client.commands, [])

    def test_unknown_action_and_empty_layers_rejected(self) -> None:
        client = CopperGenesisFake()
        req = CopperRequest("JobX", "edit", "unknown_dfm", layers=("gtl",))
        raw_echo, attempted, failure = run_dfm_action(
            client, "JobX", "edit", "unknown_dfm", ("gtl",), req, [], [],
        )
        self.assertEqual(raw_echo, "")
        self.assertFalse(attempted)
        self.assertIn("不支持的 DFM 操作", failure)
        self.assertEqual(client.commands, [])

        req2 = CopperRequest("JobX", "edit", "teardrop", layers=())
        raw_echo2, attempted2, failure2 = run_dfm_action(
            client, "JobX", "edit", "teardrop", (), req2, [], [],
        )
        self.assertEqual(raw_echo2, "")
        self.assertFalse(attempted2)
        self.assertIn("目标信号层", failure2)
        self.assertEqual(client.commands, [])

    def test_preexisting_plus_layer_blocks_without_deleting_user_layer(self) -> None:
        layers = [
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("GTL+++", "misc", "document", "none"),
        ]
        client = CopperGenesisFake(layers=layers)
        req = CopperRequest("JobX", "edit", "teardrop", layers=("gtl", "gbl"))
        notes: List[str] = []
        errors: List[str] = []

        raw_echo, attempted, failure = run_dfm_action(
            client, "JobX", "edit", "teardrop", ("gtl", "gbl"), req, notes, errors,
        )

        self.assertEqual(raw_echo, "")
        self.assertFalse(attempted)
        self.assertIn("DFM 临时层已存在", failure)
        self.assertIn("GTL+++", failure)
        self.assertEqual(client.commands, [])
        self.assertEqual(client.open_checklists, set())
        self.assertIn("GTL+++", [l.name for l in client.layers])

    def test_plus_layer_created_during_setup_blocks_and_closes_without_deleting(self) -> None:
        client = CopperGenesisFake()

        def inject_plus_on_cupd(params: dict) -> None:
            client.layers.append(LayerMeta("gtl+++", "misc", "document", "none"))
            return None

        client.fail_on["chklist_cupd"] = inject_plus_on_cupd
        req = CopperRequest("JobX", "edit", "fill_gap", layers=("gtl",))
        notes: List[str] = []
        errors: List[str] = []

        raw_echo, attempted, failure = run_dfm_action(
            client, "JobX", "edit", "fill_gap", ("gtl",), req, notes, errors,
        )

        self.assertEqual(raw_echo, "")
        self.assertFalse(attempted)
        self.assertIn("DFM 临时层已存在", failure)
        self.assertEqual(client.open_checklists, set())
        self.assertIn("gtl+++", [l.name for l in client.layers])
        self.assertNotIn("chklist_run", [name for name, _ in client.commands])
        self.assertNotIn("delete_layer", [name for name, _ in client.commands])

    def test_created_plus_layers_auto_cleaned_and_recorded_in_notes(self) -> None:
        client = CopperGenesisFake(dfm_creates_plus_layers=True)
        req = CopperRequest("JobX", "edit", "teardrop", layers=("gtl", "gbl"))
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
        remaining = [l.name for l in client.layers]
        self.assertNotIn("gtl+++", remaining)
        self.assertNotIn("gbl+++", remaining)
        self.assertEqual(len(notes), 1)
        self.assertIn("已清理DFM 临时层", notes[0])
        self.assertIn("gtl+++", notes[0])
        self.assertIn("gbl+++", notes[0])

    def test_cleanup_does_not_claim_success_if_plus_layer_remains(self) -> None:
        client = CopperGenesisFake(dfm_creates_plus_layers=True)
        client.fail_on["delete_layer"] = lambda _: ("0", "")
        req = CopperRequest("JobX", "edit", "teardrop", layers=("gtl",))
        notes, errors = [], []
        _, attempted, _ = run_dfm_action(
            client, req.job, req.step, req.action, req.layers, req, notes, errors,
        )
        self.assertTrue(attempted)
        self.assertIn("gtl+++", [layer.name for layer in client.layers])
        self.assertTrue(any("gtl+++" in error and "仍存在" in error for error in errors), errors)
        self.assertFalse(any("已清理" in note for note in notes), notes)

    def test_layer_changed_to_drill_during_setup_blocks_checklist(self) -> None:
        for action in ("fill_gap", "teardrop", "chamfer"):
            with self.subTest(action=action):
                client = CopperGenesisFake()

                def replace_target(_params):
                    client.layers[0] = LayerMeta("gtl", "board", "drill", "none")

                client.fail_on["chklist_cupd"] = replace_target
                req = CopperRequest("JobX", "edit", action, layers=("gtl",))
                _, attempted, failure = run_dfm_action(
                    client, req.job, req.step, req.action, req.layers, req, [], [],
                )
                self.assertFalse(attempted)
                self.assertIn("gtl", failure)
                self.assertEqual(client.open_checklists, set())
                self.assertFalse(any(c in ("chklist_run", "delete_layer") for c, _ in client.commands))

    def test_chklist_run_nonzero_closes_checklist_and_cleans_temps(self) -> None:
        long_err = "E" * (RAW_TEXT_LIMIT + 50)
        for status_code, answer_text, expected_fragment in [
            ("58010", "bad param", "状态码 58010）：bad param"),
            ("1", "   ", "状态码 1）：回显为空"),
            ("2", long_err, "状态码 2）：" + "E" * RAW_TEXT_LIMIT + "…"),
        ]:
            with self.subTest(status=status_code):
                client = CopperGenesisFake(dfm_creates_plus_layers=True)

                def fail_run(params: dict, sc=status_code, ans=answer_text):
                    client.layers.append(LayerMeta("gtl+++", "misc", "document", "none"))
                    return sc, ans

                client.fail_on["chklist_run"] = fail_run
                req = CopperRequest("JobX", "edit", "fill_gap", layers=("gtl",))
                notes: List[str] = []
                errors: List[str] = []

                raw_echo, attempted, failure = run_dfm_action(
                    client, "JobX", "edit", "fill_gap", ("gtl",), req, notes, errors,
                )

                self.assertTrue(attempted)
                self.assertIn(FILL_GAP_CHECKLIST, failure)
                self.assertIn(expected_fragment, failure)
                self.assertLessEqual(len(raw_echo), RAW_TEXT_LIMIT + 1)
                self.assertEqual(client.open_checklists, set())
                self.assertNotIn("gtl+++", [l.name for l in client.layers])
                self.assertTrue(any("gtl+++" in note for note in notes))
                self.assertEqual(errors, [])

    def test_chklist_run_exception_closes_checklist_and_preserves_attempted(self) -> None:
        for exc_factory in (
            lambda: RuntimeError("chklist_run failed"),
            lambda: OSError("pipe reset"),
            lambda: EOFError("unexpected eof"),
        ):
            with self.subTest(exc=type(exc_factory()).__name__):
                client = CopperGenesisFake()

                def raise_on_run(params: dict, make_exc=exc_factory):
                    client.layers.append(LayerMeta("gtl+++", "misc", "document", "none"))
                    raise make_exc()

                client.fail_on["chklist_run"] = raise_on_run
                req = CopperRequest("JobX", "edit", "teardrop", layers=("gtl",))
                notes: List[str] = []
                errors: List[str] = []

                raw_echo, attempted, failure = run_dfm_action(
                    client, "JobX", "edit", "teardrop", ("gtl",), req, notes, errors,
                )

                self.assertEqual(raw_echo, "")
                self.assertTrue(attempted)
                self.assertNotEqual(failure, "")
                self.assertEqual(client.open_checklists, set())
                self.assertNotIn("gtl+++", [l.name for l in client.layers])
                self.assertEqual(errors, [])

    def test_chklist_run_comm_failure_preserves_attempted_and_stops_sending(self) -> None:
        client = CopperGenesisFake()

        def drop_pipe(params: dict):
            client._trigger_comm_failure("Genesis 管道已断开")

        client.fail_on["chklist_run"] = drop_pipe
        req = CopperRequest("JobX", "edit", "teardrop", layers=("gtl",))
        notes: List[str] = []
        errors: List[str] = []

        raw_echo, attempted, failure = run_dfm_action(
            client, "JobX", "edit", "teardrop", ("gtl",), req, notes, errors,
        )

        self.assertEqual(raw_echo, "")
        self.assertTrue(attempted)
        self.assertIn("Genesis 管道已断开", failure)
        self.assertTrue(client.communication_failed)
        # 断管后不再继续下发 chklist_close / delete_layer，并在 errors 如实记录
        cmd_names = [name for name, _ in client.commands]
        self.assertEqual(cmd_names[-1], "chklist_run")
        self.assertTrue(any("关闭检查表" in err for err in errors), errors)
        self.assertTrue(any("DFM 临时层" in err for err in errors), errors)

    def test_chklist_cupd_failure_closes_checklist_with_attempted_false(self) -> None:
        client = CopperGenesisFake()
        client.fail_on["chklist_cupd"] = lambda params: ("58010", "invalid params")
        req = CopperRequest("JobX", "edit", "teardrop", layers=("gtl",))
        notes: List[str] = []
        errors: List[str] = []

        raw_echo, attempted, failure = run_dfm_action(
            client, "JobX", "edit", "teardrop", ("gtl",), req, notes, errors,
        )

        self.assertEqual(raw_echo, "")
        self.assertFalse(attempted)
        self.assertIn("58010", failure)
        self.assertEqual(client.open_checklists, set())
        self.assertNotIn("chklist_run", [name for name, _ in client.commands])
        self.assertNotIn("delete_layer", [name for name, _ in client.commands])


if __name__ == "__main__":
    unittest.main()
