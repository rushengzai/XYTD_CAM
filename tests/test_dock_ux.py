from __future__ import annotations

import json
import os
import threading
import unittest
from pathlib import Path
from unittest import mock

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QKeyEvent, QMouseEvent, QPainter
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QMenu, QPushButton, QScrollArea

from xytd_cam.contracts import DockLaunchResult, DockToolItem, GenesisConnectionStatus
from xytd_cam.ui.dock.dock_job_picker import JobPickerDialog
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import COLORS, DARK_COLORS, LIGHT_COLORS, SPACING, THEME_DARK, THEME_LIGHT
from xytd_cam.ui.widgets.window_utils import ensure_qt_app
from tests.temp_paths import temp_dir


class _FakeScreen:
    def __init__(self, name: str, rect: QRect) -> None:
        self._name = name
        self._rect = rect

    def name(self) -> str:
        return self._name

    def availableGeometry(self) -> QRect:
        return QRect(self._rect)

    def devicePixelRatio(self) -> float:
        return 1.0


class _FakeModelessDialog(QDialog):
    window_closed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.resize(200, 120)

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        self.window_closed.emit()


class _FakeToolWindow:
    def __init__(self, _service, _context, parent=None, **_kwargs) -> None:
        self.dialog = _FakeModelessDialog()

    def open_modeless(self) -> _FakeModelessDialog:
        self.dialog.show()
        return self.dialog


class _ControlledToolService:
    def __init__(self, gate: threading.Event, *, fail: bool = False) -> None:
        self._gate = gate
        self._fail = fail

    def load_context(self, **_kwargs):
        self._gate.wait(timeout=3.0)
        if self._fail:
            raise RuntimeError("模拟加载失败")
        return object()


class _ControlledDockService:
    def __init__(self, tools, gates=None, fail_ids=None) -> None:
        self._tools = tuple(tools)
        self._gates = gates or {}
        self._fail_ids = set(fail_ids or ())

    def list_groups(self):
        seen = []
        for tool in self._tools:
            if tool.group not in seen:
                seen.append(tool.group)
        return tuple(seen)

    def list_tools(self):
        return self._tools

    def check_connection(self) -> GenesisConnectionStatus:
        return GenesisConnectionStatus(connected=True, message="测试在线")

    def create_tool_service(self, tool_id: str):
        gate = self._gates.get(tool_id)
        if gate is None:
            gate = threading.Event()
            gate.set()
        return _ControlledToolService(gate, fail=tool_id in self._fail_ids)


