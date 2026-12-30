"""工具按需加载骨架窗与清理桥接器。"""

from __future__ import annotations

import weakref
from contextlib import suppress
from typing import Any, List, Literal, NamedTuple, Optional

from PyQt5.QtCore import QObject, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QKeySequence, QPainter
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QShortcut, QSizePolicy, QVBoxLayout, QWidget,
)

from ..widgets.base_dialog import BaseToolDialog, CopyButton
from xytd_cam.contracts import COPPER_TOOLS, DockLaunchResult, DockToolItem
from ..widgets.dialog_layout import _ElidedStatusLabel
from ..widgets.dialog_prompts import StatusBanner
from ..theme.liquid_theme import get_theme_manager
from .line_check_placement import _centered, _fit, place_line_dialog, place_tool_dialog
from ..theme.tokens import COLORS, RADII, SPACING, module_version
from ..widgets.window_utils import apply_win10_window_chrome, bring_to_front

FENGBIAN_TOOLS = ("fengbian_pnl", "fengbian_mesh_pnl", "fengbian_set")
_DIRECT_EXEC_TOOLS = frozenset((*FENGBIAN_TOOLS, "select_pad", "delete_plus_layers"))
_LINE_TOOLS = ("line_check", "analyze_width_spacing")
SKELETON_SHOW_DELAY_MS = 180


class SkeletonWindowSpec(NamedTuple):
    width: int
    height: int
    layout_kind: Literal["single", "split"]


_SPLIT = {
    **dict.fromkeys(_LINE_TOOLS, (1040, 768)),
    "drill_resize": (940, 660), "output_gerber": (880, 648), "add_mark_smt": (860, 620),
    "output_dxf": (840, 620), "output_drl": (840, 600), "align_frame": (600, 430),
    **dict.fromkeys(("prepare_origin", "zero_point", "tidy_outline", "build_profile", "construct_pads"), (800, 500)),
    "slot_add_one": (780, 520), "endhole": (760, 560), "stretch_edge": (760, 520),
    **dict.fromkeys(set(COPPER_TOOLS) - {"copper_to_mesh", "mesh_to_copper"}, (690, 480)),
}
_SINGLE = {
    "copy_edit": (664, 400), "delete_plus_layers": (664, 400), "makedwg": (640, 700), "makedwg_smt": (640, 640),
    "delete_dup_hole": (640, 460), "gold_area": (620, 368), "output_tgz": (560, 380),
    **dict.fromkeys(FENGBIAN_TOOLS, (520, 360)),
    "fengbian_vent_pnl": (604, 425), "fengbian_complex": (700, 376),  # 自动高度取预览工单尺寸
    "copper_to_mesh": (480, 380), "mesh_to_copper": (480, 380), "char_edit": (420, 320),
}


def skeleton_spec_for(tool_id: str) -> SkeletonWindowSpec:
    if tool_id in _SPLIT:
        return SkeletonWindowSpec(*_SPLIT[tool_id], "split")
    return SkeletonWindowSpec(*_SINGLE.get(tool_id, (520, 340)), "single")


class _SkeletonBar(QWidget):
    """静态柔和占位条：按比例绘制圆角占位条，不闪烁且实时跟随双主题与换肤。"""

    def __init__(self, ratio: float, strong: bool, parent: QWidget) -> None:
        super().__init__(parent)
        self._width_ratio = ratio
        self._strong = strong
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def paintEvent(self, _event) -> None:
        w, h = float(self.width()), float(self.height())
        if w <= 2.0 or h <= 2.0:
            return
        bar_w = max(24.0, w * self._width_ratio)
        color_hex = COLORS.border if self._strong else COLORS.bg_subtle
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color_hex))
        height = min(h, SPACING.md)
        radius = min(float(RADII.badge), height / 2.0)
        painter.drawRoundedRect(QRectF(0.0, (h - height) / 2, bar_w, height), radius, radius)
        painter.end()


