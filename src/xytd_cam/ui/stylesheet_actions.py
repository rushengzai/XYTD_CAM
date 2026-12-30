"""工作台按键、滚动区域和提示样式。"""


def _line_check_styles(c, r, f):
    rules = f"""
    QWidget[role="reportViewport"] {{ background: transparent; }}
    QLabel[role="danger"] {{ color: {c.status_danger_fg}; background: transparent; border: none; }}
    QFrame#lineCheckStatCard QLabel[statPart] {{
        color: {c.text_secondary}; background: transparent; border: none;
    }}
    QFrame#lineCheckStatCard QLabel[statPart="title"] {{ font-weight: 600; }}
    QFrame#lineCheckStatCard QLabel[statPart="unit"] {{
        font-family: "{f.mono}", monospace; font-weight: 600; padding-bottom: 3px;
    }}
    QFrame#lineCheckStatCard QLabel[statPart="value"] {{
        font-family: "{f.mono}", monospace; font-size: 24px; font-weight: 700; color: {c.brand_fg};
    }}
    QFrame#lineCheckStatCard QLabel[compactValue="true"] {{ font-size: 20px; }}
    QPushButton[variant="softBrand"] {{
        background-color: {c.bg_selected}; border: 1px solid {c.border_brand};
        border-radius: {r.badge}px; padding: 5px 8px; color: {c.brand_fg}; font-weight: 600;
    }}
    QPushButton[variant="softBrand"]:hover {{ background-color: {c.bg_hover}; border-color: {c.brand_primary}; }}
    QPushButton[variant="softBrand"]:pressed {{ background-color: {c.bg_selected}; border-color: {c.brand_primary}; }}
    QPushButton[variant="softBrand"]:focus {{ border: 2px solid {c.brand_primary}; padding: 4px 7px; }}
    QPushButton[variant="softBrand"]:disabled {{
        background-color: {c.bg_subtle}; border: 1px solid {c.border};
        padding: 5px 8px; color: {c.text_muted}; font-weight: 500;
    }}
    QPushButton[variant="inlineChip"][checkable="true"][active="true"] {{
        background-color: {c.bg_selected}; border: 1px solid {c.brand_primary};
        border-radius: {r.badge}px; padding: 3px 8px; color: {c.brand_fg}; font-weight: 600;
    }}
    """
    for tone, bg, border, fg in (
        ("danger", c.status_danger_bg, c.status_danger_border, c.status_danger_fg),
        ("warn", c.status_warn_bg, c.status_warn_border, c.status_warn_fg),
    ):
        rules += f"""
    QFrame#lineCheckStatCard[statTone="{tone}"] {{
        background-color: {bg}; border: 1px solid {border}; border-radius: {r.control}px;
    }}
    QFrame#lineCheckStatCard[statTone="{tone}"] QLabel[statPart] {{ color: {fg}; }}
    QPushButton[badge="{tone}"][variant="inlineChip"],
    QPushButton[badge="{tone}"][variant="inlineChip"]:focus {{
        background-color: {bg}; border: 1px solid {border}; border-radius: {r.badge}px;
        padding: 2px 8px; color: {fg}; font-weight: 600;
    }}
    QPushButton[badge="{tone}"][variant="inlineChip"]:hover {{ border-color: {fg}; }}
    """
    return rules


