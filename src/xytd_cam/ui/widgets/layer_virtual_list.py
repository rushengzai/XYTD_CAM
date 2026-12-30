"""高性能虚拟化图层列表（QListView + QAbstractListModel + QStyledItemDelegate）。"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from PyQt5.QtCore import QAbstractAnimation, QAbstractListModel, QModelIndex, QRect, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import QFrame, QListView, QToolTip, QStyleOptionViewItem, QStyledItemDelegate, QWidget

from ..theme.liquid_theme import get_theme_manager
from ..theme.tokens import COLORS, FONTS, RADII, SPACING

Badge = Tuple[str, str] | Tuple[str, str, str]
BadgesResolver = Callable[[Any, bool], Sequence[Badge]]

_DEFAULT_ROW_HEIGHT = 34
_BADGE_TONE_ATTRS = {
    "board": ("status_success_bg", "status_success_fg"),
    "signal": ("status_info_bg", "status_info_fg"),
    "mask": ("status_warn_bg", "status_warn_fg"),
    "warn": ("status_warn_bg", "status_warn_fg"),
    "mirror": ("status_purple_bg", "status_purple_fg"),
    "danger": ("status_danger_bg", "status_danger_fg"),
    "brand": ("bg_selected", "brand_fg"),
}


def _badge_palette(tone: str) -> Tuple[str, str]:
    """按语义徽章色调映射当前主题的 (背景色, 前景色)。"""
    bg_attr, fg_attr = _BADGE_TONE_ATTRS.get(tone, ("bg_subtle", "text_secondary"))
    return getattr(COLORS, bg_attr), getattr(COLORS, fg_attr)


class _LayerItemRecord:
    """单条图层模型记录（轻量 slots，零 QWidget 开销）。"""

    __slots__ = ("name", "name_lower", "checked", "badge_text", "badge_tone", "enabled", "tooltip", "size_hint",
                 "layer", "resolver", "motion")

    def __init__(self, name: str, *, checked: bool = False, badge_text: str = "", badge_tone: str = "neutral",
                 enabled: bool = True, tooltip: str = "", size_hint: Optional[QSize] = None) -> None:
        self.layer: Any = None
        self.resolver: Optional[BadgesResolver] = None
        self.motion: Any = None
        self.name, self.name_lower = name, name.lower()
        self.checked, self.badge_text, self.badge_tone = bool(checked), badge_text, badge_tone
        self.enabled, self.tooltip = bool(enabled), tooltip
        self.size_hint = size_hint if size_hint is not None else QSize(0, _DEFAULT_ROW_HEIGHT)


    def badges(self) -> tuple[Badge, ...]:
        if self.resolver is not None:
            return tuple(self.resolver(self.layer, self.checked))
        return ((self.badge_text, self.badge_tone),) if self.badge_text else ()

    def change_check(self, checked: bool) -> None:
        self.checked = checked
        if self.motion is not None:
            self.motion._animate_check(checked)


class _VirtualItemHandle:
    """兼容 QListWidgetItem 常用接口的轻量句柄。"""

    __slots__ = ("_view", "_row")

    def __init__(self, view: "_VirtualLayerListView", row: int) -> None:
        self._view, self._row = view, row

    def isHidden(self) -> bool:
        return self._view.isRowHidden(self._row)

    def setHidden(self, hidden: bool) -> None:
        self._view.setRowHidden(self._row, bool(hidden))

    def sizeHint(self) -> QSize:
        rec = self._view._model.record_at(self._row)
        return QSize(rec.size_hint) if rec is not None else QSize(0, _DEFAULT_ROW_HEIGHT)

    def setSizeHint(self, size: QSize) -> None:
        self._view._model.set_size_hint_at(self._row, QSize(size))


class _VirtualRowProxy:
    """纯虚拟化行代理（非 QWidget），提供与 LayerSelectRow 一致的勾选/刷新接口。"""

    __slots__ = ("name", "_view", "_row")

    def __init__(self, view: "_VirtualLayerListView", row: int, name: str) -> None:
        self.name, self._view, self._row = name, view, row

    def badges(self) -> tuple[Badge, ...]:
        rec = self._view._model.record_at(self._row)
        return rec.badges() if rec else ()

    def is_checked(self) -> bool:
        rec = self._view._model.record_at(self._row)
        return bool(rec.checked) if rec is not None else False

    def set_checked(self, checked: bool) -> None:
        self._view._model.set_checked_at(self._row, bool(checked))

    def _refresh(self) -> None:
        self._view.refresh_row(self._row)


class _LayerListModel(QAbstractListModel):
    """图层虚拟列表数据模型，支撑百层毫秒级灌入与单/批量高效更新。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._records: List[_LayerItemRecord] = []
        self._name_to_row: Dict[str, int] = {}

    def rowCount(self, parent: Optional[QModelIndex] = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._records)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        rec = self.record_at(index.row()) if index.isValid() else None
        if rec is None:
            return None
        if role == Qt.DisplayRole:
            return rec.name
        if role == Qt.ToolTipRole:
            return rec.tooltip
        if role == Qt.SizeHintRole:
            return rec.size_hint
        if role == Qt.CheckStateRole:
            return Qt.Checked if rec.checked else Qt.Unchecked
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        rec = self.record_at(index.row()) if index.isValid() else None
        return Qt.ItemIsEnabled if (rec is not None and rec.enabled) else Qt.NoItemFlags

    def record_at(self, row: int) -> Optional[_LayerItemRecord]:
        return self._records[row] if 0 <= row < len(self._records) else None

    def row_for_name(self, name: str) -> int:
        return self._name_to_row.get(name, -1)

    def set_records(self, records: List[_LayerItemRecord]) -> None:
        self.beginResetModel()
        self._records = records
        self._name_to_row = {rec.name: idx for idx, rec in enumerate(records)}
        self.endResetModel()

    def clear(self) -> None:
        if not self._records:
            return
        self.beginResetModel()
        self._records = []
        self._name_to_row = {}
        self.endResetModel()

    def set_checked_at(self, row: int, checked: bool) -> bool:
        rec = self.record_at(row)
        target = bool(checked)
        if rec is None or rec.checked == target:
            return False
        rec.change_check(target)
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, idx, [Qt.CheckStateRole])
        return True

    def set_all_checked(self, checked: bool) -> bool:
        target = bool(checked)
        changed = False
        for rec in self._records:
            if target and not rec.enabled:
                continue
            if rec.checked != target:
                rec.change_check(target)
                changed = True
        if changed and self._records:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._records) - 1, 0), [Qt.CheckStateRole])
        return changed

    def set_size_hint_at(self, row: int, size: QSize) -> None:
        rec = self.record_at(row)
        if rec is None or rec.size_hint == size:
            return
        rec.size_hint = size
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, idx, [Qt.SizeHintRole])

    def checked_names(self) -> Tuple[str, ...]:
        return tuple(rec.name for rec in self._records if rec.checked)


