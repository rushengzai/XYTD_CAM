"""Phase 1 工作台心跳收敛与 UI 微卡顿治理单元测试。"""

from __future__ import annotations

import gc
import os
import sys
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QRect
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from xytd_cam.ui.theme import window_effects
from xytd_cam.contracts import DockLaunchResult, DockToolItem, GenesisConnectionStatus
from xytd_cam.ui.widgets.dialog_layout import _ContentHeight, _HeaderCard
from xytd_cam.ui.dock.dock_controls import _ToolCardButton
from xytd_cam.ui.dock.dock_window import DockWindow
from xytd_cam.ui.theme.liquid_theme import get_theme_manager
from xytd_cam.ui.previews.preview import _PreviewDockService
from xytd_cam.ui.theme.tokens import DARK_COLORS, LIGHT_COLORS, THEME_DARK, THEME_LIGHT
from xytd_cam.ui.theme.window_effects import CollapsibleReveal
from xytd_cam.ui.widgets.window_utils import ensure_qt_app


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


class _BlockingConnectionDockService(_PreviewDockService):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.call_count = 0
        self._lock = threading.Lock()

    def check_connection(self) -> GenesisConnectionStatus:
        with self._lock:
            self.call_count += 1
        self.entered.set()
        self.release.wait(timeout=3.0)
        return GenesisConnectionStatus(connected=True, session_id="sid-1", message="Genesis 已连接")


