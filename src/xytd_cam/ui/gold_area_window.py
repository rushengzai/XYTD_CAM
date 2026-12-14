"""沉镀金面积计算前端窗体：顶栏 STEP + 一个「计算面积」按钮 + 一个大号面积数字。"""
from __future__ import annotations

from typing import Any, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QWidget

from xytd_cam.modules.gold_area import format_area_pair
from .base_dialog import BaseToolDialog, CopyButton, hbox, make_card, make_help_badge, make_label, repolish, vbox
from .contracts import GoldAreaContext, GoldAreaRequest, GoldAreaResult
from .tokens import COLORS, FONTS, SPACING, module_version
from .window_utils import ensure_qt_app

_RULE_TOOLTIP = (
    "口径：在目标 Step 将 ct/cb 填铜拍平为 ct-/cb-，\n"
    "按 gtl/ct- 与 gbl/cb- 开窗取并集（与 Genesis exposed_area 同口径）。\n"
    "孔计入、不扣铣槽、不按金厚折算；只改 CT/CB 临时层，不碰 GTL/GBL，算完自动清理辅助层。"
)


class GoldAreaWindow(BaseToolDialog):
    """沉镀金面积计算对话框：单次、当前 Step、只报一个总面积数字。"""

    def __init__(self, service: Any, context: Optional[GoldAreaContext] = None, parent: Optional[QWidget] = None) -> None:
        self._app = ensure_qt_app()
        context = context if context is not None else service.load_context()
        super().__init__("沉镀金面积计算", parent, version=module_version("gold_area"))
        self._service, self._context = service, context
        self._has_result, self._last_result_text = False, ""

        header, self.step_combo = self._build_header_card(
            "沉镀金面积计算", "阻焊开窗露铜", context.job, step=context.step, steps=context.steps,
            on_step_changed=self._on_step_changed, on_refresh=self._on_refresh,
        )
        vbox(header, (self._build_result_card(), 1), self._build_footer("计算面积", on_ok=self._on_compute),
             spacing=SPACING.md, margins=SPACING.md, parent=self)
        self.finish_tool(self._on_compute, 620, 320, min_w=580, min_h=280)
        self._on_compute() if self._context.ready else self._show_not_ready_state()

    def _build_result_card(self) -> QFrame:
        card, lay = make_card(self)
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.btn_copy = CopyButton("复制结果", card)
        self.btn_copy.setProperty("variant", "pill")
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._on_copy)
        lay.addLayout(hbox(make_label("露铜总面积", card, role="sectionTitle"), (self.help_badge, 0, Qt.AlignVCenter), None, (self.btn_copy, 0, Qt.AlignVCenter), spacing=6))
        self.area_value_label = make_label("—", card, selectable=True)
        self.area_unit_label = make_label("dm²", card, role="secondary")
        lay.addLayout(hbox((self.area_value_label, 0, Qt.AlignBottom), (self.area_unit_label, 0, Qt.AlignBottom), None, margins=(0, SPACING.xs, 0, 0)))
        self.area_sub_label = make_label("等待计算…", card, role="muted", wrap=True)
        self.step_hint_label = make_label("", card, wrap=True)
        lay.addWidget(self.area_sub_label)
        lay.addStretch(1)
        lay.addWidget(self.step_hint_label)
        self._refresh_hint()
        self._apply_theme_styles()
        return card

    def _apply_theme_styles(self) -> None:
        self.area_value_label.setStyleSheet(f"font-family:'{FONTS.mono}',monospace;font-size:40px;font-weight:700;color:{COLORS.brand_primary};background:transparent;border:none;")
        self.area_unit_label.setStyleSheet(f"font-size:{FONTS.section_size}px;font-weight:600;color:{COLORS.text_secondary};background:transparent;border:none;padding-bottom:8px;")

    def _refresh_hint(self) -> None:
        c, step = self._context, self.current_step()
        txt, tone, role = (
            (f"缺少必需层：{'、'.join(c.missing_layers)}，无法计算。", "danger", "") if c.missing_layers else
            (c.error_message, "danger", "") if c.error_message else
            ("未找到 PNL Step，按当前 Step 计算。", "warn", "") if not c.pnl_available else
            (f"当前按 {step} 计算（可切换至 PNL）", "", "secondary") if step.lower() != "pnl" else
            ("PNL · ct/cb 开窗（自动清理辅助层）", "", "muted")
        )
        self.step_hint_label.setText(txt)
        repolish(self.step_hint_label, bannerTone=tone, role=role)

    def _reset_display(self, text: str = "等待计算…") -> None:
        self._has_result, self._last_result_text = False, ""
        self.area_value_label.setText("—")
        self.area_sub_label.setText(text)
        hasattr(self, "btn_copy") and self.btn_copy.setEnabled(False)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        hasattr(self, "btn_copy") and self.btn_copy.setEnabled((not busy) and self._has_result)
        self.set_busy_footer(busy, "计算面积", "计算中…", (not busy) and bool(self.current_step()), text,
                             self.step_combo, self.btn_cancel, self.btn_refresh, default_busy_status="计算中…")

    def _show_not_ready_state(self) -> None:
        c = self._context
        if c.missing_layers:
            self._reset_display("请补齐必需层后点击「刷新」再计算")
            self.status_label.setText(f"缺少必需层：{'、'.join(c.missing_layers)}")
        elif c.error_message:
            self._reset_display("当前未就绪，请检查 Genesis 后点击「刷新」")
            self.status_label.setText(c.error_message.splitlines()[0])
        else:
            self._reset_display("等待计算…")

    _on_step_changed = lambda self, _s="": (not self._busy) and (self._refresh_hint(), (self._reset_display(f"{self.current_step()} 尚未计算"), self._on_compute()) if self._context.ready else self._show_not_ready_state())
    _on_refresh = lambda self: (not self._busy) and self.reload_step_context(
        None, "正在刷新上下文…", lambda ctx: (self._refresh_hint(), (self._reset_display(f"{self.current_step()} 尚未计算"), self._on_compute()) if ctx.ready else self._show_not_ready_state())
    )

    def _on_compute(self) -> None:
        if self._busy:
            return
        step = self.current_step()
        if not step or not self._context.job:
            self.status_label.setText("未取到有效料号或 Step")
            return
        req = GoldAreaRequest(job=self._context.job, step=step)

        def _on_ok(res: GoldAreaResult) -> None:
            self._set_busy(False, "")
            if not res.ok:
                self._reset_display("未取得结果")
                self.status_label.setText((res.message or "计算失败").splitlines()[0])
                self.show_error("计算失败", res.message or "沉镀金面积计算失败。")
                return
            mm_t, dm_t = format_area_pair(res.area_mm2)
            self.area_value_label.setText(dm_t)
            self.area_sub_label.setText(f"= {mm_t} mm²")
            self._has_result = True
            self._last_result_text = f"{self._context.job.upper()} {res.step} 沉镀金面积 {dm_t} dm²（{mm_t} mm²）"
            self.status_label.setText((res.message or "计算完成").splitlines()[0])
            if hasattr(self, "btn_copy"):
                self.btn_copy.setEnabled(True)

        self._set_busy(True, f"正在计算 {step} 沉镀金面积…")
        self.run_async(
            lambda: self._service.compute(req), on_success=_on_ok,
            on_error=lambda exc: (self._set_busy(False, "计算失败"), self._reset_display("未取得结果"), self.show_error("计算失败", str(exc))),
        )

    _on_copy = lambda self: self.btn_copy.copy(self._last_result_text) if self._last_result_text else None
    on_theme_changed = lambda self, _t: self._apply_theme_styles()
