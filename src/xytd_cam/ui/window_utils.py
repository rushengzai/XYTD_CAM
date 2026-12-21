"""PyQt5 窗体公共工具：资源定位、全局主题初始化与 Windows 强制前台唤醒。"""

from __future__ import annotations

import ctypes
import math
import sys
import tempfile
import time
from contextlib import contextmanager
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterator, Optional

from PyQt5.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, QPropertyAnimation, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QWheelEvent
from PyQt5.QtWidgets import QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QMessageBox, QWidget

from .tokens import COLORS, THEME_DARK, build_app_stylesheet, get_active_theme, get_theme_colors, normalize_theme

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


def _screen_dpr() -> float:
    screen = QApplication.primaryScreen()
    return max(1.0, float(screen.devicePixelRatio())) if screen is not None else 1.0


def render_vector_pixmap(
    name: str,
    size: int = 16,
    color: Optional[str] = None,
    *,
    filled: bool = False,
    stroke_width: float = 1.6,
    dpr: float = 0.0,
) -> QPixmap:
    """使用 QPainter 绘制高分屏抗锯齿单色矢量图标（零 QtSvg 依赖，Win7/Win10/Win11 一致）。"""
    resolved_color = color if color is not None else COLORS.text_secondary
    ratio = float(dpr) if dpr > 0 else _screen_dpr()
    return QPixmap(_cached_vector_pixmap(name, int(size), resolved_color, bool(filled), float(stroke_width), ratio))


@lru_cache(maxsize=256)
def _cached_vector_pixmap(
    name: str,
    size: int,
    resolved_color: str,
    filled: bool,
    stroke_width: float,
    ratio: float,
) -> QPixmap:
    px = max(8, int(round(size * ratio)))
    pix = QPixmap(px, px)
    pix.fill(Qt.transparent)

    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.scale(px / 16.0, px / 16.0)

    qcolor = QColor(resolved_color)
    pen = QPen(qcolor, stroke_width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(qcolor if filled else Qt.NoBrush)

    if name == "pin":
        # 极简直立精密图钉：未激活线框，激活态实心填充
        head = QPainterPath()
        head.moveTo(5.2, 3.0)
        head.lineTo(10.8, 3.0)
        head.lineTo(9.8, 6.8)
        head.lineTo(11.6, 9.2)
        head.lineTo(4.4, 9.2)
        head.lineTo(6.2, 6.8)
        head.closeSubpath()
        painter.drawPath(head)
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(QPointF(8.0, 9.2), QPointF(8.0, 13.5))
    elif name == "swap":
        # 左右停靠切换双箭头
        painter.drawLine(QPointF(3.0, 5.5), QPointF(12.5, 5.5))
        painter.drawLine(QPointF(10.0, 3.2), QPointF(12.5, 5.5))
        painter.drawLine(QPointF(10.0, 7.8), QPointF(12.5, 5.5))
        painter.drawLine(QPointF(13.0, 10.5), QPointF(3.5, 10.5))
        painter.drawLine(QPointF(6.0, 8.2), QPointF(3.5, 10.5))
        painter.drawLine(QPointF(6.0, 12.8), QPointF(3.5, 10.5))
    elif name == "collapse_right":
        # 双折线向右收起
        for dx in (0.0, 4.2):
            path = QPainterPath()
            path.moveTo(4.0 + dx, 4.0)
            path.lineTo(7.8 + dx, 8.0)
            path.lineTo(4.0 + dx, 12.0)
            painter.drawPath(path)
    elif name == "collapse_left":
        # 双折线向左收起
        for dx in (0.0, 4.2):
            path = QPainterPath()
            path.moveTo(7.8 + dx, 4.0)
            path.lineTo(4.0 + dx, 8.0)
            path.lineTo(7.8 + dx, 12.0)
            painter.drawPath(path)
    elif name == "close":
        painter.drawLine(QPointF(4.2, 4.2), QPointF(11.8, 11.8))
        painter.drawLine(QPointF(11.8, 4.2), QPointF(4.2, 11.8))
    elif name == "refresh":
        painter.drawArc(QRectF(3.0, 3.0, 10.0, 10.0), 40 * 16, 290 * 16)
        painter.drawLine(QPointF(11.6, 2.8), QPointF(12.3, 5.6))
        painter.drawLine(QPointF(9.5, 5.3), QPointF(12.3, 5.6))
    elif name == "chevron_down":
        path = QPainterPath()
        path.moveTo(3.8, 5.8)
        path.lineTo(8.0, 10.2)
        path.lineTo(12.2, 5.8)
        painter.drawPath(path)
    elif name == "chevron_up":
        path = QPainterPath()
        path.moveTo(3.8, 10.2)
        path.lineTo(8.0, 5.8)
        path.lineTo(12.2, 10.2)
        painter.drawPath(path)
    elif name == "chevron_right":
        path = QPainterPath()
        path.moveTo(5.8, 3.8)
        path.lineTo(10.2, 8.0)
        path.lineTo(5.8, 12.2)
        painter.drawPath(path)
    elif name == "check":
        path = QPainterPath()
        path.moveTo(3.4, 8.3)
        path.lineTo(6.6, 11.5)
        path.lineTo(12.6, 4.7)
        painter.drawPath(path)
    elif name == "error":
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(2.0, 2.0, 12.0, 12.0))
        painter.drawLine(QPointF(8.0, 5.0), QPointF(8.0, 8.8))
        painter.setPen(Qt.NoPen)
        painter.setBrush(qcolor)
        painter.drawEllipse(QRectF(7.1, 10.4, 1.8, 1.8))
    elif name == "moon":
        # 精致线性新月图标（浅色模式下提示切换至深色主题）
        outer = QPainterPath()
        outer.addEllipse(QRectF(2.8, 2.8, 10.4, 10.4))
        cut = QPainterPath()
        cut.addEllipse(QRectF(6.4, 1.8, 8.6, 8.6))
        crescent = outer.subtracted(cut)
        painter.drawPath(crescent)
    elif name == "sun":
        # 精致线性太阳图标（深色模式下提示切换至浅色主题）
        painter.drawEllipse(QRectF(5.2, 5.2, 5.6, 5.6))
        painter.setBrush(Qt.NoBrush)
        for idx in range(8):
            angle = idx * (math.pi / 4.0)
            x1 = 8.0 + 4.3 * math.cos(angle)
            y1 = 8.0 + 4.3 * math.sin(angle)
            x2 = 8.0 + 6.0 * math.cos(angle)
            y2 = 8.0 + 6.0 * math.sin(angle)
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    elif name == "settings":
        # 精密线性齿轮图标（工作台 Step 命名规范设置）
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(5.7, 5.7, 4.6, 4.6))
        painter.drawEllipse(QRectF(3.9, 3.9, 8.2, 8.2))
        for idx in range(8):
            angle = idx * (math.pi / 4.0)
            x1 = 8.0 + 4.4 * math.cos(angle)
            y1 = 8.0 + 4.4 * math.sin(angle)
            x2 = 8.0 + 6.2 * math.cos(angle)
            y2 = 8.0 + 6.2 * math.sin(angle)
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    painter.end()
    pix.setDevicePixelRatio(ratio)
    return pix


