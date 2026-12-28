"""工具窗体「先秒开骨架、再异步填数据」加载窗体与清理桥接器。"""

from __future__ import annotations

import weakref
from typing import Any, List, Optional

from PyQt5.QtCore import QObject, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QKeySequence, QPainter
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QShortcut, QSizePolicy, QVBoxLayout, QWidget,
)

from .base_dialog import BaseToolDialog, CopyButton
from .contracts import DockLaunchResult, DockToolItem
from .dialog_layout import _ElidedStatusLabel
from .dialog_prompts import StatusBanner
from .dock_launch import FENGBIAN_TOOLS
from .liquid_theme import get_theme_manager
from .line_check_placement import _centered, _fit, place_line_dialog, place_tool_dialog
from .tokens import COLORS, RADII, SPACING, module_version
from .window_utils import apply_win10_window_chrome, bring_to_front

_DIRECT_EXEC_TOOLS = frozenset({
    *FENGBIAN_TOOLS,
    "select_pad",
    "delete_plus_layers",
})
_LINE_TOOLS = ("line_check", "analyze_width_spacing")


class _SkeletonBar(QWidget):
    """静态柔和占位条：按比例绘制圆角占位条，不闪烁且实时跟随双主题与换肤。"""

    def __init__(
        self,
        *,
        width_ratio: float = 1.0,
        bar_height: int = 12,
        tone: str = "subtle",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._width_ratio = max(0.15, min(1.0, float(width_ratio)))
        self._tone = tone
        self.setFixedHeight(max(8, int(bar_height)))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, _event) -> None:
        w, h = float(self.width()), float(self.height())
        if w <= 2.0 or h <= 2.0:
            return
        bar_w = max(24.0, w * self._width_ratio)
        color_hex = COLORS.border if self._tone == "strong" else COLORS.bg_subtle
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color_hex))
        radius = min(float(RADII.badge), h / 2.0)
        painter.drawRoundedRect(QRectF(0.0, 0.0, bar_w, h), radius, radius)
        painter.end()


