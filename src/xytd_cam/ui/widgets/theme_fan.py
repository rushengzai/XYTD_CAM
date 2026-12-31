"""换肤窗口的七叶纸样色卡。纸面、转轴及色样独立于当前画布主题。"""

from __future__ import annotations

from PyQt5.QtCore import QPoint, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import (
    QColor, QConicalGradient, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient, QTransform,
)
from PyQt5.QtWidgets import QSizePolicy, QWidget

from ..theme.theme_palette import PRESET_GRAPHITE
from ..theme.tokens import (
    COLORS, DEFAULT_ACCENT, LIGHT_COLORS, MOTION, PRESET_AMETHYST, PRESET_COPPER, PRESET_PINE,
    PRESET_TITANIUM, RADII, SPACING, THEME_PRESETS,
)
from ..theme.window_effects import _ScalarTrack, lerp_color

_PRESETS = {item.key: (item.label, item.accent) for item in THEME_PRESETS}
FAN_COLORS = (
    ("玫瑰红", "#BE185D"),  # token-exempt: 沿用原换肤窗口快捷色
    _PRESETS[PRESET_COPPER],
    _PRESETS[PRESET_PINE],
    ("深海青", "#0F766E"),  # token-exempt: 沿用原换肤窗口快捷色
    _PRESETS[PRESET_TITANIUM],
    _PRESETS[PRESET_AMETHYST],
    _PRESETS[PRESET_GRAPHITE],
)
_ACCENTS = tuple(accent for _, accent in FAN_COLORS)
_PAPER = LIGHT_COLORS.bg_surface
_MIDDLE = len(FAN_COLORS) // 2
_PIVOT, _EMPTY = -2, -1

# 所有几何均使用同一张 448 × 248 设计图，以转轴为原点，绘制与命中共用变换。
_WIDTH, _HEIGHT = 448, 248
_HALF, _HEEL, _LENGTH, _ANGLE = 39.4, 27.3, 185.0, 21.0
_PIN_RADIUS = 14.5


def _tint(color: str, alpha: int) -> QColor:
    value = QColor(color)
    value.setAlpha(alpha)
    return value


def _draw_paper(painter: QPainter, rect: QRectF, accent: str, lift: float, highlight: float) -> None:
    """白边纸卡与四段色阶，沿左侧纸边叠加一层很浅的高光。"""
    painter.setPen(Qt.NoPen)
    for spread, opacity in ((6, 5), (4, 8), (2, 12), (1, 18)):
        painter.setBrush(_tint(LIGHT_COLORS.text_primary, round(opacity * (1 + .5 * lift))))
        shadow = rect.adjusted(-spread, -spread, spread, spread).translated(0, spread * .5)
        painter.drawRoundedRect(shadow, RADII.card + spread, RADII.card + spread)
    painter.setBrush(QColor(_PAPER))
    painter.drawRoundedRect(rect, RADII.card, RADII.card)
    margin = SPACING.xs
    ink = rect.adjusted(margin, margin, -margin, -margin)
    ink.setHeight(ink.height() * .77)
    fill = QLinearGradient(ink.topLeft(), ink.bottomLeft())
    for start, end, white in ((0, .61, 0), (.61, .74, .24), (.74, .87, .46), (.87, 1, .70)):
        color = lerp_color(accent, _PAPER, white).lighter(round(100 + 10 * highlight))
        fill.setColorAt(start, color)
        fill.setColorAt(end - .001, color)
    painter.setBrush(fill)
    painter.drawRoundedRect(ink, RADII.control, RADII.control)
    sheen = QLinearGradient(ink.topLeft(), ink.topRight() + QPointF(0, SPACING.lg))
    sheen.setColorAt(0, _tint(_PAPER, 34))
    sheen.setColorAt(.42, _tint(_PAPER, 0))
    sheen.setColorAt(1, _tint(LIGHT_COLORS.text_primary, 9))
    painter.setBrush(sheen)
    painter.drawRoundedRect(ink, RADII.control, RADII.control)


