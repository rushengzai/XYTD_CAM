"""线宽线距检查前端窗体：勾选线路层与可选门禁 → 跑 DFM 信号层分析 → 报最小线宽/最小线距/最小孔环。"""

from __future__ import annotations

import logging
import os
import sys
import threading
from datetime import datetime
from time import perf_counter
from typing import Any, Dict, Optional, Set, Tuple

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QApplication, QShortcut, QWidget

from .base_dialog import BaseToolDialog
from xytd_cam.contracts import (
    LineCheckContext, LineCheckLocateRequest, LineCheckLocateResult, LineCheckRequest, LineCheckResult, LineFinding,
)
from .line_check_layout import _LineCheckLayout, _LineLayerRow
from .line_check_report import _KINDS, _LineCheckReport
from .tokens import module_version
from .window_utils import ensure_qt_app, shake_widget

__all__ = ["LineCheckContext", "LineCheckRequest", "LineCheckResult", "LineCheckWindow"]
logger = logging.getLogger(__name__)


class LineCleanupThread(threading.Thread):
    """在工作台退出和下一次打开线检时，只等待已启动的线检收尾。"""

    def run(self) -> None:
        try:
            super().run()
        except Exception:
            logging.getLogger(__name__).warning("线检收尾未确认完成：%s", self.name, exc_info=True)


def wait_for_line_cleanup() -> None:
    # 只在后台加载或 Qt 事件循环结束后调用，不能阻塞 closeEvent。
    for worker in threading.enumerate():
        if isinstance(worker, LineCleanupThread) and worker is not threading.current_thread():
            worker.join()


