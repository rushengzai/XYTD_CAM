"""鑫盈通达 CAM 贴边侧栏主窗口（护眼松绿 · 精密工作台）。"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter
from PyQt5.QtWidgets import QApplication, QFrame, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QWidget

from .add_mark_smt_window import AddMarkSmtWindow
from .align_frame_window import AlignFrameWindow
from .base_dialog import _HoverMixin, _frame, clear_layout, hbox, make_card, make_label, repolish, vbox
from .contracts import DockLaunchResult, DockToolItem, GenesisConnectionStatus
from .delete_dup_hole_window import DeleteDupHoleWindow
from .endhole_window import EndholeWindow
from .fengbian_window import FengbianWindow
from .gold_area_window import GoldAreaWindow
from .line_check_window import LineCheckWindow
from .liquid_theme import LiquidThemeController, get_theme_manager, load_dock_prefs as _load_dock_prefs, save_dock_prefs as _save_dock_prefs
from .makedwg_window import MakeDwgWindow
from .netlist_compare_window import NetlistCompareWindow
from .output_drl_window import OutputDrlWindow
from .output_dxf_window import OutputDxfWindow
from .output_gerber_window import OutputGerberWindow
from .output_tgz_window import OutputTgzWindow
from .slot_add_one_window import SlotAddOneWindow
from .stretch_edge_window import StretchEdgeWindow
from .tokens import APP_TITLE_DOCK, APP_VERSION, BRAND_SHORT, COLORS, SPACING, THEME_DARK
from .window_utils import (
    apply_window_theme, bring_to_front, ensure_qt_app, install_smooth_scroll, load_logo_pixmap,
    make_vector_icon, set_window_topmost,
)

_EXPANDED_WIDTH, _COLLAPSED_WIDTH, _EDGE_MARGIN = 296, 44, 10
_WINDOW_FACTORIES = {
    "makedwg": MakeDwgWindow, "fengbian_2l": FengbianWindow, "fengbian_4l": FengbianWindow,
    "output_tgz": OutputTgzWindow, "output_dxf": OutputDxfWindow, "output_gerber": OutputGerberWindow,
    "output_drl": OutputDrlWindow, "stretch_edge": StretchEdgeWindow, "align_frame": AlignFrameWindow,
    "add_mark_smt": AddMarkSmtWindow, "endhole": EndholeWindow, "gold_area": GoldAreaWindow,
    "slot_add_one": SlotAddOneWindow, "delete_dup_hole": DeleteDupHoleWindow,
    "line_check": LineCheckWindow, "netlist_compare": NetlistCompareWindow,
}


def _logo_label(parent: QWidget, size: int, *, center: bool = False) -> List[QLabel]:
    pix = load_logo_pixmap(size)
    if pix is None:
        return []
    lbl = QLabel(parent)
    lbl.setPixmap(pix)
    center and lbl.setAlignment(Qt.AlignCenter)
    return [lbl]


class _ToolCardButton(_HoverMixin, QPushButton):
    def __init__(self, tool: DockToolItem, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.tool, self._hovered = tool, False
        self.setProperty("variant", "toolItem")
        self.setEnabled(tool.enabled)
        self.setCursor(QCursor(Qt.PointingHandCursor if tool.enabled else Qt.ArrowCursor))
        self.setFixedHeight(40)
        self.setToolTip("\n".join([f"{tool.name} {tool.badge}".strip()] + ([tool.description] if tool.description else [])))
        if not tool.enabled and tool.badge:
            hbox(None, (make_label(tool.badge, self, badge="planned"), 0, Qt.AlignVCenter), margins=(10, 0, 10, 0), parent=self)

    _refresh_visuals = lambda self: self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p, en, hov = QPainter(self), self.tool.enabled, self._hovered
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(COLORS.border if not en else (COLORS.brand_primary if hov else COLORS.border_brand)))
        p.drawRoundedRect(QRectF(10.0, (self.height() - 18.0) / 2.0, 3.0, 18.0), 1.5, 1.5)
        f = QFont(self.font())
        f.setWeight(QFont.Normal if not en else (QFont.Bold if hov else QFont.DemiBold))
        p.setFont(f)
        p.setPen(QColor(COLORS.text_muted if not en else (COLORS.brand_fg if hov else COLORS.text_primary)))
        rpad = 64 if (not en and self.tool.badge) else 10
        p.drawText(QRectF(21.0, 0.0, max(20.0, self.width() - 21.0 - rpad), float(self.height())), Qt.AlignVCenter | Qt.AlignLeft, self.tool.name)
        p.end()


class DockWindow(QWidget):
    connection_updated, launch_finished, tool_ready = pyqtSignal(object), pyqtSignal(object), pyqtSignal(object)

    def __init__(self, service: Any, preview_mode: bool = False) -> None:
        self._app = ensure_qt_app()
        super().__init__()
        self._service, self._preview_mode = service, preview_mode
        self._tools: Tuple[DockToolItem, ...] = service.list_tools()
        self._tools_by_id = {t.tool_id: t for t in self._tools}
        raw_groups = getattr(service, "list_groups", None)
        self._group_order: Tuple[str, ...] = tuple(raw_groups()) if callable(raw_groups) else ()
        prefs = {} if preview_mode else _load_dock_prefs()
        self._dock_side = prefs.get("dock_side") if prefs.get("dock_side") in ("left", "right") else "right"
        raw_folded = prefs.get("group_collapsed")
        self._group_collapsed: Dict[str, bool] = {str(k): bool(v) for k, v in raw_folded.items()} if isinstance(raw_folded, dict) else {}
        self._collapsed = self._launching = self._closed = self._brought_once = self._last_connected = self._feedback_is_error = False
        self._pinned, self._loading_tools, self._open_windows = True, set(), {}
        self._raw_status_text, self._drag_offset = "检测连接中…", None
        self._group_sections: "OrderedDict[str, Dict[str, object]]" = OrderedDict()

        self.setWindowTitle(APP_TITLE_DOCK)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window | Qt.WindowStaysOnTopHint)
        self.setProperty("canvas", True)
        apply_window_theme(self)
        self.connection_updated.connect(self._apply_connection_status)
        self.launch_finished.connect(self._on_launch_finished)
        self.tool_ready.connect(self._on_tool_ready)

        self.shell = _frame(self, "dockShell")
        vbox(self.shell, spacing=0, margins=0, parent=self)
        self.expanded_panel, self.collapsed_panel = self._build_expanded_panel(), self._build_collapsed_panel()
        self.collapsed_panel.hide()
        vbox((self.expanded_panel, 1), (self.collapsed_panel, 1), spacing=0, margins=0, parent=self.shell)
        self._set_dot_color(COLORS.text_muted)
        self._init_menu_sections()
        self._filter_groups()
        self._liquid_controller = LiquidThemeController(self, initial_theme=get_theme_manager().current_theme, apply_theme_fn=lambda t: get_theme_manager().apply_theme(t, persist=True))
        get_theme_manager().theme_changed.connect(self._on_theme_changed)
        self._refresh_theme_styles()
        self._apply_geometry()
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(8000)
        self._poll_timer.timeout.connect(self._refresh_connection_async)
        self._poll_timer.start()
        QTimer.singleShot(150, self._refresh_connection_async)

    def _build_expanded_panel(self) -> QWidget:
        panel = QWidget(self.shell)
        top_card = _frame(panel, "headerCard")
        self.btn_theme = self._make_icon_btn("moon", "切换深色主题", clicked=self._on_toggle_theme)
        self.btn_pin = self._make_icon_btn("pin", "切换始终置顶", checkable=True, checked=True, filled_when_active=True)
        self.btn_pin.toggled.connect(self._on_toggle_pin)
        self.btn_side = self._make_icon_btn("swap", "切换贴靠左/右侧边缘", clicked=self._on_switch_side)
        self.btn_collapse = self._make_icon_btn("collapse_right", "折叠为贴边窄条", clicked=lambda: self._set_collapsed(True))
        self._top_sep = QFrame(top_card)
        self._top_sep.setFixedSize(1, 14)
        self.btn_close = self._make_icon_btn("close", "退出工作台", danger=True, clicked=self.close)
        hbox(*_logo_label(top_card, 20), (make_label(BRAND_SHORT, top_card, role="brandTitle"), 1), self.btn_theme, self.btn_pin, self.btn_side,
             self.btn_collapse, (self._top_sep, 0, Qt.AlignVCenter), self.btn_close, spacing=2, margins=(8, 7, 6, 7), parent=top_card)
        self.drag_bar = top_card
        self.search_input = QLineEdit(panel)
        self.search_input.setPlaceholderText("搜索功能…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._filter_groups)
        scroll = self._menu_scroll = QScrollArea(panel)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(scroll, step_px=48)
        scroll.verticalScrollBar().valueChanged.connect(lambda _v: self._cancel_anim())
        self.menu_container = QWidget()
        self.menu_layout = vbox(margins=(0, 0, 2, 0), parent=self.menu_container)
        scroll.setWidget(self.menu_container)
        self.feedback_label = make_label("", panel, wrap=True)
        self.feedback_label.setVisible(False)
        self.status_card = _frame(panel, "card")
        self.status_dot = QLabel(self.status_card)
        self.status_dot.setFixedSize(8, 8)
        self.status_text = make_label("检测连接中…", self.status_card, role="secondary")
        self.status_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.btn_refresh = self._make_icon_btn("refresh", "重新检测 Genesis 连接", clicked=self._refresh_connection_async)
        hbox(self.status_dot, (self.status_text, 1), self.btn_refresh, make_label(APP_VERSION, self.status_card, badge="monoNeutral"), spacing=6, margins=(10, 7, 10, 7), parent=self.status_card)
        vbox(top_card, self.search_input, (scroll, 1), self.feedback_label, self.status_card, margins=SPACING.sm, parent=panel)
        return panel

    def _build_collapsed_panel(self) -> QWidget:
        panel = QWidget(self.shell)
        panel.setObjectName("collapsedDock")
        panel.setCursor(QCursor(Qt.PointingHandCursor))
        panel.setToolTip("点击展开鑫盈通达工作台")
        self.btn_expand = self._make_icon_btn("collapse_left", "展开鑫盈通达工作台", clicked=lambda: self._set_collapsed(False))
        self._collapsed_vertical_text = make_label("鑫\n盈\n通\n达\n\nC\nA\nM", panel, role="accentTitle")
        self._collapsed_vertical_text.setAlignment(Qt.AlignCenter)
        self.collapsed_dot = QLabel(panel)
        self.collapsed_dot.setFixedSize(8, 8)
        vbox(*_logo_label(panel, 22, center=True), (self.btn_expand, 0, Qt.AlignHCenter), (self._collapsed_vertical_text, 1), (self.collapsed_dot, 0, Qt.AlignHCenter), margins=(4, 10, 4, 10), parent=panel).setAlignment(Qt.AlignHCenter)
        return panel

    def _make_icon_btn(self, icon_name: str, tooltip: str, checkable: bool = False, checked: bool = False, *,
                       danger: bool = False, filled_when_active: bool = False, clicked=None) -> QPushButton:
        btn = QPushButton("")
        btn.setProperty("variant", "iconDanger" if danger else "icon")
        btn.setFixedSize(26, 26)
        btn.setIcon(make_vector_icon(icon_name, size=14, active_color=COLORS.status_danger_fg if danger else None, filled_when_active=filled_when_active))
        btn.setIconSize(QSize(14, 14))
        btn.setToolTip(tooltip)
        btn.setCursor(QCursor(Qt.PointingHandCursor))
        if checkable:
            btn.setCheckable(True)
            btn.setChecked(checked)
            btn.setProperty("checked", "true" if checked else "false")
        if clicked is not None:
            btn.clicked.connect(clicked)
        return btn

    def _persist_prefs(self) -> None:
        if not self._preview_mode:
            data = _load_dock_prefs()
            data.pop("recent_tools", None)
            data.update({"dock_side": self._dock_side, "group_collapsed": self._group_collapsed})
            _save_dock_prefs(data)

    def _init_menu_sections(self) -> None:
        clear_layout(self.menu_layout)
        self._group_sections.clear()
        grouped: "OrderedDict[str, List[DockToolItem]]" = OrderedDict()
        for t in self._tools:
            grouped.setdefault(t.group, []).append(t)
        for gname in list(self._group_order) + [g for g in grouped if g not in self._group_order]:
            items = grouped.get(gname, [])
            card, clay = make_card(self.menu_container, spacing=6)
            clay.setContentsMargins(SPACING.sm, 6, SPACING.sm, SPACING.sm)
            hbtn = QPushButton(card)
            hbtn.setProperty("variant", "groupHeader")
            hbtn.setCursor(QCursor(Qt.PointingHandCursor))
            hbtn.setIconSize(QSize(13, 13))
            hbtn.setFixedHeight(28)
            hbtn.clicked.connect(lambda _c=False, g=gname: self._toggle_group(g))
            nlbl, clbl = make_label(gname, hbtn, role="sectionTitle"), make_label(str(len(items)), hbtn, role="monoSmall")
            for lbl in (nlbl, clbl):
                lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            hbox((nlbl, 1), clbl, spacing=4, margins=(22, 0, 6, 0), parent=hbtn)
            host = QWidget(card)
            buttons = []
            hlay = vbox(spacing=6, margins=0, parent=host)
            for t in items:
                btn = _ToolCardButton(t, host)
                t.enabled and btn.clicked.connect(lambda _c=False, tool=t: self._on_click_tool(tool))
                hlay.addWidget(btn)
                buttons.append((t, btn))
            if not buttons:
                ph = make_label("该分组功能待接入", host, role="muted")
                ph.setContentsMargins(11, 2, 6, 4)
                hlay.addWidget(ph)
            clay.addWidget(hbtn)
            clay.addWidget(host)
            self.menu_layout.addWidget(card)
            self._group_sections[gname] = {"card": card, "header_btn": hbtn, "name_lbl": nlbl, "count_lbl": clbl, "items_host": host, "buttons": buttons}
        self.empty_label = make_label("未匹配到相关功能", self.menu_container, role="muted")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setContentsMargins(0, 24, 0, 0)
        self.empty_label.setVisible(False)
        self.menu_layout.addWidget(self.empty_label)
        self.menu_layout.addStretch(1)

    def _filter_groups(self) -> None:
        kw, any_vis = (self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""), False
        for gname, sec in self._group_sections.items():
            card, hbtn, clbl, host, buttons = sec["card"], sec["header_btn"], sec["count_lbl"], sec["items_host"], sec["buttons"]
            matched = 0
            for t, btn in buttons:
                ok = not kw or kw in " ".join((t.name, t.tool_id, t.group, *t.keywords)).lower()
                btn.setVisible(ok)
                matched += int(ok)
            vis = (not kw) if not buttons else (matched > 0)
            card.setVisible(vis)
            if vis:
                any_vis = True
                folded = self._group_collapsed.get(gname, False) and not kw
                host.setVisible(not folded)
                if buttons:
                    clbl.setText(str(matched))
                hbtn.setIcon(make_vector_icon("chevron_right" if folded else "chevron_down", size=13))
        self.empty_label.setVisible(not any_vis)

    _rebuild_groups = _filter_groups

    def _toggle_group(self, gname: str) -> None:
        self._group_collapsed[gname] = not self._group_collapsed.get(gname, False)
        self._persist_prefs()
        self._filter_groups()

    @staticmethod
    def _window_factory(tool_id: str):
        return _WINDOW_FACTORIES.get(tool_id)

    def wait_for_launches(self, timeout_ms: int = 5000) -> bool:
        dl = time.monotonic() + max(0.05, timeout_ms / 1000.0)
        while self._loading_tools and time.monotonic() < dl:
            QApplication.processEvents()
            time.sleep(0.005)
        QApplication.processEvents()
        return not self._loading_tools

    def _on_click_tool(self, tool: DockToolItem) -> None:
        existing = self._open_windows.get(tool.tool_id)
        if existing is not None:
            dlg = getattr(existing, "dialog", existing)
            try:
                if dlg.isVisible():
                    bring_to_front(dlg, keep_on_top=getattr(dlg, "_pinned", False))
                    self._show_feedback(f"已切回「{tool.name}」窗口", False)
                    QTimer.singleShot(2000, lambda: self.feedback_label.setVisible(False))
                    return
            except RuntimeError:
                pass
            self._open_windows.pop(tool.tool_id, None)
        if tool.tool_id in self._loading_tools:
            self._show_feedback(f"正在读取「{tool.name}」上下文，请稍候…", False)
            return
        self._loading_tools.add(tool.tool_id)
        self._launching = True
        self._show_feedback(f"正在读取「{tool.name}」上下文…", False)

        def worker() -> None:
            try:
                svc = self._service.create_tool_service(tool.tool_id)
                ctx, res = svc.run_if_ready() if tool.tool_id in ("fengbian_2l", "fengbian_4l") else (svc.load_context(), None)
                if res is not None:
                    self.tool_ready.emit((tool.tool_id, None, None, DockLaunchResult(res.ok, tool.tool_id, res.message or (f"{ctx.title}已完成。" if res.ok else f"{ctx.title}执行失败。"))))
                    return
                self.tool_ready.emit((tool.tool_id, svc, ctx, None))
            except Exception as exc:
                self.tool_ready.emit((tool.tool_id, None, None, DockLaunchResult(False, tool.tool_id, f"启动{tool.name}失败：{exc}")))

        threading.Thread(target=worker, daemon=True).start()

    def _on_tool_ready(self, payload: object) -> None:
        tid, svc, ctx, direct = payload  # type: ignore[misc]
        self._loading_tools.discard(tid)
        self._launching = bool(self._loading_tools)
        if self._closed:
            return
        if direct is not None:
            self._on_launch_finished(direct)
            return
        tool, factory = self._tools_by_id.get(tid), self._window_factory(tid)
        tname = tool.name if tool else tid
        if factory is None:
            self._on_launch_finished(DockLaunchResult(False, tid, f"未注册工具窗体：{tid}"))
            return
        try:
            win = factory(svc, ctx, parent=None)
            dlg = win.open_modeless()
        except Exception as exc:
            self._on_launch_finished(DockLaunchResult(False, tid, f"打开「{tname}」窗体失败：{exc}"))
            return
        self._open_windows[tid] = win
        if hasattr(dlg, "window_closed"):
            dlg.window_closed.connect(lambda _t=tid, _w=win: self._open_windows.pop(_t, None) if self._open_windows.get(_t) is _w else None)
        self._on_launch_finished(DockLaunchResult(True, tid, f"{'预览模式：' if self._preview_mode else ''}已打开「{tname}」"))

    def _on_launch_finished(self, result: DockLaunchResult) -> None:
        self._launching = bool(self._loading_tools)
        self._show_feedback(result.message or ("执行完成" if result.ok else "启动失败"), not result.ok)
        if result.ok:
            QTimer.singleShot(3000, lambda: self.feedback_label.setVisible(False))

    def _show_feedback(self, text: str, is_error: bool) -> None:
        self._feedback_is_error = bool(is_error)
        self.feedback_label.setText(text)
        repolish(self.feedback_label, badge="danger" if is_error else "brand")
        self.feedback_label.setVisible(True)

    def _refresh_connection_async(self) -> None:
        def worker() -> None:
            try:
                st = self._service.check_connection()
            except Exception as exc:
                st = GenesisConnectionStatus(connected=False, message=f"检测异常：{exc}")
            self.connection_updated.emit(st)
        threading.Thread(target=worker, daemon=True).start()

    def _apply_connection_status(self, status: GenesisConnectionStatus) -> None:
        self._last_connected = bool(status.connected)
        self._set_dot_color(COLORS.brand_accent if self._last_connected else COLORS.text_muted)
        self._raw_status_text = status.message or ("已连接" if status.connected else "未连接")
        self._update_elided_status_text()
        self.status_text.setToolTip(status.session_id or self._raw_status_text)

    _update_elided_status_text = lambda self: self.status_text.setText(QFontMetrics(self.status_text.font()).elidedText(self._raw_status_text, Qt.ElideRight, max(90, self.status_text.width() or 140)))

    def _set_dot_color(self, color: str) -> None:
        css = f"background:{color};border-radius:4px;"
        self.status_dot.setStyleSheet(css)
        if hasattr(self, "collapsed_dot"):
            self.collapsed_dot.setStyleSheet(css)

    def _apply_geometry(self) -> None:
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        geo = scr.availableGeometry()
        h = min(geo.height() - _EDGE_MARGIN * 2, max(520, int(geo.height() * 0.84)))
        w = _COLLAPSED_WIDTH if self._collapsed else min(_EXPANDED_WIDTH, int(geo.width() * 0.28))
        y = geo.y() + max(_EDGE_MARGIN, (geo.height() - h) // 2)
        x = geo.x() + _EDGE_MARGIN if self._dock_side == "left" else geo.x() + geo.width() - w - _EDGE_MARGIN
        self.setFixedWidth(w)
        self.setGeometry(x, y, w, h)
        self.btn_collapse.setIcon(make_vector_icon("collapse_left" if self._dock_side == "left" else "collapse_right", size=14))
        self.btn_expand.setIcon(make_vector_icon("collapse_right" if self._dock_side == "left" else "collapse_left", size=14))
        self._update_elided_status_text()

    _cancel_anim = lambda self: self._liquid_controller.cancel_and_commit() if hasattr(self, "_liquid_controller") and self._liquid_controller.is_animating else None
    _on_toggle_theme = lambda self: self._liquid_controller.toggle(origin_widget=self.btn_theme)
    _on_theme_changed = lambda self, theme: (self._liquid_controller.sync_theme_state(theme), self._refresh_theme_styles())
    _on_menu_scrolled = lambda self, _v: self._cancel_anim()

    def _refresh_theme_styles(self) -> None:
        is_dark = get_theme_manager().current_theme == THEME_DARK
        self.btn_theme.setIcon(make_vector_icon("sun" if is_dark else "moon", size=14))
        self.btn_theme.setToolTip("切换浅色主题（液体揭示）" if is_dark else "切换深色主题（液体揭示）")
        for btn, icon, extra in (
            (self.btn_pin, "pin", {"filled_when_active": True}), (self.btn_side, "swap", {}),
            (self.btn_collapse, "collapse_left" if self._dock_side == "left" else "collapse_right", {}),
            (self.btn_expand, "collapse_right" if self._dock_side == "left" else "collapse_left", {}),
            (self.btn_close, "close", {"active_color": COLORS.status_danger_fg}), (self.btn_refresh, "refresh", {}),
        ):
            btn.setIcon(make_vector_icon(icon, size=14, **extra))
        self._top_sep.setStyleSheet(f"background:{COLORS.border};border:none;")
        kw = self.search_input.text().strip()
        for gname, sec in self._group_sections.items():
            sec["header_btn"].setIcon(make_vector_icon("chevron_right" if (self._group_collapsed.get(gname, False) and not kw) else "chevron_down", size=13))  # type: ignore[attr-defined]
        self._set_dot_color(COLORS.brand_accent if self._last_connected else COLORS.text_muted)
        self.update()

    def _set_collapsed(self, collapsed: bool) -> None:
        self._cancel_anim()
        self._collapsed = collapsed
        self.expanded_panel.setVisible(not collapsed)
        self.collapsed_panel.setVisible(collapsed)
        self._apply_geometry()

    def _on_switch_side(self) -> None:
        self._cancel_anim()
        self._dock_side = "left" if self._dock_side == "right" else "right"
        self._persist_prefs()
        self._apply_geometry()

    def closeEvent(self, event) -> None:
        self._closed = True
        hasattr(self, "_poll_timer") and self._poll_timer.stop()
        try:
            get_theme_manager().theme_changed.disconnect(self._on_theme_changed)
        except (TypeError, RuntimeError):
            pass
        for win in list(self._open_windows.values()):
            try:
                getattr(win, "dialog", win).close()
            except RuntimeError:
                pass
        self._open_windows.clear()
        hasattr(self, "_liquid_controller") and self._liquid_controller.cleanup()
        super().closeEvent(event)

    def _on_toggle_pin(self, checked: bool) -> None:
        self._pinned = checked
        repolish(self.btn_pin, checked="true" if checked else "false")
        set_window_topmost(self, checked)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._collapsed:
                return self._set_collapsed(False), event.accept()
            if self.drag_bar.geometry().contains(event.pos()):
                self._drag_offset = event.globalPos() - self.frameGeometry().topLeft()
                return event.accept()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPos() - self._drag_offset)
            return event.accept()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            scr = QApplication.primaryScreen()
            if scr is not None:
                geo = scr.availableGeometry()
                self._dock_side = "left" if (self.x() + self.width() // 2) < (geo.x() + geo.width() // 2) else "right"
                self._persist_prefs()
                self._apply_geometry()
            return event.accept()
        super().mouseReleaseEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._brought_once:
            self._brought_once = True
            QTimer.singleShot(0, lambda: bring_to_front(self, keep_on_top=self._pinned))

    widget = property(lambda self: self)

    def run(self) -> int:
        self.show()
        bring_to_front(self, keep_on_top=True)
        return self._app.exec_()
