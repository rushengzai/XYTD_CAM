"""悬浮工作台的工艺轨、单屏工具网格与用户固定槽。"""

from __future__ import annotations

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QStackedWidget, QVBoxLayout, QWidget,
)

from xytd_cam.contracts import DockToolItem
from xytd_cam.core.step_naming import ROLE_EDIT, ROLE_ORIG, ROLE_PNL, ROLE_SET, is_step_role, load_step_naming_config
from xytd_cam.modules.dock import GROUP_ORDER
from ..theme.tokens import COLORS, SPACING
from ..theme.vector_icons import make_vector_icon, render_vector_pixmap
from .dock_controls import STAGE_ICONS, _StageButton, _ToolButton


_PREVIOUS_GROUP_NAMES = {
    "单片处理": "单只处理",
    "SET 处理": "SET处理",
    "PNL 处理": "PNL处理",
    "资料导出": "资料输出",
}
_LABELS = dict(zip(GROUP_ORDER, ("原稿", "单片", "钻孔", "SET", "PNL", "导出")))
_ICONS = dict(zip(GROUP_ORDER, STAGE_ICONS))
_ROLE_GROUPS = {ROLE_ORIG: GROUP_ORDER[0], ROLE_EDIT: GROUP_ORDER[1], ROLE_SET: GROUP_ORDER[3], ROLE_PNL: GROUP_ORDER[4]}
_SINGLES = ("tidy_outline", "zero_point", "build_profile")


def _target_stage(step: str) -> str | None:
    if not step:
        return None
    config = load_step_naming_config()
    return next((group for role, group in _ROLE_GROUPS.items() if is_step_role(step, role, config)), None)


