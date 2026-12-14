"""PyQt5 窗体公共工具：资源定位、原生 QProxyStyle + QPalette 极速主题引擎、矢量图标与 Win32 前台唤醒。"""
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

from PyQt5.QtCore import QEasingCurve, QEvent, QObject, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PyQt5.QtWidgets import QAbstractScrollArea, QApplication, QProxyStyle, QPushButton, QStyle, QWidget

from .tokens import COLORS, FONTS, RADII, get_active_theme, get_theme_colors, normalize_theme

_HWND_TOPMOST, _HWND_NOTOPMOST = wintypes.HWND(-1), wintypes.HWND(-2)
_SWP_FLAGS, _SWP_NOACTIVATE, _SW_RESTORE = 0x0043, 0x0010, 9
if sys.platform == "win32":
    _user32, _kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    _H, _I, _D, _B = wintypes.HWND, ctypes.c_int, wintypes.DWORD, wintypes.BOOL
    for _fn, _args, _res in (
        (_user32.SetWindowPos, [_H, _H, _I, _I, _I, _I, wintypes.UINT], _B), (_user32.GetForegroundWindow, [], _H),
        (_user32.GetWindowThreadProcessId, [_H, ctypes.POINTER(_D)], _D), (_user32.AttachThreadInput, [_D, _D, _B], _B),
        (_user32.BringWindowToTop, [_H], _B), (_user32.SetForegroundWindow, [_H], _B), (_user32.ShowWindow, [_H, _I], _B),
        (_user32.ShowWindowAsync, [_H, _I], _B), (_user32.FindWindowW, [wintypes.LPCWSTR, wintypes.LPCWSTR], _H),
        (_kernel32.GetCurrentThreadId, [], _D),
    ):
        _fn.argtypes, _fn.restype = _args, _res

_POLY_ICONS = {
    "chevron_down": (((3.8, 5.8), (8.0, 10.2), (12.2, 5.8)),),
    "chevron_up": (((3.8, 10.2), (8.0, 5.8), (12.2, 10.2)),),
    "chevron_right": (((5.8, 3.8), (10.2, 8.0), (5.8, 12.2)),),
    "check": (((3.4, 8.3), (6.6, 11.5), (12.6, 4.7)),),
    "collapse_right": (((4.0, 4.0), (7.8, 8.0), (4.0, 12.0)), ((8.2, 4.0), (12.0, 8.0), (8.2, 12.0))),
    "collapse_left": (((7.8, 4.0), (4.0, 8.0), (7.8, 12.0)), ((12.0, 4.0), (8.2, 8.0), (12.0, 12.0))),
    "close": (((4.2, 4.2), (11.8, 11.8)), ((11.8, 4.2), (4.2, 11.8))),
    "swap": (((3.0, 5.5), (12.5, 5.5)), ((10.0, 3.2), (12.5, 5.5), (10.0, 7.8)), ((13.0, 10.5), (3.5, 10.5)), ((6.0, 8.2), (3.5, 10.5), (6.0, 12.8))),
}
_ARROW_CACHE: Dict[str, Dict[str, str]] = {}
_BOX_STYLES = {
    "card": ("border", "bg_surface", RADII.card), "ruleBox": ("border", "bg_canvas", RADII.control),
    "segmentedShell": ("border", "bg_subtle", RADII.control), "resultBanner": ("status_success_border", "status_success_bg", RADII.control),
}


def build_theme_palette(theme: Optional[str] = None) -> QPalette:
    c, p = get_theme_colors(theme), QPalette()
    for role, col in (
        (QPalette.Window, c.bg_canvas), (QPalette.WindowText, c.text_primary), (QPalette.Base, c.bg_surface),
        (QPalette.AlternateBase, c.bg_subtle), (QPalette.Text, c.text_primary), (QPalette.Button, c.bg_surface),
        (QPalette.ButtonText, c.text_primary), (QPalette.Mid, c.border), (QPalette.Dark, c.border_strong),
        (QPalette.Light, c.bg_selected), (QPalette.Midlight, c.bg_hover), (QPalette.Highlight, c.brand_primary),
        (QPalette.HighlightedText, "#FFFFFF"), (QPalette.Link, c.brand_fg), (QPalette.ToolTipBase, c.tooltip_bg), (QPalette.ToolTipText, c.tooltip_fg),
    ):
        p.setColor(role, QColor(col))
    for role, col in ((QPalette.WindowText, c.text_muted), (QPalette.Text, c.text_muted), (QPalette.ButtonText, c.text_muted), (QPalette.Base, c.bg_canvas)):
        p.setColor(QPalette.Disabled, role, QColor(col))
    return p