def make_vector_icon(
    name: str,
    size: int = 15,
    *,
    color: Optional[str] = None,
    active_color: Optional[str] = None,
    disabled_color: Optional[str] = None,
    filled_when_active: bool = False,
    stroke_width: float = 1.6,
) -> QIcon:
    """构建带 Normal / Active(Hover) / On(Checked) / Disabled 状态的单色矢量 QIcon。"""
    base_c = color if color is not None else COLORS.text_secondary
    hover_c = active_color if active_color is not None else COLORS.brand_fg
    off_c = disabled_color if disabled_color is not None else COLORS.text_muted
    return QIcon(
        _cached_vector_icon(
            name, int(size), base_c, hover_c, off_c, bool(filled_when_active), float(stroke_width), _screen_dpr()
        )
    )


@lru_cache(maxsize=128)
def _cached_vector_icon(
    name: str,
    size: int,
    base_c: str,
    hover_c: str,
    off_c: str,
    filled_when_active: bool,
    stroke_width: float,
    ratio: float,
) -> QIcon:
    icon = QIcon()
    normal_pix = render_vector_pixmap(name, size, base_c, filled=False, stroke_width=stroke_width, dpr=ratio)
    icon.addPixmap(normal_pix, QIcon.Normal, QIcon.Off)
    active_pix = render_vector_pixmap(name, size, hover_c, filled=False, stroke_width=stroke_width, dpr=ratio)
    icon.addPixmap(active_pix, QIcon.Active, QIcon.Off)
    on_pix = render_vector_pixmap(
        name, size, hover_c, filled=filled_when_active, stroke_width=stroke_width, dpr=ratio
    )
    icon.addPixmap(on_pix, QIcon.Normal, QIcon.On)
    icon.addPixmap(on_pix, QIcon.Active, QIcon.On)
    disabled_pix = render_vector_pixmap(name, size, off_c, filled=False, stroke_width=stroke_width, dpr=ratio)
    icon.addPixmap(disabled_pix, QIcon.Disabled, QIcon.Off)
    icon.addPixmap(disabled_pix, QIcon.Disabled, QIcon.On)
    return icon