class _ToolLoadingSkeletonDialog(BaseToolDialog):
    """非模态工具骨架加载窗体：秒开反馈、错误态切换、重试恢复与安全取消销毁。"""

    retry_requested = pyqtSignal(str)
    skeleton_cancelled = pyqtSignal(str)

    def __init__(
        self,
        tool_id: str,
        tool_name: str,
        parent: Optional[QWidget] = None,
        *,
        version: Optional[str] = None,
        loading_message: str = "正在读取工单上下文…",
    ) -> None:
        super().__init__(tool_name, parent, version=version or module_version(tool_id))
        self.tool_id = tool_id
        self.tool_name = tool_name
        self._state = "loading"
        self._cancelled = False
        self._replacing = False
        self._error_message = ""
        self._fault_note = ""
        self._skeleton_bars: List[_SkeletonBar] = []

        self.setProperty("canvas", True)
        self._build_ui(loading_message)
        self._bind_shortcuts()
        self.set_loading_state(loading_message)
        self.finalize_window(520, 340, min_w=440, min_h=280)

    @property
    def is_loading(self) -> bool:
        return self._state == "loading"

    @property
    def is_error(self) -> bool:
        return self._state == "error"

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def _build_ui(self, loading_message: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header_card, _ = self._build_header_card(self.tool_name, loading_message, "读取中…")
        root.addWidget(header_card)

        # 加载占位骨架区（外层 card + 内嵌 ruleBox，遵循零嵌套卡片规范）
        self._skeleton_card = QFrame(self)
        self._skeleton_card.setProperty("card", True)
        skel_layout = QVBoxLayout(self._skeleton_card)
        skel_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        skel_layout.setSpacing(SPACING.md)

        self._add_bar(skel_layout, width_ratio=0.38, bar_height=14, tone="strong")

        inner_box = QFrame(self._skeleton_card)
        inner_box.setProperty("ruleBox", True)
        inner_layout = QVBoxLayout(inner_box)
        inner_layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        inner_layout.setSpacing(SPACING.sm)
        self._add_bar(inner_layout, width_ratio=0.88, bar_height=12, tone="strong")
        self._add_bar(inner_layout, width_ratio=0.72, bar_height=12, tone="strong")
        self._add_bar(inner_layout, width_ratio=0.56, bar_height=12, tone="strong")
        skel_layout.addWidget(inner_box)

        self._add_bar(skel_layout, width_ratio=0.78, bar_height=12, tone="subtle")
        self._add_bar(skel_layout, width_ratio=0.46, bar_height=12, tone="subtle")
        skel_layout.addStretch(1)
        root.addWidget(self._skeleton_card, 1)

        # 错误态内容区
        self._error_container = QWidget(self)
        err_layout = QVBoxLayout(self._error_container)
        err_layout.setContentsMargins(0, 0, 0, 0)
        err_layout.setSpacing(SPACING.sm)

        self.error_banner = StatusBanner(self._error_container, "", level="danger")
        err_layout.addWidget(self.error_banner)

        self.fault_note_label = QLabel("", self._error_container)
        self.fault_note_label.setProperty("role", "muted")
        self.fault_note_label.setWordWrap(True)
        self.fault_note_label.setVisible(False)
        err_layout.addWidget(self.fault_note_label)
        err_layout.addStretch(1)
        self._error_container.setVisible(False)
        root.addWidget(self._error_container, 1)

        # 底栏操作区
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)

        self.status_label = _ElidedStatusLabel("", self)
        self.status_label.setProperty("role", "secondary")
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.status_label, 1)

        self.btn_copy = CopyButton("复制报错", self)
        self.btn_copy.setAutoDefault(False)
        self.btn_copy.clicked.connect(self._on_copy_error)
        self.btn_copy.setVisible(False)
        footer.addWidget(self.btn_copy)

        self.btn_cancel = QPushButton("关闭", self)
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(self._on_cancel)
        footer.addWidget(self.btn_cancel)

        self.btn_retry = QPushButton("重试 / 刷新", self)
        self.btn_retry.setProperty("variant", "primary")
        self.btn_retry.setAutoDefault(False)
        self.btn_retry.setDefault(False)
        self.btn_retry.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_retry.clicked.connect(self._on_retry_clicked)
        self.btn_retry.setEnabled(False)
        self.btn_retry.setVisible(False)
        footer.addWidget(self.btn_retry)
        root.addLayout(footer)

    def _add_bar(self, layout: QVBoxLayout, *, width_ratio: float, bar_height: int, tone: str) -> None:
        bar = _SkeletonBar(width_ratio=width_ratio, bar_height=bar_height, tone=tone, parent=layout.parentWidget())
        self._skeleton_bars.append(bar)
        layout.addWidget(bar)

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._on_cancel)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._on_retry_shortcut)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._on_retry_shortcut)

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
        self._skeleton_card.setVisible(True)
        if hasattr(self, "_header_subtitle_label"):
            self._header_subtitle_label.setText(text)
            self._header_subtitle_label.setVisible(True)
        if self._header_job_badge is not None:
            self._header_job_badge.setText("JOB: 读取中…")
        self.status_label.setText(text)
        self.btn_copy.setVisible(False)
        self.btn_retry.setEnabled(False)
        self.btn_retry.setVisible(False)
        if self._header_card is not None:
            self._header_card.set_busy(True)

    def show_error_state(self, message: str, *, fault_note: str = "") -> None:
        text = (message or "读取工单上下文失败，请重试。").strip()
        note = (fault_note or "").strip()
        self._state = "error"
        self._error_message = text
        self._fault_note = note
        if self._header_card is not None:
            self._header_card.set_busy(False)
        self._skeleton_card.setVisible(False)
        self.error_banner.set_banner("danger", text)
        self.fault_note_label.setText(note)
        self.fault_note_label.setVisible(bool(note))
        self._error_container.setVisible(True)
        if hasattr(self, "_header_subtitle_label"):
            self._header_subtitle_label.setText("读取工单上下文失败")
            self._header_subtitle_label.setVisible(True)
        if self._header_job_badge is not None:
            self._header_job_badge.setText("JOB: 读取失败")
        self.status_label.setText("加载失败，可点击「重试 / 刷新」重新读取")
        self.btn_copy.setVisible(True)
        self.btn_retry.setVisible(True)
        self.btn_retry.setEnabled(True)

    def finish_and_replace(self) -> None:
        """静默关闭并彻底销毁骨架窗体（用于切换至真实工具窗体或主窗退出）。"""
        self._replacing = True
        self._modeless_auto_delete = True
        if self._header_card is not None:
            self._header_card.set_busy(False)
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
        if self._header_card is not None:
            self._header_card.set_busy(False)
        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except (TypeError, RuntimeError):
            pass
        if not self._replacing:
            self._cancelled = True
            self.skeleton_cancelled.emit(self.tool_id)
            self.window_closed.emit()
        for sig in (self.retry_requested, self.skeleton_cancelled, self.window_closed):
            try:
                sig.disconnect()
            except (TypeError, RuntimeError):
                pass
        if self._modeless_auto_delete:
            self.deleteLater()

    def showEvent(self, event) -> None:
        # 跳过 BaseToolDialog.showEvent 中的 lambda 单次定时器，改由 open_modeless 完成前台唤醒。
        QFrame_super = super(BaseToolDialog, self)
        QFrame_super.showEvent(event)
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
            try:
                dlg.window_closed.disconnect(self.on_window_closed)
            except (TypeError, RuntimeError):
                pass
        dock = self._dock_ref()
        win = self._win_ref()
        if dock is not None and win is not None:
            dock._on_tool_window_closed(self._tool_id, win)
        if dlg is not None and hasattr(dlg, "deleteLater"):
            try:
                dlg.deleteLater()
            except RuntimeError:
                pass


def attach_modeless_cleanup(dock: Any, tool_id: str, win: Any, dlg: Any) -> None:
    """将真实工具窗的关闭注销与延迟回收绑定到独立 QObject 桥接器上。"""
    if hasattr(dlg, "window_closed"):
        bridge = _ModelessCloseBridge(dock, tool_id, win, dlg)
        dlg.window_closed.connect(bridge.on_window_closed)


def align_dialog_to_skeleton(dlg: Any, skeleton: Optional[_ToolLoadingSkeletonDialog], dock=None) -> None:
    """沿用骨架的外框中心。直接打开时使用工作台所在主工作区。"""
    if skeleton is None:
        if dock is not None and isinstance(dlg, QWidget):
            screen = dock._target_screen()
            if screen is not None:
                place_tool_dialog(dlg, dock, screen)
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
        report = self._on_launch_finished(DockLaunchResult(False, tool_id, message), task)
        skeleton = self._get_live_skeleton(tool_id)
        if skeleton is not None:
            skeleton.show_error_state(message, fault_note=format_fault_note(report))

    def _close_all_skeletons(self) -> None:
        for skeleton in list(self._skeleton_windows.values()):
            try:
                skeleton.finish_and_replace()
            except RuntimeError:
                pass
        self._skeleton_windows.clear()
