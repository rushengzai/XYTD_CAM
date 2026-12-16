"""线宽线距检查前端窗体：勾选线路层 → 跑 DFM 信号层分析 → 报最小线距/最小线宽。"""

from __future__ import annotations

import os
import sys
import threading
from typing import Any, Dict, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import (
    BaseToolDialog,
    CopyButton,
    LayerSelectCard,
    LayerSelectRow,
    StatusBanner,
    make_help_badge,
)
from .contracts import (
    LineCheckContext,
    LineCheckLocateRequest,
    LineCheckLocateResult,
    LineCheckRequest,
    LineCheckResult,
)
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app

__all__ = [
    "LineCheckContext",
    "LineCheckRequest",
    "LineCheckResult",
    "LineCheckWindow",
]

_RULE_TOOLTIP = (
    "按顶栏选定 STEP 显式绑定并只读执行信号层分析检查表 valor_analysis_signal（ERF：Outer (Mils)）：\n"
    "• 最小线距：默认按 0.254 mm 阈值取五类不同网络间距最小值；若非空层无检出则自动放大至 Genesis DFM 上限 0.508 mm（20 mil）复测；\n"
    "• 最小线宽：实时读取 Genesis 内存图元（免存盘），取所选线路层的最小 D 码；\n"
    "• 点击指标卡底部定位按钮自动绑定结果所属 STEP、隔离该线路层并用原生高亮与自适应视野定位（关闭窗体时自动卸载清理，不改动任何图元）。"
)
_LAYER_TOOLTIP = "按矩阵识别板内信号层与混合层，线宽和线距均只统计勾选层。"


class _LineLayerRow(LayerSelectRow):
    """线路层勾选行（制程指示条 + 统一复选框 + 层名 + 空层徽标 + 参与状态）。"""

    def __init__(self, name: str, checked: bool, on_click,
                 parent: Optional[QWidget] = None, *, empty: bool = False) -> None:
        super().__init__(parent, name, checked, on_click, "lineLayerRow")
        self.empty = empty
        row = self.layout()

        self.empty_badge = QLabel("空层", self)
        self.empty_badge.setProperty("badge", "warn")
        self.empty_badge.setToolTip("该线路层当前无任何图元")
        self.empty_badge.setVisible(empty)
        row.addWidget(self.empty_badge)

        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "monoNeutral")
        row.addWidget(self.state_label)

        self._refresh()

    def _refresh(self) -> None:
        self.state_label.setText("参与检查" if self._checked else "不参与")
        super()._refresh()


