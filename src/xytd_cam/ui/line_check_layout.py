"""Line check layout."""

from __future__ import annotations

from typing import Optional, Tuple

from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtGui import QCursor, QDoubleValidator
from PyQt5.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from .base_dialog import CopyButton, LayerSelectCard, LayerSelectRow, make_help_badge, repolish
from .line_check_state import _LineCheckStateMixin, format_limit_mm
from .tokens import COLORS, MOTION, SPACING
from .window_utils import CollapsibleReveal, make_vector_icon

__all__ = [
    "_LineCheckLayout", "format_limit_mm",
]


_RULE_TOOLTIP = (
    "结合 Genesis 信号层分析 valor_analysis_signal 与铜面几何检查。\n"
    "「最小线宽」按有效走线的实际铜宽统计，不设下限。跳过网格本体，保留外伸引线和细长铜面走线。\n"
    "「最小线距」显示所选层全部已确认异网络间距的最小值（包含低于门禁的数值）。\n"
    "线距门禁默认留空不报警；填写正数（mm）并重新扫描后，下方异网络间距表将按该门禁以红字标出超限处数。\n"
    "「最小孔环尺寸」取 PTH (Comp) Annular ring 最小值，「PTH to Copper」取异网孔到铜最小值，均仅作展示与定位。\n"
    "定位时几何线宽/线距自动在临时辅助层绘制虚拟双端标尺，可点「清除标尺」或关窗自动删除；纯 DFM 项沿用 Genesis 原生箭标。"
)
_LAYER_TOOLTIP = "按矩阵识别板内信号层与混合层，线宽和线距均只统计勾选层。"
_LIMIT_TOOLTIP = (
    "默认留空，表示不设线距门禁、不标红报警。\n"
    "输入大于 0 且不超过 10 mm 的数值后，点击「开始扫描 / 重新扫描」，"
    "低于该值的异网络间距将在右侧下框明细表以红字统计处数，并支持逐处定位。"
)


class _LineLayerRow(LayerSelectRow):
    """线路层勾选行（制程指示条 + 统一复选框 + 层名 + 空层徽标 + 参与状态）。"""

    def __init__(
        self,
        name: str,
        checked: bool,
        on_click,
        parent: Optional[QWidget] = None,
        *,
        empty: bool = False,
    ) -> None:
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


