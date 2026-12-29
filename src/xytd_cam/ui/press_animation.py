"""滑块开关和钻孔复选框共用的按压反馈。"""

from PyQt5.QtCore import QEasingCurve, QVariantAnimation

from .tokens import MOTION
from .window_effects import motion_duration


class PressAnimationMixin:
    def _init_press_animation(self) -> None:
        self._press_t = 0.0
        self._press_anim = QVariantAnimation(self)
        self._press_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._press_anim.valueChanged.connect(self._on_press_value)

    def _on_press_value(self, value: object) -> None:
        self._press_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _animate_press(self, pressed: bool) -> None:
        target = 1.0 if (pressed and self.isEnabled()) else 0.0
        self._press_anim.stop()
        dist = abs(target - self._press_t)
        dur = motion_duration(MOTION.micro, ratio=0.8 * dist, min_ms=50) if (self.isVisible() and dist > 0.001) else 0
        if dur > 0:
            self._press_anim.setDuration(dur)
            self._press_anim.setStartValue(self._press_t)
            self._press_anim.setEndValue(target)
            self._press_anim.start()
        else:
            self._on_press_value(target)
