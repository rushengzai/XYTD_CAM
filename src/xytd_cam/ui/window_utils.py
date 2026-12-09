"""PyQt5 窗体公共工具：资源定位、全局主题初始化与 Windows 强制前台唤醒。"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QEasingCurve, QEvent, QObject, QPropertyAnimation, Qt, QTimer
from PyQt5.QtGui import QIcon, QPixmap
from PyQt5.QtWidgets import QAbstractScrollArea, QApplication, QMessageBox, QWidget

from .tokens import build_app_stylesheet

_HWND_TOPMOST = wintypes.HWND(-1)
_HWND_NOTOPMOST = wintypes.HWND(-2)
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_SHOWWINDOW = 0x0040
_SWP_NOACTIVATE = 0x0010
_SW_RESTORE = 9

if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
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


def _apply_app_defaults(app: QApplication) -> None:
    app.setStyleSheet(build_app_stylesheet(compute_ui_scale()))
    ico_path = resolve_asset_path("xytd_logo.ico")
    if ico_path.exists():
        app.setWindowIcon(QIcon(str(ico_path)))
    app.setProperty("_xytd_styled", True)


def load_logo_pixmap(height: int) -> Optional[QPixmap]:
    """按高分屏 DPR 采样加载品牌 Logo，保证 2K/4K 屏下锐利清晰。"""
    logo_path = resolve_asset_path("xytd_logo.png")
    if not logo_path.exists():
        return None
    pix = QPixmap(str(logo_path))
    if pix.isNull():
        return None
    screen = QApplication.primaryScreen()
    dpr = max(1.0, float(screen.devicePixelRatio())) if screen is not None else 1.0
    scaled = pix.scaledToHeight(max(1, int(round(height * dpr))), Qt.SmoothTransformation)
    scaled.setDevicePixelRatio(dpr)
    return scaled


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

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Wheel and self._bar.maximum() > 0:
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