class _ToolLoadingSkeletonDialog(BaseToolDialog):
    """非模态工具骨架加载窗体：延迟反馈、错误态切换、重试恢复与安全取消销毁。"""

    retry_requested = pyqtSignal(str)
    skeleton_cancelled = pyqtSignal(str)

    def __init__(self, tool_id: str, tool_name: str, parent: Optional[QWidget] = None, *,
                 version: Optional[str] = None, loading_message: str = "正在读取工单上下文…") -> None:
        super().__init__(tool_name, parent, version=version or module_version(tool_id))
        self.tool_id = tool_id
        self.tool_name = tool_name
        self._cancelled = False
        self._replacing = False
        self._skeleton_bars: List[_SkeletonBar] = []

        self.setProperty("canvas", True)
        spec = skeleton_spec_for(tool_id)
        self._build_ui(loading_message, spec)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._on_cancel)
        for key in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(key), self, activated=self._on_retry_shortcut)
        self.set_loading_state(loading_message)
        self.finalize_window(spec.width, spec.height, min_w=min(440, spec.width), min_h=min(280, spec.height))

    @property
    def is_loading(self) -> bool:
        return self._state == "loading"

    @property
    def is_error(self) -> bool:
        return self._state == "error"

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def _build_ui(self, loading_message: str, spec: SkeletonWindowSpec) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header_card, _ = self._build_header_card(self.tool_name, loading_message, "读取中…")
        root.addWidget(header_card)

        if spec.layout_kind == "split":
            self._skeleton_body = QWidget(self)
            columns = QHBoxLayout(self._skeleton_body)
            columns.setContentsMargins(0, 0, 0, 0)
            columns.setSpacing(SPACING.md)
            columns.addWidget(self._column(spec.height, listing=True), 4)
            columns.addWidget(self._column(spec.height), 5)
        else:
            self._skeleton_body = self._column(spec.height)
        root.addWidget(self._skeleton_body, 1)

        self._error_container = QWidget(self)
        err_layout = QVBoxLayout(self._error_container)
        err_layout.setContentsMargins(0, 0, 0, 0)
        err_layout.setSpacing(SPACING.sm)

        self.error_banner = StatusBanner(self._error_container, "", level="danger")
        err_layout.addWidget(self.error_banner)

        self.fault_note_label = QLabel("", self._error_container)
        self.fault_note_label.setProperty("role", "muted")
        self.fault_note_label.setWordWrap(True)
        err_layout.addWidget(self.fault_note_label)
        err_layout.addStretch(1)
        root.addWidget(self._error_container, 1)

        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)

        self.status_label = _ElidedStatusLabel("", self)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.status_label, 1)

        self.btn_copy = CopyButton("复制报错", self)
        self.btn_cancel = QPushButton("关闭", self)
        self.btn_retry = QPushButton("重试 / 刷新", self)
        self.btn_retry.setProperty("variant", "primary")
        for button, slot in ((self.btn_copy, self._on_copy_error), (self.btn_cancel, self._on_cancel),
                             (self.btn_retry, self._on_retry_clicked)):
            button.setAutoDefault(False)
            button.setCursor(QCursor(Qt.PointingHandCursor))
            button.clicked.connect(slot)
            footer.addWidget(button)
        root.addLayout(footer)

    def _column(self, height: int, listing: bool = False) -> QFrame:
        def bars(layout, ratios, strong=True):
            for ratio in ratios:
                bar = _SkeletonBar(ratio, strong, layout.parentWidget())
                self._skeleton_bars.append(bar)
                layout.addWidget(bar, 1)

        card = QFrame(self)
        card.setProperty("card", True)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(*([SPACING.md] * 4))
        outer.setSpacing(SPACING.sm)
        bars(outer, (0.38,))
        box = QFrame(card)
        box.setProperty("ruleBox", True)
        inner = QVBoxLayout(box)
        inner.setContentsMargins(*([SPACING.sm] * 4))
        inner.setSpacing(SPACING.xs)
        count = 8 if height >= 580 else 4 if height > 360 else 3
        rows = (0.88, 0.72, 0.56, 0.79, 0.65, 0.92, 0.48, 0.72)
        bars(inner, rows[:count] if not listing else rows[::-1][:count])
        outer.addWidget(box, count + (2 if listing else 0))
        bars(outer, (0.78, 0.46, 0.64, 0.35)[:4 if height >= 580 and not listing else 2], False)
        return card

    def _block_if_busy(self) -> bool:
        return False

    def set_loading_state(self, message: str = "正在读取工单上下文…") -> None:
        text = (message or "正在读取工单上下文…").strip()
        self._state = "loading"
        self._error_message = ""
        self._fault_note = ""
        self.error_banner.set_banner("danger", "")
        self.fault_note_label.clear()
        self.fault_note_label.setVisible(False)
        self._error_container.setVisible(False)
        self._skeleton_body.setVisible(True)
        self._header_subtitle_label.setText(text)
        self._header_job_badge.setText("JOB: 读取中…")
        self.status_label.setText(text)
        self.btn_copy.setVisible(False)
        self.btn_retry.setEnabled(False)
        self.btn_retry.setVisible(False)
        self._header_card.set_busy(True)

    def show_error_state(self, message: str, *, fault_note: str = "") -> None:
        text = (message or "读取工单上下文失败，请重试。").strip()
        note = (fault_note or "").strip()
        self._state = "error"
        self._error_message = text
        self._fault_note = note
        self._header_card.set_busy(False)
        self._skeleton_body.setVisible(False)
        self.error_banner.set_banner("danger", text)
        self.fault_note_label.setText(note)
        self.fault_note_label.setVisible(bool(note))
        self._error_container.setVisible(True)
        self._header_subtitle_label.setText("读取工单上下文失败")
        self._header_job_badge.setText("JOB: 读取失败")
        self.status_label.setText("加载失败，可点击「重试 / 刷新」重新读取")
        self.btn_copy.setVisible(True)
        self.btn_retry.setVisible(True)
        self.btn_retry.setEnabled(True)

    def finish_and_replace(self) -> None:
        """静默关闭并彻底销毁骨架窗体（用于切换至真实工具窗体或主窗退出）。"""
        self._replacing = True
        self._modeless_auto_delete = True
        if not self._closed:
            self.close()
        else:
            self.deleteLater()

    def _on_retry_clicked(self) -> None:
        if self._closed or self._state != "error":
            return
        self.retry_requested.emit(self.tool_id)

    def _on_retry_shortcut(self) -> None:
        if self.btn_retry.isVisible() and self.btn_retry.isEnabled():
            self._on_retry_clicked()

    def _on_copy_error(self) -> None:
        parts = [f"{self.tool_name}加载失败", self._error_message]
        if self._fault_note:
            parts.append(self._fault_note)
        self.btn_copy.copy("\n".join(part for part in parts if part))

    def on_theme_changed(self, _theme: str) -> None:
        for bar in self._skeleton_bars:
            bar.update()
        self.error_banner.refresh()

    def _cleanup_on_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._header_card.set_busy(False)
        with suppress(TypeError, RuntimeError):
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        if not self._replacing:
            self._cancelled = True
            self.skeleton_cancelled.emit(self.tool_id)
            self.window_closed.emit()
        for sig in (self.retry_requested, self.skeleton_cancelled, self.window_closed):
            with suppress(TypeError, RuntimeError):
                sig.disconnect()
        if self._modeless_auto_delete:
            self.deleteLater()

    def showEvent(self, event) -> None:
        # 跳过 BaseToolDialog.showEvent 中的 lambda 单次定时器，改由 open_modeless 完成前台唤醒。
        super(BaseToolDialog, self).showEvent(event)
        apply_win10_window_chrome(self)


