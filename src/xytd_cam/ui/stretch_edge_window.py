"""批量拉边前端窗体（支持自动贴边与手动指定边，对齐 Profile 或参考层边缘）。"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QCursor
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .base_dialog import BaseToolDialog, SegmentedControl
from .contracts import (
    LayerMeta,
    StretchEdgeContext,
    StretchEdgeRequest,
    StretchEdgeResult,
    StretchEdgeServiceProtocol,
)
from .tokens import COLORS, FONTS, RADII, SPACING, module_version
from .window_utils import bring_to_front, ensure_qt_app

__all__ = [
    "StretchEdgeContext",
    "StretchEdgeRequest",
    "StretchEdgeResult",
    "StretchEdgeServiceProtocol",
    "StretchEdgeWindow",
    "_PreviewStretchEdgeService",
]

_EDGE_BUTTONS: Tuple[Tuple[str, str], ...] = (
    ("top", "上"),
    ("bottom", "下"),
    ("left", "左"),
    ("right", "右"),
)

_REF_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("profile", "Profile（板外形）"),
    ("layer", "指定参考层图形边缘"),
    ("none", "无基准（固定增量推拉）"),
)


def _set_choice_active(btn: QPushButton, active: bool) -> None:
    btn.setProperty("variant", "choice")
    btn.setProperty("active", "true" if active else "false")
    btn.style().unpolish(btn)
    btn.style().polish(btn)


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


class _StretchEdgeDialog(BaseToolDialog):
    """批量拉边对话框：自动贴边 / 手动指定边，对齐 Profile 或参考层边缘。"""

    def __init__(
        self,
        service: StretchEdgeServiceProtocol,
        context: StretchEdgeContext,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("批量拉边", parent, version=module_version("stretch_edge"))
        self._service = service
        self._context = context
        self._mode = "auto_near"
        self._direction = "out"
        self._selected_edges: List[str] = ["left"]
        self._edge_btns: Dict[str, QPushButton] = {}
        self._syncing_step = False

        self._build_layout()
        self._apply_context(context)
        self._sync_mode_ui()
        self.bind_standard_shortcuts(on_confirm=self._on_confirm, on_cancel=self._on_cancel)
        self.finalize_window(560, min_w=500, auto_height=True)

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
        root.addWidget(self._build_status_card())
        root.addWidget(self._build_params_card())
        root.addLayout(
            self._build_footer(
                "执行拉边",
                cancel_text="关闭",
                on_ok=self._on_confirm,
                on_cancel=self._on_cancel,
            )
        )

    def _build_status_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.sm)

        info_row = QHBoxLayout()
        info_row.setSpacing(SPACING.md)

        self.work_layer_badge = QLabel("", card)
        self.work_layer_badge.setProperty("badge", "brand")
        self.box_count_badge = QLabel("", card)
        self.box_count_badge.setProperty("badge", "neutral")
        self.profile_badge = QLabel("", card)
        self.profile_badge.setProperty("badge", "neutral")

        info_row.addWidget(QLabel("工作层", card))
        info_row.addWidget(self.work_layer_badge)
        info_row.addWidget(self.box_count_badge)
        info_row.addWidget(self.profile_badge)
        info_row.addStretch(1)
        layout.addLayout(info_row)

        self.alert_frame = QFrame(card)
        self.alert_frame.setVisible(False)
        alert_layout = QHBoxLayout(self.alert_frame)
        alert_layout.setContentsMargins(SPACING.sm, SPACING.sm, SPACING.sm, SPACING.sm)
        self.alert_label = QLabel("", self.alert_frame)
        self.alert_label.setWordWrap(True)
        alert_layout.addWidget(self.alert_label)
        layout.addWidget(self.alert_frame)
        return card

    def _build_params_card(self) -> QFrame:
        card = QFrame(self)
        card.setProperty("card", True)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACING.md, SPACING.md, SPACING.md, SPACING.md)
        layout.setSpacing(SPACING.md)

        # 1. 拉伸模式
        mode_row = QHBoxLayout()
        mode_row.setSpacing(SPACING.sm)
        mode_lbl = QLabel("拉伸模式", card)
        mode_lbl.setProperty("role", "sectionTitle")
        mode_lbl.setFixedWidth(72)
        mode_row.addWidget(mode_lbl)

        self.mode_control = SegmentedControl(
            (("自动贴边", "auto_near"), ("手动指定边", "manual_edges")),
            card,
        )
        self.mode_control.changed.connect(lambda val: self._set_mode(str(val)))
        self.btn_mode_auto = self.mode_control._buttons[0]
        self.btn_mode_manual = self.mode_control._buttons[1]
        mode_row.addWidget(self.mode_control, 1)
        layout.addLayout(mode_row)

        # 1a. 自动贴边判定阈值行
        self.threshold_row_widget = QWidget(card)
        t_row = QHBoxLayout(self.threshold_row_widget)
        t_row.setContentsMargins(0, 0, 0, 0)
        t_row.setSpacing(SPACING.sm)
        t_lbl = QLabel("贴边范围", self.threshold_row_widget)
        t_lbl.setFixedWidth(72)
        self.threshold_spin = _make_mm_spin(
            self.threshold_row_widget, low=0.05, high=50.0, default=1.0, step=0.1
        )
        self.threshold_spin.setToolTip("仅拉距离参考边 ≤ 此值且无相邻框遮挡的边")
        t_row.addWidget(t_lbl)
        t_row.addWidget(self.threshold_spin, 1)
        layout.addWidget(self.threshold_row_widget)

        # 1b. 手动指定方位边行
        self.edges_row_widget = QWidget(card)
        e_row = QHBoxLayout(self.edges_row_widget)
        e_row.setContentsMargins(0, 0, 0, 0)
        e_row.setSpacing(SPACING.sm)
        e_lbl = QLabel("目标边", self.edges_row_widget)
        e_lbl.setFixedWidth(72)
        e_row.addWidget(e_lbl)
        for edge_key, edge_text in _EDGE_BUTTONS:
            btn = QPushButton(edge_text, self.edges_row_widget)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.clicked.connect(lambda _c=False, k=edge_key: self._toggle_edge(k))
            self._edge_btns[edge_key] = btn
            e_row.addWidget(btn, 1)
        layout.addWidget(self.edges_row_widget)

        # 2. 参考对象
        ref_row = QHBoxLayout()
        ref_row.setSpacing(SPACING.sm)
        ref_lbl = QLabel("参考对象", card)
        ref_lbl.setProperty("role", "sectionTitle")
        ref_lbl.setFixedWidth(72)
        self.ref_type_combo = QComboBox(card)
        for key, label in _REF_OPTIONS:
            self.ref_type_combo.addItem(label, key)
        self.ref_type_combo.currentIndexChanged.connect(self._on_ref_type_changed)

        self.ref_layer_combo = QComboBox(card)
        self.ref_layer_combo.setMinimumWidth(120)
        self.ref_layer_combo.currentIndexChanged.connect(self._update_action_state)

        ref_row.addWidget(ref_lbl)
        ref_row.addWidget(self.ref_type_combo, 1)
        ref_row.addWidget(self.ref_layer_combo)
        layout.addLayout(ref_row)

        # 3. 方向与距离
        dir_row = QHBoxLayout()
        dir_row.setSpacing(SPACING.sm)
        self.offset_title_lbl = QLabel("目标位置", card)
        self.offset_title_lbl.setProperty("role", "sectionTitle")
        self.offset_title_lbl.setFixedWidth(72)

        self.dir_control = SegmentedControl(
            (("向外", "out"), ("向内", "in")),
            card,
        )
        self.dir_control.changed.connect(lambda val: self._set_direction(str(val)))
        self.btn_dir_out = self.dir_control._buttons[0]
        self.btn_dir_in = self.dir_control._buttons[1]

        self.offset_spin = _make_mm_spin(card, low=0.0, high=100.0, default=0.3, step=0.05)
        self.offset_spin.valueChanged.connect(self._update_action_state)

        dir_row.addWidget(self.offset_title_lbl)
        dir_row.addWidget(self.dir_control)
        dir_row.addWidget(self.offset_spin, 1)
        layout.addLayout(dir_row)

        return card

    def _apply_context(self, context: StretchEdgeContext) -> None:
        self._context = context

        self.work_layer_badge.setText(context.work_layer or "未检测")
        self.box_count_badge.setText(f"已选 {context.selected_box_count} 个闭合框")
        if context.profile_source == "live_profile" and context.profile_available:
            self.profile_badge.setText("Profile 实时轮廓")
            self.profile_badge.setProperty("badge", "board")
        elif context.profile_source == "disk_profile" and context.profile_available:
            self.profile_badge.setText("Profile 异形轮廓")
            self.profile_badge.setProperty("badge", "board")
        elif context.profile_available:
            self.profile_badge.setText("Profile 矩形回退")
            self.profile_badge.setProperty("badge", "mask")
        else:
            self.profile_badge.setText("无 Profile")
            self.profile_badge.setProperty("badge", "neutral")
        self.profile_badge.style().unpolish(self.profile_badge)
        self.profile_badge.style().polish(self.profile_badge)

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
            self._show_alert(context.error_message, danger=True)
        elif context.warning_message:
            self._show_alert(context.warning_message, danger=False)
        else:
            self.alert_frame.setVisible(False)

        self._update_action_state()

    def _show_alert(self, text: str, *, danger: bool) -> None:
        bg = COLORS.status_danger_bg if danger else COLORS.status_warn_bg
        fg = COLORS.status_danger_fg if danger else COLORS.status_warn_fg
        border = COLORS.status_danger_border if danger else COLORS.status_warn_border
        self.alert_frame.setStyleSheet(
            f"background-color: {bg}; border: 1px solid {border}; border-radius: {RADII.control}px;"
        )
        self.alert_label.setStyleSheet(
            f"color: {fg}; font-size: {FONTS.small_size}px; font-weight: 600;"
            "background: transparent; border: none;"
        )
        self.alert_label.setText(text)
        self.alert_frame.setVisible(True)

    def _current_ref_type(self) -> str:
        return str(self.ref_type_combo.currentData() or "profile")

    def _set_mode(self, mode: str) -> None:
        if self._busy or self._mode == mode:
            return
        self._mode = mode
        if mode == "auto_near" and self._current_ref_type() == "none":
            self.ref_type_combo.setCurrentIndex(0)
        self._sync_mode_ui()

    def _toggle_edge(self, edge_key: str) -> None:
        if self._busy:
            return
        if edge_key in self._selected_edges:
            self._selected_edges.remove(edge_key)
        else:
            self._selected_edges.append(edge_key)
        self._sync_mode_ui()

    def _set_direction(self, direction: str) -> None:
        if self._busy:
            return
        self._direction = direction
        self._sync_mode_ui()

    def _on_ref_type_changed(self) -> None:
        ref_type = self._current_ref_type()
        if ref_type == "none" and self._mode == "auto_near":
            self._mode = "manual_edges"
        self._sync_mode_ui()

    def _sync_mode_ui(self) -> None:
        is_auto = self._mode == "auto_near"
        self.mode_control.setCurrentData(self._mode, emit_signal=False)
        self.threshold_row_widget.setVisible(is_auto)
        self.edges_row_widget.setVisible(not is_auto)

        for key, btn in self._edge_btns.items():
            _set_choice_active(btn, key in self._selected_edges)

        ref_type = self._current_ref_type()
        self.ref_layer_combo.setVisible(ref_type == "layer")
        self.offset_title_lbl.setText("推拉增量" if ref_type == "none" else "目标位置")
        self.dir_control.setItemText(0, "向外扩" if ref_type == "none" else "向外")
        self.dir_control.setItemText(1, "向内缩" if ref_type == "none" else "向内")
        self.dir_control.setCurrentData(self._direction, emit_signal=False)
        self._update_action_state()

    def _current_step(self) -> str:
        return self.step_combo.currentText().strip() if self.step_combo is not None else self._context.step

    def _reload_context(self, step: Optional[str]) -> None:
        if self._busy or self._syncing_step:
            return
        prev_step = self._context.step
        self._syncing_step = True
        self._set_busy(True, f"正在读取 {step or prev_step} 选中线框…")

        def _on_ok(new_ctx: StretchEdgeContext) -> None:
            self._syncing_step = False
            self._set_busy(False)
            self._apply_context(new_ctx)
            if new_ctx.job:
                self.update_header_job(new_ctx.job)

        def _on_err(exc: Exception) -> None:
            self._syncing_step = False
            self._set_busy(False, "刷新失败")
            self.show_error("读取选区失败", str(exc))
            if self.step_combo is not None and prev_step:
                self.step_combo.blockSignals(True)
                self.step_combo.setCurrentText(prev_step)
                self.step_combo.blockSignals(False)
            self._update_action_state()

        self.run_async(
            lambda: self._service.load_context(step=step) if step else self._service.load_context(),
            on_success=_on_ok,
            on_error=_on_err,
        )

    def _on_refresh(self) -> None:
        self._reload_context(self._current_step() or None)

    def _on_step_changed(self, step: str) -> None:
        clean = step.strip()
        if self._busy or self._syncing_step or not clean or clean == self._context.step:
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

    def _update_action_state(self) -> None:
        if self._busy or self.btn_ok is None:
            return
        ref_type = self._current_ref_type()
        can_run = self._context.ready and self._context.selected_box_count > 0
        reason = ""
        if not can_run:
            reason = self._context.error_message or "请先在当前工作层框选闭合线框"
        elif self._mode == "manual_edges" and not self._selected_edges:
            can_run = False
            reason = "请至少勾选一条目标边"
        elif ref_type == "layer" and not self.ref_layer_combo.currentText().strip():
            can_run = False
            reason = "请选择参考图层"
        elif ref_type == "profile" and not self._context.profile_available:
            can_run = False
            reason = "当前 STEP 缺少可用 Profile"
        elif ref_type == "none" and self.offset_spin.value() <= 0:
            can_run = False
            reason = "无基准模式下推拉增量须大于 0"

        self.btn_ok.setEnabled(can_run)
        self.status_label.setText("" if can_run else reason)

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
        for btn in self._edge_btns.values():
            btn.setEnabled(not busy)
        if self.step_combo is not None:
            self.step_combo.setEnabled(not busy)
        if self.btn_refresh is not None:
            self.btn_refresh.setEnabled(not busy)
        if self.btn_ok is not None:
            self.btn_ok.setEnabled(not busy)
            self.btn_ok.setText("执行中…" if busy else "执行拉边")
        self.status_label.setText(status_text or ("处理中…" if busy else ""))
        QApplication.processEvents()

    def _on_confirm(self) -> None:
        if self._busy or self.btn_ok is None or not self.btn_ok.isEnabled():
            return
        req = self._build_request()
        self._set_busy(True, f"正在拉伸 {req.work_layer}（{self._context.selected_box_count} 个闭合框）…")

        def _on_ok(result: StretchEdgeResult) -> None:
            self._set_busy(False, result.message or "完成")
            if not result.ok:
                self.show_error("执行失败", result.message or "批量拉边失败。")
                self._update_action_state()
                return
            QMessageBox.information(self, "执行完成", result.message or "批量拉边完成。")
            self.accept()

        def _on_err(exc: Exception) -> None:
            self._set_busy(False, "执行失败")
            self.show_error("执行失败", str(exc))
            self._update_action_state()

        self.run_async(lambda: self._service.run(req), on_success=_on_ok, on_error=_on_err)


class StretchEdgeWindow:
    """批量拉边窗体封装。"""

    def __init__(
        self,
        service: StretchEdgeServiceProtocol,
        context: Optional[StretchEdgeContext] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        self._app = ensure_qt_app()
        self._service = service
        self._context = context if context is not None else service.load_context()
        self.dialog = _StretchEdgeDialog(self._service, self._context, parent=parent)

    def open_modeless(self) -> _StretchEdgeDialog:
        self.dialog.open_modeless()
        return self.dialog

    def show(self) -> int:
        self.dialog.show()
        bring_to_front(self.dialog, keep_on_top=False)
        return self.dialog.exec_()


class _PreviewStretchEdgeService:
    """无 Genesis 环境下的本地预览模拟服务。"""

    def __init__(self, scenario: str = "ready") -> None:
        self._scenario = scenario

    def load_context(self, step: Optional[str] = None) -> StretchEdgeContext:
        target_step = step or "edit"
        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("ct", "board", "solder_mask", "top"),
            LayerMeta("cb", "board", "solder_mask", "bottom"),
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("mk", "misc", "signal", "none"),
        )
        if self._scenario == "empty" or target_step == "pnl":
            return StretchEdgeContext(
                job="1s43529a0",
                step=target_step,
                work_layer="ct",
                selected_feature_count=0,
                selected_box_count=0,
                layers=layers,
                steps=("orig", "edit", "set", "pnl"),
                profile_available=True,
                profile_source="disk_profile",
                ready=False,
                error_message="当前工作层 ct 未选中任何图元，请先框选闭合线段框。",
            )
        return StretchEdgeContext(
            job="1s43529a0",
            step=target_step,
            work_layer="ct",
            selected_feature_count=40,
            selected_box_count=10,
            layers=layers,
            steps=("orig", "edit", "set", "pnl"),
            profile_available=True,
            profile_source="disk_profile",
            ready=True,
        )

    def run(self, request: StretchEdgeRequest) -> StretchEdgeResult:
        return StretchEdgeResult(
            ok=True,
            work_layer=request.work_layer,
            processed_boxes=10,
            modified_boxes=8,
            unchanged_boxes=2,
            moved_edges=16,
            message=(
                f"预览完成：处理 10 个闭合框（改动 8 个，移动 16 条边，已到位 2 个）。\n"
                f"模式={request.mode}，参考={request.ref_type}"
                f"{'/' + request.ref_layer if request.ref_layer else ''}，"
                f"方向={request.direction}，距离={request.offset_mm} mm"
            ),
        )


if __name__ == "__main__":
    if "--preview" in sys.argv or os.environ.get("XYTD_UI_PREVIEW") == "1":
        scenario = "empty" if "--empty" in sys.argv else "ready"
        StretchEdgeWindow(_PreviewStretchEdgeService(scenario)).show()
