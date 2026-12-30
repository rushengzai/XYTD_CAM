"""批量拉边前端窗体（支持自动贴边与手动指定边，对齐 Profile 或参考层边缘）。"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from xytd_cam.contracts import (
    StretchEdgeContext,
    StretchEdgeRequest,
    StretchEdgeResult,
)

from ..widgets.base_dialog import BaseToolDialog, SegmentedControl, StatusBanner, make_help_badge, repolish
from .stretch_edge_canvas import _StretchEdgeCanvas
from .stretch_edge_paint import _EDGE_BUTTONS, _EDGE_LABELS, _fmt_mm
from ..theme.tokens import SPACING, module_version
from ..widgets.window_utils import ensure_qt_app

__all__ = [
    "StretchEdgeContext",
    "StretchEdgeRequest",
    "StretchEdgeResult",
    "StretchEdgeWindow",
]


_REF_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Profile", "profile"),
    ("参考图层", "layer"),
    ("固定增量", "none"),
)

_OFFSET_PRESETS: Tuple[Tuple[str, float], ...] = (
    ("0", 0.0),
    ("0.1", 0.1),
    ("0.2", 0.2),
    ("0.3", 0.3),
)

_RULE_TOOLTIP = (
    "自动贴边：仅拉动距离参考边 ≤ 贴边范围且无相邻框遮挡的边；\n"
    "手动指定边：直接在左侧画布点击上 / 下 / 左 / 右四边切换目标边；\n"
    "固定增量模式按原闭合框边向外扩或向内缩指定距离。"
)


def _make_mm_spin(
    parent: Optional[QWidget],
    *,
    low: float,
    high: float,
    default: float,
    step: float = 0.05,
) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setDecimals(3)
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setSuffix(" mm")
    spin.setValue(default)
    return spin


class StretchEdgeWindow(BaseToolDialog):
    """批量拉边对话框：自动贴边 / 手动指定边，对齐 Profile 或参考层边缘。"""

    def __init__(
        self,
        service: Any,
        context: Optional[StretchEdgeContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        resolved_context = context if context is not None else service.load_context()
        super().__init__("批量拉边", parent, version=module_version("stretch_edge"))
        self._service = service
        self._context = resolved_context
        self._mode = "auto_near"
        self._direction = "out"
        self._selected_edges: List[str] = ["left"]
        self._mutex_hint = ""

        self._build_layout()
        self._apply_context(resolved_context)
        # 按全参数行展开态预估初始高度，避免从 Profile 切到参考图层时整窗与左侧画布被突然撑大
        self.threshold_row_widget.setVisible(True)
        self.ref_layer_row.setVisible(True)
        self.ensurePolished()
        layout = self.layout()
        if layout is not None:
            layout.activate()
        full_params_h = self.minimumSizeHint().height() + 12
        self._sync_mode_ui()
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        self.finalize_window(760, max(510, full_params_h), min_w=680, min_h=max(430, full_params_h))
        # 提示条和参考图层行会动态展开，最小尺寸需随可见内容更新。
        if layout is not None:
            layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

    def _build_layout(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        root.setSpacing(SPACING.md)

        header, self.step_combo = self._build_header_card(
            "批量拉边",
            "",
            self._context.job,
            step=self._context.step,
            steps=self._context.steps,
            on_step_changed=self._on_step_changed,
            on_refresh=self._on_refresh,
        )
        root.addWidget(header)

        # 异常/警告统一横幅（位于顶栏正下方，无告警自动隐藏）
        self.status_banner = StatusBanner(self)
        root.addWidget(self.status_banner)

        # 精简上下文状态行（零多余外层卡片）
        root.addLayout(self._build_context_strip())

        # 主体左右双栏
        body = QHBoxLayout()
        body.setSpacing(SPACING.md)
        body.addWidget(self._build_canvas_card(), 11)
        body.addWidget(self._build_params_card(), 10)
        root.addLayout(body, 1)

        root.addLayout(
            self._build_footer(
                "执行拉边",
                cancel_text="关闭",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
            )
        )

    def _build_context_strip(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(SPACING.xs, 0, SPACING.xs, 0)
        row.setSpacing(6)

        work_lbl = QLabel("工作层", self)
        work_lbl.setProperty("role", "secondary")
        self.work_layer_badge = QLabel("", self)
        self.work_layer_badge.setProperty("badge", "brand")
        self.box_count_badge = QLabel("", self)
        self.box_count_badge.setProperty("role", "metaInline")
        separator = QLabel("·", self)
        separator.setProperty("role", "metaInline")
        self.profile_badge = QLabel("", self)
        self.profile_badge.setProperty("role", "metaInline")
        # 上下文刷新仍按 Profile 来源设置 badge，保留状态文字色，去掉胶囊底和内边距。
        self.profile_badge.setStyleSheet("background: transparent; border: none; padding: 0;")

        row.addWidget(work_lbl)
        row.addWidget(self.work_layer_badge)
        row.addWidget(self.box_count_badge)
        row.addWidget(separator)
        row.addWidget(self.profile_badge)
        row.addStretch(1)
        return row

    def _build_canvas_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        head = QHBoxLayout()
        head.setSpacing(6)
        title = QLabel("方位与贴边预览", card)
        title.setProperty("role", "sectionTitle")
        self.help_badge = make_help_badge(_RULE_TOOLTIP, card)
        self.edge_summary_badge = QLabel("", card)
        self.edge_summary_badge.setProperty("badge", "countActive")
        head.addWidget(title)
        head.addWidget(self.help_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        head.addWidget(self.edge_summary_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(head)

        self.edge_canvas = _StretchEdgeCanvas(
            card,
            on_toggle_edge=self._toggle_edge,
            on_toggle_all=self._toggle_all_edges,
        )
        self.btn_select_all_edges = self.edge_canvas.select_all_btn
        layout.addWidget(self.edge_canvas, 1)
        return card

    def _build_params_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        card.setMinimumWidth(300)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        # 1. 拉伸模式（从属参数「贴边范围」紧跟模式区块内折叠显隐）
        mode_box = QVBoxLayout()
        mode_box.setSpacing(6)
        mode_lbl = QLabel("1. 拉伸模式", card)
        mode_lbl.setProperty("role", "sectionTitle")
        mode_box.addWidget(mode_lbl)

        self.mode_control = SegmentedControl(
            (("自动贴边", "auto_near"), ("手动指定边", "manual_edges")),
            card,
        )
        self.mode_control.changed.connect(lambda val: self._set_mode(str(val)))
        self.btn_mode_auto = self.mode_control._buttons[0]
        self.btn_mode_manual = self.mode_control._buttons[1]
        mode_box.addWidget(self.mode_control)

        self.threshold_row_widget = QFrame(card)
        self.threshold_row_widget.setProperty("ruleBox", True)
        t_row = QHBoxLayout(self.threshold_row_widget)
        t_row.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        t_row.setSpacing(6)
        t_lbl = QLabel("贴边范围", self.threshold_row_widget)
        t_lbl.setProperty("role", "secondary")
        self.threshold_spin = _make_mm_spin(
            self.threshold_row_widget, low=0.05, high=50.0, default=1.0, step=0.1
        )
        self.threshold_spin.setToolTip("仅拉距离参考边 ≤ 此值且无相邻框遮挡的边")
        self.threshold_spin.valueChanged.connect(lambda _v: self._on_param_value_changed())
        t_row.addWidget(t_lbl)
        t_row.addWidget(self.threshold_spin, 1)
        mode_box.addWidget(self.threshold_row_widget)
        layout.addLayout(mode_box)

        # 2. 参考对象（SegmentedControl 保持属性名 ref_type_combo 兼容单测）
        ref_box = QVBoxLayout()
        ref_box.setSpacing(6)
        ref_lbl = QLabel("2. 参考对象", card)
        ref_lbl.setProperty("role", "sectionTitle")
        ref_box.addWidget(ref_lbl)

        self.ref_type_combo = SegmentedControl(_REF_OPTIONS, card)
        self.ref_type_combo.changed.connect(lambda _val: self._on_ref_type_changed())
        ref_box.addWidget(self.ref_type_combo)

        self.ref_layer_row = QFrame(card)
        self.ref_layer_row.setProperty("ruleBox", True)
        rl_row = QHBoxLayout(self.ref_layer_row)
        rl_row.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        rl_row.setSpacing(6)
        rl_lbl = QLabel("参考图层", self.ref_layer_row)
        rl_lbl.setProperty("role", "secondary")
        self.ref_layer_combo = QComboBox(self.ref_layer_row)
        self.ref_layer_combo.setMinimumWidth(120)
        self.ref_layer_combo.currentIndexChanged.connect(self._on_ref_layer_changed)
        rl_row.addWidget(rl_lbl)
        rl_row.addWidget(self.ref_layer_combo, 1)
        ref_box.addWidget(self.ref_layer_row)
        layout.addLayout(ref_box)

        # 3. 方向与距离
        dir_box = QVBoxLayout()
        dir_box.setSpacing(6)
        self.offset_title_lbl = QLabel("3. 目标位置", card)
        self.offset_title_lbl.setProperty("role", "sectionTitle")
        dir_box.addWidget(self.offset_title_lbl)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        self.dir_control = SegmentedControl(
            (("向外", "out"), ("向内", "in")),
            card,
        )
        self.dir_control.changed.connect(lambda val: self._set_direction(str(val)))
        self.btn_dir_out = self.dir_control._buttons[0]
        self.btn_dir_in = self.dir_control._buttons[1]

        self.offset_spin = _make_mm_spin(card, low=0.0, high=100.0, default=0.3, step=0.05)
        self.offset_spin.valueChanged.connect(lambda _v: self._on_param_value_changed())

        dir_row.addWidget(self.dir_control, 1)
        dir_row.addWidget(self.offset_spin, 1)
        dir_box.addLayout(dir_row)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(SPACING.xs)
        preset_lbl = QLabel("常用", card)
        preset_lbl.setProperty("role", "muted")
        preset_row.addWidget(preset_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        self._offset_preset_btns: List[Tuple[float, QPushButton]] = []
        for label, val in _OFFSET_PRESETS:
            btn = QPushButton(label, card)
            btn.setProperty("variant", "inlineChip")
            btn.setAutoDefault(False)
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn.clicked.connect(lambda _c=False, v=val: self._apply_offset_preset(v))
            preset_row.addWidget(btn)
            self._offset_preset_btns.append((val, btn))
        preset_row.addStretch(1)
        dir_box.addLayout(preset_row)
        layout.addLayout(dir_box)

        layout.addStretch(1)
        return card

    def _apply_context(self, context: StretchEdgeContext) -> None:
        self._context = context

        self.work_layer_badge.setText(context.work_layer or "未检测")
        self.box_count_badge.setText(f"已选 {context.selected_box_count} 个闭合框")
        # 只有选框校验通过后，服务才探测 Profile。
        if not context.ready:
            self.profile_badge.setText("Profile 未检测")
            repolish(self.profile_badge, badge="neutral")
        elif context.profile_source == "live_profile" and context.profile_available:
            self.profile_badge.setText("Profile 实时轮廓")
            repolish(self.profile_badge, badge="board")
        elif context.profile_source == "disk_profile" and context.profile_available:
            self.profile_badge.setText("Profile 异形轮廓")
            repolish(self.profile_badge, badge="board")
        elif context.profile_available:
            self.profile_badge.setText("Profile 矩形回退")
            repolish(self.profile_badge, badge="mask")
        else:
            self.profile_badge.setText("Profile 不可用")
            repolish(self.profile_badge, badge="neutral")

        current_ref = self.ref_layer_combo.currentText().strip()
        self.ref_layer_combo.blockSignals(True)
        self.ref_layer_combo.clear()
        layer_names = [layer.name for layer in context.layers]
        for name in layer_names:
            self.ref_layer_combo.addItem(name)
        if current_ref and current_ref in layer_names:
            self.ref_layer_combo.setCurrentText(current_ref)
        elif "gko" in layer_names:
            self.ref_layer_combo.setCurrentText("gko")
        self.ref_layer_combo.blockSignals(False)

        if context.error_message:
            self.status_banner.set_banner("danger", context.error_message)
        elif context.warning_message:
            self.status_banner.set_banner("warn", context.warning_message)
        else:
            self.status_banner.set_banner("info", "")

        self._sync_canvas()
        self._update_action_state()

    def _current_ref_type(self) -> str:
        return str(self.ref_type_combo.currentData() or "profile")

    def _set_mode(self, mode: str) -> None:
        if self._busy or self._mode == mode:
            return
        self._mode = mode
        if mode == "auto_near" and self._current_ref_type() == "none":
            self.ref_type_combo.setCurrentIndex(0, emit_signal=False)
            self._mutex_hint = "自动贴边需参考边，已自动切回 Profile"
        else:
            self._mutex_hint = ""
        self._sync_mode_ui()

    def _toggle_edge(self, edge_key: str) -> None:
        if self._busy:
            return
        if edge_key in self._selected_edges:
            self._selected_edges.remove(edge_key)
        else:
            self._selected_edges.append(edge_key)
        self._sync_mode_ui()

    def _toggle_all_edges(self) -> None:
        if self._busy or self._mode != "manual_edges":
            return
        if len(self._selected_edges) >= len(_EDGE_BUTTONS):
            self._selected_edges = []
        else:
            self._selected_edges = [key for key, _ in _EDGE_BUTTONS]
        self._sync_mode_ui()

    def _apply_offset_preset(self, value: float) -> None:
        if self._busy:
            return
        if abs(value) <= 1e-6 and self._current_ref_type() == "none":
            return
        self.offset_spin.setValue(value)

    def _sync_offset_presets(self) -> None:
        cur = self.offset_spin.value()
        ref_type = self._current_ref_type()
        for val, btn in self._offset_preset_btns:
            is_zero = abs(val) <= 1e-6
            blocked = is_zero and ref_type == "none"
            btn.setEnabled(not self._busy and not blocked)
            if blocked:
                btn.setToolTip("固定增量模式下推拉增量须大于 0")
            elif is_zero:
                btn.setToolTip("与参考边齐平 (0.000 mm)")
            else:
                btn.setToolTip(f"设为 {_fmt_mm(val)} mm")
            active = not blocked and abs(cur - val) <= 1e-6
            repolish(btn, chipTone="brand" if active else "")

    def _set_direction(self, direction: str) -> None:
        if self._busy:
            return
        self._direction = direction
        self._sync_mode_ui()

    def _on_ref_type_changed(self) -> None:
        ref_type = self._current_ref_type()
        if ref_type == "none" and self._mode == "auto_near":
            self._mode = "manual_edges"
            self._mutex_hint = "固定增量无参考边，已自动切为手动指定边"
        else:
            self._mutex_hint = ""
        self._sync_mode_ui()

    def _on_ref_layer_changed(self) -> None:
        self._sync_canvas()
        self._update_action_state()

    def _on_param_value_changed(self) -> None:
        self._sync_offset_presets()
        self._sync_canvas()
        self._update_action_state()

    def _sync_canvas(self) -> None:
        ordered = [k for k, _ in _EDGE_BUTTONS if k in self._selected_edges]
        if self._mode == "auto_near":
            self.edge_summary_badge.setText(f"自动吸附 · ≤ {_fmt_mm(self.threshold_spin.value())} mm")
            repolish(self.edge_summary_badge, badge="countActive")
        elif ordered:
            names = " ".join(_EDGE_LABELS[k] for k in ordered)
            self.edge_summary_badge.setText(f"已选 {len(ordered)}/4 边 · {names}")
            repolish(self.edge_summary_badge, badge="countActive")
        else:
            self.edge_summary_badge.setText("未选目标边")
            repolish(self.edge_summary_badge, badge="danger")

        self.edge_canvas.set_state(
            mode=self._mode,
            ref_type=self._current_ref_type(),
            ref_layer=self.ref_layer_combo.currentText().strip(),
            direction=self._direction,
            offset_mm=self.offset_spin.value(),
            threshold_mm=self.threshold_spin.value(),
            selected_edges=ordered,
            profile_available=self._context.profile_available if self._context.ready else None,
            mutex_hint=self._mutex_hint,
        )

    def _sync_mode_ui(self) -> None:
        is_auto = self._mode == "auto_near"
        self.mode_control.setCurrentData(self._mode, emit_signal=False)
        self.threshold_row_widget.setVisible(is_auto)

        ref_type = self._current_ref_type()
        self.ref_layer_row.setVisible(ref_type == "layer")
        self.offset_title_lbl.setText("3. 推拉增量" if ref_type == "none" else "3. 目标位置")
        self.dir_control.setItemText(0, "向外扩" if ref_type == "none" else "向外")
        self.dir_control.setItemText(1, "向内缩" if ref_type == "none" else "向内")
        self.dir_control.setCurrentData(self._direction, emit_signal=False)
        self._sync_offset_presets()
        self._sync_canvas()
        self._update_action_state()

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy:
            return
        self._mutex_hint = ""
        label = step or self._current_step() or "当前 Step"
        # 刷新本身会探测 Profile。RPC 无回执时不能用旧选区重新启用执行。
        self._context = replace(self._context, ready=False, error_message="请核对现场并刷新选区。")

        def _on_loaded(new_ctx: StretchEdgeContext) -> None:
            current_step = self._current_step()
            if (not step and new_ctx.ready and current_step
                    and current_step.lower() != (new_ctx.step or "").lower()):
                self._reload_context(current_step)
                return
            self._apply_context(new_ctx)

        self.reload_step_context(step, f"正在读取 {label} 选中线框…", _on_loaded)

    def _on_refresh(self) -> None:
        if self._busy:
            return
        self._reload_context(None)

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or not clean or clean == self._context.step:
            return
        self._reload_context(clean)

    def _build_request(self) -> StretchEdgeRequest:
        ref_type = self._current_ref_type()
        ordered_edges = tuple(k for k, _ in _EDGE_BUTTONS if k in self._selected_edges)
        return StretchEdgeRequest(
            job=self._context.job,
            step=self._current_step(),
            work_layer=self._context.work_layer,
            mode=self._mode,
            ref_type=ref_type,
            ref_layer=self.ref_layer_combo.currentText().strip() if ref_type == "layer" else "",
            direction=self._direction,
            offset_mm=round(self.offset_spin.value(), 6),
            near_threshold_mm=round(self.threshold_spin.value(), 6),
            edges=ordered_edges if self._mode == "manual_edges" else (),
        )

    def _validate_run_state(self) -> tuple:
        ref_type = self._current_ref_type()
        can_run = self._context.ready and self._context.selected_box_count > 0
        reason = ""
        if not can_run:
            reason = self._context.error_message or "请先在当前工作层框选闭合线框"
        elif self._current_step().casefold() != self._context.step.casefold():
            can_run = False
            reason = "当前 Step 已变化，请刷新选区。"
        elif self._mode == "manual_edges" and not self._selected_edges:
            can_run = False
            reason = "请至少点选一条目标边"
        elif ref_type == "layer" and not self.ref_layer_combo.currentText().strip():
            can_run = False
            reason = "请选择参考图层"
        elif ref_type == "profile" and not self._context.profile_available:
            can_run = False
            reason = "当前 STEP 缺少可用 Profile"
        elif ref_type == "none" and self.offset_spin.value() <= 0:
            can_run = False
            reason = "无基准模式下推拉增量须大于 0"
        return can_run, reason

    def _update_action_state(self) -> None:
        if self._busy or self.btn_ok is None:
            return
        can_run, reason = self._validate_run_state()
        self.btn_ok.setEnabled(can_run)
        self.status_label.setText("" if can_run else reason)
        self.status_label.setToolTip("" if can_run else reason)

    def _set_busy(self, busy: bool, status_text: str = "") -> None:
        self._busy = busy
        for widget in (
            self.mode_control,
            self.threshold_spin,
            self.ref_type_combo,
            self.ref_layer_combo,
            self.dir_control,
            self.offset_spin,
            self.btn_cancel,
        ):
            widget.setEnabled(not busy)
        self.edge_canvas.set_interactive(not busy)
        self._sync_offset_presets()
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(False if busy else self._validate_run_state()[0])
            self.btn_ok.setText("执行中…" if busy else "执行拉边")
        self.status_label.setText(status_text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_confirm(self) -> None:
        if self._busy or self.btn_ok is None or not self.btn_ok.isEnabled():
            return
        if self.status_banner.level == "success":
            self.status_banner.set_banner("info", "")
        self._mutex_hint = ""
        self._sync_canvas()
        req = self._build_request()
        self._set_busy(True, f"正在拉伸 {req.work_layer}（{self._context.selected_box_count} 个闭合框）…")

        def _failed(message: str) -> None:
            # _set_busy 会处理队列中的按键；须先使本次选区失效。
            self._apply_context(replace(
                self._context, ready=False, selected_feature_count=0, selected_box_count=0,
                profile_available=False, profile_source="", error_message="请核实现场，重新框选并刷新。",
            ))
            self._set_busy(False, "执行失败")
            self._update_action_state()
            self.show_error("执行失败", message)

        def _on_ok(result: StretchEdgeResult) -> None:
            if not result.ok:
                _failed(result.message or "批量拉边失败。")
                return
            msg = (result.message or "批量拉边完成。").strip()
            self._set_busy(False)
            self.status_banner.set_banner("success", msg)
            self._update_action_state()

        def _on_err(exc: Exception) -> None:
            _failed(str(exc))

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)

    def on_theme_changed(self, _theme: str) -> None:
        self.status_banner.refresh()
        self._sync_offset_presets()
        self.edge_canvas.select_all_btn.update()
        self.edge_canvas.update()
        self.mode_control.update()
        self.ref_type_combo.update()
        self.dir_control.update()
