"""第一批全局 UI/UX 基座升级专项单测。"""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from xytd_cam.ui.widgets.base_dialog import (
    AnimatedSwitch,
    BaseToolDialog,
    ConfirmDialog,
    CopyButton,
    InlineConfirmBar,
    LayerSelectRow,
    LayerSelectionDialog,
    StatusBanner,
    ToggleOptionRow,
    make_help_badge,
)
from xytd_cam.ui.widgets.drill_widgets import DrillLayerCheckBox
from xytd_cam.ui.widgets.export_widgets import OutputDirCard
from xytd_cam.ui.theme.tokens import THEME_DARK, THEME_LIGHT, build_app_stylesheet, get_theme_colors
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


class _SampleToolDialog(BaseToolDialog):
    def __init__(self) -> None:
        super().__init__("测试工具")
        self.confirmed = 0
        self.cancelled = 0
        self.confirm_cancelled = 0

        root = QVBoxLayout(self)
        header, _ = self._build_header_card(
            "测试工具",
            "UX 基座验证",
            "JOB1",
            step="edit",
            on_refresh=lambda: None,
        )
        root.addWidget(header)

        self.search = QLineEdit(self)
        self.search.setClearButtonEnabled(True)
        root.addWidget(self.search)

        self.spin = QDoubleSpinBox(self)
        self.spin.setValue(1.0)
        root.addWidget(self.spin)

        self.confirm_bar = InlineConfirmBar(self)
        self.confirm_bar.cancelled.connect(self._cancel_confirm)
        root.addWidget(self.confirm_bar)

        root.addLayout(
            self._build_footer(
                "执行",
                on_ok=self._on_ok,
                on_cancel=self._on_cancel_hit,
            )
        )
        self.bind_standard_shortcuts(on_confirm=self._on_ok, on_cancel=self._on_cancel_hit)
        self.resize(460, 260)

    def _on_ok(self) -> None:
        self.confirmed += 1

    def _on_cancel_hit(self) -> None:
        self.cancelled += 1

    def _cancel_confirm(self) -> None:
        self.confirm_cancelled += 1
        self.confirm_bar.clear_prompt()


class _SampleMultiLayerDialog(LayerSelectionDialog):
    def __init__(self) -> None:
        super().__init__("多选测试")
        self._names = ("l1", "l2", "l3", "l4", "l5")
        self.summary_calls = 0
        for name in self._names:
            self._rows[name] = LayerSelectRow(self, name, False, self._on_toggle_layer, "sampleRow")

    def _layer_names(self):
        return self._names

    def _refresh_summary(self) -> None:
        self.summary_calls += 1


