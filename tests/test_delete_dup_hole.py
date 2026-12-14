from __future__ import annotations

import unittest

from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.modules.delete_dup_hole import (
    CHECKLIST,
    DFM_PARAMS,
    DeleteDupHoleService,
    drill_layers,
)
from xytd_cam.ui.contracts import (
    DeleteDupHoleRequest,
    LayerMeta,
)

_SIGNAL = "signal"
_DRILL = "drill"


class FakeGenesis(GenesisClient):
    """只实现删除重孔用到的协议面：矩阵、Step 列表、DFM 检查表与图层删除。"""

    def __init__(self) -> None:
        self.units = "inch"
        self.steps = ("orig", "edit", "set", "pnl")
        self.layers = [
            LayerMeta("1.txt", "board", _DRILL, "none"),
            LayerMeta("f01", "board", _DRILL, "none"),
            LayerMeta("gtl", "board", _SIGNAL, "top"),
        ]
        self.temp_layers = ()
        self.run_status = "0"
        self.run_answer = ""
        self.open_error = ""
        self.commands = []
        self.deleted = []
        self.vof_calls = 0

    # --- 读取面 ---
    def get_active_context(self):
        return "JobX", "edit"

    def list_steps(self, job):
        return self.steps

    def list_layers(self, job):
        return tuple(self.layers)

    def open_step(self, job, step):
        if self.open_error:
            raise RuntimeError(self.open_error)
        self.commands.append(("open_step", {"job": job, "step": step}))

    # --- 写入面 ---
    def vof(self):
        self.vof_calls += 1

    def von(self):
        self.vof_calls += 1

    def com(self, command, **params):
        self.commands.append((command, params))
        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = str(params["type"])
            return "0", ""
        if command == "get_work_layer":
            return "0", "gtl"
        if command == "get_affect_layer":
            return "0", "gtl f01"
        if command == "get_disp_layers":
            return "0", "gtl"
        if command == "clear_layers":
            self._displayed = set()
            return "0", ""
        if command == "display_layer":
            displayed = getattr(self, "_displayed", {"gtl"})
            if params.get("display") == "yes":
                displayed.add(str(params["name"]))
            else:
                displayed.discard(str(params["name"]))
            self._displayed = displayed
            return "0", ""
        if command == "work_layer":
            displayed = getattr(self, "_displayed", {"gtl"})
            if str(params["name"]) not in displayed:
                return "131004", ""
            return "0", ""
        if command == "chklist_run":
            self.layers.extend(
                LayerMeta(name, "board", "misc", "none") for name in self.temp_layers
            )
            return self.run_status, self.run_answer
        if command == "delete_layer":
            name = str(params["layer"])
            self.deleted.append(name)
            self.layers = [layer for layer in self.layers if layer.name != name]
            return "0", ""
        return "0", ""

    def command_names(self):
        return [name for name, _ in self.commands]


class DrillLayerSelectionTests(unittest.TestCase):
    def test_only_drill_type_layers_are_selected(self):
        layers = (
            LayerMeta("1.txt", "board", _DRILL, "none"),
            LayerMeta("gko", "misc", "document", "none"),
            LayerMeta("F01", "board", "DRILL", "none"),
        )
        self.assertEqual(drill_layers(layers), ("1.txt", "F01"))

    def test_context_reads_all_drill_layers_of_active_step(self):
        genesis = FakeGenesis()
        context = DeleteDupHoleService(genesis).load_context()
        self.assertEqual((context.job, context.step), ("JobX", "edit"))
        self.assertEqual(context.steps, ("orig", "edit", "set", "pnl"))
        self.assertEqual(context.layers, ("1.txt", "f01"))
        self.assertTrue(context.ready)
        self.assertEqual(context.error_message, "")

    def test_context_switches_step_on_request(self):
        context = DeleteDupHoleService(FakeGenesis()).load_context("pnl")
        self.assertEqual(context.step, "pnl")

    def test_context_rejects_unknown_step(self):
        context = DeleteDupHoleService(FakeGenesis()).load_context("dwg")
        self.assertIn("不存在 Step dwg", context.error_message)
        self.assertFalse(context.ready)

    def test_context_reports_missing_drill_layers(self):
        genesis = FakeGenesis()
        genesis.layers = [LayerMeta("gtl", "board", _SIGNAL, "top")]
        context = DeleteDupHoleService(genesis).load_context()
        self.assertIn("没有钻孔层", context.error_message)
        self.assertFalse(context.ready)

    def test_context_wraps_communication_errors(self):
        class Broken(FakeGenesis):
            def list_steps(self, job):
                raise RuntimeError("管道中断")

        context = DeleteDupHoleService(Broken()).load_context()
        self.assertEqual(context.error_message, "管道中断")
        self.assertFalse(context.ready)


