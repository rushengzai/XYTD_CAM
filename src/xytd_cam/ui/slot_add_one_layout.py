"""Slot add one layout."""

from __future__ import annotations

from typing import Optional
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QListWidget, QVBoxLayout, QWidget
from .base_dialog import LayerSelectCard, make_help_badge, repolish, StatusBanner
from .contracts import SlotLayerInfo
from .drill_widgets import DrillLayerCheckBox, DrillLayerRow
from .tokens import LIGHT_COLORS, SPACING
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
    hover_when_disabled = True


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
        super().__init__(info, checked, previewing, on_toggle, on_preview, parent)
        row = self.layout()
        self.slot_badge = QLabel("", self)
        self.slot_badge.setProperty("badge", "brand" if info.slot_count else "monoNeutral")
        row.addWidget(self.slot_badge)

        self.total = QLabel(f"{info.tool_count} 把刀", self)
        self.total.setProperty("badge", "monoNeutral")
        row.addWidget(self.total)

        self._refresh_badge()
        self.refresh_visuals()

    def _refresh_badge(self) -> None:
        self.slot_badge.setText(f"槽孔 {self.info.slot_count}" if self.info.slot_count else "无槽孔刀")

    def set_info(self, info: SlotLayerInfo) -> None:
        self.info = info
        self._refresh_badge()
        self.total.setText(f"{info.tool_count} 把刀")
        repolish(self.slot_badge, badge="brand" if info.slot_count else "monoNeutral")

    def show_unread(self) -> None:
        self.slot_badge.setText("读取失败")
        self.total.setText("请刷新")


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

        root.addLayout(
            self._build_footer(
                "执行槽刀 +2μm",
                cancel_text="关闭",
                on_ok=self._on_apply,
                on_cancel=self._on_cancel,
            )
        )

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
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("刀具预览", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.preview_badge = QLabel("未选层", card)
        self.preview_badge.setProperty("badge", "count")
        top.addWidget(title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.preview_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.preview_list = QListWidget(card)
        self.preview_list.setSelectionMode(QListWidget.NoSelection)
        self.preview_list.setFocusPolicy(Qt.NoFocus)
        self.preview_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.preview_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preview_list.viewport().installEventFilter(self)
        install_smooth_scroll(self.preview_list, step_px=38)
        layout.addWidget(self.preview_list, 1)

        self.preview_empty = QLabel("点左侧层名预览刀具，点左侧复选框勾选执行", card)
        self.preview_empty.setAlignment(Qt.AlignCenter)
        self.preview_empty.setProperty("role", "muted")
        layout.addWidget(self.preview_empty, 1)
        return card

    # ---------- 状态 ----------