class _LayerItemDelegate(QStyledItemDelegate):
    """纯 QPainter 自绘行代理：复用 paint_animated_checkbox 与全局 Design Token。"""

    def __init__(self, view: "_VirtualLayerListView", paint_checkbox: Callable[..., None]) -> None:
        super().__init__(view)
        self._view = view
        self._paint_checkbox = paint_checkbox
        self._mono_font = QFont(FONTS.mono)
        self._mono_font.setPixelSize(FONTS.body_size)
        self._badge_font = QFont(FONTS.ui)
        self._badge_font.setPixelSize(FONTS.small_size)
        self._mono_badge_font = QFont(self._mono_font)
        self._mono_badge_font.setPixelSize(FONTS.small_size)
        self._brand_font = QFont(self._mono_badge_font)
        self._brand_font.setWeight(QFont.DemiBold)
        self._bold_badge_font = QFont(self._badge_font)
        self._bold_badge_font.setWeight(QFont.DemiBold)

    def _badge_metrics(self, badge: Badge):
        text, tone = badge[:2]
        if tone == "monoNeutral":
            font = self._mono_badge_font
        elif tone == "brand":
            font = self._brand_font
        elif tone in ("warn", "danger"):
            font = self._bold_badge_font
        else:
            font = self._badge_font
        metrics = QFontMetrics(font)
        return font, QSize(metrics.horizontalAdvance(text) + 14, min(22, max(18, metrics.height() + 4)))

    def row_hint(self, rec: _LayerItemRecord, preserve_width: bool) -> QSize:
        metrics = QFontMetrics(self._mono_font)
        width = 55 + metrics.horizontalAdvance(rec.name)
        height = metrics.height()
        for badge in rec.badges():
            _, size = self._badge_metrics(badge)
            width += SPACING.sm + size.width()
            height = max(height, size.height())
        return QSize(width if preserve_width else 0, max(32, height + 12))

    def _badge_rects(self, rec: _LayerItemRecord, rect: QRect):
        right = rect.x() + rect.width() - 10
        height = min(22, max(18, rect.height() - 12))
        for badge in reversed(rec.badges()):
            font, size = self._badge_metrics(badge)
            right -= size.width()
            yield font, QRect(right, rect.y() + (rect.height() - height) // 2, size.width(), height), badge
            right -= SPACING.sm

    def helpEvent(self, event, view, option, index) -> bool:
        rec = self._view._model.record_at(index.row())
        if rec and rec.resolver:
            for _, rect, badge in self._badge_rects(rec, option.rect):
                if len(badge) == 3 and rect.contains(event.pos()):
                    QToolTip.showText(event.globalPos(), badge[2], view.viewport(), rect)
                    return True
        return super().helpEvent(event, view, option, index)

    def _paint_content(self, painter: QPainter, rect: QRect, rec: _LayerItemRecord, enabled: bool) -> None:
        left = rect.x() + 45
        right = rect.x() + rect.width() - 10
        painter.setClipRect(rect.adjusted(45, 0, 0, 0), Qt.IntersectClip)
        for font, box, badge in self._badge_rects(rec, rect):
            bg, fg = _badge_palette(badge[1])
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(box, RADII.badge, RADII.badge)
            painter.setFont(font)
            painter.setPen(QColor(fg))
            painter.drawText(box, Qt.AlignCenter, badge[0])
            right = box.x() - SPACING.sm
        if right > left:
            painter.setFont(self._mono_font)
            name = QFontMetrics(self._mono_font).elidedText(rec.name, Qt.ElideRight, right - left)
            painter.setPen(QColor(COLORS.text_primary if enabled else COLORS.text_muted))
            painter.drawText(QRect(left, rect.y(), right - left, rect.height()), Qt.AlignVCenter | Qt.AlignLeft, name)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        rec = self._view._model.record_at(index.row())
        return rec.size_hint if rec is not None else QSize(0, _DEFAULT_ROW_HEIGHT)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        if not self._view._virtual_mode:
            return
        rec = self._view._model.record_at(index.row())
        if rec is None:
            return

        row = index.row()
        enabled = rec.enabled and self._view.isEnabled()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        if rec.resolver is not None:
            if rec.motion is None:
                rec.motion = self._view._motion_factory(self._view, row, rec.checked)
            painter.save()
            painter.setClipRect(option.rect, Qt.IntersectClip)
            painter.translate(option.rect.topLeft())
            rec.motion.paint_row(painter, option.rect.width(), option.rect.height())
            painter.restore()
        else:
            self._paint_static_row(painter, option.rect, row, rec.checked, enabled)
        self._paint_content(painter, option.rect, rec, enabled)
        painter.restore()

    def _paint_static_row(self, painter: QPainter, rect: QRect, row: int, checked: bool, enabled: bool) -> None:
        hovered = enabled and (row == self._view._hovered_row)
        pressed = enabled and (row == self._view._pressed_row)
        focused = enabled and self._view.hasFocus() and (row == self._view.currentIndex().row())
        row_rect = QRectF(rect).adjusted(0.0, 1.0, 0.0, -1.0)
        h = row_rect.height()

        if checked or hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_selected if checked else COLORS.bg_hover))
            painter.drawRoundedRect(row_rect, float(RADII.badge), float(RADII.badge))
            full_h = min(20.0, max(12.0, h - 10.0))
            bar_h = full_h if checked else full_h * 0.62
            painter.setBrush(QColor(COLORS.brand_primary if checked else COLORS.border_brand))
            painter.drawRoundedRect(
                QRectF(row_rect.x() + 8.0, row_rect.y() + (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5,
            )

        if focused:
            painter.setPen(QPen(QColor(COLORS.border_brand), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(row_rect.adjusted(0.5, 0.5, -0.5, -0.5), float(RADII.badge), float(RADII.badge))

        self._paint_checkbox(
            painter, row_rect.x() + 28.0, row_rect.center().y(),
            progress=1.0 if checked else 0.0, pop_t=0.0, press_t=1.0 if pressed else 0.0,
            hovered=hovered, enabled=enabled, check_color=COLORS.brand_on_primary,
        )


class _VirtualLayerListView(QListView):
    """兼容 QListWidget 常用接口的虚拟化图层列表视图。"""

    def __init__(self, parent: Optional[QWidget], *, paint_checkbox: Callable[..., None],
                 default_badge_resolver: Callable[[Any], Optional[Tuple[str, str]]],
                 motion_factory: Callable[..., Any]) -> None:
        super().__init__(parent)
        self._motion_factory = motion_factory
        self._on_click: Optional[Callable[[str], None]] = None
        self._default_badge_resolver = default_badge_resolver
        self._model = _LayerListModel(self)
        self._delegate = _LayerItemDelegate(self, paint_checkbox)
        self.setModel(self._model)
        self.setItemDelegate(self._delegate)
        self._virtual_mode = False
        self._on_toggle: Optional[Callable[[str], None]] = None
        self._hovered_row = self._pressed_row = self._anchor_row = -1
        self._handles: List[_VirtualItemHandle] = []
        self._widget_refs: Dict[int, QWidget] = {}
        self.setFrameShape(QFrame.NoFrame)
        self.setSelectionMode(QListView.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.setResizeMode(QListView.Adjust)
        self.setSpacing(0)
        self.setMouseTracking(True)
        self._apply_chrome_style()
        get_theme_manager().subscribe(self, "_on_theme_changed")

    def _apply_chrome_style(self) -> None:
        self.setStyleSheet(  # qss-exempt: 虚拟列表顶部分隔线与滚动样式
            f"QListView {{ background-color: transparent; border: none; "
            f"border-top: 1px solid {COLORS.hairline}; border-radius: 0px; "
            f"outline: none; padding: 6px 0px 2px 0px; }}"
        )

    def _on_theme_changed(self, _theme: str) -> None:
        self._apply_chrome_style()
        self.viewport().update()

    def count(self) -> int:
        return self._model.rowCount()

    def item(self, row: int) -> Optional[_VirtualItemHandle]:
        return self._handles[row] if 0 <= row < len(self._handles) else None

    def itemWidget(self, item: Optional[_VirtualItemHandle]) -> Optional[QWidget]:
        return self._widget_refs.get(item._row) if item is not None else None

    def clear(self) -> None:
        if self._widget_refs:
            for row, widget in list(self._widget_refs.items()):
                idx = self._model.index(row, 0)
                if idx.isValid():
                    self.setIndexWidget(idx, None)
                widget.deleteLater()
            self._widget_refs.clear()
        self._handles = []
        self._hovered_row = self._pressed_row = self._anchor_row = -1
        self._on_click = None
        self._on_toggle = None
        for rec in self._model._records:
            if rec.motion is not None:
                for animation in rec.motion.findChildren(QAbstractAnimation):
                    animation.stop()
                rec.motion.deleteLater()
                rec.motion = None
        self._model.clear()

    def refresh_row(self, row: int) -> None:
        idx = self._model.index(row, 0)
        if idx.isValid():
            self.update(idx)

    def populate_virtual(
        self, layers: Sequence[Any], *,
        checked: Optional[Union[Iterable[str], Callable[[Any], bool]]] = None,
        on_toggle: Optional[Callable[[str], None]] = None,
        badge_resolver: Optional[Callable[[Any], Optional[Tuple[str, str]]]] = None,
        badges_resolver: Optional[BadgesResolver] = None,
        on_click: Optional[Callable[[str], None]] = None,
        preserve_width_hint: bool = False,
        enabled_resolver: Optional[Callable[[Any], bool]] = None,
        tooltip_resolver: Optional[Callable[[Any], str]] = None,
    ) -> Tuple[Dict[str, _VirtualRowProxy], List[Tuple[str, _VirtualItemHandle]]]:
        self.clear()
        self._virtual_mode = True
        self._on_toggle = on_toggle
        self._on_click = on_click
        self.setUniformItemSizes(badges_resolver is None)
        self.setFocusPolicy(Qt.NoFocus if on_click else Qt.StrongFocus)

        check_fn = checked if callable(checked) else None
        checked_set = set(checked) if (checked is not None and not callable(checked)) else set()
        resolver = badge_resolver if badge_resolver is not None else self._default_badge_resolver

        records, handles, items, proxies = [], [], [], {}
        for row_idx, layer in enumerate(layers):
            name = layer if isinstance(layer, str) else layer.name
            is_checked = bool(check_fn(layer)) if check_fn is not None else (name in checked_set)
            badge = resolver(layer) if badges_resolver is None else None
            badge_text, badge_tone = (badge[0], badge[1]) if badge is not None else ("", "neutral")
            enabled = bool(enabled_resolver(layer)) if enabled_resolver is not None else True
            tooltip = str(tooltip_resolver(layer) or "") if tooltip_resolver is not None else ""
            record = _LayerItemRecord(name, checked=is_checked, badge_text=badge_text, badge_tone=badge_tone,
                                      enabled=enabled, tooltip=tooltip)
            if badges_resolver is not None:
                record.layer, record.resolver = layer, badges_resolver
                record.size_hint = self._delegate.row_hint(record, preserve_width_hint)
            records.append(record)
            handle = _VirtualItemHandle(self, row_idx)
            handles.append(handle)
            items.append((name.lower(), handle))
            proxies[name] = _VirtualRowProxy(self, row_idx, name)
        self._handles = handles
        self._model.set_records(records)
        return proxies, items

    def populate_widgets(self, layers: Sequence[Any], factory: Callable[[Any], QWidget], *, preserve_width_hint: bool) -> Tuple[Dict[str, Any], List[Tuple[str, _VirtualItemHandle]]]:
        self.clear()
        self._virtual_mode = False
        self.setUniformItemSizes(False)
        self.setFocusPolicy(Qt.NoFocus)
        records, handles, items, rows, widgets = [], [], [], {}, []
        for row_idx, layer in enumerate(layers):
            name = layer if isinstance(layer, str) else layer.name
            widget = factory(layer)
            hint = widget.sizeHint()
            records.append(_LayerItemRecord(name, size_hint=QSize(hint) if preserve_width_hint else QSize(0, hint.height())))
            handle = _VirtualItemHandle(self, row_idx)
            handles.append(handle)
            items.append((name.lower(), handle))
            rows[name] = widget
            widgets.append(widget)
        self._handles = handles
        self._model.set_records(records)
        for row_idx, widget in enumerate(widgets):
            self.setIndexWidget(self._model.index(row_idx, 0), widget)
            self._widget_refs[row_idx] = widget
        return rows, items

    def select_all(self) -> None:
        self._model.set_all_checked(True); self._anchor_row = -1

    def clear_selection(self) -> None:
        self._model.set_all_checked(False); self._anchor_row = -1

    def selected_names(self) -> Tuple[str, ...]:
        return self._model.checked_names()

    def _visible_enabled_rows(self) -> List[int]:
        return [r for r in range(self._model.rowCount()) if not self.isRowHidden(r) and (rec := self._model.record_at(r)) is not None and rec.enabled]

    def _trigger_row_click(self, row: int, modifiers: Qt.KeyboardModifiers) -> None:
        if not self._virtual_mode or not self.isEnabled():
            return
        rec = self._model.record_at(row)
        if rec is None or not rec.enabled or self.isRowHidden(row):
            return
        # 业务窗体自行维护 Shift 锚点及刷新锁，不能在回调前抢先切换模型。
        if self._on_click is not None:
            self._on_click(rec.name)
            return
        target_checked, target_rows = not rec.checked, [row]
        if (modifiers & Qt.ShiftModifier) and self._anchor_row >= 0:
            visible = self._visible_enabled_rows()
            if self._anchor_row in visible and row in visible:
                a_idx, b_idx = visible.index(self._anchor_row), visible.index(row)
                low, high = (a_idx, b_idx) if a_idx <= b_idx else (b_idx, a_idx)
                target_rows = visible[low : high + 1]
        self._anchor_row = row
        for target_row in target_rows:
            item_rec = self._model.record_at(target_row)
            if item_rec is None or not item_rec.enabled or item_rec.checked == target_checked:
                continue
            self._model.set_checked_at(target_row, target_checked)
            if self._on_toggle is not None:
                self._on_toggle(item_rec.name)

    def _set_hovered_row(self, row: int) -> None:
        if self._hovered_row == row:
            return
        old, self._hovered_row = self._hovered_row, row
        for index in (old, row):
            rec = self._model.record_at(index)
            if rec and rec.motion is not None:
                rec.motion.hover(index == row and rec.enabled and self.isEnabled())
        if old >= 0:
            self.refresh_row(old)
        if row >= 0:
            self.refresh_row(row)
            rec = self._model.record_at(row)
            cursor = Qt.PointingHandCursor if (rec is not None and rec.enabled and self.isEnabled()) else Qt.ArrowCursor
            self.viewport().setCursor(QCursor(cursor))
        else:
            self.viewport().setCursor(QCursor(Qt.ArrowCursor))

    def _set_pressed(self, row: int) -> None:
        old, self._pressed_row = self._pressed_row, row
        for index in (old, row):
            rec = self._model.record_at(index)
            if rec is not None:
                if rec.motion is not None:
                    rec.motion._animate_press(index == row)
                self.refresh_row(index)

    def mouseMoveEvent(self, event) -> None:
        if self._virtual_mode:
            idx = self.indexAt(event.pos())
            if self._on_click and self._pressed_row >= 0 and idx.row() != self._pressed_row:
                self._set_pressed(-1)
            self._set_hovered_row(idx.row() if idx.isValid() else -1)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._virtual_mode:
            self._set_pressed(-1)
            self._set_hovered_row(-1)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._virtual_mode and event.button() == Qt.LeftButton and self.isEnabled():
            idx = self.indexAt(event.pos())
            rec = self._model.record_at(idx.row()) if idx.isValid() else None
            if rec is not None and rec.enabled:
                self._set_pressed(idx.row())
                if self._on_click is None:
                    self.setCurrentIndex(idx)
                event.accept(); return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._virtual_mode and self._pressed_row >= 0:
            pressed = self._pressed_row
            self._set_pressed(-1)
            if event.button() == Qt.LeftButton and self.isEnabled():
                idx = self.indexAt(event.pos())
                if idx.isValid() and idx.row() == pressed:
                    self._trigger_row_click(pressed, event.modifiers()); event.accept(); return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if self._virtual_mode and self.isEnabled() and event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            cur = self.currentIndex()
            row = cur.row() if cur.isValid() and not self.isRowHidden(cur.row()) else -1
            if row < 0:
                visible = self._visible_enabled_rows()
                row = visible[0] if visible else -1
            if row >= 0:
                self.setCurrentIndex(self._model.index(row, 0))
                self._trigger_row_click(row, event.modifiers()); event.accept(); return
        super().keyPressEvent(event)