class DockUxTests(unittest.TestCase):
    def setUp(self) -> None:
        # 首次 Qt 初始化会读取主题，tearDown 中 close() 还会刷出未到期的拖拽偏好。
        scratch = self.enterContext(temp_dir())
        self._prefs_path = Path(scratch).resolve() / "dock_prefs.json"
        self.enterContext(mock.patch.dict(os.environ, {"XYTD_THEME_PREFS_PATH": str(self._prefs_path)}))
        type(self)._app = ensure_qt_app()
        self._tracked = []
        self._theme_mgr = get_theme_manager()
        self._orig_theme = self._theme_mgr.current_theme
        if self._orig_theme != THEME_LIGHT:
            self._theme_mgr.apply_theme(THEME_LIGHT, persist=False)

    def tearDown(self) -> None:
        for widget in reversed(self._tracked):
            try:
                widget.close()
            except RuntimeError:
                pass
        self._app.processEvents()
        # close 只隐藏顶层窗口。恢复全局主题前，释放本例的工作台和独立悬浮球。
        for widget in reversed(self._tracked):
            windows = (widget.floating_ball, widget) if isinstance(widget, DockWindow) else (widget,)
            for window in windows:
                window.deleteLater()
                self._app.sendPostedEvents(window, QEvent.DeferredDelete)
        if self._theme_mgr.current_theme != self._orig_theme:
            self._theme_mgr.apply_theme(self._orig_theme, persist=False)

    def _track(self, widget):
        self._tracked.append(widget)
        return widget

    def _send_search_key(self, dock: DockWindow, key: int) -> None:
        ev = QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier)
        QApplication.sendEvent(dock._overlay.search_edit, ev)
        self._app.processEvents()

    def _make_sample_tools(self):
        return (
            DockToolItem("t_a", "线宽检查", "检测", keywords=("line", "check"), enabled=True, badge="V1.0"),
            DockToolItem("t_disabled", "规划中功能", "检测", keywords=("check", "plan"), enabled=False, badge="待上线"),
            DockToolItem("t_b", "孔径检查", "检测", keywords=("drill", "check"), enabled=True, badge="V1.1"),
            DockToolItem("t_c", "输出TGZ", "资料输出", keywords=("tgz", "export"), enabled=True, badge="V1.2"),
        )

    def test_previous_tool_names_find_the_same_tools(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock.show()
        dock._show_search()
        results = dock._overlay.results
        previous_names = {
            "prepare_origin": "一键整理原稿", "zero_point": "图形归零点",
            "construct_pads": "线路焊盘转 PAD", "select_pad": "选择 PAD",
            "analyze_width_spacing": "分析原稿线宽线距", "copy_edit": "拷贝单片",
            "makedwg": "跑单体图", "makedwg_smt": "跑贴片图", "line_check": "线宽线距检查",
            "linear_separate": "线性铜皮分离", "surface_separate": "Surface铜皮分离",
            "fill_gap": "快速填充网络间隙", "smooth_copper": "圆滑铜皮", "char_edit": "字符编辑",
            "slot_add_one": "槽孔+2", "drill_resize": "钻孔检查与补整",
            "add_mark_smt": "加 MARK/SMT", "align_frame": "模板框对齐", "gold_area": "沉镀金面积计算",
            "output_tgz": "输出 TGZ", "output_dxf": "DXF 输出",
            "output_gerber": "输出 GBR", "output_drl": "钻带输出",
        }
        for tool_id, previous in previous_names.items():
            tool = dock._tools_by_id[tool_id]
            self.assertIn(previous, tool.keywords)
            for term in (previous, tool.name):
                with self.subTest(term=term):
                    dock._overlay.search_edit.setText(term)
                    self.assertEqual([results.item(i).data(Qt.UserRole) for i in range(results.count())],
                                     [tool_id])

    def test_long_tool_name_fits_dual_column_dock_with_status_indicator(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock.show()
        dock._select_stage(dock._tools_by_id["add_mark_smt"].group)
        button = dock._tool_buttons["add_mark_smt"]
        label = button._name_lbl
        for theme in (THEME_LIGHT, THEME_DARK):
            self._theme_mgr.apply_theme(theme, persist=False)
            for state in ("normal", "opened", "loading"):
                with self.subTest(theme=theme, state=state):
                    button.set_runtime_state(opened=state == "opened", loading=state == "loading")
                    self._app.processEvents()
                    bounds = label.fontMetrics().boundingRect(
                        label.contentsRect(), Qt.TextWordWrap if label.wordWrap() else Qt.TextSingleLine, label.text()
                    )
                    self.assertLessEqual(bounds.width(), label.width())
                    self.assertLessEqual(bounds.height(), label.height())

    def test_loading_spinner_preserves_title_center_and_avoids_overlap(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock.show()
        for tool_id in ("align_frame", "endhole", "prepare_origin", "tidy_outline"):
            dock._select_stage(dock._tools_by_id[tool_id].group)
            self._app.processEvents()
            button = dock._tool_buttons[tool_id]
            if tool_id == "tidy_outline":
                # 单步胶囊的自然宽度随字体和布局可能不足，精确覆盖安全间距临界值。
                advance = QFontMetrics(button._title_font()).horizontalAdvance(button.text())
                threshold = advance + 2 * (16 + 2 * SPACING.xs - 2)
                self.assertEqual(button._uses_centered_spinner(), button.width() < threshold)
                button.setFixedWidth(threshold)
            rect = button.rect().adjusted(SPACING.xs, 0, -SPACING.xs, 0)
            size = button._title_font().pixelSize()
            for state in ("normal", "opened", "loading"):
                with self.subTest(tool=tool_id, state=state):
                    button.set_runtime_state(opened=state == "opened", loading=state == "loading")
                    self.assertEqual(button._text_rect, rect)
                    self.assertEqual(button._title_font().pixelSize(), size)
                    self.assertFalse(button._uses_centered_spinner())
                    slot = button._indicator_rect()
                    self.assertEqual(button.rect().right() - slot.right(), SPACING.xs)
                    advance = QFontMetrics(button._title_font()).horizontalAdvance(button.text())
                    self.assertGreaterEqual(slot.x() + 2 - (button.width() + advance) / 2, SPACING.xs)
            if tool_id == "tidy_outline":
                button.setFixedWidth(button.width() - 1)
                self.assertTrue(button._uses_centered_spinner())
            button.set_loading(False)

        dock._toggle_pin("align_frame")
        pin = dock._pin_buttons["align_frame"]
        self._app.processEvents()
        rect = pin._text_rect
        pin.set_loading(True)
        self.assertFalse(pin._uses_centered_spinner())
        self.assertEqual(pin._indicator_rect(), QRect(SPACING.xs, pin.height() // 2 - 8, 16, 16))
        self.assertEqual(pin._text_rect, rect)

    def test_centered_spinner_hides_and_restores_title_in_both_themes(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock.show()
        for theme in (THEME_LIGHT, THEME_DARK):
            self._theme_mgr.apply_theme(theme, persist=False)
            for tool_id in ("build_profile", "add_mark_smt", "align_frame"):
                with self.subTest(theme=theme, tool=tool_id):
                    dock._select_stage(dock._tools_by_id[tool_id].group)
                    button = dock._tool_buttons[tool_id]
                    if tool_id == "align_frame":
                        button.setFixedWidth(QFontMetrics(button._title_font()).horizontalAdvance(button.text()) + 16)
                    self._app.processEvents()
                    rect = button.rect().adjusted(SPACING.xs, 0, -SPACING.xs, 0)
                    self.assertEqual(button._text_rect, rect)
                    title = button.grab().toImage()
                    button.set_loading(True)
                    self.assertEqual(button._text_rect, rect)
                    self.assertTrue(button._uses_centered_spinner())
                    slot = button._indicator_rect()
                    self.assertEqual(slot, QRect((button.width() - 16) // 2, button.height() // 2 - 8, 16, 16))
                    loading = button.grab().toImage()
                    # 部分离屏后端不栅格化字形，同时核对绘制调用和实际像素。
                    with mock.patch.object(QPainter, "drawText") as draw_text:
                        button.grab()
                        draw_text.assert_not_called()
                    dpr = loading.devicePixelRatioF()

                    def colors(start, stop):
                        return {loading.pixel(x, y) for x in range(round(start * dpr), round(stop * dpr))
                                for y in range(round(slot.y() * dpr), round((slot.y() + 16) * dpr))}

                    self.assertEqual(len(colors(8, slot.x())), 1)
                    self.assertEqual(len(colors(slot.x() + 16, button.width() - 8)), 1)
                    self.assertGreater(len(colors(slot.x(), slot.x() + 16)), 1)
                    button.set_loading(False)
                    self.assertEqual(button.grab().toImage(), title)

    def test_previous_group_names_find_tools_and_legacy_preferences_are_ignored(self) -> None:
        groups = {"单只处理": "单片处理", "SET处理": "SET 处理", "PNL处理": "PNL 处理", "资料输出": "资料导出"}
        prefs = {"group_collapsed": {old: True for old in groups}, "recent_tools": ["makedwg"]}
        with mock.patch("xytd_cam.ui.dock.dock_window._load_dock_prefs", return_value=prefs):
            dock = self._track(DockWindow(_PreviewDockService()))
        dock.show()
        dock._show_search()
        self.assertEqual(dock._pinned_tools, [])
        results = dock._overlay.results
        for old, new in groups.items():
            with self.subTest(group=new):
                dock._overlay.search_edit.setText(old)
                self.assertEqual([results.item(i).data(Qt.UserRole) for i in range(results.count())],
                                 [tool.tool_id for tool in dock._tools if tool.group == new])

    def test_search_keyboard_navigation_enter_escape_and_theme(self) -> None:
        dock = self._track(DockWindow(_ControlledDockService(self._make_sample_tools()), preview_mode=True))
        dock.show()
        self._app.processEvents()
        dock.search_button.click()
        with mock.patch.object(dock, "_on_click_tool") as click_mock:
            self._send_search_key(dock, Qt.Key_Return)
            click_mock.assert_called_once()
            self.assertEqual(click_mock.call_args.args[0].tool_id, "t_a")
            self.assertFalse(dock._overlay.isVisible())

        dock._show_search()
        dock._overlay.search_edit.setText("check")
        results = dock._overlay.results
        for theme in (THEME_LIGHT, THEME_DARK, THEME_LIGHT):
            self._theme_mgr.apply_theme(theme, persist=False)
            self._app.processEvents()
            self.assertEqual(results.currentItem().data(Qt.UserRole), "t_a")
            self.assertTrue(results.currentItem().isSelected())
        for key, expected in ((Qt.Key_Down, "t_b"), (Qt.Key_Down, "t_a"), (Qt.Key_Up, "t_b")):
            self._send_search_key(dock, key)
            self.assertEqual(results.currentItem().data(Qt.UserRole), expected)
        with mock.patch.object(dock, "_on_click_tool") as click_mock:
            self._send_search_key(dock, Qt.Key_Enter)
            click_mock.assert_called_once()
            self.assertEqual(click_mock.call_args.args[0].tool_id, "t_b")
            self.assertFalse(dock._overlay.isVisible())
        dock._show_search()
        dock._overlay.search_edit.setText("check")
        self._send_search_key(dock, Qt.Key_Escape)
        self.assertEqual(dock._overlay.search_edit.text(), "")
        self.assertTrue(dock._overlay.isVisible())
        self._send_search_key(dock, Qt.Key_Escape)
        self.assertFalse(dock._overlay.isVisible())
        self.assertFalse(dock._closed)
        self.assertTrue(dock.isVisible())

    def _preview(self):
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock._poll_timer.stop()
        dock.show()
        self._app.processEvents()
        return dock

    def _context_pin(self, dock, button, text):
        self.assertEqual(button.contextMenuPolicy(), Qt.CustomContextMenu)
        button.customContextMenuRequested.emit(button.rect().center())
        menu, = [popup for popup in dock.findChildren(QMenu) if popup.isVisible()]
        self.assertEqual(menu.actions()[0].text(), text)
        menu.actions()[0].trigger()
        menu.close()
        self._app.processEvents()

    def test_empty_hint_context_pin_and_restore_sanitized_preferences(self):
        dock = self._preview()
        self.assertFalse(dock._pinned_expanded)
        self.assertEqual(dock._pinned_tools, [])
        self.assertEqual(dock.pinned_bar.height(), 32)
        self.assertTrue(dock.pin_hint.isVisible())
        self.assertEqual(dock.pin_hint.text(), "右键任意工具可固定到此处")
        self.assertFalse(dock.pin_expand_btn.isVisible())
        for key in ("tidy_outline", "prepare_origin", "select_pad"):
            self._context_pin(dock, dock._tool_buttons[key], "固定到常用")
            self.assertEqual(dock._pinned_tools, [key])
            self.assertFalse(dock.pin_hint.isVisible())
            self.assertTrue(dock.pin_expand_btn.isVisible())
            with mock.patch.object(dock, "_on_click_tool") as click:
                dock._pin_buttons[key].click()
                click.assert_called_once_with(dock._tools_by_id[key])
            self._context_pin(dock, dock._pin_buttons[key], "取消固定")
            self.assertTrue(dock.pin_hint.isVisible())

        ids = list(dock._tools_by_id)
        prefs = {"pinned_tools": ["missing", [], None, ids[0], *ids], "pinned_expanded": True}
        with mock.patch("xytd_cam.ui.dock.dock_window._load_dock_prefs", return_value=prefs):
            restored = self._track(DockWindow(_PreviewDockService()))
        self.assertEqual(restored._pinned_tools, ids[:8])
        payload = restored._build_prefs_payload()
        self.assertEqual(payload["pinned_tools"], ids[:8])
        self.assertIs(payload["pinned_expanded"], True)

    def test_fixed_slot_coordinates_and_two_row_limit(self):
        dock = self._preview()
        ids = list(dock._tools_by_id)
        for i, key in enumerate(ids[:8]):
            dock._toggle_pin(key)
            self._app.processEvents()
            if i == 0:
                initial = dock._pin_buttons[key].geometry()
            self.assertEqual(dock._pin_buttons[ids[0]].geometry(), initial)
            self.assertEqual(dock._pinned_expanded, i >= 4)
            self.assertEqual(dock.pinned_bar.height(), 36 if i < 4 else 70)
            slot = dock._pin_buttons[key]
            self.assertTrue(slot.isVisible())
            self.assertEqual(slot.x(), dock._pin_buttons[ids[i % 4]].x())
            self.assertEqual(slot.y() > initial.y(), i >= 4)
        dock._toggle_pin(ids[8])
        self.assertEqual(dock._pinned_tools, ids[:8])
        for count in (4, 8):
            dock.pin_expand_btn.click()
            self._app.processEvents()
            self.assertEqual([key for key, btn in dock._pin_buttons.items() if btn.isVisible()], ids[:count])

    def test_all_stage_tiles_reachable_and_export_anchored(self):
        dock = self._preview()
        self.assertEqual(dock.stage_rail.width(), 62)
        self.assertFalse(dock.stage_body.findChildren(QScrollArea))
        export = dock._stage_buttons["资料导出"]
        self.assertLessEqual(dock.stage_rail.height() - export.geometry().bottom(), 6)
        self.assertGreater(export.y() - dock._stage_buttons["PNL 处理"].geometry().bottom(), 10)
        self.assertEqual(len(dock._tool_buttons), 39)
        self.assertEqual(sum(btn.direct for btn in dock._tool_buttons.values()), 6)
        for group, stage in dock._stage_buttons.items():
            stage.click()
            self._app.processEvents()
            self.assertEqual(dock.stage_title.text(), group)
            self.assertTrue(stage.selected)
            visible = [btn for btn in dock._tool_buttons.values() if btn.isVisible()]
            self.assertEqual([b.tool for b in visible], [tool for tool in dock._tools if tool.group == group])
            grid = dock._stage_grids[group]
            self.assertEqual([grid.columnStretch(i) for i in (0, 1)], [1, 1])
            for button in visible:
                with self.subTest(tool=button.tool.tool_id):
                    self.assertIn(button.tool.badge, button.toolTip())
                    self.assertIn(button.tool.description, button.toolTip())
                    self.assertEqual(button.text(), button.tool.name)
                    self.assertTrue(button.parentWidget().rect().contains(button.geometry()))
                    with mock.patch.object(dock, "_on_click_tool") as launch:
                        button.click()
                        launch.assert_called_once_with(button.tool)
            if group == "原稿处理":
                self.assertEqual(grid.getItemPosition(grid.indexOf(visible[0])), (0, 0, 1, 2))
                self.assertEqual([b.tool.tool_id for b in visible[1:4]], ["tidy_outline", "zero_point", "build_profile"])
                self.assertEqual({b.height() for b in visible[1:4]}, {30})
                self.assertEqual(len({b.y() for b in visible[1:4]}), 1)
                self.assertLessEqual(visible[1].y() - visible[0].geometry().bottom(), 7)
                visible = visible[4:]
            if group == "单片处理":
                self.assertEqual(len(visible), 14)
            if len(visible) % 2:
                self.assertEqual(grid.getItemPosition(grid.indexOf(visible[-1]))[1:], (0, 1, 1))
                self.assertIsNone(grid.itemAtPosition(grid.rowCount() - 1, 1))

    def test_automatic_step_changes_only_update_summary_and_live_marker(self):
        dock = self._preview()
        dock._stage_buttons["资料导出"].click()
        for step, group in (("edit", "单片处理"), ("set", "SET 处理"), ("pnl", "PNL 处理"), ("orig", "原稿处理")):
            with self.subTest(step=step):
                dock._update_active_context_strip(mock.Mock(job="demo", step=step))
                self.assertEqual(dock._active_stage, "资料导出")
                self.assertEqual(dock.ctx_summary.text(), f"DEMO · {step.upper()}")
                self.assertEqual([g for g, button in dock._stage_buttons.items() if button.live], [group])
                self.assertFalse(dock.step_badge.isVisible())

    def test_gerber_window_ready_keeps_export_stage(self):
        dock = self._preview()
        dock._select_stage("资料导出")
        dock._update_active_context_strip(mock.Mock(job="demo", step="edit"))
        with mock.patch.object(DockWindow, "_window_factory", return_value=_FakeToolWindow):
            dock._on_tool_ready(("output_gerber", object(), mock.Mock(job="demo", step="pnl"), None))
        self.assertIn("output_gerber", dock._open_windows)
        self.assertEqual(dock._active_stage, "资料导出")
        self.assertEqual(dock.ctx_summary.text(), "DEMO · PNL")
        self.assertTrue(dock._stage_buttons["PNL 处理"].live)
        dock._open_windows["output_gerber"].dialog.close()

    def test_explicit_lock_and_unlock_follow_stage_until_manual_selection(self):
        dock = self._preview()
        dock._update_active_context_strip(mock.Mock(job="demo", step="orig"))
        dock._locked_target = ("demo", "edit")
        dock._refresh_target_strip(sync_stage=True)
        self.assertEqual(dock._active_stage, "单片处理")
        self.assertTrue(dock.step_badge.isVisible())
        dock._select_stage("钻孔处理")
        dock._refresh_target_strip()
        self.assertEqual(dock._active_stage, "钻孔处理")
        dock.btn_unlock.click()
        self.assertEqual(dock._active_stage, "原稿处理")
        dock._select_stage("资料导出")
        dock._refresh_target_strip()
        self.assertEqual(dock._active_stage, "资料导出")

    def test_picker_follows_same_live_step_only_after_confirmation(self):
        dock = self._preview()
        dock._select_stage("资料导出")
        choices = (("demo", ("edit", "pnl")),)
        for lock in (True, False):
            dock._target_query = object()
            dock._present_targets((dock._target_query, choices, ("demo", "pnl"), ""))
            self.assertEqual(dock._active_stage, "资料导出")
            self.assertTrue(dock._stage_buttons["PNL 处理"].live)
            picker = next(p for p in dock.findChildren(JobPickerDialog) if p.isVisible())
            (picker.btn_ok if lock else picker.btn_cancel).click()
            self.assertEqual(dock._locked_target, ("demo", "pnl") if lock else None)
            self.assertEqual(dock._active_stage, "PNL 处理")
            dock._select_stage("资料导出")
            dock._refresh_target_strip()
            self.assertEqual(dock._active_stage, "资料导出")

    def test_shortcut_search_and_open_window_actions(self):
        dock = self._preview()
        dock.activateWindow()
        self._app.processEvents()
        QTest.keyClick(dock, Qt.Key_K, Qt.ControlModifier)
        self._app.processEvents()
        overlay = dock._overlay
        self.assertTrue(overlay.isVisible())
        self.assertEqual(overlay.results.count(), 39)
        overlay.search_edit.setText("line_check")
        self.assertEqual(overlay.results.currentItem().data(Qt.UserRole), "line_check")
        self._send_search_key(dock, Qt.Key_Escape)
        self._send_search_key(dock, Qt.Key_Escape)
        dock.open_button.click()
        self.assertTrue(overlay.empty.isVisible())
        overlay.hide()
        dock._toggle_pin("line_check")
        with mock.patch.object(DockWindow, "_window_factory", return_value=_FakeToolWindow):
            dock._pin_buttons["line_check"].click()
            self.assertTrue(dock._pin_buttons["line_check"]._loading)
            self.assertTrue(dock._tool_buttons["line_check"]._loading)
            self.assertTrue(dock.wait_for_launches())
        dialog = dock._open_windows["line_check"].dialog
        dock._select_stage("资料导出")
        self.assertTrue(dock._stage_buttons["单片处理"].running)
        self.assertTrue(dock._pin_buttons["line_check"]._opened)
        dock.open_button.click()
        self.assertEqual(overlay.results.count(), 1)
        with mock.patch("xytd_cam.ui.dock.dock_window.bring_to_front") as front:
            overlay.results.itemClicked.emit(overlay.results.currentItem())
            self.assertIs(front.call_args.args[0], dialog)
            self.assertFalse(overlay.isVisible())
        dock.open_button.click()
        row = overlay.results.itemWidget(overlay.results.currentItem())
        row.findChild(QPushButton).click()
        self.assertNotIn("line_check", dock._open_windows)
        self.assertFalse(dock._stage_buttons["单片处理"].running)
        self.assertFalse(dock._pin_buttons["line_check"]._opened)

    def test_drill_window_import_failure_reports_restart_and_allows_retry(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        tool = dock._tools_by_id["drill_resize"]
        dock._loading_tools.add(tool.tool_id)
        error = ImportError("cannot import name 'paint_animated_checkbox' from 'xytd_cam.ui.widgets.layer_controls'")
        with mock.patch.object(DockWindow, "_window_factory", side_effect=error), self.assertLogs(
            "xytd_cam.ui.dock.dock_window", level="ERROR"
        ) as logs:
            dock._on_tool_ready((tool.tool_id, object(), object(), None))

        self.assertIs(logs.records[0].exc_info[1], error)
        self.assertNotIn(tool.tool_id, dock._loading_tools)
        self.assertNotIn(tool.tool_id, dock._open_windows)
        self.assertTrue(dock._feedback_is_error)
        self.assertIn(tool.name, dock.feedback_label.text())
        self.assertIn("退出工作台", dock.feedback_label.text())

        dock._on_click_tool(tool)
        self.assertTrue(dock.wait_for_launches())
        self.assertIn(tool.tool_id, dock._open_windows)
        self.assertFalse(dock._feedback_is_error)

    def test_tool_runtime_state_lifecycle_planned_badge_and_dual_theme(self) -> None:
        gate_a = threading.Event()
        gate_b = threading.Event()
        service = _ControlledDockService(
            self._make_sample_tools(),
            gates={"t_a": gate_a, "t_b": gate_b},
            fail_ids={"t_b"},
        )
        dock = self._track(DockWindow(service, preview_mode=True))
        btn_a = dock._tool_buttons["t_a"]
        btn_b = dock._tool_buttons["t_b"]
        btn_disabled = dock._tool_buttons["t_disabled"]

        self.assertFalse(btn_disabled.isEnabled())
        self.assertIn("待上线", btn_disabled.toolTip())
        btn_disabled.set_runtime_state(opened=True, loading=True)
        self.assertTrue(btn_disabled._open_dot.isHidden())
        self.assertTrue(btn_disabled._loading_lbl.isHidden())
        self.assertEqual(btn_a._open_dot.width(), 6)
        self.assertEqual(btn_a._open_dot.height(), 6)

        # 1. 点击工具进入加载态：显示旋转指示、不显示圆点
        with mock.patch.object(DockWindow, "_window_factory", return_value=_FakeToolWindow):
            dock._on_click_tool(btn_a.tool)
            self.assertFalse(btn_a._loading_lbl.isHidden())
            self.assertTrue(btn_a._open_dot.isHidden())

            # 2. 上下文就绪并打开窗口：显示松绿圆点、隐藏旋转指示
            gate_a.set()
            self.assertTrue(dock.wait_for_launches())
            self.assertTrue(btn_a._loading_lbl.isHidden())
            self.assertFalse(btn_a._open_dot.isHidden())
            self.assertIn(LIGHT_COLORS.brand_accent, btn_a._open_dot.styleSheet())

            # 3. 切换深色主题时圆点颜色同步更新
            self._theme_mgr.apply_theme(THEME_DARK, persist=False)
            self._app.processEvents()
            self.assertIn(DARK_COLORS.brand_accent, btn_a._open_dot.styleSheet())

            # 4. 再次点击已打开工具：切回窗口并保持已打开态
            dock._on_click_tool(btn_a.tool)
            self.assertFalse(btn_a._open_dot.isHidden())
            self.assertTrue(btn_a._loading_lbl.isHidden())

            # 5. 关闭子窗触发 _unregister：自动清除已打开圆点
            dlg = dock._open_windows["t_a"].dialog
            dlg.close()
            self._app.processEvents()
            self.assertNotIn("t_a", dock._open_windows)
            self.assertTrue(btn_a._open_dot.isHidden())

        # 6. 启动失败路径：进入 loading 后失败收敛，清除 loading 且不显示 opened
        dock._on_click_tool(btn_b.tool)
        self.assertFalse(btn_b._loading_lbl.isHidden())
        gate_b.set()
        self.assertTrue(dock.wait_for_launches())
        self.assertTrue(btn_b._loading_lbl.isHidden())
        self.assertTrue(btn_b._open_dot.isHidden())

    def test_multi_screen_free_position_restore_clamp_and_preview_isolation(self) -> None:
        primary = _FakeScreen("DISPLAY1", QRect(0, 0, 1920, 1080))
        secondary = _FakeScreen("DISPLAY2", QRect(1920, 0, 1920, 1080))

        # 1. 初始化优先按持久化 dock_pos + dock_screen 恢复，不强制磁吸回边缘
        with mock.patch("xytd_cam.ui.dock.dock_window._load_dock_prefs", return_value={
            "dock_pos": [2300, 140],
            "dock_screen": "DISPLAY2",
        }), mock.patch("xytd_cam.ui.dock.dock_window._save_dock_prefs") as save_mock, \
             mock.patch.object(QApplication, "screens", return_value=[primary, secondary]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=primary), \
             mock.patch.object(QApplication, "screenAt", return_value=primary):
            dock = self._track(DockWindow(_PreviewDockService(), preview_mode=False))
            self.assertEqual(dock.x(), 2300)
            self.assertEqual(dock.y(), 140)

            # 2. 拖拽到副屏任意坐标释放：停在原地不回弹贴边，并持久化 dock_pos 与 dock_screen
            dock._drag_offset = QPoint(10, 10)
            dock.move(2520, 160)
            with mock.patch.object(QApplication, "screenAt", return_value=secondary):
                release = QMouseEvent(
                    QEvent.MouseButtonRelease, QPointF(10, 10), QPointF(2530, 170),
                    Qt.LeftButton, Qt.NoButton, Qt.NoModifier,
                )
                dock.mouseReleaseEvent(release)
            dock.flush_prefs()
            self.assertEqual(dock.x(), 2520)
            self.assertEqual(dock.y(), 160)
            self.assertEqual(dock._dock_screen, "DISPLAY2")
            save_mock.assert_called()
            saved_payload = save_mock.call_args.args[0]
            self.assertEqual(saved_payload["dock_pos"], [2520, 160])
            self.assertEqual(saved_payload["dock_screen"], "DISPLAY2")

            # 3. 拖出副屏外释放：自动钳位在副屏可用区域内防出屏
            dock._drag_offset = QPoint(10, 10)
            dock.move(3800, 950)
            with mock.patch.object(QApplication, "screenAt", return_value=secondary):
                dock.mouseReleaseEvent(release)
            self.assertLessEqual(dock.x() + dock.width(), 3840)
            self.assertLessEqual(dock.y() + dock.height(), 1080)
            clamped_pos = [dock.x(), dock.y()]

        # 拖拽模拟结束后恢复真实保存逻辑，确认关闭窗口时只写入本例的临时文件。
        def check_close_save():
            self.assertTrue(all(sip.isdeleted(w) and sip.isdeleted(w.floating_ball) for w in self._tracked))
            saved = json.loads(self._prefs_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["dock_pos"], clamped_pos)
            self.assertEqual(saved["dock_screen"], "DISPLAY2")

        self.addCleanup(check_close_save)

        # 4. 找不到持久化屏幕时安全回退主屏，并兼容老配置 dock_side="left"
        with mock.patch("xytd_cam.ui.dock.dock_window._load_dock_prefs", return_value={
            "dock_side": "left",
            "dock_screen": "MISSING_DISPLAY",
        }), mock.patch.object(QApplication, "screens", return_value=[primary]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=primary), \
             mock.patch.object(QApplication, "screenAt", return_value=None):
            dock_fallback = self._track(DockWindow(_PreviewDockService(), preview_mode=False))
            self.assertIs(dock_fallback._target_screen(), primary)
            self.assertEqual(dock_fallback.x(), 10)

        # 5. preview_mode=True 拖放和收展悬浮球均不写盘
        with mock.patch("xytd_cam.ui.dock.dock_window._save_dock_prefs") as save_mock, \
             mock.patch.object(QApplication, "screens", return_value=[primary, secondary]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=primary), \
             mock.patch.object(QApplication, "screenAt", return_value=secondary):
            dock_preview = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
            dock_preview._drag_offset = QPoint(10, 10)
            dock_preview.move(2250, 120)
            dock_preview.mouseReleaseEvent(QMouseEvent(
                QEvent.MouseButtonRelease, QPointF(10, 10), QPointF(2260, 130),
                Qt.LeftButton, Qt.NoButton, Qt.NoModifier,
            ))
            dock_preview._set_collapsed(True)
            dock_preview._set_collapsed(False)
            dock_preview.flush_prefs()
            save_mock.assert_not_called()

    def test_feedback_single_timer_anti_stomp_and_borderless_style(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock.show()
        self._app.processEvents()

        self.assertTrue(dock._feedback_timer.isSingleShot())

        # 1. 成功态启动单一定时器；新消息覆盖时先停旧定时器，避免踩踏
        dock._show_feedback("第一条成功提示", is_error=False, auto_hide_ms=60)
        self.assertTrue(dock._feedback_timer.isActive())
        self.assertFalse(dock.feedback_label.isHidden())

        # 立即覆盖为报错消息（即使传了 auto_hide_ms，报错态也绝不自动隐藏）
        dock._show_feedback("发生严重错误", is_error=True, auto_hide_ms=60)
        self.assertFalse(dock._feedback_timer.isActive())
        self.assertEqual(dock.feedback_label.text(), "发生严重错误")
        self.assertFalse(dock.feedback_label.isHidden())

        # 等待超过前一条消息原定的 60ms，报错消息仍保持可见
        QTest.qWait(100)
        self.assertFalse(dock.feedback_label.isHidden())
        self.assertEqual(dock.feedback_label.text(), "发生严重错误")

        # 2. 正常自动隐藏路径在到期后隐藏
        dock._on_launch_finished(DockLaunchResult(True, "makedwg", "启动成功"))
        self.assertTrue(dock._feedback_timer.isActive())
        dock._show_feedback("短时提示", is_error=False, auto_hide_ms=40)
        QTest.qWait(90)
        self.assertTrue(dock.feedback_label.isHidden())

        # 3. 样式检查：彻底去除 border-left 硬竖条，并在浅/深双主题下渲染纯无框色阶横幅
        def left_pixel_color(widget) -> QColor:
            img = widget.grab().toImage()
            x = max(1, round(2 * img.devicePixelRatioF()))
            return img.pixelColor(x, img.height() // 2)

        for theme in (THEME_LIGHT, THEME_DARK):
            self._theme_mgr.apply_theme(theme, persist=False)
            self._app.processEvents()

            dock._show_feedback("操作完成", is_error=False)
            self._app.processEvents()
            css_ok = self._app.styleSheet().split('QLabel[feedback]', 1)[1].split("}", 1)[0]
            self.assertNotIn("border-left", css_ok)
            self.assertEqual(dock.feedback_label.palette().window().color(), QColor(COLORS.status_success_bg))
            self.assertEqual(dock.feedback_label.palette().windowText().color(), QColor(COLORS.status_success_fg))
            self.assertEqual(left_pixel_color(dock.feedback_label), QColor(COLORS.status_success_bg))

            dock._show_feedback("执行异常", is_error=True)
            self._app.processEvents()
            css_err = self._app.styleSheet().split('QLabel[feedback]', 1)[1].split("}", 1)[0]
            self.assertNotIn("border-left", css_err)
            self.assertEqual(dock.feedback_label.palette().window().color(), QColor(COLORS.status_danger_bg))
            self.assertEqual(dock.feedback_label.palette().windowText().color(), QColor(COLORS.status_danger_fg))
            self.assertEqual(left_pixel_color(dock.feedback_label), QColor(COLORS.status_danger_bg))


if __name__ == "__main__":
    unittest.main()