def _draw_tick(painter: QPainter, accent: str, lift: float) -> None:
    painter.setOpacity(lift)
    scale = .55 + .45 * lift
    painter.scale(scale, scale)
    painter.setBrush(_tint(LIGHT_COLORS.text_primary, 36))
    painter.drawEllipse(QPointF(0, 1), 15, 15)
    painter.setBrush(QColor(_PAPER))
    painter.drawEllipse(QPointF(), 14, 14)
    painter.setPen(QPen(QColor(accent), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    check = QPainterPath(QPointF(-5.5, 0))
    check.lineTo(-2, 3.5)
    check.lineTo(5.5, -4)
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(check)


def _draw_pivot(painter: QPainter, highlight: float) -> None:
    """金属圆铆钉使用固定纸面中性色，明暗主题下都保持实体质感。"""
    radius = _PIN_RADIUS
    painter.setPen(Qt.NoPen)
    painter.setBrush(_tint(LIGHT_COLORS.text_primary, 55))
    painter.drawEllipse(QPointF(0, 1), radius + .5, radius + .5)
    rim = QConicalGradient(QPointF(), 90)
    for pos, mix in ((0, .60), (.11, .66), (.26, .98), (.47, .51), (.61, .9), (.73, .69), (.85, 1), (1, .60)):
        rim.setColorAt(pos, lerp_color(LIGHT_COLORS.text_muted, _PAPER, min(1.0, mix + .10 * highlight)))
    painter.setBrush(rim)
    painter.drawEllipse(QPointF(), radius, radius)
    screw = QLinearGradient(-5, -5, 5, 5)
    for pos, mix in ((0, .29), (.43, .71), (.44, .12), (.55, .12), (.56, .76), (1, .60)):
        screw.setColorAt(pos, lerp_color(LIGHT_COLORS.text_secondary, _PAPER, mix))
    painter.setPen(QPen(_tint(_PAPER, 160), 1))
    painter.setBrush(screw)
    painter.drawEllipse(QPointF(), radius * .42, radius * .42)


class ThemeFan(QWidget):
    """单选折扇。扇叶抬升和扇面收展分别从当前帧续播，不改动布局。"""

    color_selected = pyqtSignal(str)
    _spread_track = _ScalarTrack("spread", "_spread", MOTION.panel)
    _lift_track = _ScalarTrack("lift", "_progress", MOTION.normal)
    _hover_track = _ScalarTrack("hover", "_brightness", MOTION.micro)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._expanded = True
        self._first_show = True
        self._tab_focus = False
        self._spread = self._progress = 1.0
        self._brightness = 0.0
        self._accent = DEFAULT_ACCENT
        self._selected = _ACCENTS.index(DEFAULT_ACCENT)
        self._previous = (0.0,) * len(FAN_COLORS)
        self._hover = self._pressed = _EMPTY
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName("工程主色折扇")
        self._describe()

    def sizeHint(self) -> QSize:
        return QSize(_WIDTH, _HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return QSize(260, 144)

    def _describe(self) -> None:
        name = FAN_COLORS[self._selected][0] if self._selected >= 0 else "自定义"
        action = "收起" if self._expanded else "展开"
        self.setAccessibleDescription(f"当前为{name}，左右键切换颜色，空格键{action}色卡")

    def _lift(self, index: int) -> float:
        return self._previous[index] * (1 - self._progress) + float(index == self._selected) * self._progress

    def set_accent(self, hex_color: str) -> None:
        accent = hex_color.upper()
        if accent == self._accent:
            return
        self._accent = accent
        self._previous = tuple(self._lift(i) for i in range(len(FAN_COLORS)))
        self._selected = _ACCENTS.index(accent) if accent in _ACCENTS else _EMPTY
        if not self._expanded:
            self.set_expanded(True)
        self._describe()
        self._progress = 0.0
        self._lift_track.play(self, 1.0)
        self.update()

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        self._expanded = expanded
        self._describe()
        self._spread_track.play(self, float(expanded), animate=animate)
        self._set_hover(_EMPTY)

    def is_expanded(self) -> bool:
        return self._expanded

    def finish_motion(self) -> None:
        self._spread_track.play(self, float(self._expanded), animate=False)
        self._lift_track.play(self, 1.0, animate=False)
        self._hover_track.play(self, 1.0, animate=False)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._first_show and self._expanded:
            self._spread = 0.0
            self._spread_track.play(self, 1.0)
        self._first_show = False

    def hideEvent(self, event) -> None:
        self._pressed = _EMPTY
        self._set_hover(_EMPTY)
        self.finish_motion()
        super().hideEvent(event)

    def _base(self) -> QTransform:
        # 扇叶转到 60° 左右时纸角最靠近底边，额外给阴影留出少量空间。
        scale = min(self.width() / _WIDTH, max(0, self.height() - SPACING.xs * 2) / _HEIGHT)
        return QTransform().translate(self.width() / 2, self.height() / 2 + 78 * scale).scale(scale, scale)

    def _angle(self, index: int) -> float:
        return (index - _MIDDLE) * _ANGLE * self._spread

    def _order(self) -> list[int]:
        top = self._selected if self._selected >= 0 else _MIDDLE
        return sorted(range(len(FAN_COLORS)), key=lambda i: -abs(top - i))

    def _sheet(self, index: int) -> QRectF:
        length = _LENGTH + SPACING.md * self._lift(index)
        return QRectF(-_HALF, -length, _HALF * 2, length + _HEEL)

    def pivot_center(self) -> QPoint:
        return self._base().map(QPointF()).toPoint()

    def swatch_center(self, index: int) -> QPoint:
        """取色块靠外侧的中心，避开相邻色卡遮挡区域。"""
        return self._base().rotate(self._angle(index)).map(QPointF(0, -_LENGTH * .8)).toPoint()

    def _hit(self, point: QPoint) -> int:
        transform, ok = self._base().inverted()
        if not ok:
            return _EMPTY
        local = transform.map(QPointF(point))
        hit_radius = max(_PIN_RADIUS + SPACING.xs, _PIN_RADIUS * transform.m11())
        if QPointF.dotProduct(local, local) <= hit_radius ** 2:
            return _PIVOT
        for i in reversed(self._order()):
            pos = QTransform().rotate(-self._angle(i)).map(local)
            shape = QPainterPath()
            shape.addRoundedRect(self._sheet(i), RADII.card, RADII.card)
            if shape.contains(pos):
                return i if self._expanded else _PIVOT
        return _EMPTY

    def color_at(self, point: QPoint) -> str:
        index = self._hit(point)
        return _ACCENTS[index] if index >= 0 else ""

    def _set_hover(self, index: int) -> None:
        if self._hover == index:
            return
        self._hover = index
        if index == _EMPTY:
            self.unsetCursor()
            self.setToolTip("")
        else:
            self.setCursor(Qt.PointingHandCursor)
            action = "收起色卡" if self._expanded else "展开色卡"
            self.setToolTip(action if index == _PIVOT else "  ".join(FAN_COLORS[index]))
            self._brightness = 0.0
            self._hover_track.play(self, 1.0)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        self._set_hover(self._hit(event.pos()))

    def leaveEvent(self, event) -> None:
        self._set_hover(_EMPTY)
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:
        self._tab_focus = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        self._tab_focus = False
        super().focusOutEvent(event)
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        self._tab_focus = False
        self._pressed = self._hit(event.pos())
        self.update()

    def _choose(self, index: int) -> None:
        color = _ACCENTS[index]
        if not self._expanded:
            self.set_expanded(True)
        self.set_accent(color)
        self.color_selected.emit(color)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        index, self._pressed = self._pressed, _EMPTY
        self.update()
        if index == _EMPTY or index != self._hit(event.pos()):
            return
        if index == _PIVOT:
            self.set_expanded(not self._expanded)
            self._set_hover(self._hit(event.pos()))
        else:
            self._choose(index)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            return super().keyPressEvent(event)
        if key == Qt.Key_Space:
            if not event.isAutoRepeat():
                self.set_expanded(not self._expanded)
        elif key in (Qt.Key_Left, Qt.Key_Right):
            step = 1 if key == Qt.Key_Right else -1
            start = self._selected if self._selected >= 0 else (-1 if step > 0 else 0)
            self._choose((start + step) % len(FAN_COLORS))
        elif key in (Qt.Key_Home, Qt.Key_End):
            self._choose(0 if key == Qt.Key_Home else len(FAN_COLORS) - 1)
        else:
            super().keyPressEvent(event)

    def _highlight(self, index: int) -> float:
        if index == self._pressed:
            return -.7
        return self._brightness if index == self._hover else 0.0

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setTransform(self._base())
        painter.save()
        painter.translate(0, 24)
        painter.scale(1, .14)
        shade = QRadialGradient(QPointF(), 135)
        shade.setColorAt(0, _tint(LIGHT_COLORS.text_primary, 42))
        shade.setColorAt(1, _tint(LIGHT_COLORS.text_primary, 0))
        painter.setBrush(shade)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(), 135, 135)
        painter.restore()
        for i in self._order():
            painter.save()
            angle, lift, sheet = self._angle(i), self._lift(i), self._sheet(i)
            painter.rotate(angle)
            _draw_paper(painter, sheet, _ACCENTS[i], lift, self._highlight(i))
            if lift > 0:
                painter.translate(0, sheet.top() + 33)
                painter.rotate(-angle)
                _draw_tick(painter, _ACCENTS[i], lift)
            painter.restore()
        _draw_pivot(painter, self._highlight(_PIVOT))
        if self._tab_focus:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(COLORS.brand_fg), 2, Qt.DotLine))
            painter.drawEllipse(QPointF(), _PIN_RADIUS + SPACING.xs, _PIN_RADIUS + SPACING.xs)
