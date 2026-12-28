"""图层分类、徽章和可勾选图层卡片。"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from PyQt5.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from .dialog_prompts import _HelpBadge, make_help_badge
from .layer_virtual_list import (
    _LayerItemDelegate, _LayerListModel, _VirtualItemHandle, _VirtualLayerListView, _VirtualRowProxy,
)
from .liquid_theme import get_theme_manager
from .tokens import COLORS, LIGHT_COLORS, MOTION, RADII, SPACING
from .icon_paint import render_vector_pixmap
from .window_effects import install_smooth_scroll, lerp_color, motion_duration


LAYER_NAME_BADGES = {
    "ct": ("阻焊", "mask"), "cb": ("阻焊", "mask"),
    "gts": ("阻焊油墨", "mask"), "gbs": ("阻焊油墨", "mask"),
    "ly1": ("绿油", "board"), "ly2": ("绿油", "board"),
    "ym-1": ("电磁膜", "signal"), "ym-2": ("电磁膜", "signal"),
}
LAYER_TYPE_BADGES = {
    "signal": ("线路", "signal"), "power_ground": ("电源", "signal"),
    "mixed": ("混合", "signal"), "solder_mask": ("阻焊", "mask"),
    "silk_screen": ("丝印", "neutral"), "solder_paste": ("锡膏", "neutral"),
    "drill": ("钻孔", "neutral"), "rout": ("外形", "neutral"),
}
_EMI_LAYER_NAMES = frozenset({"ym-1", "ym-2"})
_SOLDER_MASK_LAYER_NAMES = frozenset({"ct", "cb", "gts", "gbs"})
_BOTTOM_LAYER_NAMES = frozenset({
    "cb", "ym-2", "gbl", "gbs", "gbo", "gbp", "ly2", "b", "cad-b", "gw-gbo", "gw-gbp", "gko-gbl",
})


def is_solder_mask_layer(layer) -> bool:
    """判断是否为阻焊/阻焊油墨层（排除矩阵标为 solder_mask 的电磁膜层）。"""
    name = (getattr(layer, "name", "") or "").strip().lower()
    if name in _SOLDER_MASK_LAYER_NAMES:
        return True
    if name in _EMI_LAYER_NAMES:
        return False
    return (getattr(layer, "layer_type", "") or "").strip().lower() == "solder_mask"


def is_bottom_layer(layer) -> bool:
    """判断是否为底层（矩阵 side=bottom 或厂内标准底层命名）。"""
    side = (getattr(layer, "side", "") or "").strip().lower()
    if side == "bottom":
        return True
    name = (getattr(layer, "name", "") or "").strip().lower()
    return name in _BOTTOM_LAYER_NAMES


def make_checkbox_badge(parent: Optional[QWidget] = None) -> QLabel:
    """创建统一的 18x18 圆角复选框视觉标签。"""
    box = QLabel(parent)
    box.setFixedSize(18, 18)
    box.setAlignment(Qt.AlignCenter)
    return box


def paint_animated_checkbox(
    painter: QPainter, cx: float, cy: float, *,
    progress: float, pop_t: float, press_t: float,
    hovered: bool = False, enabled: bool = True, check_color: str = LIGHT_COLORS.brand_on_primary,
) -> None:
    """共享自绘复选框：统一实体底厚、按下平滑微缩、克制阻尼轻弹与一笔画渐绘对勾。"""
    t = max(0.0, min(1.0, float(progress)))
    p_pop = max(0.0, min(1.0, float(pop_t)))
    p_press = max(0.0, min(1.0, float(press_t)))
    press_factor = 1.0 - (1.0 - MOTION.press_scale) * p_press
    pop_factor = 1.0 + (MOTION.pop_scale - 1.0) * math.sin(math.pi * p_pop) * (1.0 - 0.45 * p_pop)
    side = 17.0 * press_factor * pop_factor
    box = QRectF(cx - side / 2.0, cy - side / 2.0, side, side)

    fill_off = COLORS.bg_surface if enabled else COLORS.bg_subtle
    fill_on = (COLORS.brand_hover if hovered else COLORS.brand_primary) if enabled else COLORS.brand_disabled
    border_off = (COLORS.brand_primary if hovered else COLORS.border_strong) if enabled else (COLORS.border_strong if hovered else COLORS.border)
    border_on = (COLORS.brand_hover if hovered else COLORS.brand_primary) if enabled else COLORS.brand_disabled
    fill_color = lerp_color(fill_off, fill_on, t)
    border_color = lerp_color(border_off, border_on, t)

    check_fg = COLORS.brand_on_primary if check_color == LIGHT_COLORS.brand_on_primary else check_color
    painter.setPen(QPen(border_color, 1.2 if (hovered and t < 0.5) else 1.0))
    painter.setBrush(fill_color)
    painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))

    if t > 0.02:
        p0 = QPointF(box.x() + box.width() * 0.24, box.y() + box.height() * 0.53)
        p1 = QPointF(box.x() + box.width() * 0.43, box.y() + box.height() * 0.72)
        p2 = QPointF(box.x() + box.width() * 0.77, box.y() + box.height() * 0.31)
        path = QPainterPath(p0)
        split = 0.38
        if t <= split:
            u = t / split
            path.lineTo(QPointF(p0.x() + (p1.x() - p0.x()) * u, p0.y() + (p1.y() - p0.y()) * u))
        else:
            u = (t - split) / (1.0 - split)
            path.lineTo(p1)
            path.lineTo(QPointF(p1.x() + (p2.x() - p1.x()) * u, p1.y() + (p2.y() - p1.y()) * u))
        painter.setPen(QPen(QColor(check_fg), 2.1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)


def style_checkbox_badge(box: QLabel, checked: bool) -> None:
    """按勾选状态刷新复选框标签样式（使用抗锯齿矢量对勾保证光学居中）。"""
    if checked:
        box.setText("")
        box.setPixmap(render_vector_pixmap("check", 12, COLORS.brand_on_primary, stroke_width=2.2))
        box.setStyleSheet(f"background-color: {COLORS.brand_primary};border: 1px solid {COLORS.brand_primary}; border-radius: {RADII.badge}px;")
    else:
        box.clear()
        box.setStyleSheet(f"background-color: {COLORS.bg_surface};border: 1px solid {COLORS.border_strong}; border-radius: {RADII.badge}px;")


def resolve_layer_badge(layer: Any) -> Optional[Tuple[str, str]]:
    """按层名/类型解析徽章 (文案, 语义色调)。"""
    if isinstance(layer, str):
        return LAYER_NAME_BADGES.get(layer.strip().lower())
    name = (getattr(layer, "name", "") or "").strip().lower()
    layer_type = (getattr(layer, "layer_type", "") or "").strip().lower()
    return LAYER_NAME_BADGES.get(name) or LAYER_TYPE_BADGES.get(layer_type)


def make_layer_type_badge(layer_type: str, parent: Optional[QWidget] = None, *, layer_name: str = "") -> Optional[QLabel]:
    """返回层类型胶囊标签；优先按厂内标准层名精准映射，未命中时回退至矩阵类型。"""
    info = LAYER_NAME_BADGES.get((layer_name or "").strip().lower()) or LAYER_TYPE_BADGES.get((layer_type or "").strip().lower())
    if info is None:
        return None
    label = QLabel(info[0], parent)
    label.setProperty("badge", info[1])
    return label


def make_scale_spin(parent: Optional[QWidget], *, low: float = 0.9, high: float = 1.1, step: float = 0.0001, decimals: int = 4, default: float = 1.0) -> QDoubleSpinBox:
    """创建统一精度与样式的浮点微调框。"""
    spin = QDoubleSpinBox(parent)
    spin.setDecimals(decimals)
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setValue(default)
    return spin


class LayerSelectCard(QFrame):
    """共享图层选择卡片（标题/口径提示/不可撤销警示/计数/搜索与快捷按钮/平滑列表）。"""

    def __init__(
        self, parent: QWidget, title: str, actions: Sequence[Tuple[str, Callable[[], None]]] = (), *,
        search: Optional[Callable[[str], None]] = None, enable_search: bool = False,
        empty: str = "", help_text: str = "", warning: str = "",
    ) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self.search: Optional[QLineEdit] = None
        self.help_badge = self.warning = self.empty = None
        self.buttons: List[QPushButton] = []
        self.items: List[Tuple[str, _VirtualItemHandle]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        heading = QLabel(title, self)
        heading.setProperty("role", "sectionTitle")
        top.addWidget(heading)
        if help_text:
            self.help_badge = make_help_badge(help_text, self)
            top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        if warning:
            self.warning = QLabel("不可撤销", self)
            self.warning.setProperty("badge", "warn")
            self.warning.setToolTip(warning)
            top.addWidget(self.warning, 0, Qt.AlignVCenter)
        top.addStretch(1)
        self.count = QLabel("", self)
        self.count.setProperty("badge", "count")
        top.addWidget(self.count, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        has_search = bool(enable_search or search is not None)
        if has_search or actions:
            filters = QHBoxLayout()
            filters.setSpacing(SPACING.sm)
            if has_search:
                self.search = QLineEdit(self)
                self.search.setPlaceholderText("筛选层名…")
                self.search.setClearButtonEnabled(True)
                self.search.textChanged.connect(search if search is not None else self.filter_rows)
                filters.addWidget(self.search, 1)
            for label, handler in actions:
                button = QPushButton(label, self)
                button.setProperty("variant", "pill")
                button.setCursor(QCursor(Qt.PointingHandCursor))
                button.clicked.connect(handler)
                filters.addWidget(button)
                self.buttons.append(button)
            if not has_search:
                filters.addStretch(1)
            layout.addLayout(filters)

        self.layers = _VirtualLayerListView(
            self,
            paint_checkbox=paint_animated_checkbox,
            default_badge_resolver=resolve_layer_badge,
        )
        self.layers.setMinimumHeight(104)
        if not has_search:
            self.layers.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(self.layers, step_px=38)
        layout.addWidget(self.layers, 1 if empty else 0)

        if empty:
            self.empty = QLabel(empty, self)
            self.empty.setAlignment(Qt.AlignCenter)
            self.empty.setProperty("role", "muted")
            self.empty.setWordWrap(True)
            self.empty.hide()
            layout.addWidget(self.empty, 1)

    def populate_virtual(
        self, layers: Sequence[Any], *,
        checked: Optional[Union[Iterable[str], Callable[[Any], bool]]] = None,
        on_toggle: Optional[Callable[[str], None]] = None,
        badge_resolver: Optional[Callable[[Any], Optional[Tuple[str, str]]]] = None,
        enabled_resolver: Optional[Callable[[Any], bool]] = None,
        tooltip_resolver: Optional[Callable[[Any], str]] = None,
    ) -> Dict[str, _VirtualRowProxy]:
        rows, self.items = self.layers.populate_virtual(
            layers, checked=checked, on_toggle=on_toggle, badge_resolver=badge_resolver,
            enabled_resolver=enabled_resolver, tooltip_resolver=tooltip_resolver,
        )
        self.filter_rows(self.search.text() if self.search is not None else "")
        return rows

    def populate(
        self, layers: Sequence[Any], factory: Optional[Callable[[Any], QWidget]] = None, *,
        checked: Optional[Union[Iterable[str], Callable[[Any], bool]]] = None,
        on_toggle: Optional[Callable[[str], None]] = None,
        badge_resolver: Optional[Callable[[Any], Optional[Tuple[str, str]]]] = None,
        enabled_resolver: Optional[Callable[[Any], bool]] = None,
        tooltip_resolver: Optional[Callable[[Any], str]] = None,
    ) -> Dict[str, Any]:
        if factory is None:
            return self.populate_virtual(
                layers, checked=checked, on_toggle=on_toggle, badge_resolver=badge_resolver,
                enabled_resolver=enabled_resolver, tooltip_resolver=tooltip_resolver,
            )
        rows, self.items = self.layers.populate_widgets(
            layers, factory, preserve_width_hint=(self.search is not None),
        )
        self.filter_rows(self.search.text() if self.search is not None else "")
        return rows

    def select_all(self) -> None:
        self.layers.select_all()

    def clear_selection(self) -> None:
        self.layers.clear_selection()

    def selected_names(self) -> Tuple[str, ...]:
        return self.layers.selected_names()

    def filter_rows(self, text: str) -> None:
        keyword = (text or "").strip().lower()
        found = False
        for name, item in self.items:
            visible = keyword in name
            if item.isHidden() == visible:
                item.setHidden(not visible)
            found = found or visible
        self.layers.setVisible(found)
        if self.empty is not None:
            self.empty.setVisible(not found)

    def set_enabled(self, enabled: bool) -> None:
        for widget in (self.layers, self.search, *self.buttons):
            if widget is not None:
                widget.setEnabled(enabled)

    def insert_hint(self, hint: QWidget) -> None:
        layout = self.layout()
        if layout is not None:
            layout.insertWidget(layout.indexOf(self.layers), hint)


class LayerSelectRow(QFrame):
    """共享自绘选层行：悬停稳不抖动，点击复选框带微缩轻弹与对勾一笔画渐绘。"""

    def __init__(
        self, parent: Optional[QWidget], name: str, checked: bool, on_click: Callable[[str], None], object_name: str,
    ) -> None:
        super().__init__(parent)
        self.name = name
        self._on_click = on_click
        self._checked = bool(checked)
        self._hovered = self._pressed = False
        self._check_progress = 1.0 if self._checked else 0.0
        self._pop_t = self._hover_t = self._press_t = 0.0
        self.setObjectName(object_name)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setMinimumHeight(32)
        self._check_anim_obj: Optional[QVariantAnimation] = None
        self._pop_anim_obj: Optional[QVariantAnimation] = None
        self._hover_anim_obj: Optional[QVariantAnimation] = None
        self._press_anim_obj: Optional[QVariantAnimation] = None

        row = QHBoxLayout(self)
        # 8px 左边距 + 3px 指示条 + 8px 间距 + 18px 复选框 + 8px 间距 = 45px，与原 QSS 行几何一致
        row.setContentsMargins(45, 6, 10, 6)
        row.setSpacing(SPACING.sm)
        self._name_label = QLabel(name, self)
        self._name_label.setProperty("role", "mono")
        row.addWidget(self._name_label, 1)
        get_theme_manager().subscribe(self, "_on_theme_changed")

    def _ensure_anim(
        self, attr: str, curve: QEasingCurve.Type, slot: Callable[[object], None], duration: Optional[int] = None,
    ) -> QVariantAnimation:
        anim = getattr(self, attr)
        if anim is None:
            anim = QVariantAnimation(self)
            if duration is not None:
                anim.setDuration(duration)
            anim.setEasingCurve(curve)
            anim.valueChanged.connect(slot)
            setattr(self, attr, anim)
        return anim

    @property
    def _check_anim(self) -> QVariantAnimation:
        return self._ensure_anim("_check_anim_obj", QEasingCurve.OutCubic, self._on_check_step, MOTION.normal)

    @property
    def _pop_anim(self) -> QVariantAnimation:
        return self._ensure_anim("_pop_anim_obj", QEasingCurve.OutQuad, self._on_pop_step, MOTION.panel)

    @property
    def _hover_anim(self) -> QVariantAnimation:
        return self._ensure_anim("_hover_anim_obj", QEasingCurve.OutCubic, self._on_hover_step)

    @property
    def _press_anim(self) -> QVariantAnimation:
        return self._ensure_anim("_press_anim_obj", QEasingCurve.OutCubic, self._on_press_step)

    def _on_theme_changed(self, _theme: str) -> None:
        self.update()

    def _on_check_step(self, value: object) -> None:
        self._check_progress = float(value)
        self.update()

    def _on_pop_step(self, value: object) -> None:
        self._pop_t = float(value)
        self.update()

    def _on_hover_step(self, value: object) -> None:
        self._hover_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_press_step(self, value: object) -> None:
        self._press_t = max(0.0, min(1.0, float(value)))
        self.update()

    def _start_scalar_anim(self, anim_attr: str, slot: Callable[[object], None], attr: str, target: float, base_ms: int, ratio_scale: float = 1.0) -> None:
        anim_obj = getattr(self, anim_attr)
        if anim_obj is not None:
            anim_obj.stop()
        cur = float(getattr(self, attr))
        dist = abs(target - cur)
        dur = motion_duration(base_ms, ratio=ratio_scale * dist, min_ms=50) if (self.isVisible() and dist > 0.001) else 0
        if dur > 0:
            anim = self._ensure_anim(anim_attr, QEasingCurve.OutCubic, slot)
            anim.setDuration(dur); anim.setStartValue(cur); anim.setEndValue(target); anim.start()
        else:
            setattr(self, attr, target)
            self.update()

    def _animate_hover(self, hovered: bool) -> None:
        self._start_scalar_anim("_hover_anim_obj", self._on_hover_step, "_hover_t", 1.0 if hovered else 0.0, MOTION.micro)

    def _animate_press(self, pressed: bool) -> None:
        self._start_scalar_anim("_press_anim_obj", self._on_press_step, "_press_t", 1.0 if (pressed and self.isEnabled()) else 0.0, MOTION.micro, 0.8)

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self._checked == checked:
            return
        self._checked, target = checked, 1.0 if checked else 0.0
        for obj in (self._check_anim_obj, self._pop_anim_obj):
            if obj is not None:
                obj.stop()
        dur = motion_duration(MOTION.normal, ratio=abs(target - self._check_progress), min_ms=70) if self.isVisible() else 0
        if dur > 0:
            check_anim = self._check_anim
            check_anim.setDuration(dur); check_anim.setStartValue(self._check_progress); check_anim.setEndValue(target); check_anim.start()
            pop_dur = motion_duration(MOTION.panel, ratio=1.0, min_ms=100) if checked else 0
            if pop_dur > 0:
                pop_anim = self._pop_anim
                pop_anim.setDuration(pop_dur); pop_anim.setStartValue(0.0); pop_anim.setEndValue(1.0); pop_anim.start()
            elif checked:
                self._pop_t = 0.0
        else:
            self._check_progress, self._pop_t = target, 0.0
        self._refresh()

    def is_checked(self) -> bool:
        return self._checked

    def _refresh(self) -> None:
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        h = float(self.height())
        t = max(0.0, min(1.0, self._check_progress))
        ht = max(0.0, min(1.0, self._hover_t))

        if t > 0.01 or ht > 0.01:
            bg_clear = QColor(COLORS.bg_hover)
            bg_clear.setAlpha(0)
            hover_bg = lerp_color(bg_clear, COLORS.bg_hover, ht)
            row_bg = lerp_color(hover_bg, COLORS.bg_selected, t)
            painter.setPen(Qt.NoPen)
            painter.setBrush(row_bg)
            painter.drawRoundedRect(QRectF(0.0, 0.0, float(self.width()), h), float(RADII.badge), float(RADII.badge))
            full_h = min(20.0, max(12.0, h - 10.0))
            bar_weight = max(t, ht)
            bar_h = full_h * (0.62 * ht + (1.0 - 0.62 * ht) * t)
            if bar_h > 0.5:
                bar_color = lerp_color(COLORS.border_brand, COLORS.brand_primary, t)
                bar_color.setAlpha(int(round(bar_color.alpha() * min(1.0, bar_weight * 1.35))))
                painter.setBrush(bar_color)
                bar = QRectF(8.0, (h - bar_h) / 2.0, 3.0, bar_h)
                radius = min(bar.width(), bar.height()) / 2.0
                painter.drawRoundedRect(bar, radius, radius)

        paint_animated_checkbox(
            painter, 28.0, h / 2.0, progress=self._check_progress, pop_t=self._pop_t,
            press_t=self._press_t, hovered=self._hovered, enabled=self.isEnabled(),
        )
        painter.end()

    def enterEvent(self, event) -> None:
        self._hovered = True; self._animate_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = self._pressed = False
        self._animate_hover(False); self._animate_press(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._pressed = True; self._animate_press(True); event.accept(); return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed:
            self._pressed = False; self._animate_press(False)
            if event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.pos()):
                self._on_click(self.name); event.accept(); return
        super().mouseReleaseEvent(event)
