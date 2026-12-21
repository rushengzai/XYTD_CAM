"""钻孔检查与取整前端窗体：左侧选钻孔层，右侧按层预览补偿前后孔径（mm），内联二次确认后安全写回并复核。"""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QEvent, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.drill_clearance import select_safe, write_order
from xytd_cam.modules.drill_resize import (
    compensated_size,
    format_mm,
    needs_compensation,
    plan_compensation,
)
from xytd_cam.modules.drill_table import verify_slot_table

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    StatusBanner,
    _ElidedStatusLabel,
    make_help_badge,
    repolish,
)
from .contracts import (
    DrillResizeContext,
    DrillResizeLayerInfo,
    DrillResizePick,
    DrillResizeRequest,
    DrillResizeResult,
    SlotTool,
)
from .drill_widgets import DrillLayerCheckBox, DrillLayerRow
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app, install_smooth_scroll, render_vector_pixmap

__all__ = [
    "DrillResizeContext",
    "DrillResizePick",
    "DrillResizeRequest",
    "DrillResizeResult",
    "DrillResizeWindow",
]

logger = logging.getLogger(__name__)

_RULE_TOOLTIP = (
    "圆孔按 50 µm 就近取整，余数 25 µm 进一档。槽孔参与间距检查，不改径。\n"
    "先缩径，再按扩径量从小到大、加工数从多到少选刀。成品径和原刀号保持不变。\n"
    "取整后孔壁间距须 ≥ 100 µm。取消勾选后重新计算，悬停风险行可查孔位。"
)


def _valid_tools(tools: Tuple[SlotTool, ...]) -> Tuple[SlotTool, ...]:
    """只保留 drill_size>0 的有效钻孔刀。"""
    return tuple(tool for tool in tools if tool.drill_size_um > 0)


def _need_numbers(tools: Tuple[SlotTool, ...]) -> Tuple[int, ...]:
    return tuple(tool.number for tool in _valid_tools(tools) if tool.shape == "hole" and needs_compensation(tool.drill_size_um))


class _ToolIndex:
    """仅索引当前不可变上下文的预览数据。实际勾选和写后回读不进入索引。"""

    def __init__(self, context: DrillResizeContext) -> None:
        self.context = context
        self.tables = dict(context.tools_by_layer)
        self.order = {info.name: index for index, info in enumerate(context.layers)}
        self.needs = {layer: _need_numbers(tools) for layer, tools in self.tables.items()}
        self.empty = {(layer, n) for layer, n, count in context.counts if count <= 0}
        self.eligible = {(layer, number) for layer in self.order for number in self.needs.get(layer, ())} - self.empty
        self.diameters = dict(context.diameters)
        self.failed = tuple(name for name, values in context.diameters if values is None)
        self.all_sizes = tuple((name, number, size) for name, values in context.diameters
                               for number, size in values or ())


class _ResizeCheckBox(DrillLayerCheckBox):
    tooltip = "勾选后选中该层全部需要补偿的刀"