class _ModelessCloseBridge(QObject):
    """无循环引用闭包的非模态工具窗关闭桥接器，挂接在目标对话框对象树上。"""

    def __init__(self, dock: Any, tool_id: str, win: Any, dlg: QObject) -> None:
        super().__init__(dlg)
        self._dock_ref = weakref.ref(dock)
        self._tool_id = tool_id
        self._win_ref = weakref.ref(win)
        self._dlg_ref = weakref.ref(dlg)

    def on_window_closed(self) -> None:
        dlg = self._dlg_ref()
        if dlg is not None and hasattr(dlg, "window_closed"):
            with suppress(TypeError, RuntimeError):
                dlg.window_closed.disconnect(self.on_window_closed)
        dock = self._dock_ref()
        win = self._win_ref()
        if dock is not None and win is not None:
            dock._on_tool_window_closed(self._tool_id, win)
        if dlg is not None and hasattr(dlg, "deleteLater"):
            with suppress(RuntimeError):
                dlg.deleteLater()


def attach_modeless_cleanup(dock: Any, tool_id: str, win: Any, dlg: Any) -> None:
    """将真实工具窗的关闭注销与延迟回收绑定到独立 QObject 桥接器上。"""
    if hasattr(dlg, "window_closed"):
        bridge = _ModelessCloseBridge(dock, tool_id, win, dlg)
        dlg.window_closed.connect(bridge.on_window_closed)


