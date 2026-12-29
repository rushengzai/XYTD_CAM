"""封边层对行。仅在刷新上下文时重新创建，选择与角度由行内控件维护。"""

from __future__ import annotations

from PyQt5.QtCore import QEasingCurve, Qt, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QPainter
from PyQt5.QtWidgets import (
    QAbstractButton, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .choice_controls import SegmentedControl, ToggleOptionRow
from xytd_cam.contracts import FengbianLayerStatus
from .layer_controls import paint_animated_checkbox
from .tokens import COLORS, MOTION, SPACING
from .window_effects import motion_duration


_STYLES = (("不填铜", "none"), ("实心铜", "solid"), ("网格铜", "mesh"), ("排气槽", "vent"))
_ANGLES = (("45°", "45"), ("135°", "135"))


class FengbianToolbar(QWidget):
    manual_changed = pyqtSignal(bool)
    batch = pyqtSignal(str)

    def __init__(self, mode: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.selected_only: ToggleOptionRow | None = None
        self.buttons: dict[str, QPushButton] = {}
        stack = QVBoxLayout(self)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(SPACING.sm)
        row = QHBoxLayout()
        row.setSpacing(SPACING.sm)
        if mode == "vent_pnl":
            self.selected_only = ToggleOptionRow(
                "仅所选层填铜", "手工勾选目标层，未勾选层完全跳过",
                checked=True, on_change=self._on_manual, parent=self,
            )
            stack.addWidget(self.selected_only)
            self._add_button(row, "全选", "all")
            self._add_button(row, "全不选", "clear")
            row.addStretch(1)
        for label, key in (_ANGLES if mode == "vent_pnl" else _STYLES):
            self._add_button(row, f"全部 {label}" if mode == "vent_pnl" else f"全部{label}", key)
        if mode == "complex":
            row.addStretch(1)
        stack.addLayout(row)

    def _add_button(self, row: QHBoxLayout, label: str, key: str) -> None:
        button = QPushButton(label, self)
        button.setProperty("variant", "pill")
        button.setAutoDefault(False)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda: self.batch.emit(key))
        self.buttons[key] = button
        row.addWidget(button)

    def reset_manual(self) -> None:
        self.selected_only.set_checked(True)
        self._on_manual(True)

    def _on_manual(self, enabled: bool) -> None:
        for key in ("all", "clear"):
            self.buttons[key].setEnabled(enabled)
        self.manual_changed.emit(enabled)


class FengbianLayerCheckBox(QAbstractButton):
    """保留原生 Tab、空格与点击语义，共享选层组件的勾选绘制。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(28, 28)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self._progress = 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setEasingCurve(QEasingCurve.OutCubic)
        self._animation.valueChanged.connect(self._step)
        self.toggled.connect(self._animate)

    def _step(self, value: float) -> None:
        self._progress = value
        self.update()

    def _animate(self, checked: bool) -> None:
        self._animation.stop()
        end = float(checked)
        distance = abs(end - self._progress)
        duration = motion_duration(MOTION.normal, ratio=distance) if self.isVisible() and distance else 0
        if not duration:
            self._step(end)
            return
        self._animation.setDuration(duration)
        self._animation.setStartValue(self._progress)
        self._animation.setEndValue(end)
        self._animation.start()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        paint_animated_checkbox(
            painter, self.width() / 2, self.height() / 2,
            progress=self._progress, pop_t=self._progress if self.isChecked() else 0.0,
            press_t=float(self.isDown()), hovered=self.underMouse() or self.hasFocus(),
            enabled=self.isEnabled(),
        )
        painter.end()


class FengbianLayerRow(QFrame):
    changed = pyqtSignal()

    def __init__(self, pair: FengbianLayerStatus, mode: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.pair = pair
        self.checkbox: FengbianLayerCheckBox | None = None
        self.angle_control: SegmentedControl | None = None
        self.style_control: SegmentedControl | None = None
        self._manual = True
        self._manual_checked = False
        self.setProperty("ruleBox", True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumHeight(36)
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        row.setSpacing(SPACING.xs)
        ready = pair.source_exists and pair.target_exists
        if ready and mode == "vent_pnl":
            self.checkbox = FengbianLayerCheckBox(self)
            self.checkbox.setAccessibleName(f"选择 {pair.target_layer} 填铜")
            self.checkbox.toggled.connect(self._on_checked)
            row.addWidget(self.checkbox)
        elif mode == "vent_pnl":
            row.addSpacing(28 + SPACING.xs)

        source = QLabel(pair.source_layer, self)
        self.arrow = QLabel("→", self)
        target = QLabel(pair.target_layer, self)
        for label in (source, target):
            label.setProperty("role", "mono")
        row.addWidget(source)
        row.addWidget(self.arrow)
        row.addWidget(target)
        row.addStretch(1)

        if not ready or mode != "complex":
            if ready:
                text, tone = "就绪", "board"
            elif not pair.source_exists and not pair.target_exists:
                text, tone = "跳过（本 JOB 无此层）", "monoNeutral"
            else:
                missing = pair.target_layer if pair.source_exists else pair.source_layer
                text, tone = f"异常 · 缺 {missing}", "danger"
            badge = QLabel(text, self)
            badge.setProperty("badge", tone)
            row.addWidget(badge, 0, Qt.AlignVCenter)

        if ready and mode in ("vent_pnl", "complex"):
            self._add_controls(row, mode)
        self.refresh_theme()

    def _add_controls(self, row: QHBoxLayout, mode: str) -> None:
        from xytd_cam.modules.fengbian import vent_default_angles

        if mode == "complex":
            self.style_control = SegmentedControl(_STYLES, self)
            self.style_control.setFixedWidth(264)
            self.style_control.changed.connect(self._on_style)
            row.addWidget(self.style_control)

        self.angle_control = SegmentedControl(_ANGLES, self)
        self.angle_control.setFixedWidth(128)
        name = self.pair.target_layer
        self.angle_control.setCurrentData(vent_default_angles((name,))[name], animate=False)
        self.angle_control.changed.connect(lambda: self.changed.emit())
        if mode == "complex":
            policy = self.angle_control.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            self.angle_control.setSizePolicy(policy)
            self.angle_control.hide()
        row.addWidget(self.angle_control)

    def _on_style(self, style: str) -> None:
        self.angle_control.setVisible(style == "vent")
        self.changed.emit()

    def _on_checked(self, checked: bool) -> None:
        if self._manual:
            self._manual_checked = checked
        self.changed.emit()

    def manual_checked(self) -> bool:
        return self._manual_checked

    def set_manual(self, enabled: bool) -> None:
        if self.checkbox is not None:
            self._manual = enabled
            self.checkbox.setEnabled(enabled)
            self.checkbox.setChecked(self._manual_checked if enabled else True)

    def refresh_theme(self) -> None:
        self.arrow.setStyleSheet(f"color: {COLORS.brand_fg}; font-weight: 700; background: transparent;")
        if self.checkbox is not None:
            self.checkbox.update()
