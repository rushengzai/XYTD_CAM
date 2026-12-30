"""鑫盈通达 CAM 贴边侧栏主窗口（护眼松绿 · 精密工作台）。"""

from __future__ import annotations

import importlib
import logging
import threading
from collections import OrderedDict
from contextlib import suppress
from ctypes import wintypes
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QShortcut, QWidget

from xytd_cam.core.diagnostic_trace import observe_task
from xytd_cam.core.job_scope import JobChoiceRequired
from xytd_cam.core.step_naming import STEP_ROLES
from xytd_cam.contracts import (
    COPPER_TOOLS, GEOMETRY_TOOLS, OPERATION_TOOLS, DockLaunchResult, DockToolItem, FENGBIAN_TITLES,
    FengbianRequest, GenesisConnectionStatus, OriginRequest, OriginResult,
)
from ..widgets.diagnostic_center import new_task
from .dock_ball import _FloatingBallWidget
from .dock_controls import _ToolCardButton
from .dock_job_picker import JobChoice, JobPickerDialog, TargetPickerMixin
from .dock_layout import _DockLayout
from .dock_menu import _DockMenu, _PREVIOUS_GROUP_NAMES
from .dock_status import _DockStatus, _restore_line_check_context
from .line_check_placement import DisplayBinding, place_line_dialog
from ..theme.liquid_theme import (
    LiquidThemeController, get_theme_manager,
    load_dock_prefs as _load_dock_prefs, save_dock_prefs as _save_dock_prefs,
)
from ..widgets.step_naming_dialog import StepNamingDialog
from ..theme.tokens import APP_TITLE_DOCK, THEME_DARK
from .tool_skeleton_dialog import (
    FENGBIAN_TOOLS, SKELETON_SHOW_DELAY_MS, _DIRECT_EXEC_TOOLS, _LINE_TOOLS,
    _DockSkeletonMixin, _ToolLoadingSkeletonDialog,
    align_dialog_to_skeleton, attach_modeless_cleanup,
)
from ..widgets.window_utils import bring_to_front, ensure_qt_app, queue_dock_wake

__all__ = ["DockLaunchResult", "DockToolItem", "DockWindow", "GenesisConnectionStatus", "StepNamingDialog"]

RESUME_TOOLS = ("prepare_origin", "makedwg", "makedwg_smt")
LINE_TOOLS = ("line_check", "analyze_width_spacing")


def launch_progress(tool_id, progress):
    """在线程启动前复制当前工具的进度。空线检记忆仍须等待清理。"""
    if tool_id in RESUME_TOOLS:
        return tuple(progress), None
    if tool_id in LINE_TOOLS:
        return (), dict(progress)
    return (), None


def direct_launch_action(tool_id: str, context) -> FengbianRequest | OriginRequest | OriginResult | None:
    """普通 load_context 后返回待执行请求、即时结果或 None（打开窗体）。

    支持 run_if_ready 的封边服务已经自行判断，不能在这里二次发起执行。
    """
    if tool_id in FENGBIAN_TOOLS:
        if not getattr(context, "missing_layers", ()) and getattr(context, "active_pairs", ()):
            return FengbianRequest(context.job, context.step, context.mode)
    elif tool_id == "select_pad":
        if context.ready and context.work_layer:
            return OriginRequest(context.job, context.step, tool_id, layers=(context.work_layer,))
        return OriginResult(False, context.error_message or "请先指定工作层。")
    elif tool_id == "delete_plus_layers" and context.ready:
        from xytd_cam.modules.origin.common import plus_layers
        if not plus_layers(context.layers):
            return OriginResult(True, "当前料号没有以三个加号结尾的图层。")
    return None


_WM_DPICHANGED = 0x02E0


