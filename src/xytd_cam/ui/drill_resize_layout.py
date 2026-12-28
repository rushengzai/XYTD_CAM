"""取整窗口布局、孔径信息和图层预览展示。"""

from __future__ import annotations

from typing import Optional, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from .base_dialog import InlineConfirmBar, LayerSelectCard, StatusBanner, make_help_badge, repolish
from .contracts import DrillAnalysisRequest, SlotTool
from .tokens import SPACING
from .window_utils import install_smooth_scroll
from .drill_resize_cards import _DrillResizeOverviewMixin
from .drill_resize_rows import _ResizeLayerRow, _ResizePreviewRow


_RULE_TOOLTIP = (
    "非整档圆孔默认按 50 µm 就近取整（余数 25 µm 进一档），任意有加工数圆孔刀均可直接编辑目标孔径。\n"
    "槽孔参与间距检查不改径；先缩径再按扩径量从小到大、加工数从多到少选刀，成品径与原刀号不变。\n"
    "取整或自定义改径后孔壁间距须 ≥ 100 µm；悬停风险行可查孔位，顶部支持虚拟标尺定位最小孔距。"
)


def _valid_tools(tools: Tuple[SlotTool, ...]) -> Tuple[SlotTool, ...]:
    """只保留 drill_size>0 的有效钻孔刀。"""
    return tuple(tool for tool in tools if tool.drill_size_um > 0)


