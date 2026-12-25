"""Dock menu."""

from __future__ import annotations

from collections import OrderedDict
from typing import List, Optional, Tuple
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from .contracts import DockToolItem
from .tokens import COLORS, FONTS, SPACING

from .dock_controls import _ChevronIcon, _CollapsibleSection, _GroupHeaderButton, _ToolCardButton


_PREVIOUS_GROUP_NAMES = {
    "单片处理": "单只处理",
    "SET 处理": "SET处理",
    "PNL 处理": "PNL处理",
    "资料导出": "资料输出",
}


class _DockMenu:
    def _init_menu_sections(self) -> None:
        """一次性构建各功能分组与空态提示，后续筛选/折叠仅切换可见性以保留滚动位置。"""
        self._clear_layout(self.menu_layout)
        self._group_sections.clear()
        self._tool_buttons.clear()
        self._keyboard_active_btn = None

        # 1. 按分组常驻卡片（顺序取服务显式目录；未列出的分组按工具出现顺序追加，空分组保留占位）
        grouped: "OrderedDict[str, List[DockToolItem]]" = OrderedDict()
        for tool in self._tools:
            grouped.setdefault(tool.group, []).append(tool)
        group_names: List[str] = [name for name in self._group_order]
        group_names += [name for name in grouped if name not in group_names]

        for group_name in group_names:
            items = grouped.get(group_name, [])
            is_empty = not items
            card = QFrame(self.menu_container)
            if is_empty:
                card.setObjectName("emptyGroupCard")
                card_layout = QHBoxLayout(card)
                card_layout.setContentsMargins(SPACING.sm, 4, SPACING.sm, 4)
                card_layout.setSpacing(SPACING.xs)
            else:
                card.setProperty("dockGroup", True)
                card_layout = QVBoxLayout(card)
                # 收起时卡片高度稍后才更新，避免多余空间把标题和工具项往下推。
                card_layout.setAlignment(Qt.AlignTop)
                card_layout.setContentsMargins(SPACING.sm, 6, SPACING.sm, SPACING.sm)
                card_layout.setSpacing(0)

            chevron = _ChevronIcon(expanded=True, parent=card)
            header_btn = _GroupHeaderButton(chevron, card)
            header_btn.setProperty("variant", "groupHeader")
            header_btn.setCursor(QCursor(Qt.PointingHandCursor))
            header_btn.clicked.connect(lambda _checked=False, g=group_name: self._toggle_group(g))

            hdr_inner = QHBoxLayout(header_btn)
            hdr_inner.setContentsMargins(6, 0, 6, 0)
            hdr_inner.setSpacing(4)
            chevron.setParent(header_btn)
            hdr_inner.addWidget(chevron, 0, Qt.AlignVCenter)
            name_lbl = QLabel(group_name, header_btn)
            name_lbl.setProperty("role", "secondary")
            name_lbl.setStyleSheet(
                f"color: {COLORS.text_secondary}; font-weight: 700;"
                "background: transparent; border: none;"
            )
            name_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            count_lbl = QLabel(str(len(items)), header_btn)
            count_lbl.setProperty("role", "monoSmall")
            count_lbl.setStyleSheet(
                f"font-family: '{FONTS.mono}', monospace;"
                f"color: {COLORS.text_muted}; background: transparent; border: none;"
            )
            count_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            hdr_inner.addWidget(name_lbl, 1)
            hdr_inner.addWidget(count_lbl)
            header_btn.setMinimumHeight(28)

            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = []
            if is_empty:
                # 空分组（如「原稿处理」待接入）收拢为单行轻量占位，保留组头与待接入提示
                items_host: QWidget = QWidget(card)
                items_host.setStyleSheet("background: transparent;")
                items_layout = QHBoxLayout(items_host)
                items_layout.setContentsMargins(0, 0, 0, 0)
                items_layout.setSpacing(0)
                placeholder = QLabel("待接入", items_host)
                placeholder.setProperty("badge", "planned")
                items_layout.addWidget(placeholder, 0, Qt.AlignVCenter)
                card_layout.addWidget(header_btn, 1)
                card_layout.addWidget(items_host, 0, Qt.AlignVCenter)
            else:
                collapsible = _CollapsibleSection(card, on_progress=chevron.set_progress)
                for tool in items:
                    btn = _ToolCardButton(tool, collapsible.content_widget)
                    if tool.enabled:
                        btn.clicked.connect(lambda _checked=False, t=tool: self._on_click_tool(t))
                    collapsible.content_layout.addWidget(btn)
                    buttons.append((tool, btn))
                    self._tool_buttons[tool.tool_id] = btn
                    self._sync_tool_button_state(tool.tool_id)
                card_layout.addWidget(header_btn)
                card_layout.addWidget(collapsible)
                items_host = collapsible

            self.menu_layout.addWidget(card)
            self._group_sections[group_name] = {
                "card": card,
                "header_btn": header_btn,
                "chevron": chevron,
                "name_lbl": name_lbl,
                "count_lbl": count_lbl,
                "items_host": items_host,
                "buttons": buttons,
            }

        # 2. 搜索空态提示
        self.empty_label = QLabel("未匹配到相关功能", self.menu_container)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setContentsMargins(0, 24, 0, 0)
        self.empty_label.setVisible(False)
        self.menu_layout.addWidget(self.empty_label)
        self.menu_layout.addStretch(1)

    def _on_view_tab_changed(self, tab: object) -> None:
        self._active_view_tab = str(tab or "all")
        self._filter_groups()

    def _sync_view_tab_labels(self) -> None:
        tabs = getattr(self, "view_tabs", None)
        if tabs is None:
            return
        open_cnt = len(getattr(self, "_open_windows", {}))
        recent_cnt = len(getattr(self, "_recent_tools", ()))
        tabs.setItemText(1, f"常用 ({recent_cnt})" if recent_cnt else "常用")
        tabs.setItemText(2, f"已开 ({open_cnt})" if open_cnt else "已开")

    def _filter_groups(self) -> None:
        keyword = self.search_input.text().strip().lower() if hasattr(self, "search_input") else ""
        active_tab = getattr(self, "_active_view_tab", "all") if not keyword else "all"
        recent_set = set(getattr(self, "_recent_tools", ()))
        open_set = set(getattr(self, "_open_windows", {}).keys())
        any_visible = False
        for group_name, sec in self._group_sections.items():
            card: QFrame = sec["card"]  # type: ignore[assignment]
            chevron: _ChevronIcon = sec["chevron"]  # type: ignore[assignment]
            count_lbl: QLabel = sec["count_lbl"]  # type: ignore[assignment]
            items_host: QWidget = sec["items_host"]  # type: ignore[assignment]
            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = sec["buttons"]  # type: ignore[assignment]

            matched_count = 0
            previous_group = _PREVIOUS_GROUP_NAMES.get(group_name, "").lower()
            for tool, btn in buttons:
                matched = True
                if keyword:
                    haystack = " ".join((tool.name, tool.tool_id, tool.group, *tool.keywords)).lower()
                    matched = keyword in haystack or keyword in previous_group
                elif active_tab == "recent":
                    matched = tool.tool_id in recent_set
                elif active_tab == "open":
                    matched = tool.tool_id in open_set
                btn.setVisible(matched)
                if matched:
                    matched_count += 1

            if not buttons:
                # 空分组无工具可筛：仅在「全部」且无搜索词时常驻显示
                show_empty = (not keyword) and active_tab == "all"
                card.setVisible(show_empty)
                if show_empty:
                    any_visible = True
                    is_folded = self._group_collapsed.get(group_name, False)
                    items_host.setVisible(not is_folded)
                    chevron.set_progress(0.0 if is_folded else 1.0)
                continue

            card.setVisible(matched_count > 0)
            if matched_count == 0:
                continue
            any_visible = True
            force_expand = bool(keyword) or active_tab != "all"
            is_folded = self._group_collapsed.get(group_name, False) and not force_expand
            if isinstance(items_host, _CollapsibleSection):
                items_host.sync_static_state(expanded=not is_folded)
            else:
                items_host.setVisible(not is_folded)
                chevron.set_progress(0.0 if is_folded else 1.0)
            count_lbl.setText(str(matched_count))
        if not any_visible:
            if keyword:
                self.empty_label.setText("未匹配到相关功能")
            elif active_tab == "open":
                self.empty_label.setText("当前暂无已打开的工具窗体")
            elif active_tab == "recent":
                self.empty_label.setText("使用过的常用工具将显示在此处")
            else:
                self.empty_label.setText("未匹配到相关功能")
        self.empty_label.setVisible(not any_visible)
        if keyword:
            candidates = self._visible_enabled_buttons()
            self._set_keyboard_active_button(candidates[0] if candidates else None)
        else:
            self._set_keyboard_active_button(None)

    def _visible_enabled_buttons(self) -> List[_ToolCardButton]:
        result: List[_ToolCardButton] = []
        for sec in self._group_sections.values():
            card: QFrame = sec["card"]  # type: ignore[assignment]
            items_host: QWidget = sec["items_host"]  # type: ignore[assignment]
            buttons: List[Tuple[DockToolItem, _ToolCardButton]] = sec["buttons"]  # type: ignore[assignment]
            if card.isHidden() or not buttons:
                continue
            if isinstance(items_host, _CollapsibleSection):
                if not items_host._expanded or items_host.isHidden():
                    continue
            elif items_host.isHidden():
                continue
            for tool, btn in buttons:
                if tool.enabled and not btn.isHidden():
                    result.append(btn)
        return result

    def _set_keyboard_active_button(self, btn: Optional[_ToolCardButton]) -> None:
        prev = self._keyboard_active_btn
        if prev is btn:
            if btn is not None:
                btn.set_keyboard_active(True)
            return
        if prev is not None:
            try:
                prev.set_keyboard_active(False)
            except RuntimeError:
                pass
        self._keyboard_active_btn = btn
        if btn is not None:
            btn.set_keyboard_active(True)
            if hasattr(self, "_menu_scroll"):
                self._menu_scroll.ensureWidgetVisible(btn, 0, 12)

    def _move_keyboard_selection(self, step: int) -> None:
        candidates = self._visible_enabled_buttons()
        if not candidates:
            self._set_keyboard_active_button(None)
            return
        if self._keyboard_active_btn in candidates:
            idx = (candidates.index(self._keyboard_active_btn) + step) % len(candidates)
        else:
            idx = 0 if step > 0 else len(candidates) - 1
        self._set_keyboard_active_button(candidates[idx])

    def _activate_keyboard_selection(self) -> bool:
        candidates = self._visible_enabled_buttons()
        if not candidates:
            return False
        target = self._keyboard_active_btn if self._keyboard_active_btn in candidates else candidates[0]
        self._set_keyboard_active_button(target)
        self._on_click_tool(target.tool)
        return True

    def _sync_tool_button_state(self, tool_id: str) -> None:
        btn = self._tool_buttons.get(tool_id)
        if btn is not None:
            btn.set_runtime_state(
                opened=tool_id in self._open_windows,
                loading=tool_id in self._loading_tools,
            )
        self._sync_view_tab_labels()
        if getattr(self, "_active_view_tab", "all") == "open":
            self._filter_groups()

    def eventFilter(self, obj, event) -> bool:
        if obj is getattr(self, "search_input", None) and event.type() == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Down:
                self._move_keyboard_selection(1)
                return True
            if key == Qt.Key_Up:
                self._move_keyboard_selection(-1)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._activate_keyboard_selection()
                return True
            if key == Qt.Key_Escape:
                if self.search_input.text():
                    self.search_input.clear()
                    return True
        return super().eventFilter(obj, event)

    def _rebuild_groups(self) -> None:
        """兼容历史调用入口：仅局部刷新分组可见性，不再销毁重建整个菜单区。"""
        self._filter_groups()

    def _toggle_group(self, group_name: str) -> None:
        folded = not self._group_collapsed.get(group_name, False)
        self._group_collapsed[group_name] = folded
        self._persist_prefs()

        keyword = self.search_input.text().strip() if hasattr(self, "search_input") else ""
        sec = self._group_sections.get(group_name)
        if sec is None or keyword or not sec.get("buttons"):
            self._filter_groups()
            return

        items_host = sec["items_host"]
        if isinstance(items_host, _CollapsibleSection):
            items_host.set_expanded(not folded, animate=self.isVisible())
        else:
            self._filter_groups()
        if self._keyboard_active_btn is not None and self._keyboard_active_btn not in self._visible_enabled_buttons():
            self._set_keyboard_active_button(None)
