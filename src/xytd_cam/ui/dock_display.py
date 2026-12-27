"""工作台在 Windows 动态缩放及工作区变化后的布局同步。"""

from ctypes import wintypes

from PyQt5 import sip
from PyQt5.QtCore import QObject, QTimer, pyqtSlot
from PyQt5.QtWidgets import QWidget

from .line_check_placement import place_line_dialog
from .tool_skeleton_dialog import _LINE_TOOLS

_WM_DPICHANGED = 0x02E0


class DockDisplay(QObject):
    def __init__(self, dock):
        super().__init__(dock)
        self._window = self._screen = self._metrics = None
        self._dpi_pending = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._sync)

    @pyqtSlot()
    def schedule(self):
        # WM_DPICHANGED、工作区和 QScreen 通知可能先后到达，等 Qt 完成原生调整。
        self._timer.start()

    def native_event(self, event_type, message):
        if event_type == b"windows_generic_MSG" and wintypes.MSG.from_address(int(message)).message == _WM_DPICHANGED:
            self._dpi_pending = True
            self.schedule()

    def _bind(self):
        window = self.parent().windowHandle()
        if window is None:
            return None
        if window is not self._window:
            if self._window is not None and not sip.isdeleted(self._window):
                self._window.screenChanged.disconnect(self.schedule)
            self._window = window
            window.screenChanged.connect(self.schedule)
        screen = window.screen()
        if screen is not self._screen:
            if self._screen is not None and not sip.isdeleted(self._screen):
                self._screen.availableGeometryChanged.disconnect(self.schedule)
                self._screen.logicalDotsPerInchChanged.disconnect(self.schedule)
            self._screen = screen
            if screen is not None:
                screen.availableGeometryChanged.connect(self.schedule)
                screen.logicalDotsPerInchChanged.connect(self.schedule)
        return screen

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
