"""GBR 换料号隔离与单层涨缩锁定。"""

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from xytd_cam.contracts import GerberLayerOption, LayerMeta, OutputGerberContext
from xytd_cam.ui.tools.output_gerber_window import OutputGerberWindow
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class GerberWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def setUp(self):
        self.service = Mock()
        self.ctx = OutputGerberContext("a", "pnl", ("pnl", "orig", "edit"), (LayerMeta("gtl"),), "D:/A/", "A-")
        remembered = patch("xytd_cam.ui.widgets.export_widgets.load_remembered_job_dir", return_value="")
        remembered.start()
        self.addCleanup(remembered.stop)
        self.win = OutputGerberWindow(self.service, self.ctx)
        self.addCleanup(self.win.close)
        self.win.dir_card.set_auto_sort(False)
        self.win._toggle_select("gtl")

    def test_pin_one_to_one_then_unpin_follows_global_scale(self):
        win = self.win
        win._pin_scale_to_selected()
        win.x_scale_spin.setValue(0.9995)
        self.assertEqual(win.get_selected_options(), (GerberLayerOption("gtl"),))
        self.assertFalse(win._rows["gtl"]._scale_badge.isHidden())
        win._unpin_layer_scale("gtl")
        self.assertEqual(win.get_selected_options()[0].x_scale, 0.9995)

    def test_job_change_resets_settings_but_same_job_refresh_keeps_them(self):
        win = self.win
        win._toggle_mirror("gtl")
        win._toggle_polarity("gtl")
        win.x_scale_spin.setValue(0.9995)
        win._pin_scale_to_selected()
        win.netlist_toggle.set_checked(False)
        win.prefix_input.setText("custom-")
        win.prefix_input.textEdited.emit("custom-")
        win.suffix_input.setText(".art")
        self.service.load_context.return_value = replace(self.ctx, job="A")
        win._on_refresh()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.get_selected_options(), (GerberLayerOption("gtl", True, "negative", 0.9995),))
        self.assertEqual(win.prefix_input.text(), "custom-")
        self.service.load_context.return_value = replace(self.ctx, job="b", default_output_dir="D:/B/", default_prefix="B-")
        win._on_refresh()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(win.dir_card.output_dir(), "D:/B/")
        self.assertEqual(win.get_selected_options(), ())
        self.assertFalse(win._custom_scaled)
        self.assertTrue(win.netlist_toggle.is_checked())
        self.assertEqual((win.prefix_input.text(), win.suffix_input.text()), ("B-", ".gbr"))
        win._toggle_select("gtl")
        self.assertEqual(win.get_selected_options(), (GerberLayerOption("gtl"),))
