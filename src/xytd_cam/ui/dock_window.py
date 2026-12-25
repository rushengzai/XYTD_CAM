"""鑫盈通达 CAM 贴边侧栏主窗口（护眼松绿 · 精密工作台）。"""

from __future__ import annotations

import importlib
import logging
import os
import sys
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal,
)
from PyQt5.QtGui import QColor, QCursor, QFontMetrics, QKeySequence, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QApplication, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QShortcut, QSizePolicy, QVBoxLayout, QWidget,
)

from xytd_cam.core.diagnostic_trace import observe_task
from xytd_cam.core.step_naming import (
    PRESET_CUSTOM, PRESET_LABELS, PRESET_NET_PCS, PRESET_ORIG_EDIT, ROLE_LABELS,
    STEP_NAMING_PRESETS, STEP_ROLES, StepNamingConfig, load_step_naming_config,
    parse_alias_text, save_step_naming_config,
)
from .base_dialog import BaseToolDialog, SegmentedControl, repolish
from .contracts import (
    COPPER_TOOLS, GEOMETRY_TOOLS, OPERATION_TOOLS, DockLaunchResult, DockToolItem,
    FengbianRequest, GenesisConnectionStatus, OriginRequest, OriginResult,
)
from .diagnostic_actions import new_task
from .dock_ball import _FloatingBallWidget
from .dock_controls import (
    _ChevronIcon, _CollapsibleSection, _GroupHeaderButton, _LoadingSpinnerLabel, _StatusDot, _ToolCardButton,
)
from .dock_layout import _DockLayout
from .dock_menu import _DockMenu, _PREVIOUS_GROUP_NAMES
from .dock_status import _DockStatus, _EDGE_MARGIN, _EXPANDED_WIDTH, _restore_line_check_context
from .liquid_theme import (
    LiquidThemeController, get_theme_manager,
    load_dock_prefs as _load_dock_prefs, save_dock_prefs as _save_dock_prefs,
)
from .step_naming_dialog import StepNamingDialog
from .tokens import APP_TITLE_DOCK, APP_VERSION, BRAND_SHORT, COLORS, FONTS, RADII, SPACING, THEME_DARK
from .window_utils import (
    bring_to_front, ensure_qt_app, install_smooth_scroll, load_logo_pixmap, make_vector_icon, set_window_topmost,
)

__all__ = ["DockLaunchResult", "DockToolItem", "DockWindow", "GenesisConnectionStatus", "StepNamingDialog"]

_WINDOW_FACTORY_SPECS: Dict[str, Tuple[str, str]] = {
    "makedwg": (".makedwg_window", "MakeDwgWindow"),
    "makedwg_smt": (".makedwg_smt_window", "MakeDwgSmtWindow"),
    "fengbian_pnl": (".fengbian_window", "FengbianWindow"),
    "fengbian_set": (".fengbian_window", "FengbianWindow"),
    "output_tgz": (".output_tgz_window", "OutputTgzWindow"),
    "output_dxf": (".output_dxf_window", "OutputDxfWindow"),
    "output_gerber": (".output_gerber_window", "OutputGerberWindow"),
    "output_drl": (".output_drl_window", "OutputDrlWindow"),
    "stretch_edge": (".stretch_edge_window", "StretchEdgeWindow"),
    "char_edit": (".char_edit_window", "CharEditWindow"),
    "align_frame": (".align_frame_window", "AlignFrameWindow"),
    "add_mark_smt": (".add_mark_smt_window", "AddMarkSmtWindow"),
    "endhole": (".endhole_window", "EndholeWindow"),
    "gold_area": (".gold_area_window", "GoldAreaWindow"),
    "slot_add_one": (".slot_add_one_window", "SlotAddOneWindow"),
    "delete_dup_hole": (".delete_dup_hole_window", "DeleteDupHoleWindow"),
    "drill_resize": (".drill_resize_window", "DrillResizeWindow"),
    **{name: (".origin_window", "OriginWindow")
       for name in (*GEOMETRY_TOOLS, *OPERATION_TOOLS) if name != "select_pad"},
    "analyze_width_spacing": (".line_check_window", "LineCheckWindow"),
    "line_check": (".line_check_window", "LineCheckWindow"),
    **{name: (".copper_script_window", "CopperScriptWindow") for name in COPPER_TOOLS},
}
_WINDOW_FACTORY_CACHE: Dict[str, Any] = {}