class DfmParamsTests(unittest.TestCase):
    def test_params_are_wrapped_in_outer_parentheses(self):
        # 实机 58010 的真正原因：params 少一层外层括号 = 参数串不合法
        self.assertTrue(DFM_PARAMS.startswith("(("), DFM_PARAMS)
        self.assertTrue(DFM_PARAMS.endswith("))"), DFM_PARAMS)
        self.assertEqual(DFM_PARAMS.count("("), DFM_PARAMS.count(")"))

    def test_params_keep_recorded_switches(self):
        for token in ("(pp_layer=.affected)", "(pp_delete=Duplicate)", "(pp_work=Features)",
                      "(pp_non_drilled=No)", "(pp_in_selected=All)", "(pp_remove_mark=Remove)"):
            self.assertIn(token, DFM_PARAMS)


class DeleteDupHoleRunTests(unittest.TestCase):
    def setUp(self):
        self.genesis = FakeGenesis()
        self.service = DeleteDupHoleService(self.genesis)
        self.request = DeleteDupHoleRequest("JobX", "edit", ("1.txt", "f01"))

    def test_run_drives_checklist_in_recording_order(self):
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(
            self.genesis.commands[:13], [
                ("open_step", {"job": "JobX", "step": "edit"}),
                ("get_units", {}), ("units", {"type": "mm"}),
                ("get_work_layer", {}), ("get_affect_layer", {}), ("get_disp_layers", {}),
                ("affected_layer", {"affected": "no", "mode": "all"}),
                ("affected_layer", {"affected": "yes", "mode": "single", "name": "1.txt"}),
                ("affected_layer", {"affected": "yes", "mode": "single", "name": "f01"}),
                ("clear_layers", {}),
                ("chklist_single", {"show": "no", "action": CHECKLIST}),
                ("chklist_cupd", {"params": DFM_PARAMS, "mode": "regular", "nact": "1", "chklist": CHECKLIST}),
                ("chklist_run", {"area": "global", "nact": "1", "chklist": CHECKLIST}),
            ],
        )
        self.assertIn("(pp_delete=Duplicate)", DFM_PARAMS)

    def test_context_and_run_preserve_listed_step_name(self):
        self.genesis.steps = ("EDIT", "PNL")
        self.assertEqual(self.service.load_context().step, "EDIT")
        self.assertEqual(self.service.load_context(step="pnl").step, "PNL")
        result = self.service.run(DeleteDupHoleRequest("JobX", "pnl", ("f01",)))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.step, "PNL")
        self.assertEqual(self.genesis.commands[0], ("open_step", {"job": "JobX", "step": "PNL"}))

    def test_run_restores_editor_layers_and_closes_checklist(self):
        self.service.run(self.request)
        self.assertEqual(self.genesis.commands[13:], [
            ("affected_layer", {"affected": "no", "mode": "all"}), ("clear_layers", {}),
            ("display_layer", {"name": "gtl", "display": "yes", "number": 1}),
            ("work_layer", {"name": "gtl"}),
            ("affected_layer", {"affected": "yes", "mode": "single", "name": "gtl"}),
            ("affected_layer", {"affected": "yes", "mode": "single", "name": "f01"}),
            ("units", {"type": "inch"}), ("chklist_close", {"mode": "hide", "chklist": CHECKLIST}),
        ])

    def test_run_removes_dfm_temp_layers_and_reports_cleanup(self):
        self.genesis.temp_layers = ("1.txt+++", "f01+++")
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.genesis.deleted, ["1.txt+++", "f01+++"])
        self.assertTrue(any("1.txt+++" in note for note in result.cleanup_notes))
        self.assertIn("已清理本次新增临时层", result.message)
        self.assertEqual([layer.name for layer in self.genesis.layers], ["1.txt", "f01", "gtl"])

    def test_run_reports_no_cleanup_when_nothing_new(self):
        result = self.service.run(self.request)
        self.assertEqual(result.cleanup_notes, ())
        self.assertEqual(self.genesis.deleted, [])

    def test_run_restores_inch_units(self):
        self.assertEqual(self.genesis.units, "inch")
        self.service.run(self.request)
        self.assertEqual(self.genesis.units, "inch")

    def test_run_reports_nonzero_status_and_still_cleans_up(self):
        self.genesis.run_status = "13"
        self.genesis.run_answer = "checklist failed"
        self.genesis.temp_layers = ("f01+++",)
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("13", result.message)
        self.assertIn("checklist failed", result.message)
        self.assertEqual(self.genesis.deleted, ["f01+++"])
        self.assertIn("chklist_close", self.genesis.command_names())

    def test_run_rejects_non_drill_layer(self):
        result = self.service.run(DeleteDupHoleRequest("JobX", "edit", ("gtl",)))
        self.assertFalse(result.ok)
        self.assertIn("不存在钻孔层", result.message)
        self.assertEqual(self.genesis.commands, [])

    def test_run_rejects_unknown_step(self):
        result = self.service.run(DeleteDupHoleRequest("JobX", "dwg", ("f01",)))
        self.assertFalse(result.ok)
        self.assertIn("不存在 Step dwg", result.message)
        self.assertEqual(self.genesis.commands, [])

    def test_run_requires_job_step_and_layers(self):
        for request in (DeleteDupHoleRequest("", "edit", ("f01",)),
                        DeleteDupHoleRequest("JobX", "", ("f01",)),
                        DeleteDupHoleRequest("JobX", "edit")):
            with self.subTest(request=request):
                result = self.service.run(request)
                self.assertFalse(result.ok)
                self.assertTrue(result.message)

    def test_run_wraps_open_step_failure(self):
        self.genesis.open_error = "Step 打不开"
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("Step 打不开", result.message)

    def test_run_cleans_up_when_checklist_update_fails(self):
        # 58010 之类的失败也要收尾：关检查表、撤销 affected，不在现场留标记
        class CUPDFails(FakeGenesis):
            def com(self, command, **params):
                if command == "chklist_cupd":
                    raise RuntimeError("Genesis 命令 chklist_cupd 失败，状态码 58010：")
                return super().com(command, **params)

        genesis = CUPDFails()
        result = DeleteDupHoleService(genesis).run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("58010", result.message)
        self.assertEqual(genesis.commands[-8:], [
            ("affected_layer", {"affected": "no", "mode": "all"}), ("clear_layers", {}),
            ("display_layer", {"name": "gtl", "display": "yes", "number": 1}),
            ("work_layer", {"name": "gtl"}),
            ("affected_layer", {"affected": "yes", "mode": "single", "name": "gtl"}),
            ("affected_layer", {"affected": "yes", "mode": "single", "name": "f01"}),
            ("units", {"type": "inch"}), ("chklist_close", {"mode": "hide", "chklist": CHECKLIST}),
        ])

    def test_success_message_lists_layers(self):
        result = self.service.run(self.request)
        self.assertIn("1.txt", result.message)
        self.assertIn("f01", result.message)
        self.assertIn("Duplicate", result.message)


if __name__ == "__main__":
    unittest.main()
