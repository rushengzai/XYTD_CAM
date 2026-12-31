"""阻抗线调整的参数、选区复核、结果定位与刷新。"""

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.contracts import ImpedanceContext, ImpedancePlace, ImpedanceRequest, ImpedanceResult
from xytd_cam.ui.tools.impedance_window import ImpedanceWindow
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class ImpedanceWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        self.service = Mock()
        self.ctx = ImpedanceContext("job", "edit", "imp", "snapshot", 46, 4)
        self.win = ImpedanceWindow(self.service, self.ctx)
        self.addCleanup(self.win.close)

    def test_both_dimensions_must_be_positive_decimal_integers(self):
        w = self.win
        self.assertEqual((w.width_edit.text(), w.gap_edit.text()), ("0", "0"))
        self.assertFalse(w.btn_ok.isEnabled())
        w.width_edit.setText("55")
        for bad in ("", "0", "-1", "95.5", "1e2", "x"):
            w.gap_edit.setText(bad)
            self.assertFalse(w.btn_ok.isEnabled())
            w._on_run()
        self.service.run.assert_not_called()
        w.gap_edit.setText("95")
        self.assertTrue(w.btn_ok.isEnabled())
        self.assertIn("150 μm", w.status_label.text())

    def test_selection_change_requires_refresh_before_retry(self):
        w = self.win
        w.width_edit.setText("60")
        w.gap_edit.setText("100")
        self.service.run.side_effect = RuntimeError("选区已变化")
        w.btn_ok.click()
        self.assertTrue(w.wait_for_idle())
        self.assertEqual(w.feedback_banner.level, "danger")
        self.assertIn("刷新", w.status_label.text())
        w.width_edit.setText("61")
        w._on_run()
        self.service.run.assert_called_once_with(ImpedanceRequest("job", "edit", "imp", "snapshot", 60, 100))
        self.service.load_context.return_value = replace(self.ctx, selection="", selected_count=0)
        w.btn_refresh.click()
        self.assertTrue(w.wait_for_idle())
        self.assertFalse(w.btn_ok.isEnabled())
        self.service.load_context.return_value = ImpedanceContext("abc", "pcs", "other", "fresh", 35, 3)
        w.btn_refresh.click()
        self.assertTrue(w.wait_for_idle())
        self.assertEqual(w.current_step(), "pcs")
        self.assertIn("other", w.layer_label.text())
        self.assertIn("3 对", w.count_label.text())
        self.service.run.side_effect = None
        self.service.run.return_value = ImpedanceResult(True, "完成")
        w.btn_ok.click()
        self.assertTrue(w.wait_for_idle())
        self.service.run.assert_called_with(ImpedanceRequest("abc", "pcs", "other", "fresh", 61, 100))
        self.assertFalse(w.btn_ok.isEnabled())
        self.assertEqual(w.feedback_banner.level, "success")

    def test_locate_uses_exact_place_and_refresh_clears_old_places(self):
        w = self.win
        w.width_edit.setText("55")
        w.gap_edit.setText("95")
        places = (ImpedancePlace("job", "edit", "imp", 2., 1., "仅改线宽"),
                  ImpedancePlace("job", "edit", "imp", 10.123456, 3., "无法配对"))
        self.service.run.return_value = ImpedanceResult(True, "有两处需要复核", places)
        self.service.locate.return_value = "已定位"
        w.btn_ok.click()
        self.assertTrue(w.wait_for_idle())
        self.assertFalse(w.locations.isHidden())
        self.assertEqual(w.place_combo.count(), 2)
        w.place_combo.setCurrentIndex(1)
        self.assertEqual(w.reason_label.text(), "无法配对")
        w.btn_locate.click()
        self.assertTrue(w.wait_for_idle())
        self.service.locate.assert_called_once_with(places[1])
        self.assertFalse(w.btn_ok.isEnabled())
        self.service.load_context.return_value = self.ctx
        w.btn_refresh.click()
        self.assertTrue(w.wait_for_idle())
        self.assertTrue(w.locations.isHidden())
        self.assertEqual(w.place_combo.count(), 0)
        self.assertTrue(w.btn_ok.isEnabled())

    def test_refresh_failure_does_not_reuse_previous_selection(self):
        w = self.win
        w.width_edit.setText("55")
        w.gap_edit.setText("95")
        self.service.load_context.side_effect = RuntimeError("编辑页已切换")
        w.btn_refresh.click()
        self.assertTrue(w.wait_for_idle())
        self.assertIn("刷新失败", w.status_label.text())
        self.assertEqual(w.count_label.text(), "")
        w.width_edit.setText("60")
        w._on_run()
        self.service.run.assert_not_called()
