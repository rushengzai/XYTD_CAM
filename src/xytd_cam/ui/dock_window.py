"""鑫盈通达 CAM 贴边侧栏主窗口（护眼松绿 · 精密工作台）。"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PyQt5.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.dock import TOOLS

from .add_mark_smt_window import AddMarkSmtWindow, _PreviewAddMarkSmtService
from .align_frame_window import AlignFrameWindow, _PreviewAlignFrameService
from .contracts import (
    DockLaunchResult,
    DockServiceProtocol,
    DockToolItem,
    GenesisConnectionStatus,
)
from .endhole_window import EndholeWindow, _PreviewEndholeService
from .fengbian_window import FengbianWindow, _PreviewFengbianService
from .makedwg_window import MakeDwgWindow, _PreviewMockService
from .output_drl_window import OutputDrlWindow, _PreviewOutputDrlService
from .output_dxf_window import OutputDxfWindow, _PreviewOutputDxfService
from .output_gerber_window import OutputGerberWindow, _PreviewOutputGerberService
from .output_tgz_window import OutputTgzWindow, _PreviewOutputTgzService
from .stretch_edge_window import StretchEdgeWindow, _PreviewStretchEdgeService
from .tokens import (
    APP_TITLE_DOCK,
    APP_VERSION,
    BRAND_SHORT,
    COLORS,
    FONTS,
    RADII,
    SPACING,
)
from .window_utils import (
    bring_to_front,
    ensure_qt_app,
    install_smooth_scroll,
    load_logo_pixmap,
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

_EXPANDED_WIDTH = 288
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
            name_color = COLORS.brand_primary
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
    """无边框贴边侧栏本体，支持折叠、左右贴边吸附、搜索与后台调起子模块。"""

    connection_updated = pyqtSignal(object)
    launch_finished = pyqtSignal(object)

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
        self._collapsed = False
        prefs = {} if preview_mode else _load_dock_prefs()
        raw_side = prefs.get("dock_side")
        self._dock_side = raw_side if raw_side in ("left", "right") else "right"
        self._pinned = True
        self._launching = False
        self._drag_offset: Optional[QPoint] = None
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

        self._build_ui()
        self._rebuild_groups()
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

    def _build_expanded_panel(self) -> QWidget:
        panel = QWidget(self.shell)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        layout.setSpacing(SPACING.sm)

        # 1. 顶部品牌 + 操作按钮栏（带松林绿识别顶边，可拖拽）
        top_card = QFrame(panel)
        top_card.setProperty("headerCard", True)
        top_layout = QHBoxLayout(top_card)
        top_layout.setContentsMargins(10, 8, 8, 8)
        top_layout.setSpacing(6)

        pix = load_logo_pixmap(22)
        if pix is not None:
            logo = QLabel(top_card)
            logo.setPixmap(pix)
            top_layout.addWidget(logo)

        title = QLabel(BRAND_SHORT, top_card)
        title.setProperty("role", "brandTitle")
        top_layout.addWidget(title, 1)

        self.btn_pin = self._make_icon_btn("📌", "切换始终置顶", checkable=True, checked=True)
        self.btn_pin.toggled.connect(self._on_toggle_pin)
        top_layout.addWidget(self.btn_pin)

        self.btn_side = self._make_icon_btn("⇄", "切换贴靠左/右侧边缘")
        self.btn_side.clicked.connect(self._on_switch_side)
        top_layout.addWidget(self.btn_side)

        self.btn_collapse = self._make_icon_btn("»", "折叠为贴边窄条")
        self.btn_collapse.clicked.connect(lambda: self._set_collapsed(True))
        top_layout.addWidget(self.btn_collapse)

        self.btn_close = self._make_icon_btn("✕", "退出工作台")
        self.btn_close.clicked.connect(self.close)
        top_layout.addWidget(self.btn_close)

        self.drag_bar = top_card
        layout.addWidget(top_card)

        # 2. 即时搜索框
        self.search_input = QLineEdit(panel)
        self.search_input.setPlaceholderText("搜索功能…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._rebuild_groups)
        layout.addWidget(self.search_input)

        # 3. 可滚动分组菜单区
        scroll = QScrollArea(panel)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(scroll, step_px=48)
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
        self.feedback_label.setStyleSheet(
            f"background-color: {COLORS.bg_selected}; color: {COLORS.brand_primary};"
            f"border-radius: {RADII.control}px; padding: 6px 8px; font-size: {FONTS.small_size}px;"
        )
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
        st_layout.addWidget(self.status_text, 1)

        btn_refresh = self._make_icon_btn("↻", "重新检测 Genesis 连接")
        btn_refresh.clicked.connect(self._refresh_connection_async)
        st_layout.addWidget(btn_refresh)

        ver = QLabel(APP_VERSION, self.status_card)
        ver.setProperty("badge", "neutral")
        st_layout.addWidget(ver)

        layout.addWidget(self.status_card)
        self._set_dot_color(COLORS.text_muted)
        return panel

    def _build_collapsed_panel(self) -> QWidget:
        panel = QWidget(self.shell)
        panel.setCursor(QCursor(Qt.PointingHandCursor))
        panel.setStyleSheet(
            f"background-color: {COLORS.bg_header_tint};"
            f"border-top: 3px solid {COLORS.brand_primary};"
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

        self.btn_expand = self._make_icon_btn("«", "展开鑫盈通达工作台")
        self.btn_expand.clicked.connect(lambda: self._set_collapsed(False))
        layout.addWidget(self.btn_expand, 0, Qt.AlignHCenter)

        vertical_text = QLabel("鑫\n盈\n通\n达\n\nC\nA\nM", panel)
        vertical_text.setAlignment(Qt.AlignCenter)
        vertical_text.setStyleSheet(
            f"color: {COLORS.brand_primary}; font-weight: 700; font-size: 11px;"
            "background: transparent; border: none;"
        )
        layout.addWidget(vertical_text, 1)

        self.collapsed_dot = QLabel(panel)
        self.collapsed_dot.setFixedSize(8, 8)
        layout.addWidget(self.collapsed_dot, 0, Qt.AlignHCenter)
        return panel

    def _make_icon_btn(
        self,
        text: str,
        tooltip: str,
        checkable: bool = False,
        checked: bool = False,
    ) -> QPushButton:
        btn = QPushButton(text)
        btn.setProperty("variant", "icon")
        btn.setFixedSize(26, 26)
        btn.setToolTip(tooltip)
        btn.setCursor(QCursor(Qt.PointingHandCursor))
        if checkable:
            btn.setCheckable(True)
            btn.setChecked(checked)
            btn.setProperty("checked", "true" if checked else "false")
        return btn

    def _clear_layout(self, layout: QVBoxLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _persist_prefs(self) -> None:
        if self._preview_mode:
            return
        _save_dock_prefs(
            {
                "dock_side": self._dock_side,
                "group_collapsed": self._group_collapsed,
                "recent_tools": self._recent_ids[:_MAX_RECENT_TOOLS],
            }
        )

    def _record_recent(self, tool_id: str) -> None:
        if tool_id not in self._tools_by_id:
            return
        updated = [tool_id] + [tid for tid in self._recent_ids if tid != tool_id]
        self._recent_ids = updated[:_MAX_RECENT_TOOLS]
        self._persist_prefs()
        if not self.search_input.text().strip():
            self._rebuild_groups()

    def _build_recent_card(self) -> Optional[QFrame]:
        recent_tools = [
            self._tools_by_id[tid]
            for tid in self._recent_ids
            if tid in self._tools_by_id and self._tools_by_id[tid].enabled
        ]
        if not recent_tools:
            return None
        card = QFrame(self.menu_container)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 9)
        layout.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        title = QLabel("最近常用", card)
        title.setProperty("role", "secondary")
        title.setStyleSheet(
            f"color: {COLORS.brand_primary}; font-size: {FONTS.small_size}px; font-weight: 700;"
            "background: transparent; border: none;"
        )
        hdr.addWidget(title)
        hdr.addStretch(1)
        layout.addLayout(hdr)

        chips = QHBoxLayout()
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(6)
        for tool in recent_tools:
            btn = QPushButton(tool.name, card)
            btn.setProperty("variant", "recentChip")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            tip_parts = [f"{tool.name} {tool.badge}".strip()]
            if tool.description:
                tip_parts.append(tool.description)
            btn.setToolTip("\n".join(tip_parts))
            btn.clicked.connect(lambda _checked=False, t=tool: self._on_click_tool(t))
            chips.addWidget(btn)
        chips.addStretch(1)
        layout.addLayout(chips)
        return card

    def _rebuild_groups(self) -> None:
        self._clear_layout(self.menu_layout)
        keyword = self.search_input.text().strip().lower()

        if not keyword:
            recent_card = self._build_recent_card()
            if recent_card is not None:
                self.menu_layout.addWidget(recent_card)

        grouped: "OrderedDict[str, List[DockToolItem]]" = OrderedDict()
        for tool in self._tools:
            if keyword:
                haystack = " ".join((tool.name, tool.tool_id, tool.group, *tool.keywords)).lower()
                if keyword not in haystack:
                    continue
            grouped.setdefault(tool.group, []).append(tool)

        if not grouped:
            empty = QLabel("未匹配到相关功能", self.menu_container)
            empty.setAlignment(Qt.AlignCenter)
            empty.setProperty("role", "muted")
            empty.setContentsMargins(0, 24, 0, 0)
            self.menu_layout.addWidget(empty)
            self.menu_layout.addStretch(1)
            return

        for group_name, items in grouped.items():
            is_folded = self._group_collapsed.get(group_name, False) and not keyword
            card = QFrame(self.menu_container)
            card.setProperty("card", True)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(SPACING.sm, 6, SPACING.sm, SPACING.sm)
            card_layout.setSpacing(6)

            arrow = "▸" if is_folded else "▾"
            header_btn = QPushButton(f"{arrow}  {group_name} ({len(items)})", card)
            header_btn.setProperty("variant", "groupHeader")
            header_btn.setCursor(QCursor(Qt.PointingHandCursor))
            header_btn.clicked.connect(lambda _checked=False, g=group_name: self._toggle_group(g))
            card_layout.addWidget(header_btn)

            if not is_folded:
                for tool in items:
                    btn = _ToolCardButton(tool, card)
                    if tool.enabled:
                        btn.clicked.connect(lambda _checked=False, t=tool: self._on_click_tool(t))
                    card_layout.addWidget(btn)

            self.menu_layout.addWidget(card)

        self.menu_layout.addStretch(1)

    def _toggle_group(self, group_name: str) -> None:
        self._group_collapsed[group_name] = not self._group_collapsed.get(group_name, False)
        self._persist_prefs()
        self._rebuild_groups()

    def _on_click_tool(self, tool: DockToolItem) -> None:
        self._record_recent(tool.tool_id)
        if self._preview_mode:
            if tool.tool_id == "makedwg":
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                MakeDwgWindow(_PreviewMockService(), parent=self).show()
                return
            if tool.tool_id in ("fengbian_2l", "fengbian_4l"):
                mode = "4l" if tool.tool_id == "fengbian_4l" else "2l"
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                FengbianWindow(_PreviewFengbianService(mode), parent=self).show()
                return
            if tool.tool_id == "output_tgz":
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                OutputTgzWindow(_PreviewOutputTgzService(), parent=self).show()
                return
            if tool.tool_id == "output_dxf":
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                OutputDxfWindow(_PreviewOutputDxfService(), parent=self).show()
                return
            if tool.tool_id == "output_gerber":
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                OutputGerberWindow(_PreviewOutputGerberService(), parent=self).show()
                return
            if tool.tool_id == "output_drl":
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                OutputDrlWindow(_PreviewOutputDrlService(), parent=self).show()
                return
            if tool.tool_id == "stretch_edge":
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                StretchEdgeWindow(_PreviewStretchEdgeService(), parent=self).show()
                return
            if tool.tool_id == "align_frame":
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                AlignFrameWindow(_PreviewAlignFrameService(), parent=self).show()
                return
            if tool.tool_id == "add_mark_smt":
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                AddMarkSmtWindow(_PreviewAddMarkSmtService(), parent=self).show()
                return
            if tool.tool_id == "endhole":
                self._show_feedback(f"预览模式：已打开「{tool.name}」子页面", is_error=False)
                EndholeWindow(_PreviewEndholeService(), parent=self).show()
                return

        if self._launching:
            self._show_feedback("已有模块正在启动，请稍候…", is_error=False)
            return

        self._launching = True
        self._show_feedback(f"正在调用 Genesis 启动「{tool.name}」…", is_error=False)

        def worker() -> None:
            try:
                result = self._service.launch_tool(tool.tool_id)
            except Exception as exc:
                result = DockLaunchResult(ok=False, tool_id=tool.tool_id, message=str(exc))
            self.launch_finished.emit(result)

        threading.Thread(target=worker, daemon=True).start()

    def _on_launch_finished(self, result: DockLaunchResult) -> None:
        self._launching = False
        if result.ok:
            self._show_feedback(result.message or "执行完成", is_error=False)
            QTimer.singleShot(3000, lambda: self.feedback_label.setVisible(False))
        else:
            self._show_feedback(result.message or "启动失败", is_error=True)

    def _show_feedback(self, text: str, is_error: bool) -> None:
        bg = COLORS.status_danger_bg if is_error else COLORS.bg_selected
        fg = COLORS.status_danger_fg if is_error else COLORS.brand_primary
        bd = COLORS.status_danger_border if is_error else COLORS.border_brand
        self.feedback_label.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {bd};"
            f"border-radius: {RADII.control}px; padding: 6px 10px; font-size: {FONTS.small_size}px;"
        )
        self.feedback_label.setText(text)
        self.feedback_label.setVisible(True)

    def _refresh_connection_async(self) -> None:
        def worker() -> None:
            try:
                status = self._service.check_connection()
            except Exception as exc:
                status = GenesisConnectionStatus(connected=False, message=f"检测异常：{exc}")
            self.connection_updated.emit(status)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_connection_status(self, status: GenesisConnectionStatus) -> None:
        color = COLORS.brand_accent if status.connected else COLORS.text_muted
        self._set_dot_color(color)
        if status.connected:
            self.status_card.setStyleSheet(
                f"QFrame {{ background-color: {COLORS.bg_header_tint};"
                f"border: 1px solid {COLORS.border_brand}; border-radius: {RADII.card}px; }}"
            )
        else:
            self.status_card.setStyleSheet("")
        self.status_text.setText(status.message or ("已连接" if status.connected else "未连接"))
        self.status_text.setToolTip(status.session_id or status.message)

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
        self.setGeometry(x, y, width, height)
        self.btn_collapse.setText("«" if self._dock_side == "left" else "»")
        self.btn_expand.setText("»" if self._dock_side == "left" else "«")

    def _set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self.expanded_panel.setVisible(not collapsed)
        self.collapsed_panel.setVisible(collapsed)
        self._apply_geometry()

    def _on_switch_side(self) -> None:
        self._dock_side = "left" if self._dock_side == "right" else "right"
        self._persist_prefs()
        self._apply_geometry()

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

    def check_connection(self) -> GenesisConnectionStatus:
        return GenesisConnectionStatus(
            connected=True,
            session_id="preview@local",
            message="已连接（预览）",
        )

    def launch_tool(self, tool_id: str) -> DockLaunchResult:
        return DockLaunchResult(ok=True, tool_id=tool_id, message=f"已触发 {tool_id}")


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        DockWindow(_PreviewDockService(), preview_mode=True).show()
