"""Dock layout."""

from __future__ import annotations

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)
from ..widgets.dialog_layout import _ElidedStatusLabel, _HeaderCard
from ..theme.liquid_theme import get_theme_manager
from ..theme.tokens import APP_VERSION, BRAND_SHORT, COLORS, MOTION, SPACING, THEME_DARK
from ..widgets.window_utils import (
    CollapsibleReveal,
    install_refresh_spin,
    load_logo_pixmap,
    make_vector_icon,
    render_vector_pixmap,
    repolish,
)

from .dock_controls import _StatusDot


class _DockLayout:
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.drag_bar.geometry().contains(event.pos()):
            self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            # 移到较矮的屏幕时，旧窗中心可能已在屏外。以鼠标松开处重新计算尺寸和位置。
            screen = self._screen_for_point(event.globalPos()) or self._target_screen()
            if screen is not None:
                self._dock_pos = self.pos()
                self._apply_geometry(screen)
                self._display_sync.schedule()
                self._persist_prefs()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.shell = QFrame(self)
        self.shell.setProperty("dockShell", True)
        outer.addWidget(self.shell)

        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self.expanded_panel = self._build_expanded_panel()
        shell_layout.addWidget(self.expanded_panel, 1)
        self._set_dot_color(COLORS.text_muted)

    def _build_expanded_panel(self) -> QWidget:
        panel = QWidget(self.shell)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.xs)
        layout.addWidget(self._build_dock_header(panel))
        layout.addWidget(self._build_pinned_bar(panel))
        self.stage_body = self._build_stage_body(panel)
        layout.addWidget(self.stage_body, 1)

        self.feedback_label = _ElidedStatusLabel(parent=panel)
        self.feedback_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._feedback_reveal = CollapsibleReveal(
            self.feedback_label,
            panel,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
        )
        layout.addWidget(self._feedback_reveal)

        layout.addWidget(self._build_dock_status(panel))
        return panel

    def _build_dock_header(self, panel: QWidget) -> QWidget:
        # 1. 顶部精密仪控抬头（带 2px 品牌识别顶边，可拖拽 + 动态活跃料号上下文）
        top_card = _HeaderCard(panel)
        top_col = QVBoxLayout(top_card)
        top_col.setContentsMargins(SPACING.sm, 6, SPACING.sm, 6)
        top_col.setSpacing(SPACING.xs)

        top_layout = QHBoxLayout()
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(2)

        pix = load_logo_pixmap(18)
        if pix is not None:
            logo = QLabel(top_card)
            logo.setPixmap(pix)
            top_layout.addWidget(logo)

        title = QLabel(BRAND_SHORT, top_card)
        title.setProperty("role", "brandTitle")
        self.title_label = title
        top_layout.addWidget(title, 1)

        self.btn_palette = self._make_icon_btn("palette", "外观与自定义换肤")
        self.btn_palette.setAccessibleName("外观与自定义换肤")
        self.btn_palette.clicked.connect(self._open_theme_dialog)
        top_layout.addWidget(self.btn_palette)

        self.btn_theme = self._make_icon_btn("moon", "切换深色主题")
        self.btn_theme.clicked.connect(self._on_toggle_theme)
        top_layout.addWidget(self.btn_theme)

        self.btn_ball = self._make_icon_btn("floating_ball", "收起为悬浮球")
        self.btn_ball.setAccessibleName("收起为悬浮球")
        self.btn_ball.clicked.connect(lambda: self._set_collapsed(True))
        top_layout.addWidget(self.btn_ball)

        self._top_sep = QFrame(top_card)
        self._top_sep.setProperty("role", "separatorLine")
        self._top_sep.setFixedSize(1, 14)
        top_layout.addWidget(self._top_sep, 0, Qt.AlignVCenter)

        self.btn_close = self._make_icon_btn("close", "退出工作台", danger=True)
        self.btn_close.clicked.connect(self.close)
        top_layout.addWidget(self.btn_close)
        top_col.addLayout(top_layout)

        top_col.addWidget(self._build_target_strip(top_card))

        self.drag_bar = top_card
        return top_card

    def _build_dock_status(self, panel: QWidget) -> QFrame:
        # 5. 底部 Genesis 连接状态条
        self.status_card = QFrame(panel)
        self.status_card.setProperty("card", True)
        st_layout = QHBoxLayout(self.status_card)
        st_layout.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        st_layout.setSpacing(SPACING.xs)

        self.status_dot = _StatusDot(self.status_card)
        st_layout.addWidget(self.status_dot, 0, Qt.AlignVCenter)

        self.status_dot.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.status_dot.setToolTip(self._raw_status_text)
        self.open_button = QPushButton("已开 0", self.status_card)
        self.search_button = QPushButton("Ctrl+K", self.status_card)
        self.search_button.setToolTip("搜索全部工具 (Ctrl+K)")
        self.search_button.setIconSize(QSize(14, 14))
        self.open_button.clicked.connect(self._show_open_tools)
        self.search_button.clicked.connect(self._focus_search)
        for button in (self.open_button, self.search_button):
            button.setProperty("variant", "inlineChip")
            button.setCursor(Qt.PointingHandCursor)
            st_layout.addWidget(button)
        st_layout.addStretch(1)

        self.btn_diagnostics = self._make_icon_btn("pulse", "故障诊断中心")
        self.btn_diagnostics.setAccessibleName("故障诊断中心")
        self.btn_diagnostics.clicked.connect(self._open_diagnostics)
        st_layout.addWidget(self.btn_diagnostics)

        self.btn_settings = self._make_icon_btn("settings", "Step 命名规范设置")
        self.btn_settings.clicked.connect(self._open_step_naming_dialog)
        st_layout.addWidget(self.btn_settings)

        self.btn_refresh = self._make_icon_btn("refresh", "重新检测 Genesis 连接")
        install_refresh_spin(self.btn_refresh, icon_name="refresh", size=14)
        self.btn_refresh.clicked.connect(self._refresh_connection_async)
        st_layout.addWidget(self.btn_refresh)

        self.version_label = QLabel(APP_VERSION, self.status_card)
        self.version_label.setProperty("badge", "monoNeutral")
        self.version_label.setProperty("role", "dockVersion")
        st_layout.addWidget(self.version_label)

        return self.status_card

    def _build_target_strip(self, parent: QWidget) -> QPushButton:
        strip = self.context_strip = QPushButton(parent)
        strip.setObjectName("context_strip")
        strip.setFixedHeight(26)
        strip.setCursor(Qt.PointingHandCursor)
        strip.clicked.connect(self._pick_target)
        row = QHBoxLayout(strip)
        row.setContentsMargins(SPACING.sm, 0, SPACING.xs, 0)
        row.setSpacing(SPACING.sm)
        self.ctx_mode = QLabel(strip)
        self.ctx_mode.setProperty("role", "targetMode")
        self.ctx_summary = _ElidedStatusLabel(parent=strip, elide_mode=Qt.ElideMiddle)
        self.ctx_summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.ctx_arrow = QLabel(strip)
        self.ctx_arrow.setFixedSize(20, 20)
        self.ctx_arrow.setAlignment(Qt.AlignCenter)
        for label in (self.ctx_mode, self.ctx_summary, self.ctx_arrow):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            row.addWidget(label, int(label is self.ctx_summary))
        self.btn_unlock = self._make_icon_btn("close", "恢复自动跟随")
        self.btn_unlock.setAccessibleName("恢复自动跟随")
        self.btn_unlock.setFixedSize(20, 20)
        self.btn_unlock.clicked.connect(self._unlock_target)
        row.addWidget(self.btn_unlock)
        return strip

    def _refresh_target_strip(self, *, sync_stage: bool = False) -> None:
        locked = self._locked_target is not None
        target = self._locked_target or self._auto_target
        summary = " · ".join(part.upper() for part in target if part) if target else "自动跟随活动页"
        self.ctx_summary.setText(summary)
        self.ctx_summary.setToolTip(summary)
        self.context_strip.setToolTip(f"{summary}\n点击切换或锁定工作目标")
        self.context_strip.setAccessibleName(f"{'已锁定' if locked else '自动'} {summary}，切换工作目标")
        repolish(self.context_strip, locked=locked)
        repolish(self.ctx_summary, role="targetSummary", locked=locked)
        if locked:
            self.ctx_mode.setPixmap(render_vector_pixmap("lock", 16, COLORS.brand_fg, stroke_width=1.5))
            self.btn_unlock.setIcon(make_vector_icon("close", size=14, color=COLORS.brand_fg))
        else:
            self.ctx_mode.setText("自动")
            self.ctx_arrow.setPixmap(render_vector_pixmap("chevron_down", 14, COLORS.text_secondary))
        self.ctx_arrow.setVisible(not locked)
        self.btn_unlock.setVisible(locked)
        self._sync_stage(follow=sync_stage)

    def _open_diagnostics(self):
        from ..widgets.diagnostic_center import DiagnosticCenter

        dialog = DiagnosticCenter(self)
        dialog.show_modal()
        dialog.deleteLater()

    def _make_icon_btn(
        self,
        icon_name: str,
        tooltip: str,
        checkable: bool = False,
        checked: bool = False,
        *,
        danger: bool = False,
        filled_when_active: bool = False,
    ) -> QPushButton:
        btn = QPushButton("")
        btn.setProperty("variant", "iconDanger" if danger else "icon")
        btn.setFixedSize(28, 28)
        btn.setIcon(
            make_vector_icon(
                icon_name,
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.status_danger_fg if danger else COLORS.brand_fg,
                filled_when_active=filled_when_active,
            )
        )
        btn.setIconSize(QSize(14, 14))
        btn.setToolTip(tooltip)
        btn.setCursor(QCursor(Qt.PointingHandCursor))
        if checkable:
            btn.setCheckable(True)
            btn.setChecked(checked)
            btn.setProperty("checked", "true" if checked else "false")
        return btn

    def _refresh_theme_styles(self) -> None:
        self._refresh_target_strip()
        self.search_button.setIcon(make_vector_icon("search", size=14, color=COLORS.text_secondary))
        is_dark = get_theme_manager().current_theme == THEME_DARK
        if hasattr(self, "btn_palette"):
            self.btn_palette.setIcon(
                make_vector_icon(
                    "palette",
                    size=14,
                    color=COLORS.text_secondary,
                    active_color=COLORS.brand_fg,
                )
            )
        self.btn_theme.setIcon(
            make_vector_icon(
                "sun" if is_dark else "moon",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_theme.setToolTip("切换浅色主题（液体揭示）" if is_dark else "切换深色主题（液体揭示）")
        self.btn_ball.setIcon(
            make_vector_icon(
                "floating_ball",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_close.setIcon(
            make_vector_icon("close", size=14, color=COLORS.text_secondary, active_color=COLORS.status_danger_fg)
        )
        self.btn_diagnostics.setIcon(
            make_vector_icon("pulse", size=14, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
        )
        self.btn_settings.setIcon(
            make_vector_icon("settings", size=14, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
        )
        self.btn_refresh.setIcon(
            make_vector_icon("refresh", size=14, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
        )
        if hasattr(self, "floating_ball") and self.floating_ball is not None:
            self.floating_ball.refresh_theme()
        if hasattr(self, "drag_bar"):
            self.drag_bar.update()
        self._refresh_stage_theme()
        self._refresh_status_card_style()
        self.update()
