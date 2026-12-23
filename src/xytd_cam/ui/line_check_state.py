"""线宽线距同料号会话记忆与指标卡主题样式混入。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QFrame, QLabel, QPushButton

from .contracts import LineCheckResult
from .tokens import COLORS, FONTS, RADII


class _LineCheckStateMixin:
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
        limit_text = self.spacing_limit_input.text().strip() if hasattr(self, "spacing_limit_input") else ""
        self._progress["spacing_limit_text"] = limit_text
        result = self._last_result
        has_ok = result is not None and result.ok
        steps[step.casefold()] = {
            "step": step,
            "selected": self._selected_layers(),
            "spacing_limit_text": limit_text,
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
        saved_limit_text = ""
        if isinstance(entry, dict) and isinstance(entry.get("spacing_limit_text"), str):
            saved_limit_text = entry["spacing_limit_text"]
        elif isinstance(self._progress.get("spacing_limit_text"), str):
            saved_limit_text = self._progress["spacing_limit_text"]

        self._restoring_progress = True
        try:
            self.spacing_limit_input.setText(saved_limit_text)
            if not isinstance(entry, dict):
                self._sync_limit_controls()
                return False
            layers = self._context.layers
            saved_selected = entry.get("selected")
            if isinstance(saved_selected, (tuple, list)):
                restored = {name for name in saved_selected if name in layers}
                self._selected = restored if (restored or not saved_selected) else set(layers)
                self._rebuild_layer_list()
            result = entry.get("result")
            if not isinstance(result, LineCheckResult) or not result.ok or result.layers != self._selected_layers():
                self._sync_limit_controls()
                return False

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
            self._sync_limit_controls()
            stamp = f" {self._last_saved_at} " if self._last_saved_at else ""
            self.status_label.setText(f"已恢复{stamp}的扫描结果（如已改图，请点「重新扫描」）")
        finally:
            self._restoring_progress = False
        return True

    # ---------- 主题样式 ----------

    def _apply_limit_hint_style(self) -> None:
        role = self._limit_hint_label.property("role")
        color = COLORS.status_danger_fg if role == "danger" else COLORS.text_secondary
        self._limit_hint_label.setStyleSheet(
            f"color: {color}; font-size: {FONTS.small_size}px; background: transparent; border: none;"
        )

    def _style_stat_card(
        self,
        card: QFrame,
        title_lbl: QLabel,
        value_lbl: QLabel,
        unit_lbl: QLabel,
        count_lbl: QLabel,
        divider: QFrame,
        place_lbl: QLabel,
        locate_btn: QPushButton,
        tone: str,
    ) -> None:
        if tone == "danger":
            bg = COLORS.status_danger_bg
            val_fg = title_fg = unit_fg = cnt_fg = place_fg = COLORS.status_danger_fg
            div_color = COLORS.status_danger_border
            font_px = 24 if len(value_lbl.text()) > 4 else 28
        elif tone == "warn":
            bg = COLORS.status_warn_bg
            val_fg = title_fg = unit_fg = cnt_fg = place_fg = COLORS.status_warn_fg
            div_color = COLORS.status_warn_border
            font_px = 22 if len(value_lbl.text()) > 4 else 26
        else:
            bg = COLORS.bg_canvas
            val_fg = COLORS.brand_fg
            title_fg = COLORS.text_secondary
            unit_fg = COLORS.text_muted
            cnt_fg = COLORS.text_muted
            place_fg = COLORS.text_secondary
            div_color = COLORS.border
            font_px = 28
        card.setStyleSheet(
            f"QFrame#lineCheckStatCard {{ background-color: {bg}; border: none;"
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
        unit_lbl.setStyleSheet(
            f"font-family: '{FONTS.mono}', monospace; font-size: {FONTS.small_size}px; font-weight: 600;"
            f" color: {unit_fg}; padding-bottom: 4px; background: transparent; border: none;"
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
            f" border-bottom: 2px solid {COLORS.border_brand};"
            f" border-radius: {RADII.badge}px;"
            f" padding: 6px 8px 5px 8px;"
            f" color: {COLORS.brand_fg};"
            f" font-size: {FONTS.small_size}px;"
            f" font-weight: 600;"
            f" outline: none;"
            f"}}"
            f"QPushButton:hover {{"
            f" background-color: {COLORS.status_success_bg};"
            f" border-color: {COLORS.brand_primary};"
            f" border-bottom-color: {COLORS.brand_primary};"
            f" color: {COLORS.brand_fg};"
            f"}}"
            f"QPushButton:pressed {{"
            f" background-color: {COLORS.bg_selected};"
            f" border-bottom: 1px solid {COLORS.brand_primary};"
            f" padding-top: 7px; padding-bottom: 5px;"
            f"}}"
            f"QPushButton:disabled {{"
            f" background-color: {COLORS.bg_subtle};"
            f" border-color: {COLORS.border};"
            f" border-bottom: 1px solid {COLORS.border};"
            f" padding: 6px 8px;"
            f" color: {COLORS.text_muted};"
            f" font-weight: 500;"
            f"}}"
        )

    def _apply_theme_styles(self) -> None:
        for kind in ("width", "spacing", "annular"):
            self._style_stat_card(
                getattr(self, f"{kind}_card"),
                getattr(self, f"_{kind}_title"),
                getattr(self, f"{kind}_value"),
                getattr(self, f"_{kind}_unit"),
                getattr(self, f"{kind}_count"),
                getattr(self, f"_{kind}_divider"),
                getattr(self, f"{kind}_place"),
                getattr(self, f"btn_view_{kind}"),
                getattr(self, f"_{kind}_tone"),
            )
            badge = getattr(self, f"_{kind}_layer_badge")
            badge.style().unpolish(badge)
            badge.style().polish(badge)
        if hasattr(self, "_table_divider"):
            self._table_divider.setStyleSheet(f"background-color: {COLORS.border}; border: none;")
        if hasattr(self, "_limit_hint_label"):
            self._apply_limit_hint_style()
        self._detail_scroll.viewport().setStyleSheet("background: transparent;")
        self.detail_label.setStyleSheet(
            f"color: {COLORS.text_secondary}; font-size: {FONTS.small_size}px;"
            f" background: transparent; border: none;"
        )
