"""算金面积前端窗体：顶栏 STEP + 一个「计算面积」按钮 + 一个大号面积数字。"""

from __future__ import annotations

import os
import sys
from typing import Optional, Sequence

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.gold_area import format_area_pair

from .base_dialog import BaseToolDialog
from .contracts import (
    GoldAreaContext,
    GoldAreaRequest,
    GoldAreaResult,
    GoldAreaServiceProtocol,
    LayerMeta,
)
from .tokens import COLORS, FONTS, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app

__all__ = [
    "GoldAreaContext",
    "GoldAreaRequest",
    "GoldAreaResult",
    "GoldAreaServiceProtocol",
    "GoldAreaWindow",
    "_PreviewGoldAreaService",
]

_RULE_TEXT = (
    "口径：gtl 由 ct 开窗 + gbl 由 cb 开窗，正反面取并集；孔计入、不扣铣槽、不按金厚折算。"
    "结果以 dm² 显示（括号内附 mm²），计算完成后不在料号内保留任何临时图层。"
)


class _GoldAreaDialog(BaseToolDialog):
    """算金面积对话框：单次、当前 Step、只报一个总面积数字。"""

    def __init__(
        self,
        service: GoldAreaServiceProtocol,
        context: GoldAreaContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("算金面积", parent, version=module_version("gold_area"))
        self._service = service
        self._context = context
        self._has_result = False
        self._last_result_text = ""
        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.timeout.connect(self._restore_copy_btn)

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_compute, on_cancel=self._on_cancel)
        self.finalize_window(560, 420, min_w=520, min_h=380)
        if self._context.ready:
            self._on_compute()
        else:
            self._show_not_ready_state()

    # ---------- 布局 ----------

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "算金面积",
            "阻焊开窗露铜总面积 · 与 Genesis exposed_area 同口径",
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
                "计算面积",
                cancel_text="关闭",
                on_ok=self._on_compute,
                on_cancel=self._on_cancel,
            )
        )

    def _build_result_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        self.rule_label = QLabel(_RULE_TEXT, card)
        self.rule_label.setWordWrap(True)
        self.rule_label.setProperty("role", "muted")
        layout.addWidget(self.rule_label)

        self.step_hint_label = QLabel("", card)
        self.step_hint_label.setWordWrap(True)
        layout.addWidget(self.step_hint_label)

        value_row = QHBoxLayout()
        value_row.setContentsMargins(0, SPACING.sm, 0, 0)
        value_row.setSpacing(SPACING.sm)
        self.area_value_label = QLabel("—", card)
        self.area_value_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.area_unit_label = QLabel("dm²", card)
        value_row.addWidget(self.area_value_label, 0, Qt.AlignBottom)
        value_row.addWidget(self.area_unit_label, 0, Qt.AlignBottom)
        value_row.addStretch(1)
        layout.addLayout(value_row)

        self.area_sub_label = QLabel("等待计算…", card)
        self.area_sub_label.setWordWrap(True)
        layout.addWidget(self.area_sub_label)
        layout.addStretch(1)

        bottom = QHBoxLayout()
        bottom.setSpacing(SPACING.sm)
        self.btn_copy = QPushButton("复制结果", card)
        self.btn_copy.setProperty("variant", "pill")
        self.btn_copy.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._on_copy)
        bottom.addWidget(self.btn_copy)
        bottom.addStretch(1)
        layout.addLayout(bottom)

        self._refresh_hint()
        self._apply_theme_styles()
        return card

    def _apply_theme_styles(self) -> None:
        self.area_value_label.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: 40px; font-weight: 700;"
            f"color: {COLORS.brand_primary}; background: transparent; border: none;"
        )
        self.area_unit_label.setStyleSheet(
            f"font-size: {FONTS.section_size}px; font-weight: 600; color: {COLORS.text_secondary};"
            "background: transparent; border: none; padding-bottom: 8px;"
        )
        self.area_sub_label.setStyleSheet(
            f"color: {COLORS.text_muted}; background: transparent; border: none;"
        )

    def _refresh_hint(self) -> None:
        missing = self._context.missing_layers
        step = self._current_step()
        if missing:
            text, color = f"缺少必需层：{'、'.join(missing)}，无法计算。", COLORS.status_danger_fg
        elif self._context.error_message:
            text, color = self._context.error_message, COLORS.status_danger_fg
        elif not self._context.pnl_available:
            text, color = "未找到整板 pnl，按当前 Step 计算。", COLORS.status_warn_fg
        elif step.lower() != "pnl":
            text, color = f"当前按 {step} 计算（料号含整板 pnl，可切换）。", COLORS.text_secondary
        else:
            text, color = "当前按整板 pnl 计算。", COLORS.text_secondary
        self.step_hint_label.setText(text)
        self.step_hint_label.setStyleSheet(
            f"color: {color}; font-size: {FONTS.small_size}px; background: transparent; border: none;"
        )

    # ---------- 状态与交互 ----------

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _reset_display(self, text: str = "等待计算…") -> None:
        self._has_result = False
        self._last_result_text = ""
        self.area_value_label.setText("—")
        self.area_sub_label.setText(text)
        if hasattr(self, "btn_copy"):
            self.btn_copy.setEnabled(False)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        for widget in (self.step_combo, self.btn_cancel, self.btn_refresh):
            if widget is not None:
                widget.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy and bool(self._current_step()))
            self.btn_ok.setText("计算中…" if busy else "计算面积")
        if hasattr(self, "btn_copy"):
            self.btn_copy.setEnabled((not busy) and self._has_result)
        self.status_label.setText(text or ("计算中…" if busy else ""))
        QApplication.processEvents()

    def _show_not_ready_state(self) -> None:
        if self._context.missing_layers:
            self._reset_display("请补齐必需层后点击「刷新」再计算")
            self.status_label.setText(f"缺少必需层：{'、'.join(self._context.missing_layers)}")
        elif self._context.error_message:
            self._reset_display("当前未就绪，请检查 Genesis 后点击「刷新」")
            self.status_label.setText(self._context.error_message.splitlines()[0])
        else:
            self._reset_display("等待计算…")

    def _sync_step_combo(self, steps: Sequence[str], target_step: str) -> None:
        if self.step_combo is None:
            return
        items = [name for name in steps if name] or ([target_step] if target_step else [])
        if target_step and target_step not in items:
            items.insert(0, target_step)
        self.step_combo.blockSignals(True)
        try:
            self.step_combo.clear()
            self.step_combo.addItems(items)
            if target_step in items:
                self.step_combo.setCurrentText(target_step)
        finally:
            self.step_combo.blockSignals(False)

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self._refresh_hint()
        if self._context.ready:
            self._reset_display(f"{self._current_step()} 尚未计算")
            self._on_compute()
        else:
            self._show_not_ready_state()

    def _on_refresh(self) -> None:
        if self._busy:
            return
        prev_job = self._context.job
        prev_step = self._current_step()
        self._set_busy(True, "正在刷新上下文…")

        def _on_ok(context: GoldAreaContext) -> None:
            self._context = context
            self.update_header_job(context.job)
            step_map = {name.strip().lower(): name.strip() for name in context.steps if name.strip()}
            if (
                prev_job
                and context.job.strip().lower() == prev_job.strip().lower()
                and prev_step.lower() in step_map
            ):
                chosen_step = step_map[prev_step.lower()]
            else:
                chosen_step = context.step
            self._sync_step_combo(context.steps, chosen_step)
            self._set_busy(False, "")
            self._refresh_hint()
            if context.ready:
                self._reset_display(f"{self._current_step()} 尚未计算")
                self._on_compute()
            else:
                self._show_not_ready_state()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, f"刷新失败：{exc}")

        self.run_async(lambda: self._service.load_context(), on_success=_on_ok, on_error=_on_err)

    def _on_compute(self) -> None:
        if self._busy:
            return
        step = self._current_step()
        if not step or not self._context.job:
            self.status_label.setText("未取到有效料号或 Step")
            return
        self._set_busy(True, f"正在计算 {step} 金面积…")
        request = GoldAreaRequest(job=self._context.job, step=step)

        def _on_ok(result: GoldAreaResult) -> None:
            self._set_busy(False, "")
            if not result.ok:
                self._reset_display("未取得结果")
                self.status_label.setText((result.message or "计算失败").splitlines()[0])
                self.show_error("计算失败", result.message or "算金面积失败。")
                return
            mm_text, dm_text = format_area_pair(result.area_mm2)
            self.area_value_label.setText(dm_text)
            self.area_sub_label.setText(f"= {mm_text} mm²")
            self._has_result = True
            self._last_result_text = (
                f"{self._context.job.upper()} {result.step} 金面积 {dm_text} dm²（{mm_text} mm²）"
            )
            self.status_label.setText((result.message or "计算完成").splitlines()[0])
            if hasattr(self, "btn_copy"):
                self.btn_copy.setEnabled(True)

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "计算失败")
            self._reset_display("未取得结果")
            self.show_error("计算失败", str(exc))

        self.run_async(lambda: self._service.compute(request), on_success=_on_ok, on_error=_on_err)

    def _on_copy(self) -> None:
        if not self._last_result_text:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._last_result_text)
        self.btn_copy.setText("已复制 ✓")
        self._copy_reset_timer.start(1500)

    def _restore_copy_btn(self) -> None:
        if not self._closed and hasattr(self, "btn_copy"):
            self.btn_copy.setText("复制结果")

    def on_theme_changed(self, _theme: str) -> None:
        self._apply_theme_styles()
        self._refresh_hint()