class DockDisplay(DisplayBinding):
    def __init__(self, dock):
        super().__init__(dock, 80)
        self._metrics = None
        self._dpi_pending = False

    def native_event(self, event_type, message):
        if event_type == b"windows_generic_MSG" and wintypes.MSG.from_address(int(message)).message == _WM_DPICHANGED:
            self._dpi_pending = True
            self.schedule()

    def _bind(self):
        window = self.parent().windowHandle()
        if window is None:
            return None
        return self._bind_window(window)

    @staticmethod
    def _snapshot(screen):
        return screen.name(), screen.availableGeometry(), screen.devicePixelRatio()

    def shown(self):
        screen = self._bind()
        if screen is not None and self._metrics is None:
            self._metrics = self._snapshot(screen)
        else:
            self.schedule()

    def _fit_dialogs(self, screen, *, display_changed=False):
        # 原生窗与工作台分别换算 DPI，旧位置可能遮住重试或关闭。只移动同屏有冲突的窗。
        dock = self.parent()
        area, panel = screen.availableGeometry(), dock.frameGeometry()
        for loading, windows in ((True, dock._skeleton_windows), (False, dock._open_windows)):
            for key, window in tuple(windows.items()):
                dialog = window if isinstance(window, QWidget) else getattr(window, "dialog", None)
                if not isinstance(dialog, QWidget) or sip.isdeleted(dialog) or not dialog.isVisible():
                    continue
                if not loading and key not in _LINE_TOOLS:
                    # 仅为原生 DPI 通知补一次复查。工作台拖动或唤醒时保留普通窗的停放位置。
                    display = getattr(dialog, "_tool_display", None)
                    if display_changed and display is not None and dialog.screen() == screen:
                        display.schedule()
                    continue
                if (dialog.isMinimized() or dialog.isMaximized() or dialog.isFullScreen()
                        or dialog.screen() != screen):
                    continue
                frame = dialog.frameGeometry()
                if panel.intersects(frame) or not area.contains(frame):
                    place_line_dialog(dialog, dock, screen, frame.topLeft(), loading=loading)

    def _sync(self):
        dock = self.parent()
        if (dock._closed or dock._collapsed or dock._drag_offset is not None
                or not dock.isVisible() or dock.isMinimized()):
            return
        screen = self._bind()
        if screen is None or not screen.availableGeometry().isValid():
            return
        metrics = self._snapshot(screen)
        if not self._dpi_pending and metrics == self._metrics:
            # 同屏拖动松手或从悬浮球唤醒时，工作台也可能换了位置。
            self._fit_dialogs(screen)
            return
        scale_changed = self._dpi_pending or (self._metrics and metrics[-1] != self._metrics[-1])
        self._metrics, self._dpi_pending = metrics, False
        # Qt 5 的后备缓冲按逻辑尺寸复用。缩放变化但目标尺寸相同时，
        # 先同步绘制一次不同高度，确保下一帧按新物理像素重建缓冲。
        if scale_changed and (dock.width(), dock.height()) == dock._expanded_size(screen):
            dock.resize(dock.width(), dock.height() - 1)
            dock.repaint()
        dock._apply_geometry(screen)
        self._fit_dialogs(screen, display_changed=True)
        dock.update()


def wait_for_line_cleanup() -> None:
    from ..tools.line_check_window import wait_for_line_cleanup as wait_for_cleanup
    wait_for_cleanup()