class LineCheckWindow(_LineCheckLayout, _LineCheckReport, BaseToolDialog):
    """线宽线距检查对话框：选层与可选门禁 → 检查 → 报最小值与明细。"""

    def __init__(
        self, service: Any, context: Optional[LineCheckContext] = None,
        parent: Optional[QWidget] = None, *, origin: bool = False,
        progress: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        self._tool_title = "原稿线宽线距" if origin else "单片线宽线距"
        self._tool_id = "analyze_width_spacing" if origin else "line_check"
        self._origin = bool(origin)
        super().__init__(self._tool_title, parent, version=module_version(self._tool_id))
        self._service, self._context, self._progress = service, resolved_context, progress
        self._restoring_progress, self._last_saved_at = False, ""
        # 只读检查，默认全选（与「删除重孔」相反：那里不可撤销才要求显式勾选）
        self._selected: Set[str] = set(resolved_context.layers)
        self._last_anchor_layer: Optional[str] = None
        self._rows: Dict[str, _LineLayerRow] = {}
        self._last_result: Optional[LineCheckResult] = None
        self._cached_results_target: Optional[Tuple[str, str]] = None
        self._located = self._auto_locate = self._detail_expanded = False
        self._ruler_layer, self._ruler_target = "", None
        self._spacing_tone = self._width_tone = self._annular_tone = "normal"

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        QShortcut(QKeySequence(Qt.Key_F3), self, activated=lambda: self._step_finding(1))
        QShortcut(QKeySequence("Shift+F3"), self, activated=lambda: self._step_finding(-1))
        # 加载窗可在较矮的副屏。预留与 finalize_window 相同的标题栏空间。
        screen_floor = min((int(s.availableGeometry().height() * 0.88) for s in self._app.screens()), default=520)
        self.finalize_window(1040, 768, min_w=880, min_h=min(520, screen_floor))
        self._fit_dynamic_content(self._limit_card, self.width_card, self.spacing_card, self.annular_card)
        self._apply_theme_styles()
        if not self._restore_progress():
            self._sync_limit_controls()
            self._refresh_summary()

    # ---------- 勾选 ----------

    def _visible_layer_names(self) -> Tuple[str, ...]:
        names = self._context.layers
        card = getattr(self, "_layer_card", None)
        if card is None or not getattr(card, "items", None):
            return names
        hidden = {key for key, item in card.items if item.isHidden()}
        return tuple(n for n in names if n.lower() not in hidden) if hidden else names

    def _on_toggle_layer(self, name: str) -> None:
        if self._busy:
            return
        select_target = name not in self._selected
        visible = self._visible_layer_names()
        targets: Tuple[str, ...] = (name,)
        if (
            (QApplication.keyboardModifiers() & Qt.ShiftModifier)
            and self._last_anchor_layer in visible
            and name in visible
        ):
            s_idx, e_idx = visible.index(self._last_anchor_layer), visible.index(name)
            low, high = (s_idx, e_idx) if s_idx <= e_idx else (e_idx, s_idx)
            targets = visible[low : high + 1]
        for layer_name in targets:
            (self._selected.add if select_target else self._selected.discard)(layer_name)
            row = self._rows.get(layer_name)
            if row is not None:
                row.set_checked(layer_name in self._selected)
        self._last_anchor_layer = name
        self._refresh_summary()
        self._save_progress()

    def _select_all(self) -> None:
        if self._busy:
            return
        self._selected = set(self._context.layers)
        self._last_anchor_layer = None
        for row in self._rows.values():
            row.set_checked(True)
        self._refresh_summary()
        self._save_progress()

    def _clear_selection(self) -> None:
        if self._busy:
            return
        self._selected.clear()
        self._last_anchor_layer = None
        for row in self._rows.values():
            row.set_checked(False)
        self._refresh_summary()
        self._save_progress()

    def _selected_layers(self) -> Tuple[str, ...]:
        return tuple(name for name in self._context.layers if name in self._selected)

    # ---------- 状态 ----------

    def _sync_ruler_button(self) -> None:
        has_ruler = bool(self._ruler_layer)
        self.btn_clear_ruler.setVisible(has_ruler)
        self.btn_clear_ruler.setEnabled((not self._busy) and has_ruler)

    def _release_ruler_async(self) -> None:
        ruler = self._ruler_layer
        target = self._ruler_target
        self._ruler_layer = ""
        self._ruler_target = None
        self._sync_ruler_button()
        if not ruler or target is None:
            return
        clear_fn = getattr(self._service, "clear_ruler", None)
        if not callable(clear_fn):
            return
        job, step = target

        LineCleanupThread(target=lambda: clear_fn(job, step, ruler), daemon=False,
                          name="xytd-line-ruler-cleanup").start()

    def _invalidate_results(self) -> None:
        self._release_ruler_async()
        self._cached_results_target = None
        self._located = False
        self._last_result = None
        self._last_saved_at = ""
        self._set_findings(None)
        self.btn_copy.setEnabled(False)
        if self.btn_ok is not None and not self._busy:
            self.btn_ok.setText(self._run_button_text(False))
        self.detail_label.setText("尚未检查")
        if hasattr(self, "_sync_summary_badges"):
            self._sync_summary_badges()
        self._spacing_tone = self._width_tone = self._annular_tone = "normal"
        prefixes = {"width": "最小线宽", "spacing": "最小线距", "annular": "最小孔环"}
        for kind in ("width", "spacing", "annular"):
            getattr(self, kind + "_value").setText("—")
            getattr(self, f"_{kind}_unit").hide()
            getattr(self, kind + "_count").setText("等待检查…")
            self._set_layer_badge(getattr(self, "_" + kind + "_layer_badge"), "")
            place = getattr(self, kind + "_place")
            place.setText(f"{prefixes[kind]}：等待检查…")
            place.setToolTip("")
            getattr(self, "btn_view_" + kind).setEnabled(False)
        self._sync_limit_controls()
        self._apply_theme_styles()

    def _refresh_summary(self) -> None:
        if self._last_result is not None and self._last_result.layers != self._selected_layers():
            self._invalidate_results()
        total = len(self._context.layers)
        selected = self._selected_layers()
        picked = len(selected)
        self.count_label.setText(f"已选 {picked} / {total} 层")
        if self.btn_ok is not None:
            self.btn_ok.setEnabled((not self._busy) and self._context.ready and picked > 0)
            self.btn_ok.setText(self._run_button_text(self._busy))
        if self._context.error_message:
            self.status_label.setText(self._context.error_message)
        elif not self._busy and self._last_result is None:
            empty_set = {name.lower() for name in self._context.empty_layers}
            selected_empty = tuple(name for name in selected if name.lower() in empty_set)
            if not picked:
                self.status_label.setText(f"请至少勾选一个线路层（共 {total} 层）")
            elif len(selected_empty) == picked:
                self.status_label.setText(f"所选线路层均为空层（{'、'.join(selected_empty)}），无图元可检查")
            elif selected_empty:
                self.status_label.setText(f"待检查 {picked} 个线路层（含空层：{'、'.join(selected_empty)}）")
            else:
                self.status_label.setText(f"待检查 {picked} 个线路层")

    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.set_busy_controls(
            busy,
            self._layer_card,
            self._limit_card,
            self.step_combo,
            self.btn_cancel,
            self.btn_refresh,
        )
        if self.btn_ok is not None:
            picked = len(self._selected_layers())
            self.btn_ok.setEnabled((not busy) and self._context.ready and picked > 0)
            self.btn_ok.setText(self._run_button_text(busy))
        self._results_scroll.setEnabled(not busy)
        self.btn_copy.setEnabled((not busy) and self._last_result is not None)
        self._sync_ruler_button()
        result = self._last_result
        for kind in ("width", "spacing", "annular"):
            place = getattr(result, f"{kind}_place") if result is not None else None
            getattr(self, f"btn_view_{kind}").setEnabled((not busy) and place is not None and place.ready)
        self.status_label.setText(text or ("检查中…" if busy else ""))
        if busy:  # 完成回调尚未登记结果或标尺，不能在此重入关窗事件。
            QApplication.processEvents()

    # ---------- 交互 ----------

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self._save_progress()
        self._reload_context(self._current_step(), restore_cache=True)

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None, restore_cache=False)

    def _reload_context(self, step: Optional[str], *, restore_cache: bool = False) -> None:
        previous_job = self._context.job
        self._invalidate_results()

        def _on_loaded(_context: LineCheckContext) -> None:
            if _context.job != previous_job:
                self._selected = set(_context.layers)
            if not _context.step and self.step_combo is not None:
                self.step_combo.blockSignals(True)
                self.step_combo.setCurrentIndex(-1)
                self.step_combo.blockSignals(False)
            self._rebuild_layer_list()
            if restore_cache and self._restore_progress():
                return
            self._sync_limit_controls()
            self._refresh_summary()
            self._save_progress()

        self.reload_step_context(step, "正在读取线路层…", _on_loaded)

    def _on_run(self) -> None:
        if self._busy or not self._context.ready:
            return
        clicked = perf_counter()
        layers = self._selected_layers()
        if not layers:
            self.status_label.setText("请至少勾选一个要检查的线路层。")
            self.layer_list.setFocus()
            shake_widget(self._layer_card)
            return
        limit_mm, valid, limit_error = self._parse_spacing_limit()
        if not valid:
            self._sync_limit_controls()
            self.status_label.setText(limit_error)
            self.spacing_limit_input.setFocus()
            shake_widget(self._limit_card)
            return
        step = self._current_step()
        request = LineCheckRequest(
            job=self._context.job,
            step=step,
            layers=layers,
            check_job=True,
            spacing_limit_mm=limit_mm,
        )
        self._invalidate_results()
        self._set_busy(True, f"正在检查 {len(layers)} 个线路层…")
        service_started = service_returned = clicked

        def _run() -> LineCheckResult:
            nonlocal service_started, service_returned
            service_started = perf_counter()
            try:
                return self._service.run(request)
            finally:
                service_returned = perf_counter()

        def _log_timing(received: float, status: str) -> None:
            # service_ms 含服务执行及可能的 RPC 往返，dispatch_ms 为回到主线程的排队时间。
            updated = perf_counter()
            logger.info(
                "线宽线距计时 tool=%s service=%s status=%s layers=%d service_ms=%.3f "
                "click_to_return_ms=%.3f dispatch_ms=%.3f ui_ms=%.3f total_ms=%.3f",
                self._tool_id,
                type(self._service).__name__,
                status,
                len(layers),
                (service_returned - service_started) * 1000,
                (received - clicked) * 1000,
                (received - service_returned) * 1000,
                (updated - received) * 1000,
                (updated - clicked) * 1000,
            )

        def _on_ok(result: LineCheckResult) -> None:
            received = perf_counter()
            self._last_result = result if result.ok else None
            self._set_busy(False, "")
            if not result.ok:
                self._cached_results_target = None
                self._save_progress(saved_at="")
                self.status_label.setText((result.message or "检查失败").splitlines()[0])
                _log_timing(received, "failed")
                self.show_error("线宽线距检查失败", result.message or "线宽线距检查失败。")
                return
            # 几何计算也能产生最小线距。只有可回放的原生测量需要在关窗时卸载。
            has_native = (
                any(f.place.ready and f.place.index > 0 for f in result.findings)
                or (result.annular_place.ready and result.annular_place.index > 0)
                or (result.pth2c_place.ready and result.pth2c_place.index > 0)
            )
            self._cached_results_target = (request.job, result.step or step) if has_native else None
            self._render_result(result)
            self._sync_limit_controls()
            self._save_progress(saved_at=datetime.now().strftime("%H:%M"))
            self.status_label.setText(self._build_status_summary(result))
            self.btn_copy.setEnabled(True)
            _log_timing(received, "ok")

        def _on_err(exc: Exception) -> None:
            received = perf_counter()
            self._last_result = None
            self._set_busy(False, "检查失败")
            self._save_progress(saved_at="")
            _log_timing(received, "error")
            self.show_error("线宽线距检查失败", str(exc))

        self.run_async(_run, on_success=_on_ok, on_error=_on_err)

    def _on_locate(self, kind: str, item: Optional[LineFinding] = None) -> None:
        """点「定位」：让 Genesis 图形窗口切到该线路层并缩放到那一处，直接看到具体位置。"""
        if self._busy or self._last_result is None:
            return
        result = self._last_result
        place = {
            "spacing": result.spacing_place,
            "width": result.width_place,
            "annular": result.annular_place,
            "pth2c": result.pth2c_place,
        }.get(kind, result.spacing_place)
        label = {
            "spacing": "最小线距",
            "width": "最小线宽",
            "annular": "最小孔环尺寸",
            "pth2c": "PTH to Copper",
        }.get(kind, "最小线距")
        if item:
            place, label = item.place, _KINDS[item.kind]
        if not place.ready:
            self.status_label.setText(f"没有可用的{label}位置，请重新跑一次检查。")
            return
        job = (place.job or self._context.job).strip()
        step = (place.step or result.step or self._current_step()).strip()
        existing_ruler = self._ruler_layer if self._ruler_target == (job, step) else ""
        request = LineCheckLocateRequest(
            kind, place, index=place.index, job=job, step=step,
            ruler_layer=existing_ruler, spacing_limit_mm=result.spacing_limit_mm,
        )
        self._set_busy(True, f"正在 Genesis 线路层显示{label}位置…")

        def _on_ok(located: LineCheckLocateResult) -> None:
            self._set_busy(False, "")
            if not located.ok:
                self.show_error("位置查看失败", located.message or "Genesis 定位失败。")
                return
            self._ruler_layer = (located.ruler_layer or "").strip()
            self._ruler_target = (job, step) if self._ruler_layer and job and step else None
            self._sync_ruler_button()
            if job and step:
                self._cached_results_target = (job, step)
                self._located = True
            self.status_label.setText(located.message or f"已显示{label}位置")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "定位失败")
            self.show_error("位置查看失败", str(exc))

        self.run_async(lambda: self._service.locate(request), on_success=_on_ok, on_error=_on_err)

    def _on_clear_ruler(self) -> None:
        if self._busy or not self._ruler_layer:
            return
        clear_fn = getattr(self._service, "clear_ruler", None)
        if not callable(clear_fn):
            self._ruler_layer = ""
            self._ruler_target = None
            self._sync_ruler_button()
            return
        job, step = self._ruler_target or (self._context.job, self._current_step())
        ruler = self._ruler_layer
        self._set_busy(True, f"正在清除虚拟标尺层 {ruler}…")

        def _on_ok(res: LineCheckLocateResult) -> None:
            self._set_busy(False, "")
            if not res.ok:
                self.show_error("清除标尺失败", res.message or "清除虚拟标尺失败。")
                return
            self._ruler_layer = ""
            self._ruler_target = None
            self._sync_ruler_button()
            self.status_label.setText(res.message or "已清除虚拟标尺")

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "清除标尺失败")
            self.show_error("清除标尺失败", str(exc))

        self.run_async(lambda: clear_fn(job, step, ruler), on_success=_on_ok, on_error=_on_err)

    def _release_cached_results(self) -> None:
        target = self._cached_results_target
        located = self._located
        ruler = self._ruler_layer
        ruler_target = self._ruler_target
        self._cached_results_target = None
        self._located = False
        self._ruler_layer = ""
        self._ruler_target = None
        self._sync_ruler_button()
        current = (self._context.job, self._current_step())
        if target is None or target != current:
            if ruler and ruler_target == current:
                clear_fn = getattr(self._service, "clear_ruler", None)
                if callable(clear_fn):
                    LineCleanupThread(
                        target=lambda: clear_fn(ruler_target[0], ruler_target[1], ruler),
                        daemon=False,
                        name="xytd-line-ruler-cleanup",
                    ).start()
            return
        close_fn = getattr(self._service, "close_results", None)
        if not callable(close_fn):
            return
        job, step = target

        def _worker() -> None:
            if ruler and ruler_target == target:
                close_fn(job, step, **({} if located else {"clear_markers": False}), ruler_layer=ruler)
            elif located:
                close_fn(job, step)
            else:
                close_fn(job, step, clear_markers=False)

        # 工作台可能随即退出。保持异步，让解释器等到 RPC 读取回执并执行 finally 清理。
        LineCleanupThread(target=_worker, daemon=False, name="xytd-line-check-cleanup").start()

    def hasHeightForWidth(self) -> bool:
        # 顶层高度不随宽度扩张。各卡片单独保证换行高度，明细走滚动区。
        return False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        wide = getattr(self, "_wide_layout_width", 0)
        if wide and event.size().width() >= wide:
            self._set_narrow_spacing(False)
        display = getattr(self, "_line_display", None)
        if display is not None and event.size().boundedTo(event.oldSize()) != event.size():
            display.schedule()
        if hasattr(self, "layer_list"):
            QTimer.singleShot(0, self.layer_list.doItemsLayout)

    def _cleanup_on_close(self) -> None:
        # 基类已确认窗口允许关闭，避免拒绝关闭时提前清理。
        self._save_progress()
        self._release_cached_results()
        super()._cleanup_on_close()

    def on_theme_changed(self, _theme: str) -> None:
        self._apply_theme_styles()
        for row in self._rows.values():
            row._refresh()
        self.layer_list.doItemsLayout()
        self._sync_limit_controls()
        self._refresh_summary()


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        from .preview import _PreviewLineCheckService

        LineCheckWindow(_PreviewLineCheckService()).show_modal()
