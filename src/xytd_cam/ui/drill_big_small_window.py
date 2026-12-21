"""检测最大孔和最小孔前端窗体：勾选钻孔层 → 显示最大孔 / 最小孔孔径（mm）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, Optional, Set, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.drill_big_small import format_mm

from .base_dialog import (
    BaseToolDialog,
    LayerSelectCard,
    LayerSelectRow,
    StatusBanner,
    make_help_badge,
    repolish,
)
from .contracts import (
    DrillBigSmallContext,
    DrillBigSmallRequest,
    DrillBigSmallResult,
)
from .tokens import COLORS, FONTS, SPACING, module_version
from .window_utils import ensure_qt_app

__all__ = [
    "DrillBigSmallContext",
    "DrillBigSmallRequest",
    "DrillBigSmallResult",
    "DrillBigSmallWindow",
]

_RULE_TOOLTIP = (
    "读取所选钻孔层（矩阵 layer_type=drill）的本层刀具表，仅统计 drill_size>0 且加工数>0 的实际钻孔刀：\n"
    "最大孔 = 最大 drill_size，最小孔 = 最小 drill_size，均换算为 mm 显示（3 位小数）。\n"
    "只读刀具表，不修改任何数据；任一勾选层读取失败时不报全局最大/最小孔。"
)


class _DrillLayerRow(LayerSelectRow):
    """钻孔层勾选行：层名 + drill 徽标 + 参与状态。"""

    def __init__(self, name: str, checked: bool, on_click, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, name, checked, on_click, "drillSizeLayerRow")
        row = self.layout()
        self.drill_badge = QLabel("drill", self)
        self.drill_badge.setProperty("badge", "brand")
        row.addWidget(self.drill_badge)
        self.state_label = QLabel("", self)
        self.state_label.setProperty("badge", "monoNeutral")
        row.addWidget(self.state_label)
        self._refresh()

    def _refresh(self) -> None:
        self.state_label.setText("参与检测" if self._checked else "不参与")
        super()._refresh()


class DrillBigSmallWindow(BaseToolDialog):
    """检测最大孔和最小孔对话框：选层 → 自动检测 → 显示最大/最小孔径（mm）。"""

    def __init__(
        self,
        service: Any,
        context: Optional[DrillBigSmallContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("检测最大孔和最小孔", parent, version=module_version("drill_big_small"))
        self._service = service
        self._context = resolved_context
        self._selected: Set[str] = set(resolved_context.layers)
        self._rows: Dict[str, _DrillLayerRow] = {}
        self._has_result = False

        self._build_layout()
        self._rebuild_layer_list()
        self.bind_standard_shortcuts(on_confirm=self._on_detect, on_cancel=self._on_cancel)
        self.finalize_window(700, 520, min_w=620, min_h=460)
        self._refresh_summary()
        if self._context.ready:
            self._on_detect()
        else:
            self._show_not_ready()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "检测最大孔和最小孔",
            "drill_size 最大 / 最小孔径 · mm",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_layer_card(), 4)
        body.addWidget(self._build_result_card(), 5)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "重新检测",
                cancel_text="关闭",
                on_ok=self._on_detect,
                on_cancel=self._on_cancel,
            )
        )

    def _build_layer_card(self) -> QFrame:
        card = self._layer_card = LayerSelectCard(
            self,
            "参与检测的钻孔层",
            (("全选", self._select_all), ("清空", self._clear_selection)),
            empty="当前料号没有钻孔层",
            help_text=_RULE_TOOLTIP,
        )
        self.help_badge = card.help_badge
        self.count_label = card.count
        self.layer_list = card.layers
        self.empty_label = card.empty
        return card

    def _build_result_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("孔径检测结果", card)
        title.setProperty("role", "sectionTitle")
        self.result_badge = QLabel("待检测", card)
        self.result_badge.setProperty("badge", "count")
        top.addWidget(title)
        top.addWidget(make_help_badge(_RULE_TOOLTIP, card), 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.result_badge, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        self.alert_banner = StatusBanner(card)
        layout.addWidget(self.alert_banner)

        self.max_title = QLabel("最大孔", card)
        self.max_value_label = QLabel("—", card)
        self.max_value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.max_unit_label = QLabel("mm", card)
        self.max_detail_label = QLabel("等待检测…", card)
        self.max_detail_label.setWordWrap(True)
        layout.addLayout(self._build_metric_block(
            self.max_title, self.max_value_label, self.max_unit_label, self.max_detail_label,
        ))

        self.min_title = QLabel("最小孔", card)
        self.min_value_label = QLabel("—", card)
        self.min_value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.min_unit_label = QLabel("mm", card)
        self.min_detail_label = QLabel("等待检测…", card)
        self.min_detail_label.setWordWrap(True)
        layout.addLayout(self._build_metric_block(
            self.min_title, self.min_value_label, self.min_unit_label, self.min_detail_label,
        ))

        self.detail_label = QLabel("", card)
        self.detail_label.setWordWrap(True)
        self.detail_label.setProperty("role", "muted")
        layout.addWidget(self.detail_label)
        layout.addStretch(1)
        self._apply_theme_styles()
        return card

    @staticmethod
    def _build_metric_block(title: QLabel, value: QLabel, unit: QLabel, detail: QLabel) -> QVBoxLayout:
        block = QVBoxLayout()
        block.setSpacing(2)
        title.setProperty("role", "secondary")
        value_row = QHBoxLayout()
        value_row.setSpacing(SPACING.sm)
        value_row.addWidget(value, 0, Qt.AlignBottom)
        value_row.addWidget(unit, 0, Qt.AlignBottom)
        value_row.addStretch(1)
        block.addWidget(title)
        block.addLayout(value_row)
        block.addWidget(detail)
        return block

    def _apply_theme_styles(self) -> None:
        for label in (self.max_value_label, self.min_value_label):
            label.setStyleSheet(
                f"font-family: '{FONTS.mono}', monospace; font-size: 34px; font-weight: 700;"
                f"color: {COLORS.brand_fg}; background: transparent; border: none;"
            )
        for label in (self.max_unit_label, self.min_unit_label):
            label.setStyleSheet(
                f"font-size: {FONTS.section_size}px; font-weight: 600; color: {COLORS.text_secondary};"
                "background: transparent; border: none; padding-bottom: 6px;"
            )
        for label in (self.max_detail_label, self.min_detail_label, self.detail_label):
            label.setStyleSheet(
                f"color: {COLORS.text_muted}; font-size: {FONTS.small_size}px;"
                "background: transparent; border: none;"
            )

    # ---------- 勾选 ----------

    def _rebuild_layer_list(self) -> None:
        layers = self._context.layers
        self._selected = {name for name in self._selected if name in layers}
        self._rows = self._layer_card.populate(
            layers,
            lambda name: _DrillLayerRow(name, name in self._selected, self._on_toggle_layer, self.layer_list),
        )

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
        if self._context.ready and self._selected:
            self._on_detect()
        elif not self._selected:
            self._reset_display("请至少勾选一个钻孔层")

    def _select_all(self) -> None:
        if self._busy:
            return
        self._selected = set(self._context.layers)
        for row in self._rows.values():
            row.set_checked(True)
        self._refresh_summary()
        if self._context.ready:
            self._on_detect()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._selected.clear()
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()
        self._reset_display("请至少勾选一个钻孔层")

    def _selected_layers(self) -> Tuple[str, ...]:
        return tuple(name for name in self._context.layers if name in self._selected)

    # ---------- 状态 ----------

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _refresh_summary(self) -> None:
        total = len(self._context.layers)
        picked = len(self._selected_layers())
        self.count_label.setText(f"已选 {picked} / {total} 层")
        repolish(self.count_label, badge="countActive" if picked > 0 else "count")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not self._busy) and self._context.ready and picked > 0)
        if self._context.error_message:
            self._set_status(self._context.error_message)
        elif not self._busy:
            if picked:
                self._set_status(f"待检测 {picked} 个钻孔层")
            else:
                self._set_status(f"请至少勾选一个钻孔层（共 {total} 层）")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(busy, self._layer_card, self.step_combo, self.btn_cancel, self.btn_refresh)
        for row in self._rows.values():
            row.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and self._context.ready and bool(self._selected))
            self.btn_ok.setText("检测中…" if busy else "重新检测")
        self._set_status(text or ("检测中…" if busy else ""))
        QApplication.processEvents()

    def _reset_display(self, text: str = "等待检测…", *, badge_text: str = "待检测", badge_style: str = "count") -> None:
        self._has_result = False
        self.max_value_label.setText("—")
        self.min_value_label.setText("—")
        self.max_detail_label.setText(text)
        self.min_detail_label.setText(text)
        self.detail_label.setText("")
        self.alert_banner.set_banner("info", "")
        self.result_badge.setText(badge_text)
        repolish(self.result_badge, badge=badge_style)

    def _show_not_ready(self) -> None:
        self._reset_display("当前未就绪，请检查 Genesis 后点击「刷新」")
        if self._context.error_message:
            self.alert_banner.set_banner("warn", self._context.error_message)
        self._set_status(self._context.error_message or "未检测到钻孔层")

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
        def _on_loaded(context: DrillBigSmallContext) -> None:
            self._context = context
            if context.ready:
                self._selected = set(context.layers)
            self._rebuild_layer_list()
            self._refresh_summary()
            if context.ready:
                self._on_detect()
            else:
                self._show_not_ready()

        self.reload_step_context(step, "正在读取钻孔层…", _on_loaded)

    def _on_detect(self) -> None:
        if self._busy or not self._context.ready:
            return
        layers = self._selected_layers()
        if not layers:
            self._reset_display("请至少勾选一个钻孔层")
            self._set_status("请至少勾选一个钻孔层")
            return
        request = DrillBigSmallRequest(job=self._context.job, step=self._current_step(), layers=layers)
        self._set_busy(True, f"正在读取 {len(layers)} 个钻孔层的刀具表…")

        def _on_ok(result: DrillBigSmallResult) -> None:
            self._set_busy(False, "")
            raw_message = (result.message or "检测失败").strip()
            if not result.ok:
                badge_text = "读取失败" if result.failed_layers else "未检出"
                badge_style = "danger" if result.failed_layers else "warn"
                self._reset_display("未能确认全局最大/最小孔", badge_text=badge_text, badge_style=badge_style)
                self.alert_banner.set_banner("danger" if result.failed_layers else "warn", raw_message.splitlines()[0])
                if result.details:
                    self.detail_label.setText("；".join(result.details))
                self._set_status(raw_message.splitlines()[0], raw_message)
                return
            self.alert_banner.set_banner("info", "")
            self.max_value_label.setText(format_mm(result.max_um))
            self.min_value_label.setText(format_mm(result.min_um))
            self.max_detail_label.setText(
                f"{result.max_layer} 刀{result.max_tool} · {result.max_um} µm"
            )
            self.min_detail_label.setText(
                f"{result.min_layer} 刀{result.min_tool} · {result.min_um} µm"
            )
            self.detail_label.setText("；".join(result.details))
            self.result_badge.setText(f"共 {result.tool_count} 把刀")
            repolish(self.result_badge, badge="countActive")
            self._has_result = True
            self._set_status(raw_message.splitlines()[0], raw_message)

        def _on_err(exc: Exception) -> None:
            detail = str(exc).strip() or exc.__class__.__name__
            self._set_busy(False, "检测失败")
            self._reset_display("检测失败", badge_text="检测失败", badge_style="danger")
            self.alert_banner.set_banner("danger", detail)
            self._set_status(detail.splitlines()[0], detail)

        self.run_async(lambda: self._service.run(request), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        self._apply_theme_styles()
        self._refresh_summary()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewDrillBigSmallService

        DrillBigSmallWindow(_PreviewDrillBigSmallService()).show_modal()
