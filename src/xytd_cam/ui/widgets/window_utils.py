"""PyQt5 窗体公共工具：输入保护、资源定位、全局主题初始化与 Windows 强制前台唤醒。"""

from __future__ import annotations

import ctypes
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes
from typing import Callable, Iterator, Optional

from PyQt5.QtCore import QEvent, QObject, QPointF, Qt, QTimer
from PyQt5.QtGui import QIcon, QWheelEvent
from PyQt5.QtWidgets import QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QPushButton, QWidget

from ..theme.vector_icons import (
    render_vector_pixmap, _cached_vector_pixmap, make_vector_icon, _cached_vector_icon,
    ensure_qss_arrow_icons,
)
from ..theme.window_effects import (
    CollapsibleReveal, _RefreshSpinController, install_refresh_spin, install_smooth_scroll, repolish,
    is_reduced_motion_enabled, lerp_color, motion_duration, shake_widget,
)
from ..theme.window_presentation import (
    _cached_logo_pixmap, _SW_RESTORE, apply_app_theme_stylesheet, apply_win10_window_chrome, bring_to_front, load_logo_pixmap,
    resolve_asset_path, set_window_topmost,
)

__all__ = [
    "ensure_qt_app", "show_error_dialog", "queue_dock_wake", "single_instance_guard",
    "install_unfocused_wheel_guard", "render_vector_pixmap", "_cached_vector_pixmap", "make_vector_icon",
    "_cached_vector_icon", "ensure_qss_arrow_icons", "CollapsibleReveal", "_RefreshSpinController",
    "install_refresh_spin", "install_smooth_scroll", "repolish", "is_reduced_motion_enabled", "lerp_color",
    "motion_duration", "shake_widget", "_cached_logo_pixmap", "apply_app_theme_stylesheet",
    "apply_win10_window_chrome", "bring_to_front", "load_logo_pixmap", "resolve_asset_path", "set_window_topmost",
]


_SMTO_ABORTIFHUNG = 0x0002
_DOCK_WAKE_MESSAGE = 0
if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _user32.FindWindowW.restype = wintypes.HWND
    _user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindowAsync.restype = wintypes.BOOL
    _user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    _user32.RegisterWindowMessageW.restype = wintypes.UINT
    _DOCK_WAKE_MESSAGE = _user32.RegisterWindowMessageW("XYTD_CAM.Dock.Wake.v1")
    _user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    _user32.SendMessageTimeoutW.restype = wintypes.LPARAM


def ensure_qt_app() -> QApplication:
    """获取或初始化带精确高分屏缩放（PassThrough）与全局样式的 QApplication。"""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        if not app.property("_xytd_styled"):
            _apply_app_defaults(app)
        return app
    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    _apply_app_defaults(app)
    return app


def _apply_app_defaults(app: QApplication) -> None:
    from ..theme.liquid_theme import get_theme_manager

    get_theme_manager().init_app_theme(app)
    ico_path = resolve_asset_path("xytd_logo.ico")
    if ico_path.exists():
        app.setWindowIcon(QIcon(str(ico_path)))
    install_unfocused_wheel_guard(app)
    app.setProperty("_xytd_styled", True)


def show_error_dialog(title: str, message: str, parent: Optional[QWidget] = None, *, report=None) -> None:
    """统一护眼卡片风格错误弹窗（内置复制报错与打开日志目录，启动异常时自动前台唤醒）。"""
    ensure_qt_app()
    from .base_dialog import build_error_dialog

    box = build_error_dialog(parent, title, message, report)
    box.show()
    bring_to_front(box, keep_on_top=True)
    box.exec_()


def queue_dock_wake(event_type, message, wake: Callable[[], None]) -> bool:
    """仅在收到跨进程唤醒消息时排队，先答复发送端再在 Qt 主线程展开。"""
    if not _DOCK_WAKE_MESSAGE or event_type != b"windows_generic_MSG":
        return False
    if wintypes.MSG.from_address(int(message)).message != _DOCK_WAKE_MESSAGE:
        return False
    QTimer.singleShot(0, wake)
    return True


def _wake_existing_window(window_title: str, timeout_s: float = 1.0) -> None:
    if sys.platform != "win32" or not window_title:
        return
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    while True:
        hwnd = _user32.FindWindowW(None, window_title)
        if hwnd:
            # 让原实例在 Qt 线程展开。直接显示隐藏的 HWND 不会同步 QWidget 和悬浮球。
            if _DOCK_WAKE_MESSAGE:
                result = ctypes.c_size_t()
                delivered = _user32.SendMessageTimeoutW(
                    wintypes.HWND(hwnd), _DOCK_WAKE_MESSAGE, 0, 0, _SMTO_ABORTIFHUNG,
                    max(1, int((deadline - time.monotonic()) * 1000)), ctypes.byref(result),
                )
                # 超时或投递失败时无法判断原实例状态，禁止绕过 Qt 强行显示。
                if not delivered or result.value:
                    return
            # 采集器等未处理工作台消息的窗口仍走原生恢复路径。
            _user32.ShowWindowAsync(wintypes.HWND(hwnd), _SW_RESTORE)
            _user32.SetForegroundWindow(wintypes.HWND(hwnd))
            return
        if time.monotonic() >= deadline:
            return
        time.sleep(0.05)


