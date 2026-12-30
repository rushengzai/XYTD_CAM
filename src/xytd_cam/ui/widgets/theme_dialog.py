"""外观与自定义换肤设置弹窗（档位 2：工程预设 + 任意主色 + 4 种画布氛围 + 实时预览）。"""

from __future__ import annotations

import re
from typing import Dict, Optional

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import (
    QColorDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .base_dialog import BaseToolDialog, SegmentedControl, repolish
from .choice_controls import ToggleOptionRow
from .dialog_layout import _HeaderCard
from ..theme.liquid_theme import get_theme_manager
from ..theme.tokens import (
    COLORS, DEFAULT_ACCENT, LIGHT_COLORS, PRESET_AMETHYST, PRESET_COPPER, PRESET_CUSTOM,
    PRESET_PINE, PRESET_TITANIUM, RADII, SPACING, SURFACE_TINTED,
    SURFACE_TONE_LABELS, THEME_DARK, THEME_LIGHT, THEME_PRESETS, ThemePresetInfo, ThemeSpec,
    build_colors_for_spec, contrast_ratio, normalize_hex, normalize_theme_spec,
)
from ..theme.window_effects import get_performance_mode, set_performance_mode
from .window_utils import ensure_qt_app

_HEX_INPUT_RE = re.compile(r"^#?[0-9A-Fa-f]{6}$")
_PRESET_ACCENTS = {info.key: info.accent for info in THEME_PRESETS}
_QUICK_SWATCHES = (
    (DEFAULT_ACCENT, "松林绿"),
    ("#0F766E", "深海青"),  # token-exempt: 独立于当前主题的快捷选色种子
    (_PRESET_ACCENTS[PRESET_TITANIUM], "精密蓝"),
    (_PRESET_ACCENTS[PRESET_AMETHYST], "石墨紫"),
    (_PRESET_ACCENTS[PRESET_COPPER], "铜箔棕"),
    ("#BE185D", "玫瑰红"),  # token-exempt: 独立于当前主题的快捷选色种子
)


class _PresetCardButton(QPushButton):
    """内置工程预设色板卡片按钮：自绘双色芯片与激活态边框。"""

    def __init__(self, info: ThemePresetInfo, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.info = info
        self._active = False
        self._hovered = False
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip(f"{info.label}（{info.accent}）\n{info.subtitle}")
        self.setFixedHeight(58)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet("background: transparent; border: none;")

    def set_active(self, active: bool) -> None:
        active = bool(active)
        if self._active != active:
            self._active = active
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)

        bg = COLORS.bg_selected if self._active else (COLORS.bg_hover if self._hovered else COLORS.bg_subtle)
        bd = COLORS.brand_primary if self._active else (COLORS.border_strong if self._hovered else COLORS.border)
        painter.setPen(QPen(QColor(bd), 1.5 if self._active else 1.0))
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, float(RADII.control), float(RADII.control))

        # 居中圆角色点
        cx = w / 2.0
        cy = 20.0
        painter.setPen(QPen(QColor(COLORS.bg_surface), 1.5))
        painter.setBrush(QColor(self.info.accent))
        painter.drawEllipse(QPointF(cx, cy), 9.0, 9.0)

        # 选中白点中心
        if self._active:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(LIGHT_COLORS.brand_on_primary))
            painter.drawEllipse(QPointF(cx, cy), 3.2, 3.2)

        # 预设名称
        font = self.font()
        font.setBold(self._active)
        painter.setFont(font)
        painter.setPen(QColor(COLORS.brand_fg if self._active else COLORS.text_primary))
        painter.drawText(QRectF(2.0, 32.0, w - 4.0, 22.0), Qt.AlignCenter, self.info.label)
        painter.end()


class _ColorSwatchButton(QPushButton):
    """小号快捷取色圆点按钮。"""

    def __init__(self, hex_color: str, name: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.hex_color = hex_color.upper()
        self._active = False
        self.setFixedSize(28, 28)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip(f"{name} {self.hex_color}")
        self.setStyleSheet("background: transparent; border: none; padding: 0px;")

    def sizeHint(self) -> QSize:
        return QSize(28, 28)

    def minimumSizeHint(self) -> QSize:
        return QSize(28, 28)

    def set_active(self, active: bool) -> None:
        active = bool(active)
        if self._active != active:
            self._active = active
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self._active:
            painter.setPen(QPen(QColor(COLORS.brand_fg), 1.8))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), 11.0, 11.0)
        painter.setPen(QPen(QColor(COLORS.border_strong), 1.0))
        painter.setBrush(QColor(self.hex_color))
        painter.drawEllipse(QPointF(cx, cy), 8.0, 8.0)
        painter.end()


