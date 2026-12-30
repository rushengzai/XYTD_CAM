"""短屏工具窗仅滚动正文，保留标题、状态、确认和底部操作。"""

from __future__ import annotations

from contextlib import ExitStack

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QSignalBlocker, QSize, Qt, QTimer, pyqtSlot
from PyQt5.QtGui import QColor, QPalette
from PyQt5.QtWidgets import (
    QAbstractSpinBox, QApplication, QFrame, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .dialog_prompts import InlineConfirmBar, StatusBanner
from ..theme.liquid_theme import get_theme_manager
from ..theme.tokens import COLORS, SPACING
from ..theme.window_effects import install_smooth_scroll


class CanvasScrollArea(QScrollArea):
    """视口和正文共用不透明画布，滚动时可直接复用已绘制区域。"""

    def refresh_canvas(self, _mode=None) -> None:
        # 首次应用全局 QScrollArea 透明样式会重置视口调色板和自动填充。
        self.ensurePolished()
        color = QColor(COLORS.bg_canvas)
        for widget in (self.viewport(), self.widget()):
            palette = widget.palette()
            palette.setColor(QPalette.Window, color)
            widget.setPalette(palette)
            widget.setBackgroundRole(QPalette.Window)
            widget.setAutoFillBackground(True)


class _SpinReparentGuard(QObject):
    """阻止 Qt 在临时换父级时解释未提交的数值。仅阻断信号仍会改变 value()。"""

    def eventFilter(self, watched, event) -> bool:
        return event.type() in (QEvent.FocusOut, QEvent.Hide, QEvent.Show)


class _ToolFrameGuard(QObject):
    """仅在窗体变大且外框越界时校正位置，允许用户自由停放。"""

    def __init__(self, dialog: QWidget) -> None:
        super().__init__(dialog)
        self.adjusting = False
        dialog.installEventFilter(self)

    @pyqtSlot()
    def reveal_input(self) -> None:
        # 等新窗框和视口定高后再复核。ensureWidgetVisible 对数值框可能只露出光标。
        dialog = self.parent()
        focused = dialog.focusWidget()
        scroll = dialog._compact_body
        if (not isinstance(focused, (QAbstractSpinBox, QLineEdit)) or not focused.isVisible()
                or not scroll.widget().isAncestorOf(focused)):
            return
        center = focused.mapTo(scroll.widget(), focused.rect().center())
        scroll.ensureVisible(center.x(), center.y(), focused.width() // 2 + SPACING.sm,
                             focused.height() // 2 + SPACING.sm)

    def eventFilter(self, dialog, event) -> bool:
        if (event.type() != QEvent.Resize or not dialog.isVisible() or self.adjusting
                or dialog.isMaximized() or dialog.isMinimized() or dialog.isFullScreen()):
            return False
        size, old = event.size(), event.oldSize()
        if size.width() <= old.width() and size.height() <= old.height():
            return False
        frame = dialog.frameGeometry()
        screen = QApplication.screenAt(frame.center()) or dialog.screen()
        if screen is None:
            return False
        area = screen.availableGeometry()
        if frame.intersects(area) and not area.contains(frame):
            # 外框恰好填满工作区时先让出边距，仍放不下则保住左上角。
            dx = min(SPACING.xs, max(0, (area.width() - frame.width()) // 2))
            dy = min(SPACING.xs, max(0, (area.height() - frame.height()) // 2))
            x = max(area.left() + dx, min(frame.left(), area.right() - frame.width() + 1 - dx))
            y = max(area.top() + dy, min(frame.top(), area.bottom() - frame.height() + 1 - dy))
            self.adjusting = True
            try:
                dialog.move(x, y)
            finally:
                self.adjusting = False
        return False


class DisplayBinding(QObject):
    def __init__(self, parent, interval_ms):
        super().__init__(parent)
        self._window = self._screen = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._sync)

    @pyqtSlot()
    def schedule(self):
        # WM_DPICHANGED、工作区和 QScreen 通知可能先后到达，等 Qt 完成原生调整。
        self._timer.start()

    def _bind_window(self, window):
        if window is not self._window:
            if self._window is not None and not sip.isdeleted(self._window):
                self._window.screenChanged.disconnect(self.schedule)
            self._window = window
            if window is not None:
                window.screenChanged.connect(self.schedule)
        screen = window.screen() if window is not None else None
        if screen is not self._screen:
            if self._screen is not None and not sip.isdeleted(self._screen):
                self._screen.availableGeometryChanged.disconnect(self.schedule)
                self._screen.logicalDotsPerInchChanged.disconnect(self.schedule)
            self._screen = screen
            if screen is not None:
                screen.availableGeometryChanged.connect(self.schedule)
                screen.logicalDotsPerInchChanged.connect(self.schedule)
        return screen


class StandaloneWindowFit(DisplayBinding):
    """独立窗口没有工作台的对齐步骤，显示、换屏或反馈撑高后复核原生外框。"""

    def __init__(self, dialog: QWidget, fixed_from: QWidget) -> None:
        super().__init__(dialog, 0)
        self._fixed_from = fixed_from
        self._pending_control = None
        dialog.installEventFilter(self)

    def reveal(self, control: QWidget) -> None:
        """待布局稳定后，滚动至本次操作对应的输入行。"""
        self._pending_control = control
        self.schedule()

    def eventFilter(self, dialog, event) -> bool:
        if event.type() in (QEvent.Show, QEvent.Resize, QEvent.WindowStateChange, QEvent.LayoutRequest):
            self.schedule()
        return False

    @pyqtSlot()
    def _sync(self) -> None:
        dialog = self.parent()
        handle = dialog.windowHandle()
        if not dialog.isVisible() or handle is None:
            self._pending_control = None
            return
        self._bind_window(handle)
        if dialog.isMinimized():
            # 不把不可见时的滚动请求留到用户还原窗口后。
            self._pending_control = None
            return
        if dialog.isMaximized() or dialog.isFullScreen():
            # 保留系统管理的窗框，仍在当前正文内完成本次输入行定位。
            if self._pending_control is not None:
                self._show_control()
            return
        screen = dialog.screen()
        if screen is None:
            return
        area = screen.availableGeometry().adjusted(SPACING.xs, SPACING.xs, -SPACING.xs, -SPACING.xs)
        borders = dialog.frameGeometry().size() - dialog.size()
        available = area.size() - borders
        if not available.isValid():
            return
        fit_tool_body(dialog, available, fixed_from=self._fixed_from)
        if dialog.minimumHeight() > available.height():
            dialog.setMinimumHeight(available.height())
        if dialog.width() > available.width() or dialog.height() > available.height():
            dialog.resize(dialog.size().boundedTo(available))
        frame = dialog.frameGeometry()
        if not area.contains(frame):
            if not area.intersects(frame):
                frame.moveCenter(area.center())
            dialog.move(max(area.left(), min(frame.left(), area.right() - frame.width() + 1)),
                        max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1)))
        if self._pending_control is not None:
            self._show_control()

    def _show_control(self) -> None:
        control, self._pending_control = self._pending_control, None
        scroll = getattr(self.parent(), "_compact_body", None)
        if control is not None and scroll is not None and not sip.isdeleted(control) and control.isVisible():
            # 只投递本行所在卡片和滚动正文的布局请求，让滚动范围与换行后的高度一致。
            widget = control.parentWidget()
            while widget is not None and widget is not scroll:
                QApplication.sendPostedEvents(widget, QEvent.LayoutRequest)
                widget = widget.parentWidget()
            scroll.ensureWidgetVisible(control, SPACING.sm, SPACING.sm)


def fit_tool_body(dialog: QWidget, available: QSize, *, fixed_from: QWidget | None = None) -> None:
    """初开或工作区缩小时量算。能容纳原布局时不改变控件层级或用户尺寸。"""
    if available.isEmpty():
        return
    if hasattr(dialog, "_compact_body"):
        # 分档缩放时已在上一档装入滚动区，原先的高度下限仍可能过高。
        if dialog.minimumHeight() > available.height():
            dialog.setMinimumHeight(available.height())
        if fixed_from is None:
            QTimer.singleShot(0, dialog._tool_frame_guard.reveal_input)
        return
    root = dialog.layout()
    if not isinstance(root, QVBoxLayout) or root.count() < 3:
        return
    header = getattr(dialog, "_header_card", None)
    footer = root.itemAt(root.count() - 1).layout()
    cancel = getattr(dialog, "btn_cancel", None)
    if (header is None or root.itemAt(0).widget() is not header
            or footer is None or cancel is None or footer.indexOf(cancel) < 0):
        return
    if fixed_from is None and getattr(dialog, "_tool_frame_guard", None) is None:
        dialog._tool_frame_guard = _ToolFrameGuard(dialog)
    root.activate()
    hint = root.minimumSize().height()
    helper = getattr(dialog, "_content_height", None)
    if helper is not None:
        dialog._sync_content_height()
    # 顶部提示和结果可能晚于首次 show 展开，为双行反馈及周围空隙留出空间。
    result = getattr(dialog, "_result_reveal", None)
    reserve = 0
    notice = root.itemAt(1).widget()
    if helper is not None or result is not None or isinstance(notice, StatusBanner):
        reserve = 2 * dialog.fontMetrics().lineSpacing() + SPACING.sm * 2 + root.spacing()
    if max(dialog.minimumHeight(), hint, dialog.height()) + reserve <= available.height():
        return

    first, end = 1, root.count() - 1
    if isinstance(notice, StatusBanner):
        first += 1
    last = root.itemAt(end - 1).widget()
    if fixed_from is not None:
        # 安装器的确认、进度、警示及结果都要留在滚动区之外。
        end = root.indexOf(fixed_from)
    elif isinstance(last, InlineConfirmBar) or (result is not None and last is result):
        end -= 1
    if end <= first:
        return

    focused = dialog.focusWidget()
    # 正文换父级会暂时失焦，不能把屏幕变化当成用户提交输入。
    with ExitStack() as stack:
        if focused is not None:
            stack.enter_context(QSignalBlocker(focused))
        if isinstance(focused, QAbstractSpinBox):
            guard = _SpinReparentGuard()
            focused.installEventFilter(guard)
            stack.callback(focused.removeEventFilter, guard)
            stack.enter_context(QSignalBlocker(focused.lineEdit()))
        _wrap_body(dialog, root, available, first, end, helper, focused)
    if fixed_from is None:
        QTimer.singleShot(0, dialog._tool_frame_guard.reveal_input)


def _wrap_body(dialog, root, available, first, end, helper, focused):
    selection = None
    field = focused.lineEdit() if isinstance(focused, QAbstractSpinBox) else focused
    if isinstance(field, QLineEdit):
        start, length = field.selectionStart(), field.selectionLength()
        if length:
            selection = (start + length, -length) if field.cursorPosition() == start else (start, length)
        else:
            selection = (field.cursorPosition(), 0)
    scroll = CanvasScrollArea(dialog)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    body = QWidget()
    contents = QVBoxLayout(body)
    contents.setContentsMargins(0, 0, 0, 0)
    contents.setSpacing(root.spacing())
    for _ in range(end - first):
        stretch = root.stretch(first)
        item = root.takeAt(first)
        if item.widget() is not None:
            widget, alignment = item.widget(), item.alignment()
            # 先释放旧 QWidgetItem 的宽高缓存，动态展开备注行后由新布局重新量算。
            del item
            contents.addWidget(widget, stretch, alignment)
        elif item.layout() is not None:
            contents.addLayout(item.layout(), stretch)
        else:
            contents.addItem(item)
    scroll.setWidget(body)
    scroll.refresh_canvas()
    get_theme_manager().subscribe(scroll, "refresh_canvas")
    install_smooth_scroll(scroll)
    # 即使随后出现纵向滚动条，也不要为了与工作台并排而挤窄参数输入框。
    margins = root.contentsMargins()
    body_width = body.minimumSizeHint().width() + scroll.verticalScrollBar().sizeHint().width()
    scroll.setMinimumWidth(min(body_width, available.width() - margins.left() - margins.right()))
    root.insertWidget(first, scroll, 1)
    dialog._compact_body = scroll
    scroll.show()
    root.activate()
    # 换屏时原来的高度下限可能来自更高的主屏，不能再用它撑开此窗。
    floor = getattr(helper, "_floor", dialog.minimumHeight())
    dialog.setMinimumHeight(min(floor, available.height()))
    # 正文换父级后 Qt 会把焦点移到底栏。避免输入过程中焦点变成卸载或关闭。
    if focused is not None and body.isAncestorOf(focused) and focused.isVisible() and focused.isEnabled():
        focused.setFocus(Qt.OtherFocusReason)
        if selection is not None:
            field.setSelection(*selection)
        scroll.ensureWidgetVisible(focused, SPACING.sm, SPACING.sm)