_WINDOW_FACTORY_SPECS: Dict[str, Tuple[str, str]] = {
    "makedwg": ("..tools.makedwg_window", "MakeDwgWindow"),
    "makedwg_smt": ("..tools.makedwg_smt_window", "MakeDwgSmtWindow"),
    **{f"fengbian_{mode}": ("..tools.fengbian_window", "FengbianWindow") for mode in FENGBIAN_TITLES},
    "output_tgz": ("..tools.output_tgz_window", "OutputTgzWindow"),
    "output_dxf": ("..tools.output_dxf_window", "OutputDxfWindow"),
    "output_gerber": ("..tools.output_gerber_window", "OutputGerberWindow"),
    "output_drl": ("..tools.output_drl_window", "OutputDrlWindow"),
    "stretch_edge": ("..tools.stretch_edge_window", "StretchEdgeWindow"),
    "char_edit": ("..tools.char_edit_window", "CharEditWindow"),
    "align_frame": ("..tools.align_frame_window", "AlignFrameWindow"),
    "add_mark_smt": ("..tools.add_mark_smt_window", "AddMarkSmtWindow"),
    "endhole": ("..tools.endhole_window", "EndholeWindow"),
    "gold_area": ("..tools.gold_area_window", "GoldAreaWindow"),
    "slot_add_one": ("..tools.slot_add_one_window", "SlotAddOneWindow"),
    "delete_dup_hole": ("..tools.delete_dup_hole_window", "DeleteDupHoleWindow"),
    "drill_resize": ("..tools.drill_resize_window", "DrillResizeWindow"),
    **{name: ("..tools.origin_window", "OriginWindow")
       for name in (*GEOMETRY_TOOLS, *OPERATION_TOOLS) if name != "select_pad"},
    "analyze_width_spacing": ("..tools.line_check_window", "LineCheckWindow"),
    "line_check": ("..tools.line_check_window", "LineCheckWindow"),
    **{name: ("..tools.copper_script_window", "CopperScriptWindow") for name in COPPER_TOOLS},
}
_WINDOW_FACTORY_CACHE: Dict[str, Any] = {}


def tool_window_options(tool_id: str) -> Dict[str, Any]:
    """工作台与离线预览共用的多工具窗体参数。"""
    if tool_id in GEOMETRY_TOOLS or tool_id in OPERATION_TOOLS:
        return {"action": tool_id}
    if tool_id == "analyze_width_spacing":
        return {"origin": True}
    if tool_id in COPPER_TOOLS:
        return {"tool_id": tool_id}
    return {}


def _default_window_factory(tool_id: str):
    cached = _WINDOW_FACTORY_CACHE.get(tool_id)
    if cached is not None:
        return cached
    spec = _WINDOW_FACTORY_SPECS.get(tool_id)
    if spec is None:
        return None
    module = importlib.import_module(spec[0], __package__)
    factory = getattr(module, spec[1])
    _WINDOW_FACTORY_CACHE[tool_id] = factory
    return factory


