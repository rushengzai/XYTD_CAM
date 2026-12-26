"""PyQt5 窗体公共工具：资源定位、全局主题初始化与 Windows 强制前台唤醒。"""

from __future__ import annotations

import ctypes
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterator, Optional

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QIcon, QPixmap
from PyQt5.QtWidgets import QApplication, QWidget

from .tokens import (
    COLORS, THEME_DARK, ThemeSpec, build_app_stylesheet, get_active_theme, get_active_theme_spec,
    get_theme_colors, normalize_theme,
)
from .vector_icons import (
    _screen_dpr, render_vector_pixmap, _cached_vector_pixmap, make_vector_icon, _cached_vector_icon,
    _ARROW_CACHE, ensure_qss_arrow_icons,
)
from .window_effects import (
    CollapsibleReveal, _ButtonFocusFilter, _RefreshSpinController, _SmoothScrollFilter,
    _UnfocusedWheelGuard, install_refresh_spin, install_smooth_scroll,
    install_unfocused_wheel_guard, is_reduced_motion_enabled, lerp_color, motion_duration,
    repolish, shake_widget,
)


_HWND_TOPMOST = wintypes.HWND(-1)
_HWND_NOTOPMOST = wintypes.HWND(-2)
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_SHOWWINDOW = 0x0040
_SWP_NOACTIVATE = 0x0010
_SW_RESTORE = 9
_SMTO_ABORTIFHUNG = 0x0002
_DOCK_WAKE_MESSAGE = 0
_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY = 19
_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWCP_ROUND = 2

_dwmapi = None
if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    try:
        _dwmapi = ctypes.windll.dwmapi
        _dwmapi.DwmSetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        _dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
    except Exception:
        _dwmapi = None
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.AttachThreadInput.restype = wintypes.BOOL
    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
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
    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD


def resolve_asset_path(filename: str) -> Path:
    """兼容源码运行与 PyInstaller 打包（_MEIPASS）的资源定位。"""
    candidates = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(getattr(sys, "_MEIPASS")) / "assets" / filename)
        candidates.append(Path(sys.executable).resolve().parent / "assets" / filename)
    here = Path(__file__).resolve()
    candidates.append(here.parents[3] / "assets" / filename)
    candidates.append(Path.cwd() / "assets" / filename)
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def compute_ui_scale() -> float:
    """在 PassThrough 承接系统 DPI 之后，为未开系统缩放的 2K/4K 屏提供温和字号补偿。"""
    screen = QApplication.primaryScreen()
    if screen is None:
        return 1.0
    geo = screen.availableGeometry()
    dpr = screen.devicePixelRatio()
    if dpr <= 1.01 and geo.width() >= 2400:
        return 1.15
    if geo.height() <= 800:
        return 0.94
    return 1.0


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


def apply_win10_window_chrome(
    widget: QWidget,
    *,
    dark: Optional[bool] = None,
    rounded: bool = True,
) -> None:
    """为 Windows 10/11 顶层窗口同步沉浸式深色标题栏与 Win11 原生圆角（安全静默降级）。"""
    if sys.platform != "win32" or _dwmapi is None or widget is None:
        return
    if not widget.isWindow():
        return
    try:
        hwnd = int(widget.winId())
    except Exception:
        return
    if not hwnd:
        return
    is_dark = (get_active_theme() == THEME_DARK) if dark is None else bool(dark)
    dark_flag = ctypes.c_int(1 if is_dark else 0)
    try:
        hr = _dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(_DWMWA_USE_IMMERSIVE_DARK_MODE),
            ctypes.byref(dark_flag),
            wintypes.DWORD(ctypes.sizeof(dark_flag)),
        )
        if hr != 0:
            _dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd),
                wintypes.DWORD(_DWMWA_USE_IMMERSIVE_DARK_MODE_LEGACY),
                ctypes.byref(dark_flag),
                wintypes.DWORD(ctypes.sizeof(dark_flag)),
            )
    except Exception:
        pass
    if rounded and not (widget.windowFlags() & Qt.FramelessWindowHint):
        pref = ctypes.c_int(_DWMWCP_ROUND)
        try:
            _dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd),
                wintypes.DWORD(_DWMWA_WINDOW_CORNER_PREFERENCE),
                ctypes.byref(pref),
                wintypes.DWORD(ctypes.sizeof(pref)),
            )
        except Exception:
            pass


