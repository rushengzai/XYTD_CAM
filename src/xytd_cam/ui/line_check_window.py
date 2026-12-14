"""线宽线距检查前端窗体：勾选线路层 → 跑 DFM 信号层分析 → 报最小线距/最小线宽。"""

from __future__ import annotations

import os
import sys
import threading
from typing import Dict, Optional, Set, Tuple

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog, make_checkbox_badge, make_help_badge, style_checkbox_badge
from .contracts import (
    LineCheckContext,
    LineCheckLocateRequest,
    LineCheckLocateResult,
    LineCheckPlace,
    LineCheckRequest,
    LineCheckResult,
    LineCheckServiceProtocol,
)
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app, install_smooth_scroll

__all__ = [
    "LineCheckContext",
    "LineCheckRequest",
    "LineCheckResult",
    "LineCheckServiceProtocol",
    "LineCheckWindow",
    "_PreviewLineCheckService",
]

_RULE_TOOLTIP = (
    "按顶栏选定 STEP 显式绑定并只读执行信号层分析检查表 valor_analysis_signal（ERF：Outer (Mils)）：\n"
    "• 最小线距：默认按 0.254 mm 阈值取五类不同网络间距最小值；若非空层无检出则自动放大至 Genesis DFM 上限 0.508 mm（20 mil）复测；\n"
    "• 最小线宽：实时读取 Genesis 内存图元（免存盘），取全部线路层的最小 D 码；\n"
    "• 点击「查看」自动绑定结果所属 STEP、隔离该线路层并用原生高亮与自适应视野定位（关闭窗体时自动卸载清理，不改动任何图元）。"
)
_LAYER_TOOLTIP = "仅显示现场口径线路层：GTL、GBL、L2~L11；空层自动标记。"


class _LineLayerRow(QFrame):
    """线路层勾选行（制程指示条 + 统一复选框 + 层名 + 空层徽标 + 参与状态）。"""

    def __init__(self, name: str, checked: bool, on_click,
                 parent: Optional[QWidget] = None, *, empty: bool = False) -> None:
        super().__init__(parent)
        self.name = name
        self.empty = empty
        self._checked = checked
        self._hovered = False
        self._on_click = on_click
        self.setObjectName("lineLayerRow")
        self.setCursor(QCursor(Qt.PointingHandCursor))

        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 10, 6)
        row.setSpacing(SPACING.sm)

        self._indicator = QLabel(self)
        self._indicator.setFixedSize(3, 20)
        row.addWidget(self._indicator)

        self._check_box = make_checkbox_badge(self)
        row.addWidget(self._check_box)

        name_lbl = QLabel(name, self)
        name_lbl.setProperty("role", "mono")
        name_lbl.setStyleSheet("background: transparent; border: none;")
        row.addWidget(name_lbl, 1)

        self.empty_badge = QLabel("空层", self)
        self.empty_badge.setProperty("badge", "warn")
        self.empty_badge.setToolTip("该线路层当前无任何图元")
        self.empty_badge.setVisible(empty)
        row.addWidget(self.empty_badge)

        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "monoNeutral")
        row.addWidget(self.state_label)

        self._refresh()

    def set_checked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self._refresh()

    def is_checked(self) -> bool:
        return self._checked

    def _refresh(self) -> None:
        style_checkbox_badge(self._check_box, self._checked)
        self.state_label.setText("参与检查" if self._checked else "不参与")
        if self._checked:
            bg, bar = COLORS.bg_selected, COLORS.brand_primary
        elif self._hovered:
            bg, bar = COLORS.bg_hover, COLORS.border_brand
        else:
            bg, bar = "transparent", "transparent"
        self.setStyleSheet(
            f"QFrame#lineLayerRow {{ background-color: {bg}; border-radius: {RADII.badge}px; }}"
        )
        self._indicator.setStyleSheet(
            f"background-color: {bar}; border-radius: 2px; border: none;"
        )

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._refresh()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._refresh()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._on_click(self.name)
            event.accept()
            return
        super().mousePressEvent(event)


