"""全模块复用 UI 基座：统一弹窗、语义标签、自绘控件、选层卡与声明式布局原语。"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from PyQt5.QtCore import QEasingCurve, QObject, QRectF, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFont, QKeySequence, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QDialog, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QShortcut, QSizePolicy, QVBoxLayout, QWidget,
)

from .export_widgets import open_in_explorer
from .liquid_theme import get_theme_manager
from .tokens import APP_VERSION, BRAND_NAME, COLORS, FONTS, RADII, SPACING, get_theme_colors
from .window_utils import (
    apply_window_theme, bring_to_front, install_smooth_scroll, load_logo_pixmap, render_vector_pixmap,
    set_window_topmost,
)

LAYER_NAME_BADGES = {
    "ct": ("阻焊", "mask"), "cb": ("阻焊", "mask"), "gts": ("阻焊油墨", "mask"), "gbs": ("阻焊油墨", "mask"),
    "ly1": ("绿油", "board"), "ly2": ("绿油", "board"), "ym-1": ("电磁膜", "signal"), "ym-2": ("电磁膜", "signal"),
}
LAYER_TYPE_BADGES = {
    "signal": ("线路", "signal"), "power_ground": ("电源", "signal"), "mixed": ("混合", "signal"),
    "solder_mask": ("阻焊", "mask"), "silk_screen": ("丝印", "neutral"),
    "solder_paste": ("锡膏", "neutral"), "drill": ("钻孔", "neutral"), "rout": ("外形", "neutral"),
}
_EMI_NAMES, _MASK_NAMES = frozenset({"ym-1", "ym-2"}), frozenset({"ct", "cb", "gts", "gbs"})
_BOTTOM_NAMES = frozenset({"cb", "ym-2", "gbl", "gbs", "gbo", "gbp", "ly2", "b", "cad-b", "gw-gbo", "gw-gbp", "gko-gbl"})
_BADGE_MAP = {
    "brand": ("bg_selected", "brand_fg", "border_brand"), "count": ("bg_subtle", "text_secondary", "border"),
    "countActive": ("bg_selected", "brand_fg", "border_brand"), "board": ("status_success_bg", "status_success_fg", ""),
    "signal": ("status_info_bg", "status_info_fg", ""), "mask": ("status_warn_bg", "status_warn_fg", ""),
    "mirror": ("status_purple_bg", "status_purple_fg", ""), "warn": ("status_warn_bg", "status_warn_fg", "status_warn_border"),
    "danger": ("status_danger_bg", "status_danger_fg", "status_danger_border"),
    "neutral": ("bg_subtle", "text_secondary", "border"), "monoNeutral": ("bg_subtle", "text_secondary", "border"),
    "planned": ("bg_subtle", "text_muted", ""), "help": ("bg_subtle", "text_muted", "border"),
}


def _frame(parent: Optional[QWidget], prop: str, *, fixed_v: bool = False) -> QFrame:
    f = QFrame(parent)
    f.setProperty(prop, True)
    f.setAttribute(Qt.WA_StyledBackground, True)
    if fixed_v:
        f.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return f


def _make_anim(parent: QWidget, slot, duration: int = 140) -> QVariantAnimation:
    a = QVariantAnimation(parent)
    a.setDuration(duration)
    a.setEasingCurve(QEasingCurve.OutCubic)
    a.valueChanged.connect(slot)
    return a


def resolve_log_dir() -> str:
    for h in logging.getLogger("xytd_cam").handlers:
        if getattr(h, "directory", None):
            return str(h.directory)
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[3]
    return os.environ.get("XYTD_LOG_DIR", "").strip() or str(base / "logs")


class _StyledLabel(QLabel):
    """原生自绘语义标签：实时读 COLORS 渲染 role / badge / bannerTone，零 QSS 重排。"""
    def _sync_metrics(self) -> None:
        role, badge, tone = self.property("role") or "", self.property("badge") or "", self.property("bannerTone") or ""
        f = QFont(FONTS.mono if (role in ("mono", "monoSmall") or badge in ("brand", "count", "countActive", "monoNeutral")) else FONTS.ui)
        f.setPixelSize(
            FONTS.brand_size if role == "brandTitle" else FONTS.title_size if role == "pageTitle" else
            FONTS.section_size if role in ("sectionTitle", "accentTitle") else 11 if badge == "help" else
            (FONTS.small_size if (role in ("muted", "secondary", "monoSmall") or badge or tone) else FONTS.body_size)
        )
        f.setWeight(QFont.Bold if (role in ("brandTitle", "pageTitle", "sectionTitle", "accentTitle") or badge == "help")
                    else (QFont.DemiBold if (badge in ("brand", "count", "countActive", "warn", "danger") or tone) else QFont.Normal))
        self.setFont(f)
        if badge and badge != "help":
            self.setContentsMargins(8, 2, 8, 2)

    def paintEvent(self, event) -> None:
        if self.pixmap() is not None and not self.pixmap().isNull():
            return super().paintEvent(event)
        c, role, badge, tone = get_theme_colors(), self.property("role") or "", self.property("badge") or "", self.property("bannerTone") or ""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        fg, spec = None, _BADGE_MAP.get(badge)
        if spec:
            bg, fg, bd = getattr(c, spec[0]), getattr(c, spec[1]), (getattr(c, spec[2]) if spec[2] else "")
            p.setPen(QPen(QColor(bd), 1.0) if bd else Qt.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), 9.0 if badge == "help" else float(RADII.badge), 9.0 if badge == "help" else float(RADII.badge))
        fg = (getattr(c, f"status_{tone}_fg", c.status_info_fg) if tone else fg if fg is not None else
              c.text_muted if role in ("muted", "monoSmall") else c.text_secondary if role == "secondary" else
              c.brand_fg if role == "accentTitle" else c.text_primary)
        p.setPen(QColor(fg))
        p.setFont(self.font())
        p.drawText(self.contentsRect(), int(self.alignment()) | (Qt.TextWordWrap if self.wordWrap() else 0), self.text())
        p.end()


def repolish(widget: QWidget, **props: object) -> None:
    for k, v in props.items():
        if widget.property(k) != v:
            widget.setProperty(k, v)
    if isinstance(widget, _StyledLabel):
        widget._sync_metrics()
    widget.update()


def make_label(text: str, parent: Optional[QWidget] = None, *, role: str = "", badge: str = "", wrap: bool = False, tooltip: str = "", selectable: bool = False) -> QLabel:
    lbl = _StyledLabel(text, parent)
    role and lbl.setProperty("role", role)
    badge and lbl.setProperty("badge", badge)
    wrap and lbl.setWordWrap(True)
    tooltip and lbl.setToolTip(tooltip)
    selectable and lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
    lbl._sync_metrics()
    return lbl


def make_btn(text: str, parent: Optional[QWidget] = None, *, variant: str = "", clicked=None, tooltip: str = "", checkable: bool = False) -> QPushButton:
    btn = QPushButton(text, parent)
    variant and btn.setProperty("variant", variant)
    btn.setCursor(QCursor(Qt.PointingHandCursor))
    tooltip and btn.setToolTip(tooltip)
    checkable and btn.setCheckable(True)
    clicked is not None and btn.clicked.connect(clicked)
    return btn


def _pack(lay, items, spacing: int, margins) -> Any:
    lay.setSpacing(spacing)
    if margins is not None:
        lay.setContentsMargins(*((margins,) * 4 if isinstance(margins, int) else margins))
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, tuple):
            w, st, align = it[0], it[1], (it[2] if len(it) > 2 else Qt.Alignment())
            (lay.addLayout(w, st) if hasattr(w, "addWidget") else (lay.addWidget(w, st, align) if align else lay.addWidget(w, st)))
        else:
            (lay.addLayout if hasattr(it, "addWidget") else lay.addWidget)(it)
    return lay


hbox = lambda *items, spacing=SPACING.sm, margins=None, parent=None: _pack(QHBoxLayout(parent) if parent is not None else QHBoxLayout(), items, spacing, margins)
vbox = lambda *items, spacing=SPACING.sm, margins=None, parent=None: _pack(QVBoxLayout(parent) if parent is not None else QVBoxLayout(), items, spacing, margins)


def clear_layout(layout) -> None:
    while layout.count():
        w = layout.takeAt(0).widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


def make_card(parent: Optional[QWidget] = None, *, margin: int = SPACING.md, spacing: int = SPACING.sm, prop: str = "card") -> Tuple[QFrame, QVBoxLayout]:
    card = _frame(parent, prop)
    return card, vbox(spacing=spacing, margins=margin, parent=card)


def make_rule_row(parent: QWidget, *items, min_h: int = 0, margins=(SPACING.md, 6, SPACING.md, 6), spacing: int = SPACING.sm) -> QFrame:
    rf = _frame(parent, "ruleBox", fixed_v=True)
    min_h and rf.setMinimumHeight(min_h)
    hbox(*items, spacing=spacing, margins=margins, parent=rf)
    return rf


def make_readonly_list(parent: QWidget, *, horizontal_off: bool = True, step_px: int = 38) -> QListWidget:
    lw = QListWidget(parent)
    lw.setSelectionMode(QListWidget.NoSelection)
    lw.setFocusPolicy(Qt.NoFocus)
    lw.setVerticalScrollMode(QListWidget.ScrollPerPixel)
    horizontal_off and lw.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    install_smooth_scroll(lw, step_px=step_px)
    return lw


def make_custom_header(parent: QWidget, title: str, subtitle: str, *right_items, logo_size: int = 30) -> QFrame:
    card = _frame(parent, "headerCard", fixed_v=True)
    pix = load_logo_pixmap(logo_size)
    logo = []
    if pix is not None:
        w = QLabel(card)
        w.setPixmap(pix)
        logo.append(w)
    hbox(*logo, vbox(make_label(title, card, role="pageTitle"), make_label(subtitle, card, role="muted"), spacing=2), None, *right_items, margins=(SPACING.md, 10, SPACING.md, 10), parent=card)
    return card


def form_row(parent: QWidget, label: str, *widgets: QWidget, label_width: int = 0, role: str = "secondary", spacing: int = SPACING.sm, stretches: Sequence[int] = ()) -> QHBoxLayout:
    lbl = make_label(label, parent, role=role)
    label_width and lbl.setFixedWidth(label_width)
    return hbox(lbl, *((w, stretches[i] if i < len(stretches) else (1 if len(widgets) == 1 else 0)) for i, w in enumerate(widgets)), spacing=spacing)


class _HoverMixin:
    enterEvent = lambda self, e: (setattr(self, "_hovered", True), self.update(), super(_HoverMixin, self).enterEvent(e))[2]
    leaveEvent = lambda self, e: (setattr(self, "_hovered", False), self.update(), super(_HoverMixin, self).leaveEvent(e))[2]


class CopyButton(QPushButton):
    def __init__(self, title: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(title, parent)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self._reset = QTimer(self)
        self._reset.setSingleShot(True)
        self._reset.timeout.connect(lambda: self.setText(title))

    def copy(self, text: str) -> None:
        QApplication.clipboard().setText(text)
        self.setText("已复制 ✓")
        self._reset.start(1500)


class _ErrorDialog(QDialog):
    def __init__(self, parent: Optional[QWidget], title: str, message: str) -> None:
        super().__init__(parent)
        self._title_text, self._message_text = title, message
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setProperty("canvas", True)
        self.setMinimumWidth(420)
        self.setMaximumWidth(620)
        apply_window_theme(self)
        card = _frame(self, "card")
        icon = QLabel(card)
        icon.setFixedSize(32, 32)
        icon.setAlignment(Qt.AlignCenter)
        icon.setStyleSheet(f"background:{COLORS.status_danger_bg};border:1px solid {COLORS.status_danger_border};border-radius:16px;")
        icon.setPixmap(render_vector_pixmap("error", 18, COLORS.status_danger_fg, stroke_width=1.8))
        head = make_label(title, card, role="sectionTitle")
        head.setProperty("bannerTone", "danger")
        hbox((icon, 0, Qt.AlignTop), (vbox(head, make_label(message, card, wrap=True, selectable=True), spacing=4), 1), spacing=SPACING.md, margins=SPACING.md, parent=card)
        self.btn_copy = CopyButton("复制报错", self)
        self.btn_copy.clicked.connect(lambda: self.btn_copy.copy(f"{self._title_text}\n{self._message_text}"))
        self.btn_log = make_btn("打开日志目录", self, clicked=self._on_open_logs)
        self.btn_close = make_btn("关闭", self, variant="primary", clicked=self.accept)
        self.btn_close.setDefault(True)
        vbox(card, hbox(self.btn_copy, self.btn_log, None, self.btn_close), spacing=SPACING.md, margins=SPACING.md, parent=self)
        self.adjustSize()

    buttons = lambda self: [self.btn_copy, self.btn_log, self.btn_close]

    def _on_open_logs(self) -> None:
        d = resolve_log_dir()
        os.makedirs(d, exist_ok=True)
        open_in_explorer(d)


build_error_dialog = lambda parent, title, message: _ErrorDialog(parent, title, message)
show_error_dialog = lambda parent, title, message: _ErrorDialog(parent, title, message).exec_()
is_solder_mask_layer = lambda layer: True if (getattr(layer, "name", "") or "").strip().lower() in _MASK_NAMES else (False if (getattr(layer, "name", "") or "").strip().lower() in _EMI_NAMES else (getattr(layer, "layer_type", "") or "").strip().lower() == "solder_mask")
is_bottom_layer = lambda layer: (getattr(layer, "side", "") or "").strip().lower() == "bottom" or (getattr(layer, "name", "") or "").strip().lower() in _BOTTOM_NAMES


def make_help_badge(tooltip: str, parent: Optional[QWidget] = None) -> QLabel:
    b = make_label("?", parent, badge="help", tooltip=tooltip)
    b.setFixedSize(18, 18)
    b.setAlignment(Qt.AlignCenter)
    b.setCursor(QCursor(Qt.WhatsThisCursor))
    return b


def make_layer_type_badge(layer_type: str, parent: Optional[QWidget] = None, *, layer_name: str = "") -> Optional[QLabel]:
    info = LAYER_NAME_BADGES.get((layer_name or "").strip().lower()) or LAYER_TYPE_BADGES.get((layer_type or "").strip().lower())
    return make_label(info[0], parent, badge=info[1]) if info else None


def make_scale_spin(parent: Optional[QWidget], *, low: float = 0.9, high: float = 1.1, step: float = 0.0001, decimals: int = 4, default: float = 1.0) -> QDoubleSpinBox:
    s = QDoubleSpinBox(parent)
    s.setDecimals(decimals)
    s.setRange(low, high)
    s.setSingleStep(step)
    s.setValue(default)
    return s


class StatusBanner(QFrame):
    def __init__(self, parent: Optional[QWidget] = None, text: str = "", level: str = "info") -> None:
        super().__init__(parent)
        self.setObjectName("statusBanner")
        self.level = level or "info"
        self.label = make_label(text, self, wrap=True)
        self.label.setProperty("bannerTone", self.level)
        hbox((self.label, 1), margins=(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm), parent=self)
        if not text:
            self.hide()

    def set_banner(self, level: str, text: str) -> None:
        self.level = level or "info"
        self.label.setText(text)
        repolish(self.label, bannerTone=self.level)
        self.setVisible(bool(text))
        self.update()

    refresh = lambda self, *_: self.update()

    def paintEvent(self, _event) -> None:
        tone = f"status_{self.level}"
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(getattr(COLORS, tone + "_border", COLORS.status_info_border)), 1.0))
        p.setBrush(QColor(getattr(COLORS, tone + "_bg", COLORS.status_info_bg)))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), RADII.control, RADII.control)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(getattr(COLORS, tone + "_fg", COLORS.status_info_fg)))
        p.drawRoundedRect(QRectF(0.5, 1.5, SPACING.xs, max(2.0, self.height() - 3.0)), 2.0, 2.0)
        p.end()


class LayerSelectCard(QFrame):
    def __init__(self, parent: QWidget, title: str, actions=(), *, search: bool = False,
                 empty: str = "", help_text: str = "", warning: str = "") -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.search: Optional[QLineEdit] = None
        self.empty: Optional[QLabel] = None
        self.buttons: List[QPushButton] = []
        self.items: List[Tuple[str, QListWidgetItem]] = []
        top_items: List[Any] = [make_label(title, self, role="sectionTitle")]
        if help_text:
            self.help_badge = make_help_badge(help_text, self)
            top_items.append((self.help_badge, 0, Qt.AlignVCenter))
        if warning:
            self.warning = make_label("不可撤销", self, badge="warn", tooltip=warning)
            top_items.append((self.warning, 0, Qt.AlignVCenter))
        self.count = make_label("", self, badge="count")
        rows: List[Any] = [hbox(*top_items, None, (self.count, 0, Qt.AlignVCenter))]
        if search or actions:
            bar_items: List[Any] = []
            if search:
                self.search = QLineEdit(self)
                self.search.setPlaceholderText("筛选层名…")
                self.search.setClearButtonEnabled(True)
                self.search.textChanged.connect(self.filter_rows)
                bar_items.append((self.search, 1))
            for lbl, fn in actions:
                btn = make_btn(lbl, self, variant="pill", clicked=fn)
                self.buttons.append(btn)
                bar_items.append(btn)
            if not search:
                bar_items.append(None)
            rows.append(hbox(*bar_items))
        self.layers = make_readonly_list(self, horizontal_off=not search)
        rows.append((self.layers, 1 if empty else 0))
        if empty:
            self.empty = make_label(empty, self, role="muted", wrap=True)
            self.empty.setAlignment(Qt.AlignCenter)
            self.empty.hide()
            rows.append((self.empty, 1))
        vbox(*rows, margins=SPACING.md, parent=self)

    def populate(self, layers: Sequence[Any], factory: Callable[[Any], QWidget]) -> dict:
        self.layers.clear()
        self.items, rows = [], {}
        for layer in layers:
            name = layer if isinstance(layer, str) else layer.name
            row = rows[name] = factory(layer)
            item = QListWidgetItem(self.layers)
            hint = row.sizeHint()
            item.setSizeHint(hint if self.search is not None else QSize(0, hint.height()))
            self.layers.setItemWidget(item, row)
            self.items.append((name.lower(), item))
        self.filter_rows(self.search.text() if self.search is not None else "")
        return rows

    def filter_rows(self, text: str) -> None:
        kw, found = (text or "").strip().lower(), False
        for name, item in self.items:
            vis = kw in name
            item.isHidden() == vis and item.setHidden(not vis)
            found |= vis
        self.layers.setVisible(found)
        self.empty is not None and self.empty.setVisible(not found)

    set_enabled = lambda self, enabled: [w.setEnabled(enabled) for w in (self.layers, self.search, *self.buttons) if w is not None]
    insert_hint = lambda self, hint: self.layout().insertWidget(self.layout().indexOf(self.layers), hint)


class LayerSelectRow(_HoverMixin, QFrame):
    """自绘背景、松绿指示条与复选框的共享选层行。"""

    def __init__(self, parent: Optional[QWidget], name: str, checked: bool, on_click, object_name: str) -> None:
        super().__init__(parent)
        self.name, self._on_click, self._checked, self._hovered = name, on_click, bool(checked), False
        self.setObjectName(object_name)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setMinimumHeight(30)
        hbox((make_label(name, self, role="mono"), 1), margins=(SPACING.sm + 28, SPACING.xs, SPACING.sm, SPACING.xs), parent=self)

    is_checked = lambda self: self._checked
    _refresh = lambda self: self.update()

    def set_checked(self, checked: bool) -> None:
        if self._checked != bool(checked):
            self._checked = bool(checked)
            self._refresh()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        if self._checked or self._hovered:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(COLORS.bg_selected if self._checked else COLORS.bg_hover))
            p.drawRoundedRect(self.rect(), RADII.badge, RADII.badge)
            p.setBrush(QColor(COLORS.brand_primary if self._checked else COLORS.border_brand))
            bar_h = SPACING.md + SPACING.sm
            p.drawRoundedRect(QRectF(SPACING.sm, (self.height() - bar_h) / 2.0, SPACING.xs - 1, bar_h), 2.0, 2.0)
        box = QRectF(SPACING.sm + 8.5, (self.height() - 18.0) / 2.0 + 0.5, 17.0, 17.0)
        p.setPen(QPen(QColor(COLORS.brand_primary if self._checked else COLORS.border_strong), 1.0))
        p.setBrush(QColor(COLORS.brand_primary if self._checked else COLORS.bg_surface))
        p.drawRoundedRect(box, RADII.badge, RADII.badge)
        if self._checked:
            p.drawPixmap(int(box.x() + 2.5), int(box.y() + 2.5), render_vector_pixmap("check", 12, "#FFFFFF", stroke_width=2.2))
        p.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._on_click(self.name)
            event.accept()
        else:
            super().mousePressEvent(event)


class AnimatedSwitch(_HoverMixin, QWidget):
    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._checked, self._hovered, self._pos = bool(checked), False, 1.0 if checked else 0.0
        self.setFixedSize(38, 22)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self._anim = _make_anim(self, lambda v: (setattr(self, "_pos", float(v)), self.update()))

    is_checked = lambda self: self._checked

    def set_checked(self, checked: bool, *, animate: bool = True) -> None:
        if self._checked != bool(checked):
            self._checked, target = bool(checked), 1.0 if checked else 0.0
            self._anim.stop()
            if animate:
                self._anim.setStartValue(self._pos)
                self._anim.setEndValue(target)
                self._anim.start()
            else:
                self._pos = target
                self.update()

    def paintEvent(self, _event) -> None:
        p, w, h, en, t = QPainter(self), float(self.width()), float(self.height()), self.isEnabled(), max(0.0, min(1.0, self._pos))
        p.setRenderHint(QPainter.Antialiasing, True)
        off_c = QColor(COLORS.switch_off_hover if (self._hovered and en) else (COLORS.border_strong if en else COLORS.border))
        on_c = QColor(COLORS.brand_hover if (self._hovered and en) else (COLORS.brand_primary if en else COLORS.brand_disabled))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(*(int(a + (b - a) * t) for a, b in ((off_c.red(), on_c.red()), (off_c.green(), on_c.green()), (off_c.blue(), on_c.blue())))))
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), h / 2.0, h / 2.0)
        p.setPen(QPen(QColor(0, 0, 0, 38), 0.8))
        p.setBrush(QColor(COLORS.switch_knob))
        p.drawEllipse(QRectF(3.0 + (w - h) * t, 3.0, h - 6.0, h - 6.0))
        p.end()


class SegmentedControl(QFrame):
    changed = pyqtSignal(object)

    def __init__(self, items: Sequence[Tuple[str, Any]], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setProperty("segmentedShell", True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._items, self._index, self._pill_x, self._pill_w, self._pill_init = list(items), 0, 3.0, 0.0, False
        self._anim = _make_anim(self, lambda r: isinstance(r, QRectF) and (setattr(self, "_pill_x", r.x()), setattr(self, "_pill_w", r.width()), self.update()))
        self._buttons = [make_btn(lbl, self, variant="segment", clicked=lambda _c=False, i=idx: self.setCurrentIndex(i)) for idx, (lbl, _d) in enumerate(self._items)]
        hbox(*((b, 1) for b in self._buttons), spacing=3, margins=3, parent=self)
        self._sync_styles()

    def _target_rect(self) -> QRectF:
        g = self._buttons[self._index].geometry() if 0 <= self._index < len(self._buttons) else None
        return QRectF(g) if g is not None and g.width() > 0 else QRectF()

    def _sync_pill(self, *, animate: bool) -> None:
        t = self._target_rect()
        if t.width() <= 0:
            return
        self._anim.stop()
        if not animate or not self._pill_init:
            self._pill_x, self._pill_w, self._pill_init = t.x(), t.width(), True
            return self.update()
        self._anim.setStartValue(QRectF(self._pill_x, t.y(), self._pill_w or t.width(), t.height()))
        self._anim.setEndValue(t)
        self._anim.start()

    resizeEvent = lambda self, e: (super(SegmentedControl, self).resizeEvent(e), self._sync_pill(animate=False))[0]
    showEvent = lambda self, e: (super(SegmentedControl, self).showEvent(e), self._sync_pill(animate=False))[0]
    currentIndex = lambda self: self._index
    currentData = lambda self: self._items[self._index][1] if 0 <= self._index < len(self._items) else None
    _sync_styles = lambda self: [repolish(b, active="true" if i == self._index else "false") for i, b in enumerate(self._buttons)]

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        t = self._target_rect()
        if t.width() <= 0:
            return
        if not self._pill_init:
            self._pill_x, self._pill_w, self._pill_init = t.x(), t.width(), True
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(COLORS.border_brand if self.isEnabled() else COLORS.border), 1.0))
        p.setBrush(QColor(COLORS.bg_surface if self.isEnabled() else COLORS.bg_canvas))
        p.drawRoundedRect(QRectF(self._pill_x + 0.5, t.y() + 0.5, max(0.0, self._pill_w - 1.0), max(0.0, t.height() - 1.0)), 7.0, 7.0)
        p.end()

    def setItemText(self, idx: int, text: str) -> None:
        if 0 <= idx < len(self._buttons):
            self._items[idx] = (text, self._items[idx][1])
            self._buttons[idx].setText(text)

    def setCurrentIndex(self, idx: int, *, animate: bool = True, emit_signal: bool = True) -> None:
        if 0 <= idx < len(self._items) and idx != self._index:
            self._index = idx
            self._sync_styles()
            self._sync_pill(animate=animate and self.isVisible())
            emit_signal and self.changed.emit(self._items[idx][1])

    def setCurrentData(self, value: Any, *, animate: bool = True, emit_signal: bool = True) -> None:
        for i, (_l, d) in enumerate(self._items):
            if d == value:
                return self.setCurrentIndex(i, animate=animate, emit_signal=emit_signal)

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        for b in self._buttons:
            b.setEnabled(enabled)
        self.update()


class ToggleOptionRow(_HoverMixin, QFrame):
    def __init__(self, title: str, subtitle: str = "", *, checked: bool = False, tooltip: str = "",
                 on_change: Optional[Callable[[bool], None]] = None, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._checked, self._enabled, self._hovered, self._on_change = bool(checked), True, False, on_change
        self.setObjectName("toggleOpt")
        self.setFocusPolicy(Qt.TabFocus)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.setMinimumHeight(40)
        if tooltip:
            self.setToolTip(tooltip)
        self._title = make_label(title, self, role="sectionTitle")
        self._sub = make_label(subtitle, self, role="muted") if subtitle else None
        self._switch = self._box = AnimatedSwitch(checked=checked, parent=self)
        hbox((vbox(self._title, *([self._sub] if self._sub else []), spacing=2), 1),
             (self._switch, 0, Qt.AlignVCenter), margins=(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm), parent=self)

    is_checked = lambda self: self._checked

    def set_checked(self, checked: bool) -> None:
        if self._checked != bool(checked):
            self._checked = bool(checked)
            self._switch.set_checked(self._checked, animate=True)
            self.update()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        cur = QCursor(Qt.PointingHandCursor if self._enabled else Qt.ArrowCursor)
        for w in (self, self._switch):
            w.setEnabled(self._enabled)
            w.setCursor(cur)
        repolish(self._title, role="sectionTitle" if self._enabled else "muted")
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        bg, bd, pw = ((COLORS.bg_canvas, COLORS.border, 1.0) if not self._enabled else
                      ((COLORS.bg_selected if self._checked else COLORS.bg_canvas), COLORS.brand_primary, 2.0) if self.hasFocus() else
                      (COLORS.bg_selected, COLORS.brand_primary if self._hovered else COLORS.border_brand, 1.0) if self._checked else
                      (COLORS.bg_hover, COLORS.border_strong, 1.0) if self._hovered else (COLORS.bg_canvas, COLORS.border, 1.0))
        p.setPen(QPen(QColor(bd), pw))
        p.setBrush(QColor(bg))
        p.drawRoundedRect(QRectF(pw / 2, pw / 2, self.width() - pw, self.height() - pw), RADII.control, RADII.control)
        p.end()

    def _trigger(self) -> None:
        if self._enabled:
            self._checked = not self._checked
            self._switch.set_checked(self._checked, animate=True)
            self.update()
            if self._on_change:
                self._on_change(self._checked)

    keyPressEvent = lambda self, e: (self._trigger(), e.accept())[0] if (self._enabled and e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter)) else super(ToggleOptionRow, self).keyPressEvent(e)
    mousePressEvent = lambda self, e: (self._trigger(), e.accept())[0] if (self._enabled and e.button() == Qt.LeftButton) else super(ToggleOptionRow, self).mousePressEvent(e)


class _AsyncTaskBridge(QObject):
    completed = pyqtSignal(object, object)


class BaseToolDialog(QDialog):
    window_closed = pyqtSignal()

    def __init__(self, window_title: str, parent: Optional[QWidget] = None, *, version: Optional[str] = None) -> None:
        super().__init__(parent)
        self._busy = self._pinned = self._brought_once = self._closed = False
        self._last_result_path, self._pending_tasks = "", 0
        self._task_bridges: Set[_AsyncTaskBridge] = set()
        self.btn_refresh = self.step_combo = self._header_job_badge = None
        self.setWindowTitle(f"{window_title} {version or APP_VERSION} - {BRAND_NAME}")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        apply_window_theme(self)
        get_theme_manager().theme_changed.connect(self._on_theme_changed)

    dialog = property(lambda self: self)
    current_step = _current_step = lambda self: self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step
    _update_count = lambda self: self.update_layer_count(len(self._selected), len(self._layers))
    hide_result_banner = lambda self: self.result_card.setVisible(False) if hasattr(self, "result_card") else None
    show_error = lambda self, title, message: show_error_dialog(self, title, message)
    on_theme_changed = lambda self, _theme: None

    def show_modal(self) -> int:
        self.show()
        bring_to_front(self, keep_on_top=False)
        return self.exec_()

    def bind_layer_card(self, title: str, actions=(), **kw) -> LayerSelectCard:
        card = self._layer_card = LayerSelectCard(self, title, actions, **kw)
        self.count_label, self.layer_list, self.empty_label, self._filter_btns = card.count, card.layers, card.empty, card.buttons
        for src, dst in (("search", "search_input"), ("help_badge", "help_badge"), ("warning", "warn_label")):
            getattr(card, src, None) is not None and setattr(self, dst, getattr(card, src))
        return card

    def toggle_layer_item(self, name: str, rows: dict, *, after=None, hide_result: bool = False) -> None:
        if self._busy:
            return
        hide_result and self.hide_result_banner()
        self._selected.symmetric_difference_update({name})
        name in rows and rows[name].set_checked(name in self._selected)
        (after or self._update_count)()

    def apply_layer_selection(self, layers: Sequence[Any], predicate: Callable[[Any], bool], rows: dict, *, after=None, hide_result: bool = False) -> None:
        if self._busy:
            return
        hide_result and self.hide_result_banner()
        self._selected = {(l if isinstance(l, str) else l.name) for l in layers if predicate(l)}
        for name, row in rows.items():
            row.set_checked(name in self._selected)
        (after or self._update_count)()

    def update_layer_count(self, count: int, total: int, *, label: Optional[QLabel] = None, btn: Optional[QPushButton] = None) -> None:
        lbl = label or getattr(self, "count_label", None)
        if lbl is not None:
            lbl.setText(f"已选 {count} / {total}")
            repolish(lbl, badge="countActive" if count else "count")
        if not self._busy:
            target = btn or getattr(self, "btn_ok", None)
            target is not None and target.setEnabled(count > 0)
            hasattr(self, "status_label") and self.status_label.clear()

    def set_busy_controls(self, busy: bool, *controls: object) -> None:
        self._busy = busy
        for ctrl in controls:
            ctrl is not None and (ctrl.set_enabled if hasattr(ctrl, "set_enabled") else ctrl.setEnabled)(not busy)

    def set_busy_footer(self, busy: bool, ok_text: str, busy_text: str, ok_enabled: bool, status: str = "", *controls: object,
                        default_busy_status: str = "处理中…") -> None:
        self.set_busy_controls(busy, *controls)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(ok_enabled)
            self.btn_ok.setText(busy_text if busy else ok_text)
        self.status_label.setText(status or (default_busy_status if busy else ""))
        QApplication.processEvents()

    def exec_service(self, busy_text: str, fn: Callable[[], Any], on_ok: Callable[[Any], None], *, err_title: str = "执行失败", err_status: str = "执行失败") -> None:
        self._set_busy(True, busy_text)
        self.run_async(fn, on_success=on_ok, on_error=lambda exc: (self._set_busy(False, err_status), self.show_error(err_title, str(exc))))

    def exec_export(self, busy_text: str, fn: Callable[[], Any], on_success_banner: Callable[[Any], Tuple[str, str]], *,
                    err_title: str = "导出失败", default_err: str = "导出失败。") -> None:
        self.hide_result_banner()
        self.exec_service(
            busy_text, fn,
            lambda res: (self._set_busy(False, res.message or "导出完成"), self.show_result_banner(*on_success_banner(res)) if res.ok else self.show_error(err_title, res.message or default_err)),
            err_title=err_title, err_status=err_title,
        )

    def require_output_dir(self, hint: str) -> Optional[str]:
        out = self.dir_card.output_dir()
        if not out:
            QMessageBox.warning(self, "提示", hint)
            return None
        self.dir_card.remember_current_dir()
        return out

    def reload_step_context(self, step: Optional[str], message: str, on_loaded: Callable[[Any], None]) -> None:
        prev_job, prev_step = self._context.job, self.current_step()
        self._set_busy(True, message)

        def loaded(ctx: Any) -> None:
            self._context = ctx
            self.update_header_job(ctx.job)
            target = ({n.strip().lower(): n.strip() for n in ctx.steps if n.strip()}.get(prev_step.lower(), ctx.step)
                      if (not step and prev_job and prev_job.strip().lower() == ctx.job.strip().lower()) else ctx.step)
            self.sync_step_combo(self.step_combo, ctx.steps, target)
            self._set_busy(False, "")
            on_loaded(ctx)

        self.run_async(lambda: self._service.load_context(step) if step else self._service.load_context(),
                       on_success=loaded, on_error=lambda exc: self._set_busy(False, f"刷新失败：{exc}"))

    def open_modeless(self) -> "BaseToolDialog":
        self._closed = False
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        self.setWindowFlag(Qt.Window, True)
        self.show()
        self.raise_()
        self.activateWindow()
        bring_to_front(self, keep_on_top=self._pinned)
        return self

    def run_async(self, fn: Callable[[], Any], *, on_success=None, on_error=None, on_finally=None) -> None:
        bridge = _AsyncTaskBridge(self)
        self._task_bridges.add(bridge)
        self._pending_tasks += 1

        def _finish(res: Any, exc: Any) -> None:
            self._task_bridges.discard(bridge)
            bridge.deleteLater()
            self._pending_tasks = max(0, self._pending_tasks - 1)
            if self._closed:
                return
            try:
                (on_error and on_error(exc)) if exc is not None else (on_success and on_success(res))
            finally:
                (not self._closed) and on_finally and on_finally()

        bridge.completed.connect(_finish, Qt.QueuedConnection)

        def _worker() -> None:
            try:
                bridge.completed.emit(fn(), None)
            except Exception as exc:  # pragma: no cover
                bridge.completed.emit(None, exc)

        threading.Thread(target=_worker, daemon=True).start()

    def wait_for_idle(self, timeout_ms: int = 5000) -> bool:
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while self._pending_tasks > 0 and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        QApplication.processEvents()
        return self._pending_tasks == 0

    _on_theme_changed = lambda self, theme: (not self._closed) and (self.on_theme_changed(theme), self.update())
    update_header_job = lambda self, job: (self._header_job_badge is not None and job) and self._header_job_badge.setText(f"JOB: {job.upper()}")

    def _build_header_card(self, title: str, subtitle: str, job: str, *, step: str = "", steps: Sequence[str] = (),
                           on_step_changed=None, on_refresh=None) -> Tuple[QFrame, Optional[QComboBox]]:
        self._header_job_badge = make_label(f"JOB: {job.upper()}", self, badge="brand")
        right: List[Any] = [(self._header_job_badge, 0, Qt.AlignVCenter)]
        step_combo: Optional[QComboBox] = None
        if steps or on_step_changed is not None:
            step_combo = QComboBox(self)
            self.sync_step_combo(step_combo, steps, step)
            step_combo.setMinimumWidth(92)
            if on_step_changed is not None:
                step_combo.currentTextChanged.connect(on_step_changed)
            right.extend(((make_label("STEP:", self, role="secondary"), 0, Qt.AlignVCenter), (step_combo, 0, Qt.AlignVCenter)))
        elif step:
            right.append((make_label(f"STEP: {step.upper()}", self, badge="brand"), 0, Qt.AlignVCenter))
        if on_refresh is not None:
            self.btn_refresh = make_btn("刷新", self, variant="pin", clicked=on_refresh, tooltip="从 Genesis 重新读取最新工单、图层与选区状态")
            right.append((self.btn_refresh, 0, Qt.AlignVCenter))
        self.btn_pin = make_btn("置顶", self, variant="pin", checkable=True, tooltip="开启后窗口保持在 Genesis 上方")
        self.btn_pin.toggled.connect(self._on_toggle_pin)
        right.append((self.btn_pin, 0, Qt.AlignVCenter))
        card = make_custom_header(self, title, subtitle, *right, logo_size=28)
        sub = card.findChildren(_StyledLabel)[1]
        sub.setVisible(bool(subtitle.strip()))
        self._header_subtitle_label = sub
        return card, step_combo

    @staticmethod
    def sync_step_combo(step_combo: Optional[QComboBox], steps: Sequence[str], target_step: str) -> None:
        if step_combo is None:
            return
        items = [n for n in steps if n] or ([target_step] if target_step else [])
        if target_step and target_step not in items:
            items.insert(0, target_step)
        step_combo.blockSignals(True)
        try:
            step_combo.clear()
            step_combo.addItems(items)
            if target_step in items:
                step_combo.setCurrentText(target_step)
        finally:
            step_combo.blockSignals(False)

    def _build_result_banner(self) -> QFrame:
        self.result_card = _frame(self, "resultBanner")
        self.result_card.setVisible(False)
        self.result_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.result_text = make_label("", self.result_card, wrap=True)
        self.result_text.setProperty("bannerTone", "success")
        self.btn_open_result = make_btn("打开目录", self.result_card, clicked=lambda: open_in_explorer(self._last_result_path))
        hbox((self.result_text, 1), self.btn_open_result, margins=(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm), parent=self.result_card)
        return self.result_card

    def show_result_banner(self, text: str, open_path: str) -> None:
        self._last_result_path = open_path
        self.result_text.setText(text)
        self.result_card.setVisible(True)

    def _build_footer(self, ok_text: str, *, cancel_text: str = "关闭", on_ok=None, on_cancel=None, show_ok: bool = True) -> QHBoxLayout:
        self.status_label = make_label("", self, role="secondary")
        self.btn_cancel = make_btn(cancel_text, self, clicked=on_cancel or self._on_cancel)
        self.btn_ok = make_btn(ok_text, self, variant="primary", clicked=on_ok) if show_ok else None
        self.btn_ok is not None and self.btn_ok.setDefault(True)
        return hbox(self.status_label, None, self.btn_cancel, *([self.btn_ok] if self.btn_ok is not None else []))

    def bind_standard_shortcuts(self, on_confirm=None, on_cancel=None) -> None:
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=on_cancel or self._on_cancel)
        for seq in (("Ctrl+Return", "Ctrl+Enter") if on_confirm is not None else ()):
            QShortcut(QKeySequence(seq), self, activated=on_confirm)

    def finish_tool(self, on_confirm, preferred_w: int, preferred_h: int = 0, **kw) -> None:
        self.bind_standard_shortcuts(on_confirm=on_confirm)
        self.finalize_window(preferred_w, preferred_h, **kw)

    def fit_height(self, min_w: int) -> None:
        self.layout() and self.layout().activate()
        self.resize(max(self.width(), min_w), self.sizeHint().height())

    def finalize_window(self, preferred_w: int, preferred_h: int = 0, *, min_w: int = 480, min_h: int = 0, auto_height: bool = False) -> None:
        scr = QApplication.primaryScreen()
        geo = scr.availableGeometry() if scr is not None else None
        max_w = max(min_w, geo.width() - 64) if geo else max(min_w, preferred_w)
        max_h = max(320, int(geo.height() * 0.88)) if geo else max(480, preferred_h or 640)
        self.ensurePolished()
        w = min(max(preferred_w, self.minimumSizeHint().width()), max_w)
        self.setMinimumWidth(min(min_w, w))
        if auto_height:
            self.resize(w, 100)
            self.layout() and self.layout().activate()
            h = min(max(max(self.sizeHint().height(), self.minimumSizeHint().height()) + SPACING.sm, min_h), max_h)
            self.setMinimumHeight(min(h, max_h))
        else:
            h = min(max(preferred_h or 600, self.minimumSizeHint().height() + SPACING.sm), max_h)
            self.setMinimumHeight(min(min_h or 480, h))
        self.resize(w, h)
        geo and self.move(geo.x() + max(0, (geo.width() - self.width()) // 2), geo.y() + max(0, (geo.height() - self.height()) // 2))

    def _on_toggle_pin(self, checked: bool) -> None:
        self._pinned = checked
        set_window_topmost(self, checked)

    def _cleanup_on_close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
            except (TypeError, RuntimeError):
                pass
            self.window_closed.emit()

    def _guard_busy_close(self) -> bool:
        if self._busy or self._pending_tasks > 0:
            hasattr(self, "status_label") and self.status_label.setText("任务正在执行中，请稍候完成后再关闭")
            return True
        return False

    _on_cancel = lambda self: None if self._guard_busy_close() else self.close()
    done = lambda self, result: None if self._guard_busy_close() else (self._cleanup_on_close(), super(BaseToolDialog, self).done(result))[1]
    closeEvent = lambda self, event: event.ignore() if self._guard_busy_close() else (self._cleanup_on_close(), super(BaseToolDialog, self).closeEvent(event))[1]

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._brought_once:
            self._brought_once = True
            QTimer.singleShot(0, lambda: self.isVisible() and bring_to_front(self, keep_on_top=self._pinned))
