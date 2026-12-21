"""槽孔+2 前端窗体：勾选钻孔层 → 预览槽孔刀改动 → 一步写回刀具表。"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import replace
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import QEvent, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.slot_add_one import plan_increment, verify_slot_table

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    make_help_badge,
    repolish,
)
from .contracts import (
    SlotAddOneContext,
    SlotAddOneRequest,
    SlotAddOneResult,
    SlotLayerInfo,
    SlotTool,
)
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app, install_smooth_scroll, render_vector_pixmap

__all__ = [
    "SlotAddOneContext",
    "SlotAddOneRequest",
    "SlotAddOneResult",
    "SlotAddOneWindow",
    "plan_increment",
]

logger = logging.getLogger(__name__)

_RULE_TOOLTIP = (
    "仅修改 shape=slot 的槽孔刀：drill_size 增加 2 µm（如 500 → 502），\n"
    "finish_size 及其它刀具属性不变，层同步置 slots=yes；圆孔刀不动。\n"
    "若增加 2 µm 后与同层已有刀径冲突，整批中止不写入。"
)


class _SlotCheckBox(QWidget):
    """左侧独立勾选热区：仅切换该层勾选状态，不与行主体预览混淆。"""

    def __init__(self, layer_name: str, checked: bool, on_toggle, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._layer_name = layer_name
        self._checked = bool(checked)
        self._hovered = False
        self._on_toggle = on_toggle
        self.setFixedSize(26, 26)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip("选择是否对该层执行槽孔+2")

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self._checked != checked:
            self._checked = checked
            self.update()

    def is_checked(self) -> bool:
        return self._checked

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._on_toggle(self._layer_name)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        x = (float(self.width()) - 18.0) / 2.0
        y = (float(self.height()) - 18.0) / 2.0
        box = QRectF(x + 0.5, y + 0.5, 17.0, 17.0)
        if self._checked:
            fill = COLORS.brand_hover if (self._hovered and self.isEnabled()) else COLORS.brand_primary
            painter.setPen(QPen(QColor(fill), 1.0))
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))
            check_pix = render_vector_pixmap("check", 12, "#FFFFFF", stroke_width=2.2)
            painter.drawPixmap(int(round(x + 3.0)), int(round(y + 3.0)), check_pix)
        else:
            border = COLORS.brand_primary if (self._hovered and self.isEnabled()) else COLORS.border_strong
            painter.setPen(QPen(QColor(border), 1.2 if self._hovered else 1.0))
            painter.setBrush(QColor(COLORS.bg_surface))
            painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))
        painter.end()


class _SlotLayerRow(QFrame):
    """钻孔层解耦行：左侧独立勾选框切换执行范围，右侧行主体仅切换刀具预览。"""

    def __init__(
        self,
        info: SlotLayerInfo,
        checked: bool,
        previewing: bool,
        on_toggle,
        on_preview,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.name = info.name
        self.info = info
        self._checked = bool(checked)
        self._previewing = bool(previewing)
        self._hovered = False
        self._on_toggle = on_toggle
        self._on_preview = on_preview
        self.setObjectName("slotRow")
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setMinimumHeight(34)

        row = QHBoxLayout(self)
        row.setContentsMargins(15, 4, 10, 4)
        row.setSpacing(6)

        self.check_box = _SlotCheckBox(info.name, checked, on_toggle, self)
        row.addWidget(self.check_box, 0, Qt.AlignVCenter)

        self._name_label = QLabel(info.name, self)
        self._name_label.setProperty("role", "mono")
        row.addWidget(self._name_label, 1)

        self.slot_badge = QLabel("", self)
        self.slot_badge.setProperty("badge", "brand" if info.slot_count else "monoNeutral")
        row.addWidget(self.slot_badge)

        self.total = QLabel(f"{info.tool_count} 把刀", self)
        self.total.setProperty("badge", "monoNeutral")
        row.addWidget(self.total)

        self._refresh_badge()
        self._refresh()

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self._checked != checked:
            self._checked = checked
            self.check_box.set_checked(checked)
            self._refresh()

    def is_checked(self) -> bool:
        return self._checked

    def set_previewing(self, previewing: bool) -> None:
        previewing = bool(previewing)
        if self._previewing != previewing:
            self._previewing = previewing
            self._refresh()

    def is_previewing(self) -> bool:
        return self._previewing

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        self.check_box.setEnabled(enabled)
        self.update()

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

    def _refresh(self) -> None:
        self.check_box.update()
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._on_preview(self.name)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        rect = QRectF(0.75, 0.75, max(1.0, w - 1.5), max(1.0, h - 1.5))

        if self._previewing:
            bg = COLORS.bg_selected if self._checked else COLORS.bg_hover
            painter.setPen(QPen(QColor(COLORS.brand_fg), 1.5))
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(rect, float(RADII.badge), float(RADII.badge))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.brand_fg))
            bar_h = min(22.0, max(14.0, h - 10.0))
            painter.drawRoundedRect(QRectF(7.0, (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)
        elif self._checked:
            painter.setPen(QPen(QColor(COLORS.border_brand), 1.0))
            painter.setBrush(QColor(COLORS.bg_selected))
            painter.drawRoundedRect(rect, float(RADII.badge), float(RADII.badge))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.border_brand))
            bar_h = min(18.0, max(12.0, h - 12.0))
            painter.drawRoundedRect(QRectF(7.0, (h - bar_h) / 2.0, 3.0, bar_h), 1.5, 1.5)
        elif self._hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(COLORS.bg_hover))
            painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), float(RADII.badge), float(RADII.badge))
        painter.end()


class SlotAddOneWindow(BaseToolDialog):
    """槽孔+2 对话框：勾层 → 预览 → 写入。"""

    def __init__(
        self,
        service: Any,
        context: Optional[SlotAddOneContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("槽孔+2", parent, version=module_version("slot_add_one"))
        self._service = service
        self._context = resolved_context
        self._selected: Set[str] = set(resolved_context.default_layers)
        self._rows: Dict[str, _SlotLayerRow] = {}
        self._preview_layer = ""
        self._preview_tools: Tuple[SlotTool, ...] = ()
        self._preview_rows = []
        self._needs_refresh = False

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(780, 520, min_w=660, min_h=440)
        self._pick_initial_preview()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "槽孔+2",
            "shape=slot · +2 µm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_left_card(), 4)
        body.addWidget(self._build_right_card(), 5)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "执行槽孔+2",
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

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _selected_layers(self) -> Tuple[str, ...]:
        order = [info.name for info in self._context.layers]
        return tuple(name for name in order if name in self._selected)

    def _rebuild_layer_list(self) -> None:
        infos = self._context.layers
        self._selected &= {info.name for info in infos}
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
        tables = dict(self._context.tools_by_layer)
        for name, row in self._rows.items():
            if name not in tables:
                row.show_unread()
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        total_slot = sum(info.slot_count for info in self._context.layers if info.name in self._selected)
        self.count_label.setText(f"已选 {len(self._selected)} 层")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not self._busy and not self._needs_refresh and total_slot > 0)
            self.btn_ok.setText("执行槽孔+2" if not self._busy else "写入中…")
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif self._needs_refresh:
            self.status_label.setText("请核对 Genesis 刀具表后刷新，不要重复执行。")
        elif total_slot == 0:
            self.status_label.setText("所选层没有 shape=slot 的槽孔刀")
        elif not self._busy:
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
        if self._busy:
            return
        if name in self._selected:
            self._selected.discard(name)
        else:
            self._selected.add(name)
        row = self._rows.get(name)
        if row is not None:
            row.set_checked(name in self._selected)
        self._refresh_summary()
        self._load_preview(name)

    def _select_slot_layers(self) -> None:
        if self._busy:
            return
        self._selected = {info.name for info in self._context.layers if info.slot_count}
        for name, row in self._rows.items():
            row.set_checked(name in self._selected)
        self._refresh_summary()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._selected.clear()
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(busy, self._layer_card, self.step_combo, self.btn_cancel, self.btn_refresh)
        for row in self._rows.values():
            row.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy and not self._needs_refresh and bool(self._selected))
            self.btn_ok.setText("写入中…" if busy else "执行槽孔+2")
        self.status_label.setText(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _load_preview(self, layer: str) -> None:
        if not layer:
            return
        self._preview_layer = layer
        self._sync_preview_highlight()
        step = self._current_step()
        job = self._context.job
        prefetched = dict(self._context.tools_by_layer)
        if self._context.step == step and layer in prefetched:
            self._render_preview(layer, tuple(prefetched[layer]))
            self._refresh_summary()
            return
        self._set_busy(True, f"正在读取 {layer} 刀具表…")

        def _on_ok(tools: Tuple[SlotTool, ...]) -> None:
            info = SlotLayerInfo(layer, len(tools), sum(t.shape == "slot" for t in tools))
            prefetched[layer] = tools
            self._context = replace(self._context, tools_by_layer=tuple(prefetched.items()),
                                    layers=tuple(info if t.name == layer else t for t in self._context.layers))
            self._rows[layer].set_info(info)
            self._set_busy(False, "")
            self._render_preview(layer, tools)
            self._refresh_summary()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"读取 {layer} 刀具表失败：{exc}")
            self._render_preview(layer, ())

        self.run_async(lambda: self._service.load_tools(job, step, layer), on_success=_on_ok, on_error=_on_err)

    def _render_preview(self, layer: str, tools: Tuple[SlotTool, ...]) -> None:
        self._preview_tools = tuple(tools)
        self._preview_rows.clear()
        for idx in range(self.preview_list.count()):
            old_widget = self.preview_list.itemWidget(self.preview_list.item(idx))
            if old_widget is not None:
                old_widget.setParent(None)
                old_widget.deleteLater()
        self.preview_list.clear()
        changed = sum(1 for tool in tools if tool.changed)
        self.preview_badge.setText(f"{layer} · 改 {changed} 把" if tools else "无刀具")
        repolish(self.preview_badge, badge="countActive" if changed else "count")
        self.preview_list.setVisible(bool(tools))
        self.preview_empty.setVisible(not tools)
        if not tools:
            self.preview_empty.setText(f"图层 {layer} 未读到刀具（可能非钻孔层或刀具表为空）")
            return

        for tool in tools:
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

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and watched is self.preview_list.viewport():
            self._fit_preview_rows()
            self.preview_list.scheduleDelayedItemsLayout()
        return super().eventFilter(watched, event)

    def _fit_preview_rows(self) -> None:
        if not self._preview_rows:
            return
        # 原刀号可跳至四位以上。按当前字体统一列宽，窄栏把完整尺寸移至下一行。
        width = self.preview_list.viewport().width()
        number_width = max(30, max(num.sizeHint().width() for _, _, num, *_ in self._preview_rows))
        shape_width = max(shape.sizeHint().width() for _, _, _, shape, *_ in self._preview_rows)
        for item, grid, num, shape, size, result in self._preview_rows:
            num.setFixedWidth(number_width)
            shape.setFixedWidth(shape_width)
            needed = number_width + shape_width + 2 * SPACING.sm + grid.horizontalSpacing()
            if result is not None:
                needed += grid.horizontalSpacing() + result.sizeHint().width()
                if (width < needed) != (grid.itemAtPosition(0, 3) is None):
                    grid.removeWidget(result)
                    if width < needed:
                        grid.addWidget(result, 2, 0, 1, 4, Qt.AlignRight)
                    else:
                        grid.addWidget(result, 0, 3, Qt.AlignVCenter)
            narrow = width < needed + grid.horizontalSpacing() + size.fontMetrics().horizontalAdvance(size.text())
            if size.wordWrap() != narrow:
                grid.removeWidget(size)
                size.setWordWrap(narrow)
                if narrow:
                    grid.addWidget(size, 1, 0, 1, 4)
                else:
                    grid.addWidget(size, 0, 2)
            height = grid.heightForWidth(width) if narrow else grid.sizeHint().height()
            item.setSizeHint(QSize(0, max(2 * SPACING.lg, height) + SPACING.xs))

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self._reload_context(self._current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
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
        self._selected = set(context.default_layers)
        self._preview_layer = ""
        self._preview_tools = ()
        self._preview_rows.clear()
        self._rebuild_layer_list()
        self.preview_list.clear()
        self._pick_initial_preview()

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        if self._preview_layer:
            self._render_preview(self._preview_layer, self._preview_tools)

    def _on_apply(self) -> None:
        if self._busy or self._needs_refresh:
            return
        layers = self._selected_layers()
        if not layers:
            return
        request = SlotAddOneRequest(job=self._context.job, step=self._current_step(), layers=layers)
        preview = {name: table for name, table in self._context.tools_by_layer if name in layers}
        if request.step != self._context.step or any(name not in preview for name in layers):
            self.show_error("刀具表未就绪", "当前 Step 或所选层的刀具表未完整读取，请刷新后重新确认。")
            return
        self._set_busy(True, f"正在改写 {len(layers)} 层的槽孔刀径…")

        def _apply_and_read_back():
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
                self.show_error("改写失败", result.message or "槽孔+2 失败。")
                return
            self._display_context(fresh)
            self._set_busy(False, "刀具表已复核")
            message = (result.message or "已改写槽孔刀径。") + "\n已重新读取并核对刀具表。"
            QMessageBox.information(self, "槽孔+2 完成", message)

        def _on_err(exc: Exception) -> None:
            self._needs_refresh = True
            message = (f"{request.job}/{request.step} 层 {'、'.join(layers)}：{exc}\n"
                       "刀具表可能已写入。请先在 Genesis 核对 Drill Size，再刷新，不要重复执行。")
            logger.error("槽孔+2 复核未通过 %s", message)
            self._set_busy(False, "写入结果未确认，请核对后刷新")
            self.show_error("写入结果未确认", message)

        self.run_async(_apply_and_read_back, on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewSlotAddOneService

        SlotAddOneWindow(_PreviewSlotAddOneService()).show_modal()