class _WorkbenchStyle(QProxyStyle):
    """原生 QProxyStyle：实时读取 COLORS 绘制护眼松绿圆角工作台，零 QSS 全量重排。"""

    def __init__(self) -> None:
        super().__init__("Fusion")

    def sizeFromContents(self, ct, opt, sz, widget=None):
        res = super().sizeFromContents(ct, opt, sz, widget)
        if ct == QStyle.CT_PushButton and widget is not None:
            v = widget.property("variant") or ""
            if v in ("icon", "iconDanger", "toolItem", "groupHeader"):
                return sz
            pad = (20, 12) if v == "primary" else ((14, 6) if v in ("pill", "pin") else ((12, 4) if v == "inlineChip" else (16, 10)))
            return QSize(max(res.width(), sz.width() + pad[0]), max(res.height(), sz.height() + pad[1]))
        return res

    def _btn_palette(self, widget, state):
        c, v, r = get_theme_colors(), (widget.property("variant") or "") if widget is not None else "", RADII.control
        en, hov, prs = bool(state & QStyle.State_Enabled), bool(state & QStyle.State_MouseOver), bool(state & QStyle.State_Sunken)
        chk = bool(state & QStyle.State_On) or (widget is not None and str(widget.property("checked")).lower() == "true")
        act = widget is not None and str(widget.property("active")).lower() == "true"
        if v == "primary":
            bg = c.brand_disabled if not en else (c.brand_pressed if prs else (c.brand_hover if hov else c.brand_primary))
            return bg, bg, "#FFFFFF", r
        if v in ("pill", "pin"):
            return (c.bg_selected, c.border_brand, c.brand_fg, 13) if chk else (
                c.bg_subtle if not en else (c.status_success_bg if prs else (c.bg_selected if hov else c.bg_subtle)),
                c.border if not en else (c.border_brand if hov else c.border),
                c.text_muted if not en else (c.brand_fg if hov else c.text_secondary), 13)
        if v == "inlineChip":
            tone = widget.property("chipTone") if widget else ""
            if tone in ("purple", "warn"):
                return getattr(c, f"status_{tone}_bg"), getattr(c, f"status_{tone}_{'fg' if hov else 'border'}"), getattr(c, f"status_{tone}_fg"), 12
            return (c.bg_selected if prs else (c.bg_hover if hov else c.bg_surface)), (c.brand_primary if hov else c.border_strong), (c.brand_fg if hov else c.text_secondary), 12
        if v == "choice":
            return ((c.bg_selected, (c.brand_primary if hov else c.border_brand), c.brand_fg, r) if act else
                    (c.bg_hover if hov else c.bg_surface, c.brand_primary if hov else c.border_strong, c.brand_fg if hov else c.text_primary, r))
        if v == "segment":
            return (c.segment_hover_bg if hov and not act else "transparent"), "transparent", (c.brand_fg if act else (c.text_primary if hov else c.text_secondary)), 7
        if v in ("ghost", "groupHeader"):
            return (c.bg_subtle if hov else "transparent"), "transparent", (c.text_muted if not en else (c.brand_fg if hov else c.text_secondary)), 8
        if v in ("icon", "iconDanger"):
            if v == "iconDanger" and hov:
                return c.status_danger_bg, c.status_danger_border, c.status_danger_fg, 8
            return (c.bg_selected, c.border_brand, c.brand_fg, 8) if chk else (c.bg_selected if prs else (c.bg_subtle if hov else "transparent"), c.border if hov else "transparent", c.text_secondary, 8)
        if v == "toolItem":
            return (c.bg_canvas, c.border, c.text_muted, r) if not en else (c.bg_selected if prs else (c.bg_hover if hov else c.bg_surface), c.brand_primary if prs else (c.border_brand if hov else c.border), c.brand_fg if hov else c.text_primary, r)
        return (c.bg_subtle if not en else (c.bg_selected if prs else (c.bg_hover if hov else c.bg_surface)),
                c.border if not en else (c.brand_primary if (hov or (state & QStyle.State_HasFocus)) else c.border_strong),
                c.text_muted if not en else (c.brand_fg if hov else c.text_primary), r)

    @staticmethod
    def _paint_box(p, rect, bg, bd, rad: float, pw: float = 1.0) -> None:
        p.setPen(Qt.NoPen if bd == "transparent" else QPen(QColor(bd), pw))
        p.setBrush(Qt.NoBrush if bg == "transparent" else (bg if isinstance(bg, QLinearGradient) else QColor(bg)))
        p.drawRoundedRect(rect, rad, rad)

    def drawPrimitive(self, elem, opt, p, widget=None):
        c = get_theme_colors()
        if elem in (QStyle.PE_Widget, QStyle.PE_PanelButtonCommand, QStyle.PE_PanelLineEdit):
            if elem == QStyle.PE_Widget and widget is None or (elem == QStyle.PE_PanelButtonCommand and not isinstance(widget, QPushButton)):
                super().drawPrimitive(elem, opt, p, widget)
                return
            p.save()
            p.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(opt.rect).adjusted(0.5, 0.5, -0.5, -0.5)
            if elem == QStyle.PE_Widget:
                if widget.property("headerCard"):
                    grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
                    grad.setColorAt(0.0, QColor(c.bg_header_tint))
                    grad.setColorAt(1.0, QColor(c.bg_surface))
                    self._paint_box(p, rect, grad, c.border, RADII.card)
                    self._paint_box(p, QRectF(rect.left() + 8, rect.top(), max(0.0, rect.width() - 16), 3.0), c.brand_primary, "transparent", 1.5)
                elif widget.property("dockShell"):
                    p.setPen(QPen(QColor(c.border_strong), 1.0))
                    p.setBrush(QColor(c.bg_canvas))
                    p.drawRect(rect)
                else:
                    for prop, (bd, bg, rad) in _BOX_STYLES.items():
                        if widget.property(prop):
                            self._paint_box(p, rect, getattr(c, bg), getattr(c, bd), rad)
                            break
            elif elem == QStyle.PE_PanelButtonCommand:
                bg, bd, _fg, rad = self._btn_palette(widget, opt.state)
                self._paint_box(p, rect, bg, bd, rad)
            else:
                en, foc = bool(opt.state & QStyle.State_Enabled), bool(opt.state & QStyle.State_HasFocus)
                pw = 2.0 if foc else 1.0
                self._paint_box(p, QRectF(opt.rect).adjusted(pw / 2, pw / 2, -pw / 2, -pw / 2), c.bg_surface if en else c.bg_canvas, c.brand_primary if foc else c.border, RADII.control, pw)
            p.restore()
            return
        super().drawPrimitive(elem, opt, p, widget)

    def drawControl(self, elem, opt, p, widget=None):
        if elem == QStyle.CE_PushButtonLabel and isinstance(widget, QPushButton):
            prev = opt.palette.color(QPalette.ButtonText)
            opt.palette.setColor(QPalette.ButtonText, QColor(self._btn_palette(widget, opt.state)[2]))
            super().drawControl(elem, opt, p, widget)
            opt.palette.setColor(QPalette.ButtonText, prev)
            return
        super().drawControl(elem, opt, p, widget)


