"""外观与换肤设置，纸扇色卡与只读工作台同步预览。"""

from __future__ import annotations

import re
from typing import Optional

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QBoxLayout, QColorDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..theme.liquid_theme import get_theme_manager
from ..theme.tokens import (
    COLORS, DEFAULT_ACCENT, PRESET_CUSTOM, PRESET_PINE, SPACING, SURFACE_TINTED,
    SURFACE_TONE_LABELS, THEME_DARK, THEME_LIGHT, ThemeSpec, build_colors_for_spec,
    contrast_ratio, normalize_hex, normalize_theme_spec,
)
from ..theme.vector_icons import make_vector_icon, render_vector_pixmap
from ..theme.window_effects import get_performance_mode, install_smooth_scroll, set_performance_mode
from .base_dialog import BaseToolDialog, SegmentedControl, repolish
from .choice_controls import ToggleOptionRow
from .compact_tool_body import CanvasScrollArea
from .dialog_layout import _HeaderCard
from .theme_dock_preview import ThemeDockPreview
from .theme_fan import FAN_COLORS, ThemeFan
from .window_utils import ensure_qt_app

_HEX_INPUT_RE = re.compile(r"^#?[0-9A-Fa-f]{6}$")


class _AccentDot(QWidget):
    """展示用户选择的原始色值，按钮和文字仍使用通过对比度校正的派生色。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(SPACING.lg, SPACING.lg)
        self.accent = DEFAULT_ACCENT

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(COLORS.border_strong), 1))
        painter.setBrush(QColor(self.accent))
        painter.drawEllipse(self.rect().adjusted(0, 0, -1, -1))
        painter.end()


def _icon_button(parent: QWidget, label: str) -> QPushButton:
    button = QPushButton(parent)
    button.setProperty("variant", "icon")
    button.setToolTip(label)
    button.setAccessibleName(label)
    button.setCursor(Qt.PointingHandCursor)
    button.setFixedSize(32, 32)
    button.setAutoDefault(False)
    return button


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

        self._build_layout()
        self._sync_controls_from_draft()
        self.bind_standard_shortcuts(on_confirm=self._on_save, on_cancel=self._on_cancel_restore)
        self.finalize_window(870, 666, min_w=480, min_h=440)

    @property
    def saved_spec(self) -> Optional[ThemeSpec]:
        return self._draft if self._saved else None

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.sm)
        self._header_card = _HeaderCard(self)
        header = QHBoxLayout(self._header_card)
        header.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        header.setSpacing(SPACING.sm)
        self.palette_icon = QLabel(self._header_card)
        title = QLabel("外观与换肤", self._header_card)
        title.setProperty("role", "pageTitle")
        self.summary_badge = QLabel(self._header_card)
        self.summary_badge.setProperty("badge", "brand")
        header.addWidget(self.palette_icon)
        header.addWidget(title, 1)
        header.addWidget(self.summary_badge, 0, Qt.AlignVCenter)
        root.addWidget(self._header_card)

        self.scroll = CanvasScrollArea(self)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        body = QWidget()
        self.columns = QBoxLayout(QBoxLayout.LeftToRight, body)
        self.columns.setContentsMargins(0, 0, 0, 0)
        self.columns.setSpacing(SPACING.md)
        self.settings = QWidget(body)
        stack = QVBoxLayout(self.settings)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(SPACING.sm)
        stack.addWidget(self._build_color_card(), 1)
        stack.addWidget(self._build_preferences())
        self.columns.addWidget(self.settings, 1)
        self.preview = ThemeDockPreview(body)
        self.preview.setFixedWidth(self.preview.sizeHint().width())
        self.columns.addWidget(self.preview, 0, Qt.AlignHCenter)
        self.scroll.setWidget(body)
        self.scroll.refresh_canvas()
        install_smooth_scroll(self.scroll)
        root.addWidget(self.scroll, 1)
        root.addLayout(self._build_footer())
        self._refresh_icons()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # 预留滚动条宽度，避免滚动条显隐导致临界宽度下反复切换布局。
        content_width = self.contentsRect().width() - 2 * SPACING.md
        required = (self.settings.minimumSizeHint().width() + SPACING.md + self.preview.width()
                    + self.scroll.verticalScrollBar().sizeHint().width())
        stacked = content_width < required
        direction = QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight
        if self.columns.direction() != direction:
            self.settings.setMinimumHeight(self.settings.sizeHint().height() if stacked else 0)
            self.preview.setMinimumHeight(self.preview.sizeHint().height() if stacked else 0)
            self.columns.setDirection(direction)
            self.columns.activate()
            self.scroll.widget().updateGeometry()

    def _build_color_card(self) -> QFrame:
        card = QFrame(self.settings)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        heading = QHBoxLayout()
        title = QLabel("工程预设与品牌主色", card)
        title.setProperty("role", "sectionTitle")
        self.contrast_badge = QLabel(card)
        self.contrast_badge.setProperty("badge", "board")
        self.contrast_badge.setToolTip("主色文字与卡片、按钮文字与按钮底色两组对比度的较低值")
        heading.addWidget(title, 1)
        heading.addWidget(self.contrast_badge)
        layout.addLayout(heading)
        self.fan = ThemeFan(card)
        self.fan.color_selected.connect(self._on_select_custom_hex)
        layout.addWidget(self.fan, 1)
        layout.addWidget(self._build_color_row(card))

        semantics = QHBoxLayout()
        semantics.setSpacing(SPACING.xs)
        semantics.addStretch()
        self.lock_icon = QLabel(card)
        semantics.addWidget(self.lock_icon)
        label = QLabel("安全语义锁定", card)
        label.setProperty("role", "muted")
        semantics.addWidget(label)
        semantics.addSpacing(SPACING.xs)
        for text, key in (("主色徽章", "brand"), ("通过", "board"), ("预警", "warn"), ("短路风险", "danger")):
            badge = QLabel(text, card)
            badge.setProperty("badge", key)
            semantics.addWidget(badge)
        semantics.addStretch()
        layout.addLayout(semantics)
        return card

    def _build_color_row(self, parent: QWidget) -> QFrame:
        box = QFrame(parent)
        box.setProperty("ruleBox", True)
        row = QHBoxLayout(box)
        row.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        row.setSpacing(SPACING.sm)
        self.btn_prev = _icon_button(box, "上一色")
        self.btn_next = _icon_button(box, "下一色")
        self.btn_prev.clicked.connect(lambda: self._step_color(-1))
        self.btn_next.clicked.connect(lambda: self._step_color(1))
        self.color_dot = _AccentDot(box)
        self.color_name = QLabel(box)
        self.color_name.setProperty("role", "brandTitle")
        row.addWidget(self.btn_prev)
        row.addStretch()
        row.addWidget(self.color_dot)
        row.addWidget(self.color_name)
        row.addStretch()
        row.addWidget(self.btn_next)

        self.hex_input = QLineEdit(box)
        self.hex_input.setProperty("role", "mono")
        self.hex_input.setPlaceholderText(DEFAULT_ACCENT)
        self.hex_input.setAccessibleName("主色十六进制色值")
        self.hex_input.setToolTip("输入六位十六进制色值，可带 #")
        self.hex_input.setAlignment(Qt.AlignCenter)
        self.hex_input.setMaxLength(7)
        self.hex_input.setFixedWidth(96)
        self.hex_input.textEdited.connect(self._on_hex_edited)
        self.hex_input.editingFinished.connect(self._sync_hex)
        row.addWidget(self.hex_input)
        self.btn_pick_color = _icon_button(box, "选择自定义主色")
        self.btn_pick_color.setProperty("variant", "colorPicker")
        self.btn_pick_color.clicked.connect(self._on_open_color_picker)
        row.addWidget(self.btn_pick_color)
        return box

    def _build_preferences(self) -> QFrame:
        card = QFrame(self.settings)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.setSpacing(SPACING.sm)
        self.mode_segment = SegmentedControl((("浅色模式", THEME_LIGHT), ("深色模式", THEME_DARK)), card)
        self.mode_segment.changed.connect(self._on_mode_changed)
        self.surface_segment = SegmentedControl([(label, key) for key, label in SURFACE_TONE_LABELS], card)
        self.surface_segment.changed.connect(self._on_surface_changed)
        for text, control in (("明暗模式", self.mode_segment), ("画布氛围", self.surface_segment)):
            row = QHBoxLayout()
            row.setSpacing(SPACING.sm)
            label = QLabel(text, card)
            label.setProperty("role", "sectionTitle")
            row.addWidget(label)
            row.addWidget(control, 1)
            layout.addLayout(row)

        self.perf_mode_row = ToggleOptionRow(
            "低配精简动效模式",
            subtitle="关闭折扇、液体换肤、抽屉和平滑滚动动画",
            checked=self._draft_perf_mode,
            on_change=self._on_performance_mode_changed,
            parent=card,
        )
        layout.addWidget(self.perf_mode_row)
        return card

    def _build_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(SPACING.sm)
        self.btn_reset = QPushButton("恢复默认", self)
        self.btn_reset.setProperty("variant", "ghost")
        self.btn_reset.clicked.connect(self._on_reset_default)
        self.btn_cancel = QPushButton("取消", self)
        self.btn_cancel.clicked.connect(self._on_cancel_restore)
        self.btn_ok = QPushButton("保存外观", self)
        self.btn_ok.setProperty("variant", "primary")
        self.btn_ok.clicked.connect(self._on_save)
        for button in (self.btn_reset, self.btn_cancel, self.btn_ok):
            button.setCursor(Qt.PointingHandCursor)
        footer.addWidget(self.btn_reset)
        footer.addStretch(1)
        footer.addWidget(self.btn_cancel)
        footer.addWidget(self.btn_ok)
        return footer

    def _refresh_icons(self) -> None:
        self.palette_icon.setPixmap(render_vector_pixmap("palette", 20, COLORS.brand_fg))
        self.lock_icon.setPixmap(render_vector_pixmap("lock", 14, COLORS.text_muted))
        for button, name in ((self.btn_prev, "chevron_left"), (self.btn_next, "chevron_right"),
                             (self.btn_pick_color, "eyedropper"), (self.btn_reset, "refresh")):
            button.setIcon(make_vector_icon(name, size=16, stroke_width=1.5))
            button.setIconSize(QSize(16, 16))
        for index, name in enumerate(("sun", "moon")):
            active = (THEME_LIGHT, THEME_DARK)[index] == self._manager.current_spec.mode
            color = COLORS.brand_fg if active else COLORS.text_secondary
            self.mode_segment.setItemIcon(index, make_vector_icon(name, size=14, color=color))

    def _step_color(self, delta: int) -> None:
        index = next((i for i, (_, accent) in enumerate(FAN_COLORS) if accent == self._draft.accent), None)
        if index is None:
            index = -1 if delta > 0 else 0
        self._on_select_custom_hex(FAN_COLORS[(index + delta) % len(FAN_COLORS)][1])

    def _sync_hex(self) -> None:
        self.hex_input.setText(self._draft.accent)
        repolish(self.hex_input, invalid="false")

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
            accent = self._draft.accent
            self.fan.set_accent(accent)
            self.preview.set_spec(self._draft)
            self.color_dot.accent = accent
            self.color_dot.update()
            if not self.hex_input.hasFocus() or self.hex_input.text().lstrip("#").upper() != accent[1:]:
                self._sync_hex()

            preset_name = next((name for name, value in FAN_COLORS if value == accent), "自定义")
            self.color_name.setText(preset_name)
            mode_name = "深色" if self._draft.mode == THEME_DARK else "浅色"
            self.summary_badge.setText(f"{preset_name} · {mode_name}")

            pal = build_colors_for_spec(self._draft)
            cr_fg = contrast_ratio(pal.brand_fg, pal.bg_surface)
            cr_btn = contrast_ratio(pal.brand_on_primary, pal.brand_primary)
            min_cr = min(cr_fg, cr_btn)
            status = "达标" if min_cr >= 4.5 else "偏低"
            self.contrast_badge.setText(f"对比度 {min_cr:.1f}:1 · {status}")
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
        if self._draft_perf_mode:
            self.fan.finish_motion()

    def _on_reset_default(self) -> None:
        self._draft_perf_mode = False
        set_performance_mode(False, persist=False)
        self.fan.set_expanded(True)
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
        self.scroll.refresh_canvas()
        self._refresh_icons()
        self.fan.update()