class _LineCheckDialog(BaseToolDialog):
    """线宽线距检查对话框：选层 → 检查 → 报最小值与数量。"""

    def __init__(
        self,
        service: LineCheckServiceProtocol,
        context: LineCheckContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("线宽线距检查", parent, version=module_version("line_check"))
        self._service = service
        self._context = context
        # 只读检查，默认全选（与「删除重孔」相反：那里不可撤销才要求显式勾选）
        self._selected: Set[str] = set(context.layers)
        self._rows: Dict[str, _LineLayerRow] = {}
        self._last_result: Optional[LineCheckResult] = None
        self._cached_results_target: Optional[Tuple[str, str]] = None
        self._alert_level: str = ""
        self._alert_text: str = ""
        self._spacing_tone: str = "normal"
        self._width_tone: str = "normal"

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        self.finalize_window(840, 540, min_w=720, min_h=460)
        self._refresh_summary()
        self._sync_context_alert()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "线宽线距检查",
            "DFM · mm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_layer_card(), 3)
        body.addWidget(self._build_result_card(), 4)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "开始检查",
                cancel_text="关闭",
                on_ok=self._on_run,
                on_cancel=self._on_cancel,
            )
        )

    def _build_layer_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("参与检查的线路层", card)
        title.setProperty("role", "sectionTitle")
        self.layer_help_badge = make_help_badge(_LAYER_TOOLTIP, card)
        self.count_label = QLabel("", card)
        self.count_label.setProperty("badge", "count")
        top.addWidget(title)
        top.addWidget(self.layer_help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.count_label, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        quick = QHBoxLayout()
        quick.setSpacing(6)
        for label, handler in (("全选", self._select_all), ("清空", self._clear_selection)):
            btn = QPushButton(label, card)
            btn.setProperty("variant", "pill")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(handler)
            quick.addWidget(btn)
        quick.addStretch(1)
        layout.addLayout(quick)

        self.layer_list = QListWidget(card)
        self.layer_list.setSelectionMode(QListWidget.NoSelection)
        self.layer_list.setFocusPolicy(Qt.NoFocus)
        self.layer_list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.layer_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        install_smooth_scroll(self.layer_list, step_px=38)
        layout.addWidget(self.layer_list, 1)

        self.empty_label = QLabel("当前料号没有 GTL / GBL / L2~L11 线路层", card)
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setWordWrap(True)
        self.empty_label.setVisible(False)
        layout.addWidget(self.empty_label, 1)

        self._rebuild_layer_list()
        return card

    def _build_result_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        top.setSpacing(6)
        result_title = QLabel("检查结果", card)
        result_title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.btn_copy = QPushButton("复制结果", card)
        self.btn_copy.setProperty("variant", "pill")
        self.btn_copy.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._on_copy)
        top.addWidget(result_title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_copy, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.alert_banner = QFrame(card)
        self.alert_banner.setObjectName("lineCheckAlert")
        alert_layout = QHBoxLayout(self.alert_banner)
        alert_layout.setContentsMargins(10, 8, 10, 8)
        alert_layout.setSpacing(SPACING.sm)
        self.alert_label = QLabel("", self.alert_banner)
        self.alert_label.setWordWrap(True)
        alert_layout.addWidget(self.alert_label, 1)
        self.alert_banner.setVisible(False)
        layout.addWidget(self.alert_banner)

        stats = QHBoxLayout()
        stats.setSpacing(SPACING.md)
        self.spacing_card, self.spacing_value, self.spacing_count = self._build_stat(
            stats, card, "最小线距（mm）", "等待检查…")
        self.width_card, self.width_value, self.width_count = self._build_stat(
            stats, card, "最小线宽（mm）", "等待检查…")
        layout.addLayout(stats)

        # 位置查看栏：不列坐标，点「查看」让 Genesis 在对应线路层把那一处显示出来
        place_box = QFrame(card)
        place_box.setProperty("card", True)
        place_layout = QVBoxLayout(place_box)
        place_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        place_layout.setSpacing(4)
        place_top = QHBoxLayout()
        place_title = QLabel("位置查看", place_box)
        place_title.setProperty("role", "sectionTitle")
        place_hint = QLabel("Genesis 图形定位", place_box)
        place_hint.setProperty("role", "muted")
        place_top.addWidget(place_title)
        place_top.addStretch(1)
        place_top.addWidget(place_hint)
        place_layout.addLayout(place_top)
        self.spacing_place, self.btn_view_spacing = self._build_place_row(
            place_layout, place_box, "最小线距", "spacing")
        self.width_place, self.btn_view_width = self._build_place_row(
            place_layout, place_box, "最小线宽", "width")
        layout.addWidget(place_box)

        self.detail_label = QLabel("尚未检查", card)
        self.detail_label.setWordWrap(True)
        self.detail_label.setProperty("role", "muted")
        self.detail_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.detail_label, 1)
        return card

    def _build_place_row(self, parent_layout: QVBoxLayout, card: QWidget,
                         label: str, kind: str) -> Tuple[QLabel, QPushButton]:
        """一行：左侧只显示「分类/D 码 · 层」，右侧「查看」按钮驱动 Genesis 定位。"""
        row = QHBoxLayout()
        row.setSpacing(SPACING.sm)
        text = QLabel(f"{label}：等待检查…", card)
        text.setWordWrap(True)
        text.setProperty("role", "muted")
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row.addWidget(text, 1)
        button = QPushButton("查看", card)
        button.setProperty("variant", "pill")
        button.setCursor(QCursor(Qt.PointingHandCursor))
        button.setEnabled(False)
        button.clicked.connect(lambda: self._on_locate(kind))
        row.addWidget(button)
        parent_layout.addLayout(row)
        return text, button

    @staticmethod
    def _build_stat(parent_layout: QHBoxLayout, card: QWidget, title: str,
                    placeholder: str) -> Tuple[QFrame, QLabel, QLabel]:
        box = QFrame(card)
        box.setObjectName("lineCheckStatCard")
        box.setProperty("card", True)
        column = QVBoxLayout(box)
        column.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        column.setSpacing(2)

        title_lbl = QLabel(title, box)
        title_lbl.setProperty("role", "muted")
        column.addWidget(title_lbl)

        value_lbl = QLabel("—", box)
        value_lbl.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: 30px; font-weight: 700;"
            f"color: {COLORS.brand_primary}; background: transparent; border: none;"
        )
        column.addWidget(value_lbl)

        count_lbl = QLabel(placeholder, box)
        count_lbl.setWordWrap(True)
        count_lbl.setStyleSheet(
            f"color: {COLORS.text_muted}; background: transparent; border: none;"
        )
        column.addWidget(count_lbl)
        parent_layout.addWidget(box, 1)
        return box, value_lbl, count_lbl

    def _rebuild_layer_list(self) -> None:
        layers = self._context.layers
        empty_set = {name.lower() for name in self._context.empty_layers}
        # 刷新/换 Step 后只保留仍存在的层的勾选状态
        self._selected = {name for name in self._selected if name in layers}
        self.layer_list.clear()
        self._rows.clear()
        for name in layers:
            row = _LineLayerRow(
                name, name in self._selected, self._on_toggle_layer, self.layer_list,
                empty=name.lower() in empty_set,
            )
            item = QListWidgetItem(self.layer_list)
            item.setSizeHint(QSize(0, row.sizeHint().height()))
            self.layer_list.addItem(item)
            self.layer_list.setItemWidget(item, row)
            self._rows[name] = row
        self.empty_label.setVisible(not layers)
        self.layer_list.setVisible(bool(layers))

    # ---------- 勾选 ----------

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
        if self._last_result is None:
            self._sync_context_alert()

    def _select_all(self) -> None:
        if self._busy:
            return
        self._selected = set(self._context.layers)
        for row in self._rows.values():
            row.set_checked(True)
        self._refresh_summary()
        if self._last_result is None:
            self._sync_context_alert()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._selected.clear()
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()
        if self._last_result is None:
            self._sync_context_alert()

    def _selected_layers(self) -> Tuple[str, ...]:
        return tuple(name for name in self._context.layers if name in self._selected)

    # ---------- 状态 ----------

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _refresh_summary(self) -> None:
        total = len(self._context.layers)
        picked = len(self._selected_layers())
        self.count_label.setText(f"已选 {picked} / {total} 层")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not self._busy) and self._context.ready and picked > 0)
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif not self._busy:
            if picked:
                self.status_label.setText(f"待检查 {picked} 个线路层")
            else:
                self.status_label.setText(f"请至少勾选一个线路层（共 {total} 层）")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for widget in (self.step_combo, self.btn_cancel, self.btn_refresh):
            if widget is not None:
                widget.setEnabled(not busy)
        if self.btn_ok is not None:
            picked = len(self._selected_layers())
            self.btn_ok.setEnabled((not busy) and self._context.ready and picked > 0)
            self.btn_ok.setText("检查中…" if busy else "开始检查")
        self.btn_copy.setEnabled((not busy) and self._last_result is not None)
        result = self._last_result
        self.btn_view_spacing.setEnabled(
            (not busy) and result is not None and result.spacing_place.ready)
        self.btn_view_width.setEnabled(
            (not busy) and result is not None and result.width_place.ready)
        self.status_label.setText(text or ("检查中…" if busy else ""))
        QApplication.processEvents()

    # ---------- 交互 ----------

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self._reload_context(self._current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        prev_job = self._context.job
        prev_step = self._current_step()
        self._set_busy(True, "正在读取线路层…")

        def _on_ok(context: LineCheckContext) -> None:
            self._set_busy(False, "")
            self._context = context
            self.update_header_job(context.job)
            step_map = {name.strip().lower(): name.strip() for name in context.steps if name.strip()}
            if (
                step is None
                and prev_job
                and context.job.strip().lower() == prev_job.strip().lower()
                and prev_step.lower() in step_map
            ):
                chosen_step = step_map[prev_step.lower()]
            else:
                chosen_step = context.step
            self.sync_step_combo(self.step_combo, context.steps, chosen_step)
            self._last_result = None
            self._rebuild_layer_list()
            self._refresh_summary()
            self._sync_context_alert()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"刷新失败：{exc}")

        self.run_async(lambda: self._service.load_context(step or None), on_success=_on_ok, on_error=_on_err)

    def _on_run(self) -> None:
        if self._busy or not self._context.ready:
            return
        layers = self._selected_layers()
        if not layers:
            QMessageBox.warning(self, "未选择线路层", "请至少勾选一个要检查的线路层。")
            return
        step = self._current_step()
        request = LineCheckRequest(job=self._context.job, step=step, layers=layers)
        self._set_busy(True, f"正在检查 {len(layers)} 个线路层…")

        def _on_ok(result: LineCheckResult) -> None:
            self._set_busy(False, "")
            self._last_result = result
            if not result.ok:
                self._cached_results_target = None
                self.status_label.setText((result.message or "检查失败").splitlines()[0])
                self.show_error("线宽线距检查失败", result.message or "线宽线距检查失败。")
                return
            self._cached_results_target = (
                (self._context.job, result.step or step) if result.min_spacing else None
            )
            self._render_result(result)
            self.status_label.setText((result.message or "检查完成").splitlines()[0])
            self.btn_copy.setEnabled(True)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "检查失败")
            self.show_error("线宽线距检查失败", str(exc))

        self.run_async(lambda: self._service.run(request), on_success=_on_ok, on_error=_on_err)

    def _set_alert(self, level: str, text: str) -> None:
        self._alert_level = level if text else ""
        self._alert_text = text.strip()
        self.alert_label.setText(f"⚠ {self._alert_text}" if self._alert_text else "")
        self.alert_banner.setVisible(bool(self._alert_text))
        self._apply_alert_style()

    def _sync_context_alert(self) -> None:
        selected = self._selected_layers()
        empty_set = {name.lower() for name in self._context.empty_layers}
        selected_empty = tuple(name for name in selected if name.lower() in empty_set)
        if selected and len(selected_empty) == len(selected):
            self._set_alert("danger", f"所选线路层均为空层（{'、'.join(selected_empty)}），无图元可检查")
        elif selected_empty:
            self._set_alert("warn", f"包含空层（{'、'.join(selected_empty)}），检查结果将基于非空线路层")
        else:
            self._set_alert("", "")

    def _render_result(self, result: LineCheckResult) -> None:
        all_empty = bool(result.layers) and len(result.empty_layers) == len(result.layers)
        non_empty_count = max(0, len(result.layers) - len(result.empty_layers))
        all_no_trace = (not all_empty) and non_empty_count > 0 and len(result.no_trace_layers) == non_empty_count

        if result.min_spacing:
            self.spacing_value.setText(result.min_spacing)
            self.spacing_count.setText(
                f"该分类共 {result.min_spacing_count} 处"
                if result.min_spacing_count else "已取到最小值"
            )
            self._spacing_tone = "normal"
        elif all_empty:
            self.spacing_value.setText("空层")
            self.spacing_count.setText("所选线路层无图元")
            self._spacing_tone = "danger"
        elif result.spacing_threshold_mm and result.warning_level == "warn":
            self.spacing_value.setText(f"> {result.spacing_threshold_mm}")
            self.spacing_count.setText("阈值内无不同网络间距")
            self._spacing_tone = "warn"
        else:
            self.spacing_value.setText("—")
            self.spacing_count.setText("未取到线距结果")
            self._spacing_tone = "danger"

        if result.min_width:
            self.width_value.setText(result.min_width)
            self.width_count.setText(f"出现 {result.min_width_count} 处")
            self._width_tone = "normal"
        elif all_empty:
            self.width_value.setText("空层")
            self.width_count.setText("所选线路层无图元")
            self._width_tone = "danger"
        elif all_no_trace:
            self.width_value.setText("无走线")
            self.width_count.setText("仅含焊盘或铜皮")
            self._width_tone = "warn"
        else:
            self.width_value.setText("—")
            self.width_count.setText("未取到线宽结果")
            self._width_tone = "danger"

        self._set_alert(result.warning_level, result.warning_banner)
        self._apply_theme_styles()

        self.spacing_place.setText(
            f"最小线距：{result.spacing_place.category or '—'} · "
            f"{result.spacing_place.layer or '—'}"
            + ("" if result.spacing_place.ready else "（位置未取到）"))
        self.width_place.setText(
            f"最小线宽：{result.width_place.category or '—'} · "
            f"{result.width_place.layer or '—'}"
            + ("" if result.width_place.ready else "（位置未取到）"))
        self.btn_view_spacing.setEnabled(result.spacing_place.ready)
        self.btn_view_width.setEnabled(result.width_place.ready)
        detail = [f"{result.step}：{'、'.join(result.layers)}"]
        if result.report_path:
            detail.append(f"报告：{result.report_path}")
        if result.raw_text:
            detail.append("报告摘要：\n" + result.raw_text)
        for note in result.notes:
            detail.append(note)
        self.detail_label.setText("\n".join(detail) or "检查完成，未取到报告内容。")

    def _on_copy(self) -> None:
        if self._last_result is None:
            return
        result = self._last_result
        text = (
            f"{self._context.job.upper()} {result.step} 线宽线距检查："
            f"最小线距 {result.min_spacing or '—'} mm，"
            f"最小线宽 {result.min_width or '—'} mm（{result.min_width_count} 处）"
        )
        if result.spacing_place.ready or result.width_place.ready:
            text += "\n位置可在「位置查看栏」点「查看」，在 Genesis 对应线路层显示"
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.status_label.setText("结果已复制到剪贴板")

    def _on_locate(self, kind: str) -> None:
        """点「查看」：让 Genesis 图形窗口切到该线路层并缩放到那一处，直接看到具体位置。"""
        if self._busy or self._last_result is None:
            return
        result = self._last_result
        place = result.spacing_place if kind == "spacing" else result.width_place
        label = "最小线距" if kind == "spacing" else "最小线宽"
        if not place.ready:
            self.status_label.setText(f"没有可用的{label}位置，请重新跑一次检查。")
            return
        job = (place.job or self._context.job).strip()
        step = (place.step or result.step or self._current_step()).strip()
        request = LineCheckLocateRequest(kind, place, index=place.index or 1, job=job, step=step)
        self._set_busy(True, f"正在 Genesis 线路层显示{label}位置…")

        def _on_ok(located: LineCheckLocateResult) -> None:
            self._set_busy(False, "")
            if not located.ok:
                self.show_error("位置查看失败", located.message or "Genesis 定位失败。")
                return
            if job and step:
                self._cached_results_target = (job, step)
            self.status_label.setText(located.message or f"已显示{label}位置")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "定位失败")
            self.show_error("位置查看失败", str(exc))

        self.run_async(lambda: self._service.locate(request), on_success=_on_ok, on_error=_on_err)

    def _apply_alert_style(self) -> None:
        if self._alert_level == "danger":
            bg, fg, border = COLORS.status_danger_bg, COLORS.status_danger_fg, COLORS.status_danger_border
        else:
            bg, fg, border = COLORS.status_warn_bg, COLORS.status_warn_fg, COLORS.status_warn_border
        self.alert_banner.setStyleSheet(
            f"QFrame#lineCheckAlert {{ background-color: {bg}; border: 1px solid {border};"
            f" border-left: 4px solid {fg}; border-radius: {RADII.control}px; }}"
        )
        self.alert_label.setStyleSheet(
            f"color: {fg}; font-size: {FONTS.small_size}px; font-weight: 600;"
            "background: transparent; border: none;"
        )

    def _style_stat_card(self, card: QFrame, value_lbl: QLabel, count_lbl: QLabel, tone: str) -> None:
        if tone == "danger":
            bg, border, val_fg, cnt_fg = (
                COLORS.status_danger_bg, COLORS.status_danger_border,
                COLORS.status_danger_fg, COLORS.status_danger_fg,
            )
            font_px = 24 if len(value_lbl.text()) > 4 else 28
        elif tone == "warn":
            bg, border, val_fg, cnt_fg = (
                COLORS.status_warn_bg, COLORS.status_warn_border,
                COLORS.status_warn_fg, COLORS.status_warn_fg,
            )
            font_px = 22 if len(value_lbl.text()) > 4 else 26
        else:
            bg, border, val_fg, cnt_fg = (
                COLORS.bg_surface, COLORS.border, COLORS.brand_primary, COLORS.text_muted,
            )
            font_px = 30
        card.setStyleSheet(
            f"QFrame#lineCheckStatCard {{ background-color: {bg}; border: 1px solid {border};"
            f" border-radius: {RADII.card}px; }}"
        )
        value_lbl.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: {font_px}px; font-weight: 700;"
            f"color: {val_fg}; background: transparent; border: none;"
        )
        count_lbl.setStyleSheet(
            f"color: {cnt_fg}; background: transparent; border: none;"
        )

    def _apply_theme_styles(self) -> None:
        self._apply_alert_style()
        self._style_stat_card(self.spacing_card, self.spacing_value, self.spacing_count, self._spacing_tone)
        self._style_stat_card(self.width_card, self.width_value, self.width_count, self._width_tone)

    def _release_cached_results(self) -> None:
        target = self._cached_results_target
        self._cached_results_target = None
        if target is None:
            return
        close_fn = getattr(self._service, "close_results", None)
        if not callable(close_fn):
            return
        job, step = target

        def _worker() -> None:
            try:
                close_fn(job, step)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True, name="xytd-line-check-cleanup").start()

    def closeEvent(self, event) -> None:
        self._release_cached_results()
        super().closeEvent(event)

    def on_theme_changed(self, _theme: str) -> None:
        self._apply_theme_styles()
        for row in self._rows.values():
            row._refresh()
        self._refresh_summary()