class DockWindow(_DockLayout, _DockMenu, _DockStatus, QWidget):
    """无边框始终置顶工作台主窗口，支持自由拖动停放、半透明悬浮球收展、搜索与非模态多窗体调度。"""

    connection_updated = pyqtSignal(object)
    launch_finished = pyqtSignal(object)
    tool_ready = pyqtSignal(object)

    def __init__(self, service: Any, *, preview_mode: bool = False) -> None:
        self._app = ensure_qt_app()
        super().__init__()
        self._service = service
        self._preview_mode = preview_mode
        self._tools: Tuple[DockToolItem, ...] = service.list_tools()
        self._tools_by_id: Dict[str, DockToolItem] = {tool.tool_id: tool for tool in self._tools}
        raw_group_order = getattr(service, "list_groups", None)
        self._group_order: Tuple[str, ...] = tuple(raw_group_order()) if callable(raw_group_order) else ()
        self._collapsed = False
        self._prev_quit_on_last_window_closed: Optional[bool] = None
        self._in_run_loop = False
        prefs = {} if preview_mode else _load_dock_prefs()
        raw_side, raw_screen = prefs.get("dock_side"), prefs.get("dock_screen")
        self._legacy_side = raw_side if raw_side in ("left", "right") else "right"
        self._dock_screen: Optional[str] = raw_screen.strip() or None if isinstance(raw_screen, str) else None
        self._dock_pos: Optional[QPoint] = self._parse_point(prefs.get("dock_pos"))
        self._ball_pos: Optional[QPoint] = self._parse_point(prefs.get("ball_pos"))
        self._geometry_initialized, self._pinned = False, True
        self._loading_tools: Set[str] = set()
        self._launch_tasks, self._open_windows, self._tool_buttons = {}, {}, {}
        self._keyboard_active_btn: Optional[_ToolCardButton] = None
        # RPC 每次启动工具都会新建服务。进度随工作台存活，关子窗时不保留窗口或服务。
        self._tool_progress = {
            k: {} for k in ("prepare_origin", "makedwg", "makedwg_smt", "line_check", "analyze_width_spacing")
        }
        self._closed = self._brought_once = self._last_connected = self._feedback_is_error = False
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.timeout.connect(self._hide_feedback)
        self._raw_status_text = "检测连接中…"
        self._drag_offset: Optional[QPoint] = None
        self._group_sections: "OrderedDict[str, Dict[str, object]]" = OrderedDict()
        raw_folded = prefs.get("group_collapsed")
        self._group_collapsed: Dict[str, bool] = (
            {str(k): bool(v) for k, v in raw_folded.items()} if isinstance(raw_folded, dict) else {}
        )
        raw_recent = prefs.get("recent_tools")
        self._recent_tools: List[str] = [
            str(tid) for tid in raw_recent if isinstance(tid, str) and tid in self._tools_by_id
        ][:8] if isinstance(raw_recent, list) else []
        self._active_view_tab: str = "all"
        for group, previous in _PREVIOUS_GROUP_NAMES.items():
            if previous in self._group_collapsed:
                self._group_collapsed.setdefault(group, self._group_collapsed.pop(previous))

        self.setWindowTitle(APP_TITLE_DOCK)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window | Qt.WindowStaysOnTopHint)
        self.setProperty("canvas", True)

        self.connection_updated.connect(self._apply_connection_status)
        self.launch_finished.connect(self._on_launch_finished)
        self.tool_ready.connect(self._on_tool_ready)

        self._build_ui()
        self.floating_ball = _FloatingBallWidget()
        self.floating_ball.expand_requested.connect(lambda: self._set_collapsed(False))
        self.floating_ball.exit_requested.connect(self.close)
        self.floating_ball.position_changed.connect(self._on_ball_moved)
        self.floating_ball.set_status(self._last_connected, self._raw_status_text)
        self._init_menu_sections()
        self._sync_view_tab_labels()
        self._rebuild_groups()
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self._focus_search)
        self._liquid_controller = LiquidThemeController(
            self,
            initial_theme=get_theme_manager().current_theme,
            apply_theme_fn=self._apply_theme_from_controller,
        )
        get_theme_manager().theme_changed.connect(self._on_theme_changed)
        self._refresh_theme_styles()
        self._apply_geometry()

        # 周期性低开销检测 Genesis 在线状态
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(8000)
        self._poll_timer.timeout.connect(self._refresh_connection_async)
        self._poll_timer.start()
        QTimer.singleShot(150, self._refresh_connection_async)

    def _persist_prefs(self) -> None:
        if self._preview_mode:
            return
        payload: Dict[str, object] = {
            "group_collapsed": self._group_collapsed,
            "recent_tools": list(self._recent_tools[:8]),
        }
        if self._dock_pos is not None:
            payload["dock_pos"] = [self._dock_pos.x(), self._dock_pos.y()]
        if self._ball_pos is not None:
            payload["ball_pos"] = [self._ball_pos.x(), self._ball_pos.y()]
        if self._dock_screen:
            payload["dock_screen"] = self._dock_screen
        _save_dock_prefs(payload)

    def _focus_search(self) -> None:
        if self._collapsed:
            self._set_collapsed(False)
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _record_recent_tool(self, tool_id: str) -> None:
        if tool_id not in self._tools_by_id:
            return
        updated = [tool_id] + [tid for tid in self._recent_tools if tid != tool_id]
        self._recent_tools = updated[:8]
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

    @staticmethod
    def _window_factory(tool_id: str):
        cached = _WINDOW_FACTORY_CACHE.get(tool_id)
        if cached is not None:
            return cached
        spec = _WINDOW_FACTORY_SPECS.get(tool_id)
        if spec is None:
            return None
        module_name, cls_name = spec
        module = importlib.import_module(module_name, __package__)
        factory = getattr(module, cls_name)
        _WINDOW_FACTORY_CACHE[tool_id] = factory
        return factory

    def wait_for_launches(self, timeout_ms: int = 5000) -> bool:
        """等待侧栏正在进行的工具上下文拉取完成（供单测使用）。"""
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while self._loading_tools and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        QApplication.processEvents()
        return not self._loading_tools

    def _on_click_tool(self, tool: DockToolItem) -> None:
        existing = self._open_windows.get(tool.tool_id)
        if existing is not None:
            dlg = getattr(existing, "dialog", existing)
            try:
                if dlg.isVisible():
                    dlg.showNormal()
                    dlg.raise_()
                    dlg.activateWindow()
                    bring_to_front(dlg, keep_on_top=getattr(dlg, "_pinned", False))
                    self._sync_tool_button_state(tool.tool_id)
                    self._show_feedback(f"已切回「{tool.name}」窗口", is_error=False, auto_hide_ms=2000)
                    return
            except RuntimeError:
                pass
            self._open_windows.pop(tool.tool_id, None)
            self._sync_tool_button_state(tool.tool_id)

        if tool.tool_id in self._loading_tools:
            self._sync_tool_button_state(tool.tool_id)
            self._show_feedback(f"正在读取「{tool.name}」上下文，请稍候…", is_error=False)
            return

        self._loading_tools.add(tool.tool_id)
        self._sync_tool_button_state(tool.tool_id)
        self._show_feedback(f"正在读取「{tool.name}」上下文…", is_error=False)
        resume_keys = (tuple(self._tool_progress.get(tool.tool_id, ()))
                       if tool.tool_id in ("prepare_origin", "makedwg", "makedwg_smt") else ())
        line_memory = (dict(self._tool_progress.get(tool.tool_id, {}))
                       if tool.tool_id in ("line_check", "analyze_width_spacing") else None)
        task = self._launch_tasks[tool.tool_id] = new_task(self, tool)

        def worker() -> None:
            with observe_task(task):
                launch()

        def launch() -> None:
            try:
                service = self._service.create_tool_service(tool.tool_id)
                res = None
                if tool.tool_id in ("fengbian_pnl", "fengbian_set"):
                    if hasattr(service, "run_if_ready"):
                        context, res = service.run_if_ready()
                    else:
                        context = service.load_context()
                        if not getattr(context, "missing_layers", ()) and getattr(context, "active_pairs", ()):
                            res = service.run(FengbianRequest(context.job, context.step, context.mode))
                elif resume_keys:
                    context = service.load_context(resume_keys=resume_keys)
                else:
                    context = _restore_line_check_context(service, service.load_context(), line_memory)
                if tool.tool_id == "select_pad":
                    if context.ready and context.work_layer:
                        res = service.run(OriginRequest(context.job, context.step, tool.tool_id,
                                                        layers=(context.work_layer,)))
                    else:
                        res = OriginResult(False, context.error_message or "请先指定工作层。")
                if tool.tool_id == "delete_plus_layers" and context.ready:
                    from xytd_cam.modules.origin_common import plus_layers
                    if not plus_layers(context.layers):
                        res = OriginResult(True, "当前料号没有以三个加号结尾的图层。")
                if res is not None:
                    if res.ok:
                        msg = res.message or f"{tool.name}已完成。"
                        self.tool_ready.emit((tool.tool_id, None, None, DockLaunchResult(True, tool.tool_id, msg)))
                    else:
                        msg = res.message or f"{tool.name}执行失败。"
                        self.tool_ready.emit((tool.tool_id, None, None, DockLaunchResult(False, tool.tool_id, msg)))
                    return
                self.tool_ready.emit((tool.tool_id, service, context, None))
            except Exception as exc:
                task["exc"] = exc
                self.tool_ready.emit(
                    (tool.tool_id, None, None, DockLaunchResult(False, tool.tool_id, f"启动{tool.name}失败：{exc}"))
                )

        threading.Thread(target=worker, daemon=True).start()

    def _on_tool_ready(self, payload: object) -> None:
        tool_id, service, context, direct_result = payload  # type: ignore[misc]
        self._loading_tools.discard(tool_id)
        task = self._launch_tasks.pop(tool_id, None)
        if self._closed:
            return
        self._sync_tool_button_state(tool_id)
        if direct_result is not None:
            self._on_launch_finished(direct_result, task)
            return

        tool = self._tools_by_id.get(tool_id)
        tool_name = tool.name if tool is not None else tool_id
        try:
            factory = self._window_factory(tool_id)
        except ImportError:
            logging.getLogger(__name__).exception("导入工具窗体失败：%s", tool_id)
            message = f"「{tool_name}」加载失败。请退出工作台后重新启动，若仍失败请查看日志。"
            self._on_launch_finished(DockLaunchResult(False, tool_id, message), task)
            return
        if factory is None:
            self._on_launch_finished(DockLaunchResult(False, tool_id, f"未注册工具窗体：{tool_id}"))
            return

        try:
            options = {}
            if tool_id in self._tool_progress:
                options["progress"] = self._tool_progress[tool_id]
            if tool_id in GEOMETRY_TOOLS or tool_id in OPERATION_TOOLS:
                options["action"] = tool_id
            elif tool_id == "analyze_width_spacing":
                options["origin"] = True
            elif tool_id in COPPER_TOOLS:
                options["tool_id"] = tool_id
            win = factory(service, context, parent=None, **options)
            dlg = win.open_modeless()
        except Exception as exc:
            self._on_launch_finished(DockLaunchResult(False, tool_id, f"打开「{tool_name}」窗体失败：{exc}"), task)
            return

        self._record_context_error(task, context)
        self._update_active_context_strip(context)
        self._record_recent_tool(tool_id)
        self._open_windows[tool_id] = win
        self._sync_tool_button_state(tool_id)

        def _unregister(tid: str = tool_id, w: object = win) -> None:
            if self._open_windows.get(tid) is w:
                self._open_windows.pop(tid, None)
                if not self._closed:
                    self._sync_tool_button_state(tid)

        if hasattr(dlg, "window_closed"):
            dlg.window_closed.connect(_unregister)
        prefix = "预览模式：" if self._preview_mode else ""
        self._on_launch_finished(DockLaunchResult(True, tool_id, f"{prefix}已打开「{tool_name}」"))

    def _on_toggle_theme(self) -> None:
        self._liquid_controller.toggle(origin_widget=self.btn_theme)

    def _open_theme_dialog(self) -> None:
        from .theme_dialog import ThemeSettingsDialog

        dlg = ThemeSettingsDialog(parent=self)
        if dlg.show_modal() and dlg.saved_spec is not None:
            spec = dlg.saved_spec
            mode_txt = "深色" if spec.mode == THEME_DARK else "浅色"
            self._show_feedback(f"已应用外观主题（{mode_txt} · {spec.accent}）", is_error=False, auto_hide_ms=2600)
        dlg.deleteLater()

    def _open_step_naming_dialog(self) -> None:
        dlg = StepNamingDialog(parent=self)
        if dlg.show_modal() and dlg.saved_config is not None:
            summary = " / ".join(dlg.saved_config.primary_name(r).upper() for r in STEP_ROLES)
            self._show_feedback(f"已更新 Step 命名规范：{summary}", is_error=False, auto_hide_ms=3000)

    def _apply_theme_from_controller(self, theme: str) -> None:
        get_theme_manager().apply_theme(theme, persist=True)

    def _on_theme_changed(self, theme: str) -> None:
        self._liquid_controller.sync_theme_state(theme)
        self._refresh_theme_styles()

    def _on_menu_scrolled(self, _value: int) -> None:
        if hasattr(self, "_liquid_controller") and self._liquid_controller.is_animating:
            self._liquid_controller.cancel_and_commit()

    def closeEvent(self, event) -> None:
        self._closed = True
        if hasattr(self, "_poll_timer"):
            self._poll_timer.stop()
        if hasattr(self, "_feedback_timer"):
            self._feedback_timer.stop()
        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except (TypeError, RuntimeError):
            pass
        if hasattr(self, "floating_ball") and self.floating_ball is not None:
            try:
                self.floating_ball.close()
            except RuntimeError:
                pass
        for win in list(self._open_windows.values()):
            dlg = getattr(win, "dialog", win)
            try:
                dlg.close()
            except RuntimeError:
                pass
        self._open_windows.clear()
        for progress in self._tool_progress.values():
            progress.clear()
        if hasattr(self, "_liquid_controller"):
            self._liquid_controller.cleanup()
        self._restore_quit_policy()
        super().closeEvent(event)
        if self._in_run_loop:
            self._app.quit()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.drag_bar.geometry().contains(event.pos()):
            self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            screen = self._target_screen()
            if screen is not None:
                clamped = self._clamp_pos_to_screen(self.x(), self.y(), self.width(), self.height(), screen)
                if clamped != self.pos():
                    self.move(clamped)
                self._dock_pos = QPoint(self.pos())
                screen_name = screen.name().strip() if hasattr(screen, "name") and screen.name() else ""
                self._dock_screen = screen_name or None
                self._persist_prefs()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._collapsed and not self._closed:
            # 被外部单实例热键唤醒时，自动隐藏悬浮球并同步回展开态，防止双窗并存
            self._collapsed = False
            if hasattr(self, "floating_ball") and self.floating_ball is not None:
                self.floating_ball.hide()
            self._restore_quit_policy()
        if not self._brought_once:
            self._brought_once = True
            QTimer.singleShot(0, lambda: self.isVisible() and bring_to_front(self, keep_on_top=True))

    @property
    def widget(self) -> "DockWindow":
        """兼容历史 `DockWindow.widget` 访问方式。"""
        return self

    def run(self) -> int:
        """显示工作台主窗口并进入 Qt 事件循环。"""
        self._in_run_loop = True
        self.show()
        bring_to_front(self, keep_on_top=True)
        try:
            return self._app.exec_()
        finally:
            self._in_run_loop = False


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewDockService

        DockWindow(_PreviewDockService(), preview_mode=True).run()