class _ResizeLayerRow(DrillLayerRow):
    row_name = "resizeLayerRow"
    check_type = _ResizeCheckBox

    def __init__(
        self,
        info: DrillResizeLayerInfo,
        need_count: int,
        valid_count: int,
        checked: bool,
        previewing: bool,
        unread: bool,
        on_toggle,
        on_preview,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(info, checked, previewing, on_toggle, on_preview, parent)
        self._need_count = int(need_count)
        self._valid_count = int(valid_count)
        self._unread = bool(unread)
        row = self.layout()
        self.need_badge = QLabel("", self)
        row.addWidget(self.need_badge)

        self.total_badge = QLabel("", self)
        self.total_badge.setProperty("badge", "monoNeutral")
        row.addWidget(self.total_badge)

        self._apply_badges()

    def _apply_badges(self) -> None:
        if self._unread:
            self.need_badge.setText("读取失败")
            repolish(self.need_badge, badge="danger")
            self.need_badge.setToolTip("该层刀具表读取失败，请刷新重试")
            self.total_badge.setText("请刷新")
            self.setToolTip("该层刀具表读取失败，无法勾选补偿")
        elif self._need_count:
            self.need_badge.setText(f"需补偿 {self._need_count}")
            repolish(self.need_badge, badge="brand")
            self.need_badge.setToolTip("该层有非 0.05 mm 整数倍的钻孔刀需要就近取整")
            self.total_badge.setText(f"{self._valid_count} 把刀")
            self.setToolTip("")
        else:
            self.need_badge.setText("无需补偿")
            repolish(self.need_badge, badge="monoNeutral")
            self.need_badge.setToolTip("该层没有可安全取整的圆孔刀")
            self.total_badge.setText(f"{self._valid_count} 把刀" if self._valid_count else "无钻刀")
            self.setToolTip("该层没有可安全取整的圆孔刀，点击行查看各刀状态")
        self.check_box.setEnabled(self.isEnabled() and self._can_check())

    def set_metrics(self, info: DrillResizeLayerInfo, need_count: int, valid_count: int, unread: bool = False) -> None:
        self.info = info
        self._need_count = int(need_count)
        self._valid_count = int(valid_count)
        self._unread = bool(unread)
        self._apply_badges()
        self.refresh_visuals()

    def _can_check(self) -> bool:
        return not self._unread and self._need_count > 0


class _ToolCheckBox(QWidget):
    """单刀勾选自绘复选框：与 DrillLayerCheckBox 一致的护眼双主题视觉与松手触发交互。"""

    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._checked = bool(checked)
        self._hovered = False
        self._pressed = False
        self.setFixedSize(28, 28)
        self.setCursor(QCursor(Qt.PointingHandCursor))

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        target = bool(checked)
        if self._checked != target:
            self._checked = target
            self.update()
            self.toggled.emit(self._checked)

    def is_checked(self) -> bool:
        return self._checked

    def set_checked(self, checked: bool) -> None:
        self.setChecked(checked)

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        if not enabled:
            self._hovered = False
            self._pressed = False
        self.setCursor(QCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor))
        self.update()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.EnabledChange:
            if not self.isEnabled():
                self._hovered = False
                self._pressed = False
            self.setCursor(QCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor))
            self.update()
        super().changeEvent(event)

    def enterEvent(self, event) -> None:
        if self.isEnabled():
            self._hovered = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered or self._pressed:
            self._hovered = False
            self._pressed = False
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed:
            self._pressed = False
            self.update()
            if event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.pos()):
                self.setChecked(not self._checked)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        enabled = self.isEnabled()
        side = 16.0 if (self._pressed and enabled) else 17.0
        x = (float(self.width()) - side) / 2.0
        y = (float(self.height()) - side) / 2.0
        box = QRectF(x, y, side, side)
        if self._checked:
            if not enabled:
                fill = COLORS.brand_disabled
            elif self._hovered:
                fill = COLORS.brand_hover
            else:
                fill = COLORS.brand_primary
            painter.setPen(QPen(QColor(fill), 1.0))
            painter.setBrush(QColor(fill))
            painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))
            if not enabled:
                painter.setOpacity(0.75)
            check_pix = render_vector_pixmap("check", 12, COLORS.switch_knob, stroke_width=2.2)
            painter.drawPixmap(int(round(box.center().x() - 6.0)), int(round(box.center().y() - 6.0)), check_pix)
        else:
            if not enabled:
                border = COLORS.border
                bg = COLORS.bg_subtle
                width = 1.0
            elif self._hovered:
                border = COLORS.brand_primary
                bg = COLORS.bg_surface
                width = 1.2
            else:
                border = COLORS.border_strong
                bg = COLORS.bg_surface
                width = 1.0
            painter.setPen(QPen(QColor(border), width))
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))
        painter.end()


