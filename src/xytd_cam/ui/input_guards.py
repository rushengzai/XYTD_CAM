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
