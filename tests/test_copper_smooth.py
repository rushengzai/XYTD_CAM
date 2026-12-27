"""圆滑铜皮（smooth_copper）安全实现单元测试。"""

from __future__ import annotations

import copy
import unittest
from typing import List

from tests.copper_fakes import CopperGenesisFake
from xytd_cam.modules.copper_script import CopperScriptService
from xytd_cam.modules.copper_smooth import (
    SMOOTH_MODE_SIZES,
    build_smooth_fill_params,
    run_smooth_action,
    smooth_parameters,
)
from xytd_cam.ui.contracts import CopperRequest, LayerMeta


def _req(layers=("gtl",), *, smooth_mode: str = "small") -> CopperRequest:
    return CopperRequest(
        job="JobX",
        step="edit",
        action="smooth_copper",
        mode="whole",
        work_layer=layers[0] if layers else "",
        layers=tuple(layers),
        smooth_mode=smooth_mode,
    )


class TestCopperSmooth(unittest.TestCase):
    def test_failed_move_requires_readable_matching_backup_before_recovery_advice(self):
        name = "xytd_smt_bak_gtl"
        for fault, expected in (("denied", "未找到备份层"), ("corrupt", "图元复核不一致"),
                                ("unreadable", "EOFError"), ("lost", "通信中断")):
            with self.subTest(fault=fault):
                client = CopperGenesisFake()
                before = copy.deepcopy(client.features)

                def move(_):
                    if fault == "denied":
                        return "91", ""
                    if fault == "lost":
                        client._trigger_comm_failure("断开")
                    client._ensure_layer(name)
                    client.features[name] = [client.features["gtl"].pop(0)]
                    if fault == "corrupt":
                        client.features[name][0]["tag"] = "foreign"
                    else:
                        def unreadable(*args, **kwargs):
                            raise EOFError()
                        client.do_info_text = unreadable
                    return "0", ""

                client.fail_on["sel_move_other"] = move
                notes = []
                _, attempted, failure = run_smooth_action(
                    client, "JobX", "edit", ("gtl", "gbl"), _req(("gtl", "gbl")), notes, [],
                )
                self.assertTrue(attempted)
                for text in (failure, " ".join(notes)):
                    self.assertIn(name, text)
                    self.assertIn(expected, text)
                    self.assertIn("未确认", text)
                    self.assertNotIn("已保留原层", text)
                self.assertEqual(client.features["gbl"], before["gbl"])
                self.assertEqual([cmd for cmd, _ in client.commands].count("sel_move_other"), 1)
                self.assertFalse(any(cmd == "sel_copy_other" and p["target_layer"] == "gtl"
                                     for cmd, p in client.commands))
                self.assertFalse(any(cmd == "delete_layer" and p["layer"] == name for cmd, p in client.commands))
                if fault == "denied":
                    self.assertNotIn(name, client.features)
                    self.assertEqual(client.features["gtl"], before["gtl"])

    def test_foreign_temp_or_backup_appearing_during_scope_check_is_never_used(self):
        for name in ("xytd_smt_tmp_gtl", "xytd_smt_bak_gtl"):
            with self.subTest(name=name):
                client = CopperGenesisFake()
                before = copy.deepcopy(client.features["gtl"])

                def occupy(_):
                    if client.work_layer != "gtl" or name in client.features:
                        return
                    if "bak" in name and not any(c == "sel_fill" for c, _ in client.commands):
                        return
                    client._ensure_layer(name)
                    client.features[name].append({"tag": "foreign"})

                client.fail_on["get_affect_layer"] = occupy
                _, attempted, failure = run_smooth_action(client, "JobX", "edit", ("gtl",), _req(), [], [])
                self.assertFalse(attempted)
                self.assertIn(name, failure)
                self.assertEqual(client.features["gtl"], before)
                self.assertEqual([f["tag"] for f in client.features[name]], ["foreign"])
                self.assertFalse(any(cmd == "sel_move_other" or p.get("target_layer") == name
                                     for cmd, p in client.commands))

    def test_mode_mapping_and_invalid_modes_rejected_without_commands(self) -> None:
        self.assertEqual(SMOOTH_MODE_SIZES, {"small": "100", "medium": "200", "large": "300"})
        self.assertEqual(smooth_parameters(_req(smooth_mode="")), ("small", "100"))
        for mode, size in SMOOTH_MODE_SIZES.items():
            self.assertEqual(smooth_parameters(_req(smooth_mode=mode)), (mode, size))

        for bad in ("xl", "100", "SMALL", "med", "small;large"):
            with self.subTest(smooth_mode=bad):
                client = CopperGenesisFake()
                notes: List[str] = []
                errors: List[str] = []
                count, attempted, failure = run_smooth_action(
                    client, "JobX", "edit", ("gtl",), _req(smooth_mode=bad), notes, errors,
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertIn("模式无效", failure)
                self.assertEqual(client.commands, [])
                self.assertEqual(errors, [])

    def test_all_three_modes_run_full_chain_preserve_traces_and_clean_temps(self) -> None:
        for mode, expected_size in (("small", "100"), ("medium", "200"), ("large", "300")):
            with self.subTest(mode=mode, size=expected_size):
                client = CopperGenesisFake(work_layer="gtl", displayed=["gtl", "gts"], affected=["gbl"])
                notes: List[str] = []
                errors: List[str] = []

                count, attempted, failure = run_smooth_action(
                    client, "JobX", "edit", ("gtl",), _req(smooth_mode=mode), notes, errors,
                )

                self.assertEqual(failure, "")
                self.assertEqual(errors, [])
                self.assertEqual(count, 1)
                self.assertTrue(attempted)
                self.assertEqual(client.multi_layer_sel_ops, [])
                self.assertEqual(client.zero_selection_destructive_ops, [])

                # 校验 fill_params 录制口径与三档尺寸
                self.assertEqual(client.fill_params_state, build_smooth_fill_params(expected_size))

                # 校验完整圆滑链命令顺序（fill_params → sel_fill → resize(+S) → contourize → resize(-S)）
                resizes = [p["size"] for name, p in client.commands if name == "sel_resize"]
                self.assertEqual(resizes, [expected_size, f"-{expected_size}"])
                cmd_names = [name for name, _ in client.commands]
                self.assertTrue(
                    cmd_names.index("fill_params")
                    < cmd_names.index("sel_fill")
                    < cmd_names.index("sel_resize")
                    < cmd_names.index("sel_contourize")
                )

                # 不应出现同事版的连续重复 work_layer 冗余调用
                for prev, curr in zip(client.commands, client.commands[1:]):
                    self.assertFalse(
                        prev[0] == "work_layer" and curr[0] == "work_layer" and prev[1] == curr[1],
                        f"发现冗余连续 work_layer 调用：{prev}",
                    )

                # 保留原层走线与焊盘，并替换为圆滑后的 surface
                tags = [f.get("tag") for f in client.features["gtl"]]
                self.assertIn("gtl_trace", tags)
                self.assertIn("gtl_outline", tags)
                self.assertIn("gtl_pad", tags)
                self.assertNotIn("gtl_surf", tags)
                self.assertIn("xytd_smt_tmp_gtl_contourized", tags)

                # 临时层与备份层均已清理，编辑器状态恢复
                layer_names = [layer.name for layer in client.layers]
                self.assertNotIn("xytd_smt_tmp_gtl", layer_names)
                self.assertNotIn("xytd_smt_bak_gtl", layer_names)
                self.assertEqual(client.work_layer, "gtl")
                self.assertEqual(client.displayed_layers, ["gtl", "gts"])
                self.assertEqual(client.affected_layers, ["gbl"])

    def test_zero_surface_layer_skips_safely_without_touching_features(self) -> None:
        features = {
            "gtl": [
                {"type": "line", "symbol": "r100", "selected": False, "tag": "only_trace"},
                {"type": "pad", "symbol": "r600", "selected": False, "tag": "only_pad"},
            ],
        }
        client = CopperGenesisFake(features=features)
        before = copy.deepcopy(client.features)
        notes: List[str] = []
        errors: List[str] = []

        count, attempted, failure = run_smooth_action(
            client, "JobX", "edit", ("gtl",), _req(), notes, errors,
        )

        self.assertEqual((count, attempted, failure), (0, False, ""))
        self.assertEqual(errors, [])
        self.assertEqual(client.features, before)
        self.assertTrue(any("无可圆滑铜皮" in note and "gtl" in note for note in notes), notes)
        self.assertNotIn("sel_copy_other", [name for name, _ in client.commands])
        self.assertNotIn("sel_move_other", [name for name, _ in client.commands])

    def test_preexisting_temp_or_backup_layer_blocks_without_deleting(self) -> None:
        for existing in ("XYTD_SMT_TMP_GTL", "xytd_smt_bak_gtl"):
            with self.subTest(existing=existing):
                layers = [
                    LayerMeta("gtl", "board", "signal", "top"),
                    LayerMeta(existing, "misc", "document", "none"),
                ]
                client = CopperGenesisFake(layers=layers)
                count, attempted, failure = run_smooth_action(
                    client, "JobX", "edit", ("gtl",), _req(), [], [],
                )
                self.assertEqual((count, attempted), (0, False))
                self.assertIn(existing, failure)
                self.assertEqual(client.commands, [])
                self.assertIn(existing, [layer.name for layer in client.layers])

    def test_mid_process_failure_preserves_original_copper_100_percent(self) -> None:
        """加工阶段（sel_fill / sel_resize / sel_contourize）任一步出错，原层铜皮与走线零丢失。"""
        for fail_cmd in ("sel_fill", "sel_resize", "sel_contourize"):
            with self.subTest(fail_cmd=fail_cmd):
                client = CopperGenesisFake()
                before_gtl = copy.deepcopy(client.features["gtl"])
                client.fail_on[fail_cmd] = lambda _p, cmd=fail_cmd: ("5", f"{cmd} boom")
                notes: List[str] = []
                errors: List[str] = []

                count, attempted, failure = run_smooth_action(
                    client, "JobX", "edit", ("gtl",), _req(smooth_mode="medium"), notes, errors,
                )

                self.assertEqual(count, 1)
                self.assertFalse(attempted)
                self.assertIn(fail_cmd, failure)
                self.assertEqual(errors, [])
                # 原层铜皮、走线、焊盘 100% 原样保留！
                self.assertEqual(client.features["gtl"], before_gtl)
                # 加工临时层已清理，且未遗留备份层
                layer_names = [layer.name for layer in client.layers]
                self.assertNotIn("xytd_smt_tmp_gtl", layer_names)
                self.assertNotIn("xytd_smt_bak_gtl", layer_names)

    def test_empty_product_aborts_writeback_and_protects_original_layer(self) -> None:
        client = CopperGenesisFake()
        before_gtl = copy.deepcopy(client.features["gtl"])
        notes: List[str] = []
        errors: List[str] = []

        resize_calls = [0]

        def wipe_on_second_resize(params: dict):
            resize_calls[0] += 1
            if resize_calls[0] == 2:
                client.features["xytd_smt_tmp_gtl"] = []
                return "0", ""
            return None

        client.fail_on["sel_resize"] = wipe_on_second_resize

        count, attempted, failure = run_smooth_action(
            client, "JobX", "edit", ("gtl",), _req(), notes, errors,
        )

        self.assertEqual(count, 1)
        self.assertFalse(attempted)
        self.assertIn("未生成有效圆滑铜皮", failure)
        self.assertEqual(client.features["gtl"], before_gtl)
        self.assertNotIn("sel_move_other", [name for name, _ in client.commands])

    def test_writeback_failure_keeps_backup_layer_and_reports_recovery_name(self) -> None:
        """核心漏洞防护：原层 surface 移入备份层后若写回失败，绝不删除备份层并提示备份层名。"""
        client = CopperGenesisFake()

        def fail_writeback_copy(params: dict):
            # 第 1 次 sel_copy_other 是复制到 xytd_smt_tmp_gtl；写回目标为 gtl 时模拟失败
            if params.get("target_layer") == "gtl":
                return "9", "writeback copy denied"
            return None

        client.fail_on["sel_copy_other"] = fail_writeback_copy
        notes: List[str] = []
        errors: List[str] = []

        count, attempted, failure = run_smooth_action(
            client, "JobX", "edit", ("gtl",), _req(smooth_mode="large"), notes, errors,
        )

        self.assertEqual(count, 1)
        self.assertTrue(attempted)
        self.assertIn("xytd_smt_bak_gtl", failure)
        self.assertTrue(any("xytd_smt_bak_gtl" in note for note in notes), notes)

        # 备份层必须完整保留，不得被 delete_layer 删除！
        deleted = [p["layer"] for name, p in client.commands if name == "delete_layer"]
        self.assertNotIn("xytd_smt_bak_gtl", deleted)
        self.assertIn("xytd_smt_bak_gtl", [layer.name for layer in client.layers])
        # 原层铜皮完好保存在备份层，原层走线与焊盘完好保留在原层
        self.assertEqual([f.get("tag") for f in client.features["xytd_smt_bak_gtl"]], ["gtl_surf"])
        gtl_tags = [f.get("tag") for f in client.features["gtl"]]
        self.assertIn("gtl_trace", gtl_tags)
        self.assertIn("gtl_pad", gtl_tags)

    def test_cleanup_or_unit_restore_failure_never_returns_ok_true(self) -> None:
        # 1) 删除临时/备份层失败 -> 服务返回 ok=False
        client1 = CopperGenesisFake(units="inch")
        client1.fail_on["delete_layer"] = lambda _p: ("8", "locked")
        res1 = CopperScriptService(client1, action="smooth_copper").run(_req())
        self.assertFalse(res1.ok)
        self.assertIn("收尾失败", res1.message)

        # 2) 单位恢复失败 -> 服务返回 ok=False
        client2 = CopperGenesisFake(units="inch")

        def fail_restore_inch(params: dict):
            if params.get("type") == "inch":
                return "7", "units locked"
            return None

        client2.fail_on["units"] = fail_restore_inch
        res2 = CopperScriptService(client2, action="smooth_copper").run(_req())
        self.assertFalse(res2.ok)
        self.assertIn("恢复 Genesis 单位", res2.message)

    def test_multi_layer_isolated_execution(self) -> None:
        client = CopperGenesisFake()
        notes: List[str] = []
        errors: List[str] = []

        count, attempted, failure = run_smooth_action(
            client, "JobX", "edit", ("gtl", "gbl"), _req(("gtl", "gbl"), smooth_mode="medium"), notes, errors,
        )

        self.assertEqual(failure, "")
        self.assertEqual(errors, [])
        self.assertEqual(count, 2)
        self.assertTrue(attempted)
        self.assertEqual(client.multi_layer_sel_ops, [])
        self.assertEqual(client.zero_selection_destructive_ops, [])
        self.assertIn("xytd_smt_tmp_gtl_contourized", [f.get("tag") for f in client.features["gtl"]])
        self.assertIn("xytd_smt_tmp_gbl_contourized", [f.get("tag") for f in client.features["gbl"]])
        remaining = {layer.name for layer in client.layers}
        for temp in ("xytd_smt_tmp_gtl", "xytd_smt_bak_gtl", "xytd_smt_tmp_gbl", "xytd_smt_bak_gbl"):
            self.assertNotIn(temp, remaining)


if __name__ == "__main__":
    unittest.main()
