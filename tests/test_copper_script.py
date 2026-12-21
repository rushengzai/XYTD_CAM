"""CopperScriptService 统一分派入口与安全底座端到端回归测试。"""

from __future__ import annotations

import unittest

from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper_script import COPPER_TOOLS, CopperScriptService
from xytd_cam.ui.contracts import CopperRequest, LayerMeta


class CopperScriptServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = CopperGenesisFake()

    def _service(self, action: str) -> CopperScriptService:
        return CopperScriptService(self.client, action=action)

    def test_all_six_tools_load_context_and_filter_layer_pools(self) -> None:
        self.assertEqual(
            COPPER_TOOLS,
            ("linear_separate", "surface_separate", "copper_to_mesh", "mesh_to_copper", "fill_gap", "teardrop"),
        )
        for action in ("linear_separate", "surface_separate", "fill_gap", "teardrop"):
            with self.subTest(action=action):
                ctx = self._service(action).load_context()
                self.assertTrue(ctx.ready, ctx.error_message)
                self.assertEqual(ctx.copper_layers, ("gtl", "gbl"))
                self.assertEqual(ctx.work_layer, "gtl")

        for action in ("copper_to_mesh", "mesh_to_copper"):
            with self.subTest(action=action):
                ctx = self._service(action).load_context()
                self.assertTrue(ctx.ready, ctx.error_message)
                # 互转排除 drill/rout/misc，保留非钻孔非外形板层
                self.assertEqual(ctx.copper_layers, ("gtl", "gbl", "gts", "gto"))

    def test_rejects_live_job_switch_before_any_write(self) -> None:
        self.client.active_job = "OtherJob"
        res = self._service("teardrop").run(
            CopperRequest("JobX", "edit", "teardrop", layers=("gtl",))
        )
        self.assertFalse(res.ok)
        self.assertIn("当前料号为 OtherJob", res.message)
        self.assertNotIn("open_step", [name for name, _ in self.client.commands])

    def test_rejects_empty_layers_and_bad_command_separators(self) -> None:
        empty = self._service("fill_gap").run(CopperRequest("JobX", "edit", "fill_gap", layers=()))
        self.assertFalse(empty.ok)
        self.assertIn("至少勾选", empty.message)

        bad = self._service("fill_gap").run(CopperRequest("JobX", "edit", "fill_gap", layers=("gtl,bad",)))
        self.assertFalse(bad.ok)
        self.assertIn("分隔符", bad.message)

        mismatch = self._service("teardrop").run(CopperRequest("JobX", "edit", "fill_gap", layers=("gtl",)))
        self.assertFalse(mismatch.ok)
        self.assertIn("不一致", mismatch.message)

        bad_mode = self._service("teardrop").run(
            CopperRequest("JobX", "edit", "teardrop", mode="partial", layers=("gtl",))
        )
        self.assertFalse(bad_mode.ok)
        self.assertIn("不支持执行模式", bad_mode.message)

    def test_rejects_drill_and_rout_for_interchange(self) -> None:
        for layer in ("drl", "gko", "steel"):
            with self.subTest(layer=layer):
                res = self._service("mesh_to_copper").run(
                    CopperRequest("JobX", "edit", "mesh_to_copper", layers=(layer,))
                )
                self.assertFalse(res.ok)
                self.assertIn("有效板层", res.message)

    def test_end_to_end_dispatch_all_six_tools_and_restore_units(self) -> None:
        for action in COPPER_TOOLS:
            with self.subTest(action=action):
                fake = CopperGenesisFake(units="inch")
                svc = CopperScriptService(fake, action=action)
                res = svc.run(CopperRequest("JobX", "edit", action, mode="whole", layers=("gtl",)))
                self.assertTrue(res.ok, res.message)
                self.assertEqual(fake.units, "inch")
                self.assertEqual(fake.open_checklists, set())
                self.assertEqual(fake.multi_layer_sel_ops, [])
                self.assertEqual(fake.zero_selection_destructive_ops, [])

    def test_preserves_matrix_layer_order(self) -> None:
        self.client.layers = [
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("gtl", "board", "signal", "top"),
        ]
        res = self._service("surface_separate").run(
            CopperRequest("JobX", "edit", "surface_separate", layers=("gtl", "gbl"))
        )
        self.assertTrue(res.ok, res.message)
        moves = [p["target_layer"] for name, p in self.client.commands if name == "sel_move_other"]
        self.assertEqual(moves, ["gbl_cu", "gtl_cu"])

    def test_cleanup_error_marks_result_not_ok(self) -> None:
        self.client.dfm_creates_plus_layers = True
        self.client.fail_on["delete_layer"] = lambda _p: ("9", "locked")
        res = self._service("teardrop").run(
            CopperRequest("JobX", "edit", "teardrop", layers=("gtl",))
        )
        self.assertFalse(res.ok)
        self.assertIn("收尾失败", res.message)
        self.assertIn("写入未回滚", res.message)

    def test_communication_failure_reports_partial_warning(self) -> None:
        def _drop(_params):
            self.client._trigger_comm_failure("pipe closed")

        self.client.fail_on["chklist_run"] = _drop
        res = self._service("fill_gap").run(
            CopperRequest("JobX", "edit", "fill_gap", layers=("gtl",))
        )
        self.assertFalse(res.ok)
        self.assertIn("可能已部分处理", res.message)
        self.assertIn("通信中断", res.message)


if __name__ == "__main__":
    unittest.main()
