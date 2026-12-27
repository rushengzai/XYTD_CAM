"""工具窗初开和工作区变化时，按含标题栏的外框避让置顶工作台。"""

from __future__ import annotations

from weakref import ref

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QPoint, QRect, QSize, QTimer, pyqtSlot
from PyQt5.QtWidgets import QWidget

from .compact_tool_body import fit_tool_body
from .dock_ball import BALL_DIAMETER
from .tokens import SPACING


def _fit(area: QRect, anchor: QPoint, size: QSize) -> QRect:
    frame = QRect(anchor, size.boundedTo(area.size()))
    frame.moveLeft(max(area.left(), min(frame.left(), area.right() - frame.width() + 1)))
    frame.moveTop(max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1)))
    return frame


def _beside(area: QRect, anchor: QPoint, size: QSize, minimum: QSize, obstacle: QRect) -> QRect | None:
    if not area.intersects(obstacle):
        return _fit(area, anchor, size)
    choices = []
    left, right, top, bottom = (QRect(area) for _ in range(4))
    left.setRight(obstacle.left() - 1)
    right.setLeft(obstacle.right() + 1)
    top.setBottom(obstacle.top() - 1)
    bottom.setTop(obstacle.bottom() + 1)
    for space in (left, right, top, bottom):
        if space.width() >= minimum.width() and space.height() >= minimum.height():
            choices.append(_fit(space, anchor, size))
    # 优先保留原尺寸，再选择离用户拖放位置最近的可用区域。
    return min(choices, key=lambda r: (-r.width() * r.height(), (r.topLeft() - anchor).manhattanLength()),
               default=None)


class _DialogDisplay(QObject):
    """收球或工具窗移至另一屏时，仍按工具窗自己的可用区域重新定位。"""

    def __init__(self, dialog, dock, loading, *, compact=False):
        super().__init__(dialog)
        self._dock = ref(dock)
        self._loading = loading
        self._compact = compact
        self._window = self._screen = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        # 先让工作台或悬浮球完成 80 ms 的位置同步，再按新的障碍物边界避让。
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._sync)
        self._bind()

    @pyqtSlot()
    def schedule(self):
        self._timer.start()

    def eventFilter(self, watched, event):
        # 只在一次待处理的显示变化被打断时监听，恢复或松手后再等原生布局稳定。
        if watched is self.parent():
            resume = event.type() in (QEvent.WindowStateChange, QEvent.Show)
        else:
            resume = event.type() in (QEvent.MouseButtonRelease, QEvent.UngrabMouse, QEvent.Hide)
        if resume:
            watched.removeEventFilter(self)
            self.schedule()
        return False

    def _bind(self):
        window = self.parent().windowHandle()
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

    @pyqtSlot()
    def _sync(self):
        dialog, dock = self.parent(), self._dock()
        if dock is None or sip.isdeleted(dock) or dock._closed:
            return
        screen = self._bind()
        if dialog.isMinimized() or dialog.isMaximized() or dialog.isFullScreen():
            dialog.installEventFilter(self)
            return
        if screen is None or dialog.screen() != screen or not dialog.isVisible():
            return
        area, frame = screen.availableGeometry(), dialog.frameGeometry()
        front = dock if dock.isVisible() else dock.floating_ball
        if not area.isValid() or sip.isdeleted(front):
            return
        if dock._drag_offset is not None or getattr(front, "_dragging", False):
            front.installEventFilter(self)
            return
        if not area.contains(frame) or (not self._compact and front.isVisible() and front.frameGeometry().intersects(frame)):
            _place(dialog, dock, screen, frame.topLeft(), compact=self._compact, loading=self._loading)


def place_line_dialog(dialog: QWidget, dock, screen, anchor: QPoint | None = None, *, loading: bool = False) -> None:
    loading = loading or anchor is None
    _place(dialog, dock, screen, anchor, compact=False, loading=loading)
    if isinstance(dock, QWidget) and not hasattr(dialog, "_line_display"):
        dialog._line_display = _DialogDisplay(dialog, dock, loading)


def place_tool_dialog(dialog: QWidget, dock, screen, anchor: QPoint) -> None:
    _place(dialog, dock, screen, anchor, compact=True)
    if isinstance(dock, QWidget) and not hasattr(dialog, "_tool_display"):
        dialog._tool_display = _DialogDisplay(dialog, dock, False, compact=True)


def _place(dialog: QWidget, dock, screen, anchor: QPoint | None, *, compact: bool, loading: bool = False) -> None:
    area = screen.availableGeometry().adjusted(SPACING.xs, SPACING.xs, -SPACING.xs, -SPACING.xs)
    if dialog.screen() != screen:
        # 先移到目标屏，使用该屏 DPI 下的原生边框。
        dialog.move(area.topLeft())
    if compact:
        borders = dialog.frameGeometry().size() - dialog.size()
        fit_tool_body(dialog, area.size() - borders)
    frame = dialog.frameGeometry()
    offset = dialog.geometry().topLeft() - frame.topLeft()
    if anchor is None:
        frame.moveCenter(area.center())
        anchor = frame.topLeft()
    margins = frame.size() - dialog.size()
    # 线检正文自带滚动。热切后初开时的高度下限可能高于整个新工作区。
    if not loading and not compact:
        helper = getattr(dialog, "_content_height", None)
        available = area.height() - margins.height()
        if helper is not None and 0 < available < helper._floor:
            helper._floor = available
            dialog._sync_content_height()
    minimum = dialog.minimumSize().expandedTo(dialog.minimumSizeHint()) + margins
    size = frame.size().expandedTo(minimum)
    front = dock if dock.isVisible() else dock.floating_ball
    obstacle = front.frameGeometry() if front.isVisible() else QRect()
    target = _beside(area, anchor, size, minimum, obstacle)
    if target is None and dock.isVisible():
        # 高缩放下两窗可能无法并排。为用户主动收球预留位置，不代替用户收球或移动工作台。
        pos, _ = dock._ball_pos_from_expanded()
        obstacle = QRect(pos, QSize(BALL_DIAMETER, BALL_DIAMETER))
        if loading:
            # 工作台居中且两侧均过窄时，靠右放置加载窗，露出右下角的关闭与重试按钮。
            anchor = QPoint(area.right() - size.width() + 1, anchor.y())
        target = _beside(area, anchor, size, minimum, obstacle)
    narrow = getattr(dialog, "_set_narrow_spacing", None)
    if (target is None and not compact and not loading and narrow is not None
            and not getattr(dialog, "_wide_layout_width", 0)):
        narrow(True)
        minimum = dialog.minimumSize().expandedTo(dialog.minimumSizeHint()) + margins
        target = _beside(area, anchor, size, minimum, obstacle)
        if target is None:
            narrow(False)
    if target is None:
        target = _fit(area, anchor, size)
    dialog.setGeometry(QRect(target.topLeft() + offset, target.size() - margins))
