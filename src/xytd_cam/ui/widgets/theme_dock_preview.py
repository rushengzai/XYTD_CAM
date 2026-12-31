"""用换肤草稿绘制只读工作台样例，不启动工具、连接 Genesis 或访问用户偏好。"""

from __future__ import annotations

from PyQt5.QtCore import QRect, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget

from xytd_cam.modules.dock import GROUP_ORDER, TOOLS

from .dock_layout import GROUP_ICONS, GROUP_LABELS, ORIGIN_SINGLES
from ..theme.tokens import (
    APP_VERSION, BRAND_SHORT, DOCK_EXPANDED_WIDTH, FONTS, RADII, SPACING, THEME_DARK, ThemeSpec, build_colors_for_spec,
)
from ..theme.vector_icons import render_vector_pixmap
from ..theme.window_presentation import load_logo_pixmap


_ORIGIN = GROUP_ORDER[0]
_ORIGIN_NAMES = {tool.tool_id: tool.name for tool in TOOLS if tool.group == _ORIGIN}
_TILES = tuple(name for key, name in _ORIGIN_NAMES.items() if key != "prepare_origin" and key not in ORIGIN_SINGLES)
_RAIL_WIDTH = 54
_CAPTION_HEIGHT = 28
_LOGO_SIZE = 22


def _text(
    painter: QPainter, rect: QRect, label: str, color: str, size: int = FONTS.body_size,
    *, bold: bool = False, mono: bool = False, align: int = Qt.AlignHCenter, icon: str = "",
) -> None:
    font = QFont(FONTS.mono if mono else FONTS.ui)
    font.setPixelSize(size)
    font.setBold(bold)
    painter.setFont(font)
    if icon:
        offset = (rect.width() - painter.fontMetrics().horizontalAdvance(label) - SPACING.xs - SPACING.lg) // 2
        _icon(painter, icon, rect.left() + offset, rect, color)
        rect = rect.adjusted(SPACING.lg + SPACING.xs, 0, 0, 0)
    painter.setPen(QColor(color))
    painter.drawText(rect, align | Qt.AlignVCenter | Qt.TextSingleLine, label)