class UiUxBatch1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = ensure_qt_app()

    def test_button_focus_border_only_for_tab_navigation(self) -> None:
        panel = QWidget()
        self.addCleanup(panel.close)
        layout = QVBoxLayout(panel)
        edit = QLineEdit(panel)
        normal = QPushButton("关闭", panel)
        primary = QPushButton("执行", panel)
        clicks = []
        normal.clicked.connect(clicks.append)
        primary.setProperty("variant", "primary")
        for control in (edit, normal, primary):
            layout.addWidget(control)
        panel.show()
        panel.activateWindow()
        self.app.processEvents()

        def border(button):
            image = button.grab().toImage()
            return image.pixelColor(image.width() // 2, 0).name()

        for theme in (THEME_LIGHT, THEME_DARK):
            with self.subTest(theme=theme):
                panel.setStyleSheet(build_app_stylesheet(1.0, theme=theme))
                colors = get_theme_colors(theme)
                edit.setFocus()
                QTest.mouseMove(edit)
                self.app.processEvents()
                normal.setFocus()
                self.assertEqual(border(normal), colors.border_strong.lower())
                QTest.mouseMove(normal)
                self.app.processEvents()
                self.assertEqual(border(normal), colors.brand_primary.lower())
                QTest.mouseMove(edit)
                edit.setFocus()
                QTest.keyClick(edit, Qt.Key_Tab)
                self.assertTrue(normal.hasFocus())
                self.assertEqual(border(normal), colors.brand_primary.lower())
                clicks.clear()
                QTest.keyClick(normal, Qt.Key_Space)
                self.assertEqual(len(clicks), 1)
                self.assertEqual(border(normal), colors.brand_primary.lower())
                QTest.keyClick(normal, Qt.Key_Tab)
                self.assertTrue(primary.hasFocus())
                self.assertEqual(border(primary), colors.text_primary.lower())
                QTest.keyClick(primary, Qt.Key_Tab, Qt.ShiftModifier)
                self.assertTrue(normal.hasFocus())
                self.assertEqual(border(normal), colors.brand_primary.lower())
                # 鼠标点击已持有键盘焦点的按钮时，Qt 不会再发送 FocusIn。
                for button, expected in ((normal, colors.border_strong), (primary, colors.brand_primary)):
                    QTest.mouseClick(button, Qt.LeftButton)
                    QTest.mouseMove(edit)
                    self.app.processEvents()
                    self.assertTrue(button.hasFocus())
                    self.assertEqual(border(button), expected.lower())
                # 工作期间禁用当前按钮也会触发 Qt.TabFocusReason，但没有按 Tab。
                QTest.mouseClick(normal, Qt.LeftButton)
                normal.setEnabled(False)
                self.assertTrue(primary.hasFocus())
                self.assertEqual(border(primary), colors.brand_primary.lower())
                normal.setEnabled(True)

    def test_enter_in_inputs_does_not_trigger_primary_and_escape_steps_back(self) -> None:
        dlg = _SampleToolDialog()
        try:
            dlg.show()
            QApplication.processEvents()
            self.assertFalse(dlg.btn_ok.isDefault())
            self.assertFalse(dlg.btn_ok.autoDefault())

            dlg.search.setFocus()
            dlg.search.setText("gtl")
            QTest.keyClick(dlg.search, Qt.Key_Return)
            self.assertEqual(dlg.confirmed, 0)

            dlg.spin.setFocus()
            QTest.keyClick(dlg.spin, Qt.Key_Enter)
            self.assertEqual(dlg.confirmed, 0)

            # Esc 第 1 层：取消可见的内联确认条
            dlg.confirm_bar.show_prompt("不可撤销，确认继续？")
            dlg._handle_escape(dlg._on_cancel_hit)
            self.assertEqual(dlg.confirm_cancelled, 1)
            self.assertFalse(dlg.confirm_bar.isVisible())
            self.assertEqual(dlg.cancelled, 0)

            # Esc 第 2 层：清空聚焦且非空的搜索框
            dlg.search.setFocus()
            dlg.search.setText("gtl")
            dlg._handle_escape(dlg._on_cancel_hit)
            self.assertEqual(dlg.search.text(), "")
            self.assertEqual(dlg.cancelled, 0)

            # Esc 第 3 层：搜索框已空时触发关闭回调
            dlg._handle_escape(dlg._on_cancel_hit)
            self.assertEqual(dlg.cancelled, 1)
        finally:
            dlg.close()

    def test_unfocused_wheel_guard_protects_spinbox_and_combo_and_forwards_scroll(self) -> None:
        area = QScrollArea()
        area.resize(260, 120)
        body = QWidget()
        layout = QVBoxLayout(body)
        spin = QDoubleSpinBox(body)
        spin.setRange(0.0, 10.0)
        spin.setValue(1.0)
        combo = QComboBox(body)
        combo.addItems(["A", "B", "C"])
        spacer = QWidget(body)
        spacer.setMinimumHeight(400)
        other = QLineEdit(body)
        layout.addWidget(other)
        layout.addWidget(spin)
        layout.addWidget(combo)
        layout.addWidget(spacer)
        area.setWidget(body)
        area.setWidgetResizable(True)
        try:
            area.show()
            other.setFocus()
            QApplication.processEvents()

            # 未聚焦的 spinbox 收到滚轮：值保持不变，事件转发给外层滚动条
            event = QWheelEvent(
                QPointF(10, 10),
                QPointF(spin.mapToGlobal(QPoint(10, 10))),
                QPoint(0, 0),
                QPoint(0, -120),
                Qt.NoButton,
                Qt.NoModifier,
                Qt.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(spin, event)
            self.assertAlmostEqual(spin.value(), 1.0)
            self.assertGreater(area.verticalScrollBar().value(), 0)

            # 未聚焦的 combo 收到滚轮：当前索引保持不变
            event_combo = QWheelEvent(
                QPointF(10, 10),
                QPointF(combo.mapToGlobal(QPoint(10, 10))),
                QPoint(0, 0),
                QPoint(0, -120),
                Qt.NoButton,
                Qt.NoModifier,
                Qt.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(combo, event_combo)
            self.assertEqual(combo.currentIndex(), 0)

            # 聚焦后允许正常滚轮调节
            spin.setFocus()
            QApplication.processEvents()
            event_focused = QWheelEvent(
                QPointF(10, 10),
                QPointF(spin.mapToGlobal(QPoint(10, 10))),
                QPoint(0, 0),
                QPoint(0, 120),
                Qt.NoButton,
                Qt.NoModifier,
                Qt.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(spin, event_focused)
            self.assertAlmostEqual(spin.value(), 2.0)
        finally:
            area.close()

    def test_release_to_trigger_and_drag_out_cancel_for_tactile_controls(self) -> None:
        hits = []
        row = LayerSelectRow(None, "gtl", False, hits.append, "testRow")
        row.resize(240, 34)
        row.show()
        try:
            # 按下不立即触发，移出控件再松手取消操作
            QTest.mousePress(row, Qt.LeftButton, Qt.NoModifier, QPoint(20, 17))
            self.assertEqual(hits, [])
            QTest.mouseRelease(row, Qt.LeftButton, Qt.NoModifier, QPoint(-20, 17))
            self.assertEqual(hits, [])

            # 控件内按下并松手正常触发
            QTest.mouseClick(row, Qt.LeftButton, Qt.NoModifier, QPoint(20, 17))
            self.assertEqual(hits, ["gtl"])
        finally:
            row.close()

        toggle_states = []
        trow = ToggleOptionRow("启用项", checked=False, on_change=toggle_states.append)
        trow.resize(240, 42)
        trow.show()
        try:
            QTest.mousePress(trow, Qt.LeftButton, Qt.NoModifier, QPoint(40, 20))
            self.assertEqual(toggle_states, [])
            self.assertTrue(trow._switch._pressed)
            QTest.mouseRelease(trow, Qt.LeftButton, Qt.NoModifier, QPoint(-10, 20))
            self.assertEqual(toggle_states, [])
            self.assertFalse(trow._switch._pressed)

            QTest.mouseClick(trow, Qt.LeftButton, Qt.NoModifier, QPoint(40, 20))
            self.assertEqual(toggle_states, [True])
        finally:
            trow.close()

        box_hits = []
        chk = DrillLayerCheckBox("f01", False, box_hits.append)
        chk.show()
        try:
            self.assertEqual(chk.width(), 34)
            self.assertEqual(chk.height(), 34)
            QTest.mousePress(chk, Qt.LeftButton, Qt.NoModifier, QPoint(17, 17))
            self.assertEqual(box_hits, [])
            QTest.mouseRelease(chk, Qt.LeftButton, Qt.NoModifier, QPoint(-10, 17))
            self.assertEqual(box_hits, [])
            QTest.mouseClick(chk, Qt.LeftButton, Qt.NoModifier, QPoint(17, 17))
            self.assertEqual(box_hits, ["f01"])
        finally:
            chk.close()

    def test_output_dir_switch_copy_button_help_badge_status_elide_and_shift_range(self) -> None:
        # OutputDirCard 自动分拣开关恢复独立点击与键盘切换
        card = OutputDirCard("D:/job/", enable_auto_sort=True, auto_sort_default=False)
        card.show()
        try:
            sw = card.auto_sort_switch
            self.assertIsNotNone(sw)
            self.assertEqual(sw.focusPolicy(), Qt.TabFocus)
            QTest.mouseClick(sw, Qt.LeftButton)
            self.assertTrue(card.auto_sort_enabled())
            QTest.keyClick(sw, Qt.Key_Space)
            self.assertFalse(card.auto_sort_enabled())
        finally:
            card.close()

        # CopyButton 锁宽零跳动且保持原 variant
        copy_btn = CopyButton("复制报错")
        copy_btn.resize(110, 34)
        copy_btn.show()
        try:
            before_w = copy_btn.width()
            copy_btn.copy("err-text")
            self.assertEqual(copy_btn.text(), "已复制 ✓")
            self.assertEqual(copy_btn.property("copied"), "true")
            self.assertGreaterEqual(copy_btn.minimumWidth(), before_w)
            copy_btn._restore()
            self.assertEqual(copy_btn.text(), "复制报错")
            self.assertEqual(copy_btn.property("copied"), "false")
        finally:
            copy_btn.close()

        # HelpBadge 热区 28x28 且点击不报错
        badge = make_help_badge("口径说明")
        badge.show()
        try:
            self.assertEqual(badge.width(), 28)
            self.assertEqual(badge.height(), 28)
            QTest.mouseClick(badge, Qt.LeftButton)
            self.assertFalse(badge.grab().isNull())
        finally:
            badge.close()

        # _ElidedStatusLabel 保留原文并自动挂载截断 Tooltip，不覆盖显式 Tooltip
        dlg = _SampleToolDialog()
        try:
            dlg.show()
            dlg.status_label.setFixedWidth(80)
            long_text = "这是一段非常长的状态信息用来测试自动右省略与悬浮完整提示"
            dlg.status_label.setText(long_text)
            self.assertEqual(dlg.status_label.text(), long_text)
            self.assertEqual(dlg.status_label.toolTip(), long_text)
            dlg.status_label.setToolTip("自定义详细提示")
            dlg.status_label.setText("短文")
            self.assertEqual(dlg.status_label.toolTip(), "自定义详细提示")

            # HeaderCard 忙碌流光联动
            dlg._busy = True
            self.assertTrue(dlg._header_card._busy)
            self.assertFalse(dlg._header_card.grab().isNull())
            dlg._busy = False
            self.assertFalse(dlg._header_card._busy)
            self.assertFalse(dlg.btn_refresh.icon().isNull())
        finally:
            dlg.close()

        # Shift+点击连续区间勾选
        multi = _SampleMultiLayerDialog()
        try:
            multi._on_toggle_layer("l2")
            self.assertEqual(multi._selected, {"l2"})
            from unittest.mock import patch

            with patch.object(QApplication, "keyboardModifiers", return_value=Qt.ShiftModifier):
                multi._on_toggle_layer("l5")
            self.assertEqual(multi._selected, {"l2", "l3", "l4", "l5"})
        finally:
            multi.close()

        # ConfirmDialog & QSS 横向滚动条/禁用高度锁死校验
        confirm = ConfirmDialog(None, "确认删除", "操作不可撤销", confirm_text="确认删除")
        try:
            confirm.show()
            self.assertTrue(confirm.btn_cancel.isDefault())
            self.assertFalse(confirm.btn_confirm.isDefault())
            self.assertFalse(confirm.grab().isNull())
        finally:
            confirm.close()

        for theme in (THEME_LIGHT, THEME_DARK):
            qss = build_app_stylesheet(1.0, theme=theme)
            self.assertIn("QScrollBar:horizontal", qss)
            self.assertIn('QPushButton[copied="true"]', qss)
            self.assertIn('QPushButton[variant="inlineChip"][chipTone="brand"]', qss)

        banner = StatusBanner(None, "操作成功", "success")
        try:
            banner.resize(280, 36)
            self.assertFalse(banner.grab().isNull())
        finally:
            banner.close()


if __name__ == "__main__":
    unittest.main()
