"""窗口焦点、滚动、滚轮保护和提示动效。"""

from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, QPropertyAnimation, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtWidgets import (
    QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QPushButton, QWidget,
)


def repolish(widget: QWidget, **props: object) -> None:
    """更新动态属性并刷新 Qt QSS 样式。"""
    for key, value in props.items():
        if widget.property(key) != value:
            widget.setProperty(key, value)
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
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