def align_dialog_to_skeleton(dlg: Any, skeleton: Optional[_ToolLoadingSkeletonDialog], dock=None, *, tool_id: str = "") -> None:
    """沿用骨架的外框中心。直接打开时使用工作台所在主工作区。"""
    if skeleton is None:
        if dock is not None and isinstance(dlg, QWidget):
            screen = dock._target_screen()
            if screen is not None:
                place = place_line_dialog if tool_id in _LINE_TOOLS else place_tool_dialog
                place(dlg, dock, screen)
        return
    try:
        if not skeleton.isVisible():
            return
        center = skeleton.frameGeometry().center()
        screen = QApplication.screenAt(center)
        if dock is not None and isinstance(dlg, QWidget):
            screen = screen or dock._target_screen()
            if screen is not None:
                place = place_line_dialog if skeleton.tool_id in _LINE_TOOLS else place_tool_dialog
                place(dlg, dock, screen, anchor_center=center)
                return
        screen = screen or QApplication.primaryScreen()
        if screen is not None and isinstance(dlg, QWidget):
            area = screen.availableGeometry()
            margins = dlg.frameGeometry().size() - dlg.size()
            available = area.size() - margins
            if not available.isEmpty() and dlg.size().boundedTo(available) != dlg.size():
                dlg.setMinimumSize(dlg.minimumSize().boundedTo(available))
                dlg.resize(dlg.size().boundedTo(available))
        size = dlg.frameGeometry().size() if isinstance(dlg, QWidget) else QSize(dlg.width(), dlg.height())
        target = _centered(center, size)
        if screen is not None:
            target = _fit(screen.availableGeometry(), target, size).topLeft()
        dlg.move(target)
    except RuntimeError:
        pass


def format_fault_note(report: Optional[dict]) -> str:
    """将故障诊断记录格式化为骨架错误区辅助提示。"""
    if not report:
        return ""
    return f"故障编号 {report['id']}" if report.get("saved") else "故障记录未保存"