class _DockMenu:
    def _build_pinned_bar(self, parent: QWidget) -> QWidget:
        bar = self.pinned_bar = QFrame(parent)
        bar.setObjectName("dockPinned")
        row = QHBoxLayout(bar)
        row.setContentsMargins(SPACING.xs, 3, SPACING.xs, 3)
        row.setSpacing(SPACING.xs)
        self.pin_icon = QLabel(bar)
        self.pin_hint = QLabel("右键任意工具可固定到此处", bar)
        self.pin_hint.setProperty("role", "muted")
        row.addWidget(self.pin_icon)
        row.addWidget(self.pin_hint)
        self._pin_grid = QGridLayout()
        self._pin_grid.setSpacing(SPACING.xs)
        for column in range(4):
            self._pin_grid.setColumnStretch(column, 1)
        # QGridLayout 自动省掉空列间距，保留无绘制的格位使已固定按钮坐标稳定。
        self._pin_spaces = [QWidget(bar) for _ in range(8)]
        for index, space in enumerate(self._pin_spaces):
            space.setFixedHeight(30)
            self._pin_grid.addWidget(space, *divmod(index, 4))
        row.addLayout(self._pin_grid, 1)
        self.pin_expand_btn = self._make_icon_btn("chevron_down", "展开常用")
        self.pin_expand_btn.setFixedSize(22, 30)
        self.pin_expand_btn.clicked.connect(self._toggle_pin_rows)
        row.addWidget(self.pin_expand_btn, 0, Qt.AlignTop)
        self._pin_buttons = {}
        self._refresh_pins()
        return bar

    def _toggle_pin_rows(self) -> None:
        self._pinned_expanded = not self._pinned_expanded
        self._refresh_pins()
        self._persist_prefs()

    def _toggle_pin(self, tool_id: str) -> None:
        if tool_id not in self._tools_by_id:
            return
        if tool_id in self._pinned_tools:
            self._pinned_tools.remove(tool_id)
            if not self._pinned_tools:
                self._pinned_expanded = False
        elif len(self._pinned_tools) >= 8:
            self._show_feedback("最多固定 8 项，请先取消一项", is_error=False, auto_hide_ms=3000)
            return
        else:
            self._pinned_tools.append(tool_id)
            if len(self._pinned_tools) > 4:
                self._pinned_expanded = True
        self._refresh_pins()
        self._persist_prefs()

    def _refresh_pins(self) -> None:
        empty = not self._pinned_tools
        self.pin_hint.setVisible(empty)
        self.pin_icon.setVisible(empty)
        self.pin_expand_btn.setVisible(not empty)
        self.pinned_bar.setFixedHeight(32 if empty else 70 if self._pinned_expanded else 36)
        limit = 8 if self._pinned_expanded else 4
        for index, space in enumerate(self._pin_spaces):
            space.setVisible(not empty and len(self._pinned_tools) <= index < limit)
        for tool_id, button in tuple(self._pin_buttons.items()):
            self._pin_grid.removeWidget(button)
            if tool_id not in self._pinned_tools:
                self._pin_buttons.pop(tool_id)
                button.hide()
                button.deleteLater()
        for index, tool_id in enumerate(self._pinned_tools):
            if tool_id not in self._pin_buttons:
                tool = self._tools_by_id[tool_id]
                self._pin_buttons[tool_id] = self._make_tile(tool, self.pinned_bar, "pin")
            button = self._pin_buttons[tool_id]
            self._pin_grid.addWidget(button, *divmod(index, 4))
            button.setVisible(index < limit)
        self._refresh_pin_icons()

    def _refresh_pin_icons(self) -> None:
        self.pin_icon.setPixmap(render_vector_pixmap("pin", 14, COLORS.text_muted, stroke_width=1.5))
        icon = "chevron_up" if self._pinned_expanded else "chevron_down"
        self.pin_expand_btn.setIcon(make_vector_icon(icon, 14, stroke_width=1.5))
        self.pin_expand_btn.setToolTip("收起常用" if self._pinned_expanded else "展开常用")

    def _show_pin_menu(self, button: _ToolButton, point: QPoint) -> None:
        tool_id = button.tool.tool_id
        menu = QMenu(self)
        action = menu.addAction("取消固定" if tool_id in self._pinned_tools else "固定到常用")
        action.triggered.connect(lambda: self._toggle_pin(tool_id))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(button.mapToGlobal(point))

    def _build_stage_body(self, parent: QWidget) -> QWidget:
        body = self.stage_body = QWidget(parent)
        layout = QHBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._stage_tools = {name: [] for name in self._group_order}
        for tool in self._tools:
            self._stage_tools.setdefault(tool.group, []).append(tool)
        if not self._stage_tools:
            self._stage_tools = {group: [] for group in GROUP_ORDER}
        self._live_stage = None
        self._active_stage = next(iter(self._stage_tools))
        layout.addWidget(self._build_rail(body))
        right = QVBoxLayout()
        right.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.sm)
        right.setSpacing(SPACING.xs)
        right.addWidget(self._build_heading(body))
        self._stage_stack = QStackedWidget(body)
        self._stage_grids = {}
        for group, tools in self._stage_tools.items():
            page = QWidget(self._stage_stack)
            self._stage_grids[group] = self._build_grid(page, tools)
            self._stage_stack.addWidget(page)
        right.addWidget(self._stage_stack, 1)
        layout.addLayout(right, 1)
        self._select_stage(self._active_stage)
        self._sync_stage()
        return body

    def _build_rail(self, parent: QWidget) -> QWidget:
        rail = self.stage_rail = QFrame(parent)
        rail.setObjectName("dockRail")
        rail.setFixedWidth(62)
        column = QVBoxLayout(rail)
        column.setContentsMargins(SPACING.xs, SPACING.xs, SPACING.xs, SPACING.xs)
        column.setSpacing(SPACING.xs)
        self._stage_buttons = {}
        for group in self._stage_tools:
            if group == GROUP_ORDER[-1]:
                column.addStretch(1)
                line = QFrame(rail)
                line.setObjectName("dockRailDivider")
                line.setFixedHeight(1)
                column.addWidget(line)
            button = _StageButton(_LABELS.get(group, group[:3]), _ICONS.get(group, STAGE_ICONS[0]), rail)
            button.setToolTip(group)
            button.clicked.connect(lambda checked=False, g=group: self._select_stage(g))
            column.addWidget(button)
            self._stage_buttons[group] = button
        if GROUP_ORDER[-1] not in self._stage_tools:
            column.addStretch(1)
        return rail

    def _build_heading(self, parent: QWidget) -> QWidget:
        header = QWidget(parent)
        header.setFixedHeight(32)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.xs)
        self.stage_icon = QLabel(header)
        self.stage_title = QLabel(header)
        self.stage_title.setObjectName("dockStageTitle")
        self.stage_count = QLabel(header)
        self.stage_count.setProperty("role", "muted")
        self.step_badge = QLabel("STEP", header)
        self.step_badge.setObjectName("dockStepBadge")
        layout.addWidget(self.stage_icon)
        layout.addWidget(self.stage_title)
        layout.addWidget(self.stage_count)
        layout.addStretch(1)
        layout.addWidget(self.step_badge, 0, Qt.AlignVCenter)
        return header

    def _make_tile(self, tool: DockToolItem, parent: QWidget, kind: str) -> _ToolButton:
        button = _ToolButton(tool, parent, kind=kind)
        if tool.enabled:
            button.clicked.connect(lambda: self._on_click_tool(tool))
        button.customContextMenuRequested.connect(lambda point: self._show_pin_menu(button, point))
        button.set_running(tool.tool_id in self._open_windows)
        button.set_loading(tool.tool_id in self._loading_tools)
        if kind != "pin":
            self._tool_buttons[tool.tool_id] = button
        return button

    def _build_grid(self, page: QWidget, tools: list[DockToolItem]) -> QGridLayout:
        grid = QGridLayout(page)
        grid.setAlignment(Qt.AlignTop)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(SPACING.xs)
        for column in range(2):
            grid.setColumnStretch(column, 1)
        remaining = {tool.tool_id: tool for tool in tools}
        row = 0
        if "prepare_origin" in remaining:
            primary = self._make_tile(remaining.pop("prepare_origin"), page, "primary")
            grid.addWidget(primary, row, 0, 1, 2)
            row += 1
            singles = QHBoxLayout()
            singles.setSpacing(SPACING.xs)
            for key in _SINGLES:
                if key in remaining:
                    singles.addWidget(self._make_tile(remaining.pop(key), page, "single"), 1)
            if singles.count():
                grid.addLayout(singles, row, 0, 1, 2)
                row += 1
        for index, tool in enumerate(remaining.values()):
            grid.addWidget(self._make_tile(tool, page, "tile"), row + index // 2, index % 2)
        return grid

    def _select_stage(self, group: str) -> None:
        if group not in self._stage_tools:
            return
        self._active_stage = group
        self._stage_stack.setCurrentWidget(self._stage_grids[group].parentWidget())
        self.stage_title.setText(group)
        self.stage_count.setText(str(len(self._stage_tools[group])))
        self._refresh_stage_icon()
        self._refresh_stage_markers()

    def _sync_stage(self, *, follow: bool = False) -> None:
        if not hasattr(self, "_stage_stack"):
            return
        target = self._locked_target or self._auto_target
        group = _target_stage(target[1] if target else "")
        # 自动回写只更新活跃标记，用户确认目标时即使 Step 未变也要跟随。
        if group == self._live_stage and not follow:
            return
        self._live_stage = group
        if follow and group in self._stage_tools:
            self._select_stage(group)
        else:
            self._refresh_stage_markers()

    def _refresh_stage_markers(self) -> None:
        target = self._locked_target or self._auto_target
        step_text = (target[1].upper() if target and target[1] else "STEP")[:8]
        self.step_badge.setText(step_text)
        self.step_badge.setVisible(self._active_stage == self._live_stage)
        for group, button in self._stage_buttons.items():
            running = any(tool.tool_id in self._open_windows for tool in self._stage_tools[group])
            button.set_state(group == self._active_stage, group == self._live_stage, running)

    def _refresh_stage_icon(self) -> None:
        icon = _ICONS.get(self._active_stage, STAGE_ICONS[0])
        self.stage_icon.setPixmap(render_vector_pixmap(icon, 16, COLORS.brand_fg, stroke_width=1.5))

    def _refresh_stage_theme(self) -> None:
        self._refresh_pin_icons()
        self._refresh_stage_icon()
        for button in (*self._stage_buttons.values(), *self._tool_buttons.values(), *self._pin_buttons.values()):
            button.update()

    def _sync_tool_button_state(self, tool_id: str) -> None:
        for button in (self._tool_buttons.get(tool_id), self._pin_buttons.get(tool_id)):
            if button is not None:
                button.set_running(tool_id in self._open_windows)
                button.set_loading(tool_id in self._loading_tools)
        self.open_button.setText(f"已开 {len(self._open_windows)}")
        self._refresh_stage_markers()
