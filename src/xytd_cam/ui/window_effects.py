"""窗口焦点、滚动、滚轮保护、减动效与通用提示动效。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import sys
import time
import weakref
from typing import Callable, List, Optional, Tuple

from PyQt5.QtCore import QEasingCurve, QElapsedTimer, QEvent, QObject, QPoint, QPointF, QPropertyAnimation, Qt, QTimer, QVariantAnimation
from PyQt5.QtGui import QColor, QPainter, QPixmap, QWheelEvent
from PyQt5.QtWidgets import QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QPushButton, QWidget

from xytd_cam.core.step_naming import load_performance_mode, save_performance_mode
from .tokens import MOTION
from .vector_icons import _RefreshSpinController, install_refresh_spin

_SPI_GETCLIENTAREAANIMATION = 0x1042
_REDUCED_MOTION_TTL_SEC = 5.0
_REDUCED_MOTION_CACHE: Optional[Tuple[float, bool]] = None
_PERFORMANCE_MODE: Optional[bool] = None


def _reset_reduced_motion_cache() -> None:
    """重置系统减动效与低配精简动效缓存（供单测使用）。"""
    global _REDUCED_MOTION_CACHE, _PERFORMANCE_MODE
    _REDUCED_MOTION_CACHE = None
    _PERFORMANCE_MODE = None


def get_performance_mode() -> bool:
    """读取全局低配精简动效模式（首次懒加载偏好，后续 O(1) 内存读取）。"""
    global _PERFORMANCE_MODE
    if _PERFORMANCE_MODE is None:
        _PERFORMANCE_MODE = bool(load_performance_mode())
    return _PERFORMANCE_MODE


def set_performance_mode(enabled: bool, *, persist: bool = False) -> bool:
    """立即更新全局低配精简动效模式，可选同步持久化到偏好文件。"""
    global _PERFORMANCE_MODE
    flag = bool(enabled)
    _PERFORMANCE_MODE = flag
    if persist:
        save_performance_mode(flag)
    return flag


def _query_reduced_motion_win32() -> bool:
    spi = ctypes.windll.user32.SystemParametersInfoW
    spi.argtypes = (wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT)
    spi.restype = wintypes.BOOL
    enabled = ctypes.c_int(1)
    return bool(spi(_SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0)) and enabled.value == 0


def is_reduced_motion_enabled() -> bool:
    """判断减动效是否启用：低配精简动效开启时立即返回 True，否则按 5 秒 TTL 查询 Win32 偏好。"""
    global _REDUCED_MOTION_CACHE
    if get_performance_mode():
        return True
    if sys.platform != "win32":
        return False
    now, cached = time.monotonic(), _REDUCED_MOTION_CACHE
    if cached is not None and (now - cached[0]) < _REDUCED_MOTION_TTL_SEC:
        return cached[1]
    try:
        result = _query_reduced_motion_win32()
    except Exception:
        result = False
    _REDUCED_MOTION_CACHE = (now, result)
    return result


def motion_duration(base_ms: int, *, ratio: float = 1.0, min_ms: int = 60) -> int:
    """按系统减动效偏好与剩余路程比例折算有效动效时长（减动效开启时返回 0）。"""
    if base_ms <= 0 or is_reduced_motion_enabled():
        return 0
    scaled = int(round(float(base_ms) * max(0.0, min(1.5, float(ratio)))))
    if scaled <= 0:
        return 0
    return max(min(int(min_ms), int(base_ms)), scaled)


def lerp_color(start_color: str, end_color: str, t: float) -> QColor:
    """对两个颜色做抗裁剪线性插值（供自绘控件同步色阶过渡）。"""
    u = 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else float(t))
    c1, c2 = QColor(start_color), QColor(end_color)
    return QColor(*(int(round(a + (b - a) * u)) for a, b in zip(c1.getRgb(), c2.getRgb())))


def repolish(widget: QWidget, **props: object) -> None:
    """更新动态属性并刷新 Qt QSS 样式。"""
    for key, value in props.items():
        if widget.property(key) != value:
            widget.setProperty(key, value)
    style = widget.style()
    if style is not None:
        style.unpolish(widget); style.polish(widget)
    widget.update()


class _ButtonFocusFilter(QObject):
    """只为 Tab / Shift+Tab 导航显示焦点框，保留按钮的实际焦点和快捷键。"""

    _tab_pressed = False

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        kind = event.type()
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
            repolish(obj, tabFocus=visible)
        return False


class _SmoothScrollFilter(QObject):
    """指数阻尼平滑滚轮：单定时器 60fps 追踪，连滚连续提速无锯齿，静止自动停表零 CPU。"""

    def __init__(self, scroll_area: QAbstractScrollArea, step_px: int = 44) -> None:
        super().__init__(scroll_area)
        self._area = scroll_area
        self._step_px = max(16, int(step_px))
        self._bar = scroll_area.verticalScrollBar()
        self._bar.setSingleStep(max(12, self._step_px // 2))
        self._current = self._target = float(self._bar.value())
        self._tau_ms, self._elapsed = 45.0, QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._on_tick)
        self._bar.sliderPressed.connect(self._stop)

    def _stop(self) -> None:
        self._timer.stop()
        self._current = self._target = float(self._bar.value())

    def _on_tick(self) -> None:
        dt = max(4.0, min(64.0, float(self._elapsed.restart()) if self._elapsed.isValid() else 16.0))
        diff = self._target - self._current
        if abs(diff) <= 0.6:
            final_val = max(self._bar.minimum(), min(self._bar.maximum(), int(round(self._target))))
            self._current = float(final_val)
            self._bar.setValue(final_val)
            self._timer.stop()
            return
        self._current += diff * (1.0 - math.exp(-dt / self._tau_ms))
        nxt = max(self._bar.minimum(), min(self._bar.maximum(), int(round(self._current))))
        if nxt != self._bar.value():
            self._bar.setValue(nxt)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Wheel and self._bar.maximum() > 0:
            pixel_y = event.pixelDelta().y()
            if pixel_y != 0:
                self._timer.stop()
                nxt = max(self._bar.minimum(), min(self._bar.maximum(), self._bar.value() - pixel_y))
                self._bar.setValue(nxt)
                self._current = self._target = float(nxt)
                event.accept()
                return True
            delta_y = event.angleDelta().y()
            if delta_y != 0:
                if not self._timer.isActive():
                    self._current = self._target = float(self._bar.value())
                nxt_target = self._target - (delta_y / 120.0) * self._step_px
                self._target = max(float(self._bar.minimum()), min(float(self._bar.maximum()), nxt_target))
                if is_reduced_motion_enabled():
                    self._timer.stop()
                    final_val = int(round(self._target))
                    self._current = float(final_val)
                    self._bar.setValue(final_val)
                elif not self._timer.isActive():
                    self._elapsed.start()
                    self._timer.start()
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

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if self._forwarding or event.type() != QEvent.Wheel or not isinstance(obj, QWidget):
            return super().eventFilter(obj, event)
        ctrl = self._find_guarded_control(obj)
        if ctrl is None or self._is_control_active(ctrl):
            return super().eventFilter(obj, event)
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
    """对控件执行可打断的轻量水平弹性防呆微抖动（减动效模式下静默跳过），结束严格归位。"""
    if widget is None or not widget.isVisible() or is_reduced_motion_enabled():
        return
    prev, origin = widget.property("_xytd_shake_anim"), widget.property("_xytd_shake_origin")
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
    for step, dx in ((0.0, 0), (0.20, -amp), (0.45, round(amp * 0.8)), (0.70, -round(amp * 0.45)), (0.88, round(amp * 0.2)), (1.0, 0)):
        anim.setKeyValueAt(step, QPoint(base.x() + int(dx), base.y()))

    def _finish() -> None:
        widget.move(base)
        widget.setProperty("_xytd_shake_origin", None)

    anim.finished.connect(_finish)
    widget.setProperty("_xytd_shake_anim", anim)
    anim.start()


class CollapsibleReveal(QWidget):
    """通用双层原生裁剪平滑收展容器：展开全程真控件零文字挤压，收起瞬隐内层防误点并柔和缩高。"""

    _running_reveals: "weakref.WeakSet[CollapsibleReveal]" = weakref.WeakSet()

    def __init__(self, child: QWidget, parent: Optional[QWidget] = None, *, enter_ms: int = MOTION.normal, exit_ms: int = MOTION.fast, on_progress: Optional[Callable[[float], None]] = None) -> None:
        super().__init__(parent)
        self.setAutoFillBackground(False)
        self._child = child
        self._child.setParent(self)
        self._enter_ms, self._exit_ms, self._on_progress = int(enter_ms), int(exit_ms), on_progress
        self._revealed, self._progress, self._full_h = False, 0.0, 0
        self._exit_snapshot: Optional[QPixmap] = None
        self._anim = QVariantAnimation(self)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_step)
        self._anim.finished.connect(self._on_finished)
        self._child.setVisible(False); self._child.installEventFilter(self)
        self.setMaximumHeight(0); self.setVisible(False)

    @property
    def child_widget(self) -> QWidget:
        return self._child

    @property
    def is_animating(self) -> bool:
        return self._anim.state() == QVariantAnimation.Running

    @classmethod
    def running_in(cls, ancestor: QWidget) -> List["CollapsibleReveal"]:
        """返回指定祖先控件下正在执行收展动画的实例（空集合时 O(1) 返回，避免全树遍历）。"""
        if not cls._running_reveals:
            return []
        found: List[CollapsibleReveal] = []
        for reveal in list(cls._running_reveals):
            try:
                if reveal._anim.state() != QVariantAnimation.Running:
                    cls._running_reveals.discard(reveal)
                    continue
                if reveal is ancestor or ancestor.isAncestorOf(reveal):
                    found.append(reveal)
            except RuntimeError:
                cls._running_reveals.discard(reveal)
        return found

    def is_revealed(self) -> bool:
        return self._revealed

    def _resolve_width(self) -> int:
        if self.width() > 20:
            return self.width()
        parent = self.parentWidget()
        if parent is not None and parent.width() > 20:
            return max(20, parent.width() - 24)
        return max(120, self._child.sizeHint().width())

    def _calc_child_height(self, width: int) -> int:
        if self._child.layout() is not None:
            self._child.layout().activate()
        if self._child.hasHeightForWidth():
            h = self._child.heightForWidth(width)
            if h > 0:
                return int(h)
        hint = self._child.sizeHint().height()
        min_h = self._child.minimumSizeHint().height()
        return max(0, int(max(hint, min_h)))

    def _lock_child(self, full_h: int) -> None:
        w = self._resolve_width()
        if self._child.width() != w or self._child.height() != full_h or self._child.pos() != QPoint(0, 0):
            self._child.setGeometry(0, 0, w, full_h)

    def sync_height(self) -> None:
        """展开态文本变更后同步适配最新高度。"""
        if not self._revealed:
            return
        if not self._child.isVisible():
            self._child.setVisible(True)
        w = self._resolve_width()
        full_h = self._calc_child_height(w)
        if full_h <= 0:
            return
        self._full_h = full_h
        self._lock_child(full_h)
        if self._anim.state() != QVariantAnimation.Running:
            self.setMinimumHeight(0); self.setMaximumHeight(16777215)
            self.setFixedHeight(full_h); self.updateGeometry()

    def _finish_static(self, revealed: bool, full_h: int) -> None:
        CollapsibleReveal._running_reveals.discard(self)
        self._exit_snapshot = None
        self._progress = 1.0 if revealed else 0.0
        if revealed:
            self._full_h = full_h
            if full_h > 0:
                self._lock_child(full_h)
            self.setMinimumHeight(0); self.setMaximumHeight(16777215)
            self.setFixedHeight(max(0, full_h)); self.setVisible(True); self.updateGeometry()
        else:
            self._child.setVisible(False); self.setFixedHeight(0); self.setVisible(False)
        if self._on_progress is not None:
            self._on_progress(self._progress)

    def _start_anim(self, start_p: float, end_p: float, dur: int) -> None:
        self._anim.setDuration(dur); self._anim.setStartValue(start_p); self._anim.setEndValue(end_p)
        self._on_step(start_p)
        CollapsibleReveal._running_reveals.add(self)
        self._anim.start()

    def set_revealed(self, revealed: bool, *, animate: bool = True) -> None:
        revealed = bool(revealed)
        parent = self.parentWidget()
        can_animate = animate and parent is not None and parent.isVisible() and not is_reduced_motion_enabled()
        self._anim.stop()
        CollapsibleReveal._running_reveals.discard(self)
        if revealed:
            self._revealed, self._exit_snapshot = True, None
            w = self._resolve_width()
            self._child.setVisible(True)
            full_h = self._calc_child_height(w)
            self._full_h = full_h
            if full_h <= 0:
                self._finish_static(True, 0)
                return
            self._lock_child(full_h)
            self.setVisible(True)
            dur = motion_duration(self._enter_ms, ratio=1.0 - self._progress, min_ms=70) if can_animate else 0
            if dur <= 0:
                self._finish_static(True, full_h)
                return
            self._start_anim(self._progress, 1.0, dur)
            return
        # 收起分支：先判断能否做柔滑收拢，始终立刻隐藏内层 child 保证零误点与同步状态一致
        was_visible = self.isVisible() and self.height() > 1 and self._child.isVisible()
        self._revealed = False
        dur = motion_duration(self._exit_ms, ratio=max(0.25, self._progress), min_ms=60) if (can_animate and was_visible) else 0
        if dur <= 0:
            self._finish_static(False, 0)
            return
        full_h = max(self._full_h, self._child.height(), self.height())
        self._full_h = full_h
        self._lock_child(full_h)
        self._exit_snapshot = self._child.grab()
        self._child.setVisible(False)
        self._progress = min(1.0, max(0.05, float(self.height()) / float(max(1, full_h))))
        self._start_anim(self._progress, 0.0, dur)

    def _on_step(self, value: object) -> None:
        t = max(0.0, min(1.0, float(value)))
        self._progress = t
        self.setFixedHeight(max(0, int(round(self._full_h * t))))
        if self._on_progress is not None:
            self._on_progress(t)
        self.update()

    def _on_finished(self) -> None:
        CollapsibleReveal._running_reveals.discard(self)
        if self._revealed:
            self._finish_static(True, max(self._full_h, self._calc_child_height(self._resolve_width())))
        else:
            self._finish_static(False, 0)
        self.update()

    def paintEvent(self, _event) -> None:
        if self._exit_snapshot is not None and not self._exit_snapshot.isNull():
            painter = QPainter(self)
            painter.setOpacity(max(0.0, min(1.0, self._progress)))
            painter.drawPixmap(0, 0, self._exit_snapshot)
            painter.end()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._child and self._revealed and event.type() == QEvent.LayoutRequest:
            min_h, max_h = self._child.minimumHeight(), self._child.maximumHeight()
            if min_h > 0 and min_h == max_h and (self._anim.state() == QVariantAnimation.Running or self.height() != min_h):
                self._anim.stop()
                CollapsibleReveal._running_reveals.discard(self)
                self._finish_static(True, min_h)
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._revealed and self.width() > 0:
            full_h = self._calc_child_height(self.width())
            if full_h > 0:
                self._full_h = full_h
                self._lock_child(full_h)
                if self._anim.state() != QVariantAnimation.Running:
                    self.setFixedHeight(full_h)
