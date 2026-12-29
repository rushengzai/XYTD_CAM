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


def _spaces(area: QRect, obstacle: QRect):
    if not area.intersects(obstacle):
        return (area,)
    left, right, top, bottom = (QRect(area) for _ in range(4))
    left.setRight(obstacle.left() - 1)
    right.setLeft(obstacle.right() + 1)
    top.setBottom(obstacle.top() - 1)
    bottom.setTop(obstacle.bottom() + 1)
    return left, right, top, bottom


def _centered(center: QPoint, size: QSize) -> QPoint:
    return QPoint(center.x() - size.width() // 2, center.y() - size.height() // 2)


def _beside(area: QRect, anchor: QPoint | None, size: QSize, minimum: QSize, obstacle: QRect,
            *, anchor_center: QPoint | None = None) -> QRect | None:
    desired = _centered(anchor_center, size) if anchor_center is not None else anchor
    if desired is not None:
        frame = QRect(desired, size)
        if area.contains(frame) and not frame.intersects(obstacle):
            return frame
    choices = []
    for space in _spaces(area, obstacle):
        if space.width() < minimum.width() or space.height() < minimum.height():
            continue
        fitted = size.boundedTo(space.size())
        # 并排时可能缩小外框，按实际可用尺寸重新计算中心。
        pos = anchor
        if anchor_center is not None or pos is None:
            pos = _centered(anchor_center if anchor_center is not None else space.center(), fitted)
        frame = _fit(space, pos, fitted)
        rank = (-frame.width() * frame.height(), -space.width() * space.height(),
                (frame.topLeft() - pos).manhattanLength())
        choices.append((rank, frame))
    return min(choices, key=lambda item: item[0])[1] if choices else None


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


class _DialogDisplay(DisplayBinding):
    """收球或工具窗移至另一屏时，仍按工具窗自己的可用区域重新定位。"""

    def __init__(self, dialog, dock, loading, *, compact=False):
        # 先让工作台或悬浮球完成 80 ms 的位置同步，再按新的障碍物边界避让。
        super().__init__(dialog, 120)
        self._dock = ref(dock)
        self._loading = loading
        self._compact = compact
        self._user_moved = False
        self._placing = False
        self._opening = QTimer(self)
        self._opening.setSingleShot(True)
        self._opening.timeout.connect(self._settle)
        self._bind()

    def watch_opening(self, screen, center):
        self._opening_screen = screen
        self._center = QPoint(center) if center is not None else None
        self._initial_frame = self.parent().frameGeometry()
        self.parent().installEventFilter(self)
        self._opening.start(0)

    @pyqtSlot()
    def _settle(self):
        dialog, dock = self.parent(), self._dock()
        screen = self._opening_screen
        # 首轮让出事件循环给 LayoutRequest 和内容高度定时器，再复核一次原生外框。
        if self._opening.interval() == 0:
            self._opening.start(20)
            return
        dialog.removeEventFilter(self)
        if (self._user_moved or dock is None or sip.isdeleted(dock) or getattr(dock, "_closed", False)
                or not dialog.isVisible() or dialog.isMinimized() or dialog.isMaximized()
                or dialog.isFullScreen() or dialog.screen() != screen):
            return
        frame = dialog.frameGeometry()
        front = dock if dock.isVisible() else dock.floating_ball
        if (frame != self._initial_frame or not screen.availableGeometry().contains(frame)
                or (front.isVisible() and front.frameGeometry().intersects(frame))):
            _place(dialog, dock, screen, None, compact=self._compact, loading=self._loading,
                   anchor_center=self._center)

    def eventFilter(self, watched, event):
        if watched is self.parent():
            if self._opening.isActive():
                guard = getattr(watched, "_tool_frame_guard", None)
                if event.type() == QEvent.Move and not self._placing and not getattr(guard, "adjusting", False):
                    self._user_moved = True
                    self._opening.stop()
                    watched.removeEventFilter(self)
                elif event.type() in (QEvent.Hide, QEvent.WindowStateChange):
                    self._opening.stop()
                    watched.removeEventFilter(self)
                return False
            resume = event.type() in (QEvent.WindowStateChange, QEvent.Show)
        else:
            resume = event.type() in (QEvent.MouseButtonRelease, QEvent.UngrabMouse, QEvent.Hide)
        if resume:
            watched.removeEventFilter(self)
            self.schedule()
        return False

    def _bind(self):
        return self._bind_window(self.parent().windowHandle())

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


def place_line_dialog(dialog: QWidget, dock, screen, anchor: QPoint | None = None, *,
                      loading: bool = False, anchor_center: QPoint | None = None) -> None:
    loading = loading or (anchor is None and anchor_center is None)
    _place(dialog, dock, screen, anchor, compact=False, loading=loading, anchor_center=anchor_center)
    if isinstance(dock, QWidget) and not hasattr(dialog, "_line_display"):
        dialog._line_display = _DialogDisplay(dialog, dock, loading)
        if anchor is None or anchor_center is not None:
            dialog._line_display.watch_opening(screen, anchor_center)


def place_tool_dialog(dialog: QWidget, dock, screen, anchor: QPoint | None = None, *,
                      anchor_center: QPoint | None = None) -> None:
    _place(dialog, dock, screen, anchor, compact=True, anchor_center=anchor_center)
    if isinstance(dock, QWidget) and not hasattr(dialog, "_tool_display"):
        dialog._tool_display = _DialogDisplay(dialog, dock, False, compact=True)
        if anchor is None or anchor_center is not None:
            dialog._tool_display.watch_opening(screen, anchor_center)


def _place(dialog: QWidget, dock, screen, anchor: QPoint | None, *, compact: bool, loading: bool = False,
           anchor_center: QPoint | None = None) -> None:
    display = getattr(dialog, "_tool_display" if compact else "_line_display", None)
    if display is not None:
        display._placing = True
    try:
        _position(dialog, dock, screen, anchor, compact, loading, anchor_center)
    finally:
        if display is not None:
            display._placing = False


def _position(dialog, dock, screen, anchor, compact, loading, anchor_center):
    area = screen.availableGeometry().adjusted(SPACING.xs, SPACING.xs, -SPACING.xs, -SPACING.xs)
    if dialog.screen() != screen:
        # 先移到目标屏，使用该屏 DPI 下的原生边框。
        dialog.move(area.topLeft())
    if compact:
        borders = dialog.frameGeometry().size() - dialog.size()
        fit_tool_body(dialog, area.size() - borders)
        margins = dialog.frameGeometry().size() - dialog.size()
        limit = (area.size() - margins).expandedTo(QSize(1, 1))
        if dialog.minimumWidth() > limit.width() or dialog.minimumHeight() > limit.height():
            dialog.setMinimumSize(dialog.minimumSize().boundedTo(limit))
    frame = dialog.frameGeometry()
    offset = dialog.geometry().topLeft() - frame.topLeft()
    margins = frame.size() - dialog.size()
    # 线检正文自带滚动。热切后初开时的高度下限可能高于整个新工作区。
    if not loading and not compact:
        helper = getattr(dialog, "_content_height", None)
        available = area.height() - margins.height()
        if helper is not None and 0 < available < helper._floor:
            helper._floor = available
            dialog._sync_content_height()
    minimum = dialog.minimumSize().expandedTo(dialog.minimumSizeHint()) + margins
    if compact:
        minimum = minimum.boundedTo(area.size())
    size = dialog.frameGeometry().size().expandedTo(minimum).boundedTo(area.size())
    front = dock if dock.isVisible() else dock.floating_ball
    obstacle = front.frameGeometry() if front.isVisible() else QRect()
    target = _beside(area, anchor, size, minimum, obstacle, anchor_center=anchor_center)
    if target is None and dock.isVisible():
        # 高缩放下两窗可能无法并排。为用户主动收球预留位置，不代替用户收球或移动工作台。
        pos, _ = dock._ball_pos_from_expanded()
        obstacle = QRect(pos, QSize(BALL_DIAMETER, BALL_DIAMETER))
        if loading:
            # 工作台居中且两侧均过窄时，靠右放置加载窗，露出右下角的关闭与重试按钮。
            y = anchor.y() if anchor is not None else _centered(area.center(), size).y()
            anchor = QPoint(area.right() - size.width() + 1, y)
            anchor_center = None
        target = _beside(area, anchor, size, minimum, obstacle, anchor_center=anchor_center)
    narrow = getattr(dialog, "_set_narrow_spacing", None)
    if (target is None and not compact and not loading and narrow is not None
            and not getattr(dialog, "_wide_layout_width", 0)):
        narrow(True)
        minimum = dialog.minimumSize().expandedTo(dialog.minimumSizeHint()) + margins
        target = _beside(area, anchor, size, minimum, obstacle, anchor_center=anchor_center)
        if target is None:
            narrow(False)
    if target is None:
        if anchor_center is not None or anchor is None:
            anchor = _centered(anchor_center if anchor_center is not None else area.center(), size)
        target = _fit(area, anchor, size)
    dialog.setGeometry(QRect(target.topLeft() + offset, target.size() - margins))
    actual = dialog.frameGeometry()
    if not area.contains(actual):
        dialog.move(_fit(area, actual.topLeft(), actual.size()).topLeft())
