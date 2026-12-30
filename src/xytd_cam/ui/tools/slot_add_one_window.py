"""槽刀 +2μm 前端窗体：勾选钻孔层 → 预览槽孔刀改动 → 一步写回刀具表。"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Dict, Optional, Set, Tuple

from PyQt5.QtCore import QEvent, QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.contracts import (
    SlotAddOneContext,
    SlotAddOneRequest,
    SlotAddOneResult,
    SlotLayerInfo,
    SlotTool,
)

from ..widgets.base_dialog import BaseToolDialog, LayerSelectCard, StatusBanner, make_help_badge, repolish
from ..widgets.drill_widgets import DrillConfirmMixin, DrillLayerCheckBox, DrillLayerRow
from ..theme.tokens import COLORS, FONTS, LIGHT_COLORS, SPACING, module_version
from ..widgets.window_utils import ensure_qt_app, install_smooth_scroll

if TYPE_CHECKING:
    from xytd_cam.modules.slot_add_one import plan_increment


__all__ = [
    "SlotAddOneContext",
    "SlotAddOneRequest",
    "SlotAddOneResult",
    "SlotAddOneWindow",
    "plan_increment",
]

logger = logging.getLogger(__name__)

def __getattr__(name: str):
    """按需保留窗口原有的规则导出，解析工厂时不加载服务。"""
    if name == "plan_increment":
        from xytd_cam.modules.slot_add_one import plan_increment
        return plan_increment
    raise AttributeError(name)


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


class SlotAddOneWindow(DrillConfirmMixin, BaseToolDialog):
    """槽刀 +2μm 对话框：勾层 → 预览 → 写入。"""

    def __init__(
        self,
        service: Any,
        context: Optional[SlotAddOneContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("槽刀 +2μm", parent, version=module_version("slot_add_one"))
        self._service = service
        self._context = resolved_context
        self._selected: Set[str] = set(resolved_context.default_layers)
        self._rows: Dict[str, _SlotLayerRow] = {}
        self._preview_layer = ""
        self._preview_tools: Tuple[SlotTool, ...] = ()
        self._preview_unread = False
        self._preview_rows = []
        self._only_slot = False
        self._confirming = False
        self._needs_refresh = not resolved_context.ready

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(780, 520, min_w=660, min_h=440)
        self._pick_initial_preview()

    # ---------- 布局与状态 ----------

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
                result.setStyleSheet(  # qss-exempt: 结果数值等宽字体与主题色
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

    def _tables_map(self) -> Dict[str, Tuple[SlotTool, ...]]:
        return dict(self._context.tools_by_layer)

    def _selected_layers(self) -> Tuple[str, ...]:
        order = [info.name for info in self._context.layers]
        return tuple(name for name in order if name in self._selected)

    def _slot_counts(self) -> Tuple[int, bool]:
        tables = self._tables_map()
        selected = self._selected_layers()
        if not selected:
            return 0, False
        total_slot = sum(info.slot_count for info in self._context.layers if info.name in self._selected)
        return total_slot, all(name in tables for name in selected)

    def _can_apply(self) -> bool:
        if self._busy or self._needs_refresh or not self._context.ready:
            return False
        total_slot, all_loaded = self._slot_counts()
        return all_loaded and total_slot > 0

    def _rebuild_layer_list(self) -> None:
        infos = self._context.layers
        tables = self._tables_map()
        selectable = {info.name for info in infos if info.slot_count > 0 and info.name in tables}
        self._selected &= selectable
        self._rows = self._layer_card.populate(
            infos,
            lambda info: _SlotLayerRow(
                info,
                info.name in self._selected,
                info.name == self._preview_layer,
                self._on_toggle_layer,
                self._on_preview_layer,
                self.layer_list,
            ),
        )
        for name, row in self._rows.items():
            if name not in tables:
                row.show_unread()
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        total_slot, _ = self._slot_counts()
        self.count_label.setText(f"已选 {len(self._selected)} 层")
        repolish(self.count_label, badge="countActive" if self._selected else "count")
        can_apply = self._can_apply()
        if not can_apply and self._confirming:
            self._confirming = False
            self.confirm_bar.clear_prompt()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can_apply)
            if self._busy:
                self.btn_ok.setText("写入中…")
            elif self._confirming and can_apply:
                self.btn_ok.setText("确认写入")
            else:
                self.btn_ok.setText("执行槽刀 +2μm")
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif self._needs_refresh:
            self.status_label.setText("请核对 Genesis 刀具表后刷新，不要重复执行。")
        elif not self._busy:
            if self._confirming and can_apply:
                self.status_label.setText(f"待确认：将改写 {total_slot} 把槽孔刀（点击「确认写入」立即写回）")
            elif total_slot == 0:
                self.status_label.setText("所选层没有 shape=slot 的槽孔刀")
            else:
                self.status_label.setText(f"待改写 {total_slot} 把槽孔刀")

    def _sync_preview_highlight(self) -> None:
        for name, row in self._rows.items():
            row.set_previewing(name == self._preview_layer)

    def _pick_initial_preview(self) -> None:
        defaults = [info.name for info in self._context.layers if info.name in self._selected] \
            or [info.name for info in self._context.layers]
        if self._context.default_layers:
            self._preview_layer = self._context.default_layers[0]
        elif defaults:
            self._preview_layer = defaults[0]
        self._sync_preview_highlight()
        if self._preview_layer:
            self._load_preview(self._preview_layer)

    # ---------- 交互 ----------

    def _on_preview_layer(self, name: str) -> None:
        """点击行主体仅切换右侧刀具预览，不改动该层勾选状态。"""
        if self._busy or not name:
            return
        self._load_preview(name)

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy or self._needs_refresh:
            return
        row = self._rows.get(name)
        if row is None or not row._can_check():
            return
        self._cancel_confirm()
        self.feedback_banner.set_banner("info", "")
        if name in self._selected:
            self._selected.discard(name)
        else:
            self._selected.add(name)
        row.set_checked(name in self._selected)
        self._refresh_summary()

    def _on_toggle_only_slot(self, checked: bool) -> None:
        self._only_slot = bool(checked)
        repolish(self.btn_only_slot, active="true" if self._only_slot else "false")
        if self._preview_layer:
            self._render_preview(self._preview_layer, self._preview_tools, unread=self._preview_unread)

    def _select_slot_layers(self) -> None:
        if self._busy or self._needs_refresh:
            return
        self._cancel_confirm()
        self.feedback_banner.set_banner("info", "")
        tables = self._tables_map()
        self._selected = {info.name for info in self._context.layers if info.slot_count and info.name in tables}
        for name, row in self._rows.items():
            row.set_checked(name in self._selected)
        self._refresh_summary()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._cancel_confirm()
        self.feedback_banner.set_banner("info", "")
        self._selected.clear()
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()

    def _enter_confirm(self, layers: Tuple[str, ...]) -> None:
        total_slot, _ = self._slot_counts()
        self._confirming = True
        self.confirm_bar.show_prompt(
            f"{self._context.job} / {self._current_step()}：将对 {'、'.join(layers)} "
            f"共 {total_slot} 把槽孔刀执行 +2 µm（写回刀具表，不可撤销）。"
        )
        self._refresh_summary()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(
            busy, self._layer_card, self.step_combo, self.btn_cancel, self.btn_refresh, self.btn_only_slot,
        )
        for row in self._rows.values():
            row.setEnabled(not busy)
        can_apply = self._can_apply()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can_apply)
            if busy:
                self.btn_ok.setText("写入中…")
            elif self._confirming and can_apply:
                self.btn_ok.setText("确认写入")
            else:
                self.btn_ok.setText("执行槽刀 +2μm")
        self.status_label.setText(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _load_preview(self, layer: str) -> None:
        if not layer:
            return
        self._preview_layer = layer
        self._sync_preview_highlight()
        step = self._current_step()
        job = self._context.job
        prefetched = self._tables_map()
        if self._context.step == step and layer in prefetched:
            self._render_preview(layer, tuple(prefetched[layer]), unread=False)
            self._refresh_summary()
            return
        self._set_busy(True, f"正在读取 {layer} 刀具表…")

        def _on_ok(tools: Tuple[SlotTool, ...]) -> None:
            info = SlotLayerInfo(layer, len(tools), sum(t.shape == "slot" for t in tools))
            prefetched[layer] = tools
            self._context = replace(
                self._context,
                tools_by_layer=tuple(prefetched.items()),
                layers=tuple(info if t.name == layer else t for t in self._context.layers),
            )
            if layer in self._rows:
                self._rows[layer].set_info(info)
            self._set_busy(False, "")
            self._render_preview(layer, tools, unread=False)
            self._refresh_summary()

        def _on_err(exc: Exception) -> None:
            if layer in self._selected:
                self._selected.discard(layer)
                self._cancel_confirm()
            row = self._rows.get(layer)
            if row is not None:
                row.set_checked(False)
                row.show_unread()
            self.count_label.setText(f"已选 {len(self._selected)} 层")
            repolish(self.count_label, badge="countActive" if self._selected else "count")
            self._render_preview(layer, (), unread=True)
            self._set_busy(False, f"读取 {layer} 刀具表失败：{exc}")

        self.run_async(lambda: self._service.load_tools(job, step, layer), on_success=_on_ok, on_error=_on_err)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and watched is self.preview_list.viewport():
            self._fit_preview_rows()
            self.preview_list.scheduleDelayedItemsLayout()
        return super().eventFilter(watched, event)

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self._cancel_confirm()
        self.feedback_banner.set_banner("info", "")
        self._reload_context(self._current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._cancel_confirm()
        self.feedback_banner.set_banner("info", "")
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        def _on_loaded(context: SlotAddOneContext) -> None:
            # 公共刷新会保留同料号的下拉选项，刀具表也必须取自该 Step。
            if not step and context.ready and self._current_step() != context.step:
                self._reload_context(self._current_step())
                return
            self._display_context(context)

        self.reload_step_context(step, "正在读取钻孔层与刀具表…", _on_loaded)

    def _display_context(self, context: SlotAddOneContext) -> None:
        self._context = context
        self._needs_refresh = not context.ready
        self._confirming = False
        self.confirm_bar.clear_prompt()
        self._selected = set(context.default_layers)
        self._preview_layer = ""
        self._preview_tools = ()
        self._preview_unread = False
        self._preview_rows.clear()
        self._rebuild_layer_list()
        self.preview_list.clear()
        self._preview_header.setVisible(False)
        self._pick_initial_preview()

    def _on_apply(self) -> None:
        if not self._can_apply():
            return
        layers = self._selected_layers()
        if not layers:
            return
        request = SlotAddOneRequest(job=self._context.job, step=self._current_step(), layers=layers)
        preview = {name: table for name, table in self._context.tools_by_layer if name in layers}
        if request.step != self._context.step or any(name not in preview for name in layers):
            self._cancel_confirm()
            self.show_error("刀具表未就绪", "当前 Step 或所选层的刀具表未完整读取，请刷新后重新确认。")
            return
        if not self._confirming:
            self._enter_confirm(layers)
            return
        self._confirming = False
        self.confirm_bar.clear_prompt()
        self.feedback_banner.set_banner("info", "")
        self._set_busy(True, f"正在改写 {len(layers)} 层的槽孔刀径…")

        def _apply_and_read_back():
            from xytd_cam.modules.drill.table import verify_slot_table

            result = self._service.apply(request, preview=preview)
            if not result.ok:
                return result, None
            # 等写入 Runner 退出，再用原有的刷新 RPC 读取实际刀具表。
            fresh = self._service.load_context(request.step)
            if not fresh.ready:
                raise ValueError(fresh.error_message or "未读取到工单和 Step。")
            if (fresh.job.casefold(), fresh.step.casefold()) != (request.job.casefold(), request.step.casefold()):
                raise ValueError(f"刷新后工单或 Step 不一致，实际 {fresh.job}/{fresh.step}。")
            tables = dict(fresh.tools_by_layer)
            expected_layers = tuple(name for name in layers if any(t.changed for t in preview[name]))
            if (result.step.casefold() != request.step.casefold() or not expected_layers
                    or result.layers != expected_layers):
                raise ValueError(f"写入范围与预览不一致，期望 {request.step} {expected_layers}，"
                                 f"实际 {result.step} {result.layers}。")
            for name in result.layers:
                if name not in tables:
                    raise ValueError(f"刷新后未读到 {name} 刀具表。")
                verify_slot_table(f"{request.job}/{request.step}/{name}", preview[name], tables[name], "刷新复核")
            return result, fresh

        def _on_ok(response) -> None:
            result, fresh = response
            if not result.ok:
                # 首层 tools_set 丢失回执时，已确认层也为空。失败后须重新读取刀具表。
                self._needs_refresh = True
                self._set_busy(False, "请核对 Genesis 刀具表后刷新，不要重复执行。")
                self.show_error("改写失败", result.message or "槽刀 +2μm 失败。")
                return
            self._display_context(fresh)
            self._set_busy(False, "刀具表已复核")
            message = (result.message or "已改写槽孔刀径。") + "\n已重新读取并核对刀具表。"
            self.feedback_banner.set_banner("success", message)

        def _on_err(exc: Exception) -> None:
            self._needs_refresh = True
            message = (f"{request.job}/{request.step} 层 {'、'.join(layers)}：{exc}\n"
                       "刀具表可能已写入。请先在 Genesis 核对 Drill Size，再刷新，不要重复执行。")
            logger.error("槽孔+2 复核未通过 %s", message)
            self._set_busy(False, "写入结果未确认，请核对后刷新")
            self.show_error("写入结果未确认", message)

        self.run_async(_apply_and_read_back, on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row.refresh_visuals()
        self.feedback_banner.refresh()
        if self._preview_layer:
            self._render_preview(self._preview_layer, self._preview_tools, unread=self._preview_unread)
        self._fit_preview_rows()
        self.preview_list.doItemsLayout()
