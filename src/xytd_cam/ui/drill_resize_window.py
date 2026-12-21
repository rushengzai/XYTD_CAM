"""钻孔补整前端窗体：左侧选钻孔层，右侧按层预览补偿前后孔径（mm），内联二次确认后安全写回并复核。"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import replace
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt5.QtCore import QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QCursor, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.drill_resize import (
    compensated_size,
    format_mm,
    needs_compensation,
    plan_compensation,
)
from xytd_cam.modules.slot_add_one import verify_slot_table

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    StatusBanner,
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
    "钻孔孔径按 0.05 mm 进制向上取整：补偿后取大于原孔径的最小 0.05 mm 整数倍\n"
    "（例如 0.220 → 0.250 mm、0.270 → 0.300 mm）；已经是 0.05 mm 整数倍的刀无需补偿、保持原值。\n"
    "左侧勾选钻孔层可一次选中该层所有可补偿的刀；右侧逐刀显示补偿前 → 补偿后（mm）并单独勾选。\n"
    "只改 drill_size，finish_size/形状/加工数/公差等属性全字段写后复核；撞径时整批中止不写。"
)


def _valid_tools(tools: Tuple[SlotTool, ...]) -> Tuple[SlotTool, ...]:
    """只保留 drill_size>0 的有效钻孔刀。"""
    return tuple(tool for tool in tools if tool.drill_size_um > 0)


def _need_numbers(tools: Tuple[SlotTool, ...]) -> Tuple[int, ...]:
    return tuple(tool.number for tool in _valid_tools(tools) if needs_compensation(tool.drill_size_um))


class _ResizeCheckBox(QWidget):
    """左侧独立勾选热区：仅切换该层全部可补偿刀具的勾选状态。"""

    def __init__(self, layer_name: str, checked: bool, on_toggle, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._layer_name = layer_name
        self._checked = bool(checked)
        self._hovered = False
        self._on_toggle = on_toggle
        self.setFixedSize(26, 26)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setToolTip("勾选后选中该层全部需要补偿的刀")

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
            check_pix = render_vector_pixmap("check", 12, COLORS.switch_knob, stroke_width=2.2)
            painter.drawPixmap(int(round(x + 3.0)), int(round(y + 3.0)), check_pix)
        else:
            enabled = self.isEnabled()
            border = COLORS.brand_primary if (self._hovered and enabled) else COLORS.border_strong
            painter.setPen(QPen(QColor(border), 1.2 if (self._hovered and enabled) else 1.0))
            painter.setBrush(QColor(COLORS.bg_surface))
            painter.drawRoundedRect(box, float(RADII.badge), float(RADII.badge))
        painter.end()


class _ResizeLayerRow(QFrame):
    """钻孔层行：左侧勾选该层全部可补偿刀，点击行主体切换右侧刀具预览。"""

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
        super().__init__(parent)
        self.name = info.name
        self.info = info
        self._need_count = int(need_count)
        self._valid_count = int(valid_count)
        self._checked = bool(checked)
        self._previewing = bool(previewing)
        self._unread = bool(unread)
        self._hovered = False
        self._on_toggle = on_toggle
        self._on_preview = on_preview
        self.setObjectName("resizeLayerRow")
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setMinimumHeight(34)

        row = QHBoxLayout(self)
        row.setContentsMargins(15, 4, 10, 4)
        row.setSpacing(6)

        self.check_box = _ResizeCheckBox(info.name, checked, on_toggle, self)
        row.addWidget(self.check_box, 0, Qt.AlignVCenter)

        self.name_label = QLabel(info.name, self)
        self.name_label.setProperty("role", "mono")
        row.addWidget(self.name_label, 1)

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
            self.need_badge.setToolTip("该层刀具表读取失败，请点击查看或刷新重试")
            self.total_badge.setText("请刷新")
            self.setToolTip("该层刀具表读取失败，无法勾选补偿")
        elif self._need_count:
            self.need_badge.setText(f"需补偿 {self._need_count}")
            repolish(self.need_badge, badge="brand")
            self.need_badge.setToolTip("该层有非 0.05 mm 整数倍的钻孔刀需要向上补偿")
            self.total_badge.setText(f"{self._valid_count} 把刀")
            self.setToolTip("")
        else:
            self.need_badge.setText("无需补偿")
            repolish(self.need_badge, badge="monoNeutral")
            self.need_badge.setToolTip("该层没有非 0.05 mm 整数倍的钻孔刀")
            self.total_badge.setText(f"{self._valid_count} 把刀" if self._valid_count else "无钻刀")
            self.setToolTip("该层没有需要补偿的钻孔刀（drill_size 已是 0.05 mm 整数倍）")
        self.check_box.setEnabled(self.isEnabled() and (not self._unread) and self._need_count > 0)

    def set_metrics(self, info: DrillResizeLayerInfo, need_count: int, valid_count: int, unread: bool = False) -> None:
        self.info = info
        self._need_count = int(need_count)
        self._valid_count = int(valid_count)
        self._unread = bool(unread)
        self._apply_badges()
        self.refresh_visuals()

    def set_checked(self, checked: bool) -> None:
        checked = bool(checked)
        if self._checked != checked:
            self._checked = checked
            self.check_box.set_checked(checked)
            self.update()

    def is_checked(self) -> bool:
        return self._checked

    def set_previewing(self, previewing: bool) -> None:
        previewing = bool(previewing)
        if self._previewing != previewing:
            self._previewing = previewing
            self.update()

    def is_previewing(self) -> bool:
        return self._previewing

    def setEnabled(self, enabled: bool) -> None:
        super().setEnabled(enabled)
        self.check_box.setEnabled(bool(enabled) and (not self._unread) and self._need_count > 0)
        self.update()

    def refresh_visuals(self) -> None:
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
        self._needs = needs_compensation(tool.drill_size_um)
        self._on_toggle = on_toggle

        row = QHBoxLayout(self)
        row.setContentsMargins(SPACING.sm, 5, SPACING.sm, 5)
        row.setSpacing(SPACING.sm)

        self.number_label = QLabel(f"#{tool.number}", self)
        self.number_label.setProperty("role", "monoSmall")
        self.number_label.setMinimumWidth(30)
        row.addWidget(self.number_label)

        self.shape_label = QLabel(tool.shape or "-", self)
        self.shape_label.setProperty("badge", "brand" if tool.shape == "slot" else "monoNeutral")
        row.addWidget(self.shape_label)

        self.before_label = QLabel(f"drill {format_mm(tool.drill_size_um)} mm", self)
        self.before_label.setProperty("role", "mono")
        row.addWidget(self.before_label, 1)

        self.after_label = QLabel("", self)
        if self._needs:
            self.after_label.setText(f"→ {format_mm(compensated_size(tool.drill_size_um))} mm")
            self.after_label.setToolTip(
                f"按 0.05 mm 进制向上取整：{format_mm(tool.drill_size_um)} → "
                f"{format_mm(compensated_size(tool.drill_size_um))} mm"
            )
            row.addWidget(self.after_label, 0, Qt.AlignVCenter)
            self.apply_theme_style()
        else:
            self.after_label.setVisible(False)
            skip_badge = QLabel("无需补偿", self)
            skip_badge.setProperty("badge", "monoNeutral")
            skip_badge.setToolTip("已是 0.05 mm 整数倍，保持原值")
            row.addWidget(skip_badge, 0, Qt.AlignVCenter)

        self.check_box = QCheckBox(self)
        self.check_box.setChecked(bool(checked) and self._needs)
        self.check_box.setEnabled(self._needs)
        self.check_box.setCursor(QCursor(Qt.PointingHandCursor))
        self.check_box.setFixedWidth(22)
        self.check_box.setToolTip(
            "勾选该刀按 0.05 mm 进制向上补偿" if self._needs
            else "已是 0.05 mm 整数倍，无需补偿"
        )
        self.check_box.setVisible(self._needs)
        self.check_box.toggled.connect(self._on_toggled)
        row.addWidget(self.check_box, 0, Qt.AlignVCenter)

    def apply_theme_style(self) -> None:
        if self._needs:
            self.after_label.setStyleSheet(
                f"color: {COLORS.brand_fg}; font-family: '{FONTS.mono}', monospace; "
                "font-weight: 700; background: transparent; border: none;"
            )

    def _on_toggled(self, checked: bool) -> None:
        self._on_toggle(self.layer, self.tool.number, bool(checked))

    def set_checked(self, checked: bool) -> None:
        target = bool(checked) and self._needs
        if self.check_box.isChecked() != target:
            self.check_box.blockSignals(True)
            self.check_box.setChecked(target)
            self.check_box.blockSignals(False)

    def is_checked(self) -> bool:
        return self.check_box.isChecked()

    @property
    def needs_compensation(self) -> bool:
        return self._needs


class DrillResizeWindow(BaseToolDialog):
    """钻孔补整对话框：选层预览 → 内联确认 → 安全写回并全字段复核。"""

    def __init__(
        self,
        service: Any,
        context: Optional[DrillResizeContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("钻孔补整", parent, version=module_version("drill_resize"))
        self._service = service
        self._context = resolved_context
        # 默认不勾选任何刀：改写孔径不可撤销，须由用户显式勾选并确认
        self._picked: Set[Tuple[str, int]] = set()
        self._rows: Dict[str, _ResizeLayerRow] = {}
        self._preview_layer = ""
        self._preview_tools: Tuple[SlotTool, ...] = ()
        self._preview_rows: List[_ResizePreviewRow] = []
        self._needs_refresh = not resolved_context.ready
        self._confirming = False

        self._build_layout()
        self._rebuild_layer_list()
        self._sync_context_banner()
        self.bind_standard_shortcuts(on_confirm=self._on_apply, on_cancel=self._on_cancel)
        self.finalize_window(780, 560, min_w=680, min_h=460)
        self._pick_initial_preview()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "钻孔补整",
            "钻孔补偿 · 0.05 mm 进制向上取整",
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

    def _tables_map(self) -> Dict[str, Tuple[SlotTool, ...]]:
        return dict(self._context.tools_by_layer)

    def _is_unread(self, layer: str) -> bool:
        return layer not in self._tables_map()

    def _tools_of(self, layer: str) -> Tuple[SlotTool, ...]:
        return tuple(self._tables_map().get(layer, ()))

    def _need_numbers(self, layer: str) -> Tuple[int, ...]:
        if self._is_unread(layer):
            return ()
        return _need_numbers(self._tools_of(layer))

    def _layer_fully_selected(self, layer: str) -> bool:
        needs = self._need_numbers(layer)
        return bool(needs) and all((layer, number) in self._picked for number in needs)

    def _selected_layers(self) -> Tuple[str, ...]:
        return tuple(
            info.name for info in self._context.layers if self._layer_fully_selected(info.name)
        )

    def _layer_selected_count(self, layer: str) -> int:
        needs = set(self._need_numbers(layer))
        return sum(1 for (name, number) in self._picked if name == layer and number in needs)

    def _picked_picks(self) -> Tuple[DrillResizePick, ...]:
        order = {info.name: index for index, info in enumerate(self._context.layers)}
        valid: Set[Tuple[str, int]] = set()
        for info in self._context.layers:
            for number in self._need_numbers(info.name):
                valid.add((info.name, number))
        picked = sorted(
            ((layer, number) for layer, number in self._picked if (layer, number) in valid),
            key=lambda item: (order.get(item[0], len(order)), item[1]),
        )
        return tuple(DrillResizePick(layer, number) for layer, number in picked)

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
        names = {info.name for info in infos}
        self._picked = {
            (layer, number) for layer, number in self._picked
            if layer in names and number in self._need_numbers(layer)
        }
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
        self._refresh_summary()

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
        self._sync_preview_highlight()
        step = self._current_step()
        tables = self._tables_map()
        if self._context.step == step and layer in tables:
            self._render_preview(layer, tuple(tables[layer]))
            self._refresh_summary()
            return
        if not hasattr(self._service, "load_tools"):
            self._render_preview(layer, (), unread=True)
            self._refresh_summary()
            return
        self._set_busy(True, f"正在读取 {layer} 刀具表…")

        def _on_ok(tools: Tuple[SlotTool, ...]) -> None:
            tools = tuple(tools)
            valid = _valid_tools(tools)
            info = DrillResizeLayerInfo(layer, len(tools), len(valid))
            tables[layer] = tools
            unread = tuple(name for name in self._context.unread_layers if name != layer)
            warning = self._context.warning_message if unread else ""
            self._context = replace(
                self._context,
                tools_by_layer=tuple(tables.items()),
                layers=tuple(info if item.name == layer else item for item in self._context.layers),
                unread_layers=unread,
                warning_message=warning,
            )
            row = self._rows.get(layer)
            if row is not None:
                row.set_metrics(info, len(_need_numbers(tools)), len(valid), unread=False)
            self._set_busy(False, "")
            self._sync_context_banner()
            self._render_preview(layer, tools)
            self._refresh_summary()

        def _on_err(exc: Exception) -> None:
            detail = f"读取 {layer} 刀具表失败：{exc}"
            self._set_busy(False, detail)
            self.feedback_banner.set_banner("danger", detail)
            self._render_preview(layer, (), unread=True)

        self.run_async(
            lambda: self._service.load_tools(self._context.job, step, layer),
            on_success=_on_ok,
            on_error=_on_err,
        )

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
            row_w.setEnabled(not self._busy and not self._needs_refresh)
            item = QListWidgetItem(self.preview_list)
            item.setSizeHint(QSize(0, row_w.sizeHint().height()))
            self.preview_list.addItem(item)
            self.preview_list.setItemWidget(item, row_w)
            self._preview_rows.append(row_w)

    def _sync_preview_checks(self, layer: str) -> None:
        for row in self._preview_rows:
            row.set_checked((layer, row.tool.number) in self._picked)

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
            f"即将在 {self._current_step()} 对 {'、'.join(layers)} 共 {len(picks)} 把钻孔刀按 0.05 mm 进制向上补偿，"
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
        if all((name, number) in self._picked for number in needs):
            for number in needs:
                self._picked.discard((name, number))
        else:
            for number in needs:
                self._picked.add((name, number))
        self._sync_layer_rows()
        if name == self._preview_layer:
            self._apply_selection_to_preview()
            self._refresh_summary()
        else:
            self._load_preview(name)

    def _on_toggle_tool(self, layer: str, number: int, checked: bool) -> None:
        if self._busy or self._needs_refresh:
            return
        self._cancel_confirm()
        if checked:
            self._picked.add((layer, number))
        else:
            self._picked.discard((layer, number))
        row = self._rows.get(layer)
        if row is not None:
            row.set_checked(self._layer_fully_selected(layer))
        if layer == self._preview_layer:
            self._update_preview_badge(layer, self._layer_selected_count(layer))
        self._refresh_summary()

    def _select_all(self) -> None:
        if self._busy or self._needs_refresh:
            return
        self._cancel_confirm()
        self._picked = {
            (info.name, number)
            for info in self._context.layers
            for number in self._need_numbers(info.name)
        }
        self._sync_layer_rows()
        self._apply_selection_to_preview()
        self._refresh_summary()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._cancel_confirm()
        self._picked.clear()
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

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _refresh_summary(self) -> None:
        picked = len(self._picked_picks())
        selected_layers = self._selected_layers()
        self.count_label.setText(f"已选 {len(selected_layers)} 层")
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
                self._set_status(f"待补偿 {picked} 把刀（按 0.05 mm 进制向上取整）")
            else:
                self._set_status("请勾选需要补偿的刀（左侧勾选整层或右侧逐刀勾选）")
        self._update_badges(picked)

    def _update_badges(self, picked: int) -> None:
        repolish(self.count_label, badge="countActive" if self._selected_layers() else "count")
        if self._preview_layer and self._is_unread(self._preview_layer):
            repolish(self.preview_badge, badge="danger")
        else:
            repolish(self.preview_badge, badge="countActive" if picked else "count")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        locked = busy or self._needs_refresh
        self.set_busy_controls(busy, self.btn_cancel, self.btn_refresh)
        self._layer_card.setEnabled(not locked)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not locked)
        for row in self._rows.values():
            row.setEnabled(not locked)
        for row in self._preview_rows:
            row.setEnabled(not locked)
        if self.btn_ok is not None:
            can_apply = (not locked) and self._context.ready and bool(self._picked_picks())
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
        if self._busy or self._needs_refresh:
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

        self.reload_step_context(step, "正在读取钻孔层与刀具表…", _on_loaded)

    def _display_context(self, context: DrillResizeContext) -> None:
        self._context = context
        self._needs_refresh = not context.ready
        self._confirming = False
        self.confirm_bar.setVisible(False)
        self._picked.clear()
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

        preview = {name: tables_before[name] for name in layers}
        expected_plans: Dict[str, Tuple[SlotTool, ...]] = {}
        by_layer: Dict[str, List[int]] = {}
        for pick in picks:
            by_layer.setdefault(pick.layer, []).append(pick.tool_number)
        for name in layers:
            planned, _ = plan_compensation(preview[name], by_layer[name])
            expected_plans[name] = planned

        request = DrillResizeRequest(job=self._context.job, step=step, picks=picks)
        self._confirming = False
        self.confirm_bar.setVisible(False)
        self._set_busy(True, f"正在补偿 {len(picks)} 把钻孔刀…")

        def _apply_and_read_back():
            try:
                result = self._service.apply(request, preview=preview)
            except TypeError:
                # 兼容仅接收单个 request 参数的预览/测试桩服务
                result = self._service.apply(request)
            if not result.ok:
                return result, None
            fresh = self._service.load_context(request.step)
            if not fresh.ready:
                raise ValueError(fresh.error_message or "刷新后未读取到工单和 Step。")
            if (fresh.job.casefold(), fresh.step.casefold()) != (request.job.casefold(), request.step.casefold()):
                raise ValueError(f"刷新后工单或 Step 不一致，实际 {fresh.job}/{fresh.step}。")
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
                detail = (result.message or "钻孔补整失败。").strip()
                self._lock_after_failure(
                    detail,
                    "请核对 Genesis 刀具表后点击「刷新」，不要重复执行。",
                )
                return
            self._display_context(fresh)
            summary = (result.message or "已完成钻孔补整。").strip()
            self.feedback_banner.set_banner("success", f"{summary}\n已重新读取并核对刀具表。")
            self._set_status(summary.splitlines()[0], summary)

        def _on_err(exc: Exception) -> None:
            message = (
                f"{request.job}/{request.step} 层 {'、'.join(layers)}：{exc}\n"
                "刀具表可能已写入。请先在 Genesis 核对 Drill Size，再点击「刷新」，不要重复执行。"
            )
            logger.error("钻孔补整复核未通过 %s", message)
            self._lock_after_failure(message, "写入结果未确认，请核对后刷新")

        self.run_async(_apply_and_read_back, on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row.refresh_visuals()
        for row in self._preview_rows:
            row.apply_theme_style()
        self.feedback_banner.refresh()
        self._refresh_summary()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewDrillResizeService

        DrillResizeWindow(_PreviewDrillResizeService()).show_modal()