apply_window_theme = lambda widget: widget.update()
_screen_dpr = lambda: max(1.0, float(QApplication.primaryScreen().devicePixelRatio())) if QApplication.primaryScreen() is not None else 1.0


def resolve_asset_path(filename: str) -> Path:
    cands = ([Path(getattr(sys, "_MEIPASS")) / "assets" / filename, Path(sys.executable).resolve().parent / "assets" / filename]
             if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS") else [])
    cands.extend((Path(__file__).resolve().parents[3] / "assets" / filename, Path.cwd() / "assets" / filename))
    return next((p for p in cands if p.exists()), cands[0])


def compute_ui_scale() -> float:
    scr = QApplication.primaryScreen()
    if scr is None:
        return 1.0
    geo, dpr = scr.availableGeometry(), scr.devicePixelRatio()
    return 1.15 if dpr <= 1.01 and geo.width() >= 2400 else (0.94 if geo.height() <= 800 else 1.0)


def ensure_qt_app() -> QApplication:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        if not app.property("_xytd_styled"):
            _apply_app_defaults(app)
        return app
    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    _apply_app_defaults(app)
    return app


def render_vector_pixmap(name: str, size: int = 16, color: Optional[str] = None, *,
                         filled: bool = False, stroke_width: float = 1.6, dpr: float = 0.0) -> QPixmap:
    return QPixmap(_cached_pixmap(name, size, COLORS.text_secondary if color is None else color, filled, stroke_width, dpr if dpr > 0 else _screen_dpr()))


def _draw_poly(p: QPainter, pts, *, close: bool = False) -> None:
    path = QPainterPath()
    path.moveTo(*pts[0])
    for pt in pts[1:]:
        path.lineTo(*pt)
    close and path.closeSubpath()
    p.drawPath(path)


@lru_cache(maxsize=256)
def _cached_pixmap(name: str, size: int, color: str, filled: bool, stroke: float, ratio: float) -> QPixmap:
    px = max(8, int(round(size * ratio)))
    pix = QPixmap(px, px)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(px / 16.0, px / 16.0)
    qc = QColor(color)
    p.setPen(QPen(qc, stroke, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(qc if filled else Qt.NoBrush)
    if name in _POLY_ICONS:
        for pts in _POLY_ICONS[name]:
            _draw_poly(p, pts)
    elif name == "pin":
        _draw_poly(p, ((5.2, 3.0), (10.8, 3.0), (9.8, 6.8), (11.6, 9.2), (4.4, 9.2), (6.2, 6.8)), close=True)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(8.0, 9.2), QPointF(8.0, 13.5))
    elif name == "refresh":
        p.drawArc(QRectF(3.0, 3.0, 10.0, 10.0), 40 * 16, 290 * 16)
        p.drawLine(QPointF(11.6, 2.8), QPointF(12.3, 5.6))
        p.drawLine(QPointF(9.5, 5.3), QPointF(12.3, 5.6))
    elif name == "error":
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(2.0, 2.0, 12.0, 12.0))
        p.drawLine(QPointF(8.0, 5.0), QPointF(8.0, 8.8))
        p.setPen(Qt.NoPen)
        p.setBrush(qc)
        p.drawEllipse(QRectF(7.1, 10.4, 1.8, 1.8))
    elif name == "moon":
        outer, cut = QPainterPath(), QPainterPath()
        outer.addEllipse(QRectF(2.8, 2.8, 10.4, 10.4))
        cut.addEllipse(QRectF(6.4, 1.8, 8.6, 8.6))
        p.drawPath(outer.subtracted(cut))
    elif name == "sun":
        p.drawEllipse(QRectF(5.2, 5.2, 5.6, 5.6))
        p.setBrush(Qt.NoBrush)
        for i in range(8):
            a = i * (math.pi / 4.0)
            p.drawLine(QPointF(8.0 + 4.3 * math.cos(a), 8.0 + 4.3 * math.sin(a)), QPointF(8.0 + 6.0 * math.cos(a), 8.0 + 6.0 * math.sin(a)))
    p.end()
    pix.setDevicePixelRatio(ratio)
    return pix


def make_vector_icon(name: str, size: int = 15, *, color: Optional[str] = None, active_color: Optional[str] = None,
                     disabled_color: Optional[str] = None, filled_when_active: bool = False, stroke_width: float = 1.6) -> QIcon:
    return QIcon(_cached_icon(
        name, size, COLORS.text_secondary if color is None else color, COLORS.brand_fg if active_color is None else active_color,
        COLORS.text_muted if disabled_color is None else disabled_color, filled_when_active, stroke_width, _screen_dpr(),
    ))


@lru_cache(maxsize=128)
def _cached_icon(name, size, base_c, hover_c, off_c, filled_on, stroke, ratio) -> QIcon:
    icon = QIcon()
    normal, active, on_pix, off_pix = (
        render_vector_pixmap(name, size, base_c, stroke_width=stroke, dpr=ratio),
        render_vector_pixmap(name, size, hover_c, stroke_width=stroke, dpr=ratio),
        render_vector_pixmap(name, size, hover_c, filled=filled_on, stroke_width=stroke, dpr=ratio),
        render_vector_pixmap(name, size, off_c, stroke_width=stroke, dpr=ratio),
    )
    for pix, mode, st in ((normal, QIcon.Normal, QIcon.Off), (active, QIcon.Active, QIcon.Off), (on_pix, QIcon.Normal, QIcon.On),
                          (on_pix, QIcon.Active, QIcon.On), (off_pix, QIcon.Disabled, QIcon.Off), (off_pix, QIcon.Disabled, QIcon.On)):
        icon.addPixmap(pix, mode, st)
    return icon


def ensure_qss_arrow_icons(theme: Optional[str] = None) -> Dict[str, str]:
    key = get_active_theme() if theme is None else normalize_theme(theme)
    cached = _ARROW_CACHE.get(key)
    if cached is not None and all(Path(p).is_file() for p in cached.values()):
        return cached
    pal, result = get_theme_colors(key), {}
    try:
        cdir = Path(tempfile.gettempdir()) / "xytd_cam_icons_v2" / key
        cdir.mkdir(parents=True, exist_ok=True)
        for name, shape, sz, col, sw in (
            ("down", "chevron_down", 12, pal.text_secondary, 1.8), ("down_disabled", "chevron_down", 12, pal.border_strong, 1.8),
            ("up_sm", "chevron_up", 10, pal.text_secondary, 2.0), ("down_sm", "chevron_down", 10, pal.text_secondary, 2.0),
            ("up_sm_disabled", "chevron_up", 10, pal.border_strong, 2.0), ("down_sm_disabled", "chevron_down", 10, pal.border_strong, 2.0),
        ):
            out = cdir / f"{name}.png"
            out.is_file() or render_vector_pixmap(shape, sz, col, stroke_width=sw, dpr=2.0).save(str(out), "PNG")
            if out.is_file():
                result[name] = out.as_posix()
    except Exception:
        return {}
    _ARROW_CACHE[key] = result
    return result


def apply_app_theme_stylesheet(app: QApplication, theme: Optional[str] = None) -> str:
    key = get_active_theme() if theme is None else normalize_theme(theme)
    app.styleSheet() and app.setStyleSheet("")
    app.setPalette(build_theme_palette(key))
    return key


def _apply_app_defaults(app: QApplication) -> None:
    from .liquid_theme import get_theme_manager
    app.setStyle(_WorkbenchStyle())
    font = QFont(FONTS.ui)
    font.setPixelSize(max(1, int(round(FONTS.body_size * compute_ui_scale()))))
    app.setFont(font)
    get_theme_manager().init_app_theme(app)
    ico = resolve_asset_path("xytd_logo.ico")
    ico.exists() and app.setWindowIcon(QIcon(str(ico)))
    app.setProperty("_xytd_styled", True)


@lru_cache(maxsize=16)
def _cached_logo(path_str: str, height: int, dpr: float) -> Optional[QPixmap]:
    pix = QPixmap(path_str)
    if pix.isNull():
        return None
    scaled = pix.scaledToHeight(max(1, int(round(height * dpr))), Qt.SmoothTransformation)
    scaled.setDevicePixelRatio(dpr)
    return scaled


def load_logo_pixmap(height: int) -> Optional[QPixmap]:
    path = resolve_asset_path("xytd_logo.png")
    pix = _cached_logo(str(path), height, _screen_dpr()) if path.exists() else None
    return QPixmap(pix) if pix is not None else None


def _win32_set_topmost(hwnd: int, enabled: bool, activate: bool = False) -> None:
    if sys.platform == "win32" and hwnd:
        try:
            _user32.SetWindowPos(wintypes.HWND(hwnd), _HWND_TOPMOST if enabled else _HWND_NOTOPMOST, 0, 0, 0, 0, _SWP_FLAGS | (0 if activate else _SWP_NOACTIVATE))
        except Exception:
            pass


def set_window_topmost(widget: QWidget, enabled: bool) -> None:
    if sys.platform == "win32":
        _win32_set_topmost(int(widget.winId()), enabled)
    else:
        widget.setWindowFlag(Qt.WindowStaysOnTopHint, enabled)
        widget.show()


def bring_to_front(widget: QWidget, keep_on_top: bool = False) -> None:
    widget.showNormal()
    widget.raise_()
    widget.activateWindow()
    if sys.platform != "win32" or not int(widget.winId()):
        return
    hwnd = int(widget.winId())
    try:
        fg, cur_tid = _user32.GetForegroundWindow(), _kernel32.GetCurrentThreadId()
        fg_tid = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(_user32.AttachThreadInput(fg_tid, cur_tid, True)) if fg_tid and fg_tid != cur_tid else False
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
        QTimer.singleShot(200, lambda: _win32_set_topmost(hwnd, False))


def show_error_dialog(title: str, message: str, parent: Optional[QWidget] = None) -> None:
    from .base_dialog import build_error_dialog
    ensure_qt_app()
    dlg = build_error_dialog(parent, title, message)
    dlg.show()
    bring_to_front(dlg, keep_on_top=False)
    dlg.exec_()


@contextmanager
def single_instance_guard(mutex_name: str, window_title: str) -> Iterator[bool]:
    if sys.platform != "win32":
        yield True
        return
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes, k32.CreateMutexW.restype = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR), wintypes.HANDLE
    k32.CloseHandle.argtypes, k32.CloseHandle.restype = (wintypes.HANDLE,), wintypes.BOOL
    ctypes.set_last_error(0)
    handle, err = k32.CreateMutexW(None, False, mutex_name), ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(err)
    try:
        if err == 183:
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                hwnd = _user32.FindWindowW(None, window_title)
                if hwnd:
                    _user32.ShowWindowAsync(hwnd, _SW_RESTORE)
                    _user32.SetForegroundWindow(hwnd)
                    break
                time.sleep(0.05)
        yield err != 183
    finally:
        k32.CloseHandle(handle)


