"""线宽线距同料号会话记忆与指标卡主题样式混入。"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple

from PyQt5.QtCore import QCoreApplication, QEvent, QTimer

from ..widgets.base_dialog import repolish
from xytd_cam.contracts import LineCheckResult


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
            repolish(self._limit_hint_label, role="danger")
            self._limit_hint_label.show()
        elif self._last_result is not None and not same_limit(limit, self._last_result.spacing_limit_mm):
            self._limit_hint_label.setText("门禁已调整，请点「重新扫描」按新门禁统计超限。")
            repolish(self._limit_hint_label, role="secondary")
            self._limit_hint_label.show()
        else:
            self._limit_hint_label.setText("")
            self._limit_hint_label.hide()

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

    def _style_auto_locate_btn(self) -> None:
        if hasattr(self, "_auto_locate_btn"):
            repolish(self._auto_locate_btn, active=self._auto_locate_btn.isChecked())

    def _apply_theme_styles(self) -> None:
        for kind in ("width", "spacing", "annular"):
            tone = getattr(self, f"_{kind}_tone")
            card = getattr(self, f"{kind}_card")
            value = getattr(self, f"{kind}_value")
            repolish(card, statTone=tone)
            # QFrame 仅在 StyleChange 时按新边框重新计算内容边距。
            QCoreApplication.sendEvent(card, QEvent(QEvent.StyleChange))
            # 父级属性变化不会使 Qt 自动重算子标签的选择器。
            repolish(value, compactValue=tone in ("danger", "warn") and len(value.text()) > 4)
            for name in (f"_{kind}_title", f"_{kind}_unit", f"{kind}_count", f"{kind}_place", f"_{kind}_layer_badge"):
                repolish(getattr(self, name))
        self._style_auto_locate_btn()
        self._sync_detail_toggle_visual()
