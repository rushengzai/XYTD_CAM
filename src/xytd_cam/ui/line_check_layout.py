"""Line check layout."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)
from .base_dialog import CopyButton, LayerSelectCard, LayerSelectRow, make_help_badge, StatusBanner
from .contracts import LineCheckResult
from .tokens import MOTION, SPACING
from .window_utils import CollapsibleReveal


_RULE_TOOLTIP = (
    "结合 Genesis 信号层分析 valor_analysis_signal 与铜面几何检查。\n"
    "主线距取异网络正常间距最小值，顶部横幅仅报异网低于 0.040 mm 等异常；同网细缝不再在横幅报错，仍可在下方明细下拉框查看定位。\n"
    "线宽按有效走线的实际铜宽统计，不设下限。网格铜和铜面颈缩不计入主线宽。\n"
    "最小孔环尺寸取 PTH (Comp) Annular ring 分类最小值（mm）；异网络间距表附带 PTH to Copper 异网孔到铜最小值（mm），均仅作展示与定位、不触发红灯报错。\n"
    "定位时几何线宽/线距自动在临时辅助层绘制虚拟双端标尺，可点「清除标尺」或关窗自动删除；纯 DFM 项沿用 Genesis 原生箭标。"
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


class _LineCheckLayout:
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
        body.addWidget(self._build_result_card(), 5)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "开始扫描",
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
        self.btn_clear_ruler = QPushButton("清除标尺", card)
        self.btn_clear_ruler.setProperty("variant", "pill")
        self.btn_clear_ruler.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_clear_ruler.setToolTip("删除定位时在 Genesis 中创建的临时虚拟标尺层")
        self.btn_clear_ruler.setEnabled(False)
        self.btn_clear_ruler.hide()
        self.btn_clear_ruler.clicked.connect(self._on_clear_ruler)
        self.btn_copy = CopyButton("复制结果", card)
        self.btn_copy.setProperty("variant", "pill")
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._on_copy)
        top.addWidget(result_title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_clear_ruler, 0, Qt.AlignVCenter)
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
            stats, card, "正常最小线距（mm）", "最小线距", "spacing", "Genesis 定位线距",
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
        (
            self.annular_card,
            self._annular_title,
            self._annular_layer_badge,
            self.annular_value,
            self.annular_count,
            self._annular_divider,
            self.annular_place,
            self.btn_view_annular,
        ) = self._build_stat_card(
            stats, card, "最小孔环尺寸（mm）", "最小孔环", "annular", "Genesis 定位孔环",
        )
        layout.addLayout(stats)

        scroll = QScrollArea(card)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        scroll.setWidget(body)
        # setWidget 会开启背景填充。只让内容容器透出卡片底色，避免透明样式传到下拉弹窗。
        body.setAutoFillBackground(False)
        layout.addWidget(scroll, 1)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING.sm)
        self._results_scroll = scroll
        body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._build_findings(body, layout)

        # 可折叠原始报告摘要：默认收起，避免原始长文本挤压核心仪表卡
        self._btn_toggle_detail = QPushButton("展开原始报告摘要 ▾", card)
        self._btn_toggle_detail.setProperty("variant", "groupHeader")
        self._btn_toggle_detail.setCursor(QCursor(Qt.PointingHandCursor))
        self._btn_toggle_detail.clicked.connect(self._toggle_detail)
        layout.addWidget(self._btn_toggle_detail)

        self._detail_box = QFrame(body)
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
        self.detail_label.setTextFormat(Qt.PlainText)
        self.detail_label.setWordWrap(True)
        self.detail_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.detail_label.setProperty("role", "muted")
        self.detail_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._detail_scroll.setWidget(self.detail_label)
        detail_layout.addWidget(self._detail_scroll)

        self._detail_reveal = CollapsibleReveal(
            self._detail_box,
            body,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
        )
        # 避免父容器无选择器内联样式级联覆盖 _detail_box[ruleBox="true"] 的应用级 QSS 底色
        self._detail_reveal.setStyleSheet("")
        self._detail_reveal.setAutoFillBackground(False)
        layout.addWidget(self._detail_reveal)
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
        layer_badge.setMaximumWidth(116)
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
        self._detail_reveal.set_revealed(self._detail_expanded)
        if self._detail_expanded and self.sender() is self._btn_toggle_detail:
            QTimer.singleShot(0, self._scroll_to_report)
            QTimer.singleShot(MOTION.normal + 20, self._scroll_to_report)
        self._btn_toggle_detail.setText(
            "收起原始报告摘要 ▴" if self._detail_expanded else "展开原始报告摘要 ▾"
        )
        if hasattr(self, "_save_progress"):
            self._save_progress()

    def _scroll_to_report(self) -> None:
        if self._detail_expanded:
            self._results_scroll.ensureWidgetVisible(self._detail_reveal)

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

    # ---------- 同料号会话记忆 ----------

    def _run_button_text(self, busy: bool = False) -> str:
        if busy:
            return "扫描中…"
        return "重新扫描" if self._last_result is not None else "开始扫描"

    def _sync_progress_job(self) -> Optional[Dict[str, Any]]:
        if self._progress is None:
            return None
        job = (self._context.job or "").strip()
        if not job:
            return None
        saved_job = str(self._progress.get("job") or "").strip()
        if saved_job and saved_job.casefold() != job.casefold():
            self._progress.clear()
        self._progress["job"] = job
        steps = self._progress.get("steps")
        if not isinstance(steps, dict):
            steps = {}
            self._progress["steps"] = steps
        return steps

    def _save_progress(self, *, saved_at: Optional[str] = None) -> None:
        if self._restoring_progress:
            return
        steps = self._sync_progress_job()
        step = (self._context.step or self._current_step() or "").strip()
        if steps is None or not step:
            return
        if saved_at is not None:
            self._last_saved_at = saved_at
        self._progress["last_step"] = step
        result = self._last_result
        has_ok = result is not None and result.ok
        steps[step.casefold()] = {
            "step": step,
            "selected": self._selected_layers(),
            "result": result if has_ok else None,
            "saved_at": self._last_saved_at if has_ok else "",
            "kind": (self._kind_combo.currentData() if self._kind_combo.count() > 0 else None) if has_ok else None,
            "cursor": getattr(self, "_cursor", 0) if has_ok else 0,
            "scroll": self._results_scroll.verticalScrollBar().value() if has_ok else 0,
            "detail_expanded": self._detail_expanded if has_ok else False,
        }

    def _restore_progress(self) -> bool:
        steps = self._sync_progress_job()
        step = (self._context.step or self._current_step() or "").strip()
        if steps is None or not step:
            return False
        self._progress["last_step"] = step
        entry = steps.get(step.casefold())
        if not isinstance(entry, dict):
            return False
        layers = self._context.layers
        saved_selected = entry.get("selected")
        if isinstance(saved_selected, (tuple, list)):
            restored = {name for name in saved_selected if name in layers}
            self._selected = restored if (restored or not saved_selected) else set(layers)
            self._rebuild_layer_list()
        result = entry.get("result")
        if not isinstance(result, LineCheckResult) or not result.ok or result.layers != self._selected_layers():
            return False

        self._restoring_progress = True
        try:
            self._last_result = result
            self._last_saved_at = str(entry.get("saved_at") or "").strip()
            self._cached_results_target = None
            self._located = False
            self._render_result(result)
            saved_kind = entry.get("kind")
            if saved_kind is not None:
                idx = self._kind_combo.findData(saved_kind)
                if idx >= 0:
                    self._kind_combo.blockSignals(True)
                    self._kind_combo.setCurrentIndex(idx)
                    self._kind_combo.blockSignals(False)
                    self._show_finding(0)
            saved_cursor = int(entry.get("cursor") or 0)
            if saved_cursor > 0:
                group = self._groups.get(self._kind_combo.currentData(), ())
                if group:
                    self._show_finding(min(saved_cursor, len(group) - 1))
            if bool(entry.get("detail_expanded", False)) != self._detail_expanded:
                self._toggle_detail()
            scroll = int(entry.get("scroll") or 0)
            if scroll > 0:
                QTimer.singleShot(0, lambda v=scroll: self._results_scroll.verticalScrollBar().setValue(v))
            self.btn_copy.setEnabled(True)
            self._refresh_summary()
            stamp = f" {self._last_saved_at} " if self._last_saved_at else ""
            self.status_label.setText(f"已恢复{stamp}的扫描结果（如已改图，请点「重新扫描」）")
        finally:
            self._restoring_progress = False
        return True