class _ResizePreviewRow(QFrame):
    """右侧刀具预览行：刀号 + 形状 + 补偿前孔径 → 补偿后孔径 + 单刀勾选。"""

    def __init__(
        self,
        layer: str,
        tool: SlotTool,
        checked: bool,
        on_toggle,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.layer = layer
        self.tool = tool
        self._needs = tool.shape == "hole" and needs_compensation(tool.drill_size_um)
        self._on_toggle = on_toggle

        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.sm, SPACING.xs, SPACING.sm, SPACING.xs)
        self.setMinimumHeight(SPACING.lg * 2 + SPACING.xs)
        row.setSpacing(SPACING.sm)

        self.number_label = QLabel(f"#{tool.number}", self)
        self.number_label.setProperty("role", "monoSmall")
        self.number_label.setMinimumWidth(30)
        row.addWidget(self.number_label)

        self.shape_label = QLabel("槽孔" if tool.shape == "slot" else "圆孔", self)
        self.shape_label.setProperty("badge", "brand" if tool.shape == "slot" else "monoNeutral")
        row.addWidget(self.shape_label)

        self.before_label = QLabel(format_mm(tool.drill_size_um), self)
        self.before_label.setProperty("role", "mono")
        row.addWidget(self.before_label, 1)

        self.after_label = QLabel("", self)
        if self._needs:
            self.after_label.setText(f"→ {format_mm(compensated_size(tool.drill_size_um))} mm")
            row.addWidget(self.after_label, 0, Qt.AlignVCenter)
        else:
            self.after_label.setVisible(False)
            skip = "槽孔不改" if tool.shape == "slot" else (
                "目标为零" if compensated_size(tool.drill_size_um) == 0 else "整档")
            skip_badge = QLabel(skip, self)
            skip_badge.setProperty("badge", "monoNeutral")
            skip_badge.setToolTip(skip + "，保持原值")
            row.addWidget(skip_badge, 0, Qt.AlignVCenter)

        self.reason = QLabel(self)
        self.reason.setProperty("badge", "warn")
        self.reason.hide()
        row.addWidget(self.reason)
        self.check_box = _ToolCheckBox(bool(checked) and self._needs, self)
        self.check_box.setEnabled(self._needs)
        self.check_box.setToolTip(
            "勾选该刀按 0.05 mm 就近取整" if self._needs
            else "已是 0.05 mm 整数倍，无需补偿"
        )
        self.check_box.setVisible(self._needs)
        self.check_box.toggled.connect(self._on_toggled)
        row.addWidget(self.check_box, 0, Qt.AlignVCenter)
        self.apply_theme_style()

    def apply_theme_style(self) -> None:
        if self._needs:
            self.after_label.setStyleSheet(
                f"color: {COLORS.brand_fg}; font-family: '{FONTS.mono}', monospace; "
                "font-weight: 700; background: transparent; border: none;"
            )
        self.check_box.update()

    def set_reason(self, reason: str) -> None:
        self.reason.setText(reason.split(" · ")[0] if reason else "")
        self.reason.setVisible(bool(reason))
        self.setToolTip(reason)
        self.reason.setToolTip(reason)
        self.check_box.setEnabled(self._needs and not reason)
        self.check_box.setVisible(self._needs and not reason)
        delta = compensated_size(self.tool.drill_size_um) - self.tool.drill_size_um
        self.after_label.setToolTip(reason or f"变化 {delta:+d} µm")

    def _on_toggled(self, checked: bool) -> None:
        self._on_toggle(self.layer, self.tool.number, bool(checked))

    def set_checked(self, checked: bool) -> None:
        target = bool(checked) and self.needs_compensation
        if self.is_checked() != target:
            self.check_box.blockSignals(True)
            self.check_box.setChecked(target)
            self.check_box.blockSignals(False)

    def is_checked(self) -> bool:
        return self.check_box.isChecked()

    @property
    def needs_compensation(self) -> bool:
        return self._needs