class GoldAreaWindow:
    """算金面积窗体封装。"""

    def __init__(
        self,
        service: GoldAreaServiceProtocol,
        context: Optional[GoldAreaContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _GoldAreaDialog(self._service, self._context, parent=parent)

    def open_modeless(self) -> _GoldAreaDialog:
        self.dialog.open_modeless()
        return self.dialog

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewGoldAreaService:
    """无 Genesis 环境下的算金面积预览服务。"""

    def load_context(self, step: Optional[str] = None) -> GoldAreaContext:
        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("ct", "board", "solder_mask", "top"),
            LayerMeta("cb", "board", "solder_mask", "none"),
            LayerMeta("gko", "board", "document", "none"),
        )
        return GoldAreaContext("2S41170A0", (step or "pnl").strip() or "pnl", ("edit", "set", "pnl"),
                               layers, True, ())

    def compute(self, request: GoldAreaRequest) -> GoldAreaResult:
        area = 12845.62
        mm_text, dm_text = format_area_pair(area)
        return GoldAreaResult(
            ok=True,
            step=request.step,
            area_mm2=area,
            area_dm2=round(area / 10000.0, 6),
            unit_hint="mm2",
            raw_text=f"Exposed area = {area:g} mm2",
            message=f"{request.step} 裸露铜面积 {dm_text} dm²（{mm_text} mm²）",
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        GoldAreaWindow(_PreviewGoldAreaService()).show()
