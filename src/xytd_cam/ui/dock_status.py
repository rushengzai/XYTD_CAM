"""Dock status."""

from __future__ import annotations

import inspect
import logging
import sys
import threading
import time
from contextlib import suppress
from typing import Dict, Optional, Tuple
from PyQt5.QtCore import QPoint, QTimer
from PyQt5.QtWidgets import QApplication
from xytd_cam.core.diagnostics import record
from xytd_cam.core.step_naming import SerialPrefsWriter
from .contracts import DockLaunchResult, GenesisConnectionStatus
from .diagnostic_actions import new_task
from .dock_ball import BALL_DIAMETER, clamp_dock_position
from .dock_controls import _StatusDot
from .tokens import COLORS, RADII
from .window_utils import bring_to_front, set_window_topmost


_EXPANDED_WIDTH = 308
_EDGE_MARGIN = 10
_POLL_INTERVAL_ACTIVE_MS = 15000
_POLL_INTERVAL_IDLE_MS = 45000
_PREFS_DEBOUNCE_MS = 500
_LOGGER = logging.getLogger(__name__)

# 旧分组名也用于侧栏搜索和已保存的折叠状态。


class _DockStatus:
    def _init_prefs_persistence(self) -> None:
        self._prefs_writer = SerialPrefsWriter(_LOGGER)
        self._pending_prefs: Optional[Dict[str, object]] = None
        self._prefs_timer = QTimer(self)
        self._prefs_timer.setSingleShot(True)
        self._prefs_timer.setInterval(_PREFS_DEBOUNCE_MS)
        self._prefs_timer.timeout.connect(self._submit_pending_prefs)

    def _build_prefs_payload(self) -> Dict[str, object]:
        payload: Dict[str, object] = {
            "group_collapsed": dict(self._group_collapsed),
            "recent_tools": list(self._recent_tools[:8]),
        }
        if self._dock_pos is not None:
            payload["dock_pos"] = [self._dock_pos.x(), self._dock_pos.y()]
        if self._ball_pos is not None:
            payload["ball_pos"] = [self._ball_pos.x(), self._ball_pos.y()]
        if self._dock_screen:
            payload["dock_screen"] = self._dock_screen
        return payload

    def _schedule_prefs_save(self) -> None:
        if self._preview_mode or getattr(self, "_closed", False):
            return
        self._pending_prefs = self._build_prefs_payload()
        self._prefs_timer.start()

    def _submit_pending_prefs(self) -> None:
        payload = self._pending_prefs
        self._pending_prefs = None
        if payload is None or self._preview_mode:
            return
        self._prefs_writer.submit(self._write_dock_prefs, payload)

    def flush_prefs(self, timeout_ms: int = 5000) -> bool:
        """立即停止防抖定时器，将最新待写偏好同步刷盘并等待后台写盘完成。"""
        timer = getattr(self, "_prefs_timer", None)
        if timer is not None:
            timer.stop()
        payload = getattr(self, "_pending_prefs", None)
        self._pending_prefs = None
        if self._preview_mode:
            payload = None
        writer = getattr(self, "_prefs_writer", None)
        if writer is None:
            if payload is not None:
                self._write_dock_prefs(payload)
            return True
        return writer.flush(
            self._write_dock_prefs if payload is not None else None,
            payload,
            timeout=max(0.05, timeout_ms / 1000.0),
        )

    def _focus_search(self) -> None:
        if self._collapsed:
            self._set_collapsed(False)
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _record_recent_tool(self, tool_id: str) -> None:
        if tool_id not in self._tools_by_id:
            return
        self._recent_tools = ([tool_id] + [tid for tid in self._recent_tools if tid != tool_id])[:8]
        self._sync_view_tab_labels()
        self._persist_prefs()
        if self._active_view_tab == "recent":
            self._filter_groups()

    def _update_active_context_strip(self, context: object) -> None:
        if not hasattr(self, "context_strip"):
            return
        job = str(getattr(context, "job", "") or "").strip()
        step = str(getattr(context, "step", "") or "").strip()
        if not job:
            return
        self.ctx_job_badge.setText(f"JOB: {job.upper()}")
        self.ctx_job_badge.setToolTip(f"最近活跃工单：{job}")
        self.ctx_step_badge.setText(step.upper() if step else "—")
        self.ctx_step_badge.setVisible(bool(step))
        self.context_strip.setVisible(True)

    def wait_for_launches(self, timeout_ms: int = 5000) -> bool:
        """等待侧栏正在进行的工具上下文拉取完成（供单测使用）。"""
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while self._loading_tools and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        QApplication.processEvents()
        QApplication.processEvents()
        return not self._loading_tools

    def _record_context_error(self, task, context):
        with suppress(Exception):
            if task and getattr(context, "error_message", ""):
                task["context"] = {k: getattr(context, k, "") for k in ("job", "step", "work_layer")}
                record(task, "读取工具上下文失败", context.error_message)

    def _update_poll_interval(self, *, restart: bool = False) -> None:
        timer = getattr(self, "_poll_timer", None)
        if timer is None or getattr(self, "_closed", False):
            return
        is_active_expanded = (not getattr(self, "_collapsed", False)) and bool(getattr(self, "_window_active", True))
        target = _POLL_INTERVAL_ACTIVE_MS if is_active_expanded else _POLL_INTERVAL_IDLE_MS
        was_running = timer.isActive()
        if timer.interval() != target:
            timer.setInterval(target)
        if restart and was_running:
            timer.start(target)

    def _mark_rpc_connected(self) -> None:
        if not self._last_connected:
            self._apply_connection_status(GenesisConnectionStatus(connected=True, message="Genesis 已连接"))
        self._update_poll_interval(restart=True)

    def _on_launch_finished(self, result: DockLaunchResult, task=None):
        self._sync_tool_button_state(result.tool_id)
        overlap = False
        if self.isVisible():
            window = self._open_windows.get(result.tool_id) if result.ok else self._get_live_skeleton(result.tool_id)
            if window is not None:
                overlap = self.frameGeometry().intersects(getattr(window, "dialog", window).frameGeometry())
        if result.ok:
            self._mark_rpc_connected()
            message = result.message or "执行完成"
            if overlap:
                message += "，可将工作台收起为悬浮球以查看完整窗口"
            self._show_feedback(message, is_error=False, auto_hide_ms=3000)
            return None
        message = result.message or "启动失败"
        task = task or new_task(self, self._tools_by_id.get(result.tool_id))
        report = record(task, "工具启动或执行失败", message, task.get("exc") or sys.exc_info()[1])
        if report:
            message += "\n" + (f"故障编号 {report['id']}" if report["saved"] else "故障记录未保存")
        if overlap:
            message = "可将工作台收起为悬浮球以查看完整窗口。\n" + message
        self._show_feedback(message, is_error=True)
        return report

    def _hide_feedback(self) -> None:
        if hasattr(self, "_feedback_reveal"):
            self._feedback_reveal.set_revealed(False)
        else:
            self.feedback_label.setVisible(False)

    def _show_feedback(self, text: str, is_error: bool, auto_hide_ms: int = 0) -> None:
        self._feedback_timer.stop()
        self._feedback_is_error = bool(is_error)
        self._refresh_feedback_style()
        self.feedback_label.setText(text)
        if hasattr(self, "_feedback_reveal"):
            was_revealed = self._feedback_reveal.is_revealed()
            self._feedback_reveal.set_revealed(True)
            if was_revealed:
                self._feedback_reveal.sync_height()
        else:
            self.feedback_label.setVisible(True)
        if not self._feedback_is_error and auto_hide_ms > 0:
            self._feedback_timer.start(int(auto_hide_ms))

    def _refresh_feedback_style(self) -> None:
        bg = COLORS.status_danger_bg if self._feedback_is_error else COLORS.status_success_bg
        fg = COLORS.status_danger_fg if self._feedback_is_error else COLORS.status_success_fg
        self.feedback_label.setProperty("role", "secondary")
        self.feedback_label.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: none;"
            f"border-radius: {RADII.control}px; padding: 6px 10px;"
        )

    def _refresh_connection_async(self) -> None:
        if getattr(self, "_conn_check_in_flight", False) or getattr(self, "_closed", False) or getattr(self, "_loading_tools", None):
            return
        self._conn_check_in_flight = True

        def worker() -> None:
            try:
                try:
                    status = self._service.check_connection()
                except Exception as exc:
                    status = GenesisConnectionStatus(connected=False, message=f"检测异常：{exc}")
                if not getattr(self, "_closed", False):
                    with suppress(RuntimeError):
                        self.connection_updated.emit(status)
            finally:
                self._conn_check_in_flight = False

        threading.Thread(target=worker, daemon=True).start()

    def _apply_connection_status(self, status: GenesisConnectionStatus) -> None:
        is_connected = bool(status.connected)
        raw_text = status.message or ("已连接" if is_connected else "未连接")
        session_id = str(getattr(status, "session_id", "") or "")
        snapshot = (is_connected, raw_text, session_id)
        if getattr(self, "_last_conn_status", None) == snapshot and self._last_connected == is_connected:
            return
        self._last_conn_status = snapshot
        was_connected = self._last_connected
        self._last_connected = is_connected
        self._refresh_status_card_style()
        if not was_connected and is_connected and hasattr(self.status_dot, "trigger_pulse"):
            self.status_dot.trigger_pulse()
        elif not is_connected and hasattr(self.status_dot, "stop_pulse"):
            self.status_dot.stop_pulse()
        self._raw_status_text = raw_text
        self.status_text.setText(raw_text)
        self.status_text.setToolTip(f"{raw_text}\n{session_id}" if session_id else raw_text)
        if hasattr(self, "floating_ball") and self.floating_ball is not None:
            self.floating_ball.set_status(is_connected, self._raw_status_text)

    def _refresh_status_card_style(self) -> None:
        color = COLORS.brand_accent if self._last_connected else COLORS.text_muted
        self._set_dot_color(color)
        if self._last_connected:
            self.status_card.setStyleSheet(
                f'QFrame[card="true"] {{ background-color: {COLORS.bg_header_tint};'
                f"border: 1px solid {COLORS.card_border}; border-radius: {RADII.card}px; }}"
            )
        else:
            self.status_card.setStyleSheet("")

    def _set_dot_color(self, color: str) -> None:
        if isinstance(self.status_dot, _StatusDot):
            self.status_dot.set_color(color)
        else:
            radius = min(RADII.pill, self.status_dot.width() // 2, self.status_dot.height() // 2)
            self.status_dot.setStyleSheet(f"background-color: {color}; border-radius: {radius}px;")

    def _find_screen_by_name(self, name: Optional[str]):
        if not name:
            return None
        for screen in QApplication.screens():
            if screen is not None and screen.name() == name:
                return screen
        return None

    def _screen_for_point(self, point: Optional[QPoint]):
        if point is not None:
            screen = QApplication.screenAt(point)
            if screen is not None:
                return screen
        return None

    def _target_screen(self, *, prefer_saved: bool = False):
        if prefer_saved:
            saved = self._find_screen_by_name(self._dock_screen)
            if saved is not None:
                return saved
        ref_point = (
            self.floating_ball.frameGeometry().center()
            if getattr(self, "_collapsed", False) and hasattr(self, "floating_ball") and self.floating_ball is not None
            else self.frameGeometry().center()
        )
        screen = QApplication.screenAt(ref_point)
        if screen is not None:
            return screen
        saved = self._find_screen_by_name(self._dock_screen)
        if saved is not None:
            return saved
        return QApplication.primaryScreen()

    @staticmethod
    def _expanded_size(screen) -> Tuple[int, int]:
        geo = screen.availableGeometry()
        # 高缩放会减少逻辑像素，屏幕放得下时保留底栏所需的默认宽度。
        width = min(_EXPANDED_WIDTH, max(1, geo.width() - _EDGE_MARGIN * 2))
        height = min(geo.height() - _EDGE_MARGIN * 2, max(520, int(geo.height() * 0.84)))
        return width, height

    @staticmethod
    def _clamp_pos_to_screen(x: int, y: int, width: int, height: int, screen, *, margin: int = 0) -> QPoint:
        return clamp_dock_position(x, y, width, height, screen, margin=margin)

    def _default_expanded_pos(self, screen, width: int, height: int) -> QPoint:
        geo = screen.availableGeometry()
        y = geo.y() + max(_EDGE_MARGIN, (geo.height() - height) // 2)
        if self._legacy_side == "left":
            x = geo.x() + _EDGE_MARGIN
        else:
            x = geo.x() + geo.width() - width - _EDGE_MARGIN
        return self._clamp_pos_to_screen(x, y, width, height, screen, margin=_EDGE_MARGIN)

    def _ball_pos_from_expanded(self) -> Tuple[QPoint, object]:
        screen = self._target_screen()
        if screen is None:
            return QPoint(self.x() + max(0, self.width() - BALL_DIAMETER), self.y()), None
        raw_x = self.x() + self.width() - BALL_DIAMETER
        raw_y = self.y()
        return self._clamp_pos_to_screen(raw_x, raw_y, BALL_DIAMETER, BALL_DIAMETER, screen), screen

    def _expanded_pos_from_ball(self, ball_pos: QPoint) -> Tuple[QPoint, int, int, object]:
        center = QPoint(ball_pos.x() + BALL_DIAMETER // 2, ball_pos.y() + BALL_DIAMETER // 2)
        screen = self._screen_for_point(center) or self._target_screen()
        if screen is None:
            return QPoint(ball_pos), _EXPANDED_WIDTH, 600, None
        width, height = self._expanded_size(screen)
        geo = screen.availableGeometry()
        if center.x() >= geo.x() + geo.width() // 2:
            raw_x = ball_pos.x() + BALL_DIAMETER - width
        else:
            raw_x = ball_pos.x()
        raw_y = ball_pos.y()
        clamped = self._clamp_pos_to_screen(raw_x, raw_y, width, height, screen)
        return clamped, width, height, screen

    def _apply_geometry(self, screen=None) -> None:
        if screen is None:
            screen = self._target_screen(prefer_saved=not self._geometry_initialized)
        if screen is None:
            return
        width, height = self._expanded_size(screen)
        self.setMinimumWidth(width)
        self.setMaximumWidth(width)
        if self._dock_pos is not None:
            pos = self._clamp_pos_to_screen(self._dock_pos.x(), self._dock_pos.y(), width, height, screen)
        else:
            pos = self._default_expanded_pos(screen, width, height)
        self.setGeometry(pos.x(), pos.y(), width, height)
        self._dock_pos = QPoint(pos)
        self._geometry_initialized = True
        if hasattr(screen, "name") and screen.name():
            self._dock_screen = screen.name().strip() or None

    @staticmethod
    def _parse_point(raw: object) -> Optional[QPoint]:
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            try:
                return QPoint(int(raw[0]), int(raw[1]))
            except (TypeError, ValueError):
                return None
        return None

    def _restore_quit_policy(self) -> None:
        if self._prev_quit_on_last_window_closed is not None:
            self._app.setQuitOnLastWindowClosed(self._prev_quit_on_last_window_closed)
            self._prev_quit_on_last_window_closed = None

    def _on_ball_moved(self, pos: QPoint, screen_name: str) -> None:
        self._ball_pos = QPoint(pos)
        if screen_name:
            self._dock_screen = screen_name
        self._persist_prefs()

    def _set_collapsed(self, collapsed: bool) -> None:
        if hasattr(self, "_liquid_controller") and self._liquid_controller.is_animating:
            self._liquid_controller.cancel_and_commit()
        collapsed = bool(collapsed)
        if collapsed == self._collapsed:
            return
        if collapsed:
            self._dock_pos = QPoint(self.x(), self.y())
            # 先按展开窗口选屏，隐藏的球可能仍停留在上一次收起的屏幕。
            ball_pos, screen = self._ball_pos_from_expanded()
            self._collapsed = True
            self._ball_pos = QPoint(ball_pos)
            if screen is not None and hasattr(screen, "name") and screen.name():
                self._dock_screen = screen.name().strip() or self._dock_screen
            if self._prev_quit_on_last_window_closed is None:
                self._prev_quit_on_last_window_closed = self._app.quitOnLastWindowClosed()
                self._app.setQuitOnLastWindowClosed(False)
            self.floating_ball.set_status(self._last_connected, self._raw_status_text)
            self.floating_ball.move(ball_pos)
            self.hide()
            self.floating_ball.show()
            set_window_topmost(self.floating_ball, True)
            self._update_poll_interval()
            self._persist_prefs()
        else:
            anchor = self.floating_ball.pos() if self.floating_ball.isVisible() else (self._ball_pos or self.pos())
            self._collapsed = False
            self.floating_ball.hide()
            pos, width, height, screen = self._expanded_pos_from_ball(anchor)
            self.setMinimumWidth(width)
            self.setMaximumWidth(width)
            self.setGeometry(pos.x(), pos.y(), width, height)
            self._dock_pos = QPoint(pos)
            if screen is not None and hasattr(screen, "name") and screen.name():
                self._dock_screen = screen.name().strip() or self._dock_screen
            self._window_active = True
            self.show()
            bring_to_front(self, keep_on_top=True)
            self._restore_quit_policy()
            self._update_poll_interval()
            self._persist_prefs()


def _supports_preferred_step(load_context) -> bool:
    try:
        params = inspect.signature(load_context).parameters
    except (TypeError, ValueError):
        return False
    param = params.get("preferred_step")
    if param is not None:
        return param.kind != inspect.Parameter.POSITIONAL_ONLY
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


def _restore_line_check_context(service, context=None, memory=None):
    """重开线宽线距时优先通过 preferred_step 单次 RPC 直达上次 Step，旧替身自动回退。"""
    saved_job = str(memory.get("job") or "").strip() if isinstance(memory, dict) else ""
    saved_step = str(memory.get("last_step") or "").strip() if isinstance(memory, dict) else ""
    if context is None:
        if saved_step and _supports_preferred_step(service.load_context):
            try:
                loaded = service.load_context(preferred_step=saved_step)
            except TypeError:
                loaded = None
            if loaded is not None:
                loaded_job = str(getattr(loaded, "job", "") or "").strip()
                loaded_step = str(getattr(loaded, "step", "") or "").strip()
                if (saved_job and loaded_job and loaded_job.casefold() != saved_job.casefold()
                        and loaded_step.casefold() == saved_step.casefold()):
                    return service.load_context()
                return loaded
        context = service.load_context()
    if not (saved_job and saved_step):
        return context
    current_job = str(getattr(context, "job", "") or "").strip()
    current_step = str(getattr(context, "step", "") or "").strip()
    if current_job.casefold() != saved_job.casefold():
        return context
    steps = tuple(getattr(context, "steps", ()) or ())
    matched = next((s for s in steps if s.casefold() == saved_step.casefold()), "")
    if matched and matched.casefold() != current_step.casefold():
        try:
            return service.load_context(step=matched)
        except Exception:
            pass
    return context