class LineCheckWindow:
    """线宽线距检查窗体封装。"""

    def __init__(
        self,
        service: LineCheckServiceProtocol,
        context: Optional[LineCheckContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _LineCheckDialog(self._service, self._context, parent=parent)

    def open_modeless(self) -> _LineCheckDialog:
        self.dialog.open_modeless()
        return self.dialog

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewLineCheckService:
    """无 Genesis 环境下的线宽线距检查预览服务。"""

    def load_context(self, step: Optional[str] = None) -> LineCheckContext:
        return LineCheckContext(
            "2P43217A0", (step or "edit").strip() or "edit",
            ("orig", "edit", "set", "pnl"),
            ("GTL", "GBL", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11"),
        )

    def run(self, request: LineCheckRequest) -> LineCheckResult:
        return LineCheckResult(
            ok=True, step=request.step, layers=tuple(request.layers),
            min_spacing="0.045", min_spacing_count=99,
            min_width="0.070", min_width_count=81,
            message=f"{request.step}：已检查 {'、'.join(request.layers)}\n"
                    "最小线距 0.045 mm，出现 99 处\n"
                    "最小线宽 0.070 mm（D 码 r2.754，gtl），出现 81 处\n"
                    "最小线距取自结果窗口分类「Circuit to circuit」\n"
                    "最小线宽取自全部线路层（gtl、gbl）的 D 码最小值：r2.754（gtl）\n"
                    "位置查看栏已就绪：点「查看」即可在 Genesis 对应线路层显示该处\n"
                    "各分类最小间距（mm）：Pad to pad 0.085、Pad to circuit 0.062、"
                    "Circuit to circuit 0.045、Line to Line 0.045、Circuit to Line 0.130",
            spacing_place=LineCheckPlace(
                "Circuit to circuit", "gtl", "7.5498", "16.3389",
                job="2P43217A0", step=request.step, size_mm="0.045", span_mm="0.045",
            ),
            width_place=LineCheckPlace(
                "r2.754", "gtl", "6.3129", "16.8303",
                job="2P43217A0", step=request.step, size_mm="0.070", span_mm="1.8000",
            ),
        )

    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult:
        if not request.place.ready:
            return LineCheckLocateResult(False, "没有可用的位置，请重新跑一次检查。")
        step = request.step or request.place.step or "edit"
        return LineCheckLocateResult(
            True, f"预览模式：已在 {step} / {request.place.layer} 高亮定位，请到 Genesis 图形窗口查看")

    def close_results(self, job: str = "", step: str = "") -> None:
        return None


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        LineCheckWindow(_PreviewLineCheckService()).show()
