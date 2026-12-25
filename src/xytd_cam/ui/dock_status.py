"""Dock status."""

from __future__ import annotations

import sys
import threading
from contextlib import suppress
from typing import Optional
from PyQt5.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt
from PyQt5.QtGui import QFontMetrics
from PyQt5.QtWidgets import QApplication, QFrame
from xytd_cam.core.diagnostics import record
from .contracts import DockLaunchResult, GenesisConnectionStatus
from .diagnostic_actions import new_task
from .dock_controls import _StatusDot
from .tokens import COLORS, FONTS, MOTION, RADII
from .window_effects import motion_duration
from .window_utils import make_vector_icon


_EXPANDED_WIDTH = 308
_COLLAPSED_HEIGHT = 40
_EDGE_MARGIN = 10

# 旧分组名也用于侧栏搜索和已保存的折叠状态。


class _DockStatus:
    def _record_context_error(self, task, context):
        with suppress(Exception):
            if task and getattr(context, "error_message", ""):
                task["context"] = {k: getattr(context, k, "") for k in ("job", "step", "work_layer")}
                record(task, "读取工具上下文失败", context.error_message)

    def _on_launch_finished(self, result: DockLaunchResult, task=None) -> None:
        self._sync_tool_button_state(result.tool_id)
        if result.ok:
            self._show_feedback(result.message or "执行完成", is_error=False, auto_hide_ms=3000)
            return
        message = result.message or "启动失败"
        task = task or new_task(self, self._tools_by_id.get(result.tool_id))
        report = record(task, "工具启动或执行失败", message, task.get("exc") or sys.exc_info()[1])
        if report:
            message += "\n" + (f"故障编号 {report['id']}" if report["saved"] else "故障记录未保存")
        self._show_feedback(message, is_error=True)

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
        def worker() -> None:
            try:
                status = self._service.check_connection()
            except Exception as exc:
                status = GenesisConnectionStatus(connected=False, message=f"检测异常：{exc}")
            self.connection_updated.emit(status)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_connection_status(self, status: GenesisConnectionStatus) -> None:
        was_connected = self._last_connected
        is_connected = bool(status.connected)
        self._last_connected = is_connected
        self._refresh_status_card_style()
        if not was_connected and is_connected and hasattr(self.status_dot, "trigger_pulse"):
            self.status_dot.trigger_pulse()
        elif not is_connected and hasattr(self.status_dot, "stop_pulse"):
            self.status_dot.stop_pulse()
        self._raw_status_text = status.message or ("已连接" if status.connected else "未连接")
        self._update_elided_status_text()
        self.status_text.setToolTip(status.session_id or self._raw_status_text)

    def _refresh_status_card_style(self) -> None:
        color = COLORS.brand_accent if self._last_connected else COLORS.text_muted
        self._set_dot_color(color)
        if self._last_connected:
            self.status_card.setStyleSheet(
                f"QFrame {{ background-color: {COLORS.bg_header_tint};"
                f"border: 1px solid {COLORS.card_border}; border-radius: {RADII.card}px; }}"
            )
        else:
            self.status_card.setStyleSheet("")

    def _update_elided_status_text(self) -> None:
        avail = max(90, self.status_text.width() or 140)
        fm = QFontMetrics(self.status_text.font())
        self.status_text.setText(fm.elidedText(self._raw_status_text, Qt.ElideRight, avail))

    def _set_dot_color(self, color: str) -> None:
        css = f"background-color: {color}; border-radius: 4px;"
        if isinstance(self.status_dot, _StatusDot):
            self.status_dot.set_color(color)
        else:
            self.status_dot.setStyleSheet(css)
        if hasattr(self, "collapsed_dot"):
            self.collapsed_dot.setStyleSheet(css)

    def _find_screen_by_name(self, name: Optional[str]):
        if not name:
            return None
        for screen in QApplication.screens():
            if screen is not None and screen.name() == name:
                return screen
        return None

    def _target_screen(self, *, prefer_saved: bool = False):
        if prefer_saved:
            saved = self._find_screen_by_name(self._dock_screen)
            if saved is not None:
                return saved
        screen = QApplication.screenAt(self.frameGeometry().center())
        if screen is not None:
            return screen
        saved = self._find_screen_by_name(self._dock_screen)
        if saved is not None:
            return saved
        return QApplication.primaryScreen()

    def _stop_snap_animation(self) -> None:
        anim = getattr(self, "_snap_anim", None)
        if anim is not None:
            anim.stop()

    def _apply_geometry(self, *, animate: bool = False) -> None:
        self._stop_snap_animation()
        screen = self._target_screen(prefer_saved=not self._geometry_initialized)
        if screen is None:
            return
        geo = screen.availableGeometry()
        width = min(_EXPANDED_WIDTH, int(geo.width() * 0.28))
        if self._collapsed:
            height = _COLLAPSED_HEIGHT
            y = geo.y() + _EDGE_MARGIN
            x = geo.x() + (geo.width() - width) // 2
        else:
            height = min(geo.height() - _EDGE_MARGIN * 2, max(520, int(geo.height() * 0.84)))
            y = geo.y() + max(_EDGE_MARGIN, (geo.height() - height) // 2)
            if self._dock_side == "left":
                x = geo.x() + _EDGE_MARGIN
            else:
                x = geo.x() + geo.width() - width - _EDGE_MARGIN
        self.setMinimumWidth(width)
        self.setMaximumWidth(width)
        dur = motion_duration(MOTION.panel) if (animate and self.isVisible() and not self._collapsed) else 0
        target_pos = QPoint(x, y)
        if dur > 0 and self.pos() != target_pos:
            if self.width() != width or self.height() != height:
                self.resize(width, height)
            anim = getattr(self, "_snap_anim", None)
            if anim is None:
                anim = QPropertyAnimation(self, b"pos", self)
                anim.setEasingCurve(QEasingCurve.OutQuint)
                self._snap_anim = anim
            anim.setDuration(dur)
            anim.setStartValue(self.pos())
            anim.setEndValue(target_pos)
            anim.start()
        else:
            self.setGeometry(x, y, width, height)
        self._geometry_initialized = True
        if not self._dock_screen and hasattr(screen, "name") and screen.name():
            self._dock_screen = screen.name().strip() or None
        self.btn_collapse.setIcon(
            make_vector_icon(
                "chevron_up",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_expand.setIcon(
            make_vector_icon(
                "chevron_down",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self._update_elided_status_text()


def _restore_line_check_context(service, context, memory):
    """同料号重开线宽线距时，若上次停留 Step 仍存在且不同于默认 Step，直接重载该 Step。"""
    if not memory:
        return context
    saved_job = str(memory.get("job") or "").strip()
    saved_step = str(memory.get("last_step") or "").strip()
    current_job = str(getattr(context, "job", "") or "").strip()
    current_step = str(getattr(context, "step", "") or "").strip()
    if not (saved_job and saved_step and current_job.casefold() == saved_job.casefold()):
        return context
    steps = tuple(getattr(context, "steps", ()) or ())
    matched = next((s for s in steps if s.casefold() == saved_step.casefold()), "")
    if matched and matched.casefold() != current_step.casefold():
        try:
            return service.load_context(step=matched)
        except Exception:
            pass
    return context