_ARROW_CACHE: Dict[str, Dict[str, str]] = {}


def ensure_qss_arrow_icons(theme: Optional[str] = None) -> Dict[str, str]:
    """按主题在系统临时目录缓存 2x 抗锯齿下拉/微调箭头 PNG，供全局 QSS url() 稳定渲染。"""
    theme_key = normalize_theme(theme) if theme is not None else get_active_theme()
    cached = _ARROW_CACHE.get(theme_key)
    if cached is not None and all(Path(p).is_file() for p in cached.values()):
        return cached
    palette = get_theme_colors(theme_key)
    specs = {
        "down": ("chevron_down", 12, palette.text_secondary, 1.8),
        "down_disabled": ("chevron_down", 12, palette.border_strong, 1.8),
        "up_sm": ("chevron_up", 10, palette.text_secondary, 2.0),
        "down_sm": ("chevron_down", 10, palette.text_secondary, 2.0),
        "up_sm_disabled": ("chevron_up", 10, palette.border_strong, 2.0),
        "down_sm_disabled": ("chevron_down", 10, palette.border_strong, 2.0),
    }
    result: Dict[str, str] = {}
    try:
        cache_dir = Path(tempfile.gettempdir()) / "xytd_cam_icons_v2" / theme_key
        cache_dir.mkdir(parents=True, exist_ok=True)
        for key, (shape, size, color, stroke) in specs.items():
            out = cache_dir / f"{key}.png"
            if not out.is_file():
                pix = render_vector_pixmap(shape, size, color, stroke_width=stroke, dpr=2.0)
                pix.save(str(out), "PNG")
            if out.is_file():
                result[key] = out.as_posix()
    except Exception:
        return {}
    _ARROW_CACHE[theme_key] = result
    return result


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


def apply_app_theme_stylesheet(app: QApplication, theme: Optional[str] = None) -> str:
    """按指定主题（或当前活跃主题）即时刷新全局 QApplication 样式表、矢量箭头与 Win10/11 标题栏。"""
    theme_key = normalize_theme(theme) if theme is not None else get_active_theme()
    arrows = ensure_qss_arrow_icons(theme_key)
    app.setStyleSheet(build_app_stylesheet(compute_ui_scale(), arrows=arrows, theme=theme_key))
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


def show_error_dialog(title: str, message: str, parent: Optional[QWidget] = None) -> None:
    """统一现代风格错误弹窗（启动异常时自动前台唤醒）。"""
    ensure_qt_app()
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Critical)
    box.setWindowTitle(title)
    box.setText(message)
    box.setStandardButtons(QMessageBox.Ok)
    box.button(QMessageBox.Ok).setText("确定")
    box.show()
    bring_to_front(box, keep_on_top=True)
    box.exec_()


def _wake_existing_window(window_title: str, timeout_s: float = 1.0) -> None:
    if sys.platform != "win32" or not window_title:
        return
    user32 = ctypes.WinDLL("user32")
    find_window = user32.FindWindowW
    find_window.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    find_window.restype = wintypes.HWND
    show_window = user32.ShowWindowAsync
    show_window.argtypes = (wintypes.HWND, ctypes.c_int)
    show_window.restype = wintypes.BOOL
    set_foreground = user32.SetForegroundWindow
    set_foreground.argtypes = (wintypes.HWND,)
    set_foreground.restype = wintypes.BOOL

    deadline = time.monotonic() + max(0.0, float(timeout_s))
    while True:
        hwnd = find_window(None, window_title)
        if hwnd:
            show_window(hwnd, _SW_RESTORE)
            set_foreground(hwnd)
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