class LineCheckWindow(BaseToolDialog):
    """线宽线距检查对话框：选层 → 检查 → 报最小值与数量。"""

    def __init__(
        self,
        service: Any,
        context: Optional[LineCheckContext] = None,
        parent: Optional[QWidget] = None,
        *, origin: bool = False,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        self._tool_title = "分析原稿线宽线距" if origin else "线宽线距检查"
        super().__init__(self._tool_title, parent, version=module_version("analyze_width_spacing" if origin else "line_check"))
        self._service = service
        self._context = resolved_context
        # 只读检查，默认全选（与「删除重孔」相反：那里不可撤销才要求显式勾选）
        self._selected: Set[str] = set(resolved_context.layers)
        self._rows: Dict[str, _LineLayerRow] = {}
        self._last_result: Optional[LineCheckResult] = None
        self._cached_results_target: Optional[Tuple[str, str]] = None
        self._alert_level: str = ""
        self._alert_text: str = ""
        self._spacing_tone: str = "normal"
        self._width_tone: str = "normal"
        self._detail_expanded: bool = False

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        self.finalize_window(860, 540, min_w=780, min_h=460)
        self._apply_theme_styles()
        self._refresh_summary()
        self._sync_context_alert()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            self._tool_title,
            "DFM · mm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        if not self._context.step and self.step_combo is not None:
            self.step_combo.blockSignals(True)
            self.step_combo.setCurrentIndex(-1)
            self.step_combo.blockSignals(False)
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
        card = self._layer_card = LayerSelectCard(
            self,
            "参与检查的线路层",
            (("全选", self._select_all), ("清空", self._clear_selection)),
            empty="当前料号没有可检查的线路层",
            help_text=_LAYER_TOOLTIP,
        )
        self.layer_help_badge = card.help_badge
        self.count_label = card.count
        self.layer_list = card.layers
        self.empty_label = card.empty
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
        self.btn_copy = CopyButton("复制结果", card)
        self.btn_copy.setProperty("variant", "pill")
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._on_copy)
        top.addWidget(result_title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_copy, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.alert_banner = StatusBanner(card)
        self.alert_label = self.alert_banner.label
        layout.addWidget(self.alert_banner)

        stats = QHBoxLayout()
        stats.setSpacing(SPACING.sm)
        (
            self.spacing_card,
            self._spacing_title,
            self._spacing_layer_badge,
            self.spacing_value,
            self.spacing_count,
            self._spacing_divider,
            self.spacing_place,
            self.btn_view_spacing,
        ) = self._build_stat_card(
            stats, card, "最小线距（mm）", "最小线距", "spacing", "Genesis 定位线距",
        )
        (
            self.width_card,
            self._width_title,
            self._width_layer_badge,
            self.width_value,
            self.width_count,
            self._width_divider,
            self.width_place,
            self.btn_view_width,
        ) = self._build_stat_card(
            stats, card, "最小线宽（mm）", "最小线宽", "width", "Genesis 定位线宽",
        )
        layout.addLayout(stats)

        # 可折叠原始报告摘要：默认收起，避免原始长文本挤压核心仪表卡
        self._btn_toggle_detail = QPushButton("展开原始报告摘要 ▾", card)
        self._btn_toggle_detail.setProperty("variant", "groupHeader")
        self._btn_toggle_detail.setCursor(QCursor(Qt.PointingHandCursor))
        self._btn_toggle_detail.clicked.connect(self._toggle_detail)
        layout.addWidget(self._btn_toggle_detail)

        self._detail_box = QFrame(card)
        self._detail_box.setProperty("ruleBox", True)
        detail_layout = QVBoxLayout(self._detail_box)
        detail_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        detail_layout.setSpacing(0)

        self._detail_scroll = QScrollArea(self._detail_box)
        self._detail_scroll.setFrameShape(QFrame.NoFrame)
        self._detail_scroll.setWidgetResizable(True)
        self._detail_scroll.setMaximumHeight(136)
        self._detail_scroll.setMinimumHeight(72)
        self._detail_scroll.viewport().setStyleSheet("background: transparent;")

        self.detail_label = QLabel("尚未检查", self._detail_scroll)
        self.detail_label.setWordWrap(True)
        self.detail_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.detail_label.setProperty("role", "muted")
        self.detail_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._detail_scroll.setWidget(self.detail_label)
        detail_layout.addWidget(self._detail_scroll)

        self._detail_box.setVisible(False)
        layout.addWidget(self._detail_box)
        layout.addStretch(1)
        return card

    def _build_stat_card(
        self,
        parent_layout: QHBoxLayout,
        card: QWidget,
        title: str,
        place_prefix: str,
        kind: str,
        locate_text: str,
    ) -> Tuple[QFrame, QLabel, QLabel, QLabel, QLabel, QFrame, QLabel, QPushButton]:
        """构建「指标 + 来源 + 定位」三位一体同心内圆角仪表卡（10px 内圆角，零卡片套卡片）。"""
        box = QFrame(card)
        box.setObjectName("lineCheckStatCard")
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        column = QVBoxLayout(box)
        column.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        column.setSpacing(SPACING.sm)

        # 1) 顶部行：指标标题 + 命中图层徽章
        header_row = QHBoxLayout()
        header_row.setSpacing(SPACING.xs)
        title_lbl = QLabel(title, box)
        title_lbl.setProperty("role", "secondary")
        layer_badge = QLabel("—", box)
        layer_badge.setProperty("badge", "monoNeutral")
        layer_badge.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        layer_badge.setMaximumWidth(140)
        layer_badge.setToolTip("暂未命中线路层")
        header_row.addWidget(title_lbl)
        header_row.addStretch(1)
        header_row.addWidget(layer_badge, 0, Qt.AlignVCenter)
        column.addLayout(header_row)

        # 2) 主数字行：大号 Consolas 数值 + 次数说明
        kpi_box = QVBoxLayout()
        kpi_box.setContentsMargins(0, 0, 0, 0)
        kpi_box.setSpacing(2)
        value_lbl = QLabel("—", box)
        count_lbl = QLabel("等待检查…", box)
        count_lbl.setWordWrap(True)
        kpi_box.addWidget(value_lbl)
        kpi_box.addWidget(count_lbl)
        column.addLayout(kpi_box)

        # 3) 来源行：内嵌分类 / D 码与命中图层（不列坐标）
        divider = QFrame(box)
        divider.setFixedHeight(1)
        column.addWidget(divider)

        place_lbl = QLabel(f"{place_prefix}：等待检查…", box)
        place_lbl.setWordWrap(True)
        place_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        place_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        column.addWidget(place_lbl)

        column.addStretch(1)

        # 4) 行动行：底部通栏 Genesis 定位按钮
        locate_btn = QPushButton(locate_text, box)
        locate_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        locate_btn.setCursor(QCursor(Qt.PointingHandCursor))
        locate_btn.setEnabled(False)
        locate_btn.clicked.connect(lambda: self._on_locate(kind))
        column.addWidget(locate_btn)

        parent_layout.addWidget(box, 1)
        return box, title_lbl, layer_badge, value_lbl, count_lbl, divider, place_lbl, locate_btn

    def _toggle_detail(self) -> None:
        self._detail_expanded = not self._detail_expanded
        self._detail_box.setVisible(self._detail_expanded)
        self._btn_toggle_detail.setText(
            "收起原始报告摘要 ▴" if self._detail_expanded else "展开原始报告摘要 ▾"
        )

    @staticmethod
    def _set_layer_badge(badge: QLabel, layer: str) -> None:
        text = (layer or "").strip()
        badge.setText(badge.fontMetrics().elidedText(text, Qt.ElideMiddle, 112) or "—")
        badge.setProperty("badge", "brand" if text else "monoNeutral")
        badge.setToolTip(f"命中线路层：{text}" if text else "暂未命中线路层")
        badge.style().unpolish(badge)
        badge.style().polish(badge)

    def _rebuild_layer_list(self) -> None:
        layers = self._context.layers
        empty_set = {name.lower() for name in self._context.empty_layers}
        # 刷新/换 Step 后只保留仍存在的层的勾选状态
        self._selected = {name for name in self._selected if name in layers}
        self._rows = self._layer_card.populate(
            layers,
            lambda name: _LineLayerRow(
                name, name in self._selected, self._on_toggle_layer, self.layer_list,
                empty=name.lower() in empty_set,
            ),
        )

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

    def _invalidate_results(self):
        self._last_result = None
        self.btn_copy.setEnabled(False)
        self.detail_label.setText("尚未检查")
        self._spacing_tone = self._width_tone = "normal"
        for kind in ("spacing", "width"):
            getattr(self, kind + "_value").setText("—")
            getattr(self, kind + "_count").setText("等待检查…")
            self._set_layer_badge(getattr(self, "_" + kind + "_layer_badge"), "")
            place = getattr(self, kind + "_place")
            place.setText("等待检查…")
            place.setToolTip("")
            getattr(self, "btn_view_" + kind).setEnabled(False)
        self._apply_theme_styles()

    def _refresh_summary(self) -> None:
        if self._last_result is not None and self._last_result.layers != self._selected_layers():
            self._invalidate_results()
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
        self.set_busy_controls(busy, self._layer_card, self.step_combo, self.btn_cancel, self.btn_refresh)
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
        previous_job = self._context.job

        def _on_loaded(_context: LineCheckContext) -> None:
            if _context.job != previous_job:
                self._selected = set(_context.layers)
            if not _context.step and self.step_combo is not None:
                self.step_combo.blockSignals(True)
                self.step_combo.setCurrentIndex(-1)
                self.step_combo.blockSignals(False)
            self._invalidate_results()
            self._rebuild_layer_list()
            self._refresh_summary()
            self._sync_context_alert()

        self.reload_step_context(step, "正在读取线路层…", _on_loaded)

    def _on_run(self) -> None:
        if self._busy or not self._context.ready:
            return
        layers = self._selected_layers()
        if not layers:
            QMessageBox.warning(self, "未选择线路层", "请至少勾选一个要检查的线路层。")
            return
        step = self._current_step()
        request = LineCheckRequest(job=self._context.job, step=step, layers=layers, check_job=True)
        self._invalidate_results()
        self._set_busy(True, f"正在检查 {len(layers)} 个线路层…")

        def _on_ok(result: LineCheckResult) -> None:
            self._set_busy(False, "")
            self._last_result = result if result.ok else None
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
        self.alert_banner.set_banner(
            "danger" if self._alert_level == "danger" else "warn",
            f"⚠ {self._alert_text}" if self._alert_text else "",
        )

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
        self._set_layer_badge(self._spacing_layer_badge, result.spacing_place.layer)
        self._set_layer_badge(self._width_layer_badge, result.width_place.layer)

        spacing_place_text = (
            f"最小线距：{result.spacing_place.category or '—'} · "
            f"{result.spacing_place.layer or '—'}"
            + ("" if result.spacing_place.ready else "（位置未取到）")
        )
        width_place_text = (
            f"最小线宽：{result.width_place.category or '—'} · "
            f"{result.width_place.layer or '—'}"
            + ("" if result.width_place.ready else "（位置未取到）")
        )
        self.spacing_place.setText(spacing_place_text)
        self.spacing_place.setToolTip(spacing_place_text)
        self.width_place.setText(width_place_text)
        self.width_place.setToolTip(width_place_text)
        self.btn_view_spacing.setEnabled(result.spacing_place.ready)
        self.btn_view_width.setEnabled(result.width_place.ready)
        self._apply_theme_styles()
        detail = [f"{result.step}：{'、'.join(result.layers)}"]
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
            text += "\n位置可在对应指标卡点「Genesis 定位」，在 Genesis 对应线路层显示"
        self.btn_copy.copy(text)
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
        self.alert_banner.refresh()

    def _style_stat_card(
        self,
        card: QFrame,
        title_lbl: QLabel,
        value_lbl: QLabel,
        count_lbl: QLabel,
        divider: QFrame,
        place_lbl: QLabel,
        locate_btn: QPushButton,
        tone: str,
    ) -> None:
        if tone == "danger":
            bg, border = COLORS.status_danger_bg, COLORS.status_danger_border
            val_fg = title_fg = cnt_fg = place_fg = COLORS.status_danger_fg
            div_color = COLORS.status_danger_border
            font_px = 24 if len(value_lbl.text()) > 4 else 28
        elif tone == "warn":
            bg, border = COLORS.status_warn_bg, COLORS.status_warn_border
            val_fg = title_fg = cnt_fg = place_fg = COLORS.status_warn_fg
            div_color = COLORS.status_warn_border
            font_px = 22 if len(value_lbl.text()) > 4 else 26
        else:
            bg, border = COLORS.bg_canvas, COLORS.border
            val_fg = COLORS.brand_fg
            title_fg = COLORS.text_secondary
            cnt_fg = COLORS.text_muted
            place_fg = COLORS.text_secondary
            div_color = COLORS.border
            font_px = 30
        card.setStyleSheet(
            f"QFrame#lineCheckStatCard {{ background-color: {bg}; border: 1px solid {border};"
            f" border-radius: {RADII.control}px; }}"
        )
        title_lbl.setStyleSheet(
            f"color: {title_fg}; font-size: {FONTS.small_size}px; font-weight: 600;"
            f" background: transparent; border: none;"
        )
        value_lbl.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: {font_px}px; font-weight: 700;"
            f" color: {val_fg}; background: transparent; border: none;"
        )
        count_lbl.setStyleSheet(
            f"color: {cnt_fg}; font-size: {FONTS.small_size}px; background: transparent; border: none;"
        )
        divider.setStyleSheet(f"background-color: {div_color}; border: none;")
        place_lbl.setStyleSheet(
            f"color: {place_fg}; font-size: {FONTS.small_size}px; background: transparent; border: none;"
        )
        locate_btn.setStyleSheet(
            f"QPushButton {{"
            f" background-color: {COLORS.bg_selected};"
            f" border: 1px solid {COLORS.border_brand};"
            f" border-radius: {RADII.badge}px;"
            f" padding: 6px 8px;"
            f" color: {COLORS.brand_fg};"
            f" font-size: {FONTS.small_size}px;"
            f" font-weight: 600;"
            f" outline: none;"
            f"}}"
            f"QPushButton:hover {{"
            f" background-color: {COLORS.status_success_bg};"
            f" border-color: {COLORS.brand_primary};"
            f" color: {COLORS.brand_fg};"
            f"}}"
            f"QPushButton:pressed {{"
            f" background-color: {COLORS.bg_selected};"
            f" padding-top: 7px; padding-bottom: 5px;"
            f"}}"
            f"QPushButton:disabled {{"
            f" background-color: {COLORS.bg_subtle};"
            f" border-color: {COLORS.border};"
            f" color: {COLORS.text_muted};"
            f" font-weight: 500;"
            f"}}"
        )

    def _apply_theme_styles(self) -> None:
        self._apply_alert_style()
        self._style_stat_card(
            self.spacing_card,
            self._spacing_title,
            self.spacing_value,
            self.spacing_count,
            self._spacing_divider,
            self.spacing_place,
            self.btn_view_spacing,
            self._spacing_tone,
        )
        self._style_stat_card(
            self.width_card,
            self._width_title,
            self.width_value,
            self.width_count,
            self._width_divider,
            self.width_place,
            self.btn_view_width,
            self._width_tone,
        )
        self._detail_scroll.viewport().setStyleSheet("background: transparent;")
        self.detail_label.setStyleSheet(
            f"color: {COLORS.text_secondary}; font-size: {FONTS.small_size}px;"
            f" background: transparent; border: none;"
        )
        for badge in (self._spacing_layer_badge, self._width_layer_badge):
            badge.style().unpolish(badge)
            badge.style().polish(badge)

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


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewLineCheckService

        LineCheckWindow(_PreviewLineCheckService()).show_modal()
