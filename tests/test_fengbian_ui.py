"""封边弹窗交互回归，使用独立层对和记录请求的离线服务。"""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtGui import QScreen
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QLabel, QPushButton

from xytd_cam.contracts import (
    FENGBIAN_TITLES,
    FengbianContext,
    FengbianLayerStatus,
    FengbianRequest,
    FengbianResult,
)
from xytd_cam.ui.tools.fengbian_window import FengbianWindow
from xytd_cam.ui.theme.tokens import COLORS, get_active_theme, module_version, set_active_theme
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class _Service:
    def __init__(self, mode):
        self.mode = mode
        self.requests = []
        self.pairs = (
            FengbianLayerStatus("t", "t++", "gtl"),
            FengbianLayerStatus("2", "2++", "l2"),
            FengbianLayerStatus("3", "3++", "l3"),
            FengbianLayerStatus("4", "4++", "l4", False, False),
            FengbianLayerStatus("6", "6++", "l6"),
            FengbianLayerStatus("b", "b++", "gbl"),
        )

    def list_steps(self, job):
        return ("pnl", "pnl2", "set")

    def load_context(self, step=None):
        step = step or ("set" if self.mode == "set" else "pnl")
        return FengbianContext("job42", step, self.mode, FENGBIAN_TITLES[self.mode], self.pairs)

    def run(self, request):
        self.requests.append(request)
        return FengbianResult(True, self.mode, message="封边成功")


class FengbianUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ensure_qt_app()

    def _open(self, mode):
        self.service = _Service(mode)
        win = FengbianWindow(self.service)
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        self.addCleanup(win.wait_for_idle)
        win.show()
        self.app.processEvents()
        return win

    def _button(self, win, text):
        matches = [btn for btn in win.findChildren(QPushButton) if btn.text() == text]
        self.assertEqual(len(matches), 1, text)
        return matches[0]

    def _assert_same_rows(self, win, before):
        self.app.processEvents()
        self.assertEqual(tuple(win.layer_rows), tuple(before))
        for name, row in before.items():
            self.assertIs(win.layer_rows[name], row)

    def _assert_empty_blocked(self, win):
        self.assertTrue(win.btn_ok.isEnabled())
        win.btn_ok.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(self.service.requests, [])
        self.assertEqual(win.notice_banner.level, "danger")
        self.assertTrue(win.notice_banner.label.text())

    def _submit(self, win, expected):
        win.btn_ok.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual(self.service.requests, [expected])
        self.assertEqual(win.result_text.text(), "封边成功")
        self.assertTrue(win._result_reveal.is_revealed())

    def test_modes_versions_skipped_pairs_and_live_themes(self):
        self.addCleanup(set_active_theme, get_active_theme())
        for mode in ("pnl", "mesh_pnl", "vent_pnl", "complex", "set"):
            with self.subTest(mode=mode):
                win = self._open(mode)
                self.assertIn(module_version(f"fengbian_{mode}"), win.windowTitle())
                self.assertTrue(win.step_combo.isVisible())
                self.assertTrue(win.btn_refresh.isVisible())
                self.assertTrue(win.btn_ok.isEnabled())
                if mode in ("pnl", "mesh_pnl", "set"):
                    self.assertTrue(win._btn_toggle_skipped.isVisible())
                    self.assertFalse(win._skipped_reveal.is_revealed())
                    win._btn_toggle_skipped.click()
                    self.assertTrue(win._skipped_reveal.is_revealed())
                else:
                    self.assertEqual(tuple(win.layer_rows), ("t", "2", "3", "6", "b"))
                    expected = ("排气槽线宽 8 mm / 线距 10 mm · 已选 0 / 5 层" if mode == "vent_pnl"
                                else "逐层独立样式 · 已选 0 / 5 层（未选层跳过）")
                    self.assertEqual(win.notice_banner.label.text(), expected)
                for theme in ("dark", "light"):
                    set_active_theme(theme)
                    win.on_theme_changed(theme)
                    self.app.processEvents()
                    arrows = [lbl for lbl in win.findChildren(QLabel) if lbl.text() == "→"]
                    self.assertTrue(arrows)
                    for arrow in arrows:
                        self.assertIn(COLORS.brand_fg, arrow.styleSheet())
                win.close()

    def test_ten_pairs_fit_large_viewport_and_scroll_in_short_viewport(self):
        for height in (900, 520):
            area = QRect(0, 0, 1600 if height == 900 else 960, height)
            with patch.object(QScreen, "availableGeometry", lambda screen: area), \
                    patch("xytd_cam.ui.theme.window_effects._PERFORMANCE_MODE", True):
                for mode in ("mesh_pnl", "vent_pnl", "complex"):
                    with self.subTest(height=height, mode=mode):
                        win = self._open(mode)
                        visible = 4 if mode == "mesh_pnl" else 10
                        self.service.pairs = tuple(
                            FengbianLayerStatus(str(i), f"{i}++", f"l{i}", i <= visible, i <= visible)
                            for i in range(1, 11)
                        )
                        win.btn_refresh.click()
                        self.assertTrue(win.wait_for_idle())
                        if mode == "mesh_pnl":
                            win._btn_toggle_skipped.click()
                        elif mode == "complex":
                            self._button(win, "全部排气槽").click()
                        self.app.processEvents()
                        self.assertLessEqual(win.height(), height)
                        self.assertEqual(win._scroll.horizontalScrollBar().maximum(), 0)
                        self.assertEqual(win._scroll.verticalScrollBar().maximum() > 0, height == 520)
                        win.close()

    def test_partial_pair_blocks_even_when_other_layers_are_ready(self):
        for mode in ("vent_pnl", "complex"):
            with self.subTest(mode=mode):
                win = self._open(mode)
                self.service.pairs = (replace(self.service.pairs[0], target_exists=False), *self.service.pairs[1:])
                win.btn_refresh.click()
                self.assertTrue(win.wait_for_idle())
                self.assertNotIn("t", win.layer_rows)
                self.assertFalse(win.btn_ok.isEnabled())
                self.assertEqual(win.notice_banner.level, "danger")
                self.assertIn("gtl", win.notice_banner.label.text())
                win._on_confirm()
                self.assertFalse(self.service.requests)

    def test_vent_manual_and_bulk_actions_keep_rows_and_submit_only_checked(self):
        win = self._open("vent_pnl")
        rows = win.layer_rows.copy()
        self.assertTrue(win.selected_only.is_checked())
        self.assertFalse(any(row.checkbox.isChecked() for row in rows.values()))
        self.assertEqual([row.angle_control.currentData() for row in rows.values()], ["45", "45", "45", "135", "135"])
        self._assert_empty_blocked(win)
        for text, checked in (("全选", True), ("全不选", False)):
            self._button(win, text).click()
            self._assert_same_rows(win, rows)
            self.assertTrue(all(row.checkbox.isChecked() == checked for row in rows.values()))
        for angle in ("135", "45"):
            self._button(win, f"全部 {angle}°").click()
            self._assert_same_rows(win, rows)
            self.assertTrue(all(row.angle_control.currentData() == angle for row in rows.values()))
        rows["t"].checkbox.click()
        rows["2"].checkbox.click()
        rows["t"].angle_control.setCurrentData("135")
        self._assert_same_rows(win, rows)
        self.assertNotEqual(win.notice_banner.level, "danger")
        win.btn_refresh.click()
        self.assertTrue(win.wait_for_idle())
        self.assertEqual([name for name, row in win.layer_rows.items() if row.checkbox.isChecked()], ["t", "2"])
        self.assertEqual(win.layer_rows["t"].angle_control.currentData(), "135")
        self.assertEqual(win.layer_rows["b"].angle_control.currentData(), "45")
        self._submit(win, FengbianRequest(
            "job42", "pnl", "vent_pnl", fill_angles=(("gtl", "135"), ("l2", "45")), only_selected=True,
        ))

    def test_vent_toggle_keeps_manual_selection_and_all_mode_includes_every_active_layer(self):
        win = self._open("vent_pnl")
        rows = win.layer_rows.copy()
        rows["b"].checkbox.click()
        rows["b"].angle_control.setCurrentData("45")
        for manual in (False, True, False):
            QTest.mouseClick(win.selected_only, Qt.LeftButton)
            self._assert_same_rows(win, rows)
            self.assertEqual(win.selected_only.is_checked(), manual)
            summary = "已选 1 / 5 层" if manual else "全部 5 层"
            self.assertEqual(win.notice_banner.label.text(), f"排气槽线宽 8 mm / 线距 10 mm · {summary}")
            for text in ("全选", "全不选"):
                self.assertEqual(self._button(win, text).isEnabled(), manual)
            if manual:
                self.assertEqual([name for name, row in rows.items() if row.checkbox.isChecked()], ["b"])
        win.btn_refresh.click()
        self.assertTrue(win.wait_for_idle())
        self.assertFalse(win.selected_only.is_checked())
        QTest.mouseClick(win.selected_only, Qt.LeftButton)
        self.assertEqual([name for name, row in win.layer_rows.items() if row.checkbox.isChecked()], ["b"])
        QTest.mouseClick(win.selected_only, Qt.LeftButton)
        self._submit(win, FengbianRequest(
            "job42", "pnl", "vent_pnl", only_selected=False,
            fill_angles=(("gtl", "45"), ("l2", "45"), ("l3", "45"), ("l6", "135"), ("gbl", "45")),
        ))

    def test_complex_bulk_styles_and_individual_angles_survive_refresh(self):
        win = self._open("complex")
        rows = win.layer_rows.copy()
        self.assertTrue(all(row.style_control.currentData() == "none" for row in rows.values()))
        self.assertFalse(any(row.angle_control.isVisible() for row in rows.values()))
        self._assert_empty_blocked(win)
        for label, style in (("实心铜", "solid"), ("网格铜", "mesh"), ("排气槽", "vent"), ("不填铜", "none")):
            self._button(win, f"全部{label}").click()
            self._assert_same_rows(win, rows)
            for row in rows.values():
                self.assertEqual(row.style_control.currentData(), style)
                self.assertEqual(row.angle_control.isVisible(), style == "vent")
        top = rows["t"]
        angle, style = top.angle_control, top.style_control

        def style_columns():
            self.app.processEvents()
            return {row.style_control.mapTo(win, QPoint()).x() for row in rows.values()}

        column = style_columns()
        self.assertEqual(len(column), 1)
        summary = "逐层独立样式 · 已选 1 / 5 层（未选层跳过）"
        top.style_control.setCurrentData("vent")
        self.assertTrue(top.angle_control.isVisible())
        self.assertEqual(style_columns(), column)
        self.assertEqual(win.notice_banner.label.text(), summary + " · 排气槽 8/10 mm")
        top.angle_control.setCurrentData("135")
        top.style_control.setCurrentData("mesh")
        self.assertFalse(top.angle_control.isVisible())
        self.assertEqual(style_columns(), column)
        self.assertEqual(win.notice_banner.label.text(), summary)
        top.style_control.setCurrentData("vent")
        self.assertIs(top.angle_control, angle)
        self.assertIs(top.style_control, style)
        rows["2"].style_control.setCurrentData("solid")
        rows["3"].style_control.setCurrentData("mesh")
        rows["b"].style_control.setCurrentData("vent")
        rows["b"].angle_control.setCurrentData("45")
        self._assert_same_rows(win, rows)
        win.btn_refresh.click()
        self.assertTrue(win.wait_for_idle())
        self.assertTrue(win.layer_rows["t"].angle_control.isVisible())
        self.assertEqual(win.notice_banner.label.text(), "逐层独立样式 · 已选 4 / 5 层（未选层跳过） · 排气槽 8/10 mm")
        self._submit(win, FengbianRequest(
            "job42", "pnl", "complex",
            layer_styles=(("gtl", "vent:135"), ("l2", "solid"), ("l3", "mesh"), ("l6", "none"), ("gbl", "vent:45")),
        ))

    def test_step_change_preserves_only_surviving_choices(self):
        for mode in ("complex", "vent_pnl"):
            with self.subTest(mode=mode):
                win = self._open(mode)
                for name in ("t", "2"):
                    row = win.layer_rows[name]
                    if mode == "complex":
                        row.style_control.setCurrentData("vent")
                    else:
                        row.checkbox.click()
                    row.angle_control.setCurrentData("135")
                top, _, _, new, _, _ = self.service.pairs
                self.service.pairs = (top, replace(new, source_exists=True, target_exists=True))
                win.step_combo.setCurrentText("pnl2")
                self.assertTrue(win.wait_for_idle())
                self.assertEqual(tuple(win.layer_rows), ("t", "4"))
                self.assertEqual(win.layer_rows["t"].angle_control.currentData(), "135")
                if mode == "complex":
                    request = FengbianRequest("job42", "pnl2", mode, layer_styles=(("gtl", "vent:135"), ("l4", "none")))
                else:
                    request = FengbianRequest("job42", "pnl2", mode, only_selected=True, fill_angles=(("gtl", "135"),))
                self._submit(win, request)