class DrillResizeWindow(BaseToolDialog):
    """钻孔检查与取整对话框：选层预览 → 内联确认 → 安全写回并全字段复核。"""

    def __init__(
        self,
        service: Any,
        context: Optional[DrillResizeContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("钻孔检查与取整", parent, version=module_version("drill_resize"))
        self._service = service
        self._context = resolved_context
        self._index = _ToolIndex(resolved_context)
        self._reset_selection()
        self._rows: Dict[str, _ResizeLayerRow] = {}
        self._preview_layer = ""
        self._preview_tools: Tuple[SlotTool, ...] = ()
        self._preview_rows: List[_ResizePreviewRow] = []
        self._needs_refresh = not resolved_context.ready
        self._diameters_stale = False
        self._confirming = False

        self._build_layout()
        self._rebuild_layer_list()
        self._sync_context_banner()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        extra_height = self.diameter_card.sizeHint().height() + SPACING.md
        self.finalize_window(880, 580 + extra_height, min_w=800, min_h=480 + extra_height)
        self._pick_initial_preview()
        if self._needs_refresh:
            self._set_busy(False, self._context.error_message)

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "钻孔检查与取整",
            "50 µm 取整 · 孔距 ≥ 100 µm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self.feedback_banner = StatusBanner(self)
        root.addWidget(self.feedback_banner)
        self.diameter_card = self._build_diameters()
        root.addWidget(self.diameter_card)
        self.analysis_label = _ElidedStatusLabel(parent=self)
        self.analysis_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.analysis_label.setTextFormat(Qt.PlainText)
        root.addWidget(self.analysis_label)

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

    def _build_diameters(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        grid = QGridLayout(card)
        grid.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        grid.setHorizontalSpacing(SPACING.sm)
        grid.setVerticalSpacing(SPACING.xs)
        for col, title in enumerate(("孔径 (mm)", "最小孔径 · 当前 → 预计", "最大孔径 · 当前 → 预计")):
            label = QLabel(title, card)
            label.setProperty("role", "sectionTitle")
            grid.addWidget(label, 0, col)
            grid.setColumnStretch(col, 1 if not col else 2)
        self.diameter_scope = QLabel("全部钻孔层", card)
        grid.addWidget(self.diameter_scope, 1, 0)
        self.diameter_layer = QComboBox(card)
        self.diameter_layer.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.diameter_layer.currentTextChanged.connect(self._update_diameters)
        grid.addWidget(self.diameter_layer, 2, 0)
        self.diameter_labels = []
        for row in (1, 2):
            labels = []
            for col in (1, 2):
                value = _ElidedStatusLabel(parent=card)
                value.setProperty("role", "mono")
                value.setTextFormat(Qt.PlainText)
                value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                grid.addWidget(value, row, col)
                labels.append(value)
            self.diameter_labels.append(labels)
        return card

    def _update_diameters(self):
        index = self._tool_index
        layer = self.diameter_layer.currentText()
        self.diameter_layer.setToolTip(layer)
        self.diameter_layer.setEnabled(bool(layer) and not self._diameters_stale)
        incomplete = bool(index.failed) or not index.diameters or self._diameters_stale
        self.diameter_scope.setText("全层未确认" if incomplete else "全部钻孔层")
        repolish(self.diameter_scope, badge="warn" if incomplete else "monoNeutral")
        reason = "读取失败：" + "、".join(index.failed) if index.failed else "未取得刀径，请刷新"
        if self._diameters_stale:
            reason = "刀径待重新核对，请刷新"
        self.diameter_scope.setToolTip(reason if incomplete else "全部钻孔层的在用圆孔刀和槽刀，勾选只影响预计值")
        local = index.diameters.get(layer)
        single = tuple((layer, n, d) for n, d in local or ())
        for labels, sizes, error in (
            (self.diameter_labels[0], index.all_sizes, reason if incomplete else ""),
            (self.diameter_labels[1], single, "读取失败" if layer and local is None else ""),
        ):
            if self._diameters_stale or error or not sizes:
                for label in labels:
                    label.setText("—" if self._diameters_stale or error or not layer else "无在用刀具")
                    label.setToolTip(reason if self._diameters_stale else error)
                continue
            # 极值可能换刀，必须把未选刀、槽刀和辅助层一起重新比较。
            projected = tuple((name, n, compensated_size(d) if (name, n) in self._picked else d)
                              for name, n, d in sizes) if self._picked else sizes
            for label, extreme in zip(labels, (min, max)):
                name, n, before = extreme(sizes, key=lambda item: item[2])
                dest, num, after = extreme(projected, key=lambda item: item[2])
                value = format_mm(before)
                source = f"{name} #{n}"
                if self._picked:
                    value += f" → {format_mm(after)}"
                    if (name, n) != (dest, num):
                        source += f" → {dest} #{num}"
                label.setText(f"{value}   {source}")
                label.setToolTip(f"当前 {format_mm(before)} mm（{name} 刀{n}）\n"
                                 f"预计 {format_mm(after)} mm（{dest} 刀{num}）")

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
        install_smooth_scroll(self.preview_list, step_px=38)
        layout.addWidget(self.preview_list, 1)

        self.preview_empty = QLabel("点左侧层名预览刀具，勾选左侧层或右侧刀具后执行", card)
        self.preview_empty.setAlignment(Qt.AlignCenter)
        self.preview_empty.setProperty("role", "muted")
        self.preview_empty.setWordWrap(True)
        layout.addWidget(self.preview_empty, 1)
        return card

    def _build_confirm_bar(self) -> QFrame:
        bar = self.confirm_bar = QFrame(self)
        bar.setProperty("ruleBox", True)
        bar.setVisible(False)
        row = QHBoxLayout(bar)
        row.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        row.setSpacing(SPACING.sm)

        self.confirm_badge = QLabel("待确认 · 不可撤销", bar)
        self.confirm_badge.setProperty("badge", "warn")
        row.addWidget(self.confirm_badge, 0, Qt.AlignVCenter)

        self.confirm_label = QLabel("", bar)
        self.confirm_label.setWordWrap(True)
        self.confirm_label.setProperty("role", "secondary")
        row.addWidget(self.confirm_label, 1)

        self.btn_cancel_confirm = QPushButton("取消确认", bar)
        self.btn_cancel_confirm.setProperty("variant", "ghost")
        self.btn_cancel_confirm.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_cancel_confirm.clicked.connect(self._cancel_confirm)
        row.addWidget(self.btn_cancel_confirm, 0, Qt.AlignVCenter)
        return bar

    # ---------- 数据辅助 ----------

    @property
    def _tool_index(self) -> _ToolIndex:
        # 基类刷新和写后独立刷新都会替换上下文，同名工单或 Step 也必须重建。
        if self._index.context is not self._context:
            self._index = _ToolIndex(self._context)
        return self._index

    def _tables_map(self) -> Dict[str, Tuple[SlotTool, ...]]:
        return self._tool_index.tables.copy()

    def _is_unread(self, layer: str) -> bool:
        return layer not in self._tool_index.tables

    def _tools_of(self, layer: str) -> Tuple[SlotTool, ...]:
        return tuple(self._tool_index.tables.get(layer, ()))

    def _need_numbers(self, layer: str) -> Tuple[int, ...]:
        return tuple(n for n in self._tool_index.needs.get(layer, ())
                     if (layer, n) in self._tool_index.eligible and (layer, n) not in self._reasons)

    def _layer_fully_selected(self, layer: str) -> bool:
        needs = self._need_numbers(layer)
        return bool(needs) and all((layer, number) in self._picked for number in needs)

    def _selected_layers(self) -> Tuple[str, ...]:
        return tuple(
            info.name for info in self._context.layers if self._layer_fully_selected(info.name)
        )

    def _layer_selected_count(self, layer: str) -> int:
        return sum((layer, number) in self._picked for number in set(self._need_numbers(layer)))

    def _picked_picks(self) -> Tuple[DrillResizePick, ...]:
        index = self._tool_index
        picked = sorted(self._picked & index.eligible, key=lambda item: (index.order[item[0]], item[1]))
        return tuple(DrillResizePick(layer, number) for layer, number in picked)

    def _reset_selection(self):
        self._wanted = self._tool_index.eligible.copy() if self._context.ready else set()
        self._picked, self._reasons = select_safe(self._context, self._wanted)

    def _update_analysis(self):
        result = self._context.analysis
        if not result or not result.ok or result.incomplete:
            text = "检查不完整，禁止写入"
            if result and result.finding_count:
                text += f" · 局部最小值 {format_mm(result.min_distance_um)} mm"
        else:
            distance = f"{format_mm(result.min_distance_um)} mm" if result.finding_count else "未检出测量"
            text = f"Genesis 最小孔距  {distance}"
            if result.finding_count:
                text += f"  ·  {result.screen}  {result.layer}"
        original = [e for e in self._context.clearances if e.gap_um < 100]
        if original:
            text += f"  ·  原稿异常 {len(original)} 组"
        text += f"  ·  风险跳过 {len(self._reasons)} 把"
        details = [result.message if result else self._context.error_message]
        details.extend(f"{e.location} 原距 {e.gap_um:.4f} µm" for e in original)
        details.extend(self._reasons.values())
        self.analysis_label.setText(text)
        self.analysis_label.setToolTip("\n".join(details))
        warning = original or self._reasons or not self._context.ready
        repolish(self.analysis_label, badge="warn" if warning else "monoNeutral")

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
        self.diameter_layer.blockSignals(True)
        self.diameter_layer.clear()
        self.diameter_layer.addItems(list(self._tool_index.diameters))
        self.diameter_layer.blockSignals(False)
        self._picked.intersection_update(self._tool_index.eligible)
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
        self.diameter_layer.setCurrentText(layer)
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
            self.preview_badge.setText(f"{layer} · 改 {selected_count} 把")
        else:
            self.preview_badge.setText("未选层")
        repolish(self.preview_badge, badge="countActive" if selected_count else "count")

    def _render_preview(self, layer: str, tools: Tuple[SlotTool, ...], *, unread: bool = False) -> None:
        valid = () if unread else _valid_tools(tuple(tools))
        self._preview_tools = valid
        self._clear_preview_list()
        selected_count = self._layer_selected_count(layer) if (layer and not unread) else 0
        self._update_preview_badge(layer, selected_count, unread=unread)
        self.preview_list.setVisible(bool(valid))
        self.preview_empty.setVisible(not valid)
        if not valid:
            if unread and layer:
                self.preview_empty.setText(f"图层 {layer} 刀具表读取失败，请检查后点击「刷新」")
            elif layer:
                self.preview_empty.setText(f"图层 {layer} 没有可补偿的钻孔刀（drill_size>0）")
            else:
                self.preview_empty.setText("当前料号没有可补偿的钻孔刀（drill_size>0）")
            return
        for tool in valid:
            row_w = _ResizePreviewRow(
                layer,
                tool,
                (layer, tool.number) in self._picked,
                self._on_toggle_tool,
                self.preview_list,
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

    # ---------- 确认态 ----------

    def _cancel_confirm(self) -> None:
        if not self._confirming:
            return
        self._confirming = False
        self.confirm_bar.setVisible(False)
        self.confirm_label.setText("")
        self._refresh_summary()

    def _enter_confirm(self, picks: Tuple[DrillResizePick, ...]) -> None:
        layers = tuple(dict.fromkeys(pick.layer for pick in picks))
        self._confirming = True
        self.confirm_label.setText(
            f"即将在 {self._current_step()} 对 {'、'.join(layers)} 共 {len(picks)} 把钻孔刀按 0.05 mm 就近取整，"
            "写入后不可撤销。请再次点击「确认写入」执行。"
        )
        self.confirm_bar.setVisible(True)
        self._refresh_summary()

    # ---------- 交互 ----------

    def _on_preview_layer(self, name: str) -> None:
        """点击行主体仅切换右侧刀具预览，不改动该层勾选状态。"""
        if self._busy or self._needs_refresh or not name:
            return
        self._load_preview(name)

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy or self._needs_refresh:
            return
        needs = self._need_numbers(name)
        if not needs:
            return
        self._cancel_confirm()
        keys = {key for key in self._tool_index.eligible if key[0] == name}
        if self._layer_fully_selected(name):
            self._wanted.difference_update(keys)
        else:
            self._wanted.update(keys)
        self._recalculate()
        if name != self._preview_layer:
            self._load_preview(name)

    def _on_toggle_tool(self, layer: str, number: int, checked: bool) -> None:
        if self._busy or self._needs_refresh:
            return
        self._cancel_confirm()
        key = layer, number
        if checked:
            self._wanted.add(key)
        else:
            self._wanted.discard(key)
        self._recalculate()

    def _select_all(self) -> None:
        if self._busy or self._needs_refresh:
            return
        self._cancel_confirm()
        self._wanted = self._tool_index.eligible.copy()
        self._recalculate()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._cancel_confirm()
        self._wanted.clear()
        self._recalculate()

    def _recalculate(self):
        self._picked, self._reasons = select_safe(self._context, self._wanted)
        for name, row in self._rows.items():
            row.set_metrics(row.info, len(self._need_numbers(name)),
                            len(_valid_tools(self._tools_of(name))), self._is_unread(name))
        self._mark_risks()
        self._sync_layer_rows()
        self._apply_selection_to_preview()
        self._refresh_summary()

    def _apply_selection_to_preview(self) -> None:
        if not self._preview_layer:
            return
        self._sync_preview_checks(self._preview_layer)
        self._update_preview_badge(
            self._preview_layer,
            self._layer_selected_count(self._preview_layer),
            unread=self._is_unread(self._preview_layer),
        )

    # ---------- 状态 ----------

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _refresh_summary(self) -> None:
        self._update_analysis()
        self._update_diameters()
        picked = len(self._picked & self._tool_index.eligible)
        selected_layers = self._selected_layers()
        self.count_label.setText(f"已选 {len({k[0] for k in self._picked})} 层")
        locked = self._busy or self._needs_refresh
        can_apply = (not locked) and self._context.ready and picked > 0
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can_apply)
            if self._busy:
                self.btn_ok.setText("补偿中…")
            elif self._confirming and can_apply:
                self.btn_ok.setText("确认写入")
            else:
                self.btn_ok.setText("执行补偿")
        if self._context.error_message:
            self._set_status(self._context.error_message)
        elif self._needs_refresh:
            self._set_status("请核对 Genesis 刀具表后点击「刷新」，不要重复执行。")
        elif not self._busy:
            if self._confirming and picked:
                self._set_status(f"待确认：将补偿 {picked} 把钻孔刀（点击「确认写入」立即写回）")
            elif picked:
                self._set_status(f"待补偿 {picked} 把刀（按 0.05 mm 就近取整）")
            else:
                self._set_status("请勾选需要补偿的刀（左侧勾选整层或右侧逐刀勾选）")
        repolish(self.count_label, badge="countActive" if selected_layers else "count")
        self._update_badges(picked)

    def _update_badges(self, picked: int) -> None:
        if self._preview_layer and self._is_unread(self._preview_layer):
            repolish(self.preview_badge, badge="danger")
        else:
            repolish(self.preview_badge, badge="countActive" if picked else "count")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        locked = busy or self._needs_refresh
        if busy or (self._needs_refresh and self._context.ready):
            self._diameters_stale = True
            self._update_diameters()
        self.set_busy_controls(busy, self.btn_cancel, self.btn_refresh)
        self._layer_card.setEnabled(not locked)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy and (not locked or not self._context.ready))
        for row in self._rows.values():
            row.setEnabled(not locked)
        for row in self._preview_rows:
            row.setEnabled(not locked)
        if self.btn_ok is not None:
            can_apply = (not locked) and self._context.ready and not self._picked.isdisjoint(self._tool_index.eligible)
            self.btn_ok.setEnabled(can_apply)
            if busy:
                self.btn_ok.setText("补偿中…")
            elif self._confirming and can_apply:
                self.btn_ok.setText("确认写入")
            else:
                self.btn_ok.setText("执行补偿")
        if text or busy:
            self._set_status(text or "补偿中…")
        QApplication.processEvents()

    # ---------- 刷新与执行 ----------

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy or (self._needs_refresh and self._context.ready):
            return
        self._picked.clear()
        self._cancel_confirm()
        self._reload_context(self._current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._picked.clear()
        self._cancel_confirm()
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        def _on_loaded(context: DrillResizeContext) -> None:
            if not step and context.ready and self._current_step() != context.step:
                self._reload_context(self._current_step())
                return
            self._display_context(context)
            self._sync_context_banner()

        self.reload_step_context(step, "正在检查孔距并核对刀具表…", _on_loaded)

    def _display_context(self, context: DrillResizeContext) -> None:
        self._context = context
        self._diameters_stale = False
        self._needs_refresh = not context.ready
        self._confirming = False
        self.confirm_bar.setVisible(False)
        self._reset_selection()
        self._preview_layer = ""
        self._preview_tools = ()
        self._clear_preview_list()
        self._rebuild_layer_list()
        self._set_busy(False, "")
        self._pick_initial_preview()

    def _lock_after_failure(self, banner_text: str, status_text: str) -> None:
        self._needs_refresh = True
        self._confirming = False
        self.confirm_bar.setVisible(False)
        self._set_busy(False, status_text)
        self.feedback_banner.set_banner("danger", banner_text)
        self._set_status(status_text, banner_text)

    def _on_apply(self) -> None:
        if self._busy or self._needs_refresh or not self._context.ready:
            return
        picks = self._picked_picks()
        if not picks:
            self._set_status("请勾选需要补偿的刀（左侧勾选整层或右侧逐刀勾选）")
            return

        if not self._confirming:
            self._enter_confirm(picks)
            return

        step = self._current_step()
        layers = tuple(dict.fromkeys(pick.layer for pick in picks))
        tables_before = self._tables_map()
        if step != self._context.step or any(name not in tables_before for name in layers):
            self._cancel_confirm()
            self.feedback_banner.set_banner("warn", "当前 Step 或所选层的刀具表未完整读取，请刷新后重新确认。")
            self._set_status("刀具表未就绪，请先刷新")
            return

        try:
            layers = write_order(self._context, self._picked, layers)
        except ValueError as exc:
            self._cancel_confirm()
            self.feedback_banner.set_banner("warn", str(exc))
            return
        preview = {name: tables_before[name] for name in layers}
        expected_plans: Dict[str, Tuple[SlotTool, ...]] = {}
        by_layer: Dict[str, List[int]] = {}
        for pick in picks:
            by_layer.setdefault(pick.layer, []).append(pick.tool_number)
        for name in layers:
            planned, _ = plan_compensation(preview[name], by_layer[name])
            expected_plans[name] = planned

        request = DrillResizeRequest(job=self._context.job, step=step, picks=picks, snapshot=self._context.snapshot)
        self._confirming = False
        self.confirm_bar.setVisible(False)
        self._set_busy(True, f"正在补偿 {len(picks)} 把钻孔刀…")

        def _apply_and_read_back():
            # 异常可能发生在 tools_set 之后，任何失败都交由下方的锁定流程处理。
            result = self._service.apply(request, preview=preview)
            if not result.ok:
                return result, None
            fresh = self._service.load_context(request.step)
            if not fresh.ready:
                raise ValueError(fresh.error_message or "刷新后未读取到工单和 Step。")
            if (fresh.job.casefold(), fresh.step.casefold()) != (request.job.casefold(), request.step.casefold()):
                raise ValueError(f"刷新后工单或 Step 不一致，实际 {fresh.job}/{fresh.step}。")
            changed_keys = {(pick.layer, pick.tool_number) for pick in picks}
            for edge in fresh.clearances:
                if edge.gap_um < 100 and changed_keys.intersection((edge.first, edge.second)):
                    raise ValueError(f"写后孔距不足 {edge.gap_um:.4f} µm，{edge.location}。")
            fresh_tables = dict(fresh.tools_by_layer)
            expected_layers = tuple(name for name in layers if any(t.changed for t in expected_plans[name]))
            if (
                result.step.casefold() != request.step.casefold()
                or not expected_layers
                or result.layers != expected_layers
            ):
                raise ValueError(
                    f"写入范围与预览不一致，期望 {request.step} {expected_layers}，"
                    f"实际 {result.step} {result.layers}。"
                )
            for name in result.layers:
                if name not in fresh_tables:
                    raise ValueError(f"刷新后未读到 {name} 刀具表。")
                verify_slot_table(
                    f"{request.job}/{request.step}/{name}",
                    expected_plans[name],
                    fresh_tables[name],
                    "刷新复核",
                )
            return result, fresh

        def _on_ok(response) -> None:
            result, fresh = response
            if not result.ok:
                detail = (result.message or "钻孔检查与取整失败。").strip()
                self._lock_after_failure(
                    detail,
                    "请核对 Genesis 刀具表后点击「刷新」，不要重复执行。",
                )
                return
            self._display_context(fresh)
            summary = (result.message or "已完成钻孔检查与取整。").strip()
            self.feedback_banner.set_banner("success", f"{summary}\n已重新读取并核对刀具表。")
            self._set_status(summary.splitlines()[0], summary)

        def _on_err(exc: Exception) -> None:
            message = (
                f"{request.job}/{request.step} 层 {'、'.join(layers)}：{exc}\n"
                "刀具表可能已写入。请先在 Genesis 核对 Drill Size，再点击「刷新」，不要重复执行。"
            )
            logger.error("钻孔检查与补整复核未通过 %s", message)
            self._lock_after_failure(message, "写入结果未确认，请核对后刷新")

        self.run_async(_apply_and_read_back, on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row.refresh_visuals()
        for row in self._preview_rows:
            row.apply_theme_style()
            row.check_box.update()
        self.feedback_banner.refresh()
        self._refresh_summary()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewDrillResizeService

        DrillResizeWindow(_PreviewDrillResizeService()).show_modal()
