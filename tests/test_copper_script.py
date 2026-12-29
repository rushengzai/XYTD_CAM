"""CopperScriptService 统一分派入口与安全底座端到端回归测试。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper.common import get_select_count
from xytd_cam.modules.copper.dfm import COPPER_TOOLS, CopperScriptService
from xytd_cam.contracts import CopperRequest, LayerMeta


class CopperScriptServiceTests(unittest.TestCase):
    def test_service_modules_reexport_the_shared_copper_rules(self):
        import xytd_cam.modules.copper.dfm as copper_dfm
        import xytd_cam.modules.copper.mesh_smooth as copper_mesh
        import xytd_cam.modules.copper.common as copper_rules
        import xytd_cam.modules.copper.separate as copper_separate

        self.assertEqual(set(copper_rules.TOOL_DEFS), set(COPPER_TOOLS))
        self.assertIs(copper_dfm.TOOL_DEFS, copper_rules.TOOL_DEFS)
        self.assertIs(copper_dfm.candidate_layer_names, copper_rules.candidate_layer_names)
        self.assertIs(copper_separate.clean_suffix, copper_rules.clean_suffix)
        self.assertIs(copper_separate.separation_suffix, copper_rules.separation_suffix)
        for module, names in (
            (copper_dfm, ("CHAMFER_RADIUS_MAX", "FILL_GAP_SIZE_MAX", "TEARDROP_HOLE_SPACING_MAX",
                          "TEARDROP_SPACING_MAX")),
            (copper_mesh, ("GRID_SPACING_MAX", "GRID_WIDTH_MAX", "HOLE_THRESHOLD_MAX")),
        ):
            for name in names:
                with self.subTest(limit=name):
                    self.assertEqual(getattr(module, name), getattr(copper_rules, name))

    def setUp(self) -> None:
        self.client = CopperGenesisFake()

    def _service(self, action: str) -> CopperScriptService:
        return CopperScriptService(self.client, action=action)

    def test_unit_writes_are_bound_to_the_requested_step(self):
        for action in COPPER_TOOLS:
            for trigger in ("get_units", "sel_multi_feat" if action in (
                "surface_separate", "mesh_to_copper", "copper_to_mesh", "smooth_copper"
            ) else "chklist_close"):
                with self.subTest(action=action, trigger=trigger):
                    client = CopperGenesisFake(units="inch")
                    client.fail_on[trigger] = lambda _: setattr(client, "active_step", "orig")
                    result = CopperScriptService(client, action=action).run(
                        CopperRequest("JobX", "edit", action, mode="whole", layers=("gtl",))
                    )
                    self.assertFalse(result.ok)
                    self.assertIn("orig", result.message)
                    self.assertEqual(client.active_step, "orig")
                    self.assertEqual([p["type"] for cmd, p in client.commands if cmd == "units"],
                                     [] if trigger == "get_units" else ["mm"])
                    self.assertEqual([p["step"] for cmd, p in client.commands if cmd == "open_step"], ["edit"])

    def test_lost_selection_on_second_read_stops_before_first_mesh_copy(self):
        for action in ("mesh_to_copper", "copper_to_mesh"):
            for mode in ("whole", "partial"):
                with self.subTest(action=action, mode=mode):
                    client = CopperGenesisFake()
                    client.features["gtl"][0]["selected"] = mode == "partial"

                    def first_read(_):
                        client.fail_on["get_select_count"] = lambda _: ("0", "0")

                    client.fail_on["get_select_count"] = first_read
                    result = CopperScriptService(client, action=action).run(
                        CopperRequest("JobX", "edit", action, mode=mode, layers=("gtl",))
                    )
                    self.assertFalse(result.ok)
                    self.assertIn("选区数量已变化", result.message)
                    commands = [cmd for cmd, _ in client.commands]
                    self.assertEqual(commands.count("get_select_count"), 2)
                    self.assertFalse({"copy_layer", "sel_copy_other", "sel_delete", "delete_layer"} & set(commands))

    def test_empty_exceptions_never_become_success(self):
        def fail(_):
            raise EOFError()

        for action in ("smooth_copper", "mesh_to_copper", "copper_to_mesh"):
            for cmd in ("open_step", "sel_contourize"):
                with self.subTest(action=action, cmd=cmd):
                    client = CopperGenesisFake()
                    client.fail_on[cmd] = fail
                    result = CopperScriptService(client, action=action).run(
                        CopperRequest("JobX", "edit", action, mode="whole", layers=("gtl", "gbl"))
                    )
                    self.assertFalse(result.ok)
                    self.assertIn("EOFError", result.message)
                    self.assertFalse(any(c == "work_layer" and p["name"] == "gbl" for c, p in client.commands))

    def test_unknown_or_nonempty_other_step_blocks_job_wide_cleanup(self):
        for action, layer in (("teardrop", "gtl+++"), ("linear_separate", "gtl+++"),
                              ("smooth_copper", "xytd_smt_bak_gtl"), ("mesh_to_copper", "xytd_m2c_tmp_gtl"),
                              ("copper_to_mesh", "xytd_cu_bak_gtl")):
            for total in ("1", ""):
                with self.subTest(action=action, total=total):
                    client = CopperGenesisFake(dfm_creates_plus_layers=True)
                    client.other_step_counts["pnl", layer] = total
                    result = CopperScriptService(client, action=action).run(
                        CopperRequest("JobX", "edit", action, mode="whole", layers=("gtl",))
                    )
                    self.assertFalse(result.ok)
                    self.assertIn(layer, result.message)
                    self.assertIn("pnl", result.message)
                    self.assertIn(layer, [row.name for row in client.layers])
                    self.assertFalse(any(c == "delete_layer" and p["layer"] == layer for c, p in client.commands))

    def test_changed_backup_during_temp_cleanup_survives_and_stops_batch(self):
        for action, backup in (("smooth_copper", "xytd_smt_bak_gtl"), ("copper_to_mesh", "xytd_cu_bak_gtl")):
            with self.subTest(action=action):
                client = CopperGenesisFake()

                def change(_):
                    client.features[backup][0]["tag"] = "external"

                client.fail_on["delete_layer"] = change
                result = CopperScriptService(client, action=action).run(
                    CopperRequest("JobX", "edit", action, mode="whole", layers=("gtl", "gbl"))
                )
                self.assertFalse(result.ok)
                self.assertIn("图元复核不一致", result.message)
                self.assertEqual(client.features[backup][0]["tag"], "external")
                self.assertFalse(any(c == "delete_layer" and p["layer"] == backup for c, p in client.commands))
                self.assertFalse(any(c == "work_layer" and p["name"] == "gbl" for c, p in client.commands))

    def test_selection_driven_uses_live_layer_and_ignores_other_layer_selection(self):
        for action in ("mesh_to_copper", "copper_to_mesh"):
            with self.subTest(action=action):
                client = CopperGenesisFake(work_layer="gbl")
                service = CopperScriptService(client, action=action)
                request = CopperRequest("JobX", "edit", action, mode="partial")
                client.features["gbl"][0]["selected"] = True
                client.features["gtl"][0]["selected"] = True
                gtl_before = [dict(item) for item in client.features["gtl"]]
                result = service.run(request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.work_layer, "gbl")
                # 其他非工作层的残留选区与图元应被直接忽略且毫发无损
                self.assertEqual(client.features["gtl"], gtl_before)

        # misc 杂项层（如新建图层 1）也能直接识别并转换
        for action in ("mesh_to_copper", "copper_to_mesh"):
            with self.subTest(misc_action=action):
                client = CopperGenesisFake(
                    work_layer="1",
                    layers=[
                        LayerMeta("gtl", "board", "signal", "top"),
                        LayerMeta("1", "misc", "document", "none"),
                    ],
                    features={
                        "1": [
                            {"type": "surface", "symbol": "", "selected": True, "tag": "misc_sel"},
                            {"type": "pad", "symbol": "r600", "selected": False, "tag": "misc_keep"},
                        ],
                    },
                )
                service = CopperScriptService(client, action=action)
                ctx = service.load_context()
                self.assertTrue(ctx.ready, ctx.error_message)
                self.assertEqual(ctx.work_layer, "1")
                res = service.run(CopperRequest("JobX", "edit", action, mode="partial"))
                self.assertTrue(res.ok, res.message)
                self.assertEqual(res.work_layer, "1")
                self.assertIn("misc_keep", [f.get("tag") for f in client.features["1"]])

        # 工具自身临时层 xytd_ 仍拦截
        client_tmp = CopperGenesisFake(
            work_layer="xytd_tmp_1",
            layers=[
                LayerMeta("gtl", "board", "signal", "top"),
                LayerMeta("xytd_tmp_1", "misc", "document", "none"),
            ],
            features={"xytd_tmp_1": [{"type": "surface", "symbol": "", "selected": True, "tag": "t"}]},
        )
        res_tmp = CopperScriptService(client_tmp, action="mesh_to_copper").run(
            CopperRequest("JobX", "edit", "mesh_to_copper", mode="partial")
        )
        self.assertFalse(res_tmp.ok)
        self.assertIn("工具临时层", res_tmp.message)

    def test_blank_layer_names_use_live_selection(self):
        self.client.features["gtl"][0]["selected"] = True
        request = CopperRequest("JobX", "edit", "copper_to_mesh", mode="partial",
                                layers=(" ", "", "\t"), work_layer=" ")
        result = self._service("copper_to_mesh").run(request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.work_layer, "gtl")

    def test_all_eight_tools_load_context_and_filter_layer_pools(self) -> None:
        self.assertEqual(
            COPPER_TOOLS,
            (
                "linear_separate", "surface_separate", "copper_to_mesh", "mesh_to_copper",
                "fill_gap", "teardrop", "chamfer", "smooth_copper",
            ),
        )
        for action in ("linear_separate", "surface_separate", "fill_gap", "teardrop", "chamfer", "smooth_copper"):
            with self.subTest(action=action):
                ctx = self._service(action).load_context()
                self.assertTrue(ctx.ready, ctx.error_message)
                self.assertEqual(ctx.copper_layers, ("gtl", "gbl"))
                self.assertEqual(ctx.work_layer, "gtl")

        for action in ("copper_to_mesh", "mesh_to_copper"):
            with self.subTest(action=action):
                ctx = self._service(action).load_context()
                self.assertTrue(ctx.ready, ctx.error_message)
                # 互转放开所有非 xytd_ 图层（不限 board/misc 及层属性）
                self.assertEqual(ctx.copper_layers, ("gtl", "gbl", "gts", "gto", "gko", "drl", "steel"))

    def test_denied_work_layer_keeps_layer_choices_without_opening_editor(self):
        def denied(_params):
            raise RuntimeError("只读实体查询禁止执行编辑器命令。")

        self.client.fail_on["get_work_layer"] = denied
        context = self._service("chamfer").load_context()
        self.assertTrue(context.ready, context.error_message)
        self.assertEqual(context.work_layer, "")
        self.assertEqual(context.copper_layers, ("gtl", "gbl"))
        self.assertEqual([cmd for cmd, _ in self.client.commands], ["get_work_layer"])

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

    def test_interchange_accepts_any_non_xytd_layer_and_rejects_xytd_temp(self) -> None:
        for layer in ("drl", "gko", "steel"):
            with self.subTest(layer=layer):
                client = CopperGenesisFake(
                    work_layer=layer,
                    features={layer: [{"type": "line", "symbol": "r200", "selected": True, "tag": "m"}]},
                )
                res = CopperScriptService(client, action="mesh_to_copper").run(
                    CopperRequest("JobX", "edit", "mesh_to_copper", mode="partial", layers=(layer,))
                )
                self.assertTrue(res.ok, res.message)

        res_bad = self._service("mesh_to_copper").run(
            CopperRequest("JobX", "edit", "mesh_to_copper", layers=("xytd_tmp_1",))
        )
        self.assertFalse(res_bad.ok)
        self.assertIn("有效图层", res_bad.message)

    def test_unreliable_matrix_blocks_candidates_and_run_before_opening_step(self) -> None:
        service = self._service("mesh_to_copper")
        request = CopperRequest("JobX", "edit", "mesh_to_copper", layers=("drl",))
        matrix = dict(gROWname=["gtl", "drl"], gROWcontext=["board", "board"],
                      gROWlayer_type=["signal", "drill"], gROWside=["top", ""])
        for field, values in (
            ("gROWlayer_type", None),
            ("gROWlayer_type", ["signal"]),
            ("gROWlayer_type", ["signal", " "]),
            ("gROWcontext", ["board"]),
            ("gROWside", ["top"]),
            ("gROWname", ["DRL", "drl"]),
        ):
            damaged = dict(matrix)
            if values is None:
                del damaged[field]
            else:
                damaged[field] = values
            with self.subTest(field=field, values=values), patch.object(self.client, "do_info", return_value=damaged):
                context = service.load_context()
                self.assertFalse(context.ready)
                self.assertFalse(context.copper_layers)
                self.assertIn("矩阵", context.error_message)
                result = service.run(request)
                self.assertFalse(result.ok)
                self.assertIn("矩阵", result.message)
                self.assertNotIn("open_step", [name for name, _ in self.client.commands])

    def test_target_that_becomes_drill_during_step_open_stops_before_writing(self) -> None:
        def change_type(_params):
            self.client.layers[0] = LayerMeta("gtl", "board", "drill", "none")

        self.client.fail_on["open_step"] = change_type
        res = self._service("smooth_copper").run(
            CopperRequest("JobX", "edit", "smooth_copper", layers=("gtl",))
        )
        self.assertFalse(res.ok)
        self.assertIn("有效信号层", res.message)
        self.assertEqual([name for name, _ in self.client.commands], ["open_step"])

        client2 = CopperGenesisFake()
        client2.fail_on["open_step"] = lambda _p: client2.layers.pop(0) and None
        res2 = CopperScriptService(client2, action="mesh_to_copper").run(
            CopperRequest("JobX", "edit", "mesh_to_copper", layers=("gtl",))
        )
        self.assertFalse(res2.ok)
        self.assertIn("有效图层", res2.message)
        self.assertEqual([name for name, _ in client2.commands], ["open_step"])

    def test_bad_selection_count_cannot_move_a_layer_without_surfaces(self) -> None:
        for answer in ("", "  ", "-1", "0/2", "1.0", "0 selected 3 total", "２"):
            with self.subTest(answer=answer):
                fake = CopperGenesisFake(features={"gtl": [{"type": "pad", "selected": False}]})
                fake.fail_on["get_select_count"] = lambda _params: ("0", answer)
                result = CopperScriptService(fake, action="surface_separate").run(
                    CopperRequest("JobX", "edit", "surface_separate", layers=("gtl",))
                )
                self.assertFalse(result.ok)
                self.assertIn("选区数量", result.message)
                self.assertNotIn("sel_move_other", [name for name, _ in fake.commands])
                self.assertEqual(fake.features["gtl"], [{"type": "pad", "selected": False}])
        for answer, expected in (("0", 0), (" 12\r\n", 12)):
            self.client.fail_on["get_select_count"] = lambda _params: ("0", answer)
            self.assertEqual(get_select_count(self.client), expected)

    def test_reserved_suffix_and_dfm_delimiters_stop_both_separation_tools(self) -> None:
        for action in ("linear_separate", "surface_separate"):
            for suffix in ("+++", "_cu+++", "_cu)", "_(cu", "a\tb", "a'b", 'a"b'):
                with self.subTest(action=action, suffix=suffix):
                    result = self._service(action).run(
                        CopperRequest("JobX", "edit", action, layers=("gtl",), suffix=suffix)
                    )
                    self.assertFalse(result.ok)
                    self.assertIn("后缀", result.message)
                    commands = {name for name, _ in self.client.commands}
                    self.assertFalse(commands & {"chklist_single", "sel_move_other", "delete_layer"})

    def test_invalid_parameters_stop_before_contacting_genesis(self) -> None:
        cases = {
            "teardrop": {"teardrop_hole": "6859"},
            "fill_gap": {"gap_size": "NaN"},
            "mesh_to_copper": {"hole_threshold": "0"},
            "copper_to_mesh": {"grid_spacing": "200"},
            "linear_separate": {"suffix": "+++"},
            "surface_separate": {"suffix": "++", "layers": ("gtl+",)},
            "chamfer": {"chamfer_radius": "5081"},
            "smooth_copper": {"smooth_mode": "invalid"},
        }
        for action, fields in cases.items():
            with self.subTest(action=action):
                request = CopperRequest("JobX", "edit", action, **{"layers": ("gtl",), **fields})
                with patch.object(self.client, "get_active_context") as active:
                    result = self._service(action).run(request)
                    self.assertFalse(result.ok)
                    active.assert_not_called()
                    self.assertFalse(self.client.commands)

    def test_end_to_end_dispatch_all_eight_tools_and_restore_units(self) -> None:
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

    def test_incomplete_work_or_selection_snapshot_stops_before_backup(self) -> None:
        for action in ("copper_to_mesh", "mesh_to_copper", "smooth_copper"):
            for selection in (True, False):
                with self.subTest(action=action, selection=selection):
                    client = CopperGenesisFake(units="inch")
                    read = client.do_info_text

                    def incomplete(args, units="mm"):
                        text = read(args, units)
                        if "/gtl -d FEATURES" in args and args.endswith(" -o select") == selection:
                            return text.splitlines()[0] + "\n"
                        return text

                    client.do_info_text = incomplete
                    service = CopperScriptService(client, action=action)
                    result = service.run(CopperRequest("JobX", "edit", action, mode="whole", layers=("gtl",)))
                    self.assertFalse(result.ok)
                    self.assertIn("图元数量与回读不一致", result.message)
                    commands = {command for command, _ in client.commands}
                    self.assertFalse(commands & {"copy_layer", "sel_copy_other", "sel_delete", "sel_move_other"})
                    self.assertEqual(client.units, "inch")

    def test_failed_append_preserves_each_process_backup_and_stops_batch(self) -> None:
        for action, backup in (("copper_to_mesh", "xytd_cu_bak_gtl"), ("smooth_copper", "xytd_smt_bak_gtl")):
            with self.subTest(action=action):
                client = CopperGenesisFake(units="inch")
                original = [item["tag"] for item in client.features["gtl"]]
                next_layer = [item["tag"] for item in client.features["gbl"]]

                def fail_append(params):
                    if params["target_layer"] == "gtl":
                        return "1", "写回失败"

                client.fail_on["sel_copy_other"] = fail_append
                result = CopperScriptService(client, action=action).run(
                    CopperRequest("JobX", "edit", action, mode="whole", layers=("gtl", "gbl"))
                )
                self.assertFalse(result.ok)
                self.assertIn(backup, result.message)
                self.assertIn("不要重复执行", result.message)
                self.assertEqual([item["tag"] for item in client.features[backup]],
                                 original if action == "copper_to_mesh" else ["gtl_surf"])
                self.assertEqual([item["tag"] for item in client.features["gtl"]], original[1:])
                self.assertEqual([item["tag"] for item in client.features["gbl"]], next_layer)
                self.assertEqual([name for name in client.features if name.startswith("xytd_")], [backup])
                self.assertEqual(client.units, "inch")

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

    def test_duplicates_and_spaces_never_run_a_layer_twice(self) -> None:
        for action in COPPER_TOOLS:
            with self.subTest(action=action):
                fake = CopperGenesisFake()
                service = CopperScriptService(fake, action=action)
                request = CopperRequest("JobX", "edit", action, layers=(" gtl ", "", "GTL", "gtl"))
                result = service.run(request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(result.work_layer, "gtl")
                self.assertIn("JobX/edit：gtl ", result.message)
                self.assertFalse(any(name == "work_layer" and params["name"] == "GTL"
                                     for name, params in fake.commands))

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
