"""窗口外观、全局样式与前台显示，不初始化应用或创建对话框。"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import QApplication, QWidget

from .vector_icons import _screen_dpr
from .tokens import THEME_DARK, ThemeSpec, build_app_stylesheet, get_active_theme, get_active_theme_spec, normalize_theme
from .vector_icons import ensure_qss_arrow_icons


_HWND_TOPMOST = wintypes.HWND(-1)
_HWND_NOTOPMOST = wintypes.HWND(-2)
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_SHOWWINDOW = 0x0040
_SWP_NOACTIVATE = 0x0010
_SW_RESTORE = 9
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
