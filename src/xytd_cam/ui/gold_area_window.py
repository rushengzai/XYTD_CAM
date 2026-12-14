"""沉镀金面积计算前端窗体：顶栏 STEP + 一个「计算面积」按钮 + 一个大号面积数字。"""

from __future__ import annotations

import os
import sys
from typing import Any, Optional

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

from .base_dialog import BaseToolDialog, make_help_badge
from .contracts import (
    GoldAreaContext,
    GoldAreaRequest,
    GoldAreaResult,
    LayerMeta,
)
from .tokens import COLORS, FONTS, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app

__all__ = [
    "GoldAreaContext",
    "GoldAreaRequest",
    "GoldAreaResult",
    "GoldAreaWindow",
    "_PreviewGoldAreaService",
]

_RULE_TOOLTIP = (
    "口径：在目标 Step 将实际存在的阻焊层（ct/cb）填铜拍平为 ct-/cb-，\n"
    "双面板按 gtl/ct- 与 gbl/cb- 开窗取并集，单面板按已存在面单独计算（与 Genesis exposed_area 同口径）。\n"
    "孔计入、不扣铣槽、不按金厚折算；只改 CT/CB 临时层，不碰 GTL/GBL，算完自动清理辅助层。"
)


class _GoldAreaDialog(BaseToolDialog):
    """沉镀金面积计算对话框：单次、当前 Step、只报一个总面积数字。"""

    def __init__(
        self,
        service: Any,
        context: GoldAreaContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("沉镀金面积计算", parent, version=module_version("gold_area"))
        self._service = service
        self._context = context
        self._has_result = False
        self._last_result_text = ""
        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.timeout.connect(self._restore_copy_btn)

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_compute, on_cancel=self._on_cancel)
        self.finalize_window(620, 320, min_w=580, min_h=280)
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
            "沉镀金面积计算",
            "阻焊开窗露铜",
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

        top = QHBoxLayout()
        top.setSpacing(6)
        title = QLabel("露铜总面积", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.btn_copy = QPushButton("复制结果", card)
        self.btn_copy.setProperty("variant", "pill")
        self.btn_copy.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._on_copy)
        top.addWidget(title)
        top.addWidget(self.help_badge, 0, Qt.AlignVCenter)
        top.addStretch(1)
        top.addWidget(self.btn_copy, 0, Qt.AlignVCenter)
        layout.addLayout(top)

        value_row = QHBoxLayout()
        value_row.setContentsMargins(0, SPACING.xs, 0, 0)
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

        self.step_hint_label = QLabel("", card)
        self.step_hint_label.setWordWrap(True)
        layout.addWidget(self.step_hint_label)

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

    def _sides_summary(self) -> str:
        sides = getattr(self._context, "active_sides", ())
        if len(sides) == 1:
            copper, mask = sides[0]
            return f"单面 {copper}/{mask} 开窗"
        if len(sides) >= 2:
            return f"{'/'.join(mask for _, mask in sides)} 开窗"
        return "ct/cb 开窗"

    def _refresh_hint(self) -> None:
        missing = self._context.missing_layers
        step = self._current_step()
        sides_summary = self._sides_summary()
        if missing:
            text, color = f"缺少必需层：{'、'.join(missing)}，无法计算。", COLORS.status_danger_fg
        elif self._context.error_message:
            text, color = self._context.error_message, COLORS.status_danger_fg
        elif not self._context.pnl_available:
            text, color = f"未找到 PNL Step，按当前 Step 计算 · {sides_summary}", COLORS.status_warn_fg
        elif step.lower() != "pnl":
            text, color = f"当前按 {step} 计算 · {sides_summary}（可切换至 PNL）", COLORS.text_secondary
        else:
            text, color = f"PNL · {sides_summary}（自动清理辅助层）", COLORS.text_muted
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
            self.sync_step_combo(self.step_combo, context.steps, chosen_step)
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
        self._set_busy(True, f"正在计算 {step} 沉镀金面积…")
        request = GoldAreaRequest(job=self._context.job, step=step)

        def _on_ok(result: GoldAreaResult) -> None:
            self._set_busy(False, "")
            if not result.ok:
                self._reset_display("未取得结果")
                self.status_label.setText((result.message or "计算失败").splitlines()[0])
                self.show_error("计算失败", result.message or "沉镀金面积计算失败。")
                return
            mm_text, dm_text = format_area_pair(result.area_mm2)
            self.area_value_label.setText(dm_text)
            self.area_sub_label.setText(f"= {mm_text} mm²")
            self._has_result = True
            self._last_result_text = (
                f"{self._context.job.upper()} {result.step} 沉镀金面积 {dm_text} dm²（{mm_text} mm²）"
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
    """沉镀金面积计算窗体封装。"""

    def __init__(
        self,
        service: Any,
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
    """无 Genesis 环境下的沉镀金面积计算预览服务。"""

    def load_context(self, step: Optional[str] = None) -> GoldAreaContext:
        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("ct", "board", "solder_mask", "top"),
            LayerMeta("cb", "board", "solder_mask", "none"),
            LayerMeta("gko", "board", "document", "none"),
        )
        return GoldAreaContext("2S41170A0", (step or "pnl").strip() or "pnl", ("edit", "set", "pnl"),
                               layers, True, (), active_sides=(("gtl", "ct"), ("gbl", "cb")))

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