class _SmoothScrollFilter(QObject):
    """限制单格滚轮跨度并做短时缓动插值，避免滚轮一格跳过多行或卡顿感。"""

    def __init__(self, scroll_area: QAbstractScrollArea, step_px: int = 44) -> None:
        super().__init__(scroll_area)
        self._area = scroll_area
        self._step_px = max(16, int(step_px))
        self._bar = scroll_area.verticalScrollBar()
        self._bar.setSingleStep(max(12, self._step_px // 2))
        self._target = self._bar.value()
        self._anim = QPropertyAnimation(self._bar, b"value", self)
        self._anim.setDuration(110)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bar.sliderPressed.connect(self._anim.stop)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Wheel and self._bar.maximum() > 0:
            pixel_y = event.pixelDelta().y()
            if pixel_y != 0:
                self._anim.stop()
                nxt = max(self._bar.minimum(), min(self._bar.maximum(), self._bar.value() - pixel_y))
                self._bar.setValue(nxt)
                self._target = nxt
                event.accept()
                return True
            delta_y = event.angleDelta().y()
            if delta_y != 0:
                if self._anim.state() != QPropertyAnimation.Running:
                    self._target = self._bar.value()
                steps = delta_y / 120.0
                self._target = int(round(self._target - steps * self._step_px))
                self._target = max(self._bar.minimum(), min(self._bar.maximum(), self._target))
                self._anim.stop()
                self._anim.setStartValue(self._bar.value())
                self._anim.setEndValue(self._target)
                self._anim.start()
                event.accept()
                return True
        return super().eventFilter(obj, event)


def install_smooth_scroll(scroll_area: QAbstractScrollArea, step_px: int = 44) -> None:
    """为任意 QListWidget / QScrollArea 安装平滑可控滚轮。"""
    filt = _SmoothScrollFilter(scroll_area, step_px=step_px)
    scroll_area.viewport().installEventFilter(filt)
    scroll_area.installEventFilter(filt)
    scroll_area.setProperty("_xytd_smooth_scroll", filt)


class _UnfocusedWheelGuard(QObject):
    """防止鼠标滚轮划过未聚焦的微调框或下拉框时误改参数，并把滚轮透传给外层滚动容器。"""

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._forwarding = False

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
        if isinstance(ctrl, QAbstractSpinBox):
            le = ctrl.lineEdit()
            return le is not None and le.hasFocus()
        if isinstance(ctrl, QComboBox):
            le = ctrl.lineEdit()
            if le is not None and le.hasFocus():
                return True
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

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if self._forwarding or event.type() != QEvent.Wheel or not isinstance(obj, QWidget):
            return super().eventFilter(obj, event)
        ctrl = self._find_guarded_control(obj)
        if ctrl is None or self._is_control_active(ctrl):
            return super().eventFilter(obj, event)
        area = self._find_ancestor_scroll_area(ctrl)
        if area is not None and isinstance(event, QWheelEvent):
            viewport = area.viewport()
            local_pos = QPointF(viewport.mapFromGlobal(event.globalPos()))
            forwarded = QWheelEvent(
                local_pos,
                event.globalPosF(),
                event.pixelDelta(),
                event.angleDelta(),
                event.buttons(),
                event.modifiers(),
                event.phase(),
                event.inverted(),
            )
            self._forwarding = True
            try:
                QApplication.sendEvent(viewport, forwarded)
            finally:
                self._forwarding = False
        event.accept()
        return True


def install_unfocused_wheel_guard(app: QApplication) -> _UnfocusedWheelGuard:
    """在应用级安装非聚焦滚轮防误改过滤器（幂等）。"""
    existing = app.property("_xytd_wheel_guard")
    if isinstance(existing, _UnfocusedWheelGuard):
        return existing
    guard = _UnfocusedWheelGuard(app)
    app.installEventFilter(guard)
    app.setProperty("_xytd_wheel_guard", guard)
    return guard


def shake_widget(widget: QWidget, amplitude: int = 6, duration_ms: int = 300) -> None:
    """对控件执行可打断的轻量水平弹性防呆微抖动（如空选提醒），结束严格归位。"""
    if widget is None or not widget.isVisible():
        return
    prev = widget.property("_xytd_shake_anim")
    origin = widget.property("_xytd_shake_origin")
    if isinstance(prev, QPropertyAnimation):
        prev.stop()
        if isinstance(origin, QPoint):
            widget.move(origin)
    base = QPoint(widget.pos())
    widget.setProperty("_xytd_shake_origin", base)
    amp = max(2, int(amplitude))
    anim = QPropertyAnimation(widget, b"pos", widget)
    anim.setDuration(max(120, int(duration_ms)))
    anim.setEasingCurve(QEasingCurve.InOutSine)
    anim.setKeyValueAt(0.0, base)
    anim.setKeyValueAt(0.20, QPoint(base.x() - amp, base.y()))
    anim.setKeyValueAt(0.45, QPoint(base.x() + int(round(amp * 0.8)), base.y()))
    anim.setKeyValueAt(0.70, QPoint(base.x() - int(round(amp * 0.45)), base.y()))
    anim.setKeyValueAt(0.88, QPoint(base.x() + int(round(amp * 0.2)), base.y()))
    anim.setKeyValueAt(1.0, base)

    def _finish() -> None:
        widget.move(base)
        widget.setProperty("_xytd_shake_origin", None)

    anim.finished.connect(_finish)
    widget.setProperty("_xytd_shake_anim", anim)
    anim.start()
