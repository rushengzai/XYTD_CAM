"""单只处理铜皮/DFM 共享窗体（CopperScriptWindow）离屏单测。"""

from __future__ import annotations

import os
import unittest
from dataclasses import replace
from typing import List, Optional
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QCheckBox, QFrame, QLineEdit, QMessageBox

from xytd_cam.modules.copper_common import TOOL_DEFS
from xytd_cam.ui.base_dialog import LayerSelectCard, SegmentedControl, ToggleOptionRow
from xytd_cam.ui.contracts import COPPER_TOOLS, CopperContext, CopperRequest, CopperResult, LayerMeta
from xytd_cam.ui.copper_script_window import COPPER_WINDOW_DEFS, CopperScriptWindow
from xytd_cam.ui.liquid_theme import get_theme_manager
from xytd_cam.ui.tokens import THEME_DARK, THEME_LIGHT, get_active_theme
from xytd_cam.ui.window_utils import ensure_qt_app


def _make_context(
    *,
    job: str = "JobA",
    step: str = "edit",
    steps=("orig", "edit", "pnl"),
    copper_layers=("z_top", "a_mid", "m_bot"),
    work_layer: str = "z_top",
    error_message: str = "",
) -> CopperContext:
    metas = (
        LayerMeta("z_top", "board", "signal", "top"),
        LayerMeta("a_mid", "board", "mixed", "inner"),
        LayerMeta("m_bot", "board", "signal", "bottom"),
        LayerMeta("gts", "board", "solder_mask", "top"),
    )
    return CopperContext(
        job=job,
        step=step,
        steps=tuple(steps),
        layers=metas,
        work_layer=work_layer,
        copper_layers=tuple(copper_layers),
        error_message=error_message,
    )


class _StubCopperService:
    """带 action 属性的轻量本地桩服务。"""

    def __init__(self, action: str, context: Optional[CopperContext] = None) -> None:
        self.action = action
        self.next_context = context or _make_context()
        self.load_calls: List[Optional[str]] = []
        self.run_requests: List[CopperRequest] = []
        self.run_result: CopperResult = CopperResult(True, "处理完成（已清理临时层：tmp_1）", action=action)
        self.load_error: Optional[Exception] = None
        self.run_error: Optional[Exception] = None

    def load_context(self, step: Optional[str] = None) -> CopperContext:
        self.load_calls.append(step)
        if self.load_error is not None:
            raise self.load_error
        return self.next_context

    def run(self, request: CopperRequest) -> CopperResult:
        self.run_requests.append(request)
        if self.run_error is not None:
            raise self.run_error
        return self.run_result


class _RpcProxyWithoutAction:
    """模拟无 action 属性的 RPC 代理对象。"""

    def __init__(self, context: Optional[CopperContext] = None) -> None:
        self.next_context = context or _make_context()
        self.run_requests: List[CopperRequest] = []

    def load_context(self, step: Optional[str] = None) -> CopperContext:
        return self.next_context

    def run(self, request: CopperRequest) -> CopperResult:
        self.run_requests.append(request)
        return CopperResult(True, "RPC 执行完成", action=request.action)


class CopperScriptWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def _open_window(
        self,
        tool_id: str,
        *,
        service: Optional[object] = None,
        context: Optional[CopperContext] = None,
        explicit_tool_id: bool = True,
    ) -> CopperScriptWindow:
        ctx = context if context is not None else _make_context()
        svc = service if service is not None else _StubCopperService(tool_id, ctx)
        kwargs = {"tool_id": tool_id} if explicit_tool_id else {}
        win = CopperScriptWindow(svc, ctx, **kwargs)
        self.addCleanup(win.close)
        return win

    def test_all_eight_tools_instantiate_and_follow_design_rules(self) -> None:
        self.assertEqual(set(COPPER_WINDOW_DEFS.keys()), set(COPPER_TOOLS))

        for tool_id in COPPER_TOOLS:
            with self.subTest(tool_id=tool_id):
                # 1) RPC 风格无 action 属性的代理对象 + 显式 tool_id
                proxy = _RpcProxyWithoutAction(_make_context())
                win = self._open_window(tool_id, service=proxy, explicit_tool_id=True)
                self.assertEqual(win.tool_id, tool_id)
                self.assertFalse(hasattr(win, "work_combo"))
                self.assertFalse(hasattr(win, "_build_work_row"))
                self.assertFalse(win.testAttribute(Qt.WA_TranslucentBackground))

                # 互转按 Genesis 实时工作层选区执行，无板层勾选列表；其余工具默认全不勾选
                self.assertEqual(win._selected_layers(), ())
                selection_only = tool_id in ("copper_to_mesh", "mesh_to_copper")
                if selection_only:
                    self.assertTrue(win.btn_ok.isEnabled())
                    self.assertIsNone(win.count_label)
                else:
                    self.assertFalse(win.btn_ok.isEnabled())
                    self.assertEqual(win.count_label.text(), "已选 0 / 3 层")

                # 无原生 QCheckBox，有 help_badge；仅非互转工具有 LayerSelectCard
                self.assertEqual(win.findChildren(QCheckBox), [])
                self.assertEqual(len(win.findChildren(LayerSelectCard)), 0 if selection_only else 1)
                self.assertIsNotNone(win.help_badge)
                self.assertTrue(bool(win.help_badge.toolTip().strip()))

                # 严禁嵌套 card=True
                card_frames = [f for f in win.findChildren(QFrame) if f.property("card") is True]
                self.assertEqual(len(card_frames), 1 if selection_only else 2)
                for frame in card_frames:
                    parent = frame.parentWidget()
                    while parent is not None:
                        self.assertIsNot(parent.property("card"), True, f"{tool_id} 存在嵌套 card=True")
                        parent = parent.parentWidget()

                # 精确参数控件核对
                if tool_id == "linear_separate":
                    self.assertIsNotNone(win.suffix_edit)
                    self.assertEqual(win.suffix_edit.text(), "_cu")
                    self.assertIsNone(win.outline_toggle)
                    self.assertIsNone(win.mode_control)
                elif tool_id == "surface_separate":
                    self.assertIsNotNone(win.suffix_edit)
                    self.assertEqual(win.suffix_edit.text(), "_cu")
                    self.assertIsInstance(win.outline_toggle, ToggleOptionRow)
                    self.assertFalse(win.outline_toggle.is_checked())
                elif tool_id == "copper_to_mesh":
                    self.assertIsNone(win.mode_control)
                    self.assertIsNotNone(win.partial_hint_label)
                    self.assertFalse(win.partial_hint_label.isHidden())
                    self.assertEqual(win.grid_width_edit.text(), "200")
                    self.assertEqual(win.grid_spacing_edit.text(), "400")
                    self.assertIsNone(win.hole_threshold_edit)
                elif tool_id == "mesh_to_copper":
                    self.assertIsNone(win.mode_control)
                    self.assertIsNotNone(win.partial_hint_label)
                    self.assertFalse(win.partial_hint_label.isHidden())
                    self.assertEqual(win.hole_threshold_edit.text(), "500")
                    self.assertIsNone(win.grid_width_edit)
                elif tool_id == "fill_gap":
                    self.assertEqual(win.gap_size_edit.text(), "100")
                elif tool_id == "teardrop":
                    self.assertEqual(win.tear_copper_edit.text(), "100")
                    self.assertEqual(win.tear_hole_edit.text(), "100")
                elif tool_id == "chamfer":
                    self.assertIsNotNone(win.chamfer_radius_edit)
                    self.assertEqual(win.chamfer_radius_edit.text(), "300")
                    self.assertIn("倒角角度", win.chamfer_radius_edit.toolTip())
                    self.assertIn("pp_optimal_radius", win.chamfer_radius_edit.toolTip())
                elif tool_id == "smooth_copper":
                    self.assertIsInstance(win.smooth_mode_control, SegmentedControl)
                    self.assertEqual(win.smooth_mode_control.currentData(), "small")

                # 2) 通过 service.action 自动解析
                svc = _StubCopperService(tool_id, _make_context())
                win_auto = self._open_window(tool_id, service=svc, explicit_tool_id=False)
                self.assertEqual(win_auto.tool_id, tool_id)

    def test_metadata_and_blank_parameters_match_service_and_rpc_defaults(self) -> None:
        for action in COPPER_TOOLS:
            with self.subTest(action=action):
                win = self._open_window(action)
                for field in ("title", "kind", "modes"):
                    self.assertEqual(COPPER_WINDOW_DEFS[action][field], TOOL_DEFS[action][field])
                self.assertIn(TOOL_DEFS[action]["title"], win.windowTitle())
                if action in ("copper_to_mesh", "mesh_to_copper"):
                    self.assertIsNone(win.count_label)
                    self.assertIsNone(win.mode_control)
                    expected = CopperRequest("JobA", "edit", action, mode="partial", work_layer="", layers=())
                else:
                    expected = CopperRequest("JobA", "edit", action, work_layer="z_top", layers=("z_top",))
                self.assertEqual(win._build_request(expected.layers), expected)
                for edit in win._param_card.findChildren(QLineEdit):
                    edit.setText("  ")
                self.assertEqual(win._build_request(expected.layers), expected)

    def test_unknown_or_missing_tool_id_raises_value_error(self) -> None:
        proxy = _RpcProxyWithoutAction(_make_context())
        with self.assertRaises(ValueError):
            CopperScriptWindow(proxy, _make_context())
        with self.assertRaises(ValueError):
            CopperScriptWindow(proxy, _make_context(), tool_id="not_a_copper_tool")

    def test_selection_preserves_matrix_order_and_runs_without_confirmation(self) -> None:
        svc = _StubCopperService("surface_separate")
        win = self._open_window("surface_separate", service=svc)

        # 全选与清空
        win._select_all()
        self.assertEqual(win._selected_layers(), ("z_top", "a_mid", "m_bot"))
        self.assertEqual(win.count_label.text(), "已选 3 / 3 层")
        win._clear_selection()
        self.assertEqual(win._selected_layers(), ())
        self.assertFalse(win.btn_ok.isEnabled())

        # 按非矩阵序勾选，提交时仍严格保持矩阵原序（非字母序）
        win._on_toggle_layer("m_bot")
        win._on_toggle_layer("z_top")
        self.assertEqual(win._selected_layers(), ("z_top", "m_bot"))

        win.suffix_edit.setText("_s")
        win.outline_toggle.set_checked(True)

        with patch.object(QMessageBox, "question") as question:
            win._on_run()
            self.assertTrue(win.wait_for_idle())
            question.assert_not_called()

        self.assertEqual(len(svc.run_requests), 1)
        req = svc.run_requests[0]
        self.assertEqual(req.action, "surface_separate")
        self.assertEqual(req.layers, ("z_top", "m_bot"))
        self.assertEqual(req.suffix, "_s")
        self.assertTrue(req.outline)
        self.assertEqual(req.mode, "whole")

    def test_step_change_keeps_valid_selection_and_job_change_clears_selection(self) -> None:
        ctx = _make_context(job="JobA", step="edit", copper_layers=("z_top", "a_mid", "m_bot"), work_layer="z_top")
        svc = _StubCopperService("fill_gap", ctx)
        win = self._open_window("fill_gap", service=svc, context=ctx)

        win._on_toggle_layer("z_top")
        win._on_toggle_layer("a_mid")

        # 同料号切 Step：仅保留仍存在的层，新增层不自动勾
        svc.next_context = replace(
            ctx,
            step="pnl",
            copper_layers=("z_top", "m_bot", "new_l4"),
            work_layer="m_bot",
        )
        win.step_combo.setCurrentText("pnl")
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._selected_layers(), ("z_top",))
        self.assertFalse(win._rows["new_l4"].is_checked())

        # 换料号刷新：即使存在同名层也必须自动清空勾选
        svc.next_context = replace(
            ctx,
            job="JobB",
            step="edit",
            copper_layers=("z_top", "m_bot"),
            work_layer="z_top",
        )
        win._on_refresh()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win._context.job, "JobB")
        self.assertEqual(win._selected_layers(), ())
        self.assertFalse(win._rows["z_top"].is_checked())
        self.assertFalse(win.btn_ok.isEnabled())

    def test_mesh_interchange_runs_from_live_genesis_selection_even_when_cached_work_layer_empty(self) -> None:
        # 1) copper_to_mesh：无板层列表，即使打开时未缓存 work_layer 也可点确定与连续框选
        empty_work_ctx = _make_context(work_layer="")
        svc_c2m = _StubCopperService("copper_to_mesh", empty_work_ctx)
        win_c2m = self._open_window("copper_to_mesh", service=svc_c2m, context=empty_work_ctx)
        self.assertIsNone(win_c2m.count_label)
        self.assertIsNone(win_c2m.mode_control)
        self.assertFalse(win_c2m.partial_hint_label.isHidden())
        self.assertIn("Genesis", win_c2m.partial_hint_label.text())
        self.assertNotIn("GenFlex", win_c2m.partial_hint_label.text())
        win_c2m._set_busy(False)
        self.assertTrue(win_c2m.btn_ok.isEnabled())
        self.assertTrue(win_c2m.partial_select_button.isEnabled())

        win_c2m.grid_width_edit.setText("150")
        win_c2m.grid_spacing_edit.setText("350")
        win_c2m._on_run()
        self.assertTrue(win_c2m.wait_for_idle())
        self.assertEqual(len(svc_c2m.run_requests), 1)
        req_c2m = svc_c2m.run_requests[0]
        self.assertEqual(req_c2m.mode, "partial")
        self.assertEqual(req_c2m.layers, ())
        self.assertEqual(req_c2m.work_layer, "")
        self.assertEqual(req_c2m.grid_width, "150")
        self.assertEqual(req_c2m.grid_spacing, "350")

        # 2) mesh_to_copper
        svc_m2c = _StubCopperService("mesh_to_copper")
        win_m2c = self._open_window("mesh_to_copper", service=svc_m2c)
        self.assertIsNone(win_m2c.count_label)
        self.assertIsNone(win_m2c.mode_control)
        win_m2c.hole_threshold_edit.setText("650")
        win_m2c._on_run()
        self.assertTrue(win_m2c.wait_for_idle())
        self.assertEqual(len(svc_m2c.run_requests), 1)
        req_m2c = svc_m2c.run_requests[0]
        self.assertEqual(req_m2c.mode, "partial")
        self.assertEqual(req_m2c.layers, ())
        self.assertEqual(req_m2c.work_layer, "")
        self.assertEqual(req_m2c.hole_threshold, "650")

    def test_dfm_parameter_propagation(self) -> None:
        svc_gap = _StubCopperService("fill_gap")
        win_gap = self._open_window("fill_gap", service=svc_gap)
        win_gap._on_toggle_layer("m_bot")
        win_gap.gap_size_edit.setText("125")
        win_gap._on_run()
        self.assertTrue(win_gap.wait_for_idle())
        self.assertEqual(svc_gap.run_requests[0].gap_size, "125")

        svc_td = _StubCopperService("teardrop")
        win_td = self._open_window("teardrop", service=svc_td)
        win_td._on_toggle_layer("z_top")
        win_td.tear_copper_edit.setText("120")
        win_td.tear_hole_edit.setText("80")
        win_td._on_run()
        self.assertTrue(win_td.wait_for_idle())
        self.assertEqual(svc_td.run_requests[0].teardrop_copper, "120")
        self.assertEqual(svc_td.run_requests[0].teardrop_hole, "80")

        svc_ch = _StubCopperService("chamfer")
        win_ch = self._open_window("chamfer", service=svc_ch)
        win_ch._on_toggle_layer("z_top")
        win_ch.chamfer_radius_edit.setText("420")
        win_ch._on_run()
        self.assertTrue(win_ch.wait_for_idle())
        self.assertEqual(svc_ch.run_requests[0].chamfer_radius, "420")

        svc_sm = _StubCopperService("smooth_copper")
        win_sm = self._open_window("smooth_copper", service=svc_sm)
        win_sm._on_toggle_layer("z_top")
        for mode in ("medium", "large", "small"):
            win_sm.smooth_mode_control.setCurrentData(mode, animate=False)
            win_sm._on_run()
            self.assertTrue(win_sm.wait_for_idle())
        self.assertEqual([req.smooth_mode for req in svc_sm.run_requests], ["medium", "large", "small"])

    def test_result_feedback_does_not_duplicate_cleanup_notes_and_errors_call_show_error(self) -> None:
        svc = _StubCopperService("linear_separate")
        svc.run_result = CopperResult(
            True,
            "已完成线性铜皮分离（1 层）\n已清理临时层：xytd_tmp",
            action="linear_separate",
            cleanup_notes=("已清理临时层：xytd_tmp",),
        )
        win = self._open_window("linear_separate", service=svc)
        win._on_toggle_layer("z_top")
        win._on_run()
        self.assertTrue(win.wait_for_idle())
        # 底栏仅展示首行摘要，完整 Tooltip 也不重复拼接 cleanup_notes
        self.assertEqual(win.status_label.text(), "已完成线性铜皮分离（1 层）")
        self.assertEqual(win.status_label.toolTip().count("已清理临时层：xytd_tmp"), 1)

        # 失败返回调用 show_error 且不重复拼接 cleanup_notes
        svc.run_result = CopperResult(
            False,
            "输出层已存在：z_top_cu\n已清理临时层：xytd_tmp",
            action="linear_separate",
            cleanup_notes=("已清理临时层：xytd_tmp",),
        )
        with patch.object(win, "show_error") as err:
            win._on_run()
            self.assertTrue(win.wait_for_idle())
        err.assert_called_once()
        self.assertEqual(err.call_args.args[0], "分离线性铜皮失败")
        self.assertEqual(err.call_args.args[1].count("已清理临时层：xytd_tmp"), 1)
        self.assertIn("输出层已存在", win.status_label.text())

        # 异常分支调用 show_error
        svc.run_error = RuntimeError("Genesis 通信中断")
        with patch.object(win, "show_error") as err:
            win._on_run()
            self.assertTrue(win.wait_for_idle())
        err.assert_called_once()
        self.assertEqual(err.call_args.args[0], "分离线性铜皮失败")
        self.assertIn("Genesis 通信中断", err.call_args.args[1])

    def test_light_and_dark_theme_switch_at_minimum_size(self) -> None:
        manager = get_theme_manager()
        self.addCleanup(manager.apply_theme, get_active_theme(), persist=False)

        for tool_id in ("copper_to_mesh", "chamfer", "smooth_copper"):
            with self.subTest(tool_id=tool_id):
                win = self._open_window(tool_id)
                if win.mode_control is not None:
                    win.mode_control.setCurrentData("partial", animate=False)
                win.resize(win.minimumSize())
                win.show()

                for theme in (THEME_LIGHT, THEME_DARK):
                    manager.apply_theme(theme, persist=False)
                    self.app.processEvents()
                    if win.layer_list is None:
                        self.assertFalse(win.partial_hint_label.isHidden())
                    else:
                        self.assertEqual(win.layer_list.horizontalScrollBar().maximum(), 0)
                        self.assertGreaterEqual(
                            win.count_label.width(),
                            win.count_label.fontMetrics().horizontalAdvance(win.count_label.text()),
                        )


if __name__ == "__main__":
    unittest.main()
