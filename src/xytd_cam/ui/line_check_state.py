"""线宽线距同料号会话记忆与指标卡主题样式混入。"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QFrame, QLabel, QPushButton

from .base_dialog import repolish
from .contracts import LineCheckResult
from .tokens import COLORS, FONTS, RADII


def format_limit_mm(value: float) -> str:
    """将门禁毫米数格式化为至少 3 位小数、不截断有效精度。"""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    whole, dot, frac = text.partition(".")
    return f"{whole}.000" if not dot else f"{whole}.{frac.ljust(3, '0')}"


def parse_spacing_limit_text(raw: str) -> Tuple[Optional[float], bool, str]:
    """解析线距门禁输入框文本，返回 (值或None, 是否合法, 错误文案)。"""
    text = (raw or "").strip()
    if not text:
        return None, True, ""
    try:
        value = float(text)
    except ValueError:
        return None, False, "线距门禁须为有效数字（单位 mm），或留空表示不设门禁。"
    if not math.isfinite(value) or not (0.0 < value <= 10.0):
        return None, False, "线距门禁须为大于 0 且不超过 10 mm 的有效数值。"
    return value, True, ""


def same_limit(a: Optional[float], b: Optional[float]) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= 1e-9


class _LineCheckStateMixin:
    # ---------- 门禁输入状态 ----------

    def _parse_spacing_limit(self) -> Tuple[Optional[float], bool, str]:
        return parse_spacing_limit_text(self.spacing_limit_input.text())

    def _sync_limit_controls(self) -> None:
        limit, valid, error = self._parse_spacing_limit()
        if not valid:
            repolish(self.spacing_limit_input, invalid="true")
            self.limit_state_badge.setText("格式无效")
            repolish(self.limit_state_badge, badge="danger")
        elif limit is None:
            repolish(self.spacing_limit_input, invalid="false")
            self.limit_state_badge.setText("未启用")
            repolish(self.limit_state_badge, badge="monoNeutral")
        else:
            repolish(self.spacing_limit_input, invalid="false")
            self.limit_state_badge.setText(f"< {format_limit_mm(limit)} mm")
            repolish(self.limit_state_badge, badge="brand")
        for preset_val, btn in getattr(self, "_limit_preset_btns", ()):
            p_limit = float(preset_val) if preset_val else None
            repolish(btn, active="true" if (valid and same_limit(limit, p_limit)) else "false")
        if not valid:
            self._limit_hint_label.setText(error)
            self._limit_hint_label.setProperty("role", "danger")
            self._limit_hint_label.show()
        elif self._last_result is not None and not same_limit(limit, self._last_result.spacing_limit_mm):
            self._limit_hint_label.setText("门禁已调整，请点「重新扫描」按新门禁统计超限。")
            self._limit_hint_label.setProperty("role", "secondary")
            self._limit_hint_label.show()
        else:
            self._limit_hint_label.setText("")
            self._limit_hint_label.hide()
        self._apply_limit_hint_style()

    def _apply_limit_preset(self, value: str) -> None:
        if self._busy:
            return
        self.spacing_limit_input.setText(value)

    def _on_limit_text_changed(self, _text: str = "") -> None:
        self._sync_limit_controls()
        if not self._restoring_progress:
            self._save_progress()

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
            bg, border_c = COLORS.status_danger_bg, COLORS.status_danger_border
            val_fg = title_fg = unit_fg = cnt_fg = place_fg = COLORS.status_danger_fg
            div_color = COLORS.status_danger_border
            font_px = 20 if len(value_lbl.text()) > 4 else 24
        elif tone == "warn":
            bg, border_c = COLORS.status_warn_bg, COLORS.status_warn_border
            val_fg = title_fg = unit_fg = cnt_fg = place_fg = COLORS.status_warn_fg
            div_color = COLORS.status_warn_border
            font_px = 20 if len(value_lbl.text()) > 4 else 24
        else:
            bg, border_c = COLORS.bg_canvas, COLORS.rule_border
            val_fg = COLORS.brand_fg
            title_fg = COLORS.text_secondary
            unit_fg = cnt_fg = COLORS.text_muted
            place_fg = COLORS.text_secondary
            div_color = COLORS.border
            font_px = 24
        card.setStyleSheet(
            f"QFrame#lineCheckStatCard {{ background-color: {bg}; border: 1px solid {border_c};"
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
            f" color: {unit_fg}; padding-bottom: 3px; background: transparent; border: none;"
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
            f" background-color: {COLORS.bg_selected}; border: 1px solid {COLORS.border_brand};"
            f" border-radius: {RADII.badge}px; padding: 5px 8px;"
            f" color: {COLORS.brand_fg}; font-size: {FONTS.small_size}px; font-weight: 600;"
            f"}}"
            f"QPushButton:hover {{ background-color: {COLORS.bg_hover}; border-color: {COLORS.brand_primary}; }}"
            f"QPushButton:pressed {{ background-color: {COLORS.bg_selected}; border-color: {COLORS.brand_primary}; }}"
            f"QPushButton:focus {{ border: 2px solid {COLORS.brand_primary}; padding: 4px 7px; }}"
            f"QPushButton:disabled {{"
            f" background-color: {COLORS.bg_subtle}; border: 1px solid {COLORS.border};"
            f" padding: 5px 8px; color: {COLORS.text_muted}; font-weight: 500;"
            f"}}"
        )

    def _style_auto_locate_btn(self) -> None:
        if not hasattr(self, "_auto_locate_btn"):
            return
        active = bool(self._auto_locate_btn.isChecked())
        if active:
            self._auto_locate_btn.setStyleSheet(
                f"QPushButton {{ background-color: {COLORS.bg_selected}; border: 1px solid {COLORS.brand_primary};"
                f" border-radius: {RADII.badge}px; padding: 3px 8px; color: {COLORS.brand_fg}; font-weight: 600; }}"
            )
        else:
            self._auto_locate_btn.setStyleSheet("")

    def _apply_theme_styles(self) -> None:
        for kind in ("width", "spacing", "annular"):
            self._style_stat_card(
                getattr(self, f"{kind}_card"),
                getattr(self, f"_{kind}_title"),
                getattr(self, f"_{kind}_value") if hasattr(self, f"_{kind}_value") else getattr(self, f"{kind}_value"),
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
        for div_attr in ("_table_divider", "_pth_divider"):
            div = getattr(self, div_attr, None)
            if div is not None:
                div.setStyleSheet(f"background-color: {COLORS.border}; border: none;")
        if hasattr(self, "_badge_short"):
            self._badge_short.setStyleSheet(
                f"QPushButton {{ background-color: {COLORS.status_danger_bg}; border: 1px solid {COLORS.status_danger_border};"
                f" border-radius: {RADII.badge}px; padding: 2px 8px; color: {COLORS.status_danger_fg}; font-weight: 600; }}"
                f"QPushButton:hover {{ border-color: {COLORS.status_danger_fg}; }}"
            )
        if hasattr(self, "_badge_limit"):
            self._badge_limit.setStyleSheet(
                f"QPushButton {{ background-color: {COLORS.status_warn_bg}; border: 1px solid {COLORS.status_warn_border};"
                f" border-radius: {RADII.badge}px; padding: 2px 8px; color: {COLORS.status_warn_fg}; font-weight: 600; }}"
                f"QPushButton:hover {{ border-color: {COLORS.status_warn_fg}; }}"
            )
        self._style_auto_locate_btn()
        if hasattr(self, "_sync_detail_toggle_visual"):
            self._sync_detail_toggle_visual()
        if hasattr(self, "_limit_hint_label"):
            self._apply_limit_hint_style()
        self._detail_scroll.viewport().setStyleSheet("background: transparent;")
        self.detail_label.setStyleSheet(
            f"color: {COLORS.text_secondary}; font-size: {FONTS.small_size}px;"
            f" background: transparent; border: none;"
        )