class _DockSkeletonMixin:
    """工作台骨架窗体生命周期、竞态代次与重试/取消协调混入类。"""

    def _next_launch_generation(self, tool_id: str) -> int:
        gen = self._launch_generations.get(tool_id, 0) + 1
        self._launch_generations[tool_id] = gen
        return gen

    def _get_live_skeleton(self, tool_id: str) -> Optional[_ToolLoadingSkeletonDialog]:
        skeleton = self._skeleton_windows.get(tool_id)
        if skeleton is None:
            return None
        try:
            if skeleton._closed or not skeleton.isVisible():
                self._skeleton_windows.pop(tool_id, None)
                return None
        except RuntimeError:
            self._skeleton_windows.pop(tool_id, None)
            return None
        return skeleton

    def _cancel_skeleton_timer(self, tool_id: str) -> None:
        timer = self._skeleton_timers.pop(tool_id, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _schedule_skeleton_window(self, tool: DockToolItem, generation: int) -> None:
        key = tool.tool_id
        if not self._has_window_factory(key) or self._get_live_skeleton(key) is not None:
            return
        self._cancel_skeleton_timer(key)
        if self._skeleton_delay_ms <= 0:
            self._open_skeleton_window(tool)
            return

        def show_if_loading():
            if self._skeleton_timers.get(key) is not timer:
                return
            self._cancel_skeleton_timer(key)
            if (not self._closed and key in self._loading_tools
                    and self._launch_generations.get(key) == generation
                    and key not in self._open_windows and self._get_live_skeleton(key) is None):
                self._open_skeleton_window(tool)

        timer = self._skeleton_timers[key] = QTimer(self)
        timer.setSingleShot(True)
        timer.setTimerType(Qt.PreciseTimer)
        timer.timeout.connect(show_if_loading)
        timer.start(self._skeleton_delay_ms)

    def _open_skeleton_window(self, tool: DockToolItem) -> _ToolLoadingSkeletonDialog:
        skeleton = _ToolLoadingSkeletonDialog(tool.tool_id, tool.name, parent=None)
        skeleton.retry_requested.connect(self._on_skeleton_retry)
        skeleton.skeleton_cancelled.connect(self._on_skeleton_cancelled)
        self._skeleton_windows[tool.tool_id] = skeleton
        skeleton.open_modeless()
        if self.isVisible():
            screen = self._target_screen()
            if screen is not None:
                place_line_dialog(skeleton, self, screen)
        return skeleton

    def _activate_existing_skeleton(self, tool: DockToolItem) -> bool:
        skeleton = self._get_live_skeleton(tool.tool_id)
        if skeleton is None:
            return False
        skeleton.showNormal()
        skeleton.raise_()
        skeleton.activateWindow()
        bring_to_front(skeleton, keep_on_top=False)
        if skeleton.is_error and tool.tool_id not in self._loading_tools:
            self._on_skeleton_retry(tool.tool_id)
        else:
            self._sync_tool_button_state(tool.tool_id)
            self._show_feedback(f"正在读取「{tool.name}」上下文，请稍候…", is_error=False)
        return True

    def _on_skeleton_cancelled(self, tool_id: str) -> None:
        self._cancel_skeleton_timer(tool_id)
        if self._closed:
            return
        self._skeleton_windows.pop(tool_id, None)
        self._next_launch_generation(tool_id)
        was_loading = tool_id in self._loading_tools
        self._loading_tools.discard(tool_id)
        self._launch_tasks.pop(tool_id, None)
        self._sync_tool_button_state(tool_id)
        if was_loading:
            tool = self._tools_by_id.get(tool_id)
            name = tool.name if tool is not None else tool_id
            self._show_feedback(f"已取消打开「{name}」", is_error=False, auto_hide_ms=1800)

    def _on_skeleton_retry(self, tool_id: str) -> None:
        if self._closed or tool_id in self._loading_tools or tool_id in self._open_windows:
            return
        tool = self._tools_by_id.get(tool_id)
        if tool is None:
            return
        skeleton = self._get_live_skeleton(tool_id)
        if skeleton is not None:
            skeleton.set_loading_state()
            bring_to_front(skeleton, keep_on_top=False)
        self._start_tool_launch(tool)

    def _on_tool_window_closed(self, tool_id: str, win: object) -> None:
        if self._open_windows.get(tool_id) is win:
            self._open_windows.pop(tool_id, None)
            if not self._closed:
                self._sync_tool_button_state(tool_id)

    def _handle_launch_failure(self, tool_id: str, message: str, task=None) -> None:
        self._cancel_skeleton_timer(tool_id)
        report = self._on_launch_finished(DockLaunchResult(False, tool_id, message), task)
        skeleton = self._get_live_skeleton(tool_id)
        if skeleton is None and not self._closed and self._has_window_factory(tool_id):
            tool = self._tools_by_id.get(tool_id)
            if tool is not None:
                skeleton = self._open_skeleton_window(tool)
                if self.isVisible() and self.frameGeometry().intersects(skeleton.frameGeometry()):
                    self._show_feedback("可将工作台收起为悬浮球以查看完整窗口。\n" + self.feedback_label.text(), is_error=True)
        if skeleton is not None:
            skeleton.show_error_state(message, fault_note=format_fault_note(report))

    def _close_all_skeletons(self) -> None:
        for key in list(self._skeleton_timers):
            self._cancel_skeleton_timer(key)
        for skeleton in list(self._skeleton_windows.values()):
            with suppress(RuntimeError):
                skeleton.finish_and_replace()
        self._skeleton_windows.clear()
