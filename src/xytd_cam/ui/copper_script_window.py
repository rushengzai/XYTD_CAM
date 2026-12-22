"""单片处理铜皮/DFM 八工具共享前端窗体。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.modules.copper_common import MODE_PARTIAL, MODE_WHOLE, TOOL_DEFS, pool_label
from .base_dialog import (
    LayerSelectionDialog,
    LayerSelectCard,
    LayerSelectRow,
    SegmentedControl,
    ToggleOptionRow,
    make_layer_type_badge,
    repolish,
)
from .char_controls import _SelectionBar, _SelectionBarMixin
from .contracts import (
    DEFAULT_CHAMFER_RADIUS,
    DEFAULT_GAP_SIZE,
    DEFAULT_GRID_SPACING,
    DEFAULT_GRID_WIDTH,
    DEFAULT_HOLE_THRESHOLD,
    DEFAULT_SMOOTH_MODE,
    DEFAULT_SUFFIX,
    DEFAULT_TEARDROP_COPPER,
    DEFAULT_TEARDROP_HOLE,
    CopperContext,
    CopperRequest,
    CopperResult,
    LayerMeta,
)
from .tokens import FONTS, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app

from .copper_script_layout import (
    COPPER_WINDOW_DEFS, _CopperLayerRow, _CopperScriptLayout, _EMPTY_TEXT, _MODE_LABELS, _SIDE_BADGES,
    _SMOOTH_OPTIONS, _SUBTITLES, _WINDOW_TEXT,
)


__all__ = ["CopperScriptWindow", "COPPER_WINDOW_DEFS"]

class CopperScriptWindow(_SelectionBarMixin, _CopperScriptLayout, LayerSelectionDialog):
    """单片处理铜皮/DFM 共享弹窗：左卡选层 + 右卡参数 + 底栏异步执行反馈。"""

    def __init__(
        self,
        service: Any,
        context: Optional[CopperContext] = None,
        parent: Optional[QWidget] = None,
        *,
        tool_id: str = "",
    ) -> None:
        resolved_tool_id = (tool_id or getattr(service, "action", "") or "").strip()
        if resolved_tool_id not in COPPER_WINDOW_DEFS:
            raise ValueError(f"未知的铜皮/DFM 工具标识：{resolved_tool_id!r}")

        self._app = ensure_qt_app()
        self.tool_id = resolved_tool_id
        self.action = resolved_tool_id
        self._spec = COPPER_WINDOW_DEFS[resolved_tool_id]
        self._service = service
        self._context: CopperContext = context if context is not None else service.load_context()

        super().__init__(self._spec["title"], parent, version=module_version(resolved_tool_id))

        self._param_controls: List[QWidget] = []

        self.suffix_edit: Optional[QLineEdit] = None
        self.outline_toggle: Optional[ToggleOptionRow] = None
        self.mode_control: Optional[SegmentedControl] = None
        self.partial_hint_box: Optional[QFrame] = None
        self.partial_hint_label: Optional[QLabel] = None
        self.partial_select_button: Optional[QPushButton] = None
        self.grid_width_edit: Optional[QLineEdit] = None
        self.grid_spacing_edit: Optional[QLineEdit] = None
        self.hole_threshold_edit: Optional[QLineEdit] = None
        self.gap_size_edit: Optional[QLineEdit] = None
        self.tear_copper_edit: Optional[QLineEdit] = None
        self.tear_hole_edit: Optional[QLineEdit] = None
        self.chamfer_radius_edit: Optional[QLineEdit] = None
        self.smooth_mode_control: Optional[SegmentedControl] = None

        self._selection_bar: Optional[_SelectionBar] = None
        self._done_count = 0

        self._build_layout()
        self.bind_standard_shortcuts(on_confirm=self._on_run, on_cancel=self._on_cancel)
        if self.partial_select_button is not None:
            self.partial_select_button.clicked.connect(self._on_partial_select)
        self.finalize_window(680, 460, min_w=600, min_h=400)
        self._update_partial_hint()
        self._refresh_summary()

    # ---------- 布局 ----------

    def _layer_meta_map(self) -> Dict[str, LayerMeta]:
        return {meta.name: meta for meta in self._context.layers}

    def _layer_names(self) -> Tuple[str, ...]:
        return self._context.copper_layers

    def _rebuild_layer_list(self) -> None:
        layers = self._layer_names()
        meta_map = self._layer_meta_map()
        self._selected = {name for name in self._selected if name in layers}
        self._rows = self._layer_card.populate(
            layers,
            lambda name: _CopperLayerRow(
                name,
                meta_map.get(name),
                name in self._selected,
                self._on_toggle_layer,
                self.layer_list,
            ),
        )
        for _key, item in self._layer_card.items:
            hint = item.sizeHint()
            item.setSizeHint(hint.__class__(0, hint.height()))

    # ---------- 模式与状态 ----------

    def _current_mode(self) -> str:
        if self.mode_control is None:
            return MODE_WHOLE
        return str(self.mode_control.currentData() or MODE_WHOLE)

    def _on_mode_changed(self, _mode: object = None) -> None:
        self._update_partial_hint()
        self._refresh_summary()

    def _update_partial_hint(self) -> None:
        if self.partial_hint_label is None:
            return
        is_partial = self._current_mode() == MODE_PARTIAL
        work_layer = (self._context.work_layer or "").strip()
        if work_layer:
            text = f"局部模式仅处理当前激活工作层：{work_layer}（请先在 Genesis 框选目标图元）"
        else:
            text = "局部模式仅处理当前激活工作层（未检测到激活工作层，请先在 Genesis 设定工作层后刷新）"
        self.partial_hint_label.setText(text)
        self.partial_hint_label.setVisible(is_partial)
        if self.partial_hint_box is not None:
            self.partial_hint_box.setVisible(is_partial)

    def _refresh_summary(self) -> None:
        total = len(self._context.copper_layers)
        picked = len(self._selected_layers())
        self.count_label.setText(f"已选 {picked} / {total} 层")
        badge_name = "countActive" if picked > 0 else "count"
        if self.count_label.property("badge") != badge_name:
            self.count_label.setProperty("badge", badge_name)
            repolish(self.count_label)

        locked = self._busy or self._needs_refresh
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not locked and self._context.ready and picked > 0)
        if self.partial_select_button is not None:
            self.partial_select_button.setEnabled(
                not locked and self._context.ready and self._current_mode() == MODE_PARTIAL and picked > 0
            )

        if self._context.error_message:
            self._set_status(self._context.error_message)
        elif not locked:
            if self._current_mode() == MODE_PARTIAL and picked > 1:
                self._set_status(f"局部模式仅支持单层，当前已选 {picked} 层，请仅保留 1 层")
            elif picked > 0:
                self._set_status(f"待处理 {picked} 个{pool_label(self.tool_id)}")
            else:
                self._set_status(f"请至少勾选一个{pool_label(self.tool_id)}（共 {total} 层）")

    def _set_status(self, text: str, tooltip: Optional[str] = None) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text if tooltip is None else tooltip)

    def _set_busy(self, busy: bool, text: str = "") -> None:
        locked = busy or self._needs_refresh
        self.set_busy_controls(busy, self.btn_cancel, self.btn_refresh)
        self._layer_card.set_enabled(not locked)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not locked)
        for ctrl in self._param_controls:
            if hasattr(ctrl, "set_enabled"):
                ctrl.set_enabled(not locked)
            else:
                ctrl.setEnabled(not locked)
        if self.btn_ok is not None:
            picked = len(self._selected_layers())
            self.btn_ok.setEnabled(not locked and self._context.ready and picked > 0)
            self.btn_ok.setText("执行中…" if busy else "确定")
        if self.partial_select_button is not None:
            picked = len(self._selected_layers())
            self.partial_select_button.setEnabled(
                not locked and self._context.ready and self._current_mode() == MODE_PARTIAL and picked > 0
            )
        self._set_status(text or ("执行中…" if busy else ""))

    # ---------- 刷新与切 Step ----------

    def _reload_context(self, step: Optional[str]) -> None:
        previous_job = self._context.job.strip().casefold()
        selected = set(self._selected)
        self._clear_selection()
        self._needs_refresh = True

        def _on_loaded(context: CopperContext) -> None:
            self._needs_refresh = False
            if context.ready and previous_job and previous_job == context.job.strip().casefold():
                self._selected = {name for name in selected if name in context.copper_layers}
            else:
                self._selected.clear()
            self._rebuild_layer_list()
            self._update_partial_hint()
            self._set_busy(False)
            self._refresh_summary()

        self.reload_step_context(step, "正在读取图层…", _on_loaded)

    # ---------- 执行 ----------

    def _build_request(self, layers: Tuple[str, ...]) -> CopperRequest:
        def value(edit: Optional[QLineEdit], default: str) -> str:
            return (edit.text().strip() if edit is not None else "") or default

        mode = self._current_mode()
        work_layer = layers[0] if (mode == MODE_PARTIAL and len(layers) == 1) else self._context.work_layer
        return CopperRequest(
            job=self._context.job,
            step=self.current_step(),
            action=self.tool_id,
            mode=mode,
            work_layer=work_layer,
            layers=layers,
            suffix=value(self.suffix_edit, DEFAULT_SUFFIX),
            outline=self.outline_toggle.is_checked() if self.outline_toggle is not None else False,
            grid_width=value(self.grid_width_edit, DEFAULT_GRID_WIDTH),
            grid_spacing=value(self.grid_spacing_edit, DEFAULT_GRID_SPACING),
            hole_threshold=value(self.hole_threshold_edit, DEFAULT_HOLE_THRESHOLD),
            teardrop_copper=value(self.tear_copper_edit, DEFAULT_TEARDROP_COPPER),
            teardrop_hole=value(self.tear_hole_edit, DEFAULT_TEARDROP_HOLE),
            gap_size=value(self.gap_size_edit, DEFAULT_GAP_SIZE),
            chamfer_radius=value(self.chamfer_radius_edit, DEFAULT_CHAMFER_RADIUS),
            smooth_mode=(
                str(self.smooth_mode_control.currentData() or DEFAULT_SMOOTH_MODE)
                if self.smooth_mode_control is not None else DEFAULT_SMOOTH_MODE
            ),
        )

    def _validate_run_layers(self, *, partial_only: bool = False) -> Optional[Tuple[str, ...]]:
        layers = self._selected_layers()
        if not layers:
            self.show_error("未选择图层", f"请至少勾选一个要处理的{pool_label(self.tool_id)}。")
            return None
        if (partial_only or self._current_mode() == MODE_PARTIAL) and len(layers) > 1:
            self._set_status(f"局部模式仅支持单层，当前已选 {len(layers)} 层")
            self.show_error(
                "局部模式限制",
                f"局部模式仅支持处理单个激活工作层，当前已勾选 {len(layers)} 层：{'、'.join(layers)}。\n"
                "请仅保留 1 个图层后重试，或切换为「整板」模式。",
            )
            return None
        return layers

    # ---------- 连续框选（铜皮/网格互转） ----------

    def _selection_exit_summary(self, count: int) -> str:
        return f"框选完成，共转换 {count} 组" if count else "已退出框选，未执行转换"

    def _on_partial_select(self) -> None:
        """点「连续框选」后隐藏主窗体，弹出右上角置顶悬浮栏，可连续框选执行。"""
        if self._busy or self._needs_refresh or not self._context.ready:
            return
        if self._current_mode() != MODE_PARTIAL:
            return
        layers = self._validate_run_layers(partial_only=True)
        if layers is None:
            return
        work_layer = layers[0]
        title = self._spec["title"]
        self._open_selection_bar(
            f"{title} · 局部模式 · 层 {work_layer}",
            work_layer=work_layer,
            on_execute=self._on_selection_execute,
            on_cancel=self._on_selection_cancel,
            status_message="已让位到 Genesis，请在图形上框选目标图元",
            title=f"连续框选 · {title}",
            hint="请在 Genesis 图形上框选目标图元，选好后点「执行转换」。",
            execute_text="执行转换",
            busy_text="转换中…",
            done_prefix="已转换",
            done_unit="组",
            idle_tip="可继续框选下一组",
            object_name="copperPartialSelectionBar",
            window_title=f"{title} · 框选栏",
        )

    def _on_selection_execute(self) -> None:
        """悬浮栏「执行转换」：连续框选模式，每次执行后不唤回主窗体。"""
        if self._busy or self._needs_refresh or self._current_mode() != MODE_PARTIAL:
            return
        bar = self._selection_bar
        if bar is None:
            return
        layers = self._selected_layers()
        if len(layers) != 1:
            msg = "未选图层" if not layers else f"局部模式仅支持单层（已选 {len(layers)} 层）"
            bar.set_done_count(self._done_count, msg, is_error=True)
            return
        work_layer = layers[0]
        title = self._spec["title"]
        request = self._build_request(layers)
        self._set_busy(True, f"正在执行{title}…")
        bar.set_busy(True)

        def _finish(ok: bool, raw: str) -> None:
            self._set_busy(False)
            if self._selection_bar is not bar:
                return
            bar.set_busy(False)
            if ok:
                self._done_count += 1
                bar.set_done_count(self._done_count, f"层 {work_layer} 已转换，可继续框选")
            else:
                bar.set_done_count(self._done_count, f"上组失败：{self._format_selection_error(raw)}", is_error=True)
            bring_to_front(bar, keep_on_top=True)

        self.run_async(
            lambda: self._service.run(request),
            on_success=lambda result: _finish(result.ok, result.message or "执行失败"),
            on_error=lambda exc: _finish(False, str(exc) or exc.__class__.__name__),
        )

    def _on_selection_cancel(self) -> None:
        """悬浮栏「完成退出」：唤回主窗体并汇总已转换组数。"""
        if self._busy:
            return
        self._restore_from_selection(self._selection_exit_summary(self._done_count))

    def _on_run(self) -> None:
        if self._busy or self._needs_refresh or not self._context.ready:
            return
        layers = self._validate_run_layers()
        if layers is None:
            return

        title = self._spec["title"]
        request = self._build_request(layers)
        self._set_busy(True, f"正在执行{title}…")

        def _on_ok(result: CopperResult) -> None:
            raw_msg = (result.message or "").strip()
            if not result.ok:
                detail = raw_msg or f"{title}执行失败。"
                self._set_busy(False, detail.splitlines()[0])
                self.status_label.setToolTip(detail)
                self.show_error(f"{title}失败", detail)
                return
            summary = raw_msg.splitlines()[0] if raw_msg else f"{title}完成"
            self._set_busy(False, summary)
            self.status_label.setToolTip(raw_msg or summary)

        def _on_err(exc: Exception) -> None:
            detail = str(exc).strip() or exc.__class__.__name__
            self._set_busy(False, f"{title}失败：{detail.splitlines()[0]}")
            self.status_label.setToolTip(detail)
            self.show_error(f"{title}失败", detail)

        self.run_async(lambda: self._service.run(request), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        for row in self._rows.values():
            row._refresh()
        if self.mode_control is not None:
            self.mode_control._sync_styles()
            self.mode_control.update()
        if self.smooth_mode_control is not None:
            self.smooth_mode_control._sync_styles()
            self.smooth_mode_control.update()
        if self.outline_toggle is not None:
            self.outline_toggle.update()
        self._refresh_selection_bar_theme()

    def _cleanup_on_close(self) -> None:
        self._close_selection_bar()
        super()._cleanup_on_close()