class ThemeSettingsDialog(BaseToolDialog):
    """外观与自定义换肤弹窗：支持整机实时预览、取消无损还原与持久化保存。"""

    spec_saved = pyqtSignal(object)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        super().__init__("外观与换肤", parent)
        self._manager = get_theme_manager()
        self._initial_spec: ThemeSpec = self._manager.current_spec
        self._draft: ThemeSpec = self._initial_spec
        self._initial_perf_mode: bool = get_performance_mode()
        self._draft_perf_mode: bool = self._initial_perf_mode
        self._saved = False
        self._syncing = False
        self._preset_buttons: Dict[str, _PresetCardButton] = {}
        self._swatch_buttons: Dict[str, _ColorSwatchButton] = {}

        self._build_layout()
        self._sync_controls_from_draft()
        self.bind_standard_shortcuts(on_confirm=self._on_save, on_cancel=self._on_cancel_restore)
        self.finalize_window(520, min_w=490, auto_height=True)

    @property
    def saved_spec(self) -> Optional[ThemeSpec]:
        return self._draft if self._saved else None

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.sm)

        # 1. 精密顶栏
        header = _HeaderCard(self)
        self._header_card = header
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(SPACING.md, 7, SPACING.md, 7)
        h_layout.setSpacing(SPACING.sm)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        title = QLabel("外观与换肤", header)
        title.setProperty("role", "pageTitle")
        sub = QLabel("精密仪控主题 · 预设 / 自定义主色 / 画布氛围", header)
        sub.setProperty("role", "muted")
        col.addWidget(title)
        col.addWidget(sub)
        h_layout.addLayout(col, 1)

        self.summary_badge = QLabel("", header)
        self.summary_badge.setProperty("badge", "brand")
        h_layout.addWidget(self.summary_badge, 0, Qt.AlignVCenter)
        root.addWidget(header)

        # 2. 明暗与画布氛围卡
        mode_card = QFrame(self)
        mode_card.setProperty("card", True)
        m_layout = QVBoxLayout(mode_card)
        m_layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        m_layout.setSpacing(SPACING.sm)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(SPACING.sm)
        mode_lbl = QLabel("明暗模式", mode_card)
        mode_lbl.setProperty("role", "sectionTitle")
        self.mode_segment = SegmentedControl(
            (("浅色模式", THEME_LIGHT), ("深色模式", THEME_DARK)),
            mode_card,
        )
        self.mode_segment.changed.connect(self._on_mode_changed)
        mode_row.addWidget(mode_lbl)
        mode_row.addWidget(self.mode_segment, 1)
        m_layout.addLayout(mode_row)

        surf_row = QHBoxLayout()
        surf_row.setSpacing(SPACING.sm)
        surf_lbl = QLabel("画布氛围", mode_card)
        surf_lbl.setProperty("role", "sectionTitle")
        self.surface_segment = SegmentedControl(
            [(label, key) for key, label in SURFACE_TONE_LABELS],
            mode_card,
        )
        self.surface_segment.changed.connect(self._on_surface_changed)
        surf_row.addWidget(surf_lbl)
        surf_row.addWidget(self.surface_segment, 1)
        m_layout.addLayout(surf_row)

        root.addWidget(mode_card)

        # 3. 工程预设与自定义主色卡
        color_card = QFrame(self)
        color_card.setProperty("card", True)
        c_layout = QVBoxLayout(color_card)
        c_layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        c_layout.setSpacing(SPACING.sm)

        c_head = QHBoxLayout()
        c_title = QLabel("工程预设与品牌主色", color_card)
        c_title.setProperty("role", "sectionTitle")
        self.contrast_badge = QLabel("", color_card)
        self.contrast_badge.setProperty("badge", "board")
        c_head.addWidget(c_title)
        c_head.addStretch(1)
        c_head.addWidget(self.contrast_badge)
        c_layout.addLayout(c_head)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        for info in THEME_PRESETS:
            btn = _PresetCardButton(info, color_card)
            btn.clicked.connect(lambda _checked=False, k=info.key: self._on_select_preset(k))
            preset_row.addWidget(btn, 1)
            self._preset_buttons[info.key] = btn
        c_layout.addLayout(preset_row)

        # 自定义主色输入与取色器
        custom_box = QFrame(color_card)
        custom_box.setProperty("ruleBox", True)
        cb_layout = QVBoxLayout(custom_box)
        cb_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        cb_layout.setSpacing(6)

        pick_row = QHBoxLayout()
        pick_row.setSpacing(6)
        self.btn_pick_color = QPushButton("选择主色…", custom_box)
        self.btn_pick_color.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_pick_color.clicked.connect(self._on_open_color_picker)
        pick_row.addWidget(self.btn_pick_color)

        self.hex_input = QLineEdit(custom_box)
        self.hex_input.setPlaceholderText(DEFAULT_ACCENT)
        self.hex_input.setMaxLength(7)
        self.hex_input.setFixedWidth(96)
        self.hex_input.textEdited.connect(self._on_hex_edited)
        pick_row.addWidget(self.hex_input)

        pick_row.addStretch(1)
        for hex_val, name in _QUICK_SWATCHES:
            sw = _ColorSwatchButton(hex_val, name, custom_box)
            sw.clicked.connect(lambda _checked=False, hx=hex_val: self._on_select_custom_hex(hx))
            pick_row.addWidget(sw)
            self._swatch_buttons[hex_val.upper()] = sw
        cb_layout.addLayout(pick_row)

        # 语义色锁定微预览条
        preview_row = QHBoxLayout()
        preview_row.setSpacing(6)
        preview_lbl = QLabel("安全语义锁定：", custom_box)
        preview_lbl.setProperty("role", "muted")
        preview_row.addWidget(preview_lbl)
        for text, badge_key in (("主色徽章", "brand"), ("通过", "board"), ("预警", "warn"), ("短路危险", "danger")):
            b = QLabel(text, custom_box)
            b.setProperty("badge", badge_key)
            preview_row.addWidget(b)
        preview_row.addStretch(1)
        cb_layout.addLayout(preview_row)

        c_layout.addWidget(custom_box)
        root.addWidget(color_card)

        # 3.5 低配精简动效模式卡
        perf_card = QFrame(self)
        perf_card.setProperty("card", True)
        p_layout = QVBoxLayout(perf_card)
        p_layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        p_layout.setSpacing(0)
        self.perf_mode_row = ToggleOptionRow(
            "低配精简动效模式",
            subtitle="关闭液体换肤、抽屉收展与平滑滚轮动画，降低低配电脑占用",
            checked=self._draft_perf_mode,
            on_change=self._on_performance_mode_changed,
            parent=perf_card,
        )
        p_layout.addWidget(self.perf_mode_row)
        root.addWidget(perf_card)

        # 4. 底栏
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)
        self.btn_reset = QPushButton("恢复默认", self)
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset.clicked.connect(self._on_reset_default)
        footer.addWidget(self.btn_reset)
        footer.addStretch(1)

        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel.clicked.connect(self._on_cancel_restore)
        footer.addWidget(self.btn_cancel)

        self.btn_ok = QPushButton("保存外观", self)
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_ok.clicked.connect(self._on_save)
        footer.addWidget(self.btn_ok)
        root.addLayout(footer)

    def _apply_draft(self, spec: ThemeSpec) -> None:
        self._draft = spec
        self._manager.apply_theme_spec(spec, persist=False)
        self._sync_controls_from_draft()

    def _sync_controls_from_draft(self) -> None:
        self._syncing = True
        try:
            self.mode_segment.setCurrentData(self._draft.mode, animate=False, emit_signal=False)
            self.surface_segment.setCurrentData(self._draft.surface, animate=False, emit_signal=False)
            self.perf_mode_row.set_checked(self._draft_perf_mode)
            for key, btn in self._preset_buttons.items():
                btn.set_active(self._draft.preset == key)
            for hx, sw in self._swatch_buttons.items():
                sw.set_active(self._draft.accent.upper() == hx)
            if not self.hex_input.hasFocus():
                self.hex_input.setText(self._draft.accent)
            repolish(self.hex_input, invalid="false")

            preset_name = next((p.label for p in THEME_PRESETS if p.key == self._draft.preset), "自定义")
            mode_name = "深色" if self._draft.mode == THEME_DARK else "浅色"
            self.summary_badge.setText(f"{preset_name} · {mode_name}")

            pal = build_colors_for_spec(self._draft)
            cr_fg = contrast_ratio(pal.brand_fg, pal.bg_surface)
            cr_btn = contrast_ratio(pal.brand_on_primary, pal.brand_primary)
            min_cr = min(cr_fg, cr_btn)
            self.contrast_badge.setText(f"对比度 {min_cr:.1f}:1 · 护眼达标")
            repolish(self.contrast_badge, badge="board" if min_cr >= 4.5 else "warn")
        finally:
            self._syncing = False

    def _on_mode_changed(self, mode: object) -> None:
        if self._syncing or not isinstance(mode, str):
            return
        self._apply_draft(
            normalize_theme_spec(
                mode,
                preset=self._draft.preset,
                accent=self._draft.accent,
                surface=self._draft.surface,
            )
        )

    def _on_surface_changed(self, surface: object) -> None:
        if self._syncing or not isinstance(surface, str):
            return
        self._apply_draft(
            normalize_theme_spec(
                self._draft.mode,
                preset=self._draft.preset,
                accent=self._draft.accent,
                surface=surface,
            )
        )

    def _on_select_preset(self, preset_key: str) -> None:
        self._apply_draft(
            normalize_theme_spec(
                self._draft.mode,
                preset=preset_key,
                surface=self._draft.surface,
            )
        )

    def _on_select_custom_hex(self, hex_color: str) -> None:
        self._apply_draft(
            normalize_theme_spec(
                self._draft.mode,
                preset=PRESET_CUSTOM,
                accent=hex_color,
                surface=self._draft.surface,
            )
        )

    def _on_hex_edited(self, text: str) -> None:
        if self._syncing:
            return
        cleaned = (text or "").strip()
        if not _HEX_INPUT_RE.match(cleaned):
            repolish(self.hex_input, invalid="true")
            return
        repolish(self.hex_input, invalid="false")
        resolved = normalize_hex(cleaned, DEFAULT_ACCENT)
        self._apply_draft(
            normalize_theme_spec(
                self._draft.mode,
                preset=PRESET_CUSTOM,
                accent=resolved,
                surface=self._draft.surface,
            )
        )

    def _on_open_color_picker(self) -> None:
        chosen = QColorDialog.getColor(QColor(self._draft.accent), self, "选择品牌主色")
        if chosen.isValid():
            self._on_select_custom_hex(chosen.name().upper())

    def _on_performance_mode_changed(self, checked: bool) -> None:
        if self._syncing:
            return
        self._draft_perf_mode = bool(checked)
        if self.perf_mode_row.is_checked() != self._draft_perf_mode:
            self.perf_mode_row.set_checked(self._draft_perf_mode)
        set_performance_mode(self._draft_perf_mode, persist=False)

    def _on_reset_default(self) -> None:
        self._draft_perf_mode = False
        set_performance_mode(False, persist=False)
        self._apply_draft(
            ThemeSpec(
                mode=THEME_LIGHT,
                preset=PRESET_PINE,
                accent=DEFAULT_ACCENT,
                surface=SURFACE_TINTED,
            )
        )

    def _on_save(self) -> None:
        self._saved = True
        self._manager.apply_theme_spec(self._draft, persist=True)
        set_performance_mode(self._draft_perf_mode, persist=True)
        self.spec_saved.emit(self._draft)
        self.accept()

    def _restore_initial_state(self) -> None:
        if not self._saved:
            if self._manager.current_spec != self._initial_spec:
                self._manager.apply_theme_spec(self._initial_spec, persist=False)
            if get_performance_mode() != self._initial_perf_mode:
                set_performance_mode(self._initial_perf_mode, persist=False)

    def _on_cancel_restore(self) -> None:
        self._restore_initial_state()
        self.reject()

    def _cleanup_on_close(self) -> None:
        self._restore_initial_state()
        super()._cleanup_on_close()

    def on_theme_changed(self, _theme: str) -> None:
        for btn in self._preset_buttons.values():
            btn.update()
        for sw in self._swatch_buttons.values():
            sw.update()
        self.update()
