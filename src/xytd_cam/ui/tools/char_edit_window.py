"""转圆点字前端窗体：紧凑参数设置 + 右上角置顶悬浮连续框选栏。"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
import weakref
from contextlib import suppress
from ctypes import wintypes
from dataclasses import replace
from typing import Any, Callable, Optional, Tuple

from PyQt5.QtCore import QEvent, QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..widgets.base_dialog import BaseToolDialog, SegmentedControl, StatusBanner, make_help_badge, repolish
from xytd_cam.contracts import CharEditContext, CharEditRequest, CharEditResult, CharSelectionInfo
from xytd_cam.core.rpc_bridge import RpcServiceProxy
from ..theme.liquid_theme import load_dock_prefs, save_dock_prefs
from ..theme.tokens import MOTION, SPACING, module_version
from ..widgets.window_utils import CollapsibleReveal, bring_to_front, ensure_qt_app

from .char_controls import (
    _lock_check, _MeasuredStrip, _mm_spin, _SelectionBar, _SelectionBarMixin, _TIPS,
)


__all__ = ["CharEditWindow"]

_PREFS_KEY = "char_edit_params"
_HEIGHT_RANGE = (0.05, 50.0)
_DOT_RANGE = (0.01, 5.0)
_SPACING_RANGE = (0.0, 50.0)
_VALID_DIRECTIONS = ("AUTO", "X", "Y")
_POLL_MS = 650
_BACKGROUND_POLL_MS = 350
_MOUSE_CHECK_MS = 8

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32")
    _user32.GetForegroundWindow.argtypes = ()
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    _user32.GetAsyncKeyState.restype = wintypes.SHORT


def _editor_button_down(editor: int) -> bool:
    # 仅在已核实的 Genesis 编辑窗位于前台时查询鼠标左键当前状态。
    return (sys.platform == "win32" and _user32.GetForegroundWindow() == editor
            and bool(_user32.GetAsyncKeyState(0x01) & 0x8000))


def _load_saved_params() -> Tuple[float, float, float, str]:
    defaults = (
        float(CharEditRequest.height),
        float(CharEditRequest.dot_diameter),
        float(CharEditRequest.spacing),
        str(CharEditRequest.direction),
    )
    raw = load_dock_prefs().get(_PREFS_KEY)
    if not isinstance(raw, dict):
        return defaults

    def _num(key: str, fallback: float, bounds: Tuple[float, float]) -> float:
        val = raw.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return fallback
        fval = float(val)
        return fval if bounds[0] <= fval <= bounds[1] else fallback

    raw_dir = str(raw.get("direction") or "").upper()
    direction = raw_dir if raw_dir in _VALID_DIRECTIONS else defaults[3]
    return (
        _num("height", defaults[0], _HEIGHT_RANGE),
        _num("dot_diameter", defaults[1], _DOT_RANGE),
        _num("spacing", defaults[2], _SPACING_RANGE),
        direction,
    )


class CharEditWindow(_SelectionBarMixin, BaseToolDialog):
    """转圆点字主窗体：参数配置 + 单次确定 / 右上角悬浮连续框选模式。"""

    _selection_ready = pyqtSignal(int, object)

    def __init__(
        self,
        service: Any,
        context: Optional[CharEditContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved = context if context is not None else service.load_context()
        super().__init__("字符编辑", parent, version=module_version("char_edit"))
        self._service = service
        self._context: CharEditContext = resolved
        self._selection_bar: Optional[_SelectionBar] = None
        self._done_count = 0
        self._poll_pending = False
        self._poll_again = False
        self._poll_epoch = 0
        self._poll_stopped = False
        self._last_token = ""
        self._display_token: Optional[str] = None
        self._build_layout()
        self._apply_selection(resolved.selection)
        self._selection_ready.connect(self._finish_poll, Qt.QueuedConnection)
        self._selection_timer = QTimer(self)
        self._selection_timer.timeout.connect(self._poll_selection)
        self._selection_timer.setInterval(_POLL_MS)
        self._dragging = False
        self._drag_started: float | None = None
        self._mouse_timer = QTimer(self)
        self._mouse_timer.setTimerType(Qt.PreciseTimer)
        self._mouse_timer.setInterval(_MOUSE_CHECK_MS)
        self._mouse_timer.timeout.connect(self._check_editor_mouse)
        self._app.applicationStateChanged.connect(self._on_application_state_changed)
        owner = weakref.ref(self)

        def stop_polling() -> None:
            window = owner()
            if window is not None:
                window._stop_polling()

        self._app.aboutToQuit.connect(stop_polling)
        self.destroyed.connect(stop_polling)
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        self.finalize_window(420, min_w=360, min_h=280, auto_height=True)
        self._compact_height = self.minimumHeight()
        # 三列输入框需同时容纳最大值、三位小数与微调箭头。
        self.setMinimumWidth(min(self.width(), max(self.minimumWidth(), self.minimumSizeHint().width())))

    def _subtitle_text(self, context: Optional[CharEditContext] = None) -> str:
        ctx = self._context if context is None else context
        work = (ctx.work_layer or "").strip() or "实时读取"
        return f"当前层 {work} · 已选 {ctx.selected_count} 项"

    def _update_header_subtitle(self, context: Optional[CharEditContext] = None) -> None:
        self._header_subtitle_label.setText(self._subtitle_text(context))
        self._header_subtitle_label.setVisible(True)

    def _save_current_params(self) -> None:
        save_dock_prefs({
            _PREFS_KEY: {
                "height": round(self.height_spin.value(), 3),
                "dot_diameter": round(self.dot_spin.value(), 3),
                "spacing": round(self.spacing_spin.value(), 3),
                "direction": self.current_direction(),
            },
        })

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.sm)

        header, self.step_combo = self._build_header_card(
            "字符编辑",
            self._subtitle_text(),
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
            stacked_context=True,
        )
        self.step_combo.setToolTip(self.step_combo.currentText())
        self.step_combo.currentTextChanged.connect(self.step_combo.setToolTip)
        root.addWidget(header)

        root.addWidget(self._build_character_card())

        self.feedback_banner = StatusBanner(self, "", "info")
        self._feedback_reveal = CollapsibleReveal(
            self.feedback_banner,
            self,
            enter_ms=MOTION.normal,
            exit_ms=MOTION.fast,
        )
        root.addWidget(self._feedback_reveal)

        result_banner = self._build_result_banner()
        self.btn_open_result.setVisible(False)
        root.addWidget(result_banner)

        footer = self._build_footer(
            "确定",
            cancel_text="关闭",
            on_ok=self._on_confirm,
            on_cancel=self._on_cancel,
        )
        root.addLayout(footer)

        for spin in (self.height_spin, self.dot_spin, self.spacing_spin):
            spin.valueChanged.connect(self._on_params_changed)
        self.direction_control.changed.connect(lambda _v: self._clear_banners())

    def _build_character_card(self) -> QFrame:
        init_h, init_d, init_s, init_dir = _load_saved_params()

        # 参数设置卡片
        card = QFrame(self)
        card.setProperty("card", True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(SPACING.md, SPACING.sm, SPACING.md, SPACING.sm)
        card_layout.setSpacing(SPACING.md)

        dimensions = QVBoxLayout()
        dimensions.setSpacing(SPACING.xs)
        heading = QHBoxLayout()
        heading.setSpacing(SPACING.xs)
        title = QLabel("参数设置", card)
        title.setProperty("role", "sectionTitle")
        heading.addWidget(title)
        heading.addWidget(make_help_badge("\n".join(_TIPS), card))
        heading.addStretch(1)
        self.lock_check = _lock_check(card)
        self.lock_check.toggled.connect(self._refresh_measurements)
        heading.addWidget(self.lock_check)
        dimensions.addLayout(heading)
        self.measured_strip = _MeasuredStrip(card)
        dimensions.addWidget(self.measured_strip)

        self.height_spin = _mm_spin(card, init_h, maximum=_HEIGHT_RANGE[1], minimum=_HEIGHT_RANGE[0])
        self.dot_spin = _mm_spin(card, init_d, maximum=_DOT_RANGE[1], minimum=_DOT_RANGE[0])
        self.spacing_spin = _mm_spin(card, init_s, maximum=_SPACING_RANGE[1], minimum=_SPACING_RANGE[0])
        fields = QGridLayout()
        fields.setSpacing(SPACING.xs)
        for column, (label, spin) in enumerate((
            ("字符高度 (mm)", self.height_spin),
            ("字符 D 码 (mm)", self.dot_spin),
            ("字符间距 (mm)", self.spacing_spin),
        )):
            key = QLabel(label, card)
            key.setProperty("role", "secondary")
            key.setBuddy(spin)
            fields.addWidget(key, 0, column)
            fields.addWidget(spin, 1, column)
            fields.setColumnStretch(column, 1)
        dimensions.addLayout(fields)
        card_layout.addLayout(dimensions)

        self.direction_control = SegmentedControl(
            (("自动", "AUTO"), ("X 横向", "X"), ("Y 纵向", "Y")),
            parent=card,
        )
        if init_dir != "AUTO":
            self.direction_control.setCurrentData(init_dir, animate=False)
        direction_row = QHBoxLayout()
        direction_row.setSpacing(SPACING.xs)
        direction_label = QLabel("字符方向", card)
        direction_label.setProperty("role", "secondary")
        direction_row.addWidget(direction_label)
        direction_row.addWidget(self.direction_control, 1)
        card_layout.addLayout(direction_row)

        self.btn_select = QPushButton("连续框选", card)
        self.btn_select.setAutoDefault(False)
        self.btn_select.setCursor(QCursor(Qt.PointingHandCursor))
        self.btn_select.setObjectName("charEditSelect")
        self.btn_select.setToolTip("隐藏主窗并弹出置顶悬浮栏，在 Genesis 中逐组框选文字")
        self.btn_select.clicked.connect(self._on_select)
        card_layout.addWidget(self.btn_select)

        return card

    def current_direction(self) -> str:
        return str(self.direction_control.currentData() or "AUTO").upper()

    def _on_params_changed(self, *_args) -> None:
        self._sync_params()
        self._clear_banners()

    def _sync_params(self) -> None:
        bar = self._selection_bar
        if bar is not None:
            for source, target in self._spin_pairs(bar):
                if source.value() != target.value():
                    with QSignalBlocker(target):
                        target.setValue(source.value())
            bar.set_active_preset(self.height_spin.value())
            bar.set_summary(self._params_summary())

    def _spin_pairs(self, bar: _SelectionBar):
        return (
            (self.height_spin, bar.height_spin),
            (self.dot_spin, bar.dot_spin),
            (self.spacing_spin, bar.spacing_spin),
        )

    def _refresh_measurements(self) -> None:
        locked = self.lock_check.isChecked()
        self.measured_strip.set_selection(self._context.selection, locked)
        bar = self._selection_bar
        if bar is not None:
            with QSignalBlocker(bar.lock_check):
                bar.lock_check.setChecked(locked)
            repolish(bar.lock_check, active="true" if locked else "false")
            bar.measured_strip.set_selection(self._context.selection, locked)

    def _stop_polling(self) -> None:
        if self._poll_stopped:
            return
        self._poll_stopped = True
        self._poll_epoch += 1
        self._poll_pending = False
        with suppress(RuntimeError):
            self._selection_timer.stop()
            self._mouse_timer.stop()

    def _sync_poll_timer(self) -> None:
        if self._poll_stopped or self._closed or QApplication.closingDown():
            return
        bar = self._selection_bar
        if self.isVisible() or (bar is not None and bar.isVisible()):
            if not self._selection_timer.isActive():
                self._selection_timer.start()
                if self._app.applicationState() != Qt.ApplicationActive:
                    self._mouse_timer.start()
        elif self._selection_timer.isActive():
            self._selection_timer.stop()
            self._mouse_timer.stop()
            self._dragging = False
            self._drag_started = None
            self._poll_epoch += 1

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_poll_timer()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._sync_poll_timer()

    def eventFilter(self, watched, event) -> bool:
        if watched is getattr(self, "_selection_bar", None) and event.type() in (QEvent.Show, QEvent.Hide):
            self._sync_poll_timer()
        return super().eventFilter(watched, event)

    def _on_application_state_changed(self, state) -> None:
        if self._poll_stopped:
            return
        # 操作 Genesis 时加快跟随，回到参数框后恢复常规频率。
        active = state == Qt.ApplicationActive
        self._selection_timer.setInterval(_POLL_MS if active else _BACKGROUND_POLL_MS)
        if not active and self._selection_timer.isActive():
            self._mouse_timer.start()
            return
        self._mouse_timer.stop()
        self._dragging = False
        self._drag_started = None
        self._request_fresh_selection()

    def _check_editor_mouse(self) -> None:
        editor = getattr(self._service, "selection_editor", None)
        down = isinstance(editor, int) and _editor_button_down(editor)
        if down and not self._dragging and not self._busy:
            prepare = getattr(self._service, "_prepare_selection_drag", None)
            if callable(prepare):
                self._drag_started = time.monotonic()
                threading.Thread(target=prepare, args=(editor, self._drag_started), daemon=True).start()
        released = self._dragging and not down
        self._dragging = down
        if released:
            self._request_fresh_selection()

    def _request_fresh_selection(self) -> None:
        if self._busy or not self._selection_timer.isActive():
            return
        # 松开鼠标或切回窗口时，尚未完成的读取可能对应上一次框选。
        self._selection_timer.start()
        if self._poll_pending:
            self._poll_again = True
        else:
            self._poll_selection()

    def _poll_selection(self) -> None:
        bar = self._selection_bar
        if self._closed or self._poll_stopped or self._busy or self._dragging or self._poll_pending or QApplication.closingDown():
            return
        if not self.isVisible() and not (bar and bar.isVisible()):
            return
        inspect = getattr(self._service, "inspect_selection", None)
        if not callable(inspect):
            return
        self._poll_pending = True
        started, self._drag_started = self._drag_started, None
        job, step, token = self._context.job, self.current_step(), self._last_token
        # Runner 与工作台均从首参 DTO 核验目标工单；本地服务保留字符串接口。
        target = CharEditRequest(job, step) if isinstance(self._service, RpcServiceProxy) else job
        epoch = self._poll_epoch
        owner = weakref.ref(self)

        # 后台测值不进入交互任务队列，避免周期性闪烁忙碌指示或阻止关闭。
        def _read() -> None:
            try:
                if started is not None:
                    info = inspect(target, step, token, drag_started=started)
                else:
                    info = inspect(target, step, token)
            except Exception:
                info = CharSelectionInfo(status="unsupported", message="无法读取选区，请核对当前编辑页")
            window = owner()
            if window is None or window._closed or window._poll_stopped:
                return
            if QApplication.closingDown():
                return
            with suppress(RuntimeError):  # 非模态窗口可能已由 Qt 销毁。
                window._selection_ready.emit(epoch, info)

        threading.Thread(target=_read, daemon=True).start()

    def _finish_poll(self, epoch: int, info: CharSelectionInfo) -> None:
        self._poll_pending = False
        again, self._poll_again = self._poll_again, False
        if self._closed or self._poll_stopped or self._busy or self._dragging:
            return
        if again:
            self._poll_selection()
            return
        if epoch != self._poll_epoch:
            return
        if isinstance(info, CharSelectionInfo) and info.changed:
            self._apply_selection(info)

    def _apply_selection(self, info: Optional[CharSelectionInfo]) -> None:
        if info is None:
            self._last_token = ""
            self._refresh_measurements()
            return
        if not info.changed:
            return
        self._last_token = info.selection_token
        # 执行后重新读取完整测值；同一选区不得冲掉刚提交的目标值。
        new_selection = self._display_token != info.selection_token
        if info.selection_token:
            self._display_token = info.selection_token
        self._context = replace(
            self._context, selection=info, work_layer=info.work_layer, selected_count=info.selected_count,
        )
        self._update_header_subtitle()
        if self._selection_bar is not None:
            self._selection_bar.set_work_layer(info.work_layer)
        if new_selection and info.status == "ok" and not self.lock_check.isChecked():
            for spin, value in (
                (self.height_spin, info.height), (self.dot_spin, info.dot_diameter), (self.spacing_spin, info.spacing),
            ):
                if value is not None:
                    with QSignalBlocker(spin):
                        spin.setValue(max(spin.minimum(), min(spin.maximum(), value)))
            self._sync_params()
        self._refresh_measurements()

    def _sync_window_min_height(self, reveal_height: int) -> None:
        layout = self.layout()
        spacing = layout.spacing() if layout is not None else SPACING.sm
        extra = (spacing + reveal_height) if reveal_height > 0 else 0
        self.setMinimumHeight(self._compact_height + extra)

    def _clear_banners(self, *_args) -> None:
        if self._result_reveal.isHidden() and self._feedback_reveal.isHidden():
            return
        was_compact = self.height() <= self.minimumHeight()
        self._result_reveal.set_revealed(False, animate=False)
        self._feedback_reveal.set_revealed(False, animate=False)
        self.feedback_banner.set_banner("info", "")
        self.setMinimumHeight(self._compact_height)
        if was_compact:
            self.resize(self.width(), self._compact_height)

    def _show_feedback(self, ok: bool, message: str) -> None:
        if ok:
            self._feedback_reveal.set_revealed(False, animate=False)
            self.feedback_banner.set_banner("info", "")
            self.show_result_banner(message, "")
            reveal = self._result_reveal
        else:
            self._result_reveal.set_revealed(False, animate=False)
            self.feedback_banner.set_banner("danger", message)
            if self._feedback_reveal.is_revealed():
                self._feedback_reveal.sync_height()
            else:
                self._feedback_reveal.set_revealed(True)
            reveal = self._feedback_reveal
        self._sync_window_min_height(reveal._full_h)

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        if busy:
            self._poll_epoch += 1
        self.set_busy_controls(
            busy,
            self.step_combo,
            getattr(self, "btn_refresh", None),
            self.height_spin,
            self.dot_spin,
            self.spacing_spin,
            self.lock_check,
            self.direction_control,
            self.btn_select,
            self.btn_cancel,
            self.btn_ok,
        )
        if self.btn_ok is not None:
            self.btn_ok.setText("处理中…" if busy else "确定")
        self._set_status(text or ("正在编辑字符…" if busy else ""))
        QApplication.processEvents()

    def _params_summary(self) -> str:
        direction_text = {"AUTO": "自动", "X": "X", "Y": "Y"}.get(
            self.current_direction(), self.current_direction(),
        )
        return (
            f"高度 {self.height_spin.value():.3f} mm · D码 {self.dot_spin.value():.3f} mm"
            f" · 间距 {self.spacing_spin.value():.3f} mm · 方向 {direction_text}"
        )

    def _sync_work_layer_display(self, work_layer: str) -> None:
        cleaned = (work_layer or "").strip()
        if cleaned and cleaned != self._context.work_layer:
            self._context = replace(self._context, work_layer=cleaned)
            self._update_header_subtitle()
        if self._selection_bar is not None:
            self._selection_bar.set_work_layer(self._context.work_layer)

    def _on_step_changed(self, _step: str = "") -> None:
        if self._busy:
            return
        self._reload_context(self.current_step())

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)

    def _reload_context(self, step: Optional[str]) -> None:
        self._clear_banners()
        previous = self._context.job, self._context.step

        def _loaded(context: CharEditContext) -> None:
            if previous != (context.job, context.step):
                self._display_token = None
            self._update_header_subtitle(context)
            self._apply_selection(context.selection)
            self.step_combo.setToolTip(self.step_combo.currentText())
            self._set_status(f"已刷新：{context.job}/{context.step}")

        self.reload_step_context(step, "正在刷新工单与选区状态…", _loaded)

    def _selection_exit_summary(self, count: int) -> str:
        return f"框选完成，共修正 {count} 组" if count else "已退出框选，未执行修正"

    def _on_select(self) -> None:
        """点「连续框选」后隐藏主窗体，弹出右上角置顶精密 HUD 悬浮栏。"""
        if self._busy:
            return
        self._clear_banners()
        bar = self._open_selection_bar(
            self._params_summary(),
            char_edit=True,
            work_layer=self._context.work_layer,
            on_execute=self._on_selection_execute,
            on_cancel=self._on_selection_cancel,
            status_message="已让位到 Genesis，请在图形上框选文字",
            quick_presets=(("0.6", 0.6), ("0.8", 0.8), ("1.0", 1.0)),
            preset_label="字高 (mm)",
            active_preset=self.height_spin.value(),
            on_preset_selected=self._on_hud_height_preset,
        )
        bar.installEventFilter(self)
        self._sync_poll_timer()
        self._sync_params()
        self._refresh_measurements()
        for main_spin, bar_spin in self._spin_pairs(bar):
            bar_spin.valueChanged.connect(main_spin.setValue)
        bar.lock_check.toggled.connect(self.lock_check.setChecked)

    def _on_hud_height_preset(self, value: object) -> None:
        try:
            height = float(value)
        except (TypeError, ValueError):
            return
        self.height_spin.setValue(height)
        if self._selection_bar is not None:
            self._selection_bar.set_summary(self._params_summary())

    def _on_selection_execute(self) -> None:
        """悬浮栏「执行修正」：连续框选模式，执行后不唤回主窗体。"""
        if self._busy:
            return
        bar = self._selection_bar
        if bar is None:
            return
        bar.set_summary(self._params_summary())
        bar.set_busy(True)
        self._run_char_edit(on_done=self._on_batch_done)

    def _on_batch_done(self, result: Optional[CharEditResult], error_text: str) -> None:
        bar = self._selection_bar
        if bar is None:
            return
        bar.set_busy(False)
        if result is not None and result.work_layer:
            self._sync_work_layer_display(result.work_layer)
        if result is not None and result.ok:
            self._done_count += 1
            layer_tip = f"层 {result.work_layer} · {result.processed_chars} 字"
            bar.set_done_count(self._done_count, f"{layer_tip}，可继续框选", is_error=False)
        else:
            raw = (result.message if result is not None else error_text) or "执行失败"
            bar.set_done_count(self._done_count, f"上组失败：{self._format_selection_error(raw)}", is_error=True)
        bring_to_front(bar, keep_on_top=True)

    def _on_selection_cancel(self) -> None:
        """悬浮栏「完成退出」：唤回主窗体并汇总已修正组数，不额外下发请求。"""
        if self._busy:
            return
        self._restore_from_selection(self._selection_exit_summary(self._done_count))

    def _cleanup_on_close(self) -> None:
        # BaseToolDialog.closeEvent 和 done 均在确认允许关闭后调用此钩子。
        self._stop_polling()
        self._close_selection_bar()
        super()._cleanup_on_close()

    def on_theme_changed(self, _theme: str) -> None:
        self.direction_control._sync_styles()
        self.direction_control.update()
        self.feedback_banner.refresh()
        self._refresh_selection_bar_theme()
        self._refresh_measurements()
        repolish(self.lock_check)
        repolish(self.measured_strip)
        if self._selection_bar is not None:
            repolish(self._selection_bar.measured_strip)

    def _run_char_edit(
        self,
        *,
        on_done: Optional[Callable[[Optional[CharEditResult], str], None]] = None,
    ) -> None:
        if self._busy:
            return
        step = self.current_step()
        req = CharEditRequest(
            job=self._context.job,
            step=step,
            work_layer=self._context.work_layer,
            height=self.height_spin.value(),
            dot_diameter=self.dot_spin.value(),
            spacing=self.spacing_spin.value(),
            direction=self.current_direction(),
            selected_count=self._context.selected_count,
        )
        self._clear_banners()
        self._set_busy(True, "正在编辑字符…")

        def _on_ok(result: CharEditResult) -> None:
            self._last_token = ""
            if result.ok:
                self._save_current_params()
            if result.work_layer:
                self._sync_work_layer_display(result.work_layer)
            self._set_busy(False)
            if on_done is not None:
                on_done(result, "")
            else:
                message = (result.message or "").strip() or ("转圆点字完成" if result.ok else "转圆点字失败。")
                self._show_feedback(result.ok, message)

        def _on_err(exc: Exception) -> None:
            self._last_token = ""
            detail = str(exc).strip() or exc.__class__.__name__
            self._set_busy(False)
            if on_done is not None:
                on_done(None, detail)
            else:
                self.show_error("字符编辑失败", detail)

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def _on_confirm(self) -> None:
        """主窗体「确定」：按当前参数执行单次转圆点字。"""
        self._run_char_edit()