class DockWindow(_DockLayout, _DockMenu, _DockStatus, _DockSkeletonMixin, TargetPickerMixin, QWidget):
    """无边框始终置顶工作台主窗口，支持自由拖动停放、半透明悬浮球收展、搜索与非模态多窗体调度。"""

    connection_updated = pyqtSignal(object)
    launch_finished = pyqtSignal(object)
    tool_ready = pyqtSignal(object)
    targets_ready = pyqtSignal(object)

    def __init__(self, service: Any, *, preview_mode: bool = False) -> None:
        self._app = ensure_qt_app()
        super().__init__()
        self._service = service
        self._init_target_picker()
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
        self._skeleton_timers: Dict[str, QTimer] = {}
        self._skeleton_delay_ms: int = SKELETON_SHOW_DELAY_MS
        self._skeleton_windows: Dict[str, _ToolLoadingSkeletonDialog] = {}
        self._launch_generations: Dict[str, int] = {}
        self._keyboard_active_btn: Optional[_ToolCardButton] = None
        # RPC 每次启动工具都会新建服务。进度随工作台存活，关子窗时不保留窗口或服务。
        self._tool_progress = {k: {} for k in (*RESUME_TOOLS, *LINE_TOOLS)}
        self._closed = self._brought_once = self._last_connected = self._feedback_is_error = self._conn_check_in_flight = False
        self._last_conn_status: Optional[Tuple[bool, str, str]] = None
        self._window_active = True
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.timeout.connect(self._hide_feedback)
        self._init_prefs_persistence()
        self._raw_status_text = "检测连接中…"
        self._drag_offset: Optional[QPoint] = None
        self._group_sections: "OrderedDict[str, Dict[str, object]]" = OrderedDict()
        raw_folded, raw_recent = prefs.get("group_collapsed"), prefs.get("recent_tools")
        self._group_collapsed: Dict[str, bool] = (
            {str(k): bool(v) for k, v in raw_folded.items()} if isinstance(raw_folded, dict) else {}
        )
        self._recent_tools: List[str] = (
            [str(tid) for tid in raw_recent if isinstance(tid, str) and tid in self._tools_by_id][:8]
            if isinstance(raw_recent, list) else []
        )
        self._active_view_tab: str = "all"
        for group, previous in _PREVIOUS_GROUP_NAMES.items():
            if previous in self._group_collapsed:
                self._group_collapsed.setdefault(group, self._group_collapsed.pop(previous))

        self._display_sync = DockDisplay(self)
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
            self, initial_theme=get_theme_manager().current_theme, apply_theme_fn=self._apply_theme_from_controller,
        )
        get_theme_manager().theme_changed.connect(self._on_theme_changed)
        self._refresh_theme_styles()
        self._apply_geometry()

        # 周期性低开销检测 Genesis 在线状态（展开激活 15s，收起或非激活 45s）
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._refresh_connection_async)
        self._update_poll_interval()
        self._poll_timer.start()
        QTimer.singleShot(150, self._refresh_connection_async)

    def _persist_prefs(self) -> None:
        self._schedule_prefs_save()

    @staticmethod
    def _write_dock_prefs(payload: Dict[str, object]) -> None:
        _save_dock_prefs(payload)

    _window_factory = staticmethod(_default_window_factory)

    def _has_window_factory(self, tool_id: str) -> bool:
        if tool_id in _DIRECT_EXEC_TOOLS:
            return False
        return tool_id in _WINDOW_FACTORY_SPECS or self._window_factory is not _default_window_factory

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

        if self._activate_existing_skeleton(tool):
            return

        if tool.tool_id in self._loading_tools:
            self._sync_tool_button_state(tool.tool_id)
            self._show_feedback(f"正在读取「{tool.name}」上下文，请稍候…", is_error=False)
            return

        self._start_tool_launch(tool)

    def _start_tool_launch(self, tool: DockToolItem) -> None:
        generation = self._next_launch_generation(tool.tool_id)
        self._loading_tools.add(tool.tool_id)
        self._schedule_skeleton_window(tool, generation)
        self._sync_tool_button_state(tool.tool_id)
        self._show_feedback(f"正在读取「{tool.name}」上下文…", is_error=False)
        resume_keys, line_memory = launch_progress(tool.tool_id, self._tool_progress.get(tool.tool_id, {}))
        task = self._launch_tasks[tool.tool_id] = new_task(self, tool)
        target = getattr(self, "_locked_target", None)
        locked = target if isinstance(target, tuple) and len(target) == 2 else None

        def emit_ready(payload: tuple) -> None:
            if not self._closed:
                try:
                    self.tool_ready.emit(payload)
                except RuntimeError:
                    pass

        def worker(service=None) -> None:
            with observe_task(task):
                launch(service)

        def launch(service) -> None:
            try:
                if service is None:
                    service = self._service.create_tool_service(tool.tool_id)
                    options = self._launch_options(service, locked)
                    if options:
                        emit_ready((tool.tool_id, service, JobChoice(options, worker), None, generation))
                        return
                if self._closed or self._launch_tasks.get(tool.tool_id) is not task:
                    return
                res = None
                if tool.tool_id in FENGBIAN_TOOLS and hasattr(service, "run_if_ready"):
                    context, res = service.run_if_ready()
                elif resume_keys:
                    context = service.load_context(resume_keys=resume_keys)
                elif line_memory is not None:
                    wait_for_line_cleanup()
                    if self._closed:
                        return
                    context = _restore_line_check_context(service, memory=None if locked else line_memory)
                else:
                    context = service.load_context()
                    action = direct_launch_action(tool.tool_id, context)
                    res = service.run(action) if isinstance(action, (FengbianRequest, OriginRequest)) else action
                if res is not None:
                    msg = res.message or (f"{tool.name}已完成。" if res.ok else f"{tool.name}执行失败。")
                    emit_ready((tool.tool_id, None, None, DockLaunchResult(bool(res.ok), tool.tool_id, msg), generation))
                    return
                emit_ready((tool.tool_id, service, context, None, generation))
            except JobChoiceRequired as choice:
                emit_ready((tool.tool_id, service, JobChoice(choice.args[0], worker), None, generation))
            except Exception as exc:
                task["exc"] = exc
                emit_ready((tool.tool_id, None, None, DockLaunchResult(False, tool.tool_id, f"启动{tool.name}失败：{exc}"), generation))

        threading.Thread(target=worker, daemon=True).start()

    def _on_tool_ready(self, payload: object) -> None:
        tool_id, service, context, direct_result = payload[:4]  # type: ignore[index]
        generation = payload[4] if len(payload) == 5 else None  # type: ignore[arg-type,index]
        if generation is not None and generation != self._launch_generations.get(tool_id):
            return
        self._cancel_skeleton_timer(tool_id)
        if isinstance(context, JobChoice):
            context.present(self, tool_id, service, generation)
            return
        self._loading_tools.discard(tool_id)
        task = self._launch_tasks.pop(tool_id, None)
        if self._closed:
            return
        self._sync_tool_button_state(tool_id)
        if direct_result is not None:
            if direct_result.ok:
                skeleton = self._skeleton_windows.pop(tool_id, None)
                if skeleton is not None:
                    skeleton.finish_and_replace()
                self._on_launch_finished(direct_result, task)
            else:
                self._handle_launch_failure(tool_id, direct_result.message or "启动失败", task)
            return

        tool = self._tools_by_id.get(tool_id)
        tool_name = tool.name if tool is not None else tool_id
        try:
            factory = self._window_factory(tool_id)
        except ImportError:
            logging.getLogger(__name__).exception("导入工具窗体失败：%s", tool_id)
            message = f"「{tool_name}」加载失败。请退出工作台后重新启动，若仍失败请查看日志。"
            self._handle_launch_failure(tool_id, message, task)
            return
        if factory is None:
            self._handle_launch_failure(tool_id, f"未注册工具窗体：{tool_id}", task)
            return

        try:
            options = tool_window_options(tool_id)
            if tool_id in self._tool_progress:
                options["progress"] = self._tool_progress[tool_id]
            win = factory(service, context, parent=None, **options)
            dlg = win.open_modeless()
        except Exception as exc:
            self._handle_launch_failure(tool_id, f"打开「{tool_name}」窗体失败：{exc}", task)
            return

        skeleton = self._skeleton_windows.pop(tool_id, None)
        align_dialog_to_skeleton(dlg, skeleton, self, tool_id=tool_id)
        if skeleton is not None:
            skeleton.finish_and_replace()

        self._record_context_error(task, context)
        self._update_active_context_strip(context)
        self._record_recent_tool(tool_id)
        self._open_windows[tool_id] = win
        self._sync_tool_button_state(tool_id)
        attach_modeless_cleanup(self, tool_id, win, dlg)
        prefix = "预览模式：" if self._preview_mode else ""
        self._on_launch_finished(DockLaunchResult(True, tool_id, f"{prefix}已打开「{tool_name}」"))

    def _on_toggle_theme(self) -> None:
        self._liquid_controller.toggle(origin_widget=self.btn_theme)

    def _open_theme_dialog(self) -> None:
        from ..widgets.theme_dialog import ThemeSettingsDialog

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

    def _blocking_busy_window(self) -> Optional[Tuple[str, Any]]:
        for tool_id, win in list(self._open_windows.items()):
            try:
                dlg = getattr(win, "dialog", win)
                block_if_busy = getattr(dlg, "_block_if_busy", None)
                if callable(block_if_busy) and block_if_busy() is True:
                    return tool_id, dlg
            except RuntimeError:
                self._open_windows.pop(tool_id, None)
        return None

    def closeEvent(self, event) -> None:
        # 任一工具窗忙碌或线检正在恢复上下文时保留工作台，避免截断正在进行的 Genesis 通信或漏卸载结果。
        busy = self._blocking_busy_window()
        if busy is not None:
            tool_id, dlg = busy
            tool = self._tools_by_id.get(tool_id)
            tool_name = tool.name if tool is not None else tool_id
            self._show_feedback(f"「{tool_name}」正在执行中，请稍候完成后再关闭工作台", is_error=False, auto_hide_ms=3500)
            with suppress(RuntimeError):
                if dlg.isVisible():
                    dlg.showNormal()
                    dlg.raise_()
                    dlg.activateWindow()
                    bring_to_front(dlg, keep_on_top=getattr(dlg, "_pinned", False))
            event.ignore()
            return
        loading_line = next((tid for tid in ("line_check", "analyze_width_spacing") if tid in self._loading_tools), None)
        if loading_line is not None:
            tool = self._tools_by_id.get(loading_line)
            tool_name = tool.name if tool is not None else loading_line
            self._show_feedback(f"「{tool_name}」正在加载上下文，请稍候完成后再关闭工作台", is_error=False, auto_hide_ms=3500)
            event.ignore()
            return
        self._closed = True
        for picker in self.findChildren(JobPickerDialog):
            picker.reject()
        if hasattr(self, "_poll_timer"):
            self._poll_timer.stop()
        if hasattr(self, "_feedback_timer"):
            self._feedback_timer.stop()
        self.flush_prefs()
        with suppress(TypeError, RuntimeError):
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        if getattr(self, "floating_ball", None) is not None:
            with suppress(RuntimeError):
                self.floating_ball.close()
        self._close_all_skeletons()
        for win in list(self._open_windows.values()):
            dlg = getattr(win, "dialog", win)
            with suppress(RuntimeError):
                dlg.close()
        self._open_windows.clear()
        for progress in self._tool_progress.values():
            progress.clear()
        if hasattr(self, "_liquid_controller"):
            self._liquid_controller.cleanup()
        self._restore_quit_policy()
        super().closeEvent(event)
        if self._in_run_loop:
            self._app.quit()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.ActivationChange:
            self._window_active = self.isActiveWindow()
            self._update_poll_interval()
        super().changeEvent(event)

    def event(self, event) -> bool:
        if event.type() in (QEvent.WindowActivate, QEvent.WindowDeactivate):
            self._window_active = event.type() == QEvent.WindowActivate
            self._update_poll_interval()
        return super().event(event)

    def nativeEvent(self, event_type, message):
        if queue_dock_wake(event_type, message, self._wake_from_single_instance):
            return True, 1
        self._display_sync.native_event(event_type, message)
        return super().nativeEvent(event_type, message)

    def _wake_from_single_instance(self) -> None:
        if self._closed:
            return
        if self._collapsed:
            self._set_collapsed(False)
        else:
            bring_to_front(self, keep_on_top=True)
            self._display_sync.schedule()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._display_sync.shown()
        if self._collapsed and not self._closed:
            # 兼容直接调用 show() 的入口，防止双窗并存。
            self._collapsed = False
            self._window_active = True
            if hasattr(self, "floating_ball") and self.floating_ball is not None:
                self.floating_ball.hide()
            self._restore_quit_policy()
            self._update_poll_interval()
        if not self._brought_once:
            self._brought_once = True
            QTimer.singleShot(0, lambda: self.isVisible() and bring_to_front(self, keep_on_top=True))

    @property
    def widget(self) -> "DockWindow":
        """兼容历史 `DockWindow.widget` 访问方式。"""
        return self

    def run(self) -> int:
        """运行工作台，等线检卸载旧结果后再返回并释放单实例锁。"""
        self._in_run_loop = True
        self.show()
        bring_to_front(self, keep_on_top=True)
        try:
            return self._app.exec_()
        finally:
            self._in_run_loop = False
            wait_for_line_cleanup()
