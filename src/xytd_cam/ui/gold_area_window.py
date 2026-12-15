"""沉镀金面积计算前端窗体：顶栏 STEP + 一个「计算面积」按钮 + 一个大号面积数字。"""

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

from xytd_cam.core.step_naming import ROLE_PNL, is_step_role, load_step_naming_config, primary_step_name
from xytd_cam.modules.gold_area import format_area_pair

from .base_dialog import BaseToolDialog, CopyButton, make_help_badge
from .contracts import (
    GoldAreaContext,
    GoldAreaRequest,
    GoldAreaResult,
)
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import ensure_qt_app

__all__ = [
    "GoldAreaContext",
    "GoldAreaRequest",
    "GoldAreaResult",
    "GoldAreaWindow",
]

_RULE_TOOLTIP = (
    "口径：在目标 Step 将实际存在的阻焊层（ct/cb）填铜拍平为 ct-/cb-，\n"
    "双面板按 gtl/ct- 与 gbl/cb- 开窗取并集，单面板按已存在面单独计算（与 Genesis exposed_area 同口径）。\n"
    "孔计入、不扣铣槽、不按金厚折算；只改 CT/CB 临时层，不碰 GTL/GBL，算完自动清理辅助层。"
)


class GoldAreaWindow(BaseToolDialog):
    """沉镀金面积计算对话框：单次、当前 Step、只报一个总面积数字。"""

    def __init__(
        self,
        service: Any,
        context: Optional[GoldAreaContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("沉镀金面积计算", parent, version=module_version("gold_area"))
        self._service = service
        self._context = resolved_context
        self._has_result = False
        self._last_result_text = ""

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_compute, on_cancel=self._on_cancel)
        self.finalize_window(620, 356, min_w=580, min_h=320)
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
        self.btn_copy = CopyButton("复制结果", card)
        self.btn_copy.setProperty("variant", "pill")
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

        self.sides_bar = QFrame(card)
        self.sides_bar.setProperty("ruleBox", True)
        sides_layout = QHBoxLayout(self.sides_bar)
        sides_layout.setContentsMargins(SPACING.sm, 6, SPACING.sm, 6)
        sides_layout.setSpacing(SPACING.sm)
        self.side_mode_label = QLabel("", self.sides_bar)
        self.side_mode_label.setProperty("role", "secondary")
        self.top_side_chip = QLabel("", self.sides_bar)
        self.bottom_side_chip = QLabel("", self.sides_bar)
        sides_layout.addWidget(self.side_mode_label, 0, Qt.AlignVCenter)
        sides_layout.addWidget(self.top_side_chip, 0, Qt.AlignVCenter)
        sides_layout.addWidget(self.bottom_side_chip, 0, Qt.AlignVCenter)
        sides_layout.addStretch(1)
        layout.addWidget(self.sides_bar)

        self.step_hint_label = QLabel("", card)
        self.step_hint_label.setWordWrap(True)
        layout.addWidget(self.step_hint_label)

        self._refresh_side_chips()
        self._refresh_hint()
        self._apply_theme_styles()
        return card

    def _apply_theme_styles(self) -> None:
        self.area_value_label.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: 40px; font-weight: 700;"
            f"color: {COLORS.brand_fg}; background: transparent; border: none;"
        )
        self.area_unit_label.setStyleSheet(
            f"font-size: {FONTS.section_size}px; font-weight: 600; color: {COLORS.text_secondary};"
            "background: transparent; border: none; padding-bottom: 8px;"
        )
        self.area_sub_label.setStyleSheet(
            f"color: {COLORS.text_muted}; background: transparent; border: none;"
        )

    def _resolve_side_hits(self) -> tuple:
        sides = getattr(self._context, "active_sides", ()) or ()
        if sides:
            pairs = {(copper.strip().lower(), mask.strip().lower()) for copper, mask in sides}
            top_hit = any(copper == "gtl" or mask == "ct" for copper, mask in pairs)
            bottom_hit = any(copper == "gbl" or mask == "cb" for copper, mask in pairs)
            return top_hit, bottom_hit
        layer_names = {
            item.name.strip().lower() for item in (getattr(self._context, "layers", ()) or ())
        }
        if layer_names:
            return (
                "gtl" in layer_names and "ct" in layer_names,
                "gbl" in layer_names and "cb" in layer_names,
            )
        if self._context.ready:
            return True, True
        return False, False

    def _refresh_side_chips(self) -> None:
        top_hit, bottom_hit = self._resolve_side_hits()
        if top_hit and bottom_hit:
            mode_text = "双面统计"
        elif top_hit or bottom_hit:
            mode_text = "单面统计"
        else:
            mode_text = "待检出"
        self.side_mode_label.setText(mode_text)
        self._style_side_chip(self.top_side_chip, "GTL / CT", top_hit)
        self._style_side_chip(self.bottom_side_chip, "GBL / CB", bottom_hit)

    @staticmethod
    def _style_side_chip(label: QLabel, side_name: str, active: bool) -> None:
        if active:
            label.setText(f"● {side_name} · 已计入")
            label.setStyleSheet(
                f"background-color: {COLORS.status_success_bg}; color: {COLORS.status_success_fg};"
                f"border: 1px solid {COLORS.status_success_border}; border-radius: {RADII.badge}px;"
                f"padding: 2px 8px; font-family: '{FONTS.mono}', '{FONTS.ui}', monospace;"
                f"font-size: {FONTS.small_size}px; font-weight: 600;"
            )
        else:
            label.setText(f"○ {side_name} · 未检出")
            label.setStyleSheet(
                f"background-color: {COLORS.bg_subtle}; color: {COLORS.text_muted};"
                f"border: 1px solid {COLORS.border}; border-radius: {RADII.badge}px;"
                f"padding: 2px 8px; font-family: '{FONTS.mono}', '{FONTS.ui}', monospace;"
                f"font-size: {FONTS.small_size}px; font-weight: 500;"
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
        naming = load_step_naming_config()
        pnl_label = primary_step_name(ROLE_PNL, naming).upper()
        if missing:
            text, color = f"缺少必需层：{'、'.join(missing)}，无法计算。", COLORS.status_danger_fg
        elif self._context.error_message:
            text, color = self._context.error_message, COLORS.status_danger_fg
        elif not self._context.pnl_available:
            text, color = f"未找到拼板 Step（{pnl_label}），按当前 Step 计算 · {sides_summary}", COLORS.status_warn_fg
        elif not is_step_role(step, ROLE_PNL, naming):
            text, color = f"当前按 {step} 计算 · {sides_summary}（可切换至拼板 {pnl_label}）", COLORS.text_secondary
        else:
            text, color = f"{step.upper()} · {sides_summary}（自动清理辅助层）", COLORS.text_muted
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
        self._refresh_side_chips()
        self._refresh_hint()
        if self._context.ready:
            self._reset_display(f"{self._current_step()} 尚未计算")
            self._on_compute()
        else:
            self._show_not_ready_state()

    def _on_refresh(self) -> None:
        if self._busy:
            return

        def _on_loaded(context: GoldAreaContext) -> None:
            self._refresh_side_chips()
            self._refresh_hint()
            if context.ready:
                self._reset_display(f"{self._current_step()} 尚未计算")
                self._on_compute()
            else:
                self._show_not_ready_state()

        self.reload_step_context(None, "正在刷新上下文…", _on_loaded)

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
        self.btn_copy.copy(self._last_result_text)

    def on_theme_changed(self, _theme: str) -> None:
        self._apply_theme_styles()
        self._refresh_side_chips()
        self._refresh_hint()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewGoldAreaService

        GoldAreaWindow(_PreviewGoldAreaService()).show_modal()