class Phase1UiPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qt_app()

    def setUp(self) -> None:
        self._tracked = []
        self._theme_mgr = get_theme_manager()
        self._orig_theme = self._theme_mgr.current_theme
        self._theme_mgr.apply_theme(THEME_LIGHT, persist=False)
        window_effects._reset_reduced_motion_cache()

    def tearDown(self) -> None:
        for widget in reversed(self._tracked):
            try:
                if hasattr(widget, "_poll_timer"):
                    widget._poll_timer.stop()
                widget.close()
            except RuntimeError:
                pass
        self._app.processEvents()
        window_effects._reset_reduced_motion_cache()
        self._theme_mgr.apply_theme(self._orig_theme, persist=False)

    def _track(self, widget):
        self._tracked.append(widget)
        return widget

    def test_refresh_connection_async_prevents_concurrent_and_busy_calls(self) -> None:
        service = _BlockingConnectionDockService()
        dock = self._track(DockWindow(service, preview_mode=True))
        dock._poll_timer.stop()

        # 阻塞第一次检测，期间并发触发多次 _refresh_connection_async 不应产生重复调用
        dock._refresh_connection_async()
        self.assertTrue(service.entered.wait(timeout=2.0))
        self.assertTrue(dock._conn_check_in_flight)

        for _ in range(5):
            dock._refresh_connection_async()
        self.assertEqual(service.call_count, 1)

        # 放行后台线程后状态复位，可再次触发
        service.release.set()
        deadline = time.monotonic() + 2.0
        while dock._conn_check_in_flight and time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.005)
        self.assertFalse(dock._conn_check_in_flight)
        self.assertEqual(service.call_count, 1)

        # 工具上下文拉取期间直接跳过轮询
        dock._loading_tools.add("makedwg")
        dock._refresh_connection_async()
        self.assertFalse(dock._conn_check_in_flight)
        self.assertEqual(service.call_count, 1)
        dock._loading_tools.clear()

        # 窗口已关闭时直接跳过
        dock._closed = True
        dock._refresh_connection_async()
        self.assertEqual(service.call_count, 1)
        dock._closed = False

    def test_apply_connection_status_dedups_identical_snapshot_but_preserves_theme_refresh(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock._poll_timer.stop()

        status = GenesisConnectionStatus(connected=True, session_id="sess-42", message="Genesis 已连接")
        def assert_connected_colors(colors):
            dock.status_card.ensurePolished()
            self.assertEqual(dock.status_card.palette().window().color(), QColor(colors.bg_header_tint))
            dot = dock.status_dot.grab().toImage()
            self.assertEqual(dot.pixelColor(dot.rect().center()), QColor(colors.brand_accent))

        with mock.patch("xytd_cam.ui.dock.dock_status.repolish", wraps=window_effects.repolish) as card_css, \
             mock.patch.object(dock.floating_ball, "set_status", wraps=dock.floating_ball.set_status) as ball_status:
            dock._apply_connection_status(status)
            card_css.assert_called_once_with(dock.status_card, connected=True)
            assert_connected_colors(LIGHT_COLORS)
            self.assertEqual(ball_status.call_count, 1)

            # 相同快照不应重复刷新连接卡和悬浮球。
            for _ in range(5):
                dock._apply_connection_status(
                    GenesisConnectionStatus(connected=True, session_id="sess-42", message="Genesis 已连接")
                )
            self.assertEqual(card_css.call_count, 1)
            self.assertEqual(ball_status.call_count, 1)

            # 切换主题时，status_card 样式仍须正常刷新，不受状态去重影响
            self._theme_mgr.apply_theme(THEME_DARK, persist=False)
            self._app.processEvents()
            self.assertGreaterEqual(card_css.call_count, 2)
            card_css.assert_called_with(dock.status_card, connected=True)
            assert_connected_colors(DARK_COLORS)

            # session_id 变化时触发一次正常更新
            prev_card_calls = card_css.call_count
            dock._apply_connection_status(
                GenesisConnectionStatus(connected=True, session_id="sess-99", message="Genesis 已连接")
            )
            self.assertEqual(card_css.call_count, prev_card_calls + 1)
            card_css.assert_called_with(dock.status_card, connected=True)
            self.assertEqual(ball_status.call_count, 2)

    def test_poll_timer_interval_switches_with_collapse_activation_and_rpc_success(self) -> None:
        screen = _FakeScreen("DISPLAY1", QRect(0, 0, 1920, 1080))
        with mock.patch.object(QApplication, "screens", return_value=[screen]), \
             mock.patch.object(QApplication, "primaryScreen", return_value=screen), \
             mock.patch.object(QApplication, "screenAt", return_value=screen):
            dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
            self.assertEqual(dock._poll_timer.interval(), 15000)

            # 折叠为悬浮球 -> 45000 ms
            dock._set_collapsed(True)
            self._app.processEvents()
            self.assertEqual(dock._poll_timer.interval(), 45000)

            # 展开激活态 -> 15000 ms
            dock._set_collapsed(False)
            self._app.processEvents()
            self.assertEqual(dock._poll_timer.interval(), 15000)

            # 窗口失活 -> 45000 ms；重新激活 -> 15000 ms
            QApplication.sendEvent(dock, QEvent(QEvent.WindowDeactivate))
            self.assertEqual(dock._poll_timer.interval(), 45000)
            QApplication.sendEvent(dock, QEvent(QEvent.WindowActivate))
            self.assertEqual(dock._poll_timer.interval(), 15000)

            # 离线态下工具 RPC 成功返回，自动置为已连接并重置 _poll_timer
            dock._apply_connection_status(GenesisConnectionStatus(connected=False, message="离线"))
            self.assertFalse(dock._last_connected)
            with mock.patch.object(dock._poll_timer, "start", wraps=dock._poll_timer.start) as timer_start:
                dock._on_launch_finished(DockLaunchResult(True, "makedwg", "已打开"))
                self.assertTrue(dock._last_connected)
                timer_start.assert_called_once_with(15000)

    def test_reduced_motion_cache_calls_win32_once_within_ttl(self) -> None:
        if sys.platform != "win32":
            self.skipTest("仅 Windows 平台调用 SystemParametersInfoW")

        window_effects._reset_reduced_motion_cache()
        fake_now = [100.0]

        def fake_spi(_action, _param, pv_param, _flags):
            # 模拟客户端动画关闭（enabled = 0 -> 减动效开启）
            pv_param._obj.value = 0
            return 1

        with mock.patch.object(window_effects.time, "monotonic", side_effect=lambda: fake_now[0]), \
             mock.patch("ctypes.windll.user32.SystemParametersInfoW", side_effect=fake_spi) as spi_mock:
            results = [window_effects.is_reduced_motion_enabled() for _ in range(100)]
            self.assertTrue(all(results))
            self.assertEqual(spi_mock.call_count, 1)

            # 超过 5 秒 TTL 后重新查询一次
            fake_now[0] += 5.1
            self.assertTrue(window_effects.is_reduced_motion_enabled())
            self.assertEqual(spi_mock.call_count, 2)

            # 手动重置缓存后立即重新查询
            window_effects._reset_reduced_motion_cache()
            self.assertTrue(window_effects.is_reduced_motion_enabled())
            self.assertEqual(spi_mock.call_count, 3)

    def test_modeless_tool_dialogs_deleted_from_top_level_widgets_after_close(self) -> None:
        dock = self._track(DockWindow(_PreviewDockService(), preview_mode=True))
        dock._poll_timer.stop()

        tool_ids = ("makedwg", "output_dxf", "output_gerber", "output_tgz")
        closed_titles = []
        for tool_id in tool_ids:
            tool = dock._tools_by_id[tool_id]
            dock._on_click_tool(tool)
            self.assertTrue(dock.wait_for_launches())
            self.assertIn(tool_id, dock._open_windows)
            dlg = dock._open_windows[tool_id].dialog
            title = dlg.windowTitle()
            closed_titles.append(title)
            self.assertTrue(dlg.close())
            # 关闭后同步读取 Python 属性不受 deleteLater 影响
            self.assertTrue(dlg._closed)
            self.assertNotIn(tool_id, dock._open_windows)
            del dlg

        self._app.processEvents()
        gc.collect()
        self._app.processEvents()

        remaining_titles = {w.windowTitle() for w in QApplication.topLevelWidgets() if w is not dock}
        for title in closed_titles:
            self.assertNotIn(title, remaining_titles, f"已关闭窗体仍滞留于 topLevelWidgets：{title}")

    def test_tool_card_hover_avoids_inline_stylesheet_and_header_uses_partial_update(self) -> None:
        tool = DockToolItem("demo", "测试工具", "单片处理", enabled=True, badge="V1.0")
        btn = self._track(_ToolCardButton(tool))
        btn.show()
        self._app.processEvents()

        with mock.patch.object(btn, "setStyleSheet", wraps=btn.setStyleSheet) as btn_css, \
             mock.patch.object(btn._name_lbl, "setStyleSheet", wraps=btn._name_lbl.setStyleSheet) as lbl_css, \
             mock.patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=True):
            QApplication.sendEvent(btn, QEvent(QEvent.Enter))
            self.assertEqual(btn._accent_bar.height(), 20)
            self.assertEqual(btn.property("hovered"), "true")
            QApplication.sendEvent(btn, QEvent(QEvent.Leave))
            self.assertEqual(btn._accent_bar.height(), 14)
            self.assertEqual(btn.property("hovered"), "false")
            self.assertEqual(btn_css.call_count, 0)
            self.assertEqual(lbl_css.call_count, 0)
        self.assertFalse(btn.grab().isNull())

        # _HeaderCard._on_step 仅局部重绘底部 3px 区域
        header = self._track(_HeaderCard())
        header.resize(320, 48)
        with mock.patch.object(header, "update", wraps=header.update) as upd_mock:
            header._on_step(0.5)
            upd_mock.assert_called_once_with(0, 45, 320, 3)

    def test_content_height_defers_sync_while_collapsible_reveal_animates(self) -> None:
        win = self._track(QWidget())
        win.resize(300, 120)
        layout = QVBoxLayout(win)
        child = QLabel("动态内容行", win)
        reveal = CollapsibleReveal(child, win, enter_ms=120, exit_ms=100)
        layout.addWidget(reveal)
        helper = _ContentHeight(win)
        win.show()
        self._app.processEvents()

        with mock.patch("xytd_cam.ui.theme.window_effects.is_reduced_motion_enabled", return_value=False):
            reveal.set_revealed(True, animate=True)
            self.assertTrue(reveal.is_animating)
            with mock.patch.object(helper, "sync", wraps=helper.sync) as sync_mock:
                for _ in range(10):
                    QApplication.sendEvent(win, QEvent(QEvent.LayoutRequest))
                self._app.processEvents()
                self.assertEqual(sync_mock.call_count, 0)
                reveal._anim.setCurrentTime(reveal._anim.duration())
                reveal._anim.stop()
                reveal._on_finished()
                self._app.processEvents()
                self.assertEqual(sync_mock.call_count, 1)


if __name__ == "__main__":
    unittest.main()