class _LineCheckLayout(_LineCheckStateMixin):
    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        mode_subtitle = "原稿模式 · DFM · mm" if getattr(self, "_origin", False) else "单片模式 · DFM · mm"
        header, self.step_combo = self._build_header_card(
            self._tool_title,
            mode_subtitle,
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

    def _set_narrow_spacing(self, narrow: bool) -> None:
        # 仅在放不下悬浮球时收紧横向留白，保留三项定位的完整按钮文字和最小宽度。
        self._wide_layout_width = self.minimumSizeHint().width() if narrow else 0
        self._stats_layout.setSpacing(SPACING.xs if narrow else SPACING.sm)
        cards = (self.width_card, self.spacing_card, self.annular_card)
        for widget in (*cards, self.width_card.parentWidget(), self):
            layout = widget.layout()
            margins = layout.contentsMargins()
            side = SPACING.xs if narrow else (SPACING.sm if widget in cards else SPACING.md)
            layout.setContentsMargins(side, margins.top(), side, margins.bottom())
            # 从内到外立即更新，避免本帧用旧的 minimumSizeHint 定位。
            layout.invalidate()
            layout.activate()

    def _build_layer_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(
            self,
            "参与检查的线路层",
            (("全选", self._select_all), ("清空", self._clear_selection)),
            enable_search=True,
            empty="当前料号没有可检查的线路层",
            help_text=_LAYER_TOOLTIP,
        )
        self.layer_help_badge = card.help_badge
        self.count_label = card.count
        self.layer_list = card.layers
        self.empty_label = card.empty
        self._rebuild_layer_list()
        card.layout().addWidget(self._build_limit_box(card))
        return card

    def _build_limit_box(self, parent: QWidget) -> QFrame:
        """左栏主卡底部的「线距门禁」分区，与右侧下框左右呼应。"""
        box = self._limit_card = QFrame(parent)
        box.setProperty("ruleBox", True)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        layout.setSpacing(SPACING.xs)

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("线距门禁", box)
        title.setProperty("role", "sectionTitle")
        self.limit_help_badge = make_help_badge(_LIMIT_TOOLTIP, box)
        self.limit_state_badge = QLabel("未启用", box)
        self.limit_state_badge.setProperty("badge", "monoNeutral")
        top.addWidget(title)
        top.addWidget(self.limit_help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.limit_state_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        input_row = QHBoxLayout()
        input_row.setSpacing(SPACING.xs)
        self.spacing_limit_input = QLineEdit(box)
        self.spacing_limit_input.setObjectName("spacingLimitInput")
        self.spacing_limit_input.setPlaceholderText("留空不设门禁，如 0.050")
        self.spacing_limit_input.setClearButtonEnabled(True)
        self.spacing_limit_input.setProperty("role", "mono")
        validator = QDoubleValidator(0.0, 10.0, 6, self.spacing_limit_input)
        validator.setNotation(QDoubleValidator.StandardNotation)
        self.spacing_limit_input.setValidator(validator)
        self.spacing_limit_input.textChanged.connect(self._on_limit_text_changed)

        unit_lbl = QLabel("mm", box)
        unit_lbl.setProperty("role", "secondary")
        input_row.addWidget(self.spacing_limit_input, 1)
        input_row.addWidget(unit_lbl, 0, Qt.AlignVCenter)
        layout.addLayout(input_row)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(4)
        self._limit_preset_btns = []
        for label, val in (("0.05", "0.050"), ("0.075", "0.075"), ("0.10", "0.100"), ("不限", "")):
            btn = QPushButton(label, box)
            btn.setProperty("variant", "inlineChip")
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setToolTip("不设门禁" if not val else f"填入线距门禁 {val} mm（需点扫描生效）")
            btn.clicked.connect(lambda _c=False, v=val: self._apply_limit_preset(v))
            preset_row.addWidget(btn)
            self._limit_preset_btns.append((val, btn))
        preset_row.addStretch(1)
        layout.addLayout(preset_row)

        self._limit_hint_label = QLabel("", box)
        self._limit_hint_label.setProperty("role", "muted")
        self._limit_hint_label.setWordWrap(True)
        self._limit_hint_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._limit_hint_label.hide()
        layout.addWidget(self._limit_hint_label)
        return box

    def _build_result_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)
        self._build_result_header(card, layout)
        self._build_result_metrics(card, layout)
        self._build_result_details(card, layout)
        return card

    def _build_result_header(self, card, layout) -> None:
        top = QHBoxLayout()
        top.setSpacing(6)
        result_title = QLabel("检查结果", card)
        result_title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self._badge_short = QPushButton("", card)
        self._badge_short.setProperty("variant", "inlineChip")
        self._badge_short.setProperty("badge", "danger")
        self._badge_short.setCursor(QCursor(Qt.PointingHandCursor))
        self._badge_short.setToolTip("点击快速跳转到网络短路明细")
        self._badge_short.clicked.connect(lambda: self._jump_to_finding_kind("short"))
        self._badge_short.hide()
        self._badge_limit = QPushButton("", card)
        self._badge_limit.setProperty("variant", "inlineChip")
        self._badge_limit.setProperty("badge", "warn")
        self._badge_limit.setCursor(QCursor(Qt.PointingHandCursor))
        self._badge_limit.setToolTip("点击快速跳转到异网络超限明细")
        self._badge_limit.clicked.connect(lambda: self._jump_to_finding_kind("limit"))
        self._badge_limit.hide()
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
        top.addWidget(self._badge_short, 0, Qt.AlignVCenter)
        top.addWidget(self._badge_limit, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_clear_ruler, 0, Qt.AlignVCenter)
        top.addWidget(self.btn_copy, 0, Qt.AlignVCenter)
        layout.addLayout(top)

    def _build_result_metrics(self, card, layout) -> None:
        # 三张核心仪表卡：严格按「最小线宽 → 最小线距 → 最小孔环尺寸」排布
        stats = QHBoxLayout()
        stats.setSpacing(SPACING.sm)
        (
            self.width_card,
            self._width_title,
            self._width_layer_badge,
            self.width_value,
            self._width_unit,
            self.width_count,
            self.width_place,
            self.btn_view_width,
        ) = self._build_stat_card(
            stats, card, "最小线宽", "最小线宽", "width", "Genesis 定位线宽",
        )
        (
            self.spacing_card,
            self._spacing_title,
            self._spacing_layer_badge,
            self.spacing_value,
            self._spacing_unit,
            self.spacing_count,
            self.spacing_place,
            self.btn_view_spacing,
        ) = self._build_stat_card(
            stats, card, "最小线距", "最小线距", "spacing", "Genesis 定位线距",
        )
        (
            self.annular_card,
            self._annular_title,
            self._annular_layer_badge,
            self.annular_value,
            self._annular_unit,
            self.annular_count,
            self.annular_place,
            self.btn_view_annular,
        ) = self._build_stat_card(
            stats, card, "最小孔环尺寸", "最小孔环", "annular", "Genesis 定位孔环",
        )
        self._stats_layout = stats
        layout.addLayout(stats)

    def _build_result_details(self, card, layout) -> None:
        scroll = QScrollArea(card)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        scroll.setWidget(body)
        # setWidget 会开启背景填充。只让内容容器透出卡片底色，避免透明样式传到下拉弹窗。
        body.setAutoFillBackground(False)
        layout.addWidget(scroll, 1)

        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(SPACING.sm)
        self._results_scroll = scroll
        body.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._build_findings(body, body_layout)

        # 可折叠原始报告摘要：默认收起，避免原始长文本挤压核心仪表卡
        self._btn_toggle_detail = QPushButton("展开原始报告摘要", body)
        self._btn_toggle_detail.setProperty("variant", "groupHeader")
        self._btn_toggle_detail.setCursor(QCursor(Qt.PointingHandCursor))
        self._btn_toggle_detail.setIconSize(QSize(12, 12))
        self._btn_toggle_detail.clicked.connect(self._toggle_detail)
        self._sync_detail_toggle_visual()
        body_layout.addWidget(self._btn_toggle_detail)

        self._detail_box = QFrame(body)
        self._detail_box.setProperty("ruleBox", True)
        detail_layout = QVBoxLayout(self._detail_box)
        detail_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        detail_layout.setSpacing(0)

        self._detail_scroll = QScrollArea(self._detail_box)
        self._detail_scroll.setFrameShape(QFrame.NoFrame)
        self._detail_scroll.setWidgetResizable(True)
        self._detail_scroll.setMaximumHeight(240)
        self._detail_scroll.setMinimumHeight(72)
        self._detail_scroll.viewport().setProperty("role", "reportViewport")

        self.detail_label = QLabel("尚未检查", self._detail_scroll)
        self.detail_label.setTextFormat(Qt.PlainText)
        self.detail_label.setWordWrap(True)
        self.detail_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.detail_label.setProperty("role", "metaInline")
        self.detail_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._detail_scroll.setWidget(self.detail_label)
        detail_layout.addWidget(self._detail_scroll)

        self._detail_reveal = CollapsibleReveal(
            self._detail_box,
            body,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
        )
        body_layout.addWidget(self._detail_reveal)
        body_layout.addStretch(1)

    def _build_stat_card(
        self,
        parent_layout: QHBoxLayout,
        card: QWidget,
        title: str,
        place_prefix: str,
        kind: str,
        locate_text: str,
    ) -> Tuple[QFrame, QLabel, QLabel, QLabel, QLabel, QLabel, QLabel, QPushButton]:
        """将指标、来源和定位动作归入同一个仪表区。"""
        box = QFrame(card)
        box.setObjectName("lineCheckStatCard")
        box.setProperty("ruleBox", True)
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        column = QVBoxLayout(box)
        column.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        column.setSpacing(SPACING.xs)

        # 1) 顶部行：指标标题 + 命中图层徽章
        header_row = QHBoxLayout()
        header_row.setSpacing(SPACING.xs)
        title_lbl = QLabel(title, box)
        title_lbl.setProperty("statPart", "title")
        title_lbl.setProperty("role", "secondary")
        layer_badge = QLabel("—", box)
        layer_badge.setProperty("badge", "monoNeutral")
        layer_badge.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        layer_badge.setMaximumWidth(104)
        layer_badge.setToolTip("暂未命中线路层")
        header_row.addWidget(title_lbl)
        header_row.addStretch(1)
        header_row.addWidget(layer_badge, 0, Qt.AlignVCenter)
        column.addLayout(header_row)

        # 2) 主数字行：大号 Consolas 数值 + 柔和 mm 单位 + 次数说明
        kpi_box = QVBoxLayout()
        kpi_box.setContentsMargins(0, 0, 0, 0)
        kpi_box.setSpacing(SPACING.xs)
        value_row = QHBoxLayout()
        value_row.setContentsMargins(0, 0, 0, 0)
        value_row.setSpacing(SPACING.xs)
        value_lbl = QLabel("—", box)
        value_lbl.setProperty("statPart", "value")
        unit_lbl = QLabel("mm", box)
        unit_lbl.setProperty("statPart", "unit")
        unit_lbl.setProperty("role", "secondary")
        unit_lbl.hide()
        value_row.addWidget(value_lbl, 0, Qt.AlignBottom)
        value_row.addWidget(unit_lbl, 0, Qt.AlignBottom)
        value_row.addStretch(1)

        count_lbl = QLabel("等待检查…", box)
        count_lbl.setProperty("statPart", "count")
        count_lbl.setProperty("role", "secondary")
        count_lbl.setWordWrap(True)
        kpi_box.addLayout(value_row)
        kpi_box.addWidget(count_lbl)
        column.addLayout(kpi_box)

        # 3) 来源行：内嵌分类 / D 码与命中图层（不列坐标）
        column.addSpacing(SPACING.md - column.spacing())

        place_lbl = QLabel(f"{place_prefix}：等待检查…", box)
        place_lbl.setProperty("statPart", "place")
        place_lbl.setProperty("role", "secondary")
        place_lbl.setWordWrap(True)
        place_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        place_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        column.addWidget(place_lbl)

        column.addStretch(1)

        # 4) 行动行：底部通栏 Genesis 定位按钮
        locate_btn = QPushButton(locate_text, box)
        locate_btn.setProperty("variant", "softBrand")
        locate_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        locate_btn.setCursor(QCursor(Qt.PointingHandCursor))
        locate_btn.setEnabled(False)
        locate_btn.clicked.connect(lambda: self._on_locate(kind))
        column.addWidget(locate_btn)

        parent_layout.addWidget(box, 1)
        return box, title_lbl, layer_badge, value_lbl, unit_lbl, count_lbl, place_lbl, locate_btn

    def _sync_detail_toggle_visual(self) -> None:
        if not hasattr(self, "_btn_toggle_detail"):
            return
        self._btn_toggle_detail.setText("收起原始报告摘要" if self._detail_expanded else "展开原始报告摘要")
        self._btn_toggle_detail.setIcon(
            make_vector_icon(
                "chevron_up" if self._detail_expanded else "chevron_down",
                size=12,
                color=COLORS.text_secondary,
                active_color=COLORS.brand_fg,
            )
        )

    def _toggle_detail(self) -> None:
        self._detail_expanded = not self._detail_expanded
        self._detail_reveal.set_revealed(self._detail_expanded)
        if self._detail_expanded and self.sender() is self._btn_toggle_detail:
            QTimer.singleShot(0, self._scroll_to_report)
            QTimer.singleShot(MOTION.normal + 20, self._scroll_to_report)
        self._sync_detail_toggle_visual()
        if hasattr(self, "_save_progress"):
            self._save_progress()

    def _scroll_to_report(self) -> None:
        if self._detail_expanded:
            self._results_scroll.ensureWidgetVisible(self._detail_reveal)

    @staticmethod
    def _set_layer_badge(badge: QLabel, layer: str) -> None:
        text = (layer or "").strip()
        badge.setText(badge.fontMetrics().elidedText(text, Qt.ElideMiddle, 100) or "—")
        repolish(badge, badge="brand" if text else "monoNeutral")
        badge.setToolTip(f"命中线路层：{text}" if text else "暂未命中线路层")

    def _rebuild_layer_list(self) -> None:
        layers = self._context.layers
        empty_set = {name.lower() for name in self._context.empty_layers}
        # 刷新/换 Step 后只保留仍存在的层的勾选状态
        self._selected = {name for name in self._selected if name in layers}
        self._rows = self._layer_card.populate(
            layers,
            lambda name: _LineLayerRow(
                name,
                name in self._selected,
                self._on_toggle_layer,
                self.layer_list,
                empty=name.lower() in empty_set,
            ),
        )