class _SmoothScrollFilter(QObject):
    def __init__(self, area: QAbstractScrollArea, step_px: int = 44) -> None:
        super().__init__(area)
        self._step, self._bar = max(16, int(step_px)), area.verticalScrollBar()
        self._bar.setSingleStep(max(12, self._step // 2))
        self._target = self._bar.value()
        self._anim = QPropertyAnimation(self._bar, b"value", self)
        self._anim.setDuration(110)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._bar.sliderPressed.connect(self._anim.stop)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Wheel and self._bar.maximum() > 0:
            py, dy = event.pixelDelta().y(), event.angleDelta().y()
            if py or dy:
                self._anim.stop()
                base = self._bar.value() if (py or self._anim.state() != QPropertyAnimation.Running) else self._target
                self._target = max(self._bar.minimum(), min(self._bar.maximum(), int(round(base - (py if py else (dy / 120.0) * self._step)))))
                if py:
                    self._bar.setValue(self._target)
                else:
                    self._anim.setStartValue(self._bar.value())
                    self._anim.setEndValue(self._target)
                    self._anim.start()
                event.accept()
                return True
        return super().eventFilter(obj, event)


def install_smooth_scroll(scroll_area: QAbstractScrollArea, step_px: int = 44) -> None:
    filt = _SmoothScrollFilter(scroll_area, step_px=step_px)
    scroll_area.viewport().installEventFilter(filt)
    scroll_area.installEventFilter(filt)
    scroll_area.setProperty("_xytd_smooth_scroll", filt)
