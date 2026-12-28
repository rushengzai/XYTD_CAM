"""对齐模板框与模板文字联动窗体（视差标尺图 + 高度对齐 + 父子折叠规格文字 + 顶边打散）。"""

from __future__ import annotations

import os
import sys
from typing import Any, Optional

from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog, StatusBanner, repolish
from .contracts import (
    AlignFrameContext,
    AlignFrameLine,
    AlignFrameRequest,
    AlignFrameResult,
)
from .liquid_theme import get_theme_manager
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import CollapsibleReveal, ensure_qt_app

from .align_frame_diagram import _AlignHeightDiagram, format_spec_preview
from .align_frame_layout import _AlignFrameLayout


__all__ = [
    "AlignFrameContext",
    "AlignFrameLine",
    "AlignFrameRequest",
    "AlignFrameResult",
    "AlignFrameWindow",
    "format_spec_preview",
]

class AlignFrameWindow(_AlignFrameLayout, BaseToolDialog):
    """模板框高度对齐、底边规格文字自动填入与顶边文字打散联动确认弹窗。"""

    def __init__(
        self,
        service: Any,
        context: Optional[AlignFrameContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("对齐模板框", parent, version=module_version("align_frame"))
        self._service = service
        self._context = resolved_context
        self._reloading = False
        self._initialized = False
        self._compact_before_toggle = False
        self.step_combo = None
        self._notice_banner: Optional[StatusBanner] = None
        self._diagram: Optional[_AlignHeightDiagram] = None
        self._delta_x_lbl: Optional[QLabel] = None
        self._delta_y_lbl: Optional[QLabel] = None
        self._kpi_divider: Optional[QFrame] = None
        self._text_card: Optional[QFrame] = None
        self._spec_group_box: Optional[QFrame] = None
        self._spec_detail_box: Optional[QWidget] = None
        self._spec_detail_reveal: Optional[CollapsibleReveal] = None
        self._spec_divider: Optional[QFrame] = None
        self._has_spec_layers = bool(resolved_context.spec_text_layers)
        self._has_break_layers = bool(resolved_context.break_text_layers)
        self._base_ready = resolved_context.ready and (not resolved_context.error_message)

        self._build_layout()
        self._refresh_text_preview()
        self._update_action_state()
        self.bind_standard_shortcuts(
            on_confirm=self._on_confirm,
            on_cancel=self._on_cancel,
        )
        self.finalize_window(600, min_w=540, auto_height=True)
        self._initialized = True

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "对齐模板框",
            "宽 · 高 · 规格 · 打散",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        self._body_host = QWidget(self)
        self._body_layout = QVBoxLayout(self._body_host)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(SPACING.md)
        root.addWidget(self._body_host)

        result_banner = self._build_result_banner()
        self.btn_open_result.setVisible(False)
        root.addWidget(result_banner)

        root.addLayout(
            self._build_footer(
                "确认执行",
                cancel_text="取消",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
                show_ok=True,
            )
        )
        self._rebuild_body()

    def _clear_body_widgets(self) -> None:
        theme_signal = get_theme_manager().theme_changed
        while self._body_layout.count():
            item = self._body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 销毁前安全断开动态子控件的主题订阅，避免排队析构期间触发回调
                for child in (widget, *widget.findChildren(QWidget)):
                    for slot_name in ("refresh", "_on_theme_changed"):
                        slot = getattr(child, slot_name, None)
                        if callable(slot):
                            try:
                                theme_signal.disconnect(slot)
                            except (TypeError, RuntimeError):
                                pass
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_body(self) -> None:
        self._clear_body_widgets()
        for attr in ("spec_toggle", "pcs_spin", "spec_preview_lbl", "break_toggle"):
            if hasattr(self, attr):
                delattr(self, attr)
        self._notice_banner = None
        self._diagram = None
        self._delta_x_lbl = None
        self._delta_y_lbl = None
        self._kpi_divider = None
        self._text_card = None
        self._spec_group_box = None
        self._spec_detail_box = None
        self._spec_detail_reveal = None
        self._spec_divider = None

        self._has_spec_layers = bool(self._context.spec_text_layers)
        self._has_break_layers = bool(self._context.break_text_layers)
        self._base_ready = self._context.ready and (not self._context.error_message)

        # 状态横幅置于顶栏正下方（_body_layout 第一项），避免“下方勾选”方位倒置
        banner = self._build_notice_banner()
        if banner is not None:
            self._notice_banner = banner
            self._body_layout.addWidget(banner)
            if self.isVisible():
                banner.show()

        summary_card = self._build_summary_card()
        self._body_layout.addWidget(summary_card)
        if self.isVisible():
            summary_card.show()
        if self._base_ready:
            self._text_card = self._build_text_card()
            self._body_layout.addWidget(self._text_card)
            if self.isVisible():
                self._text_card.show()

        if self.btn_ok is not None:
            self.btn_ok.setVisible(self._base_ready)
        self.btn_cancel.setText("关闭" if not self._base_ready else "取消")
        self._refresh_text_preview()
        self._apply_dynamic_styles()
        self._update_action_state()

    def _sync_window_height(self, *, shrink_if_compact: bool = False) -> None:
        if not self._initialized:
            return
        screen = QApplication.primaryScreen()
        max_h = max(320, int(screen.availableGeometry().height() * 0.88)) if screen is not None else 720
        cur_w = max(self.width(), self.minimumWidth())
        self.setMinimumHeight(0)
        for widget in (self._spec_group_box, self._text_card, self._body_host, self):
            if widget is not None and widget.layout() is not None:
                widget.layout().invalidate()
                widget.layout().activate()
        layout = self.layout()
        if layout is not None and layout.hasHeightForWidth():
            hint_h = layout.totalHeightForWidth(cur_w)
        else:
            hint_h = max(self.sizeHint().height(), self.minimumSizeHint().height())
        target_h = min(max(hint_h, self.minimumSizeHint().height()), max_h)
        self.setMinimumHeight(target_h)
        if shrink_if_compact and target_h < self.height():
            self.resize(self.width(), target_h)

    def _on_spec_reveal_progress(self, _progress: float) -> None:
        if self._initialized:
            self._sync_window_height(shrink_if_compact=self._compact_before_toggle)

    def _clear_result_banner(self) -> None:
        if hasattr(self, "_result_reveal") and self._result_reveal.is_revealed():
            was_compact = self.height() <= self.minimumHeight() + 4
            self.hide_result_banner()
            self._sync_window_height(shrink_if_compact=was_compact)

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._reloading:
            return
        self._clear_result_banner()
        self._reloading = True
        self._set_busy(True, f"正在检测 {step or self._context.step}…")

        def _read() -> AlignFrameContext:
            ctx = self._service.load_context(step) if step else self._service.load_context()
            if step and ctx.ready and ctx.step.casefold() != step.casefold():
                raise RuntimeError(f"请求 {step}，实际返回 {ctx.step}。")
            return ctx

        def _loaded(new_ctx: AlignFrameContext, detail: str = "") -> None:
            if not new_ctx.steps and self._context.steps:
                from dataclasses import replace
                new_ctx = replace(new_ctx, steps=self._context.steps)
            self._context = new_ctx
            if new_ctx.job:
                self.update_header_job(new_ctx.job)
            self.sync_step_combo(self.step_combo, new_ctx.steps, new_ctx.step)
            self._rebuild_body()
            self._sync_window_height()
            self._reloading = False
            self._set_busy(False, detail)

        def _on_err(exc: Exception) -> None:
            _loaded(AlignFrameContext(self._context.job, step or self._context.step,
                                      error_message="未能读取 Step，板框和图层尚未确认，请刷新后重试。"), str(exc))

        self.run_async(_read, on_success=_loaded, on_error=_on_err)

    def _on_refresh(self) -> None:
        self._reload_context(None)

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or self._reloading or not clean or clean == self._context.step:
            return
        self._reload_context(clean)

    def _apply_dynamic_styles(self) -> None:
        has_error = bool(self._context.error_message) or self._context.profile_height <= 0 or self._context.template_height <= 0
        all_aligned = (not has_error) and self._context.already_aligned

        def _style_axis(lbl: Optional[QLabel], delta: float) -> None:
            if lbl is None:
                return
            if has_error:
                color, role, weight = COLORS.status_danger_fg, "pageTitle", 700
            elif abs(delta) >= 0.01:
                color = COLORS.brand_fg if delta > 0 else COLORS.accent_copper
                role, weight = "pageTitle", 700
            else:
                color = COLORS.brand_fg if all_aligned else COLORS.text_secondary
                role, weight = "mono", 600
            repolish(lbl, role=role)
            lbl.setStyleSheet(
                f"color: {color}; font-family: '{FONTS.mono}', '{FONTS.ui}';"
                f"font-weight: {weight}; background: transparent;"
            )

        _style_axis(self._delta_x_lbl, self._context.delta_x)
        _style_axis(self._delta_y_lbl, self._context.delta_y)

        if self._kpi_divider is not None:
            self._kpi_divider.setStyleSheet(f"background-color: {COLORS.border}; border: none;")

        active = self._want_spec()
        if self._spec_group_box is not None:
            bg_c = COLORS.bg_selected if active else COLORS.bg_canvas
            self._spec_group_box.setStyleSheet(
                f"QFrame#specGroupBox {{ background-color: {bg_c};"
                f"border: none; border-radius: {RADII.control}px; }}"
            )

        if self._spec_divider is not None:
            self._spec_divider.setStyleSheet(f"background-color: {COLORS.border}; border: none;")

        if hasattr(self, "spec_preview_lbl"):
            fg_c = COLORS.brand_fg if active else COLORS.text_muted
            bd_c = COLORS.border_brand if active else COLORS.border
            self.spec_preview_lbl.setStyleSheet(
                f"font-weight: 600; color: {fg_c}; background-color: {COLORS.bg_surface};"
                f"border: 1px dashed {bd_c}; border-radius: {RADII.badge}px; padding: 6px 10px;"
            )

        if self._diagram is not None:
            self._diagram.update()

    def on_theme_changed(self, _theme: str = "") -> None:
        self._apply_dynamic_styles()
        if self._notice_banner is not None:
            self._notice_banner.refresh()

    def _want_spec(self) -> bool:
        return hasattr(self, "spec_toggle") and self._has_spec_layers and self.spec_toggle.is_checked()

    def _want_break(self) -> bool:
        return hasattr(self, "break_toggle") and self._has_break_layers and self.break_toggle.is_checked()

    def _want_align(self) -> bool:
        return self._base_ready and (not self._context.already_aligned)

    def _can_run(self) -> bool:
        if not self._base_ready or self._busy or self.current_step() != self._context.step:
            return False
        return self._want_align() or self._want_spec() or self._want_break()

    def _ok_button_label(self) -> str:
        align = self._want_align()
        spec = self._want_spec()
        brk = self._want_break()
        if align and (spec or brk):
            return "确认对齐并处理文字"
        if align:
            return "确认对齐模板框"
        if spec and brk:
            return "更新文字并打散"
        if spec:
            return "更新规格文字"
        if brk:
            return "打散顶边文字"
        return "无需执行"

    def _on_option_changed(self) -> None:
        self._clear_result_banner()
        self._refresh_text_preview()
        self._update_action_state()

    def _refresh_text_preview(self) -> None:
        if not hasattr(self, "pcs_spin"):
            return
        active = self._want_spec()
        self.pcs_spin.setEnabled(active and not self._busy)
        if active:
            text = format_spec_preview(
                self._context.profile_width,
                self._context.profile_height,
                int(self.pcs_spin.value()),
                self._context.current_spec_sample,
            )
            self.spec_preview_lbl.setText(f"将写入：{text}")
        else:
            self.spec_preview_lbl.setText("已关闭规格文字更新" if self._has_spec_layers else "当前板层无 PCS/PNL 文字")

        self._apply_dynamic_styles()
        if self._spec_detail_reveal is not None:
            if not self._initialized:
                self._spec_detail_reveal.set_revealed(active, animate=False)
            elif active != self._spec_detail_reveal.is_revealed():
                self._compact_before_toggle = self.height() <= self.minimumHeight() + 4
                self._spec_detail_reveal.set_revealed(active, animate=self.isVisible())
            elif active:
                self._spec_detail_reveal.sync_height()
                self._sync_window_height()
        elif self._spec_detail_box is not None:
            prev_visible = self._spec_detail_box.isVisible()
            self._spec_detail_box.setVisible(active)
            if self._initialized and prev_visible != active:
                self._sync_window_height()

    def _update_action_state(self) -> None:
        can = self._can_run()
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(can)
            self.btn_ok.setText(self._ok_button_label())
        if self._context.error_message:
            self.status_label.setText("检查未通过，无法执行")
        elif not can:
            self.status_label.setText("当前无需执行任何操作")
        else:
            self.status_label.setText("")

    def _build_request(self) -> AlignFrameRequest:
        pcs = int(self.pcs_spin.value()) if hasattr(self, "pcs_spin") else self._context.detected_pcs
        return AlignFrameRequest(
            job=self._context.job,
            step=self._context.step,
            frame_layer=self._context.frame_layer,
            update_spec_text=self._want_spec(),
            pcs_count=pcs,
            break_top_text=self._want_break(),
        )

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        if hasattr(self, "spec_toggle"):
            self.spec_toggle.set_enabled((not busy) and self._has_spec_layers)
        if hasattr(self, "break_toggle"):
            self.break_toggle.set_enabled((not busy) and self._has_break_layers)
        if hasattr(self, "pcs_spin"):
            self.pcs_spin.setEnabled((not busy) and self._want_spec())
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(self._can_run())
            self.btn_ok.setText("执行中…" if busy else self._ok_button_label())
        self.btn_cancel.setEnabled(not busy)
        self.status_label.setText(text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_confirm(self) -> None:
        if not self._can_run():
            return
        self._clear_result_banner()
        req = self._build_request()
        self._set_busy(True, "正在对齐模板框并处理文字…")

        def _on_ok(result: AlignFrameResult) -> None:
            if not result.ok:
                self._set_busy(False, result.message or "执行失败")
                self.show_error("执行失败", result.message or "对齐模板框失败。")
                return
            msg = (result.message or "对齐模板框完成").strip()
            self._set_busy(False, "")
            self.btn_cancel.setText("关闭")
            self.show_result_banner(msg, "")
            self._sync_window_height()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewAlignFrameService

        mode_arg = "grow"
        for candidate in ("widen", "widen_only", "shrink", "aligned", "missing"):
            if f"--{candidate}" in sys.argv:
                mode_arg = candidate
                break
        AlignFrameWindow(_PreviewAlignFrameService(mode_arg)).show_modal()
