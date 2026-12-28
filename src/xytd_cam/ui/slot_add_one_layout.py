"""Slot add one layout."""

from __future__ import annotations

from typing import Optional, Tuple
from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)
from .base_dialog import InlineConfirmBar, LayerSelectCard, StatusBanner, make_help_badge, repolish
from .contracts import SlotLayerInfo, SlotTool
from .drill_widgets import DrillLayerCheckBox, DrillLayerRow
from .tokens import COLORS, FONTS, LIGHT_COLORS, SPACING
from .window_utils import install_smooth_scroll


_RULE_TOOLTIP = (
    "仅修改 shape=slot 的槽孔刀：drill_size 增加 2 µm（如 500 → 502），\n"
    "finish_size 及其它刀具属性不变，层同步置 slots=yes；圆孔刀不动。\n"
    "若增加 2 µm 后与同层已有刀径冲突，整批中止不写入。"
)


class _SlotCheckBox(DrillLayerCheckBox):
    # 槽孔窗口在两套主题下均使用白色对勾。
    tooltip = "选择是否对该层执行槽刀 +2μm"
    check_colors = LIGHT_COLORS
    hover_when_disabled = False


class _SlotLayerRow(DrillLayerRow):
    row_name = "slotRow"
    check_type = _SlotCheckBox

    def __init__(
        self,
        info: SlotLayerInfo,
        checked: bool,
        previewing: bool,
        on_toggle,
        on_preview,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._unread = False
        super().__init__(info, checked, previewing, on_toggle, on_preview, parent)
        row = self.layout()
        self.slot_badge = QLabel("", self)
        row.addWidget(self.slot_badge)

        self.total = QLabel("", self)
        self.total.setProperty("badge", "monoNeutral")
        row.addWidget(self.total)

        self._refresh_badge()
        self.refresh_visuals()

    def _can_check(self) -> bool:
        return not self._unread and self.info.slot_count > 0

    def _refresh_badge(self) -> None:
        if self._unread:
            self.slot_badge.setText("读取失败")
            repolish(self.slot_badge, badge="danger")
            self.total.setText("请刷新")
            self.setToolTip("该层刀具表读取失败，点击行可重试读取")
        elif self.info.slot_count:
            self.slot_badge.setText(f"槽孔 {self.info.slot_count}")
            repolish(self.slot_badge, badge="brand")
            self.total.setText(f"{self.info.tool_count} 把刀")
            self.setToolTip("")
        else:
            self.slot_badge.setText("无槽孔刀")
            repolish(self.slot_badge, badge="monoNeutral")
            self.total.setText(f"{self.info.tool_count} 把刀")
            self.setToolTip("该层没有槽孔刀，点击行可查看刀具表")
        self.check_box.setEnabled(self.isEnabled() and self._can_check())

    def set_info(self, info: SlotLayerInfo) -> None:
        self.info = info
        self._unread = False
        self._refresh_badge()
        self.refresh_visuals()

    def show_unread(self) -> None:
        self._unread = True
        self._refresh_badge()
        self.refresh_visuals()


class _SlotAddOneLayout:
    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "槽刀 +2μm",
            "shape=slot · +2 µm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)
        self.feedback_banner = StatusBanner(self)
        root.addWidget(self.feedback_banner)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 4)
        body.addWidget(self._build_right_card(), 5)
        root.addLayout(body, 1)

        root.addWidget(self._build_confirm_bar())
        root.addLayout(
            self._build_footer(
                "执行槽刀 +2μm",
                cancel_text="关闭",
                on_ok=self._on_apply,
                on_cancel=self._on_cancel,
            )
        )

    def _build_confirm_bar(self) -> InlineConfirmBar:
        bar = self.confirm_bar = InlineConfirmBar(self)
        bar.cancelled.connect(self._cancel_confirm)
        self.confirm_badge = bar.badge
        self.confirm_label = bar.label
        self.btn_cancel_confirm = bar.btn_cancel
        return bar

    def _build_left_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(
            self,
            "钻孔层",
            (
                ("只选槽孔层", self._select_slot_layers),
                ("清空", self._clear_selection),
            ),
            empty="当前 Step 没有钻孔层",
        )
        self.count_label = card.count
        self.layer_list = card.layers
        self.empty_label = card.empty
        return card

    def _build_right_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("刀具预览", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.btn_only_slot = QPushButton("仅看槽刀", card)
        self.btn_only_slot.setCheckable(True)
        self.btn_only_slot.setProperty("variant", "choice")
        self.btn_only_slot.setProperty("active", "false")
        self.btn_only_slot.setAutoDefault(False)
        self.btn_only_slot.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_only_slot.setToolTip("仅显示 shape=slot 的槽孔刀")
        self.btn_only_slot.toggled.connect(self._on_toggle_only_slot)
        self.preview_badge = QLabel("未选层", card)
        self.preview_badge.setProperty("badge", "count")
        top.addWidget(title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_only_slot, 0, Qt.AlignVCenter)
        top.addWidget(self.preview_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self._preview_header = QFrame(card)
        self._preview_header.setProperty("ruleBox", True)
        hdr = QHBoxLayout(self._preview_header)
        hdr.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        hdr.setSpacing(SPACING.sm)
        self._hdr_num = QLabel("刀号", self._preview_header)
        self._hdr_num.setProperty("role", "secondary")
        self._hdr_shape = QLabel("类型", self._preview_header)
        self._hdr_shape.setProperty("role", "secondary")
        self._hdr_size = QLabel("尺寸 (finish / drill)", self._preview_header)
        self._hdr_size.setProperty("role", "secondary")
        self._hdr_result = QLabel("改后", self._preview_header)
        self._hdr_result.setProperty("role", "secondary")
        hdr.addWidget(self._hdr_num)
        hdr.addWidget(self._hdr_shape)
        hdr.addWidget(self._hdr_size, 1)
        hdr.addWidget(self._hdr_result, 0, Qt.AlignRight | Qt.AlignVCenter)
        self._preview_header.setVisible(False)
        table = QVBoxLayout()
        table.setSpacing(SPACING.xs)
        table.addWidget(self._preview_header)

        self.preview_list = QListWidget(card)
        self.preview_list.setSelectionMode(QListWidget.NoSelection)
        self.preview_list.setFocusPolicy(Qt.NoFocus)
        self.preview_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.preview_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preview_list.viewport().installEventFilter(self)
        install_smooth_scroll(self.preview_list, step_px=38)
        table.addWidget(self.preview_list, 1)

        self.preview_empty = QLabel("点左侧层名预览刀具，点左侧复选框勾选执行", card)
        self.preview_empty.setAlignment(Qt.AlignCenter)
        self.preview_empty.setProperty("role", "muted")
        self.preview_empty.setWordWrap(True)
        table.addWidget(self.preview_empty, 1)
        layout.addLayout(table, 1)
        return card

    def _render_preview(self, layer: str, tools: Tuple[SlotTool, ...], *, unread: bool = False) -> None:
        self._preview_tools = tuple(tools)
        self._preview_unread = bool(unread)
        self._preview_rows.clear()
        for idx in range(self.preview_list.count()):
            old_widget = self.preview_list.itemWidget(self.preview_list.item(idx))
            if old_widget is not None:
                old_widget.setParent(None)
                old_widget.deleteLater()
        self.preview_list.clear()
        changed = sum(1 for tool in tools if tool.changed)
        if unread and layer:
            self.preview_badge.setText(f"{layer} · 读取失败")
            repolish(self.preview_badge, badge="danger")
        else:
            self.preview_badge.setText(f"{layer} · 改 {changed} 把" if tools else "无刀具")
            repolish(self.preview_badge, badge="countActive" if changed else "count")

        visible_tools = tuple(t for t in tools if t.shape == "slot") if self._only_slot else tuple(tools)
        has_rows = (not unread) and bool(visible_tools)
        self._preview_header.setVisible(has_rows)
        self.preview_list.setVisible(has_rows)
        self.preview_empty.setVisible(not has_rows)
        if not has_rows:
            if unread and layer:
                self.preview_empty.setText(f"图层 {layer} 刀具表读取失败，请点击该层重试或点击「刷新」")
            elif tools and self._only_slot:
                self.preview_empty.setText(f"图层 {layer} 没有槽孔刀（关闭「仅看槽刀」可查看全部 {len(tools)} 把刀）")
            else:
                self.preview_empty.setText(f"图层 {layer} 未读到刀具（可能非钻孔层或刀具表为空）")
            return

        for tool in visible_tools:
            row_w = QFrame(self.preview_list)
            rl = QGridLayout(row_w)
            rl.setContentsMargins(SPACING.sm, 5, SPACING.sm, 5)
            rl.setHorizontalSpacing(SPACING.sm)
            rl.setVerticalSpacing(SPACING.xs)
            rl.setColumnStretch(2, 1)

            num = QLabel(f"#{tool.number}", row_w)
            num.setProperty("role", "monoSmall")
            rl.addWidget(num, 0, 0)

            shape = QLabel(tool.shape or "-", row_w)
            shape.setProperty("badge", "brand" if tool.shape == "slot" else "monoNeutral")
            rl.addWidget(shape, 0, 1)

            if tool.shape == "slot":
                size_text = f"finish {tool.finish_size_um} / drill {tool.drill_size_um} µm"
            else:
                size_text = f"drill {tool.drill_size_um} µm"
            size = QLabel(size_text, row_w)
            size.setProperty("role", "mono")
            rl.addWidget(size, 0, 2)

            result = None
            if tool.changed:
                result = QLabel(f"→ {tool.new_drill_size_um} µm", row_w)
                result.setStyleSheet(
                    f"color: {COLORS.brand_fg}; font-family: '{FONTS.mono}', monospace; "
                    "font-weight: 700; background: transparent; border: none;"
                )
            elif tool.shape == "slot":
                result = QLabel("无改动", row_w)
                result.setProperty("badge", "monoNeutral")
            if result is not None:
                rl.addWidget(result, 0, 3, Qt.AlignVCenter)

            item = QListWidgetItem(self.preview_list)
            self.preview_list.setItemWidget(item, row_w)
            self._preview_rows.append((item, rl, num, shape, size, result))
        self._fit_preview_rows()

    def _fit_preview_rows(self) -> None:
        if not self._preview_rows:
            return
        # 原刀号可跳至四位以上。按当前字体统一列宽，窄栏把完整尺寸移至下一行。
        width = self.preview_list.viewport().width()
        number_width = max(30, max(num.sizeHint().width() for _, _, num, *_ in self._preview_rows))
        shape_width = max(shape.sizeHint().width() for _, _, _, shape, *_ in self._preview_rows)
        self._hdr_num.setFixedWidth(number_width)
        self._hdr_shape.setFixedWidth(shape_width)
        for item, grid, num, shape, size, result in self._preview_rows:
            num.setFixedWidth(number_width)
            shape.setFixedWidth(shape_width)
            needed = number_width + shape_width + 2 * SPACING.sm + grid.horizontalSpacing()
            if result is not None:
                needed += grid.horizontalSpacing() + result.sizeHint().width() + 4
                if (width < needed) != (grid.itemAtPosition(0, 3) is None):
                    grid.removeWidget(result)
                    if width < needed:
                        grid.addWidget(result, 2, 0, 1, 4, Qt.AlignRight)
                    else:
                        grid.addWidget(result, 0, 3, Qt.AlignVCenter)
            size_w = max(size.sizeHint().width(), size.fontMetrics().horizontalAdvance(size.text()))
            narrow = width < needed + grid.horizontalSpacing() + size_w
            if size.wordWrap() != narrow:
                grid.removeWidget(size)
                size.setWordWrap(narrow)
                if narrow:
                    grid.addWidget(size, 1, 0, 1, 4)
                else:
                    grid.addWidget(size, 0, 2)
            height = grid.heightForWidth(width) if narrow else grid.sizeHint().height()
            item.setSizeHint(QSize(0, max(2 * SPACING.lg, height) + SPACING.xs))