@contextmanager
def single_instance_guard(mutex_name: str, window_title: str, *, wake_timeout_s: float = 1.0) -> Iterator[bool]:
    """基于 Win32 命名互斥锁的单实例守卫；若已有实例运行则自动唤醒原窗口并返回 False。"""
    if sys.platform != "win32":
        yield True
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    ctypes.set_last_error(0)
    handle = create_mutex(None, False, mutex_name)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        already_exists = error == 183
        if already_exists:
            _wake_existing_window(window_title, timeout_s=wake_timeout_s)
        yield not already_exists
    finally:
        close_handle(handle)


_FOCUS_EVENTS = frozenset((
    QEvent.KeyPress, QEvent.KeyRelease, QEvent.MouseButtonPress, QEvent.FocusIn, QEvent.FocusOut,
))
_WHEEL_EVENTS = frozenset((QEvent.Wheel,))


class _AppInputGuardFilter(QObject):
    """一次应用级分发，处理键盘焦点框和未聚焦参数控件的滚轮保护。"""

    _events = _FOCUS_EVENTS | _WHEEL_EVENTS

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._tab_pressed = False
        self._forwarding = False

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        kind = event.type()
        if kind not in self._events:
            return False
        if kind == QEvent.Wheel:
            return self._guard_wheel(obj, event)
        if kind == QEvent.KeyPress:
            self._tab_pressed = event.key() in (Qt.Key_Tab, Qt.Key_Backtab)
            return False
        if kind in (QEvent.KeyRelease, QEvent.MouseButtonPress):
            self._tab_pressed = False
        if kind == QEvent.FocusIn and isinstance(obj, QWidget):
            # 隐藏或禁用当前控件也可能触发 TabFocusReason，需要同时核对按键。
            visible = self._tab_pressed and event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
            self._tab_pressed = False
        elif kind in (QEvent.FocusOut, QEvent.MouseButtonPress):
            # 点击已经聚焦的按钮不会再次触发 FocusIn。
            visible = False
        else:
            return False
        if isinstance(obj, QPushButton) and bool(obj.property("tabFocus")) != visible:
            if obj.property("variant") == "toolItem":
                obj.setProperty("tabFocus", visible)
                obj.update()
            else:
                repolish(obj, tabFocus=visible)
        return False

    @staticmethod
    def _find_guarded_control(obj: QObject) -> Optional[QWidget]:
        cur: Optional[QObject] = obj
        for _ in range(3):
            if cur is None:
                return None
            if isinstance(cur, (QAbstractSpinBox, QComboBox)):
                return cur
            cur = cur.parent()
        return None

    @staticmethod
    def _is_control_active(ctrl: QWidget) -> bool:
        if ctrl.hasFocus():
            return True
        le = ctrl.lineEdit() if isinstance(ctrl, (QAbstractSpinBox, QComboBox)) else None
        if le is not None and le.hasFocus():
            return True
        if isinstance(ctrl, QComboBox):
            view = ctrl.view()
            return view is not None and view.isVisible()
        return False

    @staticmethod
    def _find_ancestor_scroll_area(widget: QWidget) -> Optional[QAbstractScrollArea]:
        cur = widget.parentWidget()
        while cur is not None:
            if isinstance(cur, QAbstractScrollArea):
                return cur
            cur = cur.parentWidget()
        return None

    def _guard_wheel(self, obj: QObject, event: QEvent) -> bool:
        if self._forwarding or not isinstance(obj, QWidget):
            return False
        ctrl = self._find_guarded_control(obj)
        if ctrl is None or self._is_control_active(ctrl):
            return False
        area = self._find_ancestor_scroll_area(ctrl)
        if area is not None and isinstance(event, QWheelEvent):
            viewport = area.viewport()
            forwarded = QWheelEvent(
                QPointF(viewport.mapFromGlobal(event.globalPos())), event.globalPosF(),
                event.pixelDelta(), event.angleDelta(), event.buttons(), event.modifiers(), event.phase(), event.inverted(),
            )
            self._forwarding = True
            try:
                QApplication.sendEvent(viewport, forwarded)
            finally:
                self._forwarding = False
        event.accept()
        return True


def install_unfocused_wheel_guard(app: QApplication) -> _AppInputGuardFilter:
    """在应用级安装统一输入过滤器（幂等）。"""
    existing = app.property("_xytd_wheel_guard")
    if type(existing) is _AppInputGuardFilter:
        return existing
    guard = _AppInputGuardFilter(app)
    app.installEventFilter(guard)
    app.setProperty("_xytd_wheel_guard", guard)
    return guard