def apply_app_theme_stylesheet(
    app: QApplication,
    theme: Optional[str] = None,
    *,
    spec: Optional[ThemeSpec] = None,
) -> str:
    """按指定主题/规格即时刷新全局 QApplication 样式表、矢量箭头与 Win10/11 标题栏。"""
    active_spec = spec if spec is not None else get_active_theme_spec()
    if theme is not None and spec is None:
        theme_key = normalize_theme(theme)
        active_spec = ThemeSpec(
            mode=theme_key,
            preset=active_spec.preset,
            accent=active_spec.accent,
            surface=active_spec.surface,
        )
    else:
        theme_key = active_spec.mode
    arrows = ensure_qss_arrow_icons(theme_key, spec=active_spec)
    app.setStyleSheet(build_app_stylesheet(compute_ui_scale(), arrows=arrows, spec=active_spec))
    is_dark = theme_key == THEME_DARK
    for top in app.topLevelWidgets():
        if top.isVisible() or top.testAttribute(Qt.WA_WState_Created):
            apply_win10_window_chrome(top, dark=is_dark)
    return theme_key


def _apply_app_defaults(app: QApplication) -> None:
    from .liquid_theme import get_theme_manager

    get_theme_manager().init_app_theme(app)
    ico_path = resolve_asset_path("xytd_logo.ico")
    if ico_path.exists():
        app.setWindowIcon(QIcon(str(ico_path)))
    install_unfocused_wheel_guard(app)
    app.installEventFilter(_ButtonFocusFilter(app))
    app.setProperty("_xytd_styled", True)


@lru_cache(maxsize=16)
def _cached_logo_pixmap(path_str: str, height: int, dpr: float) -> Optional[QPixmap]:
    pix = QPixmap(path_str)
    if pix.isNull():
        return None
    scaled = pix.scaledToHeight(max(1, int(round(height * dpr))), Qt.SmoothTransformation)
    scaled.setDevicePixelRatio(dpr)
    return scaled


def load_logo_pixmap(height: int) -> Optional[QPixmap]:
    """按高分屏 DPR 采样加载品牌 Logo，保证 2K/4K 屏下锐利清晰。"""
    logo_path = resolve_asset_path("xytd_logo.png")
    if not logo_path.exists():
        return None
    cached = _cached_logo_pixmap(str(logo_path), int(height), _screen_dpr())
    return QPixmap(cached) if cached is not None else None


def _win32_set_topmost(hwnd: int, enabled: bool, activate: bool = False) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        insert_after = _HWND_TOPMOST if enabled else _HWND_NOTOPMOST
        flags = _SWP_NOMOVE | _SWP_NOSIZE | _SWP_SHOWWINDOW
        if not activate:
            flags |= _SWP_NOACTIVATE
        _user32.SetWindowPos(wintypes.HWND(hwnd), insert_after, 0, 0, 0, 0, flags)
    except Exception:
        pass


def set_window_topmost(widget: QWidget, enabled: bool) -> None:
    """无闪烁切换窗口置顶状态。"""
    if sys.platform == "win32":
        _win32_set_topmost(int(widget.winId()), enabled, activate=False)
    else:
        widget.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        widget.show()


def bring_to_front(widget: QWidget, keep_on_top: bool = False) -> None:
    """强制将窗口拉到前台最上层（避免从 Genesis 触发时藏进任务栏）。"""
    widget.showNormal()
    widget.raise_()
    widget.activateWindow()
    if sys.platform != "win32":
        return
    hwnd = int(widget.winId())
    if not hwnd:
        return
    try:
        fg_hwnd = _user32.GetForegroundWindow()
        cur_tid = _kernel32.GetCurrentThreadId()
        fg_tid = _user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(_user32.AttachThreadInput(fg_tid, cur_tid, True))
        try:
            _user32.ShowWindow(wintypes.HWND(hwnd), _SW_RESTORE)
            _win32_set_topmost(hwnd, True, activate=True)
            _user32.BringWindowToTop(wintypes.HWND(hwnd))
            _user32.SetForegroundWindow(wintypes.HWND(hwnd))
        finally:
            if attached:
                _user32.AttachThreadInput(fg_tid, cur_tid, False)
    except Exception:
        pass
    if not keep_on_top:
        QTimer.singleShot(200, lambda: _win32_set_topmost(hwnd, False, activate=False))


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