def action_styles(c, r, f, icon_px, small_px):
    # Qt 5 不会自动钳制过大的圆角，按小号字加上下各 5px 的紧凑高度取半。
    pill_radius = min(r.pill, (small_px + 10) // 2)
    return f"""    QPushButton {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-radius: {r.control}px;
        padding: 6px 12px;
        color: {c.text_primary};
        font-weight: 600;
        outline: none;
    }}
    QPushButton:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        color: {c.brand_fg};
    }}
    QPushButton[tabFocus="true"]:focus:!pressed {{
        border-color: {c.brand_primary};
    }}
    QPushButton:pressed {{
        background-color: {c.bg_selected};
        border-color: {c.brand_primary};
        padding-top: 7px;
        padding-bottom: 5px;
    }}
    QPushButton:disabled {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        padding: 6px 12px;
        color: {c.text_muted};
    }}
    QPushButton[copied="true"] {{
        background-color: {c.status_success_bg};
        border: 1px solid {c.status_success_border};
        color: {c.status_success_fg};
    }}
    QPushButton[copied="true"]:hover {{
        background-color: {c.status_success_bg};
        border-color: {c.status_success_border};
        color: {c.status_success_fg};
    }}
    QPushButton[variant="pill"][copied="true"],
    QPushButton[variant="pill"][copied="true"]:hover {{
        background-color: {c.status_success_bg};
        border: none;
        color: {c.status_success_fg};
    }}
    QPushButton[variant="primary"] {{
        background-color: {c.brand_primary};
        border: 1px solid {c.brand_primary};
        color: {c.brand_on_primary};
        font-weight: 700;
        padding: 6px 18px;
    }}
    QPushButton[variant="primary"]:hover {{
        background-color: {c.brand_hover};
        border-color: {c.brand_hover};
        color: {c.brand_on_primary};
    }}
    QPushButton[variant="primary"][tabFocus="true"]:focus:!pressed {{
        border-color: {c.text_primary};
    }}
    QPushButton[variant="primary"]:pressed {{
        background-color: {c.brand_pressed};
        border-color: {c.brand_ledge};
        padding-top: 7px;
        padding-bottom: 5px;
    }}
    QPushButton[variant="primary"]:disabled {{
        background-color: {c.brand_disabled};
        border: 1px solid {c.brand_disabled};
        padding: 6px 18px;
        color: {c.brand_on_primary};
    }}
    QPushButton[variant="pill"] {{
        background-color: {c.bg_subtle};
        border: 1px solid transparent;
        border-radius: {pill_radius}px;
        padding: 4px 10px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="pill"]:hover {{
        background-color: {c.bg_selected};
        border-color: {c.border_brand};
        color: {c.brand_fg};
    }}
    QPushButton[variant="pill"]:pressed {{
        background-color: {c.status_success_bg};
        padding-top: 5px;
        padding-bottom: 3px;
    }}
    QPushButton[variant="inlineChip"] {{
        background-color: {c.bg_subtle};
        border: 1px solid transparent;
        border-radius: {r.control}px;
        padding: 3px 9px;
        min-height: 18px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        color: {c.brand_fg};
    }}
    QPushButton[variant="inlineChip"]:pressed {{
        background-color: {c.bg_selected};
        border-color: {c.brand_primary};
        padding-top: 4px;
        padding-bottom: 2px;
    }}
    QPushButton[variant="inlineChip"][chipTone="purple"] {{
        background-color: {c.status_purple_bg};
        border: 1px solid {c.status_purple_border};
        color: {c.status_purple_fg};
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"][chipTone="purple"]:hover {{
        border-color: {c.status_purple_fg};
    }}
    QPushButton[variant="inlineChip"][chipTone="warn"] {{
        background-color: {c.status_warn_bg};
        border: 1px solid {c.status_warn_border};
        color: {c.status_warn_fg};
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"][chipTone="warn"]:hover {{
        border-color: {c.status_warn_fg};
    }}
    QPushButton[variant="inlineChip"][chipTone="brand"] {{
        background-color: {c.bg_selected};
        border: 1px solid {c.border_brand};
        color: {c.brand_fg};
        font-family: "{f.mono}", "{f.ui}", sans-serif;
        font-weight: 600;
    }}
    QPushButton[variant="inlineChip"][chipTone="brand"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
    }}
    QPushButton[variant="inlineChip"]:disabled {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        padding: 3px 9px;
        color: {c.text_muted};
    }}
    QPushButton[variant="choice"] {{
        background-color: {c.bg_surface};
        border: 1px solid {c.border_strong};
        border-radius: {r.control}px;
        padding: 5px 11px;
        color: {c.text_primary};
        font-weight: 500;
    }}
    QPushButton[variant="choice"]:hover {{
        background-color: {c.bg_hover};
        border-color: {c.brand_primary};
        color: {c.brand_fg};
    }}
    QPushButton[variant="choice"][active="true"] {{
        background-color: {c.bg_selected};
        border: 1px solid {c.brand_primary};
        color: {c.brand_fg};
        font-weight: 600;
    }}
    QPushButton[variant="choice"][active="true"]:hover {{
        border-color: {c.brand_primary};
    }}
    QPushButton[variant="choice"]:pressed {{
        border-color: {c.brand_primary};
        padding-top: 6px;
        padding-bottom: 4px;
    }}
    QPushButton[variant="choice"]:disabled {{
        background-color: {c.bg_subtle};
        border: 1px solid {c.border};
        padding: 5px 11px;
        color: {c.text_muted};
    }}
    QPushButton[variant="segment"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: {r.badge}px;
        padding: 4px 9px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="segment"]:hover {{
        color: {c.text_primary};
        background-color: {c.segment_hover_bg};
    }}
    QPushButton[variant="segment"][active="true"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {c.brand_fg};
    }}
    QPushButton[variant="segment"][active="true"]:hover {{
        background-color: transparent;
    }}
    QPushButton[variant="ghost"] {{
        background-color: transparent;
        border: 1px solid transparent;
        color: {c.text_secondary};
        padding: 5px 10px;
    }}
    QPushButton[variant="ghost"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.brand_fg};
    }}
    QPushButton[variant="ghost"]:pressed {{
        padding-top: 6px;
        padding-bottom: 4px;
    }}
    QPushButton[variant="icon"], QPushButton[variant="iconDanger"] {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: {r.control}px;
        color: {c.text_secondary};
        padding: 0px;
        font-size: {icon_px}px;
    }}
    QPushButton[variant="icon"]:hover {{
        background-color: {c.bg_subtle};
        border-color: {c.border};
        color: {c.brand_fg};
    }}
    QPushButton[variant="icon"]:pressed {{
        background-color: {c.bg_selected};
        padding: 0px;
    }}
    QPushButton[variant="iconDanger"]:hover {{
        background-color: {c.status_danger_bg};
        border-color: {c.status_danger_border};
        color: {c.status_danger_fg};
    }}
    QPushButton[variant="iconDanger"]:pressed {{
        background-color: {c.status_danger_border};
        padding: 0px;
    }}
    QPushButton[variant="icon"][checked="true"],
    QPushButton[variant="pin"]:checked {{
        background-color: {c.bg_selected};
        border: 1px solid {c.border_brand};
        color: {c.brand_fg};
    }}
    QPushButton[variant="pin"] {{
        background-color: {c.bg_subtle};
        border: none;
        border-radius: {pill_radius}px;
        color: {c.text_secondary};
        padding: 5px 12px;
        font-size: {small_px}px;
        font-weight: 600;
    }}
    QPushButton[variant="pin"]:hover {{
        background-color: {c.bg_selected};
        color: {c.brand_fg};
    }}
    QPushButton[variant="pin"]:pressed {{
        padding-top: 6px;
        padding-bottom: 4px;
    }}
    QPushButton[variant="groupHeader"] {{
        background-color: transparent;
        border: none;
        border-radius: {r.control}px;
        color: {c.text_secondary};
        font-size: {small_px}px;
        font-weight: 700;
        text-align: left;
        padding: 5px 6px;
    }}
    QPushButton[variant="groupHeader"]:hover {{
        background-color: {c.bg_subtle};
        color: {c.brand_fg};
    }}
    QPushButton[variant="groupHeader"]:pressed {{
        padding: 5px 6px;
    }}
    QPushButton[variant="toolItem"] {{
        background-color: transparent;
        border: none;
        padding: 0px;
    }}
    {_line_check_styles(c, r, f)}
    QListWidget {{
        background-color: transparent;
        border: none;
        border-top: 1px solid {c.hairline};
        border-radius: 0px;
        outline: none;
        padding: 6px 0px 2px 0px;
    }}
    QListWidget::item {{
        border-radius: {r.badge}px;
        margin: 1px 0px;
        padding: 0px;
    }}
    QListWidget::item:hover {{
        background-color: {c.bg_hover};
    }}
    QListWidget::item:selected {{
        background-color: {c.bg_selected};
    }}
    QScrollArea {{
        border: none;
        background: transparent;
    }}
    QScrollBar:vertical {{
        background: transparent;
        width: 7px;
        margin: 3px 0px;
    }}
    QScrollBar::handle:vertical {{
        background: {c.scrollbar_handle};
        border-radius: 3px;
        min-height: 28px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: {c.scrollbar_handle_hover};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 7px;
        margin: 0px 3px;
    }}
    QScrollBar::handle:horizontal {{
        background: {c.scrollbar_handle};
        border-radius: 3px;
        min-width: 28px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: {c.scrollbar_handle_hover};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: transparent;
        width: 0px;
    }}
    QToolTip {{
        background-color: {c.tooltip_bg};
        color: {c.tooltip_fg};
        border: 1px solid {c.tooltip_border};
        border-radius: {r.badge}px;
        padding: 6px 10px;
        font-size: {small_px}px;
    }}
    """


def paint_spinner(painter, angle):
    from PyQt5.QtCore import QRectF, Qt
    from PyQt5.QtGui import QColor, QPen
    from .tokens import COLORS

    rect = QRectF(2, 2, 12, 12)
    track = QColor(COLORS.brand_fg)
    track.setAlpha(46)
    painter.setPen(QPen(track, 1.8, Qt.SolidLine, Qt.RoundCap))
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(rect)
    painter.setPen(QPen(QColor(COLORS.brand_fg), 1.8, Qt.SolidLine, Qt.RoundCap))
    painter.drawArc(rect, round((90 - angle) * 16), -115 * 16)


class ToolItemStyle:
    """工具项自绘与文字度量共用字体和边距。按需加载 Qt，保证纯样式生成可独立使用。"""

    def __init__(self, button):
        from PyQt5.QtGui import QFont, QFontMetrics
        from .tokens import FONTS, SPACING

        self.button = button
        self.left, self.right = 2 * SPACING.sm + 3, SPACING.sm
        self.normal = button.font()
        # Qt5 QSS 的 font-weight: 600 映射为 QFont.Bold(75)；DemiBold(63) 会在 Windows 微软雅黑下触发合成假粗体发胖。
        self.normal.setWeight(QFont.Bold if button.tool.enabled else QFont.Normal)
        self.bold = QFont(self.normal)
        self.bold.setWeight(QFont.Bold)
        if button._planned_badge:
            self.badge = QFont(self.normal)
            px = self.normal.pixelSize()
            self.badge.setPixelSize(round((px if px > 0 else FONTS.body_size) * FONTS.small_size / FONTS.body_size))
            metrics = QFontMetrics(self.badge)
            self.badge_w, self.badge_h = metrics.horizontalAdvance(button.tool.badge) + 14, metrics.height() + 4

    def font(self):
        return self.bold if self.button._target_bar_height() == 20 else self.normal

    def text_width(self, width):
        b = self.button
        indicator = self.badge_w if b._planned_badge else 16 if b._loading else 6 if b._opened else 0
        return max(1, width - self.left - self.right - (indicator + self.right if indicator else 0))

    def height(self, width):
        from PyQt5.QtCore import Qt
        from PyQt5.QtGui import QFontMetrics
        # 预留悬停粗体所需高度，鼠标扫过时不重排。
        fonts = (self.normal, self.bold) if self.button.tool.enabled else (self.normal,)
        w = self.text_width(width)
        heights = (QFontMetrics(f).boundingRect(0, 0, w, 10000, Qt.TextWordWrap, self.button.tool.name).height()
                   for f in fonts)
        return max(38, max(heights) + 12)

    def paint(self, painter, angle):
        from PyQt5.QtCore import QRect, QRectF, Qt
        from PyQt5.QtGui import QColor, QPen
        from .tokens import COLORS, RADII, SPACING

        b = self.button
        selected = b._keyboard_active or b._opened or b.isDown()
        focused = b.hasFocus() and b.property("tabFocus") and not b.isDown()
        if selected or b._hovered or focused:
            painter.setPen(QPen(QColor(COLORS.brand_primary), 1) if focused else Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_selected if selected else COLORS.bg_hover)
                             if selected or b._hovered else Qt.NoBrush)
            painter.drawRoundedRect(QRectF(b.rect()).adjusted(.5, .5, -.5, -.5), RADII.control, RADII.control)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(b._accent_bar_color()))
        h = b._bar_height
        painter.drawRoundedRect(QRectF(SPACING.sm, (b.height() - h) / 2, 3, h), 1, 1)
        painter.setFont(self.font())
        color = COLORS.brand_fg if b._target_bar_height() == 20 else COLORS.text_primary
        painter.setPen(QColor(color if b.tool.enabled else COLORS.text_muted))
        painter.drawText(b._text_rect.translated(0, int(b.isDown())), Qt.AlignVCenter | Qt.TextWordWrap, b.tool.name)
        x, y = b.width() - self.right, b.height() // 2
        if b._loading:
            painter.translate(x - 16, y - 8)
            paint_spinner(painter, angle)
        elif b._opened:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.brand_accent))
            painter.drawEllipse(x - 6, y - 3, 6, 6)
        elif b._planned_badge:
            rect = QRect(x - self.badge_w, y - self.badge_h // 2, self.badge_w, self.badge_h)
            radius = min(RADII.pill, rect.height() // 2)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_subtle))
            painter.drawRoundedRect(rect, radius, radius)
            painter.setPen(QColor(COLORS.text_muted))
            painter.setFont(self.badge)
            painter.drawText(rect, Qt.AlignCenter, b.tool.badge)


class _ToolPart:
    """自绘区域的只读度量，坐标与实际绘制共用同一矩形。"""

    def __init__(self, owner, kind):
        self.b, self.kind = owner, kind

    def text(self):
        return {"name": self.b.tool.name, "loading": "…", "badge": self.b.tool.badge}.get(self.kind, "")

    def wordWrap(self):
        return True

    def fontMetrics(self):
        return self.b._title_metrics()

    def contentsRect(self):
        return self.b._text_rect.translated(-self.b._text_rect.topLeft())

    def width(self):
        return self.b._text_rect.width() if self.kind == "name" else 3 if self.kind == "bar" else 6

    def height(self):
        return self.b._text_rect.height() if self.kind == "name" else round(self.b._bar_height) if self.kind == "bar" else 6

    def mapTo(self, target, point):
        return self.b.mapTo(target, point + self.b._text_rect.topLeft())

    def property(self, key):
        state = "disabled" if not self.b.tool.enabled else "active" if self.b._target_bar_height() == 20 else "normal"
        return {"name": {"toolItemName": "true", "toolState": state}, "loading": {"role": "monoSmall"},
                "badge": {"badge": "planned"}}.get(self.kind, {}).get(key)

    def isHidden(self):
        return not self.b._loading if self.kind == "loading" else self.kind == "dot" and (self.b._loading or not self.b._opened)

    def styleSheet(self):
        from .tokens import COLORS
        return f"background-color: {COLORS.brand_accent};"

    def setStyleSheet(self, _style):
        pass

    def update(self):
        self.b.update()