class _DrillResizeLayout(_DrillResizeOverviewMixin):
    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "钻孔取整",
            "50 µm 取整 / 自定义孔径 · 孔距 ≥ 100 µm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self.feedback_banner = StatusBanner(self)
        root.addWidget(self.feedback_banner)

        self._analysis_loc: Optional[DrillAnalysisRequest] = None
        overview = QHBoxLayout()
        overview.setSpacing(SPACING.md)
        self.analysis_card = self._build_analysis_card()
        self.diameter_card = self._build_diameters()
        overview.addWidget(self.analysis_card, 4)
        overview.addWidget(self.diameter_card, 6)
        root.addLayout(overview)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 4)
        body.addWidget(self._build_right_card(), 6)
        root.addLayout(body, 1)

        root.addWidget(self._build_confirm_bar())

        root.addLayout(
            self._build_footer(
                "执行补偿",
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
                ("全选可补偿", self._select_all),
                ("清空", self._clear_selection),
            ),
            empty="当前料号没有可补偿的钻孔刀（drill_size>0）",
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
        self.btn_reset_targets = QPushButton("恢复 0.05 取整", card)
        self.btn_reset_targets.setProperty("variant", "pill")
        self.btn_reset_targets.setAutoDefault(False)
        self.btn_reset_targets.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_reset_targets.setToolTip("清除全部自定义目标孔径，恢复默认 0.05 mm 就近取整")
        self.btn_reset_targets.setVisible(False)
        self.btn_reset_targets.clicked.connect(self._on_reset_targets)
        self.preview_badge = QLabel("未选层", card)
        self.preview_badge.setProperty("badge", "count")
        top.addWidget(title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_reset_targets, 0, Qt.AlignVCenter)
        top.addWidget(self.preview_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self._preview_header = QFrame(card)
        self._preview_header.setProperty("ruleBox", True)
        hdr = QHBoxLayout(self._preview_header)
        hdr.setContentsMargins(SPACING.sm + 11, SPACING.xs, SPACING.sm + 12, SPACING.xs)
        hdr.setSpacing(SPACING.sm)
        num_w, shape_w = self._preview_column_widths()
        for text, width, align in (
            ("刀号", num_w, Qt.AlignLeft | Qt.AlignVCenter),
            ("类型", shape_w, Qt.AlignCenter),
            ("当前 → 目标孔径 (mm)", 0, Qt.AlignLeft | Qt.AlignVCenter),
        ):
            lbl = QLabel(text, self._preview_header)
            lbl.setProperty("role", "secondary")
            lbl.setAlignment(align)
            if width:
                lbl.setFixedWidth(width)
            hdr.addWidget(lbl)
        hdr.addStretch(1)
        state_lbl = QLabel("参与", self._preview_header)
        state_lbl.setProperty("role", "secondary")
        hdr.addWidget(state_lbl)
        self._preview_header.setVisible(False)
        table = QVBoxLayout()
        table.setSpacing(SPACING.xs)
        table.addWidget(self._preview_header)

        self.preview_list = QListWidget(card)
        self.preview_list.setSelectionMode(QListWidget.NoSelection)
        self.preview_list.setFocusPolicy(Qt.NoFocus)
        self.preview_list.setSpacing(SPACING.xs)
        self.preview_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.preview_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(self.preview_list, step_px=38)
        table.addWidget(self.preview_list, 1)

        self.preview_empty = QLabel("点左侧层名预览刀具，勾选左侧层或右侧刀具后执行", card)
        self.preview_empty.setAlignment(Qt.AlignCenter)
        self.preview_empty.setProperty("role", "muted")
        self.preview_empty.setWordWrap(True)
        table.addWidget(self.preview_empty, 1)
        layout.addLayout(table, 1)
        return card

    def _preview_column_widths(self) -> Tuple[int, int]:
        fm = self.fontMetrics()
        num_w = max(34, fm.horizontalAdvance("#999") + 8)  # token-exempt: 刀号测宽样本
        shape_w = max(46, fm.horizontalAdvance("槽孔") + 16)
        return num_w, shape_w

    def _build_confirm_bar(self) -> InlineConfirmBar:
        bar = self.confirm_bar = InlineConfirmBar(self)
        bar.cancelled.connect(self._cancel_confirm)
        self.confirm_badge = bar.badge
        self.confirm_label = bar.label
        self.btn_cancel_confirm = bar.btn_cancel
        return bar

    def _sync_context_banner(self) -> None:
        if self._context.error_message:
            self.feedback_banner.set_banner("danger", self._context.error_message)
        elif self._context.warning_message:
            self.feedback_banner.set_banner("warn", self._context.warning_message)
        else:
            self.feedback_banner.set_banner("info", "")

    # ---------- 左侧层列表 ----------

    def _rebuild_layer_list(self) -> None:
        infos = self._context.layers
        self.empty_label.setText("检查未通过，未加载补偿刀具" if self._context.error_message
                                 else "当前料号没有可补偿的钻孔刀（drill_size>0）")
        self.diameter_layer.blockSignals(True)
        self.diameter_layer.clear()
        self.diameter_layer.addItems(list(self._tool_index.diameters))
        self.diameter_layer.blockSignals(False)
        self._picked.intersection_update(self._effective_eligible())
        self._rows = self._layer_card.populate(
            infos,
            lambda info: _ResizeLayerRow(
                info,
                len(self._need_numbers(info.name)),
                len(_valid_tools(self._tools_of(info.name))),
                self._layer_fully_selected(info.name),
                info.name == self._preview_layer,
                self._is_unread(info.name),
                self._on_toggle_layer,
                self._on_preview_layer,
                self.layer_list,
                read_only=not self._context.ready,
            ),
        )
        self._mark_risks()
        self._refresh_summary()

    def _mark_risks(self):
        for layer, row in self._rows.items():
            reasons = [v for (name, n), v in self._reasons.items() if layer == name]
            if reasons:
                row.need_badge.setText(f"跳过 {len(reasons)}")
                row.need_badge.setToolTip("\n".join(reasons))
                repolish(row.need_badge, badge="warn")

    def _sync_layer_rows(self) -> None:
        for name, row in self._rows.items():
            row.set_checked(self._layer_fully_selected(name))

    def _sync_preview_highlight(self) -> None:
        for name, row in self._rows.items():
            row.set_previewing(name == self._preview_layer)

    def _pick_initial_preview(self) -> None:
        self._preview_layer = self._context.layers[0].name if self._context.layers else ""
        self._sync_preview_highlight()
        if self._preview_layer:
            self._load_preview(self._preview_layer)
        else:
            self._render_preview("", ())

    # ---------- 右侧预览 ----------

    def _load_preview(self, layer: str) -> None:
        if not layer:
            self._render_preview("", ())
            return
        self._preview_layer = layer
        self.diameter_layer.blockSignals(True)
        self.diameter_layer.setCurrentText(layer)
        self.diameter_layer.blockSignals(False)
        self._sync_preview_highlight()
        step = self._current_step()
        if self._context.step == step and not self._is_unread(layer):
            self._render_preview(layer, self._tools_of(layer))
            self._refresh_summary()
            return
        self._render_preview(layer, (), unread=True)
        self._refresh_summary()

    def _clear_preview_list(self) -> None:
        for idx in range(self.preview_list.count()):
            old_widget = self.preview_list.itemWidget(self.preview_list.item(idx))
            if old_widget is not None:
                old_widget.setParent(None)
                old_widget.deleteLater()
        self.preview_list.clear()
        self._preview_rows = []

    def _update_preview_badge(self, layer: str, selected_count: int, *, unread: bool = False) -> None:
        if unread and layer:
            self.preview_badge.setText(f"{layer} · 读取失败")
            repolish(self.preview_badge, badge="danger")
            return
        if layer:
            self.preview_badge.setText(f"{layer} · 改 {selected_count} 把" if self._context.ready else f"{layer} · 只读")
        else:
            self.preview_badge.setText("未选层")
        repolish(self.preview_badge, badge="countActive" if selected_count else "count")

    def _render_preview(self, layer: str, tools: Tuple[SlotTool, ...], *, unread: bool = False) -> None:
        valid = () if unread else _valid_tools(tuple(tools))
        self._preview_tools = valid
        self._clear_preview_list()
        selected_count = self._layer_selected_count(layer) if (layer and not unread) else 0
        self._update_preview_badge(layer, selected_count, unread=unread)
        self._preview_header.setVisible(bool(valid))
        self.preview_list.setVisible(bool(valid))
        self.preview_empty.setVisible(not valid)
        if not valid:
            if unread and layer:
                self.preview_empty.setText(f"图层 {layer} 刀具表读取失败，请检查后点击「刷新」")
            elif layer:
                self.preview_empty.setText(f"图层 {layer} 没有可补偿的钻孔刀（drill_size>0）")
            else:
                self.preview_empty.setText(self.empty_label.text())
            return
        num_w, shape_w = self._preview_column_widths()
        for tool in valid:
            key = (layer, tool.number)
            editable = self._context.ready and key in self._tool_index.editable_holes
            row_w = _ResizePreviewRow(
                layer, tool, key in self._picked, self._on_toggle_tool, self.preview_list,
                editable=editable, target_um=self._custom_targets.get(key),
                raw_text=self._custom_inputs.get(key), on_target=self._on_target_changed,
                read_only=not self._context.ready, col_widths=(num_w, shape_w),
            )
            row_w.set_reason(self._reason(layer, tool.number))
            row_w.setEnabled(not self._busy and not self._needs_refresh)
            item = QListWidgetItem(self.preview_list)
            item.setSizeHint(QSize(0, row_w.sizeHint().height()))
            self.preview_list.addItem(item)
            self.preview_list.setItemWidget(item, row_w)
            self._preview_rows.append(row_w)

    def _reason(self, layer, number):
        if (layer, number) in self._tool_index.empty:
            return "空刀"
        return self._reasons.get((layer, number), "")

    def _sync_preview_checks(self, layer: str) -> None:
        for row in self._preview_rows:
            row.set_checked((layer, row.tool.number) in self._picked)
            row.set_reason(self._reason(layer, row.tool.number))
