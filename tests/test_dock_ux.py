from __future__ import annotations

import threading
import unittest
from unittest import mock

from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QKeyEvent, QMouseEvent
from PyQt5.QtWidgets import QApplication, QDialog

from xytd_cam.ui.contracts import DockLaunchResult, DockToolItem, GenesisConnectionStatus
from xytd_cam.ui.dock_window import DockWindow, _ToolCardButton
from xytd_cam.ui.liquid_theme import get_theme_manager
from xytd_cam.ui.preview import _PreviewDockService
from xytd_cam.ui.tokens import COLORS, DARK_COLORS, LIGHT_COLORS, THEME_DARK, THEME_LIGHT
from xytd_cam.ui.window_utils import ensure_qt_app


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
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._tracked = []
        self._theme_mgr = get_theme_manager()
        self._orig_theme = self._theme_mgr.current_theme
        self._theme_mgr.apply_theme(THEME_LIGHT, persist=False)

    def tearDown(self) -> None:
        for widget in reversed(self._tracked):
            try:
                widget.close()
            except RuntimeError:
                pass
        self._app.processEvents()
        self._theme_mgr.apply_theme(self._orig_theme, persist=False)

    def _track(self, widget):
        self._tracked.append(widget)
        return widget

    def _send_search_key(self, dock: DockWindow, key: int) -> None:
        ev = QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier)
        QApplication.sendEvent(dock.search_input, ev)
        self._app.processEvents()

    def _make_sample_tools(self):
        return (
            DockToolItem("t_a", "线宽检查", "检测", keywords=("line", "check"), enabled=True, badge="V1.0"),
            DockToolItem("t_disabled", "规划中功能", "检测", keywords=("check", "plan"), enabled=False, badge="待上线"),
            DockToolItem("t_b", "孔径检查", "检测", keywords=("drill", "check"), enabled=True, badge="V1.1"),
            DockToolItem("t_c", "输出TGZ", "资料输出", keywords=("tgz", "export"), enabled=True, badge="V1.2"),
        )

    def test_search_keyboard_navigation_enter_escape_and_theme(self) -> None:
        dock = self._track(DockWindow(_ControlledDockService(self._make_sample_tools()), preview_mode=True))
        dock.show()
        self._app.processEvents()

        # 初始无搜索词：无键盘高亮；直接按 Enter 触发首个可见且可用项
        self.assertIsNone(dock._keyboard_active_btn)
        with mock.patch.object(dock, "_on_click_tool") as click_mock:
            self._send_search_key(dock, Qt.Key_Return)
            click_mock.assert_called_once()
            self.assertEqual(click_mock.call_args.args[0].tool_id, "t_a")

        # 输入搜索词：自动高亮首个可见且可用命中项，跳过禁用项
        dock.search_input.setText("check")
        self._app.processEvents()
        btn_a = dock._tool_buttons["t_a"]
        btn_disabled = dock._tool_buttons["t_disabled"]
        btn_b = dock._tool_buttons["t_b"]
        self.assertIs(dock._keyboard_active_btn, btn_a)
        self.assertTrue(btn_a._keyboard_active)
        self.assertIn(LIGHT_COLORS.bg_selected, btn_a.styleSheet())
        self.assertFalse(btn_disabled._keyboard_active)

        # 浅/深双主题切换时高亮底色同步刷新
        self._theme_mgr.apply_theme(THEME_DARK, persist=False)
        self._app.processEvents()
        self.assertIn(DARK_COLORS.bg_selected, btn_a.styleSheet())
        self._theme_mgr.apply_theme(THEME_LIGHT, persist=False)
        self._app.processEvents()
        self.assertIn(LIGHT_COLORS.bg_selected, btn_a.styleSheet())

        # ↓ / ↑ 在可见可用项间循环移动（跳过 t_disabled），并绕回首尾
        self._send_search_key(dock, Qt.Key_Down)
        self.assertIs(dock._keyboard_active_btn, btn_b)
        self.assertFalse(btn_a._keyboard_active)
        self.assertTrue(btn_b._keyboard_active)

        self._send_search_key(dock, Qt.Key_Down)
        self.assertIs(dock._keyboard_active_btn, btn_a)

        self._send_search_key(dock, Qt.Key_Up)
        self.assertIs(dock._keyboard_active_btn, btn_b)

        # Enter / Return 触发当前高亮项
        with mock.patch.object(dock, "_on_click_tool") as click_mock:
            self._send_search_key(dock, Qt.Key_Enter)
            click_mock.assert_called_once()
            self.assertEqual(click_mock.call_args.args[0].tool_id, "t_b")

        # Esc 在搜索词非空时清空搜索词、清除高亮且不退出工作台
        self._send_search_key(dock, Qt.Key_Escape)
        self.assertEqual(dock.search_input.text(), "")
        self.assertIsNone(dock._keyboard_active_btn)
        self.assertFalse(btn_b._keyboard_active)
        self.assertFalse(dock._closed)
        self.assertTrue(dock.isVisible())

        # 左侧竖条在未显示状态下直接同步为 20 / 14
        hidden_btn = _ToolCardButton(self._make_sample_tools()[0])
        self._track(hidden_btn)
        self.assertEqual(hidden_btn._accent_bar.height(), 14)
        hidden_btn.set_keyboard_active(True)
        self.assertEqual(hidden_btn._accent_bar.height(), 20)
        hidden_btn.set_keyboard_active(False)
        self.assertEqual(hidden_btn._accent_bar.height(), 14)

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

        # 未启用工具保留 planned 徽章，set_runtime_state 不会覆盖或隐藏它
        self.assertIsNotNone(btn_disabled._planned_badge)
        self.assertEqual(btn_disabled._planned_badge.property("badge"), "planned")
        self.assertFalse(btn_disabled._planned_badge.isHidden())
        btn_disabled.set_runtime_state(opened=True, loading=True)
        self.assertFalse(btn_disabled._planned_badge.isHidden())
        self.assertTrue(btn_disabled._open_dot.isHidden())
        self.assertTrue(btn_disabled._loading_lbl.isHidden())

        # 验证按钮圆点规格与加载提示角色
        self.assertEqual(btn_a._open_dot.width(), 6)
        self.assertEqual(btn_a._open_dot.height(), 6)
        self.assertEqual(btn_a._loading_lbl.property("role"), "monoSmall")
        self.assertEqual(btn_a._loading_lbl.text(), "…")

        # 1. 点击工具进入加载态：显示 …、不显示圆点
        with mock.patch.object(DockWindow, "_window_factory", return_value=_FakeToolWindow):
            dock._on_click_tool(btn_a.tool)
            self.assertFalse(btn_a._loading_lbl.isHidden())
            self.assertTrue(btn_a._open_dot.isHidden())

            # 2. 上下文就绪并打开窗口：显示松绿圆点、隐藏 …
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

    def test_multi_screen_restore_drag_snap_and_preview_isolation(self) -> None:
        primary = _FakeScreen("DISPLAY1", QRect(0, 0, 1920, 1080))
        secondary = _FakeScreen("DISPLAY2", QRect(1920, 0, 1920, 1080))

        # 1. 初始化优先按持久化 dock_screen 匹配目标屏幕，不再强制拉回主屏
        with mock.patch("xytd_cam.ui.dock_window._load_dock_prefs", return_value={
            "dock_side": "right",
            "dock_screen": "DISPLAY2",
        }), mock.patch("xytd_cam.ui.dock_window._save_dock_prefs") as save_mock, \
             mock.patch.object(QApplication, "screens", return_value=[primary, secondary]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=primary), \
             mock.patch.object(QApplication, "screenAt", return_value=primary):
            dock = self._track(DockWindow(_PreviewDockService(), preview_mode=False))
            self.assertGreaterEqual(dock.x(), 1920)
            self.assertLessEqual(dock.x() + dock.width(), 3840)

            # 2. 拖拽到副屏左侧并释放：按落点屏幕自然吸附在副屏左侧并持久化 dock_screen
            dock._drag_offset = QPoint(10, 10)
            dock.move(2050, 120)
            with mock.patch.object(QApplication, "screenAt", return_value=secondary):
                release = QMouseEvent(
                    QEvent.MouseButtonRelease,
                    QPointF(10, 10),
                    QPointF(2060, 130),
                    Qt.LeftButton,
                    Qt.NoButton,
                    Qt.NoModifier,
                )
                dock.mouseReleaseEvent(release)
            self.assertEqual(dock._dock_side, "left")
            self.assertEqual(dock._dock_screen, "DISPLAY2")
            self.assertEqual(dock.x(), 1920 + 10)
            save_mock.assert_called()
            saved_payload = save_mock.call_args.args[0]
            self.assertEqual(saved_payload["dock_side"], "left")
            self.assertEqual(saved_payload["dock_screen"], "DISPLAY2")

        # 3. 找不到持久化屏幕时安全回退主屏
        with mock.patch("xytd_cam.ui.dock_window._load_dock_prefs", return_value={
            "dock_side": "left",
            "dock_screen": "MISSING_DISPLAY",
        }), mock.patch.object(QApplication, "screens", return_value=[primary]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=primary), \
             mock.patch.object(QApplication, "screenAt", return_value=None):
            dock_fallback = self._track(DockWindow(_PreviewDockService(), preview_mode=False))
            self.assertIs(dock_fallback._target_screen(), primary)
            self.assertEqual(dock_fallback.x(), 10)

        # 4. preview_mode=True 拖放和切换侧边仍不写盘
        with mock.patch("xytd_cam.ui.dock_window._save_dock_prefs") as save_mock, \
             mock.patch.object(QApplication, "screens", return_value=[primary, secondary]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=primary), \
             mock.patch.object(QApplication, "screenAt", return_value=secondary):
            dock_preview = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
            dock_preview._drag_offset = QPoint(10, 10)
            dock_preview.move(2050, 120)
            dock_preview.mouseReleaseEvent(
                QMouseEvent(
                    QEvent.MouseButtonRelease,
                    QPointF(10, 10),
                    QPointF(2060, 130),
                    Qt.LeftButton,
                    Qt.NoButton,
                    Qt.NoModifier,
                )
            )
            dock_preview._on_switch_side()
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
        from PyQt5.QtTest import QTest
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
            css_ok = dock.feedback_label.styleSheet()
            self.assertNotIn("border-left", css_ok)
            self.assertIn(COLORS.status_success_bg, css_ok)
            self.assertIn(COLORS.status_success_fg, css_ok)
            self.assertEqual(left_pixel_color(dock.feedback_label), QColor(COLORS.status_success_bg))

            dock._show_feedback("执行异常", is_error=True)
            self._app.processEvents()
            css_err = dock.feedback_label.styleSheet()
            self.assertNotIn("border-left", css_err)
            self.assertIn(COLORS.status_danger_bg, css_err)
            self.assertIn(COLORS.status_danger_fg, css_err)
            self.assertEqual(left_pixel_color(dock.feedback_label), QColor(COLORS.status_danger_bg))


if __name__ == "__main__":
    unittest.main()
