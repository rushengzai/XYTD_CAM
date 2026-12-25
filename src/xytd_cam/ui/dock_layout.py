"""Dock layout."""

from __future__ import annotations

from typing import List, Tuple
from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)
from .choice_controls import SegmentedControl
from .contracts import DockToolItem
from .dialog_layout import _HeaderCard
from .liquid_theme import get_theme_manager
from .tokens import APP_VERSION, BRAND_SHORT, COLORS, FONTS, MOTION, RADII, SPACING, THEME_DARK
from .window_utils import (
    CollapsibleReveal,
    install_refresh_spin,
    install_smooth_scroll,
    load_logo_pixmap,
    make_vector_icon,
)

from .dock_controls import _ChevronIcon, _StatusDot, _ToolCardButton


class _DockLayout:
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
        self.collapsed_panel = self._build_collapsed_panel()
        self.collapsed_panel.hide()

        shell_layout.addWidget(self.expanded_panel, 1)
        shell_layout.addWidget(self.collapsed_panel, 1)
        self._set_dot_color(COLORS.text_muted)

    def _build_expanded_panel(self) -> QWidget:
        panel = QWidget(self.shell)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        layout.setSpacing(SPACING.sm)

        # 1. 顶部精密仪控抬头（带 2px 品牌识别顶边，可拖拽 + 动态活跃料号上下文）
        top_card = _HeaderCard(panel)
        top_col = QVBoxLayout(top_card)
        top_col.setContentsMargins(7, 6, 5, 6)
        top_col.setSpacing(4)

        top_layout = QHBoxLayout()
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(1)

        pix = load_logo_pixmap(18)
        if pix is not None:
            logo = QLabel(top_card)
            logo.setPixmap(pix)
            top_layout.addWidget(logo)

        title = QLabel(BRAND_SHORT, top_card)
        title.setProperty("role", "brandTitle")
        top_layout.addWidget(title, 1)

        self.btn_palette = self._make_icon_btn("palette", "外观与自定义换肤")
        self.btn_palette.setAccessibleName("外观与自定义换肤")
        self.btn_palette.clicked.connect(self._open_theme_dialog)
        top_layout.addWidget(self.btn_palette)

        self.btn_theme = self._make_icon_btn("moon", "切换深色主题")
        self.btn_theme.clicked.connect(self._on_toggle_theme)
        top_layout.addWidget(self.btn_theme)

        self.btn_pin = self._make_icon_btn(
            "pin",
            "切换始终置顶",
            checkable=True,
            checked=True,
            filled_when_active=True,
        )
        self.btn_pin.toggled.connect(self._on_toggle_pin)
        top_layout.addWidget(self.btn_pin)

        self.btn_side = self._make_icon_btn("swap", "切换贴靠左/右侧边缘")
        self.btn_side.clicked.connect(self._on_switch_side)
        top_layout.addWidget(self.btn_side)

        self.btn_collapse = self._make_icon_btn("chevron_up", "向上隐身（收起到顶部小条）")
        self.btn_collapse.clicked.connect(lambda: self._set_collapsed(True))
        top_layout.addWidget(self.btn_collapse)

        self._top_sep = QFrame(top_card)
        self._top_sep.setFixedSize(1, 14)
        self._top_sep.setStyleSheet(f"background-color: {COLORS.border}; border: none;")
        top_layout.addWidget(self._top_sep, 0, Qt.AlignVCenter)

        self.btn_close = self._make_icon_btn("close", "退出工作台", danger=True)
        self.btn_close.clicked.connect(self.close)
        top_layout.addWidget(self.btn_close)
        top_col.addLayout(top_layout)

        # 活跃料号/Step 紧凑上下文条（有活跃工具上下文时自动显露）
        self.context_strip = QWidget(top_card)
        self.context_strip.setStyleSheet("background: transparent;")
        ctx_row = QHBoxLayout(self.context_strip)
        ctx_row.setContentsMargins(0, 0, 2, 0)
        ctx_row.setSpacing(4)
        self.ctx_job_badge = QLabel("", self.context_strip)
        self.ctx_job_badge.setProperty("badge", "brand")
        ctx_row.addWidget(self.ctx_job_badge)
        self.ctx_step_badge = QLabel("", self.context_strip)
        self.ctx_step_badge.setProperty("badge", "monoNeutral")
        ctx_row.addWidget(self.ctx_step_badge)
        ctx_row.addStretch(1)
        self.context_strip.setVisible(False)
        top_col.addWidget(self.context_strip)

        self.drag_bar = top_card
        layout.addWidget(top_card)

        # 2. 即时命令搜索框（支持 Ctrl+K 聚焦、拼音/旧名筛选与键盘上下回车）
        self.search_input = QLineEdit(panel)
        self.search_input.setPlaceholderText("搜索功能…  (Ctrl+K)")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._filter_groups)
        self.search_input.installEventFilter(self)
        layout.addWidget(self.search_input)

        # 2.5 方案 B 三分段视图切换：全部 / 常用 / 已开
        self.view_tabs = SegmentedControl(
            (("全部", "all"), ("常用", "recent"), ("已开", "open")),
            panel,
        )
        self.view_tabs.changed.connect(self._on_view_tab_changed)
        layout.addWidget(self.view_tabs)

        # 3. 可滚动分组菜单区
        scroll = QScrollArea(panel)
        self._menu_scroll = scroll
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # 恒定预留透明滚动条槽宽，避免长分组展开/收起时滚动条显隐引发整栏横向跳动 7px
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        install_smooth_scroll(scroll, step_px=48)
        scroll.verticalScrollBar().valueChanged.connect(self._on_menu_scrolled)
        self.menu_container = QWidget()
        self.menu_container.setStyleSheet("background: transparent;")
        self.menu_layout = QVBoxLayout(self.menu_container)
        self.menu_layout.setContentsMargins(0, 0, 2, 0)
        self.menu_layout.setSpacing(SPACING.sm)
        scroll.setWidget(self.menu_container)
        layout.addWidget(scroll, 1)

        # 4. 轻量操作反馈条（仅在触发/报错时提示）
        self.feedback_label = QLabel("", panel)
        self.feedback_label.setWordWrap(True)
        self._feedback_reveal = CollapsibleReveal(
            self.feedback_label,
            panel,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
        )
        layout.addWidget(self._feedback_reveal)

        # 5. 底部 Genesis 连接状态条
        self.status_card = QFrame(panel)
        self.status_card.setProperty("card", True)
        st_layout = QHBoxLayout(self.status_card)
        st_layout.setContentsMargins(10, 7, 10, 7)
        st_layout.setSpacing(6)

        self.status_dot = _StatusDot(self.status_card)
        st_layout.addWidget(self.status_dot, 0, Qt.AlignVCenter)

        self.status_text = QLabel("检测连接中…", self.status_card)
        self.status_text.setProperty("role", "secondary")
        self.status_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        st_layout.addWidget(self.status_text, 1)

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

        ver = QLabel(APP_VERSION, self.status_card)
        ver.setProperty("badge", "monoNeutral")
        st_layout.addWidget(ver)

        layout.addWidget(self.status_card)
        return panel

    def _open_diagnostics(self):
        from .diagnostic_center import DiagnosticCenter

        dialog = DiagnosticCenter(self)
        dialog.show_modal()
        dialog.deleteLater()

    def _build_collapsed_panel(self) -> QWidget:
        """向上隐身：收起后只在屏幕顶部留一条细横条，点击任意处展开。"""
        panel = QWidget(self.shell)
        panel.setObjectName("collapsedDock")
        panel.setCursor(QCursor(Qt.PointingHandCursor))
        panel.setToolTip("点击展开鑫盈通达工作台")
        panel.setStyleSheet(
            f"QWidget#collapsedDock {{ background-color: {COLORS.bg_header_tint};"
            f"border-top: 3px solid {COLORS.brand_primary}; }}"
            f"QWidget#collapsedDock:hover {{ background-color: {COLORS.bg_hover}; }}"
        )
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(8, 2, 6, 2)
        layout.setSpacing(SPACING.sm)
        layout.setAlignment(Qt.AlignVCenter)

        pix = load_logo_pixmap(18)
        if pix is not None:
            logo = QLabel(panel)
            logo.setPixmap(pix)
            logo.setAlignment(Qt.AlignVCenter)
            logo.setStyleSheet("background: transparent; border: none;")
            layout.addWidget(logo, 0, Qt.AlignVCenter)

        self._collapsed_title = QLabel(BRAND_SHORT, panel)
        self._collapsed_title.setAlignment(Qt.AlignVCenter)
        self._collapsed_title.setProperty("role", "secondary")
        self._collapsed_title.setStyleSheet(
            f"color: {COLORS.brand_fg}; font-weight: 700;"
            "background: transparent; border: none;"
        )
        layout.addWidget(self._collapsed_title, 1, Qt.AlignVCenter)

        self.btn_expand = self._make_icon_btn("chevron_down", "展开鑫盈通达工作台")
        self.btn_expand.clicked.connect(lambda: self._set_collapsed(False))
        layout.addWidget(self.btn_expand, 0, Qt.AlignVCenter)

        self.collapsed_dot = QLabel(panel)
        self.collapsed_dot.setFixedSize(8, 8)
        layout.addWidget(self.collapsed_dot, 0, Qt.AlignVCenter)
        return panel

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

    def _clear_layout(self, layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _refresh_theme_styles(self) -> None:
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
        self.btn_pin.setIcon(
            make_vector_icon(
                "pin",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
                filled_when_active=True,
            )
        )
        self.btn_side.setIcon(
            make_vector_icon("swap", size=14, color=COLORS.text_secondary, active_color=COLORS.brand_fg)
        )
        self.btn_collapse.setIcon(
            make_vector_icon(
                "chevron_up",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_expand.setIcon(
            make_vector_icon(
                "chevron_down",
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
        self._top_sep.setStyleSheet(f"background-color: {COLORS.border}; border: none;")
        self.collapsed_panel.setStyleSheet(
            f"QWidget#collapsedDock {{ background-color: {COLORS.bg_header_tint};"
            f"border-top: 3px solid {COLORS.brand_primary}; }}"
            f"QWidget#collapsedDock:hover {{ background-color: {COLORS.bg_hover}; }}"
        )
        self._collapsed_title.setStyleSheet(
            f"color: {COLORS.brand_fg}; font-weight: 700;"
            "background: transparent; border: none;"
        )
        if hasattr(self, "drag_bar"):
            self.drag_bar.update()
        for group_name, sec in self._group_sections.items():
            chevron: _ChevronIcon = sec["chevron"]  # type: ignore[assignment]
            name_lbl: QLabel = sec["name_lbl"]  # type: ignore[assignment]
            count_lbl: QLabel = sec["count_lbl"]  # type: ignore[assignment]
            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = sec["buttons"]  # type: ignore[assignment]
            name_lbl.setStyleSheet(
                f"color: {COLORS.text_secondary}; font-weight: 700;"
                "background: transparent; border: none;"
            )
            count_lbl.setStyleSheet(
                f"font-family: '{FONTS.mono}', monospace;"
                f"color: {COLORS.text_muted}; background: transparent; border: none;"
            )
            chevron.update()
            if not buttons:
                card: QFrame = sec["card"]  # type: ignore[assignment]
                card.setStyleSheet(
                    f"QFrame#emptyGroupCard {{ background-color: {COLORS.bg_subtle};"
                    f"border: none; border-radius: {RADII.control}px; }}"
                )
            for _tool, btn in buttons:
                btn._refresh_visuals()
        self._refresh_feedback_style()
        self._refresh_status_card_style()
        self.update()
