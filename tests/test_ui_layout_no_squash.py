"""动态展开与窄窗防控件挤压回归测试。"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from xytd_cam.contracts import SmtBom
from xytd_cam.ui.tools.copper_script_window import CopperScriptWindow
from xytd_cam.ui.tools.fengbian_window import FengbianWindow
from xytd_cam.ui.tools.makedwg_smt_window import MakeDwgSmtWindow
from xytd_cam.ui.tools.makedwg_window import MakeDwgWindow
from xytd_cam.ui.previews.preview import _PreviewCopperScriptService, _PreviewFengbianService, _PreviewMockService
from xytd_cam.ui.widgets.theme_dialog import ThemeSettingsDialog
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class UiLayoutNoSquashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._widgets = []

    def tearDown(self) -> None:
        for widget in reversed(self._widgets):
            try:
                widget.close()
                widget.deleteLater()
            except RuntimeError:
                pass
        QApplication.processEvents()

    def _track(self, widget):
        self._widgets.append(widget)
        return widget

    def _assert_full_height(self, *controls):
        for control in controls:
            self.assertTrue(control.isVisible())
            self.assertGreaterEqual(control.height(), control.minimumSizeHint().height(), repr(control))
            self.assertGreaterEqual(control.height(), control.heightForWidth(control.width()), repr(control))

    def test_makedwg_smt_and_dwg_prevent_squashing_when_expanded(self):
        smt = self._track(MakeDwgSmtWindow(_PreviewMockService(frame_variant="smt")))
        smt.show(); QApplication.processEvents()
        smt._select_all_visible()
        smt._apply_bom(SmtBom(
            source="SMT.xlsx · BOM!A1:H10",
            rows=tuple(tuple(f"C{c}" for c in range(8)) for _ in range(10)),
        ))
        smt._on_confirm()
        self.assertTrue(smt.wait_for_idle())
        smt.validation_banner.set_banner("warn", "测试告警横幅，确认动态展开不压扁下方控件。")
        QApplication.processEvents()
        smt.resize(smt.minimumSize())
        QApplication.processEvents()
        self._assert_full_height(
            smt.bom_mode, *smt.bom_mode._buttons, smt.btn_preview,
            smt.frame_toggle, smt.frame_toggle._title, smt.frame_toggle._sub,
            smt.dir_card.path_input,
        )
        self.assertGreaterEqual(smt.layer_list.height(), 104)

        dwg = self._track(MakeDwgWindow(_PreviewMockService(frame_variant="dwg")))
        dwg.show(); QApplication.processEvents()
        dwg._select_board_layers()
        dwg._on_confirm()
        self.assertTrue(dwg.wait_for_idle())
        dwg.validation_banner.set_banner("warn", "配置读取失败提示。")
        QApplication.processEvents()
        dwg.resize(dwg.minimumSize())
        QApplication.processEvents()
        self._assert_full_height(
            dwg.outline_control, dwg.btn_preview, dwg.frame_toggle,
            dwg.frame_toggle._title, dwg.frame_toggle._sub,
        )
        self.assertGreaterEqual(dwg.layer_list.height(), 104)

    def test_narrow_windows_keep_controls_unclipped(self):
        mesh = self._track(CopperScriptWindow(_PreviewCopperScriptService("copper_to_mesh"), tool_id="copper_to_mesh"))
        mesh.show(); QApplication.processEvents()
        mesh.resize(mesh.minimumSize())
        QApplication.processEvents()
        self._assert_full_height(mesh.partial_hint_label, mesh.partial_select_button)
        self.assertGreaterEqual(mesh.width(), mesh.layout().minimumSize().width())

        theme_dlg = self._track(ThemeSettingsDialog())
        theme_dlg.show(); QApplication.processEvents()
        theme_dlg.resize(theme_dlg.minimumSize())
        QApplication.processEvents()
        self._assert_full_height(
            theme_dlg.btn_pick_color, theme_dlg.btn_prev, theme_dlg.btn_next, theme_dlg.hex_input,
            theme_dlg.fan, theme_dlg.preview, theme_dlg.perf_mode_row, *theme_dlg.surface_segment._buttons,
        )
        self.assertGreaterEqual(theme_dlg.btn_pick_color.width(), theme_dlg.btn_pick_color.minimumSizeHint().width())
        self.assertGreaterEqual(theme_dlg.fan.width(), theme_dlg.fan.minimumSizeHint().width())
        self.assertGreater(theme_dlg.preview.y(), theme_dlg.settings.geometry().bottom())
        self.assertEqual(theme_dlg.scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(theme_dlg.scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(theme_dlg.rect().contains(theme_dlg.btn_ok.geometry()))

        fb = self._track(FengbianWindow(_PreviewFengbianService("2l")))
        fb.show(); QApplication.processEvents()
        fb.resize(fb.minimumSize())
        QApplication.processEvents()
        self._assert_full_height(fb.btn_ok, fb.btn_cancel)
        self.assertGreaterEqual(fb.btn_ok.width(), fb.btn_ok.minimumSizeHint().width())


if __name__ == "__main__":
    unittest.main()
