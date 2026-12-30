"""钻带 Step 跟随、异步刷新和清孔后的重发保护，全部使用本地模拟服务。"""

import os
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5 import sip
from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtTest import QTest

from xytd_cam.ui.theme import liquid_theme
from xytd_cam.contracts import LayerMeta, OutputDrlContext, OutputDrlResult
from xytd_cam.ui.tools.output_drl_window import OutputDrlWindow
from xytd_cam.ui.theme.tokens import MOTION, THEME_DARK, THEME_LIGHT
from xytd_cam.ui.dock.tool_skeleton_dialog import align_dialog_to_skeleton
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir

_ID = "复核编号 20261228-095300-abcdef012345"
_STOP = "【确认异常】图层 f01，T02 孔位错误\n删除重孔可能已修改工单，未回滚。\n" + _ID
_CONFIRM = "xytd_cam.ui.tools.output_drl_window.show_confirm_dialog"


class OutputDrlRetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(temp_dir())).resolve()
        cls.enterClassContext(patch.dict(os.environ, XYTD_THEME_PREFS_PATH=str(cls.root / "prefs.json"),
                                         XYTD_EXPORT_STATE_PATH=str(cls.root / "export.json"),
                                         XYTD_LOG_DIR=str(cls.root)))
        manager = liquid_theme._THEME_MANAGER
        if manager is not None and sip.isdeleted(manager):
            liquid_theme._THEME_MANAGER = None
        cls.app = ensure_qt_app()

    def context(self, step="edit", job="job", steps=("edit", "pnl")):
        return OutputDrlContext(job, step, steps, (LayerMeta("f01", "board", "drill"),), str(self.root))

    def setUp(self):
        self.enterContext(patch("xytd_cam.ui.widgets.base_dialog.bring_to_front"))
        self.enterContext(patch("xytd_cam.ui.widgets.base_dialog.apply_win10_window_chrome"))
        self.review = self.enterContext(patch("xytd_cam.ui.widgets.drl_review_dialog.show_drl_review"))
        self.service = Mock(spec=["load_context", "run", "run_confirmed_drill"])
        self.service.load_context.return_value = self.context()
        self.success = OutputDrlResult(True, str(self.root), ("f01.drl",), "【核验通过】")
        self.service.run.return_value = self.success
        self.box = box = OutputDrlWindow(self.service, self.context())
        self.addCleanup(self.app.processEvents)
        self.addCleanup(box.deleteLater)
        self.addCleanup(box.close)
        self.addCleanup(box.wait_for_idle)
        self.error = self.enterContext(patch.object(box, "show_error"))
        box.show()
        box._toggle_select("f01")  # 手选允许同工单刷新后保留，快捷选择则应失效。
        box.dir_card.path_input.setText(str(self.root))

    def refresh(self, context):
        self.service.load_context.return_value = context
        self.box.btn_refresh.click()
        self.assertTrue(self.box.wait_for_idle())
        self.service.load_context.assert_called_with()

    def run_once(self):
        previous = self.service.run.call_count
        self.box.btn_ok.click()
        self.assertTrue(self.box.wait_for_idle())
        self.assertEqual(self.service.run.call_count, previous + 1)
        return self.service.run.call_args.args[0]

    def assert_blocked(self):
        box = self.box
        self.assertFalse(box.btn_ok.isEnabled())
        self.assertTrue(box.btn_refresh.isEnabled())
        self.assertTrue(box.btn_review.isEnabled())
        before = self.service.run.call_count
        box.btn_ok.click()
        box._on_export()
        QTest.keyClick(box, Qt.Key_Return, Qt.ControlModifier)
        self.assertTrue(box.wait_for_idle())
        self.assertEqual(self.service.run.call_count, before)

    def test_unselected_step_tracks_active_page_and_only_user_choice_survives(self):
        box = self.box
        self.assertEqual(box.current_step(), "edit")
        self.refresh(self.context("pnl"))
        self.assertEqual(self.run_once().step, "pnl")
        self.refresh(self.context("edit"))
        self.assertEqual(box.current_step(), "edit")
        box.step_combo.setCurrentText("pnl")
        self.refresh(self.context("edit"))
        self.assertEqual(self.run_once().step, "pnl")
        self.refresh(self.context("edit", steps=("edit",)))
        self.assertEqual(box.current_step(), "edit")
        self.refresh(self.context("pnl"))
        box.step_combo.activated.emit(box.step_combo.currentIndex())
        self.refresh(self.context("edit"))
        self.assertEqual(box.current_step(), "pnl")
        self.refresh(self.context("edit", job="other"))
        self.assertEqual(box.current_step(), "edit")
        self.assertEqual(box.get_selected_layers(), ())

    def test_conflict_defaults_to_suggested_step_and_cancel_never_dispatches(self):
        service = Mock(drill_step_conflict=("edit", "pnl"))
        box = OutputDrlWindow(service, self.context())
        self.addCleanup(box.deleteLater)
        self.addCleanup(box.close)
        self.addCleanup(box.wait_for_idle)
        box.show()
        box._select_drill_layers()
        box.dir_card.path_input.setText(str(self.root))
        box.x_scale_spin.setValue(1.0001)
        self.assertEqual(box.current_step(), "pnl")
        self.assertIn("edit", box.validation_banner.label.text())
        self.assertIn("pnl", box.validation_banner.label.text())
        with patch(_CONFIRM, return_value=False) as prompt:
            box.btn_ok.click()
        prompt.assert_called_once()
        text = prompt.call_args.args[2]
        for detail in ("job", "edit", "导出 Step「pnl」", "打开并核实", "清孔不可撤销"):
            self.assertIn(detail, text)
        self.assertTrue(box.wait_for_idle())
        service.run.assert_not_called()
        service.run_confirmed_drill.assert_not_called()
        self.assertTrue(box.btn_ok.isEnabled())

    def test_conflict_shortcut_confirms_actual_manual_step_once_and_refresh_clears_warning(self):
        box = self.box
        self.service.drill_step_conflict = conflict = ("edit", "pnl")
        self.service.run_confirmed_drill.return_value = self.success
        context = self.context(steps=("edit", "pnl", "set"))
        self.refresh(context)
        self.assertEqual(box.current_step(), "pnl")
        box.step_combo.setCurrentText("set")
        self.refresh(context)

        def confirm(*args, **kwargs):
            self.assertIn("导出 Step「set」", args[2])
            box._on_export()
            box._on_refresh()
            return True

        self.app.processEvents()
        with patch(_CONFIRM, side_effect=confirm) as prompt:
            QTest.keyClick(box, Qt.Key_Return, Qt.ControlModifier)
            self.assertTrue(box.wait_for_idle())
        prompt.assert_called_once()
        self.service.run.assert_not_called()
        self.assertEqual(self.service.load_context.call_count, 2)
        self.service.run_confirmed_drill.assert_called_once()
        request, ticket = self.service.run_confirmed_drill.call_args.args
        self.assertIs(ticket, conflict)
        self.assertEqual((request.job, request.step, request.layers), ("job", "set", ("f01",)))
        self.service.drill_step_conflict = None
        self.refresh(self.context())
        self.assertTrue(box.validation_banner.isHidden())
        self.assertEqual(self.run_once().step, "edit")

    def test_confirmation_cannot_survive_changed_choice_or_replaced_conflict(self):
        box = self.box
        self.service.drill_step_conflict = ("edit", "pnl")
        self.refresh(self.context())

        def change_choice(*args, **kwargs):
            box.step_combo.setCurrentText("edit")
            return True

        def replace_conflict(*args, **kwargs):
            self.service.drill_step_conflict = tuple(["edit", "pnl"])
            return True

        for change in (change_choice, replace_conflict):
            with patch(_CONFIRM, side_effect=change) as prompt:
                box.btn_ok.click()
                prompt.assert_called_once()
                self.assertTrue(box.wait_for_idle())
        self.service.run.assert_not_called()
        self.service.run_confirmed_drill.assert_not_called()

    def test_conflict_only_clears_after_the_proxy_verifies_the_target(self):
        self.service.drill_step_conflict = ("edit", "pnl")
        self.refresh(self.context())

        def verified(request, conflict):
            self.service.drill_step_conflict = None
            return self.success

        self.service.run_confirmed_drill.side_effect = verified
        with patch(_CONFIRM, return_value=True) as prompt:
            self.box.btn_ok.click()
            self.assertTrue(self.box.wait_for_idle())
            self.assertTrue(self.box.validation_banner.isHidden())
            self.assertEqual(self.run_once().step, "pnl")
        prompt.assert_called_once()
        self.service.run_confirmed_drill.assert_called_once()

    def test_refresh_blocks_reentry_through_context_and_selection_replacement(self):
        box = self.box
        gate = Event()
        self.addCleanup(gate.set)

        def load():
            gate.wait(5)
            return self.context("pnl", job="other")

        self.service.load_context.side_effect = load
        original = box._set_busy
        observed = []

        def submit_when_released(busy, text=""):
            original(busy, text)
            if not busy and not text:
                observed.append((box._context.job, box.get_selected_layers(), box.btn_ok.isEnabled()))
                box._on_export()

        with patch.object(box, "_set_busy", side_effect=submit_when_released):
            box.btn_refresh.click()
            self.assertFalse(box.btn_refresh.isEnabled())
            self.assertFalse(box.btn_ok.isEnabled())
            box._on_refresh()
            box._on_export()
            gate.set()
            self.assertTrue(box.wait_for_idle())
        self.assertEqual(observed, [("other", ("f01",), False)])
        self.assertEqual(box.get_selected_layers(), ())
        self.service.load_context.assert_called_once_with()
        self.service.run.assert_not_called()

    def test_post_clear_failure_stays_locked_after_review_or_edits_until_refresh(self):
        box = self.box
        self.service.run.return_value = OutputDrlResult(False, message=_STOP)
        self.run_once()
        self.error.assert_called_once_with("导出失败", _STOP)
        self.assertIn("先复核，确认现场后刷新再导出", box.validation_banner.label.text())
        self.assertEqual(box.btn_review.text(), "复核本批")
        box.btn_review.click()
        self.review.assert_called_once_with(box, _STOP)
        self.assert_blocked()
        box._clear_selection()
        box._toggle_select("f01")
        box.x_scale_spin.setValue(1.0003)
        box.step_combo.setCurrentText("pnl")
        self.assert_blocked()
        self.service.load_context.side_effect = RuntimeError("未能读取新矩阵")
        box.btn_refresh.click()
        self.assertTrue(box.wait_for_idle())
        self.assertIn("未能读取新矩阵", box.status_label.toolTip())
        box.btn_review.click()
        self.review.assert_called_with(box, _STOP)
        self.assert_blocked()
        self.service.load_context.side_effect = None
        self.refresh(self.context("edit"))
        self.service.run.assert_called_once()
        box.btn_review.click()
        self.review.assert_called_with(box, "")
        self.service.run.return_value = self.success
        self.assertEqual(self.run_once().step, "pnl")
        self.assertTrue(box.btn_ok.isEnabled())

    def test_export_cannot_reenter_and_warning_is_reachable_on_short_screen(self):
        box = self.box
        area = QRect(0, 0, 960, 520)
        screen = SimpleNamespace(availableGeometry=lambda: area, devicePixelRatio=lambda: 1.0)
        ball = SimpleNamespace(isVisible=lambda: False)
        dock = SimpleNamespace(isVisible=lambda: False, _target_screen=lambda: screen, floating_ball=ball)
        align_dialog_to_skeleton(box, None, dock)
        gate = Event()
        self.addCleanup(gate.set)

        def delayed_failure(_request):
            gate.wait(5)
            return OutputDrlResult(False, message=_STOP)

        self.service.run.side_effect = delayed_failure
        box.btn_ok.click()
        for button in (box.btn_review, box.btn_refresh, box.btn_ok):
            self.assertFalse(button.isEnabled())
            button.click()
        box._on_export()
        box._on_refresh()
        QTest.keyClick(box, Qt.Key_Return, Qt.ControlModifier)
        gate.set()
        self.assertTrue(box.wait_for_idle())
        self.service.run.assert_called_once()
        self.service.load_context.assert_not_called()
        self.review.assert_not_called()
        manager = liquid_theme.get_theme_manager()
        self.addCleanup(manager.apply_theme, manager.current_theme, persist=False)
        for theme in (THEME_LIGHT, THEME_DARK):
            manager.apply_theme(theme, persist=False)
            QTest.qWait(MOTION.normal + 50)
            self.assert_blocked()
            for control in (box.validation_banner.label, box.btn_review, box.btn_refresh, box.btn_ok):
                self.assertTrue(control.isVisible())
                self.assertTrue(area.contains(QRect(control.mapToGlobal(QPoint()), control.size())))
                self.assertTrue(control.visibleRegion().boundingRect().contains(control.rect()))

    def test_preflight_and_occupied_plus_layer_allow_parameter_correction(self):
        box = self.box
        text = "【待人工复核】导出前预检未通过（未执行删除重孔，工单未修改）\n" + _ID
        self.service.run.return_value = OutputDrlResult(False, message=text)
        self.run_once()
        box.btn_review.click()
        self.review.assert_called_once_with(box, text)
        box.x_scale_spin.setValue(1.0002)
        self.service.run.return_value = OutputDrlResult(False, message="临时层名已被占用：f01+++。")
        self.assertEqual(self.run_once().x_scale, 1.0002)
        self.assertIn("删除+++层", box.validation_banner.label.text())
        self.assertIn("预览", box.validation_banner.label.text())
        box.btn_review.click()
        self.review.assert_called_with(box, "")
        self.service.run.return_value = self.success
        self.run_once()
        self.run_once()
        self.service.load_context.assert_not_called()

    def test_stale_loading_record_exception_and_unconfirmed_delivery_require_refresh(self):
        self.service.load_context.side_effect = RuntimeError("刷新失败")
        self.box.btn_refresh.click()
        self.assertTrue(self.box.wait_for_idle())
        self.assert_blocked()
        self.service.load_context.side_effect = None
        self.service.run.side_effect = [
            RuntimeError("当前编辑页已变化，操作未派发，请刷新。"),
            OutputDrlResult(False, message="结果未知"),
            OutputDrlResult(False, str(self.root), ("f01.drl",), "收尾失败"),
            OutputDrlResult(True, message="未确认清单"),
        ]
        for _ in range(4):
            self.refresh(self.context("pnl"))
            self.run_once()
            self.assert_blocked()
