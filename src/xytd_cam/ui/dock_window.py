"""鑫盈通达 CAM 贴边侧栏主窗口（护眼松绿 · 精密工作台）。"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QCursor, QFontMetrics
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.dock import GROUP_ORDER, TOOLS

from .add_mark_smt_window import AddMarkSmtWindow, _PreviewAddMarkSmtService
from .align_frame_window import AlignFrameWindow, _PreviewAlignFrameService
from .contracts import (
    DockLaunchResult,
    DockServiceProtocol,
    DockToolItem,
    FengbianRequest,
    GenesisConnectionStatus,
)
from .endhole_window import EndholeWindow, _PreviewEndholeService
from .fengbian_window import FengbianWindow, _PreviewFengbianService
from .gold_area_window import GoldAreaWindow, _PreviewGoldAreaService
from .line_check_window import LineCheckWindow, _PreviewLineCheckService
from .liquid_theme import LiquidThemeController, get_theme_manager
from .makedwg_window import MakeDwgWindow, _PreviewMockService
from .netlist_compare_window import NetlistCompareWindow, _PreviewNetlistCompareService
from .output_drl_window import OutputDrlWindow, _PreviewOutputDrlService
from .output_dxf_window import OutputDxfWindow, _PreviewOutputDxfService
from .output_gerber_window import OutputGerberWindow, _PreviewOutputGerberService
from .output_tgz_window import OutputTgzWindow, _PreviewOutputTgzService
from .delete_dup_hole_window import DeleteDupHoleWindow, _PreviewDeleteDupHoleService
from .slot_add_one_window import SlotAddOneWindow, _PreviewSlotAddOneService
from .stretch_edge_window import StretchEdgeWindow, _PreviewStretchEdgeService
from .tokens import (
    APP_TITLE_DOCK,
    APP_VERSION,
    BRAND_SHORT,
    COLORS,
    FONTS,
    RADII,
    SPACING,
    THEME_DARK,
)
from .window_utils import (
    bring_to_front,
    ensure_qt_app,
    install_smooth_scroll,
    load_logo_pixmap,
    make_vector_icon,
    set_window_topmost,
)

__all__ = [
    "DockLaunchResult",
    "DockServiceProtocol",
    "DockToolItem",
    "DockWindow",
    "GenesisConnectionStatus",
    "_PreviewDockService",
]

_EXPANDED_WIDTH = 296
_COLLAPSED_WIDTH = 44
_EDGE_MARGIN = 10
_MAX_RECENT_TOOLS = 3


def _dock_prefs_path() -> Path:
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "XYTD_CAM" / "dock_prefs.json"
    return Path.home() / ".xytd_cam_dock.json"


def _load_dock_prefs() -> Dict[str, object]:
    try:
        path = _dock_prefs_path()
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_dock_prefs(data: Dict[str, object]) -> None:
    try:
        path = _dock_prefs_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


class _ToolCardButton(QPushButton):
    """侧栏单项功能卡片：左侧松绿悬停激活竖条 + 模块名称（版本号与说明收进 tooltip）。"""

    def __init__(self, tool: DockToolItem, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.tool = tool
        self._hovered = False
        self.setProperty("variant", "toolItem")
        self.setEnabled(tool.enabled)
        self.setCursor(QCursor(Qt.PointingHandCursor if tool.enabled else Qt.ArrowCursor))
        self.setFixedHeight(40)
        tip_parts = [f"{tool.name} {tool.badge}".strip()]
        if tool.description:
            tip_parts.append(tool.description)
        self.setToolTip("\n".join(tip_parts))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(SPACING.sm)

        self._accent_bar = QLabel(self)
        self._accent_bar.setFixedSize(3, 18)
        layout.addWidget(self._accent_bar)

        self._name_lbl = QLabel(tool.name, self)
        layout.addWidget(self._name_lbl, 1)

        if not tool.enabled and tool.badge:
            badge = QLabel(tool.badge, self)
            badge.setProperty("badge", "planned")
            layout.addWidget(badge, 0, Qt.AlignVCenter)

        self._refresh_visuals()

    def _refresh_visuals(self) -> None:
        if not self.tool.enabled:
            bar_color = COLORS.border
            name_color = COLORS.text_muted
            weight = "400"
        elif self._hovered:
            bar_color = COLORS.brand_primary
            name_color = COLORS.brand_fg
            weight = "700"
        else:
            bar_color = COLORS.border_brand
            name_color = COLORS.text_primary
            weight = "600"
        self._accent_bar.setStyleSheet(
            f"background-color: {bar_color}; border-radius: 2px; border: none;"
        )
        self._name_lbl.setStyleSheet(
            f"color: {name_color}; font-weight: {weight}; background: transparent; border: none;"
        )

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._refresh_visuals()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._refresh_visuals()
        super().leaveEvent(event)


class _DockWidget(QWidget):
    """无边框贴边侧栏本体，支持折叠、左右贴边吸附、搜索与非模态多窗体调度。"""

    connection_updated = pyqtSignal(object)
    launch_finished = pyqtSignal(object)
    tool_ready = pyqtSignal(object)

    def __init__(
        self,
        service: DockServiceProtocol,
        preview_mode: bool = False,
    ) -> None:
        super().__init__()
        self._service = service
        self._preview_mode = preview_mode
        self._tools: Tuple[DockToolItem, ...] = service.list_tools()
        self._tools_by_id: Dict[str, DockToolItem] = {tool.tool_id: tool for tool in self._tools}
        raw_group_order = getattr(service, "list_groups", None)
        self._group_order: Tuple[str, ...] = tuple(raw_group_order()) if callable(raw_group_order) else ()
        self._collapsed = False
        prefs = {} if preview_mode else _load_dock_prefs()
        raw_side = prefs.get("dock_side")
        self._dock_side = raw_side if raw_side in ("left", "right") else "right"
        self._pinned = True
        self._launching = False
        self._loading_tools: Set[str] = set()
        self._open_windows: Dict[str, Any] = {}
        self._closed = False
        self._brought_once = False
        self._last_connected = False
        self._feedback_is_error = False
        self._raw_status_text = "检测连接中…"
        self._drag_offset: Optional[QPoint] = None
        self._group_sections: "OrderedDict[str, Dict[str, object]]" = OrderedDict()
        raw_folded = prefs.get("group_collapsed")
        self._group_collapsed: Dict[str, bool] = (
            {str(k): bool(v) for k, v in raw_folded.items()} if isinstance(raw_folded, dict) else {}
        )
        raw_recent = prefs.get("recent_tools")
        if preview_mode:
            self._recent_ids: List[str] = [
                tid for tid in ("output_dxf", "stretch_edge", "makedwg") if tid in self._tools_by_id
            ][:_MAX_RECENT_TOOLS]
        elif isinstance(raw_recent, list):
            self._recent_ids = [
                str(tid) for tid in raw_recent if str(tid) in self._tools_by_id
            ][:_MAX_RECENT_TOOLS]
        else:
            self._recent_ids = []

        self.setWindowTitle(APP_TITLE_DOCK)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window | Qt.WindowStaysOnTopHint)
        self.setProperty("canvas", True)

        self.connection_updated.connect(self._apply_connection_status)
        self.launch_finished.connect(self._on_launch_finished)
        self.tool_ready.connect(self._on_tool_ready)

        self._build_ui()
        self._init_menu_sections()
        self._rebuild_groups()
        self._liquid_controller = LiquidThemeController(
            self,
            initial_theme=get_theme_manager().current_theme,
            apply_theme_fn=self._apply_theme_from_controller,
        )
        get_theme_manager().theme_changed.connect(self._on_theme_changed)
        self._refresh_theme_styles()
        self._apply_geometry()

        # 周期性低开销检测 Genesis 在线状态
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(8000)
        self._poll_timer.timeout.connect(self._refresh_connection_async)
        self._poll_timer.start()
        QTimer.singleShot(150, self._refresh_connection_async)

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

        # 1. 顶部品牌 + 操作按钮栏（带松林绿识别顶边，可拖拽）
        top_card = QFrame(panel)
        top_card.setProperty("headerCard", True)
        top_layout = QHBoxLayout(top_card)
        top_layout.setContentsMargins(8, 7, 6, 7)
        top_layout.setSpacing(2)

        pix = load_logo_pixmap(20)
        if pix is not None:
            logo = QLabel(top_card)
            logo.setPixmap(pix)
            top_layout.addWidget(logo)

        title = QLabel(BRAND_SHORT, top_card)
        title.setProperty("role", "brandTitle")
        top_layout.addWidget(title, 1)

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

        self.btn_collapse = self._make_icon_btn("collapse_right", "折叠为贴边窄条")
        self.btn_collapse.clicked.connect(lambda: self._set_collapsed(True))
        top_layout.addWidget(self.btn_collapse)

        self._top_sep = QFrame(top_card)
        self._top_sep.setFixedSize(1, 14)
        self._top_sep.setStyleSheet(f"background-color: {COLORS.border}; border: none;")
        top_layout.addWidget(self._top_sep, 0, Qt.AlignVCenter)

        self.btn_close = self._make_icon_btn("close", "退出工作台", danger=True)
        self.btn_close.clicked.connect(self.close)
        top_layout.addWidget(self.btn_close)

        self.drag_bar = top_card
        layout.addWidget(top_card)

        # 2. 即时搜索框
        self.search_input = QLineEdit(panel)
        self.search_input.setPlaceholderText("搜索功能…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._filter_groups)
        layout.addWidget(self.search_input)

        # 3. 可滚动分组菜单区
        scroll = QScrollArea(panel)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(scroll, step_px=48)
        scroll.verticalScrollBar().valueChanged.connect(self._on_menu_scrolled)
        self._menu_scroll = scroll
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
        self.feedback_label.setVisible(False)
        layout.addWidget(self.feedback_label)

        # 5. 底部 Genesis 连接状态条
        self.status_card = QFrame(panel)
        self.status_card.setProperty("card", True)
        st_layout = QHBoxLayout(self.status_card)
        st_layout.setContentsMargins(10, 7, 10, 7)
        st_layout.setSpacing(6)

        self.status_dot = QLabel(self.status_card)
        self.status_dot.setFixedSize(8, 8)
        st_layout.addWidget(self.status_dot)

        self.status_text = QLabel("检测连接中…", self.status_card)
        self.status_text.setProperty("role", "secondary")
        self.status_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        st_layout.addWidget(self.status_text, 1)

        self.btn_refresh = self._make_icon_btn("refresh", "重新检测 Genesis 连接")
        self.btn_refresh.clicked.connect(self._refresh_connection_async)
        st_layout.addWidget(self.btn_refresh)

        ver = QLabel(APP_VERSION, self.status_card)
        ver.setProperty("badge", "monoNeutral")
        st_layout.addWidget(ver)

        layout.addWidget(self.status_card)
        return panel

    def _build_collapsed_panel(self) -> QWidget:
        panel = QWidget(self.shell)
        panel.setObjectName("collapsedDock")
        panel.setCursor(QCursor(Qt.PointingHandCursor))
        panel.setToolTip("点击展开鑫盈通达工作台")
        panel.setStyleSheet(
            f"QWidget#collapsedDock {{ background-color: {COLORS.bg_header_tint};"
            f"border-top: 3px solid {COLORS.brand_primary}; }}"
            f"QWidget#collapsedDock:hover {{ background-color: {COLORS.bg_hover}; }}"
        )
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(4, 10, 4, 10)
        layout.setSpacing(SPACING.sm)
        layout.setAlignment(Qt.AlignHCenter)

        pix = load_logo_pixmap(22)
        if pix is not None:
            logo = QLabel(panel)
            logo.setPixmap(pix)
            logo.setAlignment(Qt.AlignCenter)
            logo.setStyleSheet("background: transparent; border: none;")
            layout.addWidget(logo)

        self.btn_expand = self._make_icon_btn("collapse_left", "展开鑫盈通达工作台")
        self.btn_expand.clicked.connect(lambda: self._set_collapsed(False))
        layout.addWidget(self.btn_expand, 0, Qt.AlignHCenter)

        self._collapsed_vertical_text = QLabel("鑫\n盈\n通\n达\n\nC\nA\nM", panel)
        self._collapsed_vertical_text.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._collapsed_vertical_text, 1)

        self.collapsed_dot = QLabel(panel)
        self.collapsed_dot.setFixedSize(8, 8)
        layout.addWidget(self.collapsed_dot, 0, Qt.AlignHCenter)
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
        btn.setFixedSize(26, 26)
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

    def _persist_prefs(self) -> None:
        if self._preview_mode:
            return
        data = _load_dock_prefs()
        data.update(
            {
                "dock_side": self._dock_side,
                "group_collapsed": self._group_collapsed,
                "recent_tools": self._recent_ids[:_MAX_RECENT_TOOLS],
            }
        )
        _save_dock_prefs(data)

    def _record_recent(self, tool_id: str) -> None:
        if tool_id not in self._tools_by_id:
            return
        updated = [tool_id] + [tid for tid in self._recent_ids if tid != tool_id]
        self._recent_ids = updated[:_MAX_RECENT_TOOLS]
        self._persist_prefs()
        self._refresh_recent_card()

    def _init_menu_sections(self) -> None:
        """一次性构建最近常用卡片、各功能分组与空态提示，后续筛选/折叠仅切换可见性以保留滚动位置。"""
        self._clear_layout(self.menu_layout)
        self._group_sections.clear()

        # 1. 最近常用常驻卡片（仅局部刷新内部胶囊）
        self.recent_card = QFrame(self.menu_container)
        self.recent_card.setProperty("card", True)
        r_layout = QVBoxLayout(self.recent_card)
        r_layout.setContentsMargins(10, 8, 10, 9)
        r_layout.setSpacing(6)

        self._recent_title = QLabel("最近常用", self.recent_card)
        self._recent_title.setStyleSheet(
            f"color: {COLORS.brand_fg}; font-size: {FONTS.small_size}px; font-weight: 700;"
            "background: transparent; border: none;"
        )
        r_layout.addWidget(self._recent_title)

        self._recent_grid = QGridLayout()
        self._recent_grid.setContentsMargins(0, 0, 0, 0)
        self._recent_grid.setHorizontalSpacing(6)
        self._recent_grid.setVerticalSpacing(6)
        r_layout.addLayout(self._recent_grid)
        self.menu_layout.addWidget(self.recent_card)

        # 2. 按分组常驻卡片（顺序取服务显式目录；未列出的分组按工具出现顺序追加，空分组保留占位）
        grouped: "OrderedDict[str, List[DockToolItem]]" = OrderedDict()
        for tool in self._tools:
            grouped.setdefault(tool.group, []).append(tool)
        group_names: List[str] = [name for name in self._group_order]
        group_names += [name for name in grouped if name not in group_names]

        for group_name in group_names:
            items = grouped.get(group_name, [])
            card = QFrame(self.menu_container)
            card.setProperty("card", True)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(SPACING.sm, 6, SPACING.sm, SPACING.sm)
            card_layout.setSpacing(6)

            header_btn = QPushButton(card)
            header_btn.setProperty("variant", "groupHeader")
            header_btn.setCursor(QCursor(Qt.PointingHandCursor))
            header_btn.setIconSize(QSize(13, 13))
            header_btn.clicked.connect(lambda _checked=False, g=group_name: self._toggle_group(g))

            hdr_inner = QHBoxLayout(header_btn)
            hdr_inner.setContentsMargins(22, 0, 6, 0)
            hdr_inner.setSpacing(4)
            name_lbl = QLabel(group_name, header_btn)
            name_lbl.setStyleSheet(
                f"color: {COLORS.text_secondary}; font-size: {FONTS.small_size}px; font-weight: 700;"
                "background: transparent; border: none;"
            )
            name_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            count_lbl = QLabel(str(len(items)), header_btn)
            count_lbl.setProperty("role", "monoSmall")
            count_lbl.setStyleSheet(
                f"font-family: '{FONTS.mono}', monospace; font-size: {FONTS.small_size}px;"
                f"color: {COLORS.text_muted}; background: transparent; border: none;"
            )
            count_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            hdr_inner.addWidget(name_lbl, 1)
            hdr_inner.addWidget(count_lbl)
            header_btn.setFixedHeight(28)
            card_layout.addWidget(header_btn)

            items_host = QWidget(card)
            items_host.setStyleSheet("background: transparent;")
            items_layout = QVBoxLayout(items_host)
            items_layout.setContentsMargins(0, 0, 0, 0)
            items_layout.setSpacing(6)

            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = []
            for tool in items:
                btn = _ToolCardButton(tool, items_host)
                if tool.enabled:
                    btn.clicked.connect(lambda _checked=False, t=tool: self._on_click_tool(t))
                items_layout.addWidget(btn)
                buttons.append((tool, btn))
            if not buttons:
                # 空分组（如「原稿处理」待接入）保留组头，组内显示待接入占位，避免分组凭空消失
                placeholder = QLabel("该分组功能待接入", items_host)
                placeholder.setProperty("role", "muted")
                placeholder.setContentsMargins(11, 2, 6, 4)
                items_layout.addWidget(placeholder)

            card_layout.addWidget(items_host)
            self.menu_layout.addWidget(card)
            self._group_sections[group_name] = {
                "card": card,
                "header_btn": header_btn,
                "name_lbl": name_lbl,
                "count_lbl": count_lbl,
                "items_host": items_host,
                "buttons": buttons,
            }

        # 3. 搜索空态提示
        self.empty_label = QLabel("未匹配到相关功能", self.menu_container)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setContentsMargins(0, 24, 0, 0)
        self.empty_label.setVisible(False)
        self.menu_layout.addWidget(self.empty_label)
        self.menu_layout.addStretch(1)

    def _refresh_recent_card(self) -> None:
        self._clear_layout(self._recent_grid)
        keyword = self.search_input.text().strip() if hasattr(self, "search_input") else ""
        recent_tools = [
            self._tools_by_id[tid]
            for tid in self._recent_ids
            if tid in self._tools_by_id and self._tools_by_id[tid].enabled
        ]
        if keyword or not recent_tools:
            self.recent_card.setVisible(False)
            return

        # 296px 窄侧栏下按字符长度自适应 2 列排布，避免 3 个长名横向溢出裁切
        cols = 2 if (len(recent_tools) >= 3 or any(len(t.name) >= 5 for t in recent_tools)) else len(recent_tools)
        for idx, tool in enumerate(recent_tools):
            btn = QPushButton(tool.name, self.recent_card)
            btn.setProperty("variant", "recentChip")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            tip_parts = [f"{tool.name} {tool.badge}".strip()]
            if tool.description:
                tip_parts.append(tool.description)
            btn.setToolTip("\n".join(tip_parts))
            btn.clicked.connect(lambda _checked=False, t=tool: self._on_click_tool(t))
            r, c = divmod(idx, max(1, cols))
            if cols == 2 and len(recent_tools) == 3 and idx == 2:
                self._recent_grid.addWidget(btn, r, 0, 1, 2)
            else:
                self._recent_grid.addWidget(btn, r, c)
        self.recent_card.setVisible(True)

    def _filter_groups(self) -> None:
        keyword = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        self._refresh_recent_card()
        any_visible = False
        for group_name, sec in self._group_sections.items():
            card: QFrame = sec["card"]  # type: ignore[assignment]
            header_btn: QPushButton = sec["header_btn"]  # type: ignore[assignment]
            count_lbl: QLabel = sec["count_lbl"]  # type: ignore[assignment]
            items_host: QWidget = sec["items_host"]  # type: ignore[assignment]
            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = sec["buttons"]  # type: ignore[assignment]

            matched_count = 0
            for tool, btn in buttons:
                matched = True
                if keyword:
                    haystack = " ".join((tool.name, tool.tool_id, tool.group, *tool.keywords)).lower()
                    matched = keyword in haystack
                btn.setVisible(matched)
                if matched:
                    matched_count += 1

            if not buttons:
                # 空分组无工具可筛：无关键词时常驻显示，输入搜索词时让位给命中分组
                card.setVisible(not keyword)
                if not keyword:
                    any_visible = True
                    is_folded = self._group_collapsed.get(group_name, False)
                    items_host.setVisible(not is_folded)
                    header_btn.setIcon(
                        make_vector_icon(
                            "chevron_right" if is_folded else "chevron_down",
                            size=13,
                            color=COLORS.text_secondary,
                            active_color=COLORS.brand_fg,
                        )
                    )
                continue

            card.setVisible(matched_count > 0)
            if matched_count == 0:
                continue
            any_visible = True
            is_folded = self._group_collapsed.get(group_name, False) and not keyword
            items_host.setVisible(not is_folded)
            count_lbl.setText(str(matched_count))
            header_btn.setIcon(
                make_vector_icon(
                    "chevron_right" if is_folded else "chevron_down",
                    size=13,
                    color=COLORS.text_secondary,
                    active_color=COLORS.brand_fg,
                )
            )
        self.empty_label.setVisible(not any_visible)

    def _rebuild_groups(self) -> None:
        """兼容历史调用入口：仅局部刷新可见性与最近常用，不再销毁重建整个菜单区。"""
        self._filter_groups()

    def _toggle_group(self, group_name: str) -> None:
        self._group_collapsed[group_name] = not self._group_collapsed.get(group_name, False)
        self._persist_prefs()
        self._filter_groups()

    @staticmethod
    def _window_factory(tool_id: str):
        factories = {
            "makedwg": MakeDwgWindow,
            "fengbian_2l": FengbianWindow,
            "fengbian_4l": FengbianWindow,
            "output_tgz": OutputTgzWindow,
            "output_dxf": OutputDxfWindow,
            "output_gerber": OutputGerberWindow,
            "output_drl": OutputDrlWindow,
            "stretch_edge": StretchEdgeWindow,
            "align_frame": AlignFrameWindow,
            "add_mark_smt": AddMarkSmtWindow,
            "endhole": EndholeWindow,
            "gold_area": GoldAreaWindow,
            "slot_add_one": SlotAddOneWindow,
            "delete_dup_hole": DeleteDupHoleWindow,
            "line_check": LineCheckWindow,
            "netlist_compare": NetlistCompareWindow,
        }
        return factories.get(tool_id)

    def wait_for_launches(self, timeout_ms: int = 5000) -> bool:
        """等待侧栏正在进行的工具上下文拉取完成（供单测使用）。"""
        deadline = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while self._loading_tools and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.005)
        QApplication.processEvents()
        return not self._loading_tools

    def _on_click_tool(self, tool: DockToolItem) -> None:
        self._record_recent(tool.tool_id)

        existing = self._open_windows.get(tool.tool_id)
        if existing is not None:
            dlg = getattr(existing, "dialog", existing)
            try:
                if dlg.isVisible():
                    dlg.showNormal()
                    dlg.raise_()
                    dlg.activateWindow()
                    bring_to_front(dlg, keep_on_top=getattr(dlg, "_pinned", False))
                    self._show_feedback(f"已切回「{tool.name}」窗口", is_error=False)
                    QTimer.singleShot(2000, lambda: self.feedback_label.setVisible(False))
                    return
            except RuntimeError:
                pass
            self._open_windows.pop(tool.tool_id, None)

        if tool.tool_id in self._loading_tools:
            self._show_feedback(f"正在读取「{tool.name}」上下文，请稍候…", is_error=False)
            return

        self._loading_tools.add(tool.tool_id)
        self._launching = bool(self._loading_tools)
        self._show_feedback(f"正在读取「{tool.name}」上下文…", is_error=False)

        def worker() -> None:
            try:
                service = self._service.create_tool_service(tool.tool_id)
                context = service.load_context()
                if tool.tool_id in ("fengbian_2l", "fengbian_4l") and not getattr(context, "missing_layers", ()):
                    res = service.run(FengbianRequest(context.job, context.step, context.mode))
                    if res.ok:
                        msg = res.message or f"{context.title}已完成。"
                        self.tool_ready.emit((tool.tool_id, None, None, DockLaunchResult(True, tool.tool_id, msg)))
                    else:
                        msg = res.message or f"{context.title}执行失败。"
                        self.tool_ready.emit((tool.tool_id, None, None, DockLaunchResult(False, tool.tool_id, msg)))
                    return
                self.tool_ready.emit((tool.tool_id, service, context, None))
            except Exception as exc:
                self.tool_ready.emit(
                    (tool.tool_id, None, None, DockLaunchResult(False, tool.tool_id, f"启动{tool.name}失败：{exc}"))
                )

        threading.Thread(target=worker, daemon=True).start()

    def _on_tool_ready(self, payload: object) -> None:
        tool_id, service, context, direct_result = payload  # type: ignore[misc]
        self._loading_tools.discard(tool_id)
        self._launching = bool(self._loading_tools)
        if self._closed:
            return
        if direct_result is not None:
            self._on_launch_finished(direct_result)
            return

        tool = self._tools_by_id.get(tool_id)
        tool_name = tool.name if tool is not None else tool_id
        factory = self._window_factory(tool_id)
        if factory is None:
            self._on_launch_finished(DockLaunchResult(False, tool_id, f"未注册工具窗体：{tool_id}"))
            return

        try:
            win = factory(service, context, parent=None)
            dlg = win.open_modeless()
        except Exception as exc:
            self._on_launch_finished(DockLaunchResult(False, tool_id, f"打开「{tool_name}」窗体失败：{exc}"))
            return

        self._open_windows[tool_id] = win

        def _unregister(tid: str = tool_id, w: object = win) -> None:
            if self._open_windows.get(tid) is w:
                self._open_windows.pop(tid, None)

        if hasattr(dlg, "window_closed"):
            dlg.window_closed.connect(_unregister)
        prefix = "预览模式：" if self._preview_mode else ""
        self._on_launch_finished(DockLaunchResult(True, tool_id, f"{prefix}已打开「{tool_name}」"))

    def _on_launch_finished(self, result: DockLaunchResult) -> None:
        self._launching = bool(self._loading_tools)
        if result.ok:
            self._show_feedback(result.message or "执行完成", is_error=False)
            QTimer.singleShot(3000, lambda: self.feedback_label.setVisible(False))
        else:
            self._show_feedback(result.message or "启动失败", is_error=True)

    def _show_feedback(self, text: str, is_error: bool) -> None:
        self._feedback_is_error = bool(is_error)
        self._refresh_feedback_style()
        self.feedback_label.setText(text)
        self.feedback_label.setVisible(True)

    def _refresh_feedback_style(self) -> None:
        bg = COLORS.status_danger_bg if self._feedback_is_error else COLORS.bg_selected
        fg = COLORS.status_danger_fg if self._feedback_is_error else COLORS.brand_fg
        bd = COLORS.status_danger_border if self._feedback_is_error else COLORS.border_brand
        self.feedback_label.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {bd};"
            f"border-radius: {RADII.control}px; padding: 6px 10px; font-size: {FONTS.small_size}px;"
        )

    def _refresh_connection_async(self) -> None:
        def worker() -> None:
            try:
                status = self._service.check_connection()
            except Exception as exc:
                status = GenesisConnectionStatus(connected=False, message=f"检测异常：{exc}")
            self.connection_updated.emit(status)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_connection_status(self, status: GenesisConnectionStatus) -> None:
        self._last_connected = bool(status.connected)
        self._refresh_status_card_style()
        self._raw_status_text = status.message or ("已连接" if status.connected else "未连接")
        self._update_elided_status_text()
        self.status_text.setToolTip(status.session_id or self._raw_status_text)

    def _refresh_status_card_style(self) -> None:
        color = COLORS.brand_accent if self._last_connected else COLORS.text_muted
        self._set_dot_color(color)
        if self._last_connected:
            self.status_card.setStyleSheet(
                f"QFrame {{ background-color: {COLORS.bg_header_tint};"
                f"border: 1px solid {COLORS.border_brand}; border-radius: {RADII.card}px; }}"
            )
        else:
            self.status_card.setStyleSheet("")

    def _update_elided_status_text(self) -> None:
        avail = max(90, self.status_text.width() or 140)
        fm = QFontMetrics(self.status_text.font())
        self.status_text.setText(fm.elidedText(self._raw_status_text, Qt.ElideRight, avail))

    def _set_dot_color(self, color: str) -> None:
        css = f"background-color: {color}; border-radius: 4px;"
        self.status_dot.setStyleSheet(css)
        if hasattr(self, "collapsed_dot"):
            self.collapsed_dot.setStyleSheet(css)

    def _apply_geometry(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        height = min(geo.height() - _EDGE_MARGIN * 2, max(520, int(geo.height() * 0.84)))
        width = _COLLAPSED_WIDTH if self._collapsed else min(_EXPANDED_WIDTH, int(geo.width() * 0.28))
        y = geo.y() + max(_EDGE_MARGIN, (geo.height() - height) // 2)
        if self._dock_side == "left":
            x = geo.x() + _EDGE_MARGIN
        else:
            x = geo.x() + geo.width() - width - _EDGE_MARGIN
        self.setMinimumWidth(width)
        self.setMaximumWidth(width)
        self.setGeometry(x, y, width, height)
        self.btn_collapse.setIcon(
            make_vector_icon(
                "collapse_left" if self._dock_side == "left" else "collapse_right",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_expand.setIcon(
            make_vector_icon(
                "collapse_right" if self._dock_side == "left" else "collapse_left",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self._update_elided_status_text()

    def _on_toggle_theme(self) -> None:
        self._liquid_controller.toggle(origin_widget=self.btn_theme)

    def _apply_theme_from_controller(self, theme: str) -> None:
        get_theme_manager().apply_theme(theme, persist=True)

    def _on_theme_changed(self, theme: str) -> None:
        self._liquid_controller.sync_theme_state(theme)
        self._refresh_theme_styles()

    def _on_menu_scrolled(self, _value: int) -> None:
        if hasattr(self, "_liquid_controller") and self._liquid_controller.is_animating:
            self._liquid_controller.cancel_and_commit()

    def _refresh_theme_styles(self) -> None:
        is_dark = get_theme_manager().current_theme == THEME_DARK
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
                "collapse_left" if self._dock_side == "left" else "collapse_right",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_expand.setIcon(
            make_vector_icon(
                "collapse_right" if self._dock_side == "left" else "collapse_left",
                size=14,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )
        self.btn_close.setIcon(
            make_vector_icon("close", size=14, color=COLORS.text_secondary, active_color=COLORS.status_danger_fg)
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
        self._collapsed_vertical_text.setStyleSheet(
            f"color: {COLORS.brand_fg}; font-weight: 700; font-size: {FONTS.small_size}px;"
            "background: transparent; border: none;"
        )
        if hasattr(self, "_recent_title"):
            self._recent_title.setStyleSheet(
                f"color: {COLORS.brand_fg}; font-size: {FONTS.small_size}px; font-weight: 700;"
                "background: transparent; border: none;"
            )
        for group_name, sec in self._group_sections.items():
            header_btn: QPushButton = sec["header_btn"]  # type: ignore[assignment]
            name_lbl: QLabel = sec["name_lbl"]  # type: ignore[assignment]
            count_lbl: QLabel = sec["count_lbl"]  # type: ignore[assignment]
            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = sec["buttons"]  # type: ignore[assignment]
            name_lbl.setStyleSheet(
                f"color: {COLORS.text_secondary}; font-size: {FONTS.small_size}px; font-weight: 700;"
                "background: transparent; border: none;"
            )
            count_lbl.setStyleSheet(
                f"font-family: '{FONTS.mono}', monospace; font-size: {FONTS.small_size}px;"
                f"color: {COLORS.text_muted}; background: transparent; border: none;"
            )
            is_folded = self._group_collapsed.get(group_name, False) and not self.search_input.text().strip()
            header_btn.setIcon(
                make_vector_icon(
                    "chevron_right" if is_folded else "chevron_down",
                    size=13,
                    color=COLORS.text_secondary,
                    active_color=COLORS.brand_fg,
                )
            )
            for _tool, btn in buttons:
                btn._refresh_visuals()
        self._refresh_feedback_style()
        self._refresh_status_card_style()
        self.update()

    def _set_collapsed(self, collapsed: bool) -> None:
        if hasattr(self, "_liquid_controller") and self._liquid_controller.is_animating:
            self._liquid_controller.cancel_and_commit()
        self._collapsed = collapsed
        self.expanded_panel.setVisible(not collapsed)
        self.collapsed_panel.setVisible(collapsed)
        self._apply_geometry()

    def _on_switch_side(self) -> None:
        if hasattr(self, "_liquid_controller") and self._liquid_controller.is_animating:
            self._liquid_controller.cancel_and_commit()
        self._dock_side = "left" if self._dock_side == "right" else "right"
        self._persist_prefs()
        self._apply_geometry()

    def closeEvent(self, event) -> None:
        self._closed = True
        if hasattr(self, "_poll_timer"):
            self._poll_timer.stop()
        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except (TypeError, RuntimeError):
            pass
        for win in list(self._open_windows.values()):
            dlg = getattr(win, "dialog", win)
            try:
                dlg.close()
            except RuntimeError:
                pass
        self._open_windows.clear()
        if hasattr(self, "_liquid_controller"):
            self._liquid_controller.cleanup()
        super().closeEvent(event)

    def _on_toggle_pin(self, checked: bool) -> None:
        self._pinned = checked
        self.btn_pin.setProperty("checked", "true" if checked else "false")
        self.btn_pin.style().unpolish(self.btn_pin)
        self.btn_pin.style().polish(self.btn_pin)
        set_window_topmost(self, checked)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._collapsed:
                self._set_collapsed(False)
                event.accept()
                return
            if self.drag_bar.geometry().contains(event.pos()):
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
            screen = QApplication.primaryScreen()
            if screen is not None:
                geo = screen.availableGeometry()
                center_x = self.x() + self.width() // 2
                self._dock_side = "left" if center_x < geo.x() + geo.width() // 2 else "right"
                self._persist_prefs()
                self._apply_geometry()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._brought_once:
            self._brought_once = True
            QTimer.singleShot(0, lambda: bring_to_front(self, keep_on_top=self._pinned))


class DockWindow:
    """贴边侧栏主窗体封装。"""

    def __init__(self, service: DockServiceProtocol, *, preview_mode: bool = False) -> None:
        self._app = ensure_qt_app()
        self.widget = _DockWidget(service, preview_mode=preview_mode)

    def show(self) -> int:
        self.widget.show()
        bring_to_front(self.widget, keep_on_top=True)
        return self._app.exec_()


class _PreviewDockService:
    """离线预览模式使用的模拟服务，直接复用后端 TOOLS 单一真源目录。"""

    def list_tools(self) -> Tuple[DockToolItem, ...]:
        return TOOLS

    def list_groups(self) -> Tuple[str, ...]:
        return GROUP_ORDER

    def check_connection(self) -> GenesisConnectionStatus:
        return GenesisConnectionStatus(
            connected=True,
            session_id="preview@local",
            message="已连接（预览）",
        )

    def create_tool_service(self, tool_id: str) -> object:
        services = {
            "makedwg": _PreviewMockService,
            "fengbian_2l": lambda: _PreviewFengbianService("2l", simulate_missing=True),
            "fengbian_4l": lambda: _PreviewFengbianService("4l", simulate_missing=True),
            "output_tgz": _PreviewOutputTgzService,
            "output_dxf": _PreviewOutputDxfService,
            "output_gerber": _PreviewOutputGerberService,
            "output_drl": _PreviewOutputDrlService,
            "stretch_edge": _PreviewStretchEdgeService,
            "align_frame": _PreviewAlignFrameService,
            "add_mark_smt": _PreviewAddMarkSmtService,
            "endhole": _PreviewEndholeService,
            "gold_area": _PreviewGoldAreaService,
            "slot_add_one": _PreviewSlotAddOneService,
            "delete_dup_hole": _PreviewDeleteDupHoleService,
            "line_check": _PreviewLineCheckService,
            "netlist_compare": _PreviewNetlistCompareService,
        }
        factory = services.get(tool_id)
        if factory is None:
            raise ValueError(f"未找到预览工具：{tool_id}")
        return factory()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        DockWindow(_PreviewDockService(), preview_mode=True).show()
