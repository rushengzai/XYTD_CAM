"""钻孔分析检查前端窗体：运行钻孔分析检查表 → 显示两孔之间最小距离（mm），支持不完整告警反馈。"""

from __future__ import annotations

import os
import sys
from typing import Any, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.drill_analysis import format_mm

from .base_dialog import (
    BaseToolDialog,
    StatusBanner,
    make_help_badge,
    repolish,
)
from .contracts import (
    DrillAnalysisContext,
    DrillAnalysisRequest,
    DrillAnalysisResult,
)
from .tokens import COLORS, FONTS, SPACING, module_version
from .window_utils import ensure_qt_app

__all__ = [
    "DrillAnalysisContext",
    "DrillAnalysisRequest",
    "DrillAnalysisResult",
    "DrillAnalysisWindow",
]

_RULE_TOOLTIP = (
    "驱动 Genesis 钻孔分析检查表 valor_analysis_brd_drill（SINGLE+CROSS、整板、全部钻孔层），\n"
    "仅读取 9 项长度间距分类（Via/PTH/NPTH/Rout 两两组合，排除百分比项），\n"
    "取两孔之间最小距离并以 mm 显示（3 位小数）。若发生截断或读取异常将明确标示「结果不完整」。"
)


class DrillAnalysisWindow(BaseToolDialog):
    """钻孔分析检查对话框：自动执行检查表 → 显示两孔最小距离（mm）。"""

    def __init__(
        self,
        service: Any,
        context: Optional[DrillAnalysisContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("钻孔分析检查", parent, version=module_version("drill_analysis"))
        self._service = service
        self._context = resolved_context
        self._has_result = False
        self._value_tone = "brand"

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        self.finalize_window(680, 440, min_w=580, min_h=380)
        if self._context.ready:
            self._on_run()
        else:
            self._show_not_ready()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "钻孔分析检查",
            "Board-Drill Checks · 两孔最小距离",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)
        root.addWidget(self._build_result_card(), 1)
        root.addLayout(
            self._build_footer(
                "重新检测",
                cancel_text="关闭",
                on_ok=self._on_run,
                on_cancel=self._on_cancel,
            )
        )

    def _build_result_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        top = QHBoxLayout()
        title = QLabel("两孔之间最小距离", card)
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

        value_row = QHBoxLayout()
        value_row.setContentsMargins(0, SPACING.xs, 0, 0)
        value_row.setSpacing(SPACING.sm)
        self.distance_value_label = QLabel("—", card)
        self.distance_value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.distance_unit_label = QLabel("mm", card)
        value_row.addWidget(self.distance_value_label, 0, Qt.AlignBottom)
        value_row.addWidget(self.distance_unit_label, 0, Qt.AlignBottom)
        value_row.addStretch(1)
        layout.addLayout(value_row)

        self.distance_detail_label = QLabel("等待检测…", card)
        self.distance_detail_label.setWordWrap(True)
        layout.addWidget(self.distance_detail_label)

        self.scope_label = QLabel("", card)
        self.scope_label.setWordWrap(True)
        layout.addWidget(self.scope_label)

        self.notes_label = QLabel("", card)
        self.notes_label.setWordWrap(True)
        self.notes_label.setProperty("role", "muted")
        layout.addWidget(self.notes_label)
        layout.addStretch(1)
        self._apply_theme_styles()
        self._refresh_scope()
        return card

    def _apply_theme_styles(self) -> None:
        value_color = COLORS.status_warn_fg if self._value_tone == "warn" else COLORS.brand_fg
        self.distance_value_label.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: 40px; font-weight: 700;"
            f"color: {value_color}; background: transparent; border: none;"
        )
        self.distance_unit_label.setStyleSheet(
            f"font-size: {FONTS.section_size}px; font-weight: 600; color: {COLORS.text_secondary};"
            "background: transparent; border: none; padding-bottom: 8px;"
        )
        for label in (self.distance_detail_label, self.scope_label, self.notes_label):
            label.setStyleSheet(
                f"color: {COLORS.text_muted}; font-size: {FONTS.small_size}px;"
                "background: transparent; border: none;"
            )

    def _refresh_scope(self) -> None:
        layers = self._context.layers
        if layers:
            self.scope_label.setText(f"检测范围：当前 Step 全部钻孔层（{'、'.join(layers)}）")
        else:
            self.scope_label.setText("检测范围：当前 Step 钻孔层")

    # ---------- 状态 ----------

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _reset_display(
        self,
        text: str = "等待检测…",
        *,
        badge_text: str = "待检测",
        badge_style: str = "count",
    ) -> None:
        self._has_result = False
        self._value_tone = "brand"
        self.distance_value_label.setText("—")
        self.distance_detail_label.setText(text)
        self.notes_label.setText("")
        self.alert_banner.set_banner("info", "")
        self.result_badge.setText(badge_text)
        repolish(self.result_badge, badge=badge_style)
        self._apply_theme_styles()

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(busy, self.step_combo, self.btn_cancel, self.btn_refresh)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not busy) and self._context.ready)
            self.btn_ok.setText("检测中…" if busy else "重新检测")
        self._set_status(text or ("检测中…" if busy else ""))
        QApplication.processEvents()

    def _show_not_ready(self) -> None:
        self._reset_display("当前未就绪，请检查 Genesis 后点击「刷新」")
        self._refresh_scope()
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
        def _on_loaded(context: DrillAnalysisContext) -> None:
            self._context = context
            self._refresh_scope()
            if context.ready:
                self._on_run()
            else:
                self._show_not_ready()

        self.reload_step_context(step, "正在读取钻孔层…", _on_loaded)

    def _on_run(self) -> None:
        if self._busy or not self._context.ready:
            return
        request = DrillAnalysisRequest(job=self._context.job, step=self._current_step())
        self._set_busy(True, f"正在运行 {self._current_step()} 钻孔分析检查表…")

        def _on_ok(result: DrillAnalysisResult) -> None:
            self._set_busy(False, "")
            raw_message = (result.message or "检测完成").strip()
            if result.incomplete:
                self._has_result = False
                self._value_tone = "warn"
                self._apply_theme_styles()
                self.result_badge.setText("结果不完整")
                repolish(self.result_badge, badge="warn")
                if result.finding_count > 0:
                    self.distance_value_label.setText(format_mm(result.min_distance_um))
                    self.distance_detail_label.setText(
                        f"局部参考：{result.screen} · {result.layer} · ({result.x}, {result.y}) mm"
                        f" · {result.min_distance_um} µm（共采集 {result.finding_count} 处）"
                    )
                else:
                    self.distance_value_label.setText("—")
                    self.distance_detail_label.setText("结果不完整，未能读取有效孔间距测量")
                banner_detail = "结果不完整，未确认全局最小距离：" + ("；".join(result.notes) if result.notes else raw_message.splitlines()[0])
                self.alert_banner.set_banner("warn", banner_detail)
                self.notes_label.setText("；".join(result.notes) if result.notes else "")
                self._set_status(raw_message.splitlines()[0], raw_message)
                return
            if not result.ok:
                self._reset_display("未取得有效结果", badge_text="检测失败", badge_style="danger")
                self.alert_banner.set_banner("danger", raw_message.splitlines()[0])
                if result.notes:
                    self.notes_label.setText("；".join(result.notes))
                self._set_status(raw_message.splitlines()[0], raw_message)
                return

            self._value_tone = "brand"
            self._apply_theme_styles()
            self.alert_banner.set_banner("info", "")
            if result.finding_count <= 0:
                self._has_result = False
                self.distance_value_label.setText("—")
                self.distance_detail_label.setText("未检出孔间距测量")
                self.result_badge.setText("未检出")
                repolish(self.result_badge, badge="count")
            else:
                self.distance_value_label.setText(format_mm(result.min_distance_um))
                self.distance_detail_label.setText(
                    f"{result.screen} · {result.layer} · ({result.x}, {result.y}) mm"
                    f" · {result.min_distance_um} µm"
                )
                self.result_badge.setText(f"共 {result.finding_count} 处")
                repolish(self.result_badge, badge="countActive")
                self._has_result = True
            self.notes_label.setText("；".join(result.notes) if result.notes else "")
            self._set_status(raw_message.splitlines()[0], raw_message)

        def _on_err(exc: Exception) -> None:
            detail = str(exc).strip() or exc.__class__.__name__
            self._set_busy(False, "检测失败")
            self._reset_display("检测失败", badge_text="检测失败", badge_style="danger")
            self.alert_banner.set_banner("danger", detail)
            self._set_status(detail.splitlines()[0], detail)

        self.run_async(lambda: self._service.run(request), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        self._apply_theme_styles()
        self.alert_banner.refresh()
        self._refresh_scope()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewDrillAnalysisService

        DrillAnalysisWindow(_PreviewDrillAnalysisService()).show_modal()
