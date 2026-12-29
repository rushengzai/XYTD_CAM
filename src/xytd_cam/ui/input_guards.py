"""键盘焦点提示和未聚焦控件的滚轮保护。"""

from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import QEvent, QObject, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtWidgets import QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QPushButton, QWidget


def repolish(widget: QWidget, **props: object) -> None:
    """更新动态属性并刷新 Qt QSS 样式。"""
    for key, value in props.items():
        if widget.property(key) != value:
            widget.setProperty(key, value)
    style = widget.style()
    if style is not None:
        style.unpolish(widget); style.polish(widget)
    widget.update()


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


class _ButtonFocusFilter(_AppInputGuardFilter):
    """兼容单独安装的键盘焦点框过滤器。"""

    _events = _FOCUS_EVENTS


class _UnfocusedWheelGuard(_AppInputGuardFilter):
    """兼容单独安装的未聚焦滚轮保护过滤器。"""

    _events = _WHEEL_EVENTS


def install_unfocused_wheel_guard(app: QApplication) -> _AppInputGuardFilter:
    """在应用级安装统一输入过滤器（幂等）。"""
    existing = app.property("_xytd_wheel_guard")
    if type(existing) is _AppInputGuardFilter:
        return existing
    guard = _AppInputGuardFilter(app)
    app.installEventFilter(guard)
    app.setProperty("_xytd_wheel_guard", guard)
    return guard