def _icon(painter: QPainter, name: str, x: int, row: QRect, color: str) -> None:
    pixmap = render_vector_pixmap(name, SPACING.lg, color, stroke_width=1.5, dpr=painter.device().devicePixelRatioF())
    painter.drawPixmap(x, row.top() + (row.height() - SPACING.lg) // 2, pixmap)


def _fill(painter: QPainter, rect: QRect, background: str) -> None:
    painter.setBrush(QColor(background))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(rect, RADII.control, RADII.control)


class ThemeDockPreview(QWidget):
    """原稿阶段示意图。只使用工作台的静态目录与图标，不创建可交互的工作台控件。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._spec = ThemeSpec()
        self._colors = build_colors_for_spec(self._spec)
        self._logo = load_logo_pixmap(_LOGO_SIZE)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAccessibleName("工作台预览")
        self.setAccessibleDescription("原稿处理配色示例，显示的料号与连接状态为模拟数据。")

    @property
    def spec(self) -> ThemeSpec:
        return self._spec

    def set_spec(self, spec: ThemeSpec) -> None:
        if spec != self._spec:
            self._colors = build_colors_for_spec(spec)
            self._spec = spec
            self.update()

    def sizeHint(self) -> QSize:
        return QSize(DOCK_EXPANDED_WIDTH, 540)

    def minimumSizeHint(self) -> QSize:
        return QSize(320, 420)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.TextAntialiasing)
            self._paint_frame(painter)
            padding = SPACING.sm if self.height() < 480 else SPACING.md
            content = self.rect().adjusted(padding, _CAPTION_HEIGHT + SPACING.sm + padding, -padding, -padding)
            top = self._paint_header(painter, content)
            bottom = self._paint_footer(painter, content)
            rail = QRect(content.left(), top, _RAIL_WIDTH, bottom - top)
            self._paint_rail(painter, rail)
            tools = QRect(rail.right() + 1 + SPACING.sm, top, content.width() - _RAIL_WIDTH - SPACING.sm, rail.height())
            self._paint_tools(painter, tools)
        finally:
            painter.end()

    def _paint_frame(self, painter: QPainter) -> None:
        c = self._colors
        painter.fillRect(self.rect(), QColor(c.bg_canvas))
        caption = QRect(SPACING.xs, 0, self.width() - 2 * SPACING.xs, _CAPTION_HEIGHT)
        painter.setPen(QPen(QColor(c.text_primary), 1.5, Qt.SolidLine, Qt.RoundCap))
        x, y = caption.left(), caption.center().y()
        painter.drawRoundedRect(QRectF(x, y - 6, 15, 10), 2, 2)
        painter.drawLine(x + 7, y + 4, x + 7, y + 7)
        painter.drawLine(x + 3, y + 7, x + 11, y + 7)
        title = caption.adjusted(SPACING.lg + SPACING.sm, 0, 0, 0)
        _text(painter, title, "工作台预览", c.text_primary, FONTS.section_size, bold=True, align=Qt.AlignLeft)
        _text(painter, caption, _ORIGIN, c.text_muted, FONTS.small_size, align=Qt.AlignRight)

        top = _CAPTION_HEIGHT + SPACING.sm
        bounds = QRectF(self.rect()).adjusted(0.5, top + 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(bounds, RADII.card, RADII.card)
        gradient = QLinearGradient(0, top, 0, top + bounds.height() * 0.16)
        gradient.setColorAt(0, QColor(c.bg_header_tint))
        gradient.setColorAt(1, QColor(c.bg_surface))
        painter.fillPath(path, gradient)
        painter.strokePath(path, QPen(QColor(c.card_border), 1))
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(0, top, self.width(), 2, QColor(c.brand_primary))
        painter.restore()

    def _paint_header(self, painter: QPainter, content: QRect) -> int:
        c = self._colors
        row = QRect(content.x(), content.y(), content.width(), _LOGO_SIZE)
        brand = QRect(row)
        if self._logo is not None:
            painter.drawPixmap(row.topLeft(), self._logo)
            brand.setLeft(row.left() + round(self._logo.width() / self._logo.devicePixelRatioF()) + SPACING.sm)
        _text(painter, brand, BRAND_SHORT, c.text_primary, FONTS.brand_size, bold=True, align=Qt.AlignLeft)
        mode_icon = "sun" if self.spec.mode == THEME_DARK else "moon"
        for index, name in enumerate(("close", "floating_ball", mode_icon, "palette")):
            x = row.right() + 1 - SPACING.lg - index * (SPACING.lg + SPACING.sm)
            _icon(painter, name, x, row, c.brand_fg if name == "palette" else c.text_primary)
        gap = SPACING.xs if self.height() < 480 else SPACING.sm
        strip = QRect(row.left(), row.bottom() + 1 + gap + SPACING.xs, row.width(), 32)
        _fill(painter, strip, c.bg_subtle)
        _text(painter, strip.adjusted(SPACING.sm, 0, 0, 0), "自动", c.text_secondary, FONTS.small_size, align=Qt.AlignLeft)
        _text(painter, strip, "DEMO-01 · orig", c.text_secondary, mono=True, bold=True)
        _icon(painter, "chevron_down", strip.right() + 1 - SPACING.sm - SPACING.lg, strip, c.text_secondary)
        strip.translate(0, strip.height() + gap)
        _fill(painter, strip, c.bg_canvas)
        _text(painter, strip, "右键任意工具可固定到此处", c.text_muted, FONTS.small_size, icon="pin")
        return strip.bottom() + 1 + 2 * gap

    def _paint_rail(self, painter: QPainter, rail: QRect) -> None:
        c = self._colors
        count = len(GROUP_ORDER) - 1
        export_height = min(44, rail.height() // (count + 1))
        stride = (rail.height() - export_height) / count
        for index, group in enumerate(GROUP_ORDER):
            top = rail.top() + round(stride * index)
            height = round(stride * (index + 1)) - round(stride * index) - SPACING.xs
            row = QRect(rail.left(), top, rail.width(), export_height if index == count else height)
            color = c.brand_fg if index == 0 else c.text_secondary
            if index == 0:
                _fill(painter, row, c.bg_selected)
                painter.fillRect(row.left(), top + SPACING.xs, 3, height - 2 * SPACING.xs, QColor(c.brand_primary))
            elif index == count:
                painter.fillRect(row.left(), top, row.width(), 1, QColor(c.border))
            _icon(painter, GROUP_ICONS[group], row.left() + (row.width() - SPACING.lg) // 2,
                  row.translated(0, -SPACING.sm), color)
            _text(painter, row.translated(0, SPACING.sm), GROUP_LABELS[group], color, FONTS.small_size, bold=index == 0)

    def _paint_tools(self, painter: QPainter, area: QRect) -> None:
        c = self._colors
        row = QRect(area.left(), area.top(), area.width(), 40)
        _fill(painter, row, c.bg_selected)
        _text(painter, row, _ORIGIN_NAMES["prepare_origin"], c.brand_fg, bold=True, icon="bolt")
        y = row.bottom() + 1 + SPACING.sm
        step_width = (area.width() + SPACING.xs) / len(ORIGIN_SINGLES)
        for index, key in enumerate(ORIGIN_SINGLES):
            start = round(index * step_width)
            width = round((index + 1) * step_width) - start - SPACING.xs
            step = QRect(area.x() + start, y, width, 26)
            _fill(painter, step, c.bg_subtle)
            _text(painter, step, _ORIGIN_NAMES[key], c.text_secondary, FONTS.small_size)
        y += 26 + SPACING.sm
        width = (area.width() - SPACING.sm) // 2
        for index, name in enumerate(_TILES):
            r, column = divmod(index, 2)
            tile = QRect(area.x() + column * (width + SPACING.sm), y + r * (row.height() + SPACING.sm),
                         width, row.height())
            _fill(painter, tile, c.bg_canvas)
            _text(painter, tile, name, c.text_primary)

    def _paint_footer(self, painter: QPainter, content: QRect) -> int:
        c = self._colors
        row = QRect(content.left(), content.bottom() + 1 - 18, content.width(), 18)
        top = row.top() - SPACING.sm
        painter.fillRect(row.left(), top, row.width(), 1, QColor(c.border))
        painter.setBrush(QColor(c.status_success_fg))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QRect(row.left(), row.center().y() - 3, 7, 7))
        _text(painter, row.adjusted(SPACING.lg, 0, 0, 0), "在线   已开 0", c.text_secondary,
              FONTS.small_size, align=Qt.AlignLeft)
        _text(painter, row, APP_VERSION, c.text_secondary, FONTS.small_size, mono=True, align=Qt.AlignRight)
        right = row.right() + 1 - painter.fontMetrics().horizontalAdvance(APP_VERSION)
        for name in ("refresh", "settings", "pulse"):
            right -= SPACING.sm + SPACING.lg
            _icon(painter, name, right, row, c.text_secondary)
        row.setRight(right - SPACING.sm)
        _text(painter, row, "Ctrl+K", c.text_secondary, mono=True, bold=True, align=Qt.AlignRight)
        return top - SPACING.md
